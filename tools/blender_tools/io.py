"""Concrete Blender FBX interchange operations."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
import os
from pathlib import Path
from threading import Lock
from typing import Any


def export_fbx_file(filepath: str, *, bpy_module=None, **options: Any) -> Path:
    """Run Blender's FBX operator and verify that it produced a nonempty file."""
    if bpy_module is None:
        import bpy as bpy_module

    target = Path(filepath).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    result = bpy_module.ops.export_scene.fbx(filepath=str(target), **options)
    if result != {"FINISHED"}:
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

_EXPORT_LOCK = Lock()


def _fbx_models(stream):
    """Read Blender's binary FBX model table, skipping large mesh and animation arrays."""
    import struct

    magic = b"Kaydara FBX Binary  \x00\x1a\x00"
    size = os.fstat(stream.fileno()).st_size

    def read(count):
        data = stream.read(count)
        if len(data) != count:
            raise ValueError("Truncated FBX record")
        return data

    if read(len(magic)) != magic:
        raise ValueError("Blender did not produce a binary FBX file")
    version = int.from_bytes(read(4), "little")
    if not 7000 <= version < 8000:
        raise ValueError("Cannot inspect this FBX version")
    header = struct.Struct("<IIIB" if version < 7500 else "<QQQB")

    def children(limit):
        while stream.tell() + header.size <= limit:
            end, count, length, width = header.unpack(read(header.size))
            if not (end or count or length or width):
                return
            props_end = stream.tell() + width + length
            if not width or props_end > end or end > limit:
                raise ValueError("Invalid FBX record boundaries")
            yield read(width), count, props_end, end
            stream.seek(end)
        raise ValueError("Missing FBX record terminator")

    def string(limit):
        if read(1) != b"S":
            raise ValueError("Missing FBX model property")
        length = int.from_bytes(read(4), "little")
        if length > min(65536, limit - stream.tell()):
            raise ValueError("Invalid FBX model string")
        return read(length)

    found = False
    model_ids = set()
    for key, _, offset, end in children(size):
        if key != b"Objects":
            continue
        if found:
            raise ValueError("Ambiguous FBX object table")
        found = True
        stream.seek(offset)
        for kind, count, limit, _ in children(end):
            if kind == b"Model":
                if count != 3 or read(1) != b"L":
                    raise ValueError("Invalid FBX model record")
                uid = int.from_bytes(read(8), "little")
                if not uid or uid in model_ids:
                    raise ValueError("Missing or duplicate FBX model ID")
                model_ids.add(uid)
                label = string(limit)
                category = string(limit)
                if not label.endswith(b"\x00\x01Model") or stream.tell() != limit:
                    raise ValueError("Invalid FBX model name")
                yield label[:-7].decode("utf-8"), category
    if not found:
        raise ValueError("Missing FBX object table")


def _check_models(stream, objects):
    categories = {
        "ARMATURE": b"Null", "EMPTY": b"Null", "LIGHT": b"Light", "CAMERA": b"Camera",
        "MESH": b"Mesh", "CURVE": b"Mesh", "SURFACE": b"Mesh", "META": b"Mesh", "FONT": b"Mesh",
    }
    pending = {obj.name: obj.type for obj in objects}
    skeleton = "ARMATURE" in pending.values()
    for name, category in _fbx_models(stream):
        # Additional LimbNodes are bone records, not scene objects.
        if skeleton and category == b"LimbNode":
            continue
        kind = pending.pop(name, None)
        if categories.get(kind) != category:
            raise RuntimeError("Unexpected FBX object or type: " + name)
    if pending:
        raise RuntimeError("Missing exported FBX objects: " + ", ".join(sorted(pending)))


def _identity(item):
    if item is None:
        return None
    return item.name, item.as_pointer(), getattr(item, "session_uid", None)


@contextmanager
def _export_range(scene, start, end, check):
    """Move disjoint ranges in a safe order and restore only unchanged owned bounds."""
    original = {"frame_start": scene.frame_start, "frame_end": scene.frame_end}
    edits = [("frame_start", start), ("frame_end", end)]
    if start > original["frame_end"]:
        edits.reverse()
    applied = {}
    try:
        for field, requested in edits:
            check()
            if getattr(scene, field) != original[field]:
                raise RuntimeError("Export frame range changed before assignment")
            if requested != original[field]:
                applied[field] = requested
                setattr(scene, field, requested)
        if (scene.frame_start, scene.frame_end) != (start, end):
            raise RuntimeError("Blender did not retain the requested frame range")
        yield
        if (scene.frame_start, scene.frame_end) != (start, end):
            raise RuntimeError("Export frame range changed during evaluation")
    finally:
        failure = None
        for field, requested in reversed(applied.items()):
            try:
                value = original[field]
                if (getattr(scene, field) == requested and
                        (value <= scene.frame_end if field == "frame_start" else value >= scene.frame_start)):
                    setattr(scene, field, value)
            except BaseException as exc:
                failure = exc
        if failure is not None:
            raise failure
        if any(getattr(scene, field) != value for field, value in original.items()):
            raise RuntimeError("Export range changed externally. Review the retained frame range.")


def _export_scene_fbx(filepath, object_names, start, end, overwrite, options):
    """Shared typed and generated export with scoped selection and a verified publication."""
    import bpy
    from uuid import uuid4
    from tech_connector.services.project_edit.publication import (
        _hold_source, _publish_if_vacant, publish_reviewed_archive,
    )
    from tech_connector.services.state_inspection import inspect_project_output

    if type(overwrite) is not bool:
        raise ValueError("overwrite must be Boolean")
    target = Path(filepath).expanduser().absolute()
    if target.suffix.casefold() != ".fbx" or target.resolve() != target or ".." in target.parts:
        raise ValueError("Choose an unredirected .fbx output file")
    if not _EXPORT_LOCK.acquire(blocking=False):
        raise RuntimeError("A Blender FBX export is already in progress")
    verified = None
    try:
        temporary = target.with_name("." + target.stem + ".tc-export-" + uuid4().hex + ".fbx")
        target.parent.mkdir(parents=True, exist_ok=True)
        parent = target.parent.lstat()

        def observe(path):
            if not os.path.samestat(parent, target.parent.lstat()):
                raise RuntimeError("FBX destination directory was replaced")
            if path == target:
                # A worker may have died after the shared publisher claimed the
                # original, leaving an apparently empty but unsafe destination.
                prefix = os.path.normcase("." + target.name + ".tc-recovery-")
                for sibling in target.parent.iterdir():
                    if os.path.normcase(sibling.name).startswith(prefix):
                        raise RuntimeError(f"Review the pending FBX recovery directory first: {sibling}")
            return inspect_project_output(target.parent, str(path))

        previous = observe(target)
        exists = previous["revision"] != "absent"
        if exists and not overwrite:
            raise FileExistsError("Export destination exists. Review it and explicitly allow overwrite")
        if exists and target.lstat().st_nlink != 1:
            raise ValueError("Do not overwrite a linked export")
        ctx = bpy.context
        scene, layer = ctx.scene, ctx.view_layer
        if ctx.mode != "OBJECT":
            raise ValueError("Leave edit or pose mode before exporting")
        start = scene.frame_start if start is None else start
        end = scene.frame_end if end is None else end
        if type(start) is not int or type(end) is not int or end < start:
            raise ValueError("Provide an ordered integer start_frame/end_frame range")

        def editor():
            return (_identity(ctx.scene), _identity(ctx.view_layer), ctx.mode, scene.frame_current,
                    scene.frame_subframe, _identity(layer.objects.active),
                    sorted(_identity(obj) for obj in ctx.selected_objects))

        baseline = editor()
        if object_names is not None:
            if (not isinstance(object_names, (list, tuple)) or not object_names
                    or any(not isinstance(n, str) or not n for n in object_names)):
                raise ValueError("object_names must contain exact object names")
            objects = [bpy.data.objects.get(n) for n in dict.fromkeys(object_names)]
            if any(obj is None or layer.objects.get(obj.name) != obj for obj in objects):
                raise ValueError("An export object is missing from the active view layer")
        else:
            objects = list(ctx.selected_objects if options["use_selection"] else scene.objects)
        if not objects or len({obj.name for obj in objects}) != len(objects):
            raise ValueError("Choose a nonempty, unambiguous set of Blender objects")
        names = [obj.name for obj in objects]

        def bindings(items):
            return [(_identity(obj), _identity(obj.data), _identity(obj.parent), obj.type)
                    for obj in items if obj is not None]

        original = bindings(objects)

        def check():
            if options["use_selection"]:
                items = [bpy.data.objects.get(name) for name in names]
                if any(obj is None or layer.objects.get(name) != obj for name, obj in zip(names, items)):
                    raise RuntimeError("An export object left the active view layer")
            else:
                items = scene.objects
            if editor() != baseline or bindings(items) != original:
                raise RuntimeError("The scene, selection, timeline or export objects changed")

        with _export_range(scene, start, end, check):
            check()
            override = nullcontext()
            if object_names is not None:
                # The built-in FBX exporter reads context.selected_objects. Avoid a
                # second write transaction on the artist's real view layer.
                override = ctx.temp_override(selected_objects=objects, active_object=objects[0], object=objects[0])
            with override:
                if options["use_selection"] and list(ctx.selected_objects) != objects:
                    raise RuntimeError("The requested FBX selection is unavailable")
                if observe(temporary)["revision"] != "absent":
                    raise FileExistsError("FBX staging location is occupied")
                export_fbx_file(str(temporary), bpy_module=bpy, **options)
                revision = observe(temporary)
                with temporary.open("rb") as stream:
                    _check_models(stream, objects)
                if observe(temporary) != revision:
                    raise RuntimeError("Staged FBX changed during inspection")
                verified = revision
            check()
        check()
        with _hold_source(temporary, binary=True) as stream:
            held = os.fstat(stream.fileno())
            if (held.st_nlink != 1 or not os.path.samestat(held, temporary.lstat())
                    or observe(temporary) != verified or observe(target) != previous):
                raise RuntimeError("FBX destination or staged file changed before publication")
            if exists:
                publish_reviewed_archive(target, temporary, previous["state"]["sha256"])
            else:
                _publish_if_vacant(temporary, target)
            result = observe(target)
            if (result["state"] != verified["state"] or not os.path.samestat(held, target.lstat())
                    or target.lstat().st_nlink != 1):
                raise RuntimeError("FBX destination changed during publication")
        return target, names, start, end, result["state"]["size"]
    finally:
        try:
            if (verified is not None and temporary.is_file() and temporary.lstat().st_nlink == 1
                    and observe(temporary) == verified):
                temporary.unlink()
        finally:
            _EXPORT_LOCK.release()


def export_fbx(
    filepath: str,
    selected_only: bool = True,
    apply_unit_scale: bool = True,
    axis_forward: str = "-Z",
    axis_up: str = "Y",
    object_names: list[str] | tuple[str, ...] | None = None,
    bake_animation: bool = True,
    add_leaf_bones: bool = False,
    start_frame: int | None = None,
    end_frame: int | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    selected_only = object_names is not None or bool(selected_only)
    options = dict(use_selection=selected_only, apply_unit_scale=bool(apply_unit_scale),
                   use_mesh_modifiers=True, axis_forward=str(axis_forward), axis_up=str(axis_up),
                   bake_anim=bool(bake_animation), bake_anim_use_all_actions=False,
                   bake_anim_use_nla_strips=False, add_leaf_bones=bool(add_leaf_bones))
    target, names, start, end, _ = _export_scene_fbx(
        filepath, object_names, start_frame, end_frame, overwrite, options)
    return {
        "ok": True,
        "filepath": str(target),
        "selected_only": bool(selected_only),
        "axis_forward": str(axis_forward),
        "axis_up": str(axis_up),
        "bake_animation": bool(bake_animation),
        "add_leaf_bones": bool(add_leaf_bones),
        "objects": names,
        "start_frame":start,"end_frame":end,"overwrite":overwrite,
        "verification_scope":"Binary FBX model names and byte publication verified. Motion and coordinate fidelity require independent reimport checks.",
    }


__all__ = ["export_fbx", "import_fbx"]
