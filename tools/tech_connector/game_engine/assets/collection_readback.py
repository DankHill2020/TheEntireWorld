"""Saved collection lookups. Missing parents never prove a successful removal."""

# Collection, identity, parent, required presence and fields to compare.
EDITS = {
    "add_animation_state_machine": ("controller_layer", "name", None, True, {
        "item.name": "name", "item.id": "layer_id"}),
    "add_animation_state": ("named_state", "state_name", "layer_id", True, {
        "item.name": "state_name", "item.id": "state_id", "item.motion.asset_id": "motion_asset_id",
        "item.speed": "speed", "item.loop": "loop"}),
    "add_animation_transition": ("state_edge", "from_state", "layer_id", True, {
        "item.from": "from_state", "item.to": "to_state", "item.id": "transition_id", "item.duration": "duration",
        "item.exit_time": "exit_time", "item.conditions": "conditions"}),
    "add_animation_event": ("animation_event", "event_name", None, True, {
        "item.name": "event_name", "item.time": "time_seconds", "item.ratio": "timeline_ratio",
        "item.payload": "payload"}),
    "add_control_rig_element": ("control_element", "name", None, True, {
        "item.type": "element_type", "item.name": "name", "item.parent_id": "parent_id",
        "item.default_value": "default_value", "item.shape": "shape", "item.color": "color"}),
    "add_gameplay_component": ("class_component", "name", None, True, {
        "item.name": "name", "item.type": "component_type", "item.id": "component_id",
        "item.parent_id": "parent_id", "item.properties": "properties"}),
    "add_physics_body": ("physics_body", "bone_name", None, True, {
        "item.bone": "bone_name", "item.id": "body_id", "item.rigid_body.mass": "mass", "item.collider.shape": "shape"}),
    "add_motion_matching_schema_channel": ("motion_channel", "channel_type", "bone_name", True, {
        "item.type": "channel_type", "item.id": "channel_id", "item.weight": "weight"}),
    "add_ik_chain": ("ik_chain", "chain_name", None, True, {
        "item.name": "chain_name", "item.start_bone": "start_bone", "item.end_bone": "end_bone",
        "item.solver": "solver", "item.goal": "goal", "item.pole": "pole"}),
    "set_ik_chain_mapping": ("ik_mapping", "source_chain", None, True, {
        "item.source": "source_chain", "item.target": "target_chain", "item.weight": "weight",
        "item.translation_mode": "translation_mode", "item.rotation_mode": "rotation_mode"}),
    "add_effect_emitter": ("named_emitter", "name", None, True, {
        "item.id": "emitter_id", "item.name": "name", "item.capacity": "capacity",
        "item.simulation_target": "simulation_target", "item.spawn_rate": "spawn_rate"}),
    "set_cloth_map": ("cloth_map", "map_name", None, True, {"item.weights": "values"}),
    "configure_groom_simulation": ("groom_group", "group_name", None, True, {
        "item.simulation." + field: field
        for field in ("enabled", "solver", "cluster_count", "bend_stiffness", "damping", "gravity_scale",
                      "maximum_displacement", "collision_radius")}),
    "add_sequence_folder": ("folder", "name", None, True, {"item.name": "name", "item.parent_id": "parent_id"}),
    "add_sequence_track": ("named_track", "name", None, True, {
        "item.name": "name", "item.type": "track_type", "item.binding_id": "binding_id", "item.parent_id": "parent_id"}),
    "add_sequence_section": ("named_section", "name", "track_id", True, {
        "item.name": "name", "item.start_frame": "start_frame", "item.end_frame": "end_frame",
        "item.row": "row", "item.asset_id": "referenced_asset_id"}),
    "remove_sequence_track": ("track","track_id",None,False,{}),
    "remove_sequence_section": ("section","section_id","track_id",False,{}),
    "add_physics_profile": ("profile", "profile_name", "profile_type", True, {"item.assign_all": "assign_all"}),
    "remove_physics_profile": ("profile","profile_name","profile_type",False,{}),
    "delete_effect_emitter": ("emitter","emitter_id",None,False,{}),
    "delete_animation_transition": ("transition","transition_id","layer_id",False,{}),
    "delete_animation_state": ("state","state_id","layer_id",False,{}),
    "rename_animation_state": ("state","state_id","layer_id",True,{"item.name":"new_name"}),
    "set_animation_state_motion": ("state","state_id","layer_id",True,{"item.motion.asset_id":"motion_asset_id"}),
    "set_animation_transition": ("transition","transition_id","layer_id",True,{}),
    "set_animation_slot": ("slot","slot_name",None,True,{"item.motion.asset_id":"animation_asset_id"}),
    "add_motion_matching_animation": ("clip","animation_asset_id",None,True,{}),
    "remove_motion_matching_animation": ("clip","animation_asset_id",None,False,{}),
}


SAVED_PROPERTY_EDITS = {
    # type, identity, saved properties, optional mapping and its path
    "assign_skin_binding": ("skeletal_mesh", "skeletal_mesh_id", {"skin_binding_id": "skin_binding_id"}, "", ""),
    "assign_geometry_optimization_profile": ("skeletal_mesh", "skeletal_mesh_id",
                                              {"optimization_profile_id": "profile_id"}, "", ""),
    "configure_gameplay_replication": ("gameplay_class", "asset_id", {}, "values_to_set", "properties.replication"),
    "set_combat_gore_mode": ("combat_damage_profile", "profile_asset_id", {"gore_mode": "gore_mode"}, "", ""),
    "set_texture_import_settings": ("texture", "asset_id", {}, "values", "properties"),
    "set_audio_clip_settings": ("audio_clip", "asset_id", {}, "values", "properties"),
}


# owner ID, selector argument, persisted field, required presence, saved keys
ASSIGNMENTS = {
    "assign_inventory_slot": ("inventory_asset_id", "slot_id", "inventory", True, {
        "slot_id": "slot_id", "asset_id": "content_asset_id", "quantity": "quantity"}),
    "clear_inventory_slot": ("inventory_asset_id", "slot_id", "inventory", False, {}),
    "assign_material_texture": ("asset_id", "slot", "texture", True, {
        "asset_id": "texture_asset_id", "channel": "channel", "sampler": "sampler",
        "uv_set": "uv_set", "color_space": "color_space"}),
    "apply_material_preset": ("asset_id", "", "material_preset", True, {"preset": "preset"}),
    "apply_sequence_render_preset": ("asset_id", "", "render_queue", True, {
        "render_queue_preset_asset_id": "preset_asset_id"}),
}


def inspect_assignment(api, asset_id, field, key):
    owner, document = api._authored_payload(asset_id)
    api._check_saved_source(owner)
    if owner.asset_type != document.get("type_id"):
        raise ValueError("Assignment owner does not match asset registration")
    props = document["properties"]
    if field == "inventory" and owner.asset_type == "tc.inventory_definition":
        slots = [slot for group in ("slots", "quick_slots", "ability_slots") for slot in props.get(group, [])]
        if not _lookup(slots, key):
            raise ValueError("Missing inventory slot")
        item = _lookup(props["assignments"], key, "slot_id")
        if item:
            source = api.database.asset(item["asset_id"])
            types = {"tc.item_definition": "item", "tc.gameplay_ability": "ability"}
            if not source or item["kind"] != types.get(source.asset_type) or item["quantity"] <= 0:
                raise ValueError("Invalid saved inventory content")
            api._check_saved_source(source)
    elif field == "texture" and owner.asset_type in {"tc.material", "tc.material_instance"}:
        if not key.strip():
            raise ValueError("Missing texture slot")
        item = (props["overrides"]["texture_bindings." + key] if owner.asset_type == "tc.material_instance"
                else props["texture_bindings"][key])
        api._check_saved_links(asset_id, [(item["asset_id"], "material_resource")])
        if api.materials.resolve(asset_id).properties["texture_bindings"][key] != item:
            raise ValueError("Resolved texture disagrees with the authored binding")
    elif field == "material_preset" and owner.asset_type == "tc.material":
        from .material_asset_service import material_preset
        expected = material_preset(props["preset"])
        preserve = {"preview_mesh", "preview_environment", "preview_exposure"}
        if any(props.get(k) != v for k, v in expected.items() if k not in preserve):
            raise ValueError("Material settings differ from the selected preset")
        item = {"preset": props["preset"]}
    elif field == "render_queue" and owner.asset_type == "tc.level_sequence":
        item = props["render_settings"]
        preset, data = api._authored_payload(item["render_queue_preset_asset_id"])
        api._check_saved_source(preset)
        if (preset.asset_type != "tc.render_queue_preset" or not data["properties"]
                or any(k not in item or item[k] != v for k, v in data["properties"].items())):
            raise ValueError("Sequence settings differ from the render queue preset")
    else:
        raise ValueError("Unsupported assignment owner or field")
    return {"asset_id": owner.asset_id, "present": item is not None, "item": item}


def _lookup(rows, key, field="id", *, folded=False):
    if not isinstance(rows,list) or not isinstance(key,str) or not key.strip():
        raise ValueError("Expected a saved collection and nonempty key")
    found = None
    seen = set()
    for row in rows:
        identity = row[field]
        if not isinstance(identity,str) or not identity.strip():
            raise ValueError("Missing collection identity")
        identity = identity.casefold() if folded else identity
        if identity in seen:
            raise ValueError("Ambiguous collection identity")
        seen.add(identity)
        if identity == (key.casefold() if folded else key):
            found = row
    return found


def _check_machine(machine):
    ids = {row["id"] for row in machine["states"]}
    if (len(ids) != len(machine["states"]) or machine["entry_state"] not in ids or any(
            (edge["from"] not in ids and edge["from"] not in {"any", "*"}) or edge["to"] not in ids
            for edge in machine["transitions"])):
        raise ValueError("Dangling controller transition or entry")


def inspect_entry(api, asset_id, collection, key, parent, secondary=""):
    owner, doc = api._authored_payload(asset_id)
    api._check_saved_source(owner)
    kind = {"controller_layer": "animation_controller", "named_state": "animation_controller",
            "state_edge": "animation_controller", "animation_event": "animation_clip",
            "control_element": "control_rig", "class_component": "gameplay_class",
            "physics_body": "physics_asset", "motion_channel": "motion_matching_schema",
            "ik_chain": "ik_rig", "ik_mapping": "ik_retargeter", "groom_group": "groom",
            "cloth_map": "cloth", "named_emitter": "effect_system", "folder": "level_sequence",
            "named_track": "level_sequence", "named_section": "level_sequence", "track":"level_sequence","section":"level_sequence","profile":"physics_asset",
            "emitter":"effect_system","state":"animation_controller","transition":"animation_controller",
            "slot":"animation_controller","clip":"motion_matching_database"}[collection]
    if owner.status != "ready" or owner.asset_type != "tc."+kind or doc["type_id"] != owner.asset_type:
        raise ValueError("Cannot confirm collection owner")
    if not isinstance(key,str) or not key.strip():
        raise ValueError("Empty target")
    values = doc["properties"]
    if collection == "controller_layer":
        item = _lookup(values["layers"], key, "name")
        if item:
            _check_machine(item["state_machine"])
    elif collection == "animation_event":
        item = _lookup(values["events"], key, "name")
        if item:
            duration = float(values["duration_seconds"])
            if not 0 < duration or not 0 <= item["time"] <= duration:
                raise ValueError("Invalid saved event timing")
            item = {**item, "ratio": item["time"] / duration}
    elif collection == "control_element":
        rows = [*values.get("controls", ()), *values.get("hierarchy", ())]
        item = _lookup(rows, key, "name")
        if item and item.get("parent_id") and not _lookup(rows, item["parent_id"]):
            raise ValueError("Missing rig parent")
        if item and item["type"] == "control":
            node = _lookup(values["graph"]["nodes"], item["id"])
            if not node or node["opcode"] != "control" or node["control_id"] != item["id"]:
                raise ValueError("Missing executable control node")
    elif collection == "class_component":
        item = _lookup(values["components"], key, "name")
        if item:
            resolved = api.gameplay_classes.resolve(asset_id)["components"]
            if not item["enabled"] or (item.get("parent_id") and not _lookup(resolved, item["parent_id"])):
                raise ValueError("Unresolved gameplay component")
    elif collection == "physics_body":
        item = _lookup(values["bodies"], key, "bone")
        if item and item["bone"] not in api._skeleton_joints(values["skeleton_id"]):
            raise ValueError("Unknown physics body bone")
    elif collection == "motion_channel":
        item = _lookup([row for row in values["channels"] if row.get("bone_name", "") == parent], key, "type")
    elif collection == "ik_chain":
        item = _lookup(values["chains"], key, "name")
        if item and (not item.get("goal") or not item.get("pole")):
            raise ValueError("Incomplete chain targets")
    elif collection == "ik_mapping":
        item = _lookup(values["chain_mapping"], key, "source")
        if item:
            for role in ("source", "target"):
                rig_id = values[role + "_ik_rig_id"]
                api._check_saved_links(asset_id, [(rig_id, role + "_ik_rig")])
                rig, payload = api._authored_payload(rig_id)
                api._check_saved_source(rig)
                if rig.asset_type != "tc.ik_rig" or not _lookup(payload["properties"]["chains"], item[role], "name"):
                    raise ValueError("Unavailable IK chain")
    elif collection == "groom_group":
        item = _lookup(values["groups"], key, "name")
    elif collection == "cloth_map":
        weights = values["property_maps"].get(key.strip().casefold())
        if not values.get("preserve_imported_skinning") or not isinstance(weights, list):
            raise ValueError("Missing saved cloth map or lost skinning")
        item = {"weights": weights}
    elif collection == "named_emitter":
        item = _lookup(values["emitters"], key, "name")
        if item and (not item.get("enabled") or not any(m["type"] == "initialize" for m in item["modules"])
                     or not any(r["type"] == "sprite" for r in item["renderers"])):
            raise ValueError("Incomplete saved emitter")
    elif collection in {"folder", "named_track"}:
        item = _lookup(values["folders" if collection == "folder" else "tracks"], key, "name")
        if item and item.get("parent_id") and not _lookup(values["folders"], item["parent_id"]):
            raise ValueError("Missing sequence folder")
        if item and item.get("binding_id") and not _lookup(values["bindings"], item["binding_id"]):
            raise ValueError("Missing track binding")
    elif collection == "profile":
        group = values["profiles"][parent]
        item = group.get(key)
        if key in group and not isinstance(item,dict):
            raise ValueError("Malformed physics profile")
    elif collection == "track":
        item = _lookup(values["tracks"],key)
    elif collection in {"section", "named_section"}:
        track = _lookup(values["tracks"],parent)
        if track is None:
            raise ValueError("Missing parent track")
        item = _lookup(track["sections"], key, "name" if collection == "named_section" else "id")
        if item and item.get("asset_id") and not api.database.asset(item["asset_id"]):
            raise ValueError("Missing section source")
    elif collection == "slot":
        item = _lookup(values["slots"],key,"name")
    elif collection == "emitter":
        item = _lookup(values["emitters"],key)
        if item is None and any(key in (b.get("source_emitter"), b.get("target_emitter"))
                                for b in values["event_bindings"]):
            raise ValueError("Dangling emitter binding")
    elif collection == "clip":
        clips = values["clip_asset_ids"]
        if not isinstance(clips,list) or len(set(clips)) != len(clips):
            raise ValueError("Invalid clip collection")
        item = {"asset_id":key} if key in clips else None
        if item and not api.database.asset(key):
            raise ValueError("Missing motion source")
        if not item and any(key in group for group in values.get("state_tags",{}).values()):
            raise ValueError("Stale state tag")
    else:
        layer = _lookup(values["layers"],parent,folded=True)
        if layer is None:
            raise ValueError("Missing controller layer")
        machine = layer["state_machine"]
        _check_machine(machine)
        if collection == "named_state":
            item = _lookup(machine["states"], key, "name")
        elif collection == "state_edge":
            item = _lookup([row for row in machine["transitions"] if row["to"] == secondary], key, "from")
        else:
            item = _lookup(machine[collection+"s"],key,folded=True)
    if collection in {"slot","state","named_state"} and item and item.get("motion"):
        motion = api.database.asset(item["motion"]["asset_id"])
        if not motion or motion.status != "ready" or not motion.source_path.is_file():
            raise ValueError("Missing motion asset")
    return {"asset_id":owner.asset_id,"present":item is not None,"item":item}

