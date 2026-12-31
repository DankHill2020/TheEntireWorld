"""Provider-neutral review, provenance and recovery. No model or host needed."""
from types import SimpleNamespace

import pytest

from tech_connector.services import reasoning_policy
from tech_connector.services.prompt import plan_completion_service as controller
from tech_connector.services.prompt import prompt_plan_verification_service as review
from tech_connector.services.prompt import quantity_review_service as numeric


def action(key, name, value, *, mcp=False):
    params = {"name": name, "size": value}
    if mcp:
        return {"call_id": key, "action_type":"mcp_call_tool",
                "arguments":{"tool":"adjust", "arguments":params}}
    return {"call_id": key, "action_type":"execute_dcc",
            "arguments":{"host":"fixture", "operation":"adjust", "params":params}}


@pytest.mark.parametrize("provider,context_option", [
    ("llamacpp","_planning_context_limit"), ("ollama","num_ctx"), ("openai",None)])
@pytest.mark.parametrize("mcp",[True, False])
def test_operand_reuse_needs_blind_quantity_review(provider, context_option, mcp):
    route = SimpleNamespace(provider=provider, model="fixture", cloud_active=provider=="openai")
    options = reasoning_policy.review_options(route, limit=8192, output=128)
    expected = {"temperature":0.0, "num_predict":128}
    if context_option:
        expected[context_option] = 8192
    assert options == expected
    prompt = {"c1":"The baseline is 37. Increase Spring by 11 from the baseline."}
    def derive(selected, packet, limit):
        assert selected is route and packet["request_clauses"] == prompt
        assert packet["fields"] == {"n0":["Spring", "planned_1.size"]}
        assert not any(k in packet for k in ("values","proposed","candidate_plan","reason"))
        return [{"clause":"c1","field":"n0","expression":"37+11"}]
    plan = {"function_calls":[action("planned_1", "Spring", 37, mcp=mcp)]}
    proof, = numeric.compare_quantities(prompt, plan, route, 8192, propose=derive)
    assert not proof["agrees"] and proof["predicted"] == 48


@pytest.mark.parametrize("text", ["All requirements are satisfied.", "Health values match requirements",
                                  "height_mismatch", "1920 vs 3s required", "10ms != 20ms"])
def test_contradiction_or_assertion_is_not_positive_evidence(text):
    assert review._inconsistent_coverage({"c1":{"status":"covered", "evidence":text}}) == ["c1"]


@pytest.mark.parametrize("mcp",[True, False])
def test_claim_must_agree_with_cited_target_and_argument(mcp):
    calls = [action("a", "PanelAlpha", 27, mcp=mcp), action("b", "PanelBeta", 35, mcp=mcp)]
    calls.append({"call_id":"c", "action_type":"query_dcc",
                  "arguments":{"params":{"ref":{"from_action":"a"}}}})
    def audit(cited, evidence):
        result = {"matches_request":True,"missing":[],"covered":[],
                  "clause_coverage":{"c1":{"status":"covered","call_ids":[cited],"evidence":evidence}}}
        return review._audit_citations(result, {"c1":"Check PanelAlpha."},
                                       {"function_calls":calls})["matches_request"]
    assert not audit("b", "size=35")
    assert not audit("a", "size=35")
    assert audit("a", "size=27")
    assert audit("a", "size=3 * 9")
    assert audit("c", "Read back the result of a")


def _review(ok, source="scope"):
    return {"matches_request":ok, "status":"verified" if ok else "mismatch",
            "reviewed_request_clauses":{"c1":"Apply the active setting."},
            "reviewed_clause_sources":{"c1":source},
            "clause_coverage":{"c1":{"status":"covered" if ok else "missing"}}}


@pytest.mark.parametrize("mcp",[True,False])
def test_repeated_rejected_graph_skipped_until_new_evidence(mcp):
    def plan(size, **other):
        return {"function_calls":[action("id", "Top", size, mcp=mcp)], **other}
    reviewed = []
    def verify(proposal):
        reviewed.append(proposal)
        return _review("context_evidence" in proposal)
    duplicate = plan(2)
    duplicate["function_calls"][0]["reason"] = "different story"
    proposals = iter([plan(2), duplicate, plan(2, context_evidence=[{"setting":2}])])
    best, result = controller.complete_reviewed_plan(plan(1), verify, lambda *_:next(proposals))
    assert result["matches_request"] and not result["execution_verified"]
    assert reviewed == [plan(1), plan(2), best]
    assert result["plan_completion"]["attempts"][1]["repeated_invocations"]


def test_same_words_from_another_source_do_not_authorize_completion():
    proposals = iter([{"steps":["wrong"]}, {"steps":["confirmed"]}])
    def verify(plan):
        return _review(bool(plan["steps"]), "replacement" if plan["steps"]==["wrong"] else "scope")
    best, result = controller.complete_reviewed_plan({"steps":[]}, verify, lambda *_:next(proposals))
    assert result["matches_request"] and best["steps"] == ["confirmed"]
    assert not result["plan_completion"]["attempts"][0]["accepted"]


def test_recovery_prefers_fresh_errors_and_remembers_cancellation():
    history = [{"reason":"timeout"}, {"reason":"unknown argument"}]
    assert controller.diagnose_stall({}, {}, history)["cause"] == "ungrounded_arguments"
    history.insert(0, {"reason":"permission denied"})
    assert controller.diagnose_stall({}, {}, history)["cause"] == "authorization_or_cancellation"


def test_unavailable_verdict_cannot_grant_completion():
    assert not controller._checked({"status":"unavailable","matches_request":True})["matches_request"]
