import copy
import json

import pytest

from tech_connector.services.dcc_compact_planning_service import build_compact_plan_codec, SYSTEM
from tech_connector.services.prompt import prompt_execution_context_service as planner


HOSTS = ("maya", "unreal", "blender", "houdini", "motionbuilder", "substance_painter",
    "3dsmax", "photoshop", "gimp", "unity", "godot", "tech_connector")


def fixture(host="blender", unknown=False, checks=False):
    params = {"type": "object", "required": ["name", "height"], "properties": {
        "name": {"type": "string", **({} if unknown else {"const": "Hero"})},
        "height": {"type": "number", "const": 4}, "color": {"type": "array", "items": {"type": "number"}}},
        "additionalProperties": False}
    metadata = {"check_ids": {"type": "array", "items": {"enum": ["C1"]}}} if checks else {}
    schema = {"properties": {"function_calls": {"items": {"oneOf": [{"properties": {
        "action_type": {"const": "execute_dcc"}, "arguments": {"type": "object", "required": ["host", "operation", "params"],
            "properties": {"host": {"const": host}, "operation": {"const": "asset.build"}, "params": params}},
        "reason": {"type": "string"}, **metadata}}]}},
        "context_requests": {"items": {"type": "object", "properties": {
            "kind": {"type": "string"}, "target": {"type": "string"}, "query": {"type": "string"},
            "host": {"type": "string"}}, "additionalProperties": False}}}}
    packet = {"raw_prompt": "Build Hero with height 4; preserve the existing rig.",
        "semantic_hypothesis": {"host": host}, "context_candidates": [
            {"kind": "dcc_api_resolution", "value": {"internal_operations": [{"key": "asset.build", "label": "Build Asset",
                "description": "Build an asset with editable height"}], "stages": [{"request": "preserve the existing rig"}]}},
            {"kind": "jira_task_requirements", "value": {"complete": True, "planning_text": "Preserve the rig"}}]}
    return packet, schema


@pytest.mark.parametrize("host", HOSTS)
def test_generation_cannot_submit_partial_work_and_a_stop_signal(host):
    from jsonschema import Draft202012Validator
    from tech_connector.services.dcc_compact_planning_service import compact_decoder_schema
    codec = build_compact_plan_codec(*fixture(host))
    original = copy.deepcopy(codec.schema)
    grammar = compact_decoder_schema(codec.schema)
    Draft202012Validator.check_schema(grammar)
    # Local decoding must select the branches, including the tool arguments.
    from tech_connector.services.llama_cpp_service import _decoder_contract
    decoded = _decoder_contract(grammar)
    assert set(decoded) <= {"oneOf", "$defs"}
    assert decoded["oneOf"] == grammar["oneOf"]
    assert all("calls" in branch["required"] for branch in grammar["oneOf"])
    assert original == codec.schema
    check = Draft202012Validator(grammar)
    ready = {"calls": [{"op": "t0"}]}
    initial = Draft202012Validator(compact_decoder_schema(codec.schema, first_proposal=True))
    initial.validate(ready)
    assert not initial.is_valid(dict(ready, diagnosis="There has been no failure"))
    assert not initial.is_valid({"calls":[{"op":"t0", "why":"Repeated explanation"}]})
    assert check.is_valid({"calls":[{"op":"t0", "why":"Responding to the previous failure"}]})
    assert codec.schema == original
    blocked = {"calls": [], "blocker": "Which object?"}
    fields = original["properties"]
    evidence = {"calls": [], "needs": [{"kind": fields["needs"]["items"]["properties"]["kind"]["enum"][0],
                                          "target": "Hero"}]}
    initial.validate(dict(evidence, diagnosis="Missing reference"))
    initial.validate(blocked)
    for response in (ready, blocked, evidence, dict(ready, diagnosis="State needs updating")):
        check.validate(response)
        Draft202012Validator(decoded).validate(response)
        Draft202012Validator(codec.schema).validate(response)
        codec.expand(response)
    for bad in ({"calls": []}, dict(ready, blocker="Which object?"),
                dict(ready, needs=evidence["needs"]), dict(blocked, needs=evidence["needs"]),
                {"calls":[{"op":"unknown"}]}, {"calls":[],"more_tools":True}):
        assert not check.is_valid(bad)
        assert not Draft202012Validator(decoded).is_valid(bad)
    focus = copy.deepcopy(original)
    focus["properties"]["more_tools"] = {"type":"boolean"}
    check = Draft202012Validator(compact_decoder_schema(focus))
    check.validate({"calls":[], "more_tools":True})
    assert not check.is_valid(dict(ready, more_tools=True))


@pytest.mark.parametrize("host", HOSTS)
def test_all_host_codecs_reconstruct_controller_values_without_model_bookkeeping(host):
    packet, schema = fixture(host)
    original = copy.deepcopy((packet, schema))
    codec = build_compact_plan_codec(packet, schema)
    assert codec is not None
    decoded = codec.expand({"calls": [{"op": "t0"}]})
    assert decoded == {"function_calls": [{"action_type": "execute_dcc", "arguments": {
        "host": host, "operation": "asset.build", "params": {"name": "Hero", "height": 4}},
        "reason": "Build Asset"}], "context_requests": []}
    assert codec.packet["raw_prompt"] == packet["raw_prompt"]
    assert codec.packet["context_candidates"][1] == packet["context_candidates"][1]
    assert codec.packet["context_candidates"][0]["value"]["stages"] == packet["context_candidates"][0]["value"]["stages"]
    assert (packet, schema) == original


@pytest.mark.parametrize("response", [
    {"calls": [{"op": "unknown"}]}, {"calls": [{"op": {}}]},
    {"calls": [{"op": "t0", "args": {"height": 2}}]},
    {"calls": [{"op": "t0", "args": {"host": "maya"}}]},
    {"calls": [{"op": "t0", "args": {"invented": 1}}]},
    {"calls": [{"op": "t0", "action_type": "write_file"}]},
    {"calls": [{"op": "t0"}], "blocker": "Which rig?"}, {"calls": []},
    {"calls": [], "needs": [{"kind": "invented", "target": "bpy"}]},
    {"calls": [], "needs": [{"kind": "dcc_native_api_schema", "target": "unreal", "host": "unreal"}]},
])
def test_untrusted_model_cannot_override_values_scope_tools_or_empty_completion(response):
    codec = build_compact_plan_codec(*fixture())
    with pytest.raises(ValueError):
        codec.expand(response)


@pytest.mark.parametrize("source", ["planner_api_discovery", "gap_api_resolver"])
def test_tool_lookup_cannot_author_a_write_destination(source):
    from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request
    example = "Create an actor Blueprint at /Game/Examples/OnlyAnExample"
    resolution = resolve_universal_api_request("unreal", example, progressive=True)
    candidate = {"source":source, "kind":"dcc_api_resolution", "value":resolution}
    original = copy.deepcopy(candidate)
    prompt = "Look up the available tools"
    projected = planner._compact_dcc_candidates([candidate], prompt)[0]["value"]
    assert candidate == original
    assert projected["internal_operations"]
    assert projected["discovery_only"] and projected["stages"] == []
    assert planner._required_named_creations([candidate]) == []


@pytest.mark.parametrize("host", HOSTS)
def test_ranked_complementary_contracts_require_distinct_user_evidence(host):
    stage = {"request": "Create a sky background and add audio markers to the scene.",
             "candidate": "scene.make_background", "uncovered_outcomes": ["check_additional_action:add"],
             "typed_candidates": [
                {"key":"scene.make_background", "label":"Create Sky Background", "mutates_project":True},
                {"key":"scene.add_markers", "label":"Add Markers", "required":["audio_id"], "mutates_project":True},
                {"key":"scene.clear", "label":"Clear Sky Background", "mutates_project":True},
             ]}
    resolution = {"host":host, "schema":"tech_connector.universal_dcc_api_resolution.v1", "stages":[stage]}
    projected = planner._compact_dcc_candidates(
        [{"kind":"dcc_api_resolution", "value":resolution}], stage["request"])[0]["value"]
    assert {op["key"] for op in projected["internal_operations"]} == {"scene.make_background", "scene.add_markers"}
    assert planner._complementary_tools(dict(stage, request="Inspect the sky background and audio markers.")) == set()
    assert planner._complementary_tools(dict(stage, uncovered_outcomes=[])) == set()


@pytest.mark.parametrize("candidate", ["", "scene.inspect_state"])
def test_compaction_keeps_an_affirmative_writer_when_there_is_no_direct_match(candidate):
    prompt = "Create an audio marker, keep the mix unchanged and do not create an audio bus."
    stage = {"request": prompt, "candidate": candidate, "requires_workflow_composition": True,
             "uncovered_outcomes": [], "typed_candidates": [
                 {"key": "scene.inspect_state", "mutates_project": False},
                 {"key": "timeline.author_audio_markers", "mutates_project": True},
                 {"key": "mixer.create_audio_bus", "mutates_project": True},
                 {"key": "timeline.delete_audio_markers", "mutates_project": True},
                 {"key": "mixer.create_mix", "mutates_project": True}]}
    resolution = {"host": "blender", "schema": "tech_connector.universal_dcc_api_resolution.v1",
                  "stages": [stage]}
    source = [{"kind": "dcc_api_resolution", "value": resolution}]
    original = copy.deepcopy(source)
    value = planner._compact_dcc_candidates(source, prompt)[0]["value"]
    assert source == original
    assert {op["key"] for op in value["internal_operations"] if op["mutates_project"]} == {
        "timeline.author_audio_markers"}
    assert value["stages"][0]["candidate"] == candidate
    assert value["stages"][0]["requires_workflow_composition"]


def test_registered_authoring_tools_and_their_dependencies_reach_the_decoder():
    from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request

    prompt = ("Give me a cinematic under /Game/Studio/Opening called Intro. "
              "Create a camera and add a camera cut, then inspect the last frame.")
    result = resolve_universal_api_request("unreal", prompt, limit_per_stage=1, progressive=True)
    assert all(s["candidate"] != "runtime.inspect_actor_state" for s in result["stages"])
    assert all(not s["outcome_coverage_verified"] for s in result["stages"])
    compact = planner._compact_dcc_candidates([{"kind": "dcc_api_resolution", "value": result}], prompt)
    packet = {"raw_prompt": prompt, "context_candidates": compact,
              "semantic_hypothesis": {"host": "unreal", "mutation_requested": True}}
    codec = build_compact_plan_codec(packet, planner._dcc_planning_response_schema(packet))
    tools = {tool["operation"] for tool in codec.packet["tools"]}
    assert {"sequencer.author_camera_cuts", "sequencer.create_level_sequence",
            "sequencer.validate_playback"} <= tools
    assert codec.packet["raw_prompt"] == prompt
    assert "blueprint.create_spline_sweep" not in tools
    camera = next(t for t in codec.packet["tools"] if t["operation"] == "sequencer.author_camera_cuts")
    fields = camera["argument_contract"]["cameras"]["items"]["properties"]
    assert {"start_frame", "end_frame", "keys"} <= fields.keys()
    assert {"frame", "location", "rotation"} <= fields["keys"]["items"]["properties"].keys()


def test_camera_contract_rejects_malformed_keys_before_dispatch():
    from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments

    def findings(cameras):
        return validate_dcc_operation_arguments("unreal", "sequencer.author_camera_cuts", {
            "sequence_path": "/Game/Reel/Intro", "cameras": cameras})

    assert not findings([{"name": "CloseUp", "start_frame": 10, "end_frame": 18,
                          "keys": [{"frame": 13, "location": [100, 0, 50]}]}])
    assert findings([])
    assert findings([{"keys": [{"location": [0, 0]}]}])
    assert findings([{"keys": [{"frame": "later"}]}])
    assert findings([{"keys": [{"timecode": 1}]}])


def test_material_graph_contract_preserves_aliases_and_checks_nested_inputs():
    from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments

    def findings(**overrides):
        params = {"asset_path": "/Game/Test/M_Tint",
                  "nodes": [{"id":"color", "expression_class":"MaterialExpressionConstant3Vector"}],
                  "outputs": [{"source":"color", "material_property":"MP_BASE_COLOR"}]}
        return validate_dcc_operation_arguments("unreal", "material.create_from_spec", {**params, **overrides})

    assert not findings()
    assert not findings(nodes=[{"id":"a", "class":"unreal.MaterialExpressionConstant"}],
                        outputs=[{"source":"a", "property":"MP_ROUGHNESS"}])
    assert findings(nodes=[{"id":"a"}])
    assert findings(nodes=[{"id":"a", "class":"SomeObject"}])
    assert findings(connections=[{"source":"a"}])
    assert findings(outputs=[{"source":"a"}])
    assert findings(outputs=[])


def test_review_receives_registered_cut_bounds_without_the_writers_timing_or_claims():
    from types import SimpleNamespace
    from tech_connector.services.prompt.quantity_review_service import compare_quantities
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation

    operation = registered_dcc_operation("unreal", "sequencer.author_camera_cuts")
    schema = operation.input_schema["properties"]["cameras"]["items"]["properties"]
    candidate = {"function_calls":[{"call_id":"planned_1", "action_type":"execute_dcc",
        "arguments":{"host":"unreal", "operation":operation.key,
                     "quantity_definitions":{"cameras[].end_frame":"bogus"},
                     "params":{"sequence_path":"/Game/Reel/Intro", "cameras":[
                         {"end_frame":9107, "keys":[{"frame":9106}, {"frame":9105}]}]}}}]}
    def review(route, packet, limit):
        assert all(value not in str(packet) for value in ("bogus", "9107", "9106", "9105"))
        frame = schema["keys"]["items"]["properties"]["frame"]["description"]
        assert packet["field_definitions"] == {
            "n0":schema["end_frame"]["description"], "n1":frame, "n2":frame}
        return [{"field":"n0","expression":"3*25","clause":"a"}]
    route = SimpleNamespace(provider="llamacpp", model="test", cloud_active=False)
    check, = compare_quantities({"a":"Run for 3 seconds at 25 fps."}, candidate, route, 4096, propose=review)
    assert check["predicted"] == 75 and not check["agrees"]


def test_content_path_alone_does_not_establish_an_unreal_domain():
    from tech_connector.services.unreal.unreal_operation_service import find_best_unreal_operation

    prompt = "Give me a cinematic called LS_Reel. It lasts exactly six seconds at 24 fps"
    assert find_best_unreal_operation(prompt.replace("called", "under /Game/Studio/Opening called")) == (
        find_best_unreal_operation(prompt))


@pytest.mark.parametrize("prompt", [
    "Inspect the camera cuts and give me a report.",
    "Do not create a camera cut.",
    'Show the documentation for "create a camera cut".',
    "Keep the camera cuts and leave the timeline alone.",
])
def test_read_and_preserve_clauses_do_not_promote_writers(prompt):
    from tech_connector.services.universal_dcc_api_service import _authoring_components, _constructor_evidence

    rows = [{"key": "timeline.author_camera_cuts", "mutates_project": True},
            {"key": "timeline.create_camera_cut", "mutates_project": True}]
    assert not _authoring_components(prompt, rows)
    assert not _constructor_evidence(prompt, rows)


def test_independent_description_hits_cannot_promote_an_unrelated_constructor():
    from tech_connector.services.universal_dcc_api_service import _constructor_evidence

    rows = [{"key": "geometry.create_sweep", "mutates_project": True,
             "description": "Create a profile from point data. Updates each frame until the end.",
             "input_schema": {"properties": {"control_points": {}}}}]
    assert not _constructor_evidence("Make a point light. Inspect the end frame.", rows)


def test_authoring_subjects_follow_registered_products_without_granting_writes():
    from tech_connector.services.universal_dcc_api_service import _authoring_components
    rows = [{"key":"layout.place_object", "mutates_project":True,
             "invocation_contract":{"authoring_subjects":["hex prism","bracket"]}}]
    assert _authoring_components("Create a hex prism. Then inspect its bounds.", rows) == ["layout.place_object"]
    assert _authoring_components("Place four brackets.", rows) == ["layout.place_object"]
    for text in ("Inspect the hex prism.", "Do not place brackets.", "Create a box named Bracket.",
                 "Create a hex. Inspect a prism.", "Make a report using the bracket.",
                 "Create an object under /Game/Bracket/Things."):
        assert not _authoring_components(text, rows)


def test_unreal_registered_subtasks_survive_independent_stage_ranking():
    from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request
    prompt = ("Build a material with editable parameters and a custom output. "
              "Place two cylinders. Add navigation bounds. Inspect the result.")
    result = resolve_universal_api_request("unreal", prompt, limit_per_stage=1, progressive=True)
    compact = planner._compact_dcc_candidates([{"kind":"dcc_api_resolution","value":result}],prompt)
    ops = {op["key"] for op in compact[0]["value"]["internal_operations"]}
    assert {"level.place_mesh_actors","navigation.add_nav_mesh_bounds",
            "material.create_from_spec","material.inspect"} <= ops
    assert not any(s["outcome_coverage_verified"] for s in result["stages"])


def test_template_catalog_exposes_paired_choices_and_validated_receipt_links(tmp_path):
    from tech_connector.services.engine_editor_operation_service import (
        editor_operation_registry, native_editor_argument_findings)
    from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request
    from tech_connector.game_engine.authoring.game_template_service import available_game_templates
    from tech_connector.game_engine.authoring.game_template_catalog import resolve_game_template
    create = "editor.create_game_project_from_template"
    prompt = "Build a top down playable project called Estuary. Inspect the world."
    result = resolve_universal_api_request("tech_connector", prompt, limit_per_stage=1, progressive=True)
    ops = {op["key"]:op for op in result["stages"][0]["workflow_operations"]}
    assert {create, "editor.inspect_playable_world", "editor.validate_playable_project"} <= ops.keys()
    fields = ops[create]["input_schema"]["properties"]
    for entry in available_game_templates():
        assert entry["qualified_id"] in fields["variant_id"]["description"]
        assert resolve_game_template(entry["qualified_id"]).to_dict() == entry
        with pytest.raises(KeyError):
            resolve_game_template(entry["qualified_id"], "conflicting")
    assert {"level_asset_id","ruleset_asset_id","build_profile_asset_id"} <= set(
        editor_operation_registry(only=create)[create].invocation_contract["result_fields"])
    def call(op, **params):
        return {"arguments":{"host":"tech_connector","operation":op,"params":params}}
    ref = {"from_action":"planned_1", "result_path":"level_asset_id"}
    steps = [call(create, template_id="top_down",variant_id="strategy"),
             call("editor.inspect_playable_world",level_asset_id=ref)]
    assert not native_editor_argument_findings({"function_calls":steps}, tmp_path)
    for wrong in ("ruleset_asset_id","asset_id","invented"):
        ref["result_path"] = wrong
        assert native_editor_argument_findings({"function_calls":steps}, tmp_path)
    assert native_editor_argument_findings({"function_calls":[call(create, template_id="top_down",
        variant_id="survival_horror")]}, tmp_path)
    assert native_editor_argument_findings({"function_calls":[steps[0], steps[0]]}, tmp_path)


def test_unknown_arguments_and_acceptance_bindings_remain_model_owned_data():
    codec = build_compact_plan_codec(*fixture(unknown=True, checks=True))
    with pytest.raises(ValueError, match="omitted required"):
        codec.expand({"calls": [{"op": "t0"}]})
    plan = codec.expand({"calls": [{"op": "t0", "args": {"name": "Copper", "color": [.2,.4,.6]}, "check_ids": ["C1"]}]})
    assert plan["function_calls"][0]["arguments"]["params"] == {"height": 4, "name": "Copper", "color": [.2,.4,.6]}
    assert plan["function_calls"][0]["check_ids"] == ["C1"]
    assert codec.expand({"calls": [], "needs": [{"kind": "dcc_native_api_schema", "target": "bpy.types.Object"}]}) == {
        "function_calls": [], "context_requests": [{"kind": "dcc_native_api_schema", "target": "bpy.types.Object", "host": "blender"}]}


@pytest.mark.parametrize("mcp_inventory", [{}, {"configured": True, "selected_server": "", "tools": [], "discovery_status": "not_requested"}])
def test_real_decoder_wire_restores_exact_values_and_canonical_inspector(monkeypatch, mcp_inventory):
    from tech_connector.services import llm_router_service as router
    from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request
    prompt = "In Blender, create a metal procedural wall named Hero, 4 metres high and 60 cm thick."
    packet = {"raw_prompt": prompt, "mcp_context": mcp_inventory, "settings": {"dcc_compact_planning_enabled": True}, "_response_tokens": 512,
        "semantic_hypothesis": {"host": "blender", "mutation_requested": True, "live_host_execution_requested": True},
        "context_candidates": [{"kind": "dcc_api_resolution", "value": resolve_universal_api_request("blender", prompt, progressive=True)}]}
    def generate(**kw):
        assert kw["system"].startswith("Interpret the WHOLE user request")
        assert "Boolean Blueprint functions" not in kw["system"]
        assert "function_calls" not in kw["response_format"]["properties"]
        wire = json.loads(kw["prompt"])
        tool = next(row for row in wire["tools"] if row["operation"] == "modeling.create_procedural_wall")
        assert wire["known_arguments"][tool["id"]] == {"name": "Hero", "height": 4, "thickness": .6, "style": 1}
        return json.dumps({"calls": [{"op": tool["id"]}]}, separators=(",", ":"))
    monkeypatch.setattr(router, "generate_llm_response", generate)
    plan = planner._model_json(planner._PLANNING_SYSTEM, packet)
    assert plan["planning_wire_protocol"] == "compact_v1"
    grounded = planner._normalise_idempotent_dcc_calls(plan, prompt=prompt)
    builder, inspector = grounded["function_calls"]
    assert builder["arguments"]["params"] == {"name": "Hero", "height": 4, "thickness": .6, "style": 1}
    assert len(inspector["expected_outcomes"]) == 4
    assert any(check.get('path') == 'result.material_style_matches' and check.get('equals') is True
               for check in inspector['expected_outcomes'])
    assert packet["_planning_model_calls"][0]["wire_protocol"] == "compact_v1"


def test_native_transaction_references_and_rollback_grammar_survive_the_codec():
    packet = {"raw_prompt": "Create and inspect an object", "semantic_hypothesis": {"host": "blender"},
        "context_candidates": [{"kind": "dcc_native_api_schema", "source": "live_native_api", "value": {"ok": True}}]}
    canonical = planner._dcc_planning_response_schema(packet)
    codec = build_compact_plan_codec(packet, canonical)
    native = next(key for key, value in codec.bindings.items() if value["fixed_arguments"].get("operation") == "native_api.transaction")
    steps = [{"id": "mesh", "action": "call", "path": "bpy.data.meshes.new", "args": ["Hero"],
        "rollback": [{"action": "call", "path": "bpy.data.meshes.remove", "args": [{"$ref": "mesh"}]}]}]
    result = codec.expand({"calls": [{"op": native, "args": {"session_port": 123, "steps": steps}}]})
    assert result["function_calls"][0]["arguments"]["params"]["steps"] == steps
    assert codec.schema["$defs"] == canonical["$defs"]


def test_truncated_plan_regenerates_with_a_larger_output_budget(monkeypatch):
    from tech_connector.services import llm_router_service as router
    from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request

    prompt = "In Blender, create a metal procedural wall named Hero, 4 metres high and 60 cm thick."
    packet = {"raw_prompt":prompt, "settings":{"ollama_max_num_ctx":8192}, "_response_tokens":256,
        "semantic_hypothesis":{"host":"blender", "mutation_requested":True, "live_host_execution_requested":True},
        "context_candidates":[{"kind":"dcc_api_resolution", "value":resolve_universal_api_request("blender", prompt, progressive=True)}]}
    metrics, requested = {}, []
    monkeypatch.setattr(router, "peek_last_inference_metrics", lambda: dict(metrics))
    def generate(**kwargs):
        requested.append(kwargs["options"]["num_predict"])
        wire = json.loads(kwargs["prompt"])
        writer = next(row for row in wire["tools"] if row["operation"] == "modeling.create_procedural_wall")
        if len(requested) == 1:
            metrics.update(completion_reason="length", output_tokens=requested[-1])
            return '{"calls":[{"op":'
        metrics.update(completion_reason="stop", output_tokens=20)
        return json.dumps({"calls":[{"op":writer["id"]}]})
    monkeypatch.setattr(router, "generate_llm_response", generate)
    planned = planner._model_json(planner._PLANNING_SYSTEM, packet, timeout=30)
    assert requested == [256, 768]
    assert planned["function_calls"][0]["arguments"]["params"]["name"] == "Hero"
    assert len(packet["_planning_model_calls"]) == 2


@pytest.mark.parametrize(("persistence", "bound_save", "model_save"), [
    ("", False, False),
    (" Do not save any package to disk.", True, False),
    (" Do not save unrelated assets.", False, True),
])
def test_unreal_scoped_member_plan_has_required_write_not_an_optional_catalog_read(
        monkeypatch, persistence, bound_save, model_save):
    from tech_connector.services import llm_router_service as router
    from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request

    asset = "/Game/Tests/ABP_Copy"
    prompt = f"Inspect BP_Hero's Unreal animation setup, then on {asset} only, add an off-by-default Boolean preview switch called bPreview.{persistence}"
    candidates = [{"kind":"dcc_api_resolution", "value":resolve_universal_api_request("unreal", prompt, limit_per_stage=3)},
                  {"kind":"explicit_blueprint_write_scope", "value":{"write_packages":[asset]}}]
    packet = {"raw_prompt":prompt, "settings":{"ollama_max_num_ctx":6144}, "_response_tokens":512,
              "semantic_hypothesis":{"host":"unreal", "mutation_requested":True, "live_host_execution_requested":True},
              "context_candidates":candidates, "required_creations":planner._required_named_creations(candidates)}
    def generate(**kwargs):
        wire = json.loads(kwargs["prompt"])
        assert wire["raw_prompt"] == prompt
        action = wire["required_build_actions"][0]
        assert action["operation"] == "blueprint.create_variable"
        assert ("save" in action["argument_contract"]["properties"]) is not bound_save
        assert "variable_name" not in action["argument_contract"]["properties"]
        known = wire["known_arguments"][action["tool"]]
        assert known["variable_name"] == "bPreview"
        if bound_save:
            assert known["save"] is False
        assert "independent readback" in wire["scoped_member_completion"]
        return json.dumps({"required_calls":{"r1":{"args":{} if bound_save else {"save":model_save}}}, "calls":[]})
    monkeypatch.setattr(router, "generate_llm_response", generate)
    plan = planner._model_json(planner._PLANNING_SYSTEM, packet)
    assert plan["function_calls"][0]["arguments"]["params"] == {
        "blueprint_path":asset, "variable_name":"bPreview", "variable_type":"bool", "default_value":False,"is_array":False,"save":model_save}


def test_native_mcp_codebook_keeps_server_tool_schema_sequence_and_approval(monkeypatch):
    from tech_connector.services import llm_router_service as router
    from tech_connector.engine.providers import ActionGraphProvider
    from tech_connector.engine.request_context import RequestContext
    tools = [{"name": name, "read_only": read_only, "input_schema": {"type": "object", "required": ["name"],
        "properties": {"name": {"type": "string"}}, "additionalProperties": False}}
        for name, read_only in (("inspect", True), ("build", False))]
    packet = {"raw_prompt": "Use Maya MCP to inspect Hero then build Hero", "semantic_hypothesis": {
        "host": "maya", "live_host_execution_requested": True, "mutation_requested": True},
        "mcp_context": {"configured": True, "selected_server": "maya", "tools": tools}}
    def generate(**kw):
        assert kw["system"].startswith("Interpret the WHOLE user request")
        assert "In Maya, pass exact node/plug names" in kw["system"]
        assert "Boolean Blueprint functions" not in kw["system"]
        wire = json.loads(kw["prompt"])
        assert "tools" not in wire["mcp_context"]
        by_name = {row["operation"]: row["id"] for row in wire["tools"]}
        return json.dumps({"calls": [{"op": by_name[name], "args": {"name": "Hero"}} for name in ("inspect", "build")]})
    monkeypatch.setattr(router, "generate_llm_response", generate)
    plan = planner._model_json(planner._PLANNING_SYSTEM, packet)
    assert plan["planning_wire_protocol"] == "compact_v1"
    validated = planner._validate_planning_result(plan, planner._action_catalog(), {},
        original_prompt=packet["raw_prompt"], mcp_context=packet["mcp_context"])
    assert [call["action_type"] for call in validated["function_calls"]] == ["mcp_read_tool", "mcp_call_tool"]
    assert all(call["arguments"]["server"] == "maya" for call in validated["function_calls"])
    graph = ActionGraphProvider()._plan_from_route_decision(RequestContext(text=packet["raw_prompt"]), {
        "execution_context": {"planning_result": validated}})
    assert [action["requires_approval"] for action in graph["actions"]] == [False, True]
    assert graph["actions"][1]["depends_on"] == [graph["actions"][0]["id"]]


def test_complex_or_missing_mcp_schemas_keep_the_established_protocol():
    from tech_connector.services.dcc_compact_planning_service import mcp_canonical_schema
    assert mcp_canonical_schema({"selected_server": "maya", "tools": [{"name": "run"}]}) is None
    assert mcp_canonical_schema({"selected_server": "maya", "tools": [{"name": "run",
        "input_schema": {"type": "object", "$defs": {"step": {"type": "string"}}, "$ref": "#/$defs/step"}}]}) is None


def test_root_argument_constraints_are_preserved_or_use_the_full_protocol():
    packet, schema = fixture()
    arguments = schema["properties"]["function_calls"]["items"]["oneOf"][0]["properties"]["arguments"]["properties"]
    arguments["params"] = {"type": "object", "const": {"name": "Exact"}}
    codec = build_compact_plan_codec(packet, schema)
    assert codec.expand({"calls": [{"op": "t0"}]})["function_calls"][0]["arguments"]["params"] == {"name": "Exact"}
    arguments["params"] = {"type": "object", "allOf": [{"required": ["name"]}]}
    assert build_compact_plan_codec(packet, schema) is None
    packet, schema = fixture()
    arguments = schema["properties"]["function_calls"]["items"]["oneOf"][0]["properties"]["arguments"]["properties"]
    arguments["params"]["minProperties"] = 3
    codec = build_compact_plan_codec(packet, schema)
    assert codec.schema["properties"]["calls"]["items"]["oneOf"][0]["properties"]["args"]["minProperties"] == 1
    assert "args" in codec.schema["properties"]["calls"]["items"]["oneOf"][0]["required"]


def test_unsatisfied_compact_context_needs_cannot_leave_a_partial_edit(monkeypatch):
    prompt = "In Blender, create a copper material"
    monkeypatch.setattr(planner, "_mcp_prompt_context", lambda *a: {})
    monkeypatch.setattr(planner, "expand_prompt_context_candidates", lambda candidates, *a, **kw: candidates)
    monkeypatch.setattr(planner, "_cached_planning_model_json", lambda packet: {
        "interpreted_request": prompt, "primary_route": "action_graph", "steps": [{"action": "execute"}],
        "planning_wire_protocol": "compact_v1", "function_calls": [{"action_type": "execute_dcc",
            "arguments": {"host": "blender", "operation": "material.create", "params": {"material_name": "Copper"}}}],
        "context_requests": [{"kind": "dcc_native_api_schema", "host": "blender", "target": "bpy.types.Material"}]})
    plan, _ = planner.plan_prompt_with_context(prompt, {"host": "blender", "mutation_requested": True,
        "live_host_execution_requested": True}, {}, {}, [], {})
    assert plan["planning_failure"] and not plan["function_calls"] and not plan["execution_requested"]


def test_cloud_planning_can_explicitly_keep_the_canonical_wire_protocol(monkeypatch):
    from types import SimpleNamespace
    from tech_connector.services import llm_router_service as router
    from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request
    monkeypatch.setattr(router, "current_model_provider_route", lambda: SimpleNamespace(cloud_active=True))
    def generate(**kw):
        assert kw["system"] != SYSTEM
        assert "function_calls" in kw["response_format"]["properties"]
        return '{"function_calls":[],"context_requests":[]}'
    monkeypatch.setattr(router, "generate_llm_response", generate)
    prompt = "In Blender create a metal procedural wall named CloudTest, 4 metres high and .6 metres thick."
    result = planner._model_json(planner._PLANNING_SYSTEM, {"raw_prompt": prompt,
        "settings": {"dcc_compact_planning_enabled": False},
        "semantic_hypothesis": {"host": "blender", "live_host_execution_requested": True},
        "context_candidates": [{"kind": "dcc_api_resolution", "value": resolve_universal_api_request("blender", prompt, progressive=True)}]})
    assert "planning_wire_protocol" not in result
