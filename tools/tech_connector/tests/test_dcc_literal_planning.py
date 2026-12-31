from types import SimpleNamespace

import pytest

from tech_connector.services import dcc_literal_request_service as literal
from tech_connector.services import dcc_development_context_service as context_service
from tech_connector.services.prompt import prompt_execution_context_service as planner


PROMPT = "In Blender, create an editable metal procedural wall named Fence, 4 metres high and 60 cm thick, following the path (0,0,0), (3,0,0), (3,2,0). Keep its Geometry Nodes controls and curve path editable. Independently inspect the resulting controls and evaluated geometry."
INTENT = {"host": "blender", "mutation_requested": True, "live_host_execution_requested": True}


def absent():
    return {"ok": True, "safe_to_bind": True, "host": "blender", "session_port": 24523,
        "scene_identity": {"pid": 321, "scene": "Test"}, "target_names": ["Fence"],
        "missing_targets": ["Fence"], "allow_missing": True, "objects": [],
        "fingerprints": {"object:Fence": "absent"}}


def test_transient_shape_sampling_is_not_a_second_edit_only_when_bound_to_the_writer():
    writer = {"action_type": "execute_dcc", "arguments": {
        "host": "blender", "operation": "rigging.propagate_shape_key_basis",
        "params": {"object_name": "Character", "sample_values": [0, .5, 1]},
    }}
    inspector = {"action_type": "execute_dcc", "arguments": {
        "host": "blender", "operation": "rigging.inspect_shape_key_propagation",
        "params": {"audit": {"from_action": "planned_1", "result_path": "result.audit"}},
    }}
    assert planner._check_compiled_edits([writer], [writer, inspector]) == 1
    with pytest.raises(ValueError, match="edit"):
        planner._check_compiled_edits([writer], [writer, inspector, inspector])
    inspector["arguments"]["params"]["audit"]["from_action"] = "planned_2"
    with pytest.raises(ValueError, match="edit"):
        planner._check_compiled_edits([writer], [writer, inspector])


def test_complete_literal_request_uses_the_canonical_parser_and_preserves_point_order():
    parsed = literal.parse_complete_wall_request(PROMPT)
    assert parsed["complete"]
    assert parsed["params"] == {"name": "Fence", "height": 4, "thickness": .6,
        "style": 1, "path_points": [[0, 0, 0], [3, 0, 0], [3, 2, 0]]}


@pytest.mark.parametrize("text", [
    PROMPT + " Add a door.", PROMPT + " Make it destructible.", PROMPT + " Animate it.",
    PROMPT + " Attach it to the selected object.", PROMPT + " Save the project.",
    PROMPT + " Use the same material as before.", PROMPT + " Do not use metal.",
    PROMPT.replace("4 metres high", "-4 metres high"),
    PROMPT.replace("named Fence", "not named Fence"),
    PROMPT.replace("metal procedural", "red procedural"),
    PROMPT.replace("4 metres high", "not 4 metres high but 5 metres high"),
    "Explain how to " + PROMPT,
    PROMPT.replace("following the path (0,0,0), (3,0,0), (3,2,0)", "along the selected curve"),
])
def test_uncovered_ambiguous_and_context_dependent_clauses_cannot_take_a_shortcut(text):
    assert not literal.parse_complete_wall_request(text)["complete"]


def test_compiler_uses_existing_graph_checks_and_requires_edit_approval(monkeypatch):
    monkeypatch.setattr(context_service, "read_development_context", lambda *a, **kw: absent())
    monkeypatch.setattr(planner, "_cached_planning_model_json", lambda *a:
        pytest.fail("A complete literal request reached model inference"))
    monkeypatch.setattr(planner, "_mcp_prompt_context", lambda *a:
        pytest.fail("A known direct bridge operation enumerated unrelated MCP tools"))
    plan, _ = planner.plan_prompt_with_context(PROMPT, INTENT, {}, {}, [], {}, facts={
        "application_selection": {"port": 24523}})
    assert plan["model_role"] == "typed_compiler" and plan["planning_candidate_status"] == "accepted"
    assert plan["planning_timing"]["model_calls"] == 0 and plan["planning_timing"]["model_wall_ms"] == 0
    assert plan["dcc_context_snapshots"][0]["allow_missing"]
    assert len(plan["function_calls"]) == 2
    inspector = plan["function_calls"][1]
    assert {row["path"] for row in inspector["expected_outcomes"]} >= {
        "result.controls.height", "result.controls.thickness", "result.controls.style", "result.path_coordinates"}
    from tech_connector.engine.providers import ActionGraphProvider
    from reasoning_runtime.engine.request_context import RequestContext
    from tech_connector.services.action_execution_engine import ActionExecutionEngine, ExecutionContext
    graph = ActionGraphProvider()._plan_from_route_decision(RequestContext(text=PROMPT), {
        "execution_context": {"planning_result": plan}})
    assert graph["actions"][0]["requires_approval"]
    assert ActionExecutionEngine().execute_plan(graph, ExecutionContext())["status"] == "approval_required"


def test_full_chat_context_skips_semantic_and_alignment_models_for_a_complete_contract(monkeypatch):
    from tech_connector.services.prompt import prompt_intent_service, prompt_plan_verification_service
    monkeypatch.setattr(context_service, "read_development_context", lambda *a, **kw: absent())
    monkeypatch.setattr(planner, "_cached_planning_model_json", lambda *a: pytest.fail("Planning model called"))
    monkeypatch.setattr(planner, "_mcp_prompt_context", lambda *a: pytest.fail("Unrelated MCP discovery called"))
    monkeypatch.setattr(prompt_intent_service, "understand_prompt_request", lambda *a, **kw: pytest.fail("Semantic model called"))
    monkeypatch.setattr(prompt_plan_verification_service, "verify_prompt_plan_alignment", lambda *a, **kw: pytest.fail("Alignment model called"))
    from tech_connector.services.prompt.request_language_contract_service import compile_request_language_contract
    language = compile_request_language_contract(PROMPT)
    assert language.action == "execute" and language.live_execution_requested
    assert language.target_references == ("Fence",)
    context = planner.build_prompt_execution_context(PROMPT, host_hint="blender", decision_facts={
        "application_selection": {"application": "blender", "port": 24523}, "request_language_contract": language.to_dict()})
    assert context.request_understanding["primary_intent"] == "dcc_execution"
    assert context.request_understanding["requires_execution"]
    assert not context.request_understanding["requires_generation"]
    assert context.semantic_execution_contract["context_source"] == "live_dcc"
    assert context.planning_result["model_role"] == "typed_compiler"
    assert context.planning_result["request_plan_verification"]["execution_verified"] is False
    assert context.planning_result["planning_timing"]["context_total_ms"] > 0
    assert planner.validate_prompt_understanding(context).valid


def test_jira_requirements_and_unrelated_foreground_ports_are_preserved(monkeypatch):
    assert not literal.compile_registered_literal_request(PROMPT, INTENT, {}, {}, [
        {"kind": "jira_task_requirements", "value": "Use the licensed game wall asset instead"}], {})
    ports = []
    def read(*a, **kw):
        ports.append(kw["session_port"])
        return absent()
    monkeypatch.setattr(context_service, "read_development_context", read)
    result = literal.compile_registered_literal_request(PROMPT, INTENT, {}, {}, [], {
        "application_selection": {"application": "maya", "port": 7001}})
    assert result["plan"] and ports == [None]


def test_request_engine_routes_the_complete_contract_to_review_without_any_model(monkeypatch):
    from tech_connector.engine.request_engine import RequestEngine
    from tech_connector.engine.request_context import RequestContext
    from tech_connector.services.prompt.prompt_dispatch_service import PromptDispatchService
    from tech_connector.services import llm_router_service as router
    from tech_connector.services.prompt import prompt_intent_service
    monkeypatch.setattr(context_service, "read_development_context", lambda *a, **kw: absent())
    monkeypatch.setattr(planner, "_cached_planning_model_json", lambda *a: pytest.fail("Planning inference"))
    monkeypatch.setattr(prompt_intent_service, "understand_prompt_request", lambda *a, **kw: pytest.fail("Semantic inference"))
    monkeypatch.setattr(router, "generate_llm_response", lambda *a, **kw: pytest.fail("Unexpected model request"))
    captured = {}
    original_dispatch = PromptDispatchService.dispatch
    def dispatch(self, route, context, *args):
        captured.update(route)
        return original_dispatch(self, route, context, *args)
    monkeypatch.setattr(PromptDispatchService, "dispatch", dispatch)
    result = RequestEngine().process(RequestContext(text=PROMPT, extras={"host_hint": "blender",
        "application_selection": {"application": "blender", "port": 24523}}))
    assert result.action == "action_plan", str((result.action, result.label, result.text[:300],
        captured.get("execution_route"), (captured.get("planning_result") or {}).get("scope"),
        bool((captured.get("planning_result") or {}).get("dcc_context_snapshots")),
        result.metadata.get("missing_capabilities"),
        (result.metadata.get("route_decision") or {}).get("execution_route")))
    assert result.metadata["validation"]["valid"]
    assert result.metadata["approval"]["approval_required"]
    assert len(result.metadata["plan"]["actions"]) == 2
    assert captured["route"] == "action_graph", {key: captured.get(key) for key in (
        "route", "execution_route", "model_tier", "reasons", "planning_result")}
    assert captured["planning_result"]["model_role"] == "typed_compiler"


def test_plan_only_shows_grounded_calls_and_checks_without_dispatch(monkeypatch):
    from tech_connector.engine.request_engine import RequestEngine
    from tech_connector.engine.request_context import RequestContext
    from tech_connector.services.prompt.prompt_dispatch_service import PromptDispatchService

    monkeypatch.setattr(context_service, "read_development_context", lambda *a, **kw: absent())
    monkeypatch.setattr(planner, "_cached_planning_model_json", lambda *a: pytest.fail("Planning inference"))
    monkeypatch.setattr(PromptDispatchService, "dispatch", lambda *a, **kw: pytest.fail("Unexpected dispatch"))
    result = RequestEngine().process(RequestContext(text="Plan only: " + PROMPT, extras={"host_hint": "blender",
        "application_selection": {"application": "blender", "port": 24523}}))
    assert result.metadata["plan_verified"] is True, result.text
    assert result.metadata["execution_performed"] is False
    assert result.text.index("blender — modeling.create_procedural_wall") < result.text.index(
        "blender — modeling.inspect_procedural_wall")
    assert "Fence" in result.text and "Planned result checks" in result.text


def test_target_appearing_or_scene_changing_blocks_the_compiled_proposal(monkeypatch):
    row = {"kind": "dcc_development_context", "source": "live_dcc_development_context", "value": absent()}
    snapshots = context_service.context_snapshots([row])
    current = absent()
    current["fingerprints"]["object:Fence"] = "new-object"
    monkeypatch.setattr(context_service, "read_development_context", lambda *a, **kw: current)
    assert not context_service.validate_context_snapshots(snapshots)["ok"]
    current = absent()
    current["scene_identity"] = {"pid": 654, "scene": "Other"}
    assert not context_service.validate_context_snapshots(snapshots)["ok"]


@pytest.mark.parametrize("source_actions", [[], [{"action_type": "write_file"}]])
def test_project_prerequisites_stay_required_without_a_pure_bound_scene_graph(source_actions):
    from tech_connector.services.prompt.prompt_dispatch_service import (
        PromptDispatchService, CAP_ACTIVE_PROJECT, CAP_PROJECT_INDEX,
    )
    from tech_connector.engine.request_context import RequestContext
    calls = [{"action_type": "execute_dcc"}, {"action_type": "query_dcc"}, *source_actions]
    plan = {"scope": "host", "function_calls": calls}
    if source_actions:
        plan["dcc_context_snapshots"] = [{"host": "blender"}]
    missing = PromptDispatchService()._missing_capabilities(
        {CAP_ACTIVE_PROJECT, CAP_PROJECT_INDEX},
        {"execution_route": "engine.action_graph", "execution_context": {"planning_result": plan}},
        RequestContext(text=PROMPT, index_state="missing"))
    assert missing == {CAP_ACTIVE_PROJECT, CAP_PROJECT_INDEX}


def test_absence_proof_cannot_hide_a_linked_or_aliased_builder_target(monkeypatch):
    import sys
    from blender_tools.development_context import collect_development_context
    class Objects(list):
        def get(self, name):
            return SimpleNamespace(name_full="Fence from Library")
    scene = SimpleNamespace(name_full="Scene", session_uid=1, library=None, as_pointer=lambda: 1)
    bpy = SimpleNamespace(data=SimpleNamespace(filepath="", objects=Objects()), context=SimpleNamespace(scene=scene))
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    result = collect_development_context(["Fence"], allow_missing=True)
    assert not result["safe_to_bind"] and not result["ok"]
    assert not result["missing_targets"]


def test_existing_target_and_external_requirements_keep_the_model_path(monkeypatch):
    current = absent()
    current["missing_targets"] = []
    current["objects"] = [{"identity": {"name": "Fence"}}]
    monkeypatch.setattr(context_service, "read_development_context", lambda *a, **kw: current)
    result = literal.compile_registered_literal_request(PROMPT, INTENT, {}, {}, [], {})
    assert not result.get("plan") and result["context"]["value"]["objects"]
    for source in [{"constraints": ["Attach to the vehicle"]}, {"read_only": True}, {"unknowns": ["parent"]}]:
        assert not literal.compile_registered_literal_request(PROMPT, INTENT, source, {}, [], {})
    assert not literal.compile_registered_literal_request(PROMPT, INTENT, {}, {}, [
        {"kind": "development_part", "value": {"checks": [{"id": "C1"}]}}], {})
    assert not literal.compile_registered_literal_request(PROMPT, INTENT, {}, {}, [], {"attached_images": ["reference.png"]})


def test_missing_connection_reports_the_prerequisite_without_spending_a_model_call(monkeypatch):
    monkeypatch.setattr(context_service, "read_development_context", lambda *a, **kw: {
        "ok": False, "error": "Choose the intended Blender session"})
    monkeypatch.setattr(planner, "_cached_planning_model_json", lambda *a: pytest.fail("Model cannot repair a missing session"))
    plan, _ = planner.plan_prompt_with_context(PROMPT, INTENT, {}, {}, [], {})
    assert not plan["function_calls"] and "session" in plan["planning_failure"]
    assert plan["planning_timing"]["model_calls"] == 0


def test_explicit_model_path_setting_retains_generative_planning(monkeypatch):
    monkeypatch.setattr(planner, "_mcp_prompt_context", lambda *a: {})
    calls = []
    def model(packet):
        calls.append(packet)
        return {"interpreted_request": PROMPT, "primary_route": "action_graph", "steps": [{"action": "execute"}],
            "function_calls": [{"action_type": "execute_dcc", "arguments": {"host": "blender",
                "operation": "modeling.create_procedural_wall", "params": literal.parse_complete_wall_request(PROMPT)["params"]}}]}
    monkeypatch.setattr(planner, "_cached_planning_model_json", model)
    plan, _ = planner.plan_prompt_with_context(PROMPT, INTENT, {}, {}, [], {}, facts={
        "settings": {"dcc_literal_planning_enabled": False}})
    assert len(calls) == 1 and plan["model_role"] == "plan"


def test_model_timing_keeps_provider_metrics_available_to_ui(monkeypatch):
    import threading
    from tech_connector.services import llm_router_service as router
    packet = {"raw_prompt": "Explain this", "settings": {}}
    def generate(**kw):
        router._INFERENCE_METRICS_BY_THREAD[threading.get_ident()] = {"model": "test", "generation_ms": 25}
        return '{"interpreted_request":"Explain this","primary_route":"chat","steps":[{"action":"report"}]}'
    monkeypatch.setattr(router, "generate_llm_response", generate)
    try:
        planner._model_json(planner._PLANNING_SYSTEM, packet)
        assert packet["_planning_model_calls"][0]["inference"]["generation_ms"] == 25
        assert router.pop_last_inference_metrics()["generation_ms"] == 25
    finally:
        router.pop_last_inference_metrics()


def test_direct_mcp_inspector_returns_structured_data_from_a_json_returning_tool():
    import json
    from tech_connector.services.host_mcp_facade_service import HostMcpFacade
    bridge = SimpleNamespace(find_ports=lambda: [24523], execute_on_port=lambda *a, **kw:
        (True, json.dumps(json.dumps({"ok": True, "controls": {"height": 9}}))))
    facade = HostMcpFacade("blender", bridge=bridge, environment={})
    assert facade.select_session(24523)["ok"]
    result = facade.run_operation("modeling.inspect_procedural_wall", {"name": "Fence"})
    assert result["ok"] and result["result"]["controls"]["height"] == 9
    assert facade._decode('"null"') == "null"


def test_plan_only_builds_real_registered_wall_plan_without_dispatch(monkeypatch):
    from tech_connector.engine.request_engine import RequestEngine
    from tech_connector.engine.request_context import RequestContext

    monkeypatch.setattr(context_service, "read_development_context", lambda *a, **kw: absent())
    monkeypatch.setattr(planner, "_cached_planning_model_json", lambda *a: pytest.fail("Unexpected model call"))
    monkeypatch.setattr(RequestEngine, "_dispatch_preclassified", lambda *a: pytest.fail("Action dispatched"))
    result = RequestEngine().process(RequestContext(text="Plan only: " + PROMPT, extras={
        "host_hint": "blender", "application_selection": {"application": "blender", "port": 24523},
    }))
    assert result.metadata["result_type"] == "verified_plan", result.text
    assert not result.metadata["execution_performed"]
    plan = result.metadata["prompt_execution_context"]["planning_result"]
    assert plan["planning_timing"]["model_calls"] == 0
    assert len(plan["function_calls"]) == 2
    assert "result.controls.height" in {r["path"] for r in plan["function_calls"][1]["expected_outcomes"]}
    assert "No changes were applied." in result.text


def test_explicit_review_single_clause_keeps_the_invocation_evidence():
    import json
    from tech_connector.services.prompt.prompt_plan_verification_service import verify_prompt_plan_alignment

    candidate = {"function_calls": [{"action_type": "query_dcc", "arguments": {
        "host": "blender", "operation": "scene.development_context", "params": {},
    }}]}
    def review(_system, payload):
        packet = json.loads(payload)
        assert packet["request_clauses"] == {"c1": "Inspect the active scene."}
        call = packet["candidate_plan"]["function_calls"][0]
        assert call["arguments"]["operation"] == "scene.development_context"
        return json.dumps({"clause_coverage": {"c1": {"status": "covered",
            "evidence": "Read the active scene through the registered context operation.",
            "call_ids": [call["call_id"]]}}})

    result = verify_prompt_plan_alignment("Inspect the active scene.", candidate,
                                          require_clause_evidence=True, model_query=review)
    assert result["matches_request"], result
    assert result["clause_coverage"]["c1"]["call_ids"] == ["planned_1"]
    assert result["covered"][0]["request_fragment"] == "Inspect the active scene."


def test_explicit_bound_maya_proxy_ignores_unrelated_selection_and_checks_all_bindings(monkeypatch):
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
    from tech_connector.services import host_mcp_facade_service

    bindings = '[{"target":"RedDice","vertex_ids":[0,1,2]},{"target":"BlueDice","vertex_ids":[8,9,10]}]'
    prompt = ("In Maya, transfer the simulated proxy mesh DiceProxy to rigid render targets with these vertex bindings "
              + bindings + " using helper prefix DiceBind; preserve bind offsets without expressions.")
    hint = literal.recognize_registered_literal_request(prompt)
    assert hint["operation"].key == "rigging.bind_rigid_proxy_frames"
    assert not literal.rigid_proxy_frame_request(prompt + " Then export the rig.")
    assert not literal.rigid_proxy_frame_request(prompt.replace("[8,9,10]", "[8,8,10]"))
    assert not literal.rigid_proxy_frame_request(prompt.replace('"target":"RedDice"', '"target":"Off","target":"RedDice"'))
    reads = []
    previews = []

    def live_context(host, *, targets, session_port, **_):
        reads.append((host, targets, session_port))
        return {"host": host, "ok": True, "safe_to_bind": True, "target_names": targets,
                "missing_targets": [], "session_port": session_port}

    monkeypatch.setattr(context_service, "read_development_context", live_context)
    class PrivateMaya:
        def __init__(self, host, *, environment):
            assert host == "maya"
            assert environment["TECH_CONNECTOR_MCP_ALLOW_MUTATION"] == "0"
        def select_session(self, port):
            self.selected_port = port
            return {"ok": True}
        def run_operation(self, key, params, *, approved, timeout):
            assert not approved and timeout > 0
            previews.append((key, params))
            return {"ok": True, "session_port": self.selected_port,
                    "result": {"ok": True, "context_fingerprint": "a" * 64}}
    monkeypatch.setattr(host_mcp_facade_service, "HostMcpFacade", PrivateMaya)
    monkeypatch.setattr(planner, "_cached_planning_model_json", lambda *_: pytest.fail("Exact recipe should not need a model"))
    intent = {**INTENT, "host": "maya"}
    plan, _ = planner.plan_prompt_with_context(prompt, intent, {}, {}, [], {}, facts={
        "settings": {"continuous_project_context_enabled": False},
        "application_selection": {"application": "maya", "port": 24523, "selected_objects": [{"name": "Unrelated"}]}})
    assert reads == [("maya", ["DiceProxy"], 24523)]
    bound = dcc_operation_registry("maya")["rigging.bind_rigid_proxy_frames"]
    assert bound.preview["require_plan_binding"]
    assert set(bound.preview["identity_parameters"]) == {"proxy_mesh", "prefix", "bindings", "maintain_offset"}
    assert previews == [(bound.preview["operation"], hint["parsed"]["params"])]
    assert [row["arguments"]["operation"] for row in plan["function_calls"]] == [
        "rigging.bind_rigid_proxy_frames", "rigging.inspect_rigid_proxy_frames"]
    assert "Unrelated" not in str(plan)

    def denied(self, key, params, *, approved, timeout):
        return {"ok": False, "session_port": self.selected_port,
                "error": "The target has driven channels.", "failure_payload": {"ok": False}}
    monkeypatch.setattr(PrivateMaya, "run_operation", denied)
    blocked, _ = planner.plan_prompt_with_context(prompt, intent, {}, {}, [], {}, facts={
        "settings": {"continuous_project_context_enabled": False},
        "application_selection": {"application": "maya", "port": 24523}})
    assert not blocked["function_calls"] and not blocked["execution_requested"]
    assert "The target has driven channels." in blocked["planning_failure"]
    assert blocked["planning_timing"]["model_calls"] == 0


def test_modular_strip_planner_preserves_exact_scope_order_and_fit_policy():
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry

    request = ("In Blender, pack random modules from collection Modules along the local X bounds of plane Plane "
               "with Geometry Nodes, seed 42, and at most 32 picks. Place modules edge to edge using their actual lengths, "
               "keep a running total, and stop at the first module that would exceed the plane without placing it.")
    hint = literal.recognize_registered_literal_request(request)
    assert hint["parsed"]["params"] == {"target":"Plane", "modules":"Modules", "seed":42, "max_picks":32}
    assert not literal.modular_strip_request(request + " Continue with smaller modules.")
    assert not literal.modular_strip_request(request.replace("stop at the first module", "reroll the first module"))
    assert not literal.recognize_registered_literal_request(request.replace("32 picks", "257 picks"))
    registry = dcc_operation_registry("blender")
    op = hint["operation"]
    assert op.mutates_project and op.preview["require_plan_binding"]
    assert set(op.preview["identity_parameters"]) == set(hint["parsed"]["params"])
    assert registry[op.preview["operation"]].context_read_safe
    assert not registry[op.inspection["operation"]].mutates_project
    assert [(s["step_id"], s["depends_on"]) for s in op.literal_planning["steps"]] == [
        ("measure", []), ("select", ["measure"]), ("place", ["select"]), ("stop", ["place"]),
        ("readback", ["stop"]),
    ]


def test_unreal_repair_literal_does_not_accept_a_broader_asset_edit():
    text = ('In Unreal, repair the broken Sequencer actor binding "Vehicle" in sequence "/Game/Cinematics/Intro" '
            'to the level actor named "Vehicle Replacement". Keep its binding ID, tracks and other bindings unchanged. '
            'Verify without saving.')
    hint=literal.recognize_registered_literal_request(text)
    assert hint["parsed"]["params"]=={"sequence_path":"/Game/Cinematics/Intro","binding_name":"Vehicle",
                                      "actor_name":"Vehicle Replacement"}
    op=hint["operation"]
    assert op.key=="sequencer.repair_actor_binding" and op.mutates_project
    assert set(op.preview["identity_parameters"])==set(hint["parsed"]["params"])
    assert op.inspection["assertions"]=={"ok":{"equals":True}}
    assert not literal._unreal_actor_binding_repair(text.replace('"Vehicle Replacement"','"Vehicle*"'))
    assert not literal._unreal_actor_binding_repair(text+" Also save the map.")


def test_maya_constraint_switch_binds_targets_not_alias_positions():
    text = ('In Maya, wire FK switch Control.FK to these parent constraints '
            '[{"constraint":"Parent","fk":"|FK|Elbow","ik":"|IK|Elbow"}] using reverse node Fraction. '
            'Use target identity instead of list position, drive FK directly and IK with the complement, and preserve other constraints.')
    hint=literal.recognize_registered_literal_request(text)
    assert hint["parsed"]["params"]=={
        "switch":"Control.FK","helper":"Fraction","direct_target":"fk",
        "bindings":[{"constraint":"Parent","fk":"|FK|Elbow","ik":"|IK|Elbow"}]}
    op=hint["operation"]
    assert op.key=="rigging.wire_parent_constraint_switch" and op.mutates_project
    assert set(op.preview["identity_parameters"])==set(hint["parsed"]["params"])
    assert op.inspection["assertions"]=={"ok":{"equals":True}}
    assert not literal.parent_constraint_switch_request(text+" Also replace existing drivers.")
    assert not literal.parent_constraint_switch_request(text.replace('"|IK|Elbow"','"|FK|Elbow"'))
    assert not literal.parent_constraint_switch_request(text.replace("drive FK directly","drive IK directly"))
