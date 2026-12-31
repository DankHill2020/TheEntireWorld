"""Small interface regressions. Campaign prompts and answers are kept outside the product."""
import pytest

from tech_connector.services.prompt import freeform_behavior_service as service
from tech_connector.services import llm_router_service as router
from tech_connector.services.prompt import behavior_challenge_service as challenges
from tech_connector.services.prompt import behavior_contract_checks as contracts



@pytest.mark.parametrize(("formula", "expected"), [
    ("min(7, 9) * 3 / 4", 5.25),
    ("max(0, 8 - 7 // 2)", 5),
    ("round(abs(-1.75) % 1, 1)", 0.8),
])
def test_numeric_hypotheses_use_bounded_arithmetic(formula, expected):
    assert contracts.predicted_value({"calculation": formula}, "result") == expected


@pytest.mark.parametrize("text", [
    "sum([1, 2])", "hidden + 1", "round(x)", "abs.__call__(-2)",
    "True + 1", "10**100000", "1 / 0", "1e309", "max(1, mode=2)",
    "1 if True else missing", "'3'", "", "2" * 129, "1+",
])
def test_disallow_non_arithmetic_or_unbounded_predictions(text):
    with pytest.raises(ValueError):
        contracts.predicted_value({"calculation": text}, "result")


def test_declared_types_do_not_turn_text_or_numbers_into_flags():
    request = "render(title: str, gain: float, muted: bool). Adjust count (non-negative integer)."
    d = contracts.declared_scalars(request)
    assert d == {"title": "string", "gain": "number", "muted": "boolean", "count": "integer"}
    assert contracts.compatible_inputs(d, ["gain", "title", "muted", "count"], [1, "False", False, 0])
    assert not contracts.compatible_inputs(d, ["count"], [True])
    assert not contracts.compatible_inputs(d, ["muted"], ["False"])
    assert not contracts.compatible_inputs(d, ["muted"], [1])
    assert contracts.declared_scalars("a (number), a (boolean)") == {}
    assert contracts.declared_scalars("Convert an integer to a string.") == {}


def test_untyped_examples_cannot_override_a_declared_signature():
    def predict(model, instruction, packet, *, schema):
        assert packet["declared_types"] == {"visible": "boolean"}
        return {"rules": {"c1": "invert"}, "inputs": ["visible"], "returns": "boolean",
                "checks": [{"arguments": [value], "result": False} for value in ["False", 0, True]]}

    proposal = contracts.derive("Invert visible (boolean).", {"c1": "invert"}, "local", predict)
    assert [item["args"] for item in proposal["checks"]] == [[True]]


def test_predictor_distinguishes_text_from_numeric_checks():
    from jsonschema import Draft202012Validator

    def predict(model, instruction, packet, *, schema):
        check = Draft202012Validator(schema["properties"]["checks"]["items"])
        assert not check.is_valid({"arguments": [1], "calculation": "3/4 // explanation"})
        assert not check.is_valid({"arguments": [1], "result": "3/4"})
        assert check.is_valid({"arguments": [1], "calculation": "min(3,4)/4"})
        assert check.is_valid({"arguments": [1], "literal_text": "3/4"})
        return {"inputs": ["x"], "rules": {"c1": "format"}, "returns": "text",
                "checks": [{"arguments": [x], "literal_text": f"{x}/4"} for x in (1, 2, 3)]}

    contract = contracts.derive("Format the value.", {"c1": "format"}, "local", predict)
    assert [test["value"] for test in contract["checks"]] == ["1/4", "2/4", "3/4"]


def test_predictor_keeps_literal_results_and_excludes_bad_calculations():
    def predict(model, instruction, packet, *, schema):
        assert set(packet) == {"request", "clauses"}
        return {"rules": {"first": "scale"}, "inputs": ["a"], "returns": "number",
                "checks": [{"arguments": [1], "calculation": "3/4"},
                           {"arguments": [2], "result": 1.5},
                           {"arguments": [3], "calculation": "3/0"}]}

    contract = contracts.derive("Scale a quantity.", {"first": "scale"}, "local", predict)
    assert [c["value"] for c in contract["checks"]] == [.75, 1.5]
    assert contracts.predicted_value({"result": "3 / 4"}, "result") == "3 / 4"
    assert contracts.predicted_value({"outcome": [10, 20]}, "outcome") == [10, 20]


@pytest.fixture
def no_contradictions(monkeypatch):
    """Keep generation-only fixtures independent of semantic review responses."""
    def clear(*args, **kwargs):
        return {"status": "reviewed", "issues": [], "probe": "unsupported"}
    monkeypatch.setattr(challenges, "challenge_draft", clear)



@pytest.mark.parametrize("source", [
    "def draft(x): return game.archive(x)",
    "def draft(x): return math.retime(x)",
    "def draft(x): return {'is_compiled': True, 'target': x}",
    "def draft(x): return 12",
    "def draft(x):\n    return x\n    return 5",
    "def draft(x): return x\ndraft(2)",
    "def draft(x):\n    import os\n    return os.getcwd()",
    "def draft(x): return ...",
    "def draft(x): return x.__dict__",
    "def draft(x): pass",
])
def test_structural_rejection(source):
    with pytest.raises(ValueError):
        service.inspect_draft(source)


def test_library_and_no_auto_execution():
    data = service.inspect_draft("def shift(x): return math.ceil(1 / x)")
    assert data["source"].startswith("import math\n")
    assert data["parameters"] == ["x"]


def test_prompt_only_api_retries_with_no_answer_or_host(monkeypatch, no_contradictions):
    from tech_connector.api import TechConnectorHeadlessAPI
    class Api:
        settings = {"planning_model":"local-test"}
        checked = False
        def _require_unlocked(self):
            self.checked = True
    api = Api()
    calls = []
    def generate(**kwargs):
        calls.append(kwargs)
        assert kwargs["model"] == "local-test"
        assert kwargs["allow_cloud_fallback"] is False
        assert kwargs["provider_route"].cloud_active is False
        if len(calls) == 1:
            assert kwargs["response_format"] and "draft" not in kwargs["prompt"]
            return {"inputs": ["x"], "returns": "magnitude", "rules": {"c1": "absolute value"},
                    "checks": [{"arguments": [n], "result": abs(n)} for n in (-3, 0, 4)]}
        assert "checks" not in kwargs["prompt"] and "arguments" not in kwargs["prompt"]
        if len(calls) == 2:
            return "def resolve(x): return undefined(x)"
        return "def resolve(x): return abs(x)"
    monkeypatch.setattr(router,"generate_llm_response",generate)
    prompt = "Show the magnitude of a signed quantity."
    draft = TechConnectorHeadlessAPI.plan_behavior(api,prompt)
    assert draft["contract_status"] == "inferred"
    assert api.checked and len(calls) == 3 and draft["status"] == "draft"
    assert all(prompt in row["prompt"] for row in calls)
    assert not draft["execution_verified"] and not draft["execution_requested"]
    assert "undefined" in calls[-1]["system"]
    with pytest.raises(ValueError):
        TechConnectorHeadlessAPI.plan_behavior(api,prompt,inputs=["x"])


def test_cancelled_before_generation(monkeypatch):
    monkeypatch.setattr(router,"generate_llm_response",lambda **kw: pytest.fail())
    result = service.draft_behavior("Draft a transform.", {}, cancelled=lambda:True)
    assert result["status"] == "cancelled"


def test_model_inferred_design_cannot_replace_prompt(monkeypatch, no_contradictions):
    prompt = "Reverse an ordered sequence."
    design = {"inputs":["items"], "returns":"reversal", "transitions":["reverse"], "host_steps":[]}
    monkeypatch.setattr(service,"infer_contract",lambda *a: design)
    def generate(**kwargs):
        assert prompt in kwargs["prompt"] and "reversal" in kwargs["prompt"]
        return "def reverse(items): return items[::-1]"
    monkeypatch.setattr(router,"generate_llm_response",generate)
    result = service.draft_behavior(prompt,{},strategy="contract")
    assert result["inferred"] == design and result["status"] == "draft"
    assert not result["execution_verified"]


def test_static_review_flags_and_library_checks():
    code = "def collect(rows, limit, frozen):\n    rows.append(limit)\n    return rows"
    risks = service._coverage_risks("Collect while updating.", service.inspect_draft(code))
    assert any("in-place" in s for s in risks)
    assert any("frozen" in s for s in risks)
    code = "def work(x):\n    import re\n    return re.findall('a',x)"
    assert service.inspect_draft(code)["source"].startswith("import re\n")
    with pytest.raises(ValueError):
        service.inspect_draft(code.replace("findall","bogus"))


def test_repair_keeps_original_obligations_and_detects_no_progress(monkeypatch, no_contradictions):
    calls = []
    def repeat(**kw):
        calls.append(kw)
        return "def amount(x, active): return x"
    monkeypatch.setattr(router, "generate_llm_response", repeat)
    prompt = "Clear the value when disabled."
    result = service.draft_behavior(prompt, {})
    assert len(calls) == 5
    assert "prior_draft" not in calls[3]["prompt"]
    assert prompt in calls[3]["prompt"]
    assert result["attempts"][2]["independent"]
    assert prompt in calls[1]["prompt"]
    assert "active" in calls[1]["prompt"]
    assert result["review_flags"] and "repeat" in result["attempts"][-1]["error"]
    assert not result["execution_verified"]


def test_clauses_retained_when_repair_fixes_omission(monkeypatch, no_contradictions):
    attempts = iter(["def grow(x): return x + 2", "Check elapsed time.", "def grow(x, dt): return x + 2 * dt"])
    monkeypatch.setattr(router, "generate_llm_response", lambda **kw: next(attempts))
    result = service.draft_behavior("Grow by two per second.", {})
    assert len(result["attempts"]) == 2
    assert result["parameters"] == ["x", "dt"]
    assert not result["review_flags"]
    assert result["status"] == "draft" and not result["execution_verified"]


def test_cancel_during_design_suppresses_partial_result(monkeypatch):
    calls = []
    def generate(**kwargs):
        calls.append(kwargs)
        return "Design for the requested update"
    monkeypatch.setattr(router, "generate_llm_response", generate)
    result = service.draft_behavior("Compute a running sum.", {}, strategy="design",
                                    cancelled=lambda: bool(calls))
    assert len(calls) == 1 and result["status"] == "cancelled"
    assert "source" not in result and "design" not in result["attempts"][0]


def test_contract_uses_only_local_model_and_story(monkeypatch):
    import json
    prompt = "Add two numbers."
    def generate(**kw):
        assert not kw["allow_cloud_fallback"] and not kw["provider_route"].cloud_active
        packet = json.loads(kw["prompt"])
        assert set(packet) == {"request", "clauses"}
        assert packet["request"] == prompt
        return json.dumps({"inputs": ["a", "b"], "returns": "sum", "host_steps": [],
                           "transitions": {k: "add" for k in packet["clauses"]}})
    monkeypatch.setattr(router, "generate_llm_response", generate)
    proposal = service.infer_contract(prompt, {"secret": "never exported"})
    assert proposal["inputs"] == ["a", "b"]


def test_static_collapse_of_independent_inputs():
    for source in (
        "def f(a, b): return min(a, max(b, a))",
        "def f(a): return a-a",
        "def f(a):\n    if a: return 7\n    return 7",
    ):
        assert service._coverage_risks("Compute the output.", service.inspect_draft(source))


def test_review_without_reference_data(monkeypatch, no_contradictions):
    from tech_connector.api import TechConnectorHeadlessAPI
    class Api:
        settings = {"model":"offline"}
        def _require_unlocked(self):
            pass
    previous = "def sign(x): return x"
    calls = []
    def generate(**kw):
        assert not kw["allow_cloud_fallback"]
        assert previous in kw["prompt"]
        calls.append(kw)
        if len(calls) == 1:
            return "Return the sign of the number."
        return "def sign(x): return (x>0)-(x<0)"
    monkeypatch.setattr(router, "generate_llm_response", generate)
    result = TechConnectorHeadlessAPI.plan_behavior(Api(), "Return the sign.", candidate=previous)
    assert len(calls) == 2
    assert result["source"] != previous
    assert not result["execution_verified"]


def test_unchanged_failures_switch_to_reconstruction(monkeypatch, no_contradictions):
    replies = iter(["def f(x): return api.fake(x)"] * 2 +
                   ["Use built-in arithmetic.", "def double(x): return x*2"])
    monkeypatch.setattr(router, "generate_llm_response", lambda **kw: next(replies))
    result = service.draft_behavior("Double the quantity.", {})
    assert [a["strategy"] for a in result["attempts"]] == ["direct", "transition", "design"]
    assert result["selected_attempt"] == 3
    assert not result["execution_verified"]


def test_model_probe_rejects_statically_clean_wrong_calculation(monkeypatch):
    import json
    prompt = "Compute twice the input."
    proposed = iter(["def double(x): return x+x+x", "Use two copies of x.",
                     "def double(x): return x+x"])
    def local(**kw):
        assert kw["provider_route"].cloud_active is False
        assert kw["allow_cloud_fallback"] is False
        assert prompt in kw["prompt"]
        if not kw["response_format"]:
            return next(proposed)
        packet = json.loads(kw["prompt"])
        assert "expected" not in packet
        if "draft" in packet:
            assert "probe" not in packet and packet["independent_notes"] == {"c1": "multiply by two"}
            return json.dumps({"clauses": {"c1": "OK"}})
        assert set(packet) == {"requirements", "parameters", "request"}
        return json.dumps({"clauses": {"c1": "multiply by two"},
                           "probe": {"args": [5], "outcome": 10}})
    monkeypatch.setattr(router, "generate_llm_response", local)
    result = service.draft_behavior(prompt, {})
    assert result["selected_attempt"] == 2
    first, second = result["attempts"]
    assert not first["risks"]
    assert first["review"]["probe"] == "disagreement"
    assert first["review"]["observation"]["observed"] == 15
    assert second["review"]["probe"] == "consistent"
    assert not result["execution_verified"] and result["status"] == "draft"


def test_reviewer_cannot_omit_clauses(monkeypatch):
    def generate(**kw):
        if kw["response_format"]:
            return '{"clauses":{}}'
        return "def shifted(x): return x+1"
    monkeypatch.setattr(router, "generate_llm_response", generate)
    result = service.draft_behavior("Shift the value. Retain the original.", {})
    assert result["review_status"] == "unavailable" and result["review_flags"]
    assert not result["execution_verified"]


def test_reviewer_does_not_invoke_unrestricted_functions():
    draft = service.inspect_draft("def f(items): return items.pop()")
    def respond(*args, schema):
        assert "probe" not in schema["properties"]
        return {"clauses": {"c1": "mutates the input"}}
    checked = challenges.challenge_draft("Read the end", {"c1": "read"}, draft, "stub", respond)
    assert checked["probe"] == "unsupported" and checked["issues"]


def test_comparison_type_conflict_is_reviewed():
    draft = service.inspect_draft('def trim(s): return s.split() if s > 0 else []')
    assert any("numeric comparison" in s for s in service._coverage_risks("Split a string", draft))


def test_cancel_pending_review(monkeypatch):
    def local(**kw):
        if kw["response_format"]:
            return '{"clauses":{}}'
        return "def f(x): return x+1"
    monkeypatch.setattr(router, "generate_llm_response", local)
    calls = iter([False, False, False, True])
    result = service.draft_behavior("Increment by one.", {}, cancelled=lambda: next(calls))
    assert result["status"] == "cancelled"
    assert "source" not in result and "review" not in result["attempts"][0]


def test_repeated_proposal_restarts_without_prior_draft(monkeypatch, no_contradictions):
    prompt = "Disable the adjustment when the switch is off."
    calls = []
    def generate(**kw):
        calls.append(kw)
        if len(calls) in (2, 4):
            return "Check the switch before making an adjustment."
        if len(calls) == 5:
            return "def increment(x, switch): return x+1 if switch else x"
        return "def increment(x, switch): return x+1"
    monkeypatch.setattr(router, "generate_llm_response", generate)
    result = service.draft_behavior(prompt, {})
    assert result["selected_attempt"] == 3
    assert result["attempts"][1]["duplicate"]
    assert result["attempts"][2]["independent"]
    assert all("prior_draft" not in call["prompt"] and "def increment" not in call["prompt"]
               and prompt in call["prompt"] for call in calls[-2:])
    assert not result["review_flags"] and not result["execution_verified"]


def test_descriptive_prediction_is_rechecked_blind_and_cached():
    schema_calls = []
    def respond(model, system, packet, *, schema):
        schema_calls.append(tuple(schema["properties"]))
        if "result" in schema["properties"]:
            assert set(packet) == {"request", "inputs"}
            assert packet["inputs"] == {"width": 3}
            assert schema["properties"]["result"]["anyOf"][0]["type"] == "number"
            return {"result": 9}
        if "draft" in packet:
            return {"clauses": {"c1": "OK"}}
        assert "draft" not in packet
        return {"clauses": {"c1": "Area"}, "probe": {"args": [3], "outcome": "square area"}}
    cache = {}
    def review(source):
        return challenges.challenge_draft("Find square area.", {"c1": "Find square area."},
                                          service.inspect_draft(source), "stub", respond, cache=cache)
    rejected = review("def area(width): return width * 2")
    accepted = review("def area(width): return width * width")
    assert rejected["probe"] == "disagreement" and accepted["probe"] == "consistent"
    assert schema_calls.count(("result",)) == 1
    assert schema_calls.count(("clauses", "probe")) == 1


def test_abstention_is_not_a_counterexample():
    def respond(model, system, packet, *, schema):
        if "result" in schema["properties"]:
            return {"result": None}
        if "draft" in packet:
            return {"clauses": {"c1": "OK"}}
        return {"clauses": {"c1": "Compare"}, "probe": {"args": [2], "outcome": "large"}}
    result = challenges.challenge_draft("Is it large?", {"c1": "Compare"},
                                        service.inspect_draft("def f(x): return x > 9"), "stub", respond)
    assert result["scalar_retry"] == "boolean"
    assert result["probe"] == "inconclusive" and not result["issues"]


def test_cancel_between_prediction_and_review(monkeypatch):
    calls = []
    def local(**kw):
        calls.append(kw)
        if kw["response_format"]:
            return '{"clauses":{"c1":"triple"},"probe":{"args":[2],"outcome":6}}'
        return "def triple(x): return 3*x"
    monkeypatch.setattr(router, "generate_llm_response", local)
    result = service.draft_behavior("Triple the number.", {}, cancelled=lambda: len(calls) == 2)
    assert len(calls) == 2 and result["status"] == "cancelled"
    assert "source" not in result and "review" not in result["attempts"][0]


@pytest.mark.parametrize("replacement,probe,reason", [
    ("def f(n, flag): return n+2", "consistent", "static findings"),
    ("def f(n): return sum([n, 2])", "unsupported", "Lost the ability"),
])
def test_model_approval_cannot_hide_regressions(monkeypatch, replacement, probe, reason):
    replies = iter(["def f(n): return n+1", "Recompute the amount", replacement])
    reviews = iter([
        {"status": "concerns", "probe": "disagreement", "issues": ["wrong", "incomplete"]},
        {"status": "reviewed", "probe": probe, "issues": []},
    ])
    monkeypatch.setattr(challenges, "challenge_draft", lambda *a, **kw: next(reviews))
    monkeypatch.setattr(router, "generate_llm_response", lambda **kw: next(replies))
    result = service.draft_behavior("Increase the existing amount.", {}, attempts=2)
    assert result["selected_attempt"] == 1
    assert reason in result["attempts"][1]["retained_reason"]
    assert result["review_status"] == "concerns" and not result["execution_verified"]


def test_improved_static_coverage_can_outweigh_unsupported_probe():
    old = {"risks": ["Unused arguments: enabled"], "review": {"probe": "inconclusive"}}
    new = {"risks": [], "review": {"probe": "unsupported"}}
    assert service._selection_guard(old, new) is None


def test_request_local_predictions_are_not_shared_between_stories():
    draft = service.inspect_draft("def f(n): return n+1")
    seen, cache = [], {}
    def respond(model, system, packet, *, schema):
        if "draft" in packet:
            return {"clauses": {"c1": "OK"}}
        seen.append(packet["request"])
        return {"clauses": {"c1": "Calculate"}, "probe": {"args": [5], "outcome": 6}}
    for request in ("Increment.", "Increment.", "Decrement."):
        challenges.challenge_draft(request, {"c1": "Calculate"}, draft, "stub", respond, cache=cache)
    assert seen == ["Increment.", "Decrement."]


def test_over_budget_review_keeps_draft_unverified(monkeypatch):
    monkeypatch.setattr(router, "generate_llm_response", lambda **kw: pytest.fail("No inference needed"))
    result = challenges.challenge_draft("Story", {str(i): "rule" for i in range(13)},
                                        service.inspect_draft("def f(n): return n+1"), "stub", service._local)
    assert result["status"] == "out_of_budget" and result["issues"]


@pytest.mark.parametrize("prefix", ["In Garden,", "For Unreal,", "In my Python file,"])
def test_repairs_stay_local_across_domains(monkeypatch, prefix):
    import json

    request = prefix + " halve the distance."
    code = iter(["def distance(x): return x/3", "Divide by two.", "def distance(x): return x/2"])
    def local(**kwargs):
        assert not kwargs["allow_cloud_fallback"] and not kwargs["provider_route"].cloud_active
        assert request in kwargs["prompt"]
        if not kwargs["response_format"]:
            return next(code)
        data = json.loads(kwargs["prompt"])
        clauses = data["requirements"]
        if "draft" in data:
            return {"clauses": dict.fromkeys(clauses, "OK")}
        assert set(data) == {"request", "parameters", "requirements"}
        return {"clauses": dict.fromkeys(clauses, "halve"), "probe": {"args": [12], "outcome": 6}}
    monkeypatch.setattr(router, "generate_llm_response", local)
    result = service.draft_behavior(request, {})
    assert result["selected_attempt"] == 2 and result["review_status"] == "reviewed"
    assert not result["execution_verified"] and not result["execution_requested"]


@pytest.mark.parametrize("source", [
    "def sample(n, active): return n*n if active else n*n",
    "def sample(n, active):\n    if active: return n+1\n    return n+1",
    "def sample(n, active):\n    if active: return n\n    else: return n",
])
def test_collapsed_choice_disqualifies_otherwise_clean_rewrite(source):
    previous = {"risks": [], "review": {"probe": "inconclusive"}}
    findings = service._coverage_risks("Use the mode.", service.inspect_draft(source))
    assert any("Both paths" in s for s in findings)
    assert service._selection_guard(previous, {"risks": findings, "review": {"probe": "consistent"}})


def test_same_return_after_state_change_is_not_a_collapsed_decision():
    draft = service.inspect_draft("def f(n, hold):\n    if hold: return n\n    n += 1\n    return n")
    assert not service._coverage_risks("Compute an update.", draft)


def _provisional(inputs, *cases):
    return {"inputs": inputs, "checks": [
        {"args": args, "raises": value is ValueError, "value": value}
        for args, value in cases
    ]}


def test_check_preserves_frozen_inputs_and_evaluates_only_taken_branches():
    draft = service.inspect_draft(
        "def scale(x, n):\n"
        "    if n < 0: raise ValueError('negative')\n"
        "    if not n: return 0\n"
        "    x /= n\n"
        "    if x > 5: x = 5\n"
        "    else: x += 1\n"
        "    return x"
    )
    proposal = _provisional(["x", "n"], ([8, 2], 5), ([0, 0], 0), ([12, 2], 5), ([1, -1], ValueError))
    report = contracts.check(draft, proposal)
    assert report["status"] == "consistent"
    assert report["passed"] == [0, 1, 2, 3]
    assert proposal["checks"][0]["args"] == [8, 2]


def test_execution_does_not_hide_unreachable_side_effects_or_missing_values():
    proposal = _provisional(["x"], ([1], 2), ([0], 1))
    for source in (
        "def f(x):\n    if x < 0: x.clear()\n    return x+1",
        "def f(x):\n    if x < 0: return x.pop()\n    return x+1",
        "def f(x): return x**1000000",
        "def f(x): return [x]*1000000",
    ):
        assert contracts.check(service.inspect_draft(source), proposal)["status"] == "unsupported"
    report = contracts.check(service.inspect_draft("def f(x): return 2/x"), proposal)
    assert report["status"] == "inconclusive" and report["unknown"] == [1]
    assert contracts.check(service.inspect_draft("def f(y): return y+1"), proposal)["status"] == "interface_mismatch"


def test_contradictory_or_duplicate_hypotheses_are_not_evidence():
    def fake(*args, **kwargs):
        return {"inputs": ["x"], "rules": {"c1": "Increase"}, "returns": "number",
                "checks": [{"arguments": [3], "result": n} for n in (4, 4, 5)]}
    proposal = contracts.derive("Increment.", {"c1": "Increment."}, "local", fake)
    assert proposal["checks"] == []
    assert contracts.check(service.inspect_draft("def f(x): return x+1"), proposal)["status"] == "no_examples"


def test_repair_must_preserve_passing_checks():
    old = {"risks": [], "review": {"probe": "disagreement", "checks": {"passed": [1, 2]}}}
    new = {"risks": [], "review": {"probe": "disagreement", "checks": {"passed": [0, 2]}}}
    assert "Lost" in service._selection_guard(old, new)


def test_autonomous_probe_independent_of_candidate_and_no_false_verification(monkeypatch):
    import json
    seen = []
    def local(**kw):
        assert not kw["allow_cloud_fallback"]
        data = json.loads(kw["prompt"])
        seen.append(data)
        if "inputs" in (kw["response_format"] or {}).get("properties", {}):
            assert set(data) == {"request", "clauses"}
            return {"inputs": ["x"], "returns": "integer", "rules": {"c1": "triple"},
                    "checks": [{"arguments": [n], "result": n*3} for n in (0, 2, 5)]}
        if kw["response_format"]:
            return {"clauses": {"c1": "OK"}}
        if "proposed_interface" not in data:
            return "Correct the factor."
        if "prior_draft" in data:
            assert data["review_to_check"]["checks"]["passed"] == [0]
            return "def triple(x): return 3*x"
        assert "checks" not in data
        return "def triple(x): return 2*x"
    monkeypatch.setattr(router, "generate_llm_response", local)
    result = service.draft_behavior("Triple a value.", {}, strategy="autonomous")
    assert result["selected_attempt"] == 2 and result["behavior_evidence"] == "consistent"
    assert result["requires_independent_verification"] and not result["execution_verified"]
    assert result["attempts"][0]["review"]["checks"]["failed"][0]["observed"] == 4


def test_disputed_signature_can_be_rederived_without_source_or_observations(monkeypatch):
    import json
    declarations = []
    def local(**kw):
        data = json.loads(kw["prompt"])
        if "inputs" in (kw["response_format"] or {}).get("properties", {}):
            declarations.append(data)
            if len(declarations) == 1:
                return {"inputs": ["balance"], "returns": "new balance",
                        "rules": {"c1": "adjust"},
                        "checks": [{"arguments": [n], "result": n} for n in (1, 2, 3)]}
            assert set(data) == {"request", "clauses", "alternative_inputs"}
            assert data["alternative_inputs"] == ["balance", "adjustment"]
            return {"inputs": data["alternative_inputs"], "returns": "new balance",
                    "rules": {"c1": "add"},
                    "checks": [{"arguments": [n, n+1], "result": n+n+1} for n in (0, 1, 2)]}
        if kw["response_format"]:
            return {"clauses": {"c1": "OK"}}
        return "def adjust(balance, adjustment): return balance + adjustment"
    monkeypatch.setattr(router, "generate_llm_response", local)
    data = service.draft_behavior("Add the adjustment to the balance.", {}, strategy="autonomous")
    assert len(declarations) == 2
    assert data["selected_contract"] == "alternative" and data["behavior_evidence"] == "consistent"
    assert data["contract"]["inputs"] == ["balance"]
    assert not data["execution_verified"]


def test_repeating_a_rule_is_not_an_assessment():
    def generate(*args, **kwargs):
        return {"clauses": {"c1": "Return the first string."}}
    report = challenges.challenge_draft(
        "Return the first string.", {"c1": "Return the first string."},
        service.inspect_draft("def f(items): return items[0]"), "local", generate,
        contract={"inputs": ["items"], "checks": [], "rules": {"c1": "first"}},
    )
    assert report["status"] == "inconclusive"
    assert report["unassessed_clauses"] == ["c1"]


def test_bounded_accumulation_and_iteration_limit():
    draft = service.inspect_draft(
        "def f(items):\n    total = 0\n    for item in items:\n"
        "        if item > 0: total += item\n    return total"
    )
    checks = _provisional(["items"], ([[-2, 3, 1]], 4), ([[]], 0), ([[1] * 33], 33))
    report = contracts.check(draft, checks)
    assert report["passed"] == [0, 1] and report["unknown"] == [2]
    assert report["status"] == "inconclusive"


def test_unchanged_example_argument_makes_evidence_inconclusive():
    draft = service.inspect_draft("def score(items, limit): return min(sum(items), limit)")
    evidence = contracts.check(draft, _provisional(["items", "limit"], ([[1, 2], 5], 3), ([[6], 5], 5)))
    assert evidence["status"] == "inconclusive" and evidence["unvaried_inputs"] == ["limit"]


def test_only_fresh_local_lists_can_be_extended():
    source = "def f(items):\n    out = []\n    for item in items:\n        out.append(item*2)\n    return out"
    proposal = _provisional(["items"], ([[]], []), ([[1, 5]], [2, 10]))
    assert contracts.check(service.inspect_draft(source), proposal)["status"] == "consistent"
    alias = source.replace("out = []", "out = items")
    assert contracts.check(service.inspect_draft(alias), proposal)["status"] == "unsupported"
    assert proposal["checks"][1]["args"] == [[1, 5]]


def test_repair_cannot_trade_missing_checks_for_mutation():
    previous = {"risks": ["Check condition", "Check duration"], "review": {"probe": "unsupported"}}
    new = {"risks": ["Potential in-place edit of records"], "review": {"probe": "consistent"}}
    assert "mutate" in service._selection_guard(previous, new)


def test_structured_review_distinguishes_diagnosis_and_scope():
    def generate(*args, **kwargs):
        return {"clauses": {"c1": "OK", "c2": "EXTERNAL", "c3": "UNCERTAIN",
                            "c4": {"problem": "loses the previous value", "correction": "add it"}}}
    clauses = {"c1": "increment", "c2": "compile", "c3": "maybe", "c4": "relative"}
    report = challenges.challenge_draft(
        "Update", clauses, service.inspect_draft("def inc(x): return x+1"),
        "local", generate, contract={"inputs":["x"], "rules":clauses, "checks":[]}, verdicts=True)
    assert report["unassessed_clauses"] == ["c2", "c3"]
    assert len(report["issues"]) == 1 and report["issues"][0].startswith("c4:")
    assert report["status"] == "concerns"


@pytest.mark.parametrize("finding", ["OK but invalid", {"problem": "math"}, {"problem": " ", "correction": "fix"}])
def test_structured_review_rejects_ambiguous_verdict(finding):
    with pytest.raises(ValueError):
        challenges.challenge_draft(
            "Scale", {"c1":"scale"}, service.inspect_draft("def scale(x): return 2*x"),
            "local", lambda *a, **k: {"clauses": {"c1":finding}},
            contract={"inputs":["x"],"rules":{"c1":"scale"},"checks":[]}, verdicts=True)


def test_fix_uses_existing_issue_without_second_model_review(monkeypatch):
    import json
    calls = []
    def generate(**kw):
        packet = json.loads(kw["prompt"])
        calls.append(packet)
        if "inputs" in (kw["response_format"] or {}).get("properties", {}):
            return {"inputs": ["x"], "returns": "integer", "rules": {"c1":"negate"},
                    "checks":[{"arguments":[i],"result":-i} for i in (0,1,-4)]}
        if "draft" in packet:
            return {"clauses":{"c1": "OK" if "-x" in packet["draft"] else
                               {"problem":"wrong sign", "correction":"negate the argument"}}}
        if "prior_draft" in packet:
            assert "wrong sign" in str(packet["review_to_check"]["issues"])
            return "def flip(x): return -x"
        return "def flip(x): return x"
    monkeypatch.setattr(router, "generate_llm_response", generate)
    result = service.draft_behavior("Negate an integer.", {}, strategy="autonomous")
    assert len(calls) == 5
    assert result["selected_attempt"] == 2
    assert result["behavior_evidence"] == "consistent" and not result["execution_verified"]


def test_bound_collection_steps_and_limit_side_effects():
    source = (
        "def helper(seq):\n"
        "    out = []\n"
        "    for n, v in enumerate(seq):\n"
        "        if v < 0: continue\n"
        "        if v == 0: break\n"
        "        out.append(n + v)\n"
        "    return [item + 1 for item in out if item > 0]"
    )
    proposal = _provisional(["seq"], ([[1, -2, 5, 0, 8]], [2, 8]), ([[]], []))
    assert contracts.check(service.inspect_draft(source), proposal)["status"] == "consistent"
    for text in ("[i for i in range(100000 + len(seq))]", "[v for i in seq for v in seq]",
                 "[seq.pop() for i in seq]"):
        draft = service.inspect_draft("def helper(seq): return " + text)
        assert contracts.check(draft, proposal)["status"] in {"unsupported", "inconclusive"}
    assert proposal["checks"][0]["args"] == [[1, -2, 5, 0, 8]]


def test_recomputed_disagreement_does_not_verify_or_rewrite_the_evidence():
    proposal = _provisional(["x"], ([1], 99), ([3], 6))
    proposal["rules"] = {"c1": "double"}
    def generate(model, system, data, *, schema):
        if "draft" in data:
            return {"clauses": {"c1": "OK"}}
        assert data == {"request": "Double", "inputs_by_case": [{"x": 1}]}
        return {"trace": "one plus one", "outcomes": [2]}
    report = challenges.challenge_draft(
        "Double", proposal["rules"], service.inspect_draft("def f(x): return 2*x"),
        "fake", generate, contract=proposal, verdicts=True)
    assert report["probe"] == report["status"] == "inconclusive"
    assert report["checks"]["failed"][0]["hypothesis"] == 99
    assert report["conflicting_predictions"]


def test_frozen_contrasts_can_expose_a_missing_condition():
    proposal = _provisional(["x", "mute"], ([1, False], 1), ([2, False], 2))
    proposal["rules"] = {"c1": "mute forces zero"}
    cache, predictions = {}, []
    def generate(model, system, data, *, schema):
        if "draft" in data:
            return {"clauses": {"c1": "OK"}}
        if "inputs_by_case" in data:
            return {"trace": "muted", "outcomes": [0]}
        assert data["vary"] == ["mute"] and "checks" not in data
        predictions.append(data)
        return {"cases": [{"args": [4, True], "outcome": 0},
                          {"args": [5, "true"], "outcome": 0}]}
    for expr, status in [("x", "disagreement"), ("0 if mute else x", "consistent")]:
        report = challenges.challenge_draft(
            "Silence a signal", proposal["rules"], service.inspect_draft("def f(x,mute): return " + expr),
            "fake", generate, cache=cache, contract=proposal, verdicts=True)
        assert report["probe"] == status and report["checks"]["total"] == 3
    assert len(predictions) == 1 and len(proposal["checks"]) == 2


def test_contrast_examples_share_the_arithmetic_decoder_and_cannot_see_candidate():
    proposal = _provisional(["distance", "duration"], ([8, 4], 2), ([4, 4], 1))

    def generate(model, instruction, data, *, schema):
        from jsonschema import Draft202012Validator
        assert "checks" not in data and "draft" not in data
        result = {"cases": [{"args": [5, 2], "calculation": "5/2"},
                            {"args": [1, 0], "calculation": "1/0"}]}
        Draft202012Validator(schema).validate(result)
        return result

    added = challenges._vary_inputs("Compute speed.", proposal, ["duration"], "local", generate, {})
    assert added == [{"args": [5, 2], "raises": False, "value": 2.5}]


def test_interface_audit_excludes_answers_and_implementation():
    proposal = _provisional(["a", "b", "c"], ([1, 2, 3], 6))
    proposal.update(returns="total", rules={"c1": "formula"})
    def generate(model, system, data, *, schema):
        assert set(data) == {"request", "clauses", "inputs", "returns"}
        return dict.fromkeys(schema["required"], "NONE")
    audit = contracts.audit_interface("Add", {"c1": "Add"}, proposal, "fake", generate)
    assert audit["defect"] == "NONE"


def test_static_analysis_checks_only_paths_reaching_a_read():
    for text, missing in [("return 1", False), ("value = x", False), ("x += 1", True)]:
        draft = service.inspect_draft(
            "def f(x):\n if x > 0: value=3\n else: " + text + "\n return value")
        assert bool(contracts.interface_findings(draft)) is missing


def test_inferred_call_convention_keeps_named_values_and_honors_explicit_order():
    from tech_connector.services.prompt.behavior_interface_policy import prepare_interface
    proposal = _provisional(["value", "enabled", "dt"],
                            ([9, True, 2], 18), ([4, False, 1], 4), ([3, False, 2], 3))
    for text in ("def adjust(value, enabled, dt):", "Use adjust(value, enabled, dt).",
                 "Use parameters value, enabled and dt in this order."):
        assert prepare_interface(text, proposal) is proposal
    inferred = prepare_interface("Change a signal each frame", proposal)
    assert inferred["inputs"] == ["value", "dt", "enabled"]
    for before, after in zip(proposal["checks"], inferred["checks"]):
        assert dict(zip(proposal["inputs"], before["args"])) == dict(zip(inferred["inputs"], after["args"]))
        assert before["value"] == after["value"]
    assert proposal["inputs"] == ["value", "enabled", "dt"]


def test_literal_parameter_requires_independent_support():
    from tech_connector.services.prompt.behavior_interface_policy import prepare_interface
    p = _provisional(["label", "prefix_length"], (["a", 3], "a"), (["ab", 3], "ab"), (["xyz", 3], "xyz"))
    assert prepare_interface("Take the first three letters of the prefix.", p)["inputs"] == ["label"]
    for text in ("Use a configurable prefix length with default 3.", "Get the prefix.",
                 "Read three rows from this document."):
        assert prepare_interface(text, p) is p
    p["checks"][0]["args"][1] = 2
    assert prepare_interface("Return the prefix of length 3.", p) is p


def test_runtime_failures_are_diagnosed_separately_from_model_disagreements():
    p = _provisional(["x"], ([[1, 2]], 2), ([[]], 0))
    observed = contracts.check(service.inspect_draft("def last(x): return x[-1]"), p)
    assert observed["unknown"] == [1] and observed["failed"] == []
    assert observed["runtime_errors"] == [{"index": 1, "error": "IndexError", "args": [[]]}]


def test_boundary_evidence_distinguishes_whole_units_and_fixed_ticks():
    from tech_connector.services.prompt.behavior_interface_policy import boundary_risks
    def risks(text, expr):
        return boundary_risks(text, service.inspect_draft("def update(x): return " + expr), None)
    assert risks("Award a point for each complete cycle.", "x * 3")
    assert not risks("Award a point for each complete cycle.", "int(x) * 3")
    assert risks("Advance a clock.", "x + 1")
    assert not risks("Advance a clock one per tick.", "x + 1")


@pytest.mark.parametrize("statement", [
    "items.append(1)",
    "other = items\n other.append(1)",
    "old = items\n items = list(items)\n old[0] = 1",
    "if items: items = list(items)\n items.append(1)",
    "items = list(items)\n items[0].append(1)",
])
def test_aliases_and_shallow_copies_do_not_hide_input_mutation(statement):
    draft = service.inspect_draft("def process(items):\n " + statement + "\n return items")
    assert any("in-place" in s for s in service._coverage_risks("Process a sequence.", draft))


def test_proven_own_list_can_be_updated_and_observed():
    draft = service.inspect_draft(
        "def process(items):\n items = list(items)\n"
        " for i in range(len(items)):\n  items[i] += 2\n"
        " items.append(0)\n return items")
    proposal = _provisional(["items"], ([[1, 5]], [3, 7, 0]), ([[]], [0]))
    assert not service._coverage_risks("Process a sequence.", draft)
    assert contracts.check(draft, proposal)["status"] == "consistent"
    assert proposal["checks"][0]["args"] == [[1, 5]]
    for unsafe in (
        "def f(items):\n items[0] = 2\n items = list(items)\n return items",
        "def f(items):\n if items: items=list(items)\n items.append(0)\n return items",
        "def f(items):\n out=items\n out[0]=0\n return out",
    ):
        assert contracts.check(service.inspect_draft(unsafe), proposal)["status"] == "unsupported"


def test_contrast_changes_length_even_when_all_values_differ():
    proposal = _provisional(["items"], ([[2, 1]], 2), ([[1, 4]], 2))
    proposal["rules"] = {"c1": "count entries"}
    def generate(model, system, data, *, schema):
        if "draft" in data:
            return {"clauses": {"c1": "OK"}}
        if "inputs_by_case" in data:
            return {"trace": "empty", "outcomes": [0]}
        assert data["vary_lengths_if_valid"] == ["items"]
        return {"cases": [{"args": [[]], "outcome": 0}]}
    draft = service.inspect_draft("def size(items): return max(1, len(items))")
    review = challenges.challenge_draft("Count entries", proposal["rules"], draft,
                                        "fake", generate, contract=proposal, verdicts=True)
    assert review["probe"] == "disagreement"
    assert len(proposal["checks"]) == 2


def test_alternative_call_cannot_silently_revert_to_a_different_signature():
    def generate(model, system, data, *, schema):
        assert schema["properties"]["inputs"]["const"] == ["value", "dx"]
        return {"inputs": ["value"], "returns": "number", "rules": {"c1": "add"},
                "checks": [{"arguments": [i], "result": i} for i in (0, 1, 2)]}
    with pytest.raises(ValueError):
        contracts.derive("Add", {"c1": "add"}, "fake", generate, proposed_inputs=["value", "dx"])


@pytest.mark.parametrize("code,inputs", [
    ("def f(seq): return 1 + sum(x for x in seq if x > 1)", [[[], 1], [[2, -2, 4], 7]]),
    ("def f(seq): return None if not seq else seq[0]", [[[], None], [[4], 4]]),
    ("def f(seq): return '-'.join(seq.strip().lower().split())", [[" A b ", "a-b"], ["", ""]]),
    ("def f(seq): return [x for x in seq.split() if x.isdigit()]", [["4 5 a", ["4", "5"]], ["a", []]]),
    ("def f(seq): return bool(any(10/x > 1 for x in seq))", [[[1, 0], True], [[11], False]]),
    ("def f(seq=0): return seq + 1", [[1, 2], [2, 3]]),
])
def test_more_bounded_drafts_without_invoking_user_code(code, inputs):
    cases = _provisional(["seq"], *(([x], result) for x, result in inputs))
    assert contracts.check(service.inspect_draft(code), cases)["status"] == "consistent"


def test_only_recognized_bounded_calls_are_allowed():
    cases = _provisional(["x"], (["42"], True), ([""], False))
    for code in ("x.isdigit() if x else x.fictional()", "x.strip.__call__()", "x.encode()"):
        report = contracts.check({"source": "def f(x): return " + code, "parameters": ["x"]}, cases)
        assert report["status"] == "unsupported"
    eager = "def f(x): return bool(any([10/a > 1 for a in x]))"
    partial = contracts.check(service.inspect_draft(eager), _provisional(["x"], ([[1, 0]], True)))
    assert partial["runtime_errors"][0]["error"] == "ZeroDivisionError"


def test_one_sided_probe_is_carried_forward_when_branch_disappears():
    from tech_connector.services.prompt.behavior_challenge_service import challenge_draft
    contract = _provisional(["n"], ([6], 6), ([9], 9))
    contract["rules"] = {"c1": "nonnegative"}
    seen, cache = [], {}
    def generate(model, system, packet, *, schema):
        if "draft" in packet:
            return {"clauses": {"c1": "OK"}}
        if "inputs_by_case" in packet:
            return {"trace": "negative is clipped", "outcomes": [0]}
        seen.append(packet)
        assert "draft" not in packet and "checks" not in packet
        return {"cases": [{"args": [-2], "outcome": 0}]}
    reports = []
    for code in ("0 if n < 0 else n", "n"):
        reports.append(challenge_draft("Clip negative values to zero.", {"c1": "nonnegative"},
            service.inspect_draft("def f(n): return " + code), "fake", generate,
            cache=cache, contract=contract, verdicts=True))
    assert len(seen) == 1 and seen[0]["vary"] == ["n"]
    assert reports[0]["checks"]["passed"] == [0, 1, 2]
    assert reports[1]["checks"]["failed"][0]["index"] == 2
    assert len(contract["checks"]) == 2


def test_incomplete_contract_is_recovered_using_only_inferred_names(monkeypatch):
    calls = []
    def generate(model, system, packet, **kwargs):
        if "inputs" in (kwargs.get("schema") or {}).get("properties", {}):
            calls.append(packet)
            if len(calls) == 1:
                return {}
            assert set(packet) == {"clauses", "request", "alternative_inputs"}
            return {"inputs": ["x"], "returns": "number", "rules": {"c1": "x" * 160},
                    "checks": [{"arguments": [x], "result": 2*x} for x in (0, 1, 5)]}
        if kwargs.get("schema"):
            return {"clauses": {"c1": "OK"}}
        return "def twice(x): return x * 2"
    monkeypatch.setattr(service, "_local", generate)
    result = service.draft_behavior("Double the input.", {}, strategy="autonomous")
    assert result["contract_status"] == "recovered"
    assert result["selected_contract"] == "alternative"
    assert result["behavior_evidence"] == "consistent" and not result["execution_verified"]
    assert len(calls) == 2


def test_local_quantity_delta_cannot_substitute_for_time_input():
    request = "Adjust the quantity at a rate of two units per second."
    draft = service.inspect_draft("def update(start, end):\n    delta = end - start\n    return start + min(2, delta)")
    assert any("elapsed time is missing" in s for s in service._coverage_risks(request, draft))
    timed = service.inspect_draft("def update(start, end, deltaTime): return start + min(2*deltaTime, end-start)")
    assert not service._coverage_risks(request, timed)
    discrete = service.inspect_draft("def tick(counter): return counter + 1")
    assert not service._coverage_risks("Increase the counter once per tick.", discrete)


@pytest.mark.parametrize("accepted", [True, False])
def test_caller_challenge_requires_independent_confirmation_before_repair(monkeypatch, accepted):
    packets = []
    def generate(model, system, data, **kw):
        shape = (kw.get("schema") or {}).get("properties", {})
        if "inputs" in shape:
            assert "draft" not in data and "caller_objection" not in data
            second = "alternative_inputs" in data
            names = ["level", "change"] if second else ["change"]
            checks = [{"arguments": [x, x] if second else [x], "result": x*2 if second else x}
                      for x in (0, 2, 4)]
            return {"inputs": names, "rules": {"c1": "apply change"}, "returns": "number", "checks": checks}
        if "clauses" in shape:
            answer = {"clauses": {"c1": "OK"}}
            if "caller_decision" in shape:
                assert data["caller_objection"] == "Unknown initial value."
                answer["caller_decision"] = {
                    "basis": "assumption" if accepted else "input",
                    "evidence": "" if accepted else "change",
                    "verdict": "supported" if accepted else "dismissed",
                    "reason": "Zero change leaves different starting levels distinct."}
            return answer
        packets.append(data)
        if len(packets) == 1:
            return "def update(change): return change"
        return "def update(level, change): return level+change"
    monkeypatch.setattr(contracts, "audit_interface", lambda *args: {
        "defect": "Unknown initial value.", "result": "Untrusted proposed algorithm"})
    monkeypatch.setattr(service, "_local", generate)
    r = service.draft_behavior("Apply a relative change.", {}, strategy="autonomous")
    assert len(packets) == (2 if accepted else 1)
    assert packets[0]["caller_hypotheses"] == {"defect": "Unknown initial value."}
    assert r["caller_review"]["result"] == "Untrusted proposed algorithm"
    if accepted:
        assert "proposed_interface" not in packets[1] and "checks" not in packets[1]["review_to_check"]
        assert r["selected_contract"] == "alternative"
    assert not r["execution_verified"]


@pytest.mark.parametrize("basis,anchor,expected", [
    ("request", "starts empty", "uncertain"),
    ("request", "starts paused", "dismissed"),
    ("request", "starts pause", "uncertain"),
    ("input", "running", "dismissed"),
    ("input", "fictional", "uncertain"),
    ("assumption", "starts paused", "uncertain"),
])
def test_caller_dismissal_needs_an_observable_premise(basis, anchor, expected):
    decision = {"verdict": "dismissed", "basis": basis, "evidence": anchor, "reason": "test"}
    result = challenges._caller_decision(decision, "Playback starts paused.", ["running"])
    assert result["verdict"] == expected
    assert bool(result.get("unsupported_dismissal")) == (expected == "uncertain")
