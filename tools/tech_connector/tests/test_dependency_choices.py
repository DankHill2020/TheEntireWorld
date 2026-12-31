"""Dependency contracts are independent of the model and the user's wording."""
from copy import deepcopy

import pytest
from jsonschema import Draft202012Validator

from tech_connector.services.dependency_choices import bind_choices
from tech_connector.services.operation_links import proposal_findings
from tech_connector.services.prompt.revision_bindings import rebind_positions
from tech_connector.services.task_graph import TaskGraph, merge_repair


def ref(source, path):
    return {"from_action": source, "result_path": path}


def test_repair_preserves_resolved_nested_dependencies():
    from tech_connector.services.task_graph import resolved_inputs
    symbolic = {"layers":[{"input":ref("upstream","clip"), "gain":0}]}
    args = {"layers":[{"input":{"id":1},"gain":0}]}
    locked = resolved_inputs(symbolic, args)
    def repair(layers):
        return merge_repair({"args":args}, {"args":{"layers":layers}}, protected=locked)
    assert repair([{"input":{"id":1},"gain":3}])["args"]["layers"][0]["gain"] == 3
    for changed in ([], [{"input":{"id":True}}], [{"input":{"id":2}}], [{}]):
        with pytest.raises(ValueError, match="resolved dependency"):
            repair(changed)


def test_required_inputs_roundtrip_without_assuming_defaults_or_optional_choices():
    from tech_connector.services.prompt.plan_generation import bind_required_inputs, restore_required_inputs
    source = option("edit", {"clip":{"type":"object","required":["from_action","result_path"],
                  "additionalProperties":False, "properties":{"from_action":{"const":"a"},
                  "result_path":{"enum":["clip"]}}}, "bus":{"enum":["a","b"],"default":"a"}})
    args = source["properties"]["args"]
    args.update(minProperties=2, maxProperties=3)
    args["properties"]["extra"] = {"const":True}
    schema = {"properties":{"calls":{"items":{"oneOf":[source]}}}}
    private = deepcopy(schema)
    bound = bind_required_inputs(private)
    assert bound == {"edit":{"clip":ref("a","clip")}}
    call = {"op":"edit","args":{"bus":"b","extra":True}}
    answer = {"calls":[call]}
    Draft202012Validator(private).validate(answer)
    restore_required_inputs(answer, bound)
    Draft202012Validator(schema).validate(answer)
    assert call["args"] == {**bound["edit"], "extra":True, "bus":"b"}
    with pytest.raises(ValueError, match="controller-owned"):
        restore_required_inputs(answer, bound)
    assert not bind_required_inputs(private)


@pytest.mark.parametrize("actual,tolerance,passed", [(1,0,True),(True,0,False),("1",0,False),(8,float("inf"),False)])
def test_numeric_evidence_has_numeric_type_and_finite_tolerance(actual,tolerance,passed):
    from types import SimpleNamespace
    from tech_connector.services.action_execution_engine import ActionExecutionEngine
    check = SimpleNamespace(expected_outcomes=[{"path":"v","approx":[1],"tolerance":tolerance}])
    assert ActionExecutionEngine._validate_expected_outcomes({}, {"v":[actual]}, check)[0]["passed"] is passed


def option(op, properties):
    args = {"type":"object", "properties":properties, "additionalProperties":False,
            "required":list(properties)}
    return {"type":"object", "properties":{"op":{"const":op}, "args":args}, "required":["op","args"]}


def link():
    return {"type":"object", "properties":ref({"type":"string"}, {"type":"string"}),
            "required":["from_action","result_path"], "additionalProperties":False}


def choices(host, previous, prop, spec, operation="receive"):
    field = {"items":{"oneOf":[option("source", {}), option("sink", {prop:spec})]}}
    binding = {"fixed_arguments":{"host":host, "operation":operation}}
    info = bind_choices(field, previous, {"sink":binding})
    assert info["slots"]
    validator = Draft202012Validator(field["items"])
    return lambda value: validator.is_valid({"op":"sink", "args":{prop:value}})


@pytest.mark.parametrize("host,operation,field", [
    ("blender","blender.scan_animation","armatures"), ("unreal","material.inspect","parameter_defaults.Roughness"),
    ("godot","scene.create_node","node_path"), ("maya","scene.ls","items"),
    ("unity","material.assign","renderer_count"), ("tech_connector","editor.available_game_templates","$")])
def test_choices_are_pairs_and_rebuilt_from_each_revision(host, operation, field):
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    from tech_connector.services.result_contracts import result_contract
    producer = result_contract(registered_dcc_operation(host, operation))
    other = {"result_fields":["sequence.duration"]}
    for order in ([producer,other], [other,producer]):
        prefix = [dict(row, call_id=f"planned_{i}", host=host) for i,row in enumerate(order,1)]
        allowed = choices(host, prefix, "tracks", {"type":"array","minItems":1,"items":link()})
        correct = prefix[order.index(producer)]["call_id"]
        wrong = prefix[order.index(other)]["call_id"]
        assert allowed([ref(correct, field), ref(wrong, "sequence.duration")])
        assert not allowed([ref(wrong, field)])
        assert not allowed([ref(correct, "sequence.duration")])
        assert not allowed([ref("planned_3", field)])


def test_required_inputs_wait_optional_literals_survive_and_unrelated_data_stays_literal():
    assert not choices("maya", [], "mesh", link())(ref("planned_1", "id"))
    accept = choices("blender", [], "mesh", {"anyOf":[{"type":"string"}, link()]})
    assert accept("known-mesh")
    assert not accept(ref("planned_1", "mesh"))
    assert not bind_choices({"items":{"oneOf":[option("code", {"script":{"type":"string"}})]}}, [], {})


def test_nested_mcp_receipts_and_native_id_types():
    source = {"call_id":"planned_1","structured_content_schema":{"type":"object",
              "properties":{"clip":{"type":"object","properties":{"duration":{"type":"number"}}}}}}
    accept = choices("studio", [source], "length", link())
    assert accept(ref("planned_1", "structured_content.clip.duration"))
    assert not accept(ref("planned_1", "structured_content.clip.layers"))
    from tech_connector.services.action_execution_engine import resolve_output_references
    from tech_connector.services.operation_links import check_structured_outputs
    receipt = {"ok":True, "status":"completed", "structured_content":{"clip":{"duration":0}}}
    for prefix in ("structured_content.", "structuredContent.", "structured_data.", ""):
        slot = ref("planned_1", prefix + "clip.duration")
        assert not check_structured_outputs([{"op":"read"},{"op":"edit","args":{"duration":slot}}],
                                            {"read":source})
        assert resolve_output_references(slot, {"planned_1":receipt}, strict=True) == 0
    sources = [{"call_id":f"planned_{n}","host":"tech_connector","operation":"editor.create_asset",
                "args":{"type_id":kind}} for n,kind in enumerate(("tc.material","tc.skeleton"),1)]
    accept = choices("tech_connector", sources, "skeleton_asset_id", link(), "editor.create_motion_matching_database")
    assert accept(ref("planned_2","asset_id"))
    assert not accept(ref("planned_1","asset_id"))


@pytest.mark.parametrize("bad", [
    {"depends_on":["planned_2"]}, {"dependencies":["planned_3"]}, {"inspection_source_calls":[True]},
    {"inspection_source_actions":["planned_9"]}, {"arguments":{"nested":[{"from_action":"planned_1"}]}},
    {"expected_outcomes":[{"equals":ref("planned_2","size")}]},
    {"arguments":{"nested":[dict(ref("planned_1","size"), fallback=32)]}},
])
def test_provider_cannot_bypass_order_or_shape(bad):
    assert proposal_findings([{"action_type":"query_dcc"}, bad])


def test_unknown_producer_cannot_supply_a_dependency():
    fake = {"action_type":"execute_dcc", "arguments":{"host":"unreal", "operation":"unknown.operation"}}
    assert "No registered output" in proposal_findings([fake, {"expected_outcomes":[ref("planned_1","$")]}])[0]


def test_recovery_cannot_rebind_to_step_that_inherited_an_old_position():
    action = {"id":"b","args":{"items":[ref("planned_2","id")]}, "dependencies":["planned_2"],
              "expected_outcomes":[{"equals":ref("planned_2","id")}], "inspection_source_calls":[2]}
    saved = deepcopy(action)
    with pytest.raises(ValueError, match="Missing dependency"):
        rebind_positions([action], {"planned_1":"planned_2"})
    updated, = rebind_positions([action], {"planned_2":"planned_3"})
    assert updated["inspection_source_calls"] == [3] and updated["dependencies"] == ["planned_3"]
    assert updated["expected_outcomes"][0]["equals"] == updated["args"]["items"][0] == ref("planned_3","id")
    with pytest.raises(ValueError, match="dependency"):
        merge_repair(action, {"args":{"items":[ref("planned_1","id")]}})
    assert action == saved
    assert TaskGraph([{"id":"a"}, {"id":"b","args":{"source":{"from_action":"a"}}}]).errors


@pytest.mark.parametrize("compact", [True, False])
def test_positive_evidence_needs_an_eligible_contributor_but_gaps_stay_reportable(compact):
    from tech_connector.services.prompt import prompt_plan_verification_service as review
    keys = ["planned_1", "planned_2"]
    candidate = {"requires_project_mutation":True,"function_calls":[
        {"call_id":keys[0],"action_type":"execute_dcc","projected_defaults":{"scale":1}},
        {"call_id":keys[1],"action_type":"query_dcc"}]}
    ids = {1:keys[0],2:keys[1]} if compact else {k:k for k in keys}
    for request, valid, wrong in [("Create the bridge.",*ids), ("Test the controls.",*reversed(ids))]:
        clauses = {"c1":request}
        schema = (review._citation_wire_schema(clauses, ids) if compact else
                  review._guarded_verdict_schema(clauses, keys, decoding=True))
        review._bind_evidence_sources(schema, clauses, ids, candidate)
        def accepted(status, refs):
            entry = {status:refs} if compact else {"status":status,"call_ids":refs}
            entry["evidence"] = "observed"
            return Draft202012Validator(schema).is_valid({"clause_coverage":{"c1":entry}})
        assert accepted("covered",[valid])
        assert accepted("covered",[wrong,valid])
        assert not accepted("covered",[wrong])
        assert accepted("contradicted",[wrong])


def test_rejected_creation_does_not_turn_observation_into_write():
    from tech_connector.services.prompt.planning_window_service import _observation_repair
    tools = {"w":{"action_type":"execute_dcc"},"r":{"action_type":"query_dcc"}}
    field = {"items":{"oneOf":[option(op, {}) for op in tools]}}
    assert not _observation_repair(field, "Create another texture.", {}, tools)
    assert _observation_repair(field, "Inspect the texture.", {}, tools) == ["r"]
    assert field["items"]["oneOf"] == [option("r", {})]


def test_inventory_members_and_guesses_cannot_prove_an_outcome():
    from tech_connector.services.prompt.prompt_plan_verification_service import _audit_citations
    clauses = {"a":"Add two red beacons.", "b":"Verify the animation loops."}
    compact = {"function_calls":[{"call_id":"a1","action_type":"execute_dcc","arguments":{},
        "projected_defaults":{"objects":[{"name":name} for name in ("Beacon1","Beacon2","Beacon3")] }},
        {"call_id":"a2","action_type":"query_dcc","arguments":{}}]}
    def check(names, proof):
        result = {"clause_coverage":{key:{"status":"covered","call_ids":["a1","a2"], "evidence":text}
                                     for key,text in zip(clauses, (names, proof))},
                  "matches_request":True, "covered":[], "missing":[]}
        return _audit_citations(result, clauses, compact)
    rejected = check("Beacon1, Beacon2, Beacon3","A curve probably repeats the motion.")
    assert len(rejected["missing"]) == 2
    assert check("Beacon1 and Beacon3","Compare first and last key in the motion curve.")["matches_request"]


def test_proof_retry_scope_cannot_borrow_its_neighbors_text():
    from tech_connector.services.prompt.prompt_plan_verification_service import _guarded_verdict_schema
    from tech_connector.services.prompt.review_findings import require_findings, _source_span
    clauses = {"a":"Assign a channel.", "b":"Validate the second take."}
    schema = _guarded_verdict_schema(clauses, ["planned_1"], decoding=True)
    require_findings(schema, repair_sources=clauses)
    for key, rule in schema["properties"]["clause_coverage"]["properties"].items():
        positive, negative = rule["oneOf"]
        assert "gap" not in positive["properties"]
        fields = negative["properties"]
        gap = fields["gap"]["properties"]
        spans = gap["unmet"]["enum"]
        assert clauses[key] in spans
        assert all(_source_span(clauses[key], span) for span in spans)
        assert max(map(len, spans)) + max(map(len, gap["kind"]["enum"])) + 4 + fields["evidence"]["maxLength"] <= 160
