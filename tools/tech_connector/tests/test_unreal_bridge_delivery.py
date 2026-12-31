"""Offline transport faults at the actual Unreal MCP and action boundaries."""
import io
import json
from unittest.mock import Mock
from urllib.error import HTTPError

import pytest

from tech_connector.bridges.unreal import unreal_bridge
from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
from tech_connector.game_engine.integration.pipeline_operation_runtime_service import _raise_for_failed_result
from tech_connector.services.action_execution_engine import ActionExecutionEngine, ExecutionContext
from tech_connector.services.host_mcp_facade_service import HostMcpFacade, MUTATION_ENV


@pytest.fixture
def transport(monkeypatch):
    send = Mock(side_effect=TimeoutError())
    monkeypatch.setattr(unreal_bridge.urllib.request, "urlopen", send)
    monkeypatch.setattr(unreal_bridge, "bridge_session_token", lambda _: "offline")
    monkeypatch.setattr(unreal_bridge.UnrealBridge, "DEFAULT_RETRY_DELAY", 0)
    # Session identity is checked on the pinned endpoint before the
    # transport failure being exercised. No discovery or health HTTP retry.
    monkeypatch.setattr(unreal_bridge.UnrealBridge, "session_info",
                        lambda self, port: {"ok": port == 9876, "port": port})
    monkeypatch.setattr(unreal_bridge.UnrealBridge, "find_ports", lambda *a, **kw: [9876])
    monkeypatch.setattr(unreal_bridge.UnrealBridge, "_log_request", lambda *a: None)
    facade = HostMcpFacade("unreal", bridge=unreal_bridge.UnrealBridge(), environment={MUTATION_ENV: "1"})
    assert facade.select_session(9876)["ok"]
    return facade, send


ORGANIZE = {"actor_specs": [{"query": "BoxA", "folder": "Set"}], "save": False}


@pytest.mark.parametrize("operation, params", [
    ("level.organize_actors", ORGANIZE),
    ("level.place_mesh_actors", {"mesh": "Cube", "actors": [{"label": "BoxA", "location": [1, 2, 3]}]}),
])
def test_lost_write_preserves_timeout_and_is_not_posted_twice(transport, operation, params):
    facade, send = transport
    receipt = facade.run_operation(operation, params, approved=True, timeout=0.01)
    assert send.call_count == 1
    request = send.call_args.args[0]
    assert request.get_method() == "POST"
    assert receipt["status"] == "outcome_unknown" and not receipt["ok"]
    assert receipt["requires_reconciliation"] and not receipt["retryable"]
    assert receipt["error"] == "Timed out after 0.01s"
    assert receipt["failure_payload"]["request_id"] == json.loads(request.data)["request_id"]
    assert receipt["failure_payload"]["attempts"] == 1


def test_registered_writes_never_infer_retry_safety_from_function_names():
    writes = [op for op in dcc_operation_registry("unreal").values() if op.mutates_project]
    assert writes
    assert not [op.key for op in writes if unreal_bridge.UnrealBridge._is_safe_retry(op.function, "mcp")]


@pytest.mark.parametrize("target, retry_safe", [
    ("unreal_tools.level.organize_actors", True),
    ("custom_tools.level.place_fixtures", None),
])
def test_write_or_unclassified_call_cannot_replay_by_accident(transport, target, retry_safe):
    _, send = transport
    result = unreal_bridge.UnrealBridge().safe_call(target, retry_safe=retry_safe)
    assert not result["ok"] and result["attempts"] == send.call_count == 1


def test_registered_read_can_retry_after_timeout(transport):
    facade, send = transport
    send.side_effect = [TimeoutError(), io.BytesIO(b'{"actor_count":3}')]
    receipt = facade.run_operation("level.scan_loaded")
    assert send.call_count == 2 and receipt["ok"]
    assert receipt["result"] == {"actor_count": 3}


def test_inflight_write_after_server_deadline_needs_inspection(transport):
    facade, send = transport
    data = {"status": "execution_continues_in_unreal", "error": "Unreal request exceeded 30.0 seconds."}
    send.side_effect = HTTPError("http://localhost", 504, "Timeout", {}, io.BytesIO(json.dumps(data).encode()))
    receipt = facade.run_operation("level.organize_actors", ORGANIZE, approved=True)
    assert send.call_count == 1
    assert receipt["status"] == "outcome_unknown"
    assert receipt["requires_reconciliation"] and not receipt["retryable"]
    assert receipt["failure_payload"] == data


@pytest.mark.parametrize("body", [
    {"ok": False, "error": "Rejected"},
    {"success": False, "actor_count": 1},
    {"status": "partial_failure", "actor_count": 1},
    {"status": "failed", "data": {"actor_count": 1}},
    {"status": "partial", "result": {"ok": True}},
])
def test_failed_operation_cannot_pass_as_successful_transport(monkeypatch, transport, body):
    facade, send = transport
    send.side_effect = [io.BytesIO(json.dumps(json.dumps(body)).encode())]
    receipt = facade.run_operation("level.organize_actors", ORGANIZE, approved=True)
    monkeypatch.setattr(unreal_bridge.UnrealBridge, "execute_python",
                        lambda *a, **kw: {"ok": True, "result": json.dumps(body)})
    action = {"id": "organize", "type": "execute_dcc", "max_retries": 0,
              "args": {"host": "unreal", "operation": "level.organize_actors", "params": ORGANIZE}}
    outcome = ActionExecutionEngine().execute_action(action, ExecutionContext(
        approved=True, policy={"dcc_session_ports": {"unreal": 9876}}))
    assert not outcome["ok"] and outcome["status"] == "blocked"
    assert not receipt["ok"] and receipt["requires_reconciliation"]
    assert receipt["failure_payload"] == body
    with pytest.raises(RuntimeError):
        _raise_for_failed_result("unreal", "level.organize_actors", body)
