"""The second review must retain exact inputs and enforce citation checks."""
import json

import pytest

from tech_connector.services import llama_cpp_service, llm_router_service as router
from tech_connector.services.prompt import prompt_plan_verification_service as review


def _plan():
    return {
        "requires_project_mutation": True,
        "function_calls": [
            {"action_type": "execute_dcc", "arguments": {"host": "tech_connector",
             "operation": "editor.create_asset", "params": {"name": "Oak", "type_id": "tc.material",
             "properties": {"roughness": 0.35}}}},
            {"action_type": "query_dcc", "arguments": {"host": "tech_connector",
             "operation": "editor.properties", "params": {"asset_id": {
                 "from_action": "planned_1", "result_path": "asset_id"}}},
             "expected_outcomes": [{"path": "result.roughness", "approx": 0.35, "tolerance": 0.00001}]},
        ],
        "context_evidence": [{"kind": "development_context", "source": "request_context",
                              "value": {"constraints": ["Preserve existing materials."]}}],
    }


REQUEST = "Create material Oak with roughness 0.35. Verify its saved roughness."


def test_invocation_review_is_concise_and_complete_on_both_routes(monkeypatch):
    sent = []

    def capture(**kwargs):
        packet = json.loads(kwargs["prompt"])
        sent.append((kwargs["provider_route"], kwargs["system"], packet, kwargs["response_format"]))
        return json.dumps({"clause_coverage": {
            "c1": {"status": "covered", "evidence": "Oak roughness=0.35", "call_ids": ["planned_1"]},
            "c2": {"status": "covered", "evidence": "result.roughness approx 0.35", "call_ids": ["planned_2"]},
        }})

    monkeypatch.setattr(router, "generate_llm_response", capture)
    monkeypatch.setattr(llama_cpp_service, "verification_timeout", lambda *args: 30)
    routes = [router.LLMProviderRoute("llamacpp", "Qwen4"),
              router.LLMProviderRoute("openai", "gpt-6-astra", cloud_active=True, transport="account")]
    for route in routes:
        with router.locked_model_provider_route(route):
            verdict = review.verify_prompt_plan_alignment(REQUEST, _plan(), require_clause_evidence=True)
            assert verdict["matches_request"], verdict
    assert [row[0] for row in sent] == routes
    assert sent[0][1:] == sent[1][1:]
    _, system, packet, schema = sent[0]
    assert len(system) <= 1150 and "findings" not in system and "match=true" not in system
    assert "clause_coverage" in system and "call_ids" in system
    assert schema["required"] == ["clause_coverage"]
    assert packet["request"] == REQUEST and list(packet["request_clauses"]) == ["c1", "c2"]
    plan = packet["candidate_plan"]
    assert plan["context_evidence"][0]["development_context"] == _plan()["context_evidence"][0]["value"]
    for call, original in zip(plan["function_calls"], _plan()["function_calls"], strict=True):
        assert call["arguments"] == original["arguments"]
    create, read = plan["function_calls"]
    assert read["expected_outcomes"] == _plan()["function_calls"][1]["expected_outcomes"]
    assert read["input_sources"]["asset_id"]["call_id"] == create["call_id"]
    assert create["later_reads"][0]["call_id"] == read["call_id"]


@pytest.mark.parametrize("citation", [[], ["planned_99"], ["planned_2"]])
def test_short_review_still_rejects_invalid_or_read_only_creation_citations(citation):
    def answer(system, prompt):
        return json.dumps({"clause_coverage": {
            "c1": {"status": "covered", "evidence": "Oak material", "call_ids": citation},
            "c2": {"status": "covered", "evidence": "Check roughness", "call_ids": ["planned_2"]},
        }})

    verdict = review.verify_prompt_plan_alignment(
        REQUEST, _plan(), model_query=answer, fallback_model_query=answer, require_clause_evidence=True)
    assert not verdict["matches_request"]

def test_repair_only_skips_unchanged_failed_packets(monkeypatch):
    from tech_connector.services.prompt.plan_completion_service import complete_reviewed_plan
    seen = []

    def reject(**kwargs):
        seen.append(kwargs["prompt"])
        return json.dumps({"clause_coverage": {
            "c1":{"status":"missing","evidence":"missing property","call_ids":["planned_1"],
                  "gap":{"kind":"argument","unmet":"roughness 0.35"}},
            "c2":{"status":"contradicted","evidence":"wrong output","call_ids":["planned_2"],
                  "gap":{"kind":"argument","unmet":"saved roughness"}},
        }})

    monkeypatch.setattr(router, "generate_llm_response", reject)
    monkeypatch.setattr(llama_cpp_service, "verification_timeout", lambda *args: 30)
    def verify(_):
        def check(plan):
            return review.verify_prompt_plan_alignment(REQUEST, plan, require_clause_evidence=True)
        original = check(_plan())
        assert original["status"] == "mismatch", original.get("reason", original)
        assert check(_plan())["status"] == "repeated_proposal"
        for change in ("target", "test", "context"):
            candidate = _plan()
            if change == "target":
                candidate["function_calls"][0]["arguments"]["params"]["name"] = "Maple"
            if change == "test":
                candidate["function_calls"][1]["expected_outcomes"][0]["approx"] = 0.55
            if change == "context":
                candidate["context_evidence"][0]["value"]["constraints"] = ["Use a copy."]
            assert check(candidate)["status"] == "mismatch"
        return original

    with router.locked_model_provider_route(router.LLMProviderRoute("llamacpp", "Qwen4")):
        for n in (1, 2):
            complete_reviewed_plan(_plan(), verify, None, cancelled=lambda: True)
            assert len(seen) == n*4


def test_duplicate_success_still_requires_review(monkeypatch):
    from tech_connector.services.prompt.plan_completion_service import complete_reviewed_plan
    calls = []
    def approve(**kwargs):
        calls.append(1)
        return json.dumps({"clause_coverage": {
            "c1":{"status":"covered","evidence":"Oak roughness=0.35","call_ids":["planned_1"]},
            "c2":{"status":"covered","evidence":"result.roughness approx 0.35","call_ids":["planned_2"]},
        }})
    monkeypatch.setattr(router, "generate_llm_response", approve)
    monkeypatch.setattr(llama_cpp_service, "verification_timeout", lambda *args: 30)
    def verify(plan):
        for _ in range(2):
            result = review.verify_prompt_plan_alignment(REQUEST, plan, require_clause_evidence=True)
            assert result["matches_request"]
        return result
    with router.locked_model_provider_route(router.LLMProviderRoute("llamacpp", "Qwen4")):
        complete_reviewed_plan(_plan(), verify, None)
    assert len(calls) == 2

