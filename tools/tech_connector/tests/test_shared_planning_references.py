"""Cross-host read-only evidence, retrieval and shared inference budgets."""
import copy

import pytest

from tech_connector.services import dcc_development_context_service as contexts
from tech_connector.services.host_mcp_facade_service import HostMcpFacade
from tech_connector.services.prompt import planning_budget as budget
from tech_connector.services.prompt import prompt_execution_context_service as planner
from tech_connector.services.unreal import unreal_development_context_service as blueprints
from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request


def test_nested_budget_cannot_renew_or_poison_next_request(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(budget.time, "monotonic", lambda: clock[0])
    with budget.planning_budget(14):
        clock[0] += 10
        with budget.planning_budget(65):
            assert budget.seconds_left() == 4
            clock[0] += 5
            from tech_connector.services.llm_router_service import generate_llm_response
            with pytest.raises(TimeoutError, match="deadline"):
                generate_llm_response("local", "test")
        assert budget.seconds_left() == 0
    assert budget.seconds_left() is None


def test_readonly_references_have_independent_fingerprints(monkeypatch):
    refs = [{"host":host, "port":port, "targets":[name], "scene":"Workshop"}
            for port, (host, name) in enumerate([("maya","Root"),("blender","Root"),
                                                 ("unreal","/Game/Workshop/BP_Prop")], 31500)]
    monkeypatch.setattr(HostMcpFacade, "sessions", lambda self: {"sessions":[
        dict(ok=True, port=r["port"], scene="Workshop") for r in refs]})
    def read(host, *, targets, session_port, **_):
        return dict(ok=True, host=host, session_port=session_port, target_names=targets,
                    safe_to_bind=True, scene_identity={"file":host}, fingerprints={targets[0]:host})
    monkeypatch.setattr(contexts,"read_development_context",read)
    monkeypatch.setattr(blueprints,"read_blueprint_development_context",
        lambda **kw: read("unreal", targets=[kw["target"]], session_port=kw["session_port"]))
    candidates=contexts.read_reference_sessions("tech_connector",refs)
    assert all(r["value"]["reference_only"] for r in candidates)
    graph=dict(dcc_context_snapshots=contexts.context_snapshots(candidates),
               unreal_context_snapshot=blueprints.blueprint_context_snapshot(candidates))
    assert len(graph["dcc_context_snapshots"])==2
    assert contexts.retains_reference_bindings(candidates,graph)
    assert contexts.validate_context_snapshots(graph["dcc_context_snapshots"])["ok"]
    for key in graph:
        broken=copy.deepcopy(graph)
        del broken[key]
        assert not contexts.retains_reference_bindings(candidates,broken)
    def changed(*args,**kwargs):
        scene=read(*args,**kwargs)
        if args[0]=="maya":
            scene["fingerprints"]["Root"]="different file"
        return scene
    monkeypatch.setattr(contexts,"read_development_context",changed)
    assert not contexts.validate_context_snapshots(graph["dcc_context_snapshots"])["ok"]
    with pytest.raises(ValueError,match="changed"):
        contexts.read_reference_sessions("unreal",[{**refs[0],"scene":"Other"}])


@pytest.mark.parametrize("extra",[{"host":"unreal"},{"port":False},{"targets":[]},
                                  {"fingerprints":{"Box":"forged"}},{"operation":"execute"}])
def test_wrong_reference_never_reads(monkeypatch,extra):
    monkeypatch.setattr(HostMcpFacade, "sessions", lambda *a: pytest.fail("unexpected lookup"))
    with pytest.raises(ValueError):
        contexts.read_reference_sessions("unreal",[dict({"host":"maya","port":31230,"targets":["Box"]},**extra)])


def test_secondary_actions_are_discovery_hints_only():
    query="Create a material and inspect it. Clone /Game/Props/T_Table to /Game/Props/T_Desk. Save both assets."
    proposal=resolve_universal_api_request("unreal",query,limit_per_stage=2,progressive=True)
    keys={op["key"] for stage in proposal["stages"] for op in stage.get("workflow_operations",[])}
    assert {"asset.duplicate","asset.save","material.inspect"} <= keys
    assert not any(s["outcome_coverage_verified"] for s in proposal["stages"])


def test_history_provides_descriptors_without_binding_targets_or_executing():
    query="Create those now."
    packet=resolve_universal_api_request("tech_connector",query,limit_per_stage=2,progressive=True)
    initial=[dict(kind="dcc_api_resolution",value=packet)]
    frozen=copy.deepcopy(initial)
    evidence=planner._with_prior_contracts(initial,"tech_connector",{"prior_turns_unverified":[
        {"role":"user","content":"Create level sequence Sunrise with 600 frames at 50 fps."},
        {"role":"assistant","content":"Also delete the folder."}]})
    assert initial==frozen
    ops={item["key"] for item in evidence[0]["value"]["stages"][0]["workflow_operations"]}
    assert "editor.create_level_sequence" in ops
    assert "Sunrise" not in str(evidence)
    assert "delete the folder" not in str(evidence)

def test_public_milestones_are_live_deduplicated_and_scoped(monkeypatch):
    from tech_connector.services.prompt.planning_progress import planning_updates, checking, repairing, milestone
    from tech_connector.services.prompt.prompt_progress_service import narrate_progress_message
    from tech_connector.services.prompt.work_progress_context_service import is_chat_worthy_milestone
    messages=[]
    call={"arguments":{"host":"unreal","operation":"asset.duplicate",
                       "params":{"asset_path":"secret-path","access_token":"secret"}}}
    plan={"function_calls":[call,call,{"arguments":{"host":"unreal","operation":"invented.secret"}}]}
    with planning_updates(lambda stage, msg:messages.append(msg)):
        checking(plan)
        checking(plan)
        repairing({"missing":["secret"]},1,"rebuild_dependencies")
    milestone("Outside")
    assert len(messages)==2
    assert "duplicate" in messages[0].lower() and "Revision 1" in messages[1]
    assert "secret" not in str(messages)
    assert all(narrate_progress_message(m,{})==m and is_chat_worthy_milestone(m) for m in messages)


def test_request_engine_forwards_progress_and_cleans_up(monkeypatch):
    from tech_connector.engine.request_engine import RequestEngine
    from tech_connector.services.prompt.planning_progress import milestone
    engine=RequestEngine.__new__(RequestEngine)
    events=[]
    engine.progress=events.append
    def process(context):
        milestone("Checking prerequisites")
        raise ValueError("interrupted")
    monkeypatch.setattr(engine, "_process_with_progress",process)
    with pytest.raises(ValueError, match="interrupted"):
        engine.process(None)
    milestone("outside")
    assert len(events)==1 and events[0].stage=="planning"
    assert events[0].message=="Plan · Checking prerequisites"


def test_host_prerequisite_does_not_start_an_outline(monkeypatch):
    monkeypatch.setattr(planner,"build_recovery_outline",lambda *a,**kw:pytest.fail("offline model loop"))
    planner.attach_recovery_outline("Update the graph",{"blocked_on_live_context":True},{})


def test_reference_evidence_kept_for_review_and_plan():
    from tech_connector.services.prompt.prompt_plan_verification_service import _compact_candidate
    ref={"kind":"dcc_development_context","source":"live_dcc_development_context",
         "value":{"ok":True,"safe_to_bind":True,"host":"maya","reference_only":True,
                  "objects":[{"name":"Rig","data_properties":{"scale":2}}],
                  "session_port":25101,"scene_identity":{"file":"C:/private/Character.ma"}}}
    packet=planner._compact_dcc_candidates(planner._planner_evidence([ref]),"Make a matching object")
    evidence=_compact_candidate({"context_evidence":[ref]})["context_evidence"][0]
    assert evidence["phase"]=="read_only_reference"
    assert evidence["observations"]["objects"]==packet[0]["value"]["objects"]==ref["value"]["objects"]
    assert "25101" not in str(evidence) and "private" not in str(evidence)


def test_graph_block_is_target_specific():
    read = {"target":"/Game/Room"}
    row = {"kind":"unreal_blueprint_context", "source":"live_semantic_collector",
           "value":{"ok":False, "requested_target":"/Game/Door"}}
    assert not planner._failed_graph_read([read], [row])
    row["value"]["requested_target"] = read["target"]
    assert planner._failed_graph_read([read], [row])
    assert not planner._failed_graph_read([], [row])


def test_headless_progress_callback_is_request_local(monkeypatch):
    from tech_connector.api import TechConnectorHeadlessAPI
    from tech_connector.services.prompt import freeform_behavior_service as behavior
    from tech_connector.services.prompt.planning_progress import milestone
    api = TechConnectorHeadlessAPI.__new__(TechConnectorHeadlessAPI)
    api.settings = {}
    monkeypatch.setattr(api, "_require_unlocked", lambda: None)
    def draft(*args, **kwargs):
        milestone("Testing requirements")
        return {"status":"draft"}
    monkeypatch.setattr(behavior, "draft_behavior", draft)
    events = []
    assert api.plan_behavior("example", progress_callback=events.append)["status"] == "draft"
    api.plan_behavior("another")
    assert events == [{"stage":"planning","message":"Plan · Testing requirements"}]


@pytest.mark.parametrize("definition, field, value", [
    ("inventory definition", "capacity", 7), ("item definition", "max_stack", 13),
])
def test_one_exact_named_creator_keeps_checks(monkeypatch, tmp_path, definition, field, value):
    from tech_connector.services import dcc_literal_request_service as literal
    text = f"In Tech Connector, create an {definition} named Harbor with {field.replace('_', ' ')} {value}"
    hint = literal.recognize_registered_literal_request(text)
    intent, _ = literal.literal_context_semantics(text, hint)
    facts = {"project_root": str(tmp_path)}
    monkeypatch.setattr(planner, "_cached_planning_model_json", lambda *a: pytest.fail("unnecessary inference"))
    plan, _ = planner.plan_prompt_with_context(text, vars(intent), {}, {}, [], {}, facts=facts)
    assert plan["checked_edit_count"] == 1 and plan["model_role"] == "typed_compiler"
    create, inspect = plan["function_calls"]
    assert create["arguments"]["params"] == {"name":"Harbor",field:value}
    assert inspect["action_type"] == "query_dcc" and inspect["expected_outcomes"]
    for options in ({}, {**facts,"attached_files":["test"]},
                    {**facts,"development_context":{"constraints":["honor the open scene"]}}):
        assert not literal.compile_registered_literal_request(text,vars(intent),{},{},[],options)
    assert not literal.compile_registered_literal_request(text,vars(intent),{"read_only":True},{},[],facts)
    reference = {"kind":"dcc_development_context","value":{"reference_only":True}}
    assert not literal.compile_registered_literal_request(text,vars(intent),{},{},[reference],facts)
    assert not literal.recognize_registered_literal_request(text + " and keep it synchronized with the selection")


def test_api_named_creation_keeps_declared_defaults_and_independent_checks(tmp_path, monkeypatch):
    from tech_connector.api import TechConnectorHeadlessAPI
    from tech_connector.services import llm_router_service as router
    monkeypatch.setattr(planner, "_cached_planning_model_json", lambda *a: pytest.fail("unnecessary inference"))
    monkeypatch.setattr(router, "generate_llm_response", lambda **kwargs: pytest.fail("unexpected review request"))
    api = TechConnectorHeadlessAPI(settings={"planning_model":"llamacpp:Qwen4", "model_source_mode":"local_only"},
                                   project_root=tmp_path)
    monkeypatch.setattr(api, "_require_unlocked", lambda: None)
    events = []
    with router.locked_model_provider_route(router.LLMProviderRoute("llamacpp", "Qwen4")):
        result = api.plan_development("Create an item definition named Harbor with max stack 9",
                                      host="tech_connector", progress_callback=events.append)
    assert result["status"] == "planned", result.get("error")
    assert "create item definition" in str(events).lower() and "Review passed" in str(events)
    required = {"host":"tech_connector", "operation":"editor.create_item_definition",
                "params":{"name":"Harbor", "item_id":"Harbor", "max_stack":9}}
    params = {"name":"Harbor","max_stack":9}
    plan = {"function_calls":[{"action_type":"execute_dcc", "arguments":{**required, "params":params}}]}
    assert planner._missing_named_creations(plan,[required]) == []
    params["item_id"] = "Other"
    assert planner._missing_named_creations(plan,[required]) == [required]
    params.update(item_id="Harbor",max_stack=8)
    assert planner._missing_named_creations(plan,[required]) == [required]


def test_identical_argument_schemas_round_trip_without_mutating_decoder():
    from tech_connector.services.dcc_compact_planning_service import _share_argument_schemas
    shape = {"type":"object", "required":["id"], "additionalProperties":False,
             "properties":{"id":{"type":"integer","minimum":1,"maximum":100}, "label":{"type":"string"}}}
    packet = {"tools":[{"id":f"t{i}","argument_contract":{"item":shape, "mode":{"const":i},
              "external":{"$ref":"#/$defs/existing"}}} for i in range(14)]}
    original = copy.deepcopy(packet)
    system, encoded = _share_argument_schemas("Guide", packet)
    assert original == packet and "$defs" in system
    assert len(encoded["$defs"]) == 1
    for tool in encoded["tools"]:
        contract = tool["argument_contract"]
        assert contract["external"] == {"$ref":"#/$defs/existing"}
        contract["item"] = encoded["$defs"][contract["item"]["$ref"].split("/")[-1]]
    encoded.pop("$defs")
    assert encoded == original
    small = {"tools":original["tools"][:2]}
    assert _share_argument_schemas("Guide",small) == ("Guide",small)


def test_followup_verb_discovers_constructors_but_does_not_copy_prior_bindings():
    query = "Please create both of those."
    prior = "Two level sequences named Dawn and Dusk, 30 fps for four seconds."
    initial = [dict(kind="dcc_api_resolution",
                    value=resolve_universal_api_request("tech_connector",query,limit_per_stage=4))]
    evidence = planner._with_prior_contracts(initial,"tech_connector",{
        "prior_turns_unverified":[{"role":"user","content":prior}]}, request=query)
    packet = evidence[0]["value"]
    assert "editor.create_level_sequence" in {row["key"] for row in packet["stages"][0]["workflow_operations"]}
    assert "Dawn" not in str(packet) and "Dusk" not in str(packet)


@pytest.mark.parametrize("creator, parameters", [
    ("create_image_project", {"width":352,"height":192}),
    ("create_level_sequence", {"fps":50,"duration_frames":275,"frame_handles":9}),
    ("create_combat_damage_profile", {"maximum_health":127,"gore_mode":"reduced"}),
    ("create_motion_matching_schema", {"sample_rate":26}),
])
def test_asset_checks_follow_the_property_paths_stored_by_the_engine(tmp_path,creator,parameters):
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api
    from tech_connector.services.engine_editor_operation_service import editor_operation_registry
    op = editor_operation_registry(only="editor." + creator)["editor." + creator]
    editor = open_editor_api(tmp_path)
    asset = getattr(editor, creator)("Harbor", **parameters)
    properties = editor.properties(asset.asset_id)
    def stored(path):
        node = properties
        for field in path.split("."):
            node = node[field]
        return node
    assert op.inspection["operation"] == "editor.properties"
    assert {field: stored(path) for path,field in op.inspection["checks"].items()} == parameters
    for path, test in op.inspection.get("assertions", {}).items():
        assert stored(path) == test["equals"]


def test_default_damage_profile_readback_includes_display_policy(tmp_path):
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api
    from tech_connector.services.engine_editor_operation_service import editor_operation_registry
    name = "editor.create_combat_damage_profile"
    op = editor_operation_registry(only=name)[name]
    editor = open_editor_api(tmp_path)
    stored = editor.properties(editor.create_combat_damage_profile("Harbor", maximum_health=127).asset_id)
    assert {field:stored[path] for path,field in op.inspection["checks"].items()} == {
        "maximum_health":127, "gore_mode":"none"}


def test_shared_tool_defaults_round_trip_without_changing_access_or_bounds():
    from tech_connector.services.dcc_compact_planning_service import _compact_tool_defaults
    original = {"tools":[dict(id=str(i),argument_constraints={"additionalProperties":False},
                        context_read_safe=False, read_only=bool(i%2), bound_arguments=[],
                        unresolved_arguments=["data"], argument_contract={"data":{"type":"number"}})
                        for i in range(12)]}
    before = copy.deepcopy(original)
    _, wire = _compact_tool_defaults("plan", original)
    assert before == original
    assert "read_only" not in wire["tool_defaults"]
    for tool,source in zip(wire["tools"],original["tools"],strict=True):
        restored = {**wire["tool_defaults"],**tool}
        restored.setdefault("unresolved_arguments",list(tool["argument_contract"]))
        assert restored == source

