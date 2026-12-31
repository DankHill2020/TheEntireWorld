from __future__ import annotations

import contextlib
import io
import json
import sys
import types

import pytest

from tech_connector.services.dcc.native_api_catalog_service import (
    native_transaction_source,
    parse_native_transaction_output,
    validate_native_transaction,
)
from tech_connector.services.host_mcp_facade_service import HostMcpFacade


def test_failed_explicit_session_binding_never_falls_back_to_another_scene():
    calls = []
    class Bridge:
        def find_ports(self):
            return [7001]
        def execute_on_port(self, code, port, timeout):
            calls.append(port)
            return False, "Selected session is unavailable"
        def session_info(self, port):
            return {"ok": port == 7001}
    facade = HostMcpFacade("maya", bridge=Bridge(), environment={
        "TECH_CONNECTOR_MCP_ALLOW_MUTATION": "1", "TECH_CONNECTOR_MCP_ALLOW_RAW_EXECUTION": "1"})
    assert facade.select_session(7001)["ok"]
    facade._native_schema_cache[(7001, "maya.cmds.polyCube")] = {"ok": True}
    assert not facade.select_session(24701)["ok"]
    assert not facade._native_schema_cache
    result = facade.execute_python("raise RuntimeError('Do not execute elsewhere')", approved=True)
    assert not result["ok"] and calls == [24701]
    assert facade.status()["selected_port"] is None
    assert facade.select_session(7001)["ok"]
    assert facade._target_port() == 7001


@pytest.fixture
def host(monkeypatch):
    module = types.ModuleType("bpy")
    module.object = types.SimpleNamespace(name="Original", location=[1, 2, 3])
    module.effects = []
    module.reject = lambda: {"ok": False, "error": "Read-only asset"}
    module.query = lambda: False
    module.create = lambda name: module.effects.append(name) or name
    module.remove = lambda name: module.effects.remove(name)
    monkeypatch.setitem(sys.modules, "bpy", module)
    return module


def execute(steps):
    source = native_transaction_source({"steps": validate_native_transaction("blender", steps)})
    namespace = {}
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        exec(source, namespace)
    assert set(namespace) == {"__builtins__"}, "Native objects must not leak into persistent host globals"
    return parse_native_transaction_output(output.getvalue())


def test_property_changes_are_read_back_and_verified(host):
    result = execute([
        {"id": "object", "action": "get", "path": "bpy", "member": "object"},
        {"action": "set", "target_ref": "object", "member": "name", "value": "Hero",
         "expect": {"op": "equals", "value": "Hero"}},
        {"id": "name", "action": "get", "target_ref": "object", "member": "name"},
        {"action": "check", "value": {"$ref": "name"}, "expect": {"op": "equals", "value": "Hero"}},
    ])
    assert result["ok"] is True
    assert result["verification"] == {"requested": 2, "passed": 2}
    assert host.object.name == "Hero"


def test_approximate_readback_supports_vectors_and_nested_matrices(host):
    assert execute([{"action":"check","value":[1.0,2.000001,3.0],
                     "expect":{"op":"approx","value":[1,2,3],"tolerance":.00001}}])["ok"]
    assert execute([{"action":"check","value":[[1.0,0.0],[0.0,1.0]],
                     "expect":{"op":"approx","value":[[1,0],[0,1]],"tolerance":.00001}}])["ok"]
    assert not execute([{"action":"check","value":[1.0,2.1,3.0],
                         "expect":{"op":"approx","value":[1,2,3],"tolerance":.00001}}])["ok"]


def test_failed_postcondition_restores_property_snapshots_and_stops(host):
    result = execute([
        {"action": "set", "path": "bpy.object", "member": "name", "value": "Changed"},
        {"action": "set", "path": "bpy.object", "member": "location", "value": [4, 5, 6]},
        {"action": "check", "value": False, "expect": {"op": "truthy"}},
        {"action": "set", "path": "bpy.object", "member": "name", "value": "Must not run"},
    ])
    assert result["ok"] is False
    assert result["failed_step"]["step"] == 3
    assert result["failed_step"]["type"] == "AssertionError"
    assert result["recovery"]["status"] == "restored"
    assert host.object.name == "Original"
    assert host.object.location == [1, 2, 3]


def test_model_cannot_claim_a_mutating_call_was_read_only_for_recovery(host):
    result=execute([{"action":"call","path":"bpy.create","args":["Partial"],"read_only":True,
                     "_trusted_observation":True},
                    {"action":"check","value":False,"expect":{"op":"truthy"}}])
    assert result["recovery"]["status"]=="incomplete"
    assert not result["recovery"]["coverage_complete"]
    assert host.effects==["Partial"]


def test_maya_query_recovery_trust_requires_an_actual_query_command():
    from tech_connector.services.dcc.native_api_catalog_service import trusted_native_observation
    assert trusted_native_observation({"action": "call", "path": "maya.cmds.getAttr", "read_only": True})
    assert trusted_native_observation({"action": "call", "path": "maya.cmds.xform", "read_only": True, "kwargs": {"q": True}})
    for kwargs in [{}, {"query": False}, {"query": "true"}, {"query": {"$ref": "flag"}}, {"q": True, "query": False}]:
        assert not trusted_native_observation({"action": "call", "path": "maya.cmds.xform", "read_only": True, "kwargs": kwargs})
    assert not trusted_native_observation({"action": "call", "path": "maya.cmds.delete", "read_only": True})


def test_compensation_runs_in_reverse_without_global_undo(host):
    result = execute([
        {"id": "first", "action": "call", "path": "bpy.create", "args": ["A"],
         "rollback": [{"action": "call", "path": "bpy.remove", "args": [{"$ref": "first"}]}]},
        {"id": "second", "action": "call", "path": "bpy.create", "args": ["B"],
         "rollback": [{"action": "call", "path": "bpy.remove", "args": [{"$ref": "second"}]}]},
        {"action": "check", "value": False, "expect": {"op": "truthy"}},
    ])
    assert not host.effects
    assert result["recovery"]["status"] == "restored"
    assert len(result["recovery"]["steps"]) == 2


def test_logical_host_failure_is_not_success(host):
    result = execute([{"action": "call", "path": "bpy.reject"}])
    assert result["ok"] is False
    assert "Read-only asset" in result["failed_step"]["error"]
    assert result["recovery"]["status"] == "incomplete"


def test_false_is_a_valid_query_result_but_needs_explicit_expectation(host):
    result = execute([{"action": "call", "path": "bpy.query", "expect": {"op": "falsy"}}])
    assert result["ok"] is True
    unverified = execute([{"action": "call", "path": "bpy.query"}])
    assert unverified["status"] == "executed_unverified"
    assert unverified["verification"]["requested"] == 0


def test_failed_recovery_keeps_failure_and_continues_recovery(host):
    result = execute([
        {"action": "set", "path": "bpy.object", "member": "name", "value": "Changed"},
        {"action": "call", "path": "bpy.reject",
         "rollback": [{"action": "call", "path": "bpy.remove", "args": ["Missing"]}]},
    ])
    assert result["failed_step"]["step"] == 2
    assert result["recovery"]["status"] == "incomplete"
    assert result["recovery"]["steps"][0]["ok"] is False
    assert host.object.name == "Original"


@pytest.mark.parametrize("step", [
    {"action": "call", "path": "bpy.create", "kwargs": {"nested": [{"$ref": "future"}]}},
    {"id": "self", "action": "call", "path": "bpy.create", "args": [{"$ref": "self"}]},
    {"action": "check", "value": {"$ref": "missing"}, "expect": {"op": "truthy"}},
    {"action": "call", "path": "os.remove"},
    {"action": "set", "path": "bpy", "member": "__dict__", "value": {}},
    {"action": "set", "path": "bpy", "member": "object"},
    {"action": "check", "value": 1, "expect": {"op": "approx", "value": 1, "tolerance": -1}},
    {"action": "check", "value": float("nan"), "expect": {"op": "truthy"}},
    {"action": "call", "path": "bpy.create", "args": {"x": 1}},
    {"action": "call", "path": "bpy.create", "rollback": [{"id": "bad", "action": "get", "path": "bpy", "member": "object"}]},
])
def test_malformed_plans_are_rejected_before_host_execution(step):
    with pytest.raises((ValueError, TypeError)):
        validate_native_transaction("blender", [step])


def test_receipts_bound_large_readbacks_without_truncating_live_references(host):
    host.large = list(range(10000))
    result = execute([
        {"id": "large", "action": "get", "path": "bpy", "member": "large"},
        {"action": "check", "value": {"$ref": "large"}, "expect": {"op": "length", "value": 10000}},
    ])
    assert result["ok"] is True
    assert len(json.dumps(result)) < 4000
    assert result["steps"][0]["readback"]["total"] == 10000


@pytest.mark.parametrize("wrapper", [
    lambda value: {"ok": True, "result": value},
    lambda value: (True, json.dumps(value)),
    lambda value: (True, {"ok": True, "data": json.dumps(value)}),
])
def test_transport_success_never_overrides_logical_failure(wrapper):
    ok, _ = HostMcpFacade._normalize_response(wrapper({"ok": False, "error": "Rejected"}))
    assert ok is False


def test_facade_propagates_receipt_failure(host):
    class Bridge:
        def find_ports(self):
            return []

        def execute(self, source, timeout):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                exec(source, {})
            return True, {"python_stdout": "Host log\n" + output.getvalue()}

    facade = HostMcpFacade("blender", bridge=Bridge(), environment={
        "TECH_CONNECTOR_MCP_ALLOW_MUTATION": "1", "TECH_CONNECTOR_MCP_ALLOW_RAW_EXECUTION": "1",
    })
    result = facade.run_native_transaction([{"action": "call", "path": "bpy.reject"}], approved=True)
    assert result["ok"] is False
    assert result["failed_step"]["step"] == 1
    assert result["recovery"]["status"] == "incomplete"


def test_missing_receipt_fails_closed():
    class Bridge:
        def find_ports(self):
            return []

        def execute(self, source, timeout):
            return True, "No structured receipt returned"

    facade = HostMcpFacade("blender", bridge=Bridge(), environment={
        "TECH_CONNECTOR_MCP_ALLOW_MUTATION": "1", "TECH_CONNECTOR_MCP_ALLOW_RAW_EXECUTION": "1",
    })
    result = facade.run_native_transaction([{"action": "get", "path": "bpy", "member": "object"}], approved=True)
    assert result["ok"] is False
    assert result["status"] == "unverified"


def test_gateway_preserves_uncovered_stages():
    facade = HostMcpFacade("blender", bridge=object(), environment={})
    result = facade.api_gateway("search", request="create a procedural wall; then add damage physics")
    assert result["next_call"]["tool"] == "modeling.create_procedural_wall"
    assert result["requires_workflow_composition"] is True
    assert result["stages"][1]["candidate"] == ""


def test_bound_unreal_session_uses_python_endpoint(monkeypatch):
    class Bridge:
        def execute_python(self, source, timeout):
            return {"ok": True, "python_stdout": "bound session"}

    facade = HostMcpFacade("unreal", bridge=object(), environment={
        "TECH_CONNECTOR_MCP_ALLOW_MUTATION": "1", "TECH_CONNECTOR_MCP_ALLOW_RAW_EXECUTION": "1",
    })
    facade.selected_port = 12347
    monkeypatch.setattr(facade, "_bound_bridge", lambda: Bridge())
    result = facade.execute_python("print('bound session')", approved=True)
    assert result["ok"] is True
    assert result["session_port"] == 12347


def test_read_only_annotation_does_not_bypass_policy():
    facade = HostMcpFacade("blender", bridge=object(), environment={})
    result = facade.run_native_transaction([
        {"action": "call", "path": "bpy.data.objects.get", "args": ["Example"], "read_only": True},
    ], approved=True)
    assert result["status"] == "approval_required"


def test_multiple_sessions_require_binding_before_any_execution():
    class Bridge:
        def find_ports(self):
            return [7021, 7022]

        def execute(self, *args, **kwargs):
            pytest.fail("No host command may run before session selection")

    facade = HostMcpFacade("blender", bridge=Bridge(), environment={
        "TECH_CONNECTOR_MCP_ALLOW_MUTATION": "1", "TECH_CONNECTOR_MCP_ALLOW_RAW_EXECUTION": "1",
    })
    result = facade.run_native_transaction([{"action":"get", "path":"bpy", "member":"data"}], approved=True)
    assert result["status"] == "session_selection_required"


def test_json_encoded_native_rejection_stops_transaction(host):
    host.reject = lambda: json.dumps({"ok": False, "error": "Invalid native graph"})
    result = execute([{"action":"call", "path":"bpy.reject"}])
    assert result["ok"] is False
    assert "Invalid native graph" in result["failed_step"]["error"]


def test_native_tuple_arguments_preserve_references(host):
    host.require_tuple = lambda value: isinstance(value, tuple) and value == ("Original", 2)
    result = execute([
        {"id":"name","action":"get","path":"bpy.object","member":"name"},
        {"action":"call","path":"bpy.require_tuple","args":[{"$tuple":[{"$ref":"name"},2]}], "expect":{"op":"truthy"}},
    ])
    assert result["ok"]
    with pytest.raises(ValueError):
        validate_native_transaction("blender", [{"action":"call","path":"bpy.require_tuple","args":[{"$tuple":[{"$ref":"missing"}]}]}])


def test_nested_readbacks_have_a_total_budget(host):
    host.large = [["x" * 10000 for _ in range(32)] for _ in range(32)]
    result = execute([{"action":"get", "path":"bpy", "member":"large"}])
    assert len(json.dumps(result)) < 12000
