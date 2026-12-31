"""Host-independent MCP discovery must rank the entire selected inventory."""

import json

import pytest

from tech_connector.services.native_mcp_client_service import NativeMcpClientService


def _client(tmp_path, rows, *servers):
    path = tmp_path / "mcp.json"
    path.write_text(json.dumps({"mcpServers": {name: {"command": "unused"} for name in servers}}))
    client = NativeMcpClientService(path)
    calls = []

    def list_tools(server, *, timeout):
        calls.append(server)
        return {"ok": True, "server": server, "tools": rows}

    client.list_tools = list_tools
    return client, calls


def test_large_inventory_keeps_case_distinct_contracts_and_searches_cached_tail(tmp_path):
    rows = [{"name": f"item_{i}"} for i in range(160)] + [
        {"name": "channel.Report", "annotations": {"readOnlyHint": True}},
        {"name": "channel.report", "inputSchema": {"properties": {"layer": {"type": "string"}}}},
    ]
    client, calls = _client(tmp_path, rows, "studio")
    prompt = "Use studio MCP to call channel.report."
    first = client.compact_inventory(prompt)
    assert [r["name"] for r in first["tools"][:2]] == ["channel.report", "channel.Report"]
    assert first["tool_count"] == 162 and first["truncated"] and first["next_offset"] == 128
    assert first["tools"][0]["read_only"] is False and first["tools"][1]["read_only"] is True
    first["tools"][0]["input_schema"]["properties"]["layer"].clear()

    second = client.compact_inventory(prompt, query="channel.report", selected_server="studio", max_tools=1)
    assert second["tools"][0]["input_schema"]["properties"]["layer"]["type"] == "string"
    last = client.compact_inventory(prompt, selected_server="studio", offset=first["next_offset"])
    assert last["next_offset"] is None
    assert sorted(r["name"] for r in first["tools"] + last["tools"]) == sorted(r["name"] for r in rows)
    assert calls == ["studio"]


@pytest.mark.parametrize("query,expected", [
    ("isolate the UV islands", "isolateUVIslands"),
    ("restore subdivision masks", "swap"),
    ("tangent weights", "edit"),
])
def test_inventory_retrieves_from_name_description_or_field(tmp_path, query, expected):
    rows = [{"name": "other"}, {"name": "isolateUVIslands"},
            {"name": "swap", "description": "Restore subdivision masks."},
            {"name": "edit", "input_schema": {"properties": {"tangent_weights": {"type": "array"}}}}]
    client, calls = _client(tmp_path, rows, "studio", "vendor")
    packet = client.compact_inventory("Check studio via MCP", query=f"vendor {query}",
                                      selected_server="studio", max_tools=1)
    assert calls == ["studio"]
    assert packet["tools"][0]["name"] == expected


@pytest.mark.parametrize("servers,pin", [(("studio", "Studio"), "studio"), (("studio",), "Studio"),
                                         (("studio", "vendor"), "vendor")])
def test_lookup_cannot_switch_or_disambiguate_the_original_server(tmp_path, servers, pin):
    client, calls = _client(tmp_path, [{"name": "status"}], *servers)
    packet = client.compact_inventory("Use studio via MCP", query=pin, selected_server=pin)
    assert packet["discovery_status"] == "selection_changed"
    assert not calls and not packet["tools"]


def test_implicit_host_match_does_not_opt_in_to_paid_provider(tmp_path):
    client, calls = _client(tmp_path, [{"name": "status"}], "unreal_ludus")
    assert not client.compact_inventory("Inspect Unreal via MCP")["tools"]
    assert not calls
    assert client.compact_inventory("Inspect Unreal via Ludus")["selected_server"] == "unreal_ludus"
    assert calls == ["unreal_ludus"]


@pytest.mark.parametrize("spelling", ["outputSchema", "output_schema"])
def test_inventory_preserves_the_selected_providers_result_contract(tmp_path, spelling):
    from tech_connector.services.dcc_compact_planning_service import build_compact_plan_codec, mcp_canonical_schema
    output = {"type":"object", "properties":{"handles":{"type":"array","items":{"type":"string"}}},
              "required":["handles"]}
    rows = [{"name":"editor.create_world_asset", "inputSchema":{"type":"object", "properties":{}},
             spelling:output, "annotations":{"destructiveHint": True}}]
    client, _ = _client(tmp_path, rows, "studio")
    inventory = client.compact_inventory("Use studio via MCP")
    codec = build_compact_plan_codec({"raw_prompt":"Update the scene.", "mcp_context":inventory,
        "semantic_hypothesis":{"host":"tech_connector"},
        "context_candidates":[{"value":{"internal_operations":[{"key":rows[0]["name"],
            "invocation_contract":{"result_fields":["asset_id"]}}]}}]}, mcp_canonical_schema(inventory))
    tool, = codec.packet["tools"]
    assert tool["structured_content_schema"] == output and tool["destructive"]
    assert "result_fields" not in tool
    tool["structured_content_schema"]["properties"].clear()
    assert "handles" in inventory["tools"][0]["output_schema"]["properties"]
    assert codec.expand({"needs":[{"kind":"dcc_api_resolution","target":tool["id"]}]})[
        "context_requests"][0]["target"] == rows[0]["name"]
