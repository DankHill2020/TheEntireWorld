"""Assign independent Alembic playback phases without duplicating disk files."""

import hashlib
import json


def _phase_scope(phases, cache_start, period, scene_start):
    import bpy

    if any(type(n) is not int for n in (cache_start, period, scene_start)) or not 2 <= period <= 100000:
        raise ValueError("Use integer start frames and a loop period from 2 to 100000")
    if not isinstance(phases, dict) or not 1 <= len(phases) <= 64:
        raise ValueError("Provide phase offsets for up to 64 exact object names")
    selected, rows = [], []
    for name, offset in sorted(phases.items()):
        if type(offset) is not int or abs(offset) > 1000000:
            raise ValueError("Use bounded integer offsets in frames")
        obj = bpy.data.objects.get(name)
        if obj is None or not obj.is_editable or obj.type != "MESH":
            raise ValueError(f"Choose an editable mesh by exact name: {name}")
        modifiers = [m for m in obj.modifiers if m.type == "MESH_SEQUENCE_CACHE"]
        if len(modifiers) != 1:
            raise ValueError(f"Expected one mesh sequence cache on {name}")
        mod = modifiers[0]
        cache = mod.cache_file
        if not cache or cache.is_sequence or not cache.filepath.lower().endswith(".abc") or not mod.object_path:
            raise ValueError(f"Expected a single-file Alembic mesh sample on {name}")
        selected.append((obj,mod,cache,offset))
        rows.append(dict(object=name, object_uid=obj.session_uid, modifier=mod.name,
                         object_path=mod.object_path, filepath=cache.filepath, cache_uid=cache.session_uid,
                         override_frame=cache.override_frame, frame_offset=cache.frame_offset, offset=offset))
    if len({row["filepath"] for row in rows}) != 1:
        raise ValueError("Choose meshes using the same Alembic file")
    inputs = dict(cache_start=cache_start, period=period, scene_start=scene_start, rows=rows)
    return selected, inputs


def _expression(cache_start, period, scene_start, offset):
    return f"(frame - ({scene_start}) + ({offset})) % {period} + ({cache_start})"


def inspect_cache_phases(phases, cache_start, period, scene_start):
    selected, inputs = _phase_scope(phases, cache_start, period, scene_start)
    digest = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    drivers = []
    for obj, mod, cache, offset in selected:
        curves = cache.animation_data.drivers if cache.animation_data else ()
        frame_curves = [curve for curve in curves if curve.data_path == "frame"]
        expected = _expression(cache_start, period, scene_start, offset)
        drivers.append(bool(cache.override_frame and not cache.frame_offset and len(frame_curves) == 1
                            and frame_curves[0].driver.expression == expected
                            and not frame_curves[0].mute))
    return dict(ok=True, context_fingerprint=digest, **inputs,
                matches=all(drivers) and len({row["cache_uid"] for row in inputs["rows"]}) == len(selected))


def apply_cache_phases(phases, cache_start, period, scene_start, expected_context_fingerprint):
    import bpy

    before = inspect_cache_phases(phases, cache_start, period, scene_start)
    if before["context_fingerprint"] != expected_context_fingerprint:
        raise ValueError("A mesh or its Alembic cache binding changed after inspection")
    if before["matches"]:
        return {**before, "changed": False}
    selected, _ = _phase_scope(phases, cache_start, period, scene_start)
    copies = []
    try:
        for obj, mod, original, offset in selected:
            clone = original.copy()
            copies.append((obj, mod, original, clone))
            clone.animation_data_clear()
            clone.override_frame = True
            clone.frame_offset = 0
            frame = clone.driver_add("frame")
            frame.driver.expression = _expression(cache_start, period, scene_start, offset)
            mod.cache_file = clone
            obj.update_tag()
        bpy.context.view_layer.update()
        after = inspect_cache_phases(phases, cache_start, period, scene_start)
        if not after["matches"]:
            raise RuntimeError("Could not confirm all independent frame drivers")
        return {**after, "changed": True}
    except Exception:
        for obj, mod, original, clone in reversed(copies):
            mod.cache_file = original
            obj.update_tag()
            if not clone.users:
                bpy.data.batch_remove(ids=[clone])
        bpy.context.view_layer.update()
        raise
