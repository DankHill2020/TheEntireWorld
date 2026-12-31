from types import SimpleNamespace
import copy

import pytest

from tech_connector.services.action_execution_engine import ActionExecutionEngine, ExecutionContext
from tech_connector.services.dcc_execution_repair_service import DccExecutionRepairService


def case():
    steps = [
        {"id":"obj", "action":"call", "path":"bpy.data.objects.get", "args":["TC_Repair"], "read_only":True},
        {"action":"set", "target_ref":"obj", "member":"location", "value":[1,2]},
        {"action":"get", "target_ref":"obj", "member":"location", "expect":{"op":"approx","value":[1,2,0]}},
    ]
    action = {"id":"build", "type":"execute_dcc", "args":{"host":"blender", "operation":"native_api.transaction", "params":{"steps":steps,"session_port":7021}}}
    receipt = {"failed_step":{"step":2,"error":"sequences of dimension 0 should contain 3 items, not 2"},
               "recovery":{"status":"restored","coverage_complete":True}}
    result = {"raw_result":{"result":receipt}}
    facade = SimpleNamespace(select_session=lambda port:{"ok":True})
    context = ExecutionContext(approved=True, services={"host_mcp_facade_factory":lambda host:facade})
    return action, result, context


def test_parameter_repair_preserves_target_and_acceptance_checks():
    action,result,context=case()
    original=copy.deepcopy(action)
    service=DccExecutionRepairService(model_json=lambda *a,**kw:{"can_repair":True,"reason":"Supply XYZ.","patch":{"value":[1,2,0]}})
    repaired=service.repair_action(action,result,context)
    assert repaired["ok"]
    assert action==original
    changed=ActionExecutionEngine()._apply_repair(action,repaired)
    assert changed["args"]["params"]["steps"][1]["value"]==[1,2,0]
    assert changed["args"]["params"]["steps"][2]["expect"]==original["args"]["params"]["steps"][2]["expect"]
    assert changed["args"]["params"]["session_port"]==7021
    from tech_connector.services.dcc_execution_repair_service import _repair_response_schema
    value_schema=_repair_response_schema(action["args"]["params"]["steps"][1],action["args"]["params"]["steps"])["properties"]["patch"]["properties"]["value"]
    assert value_schema["type"]=="array" and value_schema["maxItems"]==3


@pytest.mark.parametrize("mode",["incomplete","no_approval","cancelled","changed_target","unchanged","weakened_check"])
def test_unsafe_repair_never_replays(mode):
    action,result,context=case()
    proposal={"can_repair":True,"patch":{"value":[1,2,0]}}
    if mode=="incomplete": result["raw_result"]["result"]["recovery"]["status"]="incomplete"
    if mode=="no_approval": context.approved=False
    if mode=="cancelled": context.cancellation_token.cancel()
    if mode=="changed_target": proposal["patch"]={"value":"OtherObject"}
    if mode=="unchanged": proposal["patch"]={"value":[1,2]}
    if mode=="weakened_check": proposal["patch"]={"expect":{"op":"truthy"}}
    service=DccExecutionRepairService(model_json=lambda *a,**kw:proposal)
    assert service.repair_action(action,result,context)["ok"] is False


def test_reasoning_tier_change_does_not_repeat_the_failed_edit():
    from tech_connector.services.action_execution_engine import ActionHandler, ActionHandlerRegistry
    calls=[]
    registry=ActionHandlerRegistry()
    def execute(action,context):
        calls.append(action["args"]["value"])
        return {"ok":False,"failure_category":"outcome_failure","error":"Wrong value"} if action["args"]["value"]==1 else {"ok":True}
    registry.register(ActionHandler("example", "test", mutability="dcc_mutation",execute_fn=execute,
        repair_fn=lambda *a:{"ok":True,"args":{"value":2}}))
    report=ActionExecutionEngine(registry).execute_action({"id":"x","type":"example","args":{"value":1}},ExecutionContext(approved=True))
    assert report["ok"]
    assert calls==[1,2]


def test_reviewed_graph_executes_without_replanning(monkeypatch):
    from tech_connector.engine.request_engine import RequestEngine
    from reasoning_runtime.engine.request_context import RequestContext
    graph={"goal":"Build","actions":[{"id":"s","type":"search_project","args":{"query":"cube"}}]}
    seen=[]
    def execute(self,plan,context):
        seen.append((plan,context))
        return {"ok":True,"status":"completed"}
    monkeypatch.setattr(ActionExecutionEngine,"execute_plan",execute)
    monkeypatch.setattr(RequestEngine,"_prepare_jira_task",lambda *a:pytest.fail("Reviewed graphs revalidate their stored task snapshot inside execute_plan, without reloading the full task"))
    result=RequestEngine().process(RequestContext(text="Build",extras={"reviewed_action_graph":graph,"action_graph_approval_granted":True}))
    assert result.action=="action_graph_execution"
    assert seen[0][0]==graph and seen[0][1].approved
    assert seen[0][1].window is None


@pytest.fixture
def conditional_actions(monkeypatch):
    from tech_connector.services import action_execution_engine as engine

    calls = []
    registry = engine.ActionHandlerRegistry()

    def run(action, context):
        calls.append(action["id"])
        return {"ok": True, "result": {"eligible": False}}

    registry.register(engine.ActionHandler("inspect_target", "test", execute_fn=run))
    registry.register(engine.ActionHandler("update_target", "test", mutability="dcc_mutation", execute_fn=run))
    monkeypatch.setattr(engine, "default_action_handler_registry", lambda: registry)
    monkeypatch.setattr(ActionExecutionEngine, "_pipeline_preflight", lambda *a, **kw: {"ready": True})
    graph = {"actions": [
        {"id": "inspect", "type": "inspect_target"},
        {"id": "edit", "type": "update_target", "depends_on": ["inspect"]},
    ]}
    return graph, calls


@pytest.mark.parametrize("guard", [
    {"conditional_on": "inspect"},
    {"conditional_on": "inspect", "condition_kind": "unless"},
    {"metadata": {"condition_kind": "else"}},
])
def test_reviewed_conditional_write_requires_a_resolved_branch(conditional_actions, guard):
    from reasoning_runtime.engine.request_context import RequestContext
    from tech_connector.engine.request_engine import RequestEngine

    graph, calls = conditional_actions
    graph["actions"][1].update(guard)
    # A prior run, graph or caller can supply these hints. None is proof for this revision.
    claims = {"completed_goal_ids": ["inspect"], "condition_outcomes": {"inspect": True}}
    graph.update(claims)
    result = RequestEngine().process(RequestContext(text="Check eligibility before updating", extras={
        "reviewed_action_graph": graph, "action_graph_approval_granted": True, **claims,
    }))
    report = result.metadata["report"]
    assert calls == []
    assert report["status"] == "rejected"
    assert "conditional" in " ".join(report["validation"]["errors"]).lower()


@pytest.mark.parametrize("view", ["goal_graph", "task_graph"])
def test_saved_guard_cannot_disappear_during_action_compilation(conditional_actions, view):
    graph, calls = conditional_actions
    graph[view] = {"goals": [{"goal_id": "inspect"},
                             {"goal_id": "edit", "conditional_on": "inspect", "condition_kind": "if"}]}
    report = ActionExecutionEngine().execute_plan(graph, ExecutionContext(approved=True))
    assert report["status"] == "rejected"
    assert calls == []


def test_direct_retry_cannot_use_a_stale_receipt_as_branch_evidence(conditional_actions):
    graph, calls = conditional_actions
    action = dict(graph["actions"][1], conditional_on="inspect", condition_kind="if")
    result = ActionExecutionEngine().execute_action(
        action, ExecutionContext(approved=True), previous_results={"inspect": {"ok": True, "result": True}})
    assert not result["ok"] and result["retryable"] is False
    assert calls == []


def test_unconditional_dependencies_still_run_in_order(conditional_actions):
    graph, calls = conditional_actions
    report = ActionExecutionEngine().execute_plan(graph, ExecutionContext(approved=True))
    assert report["status"] == "completed"
    assert calls == ["inspect", "edit"]


def test_unresolved_branch_stops_before_live_preflight(conditional_actions, monkeypatch):
    graph, calls = conditional_actions
    graph["actions"][1]["conditional_on"] = "inspect"
    engine = ActionExecutionEngine()
    monkeypatch.setattr(engine, "_pipeline_preflight", lambda *a, **kw: pytest.fail("unexpected host probe"))
    report = engine.preflight_plan(graph, ExecutionContext(policy={"pipeline_live_preflight": "required"}))
    assert not report["valid"]
    assert not report["pipeline_preflight"]["ready"]
    assert calls == []


def test_planner_timeout_does_not_become_a_capability_acquisition(monkeypatch):
    from tech_connector.services.prompt import prompt_execution_context_service as service
    monkeypatch.setattr(service,"_cached_planning_model_json",lambda packet:{})
    monkeypatch.setattr(service,"_mcp_prompt_context",lambda *args:{})
    plan,_=service.plan_prompt_with_context("Build a curved wall in Blender",
        {"host":"blender","mutation_requested":True,"live_host_execution_requested":True}, {}, {}, [], {})
    assert plan["planning_failure"]
    assert not plan["function_calls"]
    assert "capability_gap" not in plan


def test_code_edit_mentioning_maya_keeps_the_coding_planner():
    from tech_connector.services.prompt.prompt_execution_context_service import _live_dcc_planning
    assert not _live_dcc_planning({"host":"maya","primary_route":"target_discovery","mutation_requested":True})
    assert _live_dcc_planning({"host":"maya","primary_route":"dcc_execute","mutation_requested":True})


def test_native_tools_are_disclosed_only_after_live_schema_discovery():
    from tech_connector.services.prompt.prompt_execution_context_service import _dcc_planning_response_schema
    packet={"semantic_hypothesis":{"host":"blender"},"context_candidates":[]}
    def tools(schema):
        return [row["properties"]["arguments"]["properties"].get("operation",{}).get("const")
                for row in schema["properties"]["function_calls"]["items"]["oneOf"]]
    assert "native_api.transaction" not in tools(_dcc_planning_response_schema(packet))
    packet["context_candidates"].append({"source":"live_native_api","value":{"ok":True,"native_api":{"path":"bpy.data"}}})
    assert "native_api.transaction" in tools(_dcc_planning_response_schema(packet))


def test_jira_change_blocks_both_preview_and_execution(monkeypatch):
    from tech_connector.services.action_execution_engine import ActionHandler, ActionHandlerRegistry
    called=[]
    registry=ActionHandlerRegistry()
    registry.register(ActionHandler("inspect", "test",execute_fn=lambda *a:called.append(True)))
    engine=ActionExecutionEngine(registry)
    monkeypatch.setattr(engine,"_pipeline_preflight",lambda *a,**kw:{"ready":True})
    monkeypatch.setattr("tech_connector.services.jira_task_context_service.validate_jira_task_revision",
                        lambda *a:{"ok":False,"error":"Task changed"})
    graph={"jira_task_snapshot":{"revision":"old"},"actions":[{"id":"a","type":"inspect","args":{}}]}
    assert not engine.preflight_plan(graph)["valid"]
    assert engine.execute_plan(graph,ExecutionContext(approved=True))["status"]=="preflight_failed"
    assert called==[]


def test_same_port_with_changed_project_is_not_the_original_session():
    graph={"dcc_session_ports":{"unreal":12347},"host_session_snapshot":{"session_id":"old","scene":"LevelA"}}
    facade=SimpleNamespace(sessions=lambda:{"sessions":[{"ok":True,"port":12347,"session_id":"new","scene":"LevelB"}]})
    context=ExecutionContext(services={"host_mcp_facade_factory":lambda host:facade})
    result=ActionExecutionEngine._session_preflight(graph,context)
    assert not result["ok"]
    assert set(result["changed_fields"])=={"session_id","scene"}


def test_only_declared_idempotent_duplicate_calls_are_collapsed():
    from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls
    def call(operation):
        return {"action_type":"execute_dcc","arguments":{"host":"blender","operation":operation,"params":{"name":"Wall"}}}
    create=call("modeling.create_procedural_wall")
    move=call("scene.move")
    plan=_normalise_idempotent_dcc_calls({"function_calls":[create,create,move,move]})
    assert len([call for call in plan["function_calls"] if call["action_type"]=="execute_dcc"])==3
    assert plan["function_calls"][1:3]==[move,move]
    assert plan["function_calls"][-1]["arguments"]["operation"]=="modeling.inspect_procedural_wall"


def test_nested_bridge_json_remains_structured_and_failures_are_not_hidden():
    import json
    from tech_connector.game_engine.integration.pipeline_operation_runtime_service import _unwrap
    body={"ok":True,"controls":{"height":4.0}}
    assert _unwrap({"result":json.dumps(json.dumps(body))})==body
    failed={"ok":False,"error":"Geometry is empty"}
    with pytest.raises(RuntimeError,match="Geometry is empty"):
        _unwrap({"ok":True,"result":json.dumps(json.dumps(failed))})
    meaningful={"ok":True,"asset":"Door","result":{"vertices":200}}
    assert _unwrap(meaningful)==meaningful
    canonical={"ok":True,"request_id":"id","operation":"execute_python","label":"dynamic_python",
               "result":json.dumps(body),"raw":json.dumps([True,{"ok":True,"error":None}]),"errors":[],"error":None,"endpoint":"http://localhost"}
    assert _unwrap(canonical)==body
    canonical.update(python_ok=True,python_runner={"ok":True},bootstrap={"ready":True},dynamic_exec_function="helper")
    assert _unwrap(canonical)==body
    from tech_connector.services.action_execution_engine import _collect_error_text
    assert _collect_error_text(canonical)==""
    assert _collect_error_text(json.dumps({"ok":True,"result":{"ok":False,"error":"Asset locked"}}))=="Asset locked"


def test_typed_material_arguments_reject_invented_refs_before_host_execution():
    from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments
    errors=validate_dcc_operation_arguments("unreal","material.create_parameterized_pbr",{
        "asset_path":{"$ref":"1"},"roughness":{"$ref":"2"},"base_color":{"r":0,"g":0,"b":1}})
    assert len(errors)==3
    assert validate_dcc_operation_arguments("unreal","material.create_parameterized_pbr",{
        "asset_path":"/Game/Test/M_Blue","roughness":.25,"metallic":.8,"base_color":[0,0,1,1]})==[]
    graph={"actions":[{"id":"x","type":"execute_dcc","args":{"host":"unreal","operation":"material.create_parameterized_pbr", "params":{"asset_path":{"$ref":"1"}}}}]}
    assert not ActionExecutionEngine().validate_plan(graph)["valid"]
    assert validate_dcc_operation_arguments("blender","modeling.create_procedural_wall",{"height":None,"style":None})==[]


def test_planner_reuses_context_buckets_and_never_truncates_full_task_requirements(monkeypatch):
    from tech_connector.services.prompt import prompt_execution_context_service as service
    assert service._planner_context_size(4500,8192)==service._planner_context_size(5200,8192)
    monkeypatch.setattr("tech_connector.services.llm_router_service.current_model_provider_route",lambda:None)
    monkeypatch.setattr("tech_connector.services.llm_router_service.resolve_llm_provider_route",lambda *a:SimpleNamespace(cloud_active=False))
    monkeypatch.setattr("tech_connector.services.llm_router_service.generate_llm_response",lambda *a,**kw:pytest.fail("Oversized requirements must not be silently truncated and sent to the local model"))
    packet={"raw_prompt":"Build the task in Blender","settings":{"model":"ollama:qwen3.5:4b","ollama_max_num_ctx":4096},
            "semantic_hypothesis":{"host":"blender","live_host_execution_requested":True},
            "context_candidates":[{"kind":"jira_task_requirements","value":"Required behavior. "*5000}]}
    assert service._model_json(service._PLANNING_SYSTEM,packet)=={}
    assert "not truncated" in packet["_model_failure"]


def test_public_development_api_requires_full_jira_context_before_host_discovery(monkeypatch):
    from tech_connector.api import TechConnectorHeadlessAPI
    from tech_connector.engine.request_engine import RequestEngine
    from reasoning_runtime.engine.progress_events import EngineResult
    api=TechConnectorHeadlessAPI.__new__(TechConnectorHeadlessAPI)
    api._require_unlocked=lambda:None
    api.settings={};api.project_root=""
    monkeypatch.setattr(RequestEngine,"_prepare_jira_task",lambda self,ctx:(ctx,EngineResult(
        action="answer",label="Connect Jira",text="Full task context is required",metadata={"result_type":"jira_context_incomplete"})))
    monkeypatch.setattr("tech_connector.services.host_mcp_facade_service.HostMcpFacade",lambda *a,**kw:pytest.fail("No host work before full task context"))
    result=api.plan_development("Implement KAN-42 in Blender",host="blender")
    assert result["status"]=="context_required"


def test_registered_inspection_repair_reapplies_only_the_approved_source(monkeypatch):
    from reasoning_runtime.engine.request_context import RequestContext
    from tech_connector.engine.providers import ActionGraphProvider
    from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls
    from tech_connector.services import action_execution_engine as module
    plan=_normalise_idempotent_dcc_calls({"function_calls":[{"action_type":"execute_dcc","arguments":{
        "host":"blender","operation":"modeling.create_procedural_wall","params":{"name":"Wall","height":4,"style":1,"thickness":.3}}}]})
    graph=ActionGraphProvider()._plan_from_route_decision(RequestContext(text="Build wall"),{"execution_context":{"planning_result":plan}})
    calls=[];inspections=0
    def execute(action,context,**kwargs):
        nonlocal inspections
        op=action["args"]["operation"]; calls.append(op)
        if op=="modeling.inspect_procedural_wall":
            inspections+=1
            return module._synchronous_dcc_receipt("blender",op,{"object":"Wall",
                "controls":{"height":2 if inspections==1 else 4,"thickness":.3,"style":1},
                "material_style_matches":True}, mutating=False)
        return {"ok":True}
    monkeypatch.setattr(module,"_handle_execute_dcc",execute)
    monkeypatch.setattr(ActionExecutionEngine,"_pipeline_preflight",lambda *a,**kw:{"ready":True})
    report=ActionExecutionEngine().execute_plan(graph,ExecutionContext(approved=True))
    assert report["status"]=="completed"
    assert calls==["modeling.create_procedural_wall","modeling.inspect_procedural_wall","modeling.create_procedural_wall","modeling.inspect_procedural_wall"]
    assert report["results"]["planned_2"]["repair_history"]
    # A query cannot smuggle in an unrelated writer as its recovery action.
    graph["actions"][1]["args"]["params"]["name"]="OtherWall"
    assert not ActionExecutionEngine().validate_plan(graph)["valid"]


def test_selected_graph_session_is_kept_even_when_preflight_has_no_new_ports(monkeypatch):
    from tech_connector.services import action_execution_engine as module
    seen=[]
    monkeypatch.setattr(module,"_handle_execute_dcc",lambda action,context,**kw:
        seen.append(dict(context.policy["dcc_session_ports"])) or {"ok":True})
    monkeypatch.setattr(ActionExecutionEngine,"_pipeline_preflight",lambda *a,**kw:{"ready":True,"resolved_session_ports":{}})
    graph={"dcc_session_ports":{"blender":7021},"actions":[{"id":"x","type":"execute_dcc","args":{
        "host":"blender","operation":"modeling.create_procedural_wall","params":{"name":"Wall"}}}]}
    report=ActionExecutionEngine().execute_plan(graph,ExecutionContext(approved=True))
    assert report["status"]=="completed" and seen==[{"blender":7021}]


@pytest.mark.parametrize("cancelled",[False,True])
def test_approved_plan_waits_for_preparation_to_finish_without_losing_or_reusing_approval(cancelled):
    from tech_connector.app.main_window_chat_capability_mixin import MainWindowChatCapabilityMixin
    callbacks=[];resumed=[];deleted=[];running=[True]
    finished=SimpleNamespace(connect=lambda callback:callbacks.append(callback),disconnect=lambda callback:callbacks.remove(callback))
    worker=SimpleNamespace(isRunning=lambda:running[0],finished=finished,deleteLater=lambda:deleted.append(True))
    window=SimpleNamespace(_pending_action_graph={"goal":"Build"},request_preparation_worker=worker,
        _apply_pending_action_graph=lambda **kwargs:resumed.append(kwargs))
    MainWindowChatCapabilityMixin._apply_pending_action_graph(window,approved=True,defer_until_finished=True)
    assert not resumed
    callback=callbacks[0]
    if cancelled:window._pending_action_graph=None
    running[0]=False
    callback();callback()
    assert resumed==([] if cancelled else [{"approved":True}])
    assert deleted==[True] and window.request_preparation_worker is None


def test_background_navigation_returns_ui_work_instead_of_touching_widgets():
    from tech_connector.services.action_execution_engine import _handle_open_file,_handle_open_symbol
    context=ExecutionContext(policy={"defer_editor_navigation":True})
    opened=_handle_open_file({"args":{"path":"C:/depot/tools/example.py"}},context)
    assert opened["ui_action"]=={"type":"open_file","path":"C:/depot/tools/example.py","line":1}
    symbol=_handle_open_symbol({"args":{"symbol":{"file_path":"C:/depot/tools/example.py","lineno":42}}},context)
    assert symbol["ui_action"]["line"]==42 and symbol["ok"]


def test_building_a_wall_preserves_existing_authored_materials():
    from blender_tools.procedural import _material
    material=SimpleNamespace(diffuse_color=(1,0,0,1),roughness=.8,metallic=.2)
    bpy=SimpleNamespace(data=SimpleNamespace(materials=SimpleNamespace(get=lambda name:material,
        new=lambda name:pytest.fail("An existing authored material must not be recreated"))))
    assert _material(bpy,"ArtistMetal",(.1,.2,.3),.9,.1) is material
    assert material.diffuse_color==(1,0,0,1) and material.roughness==.8 and material.metallic==.2


def test_typed_bridge_execution_never_guesses_between_open_sessions():
    from tech_connector.game_engine.integration.pipeline_operation_runtime_service import _single_session_port
    bridge=SimpleNamespace(find_ports=lambda:[7021,7022])
    with pytest.raises(RuntimeError,match="Select the target session"):
        _single_session_port(bridge,None,"blender")
    assert _single_session_port(bridge,7022,"blender")==7022
    assert _single_session_port(SimpleNamespace(find_ports=lambda:[7021]),None,"blender")==7021


@pytest.mark.parametrize("requested,observed,passed",[
    ([.18,.35,.8],[.18,.35,.8,1],True),
    ([.18,.35,.8,1],[.18,.35,.8,1],True),
    ([.18,.35,.8],[.9,.1,.1,1],False),
    ([.18,.35,.8,.4],[.18,.35,.8,1],False),
])
def test_material_inspection_checks_requested_rgb_and_alpha(requested,observed,passed):
    from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls
    plan=_normalise_idempotent_dcc_calls({"function_calls":[{"action_type":"execute_dcc","arguments":{
        "host":"unreal","operation":"material.create_parameterized_pbr",
        "params":{"asset_path":"/Game/Test/M_Blue","base_color":requested}}}]})
    checks=[row for row in plan["function_calls"][-1]["expected_outcomes"] if row["path"].endswith("BaseColor")]
    assert len(checks)==1
    results=ActionExecutionEngine()._validate_expected_outcomes({},
        {"result":{"parameter_defaults":{"BaseColor":observed}}},SimpleNamespace(expected_outcomes=checks))
    assert results[0]["passed"] is passed


def test_wall_inspection_checks_radius_path_length_and_actual_coordinates():
    from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls
    plan=_normalise_idempotent_dcc_calls({"function_calls":[{"action_type":"execute_dcc","arguments":{
        "host":"blender","operation":"modeling.create_procedural_wall",
        "params":{"name":"Wall","corner_radius":2,"path_points":[[0,0,0],[4,0,0],[4,4,0]]}}}]})
    checks=plan["function_calls"][-1]["expected_outcomes"]
    good=ActionExecutionEngine()._validate_expected_outcomes({},
        {"result":{"controls":{"corner_radius":2},"path_points":3,"path_coordinates":[[0,0,0],[4,0,0],[4,4,0]],"material_style_matches":True}},SimpleNamespace(expected_outcomes=checks))
    bad=ActionExecutionEngine()._validate_expected_outcomes({},
        {"result":{"controls":{"corner_radius":0},"path_points":2,"path_coordinates":[[0,0,0],[4,0,0]],"material_style_matches":False}},SimpleNamespace(expected_outcomes=checks))
    assert len(good)==4 and all(row["passed"] for row in good)
    assert not any(row["passed"] for row in bad)
    changed=ActionExecutionEngine()._validate_expected_outcomes({},
        {"result":{"controls":{"corner_radius":2},"path_points":3,"path_coordinates":[[.5,0,0],[4,0,0],[4,4,0]],"material_style_matches":True}},SimpleNamespace(expected_outcomes=checks))
    assert [row["expected"]["path"] for row in changed if not row["passed"]] == ["result.path_coordinates"]


@pytest.mark.parametrize("repair_needed",[False,True])
def test_generated_parameter_references_are_resolved_in_independent_checks(monkeypatch,repair_needed):
    from reasoning_runtime.engine.request_context import RequestContext
    from tech_connector.engine.providers import ActionGraphProvider
    from tech_connector.services.action_execution_engine import ActionHandler,default_action_handler_registry
    from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls
    from tech_connector.services import action_execution_engine as module
    plan=_normalise_idempotent_dcc_calls({"function_calls":[
        {"action_type":"query_dcc","arguments":{"host":"unreal","operation":"material.inspect",
            "params":{"asset_path":"/Game/Test/M_Source"}}},
        {"action_type":"execute_dcc","arguments":{
            "host":"unreal","operation":"material.create_parameterized_pbr","params":{
                "asset_path":"/Game/Test/M_Blue","base_color":{"from_action":"planned_1","result_path":"parameter_defaults.BaseColor"}}}}]})
    graph=ActionGraphProvider()._plan_from_route_decision(RequestContext(text="Build blue material"),{"execution_context":{"planning_result":plan}})
    assert len(graph["actions"]) == 3, graph
    registry=default_action_handler_registry()
    seen=[]; inspections=0
    def execute(action,context,**kwargs):
        nonlocal inspections
        if action["id"] == "planned_1":
            return {"ok":True,"result":{"parameter_defaults":{"BaseColor":[.18,.35,.8]}}}
        if action["type"]=="execute_dcc":
            seen.append(action["args"]["params"]["base_color"])
            return {"ok":True}
        inspections+=1
        color=[.9,.1,.1,1] if repair_needed and inspections==1 else [.18,.35,.8,1]
        return module._synchronous_dcc_receipt("unreal","material.inspect",{"asset_path":"/Game/Test/M_Blue",
            "parameter_defaults":{"BaseColor":color,"Roughness":.5,"Metallic":0}}, mutating=False)
    monkeypatch.setattr(module,"_handle_execute_dcc",execute)
    report=ActionExecutionEngine(registry).execute_plan(graph,ExecutionContext(approved=True))
    assert report["status"]=="completed",report
    assert seen==[[.18,.35,.8]]*(2 if repair_needed else 1)


def test_missing_acceptance_reference_blocks_host_execution(monkeypatch):
    from tech_connector.services import action_execution_engine as module
    monkeypatch.setattr(module,"_handle_execute_dcc",lambda *a,**kw:pytest.fail("Missing expected values must be resolved before host execution"))
    graph={"actions":[{"id":"inspect","type":"query_dcc","args":{
        "host":"unreal","operation":"material.inspect","params":{"asset_path":"/Game/Test/M_Blue"}},
        "expected_outcomes":[{"path":"result.parameter_defaults.Roughness","approx":{"from_action":"missing","result_path":"roughness"}}]}]}
    report=ActionExecutionEngine().execute_plan(graph,ExecutionContext())
    assert report["status"]!="completed"
