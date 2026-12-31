"""Deadline adaptation regressions for local slow-worker profiles."""
from types import SimpleNamespace
import json

import pytest

from tech_connector.services import llama_cpp_service as cpp
from tech_connector.services import llm_router_service as router
from tech_connector.services.prompt import behavior_probe_service as probes
from tech_connector.services.prompt import freeform_behavior_service as freeform
from tech_connector.services.prompt import planning_budget as budget
from tech_connector.services.prompt import prompt_execution_context_service as planner


def test_freeform_local_call_uses_measured_rate_inside_deadline(monkeypatch):
    timeouts = []
    monkeypatch.setattr(router, "generate_llm_response",
                        lambda **kwargs: timeouts.append(kwargs["timeout"]) or "ok")
    monkeypatch.setattr(cpp, "_last_rates", ("unit", 40.0, 2.0))
    schema = {"type": "object"}

    assert freeform._local("llamacpp:unit", "system", {"x": 1}, schema=schema) == "ok"
    assert timeouts == [90]

    with budget.planning_budget(300):
        assert freeform._local("llamacpp:unit", "system", {"x": 1}, schema=schema) == "ok"
        assert timeouts[-1] > 90 and timeouts[-1] <= 300

    with budget.planning_budget(130):
        assert freeform._local("llamacpp:unit", "system", {"x": 1}) == "ok"
        assert 125 <= timeouts[-1] <= 130

    with budget.planning_budget(300):
        assert freeform._local("ollama:unit", "system", {"x": 1}) == "ok"
        assert timeouts[-1] == 90


def test_behavior_probe_timeout_uses_measured_rate_inside_deadline(monkeypatch):
    monkeypatch.setattr(planner, "_planning_model", lambda settings: "llamacpp:unit")
    monkeypatch.setattr(cpp, "_last_rates", ("unit", 40.0, 2.0))
    timeouts = []

    def generate(system, packet, **kwargs):
        timeouts.append(kwargs["timeout"])
        return {"expression": "x"}

    rows = [{"inputs": {"x": 1}, "expected": 1}]
    with budget.planning_budget(300):
        result = probes.probe_behavior("Return the input.", ["x"], "value", rows, {},
                                       attempts=1, generate=generate)
    assert result["status"] == "examples_passed"
    assert timeouts and 45 < timeouts[0] <= 300

    timeouts.clear()
    result = probes.probe_behavior("Return the input.", ["x"], "value", rows, {},
                                   attempts=1, generate=generate)
    assert result["status"] == "examples_passed"
    assert timeouts == [45]


SOURCE = "def offset(x: int, delta: int) -> int:\n    return 0\n"
REQUEST = ("Revise offset. Take two integers. Add the delta to x. Accept negative deltas. "
           "Allow a zero result. Return an integer.")


def _probe_reply(packet):
    return json.dumps({"rules": dict.fromkeys(packet["requirements"], "="), "probes": [
        dict(clause="c4", example="offset(5941, -41)", expected="5900"),
        dict(clause="c5", example="offset(9301, -9301)", expected="0"),
    ]})


def _writer(body):
    return json.dumps({"action": "propose_changes", "changes": [
        dict(action="replace_symbol", target_symbol="offset", path="tool.py", new_content=body)
    ]})


def test_focused_edit_honors_total_budget_and_slow_rate_timeouts(tmp_path, monkeypatch):
    from tech_connector.services import project_edit_tool_loop_service as loop

    route = SimpleNamespace(provider="llamacpp", model="unit", cloud_active=False)
    monkeypatch.setattr(loop, "current_model_provider_route", lambda: route)
    monkeypatch.setattr(cpp, "_last_rates", ("unit", 40.0, 2.0))
    (tmp_path / "tool.py").write_text(SOURCE, encoding="utf8")
    flow = SimpleNamespace(
        user_prompt=REQUEST, root=tmp_path, selected_model="llamacpp:unit", implementation_plan={},
        manifest=[{"path": "tool.py"}], dry_run=True, approval_id="a", approved_plan_id="a",
        settings={"experimental_focused_tool_loop": True, "llamacpp_max_num_ctx": 4096,
                  "dcc_planning_total_timeout_seconds": 300},
        timings=[], status_callback=None, timeout=92, focused_tool_loop_diagnostics=[])
    start = 1000.0
    clock = [start]
    monkeypatch.setattr(budget, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    calls = []

    def generate(model, prompt, **kwargs):
        calls.append({"at": clock[0] - start, "timeout": kwargs["timeout"]})
        clock[0] += 160
        packet = json.loads(prompt)
        if "requirements" in packet:
            return _probe_reply(packet)
        if len(calls) == 2:
            return _writer("def offset(x: int) -> int:\n    return x\n")
        return _writer(SOURCE.replace("return 0", "return x + delta"))

    monkeypatch.setattr(loop, "generate_llm_response", generate)
    assert loop.try_focused_edit(flow) is None
    assert budget.seconds_left() is None
    assert len(calls) == 2
    assert calls[0]["at"] == 0 and 92 < calls[0]["timeout"] <= 300
    assert calls[1]["at"] < 300 and calls[1]["timeout"] <= 140
    assert all(call["at"] < 300 for call in calls)
    assert any("TimeoutError" in item for item in flow.focused_tool_loop_diagnostics)
    assert (tmp_path / "tool.py").read_text(encoding="utf8") == SOURCE

def test_optional_contract_work_is_skipped_before_dispatch_on_measured_slow_worker(monkeypatch):
    from tech_connector.services.prompt import behavior_contract_checks as contracts
    monkeypatch.setattr(cpp, "_last_rates", None)
    monkeypatch.setattr(cpp, "_load_measured_rates", lambda alias: None)
    assert budget.optional_call_fits(system="s", prompt="p", tokens=1100,
                                     local_alias="unit") is True

    with budget.planning_budget(300):
        # Even the optimistic fallback cannot fit this optional call in its share.
        assert budget.optional_call_fits(system="s" * 1000, prompt="p" * 1000,
                                         tokens=1100, local_alias="unit") is False
        cpp._last_rates = ("unit", 40.0, 0.5)
        calls = []
        with pytest.raises(RuntimeError, match="Skipped optional contract inference"):
            contracts.derive("Invert visible (boolean).", {"c1": "invert"}, "llamacpp:unit",
                             lambda *args, **kwargs: calls.append(args), optional=True)
        assert calls == []


def test_optional_behavior_work_still_runs_without_measured_slow_rates(monkeypatch):
    monkeypatch.setattr(cpp, "_last_rates", None)
    monkeypatch.setattr(cpp, "_load_measured_rates", lambda alias: None)
    system, prompt = "s" * 1000, "p" * 1000
    with budget.planning_budget(300):
        assert budget.optional_call_fits(system=system, prompt=prompt, tokens=400,
                                         local_alias="unit") is True
        assert budget.optional_call_fits(system=system, prompt=prompt, tokens=720,
                                         local_alias="unit") is True
        assert budget.optional_call_fits(system=system, prompt=prompt, tokens=1100,
                                         local_alias="unit") is False
        assert budget.optional_call_fits(system=system, prompt=prompt, tokens=1100,
                                         local_alias=None) is True


def test_measured_worker_rates_persist_only_for_the_same_managed_worker(tmp_path, monkeypatch):
    monkeypatch.setattr(cpp, "_last_rates", None)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    worker = tmp_path / "TechConnector" / "LocalModels" / "unit" / "worker.json"
    worker.parent.mkdir(parents=True)
    worker.write_text(json.dumps({"id": 45364, "start": "first"}), encoding="utf8")
    cpp._save_measured_rates("unit", 31.0, 2.5)
    monkeypatch.setattr(cpp, "_last_rates", None)
    assert cpp.verification_timeout("unit", "", "u" * 300, 100) == 62
    worker.write_text(json.dumps({"id": 45364, "start": "second"}), encoding="utf8")
    monkeypatch.setattr(cpp, "_last_rates", None)
    assert cpp.verification_timeout("unit", "", "u" * 300, 100) == 45


def test_cold_and_restarted_managed_planning_preserve_deadline(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(cpp, "_last_rates", None)
    monkeypatch.setattr(cpp, "_last_worker", None)
    worker = tmp_path / "TechConnector" / "LocalModels" / "split" / "worker.json"
    worker.parent.mkdir(parents=True)
    worker.write_text(json.dumps({"id": 1, "start": "a"}), encoding="utf8")

    def allocate(**overrides):
        args = dict(local_alias="split", system="", prompt="u" * 300, tokens=640, remaining=900)
        return budget.proposal_timeout(120, **{**args, **overrides})

    assert allocate() == 900
    assert allocate(explicit=40) == 40
    assert allocate(remaining=None) == 120
    cpp._save_measured_rates("split", 50.0, 2.0)
    assert allocate() == 397
    assert cpp.verification_timeout("split", "", "u" * 300, 640) == 300
    assert allocate(remaining=90) == 90
    worker.write_text(json.dumps({"id": 1, "start": "b"}), encoding="utf8")
    assert allocate() == 900
    with budget.planning_budget(95):
        assert 93 <= allocate() <= 95


def test_contract_decoder_offers_direct_result_before_arithmetic():
    from tech_connector.services.prompt.behavior_contract_checks import prediction_schema
    output = {"anyOf": [{"type": "number"}, {"type": "boolean"}, {"type": "string", "maxLength": 80},
                        {"type": "null"}]}
    schema = prediction_schema("arguments", "result", {"type": "array"}, output, decode=True)
    first = schema["oneOf"][0]
    assert first["required"] == ["arguments", "result"]
    assert {"type": "boolean"} in first["properties"]["result"]["anyOf"]
    assert schema["oneOf"][1]["required"] == ["arguments", "calculation"]


def test_optional_contract_decoder_uses_direct_results_only():
    from tech_connector.services.prompt.behavior_contract_checks import derive
    seen = {}

    def generate(model, system, packet, *, schema):
        seen["schema"] = schema
        return {"rules": {"c1": "invert"}, "inputs": ["x"], "returns": "boolean",
                "checks": [{"arguments": [False], "result": True},
                           {"arguments": [True], "result": False},
                           {"arguments": [0], "result": True}]}

    contract = derive("Invert visible.", {"c1": "invert"}, "local", generate, optional=True)
    item = seen["schema"]["properties"]["checks"]["items"]
    assert [row["required"][1] for row in item["oneOf"]] == ["result", "literal_text"]
    result_branch = item["oneOf"][0]["properties"]["result"]["anyOf"]
    assert {"type": "number"} in result_branch and {"type": "boolean"} in result_branch
    assert contract["checks"][0]["value"] is True
