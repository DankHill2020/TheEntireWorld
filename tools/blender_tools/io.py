"""Concrete Blender FBX interchange operations."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def export_fbx_file(filepath: str, *, bpy_module=None, **options: Any) -> Path:
    """Run Blender's FBX operator and verify that it produced a nonempty file."""
    if bpy_module is None:
        import bpy as bpy_module

    target = Path(filepath).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    result = bpy_module.ops.export_scene.fbx(filepath=str(target), **options)
    if result is not None and "FINISHED" not in set(result):
        raise RuntimeError(f"Blender FBX export did not finish: {result}")
    if not target.is_file() or target.stat().st_size <= 0:
        raise RuntimeError(f"Blender reported FBX export success but no file exists: {target}")
    return target


def import_fbx(
    filepath: str,
    use_image_search: bool = True,
    animation_offset: float = 0.0,
) -> dict[str, Any]:
    import bpy

    source = Path(filepath).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"FBX does not exist: {source}")
    before = set(bpy.data.objects)
    before_actions = set(getattr(bpy.data, "actions", ()))
    status = bpy.ops.import_scene.fbx(
        filepath=str(source),
        use_image_search=bool(use_image_search),
        # Blender defaults to 1.0, which silently moves Maya frame 1 to frame 2.
        anim_offset=float(animation_offset),
    )
    if status is not None and "FINISHED" not in status:
        raise RuntimeError(f"Blender did not complete FBX import: {source}")
    imported_objects = [obj for obj in bpy.data.objects if obj not in before]
    imported_actions = [
        action for action in getattr(bpy.data, "actions", ()) if action not in before_actions
    ]
    if not imported_objects and not imported_actions:
        raise RuntimeError(
            f"FBX import produced no scene objects or animation actions: {source}. "
            "Check the source export selection and file content."
        )
    imported = [obj.name for obj in imported_objects]
    return {
        "ok": True,
        "blender_scene": True,
        "filepath": str(source),
        "objects": imported,
        "meshes": [obj.name for obj in imported_objects if getattr(obj, "type", "") == "MESH"],
        "armatures": [obj.name for obj in imported_objects if getattr(obj, "type", "") == "ARMATURE"],
        "animations": list(dict.fromkeys([
            *(str(action.name) for action in imported_actions),
            *(
                str(obj.animation_data.action.name)
                for obj in imported_objects
                if getattr(getattr(obj, "animation_data", None), "action", None) is not None
            ),
        ])),
        "animation_offset": float(animation_offset),
    }


def clean_imported_skeletal_fbx(objects: list[str], filepath: str) -> dict[str, Any]:
    """Re-export an imported character as a skeleton and weighted meshes only.

    Maya's selected FBX export can follow rig connections into controls and
    hierarchy nodes. Work only on the objects returned by this import, then
    replace them after a structural reimport check. The original FBX is kept.
    """
    import bpy

    source = Path(filepath).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Imported FBX does not exist: {source}")
    names = list(dict.fromkeys(str(name) for name in objects))
    imported = [bpy.data.objects.get(name) for name in names]
    if not names or any(obj is None for obj in imported):
        raise ValueError("Imported object list is empty or no longer matches the scene")
    armatures = [obj for obj in imported if obj.type == "ARMATURE"]
    if len(armatures) != 1:
        raise ValueError(f"Expected one imported skeleton, found {len(armatures)}")
    armature = armatures[0]
    mesh_candidates = [obj for obj in imported if obj.type == "MESH"]
    if not mesh_candidates:
        raise ValueError("Imported FBX has no meshes")

    by_name = {}
    for mesh in mesh_candidates:
        stem = mesh.name.removesuffix(".001")
        score = (not mesh.hide_get() and not mesh.hide_viewport,
                 bool(mesh.vertex_groups), len(mesh.vertex_groups))
        previous = by_name.get(stem)
        if previous is None or score > previous[0]:
            by_name[stem] = (score, mesh)
    meshes = [item[1] for item in by_name.values() if item[0][0]]
    skinned = [obj for obj in meshes if obj.vertex_groups and any(
        modifier.type == "ARMATURE" and modifier.object == armature
        for modifier in obj.modifiers
    )]
    if not skinned:
        raise ValueError("Imported FBX has no weighted mesh bound to its skeleton")
    weight_source = max(skinned, key=lambda obj: (len(obj.vertex_groups), len(obj.data.vertices)))
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    bone_names = set(armature.data.bones.keys())
    attachment_names = {
        "lfEye": "l_eye", "rtEye": "r_eye", "teethLower": "lower_teeth",
        "teethUpper": "upper_teeth", "tongue": "tongue1",
        "gumLower": "jaw", "gumUpper": "head1",
    }
    for mesh in meshes:
        if mesh.parent is not None:
            world = mesh.matrix_world.copy()
            mesh.parent = None
            mesh.matrix_world = world
        if mesh in skinned:
            continue
        for group in list(mesh.vertex_groups):
            mesh.vertex_groups.remove(group)
        rigid_bone = attachment_names.get(mesh.name)
        if rigid_bone in bone_names:
            mesh.vertex_groups.new(name=rigid_bone).add(
                list(range(len(mesh.data.vertices))), 1.0, "REPLACE"
            )
        else:
            for group in weight_source.vertex_groups:
                mesh.vertex_groups.new(name=group.name)
            transfer = mesh.modifiers.new("TC_transfer_body_weights", "DATA_TRANSFER")
            transfer.object = weight_source
            transfer.use_vert_data = True
            transfer.data_types_verts = {"VGROUP_WEIGHTS"}
            transfer.vert_mapping = "POLYINTERP_NEAREST"
            transfer.layers_vgroup_select_src = "ALL"
            transfer.layers_vgroup_select_dst = "NAME"
            transfer.use_object_transform = True
            bpy.ops.object.select_all(action="DESELECT")
            mesh.select_set(True)
            bpy.context.view_layer.objects.active = mesh
            bpy.ops.object.modifier_apply(modifier=transfer.name)
        if not mesh.vertex_groups:
            raise RuntimeError(f"Weight transfer produced no groups on {mesh.name}")
        modifier = mesh.modifiers.new("Armature", "ARMATURE")
        modifier.object = armature
    if armature.parent is not None:
        world = armature.matrix_world.copy()
        armature.parent = None
        armature.matrix_world = world
    bpy.context.view_layer.update()
    target = source.with_name(source.stem + "_clean.fbx")
    bpy.ops.object.select_all(action="DESELECT")
    for obj in [armature, *meshes]:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = armature
    previous_pose = armature.data.pose_position
    try:
        armature.data.pose_position = "REST"
        bpy.ops.export_scene.fbx(
            filepath=str(target), use_selection=True,
            object_types={"ARMATURE", "MESH"}, add_leaf_bones=False,
            bake_anim=False,
        )
    finally:
        armature.data.pose_position = previous_pose
    if not target.is_file() or target.stat().st_size == 0:
        raise RuntimeError(f"Clean skeletal FBX was not written: {target}")
    before = set(bpy.data.objects)
    bpy.ops.import_scene.fbx(filepath=str(target), automatic_bone_orientation=True)
    rebuilt = [obj for obj in bpy.data.objects if obj not in before]
    new_arms = [obj for obj in rebuilt if obj.type == "ARMATURE"]
    new_meshes = [obj for obj in rebuilt if obj.type == "MESH"]
    other_types = [obj.name for obj in rebuilt if obj.type not in {"ARMATURE", "MESH"}]
    if len(new_arms) != 1 or len(new_meshes) != len(meshes) or other_types:
        for obj in rebuilt:
            bpy.data.objects.remove(obj, do_unlink=True)
        raise RuntimeError(
            f"Clean FBX reimport structure failed: armatures={len(new_arms)}, "
            f"meshes={len(new_meshes)}, other={other_types}"
        )
    old_arm_name = armature.name
    old_mesh_names = [obj.name for obj in meshes]
    for obj in imported:
        bpy.data.objects.remove(obj, do_unlink=True)
    new_arms[0].name = old_arm_name
    for obj, name in zip(new_meshes, old_mesh_names):
        base = obj.name.removesuffix(".001")
        obj.name = base if base in old_mesh_names else name
    bpy.context.view_layer.update()
    return {
        "ok": True,
        "filepath": str(target),
        "fbx_path": str(target),
        "objects": [new_arms[0].name, *(obj.name for obj in new_meshes)],
        "armatures": [new_arms[0].name],
        "meshes": [obj.name for obj in new_meshes],
        "clean_fbx_bytes": target.stat().st_size,
        "bone_count": len(new_arms[0].data.bones),
        "mesh_count": len(new_meshes),
        "other_imported_types": other_types,
    }

def export_fbx(
    filepath: str,
    selected_only: bool = True,
    apply_unit_scale: bool = True,
    axis_forward: str = "-Z",
    axis_up: str = "Y",
    object_names: list[str] | tuple[str, ...] | None = None,
    bake_animation: bool = True,
    add_leaf_bones: bool = False,
) -> dict[str, Any]:
    import bpy

    exported_objects = []
    if object_names is not None:
        bpy.ops.object.select_all(action="DESELECT")
        for name in dict.fromkeys(str(value) for value in object_names):
            obj = bpy.data.objects.get(name)
            if obj is None:
                raise ValueError(f"Blender export object does not exist: {name}")
            obj.select_set(True)
            exported_objects.append(name)
        selected_only = True
    target = export_fbx_file(
        filepath,
        bpy_module=bpy,
        use_selection=bool(selected_only),
        apply_unit_scale=bool(apply_unit_scale),
        use_mesh_modifiers=True,
        axis_forward=str(axis_forward),
        axis_up=str(axis_up),
        bake_anim=bool(bake_animation),
        # Export the current scene take, not every datablock action. The FBX
        # all-actions path rebases takes to frame zero and leaks other takes.
        bake_anim_use_all_actions=False,
        bake_anim_use_nla_strips=False,
        add_leaf_bones=bool(add_leaf_bones),
    )
    return {
        "ok": True,
        "filepath": str(target),
        "selected_only": bool(selected_only),
        "axis_forward": str(axis_forward),
        "axis_up": str(axis_up),
        "bake_animation": bool(bake_animation),
        "add_leaf_bones": bool(add_leaf_bones),
        "objects": exported_objects,
        "parity_checks": {"coordinate conversion": bool(apply_unit_scale)},
    }


__all__ = ["export_fbx", "import_fbx"]
