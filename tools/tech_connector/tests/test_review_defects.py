"""Adversarial review provenance tests. No grading data or live host needed."""
import json

import pytest

from tech_connector.services import llm_router_service as router
from tech_connector.services.prompt import prompt_plan_verification_service as review
from tech_connector.services.prompt.plan_completion_service import complete_reviewed_plan
from tech_connector.services.prompt.review_findings import bind_findings, IncompleteReview

_CLAUSES = {"c1": "Keep the rim.", "c2": "Apply the marbled finish."}


def _wire(*, gap=None, status="missing", ids=(), reason="Finish incomplete"):
    row = {"status": status, "call_ids": list(ids), "evidence": reason}
    if gap is not None:
        row["gap"] = gap
    return json.dumps({"clause_coverage": {
        "c1": {"status": "covered", "call_ids": ["planned_1"], "evidence": "Rim preserved"},
        "c2": row}})


@pytest.mark.parametrize("gap", [None, {}, {"kind":"unknown", "unmet":"finish"},
    {"kind":"argument","unmet":"rim"}, {"kind":"target","unmet":"marble"},
    {"kind":"observation","unmet":"."}, {"kind":"scope","unmet":"approved changes"}])
def test_unjustified_defect_is_incomplete_review(gap):
    output = bind_findings(_wire(gap=gap), _CLAUSES, "call_ids")
    assert isinstance(output, IncompleteReview)
    assert output.invalid_findings == ("c2",)
    assert list(json.loads(output)["clause_coverage"]) == ["c1"]
    with pytest.raises(ValueError):
        review._normalize_verdict(json.loads(output),request_clauses=_CLAUSES,call_ids=["planned_1"])


def test_partial_review_cannot_smuggle_a_rejection_through_a_missing_sibling():
    clauses = {**_CLAUSES, "c3": "Check the saved appearance."}
    result = bind_findings(_wire(), clauses, "call_ids")
    assert result.invalid_findings == ("c2", "c3")
    assert list(json.loads(result)["clause_coverage"]) == ["c1"]
    correct = _wire(gap={"kind":"behavior", "unmet":"marbled finish"})
    result = bind_findings(correct, clauses, "call_ids")
    assert result.invalid_findings == ("c3",)
    assert "marbled finish" in json.loads(result)["clause_coverage"]["c2"]["evidence"]
    foreign = bind_findings(correct, {"c1": clauses["c1"]}, "call_ids")
    assert json.loads(foreign)["clause_coverage"] == {}


def test_bound_preview_retains_checks_and_query_links_without_exposing_revision(monkeypatch):
    original = review._compact_candidate
    def with_preview(plan):
        packet = original(plan)
        packet["tool_contracts"]["tech_connector:editor.create_asset"]["inspection"] = {
            "operation": "editor.properties"}
        packet["function_calls"][0]["preview_binding"] = {
            "revision_matches": True, "observations": {"context_fingerprint": "secret-version"}}
        return packet
    monkeypatch.setattr(review, "_compact_candidate", with_preview)
    graph = {"requires_project_mutation": True, "function_calls": [
        {"action_type":"execute_dcc", "arguments":{"host":"tech_connector","operation":"editor.create_asset",
            "params":{"type_id":"tc.material","name":"Glaze","expected_context_fingerprint":"secret-version"}}},
        {"action_type":"query_dcc","arguments":{"host":"tech_connector","operation":"editor.properties",
            "params":{"asset_id":{"from_action":"planned_1","result_path":"asset_id"}}},
            "expected_outcomes":[{"path":"result.roughness","measure":"number"}]}]}
    packets = []
    def inspect(system, wire):
        packet = json.loads(wire)
        packets.append(packet["candidate_plan"])
        return json.dumps({"clause_coverage": {
            key: {"status":"covered","call_ids":["planned_1","planned_2"],"evidence":"Create and read surface"}
            for key in packet["request_clauses"]}})
    review.verify_prompt_plan_alignment("Create Glaze and report its roughness.", graph,
        model_query=inspect, fallback_model_query=inspect, require_clause_evidence=True)
    assert packets and "secret-version" not in json.dumps(packets)
    writer, reader = packets[0]["function_calls"]
    assert writer["later_reads"][0]["compared_fields"] == ["result.roughness"]
    assert reader["input_sources"]["asset_id"]["call_id"] == writer["call_id"]
    assert "result.roughness" in reader["controller_tests"][0]
    assert "Type check only" in reader["controller_tests"][0]
    assert graph["function_calls"][0]["arguments"]["params"]["expected_context_fingerprint"] == "secret-version"


def test_projected_defaults_prove_initial_state_only():
    graph = {"function_calls":[{"call_id":"planned_1","action_type":"execute_dcc",
             "arguments":{"operation":"create_mix","params":{"gain":1}},"projected_defaults":{"gain":1}}]}
    def check(task):
        result = {"matches_request":True,"missing":[],"covered":[],
                  "clause_coverage":{"a":{"status":"covered","call_ids":["planned_1"],"evidence":"gain=1"}}}
        return review._audit_citations(result, {"a":task}, graph)["matches_request"]
    assert check("Create a mix with unity gain.")
    assert not check("Verify the gain after playback.")


def test_coupled_repair_keeps_producers_when_revisions_lose_coverage():
    steps = []
    def verify(plan):
        retained = "a" if len(plan["function_calls"]) == 1 else "b"
        return {"status":"mismatch","matches_request":False,
                "reviewed_request_clauses":{"a":"Create a track.","b":"Send it to the master."},
                "clause_coverage":{k:{"status":"covered" if k == retained else "missing",
                                      "call_ids":["planned_1"] if k == retained else []} for k in ("a","b")}}
    def repair(plan,review):
        steps.append(review)
        plan["function_calls"].append({"action_type":"execute_dcc","arguments":{"n":len(steps)}})
        return plan
    original = {"function_calls":[{"action_type":"execute_dcc","arguments":{"n":0}}]}
    best, verdict = complete_reviewed_plan(original,verify,repair)
    assert steps[-1]["repair_strategy"] == "reconcile_coverage"
    assert list(steps[-1]["repair_focus"]) == ["a","b"]
    assert steps[-1]["preserve_clause_ids"] == ["a"]
    assert best == original and not verdict["matches_request"]


def test_partial_negative_critique_cannot_become_positive_evidence():
    rows = {"a":{"status":"covered","evidence":"Captures audio. However, it does not explicitly test clipping."},
            "b":{"status":"covered","evidence":"Sets gain but does not"},
            "c":{"status":"covered","evidence":"Meters validate the mix."}}
    clauses = {"a":"Test recording.","b":"Check output.","c":"Check levels."}
    assert review._inconsistent_coverage(rows, clauses) == ["a","b"]
    clauses["a"] = "Never test clipping."
    assert review._inconsistent_coverage(rows, clauses) == ["b"]


def test_source_retry_requires_proof_and_excludes_inserted_guards(monkeypatch):
    from jsonschema import Draft202012Validator
    packet = {"request_clauses":{"c2":_CLAUSES["c2"]},"automatic_preconditions_only":["planned_2"],
              "candidate_plan":{"function_calls":[{"call_id":f"planned_{n}","arguments":{}}
                                                 for n in range(1,4)]},
              "review_feedback":"Correct the missing evidence.","recheck_source_evidence":True}
    def respond(**options):
        validate = Draft202012Validator(options["response_format"])
        row = {"status":"missing","evidence":"No surface assignment","call_ids":[]}
        reply = {"clause_coverage":{"c2":row}}
        assert not validate.is_valid(reply)
        row.update(status="covered",call_ids=["planned_2"])
        assert not validate.is_valid(reply)
        row.update(call_ids=["planned_3"])
        assert validate.is_valid(reply)
        row.update(status="missing",call_ids=[],gap={"kind":"behavior","unmet":"marbled finish"})
        assert validate.is_valid(reply)
        return json.dumps(reply)
    monkeypatch.setattr(router,"generate_llm_response",respond)
    with router.locked_model_provider_route(router.LLMProviderRoute("llamacpp","test")):
        result = review._default_model_query("Review",json.dumps(packet),guarded=True)
    assert json.loads(result)["clause_coverage"]["c2"]["status"] == "missing"


def test_conflict_needs_candidate_as_well_as_unmet_source():
    defect = dict(kind="argument", unmet="marbled finish")
    invalid = bind_findings(_wire(gap=defect, status="contradicted"), _CLAUSES, "call_ids")
    assert isinstance(invalid, IncompleteReview)
    assert isinstance(bind_findings(_wire(gap=defect, status="covered", ids=["planned_1"]),
                                      _CLAUSES, "call_ids"), IncompleteReview)
    issue = bind_findings(_wire(gap=defect, status="contradicted", ids=["planned_1"]), _CLAUSES, "call_ids")
    verdict = review._normalize_verdict(json.loads(issue), request_clauses=_CLAUSES, call_ids=["planned_1"])
    assert not verdict["matches_request"] and "marbled finish" in verdict["missing"][0]["reason"]


@pytest.mark.parametrize("resolution", ["indeterminate", "confirmed", "genuine_gap"])
def test_recheck_source_before_requesting_another_edit(monkeypatch, resolution):
    requests, repairs = [], []
    prompt = "Create a new image project named Delta. Keep the existing files."
    candidate = {"requires_project_mutation": True, "function_calls": [
        {"action_type": "execute_dcc", "arguments": {"host":"tech_connector",
            "operation":"editor.create_image_project", "params":{"name":"Delta"}}}]}

    def respond(**options):
        packet = json.loads(options["prompt"])
        requests.append(packet)
        assert packet["candidate_plan"] == requests[0]["candidate_plan"]
        ids = packet["request_clauses"]
        shape = options["response_format"]["properties"]["clause_coverage"]["properties"]["c2"]
        if len(requests) == 1:
            assert set(ids) == {"c1","c2"}
            assert all("gap" in v["required"] for v in shape["oneOf"][1:])
        else:
            assert list(ids) == ["c2"]
        rows = {}
        if "c1" in ids:
            rows["c1"] = {"covered":[1],"evidence":"Creates Delta"}
        if len(requests)>1 and resolution=="confirmed":
            rows["c2"] = {"covered":[1], "evidence":"Only the new project is created"}
        elif len(requests)>1 and resolution=="genuine_gap":
            rows["c2"] = {"missing":[], "evidence":"No collision check",
                          "gap":{"kind":"scope","unmet":"existing files"}}
        else:
            rows["c2"] = {"missing":[1], "evidence":"Only the new project is created"}
        return json.dumps({"clause_coverage":rows})

    monkeypatch.setattr(router, "generate_llm_response", respond)
    with router.locked_model_provider_route(router.LLMProviderRoute("llamacpp", "test")):
        saved, result = complete_reviewed_plan(candidate,
            lambda plan: review.verify_prompt_plan_alignment(prompt, plan, require_clause_evidence=True),
            lambda plan, reason: repairs.append(reason))
    assert saved == candidate and not result["execution_verified"]
    assert len(requests) >= 2
    assert result["matches_request"] is (resolution == "confirmed"), result
    assert bool(repairs) is (resolution == "genuine_gap")
    if resolution == "indeterminate":
        assert result["status"] == "verifier_unavailable"
        assert result["plan_completion"]["diagnosis"]["cause"] == "unsubstantiated_review"


@pytest.mark.parametrize("decision", ["supported", "conflict", "unproven", "incomplete"])
def test_missing_scope_needs_independent_review_of_every_write(monkeypatch, decision):
    prompt = "Create samples A and B. Never replace my originals."
    graph = {"requires_project_mutation":True, "function_calls":[
        {"action_type":"execute_dcc","arguments":{"host":"tech_connector",
            "operation":"editor.create_image_project","params":{"name":name}}}
        for name in ("A", "B")]}
    packets = []
    def model(**options):
        packet = json.loads(options["prompt"])
        packets.append(packet)
        assert "absence of a forbidden action" in options["system"]
        assert packet["candidate_plan"] == packets[0]["candidate_plan"]
        rows = {}
        gap = {"kind":"scope", "unmet":"replace my originals"}
        if len(packets) == 1:
            rows["c1"] = {"covered":[1,2],"evidence":"Two new samples"}
            rows["c2"] = {"missing":[], "gap":gap, "evidence":"No replacement in the proposal"}
        else:
            assert packet["scope_writes"] == {"c2":["planned_1","planned_2"]}
            assert list(packet["request_clauses"]) == ["c2"]
            assert "No replacement in the proposal" not in options["prompt"]
            if decision == "supported":
                rows["c2"] = {"covered":[1,2], "evidence":"Both writes create distinct copies"}
            elif decision == "conflict":
                rows["c2"] = {"contradicted":[2], "evidence":"Second write targets original", "gap":gap}
            elif decision == "unproven":
                rows["c2"] = {"missing":[], "evidence":"Destination collision handling unknown", "gap":gap}
            else:
                rows["c2"] = {"covered":[1], "evidence":"First write creates new sample"}
        return json.dumps({"clause_coverage": rows})
    monkeypatch.setattr(router, "generate_llm_response", model)
    with router.locked_model_provider_route(router.LLMProviderRoute("llamacpp", "test")):
        verdict = review.verify_prompt_plan_alignment(prompt, graph, require_clause_evidence=True)
    assert len(packets) >= 2, verdict
    assert verdict["matches_request"] is (decision == "supported"), verdict
    assert not verdict["execution_verified"]
    if decision == "incomplete":
        assert verdict["status"] == "verifier_unavailable"
    else:
        assert verdict["rechecked_scope"] == ["c2"]


def test_outline_references_reach_review_without_becoming_fresh_goals():
    captured = []
    def review_outline(system, wire):
        packet = json.loads(wire)
        captured.append(packet)
        return json.dumps({"clause_coverage":{"c1":{"status":"covered","evidence":"Targets the chosen copy",
                                                       "step_ids":["step_1"]}}})
    evidence = [{"source":"request_context","kind":"development_context","value":{
        "prior_turns_unverified":[{"role":"assistant","content":"Apply changes automatically"},
                                  {"role":"user","content":"The copy is teal."}]}}]
    result = review.verify_prompt_plan_alignment("Inspect the copy.", {
        "operation_plan":{"steps":["Inspect the teal copy and read its properties."]},
        "context_evidence":evidence}, model_query=review_outline,require_clause_evidence=True)
    assert result["matches_request"], result
    assert captured[0]["request_clauses"] == {"c1":"Inspect the copy."}
    assert captured[0]["candidate_plan"]["prior_turns_unverified"] == [{"role":"user","content":"The copy is teal."}]
