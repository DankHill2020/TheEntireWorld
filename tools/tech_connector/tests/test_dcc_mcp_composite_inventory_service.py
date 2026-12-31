from __future__ import annotations

import pytest
from jsonschema import Draft202012Validator

from tech_connector.game_engine.integration.dcc_operation_service import DccOperation, dcc_operation_registry
from tech_connector.services import dcc_mcp_composite_inventory_service as composite
from tech_connector.services.dcc_argument_schema_service import operation_argument_schema
from tech_connector.services.dcc_mcp_composite_inventory_service import (
    composite_mcp_inventory,
    composite_mcp_tool_descriptors,
    execute_composite_mcp_tool,
)
from tech_connector.services.host_mcp_facade_service import HostMcpFacade, MCP_HOSTS


def test_maya_composite_inventory_includes_all_capability_layers():
    inventory = composite_mcp_inventory("maya", external_tool_count=71)
    names = {item["name"] for item in composite_mcp_tool_descriptors("maya")}

    assert inventory["external_tool_count"] == 71
    assert inventory["indexed_tool_count"] > 0
    assert inventory["indexed_packages"] == ["maya_tools"]
    from tech_connector.services.official_api_reference_service import iter_api_references
    records = list(iter_api_references("maya"))
    assert sum("requires_live_schema" not in row for row in records) == 2559
    assert sum(row.get("requires_live_schema") is True for row in records) == 5535
    assert inventory["official_api_reference_count"] == len(records)
    assert inventory["native_api_roots"] == [
        "maya.cmds",
        "maya.api.OpenMaya",
        "maya.api.OpenMayaAnim",
        "maya.api.OpenMayaUI",
        "maya.mel",
        "maya.OpenMaya",
        "maya.OpenMayaAnim",
        "maya.OpenMayaUI",
        "maya.OpenMayaRender",
        "maya.OpenMayaMPx",
    ]
    assert "maya_native_api_catalog" in names
    assert "maya_official_api_catalog" in names
    assert "maya_run_native_api" in names
    assert "maya_run_native_transaction" in names
    assert "maya_resolve_api_request" in names
    assert "maya_indexed_tool_catalog" in names
    assert "maya_run_indexed_tool" in names


def test_every_host_composite_inventory_exposes_registered_operations():
    for host in MCP_HOSTS:
        inventory = composite_mcp_inventory(host, external_tool_count=3)
        descriptors = composite_mcp_tool_descriptors(host)
        operation_descriptors = [item for item in descriptors if "_operation_" in item["name"]]

        assert inventory["external_tool_count"] == 3
        assert len(operation_descriptors) == inventory["typed_operation_count"]


@pytest.mark.parametrize("host", MCP_HOSTS)
def test_typed_overlay_carries_the_registry_argument_contract(host):
    registry = dcc_operation_registry(host)
    tools = [t for t in composite_mcp_tool_descriptors(host) if "operation_key" in t]
    assert len({t["name"] for t in tools}) == len(registry)
    assert {t["operation_key"] for t in tools} == registry.keys()
    for tool in tools:
        operation = registry[tool["operation_key"]]
        schema = tool["inputSchema"]
        params = schema["properties"]["params"]
        assert params == operation_argument_schema(operation)
        assert tool["annotations"]["readOnlyHint"] is (not operation.mutates_project)
        assert tool["execution_mode"] == operation.execution_mode
        if params.get("required"):
            validator = Draft202012Validator(schema)
            assert not validator.is_valid({})
            assert not validator.is_valid({"params": {}})
        if getattr(operation, "preview", None):
            assert tool["preview"] == operation.preview and tool["preview"] is not operation.preview


@pytest.fixture
def dispatch(monkeypatch):
    def capture(self, operation, params, *, approved):
        return self.host, operation, params, approved

    # No host process, provider, or project access in these dispatch checks.
    monkeypatch.setattr(HostMcpFacade, "__init__", lambda self, host: setattr(self, "host", host))
    monkeypatch.setattr(HostMcpFacade, "run_operation", capture)
    return execute_composite_mcp_tool


def test_empty_params_stay_empty_and_flat_legacy_calls_still_work(dispatch):
    for arguments in (None, {}, {"approved": True}, {"params": {}}, {"params": {}, "approved": True}):
        assert dispatch("unreal", "unreal_operation_project_snapshot", arguments) == (
            "unreal", "project.snapshot", {}, False)
    assert dispatch("max", "max_operation_scene_select", {"nodes": ["A"], "approved": True}) == (
        "3dsmax", "scene.select", {"nodes": ["A"]}, False)
    assert dispatch("maya", "maya_operation_scene_select", {"params": {"objects": ["A"]}}, approved=True) == (
        "maya", "scene.select", {"objects": ["A"]}, True)


@pytest.mark.parametrize("args", [[], {"params": []}, {"params": None}, {"params": False},
                                  {"params": {}, "objects": ["A"]}, {"params": {"approved": True}}])
def test_overlay_rejects_bad_argument_envelopes_before_dispatch(dispatch, args):
    result = dispatch("maya", "maya_operation_scene_select", args)
    assert result["ok"] is False and result["error"]


def test_nested_approval_cannot_authorize_host_operations(dispatch):
    args = {"params": {"approved": True}, "approved": True}
    tool = "unreal_operation_blueprint_probe_selected_actions"
    assert dispatch("unreal", tool, args)[2:] == ({"approved": False}, False)
    assert args["params"]["approved"] is True
    assert dispatch("unreal", tool, args, approved=True)[2:] == ({"approved": True}, True)


def test_overlay_refuses_ambiguous_normalized_operation_names(dispatch, monkeypatch):
    monkeypatch.setattr(composite, "dcc_operation_registry", lambda host: {
        key: DccOperation(key, "Sample", "sample.call") for key in ("point.sample", "point_sample")})
    result = dispatch("blender", "blender_operation_point_sample", {"params": {}})
    assert not result["ok"] and result["status"] == "ambiguous_capability"


def test_native_and_indexed_layers_only_appear_when_supported():
    godot_names = {item["name"] for item in composite_mcp_tool_descriptors("godot")}

    assert "godot_native_api_catalog" not in godot_names
    assert "godot_indexed_tool_catalog" not in godot_names
    assert "godot_resolve_api_request" in godot_names

    photoshop = composite_mcp_inventory("photoshop")
    photoshop_names = {item["name"] for item in composite_mcp_tool_descriptors("photoshop")}
    assert photoshop["structured_transaction_available"] is True
    assert photoshop["structured_api_adapter"]["kind"] == "action_manager_batch_play"
    assert "photoshop_run_native_transaction" in photoshop_names
    assert "photoshop_native_api_catalog" not in photoshop_names


def test_official_api_overlay_is_searchable_without_installed_host():
    result = execute_composite_mcp_tool(
        "maya",
        "maya_official_api_catalog",
        {"query": "MFnMesh", "limit": 5},
    )

    assert result["total"] > 0
    assert all(item["host"] == "maya" for item in result["results"])


def test_universal_api_overlay_resolves_requests_without_installed_host():
    result = execute_composite_mcp_tool(
        "blender",
        "blender_resolve_api_request",
        {"request": "create a mesh then add an armature modifier", "limit_per_stage": 5},
    )

    assert result["ok"] is True
    assert result["coverage"]["official_reference_count"] > 3000
    assert result["coverage"]["structured_transaction_available"] is True
    assert result["stages"]
