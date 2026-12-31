"""Checks the reusable query backend separately from model comprehension."""
import ast
import itertools

from tech_connector.services.project_edit.source import input_coverage, mapping_query as query
from tech_connector.services.prompt.literal_function_probe import observe_literal_calls


def declaration(params):
    return ast.parse(f'def transform({params}) -> dict:\n    """Process data."""\n    return {{}}').body[0]


def proposal(fn, **changes):
    options = query.tools(fn, "")
    reply = {k:v[0] for k,v in options.items()}
    reply.update({"numeric values":True, "complete":True, "evidence":"Example."})
    reply.update(changes)
    return reply


def test_operator_equivalence():
    fn = declaration("prices: dict, ignored: set, n: int")
    for mode, order, domain in itertools.product(query._PROJECT, query._ORDER, ("positive", "nonnegative")):
        reply = proposal(fn, **{
            "source filter":domain, "partition":"exclude ignored, transform keys outside ignored",
            "selection order":order, "maximum entries":"n", "value transform":mode,
            "target sum":"1" if mode.endswith("shares") else "none",
            "infeasible constraints":"raise ValueError"})
        plan = query.resolve(fn, query.tools(fn, ""), ["Example."], reply)
        assert plan
        samples = query.checks(fn, plan, "Example.")
        code = input_coverage.complete_body(fn, "", query.emit(plan))
        for sample in samples:
            row, = observe_literal_calls(code, fn.name, [sample["example"]], check_types=True)
            assert row.observed == sample["expected"], (mode, order, domain, sample)


def test_credit_distribution_and_consensus():
    fn = declaration("cash: float, customers: dict, exempt: set")
    decision = proposal(fn, **{
        "partition":"keep unchanged exempt, transform keys outside exempt",
        "source filter":"positive", "target sum":"cash", "value transform":"equal shares",
        "infeasible constraints":"raise ValueError"})
    reading = {"reported_defect":"none", "arg:cash":"aggregate amount", "arg:exempt":"customers keys"}
    responses = iter((reading, decision, decision))
    plan, _ = query.interpret(fn, "Example.", ["Example."], lambda *args: next(responses))
    args = dict(cash=50.0, customers={"y":5, "b":20, "a":3}, exempt={"b"})
    assert query.evaluate(plan, args) == {"y":15, "b":20, "a":15}
    responses = iter((reading, decision, {**decision, "value transform":"proportional shares"}))
    assert query.interpret(fn, "Example.", ["Example."], lambda *args: next(responses)) is None
    responses = iter((reading, decision, {**decision, "selection order":"key descending"}))

    def resolve_only_dispute(choices):
        assert choices == {"selection order":["key descending", "source"]}
        return {"selection order":"key descending"}

    resolved, _ = query.interpret(fn, "Example.", ["Example."], lambda *args: next(responses),
                                  reconcile=resolve_only_dispute)
    assert resolved["rank by"] == "key descending"
    assert resolved["value transform"] == plan["value transform"]


def test_explicit_group_invariants_outrank_a_symptom():
    from tech_connector.services.prompt.request_evidence import unchanged_groups
    directive = "Keep every prepaid invoice unchanged, then sort the rest."
    request = "Our report omits prepaid invoices. " + directive
    assert unchanged_groups(request, ["prepaid"]) == {"prepaid":directive}
    for ambiguous in ("Never keep prepaid invoices unchanged.", "Keep prepaid unchanged.",
                      "Leave the prepaid input untouched.", "Keep all invoices outside prepaid intact.",
                      "Leave prepaid and wholesale orders unchanged.", "Keep prepaid items unchanged if new."):
        assert not unchanged_groups(ambiguous, ["prepaid", "wholesale"])


def test_untrusted_selections_and_unsupported_shapes():
    fn = declaration("rates: dict")
    for invalid in ({"complete":False}, {"numeric values":False}, {"value transform":"run_code()"},
                    {"evidence":"invented"}, {"target sum":"bad()"}):
        assert not query.resolve(fn, query.tools(fn, ""), ["Example."], proposal(fn, **invalid))
    assert not query.tools(declaration("a: dict, b: dict"), "")
    assert not query.tools(declaration("rates: dict, result: int"), "")
