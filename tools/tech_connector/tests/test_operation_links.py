"""Contract-level checks. No application, model, private prompt or reference solution."""
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments
from tech_connector.game_engine.runtime.player_input_contract import KEY_CODES, keyboard_key_schema, keyboard_code
from tech_connector.services.action_execution_engine import ActionExecutionEngine
from tech_connector.services.dcc_argument_schema_service import deferred_input_validator
from tech_connector.services.operation_links import output_links, proposal_findings
from tech_connector.services.prompt.plan_completion_service import diagnose_stall
from tech_connector.services.prompt.planning_window_service import propose_windows


def ref(field):
    return {"from_action": "planned_1", "result_path": field}


def test_repair_restores_authoring_ids_only_for_reproducible_generated_guards():
    from tech_connector.services.operation_links import prepare_generated_inputs, proposal_view
    read = SimpleNamespace(key="read", mutates_project=False, context_read_safe=True)
    contract = {"inspect_generated_input":{"parameter":"track","identity":"id",
                "required_fields":["gain"],"operation":"read"}}
    def lookup(host, operation):
        return read if operation == "read" else SimpleNamespace(
            invocation_contract=contract if operation == "mix" else {})
    def edit(operation, **params):
        return {"action_type":"execute_dcc","arguments":{"host":"studio","operation":operation,"params":params}}
    draft = [edit("create"),edit("mix",track=ref("id")),
             edit("render",clip={"from_action":"planned_2","result_path":"mix_id"})]
    prepared = prepare_generated_inputs(draft, lookup)
    assert len(prepared) == 4
    restored, mapping = proposal_view(prepared, lookup)
    assert restored == draft and mapping == {"planned_1":"planned_1","planned_3":"planned_2","planned_4":"planned_3"}
    assert prepare_generated_inputs(restored, lookup) == prepared
    prepared[1]["reason"] = "Inspect the track"
    assert proposal_view(prepared, lookup) == (draft, mapping)
    assert not proposal_view([*prepared,dict(edit("monitor"),depends_on=["planned_2"])], lookup)[1]
    prepared[1]["expected_outcomes"].append({"path":"result.gain","equals":8})
    assert not proposal_view(prepared, lookup)[1]


def test_revision_restores_only_exact_explicit_defaults(monkeypatch):
    from tech_connector.game_engine.integration import dcc_operation_service as registry
    from tech_connector.services.prompt.revision_bindings import carry_forward
    op = SimpleNamespace(input_schema={"properties":{"channels":{"default":2},"solo":{"default":False}}})
    monkeypatch.setattr(registry,"registered_dcc_operation",lambda host,key:op)
    def render(**params):
        return {"action_type":"execute_dcc","arguments":{"host":"audio","operation":"render","params":params}}
    previous = [render(bus="chorus",channels=2,solo=False)]
    coverage = {"a":{"status":"covered","call_ids":["planned_1"]}}
    short = render(bus="chorus")
    assert carry_forward(previous,[short],coverage) == previous
    assert short == render(bus="chorus")
    for other in ([short,short],[render(bus="chorus",channels=1)],[render(bus="other")],[render(channels=2)]):
        with pytest.raises(ValueError,match="Restore"):
            carry_forward(previous,other,coverage)


def test_review_wording_does_not_trigger_argument_rediscovery():
    review = {"missing":[{"reason":"No concrete argument, behavior or proof."}]}
    assert diagnose_stall({},review)["cause"] == "unresolved_requirements"
    assert diagnose_stall({"planning_failure":"Invalid argument type"}, review)["cause"] == "ungrounded_arguments"


def test_every_starter_projects_identity_collisions_before_dispatch():
    from tech_connector.services.result_contracts import selected_projection
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    create = "editor.create_game_project_from_template"
    contract = registered_dcc_operation("tech_connector", create).invocation_contract
    for choice in contract["planning_catalog"]["choices"]:
        params = {"template_id":choice}
        initial = selected_projection(contract, params)
        family, variant = choice.split("/")
        assert selected_projection(contract, {"template_id":family, "variant_id":variant}) == initial
        assert not selected_projection(contract, {**params, "variant_id":"unknown_variant"})
        def call(operation, args):
            return {"action_type":"execute_dcc", "arguments":{"host":"tech_connector",
                    "operation":operation, "params":args}}
        added = {"name":initial["entities"][0]["name"].swapcase()}
        change = call("editor.apply_playable_world_part", {"level_asset_id":ref("level_asset_id"),
                      "patch":{"entities":[added]}})
        calls = [call(create, params), change]
        assert "already exists" in proposal_findings(calls)[0]
        added["name"] = "NovelObject"
        assert not proposal_findings(calls)
        assert "already exists" in proposal_findings([*calls,change])[0]


def test_linked_tool_choices_distinguish_runtime_from_readback_and_respect_host():
    from tech_connector.services.prompt.planning_window_service import _linked_tools
    docs = {key:{"operation":key, "unresolved_arguments":["clip"], "observation":{"kind":mode}}
            for key,mode in (("sample","runtime"), ("read","saved_state"), ("remote","runtime"))}
    prior = [{"host":"a", "call_id":"p", "result_fields":["clip","unrelated"]}]
    bindings = {op:{"fixed_arguments":{"host":host}, "args_schema":{"properties":{"clip":{}}}}
                for op,host in {"sample":"a","read":"a","remote":"b"}.items()}
    routes = _linked_tools(docs, prior, bindings)
    assert set(routes) == {"sample","read"}
    assert routes["sample"]["observation"]["kind"] == "runtime"
    assert routes["read"]["matching_fields"] == {"p":["clip"]}
    assert not _linked_tools(docs, [], bindings)
    from tech_connector.services.dcc_compact_planning_service import project_discovery_evidence
    packet = project_discovery_evidence({"tools":[dict(d, id=k, argument_contract={"clip":{}})
                                                  for k,d in docs.items()]})
    projected = {d["id"]:d for d in packet["tools"]}
    assert "unresolved_arguments" not in projected["sample"]
    assert _linked_tools(projected, prior, bindings) == routes
    bindings["sample"]["fixed_values"] = {"clip":"user_selected"}
    assert "sample" not in _linked_tools(projected, prior, bindings)


def test_only_concrete_row_indexes_can_select_registered_receipt_members():
    from tech_connector.services.result_contracts import link_state
    fields = ["samples.{index}.distance"]
    assert link_state("record", fields, "samples.33.distance") == "declared"
    for path in ("samples.{index}.distance", "samples.-1.distance", "samples.1.axis"):
        assert link_state("record", fields, path) == "unsupported"


def test_review_rejects_repetition_without_a_grounded_detail():
    from tech_connector.services.prompt.review_evidence import restated_claim
    clause = "Drive the new lights from the sampled audio."
    query = {"arguments":{"operation":"asset.inspect","params":{"path":"studio"}}}
    assert restated_claim(clause, "The plan will " + clause + " This satisfies the request.", [query])
    writer = {"arguments":{"operation":"animation.connect","params":{"source":"volume"}}}
    assert not restated_claim(clause, "source=volume. " + clause, [writer])


def test_dcc_links_cannot_substitute_transport_status_for_absent_payload_fields():
    from tech_connector.services.action_execution_engine import (
        OutputReferenceResolutionError, resolve_output_references, _synchronous_dcc_receipt)
    raw = _synchronous_dcc_receipt("custom", "probe", {"status": "cold", "zero": 0, "flag": False})
    def read(path):
        return resolve_output_references(ref(path), {"planned_1": {"ok": True, "raw_result": raw}}, strict=True)
    assert read("status") == "cold"
    assert read("result.zero") == 0
    assert read("flag") is False
    with pytest.raises(OutputReferenceResolutionError):
        read("ok")
    raw["result"] = [False, 0]
    assert read("$") == [False, 0]
    raw["requires_reconciliation"] = True
    with pytest.raises(OutputReferenceResolutionError):
        read("$")


def test_output_index_matches_all_current_handlers_and_excludes_rebound_functions():
    from dataclasses import replace
    from tech_connector.benchmarks.build_result_contracts import generate
    from tech_connector.services.result_contracts import RESULTS, result_contract
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    assert {(host,key):(fn,kind,fields) for host,key,fn,kind,fields in generate()} == RESULTS
    operation = registered_dcc_operation("maya", "scene.ls")
    assert "items" in result_contract(operation)["result_fields"]
    assert "result_fields" not in result_contract(replace(operation, function="other.module.list"))


@pytest.mark.parametrize("host, op, field", [
    ("godot", "scene.create_node", "node_path"),
    ("maya", "scene.ls", "items"),
    ("unreal", "material.inspect", "parameter_defaults.Roughness"),
    ("blender", "blender.scan_animation", "armatures"),
    ("unity", "material.assign", "renderer_count"),
    ("tech_connector", "editor.available_game_templates", "$"),
])
def test_real_producer_links_and_unknown_fields(host, op, field):
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    producer = registered_dcc_operation(host, op)
    step = {"id":"planned_2", "args":{"values":[ref(field), ref("unknown_attribute")]}}
    links = output_links([step], {"planned_1":producer})
    assert {link["path"]:link["state"] for link in links} == {field:"declared","unknown_attribute":"unsupported"}


@pytest.mark.parametrize("host,source,consumer,parameter", [
    ("unreal", "project.snapshot", "assets.dependencies", "asset_path"),
    ("blender", "scene.project_context", "modeling.inspect_mesh", "name"),
    ("maya", "scene.ls", "rigging.inspect_skin", "mesh_name"),
    ("tech_connector", "editor.available_game_templates", "editor.properties", "asset_id"),
])
def test_undeclared_producer_cannot_be_certified_by_order_or_model_metadata(host, source, consumer, parameter):
    def call(op, args):
        return {"action_type": "query_dcc", "arguments": {"host": host, "operation": op, "params": args}}
    calls = [call(source, {}), call(consumer, {parameter: ref("unknown_attribute")})]
    calls[0]["result_fields"] = ["unknown_attribute"]
    assert proposal_findings(calls)
    graph = {"goal": "Inspect a dependency", "actions": [
        {"id": f"planned_{i}", "type": c["action_type"], "args": c["arguments"],
         "depends_on": ["planned_1"] if i == 2 else []} for i,c in enumerate(calls, 1)]}
    result = ActionExecutionEngine().validate_plan(graph)
    assert result["order"] == ["planned_1", "planned_2"]
    assert not result["bindings_verified"]
    assert result["output_links"][0]["state"] == "unsupported"
    assert not result["valid"]


def test_output_contract_is_producer_scoped_even_in_nested_arrays_and_assertions():
    binding = SimpleNamespace(key="export", invocation_contract={"result_fields": ["mesh"]})
    other = SimpleNamespace(key="convert", invocation_contract={"result_fields": ["curve"]})
    step = {"id":"planned_2", "args":{"targets":[ref("curve")]},
            "expected_outcomes":[{"equals":ref("result.mesh")}]}
    links = output_links([step], {"planned_1":binding,"planned_2":other})
    assert {r["path"]:r["state"] for r in links} == {"curve":"unsupported","result.mesh":"declared"}


@pytest.mark.parametrize("source", ["planned_1", "planned_2", "unbound"])
def test_model_cannot_use_a_self_future_or_missing_reference(source):
    call = {"action_type":"query_dcc","arguments":{"host":"maya","operation":"scene.ls",
            "params":{"type":{"from_action":source,"result_path":"name"}}}}
    assert "earlier action" in proposal_findings([call, {"action_type":"query_dcc","arguments":{}}])[0]


def test_structured_server_output_checks_nested_arrays_and_dynamic_shapes():
    from tech_connector.services.operation_links import check_structured_outputs
    item = {"type":"object","properties":{"label":{"type":"string"}},"additionalProperties":False}
    tools = {"list":{"structured_content_schema":{"type":"array","items":item}}}
    def findings(path):
        return check_structured_outputs([{"op":"list"},{"op":"use","args":{"name":ref(path)}}],tools)
    assert not findings("0.label")
    assert findings("0.missing")
    assert findings("0.label.subfield")
    assert findings("unindexed.label")
    item["additionalProperties"] = True
    assert not findings("0.dynamic")


def test_missing_future_value_does_not_disable_nested_schema_checks():
    schema = {"type":"object", "properties":{"name":{"type":"string"},
        "lanes":{"type":"object", "propertyNames":{"pattern":"^track_[0-9]+$"},
                 "additionalProperties":{"type":"integer","multipleOf":3}}}}
    accepts = deferred_input_validator()(schema).is_valid
    assert accepts({"name":ref("label"), "lanes":{"track_5":6}})
    assert not accepts({"name":ref("label"), "lanes":{"track_5":7}})
    assert not accepts({"name":ref("label"), "lanes":{"lane":6}})
    assert not Draft202012Validator(schema).is_valid({"name":ref("label")})


@pytest.mark.parametrize("asset", ["original", ref("level_asset_id")])
def test_input_domains_do_not_depend_on_how_the_target_is_supplied(asset):
    def validate(action, key):
        return validate_dcc_operation_arguments("tech_connector", "editor.apply_playable_world_part",
            {"level_asset_id":asset, "patch":{"input_bindings":{action:key}}})
    assert not validate("crouch","Left_Ctrl")
    assert validate("unknown_action","A")
    assert validate("crouch","unregistered_value")
    check = Draft202012Validator(keyboard_key_schema())
    for value in [*KEY_CODES, *map(str.lower,KEY_CODES), "Q", "9"]:
        assert check.is_valid(value) and keyboard_code("crouch", value)


def test_contract_diagnosis_survives_wrapping():
    problem = "Unsupported field for a curve"
    for wrapper in ("", "Pre-edit inspection has unresolved preconditions. "):
        assert diagnose_stall({"planning_failure":wrapper + problem,
                               "contract_errors":[problem]}, {})["cause"] == "ungrounded_arguments"


def test_registered_identity_uses_subject_and_survives_rewrite_without_guessing():
    from tech_connector.services.engine_editor_operation_service import named_creation_requirements
    from tech_connector.services.operation_links import bind_creation_targets
    requirements = named_creation_requirements("Build a new game template called Archive")
    target, = requirements
    assert target["params"] == {"project_name":"Archive"}
    assert not named_creation_requirements("Never create a game template named Forbidden")
    assert not named_creation_requirements("Build a game template controller named Override")
    def create(**params):
        return {"action_type":"execute_dcc", "arguments":{**target, "params":params}}
    source = {"function_calls":[create()]}
    bound = bind_creation_targets(source, requirements)
    assert bound["function_calls"] == [create(project_name="Archive")]
    assert source["function_calls"] == [create()]
    for alternative in ([create(project_name="Other")], [create(),create()]):
        assert bind_creation_targets({"function_calls":alternative}, requirements)["function_calls"] == alternative


def test_generated_target_is_read_before_and_after_a_real_editor_edit(tmp_path):
    from reasoning_runtime.engine.request_context import RequestContext
    from tech_connector.engine.providers import ActionGraphProvider
    from tech_connector.services.action_execution_engine import ExecutionContext
    from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls

    def step(op, args, read=False):
        return {"action_type":"query_dcc" if read else "execute_dcc",
                "arguments":{"host":"tech_connector","operation":"editor." + op,"params":args}}
    goal = "Check the welcome text in a fresh world"
    check = step("inspect_playable_world", {"level_asset_id":{"from_action":"planned_2",
                                                            "result_path":"level_asset_id"}}, True)
    check["expected_outcomes"] = [{"path":"result.hud_text","equals":"Start here"}]
    plan = _normalise_idempotent_dcc_calls({"function_calls":[
        step("create_validation_world", {"name":"Trailhead"}),
        step("apply_playable_world_part", {"level_asset_id":ref("level_asset_id"),
                                           "patch":{"hud_text":"Start here"}}), check]})
    assert _normalise_idempotent_dcc_calls(plan) == plan
    graph = ActionGraphProvider()._plan_from_route_decision(RequestContext(text=goal),
        {"execution_context":{"planning_result":plan}})
    assert [a["type"] for a in graph["actions"]] == ["execute_dcc","query_dcc","execute_dcc","query_dcc"]
    assert "planned_2" in graph["actions"][2]["depends_on"]
    assert "planned_3" in graph["actions"][3]["depends_on"]
    report = ActionExecutionEngine().execute_plan(graph, ExecutionContext(project_root=str(tmp_path), approved=True))
    assert report["status"] == "completed", report.get("validation")
    results = report["results"]
    assert results["planned_2"]["raw_result"]["result"].get("hud_text") != "Start here"
    assert results["planned_4"]["raw_result"]["result"]["hud_text"] == "Start here"


def test_exact_method_wins_regardless_of_documentation_length(monkeypatch):
    from tech_connector.game_engine.integration import native_editor_operation_service as native
    def descriptor(method, description=""):
        return SimpleNamespace(method=method, description=description)
    catalog = {"base":descriptor("validate_channel","Detailed compliance and interpolation rules " * 10),
               "special":descriptor("validate_mixer_channel")}
    monkeypatch.setattr(native, "native_editor_operation_catalog", lambda:catalog)
    assert native.native_editor_operation_from_text("Please validate this channel") == "base"
    assert native.native_editor_operation_from_text("Please validate this mixer channel") == "special"


def test_amending_a_target_keeps_consumer_references_and_does_not_duplicate():
    wire = {"host":"studio", "raw_prompt":"Create a track. Assign its output.",
            "tools":[{"id":"x","operation":"make","creation_identity":["path"],"result_fields":["channel"]},
                     {"id":"y","operation":"route"}]}
    codec = SimpleNamespace(property_focused=False, registered_focused=False, composition_focused=False,
        required_calls={}, total_call_limit=5,
        bindings={t["id"]:{"action_type":"execute_dcc","fixed_arguments":{"operation":t["operation"]}}
                  for t in wire["tools"]},
        schema={"type":"object","required":["calls"],"additionalProperties":False,
                "properties":{"calls":{"type":"array","minItems":1,"items":{"type":"object"}}}})
    packets = iter([
        {"calls":[{"op":"x","args":{"format":"float"}}],"focus_state":"continue"},
        {"calls":[{"op":"x","args":{"path":"group/main"}}],"focus_state":"complete","refine":"planned_1"},
        {"calls":[{"op":"y","args":{"source":ref("channel")}}],"focus_state":"complete"}])
    trace = []
    result = propose_windows(codec, wire, maximum=8192, predict=512, trace=trace,
                             generate=lambda *args:next(packets))
    assert result["calls"] == [{"op":"x","args":{"format":"float","path":"group/main"}},
                                {"op":"y","args":{"source":ref("channel")}}]
    assert any(row.get("status") == "refined" for row in trace)


@pytest.mark.parametrize("assignment, expected", [
    ("", ("ok", "payload", "stage")),
    ("base.pop('payload')", ("ok", "stage")),
    ("base.clear()", ("ok", "stage")),
    ("del base['payload']", ("ok", "stage")),
    ("base = unknown()", ("ok", "stage")),
])
def test_output_fields_follow_non_destructive_keyword_overrides(monkeypatch, assignment, expected):
    import ast
    from tech_connector.benchmarks import build_result_contracts as contracts

    node = ast.parse(
        "def make():\n    base = {'ok': False, 'payload': 42}\n"
        f"    {assignment}\n    return dict(base, ok=True, stage='ready')"
    ).body[0]
    monkeypatch.setattr(contracts, "find", lambda name: ("fixture_module", node))
    assert contracts.shape("fixture_module.make") == ("record", expected)
