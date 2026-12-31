"""Controller invariants with isolated local handlers and no inference or host sessions."""
from types import SimpleNamespace

import pytest

from tech_connector.services.action_execution_engine import (
    ActionExecutionEngine, ActionHandler, ActionHandlerRegistry, ExecutionContext,
    _handle_execute_unreal_python, _synchronous_dcc_receipt,
)
from tech_connector.services.execution_contracts import check_receipt
from tech_connector.services.execution_diagnostics import capture_execution, replay_execution


@pytest.mark.parametrize("payload", [{"errors":["missing cache"]}, {"exit_code":2}, {"traceback":"old job"}])
def test_observed_failure_is_data_only_on_reads(payload):
    result = _synchronous_dcc_receipt("host", "inspect", payload, mutating=False)
    assert check_receipt(result, mutating=False)["ok"]
    assert not _synchronous_dcc_receipt("host", "write", payload, mutating=True)["ok"]
    assert not _synchronous_dcc_receipt("host", "inspect", dict(payload, ok=False), mutating=False)["ok"]


@pytest.mark.parametrize("reply", [("false", 1), "accepted", {"ok":True, "status":"queued"},
                                   {"ok":True, "data":{"ok":False}}])
def test_script_transport_cannot_promote_contradictions(reply):
    bridge = SimpleNamespace(execute_python=lambda *a, **kw: reply)
    result = _handle_execute_unreal_python({"args":{"code":"value = 3"}},
        ExecutionContext(approved=True, services={"unreal_bridge":bridge}))
    assert not result["ok"] and result["requires_reconciliation"]


def test_replay_invalidates_children_and_does_not_repeat_effect(tmp_path, monkeypatch):
    from tech_connector.models import constants
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    calls = []
    registry = ActionHandlerRegistry()

    def execute(action, context):
        calls.append(action["id"])
        return {"ok":True, "result":{"key":9}}

    registry.register(ActionHandler("produce", "fixture", mutability="dcc_mutation", execute_fn=execute))
    registry.register(ActionHandler("observe", "fixture", execute_fn=execute))
    engine = ActionExecutionEngine(registry)
    context = ExecutionContext(approved=True, policy={"submission_id":"delivery"})
    graph = {"actions":[{"type":"produce", "id":"one", "args":{}},
                       {"type":"observe", "id":"two", "depends_on":["one"], "args":{"source":{"from_action":"one","result_path":"result.key"}},
                        "expected_outcomes":[{"path":"result.key","equals":9}]}]}
    with capture_execution(include_payloads=True) as trace:
        report = engine.execute_plan(graph, context)
    assert report["status"] == "completed", report["validation"]["errors"]
    assert report["outcome"]["state"] == "unverified"
    assert replay_execution(trace)["steps"]["two"]["state"] == "matched"
    changed = replay_execution(trace, responses={"one":{"ok":True,"result":{"key":11}}})
    assert changed["steps"]["two"]["state"] == "replacement_required"
    assert changed["live_verified"] is False
    assert engine.execute_plan(graph, context)["status"] == "blocked"
    assert calls == ["one", "two"]


@pytest.mark.parametrize("host", ["blender", "unreal", "maya", "houdini"])
def test_transport_cannot_override_reviewed_session(host):
    from tech_connector.services.action_execution_engine import _bind_session_ports
    context = ExecutionContext(policy={"dcc_session_ports": {host:7101}})
    graph = {"actions":[{"type":"query_dcc","args":{"host":host,"session_port":"7101"}}]}
    _bind_session_ports(graph, context)
    with pytest.raises(ValueError, match="Conflicting"):
        _bind_session_ports(graph, context, {host:7102})
    assert graph["dcc_session_ports"] == {host:7101}


@pytest.mark.parametrize("value", ['{"steps":[]}', '{"steps":[', '{"steps":[]} extra'])
def test_length_stop_never_authorizes_a_variable_workflow(value):
    from tech_connector.services.local_decoder_service import validate_structured_reply, LocalTruncatedReplyError
    schema = {"type":"object","properties":{"steps":{"type":"array"}},"required":["steps"],"additionalProperties":False}
    with pytest.raises(LocalTruncatedReplyError):
        validate_structured_reply(value, schema, provider="offline", reason="length")


@pytest.mark.parametrize("bad", [
    {"preview_only": True}, {"status": "skipped"}, {"requires_confirmation": True},
    {"status": "queued"}, {"mutations_executed": False}, {"ok": "false"}, {"exit_code": 2},
    {"mutations_executed": "false"}, "queued", "false", '{"status":"pending"}',
    '{"ok":true,"python_result":{"status":"failed"}}',
])
def test_nested_host_failures_cannot_advance_a_write_through_any_entry_point(bad):
    from tech_connector.game_engine.integration.pipeline_operation_runtime_service import _unwrap
    from tech_connector.services.host_mcp_facade_service import HostMcpFacade

    reply = {"ok": True, "result": {"status": "completed"}, "data": {"structuredContent": {"result": bad}}}
    checked = check_receipt(reply, mutating=True)
    assert not checked["ok"] and checked["requires_reconciliation"] and not checked["retryable"]
    assert not HostMcpFacade._normalize_response(reply, mutating=True)[0]
    assert not _synchronous_dcc_receipt("host", "write", reply)["ok"]
    with pytest.raises(RuntimeError):
        _unwrap(reply, mutating=True)


def test_reading_a_job_state_and_saving_a_file_named_pending_are_valid():
    from tech_connector.game_engine.integration.pipeline_operation_runtime_service import _unwrap

    assert check_receipt({"ok": True, "result": "queued"}, mutating=False)["ok"]
    assert check_receipt({"ok": True, "result": {"path": "pending"}}, mutating=True)["ok"]
    with pytest.raises(RuntimeError):
        _unwrap((True, "queued"), mutating=True)


def test_receipt_depth_is_independent_of_legitimate_wrapper_count():
    from tech_connector.game_engine.integration.pipeline_operation_runtime_service import _unwrap
    from tech_connector.services.host_mcp_facade_service import HostMcpFacade

    leaf = {"path": "saved"}
    reply = leaf
    for _ in range(14):
        reply = {"result": reply}
    assert _unwrap((True, reply), mutating=True) == leaf
    assert HostMcpFacade._normalize_response(reply, mutating=True)[0]
    leaf["data"] = reply
    assert not HostMcpFacade._normalize_response(reply, mutating=True)[0]
    with pytest.raises(RuntimeError):
        _unwrap(("false", {"ok": True}))


def test_timeline_failure_after_writing_keeps_the_receipt(tmp_path, monkeypatch):
    from tech_connector.services.capability_platform import CapabilityPlatform, CapabilitySpec

    platform = CapabilityPlatform(tmp_path)
    platform.registry.upsert(CapabilitySpec(id="file.write", name="Save text", effects=("project_write",)))
    calls = []
    platform.bind("file.write", lambda: calls.append(1) or {"ok": True, "undo_token": "restore"})

    def fail_log(event):
        raise OSError("no space")
    monkeypatch.setattr(platform.timeline, "append", fail_log)
    result = platform.execute({"steps": [{"id": "save", "capability_id": "file.write"}]}, approval_granted=True)
    assert result.status == "completed" and result.timeline_warning and calls == [1]
    assert result.undo[0]["token"] == "restore"


@pytest.mark.parametrize("malformed", ["false", "true", 1])
def test_no_implicit_approval_across_application_boundaries(malformed, monkeypatch, tmp_path):
    from tech_connector import api
    from tech_connector.services.application_command_service import ApplicationCommandService
    from tech_connector.services.adaptive.reliability_control import recommend_model_route
    from tech_connector.services.external_asset_acquisition_service import download_asset_candidate

    state = SimpleNamespace(artifacts={"reliability": {"next_decision": {"should_escalate": True}}})
    route = recommend_model_route(state, selected_model="ollama:local", settings={
        "allow_cloud_fallback": True, "cloud_fallback_approved": malformed,
    })
    assert route["requires_approval"] and not route["approved"]
    command = SimpleNamespace(_maintenance_response=lambda *args, **kw: kw)
    response = ApplicationCommandService.execute(command, "maintenance_research_incident", {"approved": malformed})
    assert response["approved"] is False
    assert download_asset_candidate({}, tmp_path, approved=malformed)["requires_approval"]
    dummy = SimpleNamespace(execute_tool=lambda *args, **kw: kw)
    monkeypatch.setattr(api, "_reasoning_api_from_kwargs", lambda _: SimpleNamespace(reasoning=dummy))
    assert api.execute_runtime_tool("example", approved=malformed)["approved"] is False


@pytest.mark.parametrize("printed", [
    '{"ok": true, "value": 23}',
    '"{\\"success\\": true, \\"value\\": 23}"',
])
def test_printed_operation_receipt_is_not_a_second_empty_write(printed):
    from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge
    from tech_connector.game_engine.integration.pipeline_operation_runtime_service import _unwrap

    runner = {"ok": True, "stdout": printed, "result": None, "stderr": ""}
    reply = UnrealBridge()._normalize_execute_python_response(
        {"ok": True, "request_id": "job", "operation": "execute_python", "data": [True, runner]})
    assert reply["python_runner"]["result"] is None
    assert "python_result" not in reply
    assert _synchronous_dcc_receipt("unreal", "write", reply)["ok"]
    assert check_receipt(reply, mutating=True)["ok"]
    assert _unwrap(reply, mutating=True)["value"] == 23


@pytest.mark.parametrize("printed,returned,ran", [
    ("", None, True), ("unrelated log", None, True), ("42", None, True),
    ('{"value": 19}', None, True), ('{"ok":true,"status":"queued"}', None, True),
    ('{"ok":true,"result":null}', None, True), ('{"ok":true}', False, True),
    ('{"ok":true}', {"ok": False}, True), ('{"ok":true}', None, "false"),
    ('{"ok":false}', {"ok": True}, True), ('{"ok":true,"dry_run":true}', None, True),
])
def test_printed_logs_and_contradictory_channels_cannot_clear_a_mutation(printed, returned, ran):
    from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge

    runner = {"ok": ran, "stdout": printed, "result": returned}
    reply = UnrealBridge()._normalize_execute_python_response({"ok": True, "data": runner})
    assert not _synchronous_dcc_receipt("unreal", "write", reply)["ok"]
    assert not check_receipt(reply, mutating=True)["ok"]
