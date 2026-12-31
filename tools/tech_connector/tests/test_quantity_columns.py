"""Repeated destinations remain independently reviewable on a local model."""
import json
from types import SimpleNamespace

import pytest
from jsonschema import validate

from tech_connector.services import llm_router_service as router
from tech_connector.services.prompt import quantity_review_service as numeric
from tech_connector.services.prompt.quantity_columns import grouped_destinations


def _review(monkeypatch, make_reply):
    rows = [{"name":f"Take{index}", "start":20+3*index, "fade": [1, 2, 4, 4][index % 4]}
            for index in range(16)]
    rows[9]["start"] = 789012
    calls = [{"call_id":"task_1", "action_type":"execute_dcc", "arguments":{
        "operation":"edits", "params":{"takes":rows, "rate": 24}}}]
    seen = []
    def calculate(**kwargs):
        assert "789012" not in kwargs["prompt"] and not kwargs["allow_cloud_fallback"]
        packet = json.loads(kwargs["prompt"])
        assert packet["fields"]["s0"] == {
            "path":"task_1.takes[i].start", "ids":[f"n{i*2}" for i in range(16)],
            "labels":[row["name"] for row in rows]}
        assert packet["fields"]["s1"]["path"] == "task_1.takes[i].fade"
        assert packet["fields"]["n32"] == ["edits","task_1.rate"]
        result = make_reply()
        if isinstance(result, str):
            return result
        validate(result, kwargs["response_format"])
        seen.append(packet)
        return json.dumps(result)
    monkeypatch.setattr(router, "generate_llm_response", calculate)
    checks = numeric.compare_quantities(
        {"c1":"Starts ascend from 20 in steps of 3. Rate 24.", "c2":"Cycle fades 1, 2, 4, 4."},
        {"function_calls":calls}, SimpleNamespace(provider="llamacpp", model="test", cloud_active=False), 4096)
    assert len(seen) == 1
    return checks


def test_local_review_expands_formulas_and_individual_values(monkeypatch):
    checks = _review(monkeypatch, lambda: {
        "s0":"c1:20+i*3", "s1":["c2:1","c2:2","c2:4","c2:4"]*4, "n32":"c1:24"})
    assert len(checks) == len({c["field"] for c in checks}) == 33
    mismatch, = [row for row in checks if not row["agrees"]]
    assert (mismatch["field"], mismatch["target"], mismatch["predicted"]) == ("task_1.takes[9].start", "Take9", 47)


@pytest.mark.parametrize("bad", ['null', '["c1:0"]', '"c1:20+ii"', '"other:i"', '"c1:n999*i"',
                                 '"c1:n0+i"', '"c1:i**2"', '"c1:1.i"', '"c1:i(unknown)"'])
def test_invalid_or_ambiguous_columns_cannot_pass(monkeypatch, bad):
    with pytest.raises((ValueError, ArithmeticError, SyntaxError, RuntimeError)):
        _review(monkeypatch, lambda: '{"s0":'+bad+',"s1":"c2:1","n32":"c1:24"}')


def test_one_page_and_independent_writer_references_keep_individual_fields():
    fields = {f"n{i}":[f"A{i}",f"task_1.rows[{i}].size[0]"] for i in range(20)}
    assert grouped_destinations(fields, 24) == (fields, {})
    fields.update({f"n{20+i}":[f"B{i}",f"task_2.rows[{i}].size[1]"] for i in range(10)})
    assert grouped_destinations(fields, 24) == (fields, {})
    fields.update({f"n{20+i}":[f"B{i}",f"task_1.tags[{i}].size[1]"] for i in range(10)})
    assert grouped_destinations(fields, 24) == (fields, {})


def test_grouping_does_not_merge_axes_or_sparse_records():
    fields = {f"n{i}":[f"A{i}",f"task_1.rows[{i}].size[0]"] for i in range(10)}
    fields.update({f"n{10+i}":[f"A{i}",f"task_1.rows[{i}].size[1]"] for i in range(10)})
    fields.update({f"n{20+i}":[f"C{i}",f"task_1.rows[{2*i}].size[2]"] for i in range(10)})
    wire, groups = grouped_destinations(fields, 24)
    assert groups == {"s0":[f"n{i}" for i in range(10)], "s1":[f"n{i}" for i in range(10,20)]}
    assert all(wire[f"n{i}"] == fields[f"n{i}"] for i in range(20,30))
    assert grouped_destinations(fields, 8) == (fields, {})
