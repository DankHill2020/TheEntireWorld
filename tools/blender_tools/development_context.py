"""Bounded read-only object and node evidence for the shared development planner."""
from __future__ import annotations

import array
import hashlib
import json
import math
import os


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _identity(value):
    return {"name": value.name_full, "uid": str(getattr(value, "session_uid", value.as_pointer())),
            "library": value.library.filepath if getattr(value, "library", None) else ""}


def _custom_items(value):
    method = getattr(value, "items", None)
    if not callable(method):
        return []
    try:
        return method()
    except TypeError as exc:
        # bpy_struct exposes items() even on RNA types (including Array
        # modifiers) that cannot own ID properties. Their normal RNA fields
        # remain readable; absence of optional custom storage is not failure.
        if "doesn't support IDProperties" not in str(exc):
            raise
        return []


def _plain(value, depth=0):
    if value is None or isinstance(value, (bool, int, str)):
        return value[:2000] if isinstance(value, str) else value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Non-finite context value")
        return value
    if hasattr(value, "name_full") and hasattr(value, "as_pointer"):
        return _identity(value)
    if depth >= 3:
        return str(type(value).__name__)
    if hasattr(value, "items"):
        pairs = list(_custom_items(value))
        if len(pairs) > 128:
            raise ValueError("Too many nested custom properties for bounded context.")
        return {str(key): _plain(item, depth + 1) for key, item in pairs}
    try:
        return [_plain(item, depth + 1) for item in list(value)[:64]]
    except TypeError:
        return str(value)[:200]


def _properties(value, *, read_budget=None, include_custom=True):
    result = {}
    for prop in value.bl_rna.properties:
        if read_budget is not None:
            read_budget['properties']+=1
            if read_budget['properties']>65536:
                raise ValueError('Pose-constraint revision exceeds 65536 RNA fields; use focused native inspection')
        if prop.identifier == "rna_type" or prop.is_readonly or prop.type == "COLLECTION":
            continue
        result[prop.identifier] = _plain(getattr(value, prop.identifier))
    if include_custom and hasattr(value, "items"):
        result["custom"] = {str(key): _plain(item) for key, item in _custom_items(value) if key != "_RNA_UI"}
    return result


def _transform_channels(obj):
    fields=('location','rotation_euler','rotation_quaternion','rotation_axis_angle','scale',
        'delta_location','delta_rotation_euler','delta_rotation_quaternion','delta_scale')
    return {'rotation_mode':obj.rotation_mode,**{field:list(getattr(obj,field)) for field in fields
        if hasattr(obj,field)}}


def _stored_object_transform(obj):
    # Authored inputs also catch a just-written transform before Blender has
    # refreshed its cached world matrix. Nothing requests depsgraph evaluation.
    return {'channels':_transform_channels(obj),'parent':_identity(obj.parent) if obj.parent else None,
        'parent_type':obj.parent_type,'parent_bone':obj.parent_bone,
        'matrix_parent_inverse':[list(row) for row in obj.matrix_parent_inverse]}


def _reference_subtarget(owner,member):
    field={'target':'subtarget','pole_target':'pole_subtarget','space_object':'space_subtarget'}.get(member)
    return getattr(owner,field,'') if field else ''


def _pose_constraint_revision(obj):
    """Hash bounded authored constraints/direct targets without model payload bloat.

    Foreign target bones include their stored ancestor local/rest transforms
    and constraint settings. This is not evaluated deformation or an unlimited
    transitive dependency/driver snapshot.
    """
    import bpy
    budget={'properties':0};states={};targets={};bone_revisions={};rows=[]

    def constraint_state(owner):
        key=owner.as_pointer()
        if key in states:return states[key]
        if len(states)>=1024:
            raise ValueError('Pose-constraint revision exceeds 1024 constraints; use focused native inspection')
        result={'name':owner.name,'type':owner.type,
            'properties':_properties(owner,read_budget=budget,include_custom=False)}
        inputs=[]
        def references(item):
            for prop in item.bl_rna.properties:
                if prop.identifier=='rna_type' or prop.type!='POINTER':continue
                target=getattr(item,prop.identifier)
                if isinstance(target,bpy.types.Object):
                    inputs.append((prop.identifier,target,_reference_subtarget(item,prop.identifier)))
        references(owner)
        for prop in owner.bl_rna.properties:
            if prop.type!='COLLECTION':continue
            if owner.type!='ARMATURE' or prop.identifier!='targets':
                raise ValueError('Unsupported pose-constraint collection for revision: '+prop.identifier)
            entries=owner.targets
            if len(entries)>32:
                raise ValueError('Armature constraint exceeds 32 targets; use focused native inspection')
            result['targets']=[]
            for entry in entries:
                result['targets'].append(_properties(entry,read_budget=budget,include_custom=False))
                references(entry)
        states[key]=(result,inputs)
        return states[key]

    def target_state(target,subtarget):
        key=(target.as_pointer(),subtarget)
        if key in targets:return key
        if len(targets)>=256:
            raise ValueError('Pose-constraint revision exceeds 256 direct target identities; use focused native inspection')
        value={'identity':_identity(target),'type':target.type,'data':_identity(target.data) if target.data else None,
            'world':[list(row) for row in target.matrix_world],
            'stored_transform':_stored_object_transform(target)}
        if target.type=='ARMATURE' and subtarget:
            if target.mode=='EDIT':
                raise ValueError('A foreign constraint target armature is in Edit mode; finish that edit before planning')
            bone=target.pose.bones.get(subtarget)
            value['bone_exists']=bone is not None
            chain=[];parent_revision=None;parent_depth=0
            while bone is not None:
                bone_key=(target.as_pointer(),bone.name)
                if bone_key in bone_revisions:
                    parent_revision,parent_depth=bone_revisions[bone_key]
                    if len(chain)+parent_depth>256:
                        raise ValueError('Constraint target ancestor revision exceeds its bounded scope')
                    break
                if len(chain)>=256 or len(bone_revisions)+len(chain)>=2048:
                    raise ValueError('Constraint target ancestor revision exceeds its bounded scope')
                chain.append((bone_key,{'name':bone.name,'parent':bone.parent.name if bone.parent else None,
                    'matrix_basis':[list(row) for row in bone.matrix_basis],
                    'channels':_transform_channels(bone),
                    'rest_matrix':[list(row) for row in bone.bone.matrix_local],
                    'constraints':[constraint_state(owner)[0] for owner in bone.constraints]}))
                bone=bone.parent
            for bone_key,authored in reversed(chain):
                parent_revision=_digest({**authored,'parent_revision':parent_revision})
                parent_depth+=1
                bone_revisions[bone_key]=(parent_revision,parent_depth)
            value['bone_ancestor_revision']=parent_revision
        targets[key]=_digest(value)
        return key

    for bone in obj.pose.bones:
        for owner in bone.constraints:
            state,inputs=constraint_state(owner)
            revision={'bone':bone.name,'constraint':state,'targets':[]}
            for member,target,subtarget in inputs:
                # Own bone/rest/local-pose changes already participate in the
                # enclosing armature revision; avoid recursive rig snapshots.
                revision['targets'].append({'member':member,'identity':_identity(target),'subtarget':subtarget,
                    'state':targets[target_state(target,subtarget)] if target!=obj else 'same_armature'})
            rows.append(revision)
    return {'fingerprint':_digest(rows),'constraint_count':len(rows),'direct_target_count':len(targets)}


def _mesh_signature(mesh):
    if len(mesh.vertices) > 500000:
        raise ValueError("Mesh exceeds the bounded context limit; inspect a smaller target.")
    digest = hashlib.sha256()
    for collection, attribute, width, kind in ((mesh.vertices, "co", 3, "f"),
            (mesh.edges, "vertices", 2, "i"), (mesh.loops, "vertex_index", 1, "i"),
            (mesh.polygons, "loop_total", 1, "i"), (mesh.polygons, "material_index", 1, "i"),
            (mesh.polygons, "use_smooth", 1, "b")):
        values = array.array(kind, [0]) * (len(collection) * width)
        collection.foreach_get(attribute, values)
        digest.update(values.tobytes())
    return {"vertices": len(mesh.vertices), "edges": len(mesh.edges), "polygons": len(mesh.polygons),
            "base_geometry_sha256": digest.hexdigest()}


def _shape_key_signature(obj):
    """Hash complete bounded key coordinates; disclose focused selection data."""
    keys = obj.data.shape_keys
    if keys is None:
        return None
    if obj.mode == 'EDIT':
        raise ValueError('Shape-key context needs Object mode; Edit-mode vertex data needs focused native inspection')
    blocks = list(keys.key_blocks)
    if len(blocks) > 256:
        raise ValueError('Shape keys exceed 256 blocks; inspect a focused deformation target')
    total = sum(len(key.data) for key in blocks)
    if total > 2000000:
        raise ValueError('Shape keys exceed 256 blocks or two million points; inspect a focused deformation target')
    selected = [vertex.index for vertex in obj.data.vertices if vertex.select]
    selection_hash = _digest(selected)
    rows = []
    for index, key in enumerate(blocks):
        coordinates = array.array('f', [0]) * (len(key.data) * 3)
        key.data.foreach_get('co', coordinates)
        row = {'name':key.name, 'point_count':len(key.data),
            'coordinates_sha256':hashlib.sha256(coordinates.tobytes()).hexdigest(),
            'relative_key':key.relative_key.name if key.relative_key else None,
            'vertex_group':key.vertex_group, 'value':float(key.value), 'mute':bool(key.mute),
            'lock_shape':bool(key.lock_shape),
            'slider_min':float(key.slider_min), 'slider_max':float(key.slider_max),
            'interpolation':key.interpolation, 'frame':float(key.frame),
            'member_path':'data.shape_keys.key_blocks['+json.dumps(key.name)+']',
            'native_type':'bpy.types.'+key.bl_rna.identifier}
        if index < 8:
            row['selected_points'] = [{'index':i, 'co':list(coordinates[3*i:3*i+3])}
                for i in selected[:32] if i < len(key.data)]
        rows.append(row)
    return {'identity':_identity(keys), 'use_relative':keys.use_relative,
        'eval_time':float(keys.eval_time), 'active_key_index':obj.active_shape_key_index,
        'show_only_active_key':obj.show_only_shape_key, 'key_count':len(rows), 'keys':rows,
        'selected_vertices':selected[:128], 'selected_vertex_count':len(selected),
        'selected_vertices_complete':len(selected)<=128, 'selection_fingerprint':selection_hash,
        'selected_point_details_complete':len(rows)<=8 and len(selected)<=32,
        'animation':_animation_signature(keys),
        'scope':'All bounded key coordinates and relative-key/slider/mask names, selected vertex revision and active Key Action. Selected coordinates are limited to eight keys and 32 vertices; excludes mask weight values, drivers, NLA blending and evaluated deformation.'}


def _tree(tree):
    if len(tree.nodes) > 512:
        raise ValueError("Node graph exceeds 512 nodes; request a narrower graph.")
    interface=getattr(tree,'interface',None)
    if interface is not None and len(interface.items_tree)>256:
        raise ValueError('Node interface exceeds 256 items; inspect a focused graph')
    items=list(interface.items_tree) if interface is not None else []
    nodes = [];control_points=0
    for node in tree.nodes:
        properties = _properties(node)
        for field in ("select", "show_options", "show_preview", "show_texture", "hide", "width", "location", "color", "use_custom_color", "label", "parent"):
            properties.pop(field, None)
        row = {"name": node.name, "type": node.bl_idname, "properties": properties, "inputs": [], "outputs": []}
        mapping = getattr(node, 'mapping', None)
        if mapping is not None and hasattr(mapping, 'curves'):
            count=sum(len(curve.points) for curve in mapping.curves);control_points+=count
            if count>1024 or control_points>4096:
                raise ValueError('Node curve mapping exceeds 1024 points; inspect a focused control')
            row['curve_mapping']={'properties':_properties(mapping),'curves':[
                {'properties':_properties(curve),'points':[{'location':_plain(point.location),
                    'handle_type':point.handle_type} for point in curve.points]} for curve in mapping.curves]}
        ramp = getattr(node, 'color_ramp', None)
        if ramp is not None and hasattr(ramp, 'elements'):
            control_points+=len(ramp.elements)
            if len(ramp.elements)>256 or control_points>4096:
                raise ValueError('Node color ramp exceeds 256 elements; inspect a focused control')
            row['color_ramp']={'properties':_properties(ramp),'elements':[
                {'position':float(element.position),'color':_plain(element.color)} for element in ramp.elements]}
        for field in ("inputs", "outputs"):
            for socket in getattr(node, field):
                item = {"name": socket.name, "identifier": socket.identifier, "type": socket.bl_idname}
                if hasattr(socket, "default_value"):
                    item["default"] = _plain(socket.default_value)
                row[field].append(item)
        nodes.append(row)
    return {"identity": _identity(tree), "nodes": nodes,
        'interface_sockets':[{'identifier':item.identifier,'name':item.name,'in_out':item.in_out,
            'socket_type':item.socket_type,'properties':_properties(item)} for item in items if item.item_type=='SOCKET'],
        "selected_nodes": [node.name for node in tree.nodes if node.select],
        "active_node": tree.nodes.active.name if tree.nodes.active else None, "links": [
        {"from_node": link.from_node.name, "from_socket": link.from_socket.identifier,
         "to_node": link.to_node.name, "to_socket": link.to_socket.identifier} for link in tree.links]}


def _hair_curves_signature(obj):
    """Hash bounded stored Curves attributes; never evaluate or sample a groom."""
    if obj.mode=='EDIT':
        raise ValueError('Hair-curve context needs stored Object-mode geometry; inspect Edit mode separately')
    data=obj.data;points=len(data.points);curves=len(data.curves)
    if points>200000 or curves>20000 or len(data.attributes)>64:
        raise ValueError('Hair context exceeds 200000 points, 20000 curves or 64 attributes; inspect a focused groom')
    offsets=array.array('i',[0])*len(data.curve_offset_data)
    data.curve_offset_data.foreach_get('value',offsets)
    if len(offsets)!=curves+1 or offsets[0]!=0 or offsets[-1]!=points or any(a>b for a,b in zip(offsets,offsets[1:])):
        raise ValueError('Hair-curve offsets are incomplete or inconsistent')
    formats={'FLOAT':('value','f',1),'INT':('value','i',1),'INT8':('value','i',1),
        'BOOLEAN':('value','b',1),'FLOAT_VECTOR':('vector','f',3),'FLOAT2':('vector','f',2),
        'FLOAT_COLOR':('color','f',4),'BYTE_COLOR':('color','f',4)}
    attributes=[];position=None;scalars=0;geometry=hashlib.sha256(offsets.tobytes())
    for attribute in sorted(data.attributes,key=lambda item:item.name):
        fmt=formats.get(attribute.data_type)
        if fmt is None:
            raise ValueError('Hair attribute type needs focused native inspection: '+attribute.data_type)
        member,kind,width=fmt;count=len(attribute.data);scalars+=count*width
        if scalars>1000000:
            raise ValueError('Hair context exceeds one million attribute components; inspect a focused groom')
        values=array.array(kind,[0])*(count*width)
        if count:attribute.data.foreach_get(member,values)
        if kind=='f' and not all(math.isfinite(value) for value in values):
            raise ValueError('Hair context contains non-finite attribute values')
        metadata={'name':attribute.name,'domain':attribute.domain,'data_type':attribute.data_type,
            'element_count':count,'components_per_element':width,
            'member_path':'data.attributes['+json.dumps(attribute.name)+'].data',
            'values_sha256':hashlib.sha256(values.tobytes()).hexdigest()}
        attributes.append(metadata);geometry.update(_digest(metadata).encode())
        if attribute.name=='position' and fmt==('vector','f',3):position=values
    if position is None or len(position)!=points*3:
        raise ValueError('Hair position attribute is unavailable or inconsistent')
    samples=[]
    for index in range(min(curves,8)):
        start,end=offsets[index:index+2]
        samples.append({'curve_index':index,'point_count':end-start,
            'root':list(position[3*start:3*start+3]) if end>start else None,
            'tip':list(position[3*(end-1):3*end]) if end>start else None})
    return {'curve_count':curves,'point_count':points,'geometry_sha256':geometry.hexdigest(),
        'attributes':attributes,'strand_samples':samples,'strand_sample_list_complete':curves<=8,
        'surface':_identity(data.surface) if data.surface else None,'surface_uv_map':data.surface_uv_map,
        'scope':'Stored hair Curves offsets and complete bounded supported numeric attributes; root/tip samples for up to eight curves. Excludes surface geometry/vertex-group weights, evaluated groom, collisions, density and rendered appearance.'}


def _curve(curve):
    if sum(len(s.bezier_points) + len(s.points) for s in curve.splines) > 1000:
        raise ValueError("Curve exceeds the bounded control-point limit.")
    return {"resolution_u": curve.resolution_u, "dimensions": curve.dimensions, "splines": [
        {"type": s.type, "cyclic": s.use_cyclic_u, "resolution_u": s.resolution_u,
         "bezier": [{"co": list(p.co), "left": list(p.handle_left), "right": list(p.handle_right),
                     "left_type": p.handle_left_type, "right_type": p.handle_right_type} for p in s.bezier_points],
         "points": [list(p.co) for p in s.points]} for s in curve.splines]}


def _animation_signature(obj):
    import bpy
    from blender_tools.animation import active_action_curves
    data = getattr(obj, "animation_data", None)
    action = getattr(data, "action", None)
    if action is None:
        return None
    curves = active_action_curves(obj)
    if len(curves) > 2048 or sum(len(curve.keyframe_points) for curve in curves) > 50000:
        raise ValueError("Active Action exceeds the bounded keyframe context limit; narrow the animation edit")
    rows = []
    for curve in curves:
        rows.append({"path": curve.data_path, "index": curve.array_index, "mute": curve.mute, "selected": curve.select,
            "extrapolation": curve.extrapolation, "modifiers": [{"type": mod.type, "properties": _properties(mod)} for mod in curve.modifiers],
            "keys": [{"co": list(point.co), "left": list(point.handle_left), "right": list(point.handle_right),
                "left_type": point.handle_left_type, "right_type": point.handle_right_type,
                "interpolation": point.interpolation, "easing": point.easing,
                "amplitude": point.amplitude, "back": point.back, "period": point.period,
                "selected_control": point.select_control_point, "selected_left": point.select_left_handle,
                "selected_right": point.select_right_handle} for point in curve.keyframe_points]})
    rows.sort(key=lambda row: (row["path"], row["index"]))
    selected_channels = [{"path": row["path"], "index": row["index"]} for row in rows if row["selected"]]
    for channel in selected_channels[:128]:
        try:
            value=obj.path_resolve(channel['path'])
            if hasattr(value,'__len__') and not isinstance(value,str):value=value[channel['index']]
            channel['current_value']=_plain(value)
        except (AttributeError,KeyError,IndexError,TypeError,ValueError) as exc:
            channel['value_error']=str(exc)[:200]
    selected_keys = []
    selected_key_count = 0
    for row in rows:
        for point in row["keys"]:
            if point["selected_control"] or point["selected_left"] or point["selected_right"]:
                selected_key_count += 1
                if len(selected_keys) < 64:
                    selected_key={"path": row["path"], "index": row["index"], "frame": point["co"][0],
                        "control": point["selected_control"], "left": point["selected_left"], "right": point["selected_right"]}
                    if len(selected_keys)<16:
                        selected_key.update(value=point['co'][1],co=point['co'],handle_left=point['left'],handle_right=point['right'],
                            handle_left_type=point['left_type'],handle_right_type=point['right_type'],interpolation=point['interpolation'])
                    selected_keys.append(selected_key)
    return {"action": _identity(action), "slot_handle": getattr(getattr(data, "action_slot", None), "handle", None),
        "fingerprint": _digest({"channels": rows, "frame": bpy.context.scene.frame_current, "subframe": bpy.context.scene.frame_subframe,
            "selected_channel_values":selected_channels[:128]}),
        "current_frame": bpy.context.scene.frame_current, "current_subframe": bpy.context.scene.frame_subframe,
        "selected_channels": selected_channels[:128], "selected_channel_count": len(selected_channels),
        "selected_channels_complete": len(selected_channels) <= 128,
        "selected_keys": selected_keys, "selected_key_count": selected_key_count,
        "selected_keys_complete": selected_key_count <= 64,
        "selected_key_details_complete": selected_key_count <= 16,
        "selected_key_details_count":min(selected_key_count,16),
        "channels_complete": len(rows) <= 24,
        "channels": [{"path": row["path"], "index": row["index"], "selected": row["selected"], "key_count": len(row["keys"]),
            "frame_range": [row["keys"][0]["co"][0], row["keys"][-1]["co"][0]] if row["keys"] else []} for row in rows[:24]],
        "channel_count": len(rows), "scope": "Active Action keys, handles, interpolation, scalar modifier settings, channel/key selection and current time; excludes NLA blending and drivers. Incomplete selection lists require focused inspection before editing those selections."}


def _armature_signature(obj):
    import bpy
    editing = obj.mode == 'EDIT'
    bones = list(obj.data.edit_bones if editing else obj.data.bones)
    if len(bones)>2048:raise ValueError('Armature exceeds the bounded bone context limit; inspect a focused rig target')
    structure=[{'name':b.name,'parent':b.parent.name if b.parent else None,'head':list(b.head if editing else b.head_local),
        'tail':list(b.tail if editing else b.tail_local),'use_deform':b.use_deform,
        'matrix':[list(row) for row in (b.matrix if editing else b.matrix_local)]} for b in bones]
    pose=[{'name':b.name,'matrix_basis':[list(row) for row in b.matrix_basis],
        'channels':_transform_channels(b)} for b in obj.pose.bones]
    constraints=_pose_constraint_revision(obj)
    users=bpy.data.user_map(subset={obj}).get(obj,set())
    meshes=[item for item in users if isinstance(item,bpy.types.Object) and item.type=='MESH'
        and any(m.type=='ARMATURE' and m.object==obj for m in item.modifiers)]
    meshes.sort(key=lambda item: (item.name_full, item.library.filepath if item.library else ''))
    # Blender 5 moved Object/Pose-mode selection from Bone to PoseBone.
    # EditBone selection remains independent and must be read in Edit Mode.
    selected = [b.name for b in bones if (b.select if editing else
        getattr(obj.pose.bones.get(b.name), 'select', getattr(b, 'select', False)))]
    active = (obj.data.edit_bones if editing else obj.data.bones).active
    collection = 'data.edit_bones' if editing else 'data.bones'
    return {'mode':obj.mode,'data_users':obj.data.users,'data_is_editable':obj.data.is_editable,
        'bone_count':len(bones),'bones':[dict(
        {key:value for key,value in row.items() if key!='matrix'},
        native_type='bpy.types.EditBone' if editing else 'bpy.types.Bone',
        member_path=collection+'['+json.dumps(row['name'])+']',
        writable_properties={'use_deform':{'type':'boolean','value':row['use_deform'],
            'description':bones[index].bl_rna.properties['use_deform'].description}}
            if not bones[index].is_property_readonly('use_deform') else {})
            for index,row in enumerate(structure[:128])],
        'bones_complete':len(bones)<=128,'structure_fingerprint':_digest(structure),
        'pose_fingerprint':_digest({'local_pose':pose,'constraints':constraints['fingerprint']}),
        'pose_constraint_count':constraints['constraint_count'],
        'pose_constraint_direct_target_count':constraints['direct_target_count'],
        'selected_bones':selected[:128],'selected_bone_count':len(selected),'selected_bones_complete':len(selected)<=128,
        'active_bone':active.name if active else None,
        'skinned_objects':[{'identity':_identity(item),'vertex_groups':[g.name for g in item.vertex_groups][:256],
            'groups_complete':len(item.vertex_groups)<=256} for item in meshes[:32]],
        'skinned_objects_complete':len(meshes)<=32,
        'scope':'Bone hierarchy/rest, local channels/pose and authored pose-constraint/direct-target revisions, plus linked deform-group names. Read constraint details with scene.inspect_dependencies and include_pose_constraints=true. Excludes pose-bone custom control properties, target geometry, unlimited transitive dependencies, drivers, weights and evaluated deformation.'}


def _related_object_transforms(obj):
    """Read direct object dependencies without evaluating their geometry."""
    import bpy
    related = {}

    def add(target, role):
        if isinstance(target, bpy.types.Object) and target != obj:
            key = str(target.as_pointer())
            if key not in related:
                if len(related) >= 256:
                    raise ValueError('Too many direct object dependencies; use focused native inspection')
                related[key] = {'identity': _identity(target), 'type': target.type,
                                'matrix_world': [list(row) for row in target.matrix_world],
                                '_stored_transform':_stored_object_transform(target),
                                'native_access':_native_access(target), 'roles': []}
            related[key]['roles'].append(role)

    add(obj.parent, 'parent')
    for family, owners in (('modifier', obj.modifiers), ('constraint', obj.constraints)):
        for owner in owners:
            for prop in owner.bl_rna.properties:
                if prop.type == 'POINTER' and prop.identifier != 'rna_type':
                    add(getattr(owner, prop.identifier), family + ':' + owner.name + '.' + prop.identifier)
    rows = sorted(related.values(), key=lambda item: (item['identity']['name'], item['identity']['uid']))
    return {'objects': [{key:value for key,value in row.items() if key!='_stored_transform'} for row in rows[:16]],
            'count': len(rows), 'details_complete': len(rows) <= 16,
            'fingerprint': _digest(rows),
            'scope': 'Direct parent/modifier/constraint object identities and world transforms, with authored local/delta/parent-transform revisions hashed. No dependent geometry or transitive graph evaluation.'}


def inspect_object_dependencies(targets=None, max_objects=32, max_edges=128, max_depth=4,
                                include_pose_constraints=False, pose_bones=None):
    """Walk authored object references without requesting evaluated geometry.

    A reference cycle is evidence to investigate, not proof of a Blender depsgraph
    cycle: different modifier inputs can depend on transforms or geometry, and
    disabled modifiers are included. Pose-bone constraints are an explicit,
    bounded extension; a bone filter is scoped to one exact root armature.
    Drivers, node graphs and general collection inputs require separate
    inspection. This snapshot is not an edit freshness binding.
    """
    import bpy
    from collections import deque

    for value, maximum, label in ((max_objects,64,'max_objects'),(max_edges,256,'max_edges'),(max_depth,16,'max_depth')):
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError(f'{label} must be an integer from 1 to {maximum}')
    if type(include_pose_constraints) is not bool:
        raise ValueError('include_pose_constraints must be a Boolean')
    pose_bones=[] if pose_bones is None else pose_bones
    if (not isinstance(pose_bones,(list,tuple)) or len(pose_bones)>32
            or any(not isinstance(name,str) or not name or len(name)>1024 for name in pose_bones)):
        raise ValueError('pose_bones must contain at most 32 exact bone names')
    if pose_bones and not include_pose_constraints:
        raise ValueError('A pose_bones filter requires include_pose_constraints=true')
    pose_bones=list(dict.fromkeys(pose_bones))
    if targets is None or isinstance(targets,(list,tuple)) and not targets:
        targets=[obj.name_full for obj in bpy.context.selected_objects]
        if not targets and bpy.context.view_layer.objects.active:
            targets=[bpy.context.view_layer.objects.active.name_full]
    if not isinstance(targets,(list,tuple)) or not targets or len(targets)>16 or any(not isinstance(name,str) or not name for name in targets):
        raise ValueError('Name one to sixteen exact objects or select focused targets')
    names=list(dict.fromkeys(targets));queue=deque();objects={};depths={};edges=[];frontier=[]

    def add(obj,depth):
        key=str(obj.as_pointer())
        if key not in objects:
            if len(objects)>=max_objects:
                raise ValueError('Object dependency budget exceeded; no partial graph returned')
            objects[key]=obj;depths[key]=depth;queue.append(key)
        return key

    roots=[];owners_scanned=0;properties_scanned=0;pose_bones_scanned=0;pose_constraints=[]
    for name in names:
        obj=bpy.data.objects.get(name)
        if obj is None or obj.name_full!=name:
            raise ValueError('Expected an exact native object identity: '+name)
        roots.append(add(obj,0))
    if pose_bones and (len(roots)!=1 or objects[roots[0]].type!='ARMATURE'):
        raise ValueError('A pose_bones filter needs one exact root armature')
    while queue:
        key=queue.popleft();obj=objects[key];depth=depths[key]
        if depth>=max_depth:
            frontier.append(key)
            continue
        references=[]
        if obj.parent is not None:references.append((obj.parent,'parent',True,True))
        families=[('modifiers',obj.modifiers,None),('constraints',obj.constraints,None)]
        if include_pose_constraints and obj.type=='ARMATURE' and (not pose_bones or key==roots[0]):
            bones=[obj.pose.bones.get(name) for name in pose_bones] if pose_bones else obj.pose.bones
            if any(bone is None for bone in bones):
                raise ValueError('A requested pose bone is missing; no partial graph returned')
            pose_bones_scanned+=len(bones)
            if pose_bones_scanned>256:
                raise ValueError('Pose-bone scan exceeds 256 bones; use pose_bones on one root armature')
            families.extend(('pose.bones['+json.dumps(bone.name)+'].constraints',bone.constraints,bone.name) for bone in bones)
        for family,owners,bone_name in families:
            for owner in owners:
                owners_scanned+=1
                if owners_scanned>256:
                    raise ValueError('Object dependency owner budget exceeded; no partial graph returned')
                if len(references)>max_edges:
                    raise ValueError('Object reference budget exceeded; no partial graph returned')
                owner_path=family+'['+json.dumps(owner.name)+']'
                def scan_properties(item,path):
                    nonlocal properties_scanned
                    settings={};collections=[]
                    for prop in item.bl_rna.properties:
                        properties_scanned+=1
                        if properties_scanned>8192:
                            raise ValueError('Object dependency property budget exceeded; no partial graph returned')
                        if prop.identifier=='rna_type':continue
                        if prop.type=='COLLECTION':collections.append(prop.identifier)
                        if bone_name is not None and not prop.is_readonly and prop.type!='COLLECTION':
                            settings[prop.identifier]=_plain(getattr(item,prop.identifier))
                        if prop.type!='POINTER':continue
                        target=getattr(item,prop.identifier)
                        if isinstance(target,bpy.types.Object):
                            detail={'owner_bone':bone_name} if bone_name is not None else {}
                            if prop.identifier in {'target','pole_target','space_object'}:
                                detail['subtarget']=_reference_subtarget(item,prop.identifier)
                            references.append((target,path+'.'+prop.identifier,
                                bool(getattr(owner,'show_viewport',not getattr(owner,'mute',False))),
                                bool(getattr(owner,'show_render',not getattr(owner,'mute',False))),detail))
                            if len(references)>max_edges:
                                raise ValueError('Object reference budget exceeded; no partial graph returned')
                    return settings,collections
                settings,collections=scan_properties(owner,owner_path)
                if bone_name is not None:
                    row={'object':key,'bone':bone_name,'name':owner.name,'type':owner.type,
                        'native_type':'bpy.types.'+owner.bl_rna.identifier,'member_path':owner_path,
                        'properties':settings,'collection_inputs_complete':True}
                    for collection in collections:
                        if collection!='targets' or owner.type!='ARMATURE':
                            row['collection_inputs_complete']=False
                            row.setdefault('uninspected_collections',[]).append(collection)
                            continue
                        values=getattr(owner,collection)
                        if len(values)>32:
                            raise ValueError('Armature constraint exceeds 32 targets; use focused native inspection')
                        targets_snapshot=[]
                        for index,item in enumerate(values):
                            target_settings,_=scan_properties(item,owner_path+'.targets['+str(index)+']')
                            targets_snapshot.append(target_settings)
                        row['targets']=targets_snapshot
                    pose_constraints.append(row)
                del scan_properties
        for reference in references:
            target,path,viewport,render=reference[:4]
            detail=reference[4] if len(reference)>4 else {}
            if len(edges)>=max_edges:
                raise ValueError('Object dependency edge budget exceeded; no partial graph returned')
            edges.append({'source':key,'target':add(target,depth+1),'member_path':path,
                'viewport_enabled':viewport,'render_enabled':render,**detail})
    # Strongly connected components avoid an exponential enumeration of paths.
    adjacency={key:[] for key in objects}
    for edge in edges:
        # A bone targeting a control in its own armature is normal. Object-level
        # SCCs cannot establish bone evaluation cycles within that armature.
        if not (edge.get('owner_bone') is not None and edge['source']==edge['target']):
            adjacency[edge['source']].append(edge['target'])
    indices={};low={};stack=[];on_stack=set();cycles=[]
    def visit(key):
        indices[key]=low[key]=len(indices);stack.append(key);on_stack.add(key)
        for target in adjacency[key]:
            if target not in indices:
                visit(target);low[key]=min(low[key],low[target])
            elif target in on_stack:low[key]=min(low[key],indices[target])
        if low[key]==indices[key]:
            component=[]
            while True:
                target=stack.pop();on_stack.remove(target);component.append(target)
                if target==key:break
            if len(component)>1 or key in adjacency[key]:cycles.append(sorted(component))
    for key in objects:
        if key not in indices:visit(key)
    del visit  # Break the recursive closure promptly between repeated reads.
    identities={key:_identity(obj) for key,obj in objects.items()}
    # Session UIDs, rather than addresses, make the serialized graph stable.
    uid={key:identity['uid'] for key,identity in identities.items()}
    nodes=sorted([{'identity':identities[key],'type':obj.type,
        'data':_identity(obj.data) if obj.data else None,'depth':depths[key]} for key,obj in objects.items()],key=lambda row:row['identity']['uid'])
    links=sorted([{**edge,'source':uid[edge['source']],'target':uid[edge['target']]} for edge in edges],
        key=lambda edge:(edge['source'],edge['member_path'],edge['target']))
    result={'ok':True,'read_only':True,'host':'blender','schema':'tech_connector.blender_object_references.v1',
        'roots':[uid[key] for key in roots],'nodes':nodes,'edges':links,
        'reference_cycle_components':sorted([sorted(uid[key] for key in group) for group in cycles]),
        'depth_frontier':sorted(uid[key] for key in frontier),'traversal_complete':not frontier,
        'limits':{'objects':max_objects,'edges':max_edges,'depth':max_depth,'owners':256,'rna_properties':8192},
        'scope':'Authored parent, modifier and object-level constraint Object pointers, including disabled owners. Reference cycles are potential dependency issues, not evaluated depsgraph proof. Excludes pose-bone constraints, drivers, node graphs, collections, materials and geometry. No edit freshness binding.'}
    if include_pose_constraints:
        result.update(schema='tech_connector.blender_object_references.v2',
            pose_constraints=[{**row,'object':uid[row['object']]} for row in pose_constraints],
            pose_constraint_scope='Named bones on the root armature only' if pose_bones else 'All visited armatures within scan limits',
            pose_bones_scanned=pose_bones_scanned,
            scope='Authored parent/modifier/object and opted-in pose-bone constraint Object pointers and pose-constraint settings, including Armature multi-target inputs and muted owners. Same-armature bone edges do not enter object SCCs. Object reference cycles are not native depsgraph proof. Excludes bone dependency-cycle analysis, drivers, node graphs, general collections, materials and geometry. No edit freshness binding.')
        result['limits'].update(pose_bones=256,armature_constraint_targets=32)
    result['fingerprint']=_digest(result)
    return result


def _native_access(obj):
    """Separate observation aliases from actual installed Blender RNA paths."""
    rna = getattr(obj, 'bl_rna', None)
    if rna is None:
        return {}
    root = 'bpy.data.objects[' + json.dumps(obj.name_full) + ']'
    members = ['modifiers', 'constraints', 'vertex_groups', 'animation_data']
    data = getattr(obj, 'data', None)
    if data is not None:
        members.append('data')
    if obj.type == 'ARMATURE':
        members.extend(['data.bones', 'pose.bones'])
    if obj.type == 'CURVES':
        members.extend(['data.curves','data.position_data','data.curve_offset_data','data.attributes','data.surface','data.surface_uv_map'])
    if obj.type == 'MESH' and obj.data.shape_keys is not None:
        members.extend(['data.vertices', 'data.shape_keys.key_blocks'])
    animation = obj.animation_data
    writable_matrix = (obj.is_editable and not obj.library and not obj.override_library
        and not obj.is_property_readonly('matrix_world') and not obj.constraints
        and not any((*obj.lock_location, *obj.lock_rotation, *obj.lock_scale))
        and not (animation and (animation.action or animation.drivers or animation.nla_tracks)))
    access={'native_type':'bpy.types.'+rna.identifier, 'root':root,
            'data_type':'bpy.types.'+data.bl_rna.identifier if data is not None else None,
            'members':members,
            'properties':{'matrix_world':{'type':'matrix4','writable':bool(writable_matrix),
                'description':'Complete world-space transform, including parent compensation. '
                    'Changing it does not bake or change mesh geometry. Constrained, animated, locked or linked targets require explicit native authoring.'}},
            'scope':'Verified RNA members relative to root. Context sections armature, animation and mesh are summaries, not Object members.'}
    if obj.type=='CURVES':
        import bpy
        geometry_set=getattr(bpy.types,'GeometrySet',None)
        if callable(getattr(geometry_set,'from_evaluated_object',None)):
            access['evaluated_component_readback']={
                'class':'bpy.types.GeometrySet','method':'from_evaluated_object','component':'mesh',
                'description':'Inspect the installed method signature, then read the mesh component from an evaluated object. Curves.to_mesh is not a general multi-component geometry reader. The mesh component can be absent; nested instances and rendered appearance need separate checks.'}
    return access


def collect_development_context(targets=None, max_objects=8, max_chars=14000, allow_missing=False, material_targets=None, candidate_targets=None):
    """Inspect named objects or the current selection without changing UI state.

    Fingerprints cover the declared fields below, not an entire .blend file or
    arbitrary animation/deformation state. Unsupported or oversized reads fail
    explicitly instead of supplying an incomplete edit binding.
    """
    import bpy
    limit = max(1, min(int(max_objects), 16))
    budget = max(2000, min(int(max_chars), 48000))
    names = list(dict.fromkeys(targets or ([] if material_targets else [obj.name_full for obj in bpy.context.selected_objects])))
    material_names = list(dict.fromkeys(material_targets or []))
    if not names and not material_names and bpy.context.view_layer.objects.active:
        names = [bpy.context.view_layer.objects.active.name_full]
    hints=[] if candidate_targets is None else candidate_targets;resolved=[];unmatched=[]
    if (not isinstance(hints,(list,tuple)) or len(hints)>16
            or any(not isinstance(name,str) or not name.strip() or len(name)>1024 for name in hints)):
        return {'ok':False,'safe_to_bind':False,'error':'Use up to sixteen literal candidate object names'}
    for name in dict.fromkeys(hints):
        obj=bpy.data.objects.get(name)
        if obj is not None and obj.name_full==name:
            resolved.append(obj.name_full)
            if obj.name_full not in names:names.append(obj.name_full)
        else:unmatched.append(name)
    if len(names) + len(material_names) > limit:
        return {"ok": False, "error": "Select fewer objects or name explicit targets before planning an edit."}
    result = {"ok": True, "host": "blender", "schema": "tech_connector.dcc_development_context.v1",
        "scene_identity": {"pid": os.getpid(), "file": bpy.data.filepath,
            "version":getattr(getattr(bpy, 'app', None), 'version_string', ''), "scene": _identity(bpy.context.scene)},
        "target_names": names, "material_names": material_names, "objects": [], "materials": [], "node_graphs": [], "fingerprints": {}, "errors": [],
        "missing_targets": [], "allow_missing": bool(allow_missing),
        "missing_materials": [],
        "truncated": False, "read_only": True, "safe_to_bind": hasattr(bpy.context.scene, "session_uid"),
        "fingerprint_scope": "Object identity/stored local/delta/world transforms, direct parent/modifier/constraint target transform revisions, constraints, modifier settings, base mesh positions/topology, bounded shape-key coordinates/settings/selection and Key Actions, legacy curve control points, stored hair Curves offsets/numeric attributes, armature rest/local channels/pose and authored pose-constraint/direct-target revisions and deform-group names, active Action keys and collected node graphs including curve mappings, color ramps and interface socket defaults; excludes pose-bone custom control properties, target geometry, unlimited transitive dependencies, NLA blending, drivers, mesh UVs and evaluated deformation."}
    if hints:
        result['candidate_resolution']={'resolved_objects':resolved,'unmatched_hints':unmatched,
            'scope':'Read-only exact object-name hints. Unmatched strings may be non-object values or aliases; they are not missing-target evidence or permission to create/edit anything.'}
    groups = {}
    for name in material_names:
        material = bpy.data.materials.get(name)
        if material is None and allow_missing:
            result["missing_materials"].append(name)
            result["fingerprints"]["material:" + name] = "absent"
            continue
        if material is None or material.name_full != name:
            result["errors"].append("Expected exactly one material: " + name)
            continue
        row = {"identity": _identity(material), "properties": _properties(material)}
        result["materials"].append(row)
        result["fingerprints"]["material:" + name] = _digest(row)
        result["safe_to_bind"] &= hasattr(material, "session_uid")
        if material.node_tree:
            groups[str(material.node_tree.as_pointer())] = material.node_tree
    for name in names:
        matches = [obj for obj in bpy.data.objects if obj.name_full == name]
        if not matches and bpy.data.objects.get(name) is not None:
            result["errors"].append("The object lookup resolves a different linked/aliased identity: " + name)
            continue
        if not matches and allow_missing:
            result["missing_targets"].append(name)
            result["fingerprints"]["object:" + name] = "absent"
            continue
        if len(matches) != 1:
            result["errors"].append("Expected exactly one object: " + name)
            continue
        obj = matches[0]
        try:
            row = {"identity": _identity(obj), "type": obj.type, 'native_access':_native_access(obj),
                "matrix_world": [list(vector) for vector in obj.matrix_world],
                "transform": _transform_channels(obj),
                "matrix_parent_inverse":[list(row) for row in obj.matrix_parent_inverse],
                "parent": _identity(obj.parent) if obj.parent else None,
                "data": _identity(obj.data) if obj.data else None,
                "custom": {str(key): _plain(item) for key, item in obj.items() if key != "_RNA_UI"},
                "data_properties": _properties(obj.data) if obj.data else {},
                "materials": [{"identity": _identity(slot.material) if slot.material else None, "link": slot.link,
                               "properties": _properties(slot.material) if slot.material else {}} for slot in obj.material_slots],
                "modifiers": [{"name": mod.name, "type": mod.type,
                    "native_type": 'bpy.types.'+mod.bl_rna.identifier, "properties": _properties(mod)} for mod in obj.modifiers]}
            row["constraints"] = [{"name": constraint.name, "type": constraint.type, "native_type": 'bpy.types.'+constraint.bl_rna.identifier,
                "properties": _properties(constraint)} for constraint in obj.constraints]
            row['related_objects'] = _related_object_transforms(obj)
            row["animation"] = _animation_signature(obj)
            if obj.type == "MESH":
                row["mesh"] = _mesh_signature(obj.data)
                if obj.data.shape_keys is not None:
                    row['shape_keys'] = _shape_key_signature(obj)
            elif obj.type == "CURVE":
                row["curve"] = _curve(obj.data)
            elif obj.type == 'CURVES':
                row['hair_curves']=_hair_curves_signature(obj)
            elif obj.type == 'ARMATURE':
                row['armature']=_armature_signature(obj)
            for mod in obj.modifiers:
                if getattr(mod, "node_group", None):
                    groups[str(mod.node_group.as_pointer())] = mod.node_group
            for slot in obj.material_slots:
                if slot.material and slot.material.node_tree:
                    groups[str(slot.material.node_tree.as_pointer())] = slot.material.node_tree
            result["objects"].append(row)
            result["safe_to_bind"] &= hasattr(obj, "session_uid")
            result["fingerprints"]["object:" + name] = _digest(row)
        except Exception as exc:
            result["errors"].append(name + ": " + str(exc))
    pending = list(groups.values())
    visited = set()
    while pending:
        tree = pending.pop(0)
        key = str(tree.as_pointer())
        if key in visited:
            continue
        visited.add(key)
        if len(visited) > 8:
            result["errors"].append("Too many related node graphs; narrow the object selection.")
            break
        try:
            row = _tree(tree)
            result["node_graphs"].append(row)
            result["safe_to_bind"] &= hasattr(tree, "session_uid")
            result["fingerprints"]["graph:" + key] = _digest(row)
            pending += [node.node_tree for node in tree.nodes if getattr(node, "node_tree", None)]
        except Exception as exc:
            result["errors"].append(tree.name + ": " + str(exc))
    if result["errors"]:
        result.update(ok=False, safe_to_bind=False)
    if len(json.dumps(result)) > budget:
        # Fingerprints cover the fully inspected graphs even when the model
        # initially receives only inventories. Keep usable object controls and
        # disclose exact graph details on demand, as in the Unreal adapter.
        result.update(truncated=True, node_graphs=[{"identity": row["identity"],
            "node_count": len(row["nodes"]), "link_count": len(row["links"]), "details_complete": False}
            for row in result["node_graphs"]],
            graph_detail_instruction="These graph outlines omit pins and wiring. Request scene.development_context for the exact object with max_chars=48000 before editing existing node graphs.")
    if len(json.dumps(result)) > budget:
        return {"ok": False, "safe_to_bind": False, "truncated": True,
                "error": "Object details exceed the bounded context budget. Narrow the selection."}
    return result


def collect_project_context_batch(cursor=0, batch_size=128, focus=None):
    """Inventory relationships without reading meshes or evaluated geometry.

    Each batch is bounded. These discovery hints never replace exact edit
    fingerprints from collect_development_context.
    """
    import bpy
    entries = []
    for kind, collection in (("object", bpy.data.objects), ("material", bpy.data.materials),
            ("node_graph", bpy.data.node_groups), ("mesh", bpy.data.meshes),
            ("armature", bpy.data.armatures), ("animation", bpy.data.actions)):
        entries.extend((kind + ":" + item.name_full, kind, item) for item in collection)
    entries.sort(key=lambda row: row[0])
    start, size = max(0, int(cursor)), max(1, min(256, int(batch_size)))
    page = entries[start:start + size]
    focus_keys = set(list(focus or [])[:2])
    focused = [row for row in entries if row[0] in focus_keys or row[2].name_full in focus_keys][:2]
    focused_keys = {row[0] for row in focused}
    selected_entries = page + [row for row in focused if row not in page]
    records = []
    for key, kind, item in selected_entries:
        dependencies, properties = [], {}
        if kind == "object":
            properties = {"type": item.type, "matrix_world": [list(row) for row in item.matrix_world]}
            if item.parent:
                dependencies.append({"target": "object:" + item.parent.name_full, "relation": "parent"})
            if item.data:
                data_kind = {"MESH": "mesh", "ARMATURE": "armature"}.get(item.type, "data")
                dependencies.append({"target": data_kind + ":" + item.data.name_full, "relation": "data"})
            for slot in item.material_slots:
                if slot.material:
                    dependencies.append({"target": "material:" + slot.material.name_full, "relation": "material"})
            properties["modifiers"] = [{"name": mod.name, "type": mod.type} for mod in item.modifiers]
            for mod in item.modifiers:
                if getattr(mod, "node_group", None):
                    dependencies.append({"target": "node_graph:" + mod.node_group.name_full, "relation": "modifier"})
        tree = item.node_tree if kind == "material" and item.use_nodes else item if kind == "node_graph" else None
        if tree is not None:
            # Counts and nested references are inexpensive discovery evidence.
            # Exact sockets/defaults are collected only for actual edit targets.
            properties.update(nodes=len(tree.nodes), links=len(tree.links))
            for node in tree.nodes:
                if getattr(node, "node_tree", None):
                    dependencies.append({"target": "node_graph:" + node.node_tree.name_full, "relation": "node_group"})
        if kind == "material":
            properties.update(diffuse_color=list(item.diffuse_color), roughness=float(item.roughness), metallic=float(item.metallic))
        if key in focused_keys:
            trees = [tree] if tree is not None else []
            if kind == "object":
                trees += [slot.material.node_tree for slot in item.material_slots if slot.material and slot.material.use_nodes]
            properties["focused_graph_fingerprints"] = {value.name_full: _digest(_tree(value)) for value in trees[:4]}
        record = {"key": key, "name": item.name_full, "kind": kind, "identity": _identity(item),
            "properties": properties, "dependencies": dependencies[:64]}
        record["fingerprint"] = _digest(record)
        records.append(record)
    return {"ok": True, "schema": "tech_connector.project_context_batch.v1", "host": "blender",
        "identity": {"pid": os.getpid(), "file": bpy.data.filepath, "scene": _identity(bpy.context.scene)},
        "cursor": start, "next_cursor": start + len(page), "complete": start + len(page) >= len(entries),
        "catalog_revision": _digest([row[0] for row in entries]),
        "total": len(entries), "records": records[:len(page)],
        "focused_records": [row for row in records if row["key"] in focused_keys],
        "selected": ["object:" + obj.name_full for obj in bpy.context.selected_objects],
        "coverage": "Object transforms, identities and asset relationships; material controls and graph counts. Geometry, animation curves and graph defaults require focused live inspection.",
        "read_only": True, "authorizes_edits": False}


def inspect_material(material_name, objects=None):
    """Independently read shader color and actual named-object assignments."""
    import bpy
    material = bpy.data.materials.get(material_name)
    if material is None:
        return {"ok": False, "error": "Material does not exist: " + material_name}
    color = list(material.diffuse_color)
    if material.use_nodes:
        shaders = [node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"]
        if len(shaders) == 1:
            color = list(shaders[0].inputs["Base Color"].default_value)
    assigned = []
    if objects:
        bpy.context.view_layer.update()
    for name in objects or []:
        obj = bpy.data.objects.get(name)
        if not obj or not any(slot.material == material for slot in obj.material_slots):
            continue
        if obj.type in {"MESH", "CURVE"}:
            evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
            mesh = evaluated.to_mesh()
            try:
                if mesh is None or len(mesh.polygons) > 500000:
                    raise ValueError("Material inspection requires a bounded evaluated surface")
                used = {mesh.materials[poly.material_index].original for poly in mesh.polygons
                    if poly.material_index < len(mesh.materials) and mesh.materials[poly.material_index] is not None}
                if used != {material}:
                    continue
            finally:
                evaluated.to_mesh_clear()
        assigned.append(name)
    return {"ok": True, "material_name": material.name_full, "color": color,
        'identity':_identity(material),
        'assigned_object_identities':[_identity(bpy.data.objects[name]) for name in assigned],
        "assigned_objects": assigned, "read_only": True,
        'assignment_scope':'Only the requested named objects; an empty list does not inspect assignments.'}
