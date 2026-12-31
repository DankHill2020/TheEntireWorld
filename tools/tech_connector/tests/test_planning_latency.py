"""Elapsed-time goals are independent of admission, context limits and approval."""
import pytest
from tech_connector.services import local_model_performance_service as health
from tech_connector.services.prompt import planning_budget as budget


def test_local_proposals_use_worker_speed_inside_request_deadline(monkeypatch):
    from tech_connector.services import llama_cpp_service as local

    monkeypatch.setattr(local, "_last_rates", ("local", 40.0, 8.0))
    def allocate(**options):
        args = dict(local_alias="local", system="s" * 1200, prompt="x" * 8400,
                    tokens=640, remaining=480)
        return budget.proposal_timeout(120, **{**args, **options})

    assert allocate() == 202  # (80 s prompt + 80 s decode) with review margin
    assert allocate(tokens=2048, remaining=158) == 158
    assert allocate(explicit=31) == 31
    assert allocate(local_alias=None) == 120
    assert allocate(remaining=None) == 120
    with budget.planning_budget(62):
        assert 60 <= allocate() <= 62
    with pytest.raises(TimeoutError):
        allocate(remaining=0)
    monkeypatch.setattr(local, "_last_rates", ("local", 600.0, 70.0))
    assert allocate() == 120


@pytest.fixture(autouse=True)
def clean():
    health.reset_local_model_performance_samples()
    yield
    health.reset_local_model_performance_samples()


def test_slow_review_can_finish_and_keeps_one_request_and_all_calls(monkeypatch):
    clock = [100.]
    monkeypatch.setattr(budget.time, "monotonic", lambda:clock[0])
    def call(kind):
        health.observe_planning_call(elapsed=17,queue_wait=1,category=kind,
            metrics={"prompt_ms":4000,"predicted_ms":11000,"eval_count":13,"source":"never store"})
        clock[0] += 17

    @budget.bounded_planning
    def review():
        call("validation")
        return budget.seconds_left()

    @budget.bounded_planning
    def plan(*,decision_facts):
        call("interactive")
        return review()

    assert plan(decision_facts={"settings":{"dcc_planning_total_timeout_seconds":100}}) == 66
    assert budget.seconds_left() is None
    stats = health.local_model_performance_health()["planning"]
    assert stats["requests"] == 1 and stats["calls"] == 2
    assert stats["under_seconds"]["30"] == 0 and stats["p95_ms"] == 34000
    assert stats["input_mean_ms"] == 8000 and stats["generation_mean_ms"] == 22000
    assert stats["latest"]["validation_ms"] == 16000 and stats["queue_p95_ms"] == 2000
    assert stats["latest"]["breakdown"] == dict(target_ms=30000, non_generation_ms=12000, other_ms=4000,
        output_tokens_per_second=1.18, required_tokens_per_second=1.44)
    assert "never store" not in str(stats)


def test_missing_metrics_never_show_as_fast_decode_or_leak_after_failed_request():
    @health.measure_planning
    def plan():
        health.observe_planning_call(elapsed=33,queue_wait=None,category="validation",
                                     metrics={},failed=True,timeout=True)
        raise TimeoutError("caller limit")
    with pytest.raises(TimeoutError):
        plan()
    assert health._active_request.get() is None
    stats = health.local_model_performance_health()["planning"]
    assert stats["timed_out_requests"] == 1 and stats["failed_call_requests"] == 1
    assert stats["fully_measured"] == 0 and stats["generation_mean_ms"] is None
    assert "breakdown" not in stats["latest"]


def test_latency_projection_separates_generation_from_fixed_costs():
    explain = health.planning_latency_breakdown
    data = explain(42000, 10800, 27000, 405)
    assert data["other_ms"] == 4200 and data["output_tokens_per_second"] == 15
    assert data["required_tokens_per_second"] == 27
    assert explain(60000, 26000, 30000, 800)["required_tokens_per_second"] is None
    for args in [(1000,900,900,50), (1000,0,None,50), (1000,0,900,True), (1000,0,0,50)]:
        assert explain(*args) is None


def test_catalog_miss_compression_keeps_every_novel_fact_and_derived_request():
    from tech_connector.services.dcc_compact_planning_service import _model_context_candidate
    row = {"request":"make this asset", "candidate":"", "uncovered_outcomes":[],
           "requires_workflow_composition":True, "candidate_match":"retrieval_hint"}
    info = {"kind":"dcc_api_resolution", "source":"offline_dcc_api_resolver",
            "value":{"stages":[row],"native_candidates":["asset.create"]}}
    def send(prompt):
        return _model_context_candidate(info,prompt)["value"]
    prompt = "Could you make this asset for us?"
    assert send(prompt) == {"stages":[{"candidate":"","requires_workflow_composition":True}],
                            "native_candidates":["asset.create"]}
    assert send("other request")["stages"] == [row]
    row["candidate"] = "editor.inspect"
    assert send(prompt)["stages"] == [row]


def test_constrain_only_required_registered_nested_asset_ids():
    from jsonschema import Draft202012Validator
    from tech_connector.services.dcc_compact_planning_service import (
        _document_asset_references, _bind_serialized_asset_ids)
    text = {"type":"string","minLength":1}
    items = {"type":"object","required":["layer_asset_id", "logical_id"],"properties":{
        k:dict(text) for k in ("layer_asset_id","optional_asset_id","logical_id")}}
    contract={"properties":{"layers":{"type":"array","items":items},"asset_id":dict(text)}}
    _document_asset_references(contract)
    assert contract["properties"]["asset_id"] == text
    assert items["properties"]["logical_id"] == items["properties"]["optional_asset_id"] == text
    accepts=Draft202012Validator(items["properties"]["layer_asset_id"]).is_valid
    assert all(accepts(v) for v in ("tc.asset.abc","planned_1.asset_id","planned_14.level_asset_id"))
    assert not any(accepts(v) for v in ("logical_id","label","planned_0.asset_id","skip.planned_1.asset_id"))
    data={"layers":[{"logical_id":"name", "layer_asset_id":"planned_1.asset_id"}]}
    with pytest.raises(ValueError, match="preceding"):
        _bind_serialized_asset_ids(data,contract,[],"tech_connector")


@pytest.mark.parametrize("creator, params, expected", [
    ("item_definition", {}, {"item_id": "Harbor", "max_stack": 1}),
    ("inventory_definition", {}, {"capacity": 20}),
    ("motion_matching_schema", {}, {"sample_rate": 30.0}),
    ("motion_matching_schema", {"sample_rate": 48}, {"sample_rate": 48}),
    ("image_project", {"height": 320}, {"height": 320, "width": 1024}),
])
def test_verify_declared_defaults_without_changing_creation(creator, params, expected):
    from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls
    args = {"host":"tech_connector", "operation":"editor.create_" + creator,
            "params":{"name":"Harbor", **params}}
    calls = _normalise_idempotent_dcc_calls({
        "function_calls":[{"action_type":"execute_dcc", "arguments":args}]})["function_calls"]
    assert len(calls) == 2 and calls[0]["arguments"]["params"] == {"name":"Harbor", **params}
    assert calls[1]["action_type"] == "query_dcc"
    assert {c["path"]: c.get("equals", c.get("approx")) for c in calls[1]["expected_outcomes"]} == {
        "result." + name: value for name, value in expected.items()}


def test_typed_asset_lists_validate_every_id_before_execution(tmp_path):
    from jsonschema import Draft202012Validator
    from tech_connector.services.dcc_compact_planning_service import (
        _document_asset_references, _bind_serialized_asset_ids)
    from tech_connector.services.engine_editor_operation_service import (
        native_editor_argument_findings, editor_operation_registry)
    op = "editor.asset_source_control_status"
    contract = editor_operation_registry(only=op)[op].input_schema
    _document_asset_references(contract)
    accepts = Draft202012Validator(contract).is_valid
    data = {"asset_ids": ["planned_1.asset_id"]}
    assert accepts(data) and not accepts({"asset_ids":["Label"]})
    create = {"action_type":"execute_dcc", "arguments":{"host":"tech_connector",
              "operation":"editor.create_image_project", "params":{"name":"Label"}}}
    references = _bind_serialized_asset_ids(data, contract, [create], "tech_connector")
    assert references == {"asset_ids":[{"from_action":"planned_1","result_path":"asset_id"}]}
    inspect = {"action_type":"query_dcc","arguments":{"host":"tech_connector",
               "operation":op,"params":references}}
    plan = {"function_calls":[create, inspect]}
    assert not native_editor_argument_findings(plan, tmp_path)
    references["asset_ids"].extend(["Label","tc.asset.missing"])
    failures = native_editor_argument_findings(plan, tmp_path)
    assert len(failures) == 2 and all("Unknown native asset ID" in e for e in failures)


def test_empty_workspace_evidence_requires_a_real_empty_directory(tmp_path):
    from tech_connector.services.prompt.prompt_execution_context_service import _project_directory_is_empty
    assert not _project_directory_is_empty(tmp_path / "absent")
    assert _project_directory_is_empty(tmp_path)
    (tmp_path / "Existing").mkdir()
    assert not _project_directory_is_empty(tmp_path)


def test_root_dependency_ids_reject_placeholders_and_respect_known_empty_projects():
    from jsonschema import Draft202012Validator
    from tech_connector.services.dcc_compact_planning_service import (
        _document_asset_references, _empty_native_project)
    import copy
    field = {"anyOf":[{"type":"string","minLength":1},{"type":"object",
        "required":["from_action","result_path"], "properties":{
            "from_action":{"type":"string"},"result_path":{"type":"string"}}}]}
    source = {"type":"object", "required":["world_asset_id"],"properties":{
        "world_asset_id":field,"extra_asset_id":copy.deepcopy(field)}}
    source["properties"]["extra_asset_id"]["anyOf"][0] = {"type":"string","default":""}
    link = {"from_action":"planned_2","result_path":"level_asset_id"}
    for empty in (True, False):
        contract = copy.deepcopy(source)
        _document_asset_references(contract, empty_project=empty)
        accepts = Draft202012Validator(contract).is_valid
        assert accepts({"world_asset_id":link,"extra_asset_id":""})
        assert accepts({"world_asset_id":"tc.asset.abc"}) == (not empty)
        assert not accepts({"world_asset_id":"__pending_id__"})
        assert not accepts({"world_asset_id":link,"extra_asset_id":"asset_display_name"})
    row = {"kind":"dcc_project_context","source":"native_editor_project_directory",
           "value":{"assets":[],"complete":True}}
    assert _empty_native_project({"context_candidates":[row]})
    assert not _empty_native_project({"context_candidates":[row, row]})
    assert not _empty_native_project({"context_candidates":[dict(row,source="model")]})


def test_followup_inspection_gets_a_separate_review_without_dropping_any_words():
    from tech_connector.services.prompt.prompt_plan_verification_service import _request_review_clauses
    source = "Update the curve before export, then reopen the saved file and report its keys."
    fragments = list(_request_review_clauses(source).values())
    assert " ".join(fragments) == source
    assert "reopen" not in fragments[0] and fragments[1].startswith("reopen")


def test_focused_retry_fixes_only_a_linked_read_citation():
    import json
    from tech_connector.services.prompt.prompt_plan_verification_service import verify_prompt_plan_alignment
    from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls
    args = {"host":"tech_connector","operation":"editor.create_image_project",
            "params":{"name":"Clouds","width":750}}
    plan = _normalise_idempotent_dcc_calls({"requires_project_mutation": True, "mutation_requested": True,
        "function_calls":[{"action_type":"execute_dcc","arguments":args}]})
    seen = []
    def answer(system, prompt):
        data = json.loads(prompt)
        seen.append(data)
        cite = "planned_1" if "previous_citations" in data else "planned_2"
        return json.dumps({"clause_coverage": {k: {"status":"covered", "evidence":"width=750",
            "call_ids":[cite if k=="c1" else "planned_2"]} for k in data["request_clauses"]}})
    result = verify_prompt_plan_alignment("Create an image project Clouds with width 750. Check the width.",
        plan, model_query=answer, fallback_model_query=answer, require_clause_evidence=True)
    assert result["matches_request"] and result["rechecked_writer_citations"] == ["c1"]
    assert len(seen) == 2 and list(seen[1]["request_clauses"]) == ["c1"]
    assert seen[0]["candidate_plan"] == seen[1]["candidate_plan"]
    assert result["clause_coverage"]["c1"]["call_ids"] == ["planned_1"]
    assert result["clause_coverage"]["c2"]["call_ids"] == ["planned_2"]
    assert result["execution_verified"] is False


@pytest.mark.parametrize("confirmed", [True, False])
def test_positive_verdict_cannot_hide_a_defect_in_its_evidence(confirmed):
    import json
    from tech_connector.services.prompt.prompt_plan_verification_service import (
        _inconsistent_coverage, verify_prompt_plan_alignment)
    from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls
    assert not _inconsistent_coverage({"c1":{"status":"covered","evidence":"no duplicates present"}})
    args = {"host":"tech_connector", "operation":"editor.create_image_project",
            "params":{"name":"Canvas", "height":90}}
    plan = _normalise_idempotent_dcc_calls({"requires_project_mutation":True, "mutation_requested":True,
        "function_calls":[{"action_type":"execute_dcc","arguments":args}]})
    seen = []
    def answer(system,prompt):
        data = json.loads(prompt)
        seen.append(data)
        evidence = "height=90" if confirmed and len(seen)>1 else "Height wrong: expected 30*3"
        return json.dumps({"clause_coverage":{"c1":{"status":"covered",
            "call_ids":["planned_1"],"evidence":evidence}}})
    result = verify_prompt_plan_alignment("Create Canvas at height 90.", plan,
        model_query=answer, fallback_model_query=answer, require_clause_evidence=True)
    assert len(seen)==2 and seen[0]["candidate_plan"] == seen[1]["candidate_plan"]
    assert seen[1]["previous_review_invalid"]["conflicting_ids"] == ["c1"]
    assert result["matches_request"] is confirmed
    assert not result["execution_verified"]


@pytest.mark.parametrize("confirmed", [True, False])
def test_all_uncited_checked_actions_get_one_fresh_review_and_never_auto_pass(confirmed):
    import json
    from tech_connector.services.prompt.prompt_plan_verification_service import verify_prompt_plan_alignment
    from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls
    args = {"host":"tech_connector", "operation":"editor.create_image_project",
            "params":{"name":"Brush", "height":120}}
    plan = _normalise_idempotent_dcc_calls({"requires_project_mutation":True, "mutation_requested":True,
        "function_calls":[{"action_type":"execute_dcc","arguments":args}]})
    seen = []
    def answer(system, prompt):
        data = json.loads(prompt)
        seen.append(data)
        cited = confirmed and "previous_review_invalid" in data
        return json.dumps({"clause_coverage":{k: {
            "status": "covered" if cited else "missing",
            "evidence":"height=120" if confirmed else "wrong height",
            "call_ids":[f"planned_{i}"] if cited else []
        } for i, k in enumerate(data["request_clauses"], 1)}})
    height = 120 if confirmed else 250
    result = verify_prompt_plan_alignment(f"Create image project Brush with height {height}. Verify its height.",
        plan, model_query=answer, fallback_model_query=answer, require_clause_evidence=True)
    assert len(seen) == 2 and "previous_review_invalid" in seen[1]
    assert seen[0]["candidate_plan"] == seen[1]["candidate_plan"]
    assert seen[0]["request_clauses"] == seen[1]["request_clauses"]
    assert result["matches_request"] is confirmed and result["execution_verified"] is False
    assert result["status"] == ("verified" if confirmed else "mismatch")


@pytest.mark.parametrize("target,known", [("editor.properties",True),("editor.unknown_function_123",False)])
def test_garden_followup_queries_its_registered_api_without_assuming_state(monkeypatch, target, known):
    from tech_connector.services import host_mcp_facade_service as facade
    from tech_connector.services.prompt.prompt_execution_context_service import expand_prompt_context_candidates
    monkeypatch.setattr(facade, "HostMcpFacade", lambda h: pytest.fail(f"Used external provider for {h}"))
    request = {"kind":"dcc_api_resolution", "host":"tech_connector","target":target,
               "query":"Already exists: user_asset_that_was_never_observed"}
    items = expand_prompt_context_candidates([], [request], prompt="read properties",
                                             facts={"host_hint":"tech_connector"})
    response, = [r["value"] for r in items if r["kind"] == "dcc_api_resolution"]
    assert any(stage.get("candidate") == target for stage in response["stages"]) is known
    assert any(r["kind"] == "planning_findings" for r in items) is not known
    assert "user_asset_that_was_never_observed" not in str(items)


def test_small_review_keeps_exact_controller_predicates_and_distinct_branch_effects():
    from tech_connector.services.prompt.prompt_plan_verification_service import _deduplicate_review_packet
    key = "garden:check"
    expected = [{"path":"result.x","approx":0.25,"tolerance":1e-6}]
    rows = [{"action_type":"query_dcc", "arguments":{"host":"garden","operation":"check"},
             "expected_outcomes":expected, "controller_tests":["Read back result.x"],
             "invocation_effect":t*150} for t in "aab"]
    candidate = {"function_calls":rows,"tool_contracts":{key:{}}}
    _deduplicate_review_packet({"candidate_plan":candidate})
    assert all(r["expected_outcomes"] == expected and "controller_tests" not in r for r in rows)
    assert candidate["tool_contracts"][key]["invocation_effect"] == "a"*150
    assert key in rows[0]["invocation_effect"] and rows[2]["invocation_effect"] == "b"*150


def test_incompatible_property_lookup_uses_verified_inspector_before_the_critic(tmp_path):
    from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls
    from tech_connector.services.engine_editor_operation_service import native_editor_argument_findings
    writer = {"action_type":"execute_dcc","arguments":{"host":"tech_connector",
        "operation":"editor.create_image_project","params":{"name":"Shale","width":126}}}
    query = {"action_type":"query_dcc","arguments":{"host":"tech_connector",
        "operation":"editor.get_audio_production_asset","params":{
            "asset_id":{"from_action":"planned_1","result_path":"asset_id"}}}}
    plan = {"function_calls":[writer,query]}
    corrected = _normalise_idempotent_dcc_calls(plan)
    first, read = corrected["function_calls"]
    assert first["arguments"] == writer["arguments"]
    assert read["arguments"]["operation"] == "editor.properties"
    assert read["arguments"]["params"] == query["arguments"]["params"]
    assert any(r.get("approx")==126 for r in read["expected_outcomes"])
    assert corrected["planning_normalization"]["rebound_property_reads"][0]["call"] == 2
    assert not native_editor_argument_findings(corrected,tmp_path)
    assert native_editor_argument_findings(plan,tmp_path)
    # A specifically requested tool, a consumed result or an assertion is
    # a hard commitment; preserve the preflight error for actual replanning.
    for variant, prompt in [
        (plan,"Use editor.get_audio_production_asset."),
        ({"function_calls":[writer,dict(query, expected_outcomes=[{"path":"x","equals":1}])]},""),
        ({"function_calls":[writer,query,{"action_type":"query_dcc","arguments":{
            "host":"tech_connector","operation":"editor.properties","params":{
                "asset_id":{"from_action":"planned_2","result_path":"asset_id"}}}}]},""),
    ]:
        blocked = _normalise_idempotent_dcc_calls(variant, prompt=prompt)
        assert blocked["function_calls"][1]["arguments"] == query["arguments"]
        assert native_editor_argument_findings(blocked,tmp_path)


def test_empty_project_filters_only_provably_incompatible_consumers():
    from tech_connector.services.dcc_compact_planning_service import _deferred_asset_tools
    evidence = {"kind":"dcc_project_context", "source":"native_editor_project_directory",
                "value":{"assets":[],"complete":True}}
    packet = {"context_candidates":[evidence]}
    contracts = {
        "create":{"produces_asset_domain":"images","produces_asset_type":"tc.photo"},
        "read":{"requires_asset_domain":"images"},
        "read_any":{},
        "crop":{"requires_asset_types":["tc.photo","tc.texture"]},
        "play":{"requires_asset_domain":"movies"},
        "encode":{"requires_asset_types":["tc.hdr"]},
        "optional":{"requires_asset_domain":"audio"},
    }
    tools = [{"id":k, "operation":k, "required_arguments":[] if k in ("create","optional")
              else ["asset_id"]} for k in contracts]
    labels = {k:{"invocation_contract":v} for k,v in contracts.items()}
    def deferred():
        return _deferred_asset_tools(packet, tools, labels)
    assert deferred() == {"play","encode"}
    labels["create"]["inspection"] = dict(operation="editor.properties",checks={"size":"size"},
                                           result_params={"asset_id":"asset_id"})
    contracts["read"]["direct_property_reader"] = True
    tools[1].update(read_only=True,argument_contract={"asset_id":{}})
    assert deferred() == {"play","encode","read"}
    assert "read" not in _deferred_asset_tools(packet, tools, labels, ["use read"])
    tools[1]["argument_contract"]["filter"] = {}
    assert deferred() == {"play","encode"}
    packet["raw_prompt"] = "Look for the encode operation"
    assert deferred() == {"play"}
    tools.append({"id":"other","operation":"other"})
    labels["other"] = {"invocation_contract":{"result_fields":["asset_id"]}}
    assert not deferred()
    tools.pop()
    evidence["value"]["complete"] = False
    assert not deferred()
    evidence["value"].update(complete=True,assets=["existing"])
    assert not deferred()
    evidence["value"]["assets"] = []
    evidence["source"] = "conversation"
    assert not deferred()


def test_engine_live_contract_types_prevent_invalid_links_including_indirect_guards(tmp_path):
    from tech_connector.services.engine_editor_operation_service import (
        asset_reference_mismatch, native_editor_argument_findings)
    def graph(kind, op):
        return {"function_calls":[
            {"action_type":"execute_dcc", "arguments":{"host":"tech_connector",
             "operation":"editor.create_asset", "params":{"type_id":kind, "name":"Sample"}}},
            {"action_type":"execute_dcc", "arguments":{"host":"tech_connector","operation":op,
             "params":{"asset_id":{"from_action":"planned_1","result_path":"asset_id"}}}}
        ]}
    for consumer in ("editor.add_physics_profile", "editor.validate_physics"):
        err = asset_reference_mismatch("editor.create_combat_damage_profile",consumer)
        assert "tc.combat_damage_profile" in err and "tc.physics_asset" in err
        assert not asset_reference_mismatch("editor.create_physics_asset",consumer)
        assert not native_editor_argument_findings(graph("tc.physics_asset",consumer),tmp_path)
        assert native_editor_argument_findings(graph("tc.material",consumer),tmp_path)
    assert not asset_reference_mismatch("editor.create_physics_constraint","editor.validate_physics")
    assert asset_reference_mismatch("editor.create_physics_constraint","editor.add_physics_profile")
    assert not asset_reference_mismatch("editor.create_item_definition","editor.properties")


@pytest.mark.parametrize("equation,ok",[
    ("3*30=90", True), ("(2+1) × 30 = 90", True), ("3*30=91",False),
    ("3*31=93",False), ("90=90",False), ("1/0=90",False), ("2**6=64",False),
    ("correct equation",False), ("anything()=90",False), ("3*30+ = 90",False)])
def test_disputed_equation_must_prove_the_value(equation,ok):
    from tech_connector.services.prompt.quantity_review_service import confirms_equation
    assert confirms_equation(equation,90) is ok


@pytest.mark.parametrize("second,accepted",[("3*30=90",True),("3*30=100",False),("fine",False)])
@pytest.mark.parametrize("initial", ["contradicted", "covered"])
def test_disputed_numeric_citation_requires_a_fresh_verified_equation(monkeypatch,second,accepted,initial):
    import json
    from types import SimpleNamespace
    from tech_connector.services import llm_router_service as router
    from tech_connector.services.prompt import plan_completion_service as completion
    from tech_connector.services.prompt import prompt_plan_verification_service as review
    from tech_connector.services.prompt import quantity_review_service as numbers
    from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls
    args = {"host":"tech_connector", "operation":"editor.create_image_project",
            "params":{"name":"Print","width":90}}
    plan = _normalise_idempotent_dcc_calls({"requires_project_mutation":True,
        "function_calls":[{"action_type":"execute_dcc","arguments":args}]})
    seen = []
    def critic(system,user,**kwargs):
        data = json.loads(user)
        seen.append(data["candidate_plan"])
        status, proof = (initial,"Wrong: 3*30 = 90 not 60") if len(seen)==1 else ("covered",second)
        if len(seen) == 2:
            assert "proposed_derivations" in system and "previous_review_invalid" not in data
        return json.dumps({"clause_coverage":{"c1":{"status":status,"call_ids":["planned_1"],"evidence":proof}}})
    monkeypatch.setattr(numbers,"compare_quantities",lambda *args:[
        dict(agrees=True, expression="3*30", field="planned_1.width",
             clause="c1", target="Print", proposed=90, predicted=90)])
    monkeypatch.setattr(review,"_default_model_query",critic)
    monkeypatch.setattr(router,"current_llm_provider_route",
                        lambda: SimpleNamespace(provider="llamacpp",model="local",cloud_active=False))
    token = completion._rejected_packets.set(set())
    try:
        result = review.verify_prompt_plan_alignment("Create Print at three times 30 pixels wide.",
            plan,require_clause_evidence=True)
        assert len(seen) == 2 and seen[0] == seen[1]
        assert result["matches_request"] is accepted
        if initial == "contradicted" and not accepted:
            assert result["status"] == "mismatch"
            assert len(completion._rejected_packets.get()) == 1
        assert not result["execution_verified"]
    finally:
        completion._rejected_packets.reset(token)


@pytest.mark.parametrize("with_retry_cache", [True, False])
def test_quantity_preflight_rejects_early_but_full_critic_still_reviews_repair(monkeypatch, with_retry_cache):
    import json
    from types import SimpleNamespace
    from tech_connector.services import llm_router_service as router
    from tech_connector.services.prompt import plan_completion_service as completion
    from tech_connector.services.prompt import prompt_plan_verification_service as review
    from tech_connector.services.prompt import quantity_review_service as numbers
    from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls
    args = {"host":"tech_connector", "operation":"editor.create_image_project",
            "params":{"name":"Brush","width":93}}
    plan = _normalise_idempotent_dcc_calls({"requires_project_mutation":True,
        "function_calls":[{"action_type":"execute_dcc","arguments":args}]})
    order = []
    def derive(clauses, compact, route, limit):
        width = compact["function_calls"][0]["arguments"]["params"]["width"]
        order.append(("derive",width))
        return [dict(agrees=width == 90, expression="3*30", field="planned_1.width",
                     clause="c1", target="Brush", proposed=width, predicted=90)]
    def critic(system, user, **kwargs):
        data = json.loads(user)
        order.append(("full",data["candidate_plan"]["function_calls"][0]["arguments"]["params"]["width"]))
        return json.dumps({"clause_coverage":{k:{"status":"missing", "call_ids":[],
            "evidence":"missing color setting"} for k in data["request_clauses"]}})
    monkeypatch.setattr(numbers,"compare_quantities",derive)
    monkeypatch.setattr(review,"_default_model_query",critic)
    monkeypatch.setattr(router,"current_llm_provider_route",
                        lambda: SimpleNamespace(provider="llamacpp",model="local",cloud_active=False))
    def verify(plan):
        return review.verify_prompt_plan_alignment("Create Brush in red at three times 30 pixels wide.",
            plan,require_clause_evidence=True)
    token = completion._rejected_packets.set(set() if with_retry_cache else None)
    try:
        first = verify(plan)
        assert first["status"] == "mismatch" and first["covered"] == []
        assert completion.diagnose_stall(plan,first)["cause"] == "conflicting_steps"
        assert order == [("derive",93)]
        repaired = numbers.numerical_revision(plan,first)
        assert repaired is not None
        second = verify(_normalise_idempotent_dcc_calls(repaired))
        assert order == [("derive",93),("derive",90),("full",90)]
        assert second["status"] == "mismatch" and second["missing"]
        assert not first["execution_verified"] and not second["matches_request"]
    finally:
        completion._rejected_packets.reset(token)


def test_numeric_review_can_dispute_an_omitted_declared_default_but_not_unknown_fields():
    from tech_connector.services.prompt.quantity_review_service import _fields, numerical_revision
    from tech_connector.services.prompt.prompt_plan_verification_service import invocation_digest
    from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls
    args = {"host":"tech_connector", "operation":"editor.create_image_project", "params":{"name":"Canvas"}}
    plan = _normalise_idempotent_dcc_calls({"function_calls":[{"action_type":"execute_dcc","arguments":args}]})
    calls = plan["function_calls"]
    fields = _fields([{**calls[0],"call_id":"planned_1"}])
    assert ("Canvas","planned_1.height",1024) in fields.values()
    discrepancy = {"agrees":False, "expression":"256*2", "field":"planned_1.height",
                   "proposed":1024,"predicted":512}
    evidence = {"reviewed_invocations_sha256":invocation_digest(calls), "status":"mismatch",
                "distorted":[{}], "independent_quantity_checks":[discrepancy]}
    update = numerical_revision(plan,evidence)
    assert update["function_calls"][0]["arguments"]["params"] == {"name":"Canvas","height":512}
    assert "height" not in calls[0]["arguments"]["params"]
    checked = _normalise_idempotent_dcc_calls(update)["function_calls"][1]
    assert any(c["path"]=="result.height" and c["approx"]==512 for c in checked["expected_outcomes"])
    discrepancy["field"] = "planned_1.unregistered"
    assert numerical_revision(plan,evidence) is None


def test_compound_cardinals_do_not_leak_a_partial_magnitude():
    from tech_connector.services.prompt.quantity_review_service import _quantity_mentions
    assert _quantity_mentions({
        "a": "One hundred pixels and two hundred and forty-five metres.",
        "b": "A thousand frames, thirteen thousand six hundred samples.",
        "c": "The first one's label is file_one. Use four million bytes.",
    }) == {"a":[["One hundred pixels",100], ["two hundred and forty-five metres",245]],
           "b":[["A thousand frames",1000], ["thirteen thousand six hundred samples",13600]]}


@pytest.mark.parametrize("evidence,reject", [
    ("offset Y=17 should be 0", True), ("depth is -5.5, expected -2.5", True),
    ("Scale: 1.5 (should be 1.5)", False), ("count was 0 but must be 9", True),
    ("size should be 8", False), ("two objects at X=4.0 expected 4", False),
    ("height=70 should be 7*10", False),
])
def test_review_does_not_accept_a_covered_value_contradiction(evidence, reject):
    from tech_connector.services.prompt.prompt_plan_verification_service import _inconsistent_coverage
    rows = {"c1":{"status":"covered", "evidence":evidence}}
    assert _inconsistent_coverage(rows) == (["c1"] if reject else [])


def test_partial_arithmetic_cannot_correct_an_existing_value():
    from types import SimpleNamespace
    from tech_connector.services.prompt import quantity_review_service as numbers
    fields = {"n0": ("A", "planned_1.length", 70)}
    # Valid Python if evaluated, but the last operand was cut short.
    expr = "0" + "+120-120"*9 + "+120-12"
    assert len(expr) == 80
    row = dict(clause="c1", field="n0", expression=expr)
    with pytest.raises(ArithmeticError):
        numbers._evaluate_rows([row], {"c1":"Length."}, fields)
    seen = []
    def propose(route, packet, limit):
        seen.append(packet)
        assert "70" not in str(packet["fields"])
        return [row if len(seen)==1 else dict(row,expression="7*10")]
    plan = {"function_calls":[dict(call_id="planned_1",action_type="execute_dcc",
                                  arguments={"operation":"size", "params":{"length":70}})]}
    check, = numbers.compare_quantities({"c1":"Length is seven times 10."}, plan,
        SimpleNamespace(provider="llamacpp",model="test",cloud_active=False),4096,propose=propose)
    assert len(seen)==2 and check["agrees"] and check["predicted"]==70


def test_large_quantity_checks_bind_every_address_and_keep_writer_values_hidden(monkeypatch):
    import json
    from types import SimpleNamespace
    from tech_connector.services import llm_router_service as router
    from tech_connector.services.prompt import quantity_review_service as numbers
    inputs = {f"n{i}":[f"Take{i}",f"p{i}.gain"] for i in range(31)}
    seen = []
    def calculate(**kwargs):
        data = json.loads(kwargs["prompt"])
        assert data["related_fields"] == inputs and data["request_clauses"] == {"c1":"Use five times 8."}
        assert "9999" not in kwargs["prompt"]
        assert len(data["fields"]) <= numbers._REVIEW_WIDTH
        assert set(data["fields"]) == set(kwargs["response_format"]["required"])
        seen.extend(data["fields"].values())
        return json.dumps({name: "c1:5*8" for name in kwargs["response_format"]["required"]})
    monkeypatch.setattr(router, "generate_llm_response", calculate)
    plan = {"function_calls":[dict(action_type="execute_dcc", call_id=f"p{i}",
        arguments={"operation":"mix", "params":{"name":f"Take{i}", "gain":9999}}) for i in range(31)]}
    checks = numbers.compare_quantities({"c1":"Use five times 8."},plan,
        SimpleNamespace(provider="llamacpp",model="test",cloud_active=False),8192)
    assert seen == list(inputs.values())
    assert len(checks)==31 and all(c["predicted"] == 40 and not c["agrees"] for c in checks)


def test_quantity_mentions_keep_subjects_and_distinct_occurrences():
    from tech_connector.services.prompt.quantity_review_service import _quantity_mentions
    assert _quantity_mentions({"a":"Use six lamps, six stands and twenty-three cables.",
                              "b":"Tile_two has zero columns.", "c":"Asset one_way"}) == {
        "a":[["six lamps",6],["six stands",6],["twenty-three cables",23]],
        "b":[["zero columns",0]]}


def test_numeric_links_calculate_before_comparison_without_using_writer_values():
    from tech_connector.services.prompt import quantity_review_service as numbers
    rows = [{"clause":"c1","field":key,"expression":expr}
            for key,expr in [("n0","3*n2+n1"),("n1","16"),("n2","n1+4")]]
    clauses = {"c1":"Allow three padded tiles and one plain tile."}
    fields = {k:("Tiles","planned_1."+k,11111) for k in ("n0","n1","n2")}
    actual = numbers._evaluate_rows(numbers._resolve_expressions(rows),clauses,fields)
    assert [c["predicted"] for c in actual] == [76,16,20]
    assert all(not c["agrees"] for c in actual)
    assert rows[0]["expression"] == "3*n2+n1"
    for bad in ("n2", "n0*2", "n123", "n1n2", "n1+foo"):
        with pytest.raises(ValueError):
            numbers._resolve_expressions([*rows[:2],dict(rows[2],expression=bad)])


@pytest.mark.parametrize("single_field", [True,False])
def test_targets_and_properties_are_distinct_operands_in_numeric_review(monkeypatch,single_field):
    import json
    from types import SimpleNamespace
    from tech_connector.services import llm_router_service as router
    from tech_connector.services.prompt import quantity_review_service as numbers
    fields = {"n0":["Amber","planned_1.width"],"n1":["Teal","planned_2.width"]}
    if not single_field:
        fields["n2"] = ["Amber","planned_1.height"]
    def generate(**kw):
        keys = json.loads(kw["prompt"])["fields"]
        if single_field:
            assert list(keys) == ["Amber","Teal"]
            return '{"Amber":"c1:60","Teal":"c1:Amber/3"}'
        assert list(keys) == ["Amber_width","Teal_width","Amber_height"]
        return '{"Amber_width":"c1:60","Teal_width":"c1:Amber_width/3","Amber_height":null}'
    monkeypatch.setattr(router,"generate_llm_response",generate)
    clauses = {"c1":"Teal is one third the width of Amber, which is 60 pixels wide."}
    rows = numbers._propose(SimpleNamespace(model="local"),{"request_clauses":clauses,"fields":fields},4096)
    source = "Amber" if single_field else "Amber_width"
    dest = "Teal" if single_field else "Teal_width"
    assert rows == [{"clause":"c1","field":"n0","expression":"60","symbol":source,"formula":"60"},
                    {"clause":"c1","field":"n1","expression":"(60)/3","symbol":dest,"formula":source+"/3"}]
    checks = numbers._evaluate_rows(rows, clauses, {k:(*v,999) for k,v in fields.items()})
    assert checks[1]["predicted"] == 20 and checks[1]["formula"] == source + "/3"
    assert checks[1]["expression"] == "(60)/3" and not checks[1]["agrees"]


def test_numeric_grammar_rejects_invented_operands_across_turns(monkeypatch):
    import json
    from types import SimpleNamespace
    from jsonschema import ValidationError, validate
    from tech_connector.services import llm_router_service as router
    from tech_connector.services.prompt import quantity_review_service as numbers
    def generate(**kw):
        payload = json.loads(kw["prompt"])
        assert payload["number_words_in_request"] == {
            "earlier user 1":[["four ticks",4]], "c1":[["two more",2]]}
        reply = {"Lead":"c1:4","Tail":"c1:Lead+2"}
        validate(reply,kw["response_format"])
        with pytest.raises(ValidationError):
            validate(dict(reply,Tail="c1:Lead+c1.two_more"),kw["response_format"])
        return json.dumps(reply)
    monkeypatch.setattr(router,"generate_llm_response",generate)
    rows = numbers._propose(SimpleNamespace(model="local"), {
        "fields":{"n0":["Lead","planned_1.time"],"n1":["Tail","planned_2.time"]},
        "earlier_user_details":["Set Lead to four ticks."],
        "request_clauses":{"c1":"Set Tail to two more ticks than Lead."}},4096)
    assert rows[-1]["expression"] == "(4)+2"


def test_first_turn_derivations_are_blind_and_literal_edits_stay_on_short_path(monkeypatch):
    from types import SimpleNamespace
    import json
    from jsonschema import validate
    from tech_connector.services import llm_router_service as router
    from tech_connector.services.prompt import quantity_review_service as numbers
    route = SimpleNamespace(provider="llamacpp", model="local",cloud_active=False)
    params = {"name":"Screen", "width":12345}
    plan = {"function_calls":[{"action_type":"execute_dcc","call_id":"planned_1",
             "arguments":{"host":"unreal","operation":"test.panel","params":params}}]}
    seen = []
    def generate(**kw):
        seen.append(kw)
        assert "12345" not in kw["prompt"] and not kw["allow_cloud_fallback"]
        assert json.loads(kw["prompt"])["fields"] == {"n0":["Screen","planned_1.width"]}
        response = {"n0":"c1:38*4"}
        validate(response,kw["response_format"])
        return json.dumps(response)
    monkeypatch.setattr(router,"generate_llm_response",generate)
    clauses = {"c1":"Make Screen four times the width of a 38 pixel tile."}
    check, = numbers.compare_quantities(clauses,plan,route,4096)
    assert not check["agrees"] and check["predicted"]==152
    params["width"] = 38
    assert numbers.compare_quantities({"c1":"Use width 38."},plan,route,4096) == []
    assert len(seen) == 1


@pytest.mark.parametrize("response",['{}','{"n0":"c1:2","n0":"c1:3"}',
                                    '{"n0":"c2:8"}','{"n0":"c1:unknown()"}','{"n0":3}'])
def test_short_numeric_transport_rejects_duplicate_or_invalid_destinations(monkeypatch,response):
    from types import SimpleNamespace
    from tech_connector.services import llm_router_service as router
    from tech_connector.services.prompt import quantity_review_service as numbers
    monkeypatch.setattr(router,"generate_llm_response",lambda **kw: response)
    with pytest.raises(ValueError):
        numbers._propose(SimpleNamespace(model="local"),
            {"fields":{"n0":["pane","planned_1.width"]},"request_clauses":{"c1":"Use a third."}},4096)


@pytest.mark.parametrize("resolution", ["valid", "missing", "ambiguous", "different_field"])
def test_conflicting_quantities_reask_only_blind_final_field(resolution):
    from types import SimpleNamespace
    from tech_connector.services.prompt import quantity_review_service as numbers
    route = SimpleNamespace(provider="llamacpp", model="test", cloud_active=False)
    clauses = {"a":"Use the earlier canvas.", "b":"Add a border of 7 on both sides."}
    plan = {"context_evidence":[{"development_context":{"prior_turns_unverified":[
        {"role":"user","content":"Prepare a 200 wide canvas."}]}}],
        "function_calls":[{"action_type":"execute_dcc","call_id":"planned_1","arguments":{
            "operation":"test.canvas","params":{"width":98765,"height":87654}}}]}
    final = {"clause":"b","field":"n0","expression":"200+2*7"}
    seen = []
    def calculate(route, packet, limit):
        seen.append(packet)
        if len(seen)==1:
            return [final,{"clause":"a","field":"n0","expression":"200"}]
        assert list(packet["fields"]) == ["n0"] and packet["request_clauses"] == clauses
        assert all(text not in str(packet) for text in ("98765","87654","200+2*7"))
        return {"valid":[final],"missing":[],"ambiguous":[final,final],
                "different_field":[dict(final,field="n1")]}[resolution]
    def verify():
        return numbers.compare_quantities(clauses,plan,route,4096,propose=calculate)
    token = numbers._review_cache.set({})
    try:
        if resolution == "valid":
            check, = verify()
            assert not check["agrees"] and check["predicted"] == 214
            plan["function_calls"][0]["arguments"]["params"]["width"] = 214
            assert verify()[0]["agrees"]
        else:
            with pytest.raises(ValueError):
                verify()
            assert not numbers._review_cache.get()
        assert len(seen) == 2
    finally:
        numbers._review_cache.reset(token)


@pytest.mark.parametrize("retry", ["9", "9+", None])
def test_malformed_sibling_does_not_erase_valid_calculation_or_pass_unchecked(retry):
    from types import SimpleNamespace
    from tech_connector.services.prompt import quantity_review_service as numbers
    route = SimpleNamespace(provider="llamacpp", model="test", cloud_active=False)
    clauses = {"a":"Make a strip three panels wide at 15 each.", "b":"Use height 9."}
    plan = {"function_calls":[{"action_type":"execute_dcc","call_id":"planned_1","arguments":{
        "operation":"test.strip","params":{"width":46, "height":9}}}]}
    packets = []
    def propose(route, packet, limit):
        packets.append(packet)
        if len(packets) == 1:
            return [{"clause":"b","field":"n1","expression":"9+"},
                    {"clause":"a","field":"n0","expression":"3*15"}]
        assert list(packet["fields"]) == ["n1"] and packet["request_clauses"] == clauses
        assert "46" not in str(packet) and "3*15" not in str(packet)
        return [] if retry is None else [{"clause":"b","field":"n1","expression":retry}]
    token = numbers._review_cache.set({})
    try:
        if retry == "9":
            width, height = numbers.compare_quantities(clauses, plan, route, 4096, propose=propose)
            assert width["predicted"] == 45 and not width["agrees"]
            assert height["predicted"] == 9 and height["agrees"]
        else:
            with pytest.raises((ValueError, SyntaxError)):
                numbers.compare_quantities(clauses, plan, route, 4096, propose=propose)
            assert not numbers._review_cache.get()
        assert len(packets) == 2
    finally:
        numbers._review_cache.reset(token)
