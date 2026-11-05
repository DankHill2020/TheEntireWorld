from __future__ import annotations

import threading

from tech_connector.services.action_execution_engine import (
    ActionExecutionEngine,
    ActionHandler,
    ActionHandlerRegistry,
    ExecutionContext,
)
from tech_connector.services.adaptive.checkpoint_store import AdaptiveExecutionCheckpointStore
from tech_connector.services.adaptive.execution_state import AdaptiveExecutionState


def _state(prompt: str, root: str, *, provider: str = "ollama") -> AdaptiveExecutionState:
    state = AdaptiveExecutionState(
        original_prompt=prompt,
        normalized_goal=" ".join(prompt.split()).casefold(),
        provider=provider,
        project_roots=[root],
    )
    state.set_goal_graph(
        {
            "goals": [
                {"goal_id": "inspect", "objective": "Inspect the target."},
                {"goal_id": "change", "objective": "Change the target.", "depends_on": ["inspect"]},
            ]
        }
    )
    state.completed_goal_ids = ["inspect"]
    state.goal_outputs["inspect"] = {"validated": True, "result": "target.py"}
    return state


def test_adaptive_checkpoint_resumes_across_provider_change(tmp_path):
    store = AdaptiveExecutionCheckpointStore(tmp_path)
    state = _state("Improve the target", str(tmp_path), provider="ollama")

    path = store.save(state, status="running", reason="waiting for model")
    assert path.exists()
    assert not list(tmp_path.glob("*.tmp.*"))

    resumed = store.find_resumable("Improve the target", [str(tmp_path)])
    assert resumed is not None
    loaded, payload = resumed
    assert loaded.completed_goal_ids == ["inspect"]
    assert loaded.next_executable_goal()["goal_id"] == "change"
    assert payload["provider"] == "ollama"

    loaded.provider = "openai"
    store.save(loaded, status="running", reason="continued on cloud")
    reloaded, cloud_payload = store.load(loaded.request_id)
    assert reloaded.provider == "openai"
    assert cloud_payload["provider"] == "openai"
    assert reloaded.goal_outputs["inspect"]["validated"] is True


def test_terminal_checkpoint_is_not_resumed(tmp_path):
    store = AdaptiveExecutionCheckpointStore(tmp_path)
    state = _state("Finish this task", str(tmp_path))
    store.save(state, status="completed")
    assert store.find_resumable("Finish this task", [str(tmp_path)]) is None


def test_cancel_execution_propagates_to_context_token_and_stops_next_action():
    started = threading.Event()
    release = threading.Event()
    second_executed = threading.Event()

    def wait_action(_action, _context):
        started.set()
        assert release.wait(5)
        return {"ok": True, "result": "first"}

    def second_action(_action, _context):
        second_executed.set()
        return {"ok": True, "result": "second"}

    registry = ActionHandlerRegistry()
    registry.register(ActionHandler("test.wait", "test", execute_fn=wait_action))
    registry.register(ActionHandler("test.second", "test", execute_fn=second_action))
    engine = ActionExecutionEngine(registry)
    assert engine.get_execution_status("missing")["status"] == "unknown"
    context = ExecutionContext()
    report_holder = {}
    plan = {
        "plan_id": "cancel_plan",
        "actions": [
            {"id": "first", "type": "test.wait", "args": {}},
            {"id": "second", "type": "test.second", "args": {}, "depends_on": ["first"]},
        ],
    }

    worker = threading.Thread(
        target=lambda: report_holder.setdefault("report", engine.execute_plan(plan, context)),
        daemon=True,
    )
    worker.start()
    assert started.wait(5)
    execution_id = next(iter(engine._executions))
    assert engine.cancel_execution(execution_id, "test cancellation") is True
    assert context.cancellation_token.cancelled is True
    assert context.cancellation_token.reason == "test cancellation"
    assert engine.get_execution_status(execution_id)["status"] == "cancelling"
    release.set()
    worker.join(5)

    assert not worker.is_alive()
    assert not second_executed.is_set()
    assert report_holder["report"]["status"] == "cancelled"


def test_pipeline_lifecycle_events_share_action_execution_identity():
    observed = []

    def emit_pipeline_event(_action, context):
        publisher = context.service("_pipeline_event_publisher")
        assert callable(publisher)
        publisher(
            {
                "event": "dispatching",
                "execution_id": context.policy["execution_id"],
                "message": "Dispatching to maya.",
            }
        )
        return {"ok": True, "result": "done"}

    registry = ActionHandlerRegistry()
    registry.register(ActionHandler("test.pipeline", "test", execute_fn=emit_pipeline_event))
    engine = ActionExecutionEngine(registry)
    report = engine.execute_plan(
        {"plan_id": "telemetry_plan", "actions": [{"id": "dcc", "type": "test.pipeline", "args": {}}]},
        ExecutionContext(event_sink=lambda event: observed.append(event.to_dict())),
    )

    pipeline_events = [event for event in observed if event["event_type"] == "dcc_pipeline_dispatching"]
    assert report["status"] == "completed"
    assert len(pipeline_events) == 1
    assert pipeline_events[0]["execution_id"] == report["execution_id"]
    assert pipeline_events[0]["plan_id"] == "telemetry_plan"
