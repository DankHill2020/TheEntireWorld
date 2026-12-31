"""Small, reference-preserving repairs to modifier visibility drivers."""

import hashlib
import json
import re


def _visibility(object_name, modifier_name):
    import bpy

    obj = bpy.data.objects.get(object_name)
    if obj is None or obj.library is not None:
        raise ValueError("Choose an editable object by exact name")
    modifier = obj.modifiers.get(modifier_name)
    if modifier is None or modifier.type != "MASK":
        raise ValueError("Choose an existing Mask modifier")
    path = modifier.path_from_id("show_viewport")
    drivers = obj.animation_data.drivers if obj.animation_data else ()
    matches = [fc for fc in drivers if fc.data_path == path]
    if len(matches) != 1:
        raise ValueError("The Mask modifier needs exactly one viewport driver")
    fc = matches[0]
    driver = fc.driver
    if (driver.type != "SCRIPTED" or getattr(driver, "use_self", False) or fc.mute
            or fc.modifiers or fc.sampled_points or len(driver.variables) != 1):
        raise ValueError("Only an active single-variable Boolean driver without curve modifiers can be repaired")
    # Blender creates a two-key identity remap for new driver curves.
    # A Boolean only supplies these two input values. Preserve their mapping.
    endpoints = [float(fc.evaluate(value)) for value in (0, 1)]
    if endpoints != [0.0, 1.0]:
        raise ValueError("The driver curve remaps the Boolean endpoints. Review the curve before editing.")
    var = driver.variables[0]
    if var.type != "SINGLE_PROP" or not var.name.isidentifier():
        raise ValueError("The driver must use one named property variable")
    target = var.targets[0]
    if (target.id is None or not target.data_path
            or type(target.id.path_resolve(target.data_path)) is not bool):
        raise ValueError("The driver must reference a resolved Boolean property")
    expression = driver.expression.strip()
    if expression == var.name:
        inverted = False
    elif re.fullmatch(r"not\s+" + re.escape(var.name), expression):
        inverted = True
    else:
        raise ValueError("The expression is not a direct Boolean toggle. Inspect the driver manually.")
    state = dict(object_name=obj.name, object_uid=obj.session_uid, modifier_name=modifier.name,
                 path=path, variable=var.name, source=target.id.name_full,
                 source_uid=target.id.session_uid, source_path=target.data_path, inverted=inverted,
                 curve_endpoints=endpoints)
    return obj, driver, state


def inspect_mask_visibility_driver(object_name, modifier_name, inverted=False):
    _, _, state = _visibility(object_name, modifier_name)
    fingerprint = hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()
    return dict(ok=True, context_fingerprint=fingerprint, matches=state["inverted"] is inverted, **state)


def set_mask_visibility_driver(object_name, modifier_name, expected_context_fingerprint, inverted=False):
    import bpy

    if type(inverted) is not bool:
        raise ValueError("Choose direct or inverted Boolean visibility")
    before = inspect_mask_visibility_driver(object_name, modifier_name, inverted)
    if before["context_fingerprint"] != expected_context_fingerprint:
        raise ValueError("Modifier or driver changed after inspection")
    if before["matches"]:
        return {**before, "changed": False}
    obj, driver, state = _visibility(object_name, modifier_name)
    original = driver.expression
    try:
        driver.expression = ("not " if inverted else "") + state["variable"]
        obj.update_tag()
        bpy.context.view_layer.update()
        after = inspect_mask_visibility_driver(object_name, modifier_name, inverted)
        if not after["matches"]:
            raise RuntimeError("The existing visibility driver did not accept the requested polarity")
    except Exception:
        driver.expression = original
        obj.update_tag()
        raise
    return {**after, "changed": True}
