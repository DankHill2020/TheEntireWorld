"""Compare discovery and dispatch contracts without a host, model or MCP server."""
import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tech_connector.services.host_mcp_facade_service import HostMcpFacade, MCP_HOSTS
from tech_connector.services.universal_dcc_api_service import typed_operation_descriptors
from tech_connector.services.unreal.unreal_operation_service import unreal_operation_payload


def test_tool_ids_and_argument_order_survive_a_new_worker():
    import os
    import subprocess
    from pathlib import Path

    script = """
import hashlib, json
from tech_connector.services.host_mcp_facade_service import MCP_HOSTS
from tech_connector.services.universal_dcc_api_service import typed_operation_descriptors
for host in (*MCP_HOSTS, "tech_connector"):
    rows = typed_operation_descriptors(host)
    encoded = json.dumps(rows, default=str).encode()
    print(host, len(rows), hashlib.sha256(encoded).hexdigest())
"""
    def inventory(seed):
        return subprocess.check_output(
            [sys.executable, "-B", "-c", script], cwd=Path(__file__).resolve().parents[2],
            env={**os.environ, "PYTHONHASHSEED":str(seed)}, timeout=45,
        )
    assert inventory(1) == inventory(2)


@pytest.fixture
def unreal_mcp(monkeypatch):
    class FakeMCP:
        def __init__(self, name):
            pass

        def tool(self):
            return lambda fn: fn

    monkeypatch.setitem(sys.modules, "fastmcp", SimpleNamespace(FastMCP=FakeMCP))
    from tech_connector.bridges.unreal import unreal_mcp_server
    return unreal_mcp_server


@pytest.mark.parametrize("host", MCP_HOSTS)
def test_planning_and_execution_publish_identical_contracts(host):
    facade = HostMcpFacade(host, bridge=object())
    catalog = {row["key"]: row for row in facade.operation_catalog()["operations"]}
    planning = {row["key"]: row for row in typed_operation_descriptors(host)}
    assert planning.keys() == catalog.keys()
    for key, row in catalog.items():
        assert planning[key].get("input_schema") == row["input_schema"], key
        assert planning[key].get("execution_mode", "host_native") == row["execution_mode"], key


def test_exact_unreal_schemas_match_the_host_including_nested_fields(unreal_mcp):
    facade = HostMcpFacade("unreal", bridge=object())
    catalog = {row["key"]: row for row in json.loads(unreal_mcp.unreal_operation_catalog())}
    for key in ("level.organize_actors", "level.place_mesh_actors", "level.save", "blueprint.apply_graph_spec"):
        shared = facade.api_gateway("describe", tool=key)["tool"]
        single = json.loads(unreal_mcp.unreal_operation_schema(key))["operation"]
        action = json.loads(unreal_mcp.unreal_action_schema(key))["action"]
        for row in (catalog[key], single, action):
            assert row["input_schema"] == shared["input_schema"], key
            assert row["function"] == shared["function"], key
    search = json.loads(unreal_mcp.unreal_operation_search(query="organize_actors"))
    assert search["total"] == 1 and "input_schema" not in search["operations"][0]
    assert not json.loads(unreal_mcp.unreal_operation_schema("level.unknown"))["ok"]


def test_delegated_unreal_action_does_not_claim_to_be_executable(unreal_mcp):
    key = "blueprint.set_property"
    action = json.loads(unreal_mcp.unreal_action_schema(key))
    assert action["execution_route"] == "user_delegated"
    assert action["action"]["implementation_state"] == "user_delegated"
    assert json.loads(unreal_mcp.unreal_operation_schema(key))["operation"]["execution_mode"] == "user_delegated"
    assert "next_call" not in HostMcpFacade("unreal", bridge=object()).api_gateway("describe", tool=key)


def test_bare_operation_keys_win_collisions_and_canonical_alternatives_stay_accessible(unreal_mcp):
    from tech_connector.services.unreal.unreal_action_surface_service import unreal_action_schema
    from tech_connector.services.unreal.unreal_operation_service import UNREAL_OPERATIONS
    for key in UNREAL_OPERATIONS:
        action = unreal_action_schema(key)
        assert action["canonical_key"] == "operations." + key
        assert action["action"]["function"] == UNREAL_OPERATIONS[key].function
        assert unreal_action_schema(action["canonical_key"])["action"] == action["action"]
    alternate = "capabilities.blueprint.set_property"
    assert alternate in unreal_action_schema("blueprint.set_property")["ambiguous_alternates"]
    assert unreal_action_schema(alternate)["section"] == "capabilities"
    assert unreal_action_schema(alternate)["execution_route"] == "user_delegated"
    fuzzy = json.loads(unreal_mcp.unreal_run_action("organize_actor"))
    assert not fuzzy["ok"] and fuzzy["matches"]


@pytest.mark.parametrize("key,params", [
    ("level.organize_actors", {"actor_specs": [{"query": "A", "folder": 7}]}),
    ("level.organize_actors", {"actor_specs": [{"query": "A", "unknown": "Folder"}]}),
    ("level.place_mesh_actors", {"mesh": "Cube", "actors": [{"label": "A", "location": [1, 2]}]}),
    ("level.save", {"expected_package": 12}),
    ("level.save", {"unknown": True}),
    ("level.delete_actor", {"actor_query": 12}),
    ("blueprint.set_property", {"blueprint_path": "/Game/BP", "property_name": "x", "value": 2}),
])
def test_invalid_manual_payload_and_graph_match_facade(key, params):
    from tech_connector.services.unreal.capability_graph_service import validate_unreal_graph_call
    assert not HostMcpFacade("unreal", bridge=object()).validate_operation(key, params)["ok"]
    with pytest.raises(ValueError):
        unreal_operation_payload(key, params)
    assert not validate_unreal_graph_call(key, {"params": params}, sync=False)["valid"]


def test_direct_and_graph_preserve_valid_defaults_and_explicit_false():
    from tech_connector.services.unreal.capability_graph_service import validate_unreal_graph_call
    params = {"actor_specs": [{"query": "A", "folder_path": "Group"}], "save": False}
    assert unreal_operation_payload("level.organize_actors", params)["kwargs"] == params
    result = validate_unreal_graph_call("level.save", {"params": {}}, sync=False)
    assert result["valid"] and result["payload"]["kwargs"] == {"expected_package": ""}
    for payload in [{"args": ["/Game/Other"], "kwargs": {}}, {"kwargs": {}, "params": params}]:
        assert not validate_unreal_graph_call("level.save", payload, sync=False)["valid"]


def test_typed_action_never_silently_discards_positional_args(monkeypatch, unreal_mcp):
    dispatch = Mock(return_value={"ok": True})
    monkeypatch.setattr(unreal_mcp._facade, "run_operation", dispatch)
    result = json.loads(unreal_mcp.unreal_run_action("level.save", args=["/Game/Other"], approved=True))
    assert result["status"] == "invalid_arguments"
    dispatch.assert_not_called()


def test_maya_uv_inspection_accepts_its_own_default():
    facade = HostMcpFacade("maya", bridge=object())
    args = facade.validate_operation("geometry.inspect_uv_border_edges", {"mesh_name": "Chair"})["resolved_params"]
    assert args["edge_ids"] is None
    assert facade.validate_operation("geometry.inspect_uv_border_edges", args)["ok"]
    assert not facade.validate_operation("geometry.inspect_uv_border_edges", {**args, "edge_ids": [-1]})["ok"]


def test_planning_binds_inferred_schema_without_a_live_model(monkeypatch):
    from tech_connector.services import ollama_service, llm_router_service
    monkeypatch.setattr(ollama_service, "short_task_models", lambda role: ["offline"])
    generated = Mock(return_value='{"expected_package": "/Game/Map"}')
    monkeypatch.setattr(llm_router_service, "generate_llm_response", generated)
    facade = HostMcpFacade("unreal", bridge=object())
    assert facade.plan_operation("level.save", "Save /Game/Map", fields=["expected_package"])["ok"]
    assert generated.call_args.kwargs["response_format"]["properties"]["expected_package"]["type"] == "string"


def test_indexed_matching_wrapper_checks_nested_arguments_and_preserves_positional_calls(monkeypatch):
    facade = HostMcpFacade("unreal", bridge=object())
    name = "unreal_tools.level.organize_actors"
    facade._indexed_tools = [{"entry_point": name, "name": "organize_actors"}]
    dispatch = Mock(return_value={"ok": True})
    monkeypatch.setattr(facade, "_run_controlled_python_callable", dispatch)
    assert facade.indexed_tool_schema(name)["tool"]["input_schema"]["properties"]["actor_specs"]["type"] == "array"
    for args, kwargs in [
        ([[{"query": "A", "folder": 2}]], {}),
        ([], {"actor_specs": [{"query": "A", "folder": "Valid"}], "unknown": 2}),
        ([[{"query": "A", "folder": "Valid"}]], {"actor_specs": []}),
    ]:
        assert not facade.run_indexed_tool(name, args, kwargs, approved=True)["ok"]
    dispatch.assert_not_called()
    args = [[{"query": "A", "folder": "Valid"}], False]
    assert facade.run_indexed_tool(name, args, approved=True)["ok"]
    assert dispatch.call_args.kwargs["args"] == args
