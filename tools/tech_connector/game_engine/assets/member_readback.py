"""Read named members from saved asset documents using explicit identities."""

# Owner type, collection traversal, target argument names, property argument.
# @ selects a unique member in a list, $ selects a named dictionary entry.
MEMBERS = {
    "effect_emitter_property": ("tc.effect_system","emitters @","emitter_id","property_name"),
    "effect_renderer_property": ("tc.effect_system","emitters @ renderers @","emitter_id renderer_id","property_name"),
    "effect_module_input": ("tc.effect_system","emitters @ modules @module parameters","emitter_id module_id","input_name"),
    "effect_user_parameter": ("tc.effect_system","parameters","","parameter_name"),
    "control_rig_property": ("tc.control_rig","controls @","control_id","property_name"),
    "control_rig_default": ("tc.control_rig","controls @","control_id",None),
    "physics_body_property": ("tc.physics_asset","bodies @","body_id","property_name"),
    "physics_constraint_property": ("tc.physics_asset","constraints @","constraint_id","property_name"),
    "physics_profile_property": ("tc.physics_asset","profiles $ $","profile_type profile_name","property_name"),
    "retarget_profile_property": ("tc.ik_retargeter","profiles $","profile_name","property_name"),
    "motion_matching_database_property": ("tc.motion_matching_database","","","property_name"),
}


def read_member(api, asset_id, member, field, primary, secondary):
    expected_type, route, selectors, _ = MEMBERS[member]
    owner, doc = api._authored_payload(asset_id)
    if owner.asset_type != expected_type or doc.get("type_id") != expected_type or owner.status != "ready":
        raise ValueError("Wrong or unavailable member owner")
    keys = [primary, secondary][:len(selectors.split())]
    if not all(isinstance(v,str) and v.strip() for v in [*keys, field]):
        raise ValueError("Empty member selector")
    ids = iter(keys)
    node = doc["properties"]
    for step in route.split():
        if step in {"@", "@module"}:
            target = next(ids)
            candidates = [row for row in node if (row.get("id") or
                          (row.get("type") if step == "@module" else None)) == target]
            if len(candidates) != 1:
                raise ValueError("Missing or ambiguous member identity")
            node = candidates[0]
        else:
            node = node[next(ids) if step == "$" else step]
    if member in {"physics_body_property","physics_constraint_property","control_rig_property","effect_emitter_property"}:
        if "." in field:
            for segment in field.split("."):
                node = node[segment]
            value = node
        elif member in {"physics_body_property","physics_constraint_property"}:
            stack, matches = [node], []
            while stack:
                current = stack.pop()
                if field in current:
                    matches.append(current[field])
                stack.extend(v for v in current.values() if isinstance(v,dict))
            if len(matches) != 1:
                raise ValueError("Missing or ambiguous field, use a dotted path")
            value = matches[0]
        else:
            value = node[field]
    else:
        value = node[field]
    return {"asset_id":owner.asset_id, "value":value}

