"""Narrow activation checks for structural reasoning lanes."""

import json

from tech_connector.services.structural_reasoning_lane_service import (
    classify_structural_reasoning_lane,
)
from tech_connector.services.owner_checklist_service import prepare_owner_checklist
from tech_connector.services.project_edit_agent_part_02 import ProjectEditPromptStage


def _lane(*requirements: str) -> str:
    result = classify_structural_reasoning_lane(requirements)
    return result.name if result else ""


def test_dependency_graph_requires_shape_and_terminal_behavior() -> None:
    assert _lane(
        "The graph maps each task to dependencies.",
        "Return stable execution batches and reject any cycle.",
    ) == "dependency_graph"
    assert not _lane("Import a dependency and return its result.")


def test_keyed_state_requires_thread_safe_transition_contract() -> None:
    assert _lane(
        "Implement thread-safe per-key retry backoff.",
        "record_failure increments attempts and reset(key) removes a key.",
    ) == "keyed_state_machine"
    assert not _lane("Retry one network request after an exception.")


def test_bounded_event_state_does_not_capture_ordinary_collections() -> None:
    assert _lane(
        "A thread-safe event journal assigns monotonically increasing sequence IDs.",
        "Retain newest events to capacity; clear() does not reuse IDs.",
    ) == "bounded_event_state"
    assert not _lane("Return the newest items up to capacity.")


def test_unrelated_registry_and_path_tasks_stay_on_baseline_lane() -> None:
    assert not _lane(
        "Register command aliases atomically and resolve capabilities thread-safely."
    )
    assert not _lane("Normalize an export path and preserve its existing suffix.")


def test_remaining_panel_families_use_narrow_opt_in_lanes() -> None:
    assert _lane(
        "The graph maps assets to dependencies and roots is ordered.",
        "Use depth-first traversal, dependencies before dependents, and reject reachable cycles.",
    ) == "reachable_dependency_dfs"
    assert _lane(
        "Implement a thread-safe LRU cache with capacity and TTL expiration.",
        "A successful get refreshes recency but not the TTL timestamp.",
    ) == "ttl_lru_cache"
    assert _lane(
        "Consume mapping snapshots in input order, deduplicate names case-insensitively.",
        "Reject malformed records and unsafe paths; return a tuple of exact dicts.",
    ) == "validated_record_projection"
    assert _lane(
        "Implement encode and decode for canonical JSON with sorted keys and compact separators.",
        "Reject unknown or missing keys; the object has exactly the declared fields.",
    ) == "canonical_codec_boundary"
    assert _lane(
        "Clean the duplicate registry entry and unused imports that shadow the correct action.",
        "The registry must contain exactly the requested keys and unknown names raise KeyError.",
    ) == "registry_integrity_cleanup"
    assert _lane(
        "Find and reuse the existing canonical_path helper.",
        "Return canonical paths in first-seen order, dropping duplicates.",
    ) == "shared_helper_delegation"
    assert _lane(
        "Convert by an exact rate ratio; halfway cases round away from zero.",
        "Preserve exactness without floating arithmetic and do not use float.",
    ) == "exact_rational_rounding"


def test_reachable_dependency_lane_understands_amateur_loop_wording() -> None:
    assert _lane(
        "dependency_order gets a graph and ordered roots; walk depth first",
        "reachable loops raise ValueError but ignore loops never reached",
    ) == "reachable_dependency_dfs"


def test_new_lanes_do_not_capture_ordinary_neighboring_tasks() -> None:
    assert not _lane("Cache the newest values up to capacity.")
    assert not _lane("Decode a JSON settings file.")
    assert not _lane("Return dictionaries for selected objects.")
    assert not _lane("Register command aliases atomically and resolve them thread-safely.")
    assert not _lane("Round a display value to two decimal places.")
    assert not _lane("Walk all dependencies in a project.")


def test_dependency_lane_is_opt_in_and_emits_mechanical_checklist() -> None:
    stage = ProjectEditPromptStage(
        key="function_repair",
        label="Repair",
        system_prompt="Return source.",
        user_prompt='{"owner_clauses":[{"id":"R1","text":"graph maps tasks to dependencies"},{"id":"R2","text":"return execution batches or reject a cycle"}]}',
        metadata={
            "canonical_repair_contract": {
                "atomic_owner_capsule_payload": {
                    "requirements": [
                        {"id": "R1", "text": "graph maps tasks to dependencies"},
                        {"id": "R2", "text": "return execution batches or reject a cycle"},
                    ]
                }
            }
        },
    )

    prepared = prepare_owner_checklist(stage, local=True)

    assert prepared.metadata["structural_reasoning_lane"] == "dependency_graph"
    assert prepared.response_format["properties"]["clause_plan"]["items"]["type"] == "object"
    assert "complete entity universe" in prepared.system_prompt
    assert prepared.timeout == 180
    assert prepared.no_progress_seconds == 45
    payload = json.loads(prepared.user_prompt)
    assert payload["structural_contract"]["transition_contract"][0].startswith(
        "universe :="
    )


def test_unrelated_function_stage_is_unchanged() -> None:
    stage = ProjectEditPromptStage(
        key="function_repair",
        label="Repair",
        system_prompt="Return source.",
        user_prompt="ordinary task",
        metadata={
            "canonical_repair_contract": {
                "atomic_owner_capsule_payload": {
                    "requirements": [{"id": "R1", "text": "normalize one path"}]
                }
            }
        },
    )

    assert prepare_owner_checklist(stage, local=True) is stage


def test_state_lane_detects_class_requirements_from_stage_payload() -> None:
    stage = ProjectEditPromptStage(
        key="class_set_repair",
        label="Repair class",
        system_prompt="Return source.",
        user_prompt=json.dumps(
            {
                "approved_requirements": [
                    {"id": "R1", "text": "Implement thread-safe per-key retry backoff."},
                    {"id": "R2", "text": "record_failure tracks max_attempts and reset(key) removes state."},
                ]
            }
        ),
        metadata={},
    )

    prepared = prepare_owner_checklist(stage, local=True)

    assert prepared.metadata["structural_reasoning_lane"] == "keyed_state_machine"
    assert prepared.timeout == 180
    assert prepared.response_format == stage.response_format
    assert "Authoritative structural reasoning contract" in prepared.user_prompt


def test_state_lane_detects_plain_class_stage_from_authoritative_objective() -> None:
    objective = (
        "Implement thread-safe per-key retry backoff. record_failure tracks "
        "max_attempts and reset(key) removes state."
    )
    stage = ProjectEditPromptStage(
        key="class_set_repair",
        label="Repair class",
        system_prompt="Return source.",
        user_prompt="Original objective:\n" + objective,
        metadata={"full_objective": objective},
    )

    prepared = prepare_owner_checklist(stage, local=True)

    assert prepared.metadata["structural_reasoning_lane"] == "keyed_state_machine"
    assert "owner_checklist_ids" not in prepared.metadata
