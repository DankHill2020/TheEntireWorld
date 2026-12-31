from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest

from reasoning_runtime.engine.request_context import RequestContext
from tech_connector.engine.providers import ActionGraphProvider
from tech_connector.services.action_execution_engine import ExecutionContext, _handle_execute_dcc
from tech_connector.services.prompt.prompt_execution_context_service import (
    _is_verified_dcc_capability, _native_schema_requests, _validate_planning_result,
)


def native_params():
    return {"steps":[{"id":"data", "action":"get", "path":"bpy", "member":"data", "expect":{"op":"not_none"}}]}


def evidence(port=7021):
    return [{"source":"live_native_api", "kind":"dcc_native_api_schema",
             "metadata":{"host":"blender", "path":"bpy", "session_port":port},
             "value":{"ok":True,"native_api":{"path":"bpy"}}}]


def test_native_plan_requires_live_schema_readback_and_matching_session():
    params = native_params()
    assert not _is_verified_dcc_capability({"host":"blender"}, "native_api.transaction", params)
    assert _is_verified_dcc_capability({"host":"blender"}, "native_api.transaction", params, context_candidates=evidence())
    assert params["session_port"] == 7021
    assert not _is_verified_dcc_capability({"host":"blender"}, "native_api.transaction", params, context_candidates=evidence(7022))
    unchecked = {"steps":[{"action":"get", "path":"bpy", "member":"data"}]}
    assert not _is_verified_dcc_capability({"host":"blender"}, "native_api.transaction", unchecked, context_candidates=evidence())


def test_missing_native_schema_is_requested_automatically():
    plan = {"host":"blender", "function_calls":[{"action_type":"execute_dcc", "arguments":{
        "host":"blender", "operation":"native_api.transaction", "params":native_params()}}]}
    requests = _native_schema_requests(plan, [])
    assert requests[0]["target"] == "bpy"
    assert requests[0]["host"] == "blender"
    assert _native_schema_requests(plan, evidence()) == []


def test_all_planned_dcc_stages_reach_the_action_graph():
    calls = [
        {"action_type":"execute_dcc", "arguments":{"host":"blender", "operation":"material.create", "params":{"material_name":"Blue"}}, "reason":"Create material"},
        {"action_type":"execute_dcc", "arguments":{"host":"blender", "operation":"material.assign", "params":{"material_name":"Blue", "objects":["Door"]}}, "reason":"Assign material"},
    ]
    plan = {"host":"blender", "primary_route":"dcc_execute", "confidence":0.99, "function_calls":calls}
    cleaned = _validate_planning_result(plan, [{"action_type":"execute_dcc"}], {}, original_prompt="In Blender create a material then assign it to Door")
    assert cleaned["primary_route"] == "action_graph"
    assert len(cleaned["function_calls"]) == 2
    graph = ActionGraphProvider()._plan_from_route_decision(RequestContext(text="Build the door"), {"execution_context":{"planning_result":cleaned}})
    assert len(graph["actions"]) == 2
    assert graph["actions"][1]["depends_on"] == ["planned_1"]
    assert all(row["requires_approval"] for row in graph["actions"])


def test_native_preview_never_calls_host_and_execution_keeps_failure_details():
    action = {"args":{"host":"blender", "operation":"native_api.transaction", "params":native_params()}}
    preview = _handle_execute_dcc(action, ExecutionContext(dry_run=True))
    assert preview["ok"] and preview["mutations_executed"] is False
    assert _handle_execute_dcc(action, ExecutionContext())["status"] == "approval_required"
    expected = {"ok":False,"failed_step":{"step":2},"recovery":{"status":"restored"}}
    facade = SimpleNamespace(run_native_transaction=lambda *args, **kwargs: expected)
    context = ExecutionContext(approved=True, services={"host_mcp_facade_factory":lambda host:facade})
    assert _handle_execute_dcc(action, context) == expected


def test_installation_denial_is_preserved():
    action = {"args":{"host":"blender", "operation":"native_api.transaction", "params":native_params()}}
    context = ExecutionContext(approved=True, app_service=SimpleNamespace(settings={"dcc_native_transactions_enabled":False}))
    assert _handle_execute_dcc(action, context)["status"] == "disabled"


def test_explicit_constraints_survive_incomplete_semantic_output():
    from tech_connector.services.prompt.request_language_contract_service import compile_request_language_contract
    prompt="In Blender create a blue door. The handle must follow the door."
    contract=compile_request_language_contract(prompt,semantic_resolver=lambda *args:{"action":"generate","constraints":[]})
    assert "The handle must follow the door." in contract.constraints


@pytest.mark.parametrize("stays_at_discovery", [False, True])
def test_development_planner_continues_after_api_discovery(monkeypatch, stays_at_discovery):
    from tech_connector.services.prompt import prompt_execution_context_service as service
    base={"host":"blender","interpreted_request":"Create a blue material in Blender", "primary_route":"dcc_execute",
          "steps":[{"action":"execute","objective":"Create material"}],"confidence":.99}
    discover={**base,"function_calls":[{"action_type":"resolve_dcc_capability","arguments":{"host":"blender","request":"Create a blue material"}}]}
    execute_plan={**base,"function_calls":[{"action_type":"execute_dcc","arguments":{"host":"blender","operation":"material.create","params":{"material_name":"Blue"}}}]}
    packets=[]
    def model(packet):
        packets.append(copy.deepcopy(packet))
        return copy.deepcopy(discover if stays_at_discovery or len(packets)==1 else execute_plan)
    monkeypatch.setattr(service,"_cached_planning_model_json",model)
    monkeypatch.setattr(service,"_mcp_prompt_context",lambda *args:{})
    monkeypatch.setattr(service,"_action_catalog",lambda:[{"action_type":"execute_dcc"},{"action_type":"query_dcc"},{"action_type":"resolve_dcc_capability"}])
    monkeypatch.setattr("tech_connector.services.dcc_development_context_service.read_development_context", lambda *args, **kwargs: {
        "ok": True, "safe_to_bind": True, "host": "blender", "session_port": 24521,
        "scene_identity": {"pid": 123}, "target_names": [], "material_names": ["Blue"],
        "fingerprints": {"material:Blue": "absent"}})
    plan,_=service.plan_prompt_with_context("Create a blue material in Blender",
        {"host":"blender","primary_route":"dcc_execute","live_host_execution_requested":True,"confidence":.99}, {}, {}, [], {})
    assert len(packets)>=2
    if stays_at_discovery:
        assert plan["planning_failure"]
    else:
        assert plan["function_calls"][0]["action_type"]=="execute_dcc"


def test_unreal_graph_compile_failure_is_not_reported_as_success(monkeypatch):
    import sys
    from unreal_tools import blueprint
    editor = SimpleNamespace(list_all_nodes=lambda:[SimpleNamespace(get_name=lambda:"Entry")])
    unreal = SimpleNamespace(BlueprintEditorLibrary=SimpleNamespace(
        list_member_variable_names=lambda bp:[], compile_blueprint=lambda bp:False),
        EditorAssetLibrary=SimpleNamespace(save_loaded_asset=lambda *args:pytest.fail("A failed compile must not be saved")))
    monkeypatch.setitem(sys.modules, "unreal", unreal)
    monkeypatch.setattr(blueprint, "_load_blueprint", lambda *args:object())
    monkeypatch.setattr(blueprint, "_graph_editor", lambda *args:editor)
    with pytest.raises(RuntimeError, match="compilation failed"):
        blueprint._apply_graph_spec_impl("/Game/Door", "EventGraph", {"nodes":[{"id":"Entry","palette_action":"Entry"}], "links":[]})


def test_jira_search_never_substitutes_example_tasks(monkeypatch):
    from tech_connector.services.application_command_service import ApplicationCommandService
    monkeypatch.setattr("tech_connector.services.atlassian_service.search_jira_issues", lambda *args, **kw:(True,[],""))
    monkeypatch.setattr("tech_connector.services.atlassian_service.search_confluence_pages", lambda *args, **kw:(False,[],"not connected"))
    monkeypatch.setattr("tech_connector.services.clickup_service.search_clickup_tasks", lambda *args, **kw:(False,[],"not connected"))
    service = ApplicationCommandService.__new__(ApplicationCommandService)
    service.app_service = SimpleNamespace(settings={})
    result = service.search_existing_tasks_and_docs({"jql":"project = KAN"})
    assert result["ok"]
    assert result["jira_issues"] == [] and result["confluence_pages"] == [] and result["clickup_tasks"] == []
