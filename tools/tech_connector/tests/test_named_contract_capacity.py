"""Check discovery and call grammar only. No generation, project edits or live host sessions."""
from copy import deepcopy

import pytest

from tech_connector.services.dcc_compact_planning_service import (
    build_compact_plan_codec, mcp_canonical_schema,
)
from tech_connector.services.host_mcp_facade_service import MCP_HOSTS
from tech_connector.services.native_mcp_client_service import NativeMcpClientService
from tech_connector.services.prompt import prompt_execution_context_service as planner
from tech_connector.services.prompt.capability_discovery import extend_mcp_inventory, lookup
from tech_connector.services.tool_retrieval_service import explicit_tool_names, planning_call_limit
from tech_connector.services.universal_dcc_api_service import (
    resolve_universal_api_request, typed_operation_descriptors,
)


@pytest.mark.parametrize("host", (*MCP_HOSTS, "tech_connector", "desktop"))
def test_long_comma_lists_reach_the_executable_schema_on_every_host(host):
    names = [row["key"] for row in typed_operation_descriptors(host)
             if row["execution_mode"] == "host_native"
             and not row["key"].startswith(("script.", "native_api."))]
    assert names
    for start in range(0, len(names), 20):
        wanted = names[start:start + 20]
        text = "In " + host + ", use this exact operation list: " + ", ".join(wanted) + "."
        resolution = resolve_universal_api_request(host, text, limit_per_stage=4, progressive=True)
        candidates = planner._compact_dcc_candidates(
            [{"kind": "dcc_api_resolution", "value": resolution}], text, focus_properties=True)
        packet = {"raw_prompt": text, "context_candidates": candidates,
                  "semantic_hypothesis": {"host": host, "mutation_requested": True}}
        schema = planner._dcc_planning_response_schema(packet)
        calls = schema["properties"]["function_calls"]
        offered = {row["properties"]["arguments"]["properties"].get("operation", {}).get("const")
                   for row in calls["items"]["oneOf"]}
        assert set(wanted) <= offered
        assert len(wanted) <= calls["maxItems"] <= 64
        codec = build_compact_plan_codec(packet, schema)
        if codec is not None:
            assert set(wanted) <= {b["fixed_arguments"].get("operation") for b in codec.bindings.values()}
            assert len(wanted) <= codec.total_call_limit <= calls["maxItems"]


def test_literal_matching_is_local_and_does_not_expand_on_unrecognized_names():
    text = ("vendor.scene.status, /tmp/scene.status, studio.scene.status, studio:Scene.Status, "
            "scene.status(), Scene.status, scene.status.extra, scene.status-other.")
    names = ["scene.status", "Scene.Status"]
    assert explicit_tool_names(text, names, provider="studio") == ["scene.status", "Scene.Status", "scene.status"]
    assert planning_call_limit(explicit_tool_names("made_up " * 500, names)) == 12
    assert planning_call_limit(explicit_tool_names("scene.status " * 500, names)) == 64


def test_duplicate_names_do_not_conflate_inventory_identity_and_execution_capacity():
    text = ", ".join(["scene.status"] * 20)
    context = {"selected_server": "studio", "tools": [
        {"name": "scene.status", "read_only": True, "input_schema": {"type": "object"}}]}
    schema = mcp_canonical_schema(context, request=text)
    packet = {"raw_prompt": text, "mcp_context": context, "semantic_hypothesis": {"host": "blender"}}
    codec = build_compact_plan_codec(packet, schema)
    assert len(codec.packet["tools"]) == 1
    assert 20 <= codec.total_call_limit <= 64
    schema["properties"]["function_calls"]["maxItems"] = 2
    restricted = build_compact_plan_codec(packet, schema)
    assert restricted.total_call_limit == restricted.schema["properties"]["calls"]["maxItems"] == 2


def test_exact_identifiers_cannot_reopen_other_host_or_mutation_in_read_only_schema():
    def candidate(host):
        return {"kind": "dcc_api_resolution", "value": dict(host=host, internal_operations=[
            dict(key=f"{host}.read", input_schema={"type": "object"}, mutates_project=False),
            dict(key=f"{host}.write", input_schema={"type": "object"}, mutates_project=True)])}
    packet = {"raw_prompt": "Inspect only. " + "maya.write blender.read " * 30,
              "semantic_hypothesis": {"host": "maya", "read_only_requested": True},
              "context_candidates": [candidate("blender"), candidate("maya")]}
    calls = planner._dcc_planning_response_schema(packet)["properties"]["function_calls"]
    offered = {row["properties"]["arguments"]["properties"].get("operation", {}).get("const")
               for row in calls["items"]["oneOf"]}
    assert "maya.write" not in offered and "blender.read" not in offered and "blender.write" not in offered
    assert calls["maxItems"] == 12


def test_multi_name_contract_lookup_preserves_exact_names_and_bounds_unrelated_suggestions():
    host = "blender"
    catalog = {f"mesh.sample_{n}": {"key": f"mesh.sample_{n}"} for n in range(50)}
    catalog["mesh.delegated"] = {"key": "mesh.delegated", "execution_mode": "user_delegated"}

    def search(target):
        result, _ = lookup(host, target, "", fallback=lambda *a, **k: pytest.fail("unexpected fallback"),
                           catalogs={(host, False): catalog})
        return [op["key"] for op in result["stages"][0]["workflow_operations"]]

    wanted = list(catalog)[20:44]
    assert set(search(", ".join(wanted))) == set(wanted)
    assert search("blender." + wanted[-1]) == [wanted[-1]]
    first = search("mesh sample")
    assert len(first) == 8
    directory, _ = lookup(host, "mesh sample", "", fallback=None, catalogs={(host, False): catalog})
    other = directory["catalog_matches"]
    assert len(other) == 42 and set(first).isdisjoint(other)
    assert set(first + other) == set(catalog) - {"mesh.delegated"}
    assert search(other[-1]) == [other[-1]]


def test_official_and_indexed_references_survive_without_becoming_tools():
    names = [f"library.symbol_{i}" for i in range(28)]
    stage = {"official_candidates": [dict(name=n) for n in names],
             "indexed_candidates": [dict(entry_point=n) for n in names]}
    candidate = dict(kind="dcc_api_resolution", value=dict(
        host="maya", schema="tech_connector.universal_dcc_api_resolution.v1", stages=[stage]))
    value = planner._compact_dcc_candidates([candidate], ", ".join(names))[-1]["value"]
    assert [r["name"] for r in value["native_candidates"]] == names
    assert [r["entry_point"] for r in value["indexed_wrappers"]] == names
    assert value["internal_operations"] == []
    vague = planner._compact_dcc_candidates([candidate], "library")[-1]["value"]
    assert len(vague["native_candidates"]) == len(vague["indexed_wrappers"]) == 12


def test_planner_mcp_page_pins_exact_ids_and_keeps_provider_cursor_and_schema(monkeypatch, tmp_path):
    from tech_connector.services import mcp_config_service

    path = tmp_path / "fake-provider"
    client = NativeMcpClientService(path)
    rows = [dict(name=f"asset.channel_{i}", inputSchema={"type": "object", "properties": {},
                 "additionalProperties": False}, annotations={"readOnlyHint": True}) for i in range(75)]
    sessions = []

    def listing(self, server, *, timeout):
        sessions.append(server)
        return {"ok": True, "server": server, "tools": rows}

    monkeypatch.setattr(mcp_config_service, "runtime_mcp_config", lambda *a, **kw: path)
    monkeypatch.setattr(NativeMcpClientService, "configured_servers",
                        lambda self: [{"name": "studio"}, {"name": "other"}])
    monkeypatch.setattr(NativeMcpClientService, "list_tools", listing)
    wanted = [r["name"] for r in rows[40:67]]
    prompt = "Use studio MCP to call " + ", ".join("studio." + name for name in wanted) + "."
    facts = {"mcp_config": str(path)}
    assert len(client.compact_inventory(prompt, max_tools=12)["tools"]) == 12
    inventory = planner._mcp_prompt_context(prompt, facts)
    assert {row["name"] for row in inventory["tools"]} == set(wanted)
    assert inventory["next_offset"] == len(wanted)
    second = planner._mcp_prompt_context(prompt, facts, selected_server="studio", offset=len(wanted))
    assert len(second["tools"]) == 12 and not {row["name"] for row in second["tools"]} & set(wanted)
    assert not planner._mcp_prompt_context("Use studio and other via MCP", facts)["tools"]
    assert not planner._mcp_prompt_context(prompt, facts, selected_server="other")["tools"]
    packet = {"raw_prompt": prompt, "mcp_context": inventory, "semantic_hypothesis": {"host": "blender"}}
    schema = mcp_canonical_schema(inventory, request=prompt)
    codec = build_compact_plan_codec(packet, schema)
    assert len(wanted) <= codec.total_call_limit == codec.schema["properties"]["calls"]["maxItems"] <= 64
    planned = codec.expand({"calls": [{"op": tool["id"], "args": {}} for tool in codec.packet["tools"]]})
    assert {c["arguments"]["tool"] for c in planned["function_calls"]} == set(wanted)
    assert all(c["action_type"] == "mcp_read_tool" and c["arguments"]["server"] == "studio"
               for c in planned["function_calls"])
    assert sessions == ["studio"]

    # On-demand grouped lookup must not return only the first three contracts.
    short = "Use studio MCP for scene inspection"
    first = planner._mcp_prompt_context(short, facts)
    assert len(first["tools"]) == 12
    request = [{"target": ", ".join(wanted)}]
    fetch = lambda **opts: planner._mcp_prompt_context(short, facts, **opts)
    wider = extend_mcp_inventory(first, request, fetch)
    assert set(wanted) <= {item["name"] for item in wider["tools"]}
    stale = deepcopy(first)
    stale["inventory_revision"] = "changed"
    with pytest.raises(ValueError, match="changed"):
        extend_mcp_inventory(stale, request, fetch)
    assert sessions == ["studio"]
