"""Expression-free rigid transforms from fixed vertices of a deforming Maya proxy."""

import hashlib
import json
import math
import re


_MIN_AXIS = 1e-8


def _maya():
    import maya.cmds as cmds
    import maya.api.OpenMaya as om
    return cmds, om


def _hash(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def _one(c,name):
    if not isinstance(name,str) or not name or any(ch in name for ch in "*?[]"):
        raise ValueError("Use one exact Maya node name or long DAG path.")
    rows=c.ls(name,long=True) or []
    if len(rows)!=1:
        raise ValueError("Use one exact Maya node name or long DAG path.")
    return rows[0]


def _dag(om,path):
    sel=om.MSelectionList()
    sel.add(path)
    return sel.getDagPath(0)


def _mesh(c,om,name):
    path=_one(c,name)
    if c.nodeType(path)=="transform":
        rows=c.listRelatives(path,shapes=True,noIntermediate=True,fullPath=True,type="mesh") or []
        if len(rows)!=1:raise ValueError("The proxy must have one visible polygon mesh shape.")
        path=rows[0]
    if c.nodeType(path)!="mesh" or c.getAttr(path+".intermediateObject"):
        raise ValueError("Use the evaluated, non-intermediate mesh shape.")
    dag=_dag(om,path)
    if dag.isInstanced():
        raise ValueError("Instanced proxy shapes are unsupported.")
    return path,dag,om.MFnMesh(dag)


def _values(value):
    if len(value)==1 and isinstance(value[0],(list,tuple)):
        value=value[0]
    vals=list(value)
    if not all(math.isfinite(v) for v in vals):
        raise ValueError("Maya returned a nonfinite transform or point.")
    return vals


def _axes(om,a,b,c):
    x=om.MVector(b)-om.MVector(a)
    z=x^(om.MVector(c)-om.MVector(a))
    area=z.length()
    if x.length()<=_MIN_AXIS or area<=_MIN_AXIS:
        raise ValueError("Use three distinct noncollinear proxy vertices.")
    x.normalize();z.normalize()
    y=z^x
    return [list(x),list(y),list(z)],area


def _node_names(prefix,index):
    start=f"{prefix}_{index+1:02d}_"
    return [start+x for x in (
        "edgeA","edgeB","edgeC","pointA","pointB","pointC","ab","ac","x","cross","area","z","y",
        "guardX","guardY","guardZ","frame","offsetMatrix",
    )]


def _capture(proxy_mesh,bindings,prefix,maintain_offset=True):
    c,om=_maya()
    if not isinstance(prefix,str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,39}",prefix):
        raise ValueError("Use a unique simple helper prefix of at most forty characters.")
    if type(maintain_offset) is not bool or not isinstance(bindings,list) or not 1<=len(bindings)<=16:
        raise ValueError("Provide one to sixteen explicit target bindings and a Boolean offset preference.")
    shape,dag,mesh=_mesh(c,om,proxy_mesh)
    if mesh.numVertices>50000 or mesh.numEdges>100000:
        raise ValueError("The proxy exceeds the bounded topology inspection.")
    topology=[mesh.getEdgeVertices(i) for i in range(mesh.numEdges)]
    parents=list(range(mesh.numVertices))
    def root(v):
        while parents[v]!=v:
            parents[v]=parents[parents[v]];v=parents[v]
        return v
    for a,b in topology:parents[root(a)]=root(b)
    points=mesh.getPoints(om.MSpace.kWorld)
    history=set(c.ls(c.listHistory(shape,allConnections=True) or [],long=True) or [])
    proxy_parent=shape.rsplit("|",1)[0]
    targets=[]
    for index,binding in enumerate(bindings):
        if not isinstance(binding,dict) or set(binding)!={"target","vertex_ids"}:
            raise ValueError("Each binding needs two fields: target and vertex_ids.")
        target=_one(c,binding["target"])
        if c.nodeType(target)!="transform" or _dag(om,target).isInstanced():
            raise ValueError("Each destination must be a non-instanced transform, not a joint or shape.")
        if target==proxy_parent or shape.startswith(target+"|") or target in history:
            raise ValueError("The destination would create a dependency cycle with the proxy.")
        if c.referenceQuery(target,isNodeReferenced=True):
            raise ValueError("Use editable local destination transforms.")
        plug=target+".offsetParentMatrix"
        if not c.getAttr(plug,settable=True) or c.listConnections(plug,source=True,destination=False,plugs=True):
            raise ValueError("The destination already has a driver or lock on its offsetParentMatrix.")
        if any(c.listConnections(target+"."+attr,source=True,destination=False,plugs=True)
               for attr in ("translate","rotate","scale","shear","rotatePivot","scalePivot","rotateAxis",
                            "rotatePivotTranslate","scalePivotTranslate","rotateOrder","inheritsTransform")):
            raise ValueError("The destination already has driven local transforms. Bind an unanimated parent instead.")
        verts=binding["vertex_ids"]
        if (not isinstance(verts,list) or len(verts)!=3 or any(type(v) is not int or not 0<=v<mesh.numVertices for v in verts)
                or len(set(verts))!=3):
            raise ValueError("Each target needs three distinct valid vertex IDs.")
        if len({root(v) for v in verts})!=1:
            raise ValueError("Each triangle must belong to one connected proxy shell.")
        samples=[[points[i].x,points[i].y,points[i].z] for i in verts]
        axes,area=_axes(om,*samples)
        edge_ids=[]
        iterator=om.MItMeshVertex(dag)
        for v in verts:
            iterator.setIndex(v)
            valid=[i for i in iterator.getConnectedEdges() if (
                points[topology[i][0]]-points[topology[i][1]]).length()>_MIN_AXIS]
            if not valid:
                raise ValueError("A chosen vertex has no nonzero connected edge.")
            edge_ids.append(min(valid))
        parent=(c.listRelatives(target,parent=True,fullPath=True) or [None])[0]
        if not c.getAttr(target+".inheritsTransform"):
            parent=None
        local=_values(c.getAttr(target+".matrix"))
        world=_values(c.getAttr(target+".worldMatrix[0]"))
        if abs(om.MMatrix(local).det4x4())<=1e-10 or abs(om.MMatrix(world).det4x4())<=1e-10:
            raise ValueError("Destination transforms need nonsingular local and world matrices.")
        names=_node_names(prefix,index)
        if any(c.objExists(name) for name in names):
            raise ValueError("The helper name prefix is already in use.")
        targets.append(dict(target=target,target_uuid=c.ls(target,uuid=True)[0],parent=parent,
                            ids=verts,edges=edge_ids,samples=samples,axes=axes,area=area,local=local,world=world,
                            opm=_values(c.getAttr(plug)),nodes=names))
    names=[r["target"] for r in targets]
    if len(set(names))!=len(names) or any(x.startswith(y+"|") for x in names for y in names if x!=y):
        raise ValueError("Use distinct destinations that are not parents of one another.")
    native={"shape":shape,"shape_uuid":c.ls(shape,uuid=True)[0],"time":c.currentTime(query=True),
            "geometry_topology":_hash(topology),"cloth_nodes":sorted(c.ls(list(history),type="nCloth") or []),
            "targets":targets,"maintain_offset":maintain_offset}
    return native,_hash(native)


def preview_rigid_proxy_frames(proxy_mesh,bindings,prefix,maintain_offset=True):
    """Read exact proxy shell and writable destination state without creating a node."""
    state,key=_capture(proxy_mesh,bindings,prefix,maintain_offset)
    return {"ok":True,"read_only":True,"context_fingerprint":key,"shape":state["shape"],
            "frame":state["time"],"targets":[t["target"] for t in state["targets"]],
            "cloth_nodes":state["cloth_nodes"]}


def bind_rigid_proxy_frames(proxy_mesh,bindings,prefix,expected_context_fingerprint,maintain_offset=True):
    """Connect rigid, DG-evaluated frames to specific transforms without changing their authored channels."""
    c,om=_maya()
    state,key=_capture(proxy_mesh,bindings,prefix,maintain_offset)
    if key!=expected_context_fingerprint:
        raise ValueError("The proxy, frame, or destination changed after review; preview again.")
    created=[]
    attached=[]
    records=[]
    use_undo=bool(c.undoInfo(query=True,state=True))
    if use_undo:c.undoInfo(openChunk=True,chunkName="Bind Rigid Proxy Frames")
    try:
        for row in state["targets"]:
            def make(index,kind):
                node=c.createNode(kind,name=row["nodes"][index],skipSelect=True)
                created.append(node)
                return node
            point_nodes=[]
            for i in range(3):
                edge=make(i,"curveFromMeshEdge")
                point=make(i+3,"pointOnCurveInfo")
                c.setAttr(edge+".edgeIndex[0]",row["edges"][i])
                c.connectAttr(state["shape"]+".worldMesh[0]",edge+".inputMesh")
                c.connectAttr(edge+".outputCurve",point+".inputCurve")
                c.setAttr(point+".turnOnPercentage",True)
                target=om.MVector(row["samples"][i])
                for end in (0,1):
                    c.setAttr(point+".parameter",end)
                    if (om.MVector(_values(c.getAttr(point+".position")))-target).length()<2e-6:
                        break
                else:raise ValueError("The evaluated edge does not resolve the reviewed vertex position.")
                point_nodes.append(point+".position")
            ab,ac=make(6,"plusMinusAverage"),make(7,"plusMinusAverage")
            for n,endpoint in ((ab,1),(ac,2)):
                c.setAttr(n+".operation",2)
                c.connectAttr(point_nodes[endpoint],n+".input3D[0]")
                c.connectAttr(point_nodes[0],n+".input3D[1]")
            def vector(i,operation,left,right=None,normalize=False):
                n=make(i,"vectorProduct")
                c.setAttr(n+".operation",operation)
                c.setAttr(n+".normalizeOutput",normalize)
                c.connectAttr(left,n+".input1")
                if right:c.connectAttr(right,n+".input2")
                return n+".output"
            x=vector(8,0,ab+".output3D",normalize=True)
            cross=vector(9,2,ab+".output3D",ac+".output3D")
            area=vector(10,1,cross,cross)
            z=vector(11,0,cross,normalize=True)
            y=vector(12,2,z,x,normalize=True)
            frame=make(16,"fourByFourMatrix")
            c.setAttr(frame+".in33",1)
            for axis,src in enumerate((x,y,z)):
                g=make(13+axis,"condition")
                c.setAttr(g+".operation",2)
                c.connectAttr(area+"X",g+".firstTerm")
                c.setAttr(g+".secondTerm",max(1e-14,row["area"]**2*1e-10))
                c.setAttr(g+".colorIfFalse",*row["axes"][axis],type="double3")
                c.connectAttr(src,g+".colorIfTrue")
                for col,channel in enumerate("RGB"):
                    c.connectAttr(g+".outColor"+channel,f"{frame}.in{axis}{col}")
            for col,component in enumerate("XYZ"):
                c.connectAttr(point_nodes[0]+component,f"{frame}.in3{col}")
            bind=om.MMatrix(_values(c.getAttr(frame+".output")))
            local=om.MMatrix(row["local"])
            offset=om.MMatrix(row["world"])*bind.inverse() if maintain_offset else om.MMatrix()
            matrix=make(17,"multMatrix")
            c.setAttr(matrix+".matrixIn[0]",*(local.inverse()*offset),type="matrix")
            c.connectAttr(frame+".output",matrix+".matrixIn[1]")
            if row["parent"]:
                c.connectAttr(row["parent"]+".worldInverseMatrix[0]",matrix+".matrixIn[2]")
            plug=row["target"]+".offsetParentMatrix"
            output=matrix+".matrixSum"
            c.connectAttr(output,plug)
            attached.append((output,plug,row["opm"]))
            got=om.MMatrix(_values(c.getAttr(row["target"]+".worldMatrix[0]")))
            expected=om.MMatrix(row["world"]) if maintain_offset else bind
            if not got.isEquivalent(expected,2e-5):
                raise RuntimeError("The driver's initial world transform does not match the reviewed bind pose.")
            records.append(dict(target=row["target"],uuid=row["target_uuid"],frame=frame,output=output,nodes=row["nodes"],vertices=row["ids"]))
        return {"ok":True,"audit":dict(shape=state["shape"],shape_uuid=state["shape_uuid"],
                                      bindings=records,maintain_offset=maintain_offset)}
    except Exception:
        for output,plug,previous in reversed(attached):
            if c.isConnected(output,plug):
                c.disconnectAttr(output,plug)
                c.setAttr(plug,*previous,type="matrix")
        if created:c.delete(created)
        raise
    finally:
        if use_undo:c.undoInfo(closeChunk=True)


def inspect_rigid_proxy_frames(audit):
    """Independently read the live graph, destination binding, and orthogonal frame axes."""
    c,om=_maya()
    shape=_one(c,audit["shape"])
    if c.ls(shape,uuid=True)[0]!=audit["shape_uuid"]:
        raise ValueError("The driven proxy shape changed.")
    rows=[]
    for row in audit["bindings"]:
        target=_one(c,row["target"])
        matrix=_values(c.getAttr(row["frame"]+".output"))
        axes=[om.MVector(matrix[4*i:4*i+3]) for i in range(3)]
        valid=(all(abs(v.length()-1)<1e-5 for v in axes)
               and abs(axes[0]*axes[1])<1e-5 and abs(axes[0]*axes[2])<1e-5 and abs(axes[1]*axes[2])<1e-5
               and abs((axes[0]^axes[1])*axes[2]-1)<1e-5)
        rows.append({"target":target,"orthonormal":valid,"exact_binding":c.ls(target,uuid=True)[0]==row["uuid"]
                     and c.isConnected(row["output"],target+".offsetParentMatrix"),
                     "no_expression":all(c.objExists(n) and c.nodeType(n)!="expression" for n in row["nodes"])})
    return {"ok":bool(rows) and all(r["orthonormal"] and r["exact_binding"] and r["no_expression"] for r in rows),
            "bindings":rows}
