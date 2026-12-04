from __future__ import annotations

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI


def _api(tmp_path):
    return TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3"))


def test_item_and_inventory_convenience_api_authors_runtime_ready_equipment(tmp_path):
    api = _api(tmp_path)
    sword = api.create_item_definition(
        "Starter Sword", item_id="starter_sword", category="sword",
        properties={"equip_slot": "right_hand", "use_action": "swing", "damage": 42.0, "range": 2.6},
    )
    shield = api.create_item_definition(
        "Starter Shield", item_id="starter_shield", category="shield",
        properties={"equip_slot": "left_hand", "use_action": "block", "damage_reduction": 0.72},
    )
    inventory = api.create_inventory_definition(
        "Starter Loadout", capacity=12,
        slots=[{"id": "right_hand", "accepts": ["sword", "gun"]},
               {"id": "left_hand", "accepts": ["shield"]}],
    )

    assert api.get_gameplay_system_asset(sword.asset_id)["damage"] == 42.0
    assert api.get_gameplay_system_asset(shield.asset_id)["damage_reduction"] == 0.72
    assert api.get_gameplay_system_asset(inventory.asset_id)["capacity"] == 12
    assert api.validate_gameplay_system_asset(sword.asset_id) == []
    assert api.validate_gameplay_system_asset(shield.asset_id) == []


def test_inventory_loadout_assigns_and_swaps_items_and_abilities(tmp_path):
    api = _api(tmp_path)
    sword = api.create_item_definition("Sword", item_id="sword", category="sword")
    potion = api.create_item_definition("Potion", item_id="potion", category="consumable", max_stack=5)
    dash = api.create_gameplay_system_asset("tc.gameplay_ability", "Dash", properties={"events": [{"name": "Dash"}]})
    inventory = api.create_inventory_definition("Player Inventory")

    values = api.get_gameplay_system_asset(inventory.asset_id)
    assert values["active_quick_slot"] == "quick_1"
    assert [row["id"] for row in values["quick_slots"]] == ["quick_1", "quick_2", "quick_3", "quick_4"]

    api.assign_inventory_slot(inventory.asset_id, "right_hand", sword.asset_id)
    api.assign_inventory_slot(inventory.asset_id, "quick_1", potion.asset_id, quantity=3)
    api.assign_inventory_slot(inventory.asset_id, "ability_1", dash.asset_id)
    swapped = api.swap_inventory_slots(inventory.asset_id, "quick_1", "quick_2")
    api.assign_inventory_slot(inventory.asset_id, "quick_3", dash.asset_id)
    swapped = api.get_gameplay_system_asset(inventory.asset_id)

    by_slot = {row["slot_id"]: row for row in swapped["assignments"]}
    assert by_slot["right_hand"]["asset_id"] == sword.asset_id
    assert by_slot["quick_2"]["asset_id"] == potion.asset_id
    assert by_slot["quick_2"]["quantity"] == 3
    assert by_slot["ability_1"]["asset_id"] == dash.asset_id
    activated = api.execute_gameplay_system_asset(
        inventory.asset_id, context={"switch_direction": 1, "activate": True},
    )
    assert activated["active_quick_slot"] == "quick_3"
    assert activated["activated_asset_id"] == dash.asset_id
    assert activated["runtime_state"]["events"] == [{"name": "Dash"}]
    assert api.validate_gameplay_system_asset(inventory.asset_id) == []
    try:
        api.swap_inventory_slots(inventory.asset_id, "right_hand", "ability_1")
    except ValueError as exc:
        assert "does not accept" in str(exc)
    else:
        raise AssertionError("Incompatible held-item/ability slots must not be swapped.")


def test_inventory_loadout_rejects_incompatible_slot_assignment(tmp_path):
    api = _api(tmp_path)
    dash = api.create_gameplay_system_asset("tc.gameplay_ability", "Dash", properties={"events": [{"name": "Dash"}]})
    inventory = api.create_inventory_definition("Player Inventory")

    try:
        api.assign_inventory_slot(inventory.asset_id, "right_hand", dash.asset_id)
    except ValueError as exc:
        assert "does not accept ability" in str(exc)
    else:
        raise AssertionError("An ability should not be assignable to the right hand.")


def test_behavior_tree_executes_decorators_blackboard_and_selector_trace(tmp_path):
    api = _api(tmp_path)
    tree = api.create_gameplay_system_asset("tc.behavior_tree", "CombatDecision", properties={
        "root_node_id": "root", "nodes": [
            {"id": "root", "kind": "selector", "children": ["attack", "patrol"]},
            {"id": "attack", "kind": "sequence", "children": ["has_target", "emit"]},
            {"id": "has_target", "kind": "condition", "key": "TargetVisible", "operator": "truthy"},
            {"id": "emit", "kind": "emit_event", "event": "Attack"},
            {"id": "patrol", "kind": "emit_event", "event": "Patrol"},
        ],
    })

    result = api.execute_gameplay_system_asset(tree.asset_id, context={"blackboard": {"TargetVisible": True}})

    assert result["status"] == "succeeded"
    assert result["runtime_state"]["events"] == [{"name": "Attack", "payload": None}]
    assert [row["node_id"] for row in result["trace"]][-1] == "root"


def test_state_tree_takes_highest_priority_valid_transition_deterministically(tmp_path):
    api = _api(tmp_path)
    tree = api.create_gameplay_system_asset("tc.state_tree", "EnemyState", properties={
        "initial_state_id": "idle", "states": [
            {"id": "idle", "tasks": [], "transitions": [
                {"target_state_id": "search", "priority": 1, "conditions": [{"key": "Noise", "operator": "truthy"}]},
                {"target_state_id": "combat", "priority": 10, "conditions": [{"key": "Target", "operator": "truthy"}]},
            ]},
            {"id": "search", "tasks": [{"id": "look", "result": "running"}], "transitions": []},
            {"id": "combat", "tasks": [{"id": "aim", "result": "running"}], "transitions": []},
        ],
    })

    result = api.execute_gameplay_system_asset(tree.asset_id, context={"blackboard": {"Noise": True, "Target": True}})

    assert result["status"] == "running"
    assert result["active_state_id"] == "combat"
    assert result["runtime_state"]["current_state_id"] == "combat"


def test_eqs_scores_filters_and_breaks_ties_stably(tmp_path):
    api = _api(tmp_path)
    query = api.create_gameplay_system_asset("tc.environment_query", "CoverQuery", properties={
        "result_mode": "best", "generators": [{"kind": "provided"}], "tests": [
            {"kind": "reachable", "filter": True, "weight": 1.0},
            {"kind": "cover", "filter": True, "weight": 2.0},
            {"kind": "distance", "filter": False, "prefer": "near", "weight": 10.0},
        ],
    })
    result = api.execute_gameplay_system_asset(query.asset_id, context={
        "origin": [0, 0, 0], "candidates": [
            {"id": "far", "position": [10, 0, 0], "reachable": True, "cover": True},
            {"id": "near", "position": [2, 0, 0], "reachable": True, "cover": True},
            {"id": "open", "position": [1, 0, 0], "reachable": True, "cover": False},
        ],
    })

    assert result["status"] == "succeeded"
    assert result["results"][0]["candidate"]["id"] == "near"


def test_perception_filters_affiliation_range_angle_and_age(tmp_path):
    api = _api(tmp_path)
    profile = api.create_gameplay_system_asset("tc.ai_perception_profile", "GuardSenses", properties={
        "senses": [{"type": "sight", "range": 20, "peripheral_angle": 120, "max_age": 2}],
        "affiliation": {"friendly": False, "neutral": False, "hostile": True},
    })
    result = api.execute_gameplay_system_asset(profile.asset_id, context={"stimuli": [
        {"actor_id": "enemy", "sense": "sight", "distance": 10, "angle": 20, "age": 0.5, "affiliation": "hostile"},
        {"actor_id": "behind", "sense": "sight", "distance": 5, "angle": 90, "age": 0.1, "affiliation": "hostile"},
        {"actor_id": "friend", "sense": "sight", "distance": 2, "angle": 0, "age": 0, "affiliation": "friendly"},
    ]})

    assert [row["actor_id"] for row in result["perceived"]] == ["enemy"]


def test_ability_resolves_cost_cooldown_and_effects_through_asset_dependencies(tmp_path):
    api = _api(tmp_path)
    cost = api.create_gameplay_system_asset("tc.gameplay_effect", "ManaCost", properties={
        "duration_policy": "instant", "modifiers": [{"attribute": "Mana", "operation": "add", "magnitude": -20, "min": 0}],
    })
    damage = api.create_gameplay_system_asset("tc.gameplay_effect", "DamageBuff", properties={
        "duration_policy": "duration", "duration": 3, "modifiers": [{"attribute": "Damage", "operation": "multiply", "magnitude": 2}],
        "granted_tags": ["State.Empowered"],
    })
    cooldown = api.create_gameplay_system_asset("tc.gameplay_effect", "Cooldown", properties={
        "duration_policy": "duration", "duration": 5,
    })
    ability = api.create_gameplay_system_asset("tc.gameplay_ability", "PowerAttack", properties={
        "activation_tags": ["Weapon.Melee"], "blocked_tags": ["State.Stunned"],
        "cost_effect_asset_id": cost.asset_id, "cooldown_effect_asset_id": cooldown.asset_id,
        "effects": [{"effect_asset_id": damage.asset_id}], "events": [{"name": "Ability.PowerAttack"}],
    })

    result = api.execute_gameplay_system_asset(ability.asset_id, context={
        "tags": ["Weapon.Melee"], "attributes": {"Mana": 50, "Damage": 10},
    })

    assert result["status"] == "succeeded"
    assert result["runtime_state"]["attributes"] == {"Mana": 30.0, "Damage": 20.0}
    assert "State.Empowered" in result["runtime_state"]["tags"]
    assert result["runtime_state"]["cooldowns"][ability.asset_id] == 5.0
    assert set(api.database.dependency_edges(ability.asset_id)) == {
        (cost.asset_id, "cost_effect"), (cooldown.asset_id, "cooldown_effect"), (damage.asset_id, "effect"),
    }


def test_ability_fails_with_explicit_activation_reason(tmp_path):
    api = _api(tmp_path)
    ability = api.create_gameplay_system_asset("tc.gameplay_ability", "Locked", properties={
        "activation_tags": ["Class.Mage"], "blocked_tags": ["State.Silenced"], "events": [{"name": "Cast"}],
    })
    result = api.execute_gameplay_system_asset(ability.asset_id, context={"tags": ["State.Silenced"]})
    assert result["status"] == "failed"
    assert result["failure_tags"] == ["Ability.Activation.MissingTags", "Ability.Activation.BlockedTags"]


def test_invalid_ai_graphs_fail_validation_before_cook(tmp_path):
    api = _api(tmp_path)
    tree = api.create_gameplay_system_asset("tc.behavior_tree", "BrokenTree", properties={
        "root_node_id": "root", "nodes": [
            {"id": "root", "kind": "sequence", "children": ["missing", "root"]},
        ],
    })
    issues = api.validate_gameplay_system_asset(tree.asset_id)
    assert {row["code"] for row in issues} >= {"missing_behavior_child", "behavior_cycle"}


def test_gameplay_runtime_is_prompt_accessible_as_one_shared_operation():
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog, native_editor_operation_from_text,
    )
    operation = native_editor_operation_catalog()["native.execute_gameplay_system_asset"]
    assert operation.mutates_project is False
    assert native_editor_operation_from_text("Debug this behavior tree and show the trace") == "native.execute_gameplay_system_asset"


def test_utility_behavior_selects_highest_scoring_existing_action_kind(tmp_path):
    api = _api(tmp_path)
    tree = api.create_gameplay_system_asset("tc.behavior_tree", "UtilityDecision", properties={
        "root_node_id": "root", "nodes": [
            {"id": "root", "kind": "utility_selector", "children": ["patrol", "attack"]},
            {"id": "patrol", "kind": "action", "action": "Patrol", "utility": 10},
            {"id": "attack", "kind": "action", "action": "Attack", "utility": 100},
        ],
    })
    assert api.validate_gameplay_system_asset(tree.asset_id) == []
    result = api.execute_gameplay_system_asset(tree.asset_id)
    assert result["runtime_state"]["events"] == [{"name": "BehaviorAction", "action": "Attack", "node_id": "attack"}]


def test_dialogue_quest_and_localization_execute_as_runtime_assets(tmp_path):
    api = _api(tmp_path)
    dialogue = api.create_gameplay_system_asset("tc.dialogue", "Guard", properties={
        "entry_node_id": "hello", "nodes": [
            {"id": "hello", "kind": "line", "text_key": "guard.hello", "next": ["bye"]},
            {"id": "bye", "kind": "line", "text_key": "guard.bye", "next": []},
        ],
    })
    quest = api.create_gameplay_system_asset("tc.quest", "Collect", properties={
        "initial_stage_id": "collect", "stages": [
            {"id": "collect", "objectives": [{"id": "coins", "target": 2}],
             "transitions": [{"target_stage_id": "return"}]},
            {"id": "return", "objectives": [], "transitions": []},
        ],
    })
    localization = api.create_gameplay_system_asset("tc.localization_data_table", "Text", properties={
        "source_locale": "en", "locales": ["en", "es"],
        "entries": {"guard.hello": {"en": "Hello", "es": "Hola"}},
    })

    dialogue_result = api.execute_gameplay_system_asset(dialogue.asset_id)
    quest_result = api.execute_gameplay_system_asset(quest.asset_id, context={"objective_progress": {"coins": 2}})
    text_result = api.execute_gameplay_system_asset(localization.asset_id, context={"locale": "es", "key": "guard.hello"})

    assert dialogue_result["active_node_id"] == "bye"
    assert quest_result["stage_completed"] is True and quest_result["active_stage_id"] == "return"
    assert text_result["text"] == "Hola"


def test_loot_save_difficulty_and_interaction_are_deterministic(tmp_path):
    api = _api(tmp_path)
    loot = api.create_gameplay_system_asset("tc.loot_table", "Loot", properties={
        "rolls": 2, "entries": [{"item": "coin", "weight": 3}, {"item": "gem", "weight": 1}],
    })
    save = api.create_gameplay_system_asset("tc.save_game_schema", "Save", properties={
        "version": 2, "fields": [{"name": "checkpoint", "default": "start"}, {"name": "score", "default": 0}],
    })
    difficulty = api.create_gameplay_system_asset("tc.difficulty_profile", "Hard", properties={
        "scalar": 1.5, "overrides": {"player_damage": 0.8},
    })
    interaction = api.create_gameplay_system_asset("tc.interaction_definition", "Door", properties={
        "prompt": "Open", "requirements": [{"tag": "Inventory.Key"}], "actions": [{"action": "door.open"}],
    })

    assert api.execute_gameplay_system_asset(loot.asset_id, context={"seed": 7})["drops"] == api.execute_gameplay_system_asset(loot.asset_id, context={"seed": 7})["drops"]
    assert api.execute_gameplay_system_asset(save.asset_id, context={"save_data": {"score": 9}})["save_data"] == {"checkpoint": "start", "score": 9, "_schema_version": 2}
    assert api.execute_gameplay_system_asset(difficulty.asset_id, context={"base_values": {"enemy_health": 100, "player_damage": 20}})["values"] == {"enemy_health": 150.0, "player_damage": 16.0}
    assert api.execute_gameplay_system_asset(interaction.asset_id, context={"tags": []})["status"] == "failed"
    assert api.execute_gameplay_system_asset(interaction.asset_id, context={"tags": ["Inventory.Key"]})["status"] == "succeeded"


def test_item_camera_and_damage_type_execute_without_editor_only_paths(tmp_path):
    api = _api(tmp_path)
    potion = api.create_item_definition("Potion", item_id="potion", category="consumable", properties={
        "use_action": "drink", "consumable_effects": [{"attribute": "Health", "magnitude": 25, "max": 100}],
    })
    camera = api.create_gameplay_system_asset("tc.camera_mode", "ThirdPerson", properties={
        "projection": "perspective", "field_of_view": 75, "offset": [0, 2, -4], "blend_time": 0.2,
    })
    damage = api.create_gameplay_system_asset("tc.damage_type", "Fire", properties={"multiplier": 1.25})

    item_result = api.execute_gameplay_system_asset(potion.asset_id, context={"attributes": {"Health": 90}})
    assert item_result["runtime_state"]["attributes"]["Health"] == 100.0
    assert api.execute_gameplay_system_asset(camera.asset_id)["camera"]["field_of_view"] == 75
    assert api.execute_gameplay_system_asset(damage.asset_id, context={"base_damage": 40, "resistance": 0.5})["damage"] == 25.0
