"""Planning may share documentation but cannot elide execution constraints."""
import copy
import json

from tech_connector.services.dcc_compact_planning_service import _share_argument_schemas


def test_nested_array_contracts_round_trip_without_moving_defaults_or_examples():
    vector = {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "number"}}
    literal = {"type": "object", "description": "data value " * 60}
    operation = {"type": "object", "additionalProperties": False, "required": ["start"],
                 "properties": {"start": vector, "end": vector, "sample": {"type": "object", "default": literal},
                                "profile": {"type": "string", "description": "must be preserved " * 18}}}
    fields = {"before": {"type": "array", "items": operation, "minItems": 1},
              "after": {"type": "array", "items": operation, "minItems": 0},
              "literal": {"enum": [literal, literal], "examples": [operation, operation]},
              "other": {"oneOf": [operation, {"type": "null"}]}}
    packet = {"tools": [{"id": "tool", "argument_contract": fields}], "evidence": [operation]}
    original = copy.deepcopy(packet)
    guide, projected = _share_argument_schemas("Use the schema.", packet)
    assert packet == original
    assert "$defs" in guide and len(projected["$defs"]) == 1
    contract = projected["tools"][0]["argument_contract"]
    assert contract["literal"] == fields["literal"]
    assert projected["evidence"] == original["evidence"]
    assert len(json.dumps(projected)) + len(guide) < len(json.dumps(packet))
    definitions = projected.pop("$defs")
    for row, key in [(contract["before"], "items"), (contract["after"], "items"), (contract["other"]["oneOf"], 0)]:
        row[key] = definitions[row[key]["$ref"].split("/")[-1]]
    assert projected == original and packet == original


def test_projection_respects_existing_reference_scopes_and_avoids_dangling_aliases():
    shape = {"type": "object", "description": "a long description " * 38}
    args = {"a": shape, "b": shape, "external": {"$ref": "#/$defs/arg0"}}
    packet = {"tools": [{"id": "write", "argument_contract": args}]}
    for original in (packet, {"$defs": {"custom": shape}, **packet}):
        assert _share_argument_schemas("Original", original) == ("Original", original)
    scoped = {"$id": "nested", "properties": {"a": shape, "b": shape}}
    scoped_packet = {"tools": [{"argument_contract": {"nested": scoped}}]}
    assert _share_argument_schemas("", scoped_packet) == ("", scoped_packet)


def test_joint_draft_only_for_fitting_typed_first_attempts():
    from types import SimpleNamespace
    from tech_connector.services.prompt.planning_window_service import can_window

    codec = SimpleNamespace(property_focused=False, registered_focused=False, composition_focused=False,
                            required_calls={}, total_call_limit=12, schema={"properties": {"calls": {"type": "array"}}})
    tool = {"operation": "author", "argument_contract": {"weight": {"type": "number"}}}
    packet = {"raw_prompt": "Create a clip. Set the gain. Adjust the curve. Key the peak. Keep the floor. Verify all points.",
              "tools": [tool]}
    assert not can_window(codec, packet, output_tokens=2048)
    assert can_window(codec, packet, output_tokens=512)
    assert can_window(codec, packet, output_tokens=2048, oversized=True)
    assert can_window(codec, dict(packet, rejected_response={"reason": "bad binding"}), output_tokens=2048)
    assert can_window(codec, dict(packet, tools=[dict(tool, operation="native_api.transaction")]), output_tokens=2048)
    hidden = {"$defs": {"large": {"type": "object", "description": "complex " * 200}},
              "tools": [dict(tool, argument_contract={"options": {"$ref": "#/$defs/large"}})]}
    assert can_window(codec, {**packet, **hidden}, output_tokens=2048)
    assert can_window(codec, {**packet, "tools": hidden["tools"]}, output_tokens=2048)
    revision = dict(packet, previous_plan={"function_calls": [{"action_type": "execute_dcc"}]},
                    context_candidates=[{"kind": "planning_findings"}])
    assert not can_window(codec, revision, output_tokens=512)
    assert can_window(codec, revision, output_tokens=512, oversized=True)


def test_repeat_detection_is_scoped_to_the_identical_model_input():
    from tech_connector.services.prompt.prompt_execution_context_service import _revision_fingerprint
    values = ["model", "instructions", '{"revision":1}', {"items": ["one", "two"]}, 1024]
    initial = _revision_fingerprint(*values)
    assert _revision_fingerprint(*copy.deepcopy(values)) == initial
    for i, change in enumerate(["larger", "new instructions", '{"revision":2}', {"items": ["two", "one"]}, 2048]):
        updated = list(values)
        updated[i] = change
        assert _revision_fingerprint(*updated) != initial


def test_outline_repairs_only_missing_or_clipped_pairs_in_original_order(monkeypatch):
    from tech_connector.services.prompt import prompt_execution_context_service as planner

    focus = {"c1":"Copy the active item.", "c2":"Disable its physics.",
             "c3":"Verify it remains still.", "c4":"Restore the source selection."}
    prompt = " ".join(focus.values())
    seen, trace = [], []

    def generate(system, packet, **kw):
        assert packet["request"] == prompt
        seen.append(list(packet["outcomes"]))
        if len(seen) == 1:
            return {"c1":{"method":"Duplicate the item.", "observe":"Two distinct objects exist."},
                    "c2":{"method":"x"*260, "observe":"The copy stays still."},
                    "c4":{"method":"Select the original.", "observe":"Selection matches."}}
        assert packet["preserved_work"] == ["Duplicate the item.", "Select the original."]
        key, = packet["outcomes"]
        return {key:{"method":focus[key], "observe":"The copied item stays still."}}

    monkeypatch.setattr(planner, "_model_json", generate)
    steps = planner._outcome_steps(prompt, focus, {}, trace=trace)
    assert list(steps) == list(focus)
    assert seen == [list(focus), ["c2"], ["c3"]]
    assert "length limit" in trace[0]["reason"] and "Missing" in trace[1]["reason"]
    assert steps["c2"]["objective"] == focus["c2"]


def test_outline_rejects_foreign_keys_and_never_trusts_partial_invalid_actions(monkeypatch):
    from tech_connector.services.prompt import prompt_execution_context_service as planner

    def generate(system, packet, **kw):
        pair = {"method":"Right-click the object.", "observe":"A copy exists."}
        if len(packet["outcomes"]) == 2:
            return {"c1":pair, "c99":pair}
        return {key:pair for key in packet["outcomes"]}

    monkeypatch.setattr(planner, "_model_json", generate)
    assert not planner._outcome_steps("Copy and inspect.", {"c1":"Copy.", "c2":"Inspect."}, {})


def test_unresolved_inspection_preserves_next_reads_without_reviewing_guesses(monkeypatch):
    from tech_connector.services.prompt import prompt_execution_context_service as planner

    called = []
    monkeypatch.setattr(planner, "build_recovery_outline", lambda *a, **kw: called.append(1) or {})
    requested = [{"kind": "project_file_candidates", "target": "animation_take"}]
    initial = {"context_requests": requested, "planning_failure": "Unresolved context", "search_rounds": 2}
    intent = {"host": "tech_connector", "live_host_execution_requested": True}

    def try_recovery(plan, **facts):
        return planner.rebind_recovered_plan("Use the nominated animation take.", plan,
            ["scene"], intent, {}, {}, {}, {"project_root": "project", **facts})

    result, evidence = try_recovery(initial)
    assert not called and evidence == ["scene"]
    assert result["planning_failure"] and not result["execution_requested"]
    outline = result["recovery_outline"]
    assert outline["status"] == "blocked" and not outline["execution_verified"]
    assert outline["required_observations"] == requested
    assert outline["required_observations"] is not requested
    assert "recovery_outline" not in initial
    repeated = dict(initial, context_requests=[], planning_timing={"input_preparations": [
        {"unchanged_rejected_revision": True}]})
    retry, _ = try_recovery(repeated)
    assert not called and retry["recovery_outline"]["reason"] == initial["planning_failure"]
    try_recovery(initial, explicit_plan_review=True)
    try_recovery(dict(initial, search_rounds=0))
    try_recovery(dict(initial, planning_failure="Invalid argument"))
    assert len(called) == 3


def test_missing_behavior_cannot_be_signed_off_by_attaching_valid_call_ids():
    from tech_connector.services.prompt.prompt_plan_verification_service import _inconsistent_coverage

    claims = [
        ("Animate the material", "no animation graph", True),
        ("Store both fields without overwriting siblings", "writes one but lacks second field", True),
        ("Raise a callback", "event not implemented", True),
        ("Report peak latency", "no measurement recorded", True),
        ("Create the records", "no more than five rows", False),
        ("Do not alter earlier tracks", "no edits to old tracks", False),
        ("Avoid duplicate writes", "no duplicate calls", False),
        ("Use IDs", "uses IDs, not labels", False),
    ]
    rows = {i: dict(status="covered", evidence=text, call_ids=["planned_1"])
            for i, (_, text, _) in enumerate(claims)}
    assert _inconsistent_coverage(rows, {i: phrase for i, (phrase, _, _) in enumerate(claims)}) == [
        i for i, (_, _, reject) in enumerate(claims) if reject]


def test_unresolved_positive_with_no_implementation_is_never_a_pass():
    from tech_connector.services.prompt.prompt_plan_verification_service import verify_prompt_plan_alignment

    attempts = []
    def respond(system, message):
        attempts.append(json.loads(message))
        return json.dumps({"clause_coverage": {"c1": {"status": "covered",
            "call_ids": ["planned_1"], "evidence": "no persistence operation"}}})

    from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls
    args = {"host": "tech_connector", "operation": "editor.create_image_project",
            "params": {"name": "Proof", "height": 240}}
    plan = _normalise_idempotent_dcc_calls({"requires_project_mutation": True, "mutation_requested": True,
            "function_calls": [{"action_type": "execute_dcc", "arguments": args}]})
    verdict = verify_prompt_plan_alignment("Persist the image project Proof.", plan, model_query=respond,
                                           fallback_model_query=respond, require_clause_evidence=True)
    assert len(attempts) == 2
    assert attempts[1]["previous_review_invalid"]["conflicting_ids"] == ["c1"]
    assert not verdict["matches_request"] and not verdict.get("execution_verified")


def test_guidance_follows_actual_tools_without_hiding_advertised_apis():
    from tech_connector.services.dcc_compact_planning_service import system_for_host
    full = system_for_host("unreal")
    packet = {"tools": [{"operation": "level.inspect_actor"}]}
    text = system_for_host("unreal", toolkit=packet)
    assert len(text) < len(full)
    assert "observed_properties" not in text and "set_boolean_expression" not in text
    assert "transaction lookup" not in text and "unreal.load_asset" not in text
    assert "Cross-call outputs" in text and "required_build_actions" in text
    assert "verified pins" in text
    packet["tools"].append({"operation": "script.run"})
    scripts = system_for_host("unreal", toolkit=packet)
    assert "unreal.load_asset" in scripts and "rollback" in scripts
    assert "transaction lookup" not in scripts
    packet["tools"].extend([{"operation": "native_api.transaction"}, {"operation": "blueprint.set_boolean_expression"}])
    packet["observed_properties"] = ["field"]
    assert system_for_host("unreal", toolkit=packet) == full
    assert system_for_host("unreal", toolkit={}) == full
    assert system_for_host("unreal", toolkit={"tools": [{"id": "t0"}]}) == full


def test_only_omit_unused_controller_protocols_and_keep_guidance_in_parts():
    from types import SimpleNamespace
    from tech_connector.services.dcc_compact_planning_service import system_for_host, window_limited_system
    packet = {"tools": [{"operation": "mesh.edit"}]}
    args = dict(toolkit=packet, required_calls=False)
    text = system_for_host("unreal", **args)
    assert "When a tool declares controller_" not in text
    assert "bypass approval" in text and "inspectors" in text
    assert "When a tool declares controller_prerequisite" in system_for_host("unreal", toolkit=packet)
    packet["tools"][0]["controller_verification"] = {"operation":"mesh.read"}
    assert "When a tool declares controller_verification" in system_for_host("unreal", **args)
    packet.update(tool_defaults={"bound_arguments":[]}, shared_contracts={"rule0": {}}, **{"$defs":{}})
    codec = SimpleNamespace(required_calls=(), registered_focused=True, property_focused=False, composition_focused=False)
    text = window_limited_system(packet, codec)
    assert "tool_defaults" in text and "unresolved_arguments" in text
    assert "shared_contracts" in text and "$defs" in text


def test_directory_prefetch_requires_an_asset_reader():
    from tech_connector.services.dcc_development_context_service import needs_asset_directory
    tool = {"required": ["asset_path"], "mutates_project": True}
    catalog = {"stages": [{"typed_candidates": [tool]}]}
    assert not needs_asset_directory(catalog)
    tool["mutates_project"] = False
    assert needs_asset_directory(catalog)
    tool["required"] = ["label"]
    assert not needs_asset_directory(catalog)


def test_inspections_require_parameters_and_searches_keep_their_query():
    import copy
    from jsonschema import Draft202012Validator
    from tech_connector.services.dcc_compact_planning_service import compact_decoder_schema
    inspection = "dcc_registered_inspection"
    item = {"type":"object", "required":["kind","target"], "additionalProperties":False,
            "properties":{"kind":{"enum":[inspection, "dcc_api_resolution"]}, "target":{"type":"string"},
                          "params":{"type":"object"}, "query":{"type":"string"}}}
    packet = {"type":"object", "properties":{"needs":{"type":"array", "items":item}}, "required":["needs"]}
    for schema in (packet, {"oneOf":[packet]}):
        original = copy.deepcopy(schema)
        decoder = Draft202012Validator(compact_decoder_schema(schema))
        assert original == schema
        lookup = {"kind":"dcc_api_resolution", "target":"mesh", "query":"inspect existing objects"}
        read = {"kind":inspection, "target":"mesh.describe", "params":{"object":"Crate"}}
        decoder.validate({"needs":[read, lookup]})
        decoder.validate({"needs":[dict(read, params={})]})
        assert not decoder.is_valid({"needs":[dict(lookup, kind=inspection)]})
        assert not decoder.is_valid({"needs":[dict(read, query="not bound")]})
        assert not decoder.is_valid({"needs":[dict(read, params="Crate")]})


def test_live_project_directory_requires_complete_ready_registry():
    from tech_connector.services.dcc_development_context_service import asset_directory_evidence
    empty = dict(ok=True, assets=[], asset_count=0, directory="/Game/", asset_registry_ready=True)
    assert asset_directory_evidence(empty)["value"]["complete"] is True
    row = {"package": "/Game/Level", "class": "World"}
    listing = dict(empty, assets=[row], asset_count=1, project_file="private", actors=["local-only"])
    proof = asset_directory_evidence(listing)
    assert proof["value"]["package_and_class"] == [["/Game/Level", "World"]]
    assert "private" not in str(proof) and "local-only" not in str(proof)
    for change in (dict(ok=False), dict(directory="/Game/Levels"), dict(asset_registry_ready=False),
                   dict(asset_registry_ready=None), dict(asset_count=True), dict(asset_count=3),
                   dict(assets=[row, row], asset_count=2), dict(assets=[{"package": "/Game/Bad"}]),
                   dict(assets=[dict(row, package="/Other/Level")]),
                   dict(assets=[dict(row, package="/Game/" + "Z" * 2050)])):
        assert asset_directory_evidence({**listing, **change}) is None


def test_composed_authoring_retains_contracts_tool_identity_and_rollback():
    from tech_connector.services.dcc_compact_planning_service import (
        CompactPlanCodec, composition_authoring_request, system_for_host)
    tools = [
        {"operation": name, "id": str(i), "argument_contract": {"a_long_nested_argument": {"type": "integer"}},
         "unresolved_arguments": ["a_long_nested_argument"], "bound_arguments": [],
         "argument_constraints": {"additionalProperties": False}, "read_only": False,
         "context_read_safe": False, "required_arguments": ["a_long_nested_argument"]}
        for i, name in enumerate(["script.run", "scene.attach", "scene.paint", "scene.edit", "scene.link"])]
    packet = {"host":"blender", "tools":tools, "context_candidates":[{"kind":"selection", "value":["Root"]}]}
    original = copy.deepcopy(packet)
    codec = CompactPlanCodec({}, packet, {}, "blender", composition_focused=True)
    system, projected = composition_authoring_request(codec)
    assert len(system) < len(system_for_host("blender", composition_focused=True, toolkit=packet))
    assert all(s in system for s in ("rollback", "observed readback", "more_tools", "needs", "approval"))
    assert projected["context_candidates"] == original["context_candidates"]
    restored = [{**projected["tool_defaults"], **t,
                 "unresolved_arguments":list(t["argument_contract"])} for t in projected["tools"]]
    assert original["tools"] == restored and packet == original
    for key in ("verification_failure", "boolean_baseline", "previous_plan", "observed_properties"):
        codec.packet = {**packet, key:["retain original protocol"]}
        assert composition_authoring_request(codec) is None
    codec.packet = {**packet, "tools": tools + [{"operation":"native_api.transaction"}]}
    assert composition_authoring_request(codec) is None


def test_local_reservation_requires_a_rendered_fit_including_reply(monkeypatch):
    from tech_connector.services import llama_cpp_service as ll
    observed = []
    def metadata(path, data):
        observed.append(path)
        if path == "/apply-template":
            assert data["messages"] == [{"role":"system", "content":"rules"}, {"role":"user", "content":"facts"}]
            assert data["chat_template_kwargs"] == {"enable_thinking":False}
            return {"prompt":"rendered"}
        assert path == "/tokenize" and data["content"] == "rendered"
        return {"tokens":[1, 2, 3, 4]}
    monkeypatch.setattr(ll, "_local_metadata", metadata)
    assert ll.measured_prompt_fit("facts", "rules", capacity=12, response_tokens=8) == 4
    assert ll.measured_prompt_fit("facts", "rules", capacity=12, response_tokens=9) is None
    assert observed == ["/apply-template", "/tokenize"] * 2
    monkeypatch.setattr(ll, "_local_metadata", lambda *args: {})
    assert ll.measured_prompt_fit("facts", "rules", capacity=12, response_tokens=8) is None


def test_open_full_toolkit_only_for_known_gaps_with_live_reflection():
    from tech_connector.services.dcc_compact_planning_service import use_native_contracts_upfront
    stage = {"requires_workflow_composition": True, "uncovered_outcomes": ["unbound_result"]}
    resolved = {"kind":"dcc_api_resolution", "value":{"stages":[stage]}}
    reflected = {"kind":"dcc_native_api_schema", "source":"live_native_api", "value":{"ok":True}}
    assert not use_native_contracts_upfront([resolved])
    assert not use_native_contracts_upfront([resolved, dict(reflected, value={"ok":False})])
    assert not use_native_contracts_upfront([resolved, dict(reflected, source="user")])
    assert use_native_contracts_upfront([resolved, reflected])
    stage["uncovered_outcomes"] = []
    assert not use_native_contracts_upfront([resolved, reflected])


def test_setting_discovery_needs_evidence_from_product_operation_and_provider():
    from tech_connector.services.universal_dcc_api_service import _authoring_components
    writer = {"key":"archive.configure_compression", "mutates_project":True,
              "description":"Save future files in compressed form."}
    unrelated = dict(writer, key="archive.configure_validation")
    assert _authoring_components("Build a compressed archive.", [unrelated, writer]) == [writer["key"]]
    assert not _authoring_components("Build a compressed archive.", [dict(writer, description="Configure files.")])
    assert not _authoring_components("Build a compressed archive.", [dict(writer, mutates_project=False)])
    for text in ("Build a non-compressed copy.", "Create a file named Compressed.",
                 "Create a directory under /Game/Compressed/Data.", "Make a package without compressed data.",
                 "Create an export from a compressed archive.", "Inspect the compressed records."):
        assert not _authoring_components(text, [writer]), text


def test_configuring_a_new_class_offers_the_provider_declared_prerequisites():
    from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request
    for host, config, creator in (
        ("tech_connector", "editor.configure_gameplay_replication", "editor.create_gameplay_class"),
        ("unreal", "blueprint.configure_replication", "blueprint.create_from_template"),
    ):
        plan = resolve_universal_api_request(host, "Build a replicated scoreboard.", progressive=True)
        offered = {row["key"] for row in plan["stages"][0].get("workflow_operations", [])}
        assert {config, creator} <= offered
        diagnostic = resolve_universal_api_request(host, "Inspect the replicated scoreboard.", progressive=True)
        assert config not in {op["key"] for s in diagnostic["stages"] for op in s.get("workflow_operations", [])}


def test_spatial_briefs_retrieve_registered_transform_constructors_without_assuming_values():
    from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request, _placement_components
    brief = "Lay out a courtyard. Space the columns three meters apart and vary the scale."
    for host, operation in [("blender", "modeling.create_primitive"), ("unreal", "level.place_mesh_actors"),
                            ("tech_connector", "editor.create_level_actor")]:
        plan = resolve_universal_api_request(host, brief, progressive=True)
        offered = {op["key"] for op in plan["stages"][0]["workflow_operations"]}
        assert operation in offered
    op = {"key":"asset.create_part", "mutates_project":True,
          "input_schema":{"properties":{"location":{}, "scale":{}}}}
    assert _placement_components(brief, [op]) == [op["key"]]
    assert not _placement_components("Lay out the selected columns and preserve scale.", [op])
    assert not _placement_components("Lay out the UI.", [op])
    assert not _placement_components("Don't populate the scene with scaled instances.", [op])
    assert not _placement_components("Never lay out the plinths 20 units apart.", [op])
    assert not _placement_components("Do not block out the room with scaled primitives.", [op])
    assert _placement_components("Never distribute the original but lay out three scaled copies.", [op])
    assert not _placement_components(brief, [dict(op, key="asset.update_target")])
    assert not _placement_components(brief, [dict(op, mutates_project=False)])
    assert not _placement_components(brief, [dict(op, input_schema={"properties":{"scale":{}}})])
