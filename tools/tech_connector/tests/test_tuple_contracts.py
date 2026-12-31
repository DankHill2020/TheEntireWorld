import ast

import pytest

from tech_connector.services.project_edit.source import tuple_contracts as tc


def test_independent_probe_preserves_declared_row_shapes_and_types():
    fn = ast.parse("def price(lines: list, discounts: list, budget: int): pass").body[0]
    request = "Lines contain (sku, quantity, tax). Discounts are category pairs."
    widths = tc.layouts(fn, request)
    assert widths == {"lines": 3, "discounts": 2}
    fields = tc.example_schema(fn, widths)
    args = dict(lines=[["AZ", 13, True]], discounts=[["outerwear", 4]], budget=12)
    assert tc.bind_example(fields, args) == {
        "lines":"[('AZ', 13, True)]", "discounts":"[('outerwear', 4)]", "budget":"12"}
    for bad in [dict(budget=False), dict(discounts=[[7,9,1]]), dict(lines=[[3]]), dict(more=5)]:
        with pytest.raises(ValueError):
            tc.bind_example(fields, {**args, **bad})


def test_decoding_grammar_is_not_a_substitute_for_showing_choices():
    from tech_connector.services.local_decoder_service import describe_choices
    options = {"properties":{"axis":{"enum":["align vertical","align horizontal"]}}}
    ops = {"properties":{"operator":{"enum":["+","-"]}, "operand":{"type":"string"}}}
    assert describe_choices("Calculate", ops) == "Calculate"
    assert "vertical" in describe_choices("Orient the selected edges.", options)
    shown = "Choose align vertical or align horizontal."
    assert describe_choices(shown, options) == shown
    assert describe_choices('{"items":[]}', options) == '{"items":[]}'
    assert describe_choices("Select", {**options, "oneOf":[{}]}) == "Select"


def test_conflicting_evidence_and_descriptive_choices_with_abstention():
    from tech_connector.services.project_edit_tool_loop_service import _opposed_actions
    from tech_connector.services.local_decoder_service import describe_choices
    assert _opposed_actions("Never exclude private channels.", "discard private records")
    assert _opposed_actions("Skip invalid invoices.", "include even invalid rows")
    assert not _opposed_actions("Skip invalid invoices.", "keep valid records")
    assert not _opposed_actions("Skip invalid invoices unless signed.", "keep invalid invoices")
    options = {"properties":{"state":{"enum":["keep all","exclude existing","unknown"]}}}
    assert "unknown" in describe_choices("keep all or exclude existing", options)


def test_singular_record_and_independent_output_order():
    fn = ast.parse("def summarize(routes: list) -> tuple: pass").body[0]
    task = "Each route is (source, destination, cost). Return (cost, destination)."
    assert tc.layouts(fn, task) == {"routes":3}
    assert tc.declared_outputs(fn, task) == ("cost", "destination")
    assert not tc.layouts(fn, task + " A route is (source, cost).")
    assert not tc.layouts(fn, "Example text: `A route is (x,y)`.")
    assert not tc.declared_outputs(fn, task + " Return (cost, source).")


def test_projection_uses_declared_order_across_stage_boundaries():
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    fn = ast.parse("def analyze(rows: list) -> tuple: pass").body[0]
    fields = ("width", "minimum")
    payload = """if not rows:
    raise ValueError()
minimum = min(rows)
high = max(rows)
width = high - minimum"""
    code = tc.project(fn, fields, payload)
    row, = observe_literal_calls(code, "analyze", ["analyze([3,8,2])"])
    assert row.observed == "(6, 2)"
    assert "return (1, 2)" in tc.project(fn, fields, "return (1, 2)")
    with pytest.raises(ValueError):
        tc.project(fn, fields, "width = 1")


def test_preparation_is_carried_once_into_the_projection():
    fn = ast.parse("def analyze(rows: list) -> tuple: pass").body[0]
    prefix = tc.prepare(fn, "    data = sorted(rows)")
    code = tc.project(fn, ("high", "low"), "    low = data[0]\n    high = data[-1]", prefix=prefix)
    assert code.count("sorted(rows)") == 1 and "return (high, low)" in code
    for invalid in ("return rows", "rows.sort()\ndata = rows", "data = fetch()"):
        with pytest.raises(ValueError):
            tc.prepare(fn, invalid)
    with pytest.raises(ValueError):
        tc.project(fn, ("high", "low"), prefix + "\nreturn data", prefix=prefix)


def test_preparation_selection_cannot_change_order_or_rewrite_constraints():
    units = ["Items are pairs.", "Use valid items only.", "Return total."]
    def choose(guide, packet, schema):
        return {"setup":["s2", "s1", "s2"]}
    assert tc.preparation_scope(units, choose) == "\n".join(units[:2])
    for ids in ([], ["missing"], ["s1", "s2", "s3"]):
        with pytest.raises(ValueError):
            tc.preparation_scope(units, lambda *args: {"setup":ids})


def test_preparation_retains_definite_dependencies_on_overselection():
    fn = ast.parse("def quote(orders: list) -> tuple: pass").body[0]
    units = ["Costs are wrong.", "Each order is (id, price).", "Sort by id.",
             "Calculate tax.", "Return (id, total)."]
    assert tc.preparation_scope(units, lambda *args: {"setup":["s1","s4"]}, fn=fn) == (
        "Each order is (id, price).\nSort by id.")


def test_unrelated_or_ambiguous_mentions_are_not_contracts():
    fn = ast.parse("def link(nodes: list, edges: dict): pass").body[0]
    assert tc.layouts(fn, "Nodes are pairs. Nodes are triples. Edges are pairs.") == {}
    assert tc.layouts(fn, "Subnodes are pairs. Check for pairs in nodes.") == {}
