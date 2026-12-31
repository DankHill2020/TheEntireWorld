import ast
from itertools import product

import pytest

from tech_connector.services.project_edit.source import input_coverage, range_projection as rp
from tech_connector.services.prompt.literal_function_probe import observe_literal_calls

FN = ast.parse('def measure(periods: list, outages: list, total: int) -> list:\n    """Measure uptime."""\n    pass').body[0]
SPEC = "Periods are (machine, begin, finish). Outages are pairs. Use half-open integer bounds."


def test_algebra_preserves_semantics_for_each_projection():
    for measure, order, keep, output in product(rp.MEASURES, rp.ORDERS, rp.FILTERS, rp.OUTPUTS):
        plan = dict(rows="periods", mask="outages", upper="total", evidence=SPEC,
                    measure=measure, keep=keep, output=output, order=order, complete=True)
        code = input_coverage.complete_body(FN, "", rp.emit(plan, FN, SPEC))
        probes = rp.checks(plan, FN, SPEC)
        observed = observe_literal_calls(code, "measure", [p["example"] for p in probes], check_types=True)
        assert [r.observed for r in observed] == [p["expected"] for p in probes]


def test_unavailable_and_invented_operations():
    plan = dict(rows="periods", mask="outages", upper="total", evidence=SPEC,
                measure="covered", keep="any_overlap", output="attach_length", order="source", complete=True)
    data = dict(periods=[("server", 2, 9), ("backup", 0, 2)], outages=[(3, 6), (5, 7)], total=10)
    assert rp.interpret(plan, data) == [("server", 2, 9, 4)]
    assert rp.interpret(dict(plan, output="length", measure="uncovered", keep="every"), data) == [3, 2]
    for wrong in [dict(mask="periods"), dict(order="random"), dict(evidence="made up"), dict(complete=False)]:
        with pytest.raises(ValueError):
            rp.emit({**plan, **wrong}, FN, SPEC)
    assert not rp.tools(FN, SPEC.replace("half-open", "closed"))
