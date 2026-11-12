from __future__ import annotations

from tech_connector.services.dcc_mcp_composite_inventory_service import (
    composite_mcp_inventory,
    composite_mcp_tool_descriptors,
    execute_composite_mcp_tool,
)
from tech_connector.services.host_mcp_facade_service import MCP_HOSTS


def test_maya_composite_inventory_includes_all_capability_layers():
    inventory = composite_mcp_inventory("maya", external_tool_count=71)
    names = {item["name"] for item in composite_mcp_tool_descriptors("maya")}

    assert inventory["external_tool_count"] == 71
    assert inventory["indexed_tool_count"] > 0
    assert inventory["indexed_packages"] == ["maya_tools"]
    assert inventory["official_api_reference_count"] == 2559
    assert inventory["native_api_roots"] == [
        "maya.cmds",
        "maya.api.OpenMaya",
        "maya.api.OpenMayaAnim",
        "maya.api.OpenMayaUI",
    ]
    assert "maya_native_api_catalog" in names
    assert "maya_official_api_catalog" in names
    assert "maya_run_native_api" in names
    assert "maya_indexed_tool_catalog" in names
    assert "maya_run_indexed_tool" in names


def test_every_host_composite_inventory_exposes_registered_operations():
    for host in MCP_HOSTS:
        inventory = composite_mcp_inventory(host, external_tool_count=3)
        descriptors = composite_mcp_tool_descriptors(host)
        operation_descriptors = [item for item in descriptors if "_operation_" in item["name"]]

        assert inventory["external_tool_count"] == 3
        assert len(operation_descriptors) == inventory["typed_operation_count"]


def test_native_and_indexed_layers_only_appear_when_supported():
    godot_names = {item["name"] for item in composite_mcp_tool_descriptors("godot")}

    assert "godot_native_api_catalog" not in godot_names
    assert "godot_indexed_tool_catalog" not in godot_names


def test_official_api_overlay_is_searchable_without_installed_host():
    result = execute_composite_mcp_tool(
        "maya",
        "maya_official_api_catalog",
        {"query": "MFnMesh", "limit": 5},
    )

    assert result["total"] > 0
    assert all(item["host"] == "maya" for item in result["results"])
