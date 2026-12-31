"""Independent measurements of persisted Garden levels and reviewed transform deltas."""
from __future__ import annotations

import copy
import hashlib
import json
import math
from typing import Any


# Inspection, target arguments and saved result fields to compare. The
# observation never receives the expected field values from the writer.
LEVEL_EDITS = {
    "set_level_actor_lock": ("editor_locked", {"actor_ids": "actor_ids"}, {"value": "locked"}),
    "set_level_actor_visibility": ("visible", {"actor_ids": "actor_ids"}, {"value": "visible"}),
    "move_level_actors_to_folder": ("editor_folder", {"actor_ids": "actor_ids"}, {"value": "folder"}),
    "parent_level_actors": ("parent_entity_id", {"actor_ids": "actor_ids"}, {"value": "parent_actor_id"}),
    "set_selected_level_actors": ("selection", {}, {"selection": "actor_ids"}),
    "isolate_level_actors": ("isolation", {"actor_ids": "actor_ids"}, {"visible_ids": "actor_ids"}),
    "show_all_level_actors": ("all_visible", {}, {}),
    "set_level_ground_response": ("ground_response", {"actor_ids": "actor_ids"}, {"response": "response"}),
    "set_level_actor_collision_profile": ("collision", {"actor_ids": "actor_ids", "component_name": "component_name"},
                                           {"value": "profile_name"}),
    "set_level_actor_render_mesh": ("mesh", {"actor_name": "actor_name"}, {"mesh_asset_id": "mesh_asset_id"}),
    "reorder_level_actor_component": ("component_index", {"actor_id": "actor_id", "component_id": "component_id"},
                                      {"index": "new_index"}),
    "save_level_camera_bookmark": ("bookmark", {"slot": "slot"}, {"camera": "camera"}),
    "add_level_navigation_bounds": ("navigation", {"actor_name": "name"}, {"location": "location", "extent": "extent"}),
    "add_effect_to_level": ("effect", {"actor_name": "name"}, {"location": "location", "effect_asset_id": "effect_asset_id"}),
    "attach_effect_to_level_actors": ("attached", {"actor_ids": "actor_ids", "component_name": "component_name"},
                                       {"effect_asset_id": "effect_asset_id", "socket_name": "socket_name",
                                        "parameters": "parameters"}),
}


def inspection_contract(name, row):
    key, identity, fields = LEVEL_EDITS[name]
    params = {"level_asset_id": "level_asset_id", **identity}
    if set(row["parameters"]) != set(params.values()) | set(fields.values()) or row["var_keyword"]:
        raise ValueError(f"Review changed level operation inputs for {name}")
    return {"operation": "editor.inspect_level_change", "params": params, "literal_params": {"field": key},
            "checks": {"level_asset_id": "level_asset_id", **fields},
            "assertions": {"all_visible": {"equals": True}} if key == "all_visible" else {}}


def _targets(ids):
    if (not isinstance(ids, (list, tuple)) or not ids or
            any(not isinstance(key, str) or not key.strip() for key in ids) or len(ids) != len(set(ids))):
        raise ValueError("Expected distinct, explicit actor IDs")
    return list(ids)


def _one(rows, label):
    if len(rows) != 1:
        raise ValueError(f"Missing or ambiguous {label}")
    return rows[0]


def _common(values):
    if not values or any(value != values[0] for value in values[1:]):
        raise ValueError("Target actors disagree on the saved value")
    return values[0]


def _vector(values):
    if (not isinstance(values, (list, tuple)) or len(values) != 3
            or any(type(v) not in (float, int) or not math.isfinite(v) for v in values)):
        raise ValueError("Expected three finite numeric coordinates")
    return list(values)


def expected_transform_state(before: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    """Apply the documented editor increments to measurements, without invoking the writer."""
    ids = _targets(params.get("actor_ids"))
    if (set(before) != {"level_asset_id", "actor_ids", "transforms", "protected_hash"}
            or before["level_asset_id"] != params.get("level_asset_id") or before["actor_ids"] != ids
            or set(before["transforms"]) != set(ids) or not before["protected_hash"]):
        raise ValueError("The saved transform baseline does not identify the reviewed actors")
    mode = str(params.get("snap_mode", "increment")).strip().casefold()
    if mode not in {"increment", "grid"}:
        raise ValueError("Unsupported transform snapping mode")
    steps = _vector([params.get(key + "_snap", 0.0) for key in ("translation", "rotation", "scale")])
    move, rotate, resize = steps
    translation = _vector(params.get("translation", (0.0,) * 3))
    rotation = _vector(params.get("rotation", (0.0,) * 3))
    scale = _vector(params.get("scale_multiplier", (1.0,) * 3))

    def snapped(value, step):
        return round(round(value / step) * step, 10) if step > 0 else value

    expected = copy.deepcopy(before)
    for actor in ids:
        transform = before["transforms"][actor]
        position, angles, size = [_vector(transform[key]) for key in ("position", "rotation", "scale")]
        expected["transforms"][actor] = {
            "position": _vector([snapped(p + t, move) if mode == "grid" else p + snapped(t, move)
                                 for p, t in zip(position, translation)]),
            "rotation": _vector([snapped(a + r, rotate) for a, r in zip(angles, rotation)]),
            "scale": _vector([max(0.001, snapped(s * m, resize)) if resize > 0 else s * m
                              for s, m in zip(size, scale)]),
        }
    return expected


def _transforms(world, rows):
    transforms = {}
    # The loader returned a fresh copy of the saved world. Mask exactly the
    # requested fields, retaining unrelated properties on these same actors.
    for row in rows:
        if row.get("editor_locked"):
            raise ValueError("Cannot apply a transform to a locked actor")
        transform = row["transform"]
        transforms[row["entity_id"]] = {name: _vector(transform.pop(name)) for name in ("position", "rotation", "scale")}
    preserved = json.dumps(world, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return {"actor_ids": list(transforms), "transforms": transforms,
            "protected_hash": hashlib.sha256(preserved.encode()).hexdigest()}


def _named_actor(api, level_asset_id, world, actor, field):
    name = actor["name"]
    if field == "mesh":
        mesh = api.database.asset_for_path(actor["render"]["mesh"])
        if mesh is None or mesh.asset_type != "tc.static_mesh":
            raise ValueError("Missing saved mesh reference")
        api._check_saved_source(mesh)
        api._check_saved_links(level_asset_id, [(mesh.asset_id, f"actor_mesh:{name}")])
        return {"mesh_asset_id": mesh.asset_id}
    position = _vector(actor["transform"]["position"])
    component = _one([row for row in actor["components"]
                      if row.get("type") == ("navigation_bounds" if field == "navigation" else "effect")],
                     "component")
    if field == "navigation":
        bound = _one([b for b in world["navigation_bounds"] if b.get("actor_id") == actor["entity_id"]], "bounds")
        if bound["location"] != position or bound["extent"] != component["extent"]:
            raise ValueError("Saved navigation bounds disagree with the scene actor")
        return {"location": position, "extent": _vector(bound["extent"])}
    return {"location": position, "effect_asset_id": _effect_id(api, component)}


def _effect_id(api, component):
    effect = api.database.asset(component["effect_asset_id"])
    if effect is None or effect.asset_type != "tc.effect_system" or component["type"] != "effect":
        raise ValueError("Invalid saved effect")
    api._check_saved_source(effect)
    return effect.asset_id


def _actor_inventory(api, record, scene, blobs, world):
    """Include selection, parents and all unrelated scene data in the comparison."""
    manifest = scene.to_dict()
    manifest["metadata"] = dict(manifest["metadata"])
    manifest["metadata"].pop("runtime_world", None)
    sidecar = record.source_path.with_name(record.source_path.name + ".tcmeta")
    protected = {
        "scene": manifest,
        "blobs": {name: hashlib.sha256(data).hexdigest() for name, data in blobs.items()},
        "dependencies": sorted(api.database.dependency_edges(record.asset_id)),
        "metadata": record.metadata,
        "sidecar": hashlib.sha256(sidecar.read_bytes()).hexdigest() if sidecar.is_file() else None,
    }
    encoded = json.dumps(protected, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return {"world": world, "content_hash": record.content_hash,
            "protected_hash": hashlib.sha256(encoded.encode()).hexdigest()}


def _new_actor(world, params, allocate):
    """Derive the required actor configuration from the requested built-in type."""
    kind = params.get("actor_type", "empty").strip().casefold().replace(" ", "_")
    names = {"camera": "CameraActor", "cube": "Cube", "empty": "EmptyActor", "point_light": "PointLight",
             "directional_light": "DirectionalLight", "player_start": "PlayerStart", "trigger": "TriggerVolume"}
    if kind not in names:
        raise ValueError("Unknown built-in actor type.")
    used = {row["name"] for row in world["entities"]}
    name = params.get("name") or names[kind]
    if params.get("name") and name in used:
        raise ValueError("The requested actor name already exists. Inspect it before creating another.")
    suffix = 2
    while name in used:
        name = f"{names[kind]}_{suffix}"
        suffix += 1
    step = float(params.get("placement_snap", 0.0))
    position = list(map(float, _vector(params.get("location", [0, 0, 0]))))
    if step > 0:
        position = [round(step * round(value / step), 10) for value in position]
    actor = {
        "entity_id": allocate("actor"), "name": name,
        "transform": {"position": position, "rotation": list(map(float, _vector(params.get("rotation", [0, 0, 0])))),
                      "scale": [max(0.001, float(v)) for v in _vector(params.get("scale", [1, 1, 1]))]},
        "participation": {"editor": True, "play": True, "build": True, "reason": "engine_actor"},
        "asset_instance": {"asset_id": "", "type_id": "tc." + kind, "source": "builtin:" + kind},
    }
    components = ["transform"]
    if kind == "cube":
        components.extend(["mesh_renderer", "collider"])
        actor["render"] = {"mesh": "builtin:cube", "base_color": [0.5] * 3, "roughness": 0.65}
        actor["collider"] = {"shape": "box", "half_extents": [0.5] * 3, "layer": 2}
    elif kind.endswith("_light"):
        components.append("light")
        actor["light"] = {"type": kind.removesuffix("_light"), "color": [1.0] * 3, "cast_shadows": True,
                          "intensity": 1000.0 if kind == "point_light" else 10.0}
    elif kind == "camera":
        components.append(kind)
        actor["camera"] = {"fov_degrees": 60.0, "near_clip": 10.0, "far_clip": 100000.0}
    elif kind == "player_start":
        components.append(kind)
        actor["spawn_point"] = {"player_index": 0, "enabled": True}
    elif kind == "trigger":
        components.append(kind)
        actor["collision"] = {"shape": "box", "is_trigger": True, "size": [100.0] * 3}
    actor["components"] = [{"component_id": allocate("component"), "type": key, "enabled": True}
                           for key in components]
    if params.get("select_created", True):
        world["editor_selected_actor_ids"] = [actor["entity_id"]]
    world["entities"].append(actor)


def _expected_world_edit(world, patch, allocate):
    """Project only requested changes over the saved world, independently of the writer."""
    from tech_connector.game_engine.authoring.playable_level_service import validate_playable_patch

    validate_playable_patch(patch)
    actors = world["entities"]
    for change in patch.get("transforms", ()):
        target = _one([actor for actor in actors if actor.get("name") == change["name"]], "actor name")
        if target.get("editor_locked"):
            raise ValueError("Resolve locked actors before a transform.")
        for field in ("position", "rotation", "scale"):
            if field in change:
                target.setdefault("transform", {})[field] = list(change[field])
    existing = {actor["name"].casefold() for actor in actors if actor.get("name")}
    for actor in patch.get("entities", ()):
        if actor["name"].casefold() in existing:
            raise ValueError("The requested actor already exists. Update it instead of adding another.")
        actors.append(dict(copy.deepcopy(actor), entity_id=allocate("actor")))
    for phase in ("begin_play", "tick"):
        if phase in patch:
            world.setdefault(phase, []).extend(copy.deepcopy(patch[phase]))
    for field in ("hud_text", "simulation", "input_bindings"):
        if field in patch:
            world[field] = copy.deepcopy(patch[field])


def expected_actor_inventory(before, operation, params):
    """Reserve creation identities before dispatch so a matching third-party actor is never proof."""
    import uuid

    if (set(before) != {"world", "level_asset_id", "protected_hash", "content_hash"}
            or before["level_asset_id"] != params["level_asset_id"]
            or not before["protected_hash"] or not before["content_hash"]):
        raise ValueError("Missing level archive identity.")
    expected = copy.deepcopy(before)
    expected.pop("content_hash")
    world = expected["world"]
    rows = world["entities"]
    reserved = []

    def allocate(kind):
        key = f"{kind}-{uuid.uuid4().hex}"
        reserved.append(key)
        return key

    if operation == "editor.apply_playable_world_part":
        _expected_world_edit(world, params["patch"], allocate)
    elif operation == "editor.create_level_actor":
        _new_actor(world, params, allocate)
    else:
        wanted = set(_targets(params["actor_ids"]))
        sources = [row for row in rows if row.get("entity_id") in wanted]
        if len(sources) != len(wanted) or any(row.get("editor_locked") for row in sources):
            raise ValueError("Resolve missing or locked actors before a batch change.")
        if operation == "editor.delete_level_actors":
            world["entities"] = [row for row in rows if row.get("entity_id") not in wanted]
            for row in world["entities"]:
                if row.get("parent_entity_id") in wanted:
                    row["parent_entity_id"] = ""
            if "editor_selected_actor_ids" in world:
                world["editor_selected_actor_ids"] = [
                    key for key in world["editor_selected_actor_ids"] if key not in wanted]
            if "editor_isolation_visibility" in world:
                world["editor_isolation_visibility"] = {
                    k:v for k,v in world["editor_isolation_visibility"].items() if k not in wanted}
        elif operation == "editor.duplicate_level_actors":
            for row in copy.deepcopy(sources):
                row.update(entity_id=allocate("actor"), name=(row.get("name") or "Actor") + " Copy",
                           editor_locked=False)
                for component in row.get("components", []):
                    component["component_id"] = allocate("component")
                x, y, z = _vector(row["transform"]["position"])
                row["transform"]["position"] = [x + 0.5, float(y), z + 0.5]
                rows.append(row)
        else:
            raise ValueError("Unsupported actor change")
    return expected, reserved


def _measure(api, level_asset_id, field, actor_ids, actor_name, actor_id, component_name, component_id, slot):
    record, scene, blobs, world = api.level_authoring._load(level_asset_id)
    api._check_saved_source(record)
    entities = world["entities"]
    by_id = {row["entity_id"]: row for row in entities if "entity_id" in row}
    names_without_ids = [row.get("name") for row in entities if "entity_id" not in row]
    if len(by_id) + len(names_without_ids) != len(entities) or not all(isinstance(k, str) and k for k in by_id):
        raise ValueError("Invalid level actor identities")
    if field == "ground_response":
        from ..runtime.ground_response import ground_actors, normalize_ground_response, require_ground_collider
        surfaces = []
        for row in ground_actors(entities, actor_ids):
            raw = require_ground_collider(row).get("ground_response", {"kind": "dry"})
            normalize_ground_response(raw)
            surfaces.append(raw)
        return {"response": _common(surfaces)}
    if field == "actor_inventory":
        # Older template worlds identify gameplay actors by name. Preserve their
        # complete records during comparison without manufacturing IDs on read.
        if names_without_ids:
            names = [row["name"].casefold() for row in entities if isinstance(row.get("name"), str)]
            if (not all(isinstance(name, str) and name.strip() for name in names_without_ids)
                    or len(set(names)) != len(names)):
                raise ValueError("Missing or ambiguous saved actor names")
        return _actor_inventory(api, record, scene, blobs, world)
    if names_without_ids:
        raise ValueError("Actor ID inspection requires persistent level actor identities.")
    if field == "bookmark":
        return {"camera": world["editor_camera_bookmarks"][str(slot)]}
    if field == "selection":
        selected = world["editor_selected_actor_ids"]
        if len(set(selected)) != len(selected) or not set(selected).issubset(by_id):
            raise ValueError("Inconsistent saved selection")
        return {"selection": selected}
    if field == "all_visible":
        return {"all_visible": "editor_isolation_visibility" not in world
                               and all(row.get("visible") is True for row in entities)}
    if field in {"mesh", "navigation", "effect"}:
        actor = _one([row for row in entities if actor_name and row.get("name") == actor_name], "actor name")
        return _named_actor(api, level_asset_id, world, actor, field)
    if field == "component_index":
        components = by_id[actor_id]["components"]
        if components[0]["type"] != "transform":
            raise ValueError("The transform must stay first")
        return {"index": _one([i for i, item in enumerate(components) if item["component_id"] == component_id],
                              "component ID")}
    ids = _targets(actor_ids)
    rows = [by_id[key] for key in ids]
    if field == "transforms":
        return _transforms(world, rows)
    if field == "isolation":
        if (set(world["editor_isolation_visibility"]) != set(by_id)
                or {key for key, row in by_id.items() if row["visible"]} != set(ids)):
            raise ValueError("Level isolation does not match the exact actor set")
        return {"visible_ids": [row["entity_id"] for row in rows]}
    if field in {"editor_locked", "visible", "editor_folder", "parent_entity_id"}:
        value = _common([row[field] for row in rows])
        if field == "editor_folder" and value and value not in world["editor_folders"]:
            raise ValueError("Missing editor folder")
        if field == "parent_entity_id" and value and (value not in by_id or value in ids):
            raise ValueError("Invalid parent actor")
        return {"value": value}
    if field == "attached":
        effects = [_one([c for c in row["components"] if c.get("name") == component_name], "effect") for row in rows]
        return {"effect_asset_id": _common([_effect_id(api, item) for item in effects]),
                "socket_name": _common([item["socket_name"] for item in effects]),
                "parameters": _common([item["parameters"] for item in effects])}
    if field == "collision":
        profiles = []
        for row in rows:
            components = row["components"]
            if component_name:
                selected = [c for c in components if (c.get("name") or c.get("component_id")) == component_name]
            else:
                selected = [c for c in components if c["type"] != "transform"] or components
            if not selected:
                raise ValueError("Missing collision component")
            profiles.extend(item["collision_profile"] for item in selected)
        return {"value": _common(profiles)}
    raise ValueError("Unknown level observation")


def inspect_level_change(api, *, level_asset_id, **options):
    return {"level_asset_id": level_asset_id, **_measure(api, level_asset_id, **options)}
