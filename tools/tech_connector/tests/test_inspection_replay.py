"""A failed observation can justify a replay only if it measured the approved change."""
import pytest

from tech_connector.services import action_execution_engine as engine
from tech_connector.services.execution_progress import execution_progress, outcome_summary


def _wall_plan():
    from reasoning_runtime.engine.request_context import RequestContext
    from tech_connector.engine.providers import ActionGraphProvider
    from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls
    plan = _normalise_idempotent_dcc_calls({"function_calls": [
        {"action_type": "execute_dcc", "arguments": {
            "host": "blender", "operation": "modeling.create_procedural_wall",
            "params": {"name": "Partition", "height": 4}}}]})
    return ActionGraphProvider()._plan_from_route_decision(
        RequestContext(text="Build wall"), {"execution_context": {"planning_result": plan}})


def _run(monkeypatch, defect):
    graph = _wall_plan()
    calls = []
    if defect == "unrelated":
        graph["actions"][1]["expected_outcomes"].append({"path": "result.visible", "equals": True})

    def dispatch(action, context, **kwargs):
        calls.append(action["type"])
        args = action["args"]
        if action["type"] == "execute_dcc":
            return engine._synchronous_dcc_receipt(args["host"], args["operation"], {"ok": True})
        observed = {"object": "Partition", "controls": {"height": 4}, "material_style_matches": True,
                    "visible": True}
        raw = engine._synchronous_dcc_receipt(args["host"], args["operation"], observed, mutating=False)
        if len(calls) == 2:
            if defect == "missing":
                observed["controls"].clear()
            elif defect == "bad_type":
                observed["controls"]["height"] = False
            elif defect == "unknown_identity":
                observed.pop("object")
                observed["controls"]["height"] = 2
            elif defect == "unrelated":
                observed["visible"] = False
            elif defect == "host_outcome":
                raw["validation_results"] = [{"type": "outcome", "passed": False}]
            elif defect == "other_params":
                raw["params"] = {"name": "Another"}
            elif defect == "preview":
                raw["preview_only"] = True
            elif defect == "nested_preview":
                observed.update(ok=True, preview_only=True)
            elif defect == "other_object":
                observed["object"] = "Another"
            elif defect:
                observed["controls"]["height"] = 2
                if defect == "wrong_host":
                    raw["host"] = "maya"
        return raw

    monkeypatch.setattr(engine, "_handle_execute_dcc", dispatch)
    monkeypatch.setattr(engine.ActionExecutionEngine, "_pipeline_preflight", lambda *a, **kw: {"ready": True})
    report = engine.ActionExecutionEngine().execute_plan(graph, engine.ExecutionContext(approved=True))
    return calls, report


@pytest.mark.parametrize("defect", ["missing", "host_outcome", "unrelated", "wrong_host",
                                    "other_params", "other_object", "preview", "nested_preview",
                                    "bad_type", "unknown_identity"])
def test_no_write_on_untrustworthy_or_unrelated_observation(monkeypatch, defect):
    calls, report = _run(monkeypatch, defect)
    assert calls == ["execute_dcc", "query_dcc"]
    assert report["status"] != "completed"
    assert report["outcome"]["state"] != "checks_passed"


@pytest.mark.parametrize("defect", [None, "mismatch"])
def test_controller_observation_of_approved_property_can_trigger_repair(monkeypatch, defect):
    calls, report = _run(monkeypatch, defect)
    assert calls == ["execute_dcc", "query_dcc"] * (2 if defect else 1)
    assert report["status"] == "completed"


@pytest.mark.parametrize("field", ["params", "object", "preview_only"])
def test_saved_evidence_must_still_refer_to_the_approved_target(monkeypatch, field):
    graph = _wall_plan()
    _, report = _run(monkeypatch, None)
    results = report["results"]
    statuses = report["action_statuses"]

    def state():
        progress = execution_progress(graph, results, statuses)
        return outcome_summary(graph, "completed", progress)["state"]

    assert state() == "checks_passed"
    raw = results[graph["actions"][1]["id"]]["raw_result"]
    if field == "object":
        raw["result"]["object"] = "Another"
    elif field == "params":
        raw["params"] = {"name": "Another"}
    else:
        raw["preview_only"] = True
    assert state() == "unverified"


def test_protected_state_cannot_be_verified_on_the_wrong_target():
    from tech_connector.services.request_postconditions import observe

    path = "/Game/Test/M_Foam"
    data = {"asset_path": path, "parameter_defaults": {"Metallic": 0.2}}
    query = {"host": "unreal", "operation": "material.inspect", "params": {"asset_path": path}}
    checks = [{"write": "surface", "reader": query, "expected": {}, "preserve": {},
               "protected_paths": ["result.parameter_defaults.Metallic"]}]

    class Reader:
        def execute_plan(self, probe, context):
            raw = engine._synchronous_dcc_receipt("unreal", "material.inspect", data, mutating=False)
            result = {"ok": True, "action_id": "observe", "action_type": "query_dcc", "raw_result": raw}
            return {"status": "completed", "results": {"observe": result}}

    args = Reader(), {}, engine.ExecutionContext(), checks
    baseline = observe(*args)
    assert observe(*args, baseline) == baseline
    data["asset_path"] = "/Game/Test/M_Stone"
    with pytest.raises(ValueError, match="Independent state inspection failed"):
        observe(*args, baseline)
