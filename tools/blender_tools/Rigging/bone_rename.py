"""Reviewed native bone renames with relationship audits and bounded recovery.

Blender's Bone.name setter owns propagation to native groups, animation paths
and bone references. Two-phase renames avoid swapping physical bone identities.
No operators, editor-mode changes, topology edits or weight writes are needed.
"""
from __future__ import annotations

import array
import copy
import hashlib
import json
import math
import os
import uuid
from collections import OrderedDict

_CHECKPOINTS = OrderedDict()


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _rig(armature_name):
    import bpy
    rig = bpy.data.objects.get(armature_name) if armature_name else bpy.context.active_object
    if rig is None or rig.type != 'ARMATURE':
        raise ValueError('Choose one exact armature object or make it active')
    if bpy.context.mode not in {'OBJECT', 'POSE'} or rig.mode == 'EDIT':
        raise ValueError('Finish Edit Mode before previewing a bone rename')
    if rig.library or rig.data.library or rig.override_library or rig.data.override_library:
        raise ValueError('Linked/overridden rigs need their library-aware naming workflow')
    if rig.data.users != 1:
        raise ValueError('Make armature data single-user before renaming only this rig')
    if len(rig.data.bones) > 2048:
        raise ValueError('This rig exceeds the bounded 2,048-bone rename audit')
    return rig


def _identity(value):
    return str(getattr(value, 'session_uid', value.as_pointer()))


def _all_ids():
    import bpy
    seen = set()
    for prop in bpy.data.bl_rna.properties:
        if prop.type != 'COLLECTION':
            continue
        for item in getattr(bpy.data, prop.identifier):
            for value in (item, getattr(item, 'node_tree', None)):
                if value is None or value.as_pointer() in seen:
                    continue
                seen.add(value.as_pointer())
                if len(seen) > 8192:
                    raise ValueError('The file exceeds the bounded 8,192-ID relationship audit')
                yield value


def _curves(action):
    legacy = getattr(action, 'fcurves', None)
    if legacy is not None:
        yield from legacy
        return
    for layer in action.layers:
        for strip in layer.strips:
            for bag in getattr(strip, 'channelbags', ()):
                yield from bag.fcurves


def _action_ids(rig):
    result = set()
    data = rig.animation_data
    actions = [data.action] if data and data.action else []
    if data:
        actions.extend(strip.action for track in data.nla_tracks for strip in track.strips if strip.action)
    for owner in [rig, *rig.pose.bones]:
        actions.extend(c.action for c in owner.constraints if c.type == 'ACTION' and c.action)
    for action in actions:
        if action.users - int(action.use_fake_user) > 1 or len(getattr(action, 'slots', ())) > 1:
            raise ValueError('Shared or multi-slot Actions need an explicit owner-scoped animation rename')
        result.add(action.as_pointer())
    return result


def _curve_signature(curve):
    from blender_tools.development_context import _properties
    digest = hashlib.sha256()
    for attr, width in [('co', 2), ('handle_left', 2), ('handle_right', 2)]:
        values = array.array('f', [0]) * (len(curve.keyframe_points) * width)
        curve.keyframe_points.foreach_get(attr, values); digest.update(values.tobytes())
    values = array.array('f', [0]) * (len(curve.sampled_points) * 2)
    curve.sampled_points.foreach_get('co', values); digest.update(values.tobytes())
    for point in curve.keyframe_points:
        digest.update(repr((point.interpolation, point.easing, point.handle_left_type,
                            point.handle_right_type, point.type)).encode())
    return {'index': curve.array_index, 'keys': digest.hexdigest(), 'mute': curve.mute,
            'extrapolation': curve.extrapolation, 'modifiers': [_properties(m) for m in curve.modifiers]}


def _bindings(rig):
    import bpy
    action_ids = _action_ids(rig)
    result = {}
    curves = keys = 0
    def field(value, attr, kind, affected=True):
        result[str(value.as_pointer()) + ':' + attr] = {'value': getattr(value, attr), 'kind':kind, 'affected':affected}
    for action in bpy.data.actions:
        for curve in _curves(action):
            curves += 1; keys += len(curve.keyframe_points) + len(curve.sampled_points)
            if curves > 20000 or keys > 2000000:
                raise ValueError('Narrow the file before auditing more than 20,000 curves / 2,000,000 keys')
            field(curve, 'data_path', 'path', action.as_pointer() in action_ids)
            result[str(curve.as_pointer()) + ':data_path']['curve'] = _curve_signature(curve)
            if curve.group:
                field(curve.group, 'name', 'name', action.as_pointer() in action_ids)
    constraints = 0
    for obj in bpy.data.objects:
        if obj.parent == rig and obj.parent_type == 'BONE':
            field(obj, 'parent_bone', 'name')
        for owner in [obj, *(obj.pose.bones if obj.type == 'ARMATURE' else ())]:
            for constraint in owner.constraints:
                constraints += 1
                if constraints > 20000:
                    raise ValueError('The file exceeds the bounded 20,000-constraint relationship audit')
                if getattr(constraint, 'target', None) == rig and hasattr(constraint, 'subtarget'):
                    field(constraint, 'subtarget', 'name')
                if getattr(constraint, 'pole_target', None) == rig:
                    field(constraint, 'pole_subtarget', 'name')
                if constraint.type == 'ARMATURE':
                    for target in constraint.targets:
                        if target.target == rig:
                            field(target, 'subtarget', 'name')
    for owner in _all_ids():
        data = getattr(owner, 'animation_data', None)
        if not data:
            continue
        for curve in data.drivers:
            curves += 1
            if curves > 20000:
                raise ValueError('The file exceeds the bounded animation/driver curve audit')
            field(curve, 'data_path', 'path', owner == rig or owner == rig.data)
            result[str(curve.as_pointer()) + ':data_path']['driver'] = {
                'expression':curve.driver.expression, 'type':curve.driver.type,
                'is_valid':curve.driver.is_valid, 'mute':curve.mute,
                'variables':[(v.name, v.type) for v in curve.driver.variables]}
            for variable in curve.driver.variables:
                for target in variable.targets:
                    if target.id == rig or target.id == rig.data:
                        field(target, 'data_path', 'path')
                        field(target, 'bone_target', 'name')
    return result


def _meshes(rig):
    import bpy
    if len(bpy.data.objects) > 4096:
        raise ValueError('The file exceeds the bounded 4,096-object rig relationship audit')
    result = []
    for obj in bpy.data.objects:
        if obj.type != 'MESH':
            continue
        deformers = [m for m in obj.modifiers if m.type == 'ARMATURE' and m.object]
        if not any(m.object == rig for m in deformers):
            continue
        if any(m.object != rig for m in deformers) or obj.data.users != 1:
            raise ValueError('Shared mesh data or multiple rig deformers need an explicit multi-rig rename')
        if obj.library or obj.override_library or obj.data.library or obj.data.override_library:
            raise ValueError('A deformed mesh belongs to a linked/overridden library')
        result.append(obj)
    if len(result) > 64 or sum(len(o.data.vertices) for o in result) > 500000:
        raise ValueError('Narrow the rig before auditing more than 64 meshes / 500,000 base vertices')
    return result


def _snapshot(rig, meshes):
    import bpy
    from blender_tools.development_context import _mesh_signature
    bpy.context.view_layer.update()
    state = {'pid':os.getpid(), 'file':bpy.data.filepath, 'rig':_identity(rig), 'data':_identity(rig.data),
             'matrix':[list(row) for row in rig.matrix_world], 'bones':{}, 'meshes':{}, 'bindings':_bindings(rig),
             'frame':[bpy.context.scene.frame_current, bpy.context.scene.frame_subframe], 'mode':bpy.context.mode,
             'selected':sorted(_identity(o) for o in bpy.context.selected_objects),
             'active':_identity(bpy.context.active_object) if bpy.context.active_object else None}
    for bone in rig.data.bones:
        pose_bone = rig.pose.bones[bone.name]
        state['bones'][str(bone.as_pointer())] = {'name':bone.name, 'parent':str(bone.parent.as_pointer()) if bone.parent else None,
            'rest':[list(row) for row in bone.matrix_local], 'pose':[list(row) for row in pose_bone.matrix_basis],
            'selected':bool(getattr(pose_bone, 'select', getattr(bone, 'select', False))), 'use_deform':bone.use_deform}
    assignments = 0
    for obj in meshes:
        digest = hashlib.sha256(); block = array.array('d')
        for vertex in obj.data.vertices:
            for group in vertex.groups:
                assignments += 1
                if assignments > 2000000:
                    raise ValueError('Narrow the rig before auditing more than 2,000,000 weight assignments')
                block.extend((vertex.index, group.group, group.weight))
                if len(block) >= 12288:
                    digest.update(block.tobytes()); block = array.array('d')
        digest.update(block.tobytes())
        state['meshes'][_identity(obj)] = {'data':_identity(obj.data), 'base':_mesh_signature(obj.data),
            'groups':[(g.index, g.name, g.lock_weight) for g in obj.vertex_groups], 'weights':digest.hexdigest(),
            'matrix':[list(row) for row in obj.matrix_world]}
    return state


def _evaluated(meshes):
    import bpy
    bpy.context.view_layer.update()
    graph = bpy.context.evaluated_depsgraph_get()
    result = {}; count = 0
    for obj in meshes:
        evaluated = obj.evaluated_get(graph); count += len(evaluated.data.vertices)
        if count > 1000000:
            raise ValueError('Evaluated rig geometry exceeds the 1,000,000-vertex audit')
        values = array.array('f', [0]) * (3 * len(evaluated.data.vertices))
        evaluated.data.vertices.foreach_get('co', values)
        matrix = [v for row in evaluated.matrix_world for v in row]
        if any(not math.isfinite(v) for v in values) or any(not math.isfinite(v) for v in matrix):
            raise ValueError('Evaluated geometry contains non-finite coordinates')
        result[_identity(obj)] = (values, matrix)
    return result


def _mapping(rig, mode, name_map, bone_names, strip_digits, selected_only):
    import bpy
    if type(strip_digits) is not bool or type(selected_only) is not bool:
        raise ValueError('strip_digits and selected_only must be Boolean')
    if mode == 'flip_sides':
        if name_map is not None:
            raise ValueError('Use explicit mode for a name_map')
        if selected_only:
            if bone_names is not None:
                raise ValueError('Use selected_only or an explicit bone_names list, not both')
            bone_names = [bone.name for bone in rig.data.bones if bool(getattr(rig.pose.bones[bone.name], 'select', getattr(bone, 'select', False)))]
        names = list(rig.data.bones.keys()) if bone_names is None else bone_names
        if (not isinstance(names, (list, tuple)) or any(not isinstance(n,str) for n in names)
                or len(names) != len(set(names))):
            raise ValueError('bone_names must contain unique exact names')
        if any(not isinstance(n, str) or n not in rig.data.bones for n in names):
            raise ValueError('Every scoped bone must exist in this armature')
        mapping = {n:bpy.utils.flip_name(n, strip_digits=strip_digits) for n in names}
    elif mode == 'explicit':
        if selected_only or bone_names is not None or not isinstance(name_map, dict) or not name_map:
            raise ValueError('Explicit mode requires name_map and no bone_names')
        mapping = dict(name_map)
    else:
        raise ValueError('mode must be flip_sides or explicit')
    if len(mapping) > 2048 or any(not isinstance(k, str) or k not in rig.data.bones for k in mapping):
        raise ValueError('Map at most 2,048 exact existing bones')
    if any(not isinstance(v, str) or not v or '\x00' in v or len(v.encode('utf-8')) > 63 for v in mapping.values()):
        raise ValueError('Bone names must be nonempty, NUL-free and at most 63 UTF-8 bytes')
    mapping = {k:v for k,v in mapping.items() if k != v}
    if not mapping or len(set(mapping.values())) != len(mapping):
        raise ValueError('The requested mapping must change names without duplicate destinations')
    if (set(mapping.values()) & set(rig.data.bones.keys())) - mapping.keys():
        raise ValueError('A destination bone already exists outside the rename scope')
    return mapping


def _prepare(armature_name, mode, name_map, bone_names, strip_digits, selected_only=False):
    rig = _rig(armature_name); mapping = _mapping(rig, mode, name_map, bone_names, strip_digits, selected_only)
    meshes = _meshes(rig)
    for obj in meshes:
        if (set(mapping.values()) & set(obj.vertex_groups.keys())) - mapping.keys():
            raise ValueError('A destination vertex group already exists outside the rename scope: ' + obj.name)
    state = _snapshot(rig, meshes)
    fingerprint = _digest({'state':state, 'mapping':mapping})
    report = {'ok':True, 'read_only':True, 'armature_name':rig.name, 'changes':mapping,
              'affected_meshes':[obj.name for obj in meshes], 'context_fingerprint':fingerprint,
              'validation_scope':'Native names, groups, weights, base mesh, rest/pose channels, action keys/paths, driver targets and constraint/bone-parent references. Apply also compares evaluated mesh deformation at the current frame.',
              'limitations':['Custom string metadata and external files are not rewritten.',
                             'Current-frame deformation inspection does not qualify every production pose.']}
    return report, rig, meshes, state


def preview_bone_rename(armature_name='', mode='flip_sides', name_map=None, bone_names=None, strip_digits=False, selected_only=False):
    """Preview explicit or native left/right bone names without changing the rig."""
    return _prepare(armature_name, mode, name_map, bone_names, strip_digits, selected_only)[0]


def inspect_bones(armature_name=''):
    """Read actual bone names and a complete bounded native rig fingerprint."""
    rig = _rig(armature_name); meshes = _meshes(rig); state = _snapshot(rig, meshes)
    return {'ok':True, 'armature_name':rig.name, 'bone_names':sorted(rig.data.bones.keys()),
            'affected_meshes':[m.name for m in meshes], 'state_fingerprint':_digest(state)}


def _rename_rows(rows):
    prefix = 'TC_Rename_' + uuid.uuid4().hex
    for index, (bone, old, new) in enumerate(rows):
        expected = prefix + '_' + str(index); bone.name = expected
        if bone.name != expected:
            raise RuntimeError('Temporary native bone name collided')
    for bone, old, new in rows:
        bone.name = new
        if bone.name != new:
            raise RuntimeError('Blender could not assign the exact requested bone name')


def _expected(state, mapping):
    import bpy
    result = copy.deepcopy(state)
    for bone in result['bones'].values():
        bone['name'] = mapping.get(bone['name'], bone['name'])
    for mesh in result['meshes'].values():
        mesh['groups'] = [(i, mapping.get(name, name), locked) for i,name,locked in mesh['groups']]
    # Replace each complete escaped RNA token once, avoiding cascades in swaps.
    import re
    tokens = {}
    for old,new in mapping.items():
        for collection in ('pose.bones', 'bones'):
            tokens[collection + '["' + bpy.utils.escape_identifier(old) + '"]'] = collection + '["' + bpy.utils.escape_identifier(new) + '"]'
    pattern = re.compile('|'.join(re.escape(t) for t in sorted(tokens, key=len, reverse=True)))
    for binding in result['bindings'].values():
        if binding['affected']:
            value = binding['value']
            binding['value'] = mapping.get(value, value) if binding['kind']=='name' else pattern.sub(lambda m:tokens[m.group(0)], value)
    return result


def _check_deformation(before, after):
    if before.keys() != after.keys():
        raise RuntimeError('Deformed mesh ownership changed during rename')
    worst = 0.0
    for key,(values,matrix) in before.items():
        current,current_matrix = after[key]
        if len(values) != len(current):
            raise RuntimeError('Evaluated mesh topology changed during rename')
        worst = max(worst, max((abs(a-b) for a,b in zip(values,current)), default=0),
                    max(abs(a-b) for a,b in zip(matrix,current_matrix)))
    if worst > 1e-5:
        raise RuntimeError('Evaluated mesh deformation changed during rename')
    return worst


def _checkpoint_fingerprint(state):
    """Navigation and current posing do not invalidate a name-only undo.

    Structural/weight/animation/reference edits still require a new preview.
    The inverse transaction audits and preserves the current pose and context.
    """
    state = copy.deepcopy(state)
    for field in ('frame', 'mode', 'selected', 'active', 'matrix'):
        state.pop(field, None)
    for bone in state['bones'].values():
        bone.pop('pose', None); bone.pop('selected', None)
    for mesh in state['meshes'].values():
        mesh.pop('matrix', None)
    return _digest(state)


def rename_bones(expected_context_fingerprint, armature_name='', mode='flip_sides', name_map=None, bone_names=None, strip_digits=False, selected_only=False):
    """Apply a matching preview, audit native propagation and retain a bounded undo checkpoint."""
    report, rig, meshes, before = _prepare(armature_name, mode, name_map, bone_names, strip_digits, selected_only)
    if not expected_context_fingerprint or expected_context_fingerprint != report['context_fingerprint']:
        raise ValueError('Rig, weights, animation, relationships or requested names changed after preview')
    mapping = report['changes']; rows = [(rig.data.bones[old],old,new) for old,new in mapping.items()]
    evaluated = _evaluated(meshes)
    try:
        _rename_rows(rows)
        after = _snapshot(rig, meshes)
        expected = _expected(before, mapping)
        if after != expected:
            fields = [key for key in before if after[key] != expected[key]]
            raise RuntimeError('Native rename failed preservation audit: ' + ', '.join(fields))
        error = _check_deformation(evaluated, _evaluated(meshes))
    except Exception as failure:
        try:
            _rename_rows([(bone,bone.name,old) for bone,old,new in rows])
            if _snapshot(rig, meshes) != before:
                raise RuntimeError('Exact rig/relationship rollback did not match its baseline')
            _check_deformation(evaluated, _evaluated(meshes))
        except Exception as recovery:
            raise RuntimeError('Bone rename failed and rollback could not be verified: ' + str(recovery)) from failure
        raise
    token = uuid.uuid4().hex
    _CHECKPOINTS[token] = {'armature_name':rig.name, 'after':_checkpoint_fingerprint(after),
                           'before': _checkpoint_fingerprint(before),
                           'inverse':{new:old for old,new in mapping.items()}}
    while len(_CHECKPOINTS) > 16:
        _CHECKPOINTS.popitem(last=False)
    return {**report, 'read_only':False, 'applied':True, 'checkpoint_id':token,
            'max_current_frame_deformation_error':error, 'preservation_audit_passed':True}


def undo_bone_rename(checkpoint_id):
    """Revert one retained rename only if no captured rig state has changed."""
    checkpoint = _CHECKPOINTS.get(checkpoint_id)
    if checkpoint is None:
        raise ValueError('Rename checkpoint is unavailable; checkpoints are limited to this host process and the last 16 edits')
    rig = _rig(checkpoint['armature_name'])
    if _checkpoint_fingerprint(_snapshot(rig, _meshes(rig))) != checkpoint['after']:
        raise ValueError('Rig state changed after the checkpoint; preview a new explicit inverse rename')
    preview = preview_bone_rename(rig.name, mode='explicit', name_map=checkpoint['inverse'])
    from blender_tools.undo_readback import remember_undo
    remember_undo("bones", checkpoint_id, rig.name, checkpoint["before"])
    result = rename_bones(preview['context_fingerprint'], rig.name, mode='explicit', name_map=checkpoint['inverse'])
    _CHECKPOINTS.pop(checkpoint_id, None)
    return {**result, 'reverted_checkpoint_id':checkpoint_id, 'redo_checkpoint_id':result['checkpoint_id']}
