"""Wire compression must not remove a clause or make a bad review valid."""
import json

import pytest

from tech_connector.services.prompt import prompt_plan_verification_service as review


def check(ids):
    mapping = review._citation_numbers(["planned_1", "planned_11"])
    raw = json.dumps({"clause_coverage":{"c1":{"status":"covered", "evidence":"frame=72", "call_ids":ids}}})
    restored = json.loads(review._restore_citations(raw, mapping))
    return review._normalize_verdict(restored, request_clauses={"c1":"Use frame 72."},
                                      call_ids=["planned_1", "planned_11"])


def test_sparse_call_numbers_preserve_order_and_original_evidence():
    value = check([11, 1])
    assert value["clause_coverage"]["c1"] == dict(status="covered", evidence="frame=72",
                                                  call_ids=["planned_11","planned_1"])
    assert check(["planned_1"])["matches_request"]


@pytest.mark.parametrize("ids", [[0], [2], [True], [1.0], ["1"], [1,1], [1, "planned_1"], []])
def test_forged_citation_does_not_pass(ids):
    with pytest.raises(ValueError):
        check(ids)


@pytest.mark.parametrize("ids", [["step_1"], ["planned_1", "planned_01"], ["planned_1", "planned_1"], []])
def test_other_identifiers_keep_the_full_schema(ids):
    assert review._citation_numbers(ids) == {}


@pytest.mark.parametrize("status", ["covered", "missing", "contradicted"])
def test_wire_verdict_preserves_omissions_and_conflicts(status):
    from jsonschema import Draft202012Validator
    numbers = {1: "planned_1", 10: "planned_10"}
    schema = review._citation_wire_schema({"c1": "Test"}, numbers)
    for branch in schema["properties"]["clause_coverage"]["properties"]["c1"]["oneOf"]:
        assert next(iter(branch["properties"])) == branch["required"][0] == "evidence"
    validate = Draft202012Validator(schema).is_valid
    data = {"clause_coverage": {"c1": {status: [10,1], "evidence": "materials"}}}
    assert validate(data)
    restored = json.loads(review._restore_citations(json.dumps(data), numbers))
    assert restored["clause_coverage"]["c1"] == {
        "evidence": "materials", "status":status, "call_ids": ["planned_10","planned_1"]}
    data["clause_coverage"]["c1"][status] = []
    assert validate(data) == (status != "covered")
    for invalid in ([0], [1,1], ["1"], [True]):
        data["clause_coverage"]["c1"][status] = invalid
        assert not validate(data)
    data["clause_coverage"]["c1"] = {"covered":[1],"missing":[10],"evidence":"X"}
    assert not validate(data)
    assert not validate({"clause_coverage":{}})


def _checked_plan():
    from tech_connector.services.prompt.prompt_execution_context_service import _normalise_idempotent_dcc_calls
    args = {"host": "tech_connector", "operation": "editor.create_image_project",
            "params": {"name": "Sky", "width": 480}}
    return _normalise_idempotent_dcc_calls({
        "mutation_requested": True, "requires_project_mutation": True,
        "function_calls": [{"action_type": "execute_dcc", "arguments": args}]})


def _check_alignment(critic):
    return review.verify_prompt_plan_alignment(
        "Create an image project Sky with width 480. Check its width.", _checked_plan(),
        model_query=critic, fallback_model_query=critic, require_clause_evidence=True)


@pytest.mark.parametrize("kind", ["observation", "delivery"])
@pytest.mark.parametrize("supported", [True, False])
def test_typed_read_disputes_recheck_same_graph_even_without_call_ids(kind, supported):
    seen = []
    missing = {"status": "missing", "call_ids": [], "evidence": f"{kind} [width] missing property"}
    def critic(system, wire):
        packet = json.loads(wire)
        seen.append(packet)
        if len(seen) == 1:
            return json.dumps({"clause_coverage":{
                "c1":{"status":"covered","call_ids":["planned_1"],"evidence":"width=480"}, "c2":missing}})
        assert "planned_checks" in packet and packet["candidate_plan"] == seen[0]["candidate_plan"]
        row = {"status":"covered","call_ids":["planned_2"],"evidence":"width readback"} if supported else missing
        return json.dumps({"clause_coverage":{"c2":row}})
    result = _check_alignment(critic)
    assert len(seen) == 2 and result["matches_request"] is supported
    assert not result["execution_verified"]


@pytest.mark.parametrize("failure", ["schema", "timeout", "malformed", "wrong_reference", "uncited"])
def test_optional_recheck_failure_preserves_the_repairable_gap(failure):
    from tech_connector.services.llama_cpp_service import LocalReplyError
    seen = []
    rejection = {"status": "missing", "call_ids": ["planned_2"], "evidence": "Width check absent."}
    def critic(system, wire):
        packet = json.loads(wire)
        seen.append(packet)
        if len(seen) == 1:
            return json.dumps({"clause_coverage": {
                "c1": {"status": "covered", "call_ids": ["planned_1"], "evidence": "width=480"},
                "c2": rejection}})
        assert packet["candidate_plan"] == seen[0]["candidate_plan"]
        assert packet["disputed_queries"] == {"c2": ["planned_2"]}
        assert rejection["evidence"] not in wire
        if failure == "schema":
            raise LocalReplyError("oneOf")
        if failure == "timeout":
            raise TimeoutError("individual call timed out")
        if failure == "malformed":
            return "{"
        ids = [] if failure == "uncited" else ["planned_1"]
        return json.dumps({"clause_coverage": {"c2": {
            "status": "covered", "call_ids": ids, "evidence": "width=480"}}})

    result = _check_alignment(critic)
    assert result["status"] == "mismatch" and not result["matches_request"]
    assert result["clause_coverage"]["c2"] == rejection
    assert result["missing"][0]["reason"] == rejection["evidence"]
    assert result["review_windows"][-1]["retained_rejection"] == "c2"
    assert not result["execution_verified"] and len(seen) == 3


def test_failed_recheck_does_not_discard_other_valid_rechecks():
    clauses = {"a": "Inspect color", "b": "Verify spacing"}
    packet = {"request_clauses": clauses, "disputed_queries": {"a": ["x"], "b": ["y"]}}
    old = {"a": {"status": "missing", "evidence": "Color omitted", "call_ids": ["x"]},
           "b": {"status": "contradicted", "evidence": "Spacing incorrect", "call_ids": ["y"]}}
    fixed = {"status": "covered", "evidence": "Color checked", "call_ids": ["x"]}
    def primary(system, wire):
        return json.dumps({"clause_coverage": {"a": fixed}})
    def secondary(system, wire):
        assert json.loads(wire)["request_clauses"] == {"b": clauses["b"]}
        return json.dumps({"clause_coverage": {"b": fixed}})
    raw, trace = review._windowed_review(primary, secondary, "", packet, ["x", "y"], (),
                                          prior_rejections=old)
    assert json.loads(raw)["clause_coverage"] == {"a": fixed, "b": old["b"]}
    assert trace[-1]["retained_rejection"] == "b"


@pytest.mark.parametrize("failure", ["primary", "positive", "cancelled", "provider", "deadline"])
def test_cannot_reuse_a_positive_or_ignore_a_required_review(failure):
    from tech_connector.services.llama_cpp_service import LocalReplyError
    packet = {"request_clauses": {"a": "Check size"}}
    previous = {"a": {"status": "covered" if failure == "positive" else "missing",
                      "evidence": "size", "call_ids": ["x"]}}
    def invalid(*args):
        raise LocalReplyError("schema")
    def final(*args):
        if failure == "provider":
            raise RuntimeError("worker mismatch")
        if failure in ("cancelled", "deadline"):
            raise TimeoutError("cancelled" if failure == "cancelled" else "planning deadline reached")
        raise LocalReplyError("schema")
    with pytest.raises((RuntimeError, TimeoutError)):
        review._windowed_review(invalid, final, "", packet, ["x"], (),
                                prior_rejections=None if failure == "primary" else previous)


@pytest.mark.parametrize("initial_error", ["observation", "invalid_id", "schema"])
def test_retry_changes_the_decoder_grammar_without_changing_candidate(monkeypatch, initial_error):
    from tech_connector.services import llm_router_service as router
    from tech_connector.services.llama_cpp_service import LocalReplyError
    seen = []
    def respond(**kw):
        packet = json.loads(kw["prompt"])
        shape = kw["response_format"]["properties"]["clause_coverage"]["properties"]
        seen.append(packet)
        if len(seen) == 1:
            assert "oneOf" in shape["c1"]
            if initial_error == "schema":
                raise LocalReplyError("oneOf")
            return json.dumps({"clause_coverage": {
                "c1": {"covered": [1], "evidence": "width=480"},
                "c2": ({"covered": [23], "evidence": "width read"} if initial_error == "invalid_id"
                       else {"missing": [2], "evidence": "Width read absent"})}})
        if initial_error == "observation" and len(seen) == 2:
            assert "oneOf" in shape["c2"]
            raise LocalReplyError("oneOf")
        assert packet["candidate_plan"] == seen[0]["candidate_plan"]
        assert "review_feedback" in packet
        assert "oneOf" not in json.dumps(shape)
        assert all(set(row["required"]) == {"status", "evidence", "call_ids"} for row in shape.values())
        return json.dumps({"clause_coverage": {k: {
            "status": "covered", "call_ids": ["planned_1" if k == "c1" else "planned_2"],
            "evidence": "width=480"} for k in packet["request_clauses"]}})
    monkeypatch.setattr(router, "generate_llm_response", respond)
    with router.locked_model_provider_route(router.LLMProviderRoute("llamacpp", "local")):
        result = _check_alignment(lambda system, user: review._default_model_query(system, user, guarded=True))
    assert result["matches_request"] and not result["execution_verified"], result
    assert len(seen) == (2 if initial_error == "invalid_id" else 3)
