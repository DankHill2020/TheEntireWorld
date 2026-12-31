"""Bounded native skin diagnostics for the shared read/plan/verify workflow."""
from __future__ import annotations

import hashlib
import json
import math
import os
import struct


def inspect_skinning(armature_name='', max_bones=128):
    """Read actual weights, modifier switches and bone flags without posing."""
    import bpy
    from blender_tools.development_context import _identity, _mesh_signature

    if type(max_bones) is not int or not 1 <= max_bones <= 2048:
        raise ValueError('max_bones must be an integer from 1 to 2048')
    rig = bpy.data.objects.get(armature_name) if armature_name else bpy.context.active_object
    if rig is not None and rig.type == 'MESH':
        rigs = {m.object for m in rig.modifiers if m.type == 'ARMATURE' and m.object}
        if len(rigs) != 1:
            raise ValueError('The active mesh must have exactly one armature target')
        rig = rigs.pop()
    if rig is None or rig.type != 'ARMATURE':
        raise ValueError('Choose one existing armature or an active skinned mesh')
    if rig.mode == 'EDIT' or len(rig.data.bones) > 2048:
        raise ValueError('Finish Edit Mode and focus a rig with at most 2,048 bones')
    users = bpy.data.user_map(subset={rig}).get(rig, set())
    meshes = sorted((obj for obj in users if isinstance(obj, bpy.types.Object) and obj.type == 'MESH'
        and any(m.type == 'ARMATURE' and m.object == rig for m in obj.modifiers)), key=lambda obj: obj.name_full)
    if len(meshes) > 32 or sum(len(obj.data.vertices) for obj in meshes) > 500000:
        raise ValueError('Focus the skin inspection below 32 meshes / 500,000 base vertices')
    if sum(len(obj.data.loops) for obj in meshes) > 2_000_000 or sum(len(obj.data.edges) for obj in meshes) > 1_000_000:
        raise ValueError('Focus the skin inspection below two million loops / one million edges')
    if sum(len(obj.modifiers) for obj in meshes) > 256:
        raise ValueError('Focus the skin inspection below 256 modifiers')
    if sum(len(obj.vertex_groups) for obj in meshes) > 8192:
        raise ValueError('Focus the skin inspection below 8,192 vertex groups')
    counts = {bone.name: 0 for bone in rig.data.bones}
    totals = dict.fromkeys(counts, 0.0)
    rows, revision, assignments = [], [], 0
    for obj in meshes:
        digest = hashlib.sha256()
        names = {group.index: group.name for group in obj.vertex_groups}
        groups = [{'index':g.index, 'name':g.name, 'locked':g.lock_weight} for g in obj.vertex_groups]
        unweighted = 0
        for vertex in obj.data.vertices:
            assigned = False
            for item in vertex.groups:
                assignments += 1
                if assignments > 2_000_000:
                    raise ValueError('Narrow the inspection below two million weight assignments')
                if not math.isfinite(item.weight):
                    raise ValueError('A skin weight is non-finite')
                digest.update(struct.pack('<IIf', vertex.index, item.group, item.weight))
                name = names.get(item.group)
                if name in counts and item.weight > 0:
                    counts[name] += 1
                    totals[name] += item.weight
                    assigned = True
            unweighted += not assigned
        modifiers = [{'name':m.name, 'member_path':'modifiers['+json.dumps(m.name)+']',
            'show_viewport':m.show_viewport, 'show_render':m.show_render,
            'use_vertex_groups':m.use_vertex_groups, 'use_bone_envelopes':m.use_bone_envelopes,
            'vertex_group':m.vertex_group, 'invert_vertex_group':m.invert_vertex_group,
            'use_deform_preserve_volume':m.use_deform_preserve_volume}
            for m in obj.modifiers if m.type == 'ARMATURE' and m.object == rig]
        row = {'identity':_identity(obj), 'vertices':len(obj.data.vertices),
            'weight_fingerprint':digest.hexdigest(), 'unweighted_vertices':unweighted,
            'armature_modifiers':modifiers, 'group_count':len(groups)}
        rows.append(row)
        revision.append({'object':row, 'groups':groups, 'base_mesh':_mesh_signature(obj.data),
            'data':_identity(obj.data), 'matrix_world':[list(v) for v in obj.matrix_world]})
    bones = [{'name':bone.name, 'member_path':'data.bones['+json.dumps(bone.name)+']',
        'use_deform':bone.use_deform, 'weighted_vertices':counts[bone.name],
        'weight_sum':totals[bone.name],
        'weighted_but_deformation_disabled':counts[bone.name] > 0 and not bone.use_deform}
        for bone in rig.data.bones]
    pose = [{'name':bone.name, 'matrix':[list(row) for row in bone.matrix]} for bone in rig.pose.bones]
    state = {'pid':os.getpid(), 'file':bpy.data.filepath, 'rig':_identity(rig), 'data':_identity(rig.data),
        'data_users':rig.data.users, 'bones':bones, 'meshes':revision, 'pose':pose,
        'rig_matrix':[list(v) for v in rig.matrix_world], 'frame':bpy.context.scene.frame_current,
        'subframe':bpy.context.scene.frame_subframe}
    return {'ok':True, 'read_only':True, 'armature_name':rig.name, 'bone_count':len(bones),
        'bones':bones[:max_bones], 'bones_complete':len(bones) <= max_bones, 'meshes':rows,
        'state_fingerprint':hashlib.sha256(json.dumps(state, sort_keys=True, allow_nan=False).encode()).hexdigest(),
        'scope':'Actual base-mesh vertex-group weights, armature modifier switches and data-bone deform flags. '
            'Weighted vertex counts aggregate linked meshes. No weights, poses, time, selection or mode are changed. '
            'This does not evaluate animation across frames, NLA/driver effects or final deformation quality.'}
