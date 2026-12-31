"""Offline model-boundary regressions for shared host planning."""

import copy
import json

import pytest

from tech_connector.services import authenticated_provider_service as account
from tech_connector.services import llama_cpp_service as llama
from tech_connector.services import llm_router_service as router
from tech_connector.services import ollama_service, settings_service
from tech_connector.services.dcc_compact_planning_service import _compact_argument_contract
from tech_connector.services.prompt import prompt_execution_context_service as planner
from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request


def _packet():
    prompt = "In Unreal create a cube named Stage at (0,0,0) in the folder Blockout."
    return {
        "raw_prompt": prompt,
        "semantic_hypothesis": {"host": "unreal", "mutation_requested": True, "live_host_execution_requested": True},
        "context_candidates": [
            {"kind": "dcc_api_resolution", "value": resolve_universal_api_request("unreal", prompt, progressive=True)},
            {"kind": "host_session", "source": "live_bridge", "value": {
                "host": "unreal", "port": 18765, "scene": r"C:\private_root\Map.umap",
                "project_dir": r"C:\private_root", "session_id": "private_session", "level": "/Game/Maps/Map"}},
            {"kind": "application_selection", "value": {
                "application": "unreal", "selected_objects": [{"name": "Floor", "token": "private_token"}],
                "selection_count": 1}},
            {"kind": "development_context", "value": {"requirements": ["Keep lights"], "previous_observation": "Floor exists"}},
        ],
        "settings": {"planning_model": "llamacpp:Qwen4", "dcc_task_windows_enabled": False},
    }


@pytest.fixture
def captured(monkeypatch):
    """Keep router, queue and validation real. Stop immediately before I/O."""
    received = []
    monkeypatch.delenv("AI_STUDIO_PLANNING_MODEL", raising=False)
    monkeypatch.setattr(settings_service, "load_settings", lambda: {})
    from tech_connector.services.prompt.planning_budget import request_proposals
    assert request_proposals() == {}
    monkeypatch.setattr(ollama_service, "resident_planning_window", lambda *args: pytest.fail("Wrong provider"))
    monkeypatch.setattr(llama, "_slot_size", lambda _: 16384)

    def answer(model, prompt, system, schema):
        received.append((model, system, json.loads(prompt), schema))
        if "function_calls" in schema.get("properties", {}):
            return '{"function_calls":[],"context_requests":[]}'
        return '{"calls":[{"op":"t0","args":{"mesh":"Cube","actors":[{"label":"Stage","location":[0,0,0]}],"folder":"Blockout"}}]}'

    def local(model, prompt, system, schema, options, timeout):
        assert options["_planning_context_limit"] == 16384
        return answer(model, prompt, system, schema), {}

    def cloud(provider, model, prompt, system, schema, timeout, **options):
        assert provider == "openai"
        return answer(model, prompt, system, schema)

    monkeypatch.setattr(llama, "complete", local)
    monkeypatch.setattr(account, "query_account_provider", cloud)
    return received


LOCAL = router.LLMProviderRoute("llamacpp", "Qwen4")
CLOUD = router.LLMProviderRoute("openai", "gpt-6-astra", cloud_active=True, transport="account")


def test_character_estimate_does_not_discard_fitting_local_evidence(captured, monkeypatch):
    packet = _packet()
    details = "character-rich API documentation " * 1800
    packet["execution_safety"] = {"rules": [details]}
    counts = []
    def measure(prompt, system, *, capacity, response_tokens):
        assert details in prompt and capacity == 16384
        counts.append(response_tokens)
        return 10900
    monkeypatch.setattr(llama, "measured_prompt_fit", measure)
    with router.locked_model_provider_route(LOCAL):
        planner._model_json(planner._PLANNING_SYSTEM, packet)
    assert counts == [packet["_planning_input_profiles"][0]["output_reserved_tokens"] + 256]
    assert len(captured) == 1 and captured[0][2]["execution_safety"]["rules"] == [details]
    assert packet["_planning_input_profiles"][0]["rendered_prompt_tokens"] == 10900


def test_same_host_request_reaches_each_provider_with_same_contract(captured):
    original = _packet()
    original["execution_safety"] = {"rules": ["Apply on the host's main thread only."]}
    plans = []
    for route in (LOCAL, CLOUD):
        with router.locked_model_provider_route(route):
            plans.append(planner._model_json(planner._PLANNING_SYSTEM, copy.deepcopy(original)))
    assert [row[0] for row in captured] == ["Qwen4", "gpt-6-astra"]
    assert captured[0][1:] == captured[1][1:]
    assert plans[0]["function_calls"] == plans[1]["function_calls"]
    assert plans[0]["function_calls"][0]["arguments"]["params"]["folder"] == "Blockout"
    wire = captured[0][2]
    assert wire["tools"][0]["operation"] == "level.place_mesh_actors"
    assert len(captured[0][1]) < 2400
    assert wire["execution_safety"] == original["execution_safety"]
    assert set(wire["tools"][0]["unresolved_arguments"]) == set(wire["tools"][0]["argument_contract"])
    assert "18765" not in json.dumps(wire) and "private_" not in json.dumps(wire)
    groups = {c["kind"]: c["value"] for c in wire["context_candidates"]}
    assert groups["host_session"] == {"host": "unreal", "scene": "Map.umap", "level": "/Game/Maps/Map"}
    assert groups["application_selection"]["selected_objects"] == [{"name": "Floor"}]
    assert groups["development_context"] == original["context_candidates"][-1]["value"]


def test_follow_up_retains_evidence_contracts_and_strict_grammar_across_providers(captured):
    fresh = _packet()
    follow_up = copy.deepcopy(fresh)
    development = follow_up["context_candidates"][-1]["value"]
    development["prior_turns_unverified"] = [
        {"role": "user", "content": "Keep the stage clear of the existing floor lighting."}]
    for route, packet in ((LOCAL, fresh), (LOCAL, follow_up), (CLOUD, follow_up)):
        with router.locked_model_provider_route(route):
            planner._model_json(planner._PLANNING_SYSTEM, copy.deepcopy(packet))
    assert captured[1][1:] == captured[2][1:]
    _, system, wire, grammar = captured[1]
    assert "prior turns" in system and "prior turns" not in captured[0][1]
    assert wire["raw_prompt"] == fresh["raw_prompt"]
    assert grammar == captured[0][3]
    assert development in [r["value"] for r in wire["context_candidates"]]
    for before, after in zip(captured[0][2]["tools"], wire["tools"], strict=True):
        assert after == {k: v for k, v in before.items() if k != "unresolved_arguments"
                         and (k != "bound_arguments" or v)}
        assert set(before["unresolved_arguments"]) == set(after["argument_contract"])


@pytest.mark.parametrize("operation", ["script.run", "native_api.transaction", "blueprint.create_variable"])
def test_registered_short_form_does_not_replace_native_or_graph_protocols(operation):
    from types import SimpleNamespace
    from tech_connector.services.dcc_compact_planning_service import registered_authoring_request

    codec = SimpleNamespace(packet={"tools": [{"operation": operation}]},
                            composition_focused=False, property_focused=False)
    assert registered_authoring_request(codec) is None
    codec.packet.update(tools=[{"operation": "scene.update"}], verification_failure={"missing": ["read"]})
    assert registered_authoring_request(codec) is None


def test_dependency_hints_match_registry_without_hiding_alternative_tools():
    from tech_connector.services.dcc_compact_planning_service import _asset_dependency_hints
    from tech_connector.services.engine_editor_operation_service import asset_reference_mismatch
    from tech_connector.services.universal_dcc_api_service import typed_operation_descriptors

    labels = {op["key"]: op for op in typed_operation_descriptors("tech_connector")}
    ops = ["editor.create_item_definition", "editor.get_gameplay_system_asset",
           "editor.validate_gameplay_foundation_asset", "editor.properties"]
    tools = [{"operation": key, "id": str(i)} for i, key in enumerate(ops)]
    domains = _asset_dependency_hints(tools, labels)
    assert domains["produces"] == {"0": "gameplay_systems"}
    assert set(domains["requires"]) == {"1", "2"}
    for i, domain in domains["requires"].items():
        assert (domain != domains["produces"]["0"]) == bool(asset_reference_mismatch(ops[0], ops[int(i)]))
    assert _asset_dependency_hints(tools[1:], labels) is None
    assert _asset_dependency_hints(tools[:1], labels) is None
    assert [tool["operation"] for tool in tools] == ops


def test_portable_grammar_retains_full_model_visible_and_enforced_constraints(captured, monkeypatch):
    from tech_connector.services import diagnostic_service
    from tech_connector.services import dcc_compact_planning_service as compact

    logged = []
    monkeypatch.setattr(diagnostic_service, "log_ui_event", lambda event, **details: logged.append((event, details)))
    build = compact.build_compact_plan_codec
    def with_extended_limits(*args, **kwargs):
        codec = build(*args, **kwargs)
        if codec:
            # Simulate an arbitrary registered array larger than the local
            # grammar engine supports without changing the production tool.
            codec.packet["tools"][0]["argument_contract"]["actors"]["maxItems"] = 4096
            codec.schema["oneOf"][0]["properties"]["calls"]["items"]["oneOf"][0]["properties"]["args"]["properties"]["actors"]["maxItems"] = 4096
        return codec
    monkeypatch.setattr(compact, "build_compact_plan_codec", with_extended_limits)
    fingerprints = []
    for route in (LOCAL, CLOUD):
        with router.locked_model_provider_route(route):
            packet = _packet()
            planner._model_json(planner._PLANNING_SYSTEM, packet)
            fingerprints.append(packet["_planning_input_profiles"][-1]["input_fingerprints"])
    assert captured[0][1:] == captured[1][1:]
    assert captured[0][2]["tools"][0]["argument_contract"]["actors"]["maxItems"] == 4096
    assert fingerprints[0] and fingerprints[0] == fingerprints[1]
    assert "private_root" not in str(logged) and "Keep lights" not in str(logged)


def test_a_warm_plan_cannot_substitute_for_a_different_locked_provider(captured):
    from tech_connector.services.prompt.planning_budget import planning_budget
    with planning_budget(60):
        for route in (LOCAL, LOCAL, CLOUD, CLOUD):
            with router.locked_model_provider_route(route):
                planner._cached_planning_model_json(_packet())
    assert [r[0] for r in captured] == ["Qwen4", "gpt-6-astra"]
    with planning_budget(60), router.locked_model_provider_route(LOCAL):
        planner._cached_planning_model_json(_packet())
    assert [r[0] for r in captured] == ["Qwen4", "gpt-6-astra", "Qwen4"]


def test_preserves_complete_nested_contract_beyond_768_characters():
    details = {"type": "object", "required": ["name"], "additionalProperties": False,
               "properties": {f"option_{i}": {"type": "integer", "multipleOf": 3} for i in range(40)}}
    details["properties"]["name"] = {"type": "string", "pattern": r"^\w+$"}
    for schema in (details, {"type": "array", "items": details},
                   {"oneOf": [details, {"type": "null"}]}, {"type": "array", "items": {"$ref": "#/$defs/row"}}):
        assert _compact_argument_contract(schema) == schema


def test_host_context_on_initial_and_repair_passes(monkeypatch):
    packet = _packet()
    seen = []
    monkeypatch.setattr(planner, "_cached_planning_model_json", lambda data: seen.append(data) or {})
    monkeypatch.setattr(planner, "_mcp_prompt_context", lambda *a, **kw: {})
    supplied = packet["context_candidates"][-1]["value"]
    evidence = packet["context_candidates"][:1]
    for repair in (None, {"verification_failure": {"reason": "Missing readback"}}):
        _, evidence = planner.plan_prompt_with_context(
            packet["raw_prompt"], packet["semantic_hypothesis"], {}, {}, evidence, {},
            facts={"development_context": supplied, "settings": {"continuous_project_context_enabled": False}},
            repair_context=repair,
        )
    assert len(seen) == 2
    for request in seen:
        assert [row["value"] for row in request["context_candidates"] if row["kind"] == "development_context"] == [supplied]


def test_insufficient_llama_slot_blocks_before_generation(monkeypatch, captured):
    packet = _packet()
    monkeypatch.setattr(llama, "_slot_size", lambda _: 2048)
    with router.locked_model_provider_route(LOCAL):
        result = planner._model_json(planner._PLANNING_SYSTEM, packet)
    assert not result and not captured
    assert "2048" in packet["_model_failure"]


def test_inventory_paths_are_controller_only(captured):
    packet = _packet()
    inventory = {"host": "unreal", "identity": {"project": r"C:\private_root\Project", "pid": 789},
                 "session_port": 18765, "assets": [{"native_name": "/Game/Meshes/Wall",
                 "properties": {"source_path": r"C:\private_root\Wall.fbx", "revision": 3}}]}
    packet["context_candidates"].append({"kind": "dcc_project_context", "value": inventory,
                                         "source": "continuous_bridge_inventory"})
    for route in (LOCAL, CLOUD):
        with router.locked_model_provider_route(route):
            planner._model_json(planner._PLANNING_SYSTEM, packet)
    assert len(captured) == 2
    for _, _, wire, _ in captured:
        assert "private_" not in json.dumps(wire) and "18765" not in json.dumps(wire)
        item = next(row for row in wire["context_candidates"] if row["kind"] == "dcc_project_context")
        assert item["value"]["assets"][0]["native_name"] == "/Game/Meshes/Wall"
        assert item["value"]["assets"][0]["properties"]["revision"] == 3
    assert inventory["session_port"] == 18765 and "private_root" in inventory["identity"]["project"]


def test_earlier_requirements_protect_named_dependencies_in_small_windows():
    from tech_connector.services.dcc_compact_planning_service import project_discovery_evidence
    rows = [
        {"kind":"development_context", "value":{"prior_turns_unverified":[
            {"role":"user", "content":"Preserve /Game/Sets/Roof and its shader sockets. Check Rig.read_pose."}]}},
        {"kind":"dcc_project_context", "value":{"assets":[{"asset_path":"/Game/Sets/Roof"}]}},
        {"kind":"dcc_native_api_schema", "metadata":{"discovery_prefetch":True},
         "value":{"ok":True, "native_api":{"path":"Rig.read_pose"}}},
        {"kind":"dcc_development_context", "value":{"node_graphs":[{"nodes":[{"sockets":["tint"]}]}]}},
    ]
    packet = {"raw_prompt":"Use the same setup.", "context_candidates":rows}
    result = project_discovery_evidence(copy.deepcopy(packet))
    assert result["raw_prompt"] == packet["raw_prompt"]
    assert result["context_candidates"] == rows


def test_cloud_review_is_independent_of_local_worker_window():
    with router.locked_model_provider_route(CLOUD):
        assert planner._review_context_limit({"ollama_max_num_ctx":4096}) == 32768
        assert planner._review_context_limit({"ollama_max_num_ctx":8192, "cloud_max_context_tokens":49152}) == 49152


def test_review_keeps_evidence_and_respects_local_slot_and_cloud_lock(monkeypatch):
    from tech_connector.services.prompt import prompt_plan_verification_service as verifier
    evidence = _packet()["context_candidates"]
    observed = []

    def review(prompt, proposed, **kwargs):
        observed.append((router.current_model_provider_route(), kwargs["max_context_tokens"], proposed["context_evidence"]))
        return {"matches_request": True}

    monkeypatch.setattr(llama, "_slot_size", lambda _: 6144)
    monkeypatch.setattr(verifier, "verify_prompt_plan_alignment", review)
    monkeypatch.setattr(planner, "_complete_prompt_plan", lambda plan, verify, *a, **kw: (plan, verify(plan)))
    facts = {"settings": {"planning_model": "llamacpp:Qwen4", "cloud_max_context_tokens":8192,
                          "ollama_max_num_ctx":12288}}
    planner.review_development_plan("Build", {}, {"host":"unreal"}, evidence, facts)
    with router.locked_model_provider_route(CLOUD):
        planner.review_development_plan("Build", {}, {"host":"unreal"}, evidence, facts)
    assert [row[:2] for row in observed] == [(LOCAL, 6144), (CLOUD, 8192)]
    for _, _, candidates in observed:
        assert any(c["kind"] == "development_context" for c in candidates)
        assert "private_" not in json.dumps(candidates)
    assert "private_root" in evidence[1]["value"]["project_dir"]


def test_expansion_keeps_requested_schema_after_optional_context(monkeypatch):
    from tech_connector.services.prompt import prompt_context_request_service as reads
    prior = [{"kind":"optional_asset_inventory", "value":{"name":str(i)}} for i in range(36)]
    request = {"kind":"dcc_native_api_schema","host":"unreal","target":"unreal.Vector"}
    schema = {"path":"unreal.Vector","members":["x","y","z"]}
    facts = {"host_hint":"unreal"}
    host, port = reads.context_request_host_port(request, facts, "unreal")
    monkeypatch.setattr(reads, "read_native_schema_context",
                        lambda *a, **k: {(host, port, request["target"]):(schema, port)})
    monkeypatch.setattr(reads, "read_registered_inspection_context", lambda *a, **k: {})
    expanded = planner.expand_prompt_context_candidates(prior, [request], prompt="Inspect vector", facts=facts)
    assert expanded[:-1] == prior
    assert expanded[-1]["value"] == schema


def test_review_sizes_the_complete_calls_and_observations_together(monkeypatch):
    from tech_connector.services.prompt import prompt_plan_verification_service as verifier
    received = []

    def capture(**kwargs):
        received.append((kwargs["provider_route"], json.loads(kwargs["prompt"])["candidate_plan"]))
        return '{"clause_coverage":{"c1":{"status":"covered","evidence":"List items","call_ids":["mcp_1"]}}}'

    monkeypatch.setattr(router, "generate_llm_response", capture)
    monkeypatch.setattr(llama, "verification_timeout", lambda *args: 30)
    objects = ["object_" + str(i) for i in range(1450)]
    plan = {
        "function_calls": [{"action_type":"mcp_call_tool", "arguments":{"name":"list", "items":objects}}],
        "context_evidence": [{"kind":"dcc_registered_inspection", "source":"live_registered_inspection",
            "value":{"ok":True, "read_completed":True, "operation":"scene.snapshot",
                     "result":{"items":objects, "session_port":1234}}}],
    }
    for route in (LOCAL, CLOUD):
        with router.locked_model_provider_route(route):
            blocked = verifier.verify_prompt_plan_alignment(
                "List items", plan, require_clause_evidence=True, max_context_tokens=4096)
            assert not blocked["matches_request"] and not received
            verifier.verify_prompt_plan_alignment(
                "List items", plan, require_clause_evidence=True, max_context_tokens=32768)
            assert received and received[0][0] == route
            for _, candidate in received:
                assert candidate["function_calls"][0]["arguments"]["items"] == objects
                assert candidate["context_evidence"][0]["observations"] == {"items":objects}
            received.clear()


def test_review_keeps_last_step_parameter_goal_and_call_when_they_fit():
    from tech_connector.services.prompt import prompt_plan_verification_service as verifier
    names = [f"item_{i}" for i in range(65)]
    plan = {
        "operation_plan":{"steps":names, "parameters":{"parameters":dict.fromkeys(names, True),
                                                        "required_parameter_names":names}},
        "task_graph":{"goals":[{"objective":name} for name in names]},
        "function_calls":[{"action_type":"mcp_call_tool","arguments":{"name":name}} for name in names],
    }
    candidate = verifier._compact_candidate(plan)
    assert candidate["function_calls_complete"] and len(candidate["function_calls"]) == len(names)
    assert candidate["operation_steps"] == names
    assert candidate["goals"][-1]["objective"] == names[-1]
    assert names[-1] in candidate["operation_parameters"]["parameters"]
    assert candidate["operation_parameters"]["required_parameter_names"].endswith(names[-1])


def test_mcp_nested_arguments_and_permissions_are_model_visible(captured):
    packet = _packet()
    fields = {f"option_{i}": {"type": "number", "minimum": 0} for i in range(40)}
    schema = {"type": "object", "additionalProperties": False, "properties": {
        "mesh": {"type": "string"}, "folder": {"type": "string"},
        "actors": {"type": "array", "items": {"type": "object", "properties": {
            **fields, "label": {"type": "string"}, "location": {"type": "array", "items": {"type": "integer"}}}}}}}
    packet["mcp_context"] = {"configured": True, "selected_server": "editor", "tools": [
        {"name": "place", "read_only": False, "input_schema": schema},
        {"name": "inspect", "read_only": True, "input_schema": schema},
    ]}
    for route in (LOCAL, CLOUD):
        with router.locked_model_provider_route(route):
            plan = planner._model_json(planner._PLANNING_SYSTEM, copy.deepcopy(packet))
        assert plan["function_calls"][0]["action_type"] == "mcp_call_tool"
    assert captured[0][1:] == captured[1][1:]
    tools = captured[0][2]["tools"]
    assert [tool["read_only"] for tool in tools] == [False, True]
    assert all(tool["argument_contract"]["actors"] == schema["properties"]["actors"] for tool in tools)


def test_window_retains_tool_contract_and_uncovered_work():
    from tech_connector.services.prompt.planning_window_service import _focus_packet

    details = "Requires read permission. " + "Usage information. " * 60 + "Returns only the active scene."
    contract = {"kind": "dcc_api_resolution", "value": {
        "stages": [{"candidate": "inspect", "uncovered_outcomes": ["material_assignment"]}]}}
    facts = {"kind": "development_context", "value": {"requirements": ["Preserve selected actors"]}}
    wire = {"raw_prompt": "Inspect and update a material", "context_candidates": [contract, facts],
            "tools": [{"id": "t0", "operation": "inspect", "context_read_safe": True, "description": details}]}
    part = _focus_packet(wire, "Inspect", [], 1, 2)
    assert part["tools"][0]["description"] == details
    assert facts in part["context_candidates"]
    assert "material_assignment" in json.dumps(part["context_candidates"])


@pytest.mark.parametrize("notes", ["", "Preserve the established dimensions. " * 240])
def test_fitting_multistep_request_uses_one_complete_proposal_per_provider(captured, notes):
    packet = _packet()
    packet["settings"].pop("dcc_task_windows_enabled")
    packet["raw_prompt"] += " Then inspect the cube. Then verify its location."
    packet["context_candidates"][-1]["value"]["notes"] = notes
    for route in (LOCAL, CLOUD):
        with router.locked_model_provider_route(route):
            planner._model_json(planner._PLANNING_SYSTEM, copy.deepcopy(packet))
    assert [row[0] for row in captured] == ["Qwen4", "gpt-6-astra"]
    assert captured[0][1:] == captured[1][1:]
    assert captured[0][2]["raw_prompt"] == packet["raw_prompt"]
    assert captured[0][2]["context_candidates"][-1]["value"]["notes"] == notes


def test_canonical_fallback_shows_the_effective_argument_contract(captured):
    packet = _packet()
    packet["settings"]["dcc_compact_planning_enabled"] = False
    for route in (LOCAL, CLOUD):
        with router.locked_model_provider_route(route):
            planner._model_json(planner._PLANNING_SYSTEM, copy.deepcopy(packet))
    assert len(captured) == 2 and captured[0][1:] == captured[1][1:]
    _, _, wire, schema = captured[0]
    tool = wire["context_candidates"][0]["value"]["internal_operations"][0]
    definitions = schema["properties"]["function_calls"]["items"]["oneOf"]
    expected = definitions[0]["properties"]["arguments"]["properties"]["params"]
    assert tool["input_schema"] == expected


def test_compact_planner_knows_what_the_controller_will_check():
    prompt = "In Blender create a wall named North."
    packet = {"raw_prompt": prompt, "semantic_hypothesis": {"host": "blender"},
              "context_candidates": [{"kind": "dcc_api_resolution", "value": {"internal_operations": [{
                  "key": "modeling.create_procedural_wall", "inspection": {"operation": "modeling.inspect_procedural_wall",
                      "params": {"name": "name"}, "checks": {"height": {"parameter": "height"}}}}]}}]}
    compact = planner._compact_typed_dcc_packet(packet)
    actual = compact["context_candidates"][0]["value"]["internal_operations"][0]["inspection"]
    assert actual == packet["context_candidates"][0]["value"]["internal_operations"][0]["inspection"]


@pytest.mark.parametrize("host", ["blender", "maya", "motionbuilder", "unreal", "houdini", "3dsmax"])
def test_scene_measurements_survive_both_review_paths(host):
    from tech_connector.services.prompt.prompt_plan_verification_service import _compact_candidate
    from tech_connector.services.prompt.quantity_review_service import _starting_measurements

    matrix = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, -8, 2, 0, 1]
    obj = {"native_id": "Seat", "parent_native_id": "Bench", "bbox": (-9, 1, -1, -7, 3, 1),
           "rotation_order": "XYZ", "world_matrix": matrix, "token": "private",
           "geometry": {"vertices": [[4, 0, 9]]}}
    before = copy.deepcopy(obj)
    for live in (False, True):
        evidence = {"host": host, "up_axis": "Y", "units": "cm", "session_port": 5522,
                    "objects" if live else "selected_objects": [obj]}
        if live:
            evidence.update(ok=True, safe_to_bind=True)
        candidate = {"kind": "dcc_development_context" if live else "application_selection",
                     "source": "live_dcc_development_context" if live else "fixture", "value": evidence}
        for flags in ({}, {"stale": True}, {"truncated": True}, {"selection_count": 5}):
            candidate["value"] = {**evidence, **flags}
            packet = planner._review_evidence({}, [candidate], "Double the height of the seat.")
            compact = _compact_candidate(packet)
            measurements = _starting_measurements(compact)
            if flags:
                assert not measurements
                continue
            assert len(measurements) == 1
            actual = measurements[0]
            assert actual["host"] == host and actual["up_axis"] == "Y" and actual["units"] == "cm"
            assert "private" not in str(actual) and "5522" not in str(actual)
            assert actual["selected_objects"] == [{
                "native_id": "Seat", "parent_native_id": "Bench", "bbox": list(obj["bbox"]),
                "world_matrix": matrix, "rotation_order": "XYZ",
            }]
    assert obj == before


def test_unknown_targets_and_malformed_geometry_cannot_be_used_as_measurements():
    from tech_connector.services.prompt.quantity_review_service import _starting_measurements

    invalid = {"name": "Unknown", "scale": [False, 2, 3], "bbox": [9, 1, 2, 4, 2, 3],
               "matrix_world": [float("nan")] * 16, "rotation": ["0", 1, 2]}
    for objects in ([invalid], [{"name": "A", "scale": [1, 1, 2]}, {"password": "hidden"}]):
        record = {"phase": "submitted_selection", "observations": {"selected_objects": objects}}
        assert not _starting_measurements({"context_evidence": [record]})


@pytest.mark.parametrize("provider", ["openai", "anthropic", "gemini"])
def test_cloud_interpretation_uses_the_cloud_budget(monkeypatch, provider):
    from reasoning_runtime.models import ModelProviderRoute, locked_model_provider_route
    from tech_connector.services.prompt.request_language_contract_service import (
        resolve_request_language_semantics, semantic_response_timeout,
    )
    observed = []

    def respond(**kwargs):
        observed.append(kwargs["timeout"])
        return '{"action": "inspect"}'

    monkeypatch.setattr(router, "generate_llm_response", respond)
    monkeypatch.setattr(ollama_service, "semantic_intent_model", lambda: "local")
    with locked_model_provider_route(ModelProviderRoute(
            provider, "synthetic", cloud_active=True, transport="account")):
        result = resolve_request_language_semantics("Where did that light move?", {})
    assert result == {"action": "inspect"}
    assert len(observed) == 1 and observed[0] >= 30
    assert semantic_response_timeout(None) == 5


@pytest.mark.parametrize(("source", "destination"), [
    ("blender", "unreal"), ("unreal", "blender"), ("houdini", "maya"),
])
def test_handoff_preserves_source_and_destination(source, destination):
    from tech_connector.services.prompt.prompt_intent_service import _detect_prompt_host
    from tech_connector.services.prompt.request_language_contract_service import instruction_hosts

    text = f"In {source}, produce a mesh then export it and import it into {destination}."
    assert _detect_prompt_host(text.lower()) == source
    assert instruction_hosts(text) == [source, destination]


def _sample_packet():
    prompt = "Use studio MCP to sample frames 1 through 13. Then sample frame 14."
    context = {"configured": True, "selected_server": "studio", "tools": [
        {"name": "motion.sample", "read_only": True,
         "input_schema": {"type": "object", "additionalProperties": False, "required": ["frame"],
                          "properties": {"frame": {"type": "integer"}}}}]}
    return {"raw_prompt": prompt, "settings": {"planning_model": "llamacpp:Qwen4"},
            "semantic_hypothesis": {"host": "blender", "live_host_execution_requested": True},
            "context_candidates": [], "mcp_context": context,
            "rejected_response": {"finding": "Missing observations"}}


def test_progressing_windows_preserve_all_calls_beyond_one_reply(captured, monkeypatch):
    from tech_connector.services.dcc_compact_planning_service import mcp_canonical_schema

    packet = _sample_packet()
    schema = mcp_canonical_schema(packet["mcp_context"], request=packet["raw_prompt"])
    assert schema["properties"]["function_calls"]["maxItems"] == 12
    batches = iter((range(1, 13), [13], [14]))
    seen = []

    def complete(model, prompt, system, schema, options, timeout):
        part = json.loads(prompt)
        seen.append(part["focus"]["number"])
        calls = [{"op": part["tools"][0]["id"], "args": {"frame": i}} for i in next(batches)]
        progress = {"remaining": "frame 13"} if len(seen) == 1 else "complete"
        return json.dumps({"calls": calls, "focus_state": progress}), {}

    monkeypatch.setattr(llama, "complete", complete)
    with router.locked_model_provider_route(LOCAL):
        plan = planner._model_json(planner._PLANNING_SYSTEM, packet)
    assert seen == [1, 1, 2]
    assert [c["arguments"]["arguments"]["frame"] for c in plan["function_calls"]] == list(range(1, 15))


def test_continuations_retain_provider_limits_and_cross_window_checks():
    from jsonschema import ValidationError
    from tech_connector.services.dcc_compact_planning_service import build_compact_plan_codec, mcp_canonical_schema
    from tech_connector.services.prompt.planning_window_service import propose_windows

    packet = _sample_packet()
    schema = mcp_canonical_schema(packet["mcp_context"], request=packet["raw_prompt"])
    codec = build_compact_plan_codec(packet, schema)
    codec.response_call_budget = codec.total_call_limit
    original = copy.deepcopy(codec.schema)

    def propose(*batches):
        replies = iter(batches)

        def generate(system, encoded, schema, tokens):
            calls = [{"op": codec.packet["tools"][0]["id"], "args": {"frame": i}} for i in next(replies)]
            return {"calls": calls, "focus_state": {"remaining": "unfinished frames"}}

        propose_windows(codec, codec.packet, maximum=16384, predict=2048, trace=[], generate=generate)

    with pytest.raises(ValidationError):
        propose(range(13))
    with pytest.raises(ValidationError):
        propose(range(12), ["invalid"])
    with pytest.raises(ValueError, match="Repeated observation"):
        propose(range(12), [0])
    assert codec.schema == original and codec.total_call_limit == 12
    codec.total_call_limit = 5  # A host-supplied restriction takes precedence.
    with pytest.raises(ValueError, match="Unfinished part"):
        propose(range(5))
