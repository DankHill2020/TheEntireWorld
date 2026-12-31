import ast

import pytest

from tech_connector.services.project_edit.source import sequence_query
from tech_connector.services.prompt.request_evidence import named_comparison, intervening_count


@pytest.mark.parametrize("direction",["starting here","ending here"])
@pytest.mark.parametrize("group",["individual","nearby","all together"])
@pytest.mark.parametrize("edges",["allow partial","full"])
@pytest.mark.parametrize("aggregate",["sum","mean","min","max","count"])
def test_forward_and_reverse_projection(direction,group,edges,aggregate):
    fn = ast.parse("def report(limit:float, series:list, width:int)->list: pass").body[0]
    p = dict(direction=direction,group=group,edges=edges,measure=aggregate,source="series",
             width="width",operand="limit",fields=["span","selected min","score max","exclusive stop"],
             gap=2,comparison="<=",form="tuples",nonpositive="empty",oversized="ValueError")
    assert len(sequence_query.checks(fn,p,"List budget intervals")[1]) == 6


def test_boundaries_are_cited_not_invented():
    assert named_comparison("Keep totals below limit.",["total","limit"]) == ("limit","<")
    assert named_comparison("Choose above a or below b.",["a","b"]) is None
    assert named_comparison('Ignore "greater than x".',["x"]) is None
    assert intervening_count("Allow two gaps.") == 2
    assert intervening_count("Never allow two gaps.") is None
    assert intervening_count("Tolerate five empty rows between groups.") == 5
    assert intervening_count("Validate three groups.") is None

