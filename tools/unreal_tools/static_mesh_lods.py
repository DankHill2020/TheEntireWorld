"""Previewed native batch LOD generation with bounded transient checkpoints."""
from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
import math
import struct
import uuid

from unreal_tools.assets import inspect_asset, load_asset

_CHECKPOINTS = OrderedDict()
_ELEMENT_LIMIT = 100000


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _paths(asset_paths):
    if (not isinstance(asset_paths, (list, tuple)) or not 1<=len(asset_paths)<=8
            or any(not isinstance(path,str) or not path.startswith('/Game/') for path in asset_paths)
            or len(set(asset_paths))!=len(asset_paths)):
        raise ValueError('Choose 1-8 distinct project StaticMesh package paths')
    return list(asset_paths)


def _profile(triangle_ratios, screen_sizes):
    if (not isinstance(triangle_ratios,(list,tuple)) or not isinstance(screen_sizes,(list,tuple))
            or not 1<=len(triangle_ratios)==len(screen_sizes)<=8
            or any(type(v) not in (int,float) or not math.isfinite(v) or not 0<v<=1
                   for v in [*triangle_ratios,*screen_sizes])
            or triangle_ratios[0]!=1
            or any(a<=b for a,b in zip(triangle_ratios,triangle_ratios[1:]))
            or any(a<=b for a,b in zip(screen_sizes,screen_sizes[1:]))):
        raise ValueError('Use 1-8 descending ratios starting at 1 and descending positive screen sizes, all in (0,1]')
    return list(map(float,triangle_ratios)), list(map(float,screen_sizes))


def _editor():
    import unreal
    value = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)
    if value is None:
        raise RuntimeError('StaticMeshEditorSubsystem is unavailable')
    return value


def _authored_materials(materials):
    result = []
    for material in materials:
        row = {}
        for name in ('material_interface','material_slot_name','imported_material_slot_name','overlay_material_interface'):
            value = material.get_editor_property(name)
            row[name] = value.get_path_name() if hasattr(value,'get_path_name') else str(value)
        uv = material.get_editor_property('uv_channel_data')
        row['override_densities'] = bool(uv.get_editor_property('override_densities'))
        if row['override_densities']:
            row['uv_override'] = uv.export_text()
        result.append(row)
    return result


def _state(asset_paths):
    rows, meshes, elements, source_elements = [], [], 0, 0
    for path in _paths(asset_paths):
        value = json.loads(inspect_asset(path,max_dependencies=0,max_lods=32))
        if not value.get('ok') or value.get('class')!='StaticMesh' or not value.get('static_mesh'):
            raise ValueError('A target is not an existing project StaticMesh: '+path)
        detail = value['static_mesh']
        if not detail.get('lods_complete') or not detail.get('materials_complete'):
            raise ValueError('The complete source LOD/material inventory is required: '+path)
        elements += sum(row['triangles']*3+row['vertices'] for row in detail['lods'])
        if elements>_ELEMENT_LIMIT:
            raise ValueError('Reduce this interactive LOD batch below 100,000 triangle corners plus vertices')
        import unreal
        mesh = load_asset(unreal,path)
        if mesh is None or mesh.get_path_name()!=value['native_identity']['object_path']:
            raise RuntimeError('The inspected native asset identity changed: '+path)
        rows.append({'asset_path':value['asset_path'],'identity':value['native_identity'],
                     'static_mesh':detail,'auto_screens':mesh.is_lod_screen_size_auto_computed()})
        meshes.append(mesh)
        if len({hash(value) for value in meshes})!=len(meshes):
            raise ValueError('Different paths resolve to the same native mesh; choose each target once')
        geometry = []
        for index in range(detail['lod_count']):
            description = mesh.get_static_mesh_description(index)
            if description is None:
                geometry.append(None)
                continue
            # Raw imported geometry may be much larger than reduced render
            # data. Bound the whole batch before walking each description.
            source_elements += description.get_vertex_count() + description.get_triangle_count() * 3
            if source_elements > _ELEMENT_LIMIT:
                raise ValueError('Reduce this interactive LOD batch below 100,000 source triangle corners plus vertices')
            geometry.append(_geometry_hash(mesh,index))
        rows[-1]['source_geometry'] = geometry
        editor = _editor()
        rows[-1]['build_settings'] = [editor.get_lod_build_settings(mesh,i).export_text() for i in range(detail['lod_count'])]
        rows[-1]['reduction_settings'] = [editor.get_lod_reduction_settings(mesh,i).export_text() for i in range(detail['lod_count'])]
        rows[-1]['authored_materials'] = _authored_materials(mesh.get_editor_property('static_materials'))
    return {'rows':rows,'meshes':meshes,'elements':elements,'source_elements':source_elements,'fingerprint':_hash(rows)}


def preview_static_mesh_lods(asset_paths):
    state = _state(asset_paths)
    return {'ok':True,'read_only':True,'asset_paths':[r['asset_path'] for r in state['rows']],
            'context_fingerprint':state['fingerprint'],'meshes':state['rows'],
            'scope':'Bound native identity, LOD/reduction/screen/material/bounds state. The writer additionally checks full LOD0 geometry and proves recovery on transient copies before editing.'}


def _geometry_hash(mesh, index):
    """Hash actual source geometry; generated LODs use native copied geometry."""
    import unreal
    description = mesh.get_static_mesh_description(index)
    if description is None:
        raise RuntimeError('A complete MeshDescription is unavailable for checkpoint verification')
    vertices, triangles = description.get_vertex_count(), description.get_triangle_count()
    if vertices+triangles*3>_ELEMENT_LIMIT:
        raise ValueError('MeshDescription exceeds the bounded geometry audit')
    digest = hashlib.sha256()
    for i in range(vertices):
        vertex_id = unreal.VertexID(id_value=i)
        if not description.is_vertex_valid(vertex_id):
            raise ValueError('Sparse MeshDescription vertex IDs require a dedicated geometry audit')
        p = description.get_vertex_position(vertex_id)
        if not all(math.isfinite(v) for v in (p.x,p.y,p.z)):
            raise ValueError('Mesh coordinates must be finite')
        digest.update(struct.pack('<ddd',p.x,p.y,p.z))
    for i in range(triangles):
        triangle_id = unreal.TriangleID(id_value=i)
        if not description.is_triangle_valid(triangle_id):
            raise ValueError('Sparse MeshDescription triangle IDs require a dedicated geometry audit')
        for corner in range(3):
            instance = description.get_triangle_vertex_instance(triangle_id,corner)
            vertex = description.get_vertex_instance_vertex(instance).id_value
            if not 0<=vertex<vertices:
                raise RuntimeError('MeshDescription triangle references an invalid vertex')
            digest.update(struct.pack('<I',vertex))
    return digest.hexdigest()


def _copy_mesh(source):
    import unreal
    editor = _editor()
    backup = unreal.new_object(unreal.StaticMesh,name='TC_LodCheckpoint_'+uuid.uuid4().hex)
    for i in range(editor.get_lod_count(source)):
        if editor.set_lod_from_static_mesh(backup,i,source,i,True)!=i:
            raise RuntimeError('Native checkpoint copy failed for LOD '+str(i))
        if (backup.get_num_triangles(i)!=source.get_num_triangles(i)
                or backup.get_num_vertices(i)!=source.get_num_vertices(i)):
            raise RuntimeError('Native checkpoint geometry counts differ for LOD '+str(i))
    return backup


def _snapshot(mesh):
    editor = _editor()
    backup = _copy_mesh(mesh)
    geometry = [_geometry_hash(backup,i) for i in range(editor.get_lod_count(backup))]
    if geometry[0]!=_geometry_hash(mesh,0):
        raise RuntimeError('The native backup differs from original LOD0 geometry; no targets were edited')
    return {'backup':backup,'identity_hash':hash(mesh),'path':mesh.get_path_name(),
        'geometry':geometry,
        'has_source':[mesh.get_static_mesh_description(i) is not None for i in range(editor.get_lod_count(mesh))],
        'reductions':[editor.get_lod_reduction_settings(mesh,i).copy() for i in range(editor.get_lod_count(mesh))],
        'builds':[editor.get_lod_build_settings(mesh,i).copy() for i in range(editor.get_lod_count(mesh))],
        'screens':list(editor.get_lod_screen_sizes(mesh)), 'auto':mesh.is_lod_screen_size_auto_computed(),
        'materials':[value.copy() for value in mesh.get_editor_property('static_materials')]}


def _restore(mesh, snapshot):
    import unreal
    editor = _editor()
    options = unreal.StaticMeshReductionOptions(auto_compute_lod_screen_size=snapshot['auto'],
        reduction_settings=[unreal.StaticMeshReductionSettings(percent_triangles=value.get_editor_property('percent_triangles'),screen_size=s)
                            for value,s in zip(snapshot['reductions'],snapshot['screens'])])
    editor.set_lods(mesh,options)
    for i in range(len(snapshot['geometry'])):
        if snapshot['has_source'][i] and editor.set_lod_from_static_mesh(mesh,i,snapshot['backup'],i,True)!=i:
            raise RuntimeError('Native LOD recovery failed at index '+str(i))
        editor.set_lod_build_settings(mesh,i,snapshot['builds'][i])
        editor.set_lod_reduction_settings(mesh,i,snapshot['reductions'][i])
    mesh.set_editor_property('static_materials',snapshot['materials'])
    if not editor.set_lod_screen_sizes(mesh,snapshot['screens']):
        raise RuntimeError('Native screen-size recovery failed')
    if snapshot['auto']:
        # Restore the protected flag via the existing native reflection bridge
        # without saving or regenerating the checkpoint's exact geometry.
        result = json.loads(unreal.AIStudioBridgeLibrary.set_reflected_asset_property(
            mesh.get_path_name(),'bAutoComputeLODScreenSize','true',False))
        if not result.get('ok') or result.get('saved'):
            raise RuntimeError('Unsaved automatic-screen-mode recovery requires an updated native bridge')


def _matches_snapshot(mesh, snapshot):
    editor = _editor()
    if (editor.get_lod_count(mesh)!=len(snapshot['geometry'])
            or [mesh.get_static_mesh_description(i) is not None for i in range(editor.get_lod_count(mesh))]!=snapshot['has_source']
            or mesh.is_lod_screen_size_auto_computed()!=snapshot['auto']
            or [v.export_text() for v in mesh.get_editor_property('static_materials')]!=[v.export_text() for v in snapshot['materials']]
            or not all(math.isclose(a,b,abs_tol=1e-6) for a,b in zip(editor.get_lod_screen_sizes(mesh),snapshot['screens']))):
        return False
    copied = _copy_mesh(mesh)
    return ([_geometry_hash(copied,i) for i in range(editor.get_lod_count(copied))]==snapshot['geometry']
        and [editor.get_lod_reduction_settings(mesh,i).export_text() for i in range(editor.get_lod_count(mesh))]
            ==[v.export_text() for v in snapshot['reductions']]
        and [editor.get_lod_build_settings(mesh,i).export_text() for i in range(editor.get_lod_count(mesh))]
            ==[v.export_text() for v in snapshot['builds']])


def _verify(state, baseline, ratios, screens):
    rows = []
    for mesh, old in zip(state['meshes'],baseline):
        detail = json.loads(inspect_asset(mesh.get_path_name(),max_dependencies=0,max_lods=8))['static_mesh']
        count = detail['lod_count']
        if count!=len(ratios) or hash(mesh)!=old['identity_hash'] or _geometry_hash(mesh,0)!=old['geometry'][0]:
            raise RuntimeError('LOD count, identity or LOD0 source geometry was not preserved')
        if _authored_materials(mesh.get_editor_property('static_materials'))!=_authored_materials(old['materials']):
            raise RuntimeError('Native material slots changed')
        base = old['backup'].get_num_triangles(0)
        if mesh.get_num_vertices(0)!=old['backup'].get_num_vertices(0) or mesh.get_num_triangles(0)!=base:
            raise RuntimeError('LOD0 render geometry changed')
        if _editor().get_lod_build_settings(mesh,0).export_text()!=old['builds'][0].export_text():
            raise RuntimeError('LOD0 build settings changed')
        for i,row in enumerate(detail['lods']):
            if (not math.isclose(row['screen_size'],screens[i],abs_tol=1e-6)
                    or abs(row['triangles']-base*ratios[i])>max(8,base*.01)
                    or i and row['triangles']>=detail['lods'][i-1]['triangles']):
                raise RuntimeError('Actual native geometry reduction or screen threshold failed at LOD '+str(i))
        if mesh.is_lod_screen_size_auto_computed():
            raise RuntimeError('Manual LOD screen thresholds were not enabled')
        rows.append(detail)
    return rows


def configure_static_mesh_lods(asset_paths, triangle_ratios, screen_sizes, expected_context_fingerprint):
    """Generate actual geometry in-place, with complete bounded native recovery."""
    import unreal
    ratios,screens = _profile(triangle_ratios,screen_sizes)
    state = _state(asset_paths)
    if state['fingerprint']!=expected_context_fingerprint:
        raise ValueError('Static mesh context changed after preview; preview again')
    if sum((row['static_mesh']['lods'][0]['triangles']*3+row['static_mesh']['lods'][0]['vertices'])*len(ratios)
           for row in state['rows'])>_ELEMENT_LIMIT:
        raise ValueError('Requested output exceeds the interactive checkpoint element budget')
    snapshots = [_snapshot(mesh) for mesh in state['meshes']]
    # Prove this exact recovery procedure on disposable native geometry first.
    for old in snapshots:
        trial = _copy_mesh(old['backup'])
        _restore(trial,old)
        if not _matches_snapshot(trial,old):
            raise RuntimeError('The current native LOD profile cannot be recovered exactly; no targets were edited')
    changed = []
    try:
        for mesh in state['meshes']:
            changed.append(mesh)
            options = unreal.StaticMeshReductionOptions(auto_compute_lod_screen_size=False,
                reduction_settings=[unreal.StaticMeshReductionSettings(percent_triangles=p,screen_size=s)
                                    for p,s in zip(ratios,screens)])
            if _editor().set_lods(mesh,options)!=len(ratios) or not _editor().set_lod_screen_sizes(mesh,screens):
                raise RuntimeError('Native LOD generation did not apply the complete profile')
        verified = _verify(state,snapshots,ratios,screens)
        after = _state(asset_paths)
        token = uuid.uuid4().hex
        while len(_CHECKPOINTS)>=2:
            _CHECKPOINTS.popitem(last=False)
        _CHECKPOINTS[token] = {'paths':list(asset_paths),'snapshots':snapshots,'after':after['fingerprint'],
                               'elements':state['elements'],'ratios':ratios,'screens':screens}
        return {'ok':True,'saved':False,'checkpoint_id':token,'audit':{'asset_paths':list(asset_paths),
            'after_fingerprint':after['fingerprint'],'checkpoint_id':token,'triangle_ratios':ratios,'screen_sizes':screens},
            'verification':verified}
    except Exception:
        errors = []
        for mesh,old in zip(state['meshes'],snapshots):
            if mesh not in changed:
                continue
            try:
                _restore(mesh,old)
                if not _matches_snapshot(mesh,old):
                    raise RuntimeError('Recovered native profile differs from its checkpoint')
            except Exception as exc:
                errors.append(str(exc))
        if errors:
            token = uuid.uuid4().hex
            while len(_CHECKPOINTS)>=2:
                _CHECKPOINTS.popitem(last=False)
            # Retain recovery geometry before inspecting a damaged asset. A
            # failed read must never discard the only surviving checkpoint.
            emergency = {'paths':list(asset_paths),'snapshots':snapshots,'elements':state['elements'],
                         'after':None,'recovery_required':True}
            _CHECKPOINTS[token] = emergency
            try:
                emergency['after'] = _state(asset_paths)['fingerprint']
            except Exception as exc:
                emergency['inspection_error'] = str(exc)
            return {'ok':False,'error':'LOD recovery needs attention: '+'; '.join(errors),
                    'checkpoint_id':token,'recovery_required':True,'saved':False}
        raise


def inspect_static_mesh_lods(audit):
    if not isinstance(audit,dict):
        raise ValueError('Use the actual writer audit')
    checkpoint = _CHECKPOINTS.get(audit.get('checkpoint_id'))
    if checkpoint is None or checkpoint['paths']!=audit.get('asset_paths'):
        raise ValueError('The bounded native checkpoint is unavailable')
    state = _state(audit['asset_paths'])
    if state['fingerprint']!=audit.get('after_fingerprint') or state['fingerprint']!=checkpoint['after']:
        raise ValueError('Native assets changed after generation')
    ratios,screens = _profile(audit['triangle_ratios'],audit['screen_sizes'])
    if ratios!=checkpoint.get('ratios') or screens!=checkpoint.get('screens'):
        raise ValueError('The audit does not match the actual approved LOD profile')
    return {'ok':True,'read_only':True,'verification':_verify(state,checkpoint['snapshots'],ratios,screens)}


def undo_static_mesh_lods(checkpoint_id):
    checkpoint = _CHECKPOINTS.get(checkpoint_id)
    if checkpoint is None:
        raise ValueError('The bounded native checkpoint is unavailable')
    if checkpoint['after'] is None:
        raise ValueError('The recovery geometry is retained, but native state could not be inspected; automatic undo is unsafe')
    state = _state(checkpoint['paths'])
    if state['fingerprint']!=checkpoint['after']:
        raise ValueError('A later edit changed these assets; undo refused')
    redo = [_snapshot(mesh) for mesh in state['meshes']]
    try:
        for mesh,old in zip(state['meshes'],checkpoint['snapshots']):
            _restore(mesh,old)
            if not _matches_snapshot(mesh,old):
                raise RuntimeError('The native undo profile did not match')
        token = uuid.uuid4().hex
        del _CHECKPOINTS[checkpoint_id]
        _CHECKPOINTS[token] = {'paths':checkpoint['paths'],'snapshots':redo,
            'after':_state(checkpoint['paths'])['fingerprint'],'elements':state['elements']}
        return {'ok':True,'saved':False,'checkpoint_id':token}
    except Exception:
        for mesh,old in zip(state['meshes'],redo):
            _restore(mesh,old)
            if not _matches_snapshot(mesh,old):
                raise RuntimeError('Native undo recovery failed')
        raise
