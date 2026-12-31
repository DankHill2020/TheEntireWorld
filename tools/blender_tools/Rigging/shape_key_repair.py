"""Guarded selected-point shape repair through the existing Blender registry."""
from __future__ import annotations

import array
import copy
import hashlib
import json
import math
import struct
import uuid
import zlib
from collections import OrderedDict
from contextlib import contextmanager

from blender_tools.development_context import _mesh_signature, collect_development_context

_CHECKPOINTS = OrderedDict()
_ACTIVE_KEYS = set()


@contextmanager
def _guard_shape_changes(key_uid):
    """Blender can invoke other operations from update callbacks on its main thread."""
    if key_uid in _ACTIVE_KEYS:
        raise RuntimeError('Shape repair or verification already in progress on this datablock')
    _ACTIVE_KEYS.add(key_uid)
    try:
        yield
    finally:
        _ACTIVE_KEYS.remove(key_uid)


def _digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def _source_identity(obj, keys):
    return {'object_name': obj.name_full, 'object_uid': str(obj.session_uid),
            'mesh_uid': str(obj.data.session_uid), 'key_uid': str(keys.session_uid)}


def _source_keys(state):
    """Never follow a name to a replacement object, mesh or Key datablock."""
    import bpy
    obj = bpy.data.objects.get(state['identity']['object_name'])
    keys = getattr(getattr(obj, 'data', None), 'shape_keys', None)
    if keys is None or _source_identity(obj, keys) != state['identity']:
        raise RuntimeError('Shape sample source changed during evaluation')
    return keys.key_blocks


def _source_key(state, name):
    key = _source_keys(state).get(name)
    if key is None or key.as_pointer() != state['key_pointers'][name]:
        raise RuntimeError('Shape key replaced during evaluation: ' + name)
    return key


def _shape_binding(keys):
    """Ordered native identities for a same-process preview or checkpoint."""
    return [(key.name, key.as_pointer(), key.relative_key.as_pointer() if key.relative_key else None)
            for key in keys.key_blocks]


def _sample_frame():
    import bpy

    scene = bpy.context.scene
    return scene.session_uid, bpy.context.view_layer.as_pointer(), scene.frame_current, scene.frame_subframe


def _shape_coordinates(key):
    values = array.array('f', [0]) * (len(key.data) * 3)
    key.data.foreach_get('co', values)
    return values


def _topology_counts(mesh):
    return len(mesh.vertices), len(mesh.edges), len(mesh.loops), len(mesh.polygons)


def _connectivity(mesh):
    """Identify vertex correspondence without including the deformation itself."""
    digest = hashlib.sha256(struct.pack('<I', len(mesh.vertices)))
    for elements, attribute, width in ((mesh.edges, 'vertices', 2),
                                       (mesh.loops, 'vertex_index', 1),
                                       (mesh.polygons, 'loop_total', 1)):
        values = array.array('i', [0]) * (len(elements) * width)
        elements.foreach_get(attribute, values)
        digest.update(struct.pack('<I', len(elements)))
        digest.update(values)
    return digest.digest()


def _state(object_name, indices=None):
    import bpy
    obj=bpy.data.objects.get(object_name)
    if (obj is None or obj.type!='MESH' or obj.mode!='OBJECT' or not obj.is_editable
            or obj.library or obj.override_library or obj.data.users!=1 or not obj.data.is_editable):
        raise ValueError('Choose one local editable single-user mesh in Object mode')
    keys=obj.data.shape_keys
    if (keys is None or not keys.use_relative or keys.users!=1 or keys.library or keys.override_library
            or not keys.is_editable or not 2<=len(keys.key_blocks)<=32):
        raise ValueError('This repair requires 2 to 32 local editable relative shape keys')
    n=len(obj.data.vertices)
    if n>100000 or sum(len(k.data) for k in keys.key_blocks)>1000000:
        raise ValueError('Focus this repair below 100,000 mesh vertices and one million key points')
    if obj.show_only_shape_key:
        raise ValueError('Disable Show Only Shape Key before sampling the combined deformation')
    animation=keys.animation_data
    if animation and (animation.drivers or any(not track.mute for track in animation.nla_tracks)):
        raise ValueError('Driven or active NLA shape values require a separate evaluated repair')
    selected=([v.index for v in obj.data.vertices if v.select] if indices is None else indices)
    if (not isinstance(selected,list) or not 1<=len(selected)<=2048 or len(set(selected))!=len(selected)
            or any(type(i) is not int or not 0<=i<n for i in selected)):
        raise ValueError('Select 1 to 2,048 mesh vertices')
    selected=sorted(selected)
    if len(selected)*3*(len(keys.key_blocks)-1)>100000:
        raise ValueError('Reduce the selection or key count below 100,000 sampled points')
    reference=keys.reference_key
    for key in keys.key_blocks:
        if len(key.data)!=n or (key!=reference and key.lock_shape):
            raise ValueError('Every shape must have matching topology and editable selected points: '+key.name)
    frame = _sample_frame()
    context=collect_development_context(targets=[obj.name_full],max_chars=48000)
    if not context.get('ok') or not context.get('safe_to_bind') or context.get('truncated'):
        raise ValueError('The complete bounded deformation context could not be read')
    arrays={}
    for key in keys.key_blocks:
        values = _shape_coordinates(key)
        if any(not math.isfinite(v) for v in values):raise ValueError('Shape coordinates must be finite')
        arrays[key.name]=values
    protected=copy.deepcopy(context)
    protected.pop('fingerprints',None)
    for row in protected['objects'][0]['shape_keys']['keys']:
        row.pop('coordinates_sha256',None);row.pop('selected_points',None)
    weights=hashlib.sha256();entries=0
    for vertex in obj.data.vertices:
        for group in vertex.groups:
            entries+=1
            if entries>1000000:raise ValueError('Skin weights exceed the bounded repair audit')
            weights.update(struct.pack('<IIf',vertex.index,group.group,group.weight))
    protected['skin_weights_sha256']=weights.hexdigest()
    protected['rig_local_poses']={}
    for modifier in obj.modifiers:
        rig=modifier.object if modifier.type=='ARMATURE' else None
        if rig is not None:
            if len(rig.pose.bones)>2048:raise ValueError('Rig exceeds the bounded pose audit')
            protected['rig_local_poses'][str(rig.session_uid)]=[
                (bone.name,[list(row) for row in bone.matrix_basis]) for bone in rig.pose.bones]
    identity = _source_identity(obj, keys)
    # The Key datablock can survive replacement or reordering of its members.
    # Bind the vertex mapping and member identities without exposing pointers.
    binding = _shape_binding(keys)
    mesh = context['objects'][0]['mesh']
    if frame != _sample_frame():
        raise RuntimeError('Scene, view layer or timeline changed while reading shape data')
    protected['sample_frame'] = frame
    protected['shape_binding'] = _digest((reference.name, binding))
    coordinates = {name: hashlib.sha256(v).hexdigest() for name, v in arrays.items()}
    revision = _digest({
        'identity': identity, 'mesh': mesh, 'binding': protected['shape_binding'],
        'coordinates': coordinates,
    })
    protected_fingerprint = _digest(protected)
    return {'obj': obj, 'keys': keys, 'arrays': arrays, 'indices': selected, 'identity': identity,
            'key_pointers': {name: pointer for name, pointer, _ in binding}, 'binding': binding, 'mesh': mesh,
            'reference': reference.name, 'context_fingerprint': _digest({
                'object': context['fingerprints']['object:' + obj.name_full],
                'protected': protected_fingerprint, 'coordinates': revision, 'indices': selected}),
            'sample_frame': frame, 'coordinate_hashes': coordinates,
            'protected': protected_fingerprint, 'coordinate_revision': revision}


def _parameters(values,tolerance):
    if (not isinstance(values,(list,tuple)) or not 1<=len(values)<=5
            or any(type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=1 for v in values)
            or not any(v==0 for v in values)):
        raise ValueError('sample_values must contain zero and up to five finite values in [0,1]')
    if type(tolerance) not in (int,float) or not math.isfinite(tolerance) or not 0<tolerance<=.01:
        raise ValueError('tolerance must be finite and in (0,0.01]')
    return list(dict.fromkeys(float(v) if v else 0.0 for v in values)), float(tolerance)


def _refresh(obj):
    import bpy
    obj.data.update();obj.data.shape_keys.update_tag();bpy.context.view_layer.update()


def _check_sample_range(state, values):
    targets = [key for key in _source_keys(state) if key.name != state['reference']]
    if len(state['indices']) * len(values) * len(targets) > 100000:
        raise ValueError('Reduce the selection, key count or sample values below 100,000 sampled points')
    if any(not key.slider_min <= value <= key.slider_max for key in targets for value in values):
        raise ValueError('The target keys must accept every requested sample value')


def _samples(state, values):
    import bpy

    _check_sample_range(state, values)
    obj = state['obj']
    original = {key.name: {'value': key.value, 'mute': key.mute} for key in _source_keys(state)}
    expected = copy.deepcopy(original)
    targets = [name for name in original if name != state['reference']]
    counts = _topology_counts(obj.data)
    topology = _connectivity(obj.data)

    def set_field(name, field, value):
        key = _source_key(state, name)
        if getattr(key, field) != expected[name][field]:
            raise RuntimeError('Shape control changed externally: ' + name + '.' + field)
        if expected[name][field] == value:
            return
        if field == 'value' and not key.slider_min <= value <= key.slider_max:
            raise RuntimeError('Shape slider range changed during evaluation: ' + name)
        # Blender stores shape sliders as float32. Pin the requested native
        # value before assignment rather than adopting a callback's value.
        expected[name][field] = value
        setattr(key, field, value)
        if getattr(_source_key(state, name), field) != value:
            raise RuntimeError('Shape control rejected or changed: ' + name + '.' + field)

    def check_pose(evaluated=None):
        if _sample_frame() != state['sample_frame']:
            raise RuntimeError('Scene, view layer or timeline changed during shape sampling')
        if evaluated is not None and evaluated.original != obj:
            raise RuntimeError('Evaluated geometry belongs to a different source')
        # A fully evaluated mesh can have its keys baked into its points.
        # Where Blender retains the evaluated keys, check those values too.
        evaluated_keys = getattr(evaluated.data, 'shape_keys', None) if evaluated is not None else None
        for blocks in (_source_keys(state), evaluated_keys.key_blocks if evaluated_keys else None):
            if blocks is None:
                continue
            if [key.name for key in blocks] != list(state['key_pointers']):
                raise RuntimeError('Shape key membership or order changed during sampling')
            for key in blocks:
                if key.value != expected[key.name]['value'] or key.mute != expected[key.name]['mute']:
                    raise RuntimeError('Shape pose changed during evaluation: ' + key.name)
        if (state['keys'].reference_key.name != state['reference']
                or _shape_binding(state['keys']) != state['binding']):
            raise RuntimeError('Shape key replaced or rebound during sampling')

    result = {}
    check_pose()
    try:
        for name in targets:
            set_field(name, 'value', 0.0)
            set_field(name, 'mute', False)
        for name in targets:
            for value in values:
                native = struct.unpack('f', struct.pack('f', value))[0]
                set_field(name, 'value', native)
                _refresh(obj)
                check_pose()
                evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
                check_pose(evaluated)
                mesh = evaluated.to_mesh()
                try:
                    check_pose(evaluated)
                    # A modifier or callback may change the correspondence or
                    # source only while posed. Check before releasing the mesh.
                    if _topology_counts(obj.data) != counts:
                        raise RuntimeError('Source mesh topology changed during shape sampling')
                    if _topology_counts(mesh) != counts or _connectivity(mesh) != topology:
                        raise ValueError('Evaluated topology differs; selected-point correspondence is not verified')
                    if _mesh_signature(obj.data) != state['mesh']:
                        raise RuntimeError('Source mesh changed during shape sampling')
                    for key in _source_keys(state):
                        if (len(key.data) * 3 != len(state['arrays'][key.name])
                                or hashlib.sha256(_shape_coordinates(key)).hexdigest() != state['coordinate_hashes'][key.name]):
                            raise RuntimeError('Shape coordinates changed while sampling: ' + key.name)
                    coordinates=array.array('f',[0])*(len(mesh.vertices)*3);mesh.vertices.foreach_get('co',coordinates)
                    if any(not math.isfinite(v) for v in coordinates):raise ValueError('Evaluated deformation contains non-finite coordinates')
                    view=memoryview(coordinates).cast('B');digest=hashlib.sha256();start=0
                    for index in state['indices']:
                        digest.update(view[start:index*12]);start=(index+1)*12
                    digest.update(view[start:])
                    result[name+':'+str(value)]={'unselected_sha256':digest.hexdigest(),
                        'selected':[list(coordinates[3*i:3*i+3]) for i in state['indices']]}
                finally:
                    evaluated.to_mesh_clear()
                check_pose()
            set_field(name, 'value', 0.0)
    finally:
        # Restore individual owned fields. An edited slider must not prevent
        # another slider or mute flag from returning to its original value.
        conflicts = []
        cancellation = None
        for name in targets:
            for field, prior in original[name].items():
                if expected[name][field] == prior:
                    continue
                try:
                    set_field(name, field, prior)
                except Exception as exc:
                    conflicts.append(str(exc))
                except BaseException as exc:
                    # Continue independent fields, then propagate cancellation
                    # after checking the restored native values.
                    cancellation = exc
        _source_keys(state)
        _refresh(obj)
        if conflicts:
            raise RuntimeError('Shape sample restoration conflicted: ' + ', '.join(conflicts))
        check_pose()
        restored = _state(state['identity']['object_name'])
        if any(restored[field] != state[field] for field in
               ('identity', 'indices', 'coordinate_revision', 'protected', 'key_pointers')):
            raise RuntimeError('Shape source or protected data changed during sampling')
        if cancellation is not None:
            raise cancellation
    return result, restored


def _coordinate_target(state, name, *, restoring):
    key = _source_key(state, name)
    obj, keys = state['obj'], state['keys']
    current = _shape_binding(keys)
    # Stop the batch on any rebind. An unrelated change may still leave
    # individual, previously written keys safe to restore.
    if restoring:
        members = {name, state['reference']}
        changed = any(entry not in current for entry in state['binding'] if entry[0] in members)
    else:
        changed = current != state['binding']
    if (changed or obj.mode != 'OBJECT' or not obj.is_editable or obj.library or obj.override_library
            or not obj.data.is_editable or obj.data.users != 1 or keys.library or keys.override_library
            or not keys.is_editable or not keys.use_relative or keys.users != 1 or key.lock_shape
            or keys.reference_key.name != state['reference'] or _mesh_signature(obj.data) != state['mesh']
            or len(key.data) * 3 != len(state['arrays'][name])):
        raise RuntimeError('Shape write binding changed: ' + name)
    return key


def _replace_coordinates(state, name, previous, replacement, *, record=False):
    key = _coordinate_target(state, name, restoring=not record)
    current = _shape_coordinates(key)
    if not record and current == replacement:
        return
    if current != previous:
        if record:
            raise RuntimeError('Shape coordinates changed externally: ' + name)
        # A partial write or an unrelated point edit rules out bulk rollback.
        # Restore only complete, still-owned points. The caller re-reads the
        # entire baseline and reports any unresolved conflicts.
        for index in state['indices']:
            span = slice(3 * index, 3 * index + 3)
            if previous[span] == replacement[span] or current[span] != previous[span]:
                continue
            point = _coordinate_target(state, name, restoring=True).data[index]
            if tuple(point.co) == tuple(previous[span]):
                point.co = list(replacement[span])
        return
    if record:
        state['attempted'][name] = replacement
    key.data.foreach_set('co', replacement)


def _write(state, arrays):
    # Remember only attempted replacements. A callback can interrupt a batch
    # between two keys, or revise a key before rollback starts.
    state['attempted'] = {}
    for name, previous in state['arrays'].items():
        if name != state['reference'] and arrays[name] != previous:
            _replace_coordinates(state, name, previous, arrays[name], record=True)
    _refresh(state['obj'])


def _restore_coordinates(state, *, undo=False):
    conflicts = []
    cancellation = None
    for name, attempted in state.get('attempted', {}).items():
        try:
            _replace_coordinates(state, name, attempted, state['arrays'][name])
        except Exception as exc:
            conflicts.append(str(exc))
        except BaseException as exc:
            # A native setter can dispatch cancellation after committing the
            # first key. Finish still-owned rows before propagating it.
            cancellation = exc
    _source_keys(state)
    _refresh(state['obj'])
    if conflicts:
        raise RuntimeError('Shape rollback conflicted: ' + ', '.join(conflicts))
    restored = _state(state['identity']['object_name'], state['indices'] if undo else None)
    if any(restored[field] != state[field] for field in
           ('identity', 'indices', 'coordinate_revision', 'protected', 'key_pointers')):
        raise RuntimeError('Restored state differs from its baseline')
    if cancellation is not None:
        raise cancellation


def preview_shape_key_propagation(object_name: str, sample_values=None):
    values, _ = _parameters([0,.5,1] if sample_values is None else sample_values,.0001)
    state=_state(object_name)
    _check_sample_range(state, values)
    return {'ok':True,'read_only':True,'object_name':state['identity']['object_name'],
        'context_fingerprint':_digest((state['context_fingerprint'], values)),'selected_vertex_count':len(state['indices']),
        'selected_vertex_indices':list(state['indices']),
        'sample_values': values,
        'reference_key':state['reference'],'target_keys':[name for name in state['arrays'] if name!=state['reference']],
        'scope':'Copy reference coordinates only at selected mesh indices; preserve all other shape coordinates, rig, weights, animation and context.'}


def _remember(payload, *, consumed=None):
    raw=json.dumps(payload,allow_nan=False,separators=(',',':')).encode()
    if len(raw)>16*1024**2:raise ValueError('Undo data exceeds its uncompressed bound')
    data=zlib.compress(raw)
    if len(data)>8*1024**2:raise ValueError('Undo data exceeds its compressed bound')
    token=uuid.uuid4().hex;previous=_CHECKPOINTS.copy()
    try:
        if consumed is not None:
            _CHECKPOINTS.pop(consumed)
        while _CHECKPOINTS and (len(_CHECKPOINTS)>=8 or sum(map(len,_CHECKPOINTS.values()))+len(data)>16*1024**2):
            _CHECKPOINTS.popitem(last=False)
        _CHECKPOINTS[token]=data
    except BaseException:
        _CHECKPOINTS.clear();_CHECKPOINTS.update(previous);raise
    return token


def propagate_shape_key_basis(object_name: str,expected_context_fingerprint: str,sample_values=None,tolerance=.0001):
    values,tolerance=_parameters([0,.5,1] if sample_values is None else sample_values,tolerance)
    state=_state(object_name)
    if _digest((state['context_fingerprint'], values)) != expected_context_fingerprint:
        raise ValueError('Shape context or sample values changed after preview; preview again')
    with _guard_shape_changes(state['identity']['key_uid']):
        return _apply_propagation(state, values, tolerance)


def _apply_propagation(state, values, tolerance):
    object_name = state['identity']['object_name']
    before, state = _samples(state, values)
    expected={name:array.array('f',v) for name,v in state['arrays'].items()}
    for name,coordinates in expected.items():
        if name!=state['reference']:
            for index in state['indices']:coordinates[3*index:3*index+3]=state['arrays'][state['reference']][3*index:3*index+3]
    try:
        _write(state,expected)
        after=_state(object_name)
        if (any(after[field] != state[field] for field in ('protected', 'identity', 'indices', 'key_pointers'))
                or after['arrays'] != expected):
            raise RuntimeError('Shape repair changed protected data or failed exact coordinate readback')
        audit={**state['identity'],'indices':state['indices'],'coordinate_revision':after['coordinate_revision'],
            'sample_values':values,'tolerance':tolerance,
            'before_samples':{key:row['unselected_sha256'] for key,row in before.items()},
            'neutral_selected':next(row['selected'] for key,row in before.items() if key.endswith(':0.0')),
            'protected':state['protected']}
        verification = _verify_shape_samples(_freeze_audit(audit))
        records = {name: [list(state['arrays'][name][3*i:3*i+3]) for i in state['indices']]
                   for name in state['attempted']}
        token=_remember({**state['identity'],'indices':state['indices'],'records':records,
            'after_revision':after['coordinate_revision'],'before_revision':state['coordinate_revision'],
            'sample_evidence': _digest(audit)})
        audit['checkpoint_id'] = token
        return {'ok':True,'applied':True,'audit':audit,'checkpoint_id':token,'verification':verification,
                'changed_key_count':len(records),'selected_vertex_count':len(state['indices'])}
    except BaseException as failure:
        try:
            _restore_coordinates(state)
        except Exception as recovery:raise RuntimeError('Shape repair failed and rollback could not be verified: '+str(recovery)) from failure
        raise


def inspect_shape_key_propagation(audit: dict):
    """Bind the exact measured baseline and sample set before any temporary edits."""
    if not isinstance(audit, dict):
        raise ValueError('Supply the audit returned by the repair')
    snapshot = dict(audit)
    token = snapshot.pop('checkpoint_id', None)
    data = _CHECKPOINTS.get(token) if isinstance(token, str) else None
    if data is None:
        raise ValueError('Shape sample evidence unavailable in this Blender session. Verification is incomplete.')
    # Freeze nested caller data too. A render handler can run during native
    # evaluation and must not be able to replace the expected measurements.
    snapshot = _freeze_audit(snapshot)
    if json.loads(zlib.decompress(data)).get('sample_evidence') != _digest(snapshot):
        raise ValueError('Shape audit differs from the measured evidence. Verification is incomplete.')
    with _guard_shape_changes(snapshot['key_uid']):
        result = _verify_shape_samples(snapshot)
        if _CHECKPOINTS.get(token) is not data:
            raise RuntimeError('Shape sample evidence changed during verification')
        return result


def _freeze_audit(audit):
    encoded = json.dumps(audit, allow_nan=False)
    if len(encoded) > 256000:
        raise ValueError('Supply the bounded audit returned by the repair')
    return json.loads(encoded)


def _verify_shape_samples(audit):
    state=_state(audit['object_name'])
    if any(state['identity'][k]!=audit[k] for k in state['identity']) or state['coordinate_revision']!=audit['coordinate_revision']:
        raise ValueError('Shape identities or coordinates changed after the repair')
    if state['indices']!=audit['indices'] or state['protected']!=audit['protected']:
        raise ValueError('Selection, rig, weights, animation or context changed after the repair')
    values, tolerance = _parameters(audit['sample_values'], audit['tolerance'])
    reference=audit['neutral_selected']
    if len(reference)!=len(state['indices']) or any(not isinstance(p,list) or len(p)!=3 or any(type(v) not in (int,float) or not math.isfinite(v) for v in p) for p in reference):
        raise ValueError('Audit neutral positions do not match the exact selected-point scope')
    samples, current = _samples(state, values)
    basis = current['arrays'][current['reference']]
    checks={'selected_raw_coordinates_match_reference': all(
        row[3*i:3*i+3] == basis[3*i:3*i+3]
        for name, row in current['arrays'].items() if name != current['reference']
        for i in current['indices']),
        'selected_points_stable':all(abs(a-b)<=tolerance for row in samples.values() for p,q in zip(row['selected'],reference) for a,b in zip(p,q)),
        'unselected_deformation_preserved':set(samples)==set(audit['before_samples']) and all(row['unselected_sha256']==audit['before_samples'][key] for key,row in samples.items()),
        'protected_context_restored':current['protected']==audit['protected']}
    if not all(checks.values()):raise RuntimeError('Evaluated shape repair validation failed: '+str(checks))
    return {'ok':True,'read_only':False,'temporary_pose_sampling':True,'checks':checks,'sample_count':len(samples),
            'scope':'Actual object-local evaluated coordinates at requested key values; not visual quality, driver/NLA or topology-changing-stack qualification.'}


def undo_shape_key_propagation(checkpoint_id: str):
    data=_CHECKPOINTS.get(checkpoint_id)
    if data is None:raise ValueError('Shape checkpoint expired or belongs to another host process')
    payload = json.loads(zlib.decompress(data))
    with _guard_shape_changes(payload['key_uid']):
        return _undo_propagation(checkpoint_id, payload)


def _undo_propagation(checkpoint_id, payload):
    state = _state(payload['object_name'], payload['indices'])
    if any(state['identity'][k]!=payload[k] for k in state['identity']) or state['coordinate_revision']!=payload['after_revision']:
        raise ValueError('The shape data changed after this checkpoint; later edits will not be overwritten')
    target={name:array.array('f',v) for name,v in state['arrays'].items()}
    reverse={name:[list(state['arrays'][name][3*i:3*i+3]) for i in state['indices']] for name in payload['records']}
    for name,rows in payload['records'].items():
        for index,point in zip(state['indices'],rows):target[name][3*index:3*index+3]=array.array('f',point)
    from blender_tools.undo_readback import remember_undo
    remember_undo("shapes", checkpoint_id, payload["object_name"],
                  (tuple(state["indices"]), payload["before_revision"], state["protected"]))
    try:
        _write(state,target);after=_state(payload['object_name'],payload['indices'])
        if (after['coordinate_revision'] != payload['before_revision']
                or after['key_pointers'] != state['key_pointers'] or after['protected'] != state['protected']):
            raise RuntimeError('Undo did not restore exact coordinates and protected state')
        redo=_remember({**state['identity'],'indices':state['indices'],'records':reverse,
            'after_revision':payload['before_revision'],'before_revision':payload['after_revision']}, consumed=checkpoint_id)
    except BaseException as failure:
        try:
            _restore_coordinates(state, undo=True)
        except Exception as recovery:raise RuntimeError('Undo failed and rollback could not be verified: '+str(recovery)) from failure
        raise
    return {'ok':True,'reverted_checkpoint_id':checkpoint_id,'redo_checkpoint_id':redo}
