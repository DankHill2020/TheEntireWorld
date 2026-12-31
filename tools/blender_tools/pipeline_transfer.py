"""Reusable Blender preparation operations for cross-DCC transfers."""

from __future__ import annotations

import re
from collections import OrderedDict
from hashlib import sha256
from math import isclose, isfinite
from typing import Any


# Retain only scalar scene identities and geometry digests. A missing baseline
# after a Blender restart is a reconciliation case, never permission to replay.
_TRANSFER_SOURCES = OrderedDict()


def _transfer_name(name, clean):
    return (re.sub(r"[^A-Za-z0-9_]+", "_", name).strip("_") or "Mesh") if clean else name


def _mesh_state(obj):
    """Fingerprint world geometry, face assignments, and object/mesh material overrides."""
    digest = sha256()
    matrix = obj.matrix_world
    for vertex in obj.data.vertices:
        point = matrix @ vertex.co
        if not all(map(isfinite, point)):
            raise ValueError("Invalid mesh coordinate on " + obj.name)
        digest.update(("%.5g %.5g %.5g\n" % tuple(point)).encode())
    for polygon in obj.data.polygons:
        digest.update(str((tuple(polygon.vertices), polygon.material_index)).encode())
    slots = tuple((slot.link, slot.material.session_uid if slot.material else None)
                  for slot in obj.material_slots)
    return digest.digest(), slots


def _selection(bpy):
    active = bpy.context.view_layer.objects.active
    return (frozenset(obj.session_uid for obj in bpy.context.selected_objects),
            active.session_uid if active else None)


def _remember_transfer(bpy, requested, meshes, clean, levels, collision, width):
    if len(set(requested)) != len(requested) or any(bpy.context.scene.objects.get(n) is None for n in requested):
        raise ValueError("Transfer requires distinct existing object names")
    destinations = set()
    sources = {}
    for obj in meshes:
        name = _transfer_name(obj.name, clean)
        copies = [f"{name}_LOD{i}" for i in range(1, levels + 1)]
        if collision:
            copies.append(f"UCX_{name}_00")
        for key in [name, *copies]:
            existing = bpy.data.objects.get(key)
            if key in destinations or (existing is not None and existing != obj) or len(key.encode()) > 63:
                raise ValueError("Unavailable or ambiguous transfer destination: " + key)
            destinations.add(key)
        if clean and (len((name + "_Mesh").encode()) > 63 or bpy.data.meshes.get(name + "_Mesh") not in (None, obj.data)):
            raise ValueError("The prepared mesh data name is already in use: " + name)
        if ((width and obj.modifiers.get("TC_TransferBevel"))
                or (levels and obj.modifiers.get("AIStudio_LOD"))):
            raise ValueError("A transfer modifier already exists on " + name)
        sources[name] = (obj.session_uid, obj.data.session_uid, *_mesh_state(obj))
    key = tuple(requested)
    _TRANSFER_SOURCES[key] = (bpy.context.scene.session_uid, _selection(bpy), sources)
    _TRANSFER_SOURCES.move_to_end(key)
    while len(_TRANSFER_SOURCES) > 8:
        _TRANSFER_SOURCES.popitem(last=False)


def inspect_transfer_meshes(
    objects=None, *, clean_names=True, apply_transforms=True, lod_count=0,
    ensure_material_slots=False, create_collision=False, bevel_width=0.0, bevel_segments=2,
) -> dict:
    """Re-read authored geometry, modifier stacks, target identities and protected selection."""
    import bpy
    key = tuple(objects or ())
    if key not in _TRANSFER_SOURCES:
        raise ValueError("The source mesh snapshot is unavailable in this Blender session")
    scene, selection, sources = _TRANSFER_SOURCES[key]
    if scene != bpy.context.scene.session_uid:
        raise ValueError("The transfer scene changed")
    issues = []
    seen = set()
    for name, (identity, data_id, geometry, materials) in sources.items():
        obj = bpy.context.scene.objects.get(name)
        if (not obj or obj.type != "MESH" or obj.session_uid != identity or obj.data.session_uid != data_id
                or (clean_names and obj.data.name != name + "_Mesh")):
            issues.append(name)
            continue
        digest, slots = _mesh_state(obj)
        if digest != geometry or ((materials or not ensure_material_slots) and materials != slots) or (
                ensure_material_slots and not materials and (len(slots) != 1 or slots[0][1] is None)):
            issues.append(name + " geometry or materials")
        basis = obj.matrix_basis.to_3x3()
        if apply_transforms and not all(isclose(basis[i][j], float(i == j), abs_tol=1e-5)
                                        for i in range(3) for j in range(3)):
            issues.append(name + " rotation/scale")
        for level in range(-int(bool(create_collision)), int(lod_count) + 1):
            target = name if not level else (f"{name}_LOD{level}" if level > 0 else f"UCX_{name}_00")
            copy = bpy.context.scene.objects.get(target)
            if (not copy or copy.type != "MESH" or copy.data.session_uid in seen
                    or (level and (copy.data == obj.data or _mesh_state(copy) != (digest, slots)))):
                issues.append(target)
                continue
            seen.add(copy.data.session_uid)
            if level > 0:
                lod = copy.modifiers.get("AIStudio_LOD")
                if (not lod or lod.type != "DECIMATE" or not lod.show_viewport or not lod.show_render
                        or not isclose(lod.ratio, max(.05, 1 / (level + 1)), abs_tol=1e-6)):
                    issues.append(target + " reduction")
            if bevel_width:
                bevel = copy.modifiers.get("TC_TransferBevel")
                if (not bevel or bevel.type != "BEVEL" or not bevel.show_viewport or not bevel.show_render
                        or bevel.limit_method != "ANGLE" or bevel.segments != bevel_segments
                        or not isclose(bevel.width, bevel_width, rel_tol=1e-6)):
                    issues.append(target + " bevel")
    return {"transfer_mismatches": issues, "selection_restored": _selection(bpy) == selection}


def process_meshes_for_transfer(
    objects: list[str] | tuple[str, ...] | None = None,
    *,
    clean_names: bool = True,
    apply_transforms: bool = True,
    lod_count: int = 0,
    ensure_material_slots: bool = False,
    create_collision: bool = False,
    bevel_width: float = 0.0,
    bevel_segments: int = 2,
) -> dict[str, Any]:
    """Prepare Blender meshes for export and report every mutation."""
    import bpy

    requested = [str(name) for name in (objects or []) if str(name)]
    meshes = [
        obj
        for obj in bpy.context.scene.objects
        if obj.type == "MESH" and (not requested or obj.name in requested)
    ]
    if not meshes:
        raise RuntimeError("No Blender mesh objects matched the transfer preparation request")

    renamed = {}
    transformed = []
    materials = []
    collisions = []
    lods = []
    bevels = []
    armatures = []
    width = float(bevel_width)
    segments = int(bevel_segments)
    if type(lod_count) is not int or lod_count < 0:
        raise ValueError("lod_count must be nonnegative")
    if not isfinite(width) or width < 0:
        raise ValueError("bevel_width must be nonnegative")
    if type(bevel_segments) is not int or segments < 1 or segments > 1000:
        raise ValueError("bevel_segments must be between 1 and 1000")
    _remember_transfer(bpy, requested, meshes, clean_names, int(lod_count), create_collision, width)
    previous_selection = tuple(bpy.context.selected_objects)
    previous_active = bpy.context.view_layer.objects.active
    try:
        # transform_apply is a selection-wide operator. A caller may have other
        # scene objects selected, so isolate each requested mesh before invoking it.
        for selected in previous_selection:
            selected.select_set(False)
        for obj in meshes:
            if clean_names:
                old_name = obj.name
                clean_name = _transfer_name(old_name, True)
                obj.name = clean_name
                obj.data.name = f"{clean_name}_Mesh"
                if old_name != clean_name:
                    renamed[old_name] = clean_name
            if apply_transforms:
                bpy.context.view_layer.objects.active = obj
                obj.select_set(True)
                try:
                    result = bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
                    if "FINISHED" not in result:
                        raise RuntimeError("Blender did not apply the transform on " + obj.name)
                    transformed.append(obj.name)
                finally:
                    obj.select_set(False)
            if ensure_material_slots and not obj.data.materials:
                material = bpy.data.materials.new(name=f"M_{obj.name}")
                obj.data.materials.append(material)
                materials.append(material.name)
            if width:
                modifier = obj.modifiers.new(name="TC_TransferBevel", type="BEVEL")
                modifier.width = width
                modifier.segments = segments
                modifier.limit_method = "ANGLE"
                bevels.append({"object": obj.name, "width": width, "segments": segments})

            for lod_index in range(1, max(0, int(lod_count)) + 1):
                duplicate = obj.copy()
                duplicate.data = obj.data.copy()
                duplicate.name = f"{obj.name}_LOD{lod_index}"
                bpy.context.collection.objects.link(duplicate)
                modifier = duplicate.modifiers.new(name="AIStudio_LOD", type="DECIMATE")
                modifier.ratio = max(0.05, 1.0 / (lod_index + 1))
                lods.append(duplicate.name)
            if create_collision:
                collision = obj.copy()
                collision.data = obj.data.copy()
                collision.name = f"UCX_{obj.name}_00"
                bpy.context.collection.objects.link(collision)
                collisions.append(collision.name)

            armature = obj.find_armature()
            if armature is not None and armature.name not in armatures:
                armatures.append(armature.name)
    finally:
        for selected in previous_selection:
            selected.select_set(True)
        bpy.context.view_layer.objects.active = previous_active

    export_objects = list(dict.fromkeys(
        [obj.name for obj in meshes] + armatures + lods + collisions
    ))

    return {
        "blender_scene": True,
        "export_objects": export_objects,
        "meshes": [obj.name for obj in meshes],
        "armatures": armatures,
        "renamed": renamed,
        "transformed": transformed,
        "materials": materials,
        "collision": collisions,
        "lods": lods,
        "bevels": bevels,
    }
