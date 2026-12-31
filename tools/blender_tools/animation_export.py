"""Verified skeletal-motion FBX authoring through existing bake and IO tools."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path


def _file_hash(path):
    if not path.is_file() or not 0 < path.stat().st_size <= 128*1024**2:
        raise ValueError('Use a nonempty skeletal FBX below the 128 MiB verification budget')
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(65536), b''):
            value.update(chunk)
    return value.hexdigest()


def _source_revision(obj):
    from blender_tools.development_context import _animation_signature, _properties
    state = {'object_uid':str(obj.session_uid), 'data_uid':str(obj.data.session_uid),
        'parent_uid':str(obj.parent.session_uid) if obj.parent else None,
        'animation':_animation_signature(obj),
        'constraints':[_properties(c) for c in obj.constraints],
        'bones':[{'name':b.name,'parent':b.parent.name if b.parent else None,
            'rest':[list(row) for row in b.matrix_local], 'deform':b.use_deform,
            'constraints':[_properties(c) for c in obj.pose.bones[b.name].constraints]} for b in obj.data.bones]}
    return hashlib.sha256(json.dumps(state,sort_keys=True,allow_nan=False,separators=(',',':')).encode()).hexdigest()


def _motion_errors(source, copies, start, end):
    import bpy
    scene = bpy.context.scene
    saved = scene.frame_current, scene.frame_subframe
    names = set(source.pose.bones.keys())
    if not names or len(names)>256 or (end-start+1)*(len(names)+1)>50000:
        raise ValueError('Focus the clip below 256 bones and 50,000 sampled bone/object transforms')
    if any(set(obj.pose.bones.keys()) != names for obj in copies):
        raise RuntimeError('Exported/reimported bone names differ from the source')
    worst = [0.0]*len(copies)
    try:
        for frame in range(start,end+1):
            scene.frame_set(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            original = source.evaluated_get(graph)
            expected = {b.name:original.matrix_world@b.matrix for b in original.pose.bones}
            for index,obj in enumerate(copies):
                evaluated = obj.evaluated_get(graph)
                for bone in evaluated.pose.bones:
                    actual = evaluated.matrix_world@bone.matrix
                    reference = expected[bone.name]
                    for row in range(4):
                        for col in range(4):
                            if not math.isfinite(actual[row][col]) or not math.isfinite(reference[row][col]):
                                raise RuntimeError('Non-finite skeletal motion during FBX verification')
                            worst[index] = max(worst[index],abs(actual[row][col]-reference[row][col]))
        return worst
    finally:
        scene.frame_set(saved[0],subframe=saved[1])


def inspect_motion_export(audit):
    """Read retained native copies and file bytes against a real export audit."""
    import bpy
    required = {'objects','filepath','file_sha256','source_revision','start_frame','end_frame','tolerance'}
    if not isinstance(audit,dict) or set(audit)!=required or not isinstance(audit['objects'],list) or len(audit['objects'])!=3:
        raise ValueError('Use the exact audit returned by export_verified_motion_fbx')
    if (type(audit['start_frame']) is not int or type(audit['end_frame']) is not int
            or not 0 <= audit['end_frame']-audit['start_frame'] < 1000
            or abs(audit['start_frame'])>1048574 or abs(audit['end_frame'])>1048574
            or type(audit['tolerance']) not in (int,float) or not math.isfinite(audit['tolerance'])
            or not 0 < audit['tolerance'] <= .01):
        raise ValueError('Invalid motion inspection range or tolerance')
    objects = []
    for identity in audit['objects']:
        if not isinstance(identity,dict) or set(identity)!={'name','uid'}:
            raise ValueError('Motion inspection requires exact native identities')
        obj = bpy.data.objects.get(identity['name'])
        if obj is None or obj.type!='ARMATURE' or str(obj.session_uid)!=identity['uid']:
            raise ValueError('An inspected skeleton was removed or replaced')
        objects.append(obj)
    source,baked,imported = objects
    current_revision = _source_revision(source)
    errors = _motion_errors(source,[baked,imported],audit['start_frame'],audit['end_frame'])
    observations = {'source_revision_preserved':current_revision==audit['source_revision'],
        'file_bytes_preserved':_file_hash(Path(audit['filepath']))==audit['file_sha256'],
        'baked_motion_matches':errors[0]<=audit['tolerance'],
        'reimported_motion_matches':errors[1]<=audit['tolerance'],
        'baked_independent':baked.parent is None and baked.animation_data is not None
            and baked.animation_data.action is not None and baked.animation_data.action is not getattr(source.animation_data,'action',None)
            and all(c.mute for c in baked.constraints)
            and all(c.mute for b in baked.pose.bones for c in b.constraints)}
    return {'ok':all(observations.values()),'read_only':True,'observations':observations,
        'maximum_matrix_errors':errors,'sample_count':audit['end_frame']-audit['start_frame']+1}


def export_verified_motion_fbx(armature_name, filepath, start_frame, end_frame, tolerance=.0001):
    """Bake, export, reimport and check one complete skeletal-motion clip.

    Keeps explicit export/verification copies for review. This is a skeleton
    motion workflow, not mesh/skin/material export or cross-vendor validation.
    No overwrite, project save, viewport action or caller-created global state.
    """
    import bpy
    from blender_tools.animation import bake_keyframes
    from blender_tools.io import export_fbx, import_fbx
    if (type(start_frame) is not int or type(end_frame) is not int or not 0<=end_frame-start_frame<1000
            or abs(start_frame)>1048574 or abs(end_frame)>1048574
            or type(tolerance) not in (int,float) or not math.isfinite(tolerance) or not 0<tolerance<=.01):
        raise ValueError('Use an ordered clip of at most 1,000 frames and a finite positive matrix tolerance up to .01')
    source = bpy.data.objects.get(armature_name)
    if source is None or source.type!='ARMATURE' or source.library or source.override_library:
        raise ValueError('Choose an exact local editable armature')
    if not source.pose.bones or len(source.pose.bones)>256 or (end_frame-start_frame+1)*(len(source.pose.bones)+1)>50000:
        raise ValueError('Focus the clip below 256 bones and 50,000 sampled bone/object transforms')
    target = Path(filepath).expanduser().resolve()
    if target.suffix.casefold()!='.fbx' or target.exists():
        raise ValueError('Choose a new .fbx path; verified motion export never overwrites existing work')
    scene = bpy.context.scene
    selected = list(bpy.context.selected_objects);active=bpy.context.view_layer.objects.active
    frame,subframe = scene.frame_current,scene.frame_subframe
    revision = _source_revision(source)
    inventory = {kind:{x.as_pointer() for x in getattr(bpy.data,kind)}
        for kind in ('objects','actions','armatures','collections')}
    published_hash = None
    try:
        baked = bake_keyframes(start_frame,end_frame,object_names=[source.name],tolerance=tolerance)
        names = baked['baked_objects']
        if len(names)!=1:raise RuntimeError('Expected one isolated baked skeleton')
        exported = export_fbx(str(target),object_names=names,start_frame=start_frame,end_frame=end_frame,overwrite=False)
        published_hash = _file_hash(target)
        imported = import_fbx(str(target),use_image_search=False)
        if len(imported['armatures'])!=1 or len(imported['objects'])!=1:
            raise RuntimeError('Motion FBX reimport did not contain exactly one skeleton')
        objects = [source,bpy.data.objects[names[0]],bpy.data.objects[imported['armatures'][0]]]
        audit = {'objects':[{'name':obj.name,'uid':str(obj.session_uid)} for obj in objects],
            'filepath':str(target),'file_sha256':published_hash,'source_revision':revision,
            'start_frame':start_frame,'end_frame':end_frame,'tolerance':tolerance}
        verified = inspect_motion_export(audit)
        if not verified['ok']:raise RuntimeError('FBX motion verification failed: '+str(verified))
        return {'ok':True,'filepath':str(target),'baked_armature':objects[1].name,
            'imported_armature':objects[2].name,'audit':audit,'verification':verified,
            'scope':'Every integer frame, original/baked/reimported bone world matrices; skeleton motion only, no second-vendor or mesh-deformation qualification.'}
    except Exception:
        for kind in ('objects','actions','armatures','collections'):
            collection = getattr(bpy.data,kind)
            for item in list(collection):
                if item.as_pointer() in inventory[kind]:continue
                if kind in ('objects','collections'):collection.remove(item,do_unlink=True)
                else:
                    if kind=='actions':item.use_fake_user=False
                    if item.users==0:collection.remove(item)
        # An exporter failure or a concurrently changed destination does not
        # authorize deleting an unknown file.
        if published_hash is not None and target.is_file() and _file_hash(target)==published_hash:
            target.unlink()
        raise
    finally:
        for obj in list(bpy.context.selected_objects):obj.select_set(False)
        for obj in selected:obj.select_set(True)
        bpy.context.view_layer.objects.active=active
        scene.frame_set(frame,subframe=subframe)
