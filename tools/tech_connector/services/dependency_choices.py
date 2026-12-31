"""Compile model-facing dependency choices from the current proposal prefix."""
from __future__ import annotations

import re

from .result_contracts import link_state, MCP_ROOT


def _paths(row):
    for name in row.get("result_fields", ()):
        if "{index}" not in name:
            yield name
    if link_state(row.get("result_kind"), (), "$") == "declared":
        yield "$"

    def descend(schema, prefix):
        if isinstance(schema, dict):
            for key, child in schema.get("properties", {}).items():
                if key and "." not in key:
                    yield prefix + key
                    yield from descend(child, prefix + key + ".")

    yield from descend(row.get("structured_content_schema"), MCP_ROOT + ".")


def asset_paths(row, operation, parameter):
    """Use the same asset type and output contract as native execution."""
    if row.get("host") != "tech_connector":
        return ()
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    from .engine_editor_operation_service import asset_reference_mismatch
    source = row["operation"]
    producer = registered_dcc_operation(row["host"], source)
    fields = (producer.invocation_contract or {}).get("result_fields", ()) if producer else ()
    if not fields or asset_reference_mismatch(source, operation, parameter=parameter,
            type_id={**row.get("fixed", {}), **row.get("args", {})}.get("type_id")):
        return ()
    if parameter != "asset_id" and parameter.endswith("_asset_id"):
        if parameter in fields:
            return (parameter,)
        # A named sibling cannot stand in for another named output.
        return ("asset_id",) if "asset_id" in fields else ()
    return tuple(k for k in fields if re.fullmatch(r"(?:\w+_)?asset_id", k))


def _reference(spec):
    return (spec.get("type") == "object"
            and set(spec.get("required", ())) == {"from_action", "result_path"}
            and set(spec.get("properties", {})) == {"from_action", "result_path"})


def has_dependency_slots(spec):
    if not isinstance(spec, dict):
        return False
    return (_reference(spec) or spec.get("pattern", "").startswith("^(planned_")
            or any(has_dependency_slots(child) for child in spec.get("properties", {}).values())
            or has_dependency_slots(spec.get("items"))
            or any(has_dependency_slots(child) for arm in ("oneOf", "anyOf") for child in spec.get(arm, ())))


def bind_choices(field, earlier, bindings):
    """Narrow a private calls schema. Never modify a registry schema or a saved draft.

    Removing only a required unavailable option defers its tool until the
    next part. Optional slots, existing IDs and unrelated tools stay usable.
    """
    from jsonschema import Draft202012Validator
    options = field.get("items", {}).get("oneOf", ())
    active, deferred = [], []
    slots = 0

    def constrain(spec, name=""):
        nonlocal slots
        if not isinstance(spec, dict):
            return spec
        serialized = spec.get("pattern", "").startswith("^(planned_") and "tc[.]asset" in spec["pattern"]
        if serialized or _reference(spec):
            slots += 1
            validator = Draft202012Validator(spec)
            variants = []
            native = fixed.get("host") == "tech_connector" and (
                name.endswith("asset_id") or name in binding.get("asset_inputs", ()))
            if serialized:
                # The literal arm is still subject to the original persisted-ID convention.
                variants.append({**spec, "pattern": r"^(tc[.]asset[.].+)" +
                                 ("?$" if validator.is_valid("") else "$")})
            for row in earlier:
                source = row["call_id"]
                paths = asset_paths(row, fixed["operation"], name) if native else _paths(row)
                if serialized:
                    tokens = [source + "." + path for path in paths if validator.is_valid(source + "." + path)]
                    if tokens:
                        variants.append({"type":"string", "enum":tokens})
                    continue
                valid = [path for path in paths if validator.is_valid({"from_action":source, "result_path":path})]
                if valid:
                    variants.append({**spec, "properties":{
                        "from_action":{"const":source}, "result_path":{"type":"string","enum":valid}}})
            if not variants:
                return None
            return variants[0] if len(variants) == 1 else {"oneOf":variants}
        for branch in ("oneOf", "anyOf"):
            if branch in spec:
                variants = [v for item in spec[branch] if (v := constrain(item, name)) is not None]
                if not variants:
                    return None
                spec[branch] = variants
        props = spec.get("properties", {})
        for key, child in list(props.items()):
            value = constrain(child, key)
            if value is None:
                if key in spec.get("required", ()):
                    return None
                del props[key]
            else:
                props[key] = value
        if isinstance(spec.get("items"), dict):
            child = constrain(spec["items"], name.removesuffix("s"))
            if child is None:
                if spec.get("minItems", 0):
                    return None
                return {**spec, "maxItems":0}
            spec["items"] = child
        return spec

    for option in options:
        op = option.get("properties", {}).get("op", {}).get("const")
        binding = bindings.get(op, {})
        fixed = binding.get("fixed_arguments", {})
        if constrain(option) is None:
            deferred.append(op)
        else:
            active.append(option)
    if slots:
        field["items"]["oneOf"] = active
        return {"slots":slots, "deferred":deferred}
    return {}
