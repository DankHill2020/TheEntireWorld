"""Blind arithmetic comparison cannot disappear as a request gets larger."""

from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest

from tech_connector.services import llm_router_service as router
from tech_connector.services.prompt import quantity_review_service as quantities


_ROUTE = SimpleNamespace(provider="llamacpp", model="test", cloud_active=False)


def _writer(values, host, ident="planned_1"):
    if host == "mcp":
        return {"action_type": "mcp_call_tool", "call_id": "mcp_1", "arguments": {
            "tool": "colors", "server": "demo", "port": 41123, "arguments": values}}
    return {"action_type": "execute_dcc", "call_id": ident, "arguments": {
        "host": host, "operation": "colors", "params": values}}


@pytest.mark.parametrize("host", ["unreal", "blender", "maya", "tech_connector", "mcp"])
def test_collection_count_reaches_semantic_review_without_becoming_a_scalar(host):
    rows = [{"name":f"Track{i}","gain":0.4} for i in range(3)]
    plan = {"function_calls":[_writer({"tracks":rows},host)]}
    clauses = {"a":"Arrange two active tracks."}
    counts = quantities.collection_review(clauses, plan)
    assert counts == [{"clause":"a","phrase":"two active tracks","requested":2,
                       "candidate_labels":["Track0","Track1","Track2"]}]
    for instruction in ("Set two tracks to four.", "Add two seconds to tracks.",
                        "Make two active tracks with gain 0.5.", "Use three samples."):
        assert not quantities.collection_review({"a":instruction},plan)
    assert not quantities.collection_review(clauses,{"function_calls":[_writer({"tracks":rows,"count":3},host)]})


@pytest.mark.parametrize("host", ["unreal", "blender", "maya", "tech_connector", "mcp"])
@pytest.mark.parametrize("size", [32, 33, 64])
def test_every_component_is_compared_on_both_sides_of_prior_cutoff(monkeypatch, host, size):
    rows = [{"name": f"Layer{i}", "color": [2 * i, 15, 10]} for i in range(size)]
    rows[-1]["color"][2] = 987654
    plan = {"function_calls": [_writer({"layers": rows}, host)]}
    original = copy.deepcopy(plan)
    seen = []

    def reply(**kwargs):
        assert "987654" not in kwargs["prompt"] and "41123" not in kwargs["prompt"]
        assert not kwargs["allow_cloud_fallback"]
        packet = json.loads(kwargs["prompt"])
        assert set(packet["fields"]) == {"s0", "s1", "s2"}
        assert packet["fields"]["s2"]["ids"][-1] == f"n{3*size-1}"
        seen.append(packet)
        return json.dumps({"s0": "c1:2*i", "s1": "c1:15", "s2": "c1:10"})

    monkeypatch.setattr(router, "generate_llm_response", reply)
    checks = quantities.compare_quantities(
        {"c1": "For each layer, use twice its zero-based index, 15, and 10."}, plan, _ROUTE, 16384)
    assert len(seen) == 1 and len(checks) == len({row["field"] for row in checks}) == 3 * size
    mismatch, = [row for row in checks if not row["agrees"]]
    ident = plan["function_calls"][0]["call_id"]
    assert mismatch["field"] == f"{ident}.layers[{size-1}].color[2]"
    assert (mismatch["predicted"], mismatch["proposed"]) == (10, 987654)
    assert plan == original


def _pages(monkeypatch, answers):
    calls = [_writer({"name": f"Layer{i}", "x": 7654321, "y": 98765}, "other", f"planned_{i+1}")
             for i in range(50)]
    context = {"prior_turns_unverified": [{"role": "user", "content": "Measure every layer from 12."}]}
    seen = []
    prompt = {"c1": "Set each channel to that value. Double the first X. Halve the last Y."}

    def reply(**kwargs):
        packet = json.loads(kwargs["prompt"])
        assert "7654321" not in kwargs["prompt"] and "98765" not in kwargs["prompt"]
        assert len(packet["related_fields"]) == 100
        assert packet["request_clauses"] == prompt
        assert packet["prior_turns_unverified"] == context["prior_turns_unverified"]
        assert "earlier_user_details" not in packet
        assert len(packet["fields"]) <= quantities._REVIEW_WIDTH
        assert set(kwargs["response_format"]["required"]) == set(packet["fields"])
        seen.extend(packet["fields"])
        return json.dumps(answers(packet["fields"]))

    monkeypatch.setattr(router, "generate_llm_response", reply)
    results = quantities.compare_quantities(prompt, {"function_calls": calls,
        "context_evidence": [{"development_context": context}]}, _ROUTE, 16384)
    assert seen == [f"n{i}" for i in range(100)]
    return {r["field"]: r for r in results}


def test_pages_resolve_forward_and_backward_operands_before_comparison(monkeypatch):
    links = {"n0": "c1:n98*2", "n99": "c1:n1/2"}
    checks = _pages(monkeypatch, lambda keys: {k: links.get(k, "c1:12") for k in keys})
    assert len(checks) == 100
    assert checks["planned_1.x"]["predicted"] == 24
    assert checks["planned_50.y"]["predicted"] == 6
    assert checks["planned_50.y"]["formula"] == "n1/2"


@pytest.mark.parametrize("invalid", ["cycle", "null_operand", "unbound", "truncated", "timeout"])
def test_page_failures_never_return_partial_or_cached_proofs(monkeypatch, invalid):
    def answer(keys):
        links = {"n0": "c1:n98*2", "n98": {"cycle": "c1:n0", "null_operand": None,
                 "unbound": "c1:n123456"}.get(invalid, "c1:12")}
        if "n98" in keys and invalid == "timeout":
            raise TimeoutError("Stopped before final page")
        return {k: links.get(k, "c1:12") for k in keys if not (invalid == "truncated" and k == "n99")}

    token = quantities._review_cache.set({})
    try:
        with pytest.raises(TimeoutError if invalid == "timeout" else ValueError):
            _pages(monkeypatch, answer)
        assert not quantities._review_cache.get()
    finally:
        quantities._review_cache.reset(token)


def test_context_overflow_is_explicit_and_never_dispatches(monkeypatch):
    plan = {"function_calls": [_writer({"channels": [4321] * 250}, "unreal")]}
    monkeypatch.setattr(router, "generate_llm_response", lambda **kw: pytest.fail("no capacity"))
    with pytest.raises(ValueError, match="context window"):
        quantities.compare_quantities({"c1": "Set 250 channels to 12."}, plan, _ROUTE, 128)


def test_repeating_a_literal_does_not_skip_a_whole_batch(monkeypatch):
    # Every candidate value appears in the request, but the per-target rule still matters.
    params = {"layers": [{"name": f"L{i}", "gain": 7} for i in range(108)]}
    monkeypatch.setattr(router, "generate_llm_response", lambda **kw: '{"s0":"c1:7+3*i"}')
    checks = quantities.compare_quantities({"c1": "Begin at 7 and add 3 for each next layer."},
        {"function_calls": [_writer(params, "maya")]}, _ROUTE, 16384)
    assert len(checks) == 108
    assert checks[0]["agrees"] and all(not c["agrees"] for c in checks[1:])


def test_read_only_mcp_and_transport_metadata_are_not_writer_destinations():
    call = _writer({"value": 3}, "mcp")
    assert quantities._fields([{**call, "action_type": "mcp_read_tool"}]) == {}
    assert quantities._fields([call]) == {"n0": ("colors", "mcp_1.value", 3)}


def test_explicit_equations_can_cover_more_than_one_hundred_without_inference():
    values = {f"axis{i}": 54321 for i in range(120)}
    prompt = {"c1": "; ".join(f"axis{i}=2*{i}" for i in range(120))}
    checks = quantities.compare_quantities(prompt, {"function_calls": [_writer(values, "other")]},
        _ROUTE, 16384, propose=lambda *_: pytest.fail("unnecessary call"))
    assert len(checks) == len(values) and checks[-1]["predicted"] == 238
    assert not any(c["agrees"] for c in checks)
