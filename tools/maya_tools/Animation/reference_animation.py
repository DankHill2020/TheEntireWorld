"""Scoped animation-FBX merge onto an existing referenced joint hierarchy.

The FBX plug-in runs on a disposable namespaced import while undo recording is
suspended without flushing. Only verified native curve edits touch the rig.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import uuid

from maya_tools.scene_identity import snapshot_scene_nodes

CHANNELS = tuple(prefix + axis for prefix in ('translate', 'rotate', 'scale') for axis in 'XYZ')
MAX_JOINTS = 256
MAX_KEYS = 50000


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False, separators=(',', ':')).encode()).hexdigest()


def _file(path):
    path = Path(str(path)).expanduser().resolve()
    if path.suffix.lower() != '.fbx' or not path.is_file() or not 0 < path.stat().st_size <= 64 * 1024**2:
        raise ValueError('Choose an existing animation FBX no larger than 64 MiB')
    with path.open('rb') as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024**2), b''):
            digest.update(block)
    return path, digest.hexdigest()


def _plug(name):
    import maya.api.OpenMaya as om
    selected = om.MSelectionList()
    selected.add(name)
    return selected.getPlug(0)


def curve_data(fn):
    import maya.api.OpenMaya as om
    import maya.api.OpenMayaAnim as oma
    if not fn.isTimeInput or fn.animCurveType not in (oma.MFnAnimCurve.kAnimCurveTA,
            oma.MFnAnimCurve.kAnimCurveTL, oma.MFnAnimCurve.kAnimCurveTU):
        raise ValueError('Only direct time-based angular, linear and unitless transform curves are supported')
    if fn.numKeys > MAX_KEYS:
        raise ValueError('The animation key budget was exceeded')
    keys = [{'time':fn.input(i).asUnits(om.MTime.kSeconds), 'value':fn.value(i),
        'in_type':fn.inTangentType(i), 'out_type':fn.outTangentType(i),
        'in_xy':list(fn.getTangentXY(i, True)), 'out_xy':list(fn.getTangentXY(i, False)),
        'tangent_lock':fn.tangentsLocked(i), 'weight_lock':fn.weightsLocked(i),
        'breakdown':fn.isBreakdown(i)} for i in range(fn.numKeys)]
    samples = [key['time'] for key in keys]
    samples += [(a['time']+b['time'])/2 for a,b in zip(keys,keys[1:])]
    result = {'type':fn.animCurveType,'weighted':fn.isWeighted,
        'pre':fn.preInfinityType,'post':fn.postInfinityType,'keys':keys,
        'samples':[[time,fn.evaluate(om.MTime(time,om.MTime.kSeconds))] for time in samples]}
    _digest(result)  # Refuse non-finite native data before copying any keys.
    return result


def curves_equal(actual, expected):
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(curves_equal(actual[k],v) for k,v in expected.items())
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(curves_equal(a,b) for a,b in zip(actual,expected))
    if type(expected) is float:
        return math.isclose(actual, expected, rel_tol=1e-8, abs_tol=1e-9)
    return actual == expected


def _joint_key(cmds, joint):
    parts = []
    while joint:
        if cmds.nodeType(joint) == 'joint':
            parts.append(joint.rsplit('|',1)[-1].rsplit(':',1)[-1])
        parents = cmds.listRelatives(joint, parent=True, fullPath=True) or []
        joint = parents[0] if parents else None
    return '/'.join(reversed(parts))


def _target(namespace):
    import maya.cmds as cmds
    if namespace:
        namespace = ':' + str(namespace).strip(':')
        if not cmds.namespace(exists=namespace):
            raise ValueError('The exact target namespace does not exist')
        candidates = cmds.ls(namespace + ':*', type='joint', long=True) or []
        refs = {cmds.referenceQuery(node, referenceNode=True) for node in candidates
                if cmds.referenceQuery(node,isNodeReferenced=True)}
    else:
        selected = cmds.ls(sl=True,long=True,objectsOnly=True) or []
        refs = {cmds.referenceQuery(node,referenceNode=True) for node in selected
                if cmds.referenceQuery(node,isNodeReferenced=True)}
        if len(refs) != 1 or any(not cmds.referenceQuery(node,isNodeReferenced=True) for node in selected):
            raise ValueError('Select nodes from one referenced character or supply its exact namespace')
        namespace = cmds.referenceQuery(next(iter(refs)), namespace=True)
        namespace = ':' + namespace.strip(':')
    if len(refs) != 1:
        raise ValueError('The namespace must identify exactly one referenced character')
    ref = next(iter(refs))
    joints = [node for node in cmds.ls(namespace+':*',type='joint',long=True) or []
              if cmds.referenceQuery(node,isNodeReferenced=True) and cmds.referenceQuery(node,referenceNode=True)==ref]
    if not 1 <= len(joints) <= MAX_JOINTS:
        raise ValueError('Choose a referenced hierarchy with 1-256 joints')
    mapping = {}
    for joint in sorted(joints):
        key = _joint_key(cmds,joint)
        if key in mapping:
            raise ValueError('Joint hierarchy names are ambiguous; choose an unambiguous mapping')
        mapping[key] = joint
    return namespace, ref, mapping


def _channel(name):
    import maya.cmds as cmds
    import maya.api.OpenMaya as om
    import maya.api.OpenMayaAnim as oma
    plug = _plug(name)
    inputs = plug.connectedTo(True,False)
    result = {'locked':cmds.getAttr(name,lock=True)}
    if not inputs:
        result['static'] = cmds.getAttr(name)
    elif len(inputs)==1 and inputs[0].node().hasFn(om.MFn.kAnimCurve):
        fn = oma.MFnAnimCurve(inputs[0].node())
        result['curve'] = curve_data(fn)
        result['curve_uuid'] = fn.uuid().asString()
        result['outputs'] = sorted(p.name() for p in fn.findPlug('output',False).connectedTo(False,True))
    else:
        result['unsupported_inputs'] = [plug.name() for plug in inputs]
    return result


def _state(filepath, namespace):
    import maya.cmds as cmds
    path, file_hash = _file(filepath)
    namespace, ref, mapping = _target(namespace)
    rows, total = [], 0
    for key,joint in mapping.items():
        channels = {attribute:_channel(joint+'.'+attribute) for attribute in CHANNELS}
        total += sum(len(value.get('curve',{}).get('keys',[])) for value in channels.values())
        if total > MAX_KEYS:
            raise ValueError('The target exceeds the 50,000-key interactive budget')
        rows.append({'key':key,'path':joint,'uuid':cmds.ls(joint,uuid=True)[0],'channels':channels,
            'rest':{a:cmds.getAttr(joint+'.'+a) for a in ('jointOrient','rotateAxis','rotateOrder','segmentScaleCompensate')}})
    source = Path(cmds.referenceQuery(ref,filename=True)).resolve()
    payload = {'filepath':str(path),'file_sha256':file_hash,'namespace':namespace,'reference':ref,
        'reference_uuid':cmds.ls(ref,uuid=True)[0],'reference_file':str(source),'joints':rows}
    return payload, _digest(payload)


def preview_reference_animation(filepath, namespace=''):
    state, fingerprint = _state(filepath,namespace)
    return {'ok':True,'read_only':True,'context_fingerprint':fingerprint,
        'filepath':state['filepath'],'namespace':state['namespace'],'reference':state['reference'],
        'joint_count':len(state['joints']),'joint_names':[row['path'] for row in state['joints']],
        'scope':'File content, exact referenced joint ownership/rest data and direct transform-curve revision. Locked, constrained, layered or shared destination channels are refused if the clip needs to edit them. No retargeting or skin edits.'}


def _import_curves(state):
    import maya.cmds as cmds
    import maya.mel as mel
    import maya.api.OpenMaya as om
    from maya_tools.Animation.bridge_import import import_fbx
    before = snapshot_scene_nodes(max_nodes=50000)
    namespace = 'TC_AnimationStage_' + uuid.uuid4().hex
    selection = om.MGlobal.getActiveSelectionList()
    current_ns = cmds.namespaceInfo(currentNamespace=True,absoluteName=True)
    relative_names = cmds.namespace(q=True,relativeNames=True)
    current_time = cmds.currentTime(q=True)
    timeline = [cmds.playbackOptions(q=True,**{name:True}) for name in ('minTime','maxTime','animationStartTime','animationEndTime')]
    units = {name:cmds.currentUnit(q=True,**{name:True}) for name in ('linear','angle','time')}
    undo = cmds.undoInfo(q=True,state=True)
    pushed = False
    cmds.undoInfo(stateWithoutFlush=False)
    try:
        if not cmds.pluginInfo('fbxmaya',q=True,loaded=True):
            cmds.loadPlugin('fbxmaya',quiet=True)
        mel.eval('FBXPushSettings;');pushed = True
        cmds.namespace(relativeNames=False);cmds.namespace(setNamespace=':')
        imported = import_fbx(state['filepath'],namespace=namespace,preserve_undo_history=True)
        source_joints = imported['joints']
        if len(source_joints)>MAX_JOINTS:
            raise ValueError('The imported clip exceeds 256 joints')
        targets = {row['key']:row for row in state['joints']}
        payload, total = {}, 0
        for joint in source_joints:
            key = _joint_key(cmds,joint)
            for attribute in CHANNELS:
                channel = _channel(joint+'.'+attribute)
                data = channel.get('curve')
                if not data or not data['keys']:
                    continue
                if key not in targets:
                    raise ValueError('An animated source joint has no exact target hierarchy: '+key)
                old = targets[key]['channels'][attribute]
                name = targets[key]['path']+'.'+attribute
                if old['locked'] or old.get('unsupported_inputs') or len(old.get('outputs',[]))>1:
                    raise ValueError('A destination channel is locked, layered, constrained or shared: '+name)
                if 'curve' in old and old['curve']['type']!=data['type']:
                    raise ValueError('Source and target animation curve types differ: '+name)
                if name in payload:
                    raise ValueError('Multiple source joints map to one destination channel: '+name)
                total += len(data['keys'])
                if total>MAX_KEYS:
                    raise ValueError('The clip exceeds 50,000 transform keys')
                payload[name] = data
        if not payload:
            raise ValueError('The FBX contains no matching direct transform animation')
        return payload
    finally:
        try:
            cmds.namespace(relativeNames=False);cmds.namespace(setNamespace=':')
            if cmds.namespace(exists=':'+namespace):
                cmds.namespace(removeNamespace=':'+namespace,deleteNamespaceContent=True)
            # Import side nodes outside the private namespace must also go.
            remaining = snapshot_scene_nodes().created_names_since(before)
            for node in remaining:
                if cmds.objExists(node):
                    cmds.delete(node)
            snapshot_scene_nodes().require_same_nodes(before)
        finally:
            restores = ([lambda:mel.eval('FBXPopSettings;')] if pushed else []) + [
                lambda:cmds.currentUnit(**units,updateAnimation=False),
                lambda:cmds.playbackOptions(**dict(zip(('minTime','maxTime','animationStartTime','animationEndTime'),timeline))),
                lambda:cmds.currentTime(current_time,edit=True), lambda:cmds.namespace(setNamespace=current_ns),
                lambda:cmds.namespace(relativeNames=relative_names), lambda:om.MGlobal.setActiveSelectionList(selection),
                lambda:cmds.undoInfo(stateWithoutFlush=undo)]
            errors = []
            for restore in restores:
                try:
                    restore()
                except Exception as exc:
                    errors.append(str(exc))
            if errors:
                raise RuntimeError('Could not restore animation import context: '+'; '.join(errors))


def _protected_state(state, changed):
    # Verify exact reference/rest data and every channel not requested by the
    # incoming clip. New curve identities are permitted only on edited plugs.
    # Project without copying large edited key arrays merely to discard them.
    return {**state,'joints':[{**joint,'channels':{
        attribute:({'locked':channel['locked']} if joint['path']+'.'+attribute in changed else channel)
        for attribute,channel in joint['channels'].items()}} for joint in state['joints']]}


def merge_reference_animation(filepath, expected_context_fingerprint, namespace=''):
    import maya.cmds as cmds
    from maya_tools.Animation.curve_command import apply_curves
    if not cmds.undoInfo(q=True,state=True):
        raise ValueError('Enable Maya undo before merging referenced animation')
    state, fingerprint = _state(filepath,namespace)
    if fingerprint!=expected_context_fingerprint:
        raise ValueError('The file, reference or animation changed after preview; preview again')
    payload = _import_curves(state)
    again, fingerprint = _state(filepath,namespace)
    if fingerprint!=expected_context_fingerprint:
        raise ValueError('FBX staging changed the source context; no target curves were edited')
    applied = False
    try:
        apply_curves(payload)
        applied = True
        after, fingerprint = _state(filepath,namespace)
        if _protected_state(after,payload)!=_protected_state(state,payload):
            raise RuntimeError('Reference/rest data or an unrequested animation channel changed')
    except Exception:
        if applied:
            cmds.undo()
        if _state(filepath,namespace)[1]!=expected_context_fingerprint:
            raise RuntimeError('Animation merge recovery did not restore the original reference revision')
        raise
    return {'ok':True,'saved':False,'namespace':state['namespace'],'updated_channels':sorted(payload),
        'undo':'Maya native Undo/Redo','audit':{'filepath':state['filepath'],'namespace':state['namespace'],
            'after_fingerprint':fingerprint,'channel_fingerprints':{name:_digest(_channel(name)['curve']) for name in payload}},
        'scope':'Matching keyed transform channels merged onto the existing reference. No scene/reference saves, skin changes, retargeting, animation-layer merging or rig-control solving.'}


def inspect_reference_animation(audit):
    if (not isinstance(audit,dict) or set(audit)!={'filepath','namespace','after_fingerprint','channel_fingerprints'}
            or not isinstance(audit['channel_fingerprints'],dict) or not 1<=len(audit['channel_fingerprints'])<=MAX_JOINTS*len(CHANNELS)):
        raise ValueError('Use the actual merge audit')
    state, fingerprint = _state(audit['filepath'],audit['namespace'])
    targets = {row['path']+'.'+name for row in state['joints'] for name in CHANNELS}
    if any(name not in targets or not isinstance(value,str) or len(value)!=64
           for name,value in audit['channel_fingerprints'].items()):
        raise ValueError('The merge audit contains invalid or unrelated channels')
    checks = {'native_reference_context_matches':fingerprint==audit['after_fingerprint'],
        'all_updated_curves_match':all(_digest(_channel(name).get('curve'))==expected
                                     for name,expected in audit['channel_fingerprints'].items())}
    return {'ok':all(checks.values()),'read_only':True,'observations':checks,'namespace':state['namespace']}
