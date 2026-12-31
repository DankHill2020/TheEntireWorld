"""Live object-space sculpt differences on independent Maya meshes."""
import hashlib
import math
import uuid
from array import array

import maya.cmds as cmds
import maya.api.OpenMaya as om


def _mesh(name):
    if not isinstance(name, str) or not name or any(x in name for x in '*?[] .'):
        raise ValueError('Specify one exact mesh transform')
    paths = cmds.ls(name, long=True, type='transform') or []
    if len(paths) != 1:
        raise ValueError('Missing or ambiguous transform: ' + name)
    path = paths[0]
    children = cmds.listRelatives(path, children=True, fullPath=True) or []
    if len(children) != 1 or cmds.nodeType(children[0]) != 'mesh':
        raise ValueError('Expected one standalone mesh without children or intermediate shapes')
    shape = children[0]
    if (cmds.getAttr(shape+'.intermediateObject') or cmds.listConnections(shape+'.inMesh', s=True, d=False)
            or any(cmds.referenceQuery(n, isNodeReferenced=True) or cmds.lockNode(n,q=True,lock=True)[0]
                   for n in (path,shape))):
        raise ValueError('Use unlocked local meshes without upstream history')
    selection = om.MSelectionList()
    selection.add(shape)
    dag = selection.getDagPath(0)
    fn = om.MFnMesh(dag)
    if dag.isInstanced() or not 1 <= fn.numVertices <= 200000 or fn.numFaceVertices > 1200000:
        raise ValueError('Unsupported instance or mesh size')
    counts, indices = fn.getVertices()
    topology = hashlib.sha256(array('i',counts).tobytes()+array('i',indices).tobytes()).digest()
    points = fn.getPoints()
    positions = array('d',(v for pt in points for v in (pt.x,pt.y,pt.z)))
    if not all(map(math.isfinite,positions)):
        raise ValueError('Nonfinite vertex coordinates')
    return path, topology, fn.numVertices, hashlib.sha256(positions.tobytes()).digest(), cmds.ls(path,shape,uuid=True)


def preview_live_deltas(sources, destination, mix_guard=None):
    """Map sculpt transforms to signed weights. Changes are relative to setup time."""
    if not isinstance(sources,dict) or not 1 <= len(sources) <= 64:
        raise ValueError('Supply 1 to 64 weighted source meshes')
    target, topology, count, points, ids = _mesh(destination)
    if count*len(sources)>1000000:
        raise ValueError('Live sculpt preview exceeds one million source vertices')
    stamp = hashlib.sha256(repr((target, topology, count, points, ids)).encode())
    if mix_guard is not None:
        mix_state = inspect_additive_mix(**mix_guard)
        stamp.update(repr((mix_state, cmds.ls(mix_state['mix'],uuid=True),
                           cmds.ls(mix_state['output'],uuid=True))).encode())
    weights = {}
    for name,weight in sorted(sources.items()):
        if type(weight) not in (int,float) or not 0 < abs(weight) <= 1:
            raise ValueError('Use a nonzero signed weight between -1 and 1')
        path, faces, size, coordinates, identity = _mesh(name)
        if path==target or path in weights or topology!=faces or size!=count:
            raise ValueError('Meshes must be distinct with matching indexed topology')
        weights[path]=float(weight)
        stamp.update(repr((path,identity,coordinates,float(weight))).encode())
    return dict(destination=target,sources=weights,vertices=count,context_fingerprint=stamp.hexdigest(),
                reference_meshes=0,temporary_meshes=len(weights),read_only=True)


def apply_live_deltas(sources, destination, expected_context_fingerprint, mix_guard=None):
    preview=preview_live_deltas(sources,destination,mix_guard)
    if preview['context_fingerprint']!=expected_context_fingerprint:
        raise ValueError('Sculpt preview changed. Preview again.')
    if not cmds.undoInfo(q=True,state=True):
        raise ValueError('Enable Maya undo first')
    label='TC_LiveDelta_'+uuid.uuid4().hex
    selection=cmds.ls(sl=True,long=True) or []
    names=list(preview['sources'])
    values=list(preview['sources'].values())
    def evaluated_points():
        selection_list=om.MSelectionList()
        selection_list.add(preview['destination'])
        dag=selection_list.getDagPath(0)
        dag.extendToShape()
        return om.MFnMesh(dag).getPoints()

    original=evaluated_points()
    refs=[]
    try:
        cmds.undoInfo(openChunk=True,chunkName=label)
        try:
            for path in names:
                ref=cmds.duplicate(path,returnRootsOnly=True,name='TC_SculptRest#')[0]
                ref=cmds.ls(ref,long=True)
                if len(ref)!=1:raise ValueError('Ambiguous reference mesh')
                cmds.hide(ref[0])
                refs.append(ref[0])
            weights=list(enumerate(values+[-v for v in values]))
            node=cmds.blendShape(*(names+refs+[preview['destination']]),origin='local',
                                 weight=weights,name='TC_LiveDelta#')[0]
            for i,w in weights:
                if abs(cmds.getAttr('%s.weight[%d]'%(node,i))-w)>1e-6:
                    raise RuntimeError('Blendshape weight readback failed')
            # Removing our temporary targets stores their deltas on the
            # deformer. Only the artist's source meshes remain live.
            cmds.delete(refs)
            for i,path in enumerate(names):
                plug=node+'.inputTarget[0].inputTargetGroup[%d].inputTargetItem[6000].inputGeomTarget'%i
                connections=cmds.listConnections(plug,s=True,d=False,shapes=True) or []
                expected=cmds.listRelatives(path,shapes=True,fullPath=True)[0]
                if len(connections)!=1 or cmds.ls(connections[0],uuid=True)!=cmds.ls(expected,uuid=True):
                    raise RuntimeError('Live sculpt connection lost: '+path)
            if mix_guard is not None:
                inspect_additive_mix(**mix_guard)
            result=evaluated_points()
            if len(result)!=len(original) or not all(a.distanceTo(b)<=1e-5 for a,b in zip(original,result)):
                raise RuntimeError('Rest target capture changed the destination shape')
            if selection:cmds.select(selection,replace=True)
            else:cmds.select(clear=True)
        finally:
            cmds.undoInfo(closeChunk=True)
    except Exception:
        if cmds.undoInfo(q=True,undoName=True)==label:
            cmds.undo()
        raise
    return dict(applied=True,deformer=node,references=[],baked_rest_targets=len(refs),destination=preview['destination'])


def inspect_live_deltas(sources, destination):
    """Read actual incoming targets and signed rest pairs without editing a sculpt."""
    if not isinstance(sources,dict) or not 1<=len(sources)<=64:
        raise ValueError('Expected 1 to 64 live sculpt sources')
    def resolve(name):
        if not isinstance(name,str) or not name or any(x in name for x in '*?[] .'):
            raise ValueError('Expected an exact mesh transform name')
        paths=cmds.ls(name,long=True,type='transform') or []
        if len(paths)!=1:
            raise ValueError('Missing or ambiguous mesh: '+name)
        shapes=cmds.listRelatives(paths[0],shapes=True,noIntermediate=True,fullPath=True,type='mesh') or []
        if len(shapes)!=1:
            raise ValueError('Expected a single visible mesh shape')
        return paths[0],shapes[0]
    target,shape=resolve(destination)
    nodes=cmds.listConnections(shape+'.inMesh',s=True,d=False,type='blendShape') or []
    if len(nodes)!=1:
        return dict(ok=False,destination=target,error='Expected one directly connected blendShape')
    node=nodes[0]
    count=len(sources)
    findings=[]
    if cmds.getAttr(node+'.weight',multiIndices=True)!=list(range(2*count)):
        return dict(ok=False,destination=target,error='Unexpected target count or indices')
    if cmds.getAttr(node+'.envelope')!=1 or cmds.getAttr(node+'.nodeState')!=0:
        findings.append('Deformer is disabled or attenuated')
    observed={}
    for i,(path,source_shape,weight) in enumerate(sorted((*resolve(n),w) for n,w in sources.items())):
        if type(weight) not in (int,float) or not 0<abs(weight)<=1:
            raise ValueError('Invalid signed sculpt weight')
        for index,expected in ((i,weight),(i+count,-weight)):
            plug=node+'.inputTarget[0].inputTargetGroup[%d].inputTargetItem[6000].inputGeomTarget'%index
            incoming=cmds.listConnections(plug,s=True,d=False,shapes=True) or []
            actual=cmds.getAttr('%s.weight[%d]'%(node,index))
            if not math.isclose(actual,expected,abs_tol=1e-6):
                findings.append('Wrong weight at target %d'%index)
            if index==i:
                observed[path]=actual
                if len(incoming)!=1 or cmds.ls(incoming[0],uuid=True)!=cmds.ls(source_shape,uuid=True):
                    findings.append('Wrong live source: '+path)
            elif incoming:
                findings.append('Rest target still live: '+path)
    return dict(ok=not findings,destination=target,deformer=node,weights=observed,findings=findings)


def inspect_additive_mix(mix, output, inputs):
    """Check a direct, local, full-strength editable blendShape before compensating its inputs."""
    if not isinstance(inputs, list) or not 2 <= len(inputs) <= 65:
        raise ValueError('Provide the corrective and all primary meshes')
    def unique(name, kind):
        if not isinstance(name, str) or not name or any(c in name for c in '*?[] .'):
            raise ValueError('Use exact node names')
        matches = cmds.ls(name, long=True, type=kind) or []
        if len(matches) != 1:
            raise ValueError('Missing or ambiguous node: ' + name)
        return matches[0]
    def shape(name):
        visible = cmds.listRelatives(unique(name, 'transform'), shapes=True, noIntermediate=True,
                                     fullPath=True, type='mesh') or []
        if len(visible) != 1:
            raise ValueError('Expected one visible mesh on ' + name)
        return visible[0]
    node = unique(mix, 'blendShape')
    dest = shape(output)
    expected = {shape(name) for name in inputs}
    if len(expected) != len(inputs) or dest in expected:
        raise ValueError('Mix requires distinct meshes')
    if (not cmds.isConnected(node+'.outputGeometry[0]', dest+'.inMesh')
            or cmds.getAttr(node+'.origin', asString=True).lower() != 'local'
            or cmds.getAttr(node+'.nodeState') != 0 or cmds.lockNode(node,q=True,lock=True)[0]
            or cmds.referenceQuery(node,isNodeReferenced=True)):
        raise ValueError('Expected an editable local blendShape directly driving the specified output')
    def full(plug):
        if cmds.getAttr(plug) != 1.0 or not cmds.getAttr(plug, settable=True) or cmds.connectionInfo(plug,isDestination=True):
            raise ValueError('Expected an editable constant unit weight: ' + plug)
    full(node+'.envelope')
    base = node+'.inputTarget[0]'
    indices = cmds.getAttr(base+'.inputTargetGroup',multiIndices=True) or []
    if len(indices)!=len(expected) or cmds.getAttr(base+'.baseWeights',size=True):
        raise ValueError('Unexpected target count or painted base mask')
    actual = {}
    for index in indices:
        group = base+'.inputTargetGroup[%d]'%index
        full(node+'.weight[%d]'%index)
        if cmds.getAttr(group+'.inputTargetItem',multiIndices=True)!=[6000] or cmds.getAttr(group+'.targetWeights',size=True):
            raise ValueError('Cannot certify in-betweens or painted target masks')
        plug = group+'.inputTargetItem[6000].inputGeomTarget'
        source = cmds.connectionInfo(plug,sourceFromDestination=True)
        if not source.endswith('.worldMesh[0]') or cmds.getAttr(plug,lock=True):
            raise ValueError('Expected editable live target: '+plug)
        actual[str(index)] = unique(source.split('.')[0], 'mesh')
    if set(actual.values()) != expected:
        raise ValueError('Live mix inputs do not match requested primary and corrective meshes')
    return dict(ok=True,read_only=True,mix=node,output=dest,inputs=actual)
