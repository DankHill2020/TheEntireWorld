"""Deterministic runtime for first-class gameplay and AI system assets."""

from __future__ import annotations

from copy import deepcopy
import json
import math
import random
from typing import Any, Callable, Mapping, Optional, Tuple


AssetResolver = Callable[[str], Optional[Tuple[str, Mapping[str, Any]]]]
_SUCCESS = "succeeded"
_FAILURE = "failed"
_RUNNING = "running"

# Shared by authoring validation and the planner's argument descriptions.
INVENTORY_SLOT_DEFINITION_SCHEMA = {
    "type":"object", "required":["id"], "properties":{
        "id":{"type":"string","minLength":1}, "label":{"type":"string"},
        "accepts":{"type":"array","items":{"type":"string"}}}, "additionalProperties":True}


STORAGE_CELL_SCHEMA = {
    "type": ["object", "null"], "additionalProperties": False,
    "required": ["item_asset_id", "quantity"],
    "properties": {
        "item_asset_id": {"type": "string", "minLength": 1},
        "quantity": {"type": "integer", "minimum": 1, "maximum": 2**31 - 1},
        "instance_state": {"type": "object"},
    },
}


def validate_gameplay_system_document(type_id: str, properties: Mapping[str, Any]) -> list[dict[str, str]]:
    """Validate executable structure before cook or runtime dispatch."""

    kind = str(type_id or "").casefold(); values = dict(properties or {}); issues: list[dict[str, str]] = []

    def error(code: str, message: str, subject: str = "") -> None:
        issues.append({"severity": "error", "code": code, "message": message, "subject": subject})

    if kind == "tc.inventory_definition":
        capacity = values.get('capacity')
        if type(capacity) is not int or not 1 <= capacity <= 4096:
            error('invalid_inventory_capacity', 'Inventory capacity must be an integer from 1 to 4096.', 'capacity')
        from jsonschema import Draft202012Validator
        if "initial_storage" in values:
            cells = values["initial_storage"]
            schema = {"type": "array", "maxItems": 4096, "items": STORAGE_CELL_SCHEMA}
            problem = next(Draft202012Validator(schema).iter_errors(cells), None)
            if problem or len(cells) != capacity:
                error("invalid_initial_storage", problem.message if problem else
                      "Initial storage must have exactly capacity entries, including null empty cells.",
                      "initial_storage")
        validator = Draft202012Validator({'type':'array','maxItems':4096,'items':INVENTORY_SLOT_DEFINITION_SCHEMA})
        identifiers = []
        for key in ('slots','quick_slots','ability_slots'):
            rows = values.get(key, [])
            failures = list(validator.iter_errors(rows))
            if failures:
                error('invalid_inventory_slots', failures[0].message, key)
            else:
                identifiers.extend(row['id'] for row in rows)
        if len(identifiers) != len(set(identifiers)):
            error('duplicate_inventory_slots', 'Equipment, quick and ability slot IDs must be unique.', 'slots')
    elif kind == "tc.item_definition":
        if not isinstance(values.get('item_id'),str) or not values['item_id'].strip():
            error('invalid_item_id', 'Item ID must be a nonempty string.', 'item_id')
        if type(values.get('max_stack')) is not int or not 1 <= values['max_stack'] <= 2**31-1:
            error('invalid_item_stack_limit', 'Item max_stack must be a positive integer.', 'max_stack')
    elif kind == "tc.behavior_tree":
        rows = [dict(row) for row in values.get("nodes") or () if isinstance(row, Mapping)]
        nodes = {str(row.get("id") or ""): row for row in rows}; supported = {
            "selector", "priority", "sequence", "parallel", "parallel_all", "parallel_any", "inverter",
            "condition", "decorator", "succeed", "success", "fail", "failure", "wait",
            "set_blackboard", "clear_blackboard", "emit_event", "move_to", "play_animation",
            "activate_ability", "task", "action", "utility_selector",
        }
        for node_id, row in nodes.items():
            node_kind = str(row.get("kind") or "task").casefold()
            if node_kind not in supported: error("unsupported_behavior_node", f"Unsupported Behavior Tree node kind: {node_kind}", node_id)
            for child in row.get("children") or ():
                if str(child) not in nodes: error("missing_behavior_child", f"Behavior Tree child is missing: {child}", node_id)
        visiting: set[str] = set(); visited: set[str] = set()
        def walk(node_id: str) -> None:
            if node_id in visiting: error("behavior_cycle", f"Behavior Tree contains a cycle at {node_id}.", node_id); return
            if node_id in visited or node_id not in nodes: return
            visiting.add(node_id)
            for child in nodes[node_id].get("children") or (): walk(str(child))
            visiting.remove(node_id); visited.add(node_id)
        walk(str(values.get("root_node_id") or ""))
    elif kind == "tc.state_tree":
        rows = [dict(row) for row in values.get("states") or () if isinstance(row, Mapping)]
        state_ids = {str(row.get("id") or "") for row in rows}
        for row in rows:
            for transition in row.get("transitions") or ():
                if not isinstance(transition, Mapping): continue
                target = str(transition.get("target_state_id") or transition.get("target") or "")
                if target not in state_ids: error("missing_state_target", f"State Tree transition target is missing: {target}", str(row.get("id") or ""))
    elif kind == "tc.environment_query":
        if str(values.get("result_mode") or "best").casefold() not in {"best", "all", "random_best", "random-best"}:
            error("invalid_eqs_result_mode", "Environment Query result mode must be best, random_best, or all.", "result_mode")
    elif kind == "tc.ai_perception_profile":
        senses = [str(row.get("type") or row.get("sense") or "").casefold() for row in values.get("senses") or () if isinstance(row, Mapping)]
        if any(not sense for sense in senses) or len(senses) != len(set(senses)):
            error("invalid_perception_senses", "Perception senses must have unique non-empty types.", "senses")
    elif kind == "tc.gameplay_effect":
        for index, row in enumerate(values.get("modifiers") or ()):
            if isinstance(row, Mapping) and str(row.get("operation") or row.get("op") or "add").casefold() not in {"add", "additive", "multiply", "multiplicative", "override", "set"}:
                error("unsupported_modifier_operation", "Gameplay Effect modifier operation is unsupported.", f"modifiers[{index}]")
        if str(values.get("duration_policy") or "instant") == "duration" and float(values.get("duration", 0.0)) <= 0.0:
            error("invalid_effect_duration", "Duration Gameplay Effects require a positive duration.", "duration")
    return issues


def execute_gameplay_system(
    type_id: str,
    properties: Mapping[str, Any],
    context: Mapping[str, Any] | None = None,
    *,
    resolve_asset: AssetResolver | None = None,
    max_steps: int = 512,
) -> dict[str, Any]:
    """Execute one authored asset without hiding unsupported or incomplete behavior."""

    values = deepcopy(dict(properties or {}))
    runtime = deepcopy(dict(context or {}))
    runtime.setdefault("blackboard", {})
    runtime.setdefault("attributes", {})
    runtime.setdefault("tags", [])
    runtime.setdefault("events", [])
    runtime.setdefault("active_effects", [])
    runtime.setdefault("cooldowns", {})
    kind = str(type_id or "").casefold()
    if not bool(values.get("enabled", True)):
        return _receipt(kind, "disabled", runtime, [], 0)
    if kind == "tc.behavior_tree":
        return _execute_behavior_tree(values, runtime, max_steps=max_steps)
    if kind == "tc.state_tree":
        return _execute_state_tree(values, runtime, max_steps=max_steps)
    if kind == "tc.environment_query":
        return _execute_environment_query(values, runtime)
    if kind == "tc.ai_perception_profile":
        return _execute_perception(values, runtime)
    if kind == "tc.gameplay_ability":
        return _execute_ability(values, runtime, resolve_asset=resolve_asset)
    if kind == "tc.inventory_definition":
        return _execute_inventory(values, runtime, resolve_asset=resolve_asset)
    if kind == "tc.item_definition":
        return _execute_item(values, runtime)
    if kind == "tc.gameplay_effect":
        return _execute_effect(values, runtime, source_asset_id=str(runtime.get("source_asset_id") or ""))
    if kind == "tc.attribute_set":
        return _initialize_attributes(values, runtime)
    if kind == "tc.blackboard":
        return _initialize_blackboard(values, runtime)
    if kind == "tc.gameplay_tag_dictionary":
        return _initialize_tag_dictionary(values, runtime)
    if kind == "tc.dialogue":
        return _execute_dialogue(values, runtime)
    if kind == "tc.quest":
        return _execute_quest(values, runtime)
    if kind == "tc.loot_table":
        return _execute_loot_table(values, runtime)
    if kind == "tc.save_game_schema":
        return _execute_save_schema(values, runtime)
    if kind == "tc.difficulty_profile":
        return _execute_difficulty(values, runtime)
    if kind == "tc.camera_mode":
        return _execute_camera_mode(values, runtime)
    if kind == "tc.interaction_definition":
        return _execute_interaction(values, runtime)
    if kind == "tc.damage_type":
        return _execute_damage_type(values, runtime)
    if kind == "tc.localization_data_table":
        return _execute_localization(values, runtime)
    raise ValueError(f"No gameplay runtime is registered for {type_id}.")


def _execute_item(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    """Use one item definition without coupling inventory state to presentation."""

    item_id = str(values.get("item_id") or "item")
    action = str(runtime.get("use_action") or values.get("use_action") or "use")
    for modifier in values.get("consumable_effects") or ():
        if not isinstance(modifier, Mapping):
            continue
        name = str(modifier.get("attribute") or modifier.get("name") or "")
        if not name:
            continue
        current = float(runtime["attributes"].get(name, 0.0))
        value = current + float(modifier.get("magnitude", modifier.get("value", 0.0)))
        if modifier.get("min") is not None:
            value = max(float(modifier["min"]), value)
        if modifier.get("max") is not None:
            value = min(float(modifier["max"]), value)
        runtime["attributes"][name] = value
    event = {"name": "Inventory.ItemUsed", "payload": {"item_id": item_id, "action": action}}
    runtime["events"].append(event)
    return _receipt("tc.item_definition", _SUCCESS, runtime, [], 1, item_id=item_id, action=action)


def _initialize_blackboard(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    for row in values.get("keys") or ():
        if isinstance(row, Mapping) and row.get("name"):
            runtime["blackboard"].setdefault(str(row["name"]), deepcopy(row.get("default")))
    return _receipt("tc.blackboard", _SUCCESS, runtime, [], len(runtime["blackboard"]))


def _initialize_tag_dictionary(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    catalog = []
    for row in values.get("tags") or ():
        tag = str(row.get("tag") or row.get("name") or "") if isinstance(row, Mapping) else str(row)
        if tag:
            catalog.append(tag)
    runtime["tag_catalog"] = sorted(set(catalog))
    return _receipt("tc.gameplay_tag_dictionary", _SUCCESS, runtime, [], len(runtime["tag_catalog"]))


def _execute_dialogue(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    nodes = {str(row.get("id") or ""): dict(row) for row in values.get("nodes") or () if isinstance(row, Mapping)}
    current = str(runtime.get("current_node_id") or values.get("entry_node_id") or "")
    node = nodes.get(current)
    if node is None:
        raise ValueError(f"Dialogue node is missing: {current}")
    choices = [dict(row) for row in node.get("choices") or () if isinstance(row, Mapping)]
    requested = str(runtime.get("choice_id") or "")
    selected = next((row for row in choices if str(row.get("id") or "") == requested), None)
    if selected is None and choices:
        selected = choices[min(max(0, int(runtime.get("choice_index", 0))), len(choices) - 1)]
    next_ids = list(node.get("next") or ())
    next_id = str((selected or {}).get("next_node_id") or (selected or {}).get("next") or (next_ids[0] if next_ids else ""))
    event = {"name": "Dialogue.Line", "payload": {"node_id": current, "text_key": str(node.get("text_key") or ""),
                                                       "choice_id": str((selected or {}).get("id") or "")}}
    runtime["events"].append(event); runtime["current_node_id"] = next_id
    return _receipt("tc.dialogue", _SUCCESS, runtime, [{"node_id": current, "next_node_id": next_id}], 1,
                    active_node_id=next_id, completed=not bool(next_id))


def _execute_quest(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    stages = {str(row.get("id") or ""): dict(row) for row in values.get("stages") or () if isinstance(row, Mapping)}
    current = str(runtime.get("current_stage_id") or values.get("initial_stage_id") or "")
    stage = stages.get(current)
    if stage is None:
        raise ValueError(f"Quest stage is missing: {current}")
    progress = dict(runtime.get("objective_progress") or {})
    objectives = [dict(row) for row in stage.get("objectives") or () if isinstance(row, Mapping)]
    complete = all(float(progress.get(str(row.get("id") or ""), 0.0)) >= float(row.get("target", 1.0)) for row in objectives)
    transition = next((dict(row) for row in stage.get("transitions") or () if isinstance(row, Mapping)
                       and (not row.get("conditions") or all(_condition(condition, runtime)
                           for condition in row.get("conditions") or () if isinstance(condition, Mapping)))), None) if complete else None
    next_id = str((transition or {}).get("target_stage_id") or (transition or {}).get("target") or "")
    runtime["current_stage_id"] = next_id or current
    if complete:
        runtime["events"].append({"name": "Quest.StageCompleted", "payload": {"stage_id": current, "next_stage_id": next_id}})
    return _receipt("tc.quest", _SUCCESS, runtime, [], 1, active_stage_id=runtime["current_stage_id"],
                    stage_completed=complete, quest_completed=complete and not bool(next_id))


def _execute_loot_table(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    entries = [dict(row) for row in values.get("entries") or () if isinstance(row, Mapping) and float(row.get("weight", 0.0)) > 0.0]
    rng = random.Random(int(runtime.get("seed", 0))); rolls = max(1, int(values.get("rolls", 1)))
    drops = rng.choices(entries, weights=[float(row["weight"]) for row in entries], k=rolls) if entries else []
    runtime["loot_drops"] = deepcopy(drops)
    return _receipt("tc.loot_table", _SUCCESS if drops else _FAILURE, runtime, [], rolls, drops=drops)


def _execute_save_schema(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    payload = deepcopy(dict(runtime.get("save_data") or {}))
    for row in values.get("fields") or ():
        if isinstance(row, Mapping) and row.get("name"):
            payload.setdefault(str(row["name"]), deepcopy(row.get("default")))
    payload["_schema_version"] = int(values.get("version", 1))
    runtime["save_data"] = payload
    return _receipt("tc.save_game_schema", _SUCCESS, runtime, [], len(payload), save_data=deepcopy(payload))


def _execute_difficulty(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    scalar = float(values.get("scalar", 1.0)); overrides = dict(values.get("overrides") or {})
    base = dict(runtime.get("base_values") or {}); scaled = {}
    for key, value in base.items():
        scaled[str(key)] = float(value) * float(overrides.get(key, scalar)) if isinstance(value, (int, float)) else deepcopy(value)
    runtime["difficulty_values"] = scaled
    return _receipt("tc.difficulty_profile", _SUCCESS, runtime, [], len(scaled), scalar=scalar, values=scaled)


def _execute_camera_mode(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    camera = {key: deepcopy(values.get(key)) for key in ("projection", "field_of_view", "offset", "blend_time")}
    runtime["camera_mode"] = camera
    return _receipt("tc.camera_mode", _SUCCESS, runtime, [], 1, camera=camera)


def _execute_interaction(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    tags = set(map(str, runtime.get("tags") or ())); missing = []
    for requirement in values.get("requirements") or ():
        row = dict(requirement) if isinstance(requirement, Mapping) else {"tag": str(requirement)}
        tag = str(row.get("tag") or row.get("name") or "")
        if tag and tag not in tags:
            missing.append(tag)
    if missing:
        return _receipt("tc.interaction_definition", _FAILURE, runtime, [], 0, missing_tags=missing)
    actions = [deepcopy(dict(row)) if isinstance(row, Mapping) else {"action": str(row)} for row in values.get("actions") or ()]
    runtime["events"].extend({"name": "Interaction.Action", "payload": row} for row in actions)
    return _receipt("tc.interaction_definition", _SUCCESS, runtime, [], len(actions), actions=actions)


def _execute_damage_type(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    base = float(runtime.get("base_damage", 0.0)); resistance = float(runtime.get("resistance", 1.0))
    damage = base * float(values.get("multiplier", 1.0)) * resistance
    runtime["resolved_damage"] = damage
    return _receipt("tc.damage_type", _SUCCESS, runtime, [], 1, damage=damage)


def _execute_localization(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    locale = str(runtime.get("locale") or values.get("source_locale") or "en"); key = str(runtime.get("key") or "")
    row = dict((values.get("entries") or {}).get(key) or {}); source = str(values.get("source_locale") or "en")
    text = str(row.get(locale, row.get(source, key)))
    runtime["localized_text"] = text
    return _receipt("tc.localization_data_table", _SUCCESS if key else _FAILURE, runtime, [], 1,
                    locale=locale, key=key, text=text)


def _execute_inventory(
    values: Mapping[str, Any], runtime: dict[str, Any], *, resolve_asset: AssetResolver | None,
) -> dict[str, Any]:
    """Collect storage pickups, then resolve equipment/ability selection."""

    # An existing save, including an explicitly emptied bag, always wins.
    if "inventory_slots" not in runtime and "initial_storage" in values:
        runtime["inventory_slots"] = [
            None if cell is None else {
                "asset_id": cell["item_asset_id"], "quantity": cell["quantity"],
                **({"instance_state": deepcopy(cell["instance_state"])} if "instance_state" in cell else {}),
            } for cell in values["initial_storage"]
        ]
    if "inventory_slots" in runtime or "pickup_requests" in runtime:
        _collect_inventory_pickups(values, runtime, resolve_asset=resolve_asset)

    assignments = {
        str(row.get("slot_id") or ""): deepcopy(dict(row))
        for row in values.get("assignments") or ()
        if isinstance(row, Mapping) and str(row.get("slot_id") or "")
    }
    quick_slots = [
        str(row.get("id") or "") for row in values.get("quick_slots") or ()
        if isinstance(row, Mapping) and str(row.get("id") or "")
    ]
    active = str(runtime.get("select_slot") or runtime.get("active_quick_slot") or values.get("active_quick_slot") or "")
    populated = [slot_id for slot_id in quick_slots if slot_id in assignments]
    if populated:
        if active not in populated:
            active = populated[0]
        direction = int(runtime.get("switch_direction", 0) or 0)
        if direction:
            active_index = populated.index(active)
            active = populated[(active_index + (1 if direction > 0 else -1)) % len(populated)]
    runtime["active_quick_slot"] = active
    runtime["loadout"] = deepcopy(assignments)
    selected = deepcopy(assignments.get(active) or {})
    runtime["active_loadout_entry"] = selected
    steps = 1
    if bool(runtime.get("activate")) and selected:
        asset_id = str(selected.get("asset_id") or "")
        resolved = resolve_asset(asset_id) if resolve_asset is not None and asset_id else None
        if str(selected.get("kind") or "") == "ability" and resolved is not None and resolved[0] == "tc.gameplay_ability":
            ability_runtime = deepcopy(runtime)
            ability_runtime["source_asset_id"] = asset_id
            receipt = _execute_ability(resolved[1], ability_runtime, resolve_asset=resolve_asset)
            receipt.update({"type_id": "tc.inventory_definition", "active_quick_slot": active,
                            "active_loadout_entry": selected, "activated_asset_id": asset_id})
            return receipt
        runtime["events"].append({"name": "Inventory.ItemActivated", "payload": {"asset_id": asset_id, "slot_id": active}})
        steps += 1
    return _receipt(
        "tc.inventory_definition", _SUCCESS, runtime, [], steps,
        active_quick_slot=active, active_loadout_entry=selected,
    )


def _collect_inventory_pickups(values, runtime, *, resolve_asset):
    """Bounded existing-stack-first storage, without consuming world entities.

    Callers apply accepted quantities to their authoritative world state. A
    full inventory reports remainders rather than silently losing pickups.
    Equipment/quick slots are a separate part of the same inventory document.
    """
    capacity = values.get("capacity", 20)
    if type(capacity) is not int or not 1 <= capacity <= 4096:
        raise ValueError("Inventory storage capacity must be an integer from 1 to 4096")
    slots = runtime.get("inventory_slots", [])
    pickups = runtime.get("pickup_requests", [])
    if (not isinstance(slots, list) or len(slots) > capacity
            or not isinstance(pickups, list) or len(pickups) > 4096):
        raise ValueError("Storage slots or pickup requests exceed the inventory budget")
    limits, state_bytes = {}, 0

    def item(row):
        nonlocal state_bytes
        if (not isinstance(row, Mapping) or set(row) - {"asset_id", "quantity", "instance_state", "pickup_id"}
                or not isinstance(row.get("asset_id"), str) or not row["asset_id"]
                or type(row.get("quantity")) is not int or not 1 <= row["quantity"] <= 2**31 - 1):
            raise ValueError("Each storage entry needs a registered item asset and positive integer quantity")
        asset_id = row["asset_id"]
        if "pickup_id" in row and (not isinstance(row["pickup_id"], str) or not 1 <= len(row["pickup_id"]) <= 256):
            raise ValueError("pickup_id must be a nonempty identifier of at most 256 characters")
        if asset_id not in limits:
            resolved = resolve_asset(asset_id) if resolve_asset else None
            if not resolved or resolved[0] != "tc.item_definition":
                raise ValueError("Storage requires a registered Item Definition: " + asset_id)
            limit = resolved[1].get("max_stack", 1)
            if type(limit) is not int or not 1 <= limit <= 2**31 - 1:
                raise ValueError("Item max_stack must be a positive integer")
            limits[asset_id] = limit
        state = row.get("instance_state", {})
        if not isinstance(state, Mapping):
            raise ValueError("Item instance_state must be an object")
        # Per-instance durability/quality is part of stack identity. Never
        # merge states merely because they share an item definition.
        encoded = json.dumps(dict(state), sort_keys=True, separators=(",", ":"), allow_nan=False)
        state_bytes += len(encoded.encode("utf-8"))
        if state_bytes > 128 * 1024:
            raise ValueError("Inventory instance-state data exceeds its 128 KiB budget")
        return (asset_id, encoded), limits[asset_id]

    working = deepcopy(slots) + [None] * (capacity - len(slots))
    partial, free = {}, []
    for index, row in enumerate(working):
        if row is None:
            free.append(index)
            continue
        key, limit = item(row)
        if "pickup_id" in row or row["quantity"] > limit:
            raise ValueError("Stored quantities must fit their stack and cannot retain pickup IDs")
        if row["quantity"] < limit:
            partial.setdefault(key, []).append(index)
    # Validate the entire batch before changing any working stack.
    requests = [(deepcopy(dict(row)), *item(row)) for row in pickups]
    heads, free_head, results = {}, 0, []
    for request, key, limit in requests:
        remaining = request["quantity"]
        positions = partial.setdefault(key, [])
        head = heads.get(key, 0)
        while remaining and head < len(positions):
            row = working[positions[head]]
            added = min(remaining, limit - row["quantity"])
            row["quantity"] += added
            remaining -= added
            if row["quantity"] == limit:
                head += 1
        while remaining and free_head < len(free):
            index = free[free_head]
            free_head += 1
            added = min(remaining, limit)
            working[index] = {"asset_id": request["asset_id"], "quantity": added}
            if "instance_state" in request:
                working[index]["instance_state"] = deepcopy(request["instance_state"])
            remaining -= added
            if added < limit:
                positions.append(index)
        heads[key] = head
        results.append({"asset_id": request["asset_id"], "requested": request["quantity"],
                        "accepted": request["quantity"] - remaining, "remaining": remaining,
                        **({"pickup_id": request["pickup_id"]} if "pickup_id" in request else {})})
    runtime["inventory_slots"] = working
    runtime["pickup_results"] = results
    runtime["pickup_requests"] = []  # Pending input is consumed once in the returned state.


def _receipt(type_id: str, status: str, runtime: Mapping[str, Any], trace: list[dict[str, Any]], steps: int,
             **extra: Any) -> dict[str, Any]:
    return {
        "schema": "tech_connector.gameplay_system_execution.v1",
        "type_id": type_id,
        "status": status,
        "steps": int(steps),
        "trace": trace,
        "runtime_state": deepcopy(dict(runtime)),
        **extra,
    }


def _condition(row: Mapping[str, Any], runtime: Mapping[str, Any]) -> bool:
    key = str(row.get("key") or row.get("blackboard_key") or row.get("name") or "")
    source = str(row.get("source") or "blackboard")
    container = runtime.get(source) if isinstance(runtime.get(source), Mapping) else runtime.get("blackboard", {})
    actual = container.get(key) if isinstance(container, Mapping) else None
    expected = row.get("value", row.get("expected"))
    operator = str(row.get("operator") or row.get("op") or "equals").casefold()
    if operator in {"equals", "eq", "=="}: return actual == expected
    if operator in {"not_equals", "ne", "!="}: return actual != expected
    if operator in {"less", "lt", "<"}: return actual is not None and actual < expected
    if operator in {"less_equal", "lte", "<="}: return actual is not None and actual <= expected
    if operator in {"greater", "gt", ">"}: return actual is not None and actual > expected
    if operator in {"greater_equal", "gte", ">="}: return actual is not None and actual >= expected
    if operator == "contains": return expected in (actual or ())
    if operator == "not_contains": return expected not in (actual or ())
    if operator == "is_set": return actual is not None
    if operator in {"truthy", "true"}: return bool(actual)
    if operator in {"falsy", "false"}: return not bool(actual)
    raise ValueError(f"Unsupported gameplay condition operator: {operator}")


def _execute_behavior_tree(values: Mapping[str, Any], runtime: dict[str, Any], *, max_steps: int) -> dict[str, Any]:
    nodes = {str(row.get("id") or ""): dict(row) for row in values.get("nodes") or () if isinstance(row, Mapping)}
    root = str(values.get("root_node_id") or "")
    trace: list[dict[str, Any]] = []
    active: set[str] = set()
    steps = 0

    def visit(node_id: str) -> str:
        nonlocal steps
        if steps >= max(1, int(max_steps)): return _RUNNING
        if node_id in active: raise ValueError(f"Behavior Tree cycle reached at {node_id}.")
        node = nodes.get(node_id)
        if node is None: raise ValueError(f"Behavior Tree node is missing: {node_id}")
        steps += 1; active.add(node_id)
        kind = str(node.get("kind") or "task").casefold()
        decorators = [row for row in node.get("decorators") or () if isinstance(row, Mapping)]
        if decorators and not all(_condition(row, runtime) for row in decorators):
            status = _FAILURE
        elif kind in {"selector", "priority"}:
            status = _FAILURE
            for child in node.get("children") or ():
                child_status = visit(str(child))
                if child_status != _FAILURE:
                    status = child_status; break
        elif kind == "utility_selector":
            child_ids = [str(value) for value in node.get("children") or ()]
            child_ids.sort(key=lambda value: (-float(nodes.get(value, {}).get("utility", 0.0)), value))
            status = _FAILURE
            for child in child_ids:
                child_status = visit(child)
                if child_status != _FAILURE:
                    status = child_status; break
        elif kind == "sequence":
            status = _SUCCESS
            for child in node.get("children") or ():
                child_status = visit(str(child))
                if child_status != _SUCCESS:
                    status = child_status; break
        elif kind in {"parallel", "parallel_all"}:
            statuses = [visit(str(child)) for child in node.get("children") or ()]
            status = _FAILURE if _FAILURE in statuses else (_RUNNING if _RUNNING in statuses else _SUCCESS)
        elif kind == "parallel_any":
            statuses = [visit(str(child)) for child in node.get("children") or ()]
            status = _SUCCESS if _SUCCESS in statuses else (_RUNNING if _RUNNING in statuses else _FAILURE)
        elif kind == "inverter":
            children = list(node.get("children") or ())
            child_status = visit(str(children[0])) if children else _FAILURE
            status = _SUCCESS if child_status == _FAILURE else _FAILURE if child_status == _SUCCESS else child_status
        elif kind in {"condition", "decorator"}:
            status = _SUCCESS if _condition(node, runtime) else _FAILURE
        elif kind in {"succeed", "success"}: status = _SUCCESS
        elif kind in {"fail", "failure"}: status = _FAILURE
        elif kind == "wait":
            status = _RUNNING if float(runtime.get("delta_seconds", 0.0)) < float(node.get("seconds", 0.0)) else _SUCCESS
        elif kind == "set_blackboard":
            runtime["blackboard"][str(node.get("key") or node.get("blackboard_key") or "")] = deepcopy(node.get("value"))
            status = _SUCCESS
        elif kind == "clear_blackboard":
            runtime["blackboard"].pop(str(node.get("key") or node.get("blackboard_key") or ""), None); status = _SUCCESS
        elif kind == "emit_event":
            runtime["events"].append({"name": str(node.get("event") or node.get("name") or node_id), "payload": deepcopy(node.get("payload"))}); status = _SUCCESS
        elif kind == "action":
            runtime["events"].append({"name": "BehaviorAction", "action": deepcopy(node.get("action")), "node_id": node_id})
            status = _SUCCESS
        else:
            explicit = dict(runtime.get("task_results") or {}).get(node_id, node.get("result", _SUCCESS))
            status = str(explicit).casefold()
            if status not in {_SUCCESS, _FAILURE, _RUNNING}: status = _SUCCESS if bool(explicit) else _FAILURE
        active.remove(node_id)
        trace.append({"node_id": node_id, "kind": kind, "status": status})
        return status

    status = visit(root)
    return _receipt("tc.behavior_tree", status, runtime, trace, steps, active_node_id=root if status == _RUNNING else "")


def _execute_state_tree(values: Mapping[str, Any], runtime: dict[str, Any], *, max_steps: int) -> dict[str, Any]:
    states = {str(row.get("id") or ""): dict(row) for row in values.get("states") or () if isinstance(row, Mapping)}
    current = str(runtime.get("current_state_id") or values.get("initial_state_id") or "")
    trace: list[dict[str, Any]] = []
    visited: set[str] = set()
    for step in range(max(1, int(max_steps))):
        if current in visited: raise ValueError(f"State Tree transition cycle reached at {current}.")
        state = states.get(current)
        if state is None: raise ValueError(f"State Tree state is missing: {current}")
        visited.add(current)
        task_statuses = []
        for index, task in enumerate(state.get("tasks") or ()):
            row = dict(task) if isinstance(task, Mapping) else {"kind": str(task)}
            task_id = str(row.get("id") or f"{current}.task.{index}")
            status = str(dict(runtime.get("task_results") or {}).get(task_id, row.get("result", _SUCCESS))).casefold()
            status = status if status in {_SUCCESS, _FAILURE, _RUNNING} else _SUCCESS
            task_statuses.append(status); trace.append({"state_id": current, "task_id": task_id, "status": status})
        transitions = sorted(
            (dict(row) for row in state.get("transitions") or () if isinstance(row, Mapping)),
            key=lambda row: (-int(row.get("priority", 0)), str(row.get("target_state_id") or row.get("target") or "")),
        )
        chosen = next((row for row in transitions if all(
            _condition(condition, runtime) for condition in row.get("conditions") or () if isinstance(condition, Mapping)
        )), None)
        if chosen is None:
            status = _RUNNING if _RUNNING in task_statuses else _FAILURE if _FAILURE in task_statuses else _SUCCESS
            runtime["current_state_id"] = current
            return _receipt("tc.state_tree", status, runtime, trace, step + 1, active_state_id=current)
        target = str(chosen.get("target_state_id") or chosen.get("target") or "")
        trace.append({"state_id": current, "transition_to": target, "status": "taken"})
        current = target
    runtime["current_state_id"] = current
    return _receipt("tc.state_tree", _RUNNING, runtime, trace, max_steps, active_state_id=current)


def _position(value: Any) -> tuple[float, float, float]:
    if isinstance(value, Mapping): value = value.get("position") or value.get("location") or (0, 0, 0)
    row = list(value or (0, 0, 0)); row.extend([0.0] * (3 - len(row)))
    return float(row[0]), float(row[1]), float(row[2])


def _distance(first: Any, second: Any) -> float:
    a, b = _position(first), _position(second)
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def _execute_environment_query(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    candidates = [deepcopy(dict(row)) for row in runtime.get("candidates") or () if isinstance(row, Mapping)]
    origin = runtime.get("origin", (0, 0, 0)); scored: list[dict[str, Any]] = []
    for index, candidate in enumerate(candidates):
        passed, score, tests = True, 0.0, []
        for test in values.get("tests") or ():
            row = dict(test) if isinstance(test, Mapping) else {"kind": str(test)}
            kind = str(row.get("kind") or "").casefold(); weight = float(row.get("weight", 1.0))
            if kind in {"reachable", "cover", "visible"}:
                actual = bool(candidate.get(kind, False)); expected = bool(row.get("expected", True)); ok = actual == expected
                contribution = weight if ok else 0.0
            elif kind == "distance":
                distance = _distance(candidate, origin); minimum = float(row.get("min", 0.0)); maximum = float(row.get("max", float("inf")))
                ok = minimum <= distance <= maximum
                contribution = weight * (1.0 / (1.0 + distance) if str(row.get("prefer") or "near") == "near" else distance)
            else:
                field = str(row.get("field") or kind); actual = candidate.get(field); expected = row.get("value", row.get("expected")); ok = actual == expected
                contribution = weight if ok else 0.0
            if bool(row.get("filter", True)) and not ok: passed = False
            score += contribution; tests.append({"kind": kind, "passed": ok, "score": contribution})
        if passed: scored.append({"index": index, "candidate": candidate, "score": score, "tests": tests})
    scored.sort(key=lambda row: (-float(row["score"]), int(row["index"])))
    mode = str(values.get("result_mode") or "best").casefold()
    if mode == "best": selected = scored[:1]
    elif mode in {"random_best", "random-best"}:
        pool = scored[:max(1, int(values.get("random_best_count", 3)))]
        selected = [random.Random(int(runtime.get("seed", 0))).choice(pool)] if pool else []
    else: selected = scored
    return _receipt("tc.environment_query", _SUCCESS if selected else _FAILURE, runtime, [], len(candidates), results=selected)


def _execute_perception(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    senses = {str(row.get("type") or row.get("sense") or "").casefold(): dict(row) for row in values.get("senses") or () if isinstance(row, Mapping)}
    affiliation = dict(values.get("affiliation") or {}); perceived = []
    for stimulus in runtime.get("stimuli") or ():
        if not isinstance(stimulus, Mapping): continue
        row = dict(stimulus); sense_name = str(row.get("sense") or "sight").casefold(); sense = senses.get(sense_name)
        relation = str(row.get("affiliation") or "neutral").casefold()
        if sense is None or not bool(affiliation.get(relation, False)): continue
        distance = float(row.get("distance", _distance(row, runtime.get("origin", (0, 0, 0)))))
        age = float(row.get("age", 0.0)); angle = abs(float(row.get("angle", 0.0)))
        limit = float(sense.get("range", sense.get("radius", float("inf"))))
        max_age = float(sense.get("max_age", float("inf"))); half_angle = float(sense.get("peripheral_angle", 360.0)) * 0.5
        if distance <= limit and age <= max_age and (sense_name != "sight" or angle <= half_angle):
            perceived.append({**row, "sense": sense_name, "distance": distance})
    perceived.sort(key=lambda row: (float(row.get("distance", 0.0)), str(row.get("actor_id") or row.get("id") or "")))
    runtime["perceived"] = deepcopy(perceived)
    return _receipt("tc.ai_perception_profile", _SUCCESS, runtime, [], len(perceived), perceived=perceived)


def _initialize_attributes(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    for row in values.get("attributes") or ():
        if not isinstance(row, Mapping) or not row.get("name"): continue
        runtime["attributes"].setdefault(str(row["name"]), deepcopy(row.get("default", 0.0)))
    return _receipt("tc.attribute_set", _SUCCESS, runtime, [], len(runtime["attributes"]))


def _execute_effect(values: Mapping[str, Any], runtime: dict[str, Any], *, source_asset_id: str) -> dict[str, Any]:
    attributes = runtime["attributes"]
    for modifier in values.get("modifiers") or ():
        if not isinstance(modifier, Mapping): continue
        name = str(modifier.get("attribute") or modifier.get("name") or ""); magnitude = float(modifier.get("magnitude", modifier.get("value", 0.0)))
        operation = str(modifier.get("operation") or modifier.get("op") or "add").casefold(); current = float(attributes.get(name, 0.0))
        if operation in {"add", "additive"}: value = current + magnitude
        elif operation in {"multiply", "multiplicative"}: value = current * magnitude
        elif operation in {"override", "set"}: value = magnitude
        else: raise ValueError(f"Unsupported gameplay modifier operation: {operation}")
        if modifier.get("min") is not None: value = max(float(modifier["min"]), value)
        if modifier.get("max") is not None: value = min(float(modifier["max"]), value)
        attributes[name] = value
    tags = list(dict.fromkeys([*map(str, runtime.get("tags") or ()), *map(str, values.get("granted_tags") or ())]))
    runtime["tags"] = tags
    policy = str(values.get("duration_policy") or "instant")
    if policy != "instant":
        runtime["active_effects"].append({"asset_id": source_asset_id, "duration_policy": policy,
            "remaining": float(values.get("duration", 0.0)), "stack_count": 1})
    return _receipt("tc.gameplay_effect", _SUCCESS, runtime, [], len(values.get("modifiers") or ()))


def _execute_ability(values: Mapping[str, Any], runtime: dict[str, Any], *, resolve_asset: AssetResolver | None) -> dict[str, Any]:
    owned = set(map(str, runtime.get("tags") or ())); required = set(map(str, values.get("activation_tags") or ())); blocked = set(map(str, values.get("blocked_tags") or ()))
    ability_id = str(runtime.get("source_asset_id") or values.get("ability_id") or "ability")
    failure_tags = []
    if not required.issubset(owned): failure_tags.append("Ability.Activation.MissingTags")
    if blocked.intersection(owned): failure_tags.append("Ability.Activation.BlockedTags")
    if float(dict(runtime.get("cooldowns") or {}).get(ability_id, 0.0)) > 0.0: failure_tags.append("Ability.Activation.Cooldown")
    if failure_tags:
        return _receipt("tc.gameplay_ability", _FAILURE, runtime, [], 0, failure_tags=failure_tags)
    applied = []
    dependency_ids = [str(values.get("cost_effect_asset_id") or ""), str(values.get("cooldown_effect_asset_id") or "")]
    dependency_ids.extend(str(row.get("effect_asset_id") or row.get("asset_id") or row) for row in values.get("effects") or () if row)
    for asset_id in dict.fromkeys(value for value in dependency_ids if value):
        resolved = resolve_asset(asset_id) if resolve_asset else None
        if resolved is None: raise ValueError(f"Gameplay Ability effect is unavailable: {asset_id}")
        effect_type, effect_values = resolved
        if effect_type != "tc.gameplay_effect": raise ValueError(f"Gameplay Ability dependency is not an effect: {asset_id}")
        runtime["source_asset_id"] = asset_id
        _execute_effect(effect_values, runtime, source_asset_id=asset_id); applied.append(asset_id)
        if asset_id == str(values.get("cooldown_effect_asset_id") or ""):
            runtime["cooldowns"][ability_id] = float(effect_values.get("duration", 0.0))
    for event in values.get("events") or ():
        runtime["events"].append(deepcopy(dict(event)) if isinstance(event, Mapping) else {"name": str(event)})
    runtime["source_asset_id"] = ability_id
    return _receipt("tc.gameplay_ability", _SUCCESS, runtime, [], len(applied) + len(values.get("events") or ()), applied_effect_asset_ids=applied)


__all__ = ["execute_gameplay_system", "validate_gameplay_system_document"]
