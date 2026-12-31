from __future__ import annotations

"""Verified SkeletalMesh inspection and distance-LOD authoring helpers."""

import json
import math


def _load_mesh(unreal, skeletal_mesh_path):
    mesh = unreal.EditorAssetLibrary.load_asset(str(skeletal_mesh_path or ""))
    if not mesh:
        raise ValueError(f"SkeletalMesh does not exist: {skeletal_mesh_path}")
    if str(mesh.get_class().get_name()) != "SkeletalMesh":
        raise TypeError(
            f"Expected SkeletalMesh, got {mesh.get_class().get_name()}"
        )
    return mesh


def inspect_bones(skeletal_mesh_path, include_hierarchy=True):
    """Return bone names and parent/child readback for a SkeletalMesh."""
    import unreal

    mesh = _load_mesh(unreal, skeletal_mesh_path)
    skeleton = mesh.get_editor_property("skeleton")
    if not skeleton:
        return json.dumps(
            {
                "ok": False,
                "status": "skeleton_not_found",
                "skeletal_mesh_path": str(skeletal_mesh_path or ""),
            },
            indent=2,
        )
    pose = skeleton.get_reference_pose()
    names = [str(name) for name in pose.get_bone_names()]
    rows = []
    if include_hierarchy:
        for name in names:
            parent = str(mesh.get_bone_parent(name))
            children = [str(child) for child in mesh.get_bone_children(name)]
            rows.append(
                {
                    "name": name,
                    "parent": "" if parent in {"", "None"} else parent,
                    "children": children,
                }
            )
    return json.dumps(
        {
            "ok": bool(names),
            "status": "inspected" if names else "no_bones",
            "skeletal_mesh_path": mesh.get_path_name(),
            "skeleton_path": skeleton.get_path_name(),
            "bone_count": len(names),
            "bone_names": names,
            "bones": rows,
            "root_bones": [
                row["name"] for row in rows if not row["parent"]
            ],
        },
        indent=2,
        default=str,
    )


def inspect_sockets(skeletal_mesh_path):
    """Return indexed socket names, parent bones, and local transforms."""
    import unreal

    mesh = _load_mesh(unreal, skeletal_mesh_path)
    rows = []
    for index in range(int(mesh.num_sockets())):
        socket = mesh.get_socket_by_index(index)
        if not socket:
            continue
        rows.append(
            {
                "index": index,
                "socket_name": str(socket.get_editor_property("socket_name")),
                "bone_name": str(socket.get_editor_property("bone_name")),
                "relative_location": str(
                    socket.get_editor_property("relative_location")
                ),
                "relative_rotation": str(
                    socket.get_editor_property("relative_rotation")
                ),
                "relative_scale": str(
                    socket.get_editor_property("relative_scale")
                ),
            }
        )
    skeleton = mesh.get_editor_property("skeleton")
    return json.dumps(
        {
            "ok": True,
            "status": "inspected",
            "skeletal_mesh_path": mesh.get_path_name(),
            "skeleton_path": skeleton.get_path_name() if skeleton else "",
            "socket_count": len(rows),
            "socket_names": [row["socket_name"] for row in rows],
            "sockets": rows,
        },
        indent=2,
        default=str,
    )


def _lod_build_settings_row(settings):
    row = {}
    for name in (
        "recompute_normals",
        "recompute_tangents",
        "use_mikk_t_space",
        "remove_degenerates",
        "use_high_precision_tangent_basis",
        "use_full_precision_u_vs",
        "threshold_position",
        "threshold_tangent_normal",
        "threshold_uv",
        "morph_threshold_position",
    ):
        try:
            row[name] = settings.get_editor_property(name)
        except Exception:
            pass
    return row


def inspect_lods(skeletal_mesh_path):
    """Read back generated distance LODs and build settings for a SkeletalMesh."""
    import unreal

    mesh = _load_mesh(unreal, skeletal_mesh_path)
    bridge = getattr(unreal, "AIStudioBridgeLibrary", None)
    native_inspect = getattr(bridge, "inspect_skeletal_mesh_lo_ds", None) or getattr(bridge, "inspect_skeletal_mesh_lods", None)
    if callable(native_inspect):
        raw=native_inspect(skeletal_mesh_path)
        result=json.loads(raw) if isinstance(raw,str) else dict(raw)
        physics=mesh.get_editor_property('physics_asset');skeleton=mesh.get_editor_property('skeleton')
        result['physics_asset_path']=str(physics.get_path_name()).split('.',1)[0] if physics else ''
        result['skeleton_path']=str(skeleton.get_path_name()).split('.',1)[0] if skeleton else ''
        return json.dumps(result,indent=2)
    subsystem = unreal.get_editor_subsystem(unreal.SkeletalMeshEditorSubsystem)
    if subsystem is None:
        raise RuntimeError("SkeletalMeshEditorSubsystem is unavailable")
    lod_count = int(subsystem.get_lod_count(mesh))
    rows = []
    for lod_index in range(lod_count):
        settings = subsystem.get_lod_build_settings(mesh, lod_index)
        rows.append({
            "lod_index": lod_index,
            "build_settings": _lod_build_settings_row(settings),
            "vertex_count": int(subsystem.get_num_verts(mesh, lod_index)),
        })
    lod_settings = mesh.get_editor_property("lod_settings")
    if lod_settings:
        groups = list(lod_settings.get_editor_property("lod_groups"))
        for row, group in zip(rows, groups):
            screen_size = group.get_editor_property("screen_size")
            reduction = group.get_editor_property("reduction_settings")
            row["screen_size"] = float(screen_size.get_editor_property("default"))
            row["triangle_ratio"] = float(reduction.get_editor_property("num_of_triangles_percentage"))
    physics_asset = mesh.get_editor_property("physics_asset")
    return json.dumps({
        "ok": lod_count > 0,
        "status": "inspected",
        "skeletal_mesh_path": str(mesh.get_path_name()).split(".", 1)[0],
        "lod_count": lod_count,
        "lods": rows,
        "physics_asset_path": str(physics_asset.get_path_name()).split(".", 1)[0] if physics_asset else "",
    }, indent=2, default=str)


def configure_distance_lods(
    skeletal_mesh_path,
    lod_count=4,
    save=True,
    triangle_ratios=None,
    screen_sizes=None,
    force_rebuild=False,
):
    """Generate and verify a distance-optimized SkeletalMesh LOD chain."""
    import unreal

    if type(force_rebuild) is not bool or type(save) is not bool:
        raise ValueError('save and force_rebuild must be Booleans')
    requested_count = int(lod_count)
    if requested_count < 1 or requested_count > 8:
        raise ValueError("lod_count must be between 1 and 8")
    ratios = [float(value) for value in (triangle_ratios if triangle_ratios is not None else [0.5 ** index for index in range(requested_count)])]
    screens = [float(value) for value in (screen_sizes if screen_sizes is not None else [0.75 * 0.45 ** index for index in range(requested_count)])]
    for label, values in (("triangle_ratios", ratios), ("screen_sizes", screens)):
        if len(values) != requested_count or any(not math.isfinite(value) or value <= 0 or value > 1 for value in values):
            raise ValueError(label + " must contain lod_count finite values in (0, 1]")
        if any(current >= previous for previous, current in zip(values, values[1:])):
            raise ValueError(label + " must decrease strictly with distance")
    if ratios[0] != 1.0:
        raise ValueError("LOD0 triangle ratio must be 1 to preserve the base mesh")
    mesh=_load_mesh(unreal, skeletal_mesh_path)
    if not force_rebuild:
        # Verify actual generated geometry and authored settings before reusing
        # an expensive reduction. An LOD profile alone is never sufficient.
        try:
            observed=inspect_lods(skeletal_mesh_path)
            observed=json.loads(observed) if isinstance(observed,str) else observed
            rows=observed.get('lods',[])
            base=int(rows[0]['triangle_count']) if rows else 0
            dirty_reader=getattr(getattr(unreal,'EditorLoadingAndSavingUtils',None),'get_dirty_content_packages',None)
            package=str(mesh.get_path_name()).split('.',1)[0]
            clean=(callable(dirty_reader) and not any(str(p.get_path_name()).split('.',1)[0]==package for p in dirty_reader()))
            current=(observed.get('ok') is True and observed.get('lod_count')==requested_count
                     and len(rows)==requested_count and base>0 and clean)
            for i,row in enumerate(rows):
                triangles=int(row.get('triangle_count',0))
                current=current and row.get('lod_index')==i and int(row.get('vertex_count',0))>0 and triangles>0
                current=current and math.isclose(float(row.get('triangle_ratio',-1)),ratios[i],abs_tol=1e-6)
                current=current and math.isclose(float(row.get('screen_size',-1)),screens[i],abs_tol=1e-6)
                current=current and abs(triangles-base*ratios[i])<=max(8,base*.005)
                if i:current=current and triangles<int(rows[i-1]['triangle_count'])
            if current:
                if save and not unreal.EditorAssetLibrary.save_loaded_asset(mesh,True):
                    raise RuntimeError('Unreal could not save the verified LOD asset')
                return json.dumps({'ok':True,'status':'lods_already_verified','changed':False,'saved':save,
                                   'reduction_verified':True,'verification':observed},indent=2)
        except (KeyError,TypeError,ValueError,AttributeError):
            pass  # Incomplete/unsupported readback requires the native builder.
    bridge = getattr(unreal, "AIStudioBridgeLibrary", None)
    native_configure = getattr(bridge, "configure_skeletal_mesh_distance_lo_ds", None) or getattr(bridge, "configure_skeletal_mesh_distance_lods", None)
    if callable(native_configure):
        return native_configure(skeletal_mesh_path, ratios, screens, bool(save))
    return json.dumps({
        "ok": False,
        "status": "bridge_update_required",
        "skeletal_mesh_path": skeletal_mesh_path,
        "required_callable": "unreal.AIStudioBridgeLibrary.configure_skeletal_mesh_distance_lo_ds",
        "message": "Update and reload the Tech Connector Unreal bridge to apply and verify per-LOD triangle reduction. No mesh changes were made.",
    }, indent=2)
