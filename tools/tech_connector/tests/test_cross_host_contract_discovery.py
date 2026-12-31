"""Catalog transport is independently testable without a model or an open editor."""
import json
import pytest

from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
from tech_connector.services.host_mcp_facade_service import MCP_HOSTS
from tech_connector.services.prompt import prompt_execution_context_service as planner
from tech_connector.services.prompt.capability_discovery import (
    catalog_guide, extend_mcp_inventory, requested_contracts,
)
from tech_connector.services.dcc_compact_planning_service import build_compact_plan_codec


PROMPT = "Finish the requested work in the project."


def test_catalog_projection_keeps_correlated_fields_atomic_and_public_api_intact():
    from jsonschema import Draft202012Validator
    schema = {"type":"object", "properties":{"profile":{"type":"string"},
              "detail":{"type":"string","default":""}, "scale":{"type":"number"}}}
    rule = {"selector":"profile", "companions":["detail"], "choices":["draft/low", "final/high"],
            "description":"Encoding catalog"}
    valid = Draft202012Validator(planner._catalog_choice_schema(schema, rule)).is_valid
    assert valid({"profile":"draft/low", "detail":"", "scale":1})
    assert not valid({"profile":"draft/high", "detail":""})
    assert not valid({"profile":"draft/low", "detail":"draft/low"})
    assert not valid({"detail":""})
    assert "const" not in schema["properties"]["detail"]
    schema["properties"]["detail"]["const"] = "high"
    assert planner._catalog_choice_schema(schema, rule) == schema


def _discover(host, names, prior=(), **facts):
    return planner.expand_prompt_context_candidates(
        list(prior), [{"kind": "dcc_api_resolution", "target": name, "host": host} for name in names],
        prompt=PROMPT, facts={"host_hint": host, **facts})


def _packet(host, candidates, read_only=False):
    return {"raw_prompt": PROMPT,
            "semantic_hypothesis": {"host": host, "read_only_requested": read_only,
                                    "mutation_requested": not read_only},
            "context_candidates": planner._compact_dcc_candidates(candidates, PROMPT)}


@pytest.mark.parametrize("host", (*MCP_HOSTS, "tech_connector", "desktop"))
def test_every_registered_exact_lookup_reaches_same_host_contract(host):
    registry = dcc_operation_registry(host)
    names = sorted(registry)
    assert names
    for i in range(0, len(names), 12):
        batch = names[i:i + 12]
        rows = _discover(host, batch)
        assert not planner._required_named_creations(rows)
        packet = _packet(host, rows)
        assert all(r["value"]["stages"] == [] for r in packet["context_candidates"])
        schema = planner._dcc_planning_response_schema(packet)
        codec = build_compact_plan_codec(packet, schema)
        assert codec
        seen = {tool["operation"] for tool in codec.packet["tools"]}
        assert set(batch) <= seen
        for tool in codec.packet["tools"]:
            if tool["operation"] not in batch:
                continue
            operation = registry[tool["operation"]]
            binding = codec.bindings[tool["id"]]
            assert set(tool.get("required_arguments", [])) == set(binding["args_schema"].get("required", []))
            assert set(tool["argument_contract"]) == set(binding["args_schema"]["properties"])
            supplied = set(tool["argument_contract"]) | set(binding["fixed_values"])
            if operation.preview.get("prepare_in_plan") or operation.preview.get("fingerprint_parameter") in operation.required:
                automatic = operation.preview.get("prepare_in_plan")
                prerequisite = tool["controller_prerequisite" if automatic else "required_preview"]
                assert prerequisite["operation"] == operation.preview["operation"]
                assert prerequisite["operation"] in registry
                if automatic:
                    reader = registry[prerequisite["operation"]]
                    assert reader.context_read_safe and not reader.mutates_project
                else:
                    assert prerequisite["operation"] in seen
                field = operation.preview.get("fingerprint_parameter", "expected_context_fingerprint")
                assert prerequisite["fingerprint_parameter"] == field and field not in tool["argument_contract"]
                supplied.add(field)
            assert set(operation.required) <= supplied
            declared = operation.invocation_contract.get("result_fields")
            from tech_connector.services.result_contracts import result_contract
            output = result_contract(operation)
            assert tool["result_kind"] == output["result_kind"]
            assert tool.get("result_fields") == output.get("result_fields")
            if declared:
                assert tool["result_fields"] == declared
            if operation.execution_mode == "user_delegated":
                assert "handoff" in tool["execution_mode"]
        for binding in codec.bindings.values():
            args = binding["fixed_arguments"]
            if args.get("operation") in batch:
                assert args["host"] == host


@pytest.mark.parametrize("host,question,key", [
    ("unreal", "construct an actor component on a blueprint", "blueprint.add_component"),
    ("unreal", "change skeletal levels of detail", "skeletal.configure_distance_lods"),
    ("maya", "transfer skin weights", "rigging.transfer_skin_weights"),
    ("blender", "duplicate selected keys", "animation.duplicate_selected_keys"),
    ("tech_connector", "configure inventory slots", "editor.assign_inventory_slot"),
    ("houdini", "set the node parameter", "node.set_parm"),
    ("unity", "put a prefab into this scene", "scene.add_prefab"),
    ("3dsmax", "apply a modifier to a mesh", "mesh.apply_modifier"),
    ("photoshop", "list document layers", "layer.list"),
    ("gimp", "pack PBR maps", "texture.pack_pbr"),
    ("godot", "change the transform of the scene node", "scene.set_transform"),
    ("motionbuilder", "plot character animation", "character.plot_animation"),
    ("substance_painter", "export the textures", "textures.export"),
    ("desktop", "inspect a window", "window.inspect"),
])
def test_search_words_offer_real_tools_without_inventing_targets(host, question, key):
    rows = _discover(host, [question])
    assert ("schema", key) in requested_contracts(rows)
    assert not planner._required_named_creations(rows)


@pytest.mark.parametrize("host", (*MCP_HOSTS, "tech_connector", "desktop"))
def test_last_registered_tool_reaches_local_and_cloud_wire_with_same_capabilities(host, monkeypatch):
    from tech_connector.services import llm_router_service as router, llama_cpp_service, settings_service
    from jsonschema import Draft202012Validator
    key = sorted(dcc_operation_registry(host))[-1]
    seen = []
    def generate(**kwargs):
        packet = json.loads(kwargs["prompt"])
        schema = kwargs["response_format"]
        tool = next(t for t in packet["tools"] if t["operation"] == key)
        seen.append((packet["host"], tool, packet.get("tool_directory")))
        need = {"kind":"dcc_api_resolution", "target":tool["id"]}
        for response in ({"needs":[need]}, {"calls":[], "needs":[need]}):
            if Draft202012Validator(schema).is_valid(response):
                return json.dumps(response)
        raise AssertionError("Tool lookup unavailable on the planning wire")

    monkeypatch.setattr(router, "generate_llm_response", generate)
    monkeypatch.setattr(llama_cpp_service, "_slot_size", lambda _: 16384)
    monkeypatch.setattr(settings_service, "load_settings", lambda: {})
    monkeypatch.delenv("AI_STUDIO_PLANNING_MODEL", raising=False)
    for route in (router.LLMProviderRoute("llamacpp", "Qwen4"),
                  router.LLMProviderRoute("openai", "gpt-6-astra", cloud_active=True, transport="account")):
        packet = {"raw_prompt":PROMPT, "_property_full_tools":True,
                  "semantic_hypothesis":{"host":host,"mutation_requested":True,"live_host_execution_requested":True},
                  "settings":{"planning_model":"llamacpp:Qwen4","dcc_task_windows_enabled":False},
                  "context_candidates":_discover(host, [key])}
        with router.locked_model_provider_route(route):
            result = planner._model_json(planner._PLANNING_SYSTEM, packet)
        assert result["context_requests"] == [{"kind":"dcc_api_resolution","target":key,"host":host}]
        assert not result["function_calls"]
    assert len(seen) == 2 and seen[0] == seen[1]


def test_requested_schemas_survive_the_supplemental_context_limit():
    names = sorted(dcc_operation_registry("maya"))[:12]
    prior = [{"kind": "project_search_evidence", "value": str(i)} for i in range(45)]
    rows = _discover("maya", names, prior)
    assert rows[:len(prior)] == prior
    assert {name for kind, name in requested_contracts(rows) if kind == "schema"} == set(names)


def test_search_may_not_offer_a_read_only_writer_or_change_host():
    rows = _discover("blender", ["material.assign"], read_only_requested=True)
    packet = _packet("blender", rows, read_only=True)
    schema = planner._dcc_planning_response_schema(packet)
    assert "execute_dcc" not in json.dumps(schema)
    assert ("schema", "material.assign") not in requested_contracts(rows)
    with pytest.raises(ValueError):
        planner.expand_prompt_context_candidates([], [
            {"kind":"dcc_api_resolution", "host":"unity", "target":"material.assign"}],
            prompt=PROMPT, facts={"host_hint":"blender"})


def test_registered_id_takes_priority_over_matching_native_namespace_on_connected_host():
    from tech_connector.services.prompt.prompt_context_request_service import coalesce_context_requests
    rows = coalesce_context_requests([{"kind":"dcc_api_resolution", "host": "unreal",
        "session_port": 2317, "target": target} for target in ("unreal.create_blendspace", "unreal.Vector")])
    assert [r["kind"] for r in rows] == ["dcc_api_resolution", "dcc_native_api_schema"]


def test_workflow_language_alone_does_not_promote_unrelated_tools():
    from tech_connector.services.universal_dcc_api_service import _rank_rows
    rows = [{"key":"asset.create_first_pass", "mutates_project":True},
            {"key":"release.verify_package", "description":"only preview", "mutates_project":False},
            {"key":"ui.get_overlay", "description":"Inspect an overlay and its layout."}]
    ranked = _rank_rows(rows, "First verify only the overlay layout", ("key","label","description"), 3)
    assert [row["key"] for row in ranked] == ["ui.get_overlay"]


@pytest.mark.parametrize("host,key", [
    ("maya", "rigging.transfer_skin_weights"), ("blender", "material.assign"),
    ("unreal", "blueprint.add_component"), ("tech_connector", "editor.create_world_asset")])
def test_followup_resolves_wire_alias_before_another_search_can_reuse_it(host, key):
    packet = _packet(host, _discover(host, [key]))
    codec = build_compact_plan_codec(packet, planner._dcc_planning_response_schema(packet))
    alias = next(t["id"] for t in codec.packet["tools"] if t["operation"] == key)
    request = {"kind":"dcc_api_resolution", "target":alias, "query":"details please"}
    result = codec.expand({"needs":[request]})
    assert not result["function_calls"]
    assert result["context_requests"] == [{**request, "target":key, "host":host}]
    assert request["target"] == alias
    if host == "blender":
        other = codec.expand({"needs":[{"kind":"dcc_development_context", "target":alias}]})
        assert other["context_requests"][0]["target"] == alias


@pytest.mark.parametrize("recover", [False, True])
def test_rejection_after_lookup_gets_one_informed_retry_without_replaying_output(monkeypatch, recover):
    monkeypatch.setattr(planner, "_mcp_prompt_context", lambda *args: {})
    visits = []
    def generate(packet):
        visits.append(packet.get("rejected_response"))
        base = {"interpreted_request":PROMPT, "primary_route":"action_graph",
                "steps":[{"action":"inspect"}], "planning_wire_protocol":"compact_v1",
                "function_calls":[], "host":"blender"}
        if len(visits) == 1:
            return {**base, "context_requests":[{"kind":"dcc_api_resolution", "host":"blender",
                                                "target":"material.assign"}]}
        assert ("schema","material.assign") in requested_contracts(packet["context_candidates"])
        if len(visits) == 3 and recover:
            return {**base, "context_requests":[], "clarification_question":"Which material?"}
        packet["_model_failure"] = "Invalid argument: undeclared output"
        packet["_rejected_model_response"] = "arbitrary invalid source"
        return {}

    monkeypatch.setattr(planner, "_cached_planning_model_json", generate)
    result, _ = planner.plan_prompt_with_context(PROMPT, {"host":"blender", "mutation_requested":True,
        "live_host_execution_requested":True}, {}, {}, [], {})
    assert len(visits) == 3 and visits[:2] == [None, None]
    assert "undeclared output" in visits[-1]["finding"]
    assert "arbitrary invalid source" not in str(visits)
    assert not result["function_calls"]
    history = result["planning_timing"]["contract_rejections"]
    assert [row["retry"] for row in history] == ([True] if recover else [True, False])
    if recover:
        assert result["clarification_question"] == "Which material?"
    else:
        assert "undeclared output" in result["planning_failure"]
        assert "unresolved context" not in result["planning_failure"]


def test_browsing_and_repeated_discovery_are_not_authority():
    host = "unreal"
    directory = catalog_guide(host, PROMPT, set())
    assert "blueprint" in directory["families"]
    rows = _discover(host, ["blueprint"])
    assert ("name", "blueprint.add_component") in requested_contracts(rows)
    assert not _packet(host, rows)["context_candidates"][0]["value"]["internal_operations"]
    resolved = _discover(host, ["blueprint.add_component"], rows)
    assert ("schema", "blueprint.add_component") in requested_contracts(resolved)
    assert requested_contracts(_discover(host, ["blueprint.add_component"], resolved)) == requested_contracts(resolved)
    assert not planner._required_named_creations(resolved)


def test_mcp_followup_extends_only_the_same_inventory():
    inventory = dict(selected_server="server1", tools=[{"name": "old"}], truncated=True,
                     tool_count=2, inventory_revision="r1")
    def fetch(**kw):
        assert kw == {"query":"new", "selected_server":"server1"}
        return {**inventory, "tools":[{"name":"new"}]}
    requests = [{"target":"new"}]
    result = extend_mcp_inventory(inventory, requests, fetch)
    assert [row["name"] for row in result["tools"]] == ["old", "new"]
    assert not result["truncated"]
    for field in ("inventory_revision", "selected_server"):
        with pytest.raises(ValueError):
            extend_mcp_inventory(inventory, requests, lambda **kw: {**fetch(**kw), field:"changed"})
    assert inventory["tools"] == [{"name":"old"}]


def test_new_contracts_allow_multiple_lookups_without_using_repair_attempts(monkeypatch):
    monkeypatch.setattr(planner, "_mcp_prompt_context", lambda *args: {})
    searches = ["material", "material.create", "material.assign"]
    history = []
    def generate(packet):
        history.append(requested_contracts(packet["context_candidates"]))
        base = {"interpreted_request":PROMPT, "primary_route":"action_graph",
                "steps":[{"action":"inspect"}], "planning_wire_protocol":"compact_v1",
                "function_calls":[], "host":"blender"}
        if searches:
            return {**base, "context_requests":[{"kind":"dcc_api_resolution", "host":"blender",
                                                "target": searches.pop(0)}]}
        return {**base, "context_requests":[], "clarification_question":"Which material?"}
    monkeypatch.setattr(planner, "_cached_planning_model_json", generate)
    result, _ = planner.plan_prompt_with_context(PROMPT, {"host":"blender", "mutation_requested":True,
        "live_host_execution_requested":True}, {}, {}, [], {})
    assert len(history) == 4 and all(a < b for a,b in zip(history, history[1:]))
    assert len(result["planning_timing"]["contract_lookups"]) == 3
    assert not result["function_calls"]


def test_factory_type_contracts_and_secondary_asset_dependencies():
    from tech_connector.game_engine.assets.asset_family_types import FACTORY_TYPES
    from tech_connector.services.engine_editor_operation_service import asset_reference_mismatch
    from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments
    registry = dcc_operation_registry("tech_connector")
    found = set()
    for name, op in registry.items():
        family = op.invocation_contract.get("produces_asset_domain")
        if family not in FACTORY_TYPES or "type_id" not in op.required:
            continue
        found.add(family)
        assert "asset_id" in op.invocation_contract["result_fields"]
        allowed = op.input_schema["properties"]["type_id"]["enum"]
        assert set(allowed) == FACTORY_TYPES[family]
        assert not validate_dcc_operation_arguments("tech_connector", name, {"type_id":allowed[0], "name":"New"})
        assert validate_dcc_operation_arguments("tech_connector", name, {"type_id":"made_up", "name":"New"})
        assert asset_reference_mismatch(name, "editor.create_level_actor", parameter="level_asset_id")
    assert found == set(FACTORY_TYPES)
    assert not asset_reference_mismatch("editor.create_asset", "editor.add_effect_to_level",
                                       parameter="level_asset_id", type_id="tc.level")
    assert not asset_reference_mismatch("editor.create_effect_system", "editor.add_effect_to_level",
                                       parameter="effect_asset_id")
    assert asset_reference_mismatch("editor.create_asset", "editor.add_effect_to_level",
                                    parameter="level_asset_id", type_id="tc.texture")


def test_receipt_inference_never_invents_an_output_from_the_method_name():
    import ast
    from tech_connector.services.engine_editor_operation_service import _asset_type_evidence
    for statement in ("return self.unknown.create(name)", "return [self.world.create(name) for name in names]",
                      "return self.level_authoring.create_actor(name)", "return self.world.preview(name)",
                      "r = self.world.create(name); r = None; return r"):
        node = ast.parse("def create_asset(self, name): " + statement).body[0]
        assert "result_fields" not in _asset_type_evidence(node, {})


def test_array_dependency_preflight_is_host_independent_and_not_a_connection_failure(monkeypatch):
    from tech_connector.game_engine.integration import dcc_operation_service as api
    from tech_connector.services.prompt.plan_completion_service import diagnose_stall
    operation = api.DccOperation("timeline.sample", "Sample", "local.sample",
        required=("frames","values"), input_schema={"type":"object", "required":["frames","values"],
        "properties":{"frames":{"type":"array","items":{"type":"integer"}},
                      "values":{"type":"array","x-count-from":"frames","items":{"type":"number"}}}})
    monkeypatch.setattr(api, "registered_dcc_operation", lambda host,key: operation)
    for host in ("blender", "unreal", "maya", "tech_connector"):
        values = {"frames":[1,3], "values":[0.3]}
        errors = api.validate_dcc_operation_arguments(host, operation.key, values)
        assert len(errors) == 1 and "Expected exactly 2 to match frames" in errors[0]
        assert diagnose_stall({"planning_failure":"Pre-edit inspection has unresolved preconditions: " +
                              errors[0]}, {})["cause"] == "ungrounded_arguments"
        values["values"].append(0.5)
        assert not api.validate_dcc_operation_arguments(host, operation.key, values)


@pytest.mark.parametrize("host", (*MCP_HOSTS, "tech_connector", "desktop"))
def test_declared_references_are_checked_before_dispatch_for_any_host(monkeypatch, host):
    from tech_connector.game_engine.integration import dcc_operation_service as api
    from tech_connector.services.prompt.plan_completion_service import diagnose_stall
    schema = {"type": "object", "x-id-references": {"points.*.id": ["links.*.targets.*"]},
              "properties": {"points": {"type": "array"}, "links": {"type": "array"}}}
    op = api.DccOperation("graph.connect", "Connect", "local.connect", input_schema=schema)
    monkeypatch.setattr(api, "registered_dcc_operation", lambda package, key: op)
    def check(points):
        return api.validate_dcc_operation_arguments(host, op.key,
            {"points": points, "links": [{"targets": ["B"]}]})
    errors = check([{"id": "A"}])
    assert len(errors) == 1 and "links[0].targets[0]" in errors[0] and "points.*.id" in errors[0]
    assert diagnose_stall({"planning_failure": "Pre-edit inspection has unresolved preconditions: " +
                           errors[0]}, {})["cause"] == "ungrounded_arguments"
    assert "unique" in check([{"id": "B"}, {"id": "B"}])[0]
    assert not check([{"id": "B"}])
    assert not check([{"id": {"from_action": "planned_1", "result_path": "id"}}])


def test_inspection_reference_contract_reaches_planner_and_matches_native_implementation():
    from tech_connector.game_engine.assets.portal_navigation_preview import preview_portal_navigation
    from tech_connector.services.prompt.prompt_context_request_service import _inspection_params
    host, key = "tech_connector", "editor.preview_portal_navigation"
    packet = _packet(host, _discover(host, [key]))
    codec = build_compact_plan_codec(packet, planner._dcc_planning_response_schema(packet))
    tool = next(t for t in codec.packet["tools"] if t["operation"] == key)
    refs = tool["argument_contract"]["spec"]["x-id-references"]
    assert "exterior" in refs["rooms.*"] and "squad.*" in refs["actors.*.id"]
    spec = {"rooms": ["inside", "outside"], "exterior": "outside",
            "portals": [{"id": "door", "from": "inside", "to": "outside", "cost": 1}],
            "actors": [{"id": "guest", "room": "inside", "goal": "outside"}], "squad": ["guest"],
            "proposals": [{"observed": [], "changes": [{"portal": "door", "enabled": False}]}]}
    inspected = _inspection_params(host, key, {"spec": spec})
    assert preview_portal_navigation(inspected["spec"])["initial"]["squad_with_exit"]
    for bad in [dict(spec, exterior="absent"), dict(spec, squad=["other"]),
                dict(spec, proposals=[{"observed": [], "changes": [{"portal": "missing", "enabled": False}]}])]:
        with pytest.raises(ValueError, match="Invalid argument"):
            _inspection_params(host, key, {"spec": bad})
        with pytest.raises(ValueError):
            preview_portal_navigation(bad)


def test_defaults_and_bound_sibling_counts_are_distinct_on_planning_wire():
    from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments
    host, key = "tech_connector", "editor.create_inventory_definition"
    def validate(**params):
        return validate_dcc_operation_arguments(host, key, {"name":"Tray", **params})
    assert not validate()
    assert not validate(capacity=2, initial_storage=[None,None])
    assert "Expected exactly 20" in validate(initial_storage=[])[0]
    packet = _packet(host, _discover(host,[key]))
    op = packet["context_candidates"][0]["value"]["internal_operations"][0]
    def field():
        codec = build_compact_plan_codec(packet, planner._dcc_planning_response_schema(packet))
        return codec.packet["tools"][0]["argument_contract"]["initial_storage"]
    assert field()["x-count-from"] == "capacity" and field()["maxItems"] > 20
    op["input_schema"]["properties"]["capacity"]["const"] = 3
    assert field()["maxItems"] == 3 and field()["x-pad-trailing-nulls"]
    assert field().get("minItems", 0) < 3
    op["input_schema"]["properties"]["initial_storage"].pop("x-pad-trailing-nulls")
    assert field()["minItems"] == field()["maxItems"] == 3


def test_only_declared_nullable_tails_can_be_completed():
    from tech_connector.services.dcc_argument_schema_service import complete_trailing_nulls
    schema = {"properties":{"samples":{"type":"array","items":{"type":["number","null"]},
                                       "x-count-from":"timestamps"},
                            "timestamps":{"type":"array"}}}
    params = {"timestamps":[1,2,3,4,5], "samples":[0,None,1]}
    assert not complete_trailing_nulls(params,schema)
    schema["properties"]["samples"]["x-pad-trailing-nulls"] = True
    assert complete_trailing_nulls(params,schema)["samples"]["count"] == 5
    assert params["samples"] == [0,None,1,None,None]
    assert not complete_trailing_nulls(params,schema)
    params["timestamps"] = [1,2]
    assert not complete_trailing_nulls(params,schema) and len(params["samples"]) == 5
    params["timestamps"] = {"from_action":"planned_1","result_path":"frames"}
    assert not complete_trailing_nulls(params,schema)
    params["timestamps"] = list(range(6))
    schema["properties"]["samples"]["items"] = {"type":"number"}
    assert not complete_trailing_nulls(params,schema)


def test_planned_sparse_argument_is_expanded_before_review_and_canonical_validation():
    from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments
    params = {"name":"Pack", "initial_storage":[None]*19}
    args = {"host":"tech_connector", "operation":"editor.create_inventory_definition", "params":params}
    plan = {"function_calls":[{"action_type":"execute_dcc","arguments":args}]}
    assert validate_dcc_operation_arguments(args["host"], args["operation"], params)
    result = planner._normalise_idempotent_dcc_calls(plan)
    actual = result["function_calls"][0]["arguments"]["params"]
    assert len(params["initial_storage"]) == 19 and actual["initial_storage"] == [None]*20
    assert not validate_dcc_operation_arguments(args["host"],args["operation"],actual)
    assert result["planning_argument_completion"][0]["trailing_nulls"]["initial_storage"]["supplied"] == 19


def test_generated_short_lists_cannot_assume_where_missing_positions_belong():
    from tech_connector.services.dcc_argument_schema_service import complete_trailing_nulls, dependent_length_findings
    schema = {"properties": {"bins":{"type":"integer"}, "weights":{
        "type":"array", "items":{"type":["number","null"]}, "x-count-from":"bins", "x-pad-trailing-nulls":True}}}
    params = {"bins":5, "weights":[0, None, None, 4]}
    assert not complete_trailing_nulls(params, schema, explicit_prefix=False)
    assert params["weights"] == [0, None, None, 4]
    [error] = list(dependent_length_findings(params, schema, "params"))
    assert "exactly 5" in error and "[1, 4]" in error and "Omit" not in error
    args = {"host":"tech_connector", "operation":"editor.create_inventory_definition",
            "params":{"name":"Tray", "capacity":4, "initial_storage":[None, {"item_asset_id":"z", "quantity":1}]}}
    result = planner._normalise_idempotent_dcc_calls({"function_calls":[{"action_type":"execute_dcc","arguments":args}]})
    assert not result.get("planning_argument_completion")
    assert result["function_calls"][0]["arguments"]["params"] == args["params"]


@pytest.mark.parametrize("host,writer,values", [
    ("blender", "rigging.rename_bones", {"armature_name":"Figure"}),
    ("maya", "rigging.transfer_skin_weights", {"source_meshes":["Base"], "target_mesh":"New"}),
    ("maya", "rigging.repair_skin_from_poses", {"mesh_name":"Hero","poses":[{"name":"Raised"}]}),
])
def test_manual_preview_is_scoped_and_never_runs_as_discovery(host, writer, values):
    registry = dcc_operation_registry(host)
    contract = registry[writer].preview
    preview = registry[contract["operation"]]
    def call(op, command):
        return {"action_type": command, "arguments":{"host":host, "session_port":5501,
                "operation":op, "params":dict(values)}}
    before = call(preview.key, "execute_dcc" if preview.mutates_project else "query_dcc")
    change = call(writer, "execute_dcc")
    assert list(planner._preview_binding_errors([change], host))
    calls = planner._normalise_idempotent_dcc_calls({"function_calls":[before,change]})["function_calls"]
    assert calls[1]["arguments"]["params"][contract["fingerprint_parameter"]] == {
        "from_action":"planned_1", "result_path":contract["result_path"]}
    assert not list(planner._preview_binding_errors(calls, host))
    assert list(planner._preview_binding_errors([calls[0], change, *calls[1:]], host))
    calls[0]["arguments"]["session_port"] += 1
    assert list(planner._preview_binding_errors(calls, host))
    calls[0]["arguments"]["session_port"] -= 1
    if preview.mutates_project:
        calls[0]["action_type"] = "query_dcc"
        assert list(planner._preview_binding_errors(calls, host))
        calls[0]["action_type"] = "execute_dcc"
    calls[0]["arguments"]["params"][next(iter(values))] = "Wrong"
    assert list(planner._preview_binding_errors(calls, host))


def test_canonical_and_compact_plans_reject_unproven_asset_outputs(tmp_path):
    from tech_connector.services.dcc_compact_planning_service import _bind_serialized_asset_ids
    from tech_connector.services.engine_editor_operation_service import native_editor_argument_findings
    first = {"arguments":{"host":"tech_connector","operation":"editor.create_world_asset",
                          "params":{"type_id":"tc.terrain","name":"New"}}}
    ref = {"from_action":"planned_1", "result_path":"asset_id"}
    consumer = {"arguments":{"host":"tech_connector","operation":"editor.get_world_asset",
                             "params":{"asset_id":ref}}}
    def bind():
        return _bind_serialized_asset_ids("planned_1.asset_id", {}, [first], "tech_connector", "asset_id")
    def findings():
        return native_editor_argument_findings({"function_calls":[first, consumer]}, tmp_path)
    assert bind() == ref and not findings()
    first["arguments"]["host"] = "blender"
    assert findings()
    with pytest.raises(ValueError, match="declared|declare"):
        bind()
    first["arguments"].update(host="tech_connector", operation="editor.project_snapshot", params={})
    assert findings()
    with pytest.raises(ValueError, match="planned_1.*editor.project_snapshot.*asset_id"):
        bind()
    first["arguments"].update(operation="editor.create_validation_world")
    ref["result_path"] = "path"
    assert findings()
