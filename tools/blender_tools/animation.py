"""Concrete Blender animation bake operations."""

from __future__ import annotations

from typing import Any
import ast
import math
from collections import OrderedDict

_KEY_CHECKPOINTS = OrderedDict()


def _property_target(obj, data_path):
    """Resolve Blender RNA paths without eval, including bones and ID properties."""
    source='root'+('' if str(data_path).startswith('[') else '.')+str(data_path)
    node=ast.parse(source,mode='eval').body
    for part in ast.walk(node):
        if isinstance(part,ast.Attribute) and part.attr.startswith('_'):
            raise ValueError('Private attributes are not animation properties')
        if not isinstance(part,(ast.Expression,ast.Attribute,ast.Subscript,ast.Name,ast.Load,ast.Constant)):
            raise ValueError('Use a literal RNA property path')
        if isinstance(part,ast.Name) and part.id!='root':raise ValueError('Invalid RNA root')
        if isinstance(part,ast.Subscript) and (not isinstance(part.slice,ast.Constant) or type(part.slice.value) not in (str,int)):
            raise ValueError('RNA collection keys must be literal names or indices')
    if not isinstance(node,(ast.Attribute,ast.Subscript)):
        raise ValueError('Choose an animatable property')
    owner_source=ast.get_source_segment(source,node.value)
    owner_path=owner_source[5:] if owner_source.startswith('root.') else owner_source[4:]
    owner=obj.path_resolve(owner_path) if owner_path else obj
    animation_owner=getattr(owner,'id_data',None) or obj
    if isinstance(node,ast.Attribute):
        key=node.attr
        return getattr(owner,key),lambda v:setattr(owner,key,v),animation_owner,owner.path_from_id(key)
    if type(node.slice.value) is not str:
        raise ValueError('Use the index argument for an array component')
    key=node.slice.value
    import json
    key_path=owner.path_from_id()+'['+json.dumps(key)+']'
    return owner[key],lambda v:owner.__setitem__(key,v),animation_owner,key_path


def _curve_collections(obj):
    data=getattr(obj,'animation_data',None);action=getattr(data,'action',None)
    if action is None:return []
    legacy=getattr(action,'fcurves',None)
    if legacy is not None:return [legacy]
    slot=getattr(data,'action_slot',None)
    if slot is None:raise ValueError('The active layered Action has no bound object slot')
    return [bag.fcurves for layer in action.layers for strip in layer.strips
            for bag in getattr(strip,'channelbags',()) if bag.slot_handle==slot.handle]


def active_action_curves(obj):
    """Return only this object's slot, across legacy and layered Actions."""
    return [curve for collection in _curve_collections(obj) for curve in collection]


def inspect_keyframe(object_name: str, data_path: str, frame: int, index: int = -1) -> dict[str, Any]:
    """Read the actual active Action's keyed/evaluated property, without moving time."""
    import bpy
    obj = bpy.data.objects.get(object_name)
    if obj is None:
        raise ValueError("Blender object does not exist: " + object_name)
    current,_,animation_owner,key_path=_property_target(obj,data_path)
    channels = [curve for curve in active_action_curves(animation_owner) if curve.data_path == key_path
        and (index < 0 or curve.array_index == index)]
    indices = [curve.array_index for curve in channels]
    if len(indices) != len(set(indices)):
        raise ValueError("Multiple animation layers affect this property; inspect the complete evaluation stack")
    if index < 0 and hasattr(current, "__len__") and not isinstance(current, str):
        value = list(current)
        required = set(range(len(value)))
        for curve in channels:
            value[curve.array_index] = float(curve.evaluate(frame))
    else:
        required = {index if index >= 0 else 0}
        value = float(channels[0].evaluate(frame)) if channels else current[index] if index >= 0 else current
    keyed = bool(required <= set(indices) and all(any(abs(float(point.co[0])-frame) <= 1e-5
        for point in curve.keyframe_points) for curve in channels))
    return {"ok": True, "object_name": obj.name, "data_path": data_path, "frame": frame,
        "index": index, "keyed": keyed, "value": value,
        "animation_owner":animation_owner.name,"resolved_data_path":key_path,
        "scope": "Active Action and bound slot; NLA blending, drivers and constraints require evaluated-scene inspection."}


def set_keyframe(
    object_name: str,
    data_path: str,
    frame: int,
    value: Any,
    index: int = -1,
) -> dict[str, Any]:
    import bpy

    obj = bpy.data.objects.get(str(object_name))
    if obj is None:
        raise ValueError(f"Blender object does not exist: {object_name}")
    if type(index) is not int or index < -1 or type(frame) is not int:
        raise ValueError('frame and index must be integers; index must be -1 or a component')
    current,set_value,animation_owner,key_path=_property_target(obj,data_path)
    rotation_property=key_path.rsplit('.',1)[-1]
    if rotation_property in {'rotation_euler','rotation_quaternion','rotation_axis_angle'}:
        owner_path=key_path.rpartition('.')[0]
        rotation_owner=obj.path_resolve(owner_path) if owner_path else obj
        mode=rotation_owner.rotation_mode
        required_mode={'rotation_quaternion':'QUATERNION','rotation_axis_angle':'AXIS_ANGLE'}.get(rotation_property)
        if (required_mode and mode!=required_mode) or (rotation_property=='rotation_euler' and mode in {'QUATERNION','AXIS_ANGLE'}):
            raise ValueError(f'{rotation_property} is inactive in {mode} rotation mode; inspect and use the active rotation representation')
    if animation_owner is not obj and getattr(getattr(obj,'data',None),'users',1)>1:
        raise ValueError('Make shared object data single-user before animating its properties')
    vector=hasattr(current,'__len__') and not isinstance(current,str)
    original=list(current) if vector else current
    if index>=0 and (not vector or index>=len(original)):raise ValueError('Animation component index is outside this property')
    requested=value if index<0 else [value]
    values=list(requested) if isinstance(requested,(list,tuple)) else [requested]
    if not values or any(type(v) not in (int,float,bool) or not math.isfinite(v) for v in values):
        raise ValueError('Animation values must be finite numbers or Booleans')
    if index<0 and vector and len(values)!=len(original):raise ValueError('Animation vector has the wrong size')
    data=animation_owner.animation_data;action=data.action if data else None
    if action and action.users-int(action.use_fake_user)>1:
        raise ValueError('Make the shared Action single-user before editing its keys')
    if data and (any(d.data_path==key_path for d in data.drivers) or any(not t.mute for t in data.nla_tracks)):
        raise ValueError('Inspect drivers/NLA before changing this animation property')
    collections=_curve_collections(animation_owner)
    affected=[c for collection in collections for c in collection if c.data_path==key_path and (index<0 or c.array_index==index)]
    if len(affected)!=len({c.array_index for c in affected}):raise ValueError('Multiple animation layers affect this property')
    if sum(len(c.keyframe_points) for c in affected)>100_000:
        raise ValueError('Narrow this edit before snapshotting more than 100,000 affected keys')
    attrs=('co','handle_left','handle_right','handle_left_type','handle_right_type','interpolation','easing','type','amplitude','back','period')
    def point_state(point):
        return {a:list(v) if hasattr(v,'__len__') and not isinstance(v,str) else v for a in attrs for v in [getattr(point,a)]}
    snapshots=[(c,[point_state(p) for p in c.keyframe_points]) for c in affected]
    try:
        if index>=0:
            edited=list(original);edited[index]=value;set_value(edited)
        else:set_value(value)
        if not animation_owner.keyframe_insert(data_path=key_path,index=index,frame=frame):
            raise RuntimeError(f'Blender did not insert keyframe: {object_name}.{data_path}')
        observed=inspect_keyframe(object_name,data_path,frame,index)
        actual=observed['value'];actual=list(actual) if isinstance(actual,(list,tuple)) else [actual]
        if not observed['keyed'] or len(actual)!=len(values) or any(abs(a-b)>1e-5 for a,b in zip(actual,values)):
            raise RuntimeError('Independent animation key readback disagreed with the requested value')
        if animation_owner is obj and key_path in {'hide_viewport', 'hide_render'}:
            # Keying a future visibility state first assigns the raw RNA
            # property. Reapply the active Action's value at the unchanged
            # current time, or the viewport incorrectly shows the last key
            # we inserted until the user scrubs.
            evaluated = inspect_keyframe(object_name, data_path, bpy.context.scene.frame_current_final, index)
            set_value(bool(evaluated['value']))
    except Exception:
        set_value(original)
        if action is None:
            created=animation_owner.animation_data.action if animation_owner.animation_data else None
            if data is None:animation_owner.animation_data_clear()
            elif animation_owner.animation_data:animation_owner.animation_data.action=None
            if created and created.users==0:bpy.data.actions.remove(created)
        else:
            for collection in _curve_collections(animation_owner):
                for curve in list(collection):
                    if curve.data_path==key_path and (index<0 or curve.array_index==index) and curve not in affected:
                        collection.remove(curve)
            for curve,points in snapshots:
                while curve.keyframe_points:curve.keyframe_points.remove(curve.keyframe_points[-1],fast=True)
                for state in points:
                    point=curve.keyframe_points.insert(*state['co'],options={'FAST'})
                    for a in attrs:
                        if a!='co':setattr(point,a,state[a])
                curve.update()
        raise
    return {
        "ok": True,
        "object_name": obj.name,
        "data_path": str(data_path),
        "index": int(index),
        "frame": int(frame),
        "value": value,
        "animation_owner":animation_owner.name,"resolved_data_path":key_path,
    }


_KEY_ATTRIBUTES = ('co','handle_left_type','handle_right_type','interpolation','easing','type',
    'amplitude','back','period','select_control_point','select_left_handle','select_right_handle',
    'handle_left','handle_right')


def _key_snapshot(point):
    return {name:list(value) if hasattr(value,'__len__') and not isinstance(value,str) else value
        for name in _KEY_ATTRIBUTES for value in [getattr(point,name)]}


def _key_hash(value):
    import hashlib,json
    return hashlib.sha256(json.dumps(value,sort_keys=True,allow_nan=False,separators=(',',':')).encode()).hexdigest()



_TRIM_TARGETS = OrderedDict()


def _trim_source(armature, action, frame_range, cleanup):
    import bpy
    if cleanup and cleanup != ["trim frame range"]:
        raise ValueError("Only timeline and key trimming is supported by this operation")
    obj = bpy.context.scene.objects.get(armature) if armature else bpy.context.object
    data = getattr(obj, "animation_data", None)
    clip = getattr(data, "action", None)
    if clip is None or action and clip.name != action:
        raise ValueError("Supply an exact object with the requested active Action")
    if frame_range and (len(frame_range) != 2 or any(type(n) is not int for n in frame_range)):
        raise ValueError("Supply exactly two integer trim frames")
    slot = getattr(data, "action_slot", None)
    identity = (bpy.context.scene.session_uid, obj.session_uid, clip.session_uid, getattr(slot, "handle", None))
    if slot and getattr(clip, "layers", None):
        curves = [curve for layer in clip.layers for strip in layer.strips
                  for bag in getattr(strip, "channelbags", ()) if bag.slot_handle == slot.handle
                  for curve in bag.fcurves]
    else:
        curves = active_action_curves(obj)
    if not curves or any(curve.sampled_points for curve in curves):
        raise ValueError("Choose an Action slot with editable keyed curves")
    key = (armature, action, tuple(frame_range or ()), tuple(cleanup or ()))
    return key, identity, obj, clip, curves


def _trim_digest(curves, start=None, end=None):
    from hashlib import sha256

    fingerprint = sha256()
    for curve in curves:
        fingerprint.update(_key_hash((curve.data_path, curve.array_index, curve.extrapolation)).encode())
        for point in curve.keyframe_points:
            if start is None or start <= point.co.x <= end:
                fingerprint.update(_key_hash((tuple(point.co), point.interpolation, point.easing,
                                              point.handle_left_type, point.handle_right_type)).encode())
    return fingerprint.digest()


def trim_action(armature="", action="", frame_range=None, cleanup=None):
    """Trim only the bound slot, retaining independent evidence of every in-range key."""
    import bpy
    key, identity, obj, clip, curves = _trim_source(armature, action, frame_range, cleanup)
    start, end = frame_range or [int(n) for n in clip.frame_range]
    if start > end:
        raise ValueError("Choose an ordered frame range")
    if not any(start <= pt.co.x <= end for curve in curves for pt in curve.keyframe_points):
        raise ValueError("Refusing to erase all keys in the requested Action slot")
    _TRIM_TARGETS[key] = (identity, (start, end), _trim_digest(curves, start, end))
    _TRIM_TARGETS.move_to_end(key)
    while len(_TRIM_TARGETS) > 32:
        _TRIM_TARGETS.popitem(last=False)
    removed = 0
    for curve in curves:
        points = curve.keyframe_points
        # Deletion invalidates Blender RNA point objects, so re-read each index.
        for i in range(len(points) - 1, -1, -1):
            if not start <= points[i].co.x <= end:
                points.remove(points[i], fast=True)
                removed += 1
        curve.update()
    bpy.context.scene.frame_start = start
    bpy.context.scene.frame_end = end
    return {"ok": True, "armature": obj.name, "action": clip.name, "frame_range": [start, end],
            "cleanup": cleanup or [], "removed_keys": removed}


def inspect_trimmed_action(armature="", action="", frame_range=None, cleanup=None) -> dict:
    import bpy
    key, identity, _, _, curves = _trim_source(armature, action, frame_range, cleanup)
    if key not in _TRIM_TARGETS:
        raise ValueError("No pre-trim channel snapshot in this Blender session")
    expected, frames, retained = _TRIM_TARGETS[key]
    scene = bpy.context.scene
    return {"same_action_slot": identity == expected, "keys_match": _trim_digest(curves) == retained,
            "range_matches": (scene.frame_start, scene.frame_end) == frames}


def _visibility_keys(keys):
    if not isinstance(keys, list) or not 1 <= len(keys) <= 64:
        raise ValueError("Provide 1–64 exact timeline visibility keys")
    result = {}
    for row in keys:
        if (not isinstance(row, dict) or set(row) != {"frame", "visible"}
                or type(row["frame"]) is not int or abs(row["frame"]) > 1_000_000
                or type(row["visible"]) is not bool or row["frame"] in result):
            raise ValueError("Each unique Blender frame needs one explicit visible Boolean")
        result[row["frame"]] = row["visible"]
    return sorted(result.items())


def _visibility_state(object_name, channel):
    """Capture only the native bound visibility channel and its ownership."""
    import bpy

    if channel not in {"viewport", "render"}:
        raise ValueError("Choose viewport or render visibility explicitly")
    scene = bpy.context.scene
    obj = bpy.data.objects.get(object_name) if isinstance(object_name, str) else None
    if obj is None or scene.objects.get(obj.name) != obj or not obj.is_editable:
        raise ValueError("Choose an exact editable Object in this Blender scene")
    path = {"viewport":"hide_viewport", "render":"hide_render"}[channel]
    data = obj.animation_data
    action = data.action if data else None
    if action and (not action.is_editable or action.users-int(action.use_fake_user)>1):
        raise ValueError("Make the linked or shared Action single-user before editing visibility")
    if data and (any(d.data_path == path for d in data.drivers) or any(not t.mute for t in data.nla_tracks)):
        raise ValueError("Resolve visibility drivers and active NLA before authoring these keys")
    curves = active_action_curves(obj)
    target = [curve for curve in curves if curve.data_path==path]
    if len(target)>1 or target and (target[0].array_index != 0 or target[0].modifiers
                                    or target[0].sampled_points or target[0].lock or target[0].mute):
        raise ValueError("Use one editable Boolean visibility F-curve without modifiers or baked samples")
    curve = target[0] if target else None
    if curve is not None and len(curve.keyframe_points)>4096:
        raise ValueError("Narrow the visibility channel below the 4096-key rollback budget")
    slot = getattr(data,"action_slot",None) if data else None
    values = {"scene_uid":scene.session_uid,"object_uid":obj.session_uid,
              "action_uid":action.session_uid if action else None,
              "slot":slot.handle if slot else None,"time":scene.frame_current_final,
              "hidden":getattr(obj,path),"points":[_key_snapshot(point) for point in curve.keyframe_points] if curve is not None else []}
    return obj,scene,path,data,action,curve,values


def preview_visibility_keys(object_name, channel, keys):
    requested = _visibility_keys(keys)
    _,_,path,_,_,_,state = _visibility_state(object_name,channel)
    return {"ok":True,"read_only":True,"context_fingerprint":_key_hash([state,requested]),
            "object_name":object_name,"native_path":path,"current_time":state["time"],
            "frames":[frame for frame,_ in requested],
            "scope":"Bound object's current Action and visibility channel. Does not scrub or change time."}


def _verify_visibility_curve(curve, requested):
    if curve is None:
        raise RuntimeError("Blender did not author a visibility F-curve")
    actual = {float(p.co[0]):float(p.co[1]) for p in curve.keyframe_points}
    for frame, visible in requested:
        if actual.get(frame) != float(not visible) or abs(curve.evaluate(frame)-float(not visible))>1e-5:
            raise RuntimeError(f"Visibility readback did not match frame {frame}")


def apply_visibility_keys(object_name, channel, keys, expected_context_fingerprint):
    """Edit one complete visibility schedule or restore all affected keys."""
    import bpy

    requested = _visibility_keys(keys)
    obj,scene,path,data,action,curve,state = _visibility_state(object_name,channel)
    if _key_hash([state,requested]) != expected_context_fingerprint:
        raise ValueError("The object, action, current frame or visibility preview changed; review again")
    try:
        for frame,visible in requested:
            setattr(obj,path,not visible)
            if not obj.keyframe_insert(data_path=path,frame=frame):
                raise RuntimeError(f"Native visibility insertion failed at frame {frame}")
        _,_,_,_,_,edited,_ = _visibility_state(object_name,channel)
        _verify_visibility_curve(edited,requested)
        bframes = {frame for frame,_ in requested}
        old = [(row["co"][0],row["co"][1],row["interpolation"]) for row in state["points"] if row["co"][0] not in bframes]
        kept = [(float(key.co[0]),float(key.co[1]),str(key.interpolation))
                for key in edited.keyframe_points if float(key.co[0]) not in bframes]
        if kept != old:
            raise RuntimeError("An existing visibility key outside the request changed")
        setattr(obj,path,bool(edited.evaluate(scene.frame_current_final)))
        _,_,_,_,_,_,after = _visibility_state(object_name,channel)
        if after["time"] != state["time"] or (action and (after["action_uid"],after["slot"])!=(state["action_uid"],state["slot"])):
            raise RuntimeError("The current time or original Action/slot changed")
    except Exception as error:
        try:
            if action is None:
                created = obj.animation_data.action if obj.animation_data else None
                if data is None:
                    obj.animation_data_clear()
                elif obj.animation_data:
                    obj.animation_data.action=None
                if created and created.users==0:
                    bpy.data.actions.remove(created)
            elif curve is not None:
                _restore_key_records({(path,0):curve},[{"identity":[path,0],"points":state["points"]}])
            else:
                for collection in _curve_collections(obj):
                    for item in list(collection):
                        if item.data_path==path:
                            collection.remove(item)
            setattr(obj,path,state["hidden"])
            if _visibility_state(object_name,channel)[-1]!=state:
                raise RuntimeError("The original visibility channel no longer matches its preview")
        except Exception as recovery:
            raise RuntimeError(f"Visibility edit failed and rollback could not be verified: {recovery}") from error
        raise RuntimeError(f"Visibility edit failed. The original channel was restored. {error}") from error
    return {"ok":True,"keys":len(requested),"current_visibility_refreshed":True,
            "audit":{"object_name":object_name,"channel":channel,"keys":keys,"after_hash":_key_hash(after)}}


def inspect_visibility_keys(audit):
    _,_,path,_,_,curve,state = _visibility_state(audit["object_name"],audit["channel"])
    if _key_hash(state)!=audit.get("after_hash"):
        raise ValueError("The live visibility channel differs from the submitted audit")
    requested = _visibility_keys(audit["keys"])
    _verify_visibility_curve(curve,requested)
    if bool(curve.evaluate(state["time"])) != state["hidden"]:
        raise RuntimeError("The current-frame RNA visibility is stale")
    return {"ok":True,"read_only":True,"native_path":path,"verified_key_count":len(requested),
            "current_frame_value_verified":True,"scope":"Exact authored Boolean curve. Does not claim rendered frames or scrub the timeline."}

def _duplicate_keys_state(object_name, destination_frame, mirror_value, *, require_selection=True):
    import bpy
    from blender_tools.development_context import _animation_signature,_properties
    obj=bpy.data.objects.get(object_name) if isinstance(object_name,str) else None
    if obj is None:raise ValueError('Use one exact existing animation object name')
    data=obj.animation_data;action=data.action if data else None
    if action is None:raise ValueError('The object has no active Action')
    if obj.library or obj.override_library or action.library or action.users-int(action.use_fake_user)>1:
        raise ValueError('Use an editable object and single-user local Action')
    if data.use_tweak_mode or any(not track.mute for track in data.nla_tracks) or data.drivers:
        raise ValueError('Inspect drivers/NLA before duplicating active-Action keys')
    frame=(bpy.context.scene.frame_current+bpy.context.scene.frame_subframe) if destination_frame is None else destination_frame
    if type(frame) not in (int,float) or not math.isfinite(frame) or abs(frame)>1048574:
        raise ValueError('Use a finite destination frame within Blender timeline limits')
    if mirror_value is not None and (type(mirror_value) not in (int,float) or not math.isfinite(mirror_value)):
        raise ValueError('mirror_value must be a finite native curve value or null')
    curves=active_action_curves(obj)
    if len(curves)>2048 or sum(len(curve.keyframe_points) for curve in curves)>50000:
        raise ValueError('Focus the Action below 2,048 channels and 50,000 keys')
    records=[];selected=[];identities=set();restore_values={}
    for curve in curves:
        identity=(curve.data_path,curve.array_index)
        if identity in identities:raise ValueError('Overlapping Action layers need focused animation inspection')
        identities.add(identity)
        points=[_key_snapshot(point) for point in curve.keyframe_points]
        settings={name:getattr(curve,name) for name in ('select','hide','lock','mute','extrapolation')}
        settings['modifiers']=[{'type':modifier.type,'properties':_properties(modifier)} for modifier in curve.modifiers]
        record={'identity':identity,'points':points,'settings':settings};records.append(record)
        for point in points:
            if not any(point[name] for name in ('select_control_point','select_left_handle','select_right_handle')):continue
            if curve.lock or curve.hide or curve.mute:raise ValueError('Selected keys on hidden, locked or muted curves need explicit inspection')
            selected.append((record,point))
            if curve.data_path not in restore_values:
                current,setter,_,_=_property_target(obj,curve.data_path)
                restore_values[curve.data_path]=(setter,list(current) if hasattr(current,'__len__') and not isinstance(current,str) else current)
    if require_selection and not 1<=len(selected)<=64:raise ValueError('Select between 1 and 64 active-Action keys or handles')
    token=lambda value:str(getattr(value,'session_uid',value.as_pointer()))
    context={'object_uid':token(obj),'action_uid':token(action),'slot':getattr(getattr(data,'action_slot',None),'handle',None),
        'frame':bpy.context.scene.frame_current,'subframe':bpy.context.scene.frame_subframe,
        'selected_objects':sorted(token(item) for item in bpy.context.selected_objects),
        'active_object':token(bpy.context.active_object) if bpy.context.active_object else None}
    fingerprint=_key_hash({'context':context,'animation':_animation_signature(obj)['fingerprint'],
        'destination_frame':frame,'mirror_value':mirror_value})
    return {'obj':obj,'curves':curves,'records':records,'selected':selected,'context':context,
        'frame':float(frame),'mirror_value':mirror_value,'fingerprint':fingerprint,'restore_values':restore_values}


def _duplicate_key_targets(state):
    import copy,struct
    if sum(len(row['points']) for row in state['records'])+len(state['selected'])>50000:
        raise ValueError('The duplicate would exceed the bounded Action key budget')
    def native_float(value):
        try:result=struct.unpack('f',struct.pack('f',value))[0]
        except OverflowError:raise ValueError('A copied key value exceeds native float precision')
        if not math.isfinite(result):raise ValueError('A copied key value exceeds native float precision')
        return result
    offset=state['frame']-min(point['co'][0] for _,point in state['selected'])
    targets=[];seen=set()
    for record,point in state['selected']:
        target=copy.deepcopy(point)
        for name in ('co','handle_left','handle_right'):
            frame,value=point[name]
            target[name]=[native_float(frame+offset),native_float(value if state['mirror_value'] is None else 2*state['mirror_value']-value)]
        identity=record['identity'];key=(identity,target['co'][0])
        if key in seen or any(abs(old['co'][0]-target['co'][0])<=1e-5 for old in record['points']):
            raise ValueError('A duplicate frame collides with an existing key; choose another destination')
        if abs(target['co'][0])>1048574:raise ValueError('A copied key would exceed Blender timeline limits')
        seen.add(key)
        for name in ('select_control_point','select_left_handle','select_right_handle'):target[name]=False
        targets.append((identity,target))
    return targets


def preview_keyframe_duplicate(object_name, destination_frame=None, mirror_value=None):
    state=_duplicate_keys_state(object_name,destination_frame,mirror_value)
    targets=_duplicate_key_targets(state)
    return {'ok':True,'read_only':True,'context_fingerprint':state['fingerprint'],
        'object_name':object_name,'copy_count':len(targets),'destination_frame':state['frame'],
        'mirror_value':mirror_value,'destination_frames':[point['co'][0] for _,point in targets],
        'scope':'Selected keys/handles in this object Action slot. Preserves source keys, handles and selection; refuses collisions and handle changes.'}


def inspect_keyframe_duplicate(object_name,audit):
    if not isinstance(audit,dict) or set(audit)!={'context','curve_hash'}:
        raise ValueError('Use the audit returned by the exact duplicate operation')
    state=_duplicate_keys_state(object_name,None,None,require_selection=False)
    return {'ok':state['context']==audit['context'] and _key_hash(state['records'])==audit['curve_hash'],
        'read_only':True,'object_name':object_name,'source_and_copy_keys_verified':_key_hash(state['records'])==audit['curve_hash'],
        'context_preserved':state['context']==audit['context']}


def _insert_key_snapshot(curve,point):
    key=curve.keyframe_points.insert(*point['co'],options={'FAST'})
    for name in _KEY_ATTRIBUTES:
        if name!='co':setattr(key,name,point[name])


def _restore_key_records(curves,records):
    for row in records:
        curve=curves[tuple(row['identity'])]
        while curve.keyframe_points:curve.keyframe_points.remove(curve.keyframe_points[-1],fast=True)
        for point in row['points']:_insert_key_snapshot(curve,point)
        curve.update()


def _refresh_key_evaluation(state):
    import bpy
    state['obj'].animation_data.action.update_tag()
    bpy.context.view_layer.update()


def _key_checkpoint(state,records,after_hash,channel_context=None):
    import zlib,json
    payload={'object_name':state['obj'].name,'object_uid':state['context']['object_uid'],
        'action_uid':state['context']['action_uid'],'slot':state['context']['slot'],
        'records':records,'after_hash':after_hash}
    if channel_context is not None:payload["channel_context"]=channel_context
    data=zlib.compress(json.dumps(payload,allow_nan=False,separators=(',',':')).encode())
    if len(data)>8*1024**2:raise ValueError('Focus this animation edit below the 8 MiB compressed undo budget')
    return data


def _remember_key_checkpoint(data):
    import uuid
    while _KEY_CHECKPOINTS and (len(_KEY_CHECKPOINTS)>=8 or sum(map(len,_KEY_CHECKPOINTS.values()))+len(data)>16*1024**2):
        _KEY_CHECKPOINTS.popitem(last=False)
    token=uuid.uuid4().hex;_KEY_CHECKPOINTS[token]=data
    return token


def undo_keyframe_duplicate(checkpoint_id):
    import json,zlib
    data=_KEY_CHECKPOINTS.get(checkpoint_id)
    if data is None:raise ValueError('Animation checkpoint expired or belongs to another host process')
    checkpoint=json.loads(zlib.decompress(data));state=_duplicate_keys_state(checkpoint['object_name'],None,None,require_selection=False)
    if any(state['context'][name]!=checkpoint[name] for name in ('object_uid','action_uid','slot')) or _key_hash(state['records'])!=checkpoint['after_hash']:
        raise ValueError('The Action, keys, handles or selection changed after this checkpoint; later edits will not be overwritten')
    identities={tuple(row['identity']) for row in checkpoint['records']}
    current=[row for row in state['records'] if row['identity'] in identities]
    expected=[next((old for old in checkpoint['records'] if tuple(old['identity'])==row['identity']),row) for row in state['records']]
    guard=checkpoint.get("channel_context")
    if guard and state["fingerprint"]!=guard:
        raise ValueError("Channel values or frame changed since this edit")
    restore={}
    if guard:
        for path,index in identities:
            value,setter,_,_=_property_target(state["obj"],path)
            restore[path]=(setter,list(value) if hasattr(value,"__len__") else value)
    from blender_tools.undo_readback import remember_undo
    identities_before_undo = tuple(checkpoint[field] for field in ("object_uid", "action_uid", "slot"))
    expected_hash = _key_hash(expected)
    reverse = _key_checkpoint(state, current, expected_hash)
    remember_undo("keys", checkpoint_id, checkpoint["object_name"], (identities_before_undo, expected_hash))
    curves={(curve.data_path,curve.array_index):curve for curve in state['curves']}
    try:
        _restore_key_records(curves,checkpoint['records'])
        _refresh_key_evaluation(state)
        for setter,value in restore.values():setter(value)
        after=_duplicate_keys_state(checkpoint['object_name'],None,None,require_selection=False)
        if guard:reverse=_key_checkpoint(state,current,_key_hash(expected),after["fingerprint"])
        if _key_hash(after['records'])!=_key_hash(expected):raise RuntimeError('Animation undo readback differs from its checkpoint')
    except Exception:
        _restore_key_records(curves,current)
        _refresh_key_evaluation(state)
        for setter,value in restore.values():setter(value)
        if _key_hash(_duplicate_keys_state(checkpoint['object_name'],None,None,require_selection=False)['records'])!=checkpoint['after_hash']:
            raise RuntimeError('Animation undo failed and rollback could not be verified')
        raise
    _KEY_CHECKPOINTS.pop(checkpoint_id,None)
    return {'ok':True,'reverted_checkpoint_id':checkpoint_id,'redo_checkpoint_id':_remember_key_checkpoint(reverse)}


def duplicate_selected_keyframes(object_name,expected_context_fingerprint,destination_frame=None,mirror_value=None):
    """Atomically duplicate selected keys, optionally mirror only the copies."""
    import copy
    state=_duplicate_keys_state(object_name,destination_frame,mirror_value)
    if not expected_context_fingerprint or state['fingerprint']!=expected_context_fingerprint:
        raise ValueError('Selected animation changed; preview this exact Action again')
    targets=_duplicate_key_targets(state);expected=copy.deepcopy(state['records'])
    expected_by_id={row['identity']:row for row in expected}
    for identity,point in targets:expected_by_id[identity]['points'].append(point)
    for row in expected:row['points'].sort(key=lambda point:point['co'][0])
    audit={'context':state['context'],'curve_hash':_key_hash(expected)}
    curves={(curve.data_path,curve.array_index):curve for curve in state['curves']}
    affected={identity for identity,_ in targets}
    try:
        for identity,point in targets:_insert_key_snapshot(curves[identity],point)
        for identity in affected:curves[identity].update()
        _refresh_key_evaluation(state)
        observed=inspect_keyframe_duplicate(object_name,audit)
        if not observed['ok']:
            raise RuntimeError('Native key/handle readback differed; automatic handles may need an explicit freezing workflow')
        checkpoint=_key_checkpoint(state,[row for row in state['records'] if row['identity'] in affected],audit['curve_hash'])
        checkpoint_id=_remember_key_checkpoint(checkpoint)
    except Exception as failure:
        _restore_key_records(curves,[row for row in state['records'] if row['identity'] in affected])
        _refresh_key_evaluation(state)
        for setter,value in state['restore_values'].values():setter(value)
        restored=_duplicate_keys_state(object_name,destination_frame,mirror_value)
        if restored['fingerprint']!=state['fingerprint']:
            raise RuntimeError('Key duplication failed and exact rollback could not be verified: '+str(failure)) from failure
        raise RuntimeError('Key duplication failed; original animation was restored: '+str(failure)) from failure
    return {'ok':True,'object_name':object_name,'copy_count':len(targets),'destination_frame':state['frame'],
        'mirror_value':mirror_value,'audit':audit,'verification':observed,'checkpoint_id':checkpoint_id,
        'scope':'Active Action slot, up to 64 selected keys/handles and 50,000 total keys. No operators, source-key edits, Action copies or timeline changes.'}


def _evaluated_transforms(obj, depsgraph, bone_names):
    evaluated=obj.evaluated_get(depsgraph)
    world=evaluated.matrix_world
    matrices=[world.copy(), *[(world @ evaluated.pose.bones[name].matrix) for name in bone_names]]
    if any(not math.isfinite(value) for matrix in matrices for row in matrix for value in row):
        raise RuntimeError('Non-finite evaluated transform in animation')
    return matrices


# Retain bounded raw transform samples, never a writer's success flags. In
# Blender these float32 samples cost at most 3.2 MB per complete bake.
_BAKE_REFERENCES = OrderedDict()


def _source_motion_identity(obj):
    data = obj.animation_data
    clip = getattr(data, "action", None)
    bones = list(obj.pose.bones) if obj.pose else []
    constraints = [(owner.name, c.name, c.type, c.mute, getattr(getattr(c, "target", None), "session_uid", None))
                   for owner in [obj, *bones] for c in owner.constraints]
    drivers = [(f.data_path, f.array_index, f.mute, f.driver.expression) for f in getattr(data, "drivers", ())]
    tracks = [(t.name, t.mute, [(s.name, s.frame_start, s.frame_end, s.mute) for s in t.strips])
              for t in getattr(data, "nla_tracks", ())]
    return _key_hash((obj.session_uid, getattr(obj.data, "session_uid", None), getattr(obj.parent, "session_uid", None),
                      getattr(clip, "session_uid", None), [bone.name for bone in bones], constraints, drivers,
                      tracks, _trim_digest(active_action_curves(obj)).hex()))


def _bake_context(bpy):
    scene = bpy.context.scene
    active = bpy.context.view_layer.objects.active
    return (scene.session_uid, scene.frame_current, scene.frame_subframe, getattr(active, "session_uid", None),
            frozenset(item.session_uid for item in bpy.context.selected_objects))


def _bake_curves(clone, frames):
    data = clone.animation_data
    bones = list(clone.pose.bones) if clone.pose else []
    if (clone.parent or data.use_nla or data.action_blend_type != "REPLACE" or data.action_influence != 1
            or any(not driver.mute for driver in data.drivers)
            or any(not track.mute for track in data.nla_tracks)
            or any(not c.mute for owner in [clone, *bones] for c in owner.constraints)):
        raise ValueError("Baked movement is still mixed with other animation")
    if (any(clone.delta_location) or any(clone.delta_rotation_euler)
            or tuple(clone.delta_rotation_quaternion) != (1., 0., 0., 0.)
            or tuple(clone.delta_scale) != (1., 1., 1.)):
        raise ValueError("Cannot isolate non-identity delta transforms on a bake")
    curves = {}
    for curve in active_action_curves(clone):
        key = (curve.data_path, curve.array_index)
        if (key in curves or curve.mute or not curve.is_valid or curve.modifiers or curve.sampled_points
                or (curve.group and curve.group.mute) or [pt.co.x for pt in curve.keyframe_points] != frames):
            raise ValueError("Baked channels are incomplete, muted or edited")
        curves[key] = curve
    return curves


def _baked_matrices(clone, curves, frame):
    """Rebuild sampled world motion from key data without changing Blender's playhead."""
    from mathutils import Euler, Matrix, Quaternion, Vector

    def local(owner):
        def values(field, count):
            path = field if owner == clone else owner.path_from_id(field)
            return tuple(curves[path, i].evaluate(frame) for i in range(count))

        mode = owner.rotation_mode
        if mode == "QUATERNION":
            rotation = Quaternion(values("rotation_quaternion", 4)).normalized()
        elif mode == "AXIS_ANGLE":
            angle, *axis = values("rotation_axis_angle", 4)
            rotation = Quaternion(Vector(axis), angle)
        else:
            rotation = Euler(values("rotation_euler", 3), mode)
        return Matrix.LocRotScale(Vector(values("location", 3)), rotation, Vector(values("scale", 3)))

    world = local(clone)
    yield world
    transforms = {}

    def pose(bone):
        if bone.name not in transforms:
            args = ({"parent_matrix": pose(bone.parent), "parent_matrix_local": bone.parent.bone.matrix_local}
                    if bone.parent else {})
            transforms[bone.name] = bone.bone.convert_local_to_pose(local(bone), bone.bone.matrix_local, **args)
        return transforms[bone.name]

    if clone.pose:
        for bone in clone.pose.bones:
            yield world @ pose(bone)


def inspect_baked_motion(start_frame, end_frame, only_selected=True, object_names=None, sample_step=1,
                         tolerance=1e-4) -> dict:
    """Compare every generated Action channel with pre-bake world transforms."""
    import bpy
    key = (start_frame, end_frame, only_selected, tuple(object_names or ()), sample_step, tolerance)
    if key not in _BAKE_REFERENCES:
        raise ValueError("No corresponding source samples in the active Blender process")
    context, frames, originals, copies, reference = _BAKE_REFERENCES[key]
    scene = bpy.context.scene
    if _bake_context(bpy) != context:
        raise ValueError("The scene, selection or timeline changed since the bake")
    actions = set()
    errors = 0
    for index, (name, source_identity) in enumerate(originals):
        source = scene.objects.get(name)
        target, copy_id = copies[index]
        clone = scene.objects.get(target)
        if not source or _source_motion_identity(source) != source_identity:
            raise ValueError("Source animation or binding changed: " + name)
        if not clone or clone.session_uid != copy_id or clone == source or not clone.animation_data:
            raise ValueError("Baked object is missing or was replaced: " + target)
        clip = clone.animation_data.action
        if (not clip or clip == getattr(source.animation_data, "action", None)
                or clip.session_uid in actions or clip.users != 1 + int(getattr(clip, "use_fake_user", False))):
            raise ValueError("Expected an independent baked Action")
        actions.add(clip.session_uid)
        curves = _bake_curves(clone, frames)
        expected = reference[index]
        offset = 0
        for frame in frames:
            for matrix in _baked_matrices(clone, curves, frame):
                for row in matrix:
                    for value in row:
                        if not math.isfinite(value) or offset >= len(expected):
                            raise ValueError("Invalid or unexpected sampled motion")
                        errors += abs(value - expected[offset]) > tolerance
                        offset += 1
        if offset != len(expected):
            raise ValueError("Baked animation did not cover all requested bones and frames")
    return {"matrix_errors": errors, "independent_actions": len(actions) == len(originals) > 0}


def bake_keyframes(
    start_frame: int, end_frame: int, only_selected: bool = True,
    object_names: list[str] | None = None, sample_step: int = 1,
    tolerance: float = 1e-4,
) -> dict[str, Any]:
    """Bake evaluated object/bone motion on export copies and compare it.

    The source objects, Actions, constraints, drivers and NLA remain intact.
    Copies have independent Actions, no parent and muted constraint/driver/NLA
    contributions, so a successful setter cannot conceal double evaluation.
    This verifies transform motion at sampled frames, not mesh, B-bone, shape
    key, simulation or external-file interchange fidelity.
    """
    import bpy
    from bpy_extras import anim_utils

    if type(start_frame) is not int or type(end_frame) is not int or end_frame<start_frame:
        raise ValueError('Provide an ordered integer start_frame/end_frame range')
    if type(only_selected) is not bool or type(sample_step) is not int or not 1<=sample_step<=100:
        raise ValueError('only_selected must be Boolean; sample_step must be an integer from 1 to 100')
    if type(tolerance) not in (int,float) or not math.isfinite(tolerance) or not 0<tolerance<=0.01:
        raise ValueError('tolerance must be a finite positive matrix tolerance no greater than 0.01')
    if object_names is not None:
        if not isinstance(object_names,list) or not object_names or any(not isinstance(n,str) or not n for n in object_names):
            raise ValueError('object_names must be a nonempty list of exact object names')
        if len(object_names)!=len(set(object_names)):
            raise ValueError('object_names must be unique')
        objects=[bpy.data.objects.get(name) for name in object_names]
        if any(obj is None for obj in objects):raise ValueError('An explicitly requested object does not exist')
    else:
        objects=list(bpy.context.selected_objects if only_selected else bpy.context.scene.objects)
    if not objects or len(objects)>64:raise ValueError('Choose between 1 and 64 objects for one bake')
    if bpy.context.mode!='OBJECT':raise ValueError('Leave edit/pose mode before baking a complete export rig')
    if any(obj.name not in bpy.context.view_layer.objects for obj in objects):
        raise ValueError('Every bake target must belong to the active view layer')
    if any(obj.type not in {'ARMATURE','MESH','EMPTY','CAMERA','LIGHT'} for obj in objects):
        raise ValueError('This transform baker supports armatures, meshes, empties, cameras and lights')
    if any(obj.animation_data and obj.animation_data.use_tweak_mode for obj in objects):
        raise ValueError('Leave NLA tweak mode before baking export copies')
    frames=list(range(start_frame,end_frame+1,sample_step))
    if frames[-1]!=end_frame:frames.append(end_frame)
    bones={obj.name:[bone.name for bone in obj.pose.bones] if obj.pose else [] for obj in objects}
    if len(frames)>1000 or len(frames)*sum(1+len(bones[obj.name]) for obj in objects)>50_000:
        raise ValueError('Narrow the clip/targets: one bake supports 1,000 samples and 50,000 sampled transforms')

    scene=bpy.context.scene
    saved_frame,saved_subframe=scene.frame_current,scene.frame_subframe
    source_state = [(obj.name, _source_motion_identity(obj)) for obj in objects]
    context = _bake_context(bpy)
    copies=[];collection=None
    original_actions={action.as_pointer() for action in bpy.data.actions}
    try:
        reference={}
        for frame in frames:
            scene.frame_set(frame)
            depsgraph=bpy.context.evaluated_depsgraph_get()
            reference[frame]=[_evaluated_transforms(obj,depsgraph,bones[obj.name]) for obj in objects]
        collection=bpy.data.collections.new('TC_BakedAnimation')
        scene.collection.children.link(collection)
        for obj in objects:
            clone=obj.copy()
            copies.append(clone)
            clone.name=obj.name+'_Baked'
            collection.objects.link(clone)
            clone.select_set(False)
        from array import array
        # Bind the sampled source to the allocated clone IDs before any keys are authored.
        key = (start_frame, end_frame, only_selected, tuple(object_names or ()), sample_step, tolerance)
        samples = [array("f", (value for frame in frames for matrix in reference[frame][i]
                               for row in matrix for value in row)) for i in range(len(objects))]
        _BAKE_REFERENCES[key] = (context, frames, source_state, [(c.name, c.session_uid) for c in copies], samples)
        _BAKE_REFERENCES.move_to_end(key)
        while len(_BAKE_REFERENCES) > 3:
            _BAKE_REFERENCES.popitem(last=False)
        options=anim_utils.BakeOptions(only_selected=False,do_pose=True,do_object=True,
            do_visual_keying=True,do_constraint_clear=False,do_parents_clear=True,do_clean=False,
            do_location=True,do_rotation=True,do_scale=True,do_bbone=False,do_custom_props=False)
        # Blender's utility changes do_pose when it encounters a non-armature.
        # Keep mixed object/rig batches in separate groups so one empty cannot
        # silently suppress every armature's pose channels.
        action_by_object={}
        from dataclasses import replace
        for do_pose in (True,False):
            group=[obj for obj in copies if bool(obj.pose)==do_pose]
            if group:
                baked=anim_utils.bake_action_objects([(obj,None) for obj in group],frames=frames,
                    bake_options=replace(options,do_pose=do_pose))
                action_by_object.update(zip(group,baked))
        actions=[action_by_object.get(obj) for obj in copies]
        if len(actions)!=len(copies) or any(action is None for action in actions):
            raise RuntimeError('Blender did not create every requested baked Action')
        for clone in copies:
            for constraint in clone.constraints:constraint.mute=True
            if clone.pose:
                for bone in clone.pose.bones:
                    for constraint in bone.constraints:constraint.mute=True
            for driver in clone.animation_data.drivers:driver.mute=True
            for track in clone.animation_data.nla_tracks:track.mute=True
            clone.animation_data.action_influence=1.0
            clone.animation_data.action_blend_type='REPLACE'
            clone.animation_data.action_extrapolation='HOLD'
            # Clear inherited NLA time mapping on the isolated export Action.
            clone.animation_data.use_nla=False
        bpy.context.view_layer.update()
        maximum_error=0.0
        for frame in frames:
            scene.frame_set(frame)
            depsgraph=bpy.context.evaluated_depsgraph_get()
            for index,(source,clone) in enumerate(zip(objects,copies)):
                observed=_evaluated_transforms(clone,depsgraph,bones[source.name])
                for actual,expected in zip(observed,reference[frame][index]):
                    error=max(abs(actual[row][col]-expected[row][col]) for row in range(4) for col in range(4))
                    if not all(math.isfinite(actual[row][col]) for row in range(4) for col in range(4)):
                        raise RuntimeError('Non-finite evaluated transform in baked motion')
                    maximum_error=max(maximum_error,error)
                    if error>tolerance:
                        raise RuntimeError(f'Baked motion differs from {source.name} at frame {frame}: matrix error {error:.6g}, tolerance {tolerance:.6g}')
        return {'ok':True,'verified':True,'start_frame':start_frame,'end_frame':end_frame,
            'only_selected':only_selected,'sample_step':sample_step,'sample_count':len(frames),
            'maximum_matrix_error':maximum_error,'tolerance':tolerance,'source_preserved':True,
            'source_objects':[obj.name for obj in objects],'baked_objects':[obj.name for obj in copies],
            'actions':[action.name for action in actions],'collection':collection.name,
            'verification_scope':'Evaluated object/bone world transforms at sampled frames. Mesh deformation, B-bones, shape keys and exported-file fidelity are not qualified.'}
    except Exception:
        created_actions=[obj.animation_data.action for obj in copies if obj.animation_data and obj.animation_data.action
            and obj.animation_data.action.as_pointer() not in original_actions]
        for clone in copies:bpy.data.objects.remove(clone,do_unlink=True)
        for action in set(created_actions):
            if action.users==0:bpy.data.actions.remove(action)
        if collection is not None:bpy.data.collections.remove(collection)
        raise
    finally:
        scene.frame_set(saved_frame,subframe=saved_subframe)


__all__ = ["bake_keyframes", "set_keyframe", "inspect_keyframe"]

def inspect_nla_motion(object_name: str, start_frame: int, end_frame: int) -> dict[str, Any]:
    """Compare isolated NLA tracks over a shared range. Temporarily changes time and track mutes."""
    import bpy
    obj = bpy.context.view_layer.objects.get(object_name)
    if obj is None or obj.type != 'ARMATURE':
        raise ValueError("Select a visible armature in the current view layer")
    data = obj.animation_data
    if not data or data.action or data.use_tweak_mode or not data.use_nla:
        raise ValueError("Requires NLA playback without an active action or tweak mode")
    tracks = list(data.nla_tracks)
    bones = [b.name for b in obj.data.bones if b.use_deform]
    count = end_frame - start_frame + 1
    if not bones or not 2 <= len(tracks) <= 16 or not 2 <= count <= 120 or count*len(tracks)*(len(bones)+1)>30000:
        raise ValueError("Use 2–16 tracks and 2–120 frames within 30000 sampled transforms")
    if any(t.is_solo or t.is_property_readonly('mute') or not any(
            not s.mute and s.frame_start <= start_frame and s.frame_end >= end_frame for s in t.strips)
           for t in tracks):
        raise ValueError("Each editable track needs an unmuted strip covering the range and solo off")
    from array import array
    scene = bpy.context.scene
    frame, sub = scene.frame_current, scene.frame_subframe
    original = [t.mute for t in tracks]
    samples = {}
    try:
        for target in tracks:
            for t in tracks:
                t.mute = t != target
            values = samples[target.name] = array('f')
            for i in range(start_frame, end_frame+1):
                scene.frame_set(i)
                if any(t.mute != (t != target) for t in tracks):
                    raise RuntimeError("Track isolation changed during playback")
                for matrix in _evaluated_transforms(obj, bpy.context.evaluated_depsgraph_get(), bones):
                    for row in matrix:
                        values.extend(row)
    finally:
        failures = []
        for index, (track, mute) in enumerate(zip(tracks, original)):
            try:
                track.mute = mute
            except Exception as exc:
                failures.append(f"track {index}: {exc}")
        try:
            scene.frame_set(frame, subframe=sub)
            if scene.frame_current != frame or abs(scene.frame_subframe - sub) > 1e-6:
                failures.append("timeline changed during restoration")
            if [t.mute for t in data.nla_tracks] != original:
                failures.append("track mute states changed during restoration")
        except Exception as exc:
            failures.append(str(exc))
        if failures:
            raise RuntimeError("NLA inspection could not restore playback state: " + ", ".join(failures))
    pairs = [[a,b] for i,a in enumerate(samples) for b in list(samples)[i+1:]
             if all(abs(x-y)<=1e-5 for x,y in zip(samples[a],samples[b]))]
    return dict(matching_track_pairs=pairs, sampled_frames=count, deform_bones=len(bones),
                scope="Matching sampled world transforms only. Confirm intended motion before editing constraints.")

def _channel_insert_state(object_name):
    import bpy
    state = _duplicate_keys_state(object_name, None, None, require_selection=False)
    obj = state['obj']
    if bpy.context.active_object != obj:
        raise ValueError('Active animation object changed')
    targets = {}
    for curve in state['curves']:
        if not curve.select:
            continue
        if (curve.lock or curve.hide or curve.mute or curve.modifiers or curve.sampled_points
                or (curve.group and (curve.group.lock or curve.group.mute))):
            raise ValueError('Select editable, visible channels without modifiers')
        if any(abs(k.co.x-state['frame']) < .011 for k in curve.keyframe_points):
            raise ValueError('A selected channel already has a key at this frame')
        path, index = curve.data_path, curve.array_index
        current, setter, owner, _ = _property_target(obj, path)
        if owner != obj:
            raise ValueError('Only active object channels are supported')
        value = list(current) if hasattr(current, '__len__') and not isinstance(current, str) else current
        state['restore_values'][path] = (setter, value)
        number = value[index] if isinstance(value, list) else value
        if type(number) not in (float, int) or not math.isfinite(number):
            raise ValueError('Select numeric channels')
        targets[path,index] = float(number)
    if not 1 <= len(targets) <= 128:
        raise ValueError('Select 1 to 128 channels')
    return state, targets


def preview_channel_insert(object_name):
    state, targets = _channel_insert_state(object_name)
    return dict(ok=True, context_fingerprint=state['fingerprint'], frame=state['frame'],
                channels=[[p,i,v] for (p,i),v in targets.items()])


def insert_selected_channels(object_name, expected_context_fingerprint):
    """Insert current values on selected F-curves only, without editor operators."""
    state, targets = _channel_insert_state(object_name)
    if state['fingerprint'] != expected_context_fingerprint:
        raise ValueError('Action or selection changed since preview')
    curves = {(c.data_path,c.array_index):c for c in state['curves']}
    original = [r for r in state['records'] if r['identity'] in targets]
    try:
        for key, value in targets.items():
            curve = curves[key]
            curve.keyframe_points.insert(state['frame'], value, options={'FAST'})
            curve.update()
        _refresh_key_evaluation(state)
        after = _duplicate_keys_state(object_name,None,None,require_selection=False)
        if after['context'] != state['context']:
            raise RuntimeError('Active animation context changed')
        for old,new in zip(state['records'],after['records'],strict=True):
            key = old['identity']
            if key not in targets:
                if old != new:
                    raise RuntimeError('Unselected channel changed')
                continue
            coords = sorted([tuple(k['co']) for k in old['points']] + [(state['frame'], targets[key])])
            actual = [tuple(k['co']) for k in new['points']]
            if len(coords)!=len(actual) or any(abs(x-y)>1e-5 for a,b in zip(coords,actual) for x,y in zip(a,b)):
                raise RuntimeError('Key readback mismatch')
        audit = dict(context=state['context'],curve_hash=_key_hash(after['records']))
        checkpoint = _remember_key_checkpoint(_key_checkpoint(state,original,audit['curve_hash'],after['fingerprint']))
    except Exception:
        _restore_key_records(curves,original)
        _refresh_key_evaluation(state)
        for setter,value in state['restore_values'].values():
            setter(value)
        if _channel_insert_state(object_name)[0]['fingerprint'] != state['fingerprint']:
            raise RuntimeError('Could not confirm animation rollback')
        raise
    return dict(ok=True, inserted=len(targets), audit=audit, checkpoint_id=checkpoint)


def _path_spacing(track, count, spacing):
    import bpy
    import hashlib
    import math
    path=bpy.context.scene.objects[track]
    cars=sorted(bpy.context.selected_objects,key=lambda o:o.name)
    if (len(cars)!=count or not 2<=count<=128 or not math.isfinite(spacing) or spacing<=0
            or path.type!='CURVE' or path.modifiers or path.parent or path.animation_data
            or path.data.animation_data or path.data.shape_keys or path.constraints or len(path.data.splines)!=1):
        raise ValueError('Choose the requested cars and one static unmodified track')
    spline=path.data.splines[0]
    scale=path.matrix_world.to_scale()
    if spline.type!='POLY' or spline.use_cyclic_u or min(scale)<=0 or max(scale)-min(scale)>1e-6:
        raise ValueError('Use an open polyline with uniform scale')
    length=spline.calc_length()*scale.x
    if length<=0:
        raise ValueError('Empty track')
    state=[path.as_pointer(),tuple(tuple(v) for v in path.matrix_world),spacing,
           tuple(tuple(p.co) for p in spline.points)]
    curves=[]
    for car in cars:
        ad=car.animation_data
        if (car.parent or car.library or car.override_library or len(car.constraints)!=1 or not ad
                or not ad.action or ad.action.library or ad.action.users!=1 or ad.drivers or ad.nla_tracks
                or car.location.length>1e-6 or car.delta_location.length>1e-6):
            raise ValueError('Requires separate editable actions and zero location offsets')
        con=car.constraints[0]
        if (con.type!='FOLLOW_PATH' or con.target!=path or not con.use_fixed_location
                or con.mute or con.influence!=1):
            raise ValueError('Expected one active fixed-location Follow Path per car')
        curves_for_car=active_action_curves(car)
        if len(curves_for_car)!=1 or curves_for_car[0].data_path!=con.path_from_id('offset_factor'):
            raise ValueError('Expected only keyed path progress on each action')
        curve=curves_for_car[0]
        if curve.modifiers or curve.lock or curve.mute or not 2<=len(curve.keyframe_points)<=1000:
            raise ValueError('Expected editable unmodified offset curves')
        state.append((car.as_pointer(),ad.action.as_pointer(),[(tuple(k.co),k.interpolation,k.easing,
                     tuple(k.handle_left),tuple(k.handle_right)) for k in curve.keyframe_points]))
        curves.append(curve)
    curves.sort(key=lambda c:c.keyframe_points[0].co.y,reverse=True)
    frames=[k.co.x for k in curves[0].keyframe_points]
    for i,curve in enumerate(curves):
        if [k.co.x for k in curve.keyframe_points]!=frames:
            raise ValueError('Cars must share key times')
        for a,b in zip(curves[0].keyframe_points,curve.keyframe_points):
            if not 0<=b.co.y<=1 or abs((a.co.y-b.co.y)*length-spacing*i)>max(.0001,spacing*.0001):
                raise ValueError('Keyed positions conflict with requested spacing')
    return curves,length,hashlib.sha256(repr(state).encode()).hexdigest()


def preview_path_spacing(track,count,spacing):
    curves,length,stamp=_path_spacing(track,count,spacing)
    return dict(ok=True,read_only=True,context_fingerprint=stamp,track_length=length,cars=len(curves))


def inspect_path_spacing(track,count,spacing):
    curves,length,_=_path_spacing(track,count,spacing)
    keys=curves[0].keyframe_points
    error=max(abs((a.evaluate(t)-b.evaluate(t))*length-spacing)
              for left,right in zip(keys,list(keys)[1:]) for t in [(left.co.x+right.co.x)/2]
              for a,b in zip(curves,curves[1:]))
    return dict(ok=error<=max(.0001,spacing*.0001) and all(
        k.interpolation=='LINEAR' for c in curves for k in list(c.keyframe_points)[:-1]),max_error=error)


def apply_path_spacing(track,count,spacing,expected_context_fingerprint):
    curves,_,stamp=_path_spacing(track,count,spacing)
    if stamp!=expected_context_fingerprint:
        raise ValueError('Track or animation changed. Preview again.')
    saved=[(k,k.interpolation) for curve in curves for k in list(curve.keyframe_points)[:-1]]
    try:
        for key,_ in saved:
            key.interpolation='LINEAR'
        for curve in curves:
            curve.update()
        result=inspect_path_spacing(track,count,spacing)
        if not result['ok']:
            raise RuntimeError('Path spacing verification failed')
        return result
    except Exception:
        for key,mode in saved:
            key.interpolation=mode
        for curve in curves:
            curve.update()
        raise
