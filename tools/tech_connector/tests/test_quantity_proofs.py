"""A retry may reuse a calculation, never a previous verdict."""
from types import SimpleNamespace

import pytest

from tech_connector.services.prompt import quantity_review_service as numeric


ROUTE = SimpleNamespace(model="test", provider="llamacpp", cloud_active=False)


@pytest.mark.parametrize("second,confirms", [("2*9+6", False), ("9+9", True), ("2*9+1", False)])
def test_valid_arithmetic_alone_cannot_replace_final_setting(second, confirms):
    plan = {"function_calls":[writer("Sheet", width=24)]}
    request = {"c1":"Make Sheet two columns of nine units, then add six for the margin."}
    def derive(route, data, limit):
        assert "24" not in str(data) and "18" not in str(data)
        return [{"clause":"c1", "field":"n0", "expression":second if "scope" in data else "2*9"}]
    checks = numeric.compare_quantities(request, plan, ROUTE, 4096, propose=derive)
    assert checks[0]["basis"] == "inferred_formula"
    def confirm():
        numeric.confirm_disputed_quantities(checks, request, plan, ROUTE, 4096, propose=derive)
    if confirms:
        confirm()
        assert checks[0]["basis"] == "corroborated_formula"
    else:
        with pytest.raises(ValueError, match="Independent readers disagree"):
            confirm()
        assert checks[0]["basis"] == "inferred_formula"


def writer(name, **values):
    return {"call_id": "planned_1", "action_type": "execute_dcc", "arguments": {
        "host": "fixture", "operation": "measure", "params": {"name": name, **values}}}


@pytest.mark.parametrize("change_contribution", [False, True])
def test_blind_confirmation_rederives_the_chain_without_prior_amounts(change_contribution):
    request = {"c1": "Start Strip at seven, Fold is twice Strip, Book is Fold plus Strip."}
    entries = [writer("Strip", width=7), writer("Fold", width=14), writer("Book", width=456),
               writer("Spare", width=88)]
    for i, call in enumerate(entries, 1):
        call["call_id"] = f"planned_{i}"
    plan = {"function_calls": entries}

    def derive(route, data, limit):
        assert not any(value in str(data) for value in ("456", "21", "14", "7", "88", "2*Strip"))
        if "scope" in data:
            assert list(data["fields"]) == ["n0", "n1", "n2"]
            # A matching total cannot excuse disagreement about the inputs.
            return [{"field": f"n{i}", "clause": "c1", "expression": e} for i,e in
                    enumerate(("8" if change_contribution else "7", "2*7", "7+2*7"))]
        return [{"clause": "c1", "field": f"n{i}", "expression": expr, "symbol": key, "formula": symbolic}
                for i,(key, expr, symbolic) in enumerate((
                    ("Strip", "7", "7"), ("Fold", "2*7", "2*Strip"),
                    ("Book", "2*7+7", "Fold+Strip")))]

    checks = numeric.compare_quantities(request, plan, ROUTE, 4096, propose=derive)
    def confirm():
        numeric.confirm_disputed_quantities(checks, request, plan, ROUTE, 4096, propose=derive)
    if change_contribution:
        with pytest.raises(ValueError, match="Independent readers disagree"):
            confirm()
        assert checks[-1]["basis"] == "inferred_formula"
    else:
        confirm()
        assert checks[-1]["basis"] == "corroborated_formula"


def test_calculation_survives_literal_substitution_reordered_arguments_and_inserted_read():
    seen = []
    clauses = {"a": "Use a height of 3 and a width of 4 times the height."}

    def calculate(route, data, limit):
        seen.append(data)
        return [{"clause": "a", "field": key, "expression": "4*3" if path.endswith(".width") else "3"}
                for key, (_, path) in data["fields"].items()]

    def check(*calls):
        return numeric.compare_quantities(clauses, {"function_calls": calls}, ROUTE, 4096, propose=calculate)

    token = numeric._review_cache.set({})
    try:
        assert all(row["agrees"] for row in check(writer("Book", width=12, height=3)))
        # Both numbers now occur in the request. A known disagreement must
        # still block the plan, even after the writer has been renumbered.
        renamed = writer("Book", height=3, width=4)
        renamed["call_id"] = "planned_2"
        read = {"call_id": "planned_1", "action_type": "query_dcc", "arguments": {}}
        width, height = check(read, renamed)
        assert width["field"] == "planned_2.width" and not width["agrees"] and width["predicted"] == 12
        assert height["field"] == "planned_2.height" and height["agrees"]
        assert all(row["agrees"] for row in check(writer("Book", height=3, width=12)))
        assert len(seen) == 1
        renamed["arguments"]["params"]["width"] = 12
        renamed["arguments"]["host"] = "other"
        check(read, renamed)
        renamed["arguments"]["operation"] = "resize"
        check(read, renamed)
        assert len(seen) == 3
    finally:
        numeric._review_cache.reset(token)


@pytest.mark.parametrize("before,after", [
    ({"asset_id":"first"}, {"asset_id":"second"}),
    ({"mode":"local"}, {"mode":"world"}),
    ({"object_id":12}, {"object_id":15}),
    ({"from_action":"planned_1", "result_path":"id"}, {"from_action":"planned_2", "result_path":"id"}),
])
def test_same_label_is_not_proof_of_same_target(before, after):
    seen = []
    def calculate(route, data, limit):
        seen.append(data)
        return [{"clause":"a", "field":"n0", "expression":"4*3"}]
    token = numeric._review_cache.set({})
    try:
        for context in [before, after]:
            numeric.compare_quantities({"a":"Width is four times 3."},
                {"function_calls":[writer("Same", width=12, destination=context)]},
                ROUTE, 4096, propose=calculate)
        assert len(seen) == 2
    finally:
        numeric._review_cache.reset(token)


def test_linked_equations_use_only_independent_operands_even_with_many_destinations(monkeypatch):
    params = {f"channel{i}": 999 for i in range(12)}
    clauses = {"a": "; ".join(f"channel{i} = Mix.base * {i}" for i in range(12)), "b": "base = 6"}
    calls = [writer("Mix", base=1234, **params)]
    evaluated = []
    evaluate = numeric.evaluate_transition

    def count(expr, env):
        evaluated.append(expr)
        return evaluate(expr, env)

    monkeypatch.setattr(numeric, "evaluate_transition", count)
    checks = numeric.compare_quantities(clauses, {"function_calls": calls}, ROUTE, 4096,
                                        propose=lambda *_: pytest.fail("Unnecessary model call"))
    assert len(evaluated) == len(checks) == 13
    assert [check["predicted"] for check in checks] == [i*6 for i in range(12)] + [6]
    assert not any(check["agrees"] for check in checks)
    assert checks[1]["formula"] == "n0 * 1" and checks[-1]["symbol"] == "n0"


@pytest.mark.parametrize("formula", [
    "a=b; b=a", "a=unknown+1; b=3", "b=3; a=b**2", "a=b(); b=3",
    "a=3; b=n0*2", "a=b*2", "a=4; b=2 a", "a=2; a=3; b=a*2",
])
def test_explicit_proof_declines_unresolved_or_unsafe_dependencies(formula):
    fields = numeric._fields([writer("Mix", a=7, b=9)])
    assert numeric._explicit_equations({"a": formula}, fields) is None


def test_shared_property_requires_an_unambiguous_reference():
    second = writer("B", height=12)
    second["call_id"] = "planned_2"
    fields = numeric._fields([writer("A", height=4), second])
    assert numeric._explicit_equations({"a": "A.height=4; B.height=height*3"}, fields) is None
    checks = numeric._explicit_equations({"a": "A.height=4; B.height=A.height*3"}, fields)
    assert len(checks) == 2 and all(check["agrees"] for check in checks)
