"""Cross-host contract, evidence and reconnect boundaries at the public entry points."""
from contextlib import asynccontextmanager
import json
from types import SimpleNamespace

import pytest

from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
from tech_connector.services.action_execution_engine import ActionExecutionEngine, ExecutionContext
from tech_connector.services.dcc_argument_schema_service import wrapper_contract_status
from tech_connector.services.host_mcp_facade_service import HostMcpFacade, MCP_HOSTS
from tech_connector.services.native_mcp_client_service import NativeMcpClientService


@pytest.mark.parametrize("host,verb", [("maya", "run"), ("blender", "execute"), ("unreal", "launch")])
def test_negated_verbs_do_not_authorize_host_execution(host, verb):
    from tech_connector.services.reasoning.semantic_execution_contract_service import (
        build_semantic_execution_contract,
    )

    hints = {"primary_action": "execute", "goal_type": "execute", "live_host_execution_requested": True}
    request = build_semantic_execution_contract(
        f"In {host}, do not {verb} anything. Explain the workflow.", baseline_understanding=hints
    )
    assert request.read_only and not request.execution_requested
    assert request.goal_type != "execute" and request.action != "execute"
    assert all(step["action"] != "execute" for step in request.plan_steps)
    assert hints["live_host_execution_requested"]  # The caller still owns its evidence.

    allowed = build_semantic_execution_contract(f"In {host}, run the analysis but do not save.")
    assert allowed.execution_requested


@pytest.mark.parametrize("host", MCP_HOSTS)
def test_every_source_resolvable_wrapper_binds_catalog_keywords(host):
    operations = dcc_operation_registry(host)
    assert operations
    findings = {op.key: result["findings"] for op in operations.values()
                if (result := wrapper_contract_status(op))["status"] == "mismatch"}
    assert not findings


@pytest.mark.parametrize("host", [*MCP_HOSTS, "tech_connector"])
def test_unknown_operation_is_blocked_before_dispatch(host):
    operation = "unlisted.capture_rehearsal"
    graph = {"actions": [{"id": "capture", "type": "execute_dcc",
                          "args": {"host": host, "operation": operation, "params": {}}}]}
    engine = ActionExecutionEngine()
    assert not engine.validate_plan(graph)["valid"]
    report = engine.execute_plan(graph, ExecutionContext(approved=True))
    assert not report["results"]
    if host in MCP_HOSTS:
        assert not HostMcpFacade(host).validate_operation(operation, {})["ok"]


def test_unreal_catalog_arguments_reach_the_real_wrappers(monkeypatch):
    import sys
    from unittest.mock import Mock
    from unreal_tools import assets, motion_matching

    unreal = Mock()
    monkeypatch.setitem(sys.modules, "unreal", unreal)
    data = unreal.AssetRegistryHelpers.get_asset_registry.return_value.get_asset_by_object_path.return_value
    data.package_name, data.asset_name = "/Game/Env/Hall", "Hall"
    data.is_redirector.return_value = False
    data.get_asset.return_value.get_path_name.side_effect = lambda: assets.object_path(data.package_name)

    def move_asset(source, destination):
        if data.package_name != source:
            return False
        data.package_name, data.asset_name = destination, destination.rsplit("/", 1)[-1]
        return True

    unreal.EditorAssetLibrary.does_asset_exist.side_effect = lambda path: path == data.package_name
    unreal.EditorAssetLibrary.rename_asset.side_effect = move_asset
    unreal.AIStudioBridgeLibrary.create_pose_search_schema.return_value = '{"ok":true}'
    unreal.AIStudioBridgeLibrary.add_pose_search_schema_channel.return_value = '{"ok":true}'
    facade = HostMcpFacade("unreal")
    def call(key, fn, **params):
        validation = facade.validate_operation(key, params)
        assert validation["ok"], validation
        return json.loads(fn(**validation["resolved_params"]))

    assert call("asset.rename", assets.rename_asset, asset_path="/Game/Env/Hall", new_name="Atrium")["ok"]
    unreal.EditorAssetLibrary.rename_asset.assert_called_once_with("/Game/Env/Hall", "/Game/Env/Atrium")
    assert call("motion_matching.inspect_database", motion_matching.inspect_database, database_path="/Game/DB")["ok"]
    unreal.EditorAssetLibrary.load_asset.assert_called_once_with("/Game/DB")
    assert call("motion_matching.create_schema", motion_matching.create_schema,
                skeleton_path="/Game/Skeleton", asset_path="/Game/Schema")["ok"]
    unreal.AIStudioBridgeLibrary.create_pose_search_schema.assert_called_once_with("/Game/Skeleton", "/Game/Schema", 30)
    assert call("motion_matching.add_schema_channel", motion_matching.add_schema_channel,
                schema_path="/Game/Schema", channel_name="Position", channel_type="Position")["ok"]
    unreal.AIStudioBridgeLibrary.add_pose_search_schema_channel.assert_called_once_with(
        "/Game/Schema", "/Script/PoseSearch.PoseSearchFeatureChannel_Position", "{}")


def test_result_reference_is_deferred_in_plan_and_refused_at_host_boundary():
    args = {"material_name": {"from_action": "earlier", "result_path": "material_name"}}
    from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments
    assert not validate_dcc_operation_arguments("blender", "material.assign", args)
    assert not HostMcpFacade("blender").validate_operation("material.assign", args)["ok"]


def test_local_schema_reference_is_enforced_without_network(monkeypatch):
    from tech_connector.game_engine.integration import dcc_operation_service as ops
    descriptor = ops.DccOperation(key="clip.sample", label="Sample", function="host_native.sample",
        required=("options",), input_schema={"type":"object", "required":["options"],
            "$defs":{"frames":{"type":"array","items":{"type":"integer","minimum":1}}},
            "properties":{"options":{"$ref":"#/$defs/frames"}}})
    monkeypatch.setattr(ops, "registered_dcc_operation", lambda host, operation: descriptor)
    assert not ops.validate_dcc_operation_arguments("blender", descriptor.key, {"options":[1, 7]})
    assert ops.validate_dcc_operation_arguments("blender", descriptor.key, {"options":[0, 7]})


def test_query_cannot_disguise_a_writer_or_substitute_its_callable():
    args = {"host": "maya", "operation": "scene.ls", "params": {}, "callable": "maya.cmds.rename"}
    engine = ActionExecutionEngine()
    assert not engine.validate_plan({"actions": [{"id": "probe", "type": "query_dcc", "args": args}]})["valid"]
    args.pop("callable")
    assert engine.validate_plan({"actions": [{"id": "probe", "type": "query_dcc", "args": args}]})["valid"]
    args.update(host="blender", operation="io.export_fbx", params={"filepath": "inspection.fbx"})
    assert not engine.validate_plan({"actions": [{"id": "probe", "type": "query_dcc", "args": args}]})["valid"]


class Descriptor:
    def __init__(self, name, read_only):
        self.name = name
        self.annotations = {"readOnlyHint": read_only}

    def model_dump(self, **_):
        return {"name": self.name, "annotations": self.annotations, "inputSchema": {
            "type": "object", "properties": {"frames": {"type": "integer", "minimum": 1}},
            "required": ["frames"], "additionalProperties": False},
            "outputSchema": {"type": "object", "required": ["sample_count"]}}


@pytest.fixture
def rpc(tmp_path, monkeypatch):
    state = SimpleNamespace(calls=[], opens=0, drop=True, response={"sample_count": 2}, connections_to_fail=0)
    config = tmp_path / "mcp.json"
    config.write_text(json.dumps({"mcpServers":{"capture":{"command":"unused"}}}))

    class Session:
        async def list_tools(self, params=None):
            if params is None:
                return SimpleNamespace(tools=[Descriptor("inspect", True)], nextCursor="second")
            assert params.cursor == "second"
            return SimpleNamespace(tools=[Descriptor("record", False)], nextCursor=None)

        async def call_tool(self, tool, args):
            state.calls.append((tool, args))
            if state.drop:
                state.drop = False
                raise ConnectionResetError("host applied request before losing reply")
            return SimpleNamespace(isError=False, structuredContent=state.response, content=[])

    @asynccontextmanager
    async def connect(_):
        state.opens += 1
        if state.connections_to_fail:
            state.connections_to_fail -= 1
            raise ConnectionError("connection unavailable before dispatch")
        yield Session()

    monkeypatch.setattr(NativeMcpClientService, "_default_connector", staticmethod(connect))
    return NativeMcpClientService(config), state


def test_lost_mutation_reply_is_never_replayed(rpc):
    service, state = rpc
    receipt = service.call_tool("capture", "record", {"frames": 12})
    assert receipt["status"] == "outcome_unknown"
    assert receipt["requires_reconciliation"] and not receipt["retryable"]
    assert receipt["attempts"] == 1 and len(state.calls) == 1


def test_local_receipt_processing_failure_cannot_repeat_a_write(rpc, monkeypatch):
    from tech_connector.services import native_mcp_client_service as client
    service, state = rpc
    state.drop = False
    def broken_serializer(_):
        raise ValueError("injected local receipt failure")
    monkeypatch.setattr(client, "_redact_sensitive", broken_serializer)
    receipt = service.call_tool("capture", "record", {"frames": 3})
    assert receipt["status"] == "outcome_unknown" and len(state.calls) == 1


def test_confirmed_read_can_reconnect(rpc):
    service, state = rpc
    receipt = service.call_tool("capture", "inspect", {"frames": 5}, require_read_only=True)
    assert receipt["ok"] and receipt["attempts"] == 2
    assert state.calls == [("inspect", {"frames": 5})] * 2


def test_discovery_failure_before_dispatch_can_retry_once(rpc):
    service, state = rpc
    state.drop, state.connections_to_fail = False, 1
    receipt = service.call_tool("capture", "record", {"frames": 1})
    assert receipt["ok"] and receipt["attempts"] == 2 and len(state.calls) == 1


def test_validate_nested_contract_and_result_even_after_discovery(rpc):
    service, state = rpc
    state.drop = False
    assert service.list_tools("capture")["tool_count"] == 2
    assert service.call_tool("capture", "record", {"frames": "2"})["status"] == "invalid_arguments"
    assert not state.calls
    state.response = {"wrong": 2}
    receipt = service.call_tool("capture", "record", {"frames": 2})
    assert receipt["status"] == "invalid_result" and receipt["requires_reconciliation"]
    state.response = {"ok": False, "sample_count": 0}
    assert not service.call_tool("capture", "record", {"frames": 2})["ok"]
    assert len(state.calls) == 2


@pytest.mark.parametrize("observed", [0.6, 0.25])
def test_lost_write_runs_only_its_bound_inspection(monkeypatch, observed):
    from tech_connector.services import action_execution_engine as executor
    calls = []
    path = "/Game/Temporary/M_Rehearsal"
    def send(action, context, **kwargs):
        calls.append(action["id"])
        if action["id"] == "surface":
            return {"ok": False, "status": "outcome_unknown", "requires_reconciliation": True,
                    "error": "Lost reply after dispatch"}
        return {"ok": True, "result": {"parameter_defaults": {"Roughness": observed}}}

    session = SimpleNamespace(sessions=lambda: {"sessions": [{"ok": True, "port": 1234, "pid": 42}]})
    monkeypatch.setattr(executor, "_handle_execute_dcc", send)
    graph = {"dcc_session_ports": {"unreal": 1234}, "host_session_snapshot": {"pid": 42}, "actions": [
        {"id": "surface", "type": "execute_dcc", "args": {"host": "unreal",
         "operation": "material.create_parameterized_pbr", "params": {"asset_path": path, "roughness": 0.6}}},
        {"id": "inspect", "type": "query_dcc", "depends_on": ["surface"],
         "args": {"host": "unreal", "operation": "material.inspect", "params": {"asset_path": path}},
         "inspection_source_actions": ["surface"],
         "expected_outcomes": [{"path": "result.parameter_defaults.Roughness", "approx": 0.6}]},
        {"id": "next", "type": "execute_dcc", "depends_on": ["inspect"],
         "args": {"host": "unreal", "operation": "material.create_parameterized_pbr",
                  "params": {"asset_path": "/Game/Temporary/Next"}}}]}
    report = ActionExecutionEngine().execute_plan(graph, ExecutionContext(approved=True,
        services={"host_mcp_facade_factory": lambda host: session}))
    assert calls == ["surface", "inspect"]
    assert report["results"]["surface"]["reconciliation"]["checks_passed"] == (observed == 0.6)
    assert report["action_statuses"]["next"]["status"] == "skipped"
    assert report["status"] != "completed"


@pytest.mark.parametrize("check", [{}, {"unsupported": True}, {"contains": ""}, ""])
def test_vacuous_evidence_cannot_certify_an_action(check):
    graph = {"actions": [{"id": "observe", "type": "query_dcc", "args": {
        "host": "maya", "operation": "scene.ls", "params": {}}, "expected_outcomes": [check]}]}
    assert not ActionExecutionEngine().validate_plan(graph)["valid"]


@pytest.mark.parametrize("response", [{"success": False, "error": "unavailable"}, {}, None, {"status": "running"}])
def test_daemon_capability_response_requires_positive_evidence(response):
    from tech_connector.services.action_execution_engine import _handle_execute_dcc_capability
    daemon = SimpleNamespace(execute_unreal_capability=lambda *a, **kw: response)
    receipt = _handle_execute_dcc_capability({"args": {"request": "sample"}}, ExecutionContext(
        services={"project_intelligence": daemon}))
    assert receipt["ok"] is False


def test_advertised_but_unbindable_argument_is_rejected_before_execution(monkeypatch):
    from dataclasses import replace
    from tech_connector.game_engine.integration import dcc_operation_service as ops
    op = replace(ops.registered_dcc_operation("unreal", "motion_matching.create_schema"),
                 optional={"invented_option": 50})
    monkeypatch.setattr(ops, "registered_dcc_operation", lambda host, operation: op)
    findings = ops.validate_dcc_operation_arguments("unreal", op.key, {
        "skeleton_path": "/Game/S", "asset_path": "/Game/C"})
    assert "Unsupported wrapper keywords: invented_option" in findings


@pytest.mark.parametrize("observed,comparison,passed", [
    (["Wall_10"], {"contains": "Wall_1"}, False),
    (["Wall_1"], {"contains": "Wall_1"}, True),
    ({"collision": [1]}, {"equals": {"collision": [True]}}, False),
    ({"collision": [True]}, {"equals": {"collision": [True]}}, True),
])
def test_readback_checks_structured_values(observed, comparison, passed):
    from tech_connector.services.action_execution_engine import SupervisedActionResult
    result = SupervisedActionResult("inspect", "query_dcc", expected_outcomes=[{"path": "result", **comparison}])
    checks = ActionExecutionEngine()._validate_expected_outcomes({}, {"result": observed}, result)
    assert checks[0]["passed"] == passed

