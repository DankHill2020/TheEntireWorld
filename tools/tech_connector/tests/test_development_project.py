import copy
from pathlib import Path

import pytest

from tech_connector.services.development_project_service import (
    AREAS, DevelopmentProjectService, requires_development_parts,
)
from tech_connector.services.action_execution_engine import ActionExecutionEngine, ExecutionContext


@pytest.fixture(autouse=True)
def isolated_project_context_monitor():
    """A prior test's host watcher must not run against this test's fake facade."""
    from tech_connector.services import continuous_project_context_service as context
    if context._monitor is not None:
        context._monitor.close(timeout=3)
    context._monitor=None
    yield
    if context._monitor is not None:
        context._monitor.close(timeout=3)
    context._monitor=None


def suggestion(requirement_ids):
    return {"title":"Playable prototype", "assumptions":["New isolated assets; preserve existing work"],
        "area_decisions":[{"area":area,"disposition":"planned" if area in {"levels","runtime","performance"} else "not_required",
                           "reason":"Included in this rehearsal" if area in {"levels","runtime","performance"} else "Outside this component rehearsal"} for area in AREAS],
        "stages":[
            {"id":"level","title":"Build level geometry","host":"blender","objective":"Create a four-meter wall called Wall",
             "depends_on":[],"requirement_ids":requirement_ids,"areas":["levels"],
             "checks":[{"id":"height","description":"Independently read a wall height of 4"}]},
            {"id":"integrate","title":"Runtime integration","host":"unreal","objective":"Play and measure the integrated level",
             "depends_on":["level"],"requirement_ids":[],"areas":["runtime","performance"],
             "checks":[{"id":"play","description":"Exercise gameplay and record frame times"}]}]}


@pytest.fixture
def project(tmp_path):
    service=DevelopmentProjectService(tmp_path)
    seen=[]
    def model(system, packet, **kwargs):
        seen.append(packet)
        return suggestion([row["id"] for row in packet["requirements"]])
    result=service.suggest("Build a complete game with a four-meter wall",host="unreal",model_json=model)
    assert result["ok"], result
    return service,result["project"],seen


def inspected_graph(stage_check="height"):
    return {"goal":"Inspect the height","actions":[{"id":"inspect","type":"query_dcc",
        "args":{"host":"blender","operation":"modeling.inspect_procedural_wall","params":{"name":"Wall"}},
        "development_check_ids":[stage_check],"expected_outcomes":[{"path":"result.controls.height","equals":4}]}]}


@pytest.mark.parametrize("prompt",[
    "Build a full game in Unreal", "Can you make a third person game?", "Create an entire survival horror game",
    "Make a playable game with combat and pickups", "Develop a complete game using Blender and Unreal",
    "In Unreal, build me a complete small 2D game", "Please build the whole game.",
])
def test_whole_game_requests_are_split_before_tool_planning(prompt):
    assert requires_development_parts(prompt)


@pytest.mark.parametrize("prompt",[
    "How do I build a full game?", "Create a game template", "Make a game menu", "Build a game asset",
    "In the current file write a function to build a game", "Build an editable curved wall in Blender",
    "Why does making a complete game take so long?", "Create a gameplay component",
    "Plan an Unreal tool that lets the player create spline walls while the game is running.",
    "Build a door for the game", "Build a game-specific asset", "Create a game feature",
])
def test_asset_code_and_discussion_requests_keep_their_routes(prompt):
    assert not requires_development_parts(prompt)


def test_suggestion_is_inert_and_survives_restart(project):
    service, saved, seen=project
    assert saved["status"]=="suggested"
    assert all(row["status"]=="pending" and not row["receipts"] for row in saved["stages"])
    assert DevelopmentProjectService(service.store.project_root).load(saved["id"])==saved
    part=service.next_part(saved["id"])
    assert part["stage"]["id"]=="level"
    assert "four-meter" in part["prompt"] and "height" in part["prompt"]
    assert seen[0]["raw_prompt"]==saved["brief"]


@pytest.mark.parametrize("defect",["omitted_requirement","cycle","unknown_host","missing_area","unjoined_final","unchecked"])
def test_bad_suggested_parts_never_enter_the_saved_queue(tmp_path,defect):
    service=DevelopmentProjectService(tmp_path)
    def model(system,packet,**kwargs):
        plan=suggestion([row["id"] for row in packet["requirements"]])
        if defect=="omitted_requirement": plan["stages"][0]["requirement_ids"]=[]
        if defect=="cycle": plan["stages"][0]["depends_on"]=["integrate"]
        if defect=="unknown_host": plan["stages"][0]["host"]="invented_engine"
        if defect=="missing_area": plan["area_decisions"].pop()
        if defect=="unjoined_final": plan["stages"][-1]["depends_on"]=[]
        if defect=="unchecked": plan["stages"][0]["checks"]=[]
        return plan
    result=service.suggest("Build a complete game",host="unreal",model_json=model)
    assert not result["ok"]
    assert not service.store.load().get("development_projects")


@pytest.mark.parametrize("defect",["missing_binding","bare_builder","constant_check","success_flag"])
def test_narrative_or_constant_checks_cannot_complete_a_part(project,defect):
    service,saved,_=project
    graph=inspected_graph()
    action=graph["actions"][0]
    if defect=="missing_binding": action.pop("development_check_ids")
    if defect=="bare_builder": action["type"]="execute_dcc"
    if defect=="constant_check":
        action["args"]["operation"]="native_api.transaction"
        action["args"]["params"]={"steps":[{"action":"check","value":1,"expect":{"op":"equals","value":1}}]}
        action.pop("expected_outcomes")
    if defect=="success_flag": action["expected_outcomes"]=[{"path":"result.ok","equals":True}]
    with pytest.raises(ValueError): service.bind_graph(saved["id"],"level",graph)
    assert service.load(saved["id"])["stages"][0]["status"]=="pending"


def test_changed_graph_workspace_or_concurrent_run_is_rejected_before_execution(project):
    service,saved,_=project
    graph=service.bind_graph(saved["id"],"level",inspected_graph())
    changed=copy.deepcopy(graph)
    changed["actions"][0]["args"]["params"]["name"]="OtherWall"
    with pytest.raises(ValueError,match="changed after planning"): service.validate_graph(changed)
    report=ActionExecutionEngine().execute_plan(graph,ExecutionContext(project_root=str(service.store.project_root / "other")))
    assert report["status"]=="rejected" and not report["results"]
    service.claim(graph)
    with pytest.raises(ValueError,match="already running"): service.claim(graph)
    assert service.next_part(saved["id"])["status"]=="running"


def test_anonymous_matching_value_cannot_unlock_next_part(project, monkeypatch):
    from tech_connector.services import action_execution_engine as module
    service, saved, _ = project
    graph = service.bind_graph(saved["id"], "level", inspected_graph())
    monkeypatch.setattr(module, "_handle_execute_dcc", lambda *a, **kw: {"ok":True,"result":{"controls":{"height":4}}})
    report = ActionExecutionEngine().execute_plan(graph, ExecutionContext(project_root=str(service.store.project_root)))
    assert report["development_project"]["stages"][0]["status"] == "blocked"
    assert not report["acceptance"]["verified"]


def test_actual_checked_results_unlock_next_part_and_failure_stays_blocked(project,monkeypatch):
    from tech_connector.services import action_execution_engine as module
    service,saved,_=project
    graph=service.bind_graph(saved["id"],"level",inspected_graph())
    monkeypatch.setattr(module,"_handle_execute_dcc",lambda *a,**kw:module._synchronous_dcc_receipt(
        "blender", "modeling.inspect_procedural_wall", {"controls":{"height":4}}, mutating=False))
    report=ActionExecutionEngine().execute_plan(graph,ExecutionContext(project_root=str(service.store.project_root)))
    assert report["status"]=="completed",report
    assert report["development_project"]["status"]=="in_progress"
    part=DevelopmentProjectService(service.store.project_root).next_part(saved["id"])
    assert part["stage"]["id"]=="integrate"
    assert '"observed": 4' in part["prompt"]
    final=inspected_graph("play")
    final["actions"][0]["args"]={"host":"unreal","operation":"runtime.inspect_character",
                                "params":{"character_blueprint_path":"/Game/TechConnector/Test/BP_Player"}}
    final=service.bind_graph(saved["id"],"integrate",final)
    monkeypatch.setattr(module,"_handle_execute_dcc",lambda *a,**kw:module._synchronous_dcc_receipt(
        "unreal", "runtime.inspect_character", {"controls":{"height":1}}, mutating=False))
    failed=ActionExecutionEngine().execute_plan(final,ExecutionContext(project_root=str(service.store.project_root)))
    assert failed["status"]!="completed"
    current=service.load(saved["id"])
    assert current["status"]=="blocked" and current["stages"][0]["status"]=="completed"
    assert service.next_part(saved["id"])["stage"]["id"]=="integrate"


def test_editor_inspection_does_not_claim_runtime_playability(project,monkeypatch):
    service,saved,_=project
    graph=service.bind_graph(saved["id"],"level",inspected_graph())
    from tech_connector.services import action_execution_engine as module
    monkeypatch.setattr(module, "_handle_execute_dcc",
                        lambda *a, **kw: module._synchronous_dcc_receipt(
                            "blender", "modeling.inspect_procedural_wall", {"controls":{"height":4}}, mutating=False))
    report = ActionExecutionEngine().execute_plan(graph, ExecutionContext(project_root=str(service.store.project_root)))
    assert report["development_project"]["stages"][0]["status"] == "completed"
    final=inspected_graph("play")
    final["actions"][0]["args"]={"host":"unreal","operation":"material.inspect",
        "params":{"asset_path":"/Game/TechConnector/Test/M_Example"}}
    with pytest.raises(ValueError,match="live runtime observer"):
        service.bind_graph(saved["id"],"integrate",final)


def test_dry_run_and_approval_do_not_mark_a_part_done(project,monkeypatch):
    service,saved,_=project
    graph=service.bind_graph(saved["id"],"level",inspected_graph())
    preview=ActionExecutionEngine().execute_plan(graph,ExecutionContext(project_root=str(service.store.project_root),dry_run=True))
    assert preview["status"]=="dry_run"
    assert service.load(saved["id"])["stages"][0]["status"]=="planned"


def test_no_target_default_can_sneak_into_a_reviewed_generated_plan():
    from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments
    params={"height":4}
    assert not validate_dcc_operation_arguments("blender","modeling.create_procedural_wall",params)
    assert validate_dcc_operation_arguments("blender","modeling.create_procedural_wall",params,explicit_target=True)
    graph={"actions":[{"id":"create","type":"execute_dcc","source":"canonical_prompt_plan",
        "args":{"host":"blender","operation":"modeling.create_procedural_wall","params":params}}]}
    assert not ActionExecutionEngine().validate_plan(graph)["valid"]


def test_stage_check_ids_and_real_data_references_survive_compilation():
    from reasoning_runtime.engine.request_context import RequestContext
    from tech_connector.engine.providers import ActionGraphProvider
    from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls
    create={"action_type":"execute_dcc","arguments":{"host":"blender","operation":"modeling.create_procedural_wall","params":{"name":"Wall","height":4}}}
    query={"action_type":"query_dcc","check_ids":["height"],"arguments":{"host":"blender","operation":"modeling.inspect_procedural_wall",
        "params":{"name":{"from_action":"planned_2","result_path":"name"}}},
        "expected_outcomes":[{"path":"result.controls.height","equals":4}]}
    planned=_normalise_idempotent_dcc_calls({"function_calls":[create,copy.deepcopy(create),query]})
    graph=ActionGraphProvider()._plan_from_route_decision(RequestContext(text="Build wall"),{"execution_context":{"planning_result":planned}})
    assert graph["actions"][1]["development_check_ids"]==["height"]
    assert graph["actions"][1]["args"]["params"]["name"]["from_action"]=="planned_1"


def test_native_engine_reuses_actual_editor_api_and_inspects_created_asset(tmp_path):
    graph={"goal":"Create material", "actions":[
        {"id":"create","type":"execute_dcc","args":{"host":"tech_connector","operation":"editor.create_asset",
            "params":{"type_id":"tc.material","name":"TestPromptMaterial","properties":{"roughness":0.35}}}},
        {"id":"inspect","type":"query_dcc","depends_on":["create"],
            "args":{"host":"tech_connector","operation":"editor.properties",
                "params":{"asset_id":{"from_action":"create","result_path":"asset_id"}}},
            "expected_outcomes":[{"path":"result.roughness","approx":0.35}]}]}
    report=ActionExecutionEngine().execute_plan(graph,ExecutionContext(project_root=str(tmp_path),approved=True,
        policy={"pipeline_live_preflight":"required"}))
    assert report["status"]=="completed", report
    assert list((tmp_path / "Assets").rglob("*.tcasset"))


def test_native_engine_inspection_cannot_call_mutators_or_edit_another_workspace(tmp_path):
    from tech_connector.services.action_execution_engine import _handle_execute_dcc
    action={"args":{"host":"tech_connector","operation":"editor.create_asset","params":{"type_id":"tc.material","name":"Bad"}}}
    result=_handle_execute_dcc(action,ExecutionContext(project_root=str(tmp_path),approved=True),force_query=True)
    assert not result["ok"] and not list(tmp_path.iterdir())
    action["args"]["params"]["project_root"]=str(tmp_path / "elsewhere")
    result=_handle_execute_dcc(action,ExecutionContext(project_root=str(tmp_path),approved=True))
    assert not result["ok"] and not list(tmp_path.iterdir())


def test_build_whole_game_suggests_parts_even_with_execution_approval(tmp_path,monkeypatch):
    from tech_connector.api import TechConnectorHeadlessAPI
    from tech_connector.services.prompt import prompt_execution_context_service as planner
    api=TechConnectorHeadlessAPI.__new__(TechConnectorHeadlessAPI)
    api.project_root=str(tmp_path)
    api.settings={}
    api._require_unlocked=lambda:None
    api.execute_action_graph=lambda *a,**kw:pytest.fail("A suggested game plan must not run edits")
    monkeypatch.setattr(planner,"_model_json",lambda system,packet,**kwargs:
        suggestion([row["id"] for row in packet["requirements"]]))
    result=api.build_development("Build a full game in Unreal",host="unreal",approved=True)
    assert result["status"]=="project_planned" and not result.get("graph")


def test_next_native_engine_part_uses_the_shared_planner_without_bridge_discovery(project,monkeypatch):
    from tech_connector.api import TechConnectorHeadlessAPI
    from tech_connector.services.prompt import prompt_execution_context_service as planner
    service,saved,_=project
    # Keep the mock's owned requirement consistent with its edit. A material
    # readback cannot establish the unrelated wall in the common project fixture.
    objective = "Create a material with roughness 0.35"
    saved["brief"] = objective
    for requirement in saved["requirements"]:
        if requirement["id"] in saved["stages"][0]["requirement_ids"]:
            requirement["requirement"] = objective
    saved["stages"][0].update(host="tech_connector",title="Create a material",objective=objective,
        checks=[{"id":"surface","description":"Read back roughness 0.35 from the created material"}])
    service._save(saved)
    seen=[]
    def plan(prompt, understanding, *args, **kwargs):
        seen.append((prompt,understanding))
        return {"function_calls":[
            {"action_type":"execute_dcc","arguments":{"host":"tech_connector","operation":"editor.create_asset",
                "params":{"type_id":"tc.material","name":"PromptMaterial","properties":{"roughness":0.35}}}},
            {"action_type":"query_dcc","arguments":{"host":"tech_connector","operation":"editor.properties",
                "params":{"asset_id":{"from_action":"planned_1","result_path":"asset_id"}}},
                "check_ids":["surface"],"expected_outcomes":[{"path":"result.roughness","approx":0.35}]}]}, []
    monkeypatch.setattr(planner,"plan_prompt_with_context",plan)
    # Keep both independent inference calls offline. Bind the literal from
    # the request to the proposed destination, without reading its value.
    def quantities(route, packet, limit):
        clause = next(key for key, text in packet["request_clauses"].items() if "roughness" in text)
        field = next(key for key, (_, path) in packet["fields"].items() if path.endswith(".roughness"))
        value = packet["request_clauses"][clause].split("roughness ")[1].split()[0]
        return [{"clause":clause, "field":field, "expression":value}]
    monkeypatch.setattr("tech_connector.services.prompt.quantity_review_service._propose", quantities)
    # Simulate a critic that initially overlooks controller-side readback.
    import json
    def critic(system, wire, **kwargs):
        packet = json.loads(wire)
        calls = packet["candidate_plan"]["function_calls"]
        assert "result.roughness" in calls[1]["controller_tests"][0]
        rows = {}
        for key, clause in packet["request_clauses"].items():
            read = "Read back" in clause
            rows[key] = {"status":"missing" if read and len(packet["request_clauses"]) > 1 else "covered",
                         "call_ids":["planned_2" if read else "planned_1"], "evidence":clause}
        return json.dumps({"clause_coverage":rows})
    monkeypatch.setattr("tech_connector.services.prompt.prompt_plan_verification_service._default_model_query",critic)
    monkeypatch.setattr("tech_connector.services.host_mcp_facade_service.HostMcpFacade",lambda *a:pytest.fail("The native engine does not need a DCC bridge"))
    api=TechConnectorHeadlessAPI.__new__(TechConnectorHeadlessAPI)
    api.project_root=str(service.store.project_root)
    api.settings={}
    api._require_unlocked=lambda:None
    planned=api.plan_development_part(saved["id"])
    assert planned["ok"],planned
    assert seen[0][1]["host"]=="tech_connector"
    assert len(seen) == 1
    assert planned["planning_result"]["request_plan_verification"]["rechecked_observers"] == ["c2"]
    report=ActionExecutionEngine().execute_plan(planned["graph"],ExecutionContext(project_root=api.project_root,approved=True))
    assert report["status"]=="completed",report
    assert report["development_project"]["stages"][0]["status"]=="completed"


@pytest.mark.parametrize("bad",[{},{"stages":"oops"},{"stages":["not a part",{}]}])
def test_malformed_model_breakdown_is_a_planning_failure(tmp_path,bad):
    result=DevelopmentProjectService(tmp_path).suggest("Build a full game",host="unreal",model_json=lambda *a,**kw:bad)
    assert not result["ok"] and result["status"]=="planning_failed"


def test_acknowledgement_without_measured_checks_stays_blocked(project):
    service, saved, _ = project
    graph = service.bind_graph(saved["id"], "level", inspected_graph())
    results = {action["id"]: {"ok": True} for action in graph["actions"]}
    current = service.record(graph, {"status": "completed", "results": results})
    assert current["stages"][0]["status"] == "blocked"


def test_missing_execution_observations_never_complete_a_saved_part(project):
    service,saved,_=project
    graph=service.bind_graph(saved["id"],"level",inspected_graph())
    current=service.record(graph,{"status":"completed","results":{}})
    assert current["stages"][0]["status"]=="blocked"


def test_other_host_and_changed_session_cannot_bind_to_saved_part(project):
    service,saved,_=project
    graph=inspected_graph()
    graph["host_session_snapshot"]={"host":"blender","port":7021,"pid":11,"scene":"test.blend"}
    service.bind_graph(saved["id"],"level",graph)
    changed=copy.deepcopy(graph)
    changed["host_session_snapshot"]["scene"]="other.blend"
    with pytest.raises(ValueError,match="session changed"):
        service.bind_graph(saved["id"],"level",changed)
    changed=inspected_graph()
    changed["host_session_snapshot"]=graph["host_session_snapshot"]
    changed["actions"][0]["args"]["host"]="unreal"
    with pytest.raises(ValueError,match="planned host"):
        service.bind_graph(saved["id"],"level",changed)


def test_local_editor_catalog_has_typed_arguments_and_does_not_expand_unknown_members():
    from tech_connector.services import engine_editor_operation_service as engine
    rows=engine.editor_operation_registry()
    assert rows["editor.create_asset"].input_schema["properties"]["name"]["type"]=="string"
    assert rows["editor.properties"].mutates_project is False
    assert rows["editor.create_asset"].mutates_project is True
    with pytest.raises(AttributeError): getattr(engine,"call_eval")


def test_project_execution_lease_is_nonblocking_and_releases_resources(project):
    service,_,_=project
    with service.execution_lease():
        with pytest.raises(ValueError,match="Another client"):
            with service.execution_lease():
                pytest.fail("A second client must not run the same saved work")
    with service.execution_lease():
        pass


def test_clause_classification_preserves_explicit_host_and_adds_core_game_parts(tmp_path):
    from tech_connector.services.development_project_service import _parts_from_classification, _validate_parts
    requirements=[{"id":"r1","role":"GOAL","action":"create","requirement":"Build a complete game in Unreal"},
                  {"id":"r2","role":"CONTEXT","requirement":"Use Blender to build editable flashlight props"},
                  {"id":"r3","role":"CONTEXT","requirement":"One enemy chases the player"},
                  {"id":"r4","role":"CONTEXT","requirement":"Play a sound when a fuse is picked up"}]
    raw={"r1":{"area":"project","host":"unreal"},"r2":{"area":"levels","host":"unreal"},
         "r3":{"area":"ai","host":"unreal"},"r4":{"area":"audio","host":"unreal"}}
    plan=_parts_from_classification(raw,"Build a complete game",requirements,"unreal")
    assert not _validate_parts(plan,{"r1","r2","r3","r4"},{"blender","unreal"})
    prop=next(stage for stage in plan["stages"] if "r2" in stage["requirement_ids"])
    assert prop["host"]=="blender" and "flashlight" in prop["objective"]
    assert any("player" in stage["areas"] and "camera" in stage["objective"] for stage in plan["stages"])
    enemy=next(stage for stage in plan["stages"] if "r3" in stage["requirement_ids"])
    assert "ai" in enemy["areas"] and "gameplay" in enemy["title"].lower()
    assert plan["stages"][-1]["areas"]==["runtime","performance"]


def test_unreal_playback_and_input_are_edit_operations():
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    for key in ("runtime.pie_begin","runtime.pie_end","runtime.inject_key","runtime.pie_validate"):
        assert registered_dcc_operation("unreal",key).mutates_project
    assert not registered_dcc_operation("unreal","runtime.inspect_character").mutates_project


def test_engine_static_method_keeps_its_real_first_parameter():
    from tech_connector.services.engine_editor_operation_service import editor_operation_registry
    rows=editor_operation_registry()
    assert "value" in rows["editor.validate_character_surface_material_profile"].required


def test_whole_game_chat_uses_the_active_garden_project(tmp_path,monkeypatch):
    from reasoning_runtime.engine.request_context import RequestContext
    from tech_connector.engine.request_engine import RequestEngine
    from tech_connector.services.prompt import prompt_execution_context_service as planner
    garden=tmp_path / "TCGame"
    garden.mkdir()
    context=RequestContext(text="Build a complete game in Unreal",project_roots=(str(tmp_path),),
        extras={"application_selection":{"project_root":str(garden)},"host_hint":"unreal"})
    monkeypatch.setattr(planner,"_model_json",lambda system,packet,**kwargs:
        suggestion([row["id"] for row in packet["requirements"]]))
    result=RequestEngine(settings={"model":"ollama:qwen3.5:4b"}).process(context)
    assert result.action=="development_project_plan"
    assert result.metadata["development_project"]["project_root"]==str(garden.resolve())
    assert all(stage["status"]=="pending" for stage in result.metadata["development_project"]["stages"])


def test_continue_plans_only_the_next_saved_part_without_approving_edits(project,monkeypatch):
    from types import SimpleNamespace
    from reasoning_runtime.engine.request_context import RequestContext
    from tech_connector.engine.request_engine import RequestEngine
    service,saved,_=project
    called=[]
    def api(**kwargs):
        assert kwargs["project_root"]==str(service.store.project_root)
        def next_part(project_id):
            called.append(project_id)
            return {"ok":True,"graph":inspected_graph(),"project":saved}
        return SimpleNamespace(plan_development_part=next_part)
    monkeypatch.setattr("tech_connector.api.TechConnectorHeadlessAPI",api)
    context=RequestContext(text="continue",project_roots=(str(service.store.project_root),),
        extras={"prior_result_metadata":{"development_project":saved}})
    result=RequestEngine(settings={"model":"ollama:qwen3.5:4b"}).process(context)
    assert result.action=="action_plan" and called==[saved["id"]]
    assert not result.metadata.get("approved")


def test_cancellation_leaves_a_part_unfinished_and_resumable(project,monkeypatch):
    from tech_connector.services.action_execution_engine import CancellationToken
    service,saved,_=project
    graph=service.bind_graph(saved["id"],"level",inspected_graph())
    token=CancellationToken()
    token.cancel("User stopped this part")
    monkeypatch.setattr("tech_connector.services.action_execution_engine._handle_execute_dcc",lambda *a,**kw:pytest.fail("Cancelled work must not reach the host"))
    report=ActionExecutionEngine().execute_plan(graph,ExecutionContext(project_root=str(service.store.project_root),cancellation_token=token))
    assert report["status"]!="completed"
    assert service.load(saved["id"])["stages"][0]["status"]=="blocked"
    assert service.next_part(saved["id"])["stage"]["id"]=="level"


def test_large_host_payloads_do_not_accumulate_in_project_memory(project):
    import json
    service,saved,_=project
    graph=service.bind_graph(saved["id"],"level",inspected_graph())
    checked={"ok":True,"raw_result":{"result":{"mesh_dump":"x"*1_000_000,"asset_path":"/"+"a"*50_000}},
             "validation_results":[{"passed":True,"observed":"y"*100_000}]}
    results={"inspect":checked,**{f"failed_{i}":{"ok":False,"error":"bad"*2000} for i in range(12)}}
    current=service.record(graph,{"status":"partial_failure","results":results})
    receipt=current["stages"][0]["receipts"][-1]
    assert len(json.dumps(receipt))<=16_000
    assert current["stages"][0]["status"]=="blocked"
    assert "asset_path" not in str(receipt["artifacts"])


def test_whole_game_plan_review_does_not_create_a_saved_job(tmp_path, monkeypatch):
    from reasoning_runtime.engine.request_context import RequestContext
    from tech_connector.engine.request_engine import RequestEngine
    from tech_connector.services.prompt import prompt_execution_context_service as planner

    monkeypatch.setattr(planner, "_model_json", lambda system, packet, **kw:
        suggestion([row["id"] for row in packet["requirements"]]))
    result = RequestEngine().process(RequestContext(
        text="Plan only: Build a complete horror game in Unreal", project_roots=(str(tmp_path),),
    ))
    assert result.action == "answer"
    assert result.metadata["result_type"] == "development_plan_preview"
    assert "development_project" not in result.metadata
    assert len(result.metadata["suggestion"]["stages"]) > 1
    assert not result.metadata["execution_performed"]
    assert not list(tmp_path.rglob("*.json"))
