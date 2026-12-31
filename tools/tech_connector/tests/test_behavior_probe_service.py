"""Shared rule planning regressions. No bridge, model server or production assets."""
import itertools

import pytest

from tech_connector.services.prompt import behavior_probe_service as probes
from tech_connector.services.prompt import prompt_execution_context_service as planner


def _sample(expected, **values):
    return {"inputs": values, "expected": expected}


@pytest.mark.parametrize("text", [
    "globals()", "open('bad')", "m.__class__", "1 if True else unknown",
    "lambda: m", "sum(x for x in m)", "2 ** 999999", "5 ** m",
    "m * 'x'", "[m] * 999999", "m % (1 / 0)", "m.__index__()",
    "1 if m else __import__('os')", "'%1234567890s' % 'x'",
])
def test_untrusted_formulas_never_execute(text):
    with pytest.raises((ValueError, ArithmeticError)):
        probes.evaluate_transition(text, {"m": 1})


def test_staged_proposal_uses_the_previous_value_and_keeps_original_inputs():
    inputs = {"ids":[3,1,2]}
    result = probes.probe_behavior("Return the first two elements in sorted order.", ["ids"], "pair",
        [_sample([1,2], **inputs)], {}, candidate="a = sorted(ids)\na = a[:2]\nreturn a", attempts=1)
    assert result["status"] == "examples_passed"
    assert inputs == {"ids":[3,1,2]}
    assert probes.evaluate_transition(result["expression"], {"ids":[5,4,1]}) == [1,4]
    assert not result["execution_verified"] and not result["execution_requested"]


def test_unseen_boundary_invalidates_prior_perfect_result():
    seen = []
    def generate(system, packet, **kw):
        seen.append(packet)
        return {"expression":"value > threshold"}
    result = probes.probe_behavior("Return whether the level reaches the threshold.",
        ["value","threshold"], "predicate",
        [_sample(False,value=1,threshold=3),_sample(True,value=9,threshold=3)], {},
        generate=generate, validation_cases=[_sample(True,value=3,threshold=3)])
    assert len(seen)==1 and "examples" not in seen[0]
    assert result["status"]=="examples_passed"
    assert result["initial_validation_failures"]==1
    assert result["attempts"][-1]["strategy"]=="repair_validation_failure"
    assert probes.evaluate_transition(result["expression"], {"value":5,"threshold":5}) is True


def test_bad_holdout_cannot_be_silently_accepted():
    result = probes.probe_behavior("Read the signal", ["signal"], "state",
        [_sample(False,signal=False)], {}, candidate="signal", attempts=1,
        validation_cases=[_sample(True,signal=False)])
    assert result["status"]=="validation_failed" and "expression" not in result


def test_boolean_zero_is_not_false_and_missing_input_is_not_an_observation():
    result = probes.probe_behavior("Read the mode", ["mode"], "enabled", [_sample(False,mode=0)],
                                   {}, candidate="0", attempts=1)
    assert result["status"] == "unresolved"
    with pytest.raises(ValueError):
        probes.probe_behavior("Read the signal", ["signal"], "state", [_sample(True,mode=1)], {})


def test_counterexample_repair_retains_the_entire_request():
    question = "Read a stream. Remove spaces at the ends and capitalize the result."
    packets = []
    def generate(system, packet, **kw):
        packets.append(packet)
        return {"expression":"upper(strip(raw))"}
    result = probes.probe_behavior(question, ["raw"], "result",
        [_sample("A",raw=" a "),_sample("Z",raw="z")], {}, candidate="strip(raw)", generate=generate)
    assert result["status"]=="examples_passed"
    assert packets[0]["request"] == question
    assert packets[0]["closest"]["counterexamples"][0]["observed"] == "a"


def test_exhaustive_gate_can_be_reconstructed_without_another_call():
    examples = [_sample((a or b) and not c, a=a, b=b, c=c)
                for a,b,c in itertools.product((True,False), repeat=3)]
    result = probes.probe_behavior("Permit either signal except during reset.", ["a","b","c"], "permit",
        examples, {}, candidate="a", attempts=1)
    assert result["status"]=="examples_passed"
    assert result["attempts"][-1]["strategy"]=="compose_transitions"
    for case in examples:
        assert probes.evaluate_transition(result["expression"], case["inputs"]) is case["expected"]


def test_narrow_recovery_keeps_external_conditions(monkeypatch):
    question = "Only process the copy when unlocked. Remove blank entries."
    def generate(system, packet, **kw):
        assert packet["request"] == question and packet["preserved_work"] == ["Copy input"]
        return {"c2":{"observe":"No blank entries remain", "method":"Filter unlocked copies"}}
    monkeypatch.setattr(planner, "_model_json", generate)
    assert planner._outcome_steps(question, {"c2":"Remove blank entries."}, {}, narrow=True,
                                  preserved=["Copy input"])["c2"]["objective"] == "Filter unlocked copies"


def test_bounded_reducer_rejects_large_ranges_nested_scopes_and_leaking_names():
    rule = "sum(v for v in range(start, end) if v > 0)"
    assert probes.evaluate_transition(rule, {"start":-1, "end":4}) == 6
    with pytest.raises(ValueError, match="256"):
        probes.evaluate_transition(rule, {"start":-1, "end":99999})
    for bad in ("sum(x for x in range(2)) + x", "sum(x for x in range(x))",
                "sum(sum(y for y in range(x)) for x in range(4))"):
        with pytest.raises(ValueError):
            probes.evaluate_transition(bad, {})


def test_program_lowering_preserves_return_order_and_input_scope():
    code = ("def apply(x, y):\n    a, b = x, y\n    a, b = b, a\n"
            "    if a < b:\n        return a\n    return b")
    expr = probes._inline_steps(code, ["x","y"])
    assert probes.evaluate_transition(expr, {"x":1, "y":3}) == 1
    assert probes.evaluate_transition(expr, {"x":7, "y":3}) == 3
    with pytest.raises(ValueError):
        probes._inline_steps("x = 2; return x", ["x"])


def test_no_example_only_success_when_the_model_returned_no_valid_program():
    rows = [_sample(i, signal=i) for i in range(8)]
    result = probes.probe_behavior("Inspect the signal", ["signal"], "value", rows, {},
                                   candidate="unknown(signal)", attempts=1)
    assert result["status"] == "unresolved" and "expression" not in result


def test_public_probe_is_read_only_and_uses_existing_entitlement_check():
    from tech_connector.api import TechConnectorHeadlessAPI
    class Headless:
        settings = {}
        checks = 0
        def _require_unlocked(self):
            self.checks += 1
    api = Headless()
    result = TechConnectorHeadlessAPI.plan_behavior(api, "Subtract two inputs", inputs=["x","y"],
        output="difference", cases=[_sample(4,x=7,y=3)], candidate="x-y",
        validation_cases=[_sample(-5,x=3,y=8)])
    assert api.checks == 1
    assert result["status"] == "examples_passed" and not result["execution_verified"]


def test_reading_a_value_does_not_perform_a_requested_change():
    from tech_connector.services.prompt.prompt_plan_verification_service import _outline_citation_gap
    request = "Expose duration and compile both classes."
    steps = {"s": "Read the current value and verify compilation. | Duration is exposed."}
    assert _outline_citation_gap(request, steps, ["s"], "")
    steps["s"] = "Inspect the current members then expose duration and compile both classes."
    assert not _outline_citation_gap(request, steps, ["s"], "")


def test_compound_requirements_are_rejoined_only_when_all_have_methods(monkeypatch):
    question = "Write a median helper that returns zero on empty input."
    def generate(system, packet, **kw):
        assert packet["request"] == question
        assert list(packet["outcomes"].values()) == ["Write a median helper", "that returns zero on empty input."]
        return {"c1_part0": {"observe":"Median matches", "method":"Order and choose middle."},
                "c1_part1": {"observe":"Empty input gives zero", "method":"Guard empty sequences."}}
    monkeypatch.setattr(planner, "_model_json", generate)
    result = planner._outcome_steps(question, {"c1":question}, {})
    assert result["c1"]["objective"] == "Order and choose middle. Guard empty sequences."


def test_build_must_be_performed_even_when_the_expected_result_mentions_compilation():
    from tech_connector.services.prompt.prompt_plan_verification_service import _outline_citation_gap
    clause = "Expose the speed and compile the controller."
    steps = {"s":"Make the speed editable. | Compilation succeeds."}
    assert "compile" in _outline_citation_gap(clause, steps, ["s"], "")


def test_focused_steps_remove_orphan_joiners_but_preserve_original_context(monkeypatch):
    prompt = "Lock the canvas and keep selection and visibility unchanged."
    def generate(system, packet, **kw):
        assert packet["request"] == prompt
        assert packet["outcomes"] == {"c1":"Lock the canvas", "c2":"keep selection and visibility unchanged."}
        return {key:{"method":"Apply the constraint", "observe":"Check the state"}
                for key in packet["outcomes"]}
    monkeypatch.setattr(planner, "_model_json", generate)
    result = planner._outcome_steps(prompt, {"c1":"Lock the canvas and",
                                              "c2":"keep selection and visibility unchanged."}, {})
    assert set(result) == {"c1","c2"}


def test_tested_rule_survives_a_failed_outline_retry(monkeypatch):
    hint = {"inputs":["x"], "output":"normalized", "expression":"abs(x)"}
    seen = []
    def generate(system, packet, **kw):
        seen.append(packet.get("behavior_hint"))
        if len(seen) == 1:
            return {}
        return {"c1":{"method":"Take absolute value", "observe":"Magnitude is positive or zero"}}
    monkeypatch.setattr(planner, "_model_json", generate)
    result = planner._outcome_steps("Normalize.", {"c1":"Normalize."}, {}, behavior_hint=hint)
    assert seen == [hint, hint] and result["c1"]["objective"] == "Take absolute value"


def test_failed_behavior_contract_cannot_reach_execution():
    from tech_connector.api import TechConnectorHeadlessAPI
    contract = {"inputs":["x"]}
    class Headless:
        def plan_development(self, prompt, **kwargs):
            assert kwargs["behavior_contract"] == contract
            return {"ok":False, "status":"behavior_unresolved"}
        def execute_action_graph(self, *args, **kwargs):
            pytest.fail("Blocked plan must not execute")
    result = TechConnectorHeadlessAPI.build_development(Headless(), "Update a field",
        host="unreal", approved=True, behavior_contract=contract)
    assert result["status"] == "behavior_unresolved"


def test_cancelled_probe_makes_no_calls():
    report = probes.probe_behavior("Calculate a value", ["a"], "x", [_sample(1,a=1)], {},
                                   cancelled=lambda: True, generate=lambda *_: pytest.fail("cancelled"))
    assert report["status"]=="cancelled" and report["attempts"]==[]
