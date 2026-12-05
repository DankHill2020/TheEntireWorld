"""Tests for shared local/cloud reliability controls."""

from __future__ import annotations

import json
from types import SimpleNamespace

from tech_connector.game_engine.integration.dcc_bridge_setup import (
    auto_reconnect_dcc_bridges,
    execute_with_bridge_recovery,
)
from tech_connector.services.adaptive.checkpoint_store import (
    AdaptiveExecutionCheckpointStore,
)
from tech_connector.services.adaptive.execution_state import AdaptiveExecutionState
from tech_connector.services.adaptive.model_budget import choose_adaptive_model_budget
from tech_connector.services.adaptive.reliability_control import (
    TRACE_SCHEMA,
    build_context_capsule,
    model_provider,
    recommend_model_route,
    record_attempt,
    resolve_repair_ownership,
    trace_event,
)


def _state(tmp_path, *, provider="ollama") -> AdaptiveExecutionState:
    state = AdaptiveExecutionState(
        original_prompt="Repair the selected file and verify it.",
        normalized_goal="repair the selected file and verify it",
        provider=provider,
        active_file=str(tmp_path / "target.py"),
        project_roots=[str(tmp_path)],
    )
    state.execution_contract = {
        "target": str(tmp_path / "target.py"),
        "scope": "one file",
    }
    return state


def test_context_capsule_is_bounded_and_keeps_retry_evidence(tmp_path):
    state = _state(tmp_path)
    state.artifacts["reliability"] = {
        "attempts": [
            {
                "stage": "repair",
                "strategy": "symbol",
                "failure_category": "verification",
                "signature": "abc",
                "noise": "x" * 10_000,
            }
        ],
        "open_failures": ["assertion failed " + "y" * 10_000],
        "proven_requirements": ["R1"],
    }
    capsule = build_context_capsule(
        state,
        goal={
            "goal_id": "fix",
            "objective": "Repair target.py",
            "success_condition": "Tests pass",
        },
        previous_outputs={"inspect": "z" * 10_000},
        evidence=[{"source": "test", "summary": "e" * 10_000}],
        max_chars=2500,
    )

    assert capsule["goal"]["id"] == "fix"
    assert capsule["proven_requirements"] == ["R1"]
    assert capsule["attempts"][0]["failure_category"] == "verification"
    assert len(json.dumps(capsule, default=str)) < 3000
    assert state.artifacts["context_capsule"]["fingerprint"]


def test_context_capsule_carries_project_intent_for_local_and_cloud_models(tmp_path):
    state = _state(tmp_path)
    state.artifacts["prompt_execution_context"] = {
        "planning_result": {
            "project_intent": {
                "action": "modify",
                "targets": [str(tmp_path / "target.py"), "build_rig"],
                "constraints": ["without changing the public signature"],
                "success_checks": ["Relevant validation passes"],
                "context_references": ["this", "current"],
                "clarification_required": False,
            }
        }
    }

    capsule = build_context_capsule(state)

    assert capsule["intent"]["action"] == "modify"
    assert capsule["intent"]["targets"][1] == "build_rig"
    assert capsule["intent"]["constraints"] == ["without changing the public signature"]
    assert capsule["intent"]["clarification_required"] is False


def test_live_chat_goal_prompt_uses_shared_capsule_and_route(tmp_path):
    from tech_connector.app.main_window_chat_runtime import MainWindowChatRuntimeMixin

    state = _state(tmp_path)
    goal = {
        "goal_id": "change",
        "objective": "Repair target.py",
        "success_condition": "Focused tests pass",
    }
    dummy = SimpleNamespace(
        settings={},
        selected_mcphost_model=lambda: "ollama:qwen2.5-coder:7b",
        _ms_tutorial_mode=lambda: False,
    )

    prompt = MainWindowChatRuntimeMixin._build_adaptive_goal_prompt(
        dummy,
        state,
        goal,
    )

    assert "CONTEXT CAPSULE" in prompt
    assert state.artifacts["context_capsule"]["goal"]["id"] == "change"
    assert state.artifacts["model_route_recommendation"]["provider"] == "ollama"
    assert state.artifacts["execution_trace"]["events"][-1]["stage"] == "prompt_assembly"


def test_equivalent_retry_requires_strategy_change_and_cloud_approval(tmp_path):
    state = _state(tmp_path)
    kwargs = {
        "stage": "repair",
        "provider": "ollama",
        "model": "qwen2.5-coder:7b",
        "strategy": "replace_symbol",
        "candidate_fingerprint": "candidate-a",
        "errors": ["Disposable validation assertion failed"],
    }
    first = record_attempt(state, **kwargs)
    second = record_attempt(state, **kwargs)

    assert first["retry_allowed"] is True
    assert second["retry_allowed"] is False
    assert second["must_change_strategy"] is True
    assert second["should_escalate"] is True

    recommendation = recommend_model_route(
        state,
        selected_model="ollama:qwen2.5-coder:7b",
        settings={
            "allow_cloud_fallback": True,
            "cloud_code_model": "openai:gpt-6.1-sol",
        },
    )
    assert recommendation["model"] == "openai:gpt-6.1-sol"
    assert recommendation["requires_approval"] is True

    local_budget = choose_adaptive_model_budget(
        state,
        stage_type="patch_generation",
        selected_model="ollama:qwen2.5-coder:7b",
        settings={
            "allow_cloud_fallback": True,
            "cloud_code_model": "openai:gpt-6.1-sol",
        },
    )
    assert local_budget.model_name == "ollama:qwen2.5-coder:7b"

    cloud_budget = choose_adaptive_model_budget(
        state,
        stage_type="patch_generation",
        selected_model="ollama:qwen2.5-coder:7b",
        settings={
            "allow_cloud_fallback": True,
            "cloud_fallback_approved": True,
            "cloud_code_model": "openai:gpt-6.1-sol",
        },
    )
    assert cloud_budget.model_name == "openai:gpt-6.1-sol"
    assert cloud_budget.model_tier == "cloud_code"


def test_repair_ownership_prefers_explicit_and_production_evidence():
    explicit = resolve_repair_ownership([
        "[owner:EventJournal.since] [repair-scope:method] assertion failed"
    ])
    assert explicit == {
        "resolved": True,
        "owner": "EventJournal.since",
        "source": "owner_tag",
    }

    traced = resolve_repair_ownership([
        'File "C:/work/test_owner.py", line 4, in test_value\n'
        'File "C:/work/runtime/owner.py", line 18, in compute\nValueError'
    ])
    assert traced["resolved"] is True
    assert traced["owner"] == "compute"
    assert traced["source"] == "deepest_production_traceback"


def test_explicit_cloud_model_is_not_overridden_by_local_settings(tmp_path):
    state = _state(tmp_path, provider="openai")
    budget = choose_adaptive_model_budget(
        state,
        stage_type="patch_generation",
        selected_model="openai:gpt-6.1-sol",
        settings={"router_local_code": "qwen2.5-coder:7b"},
    )

    assert budget.model_name == "openai:gpt-6.1-sol"
    assert budget.model_tier == "cloud_code"
    assert "provider=openai" in budget.reason


def test_model_tags_are_not_mistaken_for_provider_prefixes():
    assert model_provider("qwen2.5-coder:7b") == "ollama"
    assert model_provider("llama3.2:latest") == "ollama"
    assert model_provider("openai:gpt-6.1-sol") == "openai"

    state = AdaptiveExecutionState()
    budget = choose_adaptive_model_budget(
        state,
        stage_type="patch_generation",
        selected_model="qwen2.5-coder:7b",
        settings={"router_local_code": "different:latest"},
    )
    assert budget.model_name == "qwen2.5-coder:7b"


def test_checkpoint_retains_trace_attempts_and_provider_history(tmp_path):
    state = _state(tmp_path)
    trace_event(state, "planning", "started", model="qwen2.5-coder:7b")
    record_attempt(
        state,
        stage="verification",
        provider="ollama",
        model="qwen2.5-coder:7b",
        strategy="tests",
        errors=["assertion failed"],
    )
    build_context_capsule(state)
    store = AdaptiveExecutionCheckpointStore(tmp_path / "checkpoints")
    path = store.save(state)
    first = json.loads(path.read_text(encoding="utf-8"))

    assert first["execution_trace"]["schema"] == TRACE_SCHEMA
    assert first["reliability"]["attempts"]
    assert first["context_capsule"]["fingerprint"]
    assert first["provider_history"][-1]["provider"] == "ollama"

    state.provider = "openai"
    state.artifacts["model_route_recommendation"] = {
        "provider": "openai",
        "model": "openai:gpt-6.1-sol",
    }
    store.save(state)
    second = json.loads(path.read_text(encoding="utf-8"))
    assert [row["provider"] for row in second["provider_history"]] == [
        "ollama",
        "openai",
    ]


def test_dcc_preflight_reconnects_before_reporting_unavailable():
    class RecoveringBridge:
        def __init__(self):
            self.calls = 0
            self.reconnects = 0

        def find_port(self):
            self.calls += 1
            return 9100 if self.calls > 1 else None

        def reconnect(self):
            self.reconnects += 1

    class MissingBridge:
        def find_port(self):
            return None

    results = auto_reconnect_dcc_bridges(
        {"maya": RecoveringBridge, "blender": MissingBridge},
        attempts=2,
    )

    assert results["maya"] == {
        "connected": True,
        "port": 9100,
        "attempts": 2,
        "recovered": True,
    }
    assert results["blender"]["connected"] is False
    assert results["blender"]["failure_category"] == "bridge_unavailable"


def test_bridge_operation_retries_only_when_replay_is_safe():
    calls = []
    reconnects = []

    def transient_operation():
        calls.append("call")
        if len(calls) == 1:
            raise ConnectionError("bridge restarted")
        return "ready"

    assert execute_with_bridge_recovery(
        transient_operation,
        lambda: reconnects.append("reconnect"),
        safe_to_retry=True,
    ) == "ready"
    assert reconnects == ["reconnect"]

    calls.clear()
    reconnects.clear()
    try:
        execute_with_bridge_recovery(
            transient_operation,
            lambda: reconnects.append("reconnect"),
            safe_to_retry=False,
        )
    except ConnectionError:
        pass
    else:
        raise AssertionError("unsafe mutation was replayed")
    assert len(calls) == 1
    assert reconnects == []
