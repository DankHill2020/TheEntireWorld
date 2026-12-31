"""Verify observations through the shared planning and execution boundaries."""
import contextlib
import io
import json
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest

from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments
from tech_connector.services.action_execution_engine import ActionExecutionEngine, ExecutionContext, _handle_execute_dcc
from tech_connector.services.dcc.native_api_catalog_service import (
    native_transaction_source, parse_native_transaction_output, validate_native_transaction,
)
from tech_connector.services.prompt.prompt_execution_context_service import _is_verified_dcc_capability


EDIT = {"id": "edit", "action": "set", "path": "unreal", "member": "folder", "value": "Set"}
READ = {"id": "read", "action": "get", "path": "unreal", "member": "folder"}
EXPECT = {"op": "equals", "value": "Set"}
CHECK = {"action": "check", "value": {"$ref": "read"}, "expect": EXPECT}
OP = "native_api.transaction"


def native_action(steps):
    return {"id": "change", "type": "execute_dcc",
            "args": {"host": "unreal", "operation": OP, "params": {"steps": steps}}}


@pytest.mark.parametrize("steps, valid", [
    ([EDIT, {**CHECK, "value": "Set"}], False),
    ([READ, EDIT, CHECK], False),
    ([EDIT, {**CHECK, "value": {"$ref": "edit"}}], False),
    ([EDIT, READ, {**CHECK, "expect": {"op": "equals", "value": {"$ref": "read"}}}], False),
    ([EDIT, {**READ, "expect": EXPECT}], True),
    ([EDIT, READ, CHECK], True),
    ([{**READ, "expect": EXPECT}], True),
])
def test_high_level_native_checks_require_a_fresh_host_observation(steps, valid):
    action = native_action(steps)
    params = action["args"]["params"]
    evidence = [{"source": "live_native_api", "metadata": {"host": "unreal", "session_port": 9876},
                 "value": {"ok": True, "native_api": {"path": "unreal"}}}]
    assert _is_verified_dcc_capability({"host": "unreal"}, OP, params, context_candidates=evidence) is valid
    assert (not validate_dcc_operation_arguments("unreal", OP, params)) is valid
    assert ActionExecutionEngine().validate_plan({"actions": [action]})["valid"] is valid
    assert _handle_execute_dcc(action, ExecutionContext(dry_run=True))["ok"] is valid


def test_low_level_literal_assertion_does_not_confirm_a_no_op(monkeypatch):
    class NoOpHost(ModuleType):
        @property
        def folder(self):
            return "Old"

        @folder.setter
        def folder(self, value):
            pass

    host = NoOpHost("unreal")
    monkeypatch.setitem(sys.modules, "unreal", host)
    steps = validate_native_transaction("unreal", [EDIT, {**CHECK, "value": "Set"}])
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        exec(native_transaction_source({"steps": steps}), {})
    result = parse_native_transaction_output(output.getvalue())
    assert host.folder == "Old"
    assert result["status"] == "executed_unverified"


@pytest.mark.parametrize("receipt", [
    {"ok": True, "status": "completed"},
    {"ok": False, "status": "unverified", "error": "Timed out after writing"},
    {"ok": False, "status": "failed", "error": "Interrupted", "recovery": {"status": "incomplete"}},
])
def test_missing_native_evidence_blocks_replay_even_with_a_repair_provider(receipt):
    run = Mock(return_value=receipt)
    repair = Mock(return_value={"ok": True})
    context = ExecutionContext(approved=True, services={
        "host_mcp_facade_factory": lambda _: SimpleNamespace(run_native_transaction=run),
        "execution_repair": SimpleNamespace(repair_action=repair),
    })
    action = native_action([EDIT, READ, CHECK])
    outcome = ActionExecutionEngine().execute_action(action, context)
    assert not outcome["ok"] and not outcome["retryable"]
    assert outcome["failure_category"] == "unverified_mutation"
    assert outcome["raw_result"]["requires_reconciliation"]
    assert run.call_count == 1 and not repair.called


def test_fresh_native_observation_is_recorded_in_execution_evidence(monkeypatch):
    host = ModuleType("unreal")
    host.folder = "Old"
    monkeypatch.setitem(sys.modules, "unreal", host)

    def run(steps, **kwargs):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            exec(native_transaction_source({"steps": steps}), {})
        receipt = parse_native_transaction_output(output.getvalue())
        return {"ok": receipt["ok"], "status": receipt["status"], "result": receipt}

    context = ExecutionContext(approved=True, services={
        "host_mcp_facade_factory": lambda _: SimpleNamespace(run_native_transaction=run)})
    outcome = ActionExecutionEngine().execute_action(native_action([EDIT, READ, CHECK]), context)
    assert host.folder == "Set" and outcome["ok"]
    assert outcome["validation_results"][0]["observed"] == "Set"


@pytest.mark.parametrize("failure", [
    {"success": False}, {"status": "partial_failure"}, {"status": "outcome_unknown"},
    {"ok": True, "status": "partial_failure"},
])
def test_failed_native_call_stops_before_a_later_check(monkeypatch, failure):
    from tech_connector.services.action_execution_engine import _infer_action_success
    host = ModuleType("unreal")
    host.update = lambda: json.dumps(failure)
    host.folder = "Set"
    monkeypatch.setitem(sys.modules, "unreal", host)
    steps = validate_native_transaction("unreal", [
        {"action": "call", "path": "unreal.update"}, {**READ, "expect": EXPECT}])
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        exec(native_transaction_source({"steps": steps}), {})
    result = parse_native_transaction_output(output.getvalue())
    assert result["status"] == "failed" and result["failed_step"]["step"] == 1
    assert not _infer_action_success(failure)


@pytest.mark.parametrize("op", ["equals", "approx"])
def test_native_boolean_is_not_a_number(monkeypatch, op):
    host = ModuleType("unreal")
    host.visible = True
    monkeypatch.setitem(sys.modules, "unreal", host)
    steps = validate_native_transaction("unreal", [
        {**READ, "member": "visible", "expect": {"op": op, "value": 1}}])
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        exec(native_transaction_source({"steps": steps}), {})
    assert parse_native_transaction_output(output.getvalue())["status"] == "failed"


@pytest.mark.parametrize("failure", ["partial", "timeout", "large"])
def test_continue_after_partial_edit_preserves_completed_and_uncertain_targets(tmp_path, monkeypatch, failure):
    from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge
    from tech_connector.services.development_project_service import DevelopmentProjectService

    service = DevelopmentProjectService(tmp_path)
    service._save({"id": "dev_probe", "title": "Set", "host": "unreal", "host_sessions": {},
                   "requirements": [], "assumptions": [], "revision": 1, "stages": [{
                       "id": "props", "host": "unreal", "status": "pending", "attempts": 0, "receipts": [],
                       "title": "Props", "objective": "Organize props", "depends_on": [], "areas": ["levels"],
                       "requirement_ids": [], "checks": [{"id": "folder", "description": "Inspect folder"}]}]})

    def action(name, operation, params, after=None, **kwargs):
        return {"id": name, "type": "query_dcc" if kwargs else "execute_dcc",
                "args": {"host": "unreal", "operation": operation, "params": params},
                "depends_on": [after] if after else [], **kwargs}

    graph = service.bind_graph("dev_probe", "props", {"dcc_session_ports": {"unreal": 9876}, "actions": [
        action("place", "level.place_mesh_actors", {"mesh": "Cube", "actors": [{"label": "BoxA", "location": [0, 0, 0]}]}),
        action("organize", "level.organize_actors", {"actor_specs": [{"query": "BoxA", "folder": "Set"}],
                                                     "save": False}, "place"),
        action("read", "level.inspect_actor", {"query": "BoxA"}, "organize", development_check_ids=["folder"],
               expected_outcomes=[{"path": "result.matches.0.folder_path", "equals": "Set"}]),
    ]})
    calls = []
    mismatch = {"field": "folder_path", "actual": "Old", "expected": "Set", "actor_path": "/Map/BoxA"}

    def send(self, code, **kwargs):
        calls.append(code)
        if len(calls) == 1:
            return {"ok": True, "result": {"ok": True, "actors": [{"label": "BoxA", "path": "/Map/BoxA"}]}}
        if failure == "timeout":
            raise TimeoutError("Reply timed out after dispatch")
        return {"ok": True, "result": {"ok": False, "error": "Folder mismatch",
                                        "mismatches": [mismatch] * (500 if failure == "large" else 1)}}

    monkeypatch.setattr(UnrealBridge, "execute_python", send)
    monkeypatch.setattr(UnrealBridge, "find_ports", lambda *a, **kw: pytest.fail("No live session discovery"))
    engine = ActionExecutionEngine()
    repair = Mock(return_value={"ok": True})
    report = engine.execute_plan(graph, ExecutionContext(approved=True, project_root=str(tmp_path),
        services={"execution_repair": SimpleNamespace(repair_action=repair)}))
    assert report["status"] == "partial_failure" and len(calls) == 2 and not repair.called
    continuation = report["continuation"]
    assert continuation["completed_actions"] == ["place"]
    assert continuation["failed_actions"] == ["organize"]
    assert continuation["skipped_actions"] == ["read"] and continuation["requires_reconciliation"]
    assert "/Map/BoxA" in json.dumps(continuation["details"]["place"])
    assert continuation["details"]["organize"]["approved_targets"]["actor_specs"][0]["folder"] == "Set"
    part = DevelopmentProjectService(tmp_path).next_part("dev_probe")
    assert part["stage"]["status"] == "blocked"
    assert "/Map/BoxA" in part["prompt"] and "organize" in part["prompt"]
    assert len(json.dumps(part["stage"]["receipts"][-1])) < 16000
    if failure == "timeout":
        assert "Reply timed out after dispatch" in part["prompt"]
    elif failure == "large":
        assert continuation["evidence_bounded"] and report["execution_id"] in part["prompt"]
        raw = engine.get_execution_report(report["execution_id"])["results"]["organize"]["raw_result"]
        assert len(raw["failure_payload"]["mismatches"]) == 500
    else:
        assert "Old" in part["prompt"]
