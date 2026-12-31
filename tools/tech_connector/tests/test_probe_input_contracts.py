"""Check literal reviewer inputs and deterministic collection observations."""
import json
from types import SimpleNamespace

import pytest

from tech_connector.services import project_edit_tool_loop_service as loop
from tech_connector.services.prompt.literal_function_probe import check_probe_binding, observe_literal_calls


def test_trace_view_reductions_and_dict_comprehensions_without_leaking_names():
    source = """def samples(points: dict, banned: set, count: int):
    key = 'outside'
    kept = {key: v for key, v in points.items() if key not in banned}
    ranked = sorted(kept.items(), key=lambda pair: (-pair[1], pair[0]))[:count]
    return {key: v for key, v in ranked}, sum(kept.values()), key, tuple(kept.keys())
"""
    row, = observe_literal_calls(source, "samples", ["samples({'x':3,'a':3,'z':9}, {'z'}, 1)"])
    assert row.observed == "({'a': 3}, 6, 'outside', ('x', 'a'))"


@pytest.mark.parametrize("body", [
    "return d.values()",
    "return dict(d.items())",
    "return sum(d.values(1))",
    "return {k: v for k, v in d.items() for n in d}",
    "return {k: d.pop(k) for k in d.keys()}",
    "return {k: v for k, v in d.items() if forbidden(k)}",
    "local = dict(d)\n    return {k: local.pop(k) for k in local.keys()}",
    "return {i: list(range(50)) for i in range(60)}",
])
def test_view_trace_refuses_escaped_views_unsafe_calls_mutation_and_excess_work(body):
    with pytest.raises(ValueError):
        observe_literal_calls("def sample(d):\n    " + body, "sample", ["sample({'x': 1})"])


@pytest.mark.parametrize("text", [
    "sample([1], 2.3)", "sample([1], True)", "sample((1,), 2)",
    "sample([1])", "sample([1], n=2, extra=False)", "sample([1], n=load())",
])
def test_an_unsupported_function_body_does_not_relax_input_binding(text):
    source = "def sample(values: list[int], n: int): return custom(values, n)"
    with pytest.raises(ValueError):
        check_probe_binding(source, "sample", text)
    check_probe_binding(source, "sample", "sample(n=3, values=[1, 2])")


def test_numeric_promotion_and_optional_inputs_remain_supported():
    source = "def sample(size: float, label: str | None): return size, label"
    row, = observe_literal_calls(source, "sample", ["sample(3, None)"])
    assert row.observed == "(3, None)"


def test_generated_mismatched_examples_cannot_be_evidence_but_raw_probes_can_test_guards():
    source = "def item(n: int):\n    if not isinstance(n, int): raise TypeError()\n    return n"
    example = dict(clause="Use counts", example="item(1.5)", expected="TypeError")
    assert loop._literal_probe_results("Use counts", source, [example], "item") is None
    assert observe_literal_calls(source, "item", ["item(1.5)"])[0].observed == "TypeError"


def _workflow():
    return SimpleNamespace(user_prompt="Double the count.", timeout=30, selected_model="local",
                           status_callback=None, focused_tool_loop_model_calls=1, focused_tool_loop_diagnostics=[])


@pytest.mark.parametrize("operation,disputed", [("+", False), ("-", True)])
def test_malformed_challenge_gets_an_independent_typed_input(monkeypatch, operation, disputed):
    flow = _workflow()
    source = f"def sample(n: int) -> int:\n    return n {operation} n"
    calls = []

    def review(model, payload, **options):
        packet = json.loads(payload)
        calls.append(packet)
        if "proposed_file" in packet:
            return json.dumps(dict(clause_id="c1", line=2, example="sample(1.4)", expected="2.8",
                                   observed="4", status="disputed"))
        assert options["response_format"]["properties"]["arguments"]["properties"]["n"]["type"] == "integer"
        assert "1.4" not in payload and "2.8" not in payload
        return json.dumps(dict(clause_id="c1", arguments={"n": 3}, expected="6"))

    monkeypatch.setattr(loop, "generate_llm_response", review)
    seen = []
    result = loop._challenge_focused_change(flow, "local", [], source, target="sample", reviewed=seen)
    assert bool(result) is disputed
    assert len(calls) == flow.focused_tool_loop_model_calls == 2
    assert seen == [{"clause": flow.user_prompt, "example": "sample(3)"}]
    assert "focused_invalid_review_binding" in flow.focused_tool_loop_diagnostics
    assert "focused_independent_probe_traced" in flow.focused_tool_loop_diagnostics


def test_model_only_dispute_cannot_revise_rules_on_conflicting_predictions(monkeypatch):
    source = "def sample(n: int) -> int:\n    return custom(n)"
    flow = _workflow()

    def review(model, payload, **options):
        if "proposed_file" in json.loads(payload):
            return json.dumps(dict(clause_id="c1", line=2, example="sample(3)", expected="9",
                                   observed="6", status="disputed"))
        assert "custom" not in payload and "expected" not in payload and "observed" not in payload
        return json.dumps({"first": "6"})

    monkeypatch.setattr(loop, "generate_llm_response", review)
    with pytest.raises(ValueError, match="independently corroborated"):
        loop._challenge_focused_change(flow, "local", [], source, target="sample")
    assert "focused_prediction_unconfirmed" in flow.focused_tool_loop_diagnostics
