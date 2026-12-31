"""Guarded cross-object relative shape-key drivers using native Key targets."""

import hashlib
import json
import math


def _resolve(bpy, name, shape):
    obj = bpy.context.view_layer.objects.get(name)
    keys = obj.data.shape_keys if obj and obj.type == "MESH" and obj.mode == "OBJECT" else None
    key = keys.key_blocks.get(shape) if keys and keys.use_relative else None
    if (not key or key == keys.reference_key or key.mute or obj.show_only_shape_key
            or not keys.is_editable or obj.data.users != 1):
        raise ValueError(f"{name}/{shape} must be an editable, unshared, active relative shape key.")
    path = key.path_from_id("value")
    animation = keys.animation_data
    if animation and (animation.action or animation.nla_tracks):
        raise ValueError(f"{name} has a shape-key Action or NLA tracks. Inspect animation ownership first.")
    curves = [curve for curve in animation.drivers if curve.data_path == path] if animation else []
    return obj, keys, key, path, curves


def _bindings(bpy, source_object, source_key, target_object, target_key):
    source = _resolve(bpy, source_object, source_key)
    target = _resolve(bpy, target_object, target_key)
    if source[1] == target[1] or source[4]:
        raise ValueError("Use two separate Key datablocks and an undriven source slider.")
    if target[2].slider_min > source[2].slider_min or target[2].slider_max < source[2].slider_max:
        raise ValueError("The target slider must accept the full source range.")
    return source, target


def _scope(bpy, source, target):
    def describe(row):
        obj, keys, key, path, drivers = row
        return [obj.name, obj.session_uid, obj.data.session_uid, keys.session_uid,
                path, key.slider_min, key.slider_max, key.value, bool(drivers)]

    evidence = [bpy.context.scene.session_uid, bpy.context.view_layer.name, describe(source), describe(target)]
    return hashlib.sha256(json.dumps(evidence, allow_nan=False).encode()).hexdigest()


def preview_shape_key_driver(source_object, source_key, target_object, target_key):
    import bpy

    source, target = _bindings(bpy, source_object, source_key, target_object, target_key)
    if target[4]:
        raise ValueError("The target already has a driver. No replacement was authorized.")
    return {"ok": True, "source": source[3], "target": target[3],
            "source_key_uid": source[1].session_uid, "target_key_uid": target[1].session_uid,
            "target_has_driver": False, "context_fingerprint": _scope(bpy, source, target)}


def inspect_shape_key_driver(source_object, source_key, target_object, target_key):
    import bpy

    source, target = _bindings(bpy, source_object, source_key, target_object, target_key)
    if len(target[4]) != 1:
        raise ValueError("The target must have one value driver.")
    curve = target[4][0]
    driver = curve.driver
    variable = driver.variables[0] if len(driver.variables) == 1 else None
    binding = variable.targets[0] if variable and variable.type == "SINGLE_PROP" else None
    correct = bool(binding and binding.id_type == "KEY" and binding.id == source[1]
                   and binding.data_path == source[3] and driver.type == "AVERAGE"
                   and not curve.mute and not curve.modifiers and not curve.keyframe_points)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    observed = target[0].evaluated_get(depsgraph).data.shape_keys.key_blocks[target_key].value
    expected = source[2].value
    matches = correct and curve.is_valid and math.isclose(observed, expected, rel_tol=1e-6, abs_tol=1e-6)
    return {"ok": bool(matches), "exact_native_link": correct, "current_values_match": bool(matches),
            "source_value": expected, "evaluated_target_value": observed, "source_is_manual": True}


def link_shape_key_driver(source_object, source_key, target_object, target_key, expected_context_fingerprint):
    import bpy

    names = (source_object, source_key, target_object, target_key)
    before = preview_shape_key_driver(*names)
    if not expected_context_fingerprint or before["context_fingerprint"] != expected_context_fingerprint:
        raise ValueError("The shape-key binding changed since preview. Review the current scene again.")
    source, target = _bindings(bpy, *names)
    original = target[2].value
    had_animation = target[1].animation_data is not None
    try:
        curve = target[2].driver_add("value")
        # Blender seeds a new driver with mapping points. Use the raw driver
        # value so the link stays one-to-one across the entire slider range.
        curve.keyframe_points.clear()
        for modifier in list(curve.modifiers):
            curve.modifiers.remove(modifier)
        driver = curve.driver
        driver.type = "AVERAGE"
        variable = driver.variables.new()
        variable.name = "source_value"
        variable.type = "SINGLE_PROP"
        binding = variable.targets[0]
        binding.id_type = "KEY"
        binding.id = source[1]
        binding.data_path = source[3]
        target[1].update_tag()
        bpy.context.view_layer.update()
        if not inspect_shape_key_driver(*names)["ok"]:
            raise RuntimeError("The native driver did not evaluate from the requested source.")
    except Exception:
        target[2].driver_remove("value")
        if not had_animation:
            target[1].animation_data_clear()
        target[2].value = original
        target[1].update_tag()
        bpy.context.view_layer.update()
        raise
    return {"ok": True, "source_object": source_object, "source_key": source_key,
            "target_object": target_object, "target_key": target_key}
