"""Verify relative Garden edits from the original saved document and explicit inputs.

These calculations use no writer output or mutation helpers. The reader loads
only the affected fields into the comparison and fingerprints everything else.
"""

from __future__ import annotations

import hashlib
import json
import re
from copy import deepcopy


_SECTION = "track_id section_id "
_KEY = "channel_name frame value interpolation in_tangent out_tangent"
_TRANSFORM = {"frame_scale", "value_scale", "pivot_frame", "pivot_value",
              "frame_offset", "value_offset", "snap_interval"}
_SEQUENCE = ("tc.level_sequence", ("tracks", "bindings", "playback_range", "dependencies", "render_preset", "revision", "inputs"))
_MATERIAL = ("tc.material_instance", ("overrides", "static_switch_overrides"))
# Exact list of supported arguments. Fail registration if a writer adds a
# new option until the readback is able to verify its effects as well.
_INPUT_MAP = ("tc.input_map", ("actions", "contexts"))
_RIG = ("tc.control_rig", ("controls", "graph"))
_COMBAT = "tc.combat_damage_profile"
SAVED_EDITS = {
    "create_input_action": (*_INPUT_MAP, "action_name value_type context"),
    "add_input_mapping": (*_INPUT_MAP, "action_name key_name context device modifiers scale consume"),
    "rename_control_rig_control": (*_RIG, "control_id new_name"),
    "connect_control_rig_nodes": (*_RIG, "source_node target_node source_pin target_pin"),
    "add_gameplay_custom_events": ("tc.gameplay_class", ("events",), "event_names"),
    "add_gameplay_import_variables": ("tc.gameplay_class", ("variables",), "variable_names value_type"),
    "add_motion_matching_state_animations": ("tc.motion_matching_database",
                                             ("clip_asset_ids", "state_tags"), "state_tag animation_asset_ids"),
    "add_physics_asset_constraint": ("tc.physics_asset", ("bodies", "constraints"),
                                     "first_body second_body constraint_id preset settings"),
    "configure_combat_body_zone": (_COMBAT, ("body_zones",),
        "zone_id bone_patterns damage_multiplier armor stagger_multiplier critical severable sever_threshold "
        "detached_mesh_asset_id wound_cap_asset_id blood_effect_asset_id impact_effect_asset_id "
        "impact_audio_asset_id impact_decal_asset_id blood_decal_asset_id"),
    "configure_combat_hit_reaction": (_COMBAT, ("reaction_clips", "reaction_blend_seconds",
        "reaction_cooldown_seconds"), "reaction_key clip_asset_id blend_seconds cooldown_seconds"),
    "add_sequence_binding": (*_SEQUENCE, "name"),
    "duplicate_sequence_section": (*_SEQUENCE, _SECTION + "frame_offset row_offset"),
    "split_sequence_section": (*_SEQUENCE, _SECTION + "frame"),
    "author_sequence_camera_cuts": (*_SEQUENCE, "cameras"),
    "add_sequence_key": (*_SEQUENCE, _SECTION + _KEY),
    "add_sequence_keys": (*_SEQUENCE, _SECTION + "keys"),
    "transform_sequence_keys": (*_SEQUENCE, _SECTION + "channel_name"),
    "trim_sequence_section": (*_SEQUENCE, _SECTION + "start_frame end_frame slip_source"),
    "ripple_sequence_sections": (*_SEQUENCE, "track_ids from_frame delta_frames"),
    "set_material_instance_overrides": (*_MATERIAL, "overrides replace static_switches"),
    "revert_material_instance_overrides": (*_MATERIAL, "names"),
    "swap_inventory_slots": ("tc.inventory_definition", ("assignments",), "first_slot_id second_slot_id"),
}


def owner_key(operation):
    if SAVED_EDITS[operation][0] == _COMBAT:
        return "profile_asset_id"
    return "inventory_asset_id" if operation == "swap_inventory_slots" else "asset_id"


def inspection_contract(name, row):
    inputs = {owner_key(name), *SAVED_EDITS[name][2].split()}
    if set(row["parameters"]) != inputs or bool(row["var_keyword"]) != (name in {"transform_sequence_keys", "add_sequence_binding"}):
        raise ValueError(f"Review changed saved edit arguments for {name}")
    return {"operation": "editor.inspect_saved_edit", "params": {"asset_id": owner_key(name)},
            "literal_params": {"operation": name}}


def _unique(items, key, *, aliases=("id",), optional=False):
    if not isinstance(key, str) or not key.strip():
        raise ValueError("A nonempty saved target is required.")
    matches = [item for item in items if any(item.get(field) == key for field in aliases)]
    if not matches and optional:
        return None
    if len(matches) != 1:
        raise ValueError(f"Missing or ambiguous saved target: {key}")
    return matches[0]


def inspect_saved_edit(api, asset_id, operation):
    if operation not in SAVED_EDITS:
        raise ValueError("Unknown saved edit")
    family, fields, _ = SAVED_EDITS[operation]
    record = api.database.asset(asset_id)
    if (not record or record.asset_id != asset_id or record.asset_type != family
            or record.status != "ready" or record.source_path.is_symlink()
            or not record.source_path.resolve().is_relative_to(api.project_root)):
        raise ValueError("Invalid saved edit target")
    if family == "tc.level_sequence":
        from .sequence_edit_readback import inspect_sequence
        return inspect_sequence(api.project_root, api.database, record, operation)
    data = record.source_path.read_bytes()
    if hashlib.sha256(data).hexdigest() != record.content_hash:
        raise ValueError("Edited asset differs from the registered source.")
    document = json.loads(data)
    if document.get("type_id") != family:
        raise ValueError("Unexpected saved asset type")
    props = document["properties"]
    if family == "tc.inventory_definition":
        for row in props["assignments"]:
            api.inspect_saved_assignment(asset_id, "inventory", row["slot_id"])
    if family == "tc.material_instance":
        parent = api.database.asset(props["parent_material_id"])
        if not parent or parent.asset_type not in {"tc.material", "tc.material_instance"}:
            raise ValueError("Invalid material parent")
        api._check_saved_source(parent)
    state = {key: props.pop(key) for key in fields if key in props}
    if family == _COMBAT:
        refs = list(state.get("reaction_clips", {}).values())
        refs.extend(value for zone in state.get("body_zones", []) for key, value in zone.items()
                    if key.endswith("_asset_id") and value)
    elif family == "tc.motion_matching_database":
        refs = state["clip_asset_ids"]
    else:
        refs = []
    for key in set(refs):
        source = api.database.asset(key)
        if not source:
            raise ValueError("Missing saved dependency: " + key)
        api._check_saved_source(source)
    protected = json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return {"asset_id": asset_id, "operation": operation, "state": state,
            "protected_hash": hashlib.sha256(protected.encode()).hexdigest()}


def _material(state, params, operation):
    if operation == "revert_material_instance_overrides":
        names = set(params.get("names", ()))
        for key in _MATERIAL[1]:
            old = state.get(key, {})
            state[key] = {name: value for name, value in old.items() if names and name not in names}
        return
    for key, source in (("overrides", "overrides"), ("static_switch_overrides", "static_switches")):
        if params.get(source) is None:
            continue
        changes = params[source]
        if source == "static_switches" and not all(isinstance(value, bool) for value in changes.values()):
            raise ValueError("Material switches must be booleans.")
        state[key] = {**({} if params.get("replace") else state.get(key, {})), **changes}


def _insert_key(channels, row):
    name = row.get("channel_name") or row.get("channel") or "value"
    channel = _unique(channels, name, aliases=("id", "name"), optional=True)
    value = row["value"]
    if channel is None:
        kind = type(value).__name__
        if isinstance(value, (list, tuple)):
            kind = f"vector{len(value)}"
        elif kind not in {"bool", "int", "float"}:
            kind = "string"
        channel = {"id": name, "name": name, "value_type": kind, "keys": []}
        channels.append(channel)
    channel["keys"].append({"value": value, "frame": float(row["frame"]),
                            "interpolation": row.get("interpolation") or "linear",
                            "in_tangent": float(row.get("in_tangent", 0)),
                            "out_tangent": float(row.get("out_tangent", 0))})
    channel["keys"].sort(key=lambda key: key["frame"])


def _transform(channel, params):
    interval = params.get("snap_interval", 0)
    for key in channel["keys"]:
        for field in ("frame", "value"):
            if type(key[field]) not in (int, float):
                continue
            pivot = params.get("pivot_" + field, 0)
            delta = (key[field] - pivot) * float(params.get(field + "_scale", 1))
            key[field] = pivot + delta + float(params.get(field + "_offset", 0))
        if interval > 0:
            key["frame"] = round(key["frame"] / interval) * interval
    channel["keys"].sort(key=lambda key: key["frame"])


def _sequence(tracks, params, operation):
    if operation == "ripple_sequence_sections":
        selected = params.get("track_ids")
        for track in ([_unique(tracks, key) for key in selected] if selected else tracks):
            for section in track.get("sections", []):
                if section["start_frame"] >= params["from_frame"]:
                    section["start_frame"] += params["delta_frames"]
                    section["end_frame"] += params["delta_frames"]
        return
    track = _unique(tracks, params["track_id"])
    section = _unique(track["sections"], params["section_id"])
    if operation == "trim_sequence_section":
        original = section["start_frame"]
        for key in ("start_frame", "end_frame"):
            if params.get(key) is not None:
                section[key] = params[key]
        if section["start_frame"] >= section["end_frame"]:
            raise ValueError("Trim would create an empty section.")
        shift = section["start_frame"] - original
        if shift and params.get("slip_source", True):
            section["source_offset"] = float(section.get("source_offset", 0)) + shift * (section.get("time_scale") or 1)
    elif operation == "transform_sequence_keys":
        _transform(_unique(section["channels"], params["channel_name"]), params)
    else:
        channels = section.setdefault("channels", [])
        if operation == "add_sequence_key":
            _insert_key(channels, params)
        else:
            for row in params["keys"]:
                if set(row) - {*_KEY.split(), "channel"} or ("channel" in row and "channel_name" in row):
                    raise ValueError("Unexpected or ambiguous sequence key arguments")
                _insert_key(channels, row)


def _input(state, params, operation):
    actions = state.setdefault("actions", {})
    name = params["action_name"].strip()
    context = params.get("context") or "Gameplay"
    contexts = state.setdefault("contexts", [])
    if all((row.get("id") or row.get("name") if isinstance(row, dict) else row) != context for row in contexts):
        contexts.append({"id": context, "priority": 0, "enabled": True})
    if operation == "create_input_action":
        types = {"bool": "button", "boolean": "button", "float": "axis1d",
                 "vector2d": "axis2d", "vector": "axis3d"}
        key = (params.get("value_type") or "boolean").lower().replace("_", "")
        actions.setdefault(name, {"bindings": []})["value_type"] = types.get(key, key)
    else:
        binding = {"context": context, "device": params.get("device") or "keyboard_mouse",
                   "key": params["key_name"].strip(), "modifiers": list(params.get("modifiers", [])),
                   "scale": float(params.get("scale", 1)), "consume": params.get("consume", True)}
        bindings = actions[name].setdefault("bindings", [])
        if binding not in bindings:
            bindings.append(binding)


def _rig(state, params, operation):
    graph = state["graph"]
    if operation == "rename_control_rig_control":
        _unique(state["controls"], params["control_id"])["name"] = params["new_name"]
        for node in graph["nodes"]:
            if node.get("control_id") == params["control_id"]:
                node["title"] = params["new_name"]
        return
    edge = {}
    for end in ("source", "target"):
        edge[end] = _unique(graph["nodes"], params[end + "_node"])["id"]
        pin = end + "_pin"
        if params.get(pin):
            edge[pin] = params[pin]
    graph.setdefault("connections", []).append(edge)


def _physics(state, params):
    from ..authoring.tc_physics_joint_service import PHYSICS_JOINT_PRESETS, validate_physics_joint
    first, second = params["first_body"], params["second_body"]
    _unique(state["bodies"], first)
    _unique(state["bodies"], second)
    key = params.get("constraint_id") or f"{first}::{second}"
    preset = params.get("preset", "ragdoll").casefold()
    settings = params.get("settings") or {}
    if {"id", "first", "second"}.intersection(settings):
        raise ValueError("A physics setting cannot redirect a constraint.")
    # Reuse the public preset data and type normalizer, never the authoring operation.
    joint = {"id": key, "first": first, "second": second, "type": "fixed", "collision_enabled": False,
             "enabled": True, **(PHYSICS_JOINT_PRESETS[preset] if preset else {}), **settings}
    state.setdefault("constraints", []).append(validate_physics_joint(joint))


def _combat(state, params, operation):
    if operation == "configure_combat_hit_reaction":
        clips = state.setdefault("reaction_clips", {})
        key = params["reaction_key"].strip().casefold()
        target = params["clip_asset_id"].strip()
        if target:
            clips[key] = target
        else:
            clips.pop(key, None)
        for field in ("blend_seconds", "cooldown_seconds"):
            if params.get(field) is not None:
                state["reaction_" + field] = float(params[field])
        return
    key = params["zone_id"].strip()
    zones = state["body_zones"]
    zone = _unique(zones, key, aliases=("zone_id", "id"), optional=True)
    if zone is None:
        zone = {"bone_patterns": [], "damage_multiplier": 1.0, "armor": 0.0, "stagger_multiplier": 1.0,
                "critical": False, "severable": False, "sever_threshold": 100.0}
        zones.append(zone)
    zone["zone_id"] = key
    zone.update({field: params[field] for field in SAVED_EDITS[operation][2].split()
                 if field != "zone_id" and params.get(field) is not None})


def _gameplay(state, params, operation):
    if operation == "add_gameplay_custom_events":
        events = state.setdefault("events", [])
        for name in params["event_names"]:
            if name.strip() not in events:
                events.append(name.strip())
    else:
        rows = state.setdefault("variables", [])
        for name in params["variable_names"]:
            if not _unique(rows, name.strip(), aliases=("name",), optional=True):
                rows.append({"name": name.strip(), "type": params.get("value_type") or "float",
                             "default": 0.0, "replication": "local", "source": "imported_animation_curve",
                             "expose_to_cinematics": True})


def prepare_saved_edit(before, params, *, project_root=None):
    """Use the same reserved timeline identities during review and native execution."""
    if SAVED_EDITS[before["operation"]][0] == "tc.level_sequence":
        from .sequence_edit_readback import prepare
        edit = prepare(before, params, project_root)
        return edit.expected, edit
    return expected_edit_state(before, params), None


def expected_edit_state(before, params, *, reserve=None):
    """Calculate the exact requested state while preserving unrelated content."""
    operation = before["operation"]
    family, fields, allowed = SAVED_EDITS[operation]
    owner = owner_key(operation)
    permitted = {owner, *allowed.split()}
    if operation == "transform_sequence_keys":
        permitted.update(_TRANSFORM)
    if operation == "add_sequence_binding":
        from .sequence_edit_readback import _BINDING_FIELDS
        permitted.update(_BINDING_FIELDS)
    if (not before["asset_id"] or params.get(owner) != before["asset_id"]
            or set(params) - permitted or set(before["state"]) - set(fields)):
        raise ValueError("Saved edit target, fields or arguments do not match the registered operation.")
    expected = deepcopy(before)
    state = expected["state"]
    if family == "tc.level_sequence":
        from .sequence_edit_readback import project
        project(state, params, operation, reserve)
    elif family == "tc.material_instance":
        _material(state, params, operation)
    elif family == _COMBAT:
        _combat(state, params, operation)
    elif family == "tc.control_rig":
        _rig(state, params, operation)
    elif family == "tc.physics_asset":
        _physics(state, params)
    elif family == "tc.input_map":
        _input(state, params, operation)
    elif family == "tc.gameplay_class":
        _gameplay(state, params, operation)
    elif family == "tc.motion_matching_database":
        tagged = state.setdefault("state_tags", {}).setdefault(params["state_tag"], [])
        for clips in (tagged, state["clip_asset_ids"]):
            clips.extend(key for key in params["animation_asset_ids"] if key not in clips)
    elif operation == "swap_inventory_slots":
        first, second = params["first_slot_id"], params["second_slot_id"]
        swaps = {first: second, second: first}
        for assignment in state["assignments"]:
            slot = assignment["slot_id"]
            assignment["slot_id"] = swaps.get(slot, slot)
    else:
        raise ValueError("No independent measurement for this edit.")
    return expected


# Factory fields with a different saved representation. Each effect remains
# tied to a typed, reviewed destination that can be located without a receipt.
# Verify the entire saved graph, including wiring, typed parameter values and
# unrelated settings. All inputs to a composite comparison must be declared.
_GRAPH_INPUTS = {
    "create_sound_source_from_spec": {"spec"},
    "create_sine_tone_source": {"frequency_hz", "amplitude", "duration_seconds"},
    "create_parameterized_pbr_material": {"base_color", "roughness", "metallic"},
    "create_material_from_spec": {"nodes", "connections", "outputs", "material_domain", "material_properties"},
}


def _expected_cue(operation, params):
    from .audio_asset_service import sound_cue_defaults
    result = sound_cue_defaults()
    if operation == "create_sine_tone_source":
        duration = float(params.get("duration_seconds", 1.0))
        oscillator = {"frequency_hz": float(params.get("frequency_hz", 440.0)),
                      "amplitude": float(params.get("amplitude", 0.2)),
                      "duration_seconds": duration, "waveform": "sine"}
        result["duration_limit_seconds"] = duration
        result["graph"]["nodes"].insert(0, {"id": "oscillator", "type": "oscillator", "parameters": oscillator})
        result["graph"]["connections"] = [{"source": "oscillator", "target": "output"}]
    else:
        spec = deepcopy(params["spec"])
        graph = deepcopy(spec.get("graph") or spec)
        graph.setdefault("nodes", result["graph"]["nodes"])
        graph.setdefault("connections", [])
        result.update(spec)
        result["graph"] = graph
    return result


def _expected_material(operation, params):
    from .material_asset_service import material_preset
    result = material_preset("default_lit")
    nodes, links = [], []
    terminal = "material_output"
    if operation == "create_parameterized_pbr_material":
        color = list(map(float, params.get("base_color", (0.18, 0.35, 0.8, 1.0))))
        if len(color) == 3:
            color.append(1.0)
        result.update(base_color=color, roughness=float(params.get("roughness", 0.5)),
                      metalness=float(params.get("metallic", 0.0)))
        for index, (key, prop, title) in enumerate([
            ("base_color", "base_color", "Base Color"), ("roughness", "roughness", "Roughness"),
            ("metallic", "metalness", "Metallic"),
        ]):
            nodes.append({"id": key, "opcode": "parameter", "title": title,
                          "position": [240 * (index - 2), 0],
                          "parameters": {"name": title.replace(" ", ""), "value": result[prop]}})
            links.append({"source": key, "source_output": "", "target": terminal, "target_input": prop})
    else:
        result.update(deepcopy(params.get("material_properties") or {}))
        result["domain"] = (params.get("material_domain") or "surface").strip().casefold().removeprefix("md_")
        for index, raw in enumerate(params["nodes"]):
            cls = raw.get("expression_class") or raw.get("class") or ""
            opcode = str(raw.get("opcode") or "").strip().casefold()
            if not opcode:
                matches = [key for key in ("texture", "multiply", "add", "subtract", "divide", "lerp",
                                             "parameter", "constant") if key in cls.casefold()]
                if not matches and cls:
                    raise ValueError("Use an explicit material opcode for an unknown expression.")
                opcode = "sample_texture" if "texture" in matches else next(iter(matches), "constant")
            nodes.append({"id": str(raw.get("id") or f"node_{index + 1}").strip(),
                          "opcode": opcode, "title": str(raw.get("title") or cls or opcode),
                          "position": list(raw.get("position") or (240 * (index - 2), 0)),
                          "parameters": dict(raw.get("parameters") or raw.get("properties") or {})})
        ids = {node["id"] for node in nodes}
        while terminal in ids:
            terminal += "_"
        for edge in params.get("connections", ()):
            links.append({"source": edge["source"], "target": edge["target"],
                          "source_output": edge.get("source_output") or edge.get("source_pin") or "",
                          "target_input": edge.get("target_input") or edge.get("target_pin") or ""})
        for output in params.get("outputs", ()):
            pin = (output.get("material_property") or output.get("property") or "").strip()
            links.append({"source": output["source"], "source_output": output.get("source_output") or "",
                          "target": terminal, "target_input": pin.removeprefix("MP_").casefold()})
    nodes.append({"id": terminal, "opcode": "surface_output", "title": "Surface Output", "parameters": {}})
    result["graph"] = {"nodes": nodes, "connections": links}
    return result


FACTORIES = {
    **{operation: ("sound_cue" if operation in {"create_sine_tone_source", "create_sound_source_from_spec"}
                   else "material", {"properties": ("name", operation)}) for operation in _GRAPH_INPUTS},
    "create_prefab": ("prefab", {
        "properties.entities": ("entities", "entities"), "properties.exposed_properties": "exposed_properties"}),
    "create_prefab_variant": ("prefab", {
        "properties.base_prefab_id": "base_prefab_id", "properties.variant_overrides": "overrides",
        "properties.removed_entity_ids": ("removed_entity_ids", "sorted_ids"),
        "properties.added_entities": ("added_entities", "entities")}),
    "create_ik_rig": ("ik_rig", {"properties.skeleton_id": "skeleton_id",
        "properties.retarget_root": "retarget_root", "properties.skeleton_bones": ("bones", "bones")}),
    "create_skin_binding": ("skin_binding", {"properties.mesh_id": "mesh_id",
        "properties.skeleton_id": "skeleton_id", "skin_cluster": ("dcc_payload", "skin_cluster")}),
    "create_groom": ("groom", {"properties.groups": ("groups", "groups"),
        "properties.material_ids": "material_ids", "properties.source.path": "source_path",
        "properties.physics_asset_id": "physics_asset_id", "saved_lods": "lod_count"}),
    "create_cloth": ("cloth", {"properties.source_mesh_id": "source_mesh_id",
        "properties.skin_binding_id": "skin_binding_id", "properties.fabric_material_id": "fabric_material_id",
        "vertex_count": "vertex_count", "mask": ("fixed_vertices", "mask"),
        "transition_mask": ("transition_vertices", "mask")}),
    "create_skeletal_mesh_asset": ("skeletal_mesh", {"properties.skeleton_id": "skeleton_id",
        "properties.skin_binding_id": "skin_binding_id", "saved_lods": "lod_count",
        "properties.bone_lods": ("bones", "bone_lods"), "protected_lods": ("preserve_bones", "bone_lods")}),
}
FACTORIES["create_verified_ik_rig"] = ("ik_rig", {
    **FACTORIES["create_ik_rig"][1], "properties.chains": ("chains", "explicit_chains"),
    "properties.skeleton_bones": ("bones", "explicit_bones"), "matched_skeleton": ("bones", "derived"),
    "matched_chains": ("chains", "derived")})


def factory_contract(name, row):
    kind, fields = FACTORIES[name]
    checks = {"name": {"parameter": "name", "asset_name": True}}
    for path, binding in fields.items():
        if isinstance(binding, tuple):
            checks[path] = {"parameter": binding[0], "asset_projection": binding[1], "exact": True}
        else:
            checks[path] = {"parameter": binding}
    inputs = {"folder", *(item["parameter"] for item in checks.values())}
    inputs.update(_GRAPH_INPUTS.get(name, ()))
    if row["var_keyword"] or set(row["parameters"]) != inputs:
        raise ValueError(f"Review changed authoring inputs for {name}")
    return {"operation": "editor.inspect_authored_asset", "params": {"folder": "folder", "name": "name"},
            "literal_params": {"type_id": "tc." + kind}, "checks": checks,
            "assertions": {"type_id": {"equals": "tc." + kind}, "asset_id": {"truthy": True}}}


_SKIN = ("influences", "vertex_weights", "max_influences", "normalize", "topology")


def projected_factory_value(kind, value, params):
    """Normalize caller inputs independently of the document loaded by the inspector."""
    if isinstance(value, dict) and "from_action" in value:
        raise ValueError("Resolve the source before normalizing derived asset properties.")
    if kind in _GRAPH_INPUTS:
        if kind in {"create_sine_tone_source", "create_sound_source_from_spec"}:
            return _expected_cue(kind, params)
        return _expected_material(kind, params)
    if kind == "entities":
        entities = deepcopy(list(value))
        used = set()
        for index, item in enumerate(entities):
            label = re.sub("[^a-zA-Z0-9_]+", "_", item.get("name") or "Entity").strip("_") or "Entity"
            key = str(item.get("entity_id") or "").strip() or f"{label}_{index}"
            if key in used:
                raise ValueError("Provide distinct prefab entity IDs.")
            used.add(key)
            item["entity_id"] = key
        return entities
    if kind == "sorted_ids":
        return sorted(set(value))
    if kind == "derived":
        return True if not value else None
    if kind == "explicit_chains":
        return value or None
    if kind == "explicit_bones" and not value:
        return None
    if kind in {"bones", "explicit_bones"}:
        return [{"name": item} if isinstance(item, str) else item for item in value]
    if kind == "skin_cluster":
        cluster = value.get("cluster") or value
        return {"influences": cluster.get("influences", []), "vertex_weights": cluster.get("vertex_weights", []),
                "max_influences": cluster.get("max_influences", 4), "normalize": cluster.get("normalize", True),
                "topology": value.get("topology") or cluster.get("topology", {})}
    if kind == "mask":
        if not params.get("vertex_count") and value:
            raise ValueError("Cloth vertex weights require a vertex count.")
        mask = {str(k): 0.0 for k in params.get("fixed_vertices", [])}
        mask.update({str(k): float(v) for k, v in (params.get("transition_vertices") or {}).items()})
        return {key: weight for key, weight in mask.items() if weight != 1.0}
    if kind == "bone_lods":
        from .character_asset_service import generate_bone_lods
        bones = params.get("bones", ())
        # No remap can be calculated for a cycle. Reject it before calling
        # the LOD policy, even when all of its bones are currently retained.
        parents = {}
        for row in bones:
            if isinstance(row, str):
                name, parent = row.strip(), ""
            else:
                name = str(row.get("name") or row.get("id") or "").strip()
                parent = str(row.get("parent") or row.get("parent_id") or "").strip()
            if not name or name in parents:
                raise ValueError("Skeletal LODs require distinct, nonempty bones.")
            parents[name] = parent
        checked = set()
        for bone in parents:
            chain = set()
            while bone in parents and bone not in checked:
                if bone in chain:
                    raise ValueError("Cannot derive LODs for a circular skeleton.")
                chain.add(bone)
                bone = parents[bone]
            checked.update(chain)
        return generate_bone_lods(bones, count=params.get("lod_count", 4),
                                  preserve_bones=params.get("preserve_bones", ()))
    if kind == "groups":
        from .groom_asset_service import groom_group_preset
        groups = []
        for i, requested in enumerate(value):
            preset = groom_group_preset(requested.get("preset", "scalp"))
            sim = {"enabled": bool(preset.pop("simulation"))}
            for field in ("solver", "bend_stiffness", "stretch_stiffness", "damping"):
                sim[field] = preset.pop(field)
            group = {"name": f"Group {i}", **preset, **requested}
            group["simulation"] = {**sim, **requested.get("simulation", {})}
            groups.append(group)
        return groups
    raise ValueError("Unknown derived authoring property")


def factory_evidence(api, owner, props):
    """Corroborate cross-document references and inspect derived saved data."""
    family = owner.asset_type
    if family in {"tc.sound_cue", "tc.material"}:
        if family == "tc.sound_cue":
            from .audio_asset_service import _audio_references, validate_audio_asset
            issues = validate_audio_asset(family, props)
            required = _audio_references(family, props)
        else:
            from .material_asset_service import _material_references, analyze_material_graph
            issues, _ = analyze_material_graph(props["graph"])
            required = {(key, "material_resource") for key in _material_references(props)}
        if any(issue.severity == "error" for issue in issues):
            raise ValueError("The saved asset graph is invalid.")
        api._check_saved_links(owner.asset_id, required)
        for key, _ in required:
            api._check_saved_source(api.database.asset(key))
    if family == "tc.prefab":
        if props.get("base_prefab_id"):
            api._check_saved_links(owner.asset_id, [(props["base_prefab_id"], "base_prefab")])
        api.prefabs.resolve(owner.asset_id)
    if family == "tc.ik_rig":
        names = {row.get("name") or row.get("id") for row in props.get("skeleton_bones", [])}
        for chain in props["chains"]:
            if names and {chain["start_bone"], chain["end_bone"]} - names:
                raise ValueError("Saved IK chain references an unknown bone.")
        from .rig_asset_service import automatic_ik_chains
        skeleton, document = api._authored_payload(props["skeleton_id"])
        api._check_saved_source(skeleton)
        return {"matched_skeleton": (skeleton.asset_type == "tc.skeleton"
                                      and props["skeleton_bones"] == document["properties"]["bones"]),
                "matched_chains": props["chains"] == automatic_ik_chains(props["skeleton_bones"])}
    if family == "tc.skin_binding":
        return {"skin_cluster": {key: props[key] for key in _SKIN}}
    if family == "tc.cloth":
        if props.get("preserve_imported_skinning") is not True:
            raise ValueError("Cloth creation must preserve imported skinning.")
        maps = props.get("property_maps") or {}
        weights = maps.get("skin_simulation", [])
        if (maps.get("animation_drive", []) != [1.0 - weight for weight in weights]
                or maps.get("max_distance", []) != weights):
            raise ValueError("Inconsistent saved cloth weights.")
        mask = {str(index): weight for index, weight in enumerate(weights) if weight != 1.0}
        return {"vertex_count": len(weights), "mask": mask, "transition_mask": mask}
    if family == "tc.groom":
        api._check_saved_links(owner.asset_id, [(key, "hair_material") for key in props["material_ids"]])
        if [lod["lod"] for lod in props["lods"]] != list(range(len(props["lods"]))):
            raise ValueError("Incomplete groom levels of detail.")
        return {"saved_lods": len(props["lods"])}
    if family == "tc.skeletal_mesh":
        levels = list(range(len(props["lods"])))
        if (not levels or [lod["level"] for lod in props["lods"]] != levels
                or [lod["level"] for lod in props["bone_lods"]] != levels):
            raise ValueError("Inconsistent skeletal detail levels.")
        complete = set(props["bone_lods"][0]["retained_bones"])
        previous = complete
        for lod in props["bone_lods"]:
            retained, removed = set(lod["retained_bones"]), set(lod["removed_bones"])
            remap = lod["parent_remap"]
            if (not retained <= previous or removed != complete - retained
                    or set(remap) != removed or set(remap.values()) - retained):
                raise ValueError("Invalid skeletal LOD membership or parent remap.")
            previous = retained
        return {"saved_lods": len(levels), "protected_lods": props["bone_lods"]}
    return {}
