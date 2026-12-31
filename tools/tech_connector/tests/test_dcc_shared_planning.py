"""Shared planning contracts; these tests do not claim live host qualification."""
import pytest

from tech_connector.services import dcc_literal_request_service as shared
from tech_connector.services.prompt import prompt_execution_context_service as planner
from tech_connector.services.prompt.request_language_contract_service import compile_request_language_contract


HOSTS = {
    "maya": "Maya", "unreal": "Unreal", "blender": "Blender", "houdini": "Houdini",
    "motionbuilder": "MotionBuilder", "substance_painter": "Substance Painter", "3dsmax": "3ds Max",
    "photoshop": "Photoshop", "gimp": "GIMP", "unity": "Unity", "godot": "Godot",
    "tech_connector": "Tech Connector engine",
}


@pytest.mark.parametrize("host,label", HOSTS.items())
def test_every_host_enters_one_main_planning_pass_without_a_semantic_model(monkeypatch, host, label):
    from tech_connector.services.prompt import prompt_intent_service as intent
    prompt = f"In {label}, create a copper sculpture named Showcase."
    hint = shared.host_planning_hint(prompt, "blender")
    assert hint["host"] == host
    monkeypatch.setattr(intent, "understand_prompt_request", lambda *a, **kw: pytest.fail("Duplicate semantic inference"))
    gathered, calls = [], []
    def gather(text, understanding, facts):
        gathered.append(understanding)
        return [], {}
    def plan(text, understanding, contract, formulation, candidates, resolved, facts):
        calls.append(text)
        return {"interpreted_request": text, "intent_category": "dcc_execution", "primary_route": "action_graph",
            "host": host, "goal_type": "execute", "deliverable": "action_result", "scope": "host",
            "target": "Showcase", "mutation_requested": True, "execution_requested": True,
            "confidence": .99, "steps": [{"action": "execute", "objective": text}],
            "function_calls": [], "unknowns": []}, candidates
    monkeypatch.setattr(planner, "gather_prompt_context_candidates", gather)
    monkeypatch.setattr(planner, "plan_prompt_with_context", plan)
    context = planner.build_prompt_execution_context(prompt, host_hint="blender")
    assert calls == [prompt] and len(gathered) == 1
    assert context.request_understanding["requires_generation"] is False
    assert context.planning_result["planning_pipeline"]["semantic_inference_calls"] == 0
    assert context.planning_result["planning_pipeline"]["provisional_scope_only"]


@pytest.mark.parametrize("prompt", [
    "In Maya, in the current file create a function named pose_dog.",
    "In Blender, write a Python script to make a scene.",
    "In Unreal, explain how to build a material.",
    "Create a mesh in Blender, then import it into Unreal.",
    "In Maya, create a rig without running anything.",
])
def test_code_explanation_and_cross_host_workflows_keep_their_established_routes(prompt):
    assert not shared.host_planning_hint(prompt)


def test_plan_first_can_be_disabled_without_changing_the_selected_model():
    assert not shared.host_planning_hint("In Maya, create a rig.", facts={"settings": {"dcc_plan_first_enabled": False}})


@pytest.mark.parametrize("host,label", HOSTS.items())
def test_schema_read_compiler_is_host_independent_and_preserves_typed_arguments(monkeypatch, host, label):
    from tech_connector.game_engine.integration import dcc_operation_service as operations
    descriptor = operations.DccOperation(key="scene.inspect_item", label="Inspect Item", function="vendor.inspect_item",
        required=("name",), input_schema={"type": "object", "required": ["name"],
            "properties": {"name": {"type": "string"}}, "additionalProperties": False})
    original_registry = operations.dcc_operation_registry
    monkeypatch.setattr(operations, "dcc_operation_registry", lambda key:
        {descriptor.key: descriptor} if key == host else original_registry(key))
    if host == "tech_connector":
        from tech_connector.services import engine_editor_operation_service as garden
        monkeypatch.setattr(garden, "editor_operation_registry", lambda **kwargs: {descriptor.key: descriptor})
    prompt = f'In {label}, run scene.inspect_item with {{"name":"Hero"}}'
    hint = shared.recognize_registered_literal_request(prompt, "unreal")
    assert hint["host"] == host and hint["parsed"]["params"] == {"name": "Hero"}
    contract = compile_request_language_contract(prompt)
    assert contract.source == "verified_literal_operation" and not contract.mutation_requested
    plan = shared.compile_registered_literal_request(prompt, {"host": host}, {}, {}, [], {})["plan"]
    assert plan["function_calls"] == [{"action_type": "query_dcc", "arguments": {
        "host": host, "operation": descriptor.key, "params": {"name": "Hero"}}, "reason": descriptor.label}]
    assert not plan["mutation_requested"]
    assert not shared.compile_registered_literal_request(prompt, {"host": host}, {"unknowns": ["missing task context"]}, {}, [], {})
    for suffix in (" and delete the rest", ' {"name":"Other"}', " but use the selected one instead"):
        assert not shared.recognize_registered_literal_request(prompt + suffix, host)
    assert not shared.recognize_registered_literal_request(prompt.replace('"Hero"', '"Hero","name":"Other"'), host)


def test_progressive_resolution_defers_expensive_layers_but_keeps_uncovered_outcomes(monkeypatch):
    from tech_connector.services import universal_dcc_api_service as service
    calls = []
    monkeypatch.setattr(service, "_official_candidates", lambda *a: calls.append("official") or [])
    monkeypatch.setattr(service, "official_api_index_status", lambda: {"hosts": {}})
    monkeypatch.setattr(service, "dcc_prompt_to_operation", lambda *a, **kw: "scene.list")
    monkeypatch.setattr(service, "dcc_operation_uncovered_outcomes", lambda *a: [])
    def indexed():
        calls.append("index")
        return []
    result = service.resolve_universal_api_request("houdini", "list scene", indexed_tools=indexed, progressive=True)
    assert calls == [] and result["stages"][0]["candidate"] == "scene.list"
    assert result["stages"][0]["deferred_is_not_missing"]
    assert result["coverage"]["indexed_tool_count"] is None
    monkeypatch.setattr(service, "dcc_operation_uncovered_outcomes", lambda *a: ["Create a simulation"])
    result = service.resolve_universal_api_request("houdini", "list scene and create a simulation", indexed_tools=indexed, progressive=True)
    assert {"index", "official"} <= set(calls)
    assert result["stages"][0]["uncovered_outcomes"]


@pytest.mark.parametrize("host", HOSTS)
def test_every_host_gets_offline_api_evidence_before_planning(monkeypatch, host):
    from tech_connector.services.host_mcp_facade_service import HostMcpFacade
    calls = []
    monkeypatch.setattr(HostMcpFacade, "resolve_api_request", lambda self, text, **kw:
        calls.append((self.host, kw)) or {"ok": True, "host": self.host, "stages": []})
    from tech_connector.services import universal_dcc_api_service as universal
    monkeypatch.setattr(universal, "resolve_universal_api_request", lambda host, text, **kw:
        calls.append((host, kw)) or {"ok": True, "host": host, "stages": []})
    rows, _ = planner.gather_prompt_context_candidates("Create a sculpture", {
        "host": host, "live_host_execution_requested": True, "primary_route": "action_graph"}, {})
    # Chat and headless use the shared resolver's ranking budget.
    assert calls == [(host, {"progressive": True})]
    assert any(row["kind"] == "dcc_api_resolution" for row in rows)


def test_gpu_automatic_is_the_default_and_cpu_is_an_explicit_override():
    from tech_connector.services.ollama_resource_service import build_ollama_options
    options = build_ollama_options(num_ctx=4096, num_predict=100, settings={})
    assert "num_gpu" not in options
    assert build_ollama_options(num_ctx=4096, num_predict=100, settings={"ollama_num_gpu": 0})["num_gpu"] == 0
    assert build_ollama_options(num_ctx=4096, num_predict=100, settings={"ollama_num_gpu": 12})["num_gpu"] == 12


def test_normal_request_engine_keeps_a_complete_native_query_model_free(monkeypatch):
    from tech_connector.engine.request_engine import RequestEngine
    from tech_connector.engine.request_context import RequestContext
    from tech_connector.services import llm_router_service as router
    monkeypatch.setattr(router, "generate_llm_response", lambda *a, **kw: pytest.fail("Unnecessary query inference"))
    monkeypatch.setattr(planner, "_cached_planning_model_json", lambda *a, **kw: pytest.fail("Query became discovery"))
    result = RequestEngine().process(RequestContext(
        text='In Blender, query scene.development_context with {"targets":[],"max_chars":8000}',
        extras={"host_hint": "blender", "application_selection": {"application": "blender", "port": 24523}}))
    assert result.action == "action_plan", (result.action, result.text[:200])
    assert not result.metadata["approval"]["approval_required"]
    plan = result.metadata["prompt_execution_context"]["planning_result"]
    assert plan["planning_timing"]["model_calls"] == 0
    assert plan["search_rounds"] == 0 and plan["dcc_session_ports"] == {"blender": 24523}


def test_mcp_sequences_retain_all_calls_and_registry_permissions():
    calls = [{"action_type": "mcp_read_tool", "arguments": {"server": "demo", "tool": tool,
        "arguments": {"name": "Hero"}}, "reason": tool} for tool in ("build", "inspect")]
    plan = planner._validate_planning_result({"primary_route": "action_graph", "function_calls": calls},
        planner._action_catalog(), {}, original_prompt="Use demo MCP to build Hero then inspect it",
        mcp_context={"configured": True, "selected_server": "demo", "tools": [
            {"name": "build", "read_only": False}, {"name": "inspect", "read_only": True}]})
    assert [row["arguments"]["tool"] for row in plan["function_calls"]] == ["build", "inspect"]
    assert [row["action_type"] for row in plan["function_calls"]] == ["mcp_call_tool", "mcp_read_tool"]
    assert plan["mutation_requested"] and plan["primary_route"] == "action_graph"


def test_unknown_mcp_tools_and_changed_servers_block_the_whole_plan():
    for server, tool in (("demo", "unknown"), ("other", "build")):
        result = planner._validate_planning_result({"function_calls": [{"action_type": "mcp_call_tool",
            "arguments": {"server": server, "tool": tool, "arguments": {}}}]}, planner._action_catalog(), {},
            original_prompt="Use demo MCP to build Hero", mcp_context={"configured": True,
                "selected_server": "demo", "tools": [{"name": "build", "read_only": False}]})
        assert result["planning_failure"] and not result["function_calls"]


def test_known_typed_tools_do_not_offer_redundant_capability_discovery():
    from tech_connector.services.universal_dcc_api_service import typed_operation_descriptors
    operations = [row for row in typed_operation_descriptors("blender") if row["key"] == "modeling.create_procedural_wall"]
    packet = {"semantic_hypothesis": {"host": "blender"}, "context_candidates": [
        {"value": {"internal_operations": operations, "stages": [{"candidate": operations[0]["key"], "uncovered_outcomes": []}]}}]}
    schema = planner._dcc_planning_response_schema(packet)
    choices = schema["properties"]["function_calls"]["items"]["oneOf"]
    assert not any(choice["properties"]["action_type"].get("const") == "resolve_dcc_capability" for choice in choices)
    # Missing behavior can still request an exact native schema instead of
    # pretending the existing internal operation is the API ceiling.
    assert schema["properties"]["context_requests"]["maxItems"] > 0


def test_automatic_gpu_policy_does_not_force_a_layer_count():
    from tech_connector.services.ollama_resource_service import build_ollama_options
    assert "num_gpu" not in build_ollama_options(num_ctx=4096, num_predict=128,
        settings={"ollama_num_gpu": ""})


def test_inspected_target_context_is_bound_before_the_first_model_call(monkeypatch):
    from tech_connector.services import dcc_development_context_service as context_service
    from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request
    prompt = ("In Blender, build an editable metal procedural wall named Example, 4 metres high "
        "and 0.6 metres thick, following the path (0,0,0), (3,0,0), (3,2,0).")
    resolution = resolve_universal_api_request("blender", prompt, progressive=True, limit_per_stage=3)
    evidence = [{"kind": "dcc_api_resolution", "value": resolution}]
    observed = []
    def read(host, **kw):
        observed.append((host, kw["targets"]))
        return {"ok": True, "safe_to_bind": True, "host": host, "session_port": 123,
            "scene_identity": {"pid": 321, "scene": "Test"}, "target_names": ["Example"],
            "missing_targets": ["Example"], "allow_missing": True, "fingerprints": {"object:Example": "absent"}}
    monkeypatch.setattr(context_service, "read_development_context", read)
    monkeypatch.setattr(planner, "_mcp_prompt_context", lambda *a: {})
    calls = []
    def model(packet):
        calls.append(packet)
        assert observed == [("blender", ["Example"])]
        assert any(row["kind"] == "dcc_development_context" for row in packet["context_candidates"])
        return {"interpreted_request": prompt, "primary_route": "action_graph", "steps": [{"action": "execute"}],
            "function_calls": [{"action_type": "execute_dcc", "arguments": {"host": "blender",
                "operation": "modeling.create_procedural_wall", "params": {"name": "Example", "height": 4,
                    "thickness": .6, "style": 1, "path_points": [[0,0,0], [3,0,0], [3,2,0]]}}}]}
    monkeypatch.setattr(planner, "_cached_planning_model_json", model)
    plan, _ = planner.plan_prompt_with_context(prompt, {"host": "blender", "mutation_requested": True,
        "live_host_execution_requested": True}, {}, {}, evidence, {}, {"settings": {"dcc_literal_planning_enabled": False}})
    assert len(calls) == 1 and not plan.get("planning_failure")
    assert len(plan["function_calls"]) == 2 and plan["dcc_context_snapshots"]


def test_procedural_host_request_cannot_take_the_old_source_generation_context_shortcut(monkeypatch):
    import json
    from tech_connector.services import dcc_development_context_service as context_service
    from tech_connector.services import llm_router_service as router
    prompt = ("In Blender, build an editable metal procedural wall named Example, 4 metres high "
        "and 0.6 metres thick, following the path (0,0,0), (3,0,0), (3,2,0).")
    monkeypatch.setattr(context_service, "read_development_context", lambda *a, **kw: {
        "ok": True, "safe_to_bind": True, "host": "blender", "session_port": 123,
        "scene_identity": {"pid": 1}, "target_names": ["Example"], "allow_missing": True,
        "fingerprints": {"object:Example": "absent"}, "missing_targets": ["Example"]})
    packets = []
    def model(packet):
        packets.append(packet)
        rows = planner._compact_dcc_candidates(packet["context_candidates"])
        assert planner._dcc_planning_system({**packet, "context_candidates": rows}) == planner._TYPED_DCC_PLANNING_SYSTEM
        schema = planner._dcc_planning_response_schema({**packet, "context_candidates": rows})
        variants = schema["properties"]["function_calls"]["items"]["oneOf"]
        assert {variant["properties"]["action_type"]["const"] for variant in variants} == {"execute_dcc"}
        return {"interpreted_request": prompt, "primary_route": "action_graph", "steps": [{"action": "execute"}],
            "function_calls": [{"action_type": "execute_dcc", "arguments": {"host": "blender",
                "operation": "modeling.create_procedural_wall", "params": {"name": "Example", "height": 4,
                    "thickness": .6, "style": 1, "path_points": [[0,0,0], [3,0,0], [3,2,0]]}}}]}
    # Both model phases are simulated in this routing test. A real local
    # reviewer would launch a second model next to any active development job.
    reviews = []
    def review(**kwargs):
        submission = json.loads(kwargs["prompt"])
        reviews.append(submission)
        calls = submission["candidate_plan"]["function_calls"]
        assert [c["arguments"]["operation"] for c in calls] == [
            "modeling.create_procedural_wall", "modeling.inspect_procedural_wall"]
        assert submission["request_clauses"] == {"c1":prompt}
        return json.dumps({"clause_coverage":{"c1":{"status":"covered",
            "call_ids":[c["call_id"] for c in calls],"evidence":"wall with path and dimensions"}}})
    monkeypatch.setattr(router, "generate_llm_response", review)
    monkeypatch.setattr(planner, "_cached_planning_model_json", model)
    context = planner.build_prompt_execution_context(prompt, decision_facts={
        "settings": {"dcc_literal_planning_enabled": False}})
    assert len(packets) == 1 and not context.planning_result.get("planning_failure")
    assert len(reviews) == 1 and context.planning_result["request_plan_verification"]["matches_request"]
    assert context.planning_result["dcc_context_snapshots"]


def test_shape_key_deformation_does_not_prefetch_skinning_for_preservation_only():
    from tech_connector.services.prompt.prompt_context_request_service import initial_inspection_requests

    selection = {"application": "blender", "port": 24531}
    scene = [{"source": "live_dcc_development_context", "value": {
        "host": "blender", "session_port": 24531, "safe_to_bind": True,
        "objects": [{"type": "MESH", "identity": {"name": "Character"}}],
    }}]
    prompt = ("In Blender, fix the selected tail vertices in the existing shape keys so they match Basis. "
              "Preserve facial deformation and rig weights. Verify evaluated deformation at 0, 0.5 and 1.")
    assert initial_inspection_requests(prompt, "blender", scene, selection) == []
    mixed = prompt + " Also diagnose why the Armature modifier does not deform the torso."
    assert initial_inspection_requests(mixed, "blender", scene, selection) == [{
        "kind": "dcc_registered_inspection", "host": "blender", "session_port": 24531,
        "target": "rigging.inspect_skinning", "params": {"armature_name": "Character", "max_bones": 128},
    }]


def test_configured_native_mcp_context_reaches_the_model_in_host_scope(monkeypatch):
    import json
    from tech_connector.services import llm_router_service as router
    seen = []
    def model(**kw):
        seen.append(json.loads(kw["prompt"]))
        return json.dumps({"interpreted_request": "Inspect Maya through MCP", "primary_route": "action_graph",
            "steps": [{"action": "inspect"}], "function_calls": []})
    monkeypatch.setattr(router, "generate_llm_response", model)
    planner._model_json(planner._PLANNING_SYSTEM, {"raw_prompt": "Inspect Maya through MCP",
        "semantic_hypothesis": {"host": "maya", "live_host_execution_requested": True},
        "mcp_context": {"configured": True, "selected_server": "maya", "tools": [{"name": "inspect"}]}})
    assert seen[0]["mcp_context"]["tools"] == [{"name": "inspect"}]


@pytest.mark.parametrize("prompt,call", [
    ("In Blender, inspect a sculpture named Hero.", {"action_type": "execute_dcc", "arguments": {
        "host": "blender", "operation": "material.create", "params": {"material_name": "Other"}}}),
    ("In Blender, create a sculpture named Hero.", {"action_type": "execute_dcc", "arguments": {
        "host": "maya", "operation": "material.create", "params": {"material_name": "Other"}}}),
    ("In Blender, create a sculpture named Hero.", {"action_type": "query_dcc", "arguments": {
        "host": "blender", "operation": "scene.development_context", "params": {}}}),
])
def test_main_planner_cannot_substitute_readback_or_change_scope(monkeypatch, prompt, call):
    monkeypatch.setattr(planner, "gather_prompt_context_candidates", lambda *a: ([], {}))
    monkeypatch.setattr(planner, "plan_prompt_with_context", lambda *a: ({"interpreted_request": prompt,
        "primary_route": "action_graph", "goal_type": "execute", "deliverable": "action_result", "scope": "host",
        "target": "Hero", "mutation_requested": True, "execution_requested": True, "confidence": .99,
        "steps": [{"action": "execute", "objective": prompt}], "function_calls": [call]}, []))
    result = planner.build_prompt_execution_context(prompt).planning_result
    assert result["planning_failure"] and not result["function_calls"]


def test_schema_compiler_rejects_incomplete_legacy_contracts_and_non_finite_numbers(monkeypatch):
    from tech_connector.game_engine.integration import dcc_operation_service as operations
    descriptor = operations.DccOperation(key="scene.inspect", label="Inspect", function="vendor.inspect",
        required=("name",), optional={"threshold": 1})
    monkeypatch.setattr(operations, "dcc_operation_registry", lambda host: {descriptor.key: descriptor})
    for suffix in ("", '{}', '{"wrong":"Hero"}', '{"name":"Hero","extra":1}',
        '{"name":"Hero","threshold":NaN}', '{"name":"Hero","threshold":1e999}'):
        assert not shared.recognize_registered_literal_request("In Maya, run scene.inspect " + suffix, "maya")
    assert shared.recognize_registered_literal_request('In Maya, run scene.inspect {"name":"Hero"}', "maya")


@pytest.mark.parametrize("host,label", HOSTS.items())
def test_host_edit_and_followup_inspection_have_the_same_scope_in_preview_and_planning(host, label):
    from tech_connector.services.prompt.prompt_route_service import classify_prompt_route

    text = f"In {label}, create a new prop and then inspect its dimensions. Leave its neighbors alone."
    hint = shared.host_planning_hint(text)
    assert hint["host"] == host and hint["action"] == "generate"
    preview = planner.build_prompt_execution_context(text, fast_preview=True)
    decision = classify_prompt_route(text, execution_context=preview)
    assert preview.request_understanding["host"] == host
    assert preview.request_understanding["mutation_requested"]
    assert not preview.planning_result.get("planning_failure")
    assert decision.requires_confirmation and not decision.can_execute_directly
    assert decision.mutation_scope != "read_only"


@pytest.mark.parametrize("request_text", [
    "In Maya, could I assemble this rig from existing joints?",
    "In Blender, explain how to model a table.",
    "In Unreal, make a plan for creating a destructible gate.",
    "In Houdini, build a canal. Just a plan for now.",
    "In Unity, please recommend how to light my scene.",
])
def test_authoring_verbs_inside_advice_do_not_grant_execution(request_text):
    from tech_connector.services.prompt.prompt_route_service import classify_prompt_route

    assert not shared.host_planning_hint(request_text)
    context = planner.build_prompt_execution_context(request_text, fast_preview=True)
    decision = classify_prompt_route(request_text, execution_context=context)
    assert not context.request_understanding["mutation_requested"]
    assert not context.planning_result.get("function_calls")
    assert decision.mutation_scope == "read_only" and not decision.requires_execution


def test_destination_mention_does_not_transfer_control_to_a_second_application():
    text = "In Maya, prepare my selected props for Unity. Keep the originals."
    assert shared.host_planning_hint(text)["host"] == "maya"
    assert not shared.host_planning_hint(text + " Then import the results into Unity.")


def test_inspection_subject_does_not_turn_into_an_authoring_verb():
    from tech_connector.services.prompt.prompt_route_service import classify_prompt_route

    text = "In Blender, inspect this light and tell me how the model looks."
    decision = classify_prompt_route(text, execution_context=planner.build_prompt_execution_context(text, fast_preview=True))
    assert decision.mutation_scope == "read_only" and decision.route == "dcc_query"


def test_explicit_editor_target_survives_a_host_reference_and_a_subordinate_search():
    from tech_connector.services.prompt.prompt_route_service import classify_prompt_route

    text = "In Maya, edit the helper in my active Python file to find missing materials."
    context = planner.build_prompt_execution_context(
        text, fast_preview=True, decision_facts={"active_path": "tools.py"})
    assert context.request_understanding["target_file"] == "tools.py"
    assert context.request_understanding["mutation_requested"]
    assert not context.request_understanding["live_host_execution_requested"]
    decision = classify_prompt_route(text, active_path="tools.py", execution_context=context)
    assert decision.mutation_scope == "file_modification" and decision.requires_confirmation
