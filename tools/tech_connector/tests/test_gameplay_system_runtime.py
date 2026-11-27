from __future__ import annotations

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI


def _api(tmp_path):
    return TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3"))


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
