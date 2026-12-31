"""Constraints for planning with other editors open. No real model calls."""
from copy import deepcopy

import pytest

from tech_connector.services import llama_cpp_service as worker
from tech_connector.services.dcc_compact_planning_service import (
    _order_optional_fields,
    _request_field_order,
)


def test_low_memory_between_model_calls_recovers_in_the_same_timeout(monkeypatch):
    available = iter([(920, 2300), (1990, 317), (1947, 3080)])
    clock = iter([11, 11, 11.5, 12])
    sleeps = []
    monkeypatch.setattr(worker, "_windows_headroom", lambda: next(available))
    monkeypatch.setattr(worker.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(worker.time, "sleep", sleeps.append)
    metrics, timeout = worker._await_capacity(81)
    assert timeout == 80 and sleeps == [0.5, 0.5]
    assert metrics["memory_wait_ms"] == 1000 and metrics["available_commit_mib"] == 3080


def test_no_model_submission_while_memory_is_exhausted(monkeypatch):
    monkeypatch.setattr(worker, "_windows_headroom", lambda: (512, 800))
    monkeypatch.setattr(worker.http.client, "HTTPConnection", lambda *a, **kw: pytest.fail("Model contact"))
    with pytest.raises(TimeoutError, match="desktop memory"):
        worker.complete("test", "untrusted", "", None, {}, 1)


def test_optional_order_uses_user_phrases_without_changing_validation():
    # Distinct object families, punctuation, nested array and a preceding user turn.
    phrases = _request_field_order({
        "raw_prompt": "use right_limit=4, left limit: 2. Keep the previous lighting.",
        "context_candidates": [{"kind": "development_context", "value": {
            "prior_turns_unverified": [
                {"role":"user", "content":"Photometry: flux 1.50, temperature=4500"},
                {"role":"assistant", "content":"temperature, flux"}]}}]})
    value = {"type":"object", "properties":{
        "left_limit": {"type":"integer"}, "center": {"type":"integer"},
        "right_limit":{"type":"integer"}, "code":{"const":{"left_limit":10, "right_limit":22}},
        "lights":{"type":"array","items":{"oneOf":[{"properties":{
            "temperature":{"minimum":10},"flux":{"type":"number"}}}]}}}, "required":["center"]}
    original = deepcopy(value)
    _order_optional_fields(value, phrases)
    assert original == value
    assert list(value["properties"]) == ["right_limit","center","left_limit","code","lights"]
    assert list(value["properties"]["code"]["const"]) == ["left_limit","right_limit"]
    assert list(value["properties"]["lights"]["items"]["oneOf"][0]["properties"]) == ["flux","temperature"]


def test_coverage_search_does_not_supply_expected_results():
    from tech_connector.services.prompt.behavior_contract_checks import contrast_inputs
    draft = {"parameters":["amount","muted"],"source":"def sample(amount, muted): return 0 if muted else amount"}
    contract = {"inputs":draft["parameters"],"checks":[{"args":[5,False]},{"args":[10,False]}]}
    original = deepcopy(contract)
    proposed = contrast_inputs(draft, contract, ["muted"])
    assert proposed and all(len(v) == 2 and type(v[0]) is int and v[1] is True for v in proposed)
    assert contract == original

