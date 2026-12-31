"""Offline capture of before/after reads must remain tied to one execution."""
import json
from types import SimpleNamespace

import pytest

from tech_connector.services import action_execution_engine as engine
from tech_connector.services.execution_diagnostics import capture_execution, replay_execution


@pytest.fixture
def run(tmp_path, monkeypatch):
    from tech_connector.models import constants
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    session = {"ok": True, "port": 7110, "pid": 321}
    scene = {"pitch": 0.1, "phase": 0.3}
    graph = {
        "goal": "Set pitch to 0.7 and leave phase unchanged",
        "host_session_snapshot": {"host": "houdini", "pid": 321},
        "dcc_session_ports": {"houdini": 7110},
        "actions": [{"id": "edit", "type": "execute_dcc", "args": {
            "host": "houdini", "operation": "node.set_parm",
            "params": {"node_path": "/obj/private_take", "parm_name": "pitch", "value": 0.7},
        }}],
    }
    calls = []
    def run(drift=False, submission_id=None):
        def send(action, context, **kwargs):
            calls.append(action["type"])
            args = action["args"]
            p = args["params"]
            writing = action["type"] == "execute_dcc"
            if writing:
                scene[p["parm_name"]] = p["value"]
                if drift:
                    scene["phase"] += 0.1
            return engine._synchronous_dcc_receipt(
                "houdini", args["operation"], {**p, "value": scene[p["parm_name"]]},
                mutating=writing, session_port=7110)
        monkeypatch.setattr(engine, "_handle_execute_dcc", send)
        context = engine.ExecutionContext(approved=True, policy={"submission_id": submission_id}, services={
            "host_mcp_facade_factory": lambda _: SimpleNamespace(sessions=lambda: {"sessions": [session]})})
        return engine.ActionExecutionEngine().execute_plan(graph, context)
    return run, calls


@pytest.mark.parametrize("drift", [True, False])
def test_replay_rechecks_protected_state(run, drift):
    invoke, calls = run
    with capture_execution(include_payloads=True) as trace:
        report = invoke(drift)
    expected = "discrepancy" if drift else "constraints_observed"
    assert report["outcome"]["request_evidence"] == expected
    prior = list(calls)
    replay = replay_execution(json.loads(json.dumps(trace)))
    assert replay["execution_id"] == report["execution_id"]
    assert replay["recorded"]["status"] == report["status"]
    assert replay["recorded"]["request_evidence"] == expected
    assert replay["request_evidence"] == expected
    assert replay["live_verified"] is False
    assert calls == prior


@pytest.mark.parametrize("change,expected", [
    ("missing", "observation_unavailable"), ("wrong_session", "observation_unavailable"),
    ("wrong_reader", "observation_unavailable"), ("drift", "discrepancy"),
    ("substitution", "fresh_observation_required"),
])
def test_replay_never_reuses_an_unrelated_observation(run, change, expected):
    invoke, calls = run
    with capture_execution(include_payloads=True) as trace:
        report = invoke()
    after = [event for event in trace["events"] if event["stage"] == "graph"
             and event["details"]["observation"] == "after"][-1]
    receipt = after["payload"]["receipts"]["observe"]
    replacements = {}
    if change == "missing":
        trace["events"].remove(after)
    elif change == "wrong_session":
        receipt["session_port"] += 1
    elif change == "wrong_reader":
        after["payload"]["actions"][0]["args"]["params"]["node_path"] += "_other"
    elif change == "drift":
        receipt["result"]["value"] = 0.9
    elif change == "substitution":
        replacements["edit"] = dict(report["results"]["edit"]["raw_result"], result={"value": 0.4})
    prior = list(calls)
    replay = replay_execution(trace, responses=replacements)
    assert replay["recorded"]["request_evidence"] == "constraints_observed"
    assert replay["request_evidence"] == expected
    assert calls == prior


def test_replay_requires_unambiguous_root_and_payload_opt_in(run):
    invoke, _ = run
    with capture_execution() as metadata:
        invoke()
    assert "private_take" not in json.dumps(metadata)
    assert not any("payload" in event for event in metadata["events"])
    with pytest.raises(ValueError):
        replay_execution(metadata)
    with capture_execution(include_payloads=True) as trace:
        first = invoke()
        second = invoke(drift=True)
    with pytest.raises(ValueError):
        replay_execution(trace)
    good = replay_execution(trace, execution_id=first["execution_id"])
    bad = replay_execution(trace, execution_id=second["execution_id"])
    assert good["request_evidence"] == "constraints_observed"
    assert bad["request_evidence"] == "discrepancy"
    assert not set(good["observation_ids"]).intersection(bad["observation_ids"])


def test_recorded_decision_includes_late_journal_failure(run, monkeypatch):
    from tech_connector.services.execution_journal import ExecutionJournal

    def interrupted(*args, **kwargs):
        raise OSError("Interrupted")

    monkeypatch.setattr(ExecutionJournal, "finish", interrupted)
    invoke, _ = run
    with capture_execution(include_payloads=True) as trace:
        report = invoke(submission_id="save")
    assert report["status"] == "partial_failure"
    replay = replay_execution(trace)
    assert replay["recorded"]["status"] == report["status"]
    assert replay["recorded"]["outcome"] == "reconciliation_required"
    assert replay["recorded"]["verified"] is False
    assert replay["request_evidence"] == "constraints_observed"
