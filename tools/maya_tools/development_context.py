"""Bounded, read-only Maya evidence for the shared context/action controller.

Names are anchored in the root namespace. Reads never change selection, time,
namespace, reference state, import preferences or undo history.
"""
from __future__ import annotations

import hashlib
import json
import math
import os


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


def _plain(value):
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError('Non-finite Maya attribute value')
        return value
    if isinstance(value, str):
        if len(value) > 8192:
            raise ValueError('Attribute text exceeds the bounded context limit')
        return value
    if isinstance(value, (tuple, list)) and len(value) <= 64:
        return [_plain(item) for item in value]
    raise ValueError('Attribute value needs a focused native inspection')


def _identity(cmds, node):
    uuids = cmds.ls(node, uuid=True) or []
    if len(uuids) != 1:
        raise ValueError('Node has no unique native UUID: ' + node)
    result = {'name': node, 'uid': uuids[0]}
    if cmds.referenceQuery(node, isNodeReferenced=True):
        result['reference'] = cmds.referenceQuery(node, referenceNode=True)
        result['reference_file'] = cmds.referenceQuery(node, filename=True)
    return result


def _selection_context(cmds):
    """Capture component ownership without expanding arbitrarily large ranges."""
    import maya.api.OpenMaya as om
    active = om.MGlobal.getActiveSelectionList()
    if active.length() > 64:
        raise ValueError('Selection exceeds 64 entries; use a focused selection or exact targets')
    entries = []
    kinds = {om.MFn.kMeshVertComponent:'vertex', om.MFn.kMeshEdgeComponent:'edge',
             om.MFn.kMeshPolygonComponent:'face', om.MFn.kCurveCVComponent:'curve_cv'}
    for index in range(active.length()):
        try:
            path, component = active.getComponent(index)
        except (RuntimeError, TypeError):
            node = om.MFnDependencyNode(active.getDependNode(index)).name()
            matches = cmds.ls(':' + node.lstrip(':'), long=True) or []
            if len(matches) != 1:
                raise ValueError('Selected node is ambiguous: ' + node)
            entries.append({'owner':_identity(cmds, matches[0]), 'kind':'node'})
            continue
        shape = path.fullPathName()
        owner_path = om.MDagPath(path)
        if owner_path.node().hasFn(om.MFn.kShape):
            owner_path.pop()
        owner = _identity(cmds, owner_path.fullPathName())
        if component.isNull():
            entries.append({'owner':owner, 'kind':'node'})
            continue
        kind = kinds.get(component.apiType())
        if kind is None:
            raise ValueError('Selected component type needs focused native inspection: ' + shape)
        function = om.MFnSingleIndexedComponent(component)
        complete = function.isComplete
        if complete:
            # Resolve complete components against current topology before
            # allocating indices or claiming completeness.
            if kind == 'curve_cv':
                count = om.MFnNurbsCurve(path).numCVs
            else:
                mesh = om.MFnMesh(path)
                count = {'vertex':mesh.numVertices, 'edge':mesh.numEdges, 'face':mesh.numPolygons}[kind]
        else:
            count = function.elementCount
        if count > 4096:
            raise ValueError('Selected component scope exceeds 4096 elements; narrow it before planning')
        indices = list(range(count)) if complete else list(function.getElements())
        entries.append({'owner':owner, 'shape':shape, 'kind':kind,
                        'indices':indices, 'count':len(indices), 'complete':True, 'entire_component':bool(complete)})
    return {'entries':entries, 'complete':True,
            'scope':'Exact active node/component identities and indices; no component conversion, selection change or mesh evaluation.'}


def _node(cmds, node):
    row = {'identity': _identity(cmds, node), 'type': cmds.nodeType(node), 'attributes': {}}
    # User-authored strings include rig mappings and library metadata. Do not
    # evaluate them as code or follow instructions embedded in their contents.
    attributes = list(dict.fromkeys((cmds.listAttr(node, keyable=True) or []) +
                                   (cmds.listAttr(node, userDefined=True) or [])))
    if len(attributes) > 128:
        raise ValueError('Node has more than 128 authored attributes; narrow the inspection')
    skipped = []
    for attribute in attributes:
        plug = node + '.' + attribute
        kind = cmds.getAttr(plug, type=True)
        if kind not in {'double', 'float', 'long', 'short', 'byte', 'bool', 'enum', 'string',
                        'doubleLinear', 'doubleAngle', 'double2', 'double3', 'float2', 'float3'}:
            skipped.append({'name': attribute, 'type': kind})
            continue
        row['attributes'][attribute] = {'type': kind, 'value': _plain(cmds.getAttr(plug)),
                                       'locked': bool(cmds.getAttr(plug, lock=True))}
    row['unsupported_attributes'] = skipped
    row['attributes_complete'] = not skipped
    connections = cmds.listConnections(node, source=True, destination=True, plugs=True, connections=True) or []
    if len(connections) > 512:
        raise ValueError('Node has more than 256 connections; narrow the inspection')
    row['connections'] = sorted([connections[i:i + 2] for i in range(0, len(connections), 2)])
    if cmds.objectType(node, isAType='transform'):
        row['matrix_world'] = cmds.xform(node, query=True, matrix=True, worldSpace=True)
        row['parent'] = cmds.listRelatives(node, parent=True, fullPath=True) or []
        joints = cmds.listRelatives(node, allDescendents=True, type='joint', fullPath=True) or []
        if len(joints) > 256:
            raise ValueError('Hierarchy exceeds 256 joints; inspect a focused subtree')
        row['joint_hierarchy'] = [{'identity': _identity(cmds, joint),
            'parent': cmds.listRelatives(joint, parent=True, fullPath=True) or [],
            'matrix_world': cmds.xform(joint, query=True, matrix=True, worldSpace=True)}
            for joint in sorted(joints)]
    curves = sorted(set(cmds.listConnections(node, source=True, destination=False, type='animCurve') or []))
    if len(curves) > 128:
        raise ValueError('Too many incoming animation curves for bounded node context')
    animation = []
    total_keys = 0
    for curve in curves:
        count = cmds.keyframe(curve, query=True, keyframeCount=True) or 0
        total_keys += count
        if total_keys > 50000:
            raise ValueError('Node animation exceeds 50,000 keys; narrow the inspection')
        animation.append({'identity': _identity(cmds, curve), 'key_count': count,
            'times': cmds.keyframe(curve, query=True, timeChange=True) or [],
            'values': cmds.keyframe(curve, query=True, valueChange=True) or []})
    row['animation'] = {'curves': [{'identity': curve['identity'], 'key_count': curve['key_count']}
                                   for curve in animation], 'key_values_fingerprint': _digest(animation),
                        'scope': 'Direct incoming curve times and values; excludes tangents, layers and driven evaluation.'}
    return row


def collect_development_context(targets=None, max_objects=8, max_chars=14000,
                                allow_missing=False, material_targets=None, candidate_targets=None):
    """Inspect explicit native nodes or the selection without scene changes."""
    import maya.cmds as cmds
    limit = max(1, min(int(max_objects), 16))
    budget = max(2000, min(int(max_chars), 48000))
    materials = list(dict.fromkeys(material_targets or []))
    try:
        selection = _selection_context(cmds)
    except (RuntimeError, TypeError, ValueError) as exc:
        return {'ok':False, 'safe_to_bind':False, 'error':str(exc)}
    names = list(dict.fromkeys(targets or ([] if materials else [entry['owner']['name'] for entry in selection['entries']])))
    hints=[] if candidate_targets is None else candidate_targets;resolved=[];unmatched=[];ambiguous=[]
    if (not isinstance(hints,(list,tuple)) or len(hints)>16
            or any(not isinstance(name,str) or not name.strip() or len(name)>1024 for name in hints)):
        return {'ok':False,'safe_to_bind':False,'error':'Use up to sixteen literal candidate node names'}
    for name in dict.fromkeys(hints):
        if any(token in name for token in ('*','?','[','.')):
            unmatched.append(name);continue
        absolute=name if name.startswith(('|',':')) else ':'+name
        matches=cmds.ls(absolute,long=True) or []
        if len(matches)==1:
            resolved.append(matches[0])
            if name not in names and matches[0] not in names:names.append(matches[0])
        elif matches:ambiguous.append(name)
        else:unmatched.append(name)
    if not names and not materials:
        return {'ok': False, 'safe_to_bind': False, 'error': 'Select a Maya node or provide an exact target.'}
    if len(names) + len(materials) > limit:
        return {'ok': False, 'safe_to_bind': False, 'error': 'Select fewer Maya nodes or name focused targets.'}
    result = {'ok': True, 'safe_to_bind': True, 'read_only': True, 'host': 'maya',
        'schema': 'tech_connector.dcc_development_context.v1',
        'scene_identity': {'pid': os.getpid(), 'file': cmds.file(query=True, sceneName=True) or '',
            'version': cmds.about(version=True),
            'namespace': cmds.namespaceInfo(currentNamespace=True, absoluteName=True),
            'frame': cmds.currentTime(query=True), 'linear_unit': cmds.currentUnit(query=True, linear=True),
            'angular_unit': cmds.currentUnit(query=True, angle=True)},
        'target_names': [], 'material_names': [], 'objects': [], 'materials': [], 'node_graphs': [],
        'fingerprints': {'selection':_digest(selection)}, 'selection':selection,
        'errors': [], 'missing_targets': [], 'missing_materials': [],
        'allow_missing': bool(allow_missing), 'truncated': False,
        'fingerprint_scope': 'Active node/component selection identities and indices; named node UUID/reference, authored supported attribute values/locks, connections, '
            'current transform and descendant joint transforms, direct incoming animation times/values. '
            'Excludes mesh topology, skin weights, tangent shape, layered animation, full reference edits and evaluated deformation.'}
    if hints:
        result['candidate_resolution']={'resolved_objects':resolved,'unmatched_hints':unmatched,'ambiguous_hints':ambiguous,
            'scope':'Read-only root-namespace exact node-name hints. Ambiguous/unmatched strings are not missing-target evidence or permission to create/edit anything.'}
    for material, requested in [(False, name) for name in names] + [(True, name) for name in materials]:
        prefix = 'material' if material else 'object'
        try:
            if not isinstance(requested, str) or not requested.strip() or any(token in requested for token in ('*', '?', '[')):
                raise ValueError('Use an exact node name, not a wildcard or component selection')
            absolute = requested if requested.startswith(('|', ':')) else ':' + requested
            matches = cmds.ls(absolute, long=True) or []
            if not matches and allow_missing:
                result['missing_materials' if material else 'missing_targets'].append(requested)
                result['material_names' if material else 'target_names'].append(requested)
                result['fingerprints'][prefix + ':' + requested] = 'absent'
                continue
            if len(matches) != 1:
                raise ValueError('Expected exactly one Maya node: ' + requested)
            node = matches[0]
            if node in result['material_names' if material else 'target_names']:continue
            row = _node(cmds, node)
            result['materials' if material else 'objects'].append(row)
            result['material_names' if material else 'target_names'].append(node)
            result['fingerprints'][prefix + ':' + node] = _digest(row)
        except Exception as exc:
            result['errors'].append(str(exc)[:400])
    if result['errors']:
        result.update(ok=False, safe_to_bind=False)
    if len(json.dumps(result, allow_nan=False)) > budget:
        return {'ok': False, 'safe_to_bind': False, 'truncated': True,
                'error': 'Maya node details exceed the context budget; narrow the targets.'}
    return result
