"""Controller regressions. No model, project, bridge or saved benchmark is required."""
import pytest

from tech_connector.services.prompt import prompt_execution_context_service as planner
from tech_connector.services.prompt.plan_completion_service import complete_reviewed_plan
from tech_connector.services.prompt import prompt_plan_verification_service as verifier


def verdict(manifest, present):
    missing = [{"request_fragment": value, "reason": "no matching action"}
               for key, value in manifest.items() if key not in present]
    return {"status": "mismatch" if missing else "verified", "matches_request": not missing,
            "missing": missing, "reviewed_request_clauses": manifest,
            "clause_coverage": {key: {"status": "covered" if key in present else "missing"}
                                for key in manifest}}


def test_shared_request_facts_isolate_rewrites_and_expire_between_requests(monkeypatch):
    from tech_connector.services.prompt import request_evidence as evidence
    from tech_connector.services.prompt.planning_budget import planning_budget
    from tech_connector.services.prompt.planning_window_service import request_focuses
    seen = []
    original = evidence._source_units
    def traced(text):
        seen.append(text)
        yield from original(text)
    monkeypatch.setattr(evidence, "_source_units", traced)
    prompt = "Create a panel. Keep the source unchanged."
    with planning_budget(10):
        assert request_focuses(prompt)
        clauses = verifier._request_review_clauses(prompt)
        clauses.clear()
        assert verifier._request_review_clauses(prompt)
        assert seen.count(prompt) == 1
        assert evidence.request_clauses("Read the panel.") != evidence.request_clauses(prompt)
    with planning_budget(10):
        assert evidence.request_clauses(prompt)
        assert seen.count(prompt) == 2


def test_retains_progress_until_every_requirement_is_verified():
    clauses = {str(i): f"Observe layer {i}" for i in range(13)}
    seen = []

    def repair(current, feedback):
        seen.append(feedback["repair_strategy"])
        if len(seen) == 2:
            return {"steps": ["8", "9"]}  # Drops earlier steps.
        if len(seen) == 3:
            return current
        return {"steps": current["steps"] + list(feedback["repair_focus"])}

    initial = {"steps": ["0"]}
    best, result = complete_reviewed_plan(initial, lambda p: verdict(clauses, p["steps"]), repair)
    assert result["matches_request"] and result["execution_verified"] is False
    assert not result["plan_completion"]["unresolved_clause_ids"]
    assert seen[1:4] == ["fill_gaps", "isolate_requirement", "rebuild_dependencies"]
    assert set(best["steps"]) == set(clauses) and len(best["steps"]) == len(clauses)
    assert initial["steps"] == ["0"]
    assert result["plan_completion"]["attempts"][1]["lost"]


def test_different_wording_does_not_spend_three_retries_on_identical_queries():
    reviews = []
    def plan(*names, reason="Read"):
        return {"function_calls":[{"action_type":"query_dcc","arguments":{"operation":name},
                                   "reason":reason} for name in names]}
    def check(proposal):
        names = [row["arguments"]["operation"] for row in proposal["function_calls"]]
        reviews.append(names)
        return verdict({"a":"Observe source","b":"Observe destination"}, names)
    _, review = complete_reviewed_plan(plan("a"), check,
            lambda *_:plan("a", reason="Observe again"), recover=lambda *_:plan("a","b"))
    assert reviews == [["a"], ["a","b"]]
    assert review["matches_request"]
    assert [step["strategy"] for step in review["plan_completion"]["attempts"]] == [
        "fill_gaps", "rediscover_contracts"]


def test_reject_false_completion_and_keep_checkpoint_when_blocked():
    clauses = {"a":"Capture the baseline", "b":"Compare with the baseline"}

    def verify(plan):
        if plan["steps"] == ["a"]:
            return verdict(clauses, ["a"])
        if plan["steps"] == ["rewrite"]:
            return verdict({"a":"Capture the baseline"}, ["a"])
        return {**verdict(clauses, ["a"]), "matches_request": True, "status":"verified"}

    edits = iter([{"steps":["rewrite"]}, {"steps":["partial"]}, {"planning_failure":"Service offline"}])
    original = {"steps":["a"]}
    best, result = complete_reviewed_plan(original, verify, lambda *_: next(edits))
    assert best is original
    assert not result["matches_request"]
    assert result["plan_completion"]["unresolved_clause_ids"] == ["b"]
    assert "Service offline" in result["reason"]
    assert verifier.planning_block_reason({**best, "request_plan_verification":result})


def test_deterministic_preflight_rejection_can_enter_verified_review():
    def check(plan):
        if not plan["steps"]:
            return {"status":"mismatch", "matches_request":False, "missing":[{"reason":"missing value"}]}
        return verdict({"c1":"Set attribute"}, ["c1"])
    best, review = complete_reviewed_plan({"steps":[]}, check, lambda *_: {"steps":["set"]})
    assert review["matches_request"]
    assert best["steps"] == ["set"]


def test_long_outline_repaired_in_groups_without_granting_execution(monkeypatch):
    clauses = {f"c{i}": f"Inspect channel {i}" for i in range(20)}
    def generate(system, packet, **kwargs):
        assert len(packet["repair_focus"]) <= 3
        additions = {key:{"objective":text, "success_condition":"Observed channel recorded"}
                     for key,text in packet["repair_focus"].items()}
        return next(iter(additions.values())) if len(additions)==1 else additions
    monkeypatch.setattr(planner, "_model_json", generate)
    plan = {"steps":[{"step_id":"start", "objective":clauses["c0"]}]}

    def check(proposal):
        present = {r["objective"] for r in proposal["steps"]}
        return verdict(clauses, {k for k,v in clauses.items() if v in present})
    best, result = planner._complete_prompt_plan(plan, check, "Review channel coverage", {}, {}, {},
                                                 {}, [], {}, outline=True)
    assert result["matches_request"] and len(result["plan_completion"]["attempts"]) == 7
    assert not best["function_calls"] and not best["execution_requested"]
    assert not verifier.plan_review_structure_blocker(best)


@pytest.mark.parametrize("host", ["unreal", "tech_connector", "maya", "blender", "houdini"])
def test_development_repairs_use_same_planner_and_discard_rejected_evidence(monkeypatch,host):
    clauses = {"A":"Inspect target", "B":"Edit target", "C":"Measure result"}
    def candidate(names):
        return {"host":host, "model_role":"plan",
                "function_calls":[{"id":n} for n in names]}
    answers = iter(["B", "AB", "ABC"])
    calls = []
    def propose(prompt, intent, contract, formulation, candidates, refs, facts, *, repair_context):
        assert prompt == "Edit and measure"
        assert intent["host"] == host
        assert facts["application_selection"]["port"] == 4545
        calls.append((list(candidates),repair_context["verification_failure"]))
        name = next(answers)
        return candidate(name), [name]
    def check(prompt, packet, **kwargs):
        assert kwargs["require_clause_evidence"]
        return verdict(clauses, [call["id"] for call in packet["function_calls"]])
    monkeypatch.setattr(planner, "plan_prompt_with_context", propose)
    monkeypatch.setattr(verifier, "verify_prompt_plan_alignment", check)
    evidence = ["A"]
    result = planner.review_development_plan("Edit and measure", candidate("A"), {"host":host},
        evidence, {"settings":{}, "application_selection":{"port":4545}})
    assert result["request_plan_verification"]["matches_request"]
    assert [r[0] for r in calls] == [["A"], ["A"], ["AB"]]
    assert calls[1][1]["previous_rejection"] and evidence == ["ABC"]


def test_cancellation_never_dispatches():
    plan = {"steps":["first"]}
    best, result = complete_reviewed_plan(plan, lambda _: verdict({"b":"verify"}, []),
        lambda *_: pytest.fail("Should not attempt a repair"), cancelled=lambda: True)
    assert best is plan and not result["matches_request"] and "cancelled" in result["reason"]


def test_observing_something_else_is_not_proof_of_a_specific_test():
    import json
    def optimistic(system, wire):
        return json.dumps({"clause_coverage":{"c1":{"status":"covered","step_ids":["step_1"],
                                                    "evidence":"Confirms the result"}}})
    review = verifier.verify_prompt_plan_alignment(
        "Verify the restored exposure on the render camera.",
        {"operation_plan":{"steps":["Inspect the environment. Confirm the result in the scene."]}},
        require_clause_evidence=True, model_query=optimistic)
    assert not review["matches_request"] and review["status"] == "mismatch"


def test_planner_continues_past_two_rounds_on_real_contract_progress(monkeypatch, tmp_path):
    requirements = [{"host":"tech_connector","operation":"editor.create_asset",
                     "params":{"name":name,"type_id":"tc.material"}}
                    for name in ("Sand","Water","Snow","Clay","Grass")]
    monkeypatch.setattr(planner, "_required_named_creations", lambda _: requirements)
    rounds = []
    def propose(packet):
        rounds.append(len(rounds)+1)
        return {"primary_route":"action_graph","interpreted_request":"Build a surface collection",
                "host":"tech_connector", "mutation_requested":True, "execution_requested":True,
                "steps":[{"step_id":"s1","objective":"Create the requested assets"}],
                "function_calls":[{"action_type":"execute_dcc","arguments":args,"reason":"Author surface"}
                                  for args in requirements[:len(rounds)]]}
    monkeypatch.setattr(planner, "_cached_planning_model_json", propose)
    plan, _ = planner.plan_prompt_with_context("Build a surface collection",
        {"host":"tech_connector","primary_route":"dcc_execute","mutation_requested":True,
         "live_host_execution_requested":True}, {}, {}, [], {}, {"settings":{}, "project_root":str(tmp_path)})
    assert [r["missing_actions"] for r in plan["preflight_history"]] == [4,3,2,1,0]
    assert len(plan["function_calls"]) == 5 and not plan.get("planning_failure"), plan


@pytest.mark.parametrize("asset,field,value", [("curve","degree",4),("material","metalness",0.6)])
def test_asset_property_binding_and_observation(tmp_path, asset, field, value):
    from tech_connector.services.engine_editor_operation_service import (
        authored_property_candidate, named_creation_requirements, native_editor_argument_findings)
    from tech_connector.services.dcc_compact_planning_service import _compact_argument_contract
    request = f"Create a {asset} named TestSurface with {field} {value}."
    candidate = authored_property_candidate(request)
    schema = candidate["input_schema"]["properties"]["properties"]
    assert field in _compact_argument_contract(schema)["properties"]
    required, = named_creation_requirements(request)
    assert required["operation"] == candidate["key"]
    assert required["params"] == {"type_id":"tc." + asset, "name":"TestSurface"}
    call = {"action_type":"execute_dcc","arguments":{
        **required,"params":{**required["params"],"properties":{field:value}}}}
    plan = planner._normalise_idempotent_dcc_calls({"function_calls":[call]}, prompt=request)
    create, read = plan["function_calls"]
    assert read["arguments"]["params"]["asset_id"] == {"from_action":"planned_1","result_path":"asset_id"}
    assert read["expected_outcomes"][0]["path"] == "result." + field
    assert read["expected_outcomes"][0]["approx"] == value
    assert native_editor_argument_findings({"function_calls":[create,create]},tmp_path)


def test_shared_citation_cannot_put_new_work_before_its_input(monkeypatch):
    plan = {"steps":[{"step_id":"start","objective":"Capture a baseline."}]}
    review = verdict({"c1":"Capture input","c2":"Transform data","c3":"Keep input"}, ["c1","c3"])
    for key in ("c1","c3"):
        review["clause_coverage"][key]["step_ids"] = ["step_1"]
    review["repair_focus"] = {"c2":"Transform data"}
    monkeypatch.setattr(planner, "_model_json", lambda *a, **kw: {
        "objective":"Transform the copy.", "success_condition":"Compare to the baseline."})
    fixed = planner._repair_review_steps("Transform data",plan,review,{})
    assert [r["objective"] for r in fixed["steps"]] == ["Capture a baseline.", "Transform the copy."]
    assert fixed["steps"][1]["depends_on"] == ["step_1"]


def test_one_bad_addition_does_not_discard_siblings_and_retry_replaces_it(monkeypatch):
    plan = {"steps":[{"step_id":"start","objective":"Capture the input."}]}
    clauses = {"c1":"Capture input","c2":"Analyze","c3":"Measure"}
    review = verdict(clauses, ["c1"])
    review["repair_focus"] = {k:clauses[k] for k in ("c2","c3")}
    proposals = iter([
        {"c2":{"objective":"Analyze the input.", "success_condition":"Record the analysis."},
         "c3":{"objective":"Call FakeApi()", "success_condition":"Measurements exist."}},
        {"objective":"Analyze input and output.", "success_condition":"Compare the values."}])
    monkeypatch.setattr(planner, "_model_json", lambda *a, **kw: next(proposals))
    first = planner._repair_review_steps("Review",plan,review,{})
    assert len(first["steps"]) == 2 and first["steps"][1]["repair_clause_id"] == "c2"
    review["repair_focus"] = {"c2":clauses["c2"]}
    second = planner._repair_review_steps("Review",first,review,{})
    assert len(second["steps"]) == 2 and second["steps"][1]["objective"] == "Analyze input and output."


def test_range_count_is_grounded_and_ambiguous_ranges_are_not_guessed():
    from tech_connector.services.prompt.plan_completion_service import numeric_evidence
    numbers, rows = numeric_evidence({"c":"Inspect every three units from 4 through 25."})
    assert rows[0]["inclusive_count"] == 8 and "8" in numbers
    assert not numeric_evidence({"c":"Inspect every three units from 4 through 26."})[1]


def test_recovery_after_stall_rotates_groups_and_preserves_progress():
    clauses = {str(i):f"Measure property {i}" for i in range(6)}
    seen = []

    def alternative(current, feedback):
        assert feedback["diagnosis"]["cause"] == "invalid_response"
        focus = list(feedback["repair_focus"])
        seen.append(focus)
        if len(seen) == 1:
            return current
        return {"steps": current["steps"] + focus}

    best, review = complete_reviewed_plan({"steps":[]}, lambda p:verdict(clauses, p["steps"]),
        lambda *_:{"planning_failure":"Invalid JSON"}, recover=alternative)
    assert seen == [["0","1","2"], ["3","4","5"], ["0","1","2"]]
    assert set(best["steps"]) == set(clauses)
    assert review["matches_request"] and not review["execution_verified"]


def test_recovery_respects_authority_and_does_not_spin():
    for error, expected in [("approval required", 0), ("Malformed JSON", 1)]:
        retries = []
        _,review = complete_reviewed_plan({"steps":[]}, lambda _:verdict({"a":"read selection"}, []),
            lambda *_:{"planning_failure":error}, recover=lambda *args: retries.append(args))
        assert not review["matches_request"]
        assert len(retries) == expected
        assert review["plan_completion"]["unresolved_clause_ids"] == ["a"]


@pytest.mark.parametrize("error,cause", [
    ("Model timed out", "inference_timeout"),
    ("Context window overflow", "context_overflow"),
    ("No active session", "missing_host_evidence"),
    ("Malformed JSON", "invalid_response"),
])
def test_executable_repair_focuses_without_widening_tools(monkeypatch, error, cause):
    from tech_connector.services import universal_dcc_api_service as registry
    manifest = {"a":"Read baseline", "b":"Apply settings", "c":"Verify changes"}
    seen = []
    original = {"host":"unreal", "function_calls":[{"id":"a"}]}

    def verify(candidate):
        result = verdict(manifest, [c["id"] for c in candidate["function_calls"]])
        result["clause_coverage"]["a"]["call_ids"] = ["planned_1"]
        return result

    def propose(*args, repair_context):
        feedback = repair_context["verification_failure"]
        seen.append(feedback["diagnosis"]["cause"])
        if len(seen) == 1:
            return {"planning_failure":error}, []
        assert feedback["repair_strategy"] == "isolate_requirement"
        assert feedback["repair_focus"] == {"b":"Apply settings"}
        assert feedback["preserve"] == {"a":["planned_1"]}
        assert args[0] == "Keep all requirements"
        return {"planning_failure":error}, []

    monkeypatch.setattr(registry, "resolve_universal_api_request",
                        lambda *a, **kw: pytest.fail("wrong recovery"))
    monkeypatch.setattr(planner, "plan_prompt_with_context", propose)
    best, result = planner._complete_prompt_plan(original, verify, "Keep all requirements",
                                                 {"host":"unreal"}, {}, {}, {}, [], {})
    assert seen == ["unresolved_requirements", cause]
    assert best == original and not result["execution_verified"] and not result["matches_request"]
    assert result["plan_completion"]["unresolved_clause_ids"] == ["b", "c"]


def test_focused_recovery_must_reverify_the_entire_request():
    manifest = {"a": "Read baseline", "b": "Apply settings", "c": "Verify changes"}
    checked = []

    def verify(candidate):
        present = [c["id"] for c in candidate["function_calls"]]
        checked.append(present)
        return verdict(manifest, present)

    def repair(current, feedback):
        if feedback["repair_strategy"] == "fill_gaps":
            raise TimeoutError("Model timed out")
        focus = list(feedback["repair_focus"])
        assert len(focus) == 1 and feedback["diagnosis"]["cause"] == "inference_timeout"
        current["function_calls"].append({"id": focus[0]})
        return current

    _, reviewed = complete_reviewed_plan({"function_calls":[{"id":"a"}]}, verify, repair,
        recover=lambda *_: pytest.fail("timeout should not trigger a new tool search"))
    assert checked == [["a"], ["a", "b"], ["a", "b", "c"]]
    assert reviewed["matches_request"] and reviewed["execution_verified"] is False


def test_rediscovery_carries_verified_calls_without_old_rejections(monkeypatch):
    from tech_connector.services import universal_dcc_api_service as registry
    seen = []
    def resolve(host, fragment, **kwargs):
        seen.append((host, fragment))
        return {"stages":[{"request":fragment}]}

    def propose(prompt, intent, contract, formulation, candidates, refs, facts, *, repair_context):
        feedback = repair_context["verification_failure"]
        if feedback["repair_strategy"] != "rediscover_contracts":
            return {"planning_failure":"unknown operation"}, []
        assert feedback["diagnosis"]["cause"] == "capability_gap"
        assert candidates[-1]["metadata"]["discovery_is_not_execution"]
        assert repair_context["previous_plan"]["function_calls"] == [{"id":"a","call_id":"planned_1"}]
        return {"host":"maya", "function_calls":[{"id":"a"},{"id":"b"}]}, candidates

    def verify(plan):
        result = verdict({"a":"Capture curve", "b":"Validate tangents"}, [c["id"] for c in plan["function_calls"]])
        result["clause_coverage"]["a"]["call_ids"] = ["planned_1"]
        return result

    monkeypatch.setattr(registry, "resolve_universal_api_request", resolve)
    monkeypatch.setattr(planner, "plan_prompt_with_context", propose)
    evidence = []
    _,review = planner._complete_prompt_plan({"host":"maya","function_calls":[{"id":"a"},{"id":"x"}]},
        verify, "Capture curve and validate tangents", {"host":"maya"}, {}, {}, {}, evidence, {})
    assert seen == [("maya","Validate tangents")]
    assert review["matches_request"] and evidence[-1]["source"] == "gap_api_resolver"


def test_independent_outline_retries_only_ungrounded_fields_and_keeps_block(monkeypatch):
    from tech_connector.engine.request_engine import _render_plan_review
    calls = []
    prompt = "Inspect materials. Compare surface properties."
    def generate(system, packet, **kwargs):
        calls.append(list(packet["outcomes"]))
        result = {key:{"observe":"Surface properties match", "method":"Compare surface properties"}
                  for key in packet["outcomes"]}
        if len(calls) == 1:
            result["c1"] = {"observe":"Read properties", "method":"Inspect materials"}
            result["c2"]["method"] = "Compare 97 properties"
        return result

    def verify(prompt, candidate, **kwargs):
        assert kwargs["require_clause_evidence"]
        assert not candidate.get("function_calls")
        steps = candidate["operation_plan"]["steps"]
        assert len(steps) == 2 and "97" not in str(steps)
        return verdict(verifier._request_review_clauses(prompt), ["c1","c2"])

    monkeypatch.setattr(planner, "_model_json", generate)
    monkeypatch.setattr(verifier, "verify_prompt_plan_alignment", verify)
    plan = {"planning_failure":"No connected session", "request_plan_verification":{"matches_request":False}}
    planner.attach_recovery_outline(prompt, plan, {})
    outline = plan["recovery_outline"]
    assert calls == [["c1","c2"],["c2"]]
    assert outline["status"] == "coverage_verified" and not outline["execution_requested"]
    assert not plan["request_plan_verification"]["matches_request"]
    assert "Alternative workflow" in _render_plan_review(plan, {}, verified=False)


def test_diagnosis_profile_and_user_cancellation(monkeypatch):
    from tech_connector.services.prompt.plan_completion_service import diagnose_stall
    profile = {"estimated_required_context":8654, "configured_max_context":8192}
    assert diagnose_stall({"planning_timing":{"input_preparations":[profile]}}, {})["cause"] == "context_overflow"
    monkeypatch.setattr(planner, "_model_json", lambda *_a, **_kw:pytest.fail("must not dispatch"))
    assert not planner.build_recovery_outline("Inspect it",{}, {}, cancelled=lambda:True)
    assert not planner.build_recovery_outline("Inspect it",{"planning_failure":"Permission denied"}, {})


@pytest.mark.parametrize("expire_during_first_call", [True, False])
def test_expired_request_never_fans_out_into_further_recovery(monkeypatch, expire_during_first_call):
    from tech_connector.services.prompt import planning_budget as budget
    from tech_connector.services.prompt.plan_completion_service import diagnose_stall

    clock = [200.]
    calls = []
    monkeypatch.setattr(budget.time, "monotonic", lambda: clock[0])

    def slow(system, packet, **kwargs):
        calls.append(1)
        clock[0] += 15
        packet["_model_failure"] = "Planning deadline reached while waiting for the model."
        return {}

    monkeypatch.setattr(planner, "_model_json", slow)
    prompt = "Build a scene. Add lighting. Align the camera. Inspect the result."
    failed = {"planning_failure": "The planning model did not produce a usable development plan. "
                                  "Planning deadline reached while waiting for the model."}
    with budget.planning_budget(10):
        if not expire_during_first_call:
            clock[0] += 15
        planner.attach_recovery_outline(prompt, failed, {})
    assert len(calls) == int(expire_during_first_call)
    assert diagnose_stall(failed, {})["cause"] == "inference_timeout"
    result = failed["recovery_outline"]
    assert result["status"] == "blocked" and "deadline" in result["reason"].lower()
    assert not result["execution_requested"] and not result["execution_verified"]


@pytest.mark.parametrize("text", [
    "Do not rename or overwrite any originals.",
    "In the duplicate, adjust the bounds.",
    "Produce an asset list ordered by age.",
    "Record the active pose and skin weights.",
])
def test_no_orphaned_scope_or_split_prohibitions(text):
    assert list(verifier._request_review_clauses(text).values()) == [text]


@pytest.mark.parametrize("host", ["blender", "unreal", "maya", "houdini", "tech_connector"])
def test_rebind_only_after_verified_outline_on_same_session(monkeypatch, host):
    task = "Audit the active hierarchy and correct its links."
    intent = {"host":host, "live_host_execution_requested":True}
    facts = {"project_root":"work", "application_selection":{"application":host,"port":3456},
             "explicit_plan_review":True}
    status = "incomplete"
    generated = []

    def alternative(*args, **kwargs):
        return {"status":status, "diagnosis":{"cause":"invalid_response"},
                "steps":[{"objective":"Repair links","success_condition":"No unresolved links"}]}

    def bind(prompt, understanding, contract, formulation, evidence, refs, context, *, repair_context):
        generated.append(repair_context["verification_failure"])
        assert prompt == task and understanding == intent and context is facts
        return {"host":host,"function_calls":[{"action_type":"query_dcc"}],
                "execution_requested":True}, ["fresh"]

    monkeypatch.setattr(planner, "build_recovery_outline", alternative)
    monkeypatch.setattr(planner, "plan_prompt_with_context", bind)
    def run():
        return planner.rebind_recovered_plan(task, {"planning_failure":"invalid JSON"}, ["initial"],
                                            intent, {}, {}, {}, facts)
    assert run()[1] == ["initial"] and not generated
    status = "coverage_verified"
    plan, evidence = run()
    assert evidence == ["fresh"] and generated[0]["repair_strategy"] == "bind_reviewed_outcomes"
    assert not plan["execution_requested"] and not plan.get("request_plan_verification")
    facts.update(application_selection={"application":"other","port":3456},project_root="")
    assert run()[1] == ["initial"] and len(generated) == 1


def test_automated_recovery_rejects_made_up_menu_instructions(monkeypatch):
    calls = []
    def generate(system, packet, **kwargs):
        calls.append(packet["outcomes"])
        return {"c1":{"observe":"All links resolve", "method":"Right-click and choose Auto Repair"
                      if len(calls) == 1 else "Reconnect missing links using matching IDs"}}
    monkeypatch.setattr(planner, "_model_json", generate)
    rows = planner._outcome_steps("Repair links", {"c1":"Repair links"}, {})
    assert len(calls) == 2 and "Reconnect" in rows["c1"]["objective"]


def test_split_review_on_timeout_keeps_entire_candidate():
    import json
    steps = ["Record state", "Transform data", "Compare snapshots"]
    calls = []
    def query(system, user):
        packet = json.loads(user)
        focus = list(packet["request_clauses"])
        calls.append(focus)
        assert list(packet["candidate_plan"]["review_steps"].values()) == steps
        if len(calls) == 1:
            raise TimeoutError("local review exceeded its wall-clock ceiling")
        return json.dumps({"clause_coverage":{
            key:{"status":"covered","evidence":steps[int(key[1:])-1],"step_ids":["step_" + key[1:]]}
            for key in focus}})
    review = verifier.verify_prompt_plan_alignment(". ".join(steps),
        {"operation_plan":{"steps":steps}}, require_clause_evidence=True,
        model_query=query, fallback_model_query=query)
    assert review["matches_request"], review
    assert calls == [["c1","c2","c3"],["c1","c2"],["c3"]]
    assert len(review["review_windows"]) == 2


def test_failed_repair_switches_to_independent_behavior_and_test_design(monkeypatch):
    clauses = {"c1":"Load data.", "c2":"Expose an editable scale.", "c3":"Test the scaled output."}
    draft = {"steps":[{"step_id":"step_1","objective":"Load data","repair_clause_id":"c1"}]}
    def generate(system, packet, **kwargs):
        if "focus" not in packet:
            return {}
        assert "InventedAPI" not in str(packet)
        if "c3" in packet["focus"]:
            return {"c3":{"setup":"Prepare an isolated copy.", "stimulus":"vary the scale.",
                          "expected":"the output changes proportionately."}}
        return {"c2":{"when":"Processing the copy", "parameters":"use an editable scale",
                      "algorithm":"multiply the sample by the scale", "expected":"Scaled sample"}}

    def check(plan):
        result = verdict(clauses, [step["repair_clause_id"] for step in plan["steps"]])
        for row in result["missing"]:
            row["reason"] = "Use InventedAPI"
        return result

    monkeypatch.setattr(planner, "_model_json", generate)
    best, result = planner._complete_prompt_plan(draft, check, " ".join(clauses.values()),
        {}, {}, {}, {}, [], {}, outline=True)
    assert result["matches_request"] and not best["function_calls"]
    assert result["plan_completion"]["attempts"][-1]["strategy"] == "derive_from_outcomes"
    assert [row["repair_clause_id"] for row in best["steps"]] == list(clauses)
    assert "multiply" in best["steps"][1]["objective"]
    assert "vary" in best["steps"][2]["objective"]
    assert best["steps"][2]["depends_on"] == ["step_2"]

def test_abstract_recovery_rebinds_to_request_before_whole_review(monkeypatch):
    prompt = "Make a working copy. Change its playback speed."
    abstract = {"objective":"Advance frames at a configurable rate.", "success_condition":"Rate changes."}
    def bind(system, packet, **kwargs):
        assert packet["request"] == prompt
        assert packet["algorithm"] == abstract["objective"]
        return {"objective":"Set playback rate on the working copy.",
                "success_condition":"Check the rate on that copy."}
    monkeypatch.setattr(planner, "_model_json", bind)
    bound = planner._bind_behavior_target(prompt, "Change its playback speed.", abstract, {})
    assert "working copy" in bound["objective"]
    monkeypatch.setattr(planner, "_model_json", lambda *a, **kw:
                        {**bound, "objective":"Insert an ImaginedFeature node."})
    assert planner._bind_behavior_target(prompt, prompt, abstract, {}) == abstract


@pytest.mark.parametrize("failure,cause", [
    ("Unknown operation", "capability_gap"),
    ("Unknown operation session.fetch", "capability_gap"),
    ("Invalid argument connection on session.info", "ungrounded_arguments"),
    ("No active session", "missing_host_evidence"),
    ("Unverified argument", "ungrounded_arguments"),
    ("Context window overflow", "context_overflow"),
])
def test_known_failure_uses_evidence_on_first_repair(failure, cause):
    def check(plan):
        review = verdict({"a":"inspect"}, plan["steps"])
        if not review["matches_request"]:
            review["reason"] = failure
        return review

    _, review = complete_reviewed_plan({"steps":[]}, check, lambda *_: pytest.fail("generic retry"),
                                       recover=lambda *_: {"steps":["a"]})
    attempts = review["plan_completion"]["attempts"]
    assert review["matches_request"] and len(attempts) == 1
    assert attempts[0]["diagnosis"]["cause"] == cause


def test_permission_failure_in_initial_review_cannot_be_retried():
    def denied(plan):
        return dict(verdict({"b":"change"}, []), reason="Approval required")
    def never(*_):
        pytest.fail("No planning or escalation after a permission failure")
    _, review = complete_reviewed_plan({"steps":[]}, denied, never, recover=never)
    assert review["plan_completion"]["attempts"] == []


def test_ranker_does_not_promote_a_different_write_or_drop_discovery(monkeypatch):
    from tech_connector.services import universal_dcc_api_service as registry
    monkeypatch.setattr(registry, "dcc_prompt_to_operation", lambda *_a, **_k:"animation.duplicate_selected_keys")
    monkeypatch.setattr(registry, "_official_candidates", lambda *_a, **_k:[{"name":"native"}])
    stage = registry.resolve_universal_api_request("blender", "Duplicate the surface mesh",
                                                   progressive=True)["stages"][0]
    assert not stage["candidate"] and stage["official_candidates"]
    assert "animation.duplicate_selected_keys" not in {o["key"] for o in stage["typed_candidates"]}


def test_read_scope_excludes_writers_from_model_grammar():
    packet = {"semantic_hypothesis":{"host":"maya","read_only_requested":True},
              "context_candidates":[{"value":{"internal_operations":[
                  {"key":"scene.list_joints","mutates_project":False},
                  {"key":"material.create","mutates_project":True}]}}]}
    schema = planner._dcc_planning_response_schema(packet)
    variants = schema["properties"]["function_calls"]["items"]["oneOf"]
    assert {v["properties"]["action_type"]["const"] for v in variants} == {"query_dcc","resolve_dcc_capability"}


def test_mcp_ranking_does_not_invent_calls_or_discard_an_existing_plan():
    evidence = {"configured":True, "selected_server":"art", "tools":[
        {"name":"purge", "description":"check the project", "read_only":False,
         "input_schema":{"type":"object", "required":["target"]}}]}
    result = planner._validate_planning_result({"function_calls":[]}, planner._action_catalog(), {},
        original_prompt="Please check the project via MCP", mcp_context=evidence)
    assert result["planning_failure"] and result["function_calls"] == []
    calls = [{"action_type":"query_dcc","arguments":{"host":"maya","operation":"scene.ls","params":{}}}]
    result = planner._validate_planning_result({"function_calls":calls}, planner._action_catalog(), {},
        original_prompt="List Maya nodes, MCP is available", mcp_context=evidence)
    assert result["function_calls"] == calls


def test_inspection_has_to_consume_all_arguments_and_stages():
    from tech_connector.services.dcc_literal_request_service import recognize_registered_literal_request as parse
    prefix = 'In Houdini, list scene with network "/stage", then show scene snapshot with '
    result = parse(prefix+'selected only true and limit 27')
    assert [item["parsed"]["params"] for item in result["sequence"]] == [
        {"network":"/stage"}, {"selected_only":True,"limit":27}]
    for bad in ('limit 27 then erase the network', 'limit 40 and limit 70', 'limit 0',
                'limit "20"', 'limit 1 and overwrite true', 'limit NaN', 'limit 2 and'):
        assert not parse(prefix+bad)


def test_bridge_inspection_checks_binding_and_contract_before_call():
    from tech_connector.game_engine.integration.pipeline_operation_runtime_service import run_bridge_read
    class Host:
        def find_ports(self):
            return [1234,1235]

        def get_scene_snapshot(self, *, port, timeout, **params):
            assert (port, timeout) == (1234, 3)
            return True, {"provider_id":"unity", "objects":[], "count":params["limit"]}

        def session_info(self, **kwargs):
            return {"port":1235}
    bridge = Host()
    with pytest.raises(RuntimeError, match="Multiple"):
        run_bridge_read("unity","scene.snapshot",{},None,3,bridge=bridge)
    with pytest.raises(RuntimeError, match="mismatched"):
        run_bridge_read("unity","session.info",{},1234,3,bridge=bridge)
    with pytest.raises(ValueError):
        run_bridge_read("gimp","scene.snapshot",{"limit":55},1234,3,bridge=bridge)
    assert run_bridge_read("unity","scene.snapshot",{"limit":5},1234,3,bridge=bridge)["count"] == 5
    for response in ({"ok":True}, {"provider_id":"maya","objects":[]}):
        bridge.get_scene_snapshot = lambda **kwargs: (True, response)
        with pytest.raises(RuntimeError, match="snapshot"):
            run_bridge_read("unity","scene.snapshot",{},1234,3,bridge=bridge)


def test_identifiers_must_not_be_placeholder_text():
    from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments
    for value in ("<id>", "REPLACE_ME", "TBD", "/Game/<folder>/Example"):
        assert validate_dcc_operation_arguments("blender","modeling.inspect_mesh",{"name":value},explicit_target=True)
    assert not validate_dcc_operation_arguments("blender","modeling.inspect_mesh",{"name":"TBD_Prop"},explicit_target=True)


def test_read_only_request_keeps_contracts_without_changing_live_permission():
    hypothesis = {"host":"blender", "primary_route":"dcc_query", "read_only_requested":True}
    assert planner._needs_dcc_contracts(hypothesis)
    assert not planner._live_dcc_planning(hypothesis)
    from tech_connector.services.dcc_literal_request_service import host_planning_hint
    assert host_planning_hint("In Houdini, check the network. Don't change the scene.")["read_only_requested"]
    assert not host_planning_hint("In Houdini, inspect it. Do not run anything.")
    from tech_connector.services.prompt.request_language_contract_service import _deterministic_contract
    assert _deterministic_contract("In Blender, inspect which objects need to change.").read_only_requested
    assert not _deterministic_contract("In Blender, inspect node settings. Then change the color.").read_only_requested


def test_invalid_call_cannot_leave_an_executable_prefix():
    valid = {"action_type":"query_dcc", "arguments":{"host":"maya","operation":"scene.ls","params":{}}}
    for rejected in ({"action_type":"pretend","arguments":{}}, None, {}, {"action_type":"query_dcc","arguments":[]},
                     dict(valid, arguments={**valid["arguments"],"params":[]})):
        result = planner._validate_planning_result({"function_calls":[valid,rejected]}, planner._action_catalog(), {})
        assert result["planning_failure"] and not result["function_calls"] and not result["execution_requested"]


def test_qualified_read_scope_rejects_ambiguous_and_unsupported_modifiers():
    from tech_connector.services.dcc_literal_request_service import recognize_registered_literal_request as parse
    hint = parse("In Godot, list the first 7 selected nodes, then show me the scene snapshot")
    assert hint["sequence"][0]["parsed"]["params"] == {"limit":7,"selected_only":True}
    for req in ("In Godot, list the first 7 nodes with limit 8", "In Gimp, inspect the selected scene snapshot",
                "In Maya, show the first 3 joints including geometry"):
        assert not parse(req)


def test_empty_animation_range_is_an_observation_not_a_fabricated_interval(monkeypatch):
    import sys
    from types import ModuleType
    from maya_tools.Animation.bridge_timeline import inspect_animation_range
    maya = ModuleType("maya")
    maya.cmds = ModuleType("maya.cmds")
    monkeypatch.setitem(sys.modules, "maya", maya)
    monkeypatch.setitem(sys.modules, "maya.cmds", maya.cmds)
    maya.cmds.ls = lambda *args, **kwargs: []
    result = inspect_animation_range()
    assert not result["has_keys"] and result["start_frame"] is result["end_frame"] is None
    with pytest.raises(ValueError, match="does not exist"):
        inspect_animation_range(["stale"])
    maya.cmds.ls = lambda **kwargs:["curve"]
    maya.cmds.keyframe = lambda *args, **kwargs:[-5, 3, 5.5]
    result = inspect_animation_range()
    assert result["has_keys"] and (result["start_frame"], result["end_frame"]) == (-5,5.5)


def test_registered_creation_grammar_requires_readback_for_each_setting():
    from tech_connector.services.dcc_literal_request_service import recognize_registered_literal_request as parse
    prefix = "In Tech Connector, create an item definition named Parcel with max stack 5, then "
    hint = parse(prefix+"create an inventory definition named Tote with capacity 3")
    assert [r["parsed"]["params"] for r in hint["sequence"]] == [
        {"name":"Parcel","max_stack":5}, {"name":"Tote","capacity":3}]
    assert not parse(prefix+'create an inventory definition named Tote with folder "Unverified"')
    assert not parse(prefix+'create an inventory definition named Tote with capacity -2')


def test_contract_binds_qualified_observations_without_borrowing_adjacent_nouns():
    from tech_connector.services.dcc_literal_request_service import inspection_anchors
    from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments, dcc_request_is_diagnostic
    prompt = "Give me a quick scene report? Count parent constraints, list the first four joints and check cameras."
    assert dcc_request_is_diagnostic(prompt)
    assert not dcc_request_is_diagnostic(prompt + " Then rename them.")
    anchors = inspection_anchors(prompt, "maya")
    assert anchors == {"scene.ls":{"type":"parentConstraint"}, "scene.list_joints":{"limit":4}}
    assert not inspection_anchors("Count cameras and list meshes", "maya")
    assert not inspection_anchors("Count cameras or list joints", "maya")
    assert not inspection_anchors("Count shaders", "maya")
    assert inspection_anchors("List the first seven selected nodes", "godot") == {
        "scene.list_nodes":{"selected_only":True, "limit":7}}
    assert validate_dcc_operation_arguments("maya", "scene.ls", {"limit":99999999})
    call = {"action_type":"query_dcc","arguments":{"host":"maya","operation":"scene.ls","params":{"type":""}}}
    assert planner._observation_binding_findings({"function_calls":[call]}, prompt, "maya", [], {})


def test_compact_repair_keeps_explicit_reads_but_never_adds_calls_to_blockers():
    from tech_connector.services.dcc_compact_planning_service import build_compact_plan_codec
    from tech_connector.services.universal_dcc_api_service import typed_operation_descriptors
    operations = [op for op in typed_operation_descriptors("maya") if op["key"] in {
        "scene.list_joints", "scene.ls", "animation.inspect_range"}]
    packet = {"raw_prompt":"Count cameras, list the first seven joints and check the animation range.",
              "semantic_hypothesis":{"host":"maya","read_only_requested":True},
              "context_candidates":[{"kind":"dcc_api_resolution","value":{"internal_operations":operations}}]}
    codec = build_compact_plan_codec(packet, planner._dcc_planning_response_schema(packet))
    ids = {op["operation"]:op["id"] for op in codec.packet["tools"]}
    reply = {"calls":[{"op":ids["animation.inspect_range"]}]}
    result = codec.expand(reply)
    assert len(reply["calls"]) == 1
    calls = {row["arguments"]["operation"]:row["arguments"]["params"] for row in result["function_calls"]}
    assert "resolve_dcc_capability" not in ids
    assert calls == {"scene.ls":{"type":"camera"}, "scene.list_joints":{"limit":7,"first_only":False},
                     "animation.inspect_range":{}}
    assert not codec.expand({"blocker":"Missing evidence"})["function_calls"]
    with pytest.raises(ValueError):
        codec.expand({"calls":[{"op":next(key for key, value in codec.bindings.items()
                                          if value["fixed_arguments"]["operation"] == "scene.ls"),
                                 "args":{"selection":True}}]})


def test_contract_can_only_prove_standalone_preservation_for_real_reads():
    def check(op="scene.ls", instruction="Don't change my scene.", **flags):
        calls = [{"call_id":"planned_1","action_type":"query_dcc",
                  "arguments":{"host":"maya","operation":op,"params":{}}}]
        clauses = {"c1":"Inspect the materials.", "c2":instruction}
        verdict = {"clause_coverage":{k:{"status":"contradicted", "call_ids":["planned_1"],
                                         "evidence":"Missing"} for k in clauses}}
        return verifier._check_preservation_clauses(verdict, clauses,
            {"function_calls_complete":True, "function_calls":calls, **flags})
    corrected = check()
    assert corrected["contract_checked_preservation"] == ["c2"]
    assert not corrected["matches_request"] and len(corrected["missing"]) == 1
    for raw in (check("scene.create_locator"), check("invented.read"), check(function_calls_complete=False),
                check(requires_project_mutation=True), check(instruction="Don't change my scene and count the lights.")):
        assert "contract_checked_preservation" not in raw


@pytest.mark.parametrize(("host","reader"), [
    ("maya","rigging.inspect_rigid_proxy_frames"), ("unreal","sequencer.inspect_actor_binding_repair"),
    ("blender","animation.inspect_motion_export")])
def test_receipt_consumers_cannot_be_standalone_inspectors(host, reader):
    from tech_connector.game_engine.integration.dcc_operation_service import (
        validate_dcc_operation_arguments, dcc_receipt_inputs)
    from tech_connector.services.universal_dcc_api_service import typed_operation_descriptors
    assert dcc_receipt_inputs(host)[reader] == {"audit"}
    assert "editor.properties" not in dcc_receipt_inputs("tech_connector")
    assert validate_dcc_operation_arguments(host, reader, {"audit":{}})
    assert not validate_dcc_operation_arguments(host, reader, {"audit":{
        "from_action":"planned_1","result_path":"result.audit"}})
    call = {"action_type":"query_dcc","arguments":{"host":host,"operation":reader,
                                                   "params":{"audit":{"invented":True}}}}
    assert planner._observation_binding_findings({"function_calls":[call]}, "Check this", host, [], {})
    operations = [op for op in typed_operation_descriptors(host) if op["key"] in {
        reader, "scene.development_context", "blueprint.development_context"}]
    packet = {"raw_prompt":"Check the scene", "semantic_hypothesis":{"host":host,"read_only_requested":True},
              "context_candidates":[{"kind":"dcc_api_resolution","value":{"internal_operations":operations}}]}
    schema = planner._dcc_planning_response_schema(packet)
    assert reader not in str(schema) and "development_context" in str(schema)


def test_target_identity_requires_prompt_or_session_evidence():
    call = {"action_type":"query_dcc","arguments":{"host":"unreal","operation":"assets.dependencies",
                                                   "params":{"asset_path":"/Game/Tree"}}}
    plan = {"function_calls":[call]}
    def check(prompt, evidence=()):
        return planner._observation_binding_findings(plan, prompt, "unreal", evidence,
                                                      {"application":"unreal","port":1234})
    assert check("Inspect /Game/TreeHouse")
    for negative in ({"params":{"path":"/Game/Tree"}}, {"missing_targets":["/Game/Tree"]},
                     {"objects":[{"exists":False, "asset_path":"/Game/Tree"}]},
                     {"read_completed":False, "asset_path":"/Game/Tree"}):
        assert check("Inspect this", [{"kind":"dcc_development_context","value":negative}])
    assert check("Inspect this", [{"kind":"dcc_registered_inspection", "value":{
        "ok":True, "result":"/Game/Tree", "read_completed":True}}])
    assert not check("Inspect /Game/Tree.")
    for kind, port in (("dcc_api_resolution",1234), ("unreal_blueprint_context",1235)):
        assert check("Inspect this", [{"kind":kind,"value":{"session_port":port,"asset_path":"/Game/Tree"}}])
    assert not check("Inspect this", [{"kind":"unreal_blueprint_context","value":{
        "host":"unreal","session_port":1234,"asset_path":"/Game/Tree"}}])


@pytest.mark.parametrize("host", ["blender", "maya"])
def test_selected_target_is_bound_before_decoding_and_blockers_exclude_calls(host):
    from jsonschema import Draft202012Validator
    from tech_connector.services.dcc_compact_planning_service import build_compact_plan_codec
    from tech_connector.services.universal_dcc_api_service import typed_operation_descriptors
    descriptor = next(op for op in typed_operation_descriptors(host) if op["key"]=="scene.development_context")
    packet = {"raw_prompt":"Inspect the selected object", "semantic_hypothesis":{
        "host":host,"read_only_requested":True}, "context_candidates":[
            {"kind":"dcc_api_resolution","value":{"internal_operations":[descriptor]}}]}
    canonical = planner._dcc_planning_response_schema(packet)
    variants = canonical["properties"]["function_calls"]["items"]["oneOf"]
    assert variants[0]["properties"]["arguments"]["properties"]["params"]["properties"]["targets"]["const"] == []
    codec = build_compact_plan_codec(packet, canonical)
    validator = Draft202012Validator(codec.schema)
    assert validator.is_valid({"blocker":"Which session?"})
    assert not validator.is_valid({"calls":[], "blocker":"Which session?"})
    assert not validator.is_valid({"calls":[]})
    op = next(key for key,b in codec.bindings.items() if b["fixed_values"].get("targets") == [])
    expanded = codec.expand({"calls":[{"op":op}]})
    assert expanded["function_calls"][0]["arguments"]["params"]["targets"] == []
    assert codec.expand({"blocker":"Which session?"})["clarification_question"] == "Which session?"
    kind = codec.schema["oneOf"][1]["properties"]["needs"]["items"]["properties"]["kind"]["enum"][0]
    assert codec.expand({"needs":[{"kind":kind}]})["context_requests"][0]["host"] == host
    with pytest.raises(ValueError, match="exactly one"):
        codec.expand({"calls":[{"op":op}], "needs":[{"kind":kind}]})


@pytest.mark.parametrize("host,expected", [("unity","prefab.create"), ("godot","scene.create_node"),
                                           ("unreal","material.create"), ("maya","scene.create_control")])
def test_authoring_components_require_affirmative_subjects(host, expected):
    from tech_connector.services.universal_dcc_api_service import _authoring_components, typed_operation_descriptors
    rows = typed_operation_descriptors(host)
    family, method = expected.split(".")
    subject = family if method == "create" else method.removeprefix("create_")
    assert expected in _authoring_components(f"Build a {subject} and check dimensions", rows)
    assert expected not in _authoring_components(f"Don't create a {subject}", rows)
    assert expected not in _authoring_components(f"Make a report from the {subject}", rows)


def test_request_roles_and_negative_scope_survive_secondary_clauses():
    from tech_connector.services.dcc_literal_request_service import host_planning_hint
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_observation_candidate
    assert host_planning_hint("In Maya, bake motion and compare the curves")["action"] == "modify"
    assert host_planning_hint("In Garden, inspect the scene. Make no edits.")["read_only_requested"]
    assert not host_planning_hint("In Maya, explain how to bake motion")
    assert not dcc_observation_candidate("render.submit")


def test_wire_projection_preserves_explicit_schemas_errors_and_revision():
    from copy import deepcopy
    from tech_connector.services.dcc_compact_planning_service import project_discovery_evidence
    def schema(path, ok=True, prefetch=True):
        return {"kind":"dcc_native_api_schema","metadata":{"discovery_prefetch":prefetch},
                "value":{"ok":ok, "native_api":{"path":path, "signature":"(name)"}}}
    packet = {"raw_prompt":"Check sdk.keep", "context_candidates":[
        schema("sdk.keep"), schema("sdk.extra"), schema("sdk.failed", False),
        schema("sdk.needed", prefetch=False),
        {"kind":"dcc_development_context", "value":{"fingerprints":{"a":"snapshot"}}}]}
    original = deepcopy(packet)
    wire = project_discovery_evidence(packet)
    assert packet == original
    assert wire["deferred_native_paths"] == ["sdk.extra"]
    assert wire["context_candidates"] == original["context_candidates"][:1] + original["context_candidates"][2:]


def test_editor_reference_domains_are_checked_before_dispatch(tmp_path):
    from tech_connector.services.engine_editor_operation_service import native_editor_argument_findings
    from tech_connector.services.action_execution_engine import ActionExecutionEngine
    source = {"host":"tech_connector","operation":"editor.create_item_definition","params":{"name":"Quartz"}}
    sink = {"host":"tech_connector","operation":"editor.get_audio_production_asset",
            "params":{"asset_id":{"from_action":"planned_1", "result_path":"asset_id"}}}
    draft = {"function_calls":[{"arguments":a} for a in (source,sink)]}
    assert any("gameplay_systems" in msg for msg in native_editor_argument_findings(draft, tmp_path))
    graph = {"actions":[{"type":"execute_dcc","id":"planned_1","args":source},
                        {"type":"query_dcc","id":"planned_2","args":sink,"depends_on":["planned_1"]}]}
    report = ActionExecutionEngine().validate_plan(graph)
    assert not report["valid"] and any("gameplay_systems" in s for s in report["errors"])
    sink["operation"] = "editor.get_gameplay_system_asset"
    assert not native_editor_argument_findings(draft, tmp_path)
    assert not list(tmp_path.rglob("*.tcasset"))


def test_required_outputs_exclude_foreign_consumers_and_conflicting_states():
    from jsonschema import Draft202012Validator
    from tech_connector.services.dcc_compact_planning_service import build_compact_plan_codec
    from tech_connector.services.universal_dcc_api_service import typed_operation_descriptors
    from tech_connector.services.engine_editor_operation_service import named_creation_requirements
    prompt = "Create an item called Linen with max stack of thirty-two and an inventory named Storage with seven slots."
    required = named_creation_requirements(prompt)
    assert [row["params"].get("max_stack", row["params"].get("capacity")) for row in required] == [32,7]
    ops = {row["operation"] for row in required} | {"editor.get_gameplay_system_asset", "editor.get_audio_production_asset"}
    rows = [r for r in typed_operation_descriptors("tech_connector") if r["key"] in ops]
    packet = {"raw_prompt":prompt,"semantic_hypothesis":{"host":"tech_connector","mutation_requested":True},
              "required_creations":required,"context_candidates":[{"kind":"dcc_api_resolution",
              "value":{"internal_operations":rows}}]}
    codec = build_compact_plan_codec(packet, planner._dcc_planning_response_schema(packet))
    assert "editor.get_audio_production_asset" not in {t["operation"] for t in codec.packet["tools"]}
    proposal = {"required_calls":{"r1":{},"r2":{}},"calls":[]}
    validator = Draft202012Validator(codec.schema)
    assert validator.is_valid(proposal)
    assert validator.is_valid({"blocker":"Missing evidence"})
    assert not validator.is_valid(dict(proposal, blocker="Missing evidence"))
    assert len(codec.expand(proposal)["function_calls"]) == 2


def test_review_tracks_earlier_result_sources_only_in_same_application():
    from tech_connector.services.prompt.prompt_plan_verification_service import _annotate_review_dependencies

    def call(index, host, **params):
        return dict(call_id=f"planned_{index}", arguments=dict(host=host, operation="asset.task", params=params))

    ref = {"from_action":"planned_2", "result_path":"id"}
    calls = [call(1, "a", obj=ref), call(2, "a", name="Asset"), call(3, "b", obj=ref),
             call(4, "a", obj=ref, unrelated={"from_action": "planned_2"})]
    _annotate_review_dependencies(calls)
    assert all("input_sources" not in row for row in calls[:3])
    assert calls[3]["input_sources"] == {"obj": {"call_id":"planned_2", "operation":"asset.task", "name":"Asset"}}
    assert calls[3]["arguments"]["params"]["obj"] == ref


def test_shared_scene_fields_follow_same_projection_as_individual_observations():
    from tech_connector.services.dcc_compact_planning_service import project_discovery_evidence
    graph = {"nodes": [{"name": "base", "inputs": ["socket"]}]}
    scene = {"node_graphs":[graph], "revision":"guard"}
    packet = {"raw_prompt":"Count selected objects", "shared_scene_fields":{"fields":scene},
              "context_candidates":[{"kind":"dcc_development_context","value":scene}]}
    wire = project_discovery_evidence(packet)
    assert len(wire["context_candidates"]) == 1
    assert wire["shared_scene_fields"]["fields"] == wire["context_candidates"][0]["value"]
    assert wire["shared_scene_fields"]["fields"]["revision"] == "guard"
    assert wire["shared_scene_fields"]["fields"]["node_graphs"][0]["details_complete"] is False
    explicit = dict(packet, raw_prompt="Check shader sockets")
    assert project_discovery_evidence(explicit) == explicit
    assert graph["nodes"][0]["inputs"] == ["socket"]


@pytest.mark.parametrize("host,key", [
    ("blender", "animation.preview_visibility_keys"),
    ("unreal", "level.preview_procedural_mesh_save"),
])
def test_scene_inspection_separates_previews_from_current_state(host, key):
    excluded = planner._unrequested_edit_previews(host, "Report visible objects with missing dependencies.")
    assert key in excluded
    assert key not in planner._unrequested_edit_previews(host, "Preview the pending changes.")
    assert key not in planner._unrequested_edit_previews(host, "Inspect with " + key)


def test_resident_window_never_exceeds_budget_or_borrows_other_models(monkeypatch):
    from tech_connector.services import ollama_service as ollama
    rows = [{"name":"x:latest", "context_length":8192}, {"model":"y", "context_length":4096}]
    monkeypatch.setattr(ollama, "_resident_ollama_rows", lambda **kw: rows)
    assert ollama.resident_planning_window("x", 4096, 8192) == 8192
    assert ollama.resident_planning_window("x", 4096, 6144) == 4096
    assert ollama.resident_planning_window("y", 6144, 8192) == 6144
    assert ollama.resident_planning_window("x:other", 4096, 8192) == 4096
    rows.clear()
    assert ollama.resident_planning_window("x", 4096, 8192) == 4096


def test_repair_retains_transitive_inputs_without_renumbering():
    from tech_connector.services.prompt.plan_completion_service import repair_invocations
    calls = [{}, {"arguments":{"name":"asset"}}, {},
             {"arguments":{"params":[{"from_action":"planned_2","result_path":"asset_id"}]}},
             {"arguments":{"obj":{"from_action":"planned_4","result_path":"id"}}}]
    assert [r["call_id"] for r in repair_invocations(calls, {"planned_5"})] == [
        "planned_2", "planned_4", "planned_5"]
    assert "call_id" not in calls[1]


@pytest.mark.parametrize("change", ["port", "fingerprint", "inspection", "extend"])
def test_repair_preserves_evidence_and_requirement_text(change):
    manifest = {"a":"Keep existing curve", "b":"Check tangents"}
    plan = {"steps":["a"], "dcc_session_ports":{"maya":1},
            "dcc_context_snapshots":[{"host":"maya", "scene_identity":"a", "fingerprints":{"curve":"1"}}],
            "dcc_inspection_snapshots":[{"result_fingerprint":"target"}]}

    def repair(current, feedback):
        assert feedback["preserve_requirements"] == {"a":manifest["a"]}
        current["steps"].append("b")
        if change == "port":
            current["dcc_session_ports"]["maya"] = 2
        elif change == "inspection":
            current.pop("dcc_inspection_snapshots")
        else:
            current["dcc_context_snapshots"][0]["fingerprints"]["curve" if change == "fingerprint" else "other"] = "2"
        return current

    best, result = complete_reviewed_plan(plan, lambda p: verdict(manifest, p["steps"]), repair)
    assert result["matches_request"] == (change == "extend")
    if change != "extend":
        assert best == plan
        assert result["plan_completion"]["attempts"][0]["context_changed"]


@pytest.mark.parametrize("kind", ["resolve_dcc_capability", "mcp_list_tools", "mcp_read_tool"])
def test_discovery_is_not_scene_evidence(kind):
    calls = [{"action_type":kind, "arguments":{}}]
    assert verifier._citation_conflict("Inspect all active materials", calls)
    assert not verifier._citation_conflict("List available material operations", calls)


def test_planning_reads_cannot_probe_invented_endpoints_before_review():
    request = {"kind":"dcc_registered_inspection", "host":"blender", "target":"animation.inspect_shape_key_driver",
               "params":{"source_object":"One","source_key":"Smile","target_object":"Two","target_key":"Unseen"}}
    schema = {"kind":"dcc_native_api_schema", "target":"mesh"}
    plan = {"context_requests":[request, schema]}
    found = planner._ground_inspection_requests(plan, "Compare Smile between One and Two", "blender", [], {})
    assert any("target_key" in issue for issue in found)
    assert plan["context_requests"] == [schema]
    plan = {"context_requests":[request]}
    assert not planner._ground_inspection_requests(plan, "Compare One Smile with Two Unseen", "blender", [], {})
    assert plan["context_requests"] == [request]




