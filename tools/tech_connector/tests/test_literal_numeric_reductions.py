"""The focused reviewer interprets bounded data only and labels model-only evidence."""
import json
from types import SimpleNamespace

import pytest

from tech_connector.services import project_edit_tool_loop_service as loop
from tech_connector.services.prompt.literal_function_probe import observe_literal_calls


def _read(body, example="aggregate([1, 2])"):
    source = "def aggregate(values):\n    " + body
    return observe_literal_calls(source, "aggregate", [example])[0].observed


def test_dictionary_views_have_the_same_read_semantics_as_direct_iteration():
    data = "aggregate({'air': 8, 'sea': 4, 'land': -1})"
    assert _read("return sum(v for k, v in values.items() if k != 'air')", data) == "3"
    assert _read("return sum(v for v in values.values() if v > 0)", data) == "12"
    assert _read("return sum(values[k] for k in values.keys())", data) == "11"
    for bad in ("values.pop('x').values()", "values.keys(2)", "(values.values() if False else [])"):
        with pytest.raises(ValueError):
            _read(f"return sum(n for n in {bad})", "aggregate({})")


def test_boolean_generator_short_circuits_without_exposing_an_iterator():
    assert _read("return any(x[0] > 0 for x in values)", "aggregate([[1], []])") == "True"
    assert _read("return all(x[0] > 0 for x in values)", "aggregate([[0], []])") == "False"
    assert _read("return all(x > 0 for x in values)", "aggregate([])") == "True"
    assert _read("return any(x > 0 for x in values.values())", "aggregate({'a':0})") == "False"
    with pytest.raises(ValueError):
        _read("return any(x > 0 for x in values if values.pop())")


def test_numeric_reductions_with_filter_and_tuple_unpacking():
    body = "return sum(max(0, min(a, b)) for a, b in values if abs(a) < 10)"
    assert _read(body, "aggregate([(3, 5), (8, 1.5), (-1, 2), (15, 9)])") == "4.5"
    assert _read(body, "aggregate([(10, 4)])") == "0"
    assert _read("return max(sum(row) for row in values)", "aggregate([[3, 2], [7, 1]])") == "8"
    assert _read("return min(max(row) for row in values)", "aggregate([[3, 2], [7, 1]])") == "3"


@pytest.mark.parametrize(("body", "example"), [
    ("return sum(min(row) for row in values)", "aggregate([['b', 'a']])"),
    ("return sum(min(row) for row in values)", "aggregate([{1: 2}])"),
    ("return sum(min(row) for row in values)", "aggregate([[]])"),
    ("return sum(min(x, 0) for x in values)", "aggregate([1e999])"),
    ("return sum(max(x, 0) for x in range(3))", "aggregate([])"),
    ("return sum(max(x, 0) for x in values if values.pop())", "aggregate([])"),
    ("return sum(max(x, lookup()) for x in values)", "aggregate([])"),
    ("return sum(round(x) for x in values)", "aggregate([])"),
    ("return sum(min(x, default=2) for x in values)", "aggregate([])"),
    ("return sum(x for values[0] in values)", "aggregate([])"),
    ("return sum(max(x, y) for x in values for y in values)", "aggregate([])"),
    ("return any(max(x, 0) for x in values)", "aggregate([])"),
    ("return sum(abs(x) for x in values)", "aggregate([1e16])"),
    ("return sum(abs(x) for x in values)", "aggregate([" + "0," * 129 + "])"),
])
def test_no_new_side_effects_iterators_or_unbounded_work(body, example):
    with pytest.raises(ValueError):
        _read(body, example)


def test_finite_reduction_beyond_legacy_step_threshold():
    body = "return sum(" + "abs(" * 25 + "x" + ")" * 25 + " for x in values)"
    assert _read(body, "aggregate([" + "1," * 100 + "])") == "100"


@pytest.mark.parametrize(("source", "example"), [
    ("def aggregate(values, min):\n    return sum(min(x, 3) for x in values)", "aggregate([4], 1)"),
    ("def min(x):\n    return 42\ndef aggregate(values):\n    return sum(min(x, 3) for x in values)",
     "aggregate([4])"),
    ("def aggregate(values):\n    if False:\n        max = 0\n    return sum(max(x, 3) for x in values)",
     "aggregate([4])"),
    ("def aggregate(values):\n    return sum(min(min, 3) for min in values)", "aggregate([4])"),
])
def test_never_resolve_shadowed_calls(source, example):
    with pytest.raises(ValueError):
        observe_literal_calls(source, "aggregate", [example])


@pytest.mark.parametrize("count", [1, 2])
def test_model_only_agreement_is_labelled(monkeypatch, count):
    task = SimpleNamespace(user_prompt="Keep the value.", selected_model="local", timeout=30,
                           focused_tool_loop_diagnostics=[])
    source = "def keep(x):\n    return helper(x)"
    probes = [dict(clause=task.user_prompt, example=f"keep({x})", expected=str(x))
              for x in (1, 2)][:count]

    def reply(model, payload, **kwargs):
        if count == 2:
            return json.dumps({"first": {"line": 2, "observed": "1"},
                               "second": {"line": 2, "observed": "2"}})
        return json.dumps(dict(clause_id=next(iter(json.loads(payload)["clauses"])), line=2,
                               example="keep(1)", expected="1", observed="1", status="no_counterexample"))

    monkeypatch.setattr(loop, "generate_llm_response", reply)
    assert loop._challenge_focused_change(task, "local", {}, source, probes, target="keep") == ""
    assert task.focused_tool_loop_diagnostics == ["focused_review_model_prediction_only"]


def test_numeric_trace_disagrees_with_overconfident_reviewer(monkeypatch):
    task = SimpleNamespace(user_prompt="Total the positive balances.", selected_model="local",
                           timeout=30, focused_tool_loop_diagnostics=[])
    source = "def total(balances):\n    return sum(min(0, amount) for amount in balances)"
    monkeypatch.setattr(loop, "generate_llm_response", lambda *args, **kwargs: json.dumps({
        "clause_id": "c1", "line": 2, "example": "total([2, -3])",
        "expected": "2", "observed": "2", "status": "no_counterexample"}))
    finding = loop._challenge_focused_change(task, "local", [], source, target="total")
    assert '"observed": "-3"' in finding
    assert task.focused_tool_loop_diagnostics == ["focused_source_prediction_contradicted"]


def test_trace_restores_scope_after_generator():
    assert _read('size = sum(abs(x) for x in values)\n    return size, len(values)') == "(3, 2)"
