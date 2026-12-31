"""Cross-check operations using synthetic data unrelated to campaign prompts."""
import ast
import json
import pytest
from tech_connector.services.project_edit.source import record_flow as rf

FN = ast.parse("def render(clip: dict, weights: dict) -> dict: pass").body[0]
COLS = ("track", "level")
MENU = rf._menu(COLS, ["weights"])


@pytest.mark.parametrize("operation", list(MENU))
def test_operator_emits_observable_code(operation):
    step = (*MENU[operation], 2)
    program = rf.Flow("clip", "samples", COLS, (step,))
    code, checks = rf.checks(FN, program, "Transform samples")
    assert "def render" in code and len(checks) >= 6


def test_order_is_observable_and_code_and_reader_must_agree(monkeypatch):
    stages = (("multiply", 1, "weights", 1), ("distinct first", 1, "", None))
    program = rf.Flow("clip", "samples", COLS, stages, (("mute", True),), (("gain", 1),))
    args = {"clip":{"samples":[(1,2),(2,2)]}, "weights":{1:4,2:3}}
    assert rf.evaluate(program, args)["samples"] == [(1,8),(2,6)]
    reverse = rf.Flow("clip", "samples", COLS, stages[::-1])
    assert rf.evaluate(reverse, args)["samples"] == [(1,8)]
    code, checks = rf.checks(FN, program, "Process. Leave mute intact.", ["Leave mute intact."])
    assert checks[-1]["clause"] == "Leave mute intact."
    monkeypatch.setattr(rf, "emit", lambda _: "return clip")
    with pytest.raises(ValueError, match="differential"):
        rf.checks(FN, program, "Process.")


def test_refuse_unbound_programs_and_disagreements():
    layout = {"record_argument":"clip", "nested_lists":{"samples":COLS}}
    request = "Use weights and sort the samples. Raise KeyError for absent entries."
    def select(operation="multiply level by weights[track]", fallback="KeyError", field=None, issue=None):
        def infer(guide, packet, schema):
            if "proposal" in json.loads(packet):
                return {"complete":not issue, "issues":[issue] if issue else []}
            if "bypass_if_equal" in schema["properties"]:
                return {"bypass_if_equal":[], "set_on_return":[field] if field else []}
            if "fallback" in schema["properties"]:
                return dict(fallback=fallback, evidence="1234", invalid_bound="unspecified")
            return dict(stages=[{"operation":operation}, {"operation":"sort ascending on level"}])
        return rf.interpret(FN, request, layout, infer)
    assert select()
    assert not select(fallback="literal")
    assert not select("imagined")
    assert not select("sort descending on level")
    assert not select(field={"field":"guess", "literal":"0"})
    assert not select(issue="missing sort")


def test_only_grounded_lookup_defaults_reach_review():
    request = "Multiply level by weights for each track. Use 3 for missing weights. Sort by level."
    layout = {"record_argument":"clip", "nested_lists":{"samples":COLS}}
    def design(evidence):
        def infer(guide, packet, schema):
            if "bypass_if_equal" in schema["properties"]:
                return dict(bypass_if_equal=[], set_on_return=[])
            if "stages" in schema["properties"]:
                return dict(stages=[{"operation":"multiply level by weights[track]"},
                                    {"operation":"sort ascending on level"}])
            if "fallback" in schema["properties"]:
                return dict(fallback="3", evidence=evidence, invalid_bound="unspecified")
            return dict(complete=True, issues=[])
        return rf.interpret(FN, request, layout, infer)
    assert design("The missing value is 3") is None
    flow = design("Use 3 for missing weights.")
    assert rf.evaluate(flow, {"clip":{"samples":[(1,4),(2,1)]}, "weights":{1:2}}) == {
        "samples":[(2,3),(1,8)]}
    rf.checks(FN, flow, request)


def test_incomplete_observations_cannot_certify_a_program(monkeypatch):
    from tech_connector.services.prompt import literal_function_probe as observer
    original = observer.observe_literal_calls
    monkeypatch.setattr(observer, "observe_literal_calls", lambda *a, **kw: original(*a, **kw)[:-1])
    flow = rf.Flow("clip", "samples", COLS, (("absolute value", 1, "", None),))
    with pytest.raises(ValueError, match="differential"):
        rf.checks(FN, flow, "Make levels absolute.")


def test_reference_expansion_uses_available_resources_instead_of_row_cutoff():
    flow = rf.Flow("clip", "samples", COLS, (("partition", 1, "weights", 1),))
    args = {"clip":{"samples":[(2,511)]}, "weights":{2:2}}
    assert rf.evaluate(flow, args)["samples"] == [(2,2)] * 255 + [(2,1)]
