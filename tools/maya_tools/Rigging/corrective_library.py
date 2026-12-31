"""Guarded data-driven Maya corrective libraries using native shape inversion.

Posed sculpts and explicit neutral/pose driver values remain authored inputs.
Generated targets, blendShape and SDK nodes are owned by one library, not by
their names. The driver basis is piecewise-linear tensor interpolation over
authored channel values; it is not an RBF or a learned facial solver.
"""
from __future__ import annotations

from array import array
import hashlib
import json
import math
import re
import time
import uuid

import maya.cmds as cmds
import maya.api.OpenMaya as om

from maya_tools.Rigging import skin_quality as quality
from maya_tools.Rigging import undo_utils
from maya_tools.Rigging.blendshape_inspection import sparse_numeric_weights
from maya_tools.scene_identity import scene_uuids


OWNER = 'tcCorrectiveOwner'
ROLE = 'tcCorrectiveRole'
OWNED = 'tcCorrectiveOwnedNodes'
DISABLED = 'tcCorrectiveDisabledPoses'
VERSION = 'tech_connector.maya_corrective_library.v1'


def _json(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(',', ':'))


def _digest(value):
    return hashlib.sha256(_json(value).encode('utf-8')).hexdigest()


def _scene_ids():
    return scene_uuids()


def _read(node, attribute, default=None):
    if not re.fullmatch(r'[A-Za-z_]\w*', attribute):
        raise ValueError('Use one literal attribute name')
    plug = node + '.' + attribute
    if not cmds.objExists(plug):
        return default
    if cmds.getAttr(plug, type=True) != 'string':
        raise ValueError('Corrective metadata must be a string attribute: ' + plug)
    text = cmds.getAttr(plug) or ''
    if len(text.encode('utf-8')) > 256 * 1024:
        raise ValueError('Focus the corrective metadata below 256 KiB')
    return json.loads(text) if text else default


def _write(node, attribute, value):
    if not cmds.objExists(node + '.' + attribute):
        cmds.addAttr(node, longName=attribute, dataType='string')
    cmds.setAttr(node + '.' + attribute, _json(value), type='string')


def _editable(node):
    if cmds.referenceQuery(node, isNodeReferenced=True) or any(cmds.lockNode(node, query=True, lock=True) or []):
        raise ValueError('Use an editable, unreferenced corrective library and input rig: ' + node)


def _mesh(name, skin=False):
    if not isinstance(name,str) or not name or any(char in name for char in '*?[]\r\n'):
        raise ValueError('Use an exact mesh name/path, not a selection or wildcard')
    node, path, fn, skin_node, skin_fn = quality.mesh_context(name, require_skin=skin)
    if fn.numVertices > 100000 or fn.numPolygons > 200000:
        raise ValueError('Focus each corrective mesh below 100,000 vertices / 200,000 polygons')
    counts, indices = fn.getVertices()
    topology = hashlib.sha256(array('i', counts).tobytes() + array('i', indices).tobytes()).hexdigest()
    return node, path, fn, skin_node, skin_fn, topology


def _points(path):
    return om.MFnMesh(path).getPoints(om.MSpace.kWorld)


def _error(first, second):
    if len(first) != len(second):
        raise RuntimeError('Corrective evaluation changed topology')
    return max((max(abs(a[i] - b[i]) for i in range(3)) for a, b in zip(first, second)), default=0.)


def _channel(name):
    if not isinstance(name, str) or '.' not in name:
        raise ValueError('A driver must be one exact scalar plug')
    node, attribute = name.split('.', 1)
    if not node or any(char in node for char in '*?[]\r\n'):
        raise ValueError('Use an exact driver node name/path')
    node = quality.unique_node(node)
    plug_name = node + '.' + attribute
    _editable(node)
    if (not re.fullmatch(r'[A-Za-z_]\w*', attribute) or not cmds.objExists(plug_name)
            or cmds.getAttr(plug_name, type=True) not in {'double', 'float', 'doubleAngle', 'doubleLinear'}
            or not cmds.getAttr(plug_name, settable=True) or cmds.getAttr(plug_name, lock=True)):
        raise ValueError('Driver must be an unlocked, unconnected scalar numeric/angle/distance channel: ' + plug_name)
    selected = om.MSelectionList(); selected.add(plug_name)
    return plug_name, selected.getPlug(0)


def _capture_channels(channels):
    result = {}
    for name, plug in channels.items():
        kind = cmds.getAttr(name, type=True)
        value = plug.asMAngle().asRadians() if kind == 'doubleAngle' else (
            plug.asMDistance().asCentimeters() if kind == 'doubleLinear' else plug.asDouble())
        result[name] = (plug, kind, value)
    return result


def _restore_channels(values):
    for plug, kind, value in values.values():
        if kind == 'doubleAngle':
            plug.setMAngle(om.MAngle(value, om.MAngle.kRadians))
        elif kind == 'doubleLinear':
            plug.setMDistance(om.MDistance(value, om.MDistance.kCentimeters))
        else:
            plug.setDouble(value)


def _pose(state, values):
    # Temporary driver evaluation must not enter the structural undo chunk.
    # Otherwise redo replays the last sampled pose without replaying the exact
    # native-unit restoration. The original values are restored in finally.
    for name,value in values.items():
        plug = state['channels'][name]
        kind = cmds.getAttr(name,type=True)
        if kind == 'doubleAngle':
            plug.setMAngle(om.MAngle(value,om.MAngle.uiUnit()))
        elif kind == 'doubleLinear':
            plug.setMDistance(om.MDistance(value,om.MDistance.uiUnit()))
        else:
            plug.setDouble(value)


def _owned(library, manifest):
    owner = cmds.ls(library, uuid=True)[0]
    nodes = []
    ids = manifest.get('owned_uuids') or []
    if not isinstance(ids, list) or len(ids) > 4096 or len(set(ids)) != len(ids):
        raise ValueError('Invalid corrective node ownership manifest')
    for identifier in ids:
        try:
            uuid.UUID(identifier)
        except (ValueError, TypeError, AttributeError):
            raise ValueError('Generated corrective ownership must contain actual UUIDs')
        matches = cmds.ls(identifier, long=True) or []
        if len(matches) != 1:
            raise ValueError('A generated corrective node is missing or ambiguous; inspect before rebuilding')
        node = matches[0]
        if (not cmds.objExists(node + '.' + OWNER) or _read(node, OWNER) != owner
                or not cmds.objExists(node + '.' + ROLE)
                or library not in (cmds.listConnections(node + '.message', source=False, destination=True) or [])):
            raise ValueError('Refusing to delete a node without exact library ownership: ' + node)
        _editable(node); nodes.append(node)
    allowed = set(nodes) | {library}
    for node in nodes:
        destinations = cmds.listConnections(node+'.message',source=False,destination=True) or []
        if any(quality.unique_node(target) not in allowed for target in destinations):
            raise ValueError('A generated corrective node is referenced by another owner; inspect before replacing it: '+node)
    return nodes


def _remove_owned(nodes):
    # Maya's deletion can traverse message relationships into network metadata
    # nodes. Detach these already-audited ownership links before deleting only
    # the explicit generated-node list. Both steps remain in the undo chunk.
    for node in nodes:
        for destination in cmds.listConnections(node+'.message',source=False,destination=True,plugs=True) or []:
            cmds.disconnectAttr(node+'.message',destination)
    if nodes:
        cmds.delete(nodes)


def _state(library_node, library_attribute, contract_attribute):
    if not isinstance(library_node,str) or not library_node or any(char in library_node for char in '*?[]\r\n'):
        raise ValueError('Use one exact corrective library network node')
    library = quality.unique_node(library_node, 'network'); _editable(library)
    data = _read(library, library_attribute)
    if not isinstance(data, dict) or not isinstance(data.get('poses'), list) or not 1 <= len(data['poses']) <= 32:
        raise ValueError('The library requires mesh, optional skin, and 1-32 poses with id/sculpt/drivers/neutral_drivers')
    disabled = _read(library, DISABLED, {})
    if not isinstance(disabled, dict):
        raise ValueError('Disabled-pose storage is invalid')
    if any(not isinstance(pose,dict) or pose.get('id') != identifier for identifier,pose in disabled.items()):
        raise ValueError('Disabled-pose records must retain their exact authored ids')
    all_poses = list(data['poses']) + list(disabled.values())
    if len(all_poses) > 32:
        raise ValueError('A library supports at most 32 authored poses; split larger libraries explicitly')
    mesh, path, fn, skin, sfn, topology = _mesh(data.get('mesh'), True); _editable(mesh)
    _editable(skin)
    if data.get('skin') and quality.unique_node(data['skin'], 'skinCluster') != skin:
        raise ValueError('The declared skin does not match the actual mesh history')
    contract = _read(library, contract_attribute, {})
    if not isinstance(contract, dict):
        raise ValueError('buildContract must be JSON data, never executable instructions')
    output_attribute = contract.get('output_attribute') or 'buildManifest'
    manifest = _read(library, output_attribute, {})
    if not isinstance(manifest, dict):
        raise ValueError('The generated manifest must be an object')
    order = manifest.get('pose_order') or []
    if order:
        if not isinstance(order,list) or len(set(order)) != len(order):
            raise ValueError('Invalid corrective pose ordering metadata')
        rank = {identifier:index for index,identifier in enumerate(order)}
        all_poses.sort(key=lambda pose:rank.get(pose.get('id'),len(rank)))
    for attribute in (library_attribute, output_attribute, DISABLED):
        if not re.fullmatch(r'[A-Za-z_]\w*', attribute):
            raise ValueError('Invalid corrective metadata attribute name')
        if cmds.objExists(library + '.' + attribute) and not cmds.getAttr(library + '.' + attribute, settable=True):
            raise ValueError('Corrective metadata is locked or connected: ' + attribute)
    if len({library_attribute, output_attribute, DISABLED}) != 3:
        raise ValueError('Input, output and disabled-pose attributes must be distinct')
    channels, neutral, poses, seen = {}, {}, [], set()
    for pose in all_poses:
        if (not isinstance(pose, dict) or not isinstance(pose.get('id'), str)
                or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,95}', pose['id']) or pose['id'] in seen
                or not isinstance(pose.get('drivers'), dict) or not pose['drivers']
                or not isinstance(pose.get('neutral_drivers'), dict)):
            raise ValueError('Each pose requires a unique id, sculpt and explicit finite driver/neutral values')
        seen.add(pose['id']); resolved, zero = {}, {}
        for field, target in (('drivers', resolved), ('neutral_drivers', zero)):
            for name, value in pose[field].items():
                if type(value) not in (int, float) or not math.isfinite(value):
                    raise ValueError('Driver values must be finite numeric values in current Maya units')
                name, plug = _channel(name); channels[name] = plug; target[name] = float(value)
        if not set(resolved) <= set(zero):
            raise ValueError('Every posed driver needs its explicit neutral value')
        for name, value in zero.items():
            if name in neutral and neutral[name] != value:
                raise ValueError('Pose definitions disagree on the neutral value of ' + name)
            neutral[name] = value
        if not any(resolved[name] != zero[name] for name in resolved):
            raise ValueError('A corrective pose must differ from neutral')
        sculpt, sculpt_path, sculpt_fn, _, _, sculpt_topology = _mesh(pose.get('sculpt'))
        if sculpt_topology != topology or sculpt_fn.numVertices != fn.numVertices or sculpt_path.node() == path.node():
            raise ValueError('A posed sculpt must be a distinct mesh with identical vertex order and topology')
        poses.append({'input':pose, 'id':pose['id'], 'sculpt':sculpt, 'path':sculpt_path, 'drivers':resolved})
    if len(channels) > 24 or set(channels) != set(neutral) or fn.numVertices * len(poses) > 1000000:
        raise ValueError('Focus the library below 24 driver channels and one million sculpt vertices')
    centers = [tuple(pose['drivers'].get(name, neutral[name]) for name in sorted(channels)) for pose in poses]
    if len(set(centers)) != len(centers):
        raise ValueError('Two corrective poses have the same driver center')
    owned = _owned(library, manifest)
    allowed = set(owned) | {library,mesh,skin}
    for source in [mesh, *[pose['sculpt'] for pose in poses]]:
        shapes = cmds.listRelatives(source,shapes=True,fullPath=True) or []
        allowed.update(shapes)
        for shape in shapes:
            allowed.update(cmds.listConnections(shape,type='shadingEngine') or [])
    for node in owned:
        for target in cmds.listConnections(node,source=False,destination=True) or []:
            if quality.unique_node(target) not in allowed:
                raise ValueError('A generated corrective drives another asset; inspect before rebuilding: '+node)
    protected = quality._context_state(mesh, [p.fullPathName() for p in sfn.influenceObjects()], True)
    evaluated_points = protected.pop('points', None)
    protected['skin_uuid'] = cmds.ls(skin, uuid=True)
    protected['mesh_matrix'] = list(path.inclusiveMatrix())
    protected['bind_pre_matrices'] = [cmds.getAttr(skin+'.bindPreMatrix[%d]' % sfn.indexForInfluenceObject(p))
        for p in sfn.influenceObjects()]
    protected['sculpts'] = {pose['id']:quality._context_state(pose['sculpt'], [], False) for pose in poses}
    revision = {'library_uuid':cmds.ls(library, uuid=True), 'data':data, 'disabled':disabled,
        'manifest':manifest,'contract':contract,'protected':protected,'current_geometry':evaluated_points,
        'channel_values':{name:(row[1],row[2]) for name,row in _capture_channels(channels).items()},
        'selection':cmds.ls(sl=True,long=True) or [],'time':cmds.currentTime(query=True),
        'owned':_owned_revision(owned,fn.numVertices)}
    fingerprint = _digest(revision)
    return dict(library=library, data=data, disabled=disabled, poses=poses, channels=channels, neutral=neutral,
        mesh=mesh,path=path,skin=skin,contract=contract,output_attribute=output_attribute,
        manifest=manifest,owned=owned,protected=protected,context_fingerprint=fingerprint,revision=revision)


def _blendshape_revision(node, vertex_count):
    """Hash stored sculpt/mask data even when its current weight is zero."""
    def indices(plug, maximum):
        values = cmds.getAttr(plug,multiIndices=True) or []
        if len(values)>maximum:
            raise ValueError('Generated corrective data exceeds its inspected revision budget: '+plug)
        return values
    def mask(plug):
        selection = om.MSelectionList();selection.add(plug)
        default,values = sparse_numeric_weights(selection.getPlug(0),vertex_count)
        return {'default':default,'stored':values}
    result = {'settings':{attribute:cmds.getAttr(node+'.'+attribute) for attribute in
        ('envelope','origin','supportNegativeWeights')},'bases':{}}
    for base in indices(node+'.inputTarget',1):
        prefix = node+'.inputTarget[%d]'%base
        groups = {}
        for target in indices(prefix+'.inputTargetGroup',32):
            group = prefix+'.inputTargetGroup[%d]'%target
            items = {}
            for item in indices(group+'.inputTargetItem',8):
                item_plug = group+'.inputTargetItem[%d]'%item
                data = {}
                for attribute in ('inputPointsTarget','inputComponentsTarget',
                                  'inputRelativePointsTarget','inputRelativeComponentsTarget'):
                    plug = item_plug+'.'+attribute
                    if cmds.objExists(plug):
                        value = cmds.getAttr(plug)
                        if value is not None and len(value)>vertex_count:
                            raise ValueError('Generated sculpt data exceeds its source vertex budget')
                        data[attribute] = _digest(value)
                items[item] = data
            groups[target] = {'mask':mask(group+'.targetWeights'),'items':items}
        result['bases'][base] = {'mask':mask(prefix+'.baseWeights'),'groups':groups}
    return result


def _owned_revision(nodes, vertex_count):
    result = []
    for node in nodes:
        kind = cmds.nodeType(node)
        connections = cmds.listConnections(node,connections=True,plugs=True,source=True,destination=True) or []
        row = {'uuid':cmds.ls(node,uuid=True)[0],'type':kind,
            'connections':sorted(zip(connections[::2],connections[1::2])),
            'node_state':cmds.getAttr(node+'.nodeState') if cmds.objExists(node+'.nodeState') else None}
        if kind == 'mesh':
            row['mesh'] = quality._context_state(node,[],False)
        elif kind == 'transform':
            row['matrix'] = cmds.xform(node,query=True,worldSpace=True,matrix=True)
        elif kind.startswith('animCurve'):
            row['keys'] = {'input':cmds.keyframe(node,query=True,floatChange=True) or [],
                'value':cmds.keyframe(node,query=True,valueChange=True) or [],
                'in_angle':cmds.keyTangent(node,query=True,inAngle=True) or [],
                'out_angle':cmds.keyTangent(node,query=True,outAngle=True) or [],
                'in_weight':cmds.keyTangent(node,query=True,inWeight=True) or [],
                'out_weight':cmds.keyTangent(node,query=True,outWeight=True) or [],
                'in_type':cmds.keyTangent(node,query=True,inTangentType=True) or [],
                'out_type':cmds.keyTangent(node,query=True,outTangentType=True) or [],
                'weighted':cmds.keyTangent(node,query=True,weightedTangents=True) or [],
                'lock':cmds.keyTangent(node,query=True,lock=True) or [],
                'weight_lock':cmds.keyTangent(node,query=True,weightLock=True) or [],
                'pre_infinity':cmds.getAttr(node+'.preInfinity'),
                'post_infinity':cmds.getAttr(node+'.postInfinity')}
        elif kind in {'addDoubleLinear','multDoubleLinear'}:
            row['inputs'] = [cmds.getAttr(node+'.'+attribute) for attribute in ('input1','input2')]
        elif kind == 'unitConversion':
            row['conversion_factor'] = cmds.getAttr(node+'.conversionFactor')
        elif kind == 'blendShape':
            row['deformation'] = _blendshape_revision(node,vertex_count)
        result.append(row)
    return result


def preview_corrective_library(library_node, library_attribute='poseLibrary', contract_attribute='buildContract'):
    state = _state(library_node, library_attribute, contract_attribute)
    return {'ok':True,'read_only':True,'library_node':state['library'], 'mesh':state['mesh'],
        'context_fingerprint':state['context_fingerprint'],'active_pose_ids':[p['id'] for p in state['data']['poses']],
        'disabled_pose_ids':list(state['disabled']),'driver_channels':list(state['channels']),
        'generated_nodes_to_replace':state['owned'],
        'scope':'Native invertShape and piecewise-linear multi-driver SDK basis. Editable unreferenced geometry and unlocked/unconnected scalar drivers only; no artistic facial-quality claim.'}


def _tag_generated(library, before, token):
    created = _scene_ids() - before
    owner = cmds.ls(library, uuid=True)[0]
    if not cmds.objExists(library + '.' + OWNED):
        cmds.addAttr(library, longName=OWNED, attributeType='message', multi=True)
    for index, identifier in enumerate(sorted(created)):
        node = quality.unique_node(identifier)
        _write(node, OWNER, owner); _write(node, ROLE, token)
        cmds.connectAttr(node + '.message', library + '.' + OWNED + '[%d]' % index, force=True)
    return sorted(created)


def build_corrective_library(library_node, expected_context_fingerprint, pose_change=None,
                             library_attribute='poseLibrary', contract_attribute='buildContract', position_tolerance_cm=.0001):
    """Rebuild one reviewed library, optionally deactivate/reactivate one pose."""
    started = time.perf_counter()
    if (type(position_tolerance_cm) not in (int,float) or not math.isfinite(position_tolerance_cm)
            or position_tolerance_cm <= 0 or not cmds.undoInfo(query=True,state=True) or undo_utils._DEPTH):
        raise ValueError('Use a positive finite tolerance and a top-level enabled undo transaction')
    state = _state(library_node, library_attribute, contract_attribute)
    if not expected_context_fingerprint or expected_context_fingerprint != state['context_fingerprint']:
        raise ValueError('The corrective preview is stale; inspect this exact library again')
    data = json.loads(_json(state['data'])); disabled = json.loads(_json(state['disabled']))
    if pose_change is not None:
        if (not isinstance(pose_change,dict) or set(pose_change) != {'id','enabled'}
                or not isinstance(pose_change['id'],str) or type(pose_change['enabled']) is not bool):
            raise ValueError('pose_change requires one exact id and Boolean enabled')
        identifier = pose_change['id']; active = {pose['id']:pose for pose in data['poses']}
        if pose_change['enabled']:
            if identifier not in disabled or identifier in active:
                raise ValueError('Only a previously disabled pose can be reactivated')
            active[identifier] = disabled.pop(identifier)
        else:
            if identifier not in active or identifier in disabled or len(active) <= 1:
                raise ValueError('Choose one active pose; at least one pose must remain')
            disabled[identifier] = active.pop(identifier)
        # Stable original order makes deactivation/reactivation lossless.
        order = {pose['id']:i for i,pose in enumerate(state['poses'])}
        data['poses'] = sorted(active.values(),key=lambda pose:order[pose['id']])
    original_channels = _capture_channels(state['channels'])
    selection = cmds.ls(sl=True,long=True) or []; current_time = cmds.currentTime(query=True)
    auto_key = cmds.autoKeyframe(query=True,state=True); chunk = 'Tech Connector corrective library ' + uuid.uuid4().hex
    failure = None; samples = []; token = uuid.uuid4().hex
    try:
        with undo_utils.undo_chunk(chunk):
            cmds.autoKeyframe(state=False)
            try:
                _pose(state,state['neutral'])
                neutral_points = _points(state['path'])
                _remove_owned(state['owned'])
                before = _scene_ids()
                cmds.loadPlugin('invertShape',quiet=True)
                targets = []
                by_id = {pose['id']:pose for pose in state['poses']}
                for row in data['poses']:
                    pose = by_id[row['id']]
                    _pose(state,state['neutral']);_pose(state,pose['drivers'])
                    target = cmds.invertShape(state['mesh'],pose['sculpt'])
                    target = cmds.rename(target,'TC_CorrectiveTarget_' + pose['id'])
                    cmds.setAttr(target + '.visibility',False); targets.append(target)
                _pose(state,state['neutral'])
                deformer = cmds.blendShape(*(targets + [state['mesh']]),frontOfChain=True,name='TC_CorrectiveBlend')[0]
                breakpoints = {name:sorted({state['neutral'][name], *[p['drivers'].get(name,state['neutral'][name]) for p in state['poses']]})
                    for name in state['channels']}
                entries = {}
                for index,row in enumerate(data['poses']):
                    pose = by_id[row['id']]; weight = deformer + '.weight[%d]' % index; factors = []
                    for name,values in breakpoints.items():
                        center = pose['drivers'].get(name,state['neutral'][name])
                        helper = cmds.createNode('addDoubleLinear',name='TC_CorrectiveAxis')
                        for value in values:
                            cmds.setDrivenKeyframe(helper+'.input1',currentDriver=name,driverValue=value,
                                value=1. if value==center else 0.,inTangentType='linear',outTangentType='linear')
                        factors.append(helper+'.output')
                    output = factors[0]
                    for factor in factors[1:]:
                        multiply = cmds.createNode('multDoubleLinear',name='TC_CorrectiveProduct')
                        cmds.connectAttr(output,multiply+'.input1');cmds.connectAttr(factor,multiply+'.input2');output=multiply+'.output'
                    cmds.connectAttr(output,weight)
                    entries[pose['id']] = {'driver_values':row['drivers'],'target':targets[index],'weight':weight}
                owned = _tag_generated(state['library'],before,token)
                manifest = {'schema':state['contract'].get('schema') or VERSION,'implementation_schema':VERSION,
                    'deformer':deformer,'poses':entries,'owned_uuids':owned,'basis':'piecewise_linear_tensor',
                    'pose_order':[pose['id'] for pose in state['poses']]}
                _write(state['library'],library_attribute,data);_write(state['library'],DISABLED,disabled)
                _write(state['library'],state['output_attribute'],manifest)
                _pose(state,state['neutral'])
                neutral_error = _error(_points(state['path']),neutral_points)
                if neutral_error > position_tolerance_cm:
                    raise RuntimeError('Corrective build changed the neutral mesh')
                for pose in state['poses']:
                    _pose(state,state['neutral']);_pose(state,pose['drivers'])
                    active = pose['id'] in entries
                    weights = {key:cmds.getAttr(item['weight']) for key,item in entries.items()}
                    if any(abs(value-(1. if key==pose['id'] else 0.))>1e-6 for key,value in weights.items()):
                        raise RuntimeError('Authored driver centers do not select their intended corrective independently')
                    if active:
                        error = _error(_points(state['path']),_points(pose['path']))
                        if error > position_tolerance_cm:
                            raise RuntimeError('Posed sculpt validation failed for '+pose['id']+': '+str(error))
                        samples.append({'id':pose['id'],'max_position_error_cm':error})
            finally:
                _restore_channels(original_channels)
                cmds.currentTime(current_time,edit=True)
                cmds.select(selection,replace=True) if selection else cmds.select(clear=True)
                cmds.autoKeyframe(state=auto_key)
            after = _state(state['library'],library_attribute,contract_attribute)
            if after['protected'] != state['protected']:
                raise RuntimeError('Corrective build changed protected rig, skin, sculpt or source identity data')
    except Exception as exc:
        failure = exc
        if cmds.undoInfo(query=True,undoName=True) != chunk:
            raise RuntimeError('Corrective build failed; its undo transaction is unavailable: '+str(exc)) from exc
        cmds.undo()
        restored = _state(library_node,library_attribute,contract_attribute)
        if restored['context_fingerprint'] != expected_context_fingerprint:
            raise RuntimeError('Corrective build rollback could not verify the exact prior state: '+str(exc)) from exc
    if failure:
        raise RuntimeError('Corrective build failed; the previous state was restored: '+str(failure)) from failure
    return {'ok':True,'library_node':state['library'],'manifest':manifest,'active_pose_ids':list(entries),
        'native_pose_samples':samples,'neutral_position_error_cm':neutral_error,
        'protected_sources_unchanged':True,'restored_context':True,'next_context_fingerprint':after['context_fingerprint'],
        'seconds':time.perf_counter()-started,'scope':'Native sculpt inversion and editable multi-driver linear SDK basis; no scene saved or artistic-quality qualification.'}


def inspect_corrective_library(library_node, library_attribute='poseLibrary', contract_attribute='buildContract'):
    state = _state(library_node,library_attribute,contract_attribute)
    manifest = state['manifest']; entries = manifest.get('poses') or {}
    return {'ok':bool(state['owned'] and set(entries)=={pose['id'] for pose in state['data']['poses']}
        and manifest.get('deformer') in (cmds.listHistory(state['mesh']) or [])),
        'read_only':True,'library_node':state['library'],
        'active_pose_ids':[pose['id'] for pose in state['data']['poses']],
        'built_pose_ids':list(entries),'build_present':bool(state['owned']),
        'disabled_pose_ids':list(state['disabled']),'deformer':manifest.get('deformer'),
        'current_weights':{key:cmds.getAttr(row['weight']) for key,row in entries.items()},
        'context_fingerprint':state['context_fingerprint'],'generated_node_count':len(state['owned']),
        'scope':'Independent ownership/history/current-weight readback. Does not pose the rig or prove artistic deformation quality.'}
