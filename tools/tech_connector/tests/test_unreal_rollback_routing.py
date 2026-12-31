"""Offline routing and planning safeguards for the Unreal recovery journal."""
from __future__ import annotations

import pytest

from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments
from tech_connector.services.prompt.prompt_route_rules import _known_unreal_operation_from_text
from tech_connector.services.prompt.prompt_route_service import classify_prompt_route
from tech_connector.services.unreal.capability_registry import UNREAL_CAPABILITIES
from tech_connector.services.unreal.feature_planning_service import _generic_requirement_specs
from tech_connector.services.unreal.unreal_operation_service import (
    UNREAL_OPERATIONS,
    build_unreal_execution_plan,
    generate_unreal_execution_steps,
    unreal_prompt_to_operation,
)


TOKEN = "rollback:20261227T231900Z:aa104def"


def _operations(prompt):
    return [name for stage in _generic_requirement_specs(prompt) for name in stage["operations"]]


@pytest.mark.parametrize("prompt", [
    "In Unreal, show me the latest rollback journal entry",
    "In Unreal, inspect the most recent rollback entry",
    "In Unreal, run rollback.latest",
])
def test_lookup_reads_one_entry_without_planning_writes(prompt):
    operation = UNREAL_OPERATIONS["rollback.latest"]
    assert operation.context_read_safe and not operation.mutates_project
    assert unreal_prompt_to_operation(prompt) == operation.key
    decision = classify_prompt_route(prompt)
    assert decision.target_identifier == operation.key
    assert decision.operation_mode == "query" and not decision.requires_confirmation
    assert _operations(prompt) == [operation.key]
    plan = build_unreal_execution_plan(prompt)
    assert plan["complete"] and not plan["mutates_project"] and not plan["requires_confirmation"]
    assert plan["params"] == {}
    steps = " ".join(plan["steps"]).lower()
    assert "journal" in steps and not any(word in steps for word in ("compile", "save", "restore", "revert"))


@pytest.mark.parametrize("command", [
    "undo the last Unreal change", "revert the last edit", "roll back this Blueprint",
    "rollback the latest operation", "rollback the latest change",
])
def test_generic_undo_never_becomes_a_lookup_or_restore(command):
    prompt = f"In Unreal, {command}"
    assert not unreal_prompt_to_operation(prompt)
    plan = build_unreal_execution_plan(prompt)
    assert not plan["complete"]
    assert not any(word in " ".join(plan["steps"]).lower() for word in ("save", "compile", "restore"))
    assert any(row["required_capability"] == "request.explicit_recovery" for row in plan["capability_gaps"])
    assert not _operations(prompt)
    assert _known_unreal_operation_from_text(prompt).get("operation_key") not in (
        "rollback.latest", "rollback.restore_asset_snapshot", "rollback.record_asset_snapshot")


def test_restore_requires_one_explicit_snapshot_token_and_confirmation():
    operation = UNREAL_OPERATIONS["rollback.restore_asset_snapshot"]
    assert operation.mutates_project and operation.required == ("token",)
    assert "token" not in operation.optional
    missing = "In Unreal, restore the latest asset snapshot"
    assert not unreal_prompt_to_operation(missing)
    assert not build_unreal_execution_plan(missing)["complete"]
    assert not _operations(missing)
    clarification = _known_unreal_operation_from_text(missing)
    assert clarification["operation_key"] == operation.key
    assert clarification["required"] == ["token"] and "token" not in clarification["keyword_args"]
    for bad in ({}, {"token": ""}, {"token": "latest"}, {"token": TOKEN + "a"},
                {"token": TOKEN + "\n"}, {"token": TOKEN, "overwrite": True}):
        assert validate_dcc_operation_arguments("unreal", operation.key, bad)
    args = {"token": TOKEN}
    assert not validate_dcc_operation_arguments("unreal", operation.key, args)
    prompt = f"In Unreal, restore the asset snapshot using token {TOKEN}"
    assert unreal_prompt_to_operation(prompt) == operation.key
    plan = build_unreal_execution_plan(prompt)
    assert plan["complete"] and plan["params"] == args and plan["requires_confirmation"]
    assert "vacant" in " ".join(plan["steps"])
    assert _operations(prompt) == [operation.key]
    assert _generic_requirement_specs(prompt)[0]["operation_arguments"] == {operation.key: args}
    for invalid in ("In Unreal, run rollback.restore_asset_snapshot", prompt + " or " + TOKEN, prompt + ".wrong",
                    'In Unreal, run rollback.restore_asset_snapshot with {"reason": "' + TOKEN + '"}',
                    'In Unreal, run rollback.restore_asset_snapshot with {"token":"invalid","token":"' + TOKEN + '"}'):
        assert not build_unreal_execution_plan(invalid)["complete"]
        assert not _operations(invalid)
    route = _known_unreal_operation_from_text('In Unreal, run rollback.restore_asset_snapshot with {"token": "' + TOKEN + '"}')
    assert route["mutates_project"] and route["keyword_args"] == args


def test_record_snapshot_is_explicit_and_never_appends_restore():
    prompt = "In Unreal, record an asset snapshot for /Game/Characters/Hero"
    operation = UNREAL_OPERATIONS["rollback.record_asset_snapshot"]
    assert operation.mutates_project and _operations(prompt) == [operation.key]
    assert _generic_requirement_specs(prompt)[0]["operation_arguments"][operation.key] == {
        "asset_path": "/Game/Characters/Hero"}
    assert "verify" in " ".join(generate_unreal_execution_steps(operation.key, {}, prompt)).lower()
    assert not _operations("In Unreal, explain how to restore an asset snapshot")
    assert not _operations("In Unreal, how do I create a rollback snapshot?")
    assert not _operations("In Unreal, restore this snapshot")
    for prefix in ("Can you explain how to", "In Unreal, do not", "Show me how to"):
        prompt = f"{prefix} restore an asset snapshot with token {TOKEN}"
        assert not _operations(prompt)
        assert not unreal_prompt_to_operation(prompt)
    inventory = _operations("Build a replicated inventory with rollback support in Unreal")
    assert "rollback.record_asset_snapshot" in inventory
    assert "rollback.latest" not in inventory and "rollback.restore_asset_snapshot" not in inventory


def test_capabilities_never_offer_journal_lookup_as_an_inverse():
    assert UNREAL_CAPABILITIES
    assert all("rollback.latest" not in spec.rollback for spec in UNREAL_CAPABILITIES.values())
    assert any("animation.delete_state" in spec.rollback for spec in UNREAL_CAPABILITIES.values())
