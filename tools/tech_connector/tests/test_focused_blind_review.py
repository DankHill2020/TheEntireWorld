"""Controller-owned comparison of two independently derived predictions."""
from types import SimpleNamespace
import json
import pytest

from tech_connector.services import project_edit_tool_loop_service as loop


def review(monkeypatch,observations):
    task = SimpleNamespace(user_prompt="Return a pair. Preserve repeats. Respect order.",
                           timeout=60, selected_model="local")
    probes=[dict(clause="Preserve repeats",example="pair(3, 3)",expected="('hidden', 3, 3)"),
            dict(clause="Respect order",example="pair(6, 4)",expected="(6, 4)")]
    def predict(model,payload,**options):
        assert "hidden" not in payload and "expected" not in payload
        assert options["provider_route"] == "pinned"
        assert not options["allow_cloud_fallback"]
        assert json.loads(payload)["inputs"]["second"] == "pair(6, 4)"
        return json.dumps(observations)
    monkeypatch.setattr(loop,"generate_llm_response",predict)
    return loop._probe_observations(task, "pinned", "def pair(a,b):\n    # comment\n    return a,b", probes)


def test_both_results_are_required_and_a_difference_is_cited(monkeypatch):
    rows = dict(first={"observed":'("hidden",3,3)',"line":3}, second={"observed":"(6,4)","line":3})
    assert review(monkeypatch,rows) == ""
    rows["second"]["observed"] = "(4,6)"
    issue = review(monkeypatch,rows)
    assert "Respect order" in issue and "return a,b" in issue and "4,6" in issue
    rows["second"]["line"] = 2
    with pytest.raises(ValueError):
        review(monkeypatch,rows)
    rows.pop("second")
    with pytest.raises(ValueError):
        review(monkeypatch,rows)


@pytest.mark.parametrize("text",["open('file')","False or True","a.b","None + 1","[1]*30","{1:3,True:2}",
                                 "1e9999","unknown","[x for x in []]","-"*400,"["*32+"0"+"]"*32])
def test_untrusted_text_is_not_a_return_value(text):
    with pytest.raises(ValueError):
        loop._probe_value(text)


def test_typed_comparison_preserves_nested_values_and_order():
    value=loop._probe_value
    assert value("{'a': (1, False)}")==value('{"a":(1,False)}')
    assert value("[0]") != value("[False]")
    assert value("(1, 2)") != value("[1,2]")
    assert value("[0,1]") != value("[1,0]")
    assert value("'a b'") != value("'a  b'")
    assert value("'ValueError'") != value("ValueError")


def test_statement_citation_tolerates_wrapping_without_matching_strings_or_comments():
    source = "def call(x):\n    # emit(5)\n    desc = 'emit(6)'\n    emit(\n        x + 1\n    )"
    assert loop._cites_statement(source, "emit(x + 1)")
    assert not loop._cites_statement(source, "emit(5)")
    assert not loop._cites_statement(source, "emit(6)")
    assert not loop._cites_statement(source, "emit(x - 1)")
    assert not loop._cites_statement("emit('a  b')","emit('a b')")


def test_source_challenge_binds_actual_lines_and_compares_typed_results(monkeypatch):
    task = SimpleNamespace(user_prompt="Keep both values. Preserve their order.", timeout=60,
                           selected_model="local")
    source = "def pair(a,b):\n    # ignored\n    return (a,b)\n"
    verdict = dict(clause_id="c2", line=3, example="pair(1, False)",
                   expected="(1,False)", observed="(1, False)", status="no_counterexample")
    def answer(model, payload, **opts):
        packet = json.loads(payload)
        assert packet["request"] == task.user_prompt
        assert packet["clauses"]["c2"] == "Preserve their order."
        assert opts["response_format"]["properties"]["line"]["enum"] == [3]
        assert "3     return (a,b)" in packet["proposed_file"]
        assert not opts["allow_cloud_fallback"]
        return json.dumps(verdict)
    monkeypatch.setattr(loop, "generate_llm_response", answer)
    def inspect():
        return loop._challenge_focused_change(task,"local",{},source)
    assert inspect() == ""
    for invalid in (dict(line=2), dict(clause_id="c4"), dict(observed="(1,0)"),
                    dict(observed="The code returned the same pair."), dict(observed="unknown")):
        old = dict(verdict)
        verdict.update(invalid)
        with pytest.raises(ValueError):
            inspect()
        verdict.update(old)
    verdict.update(expected="(False,1)", status="disputed")
    assert "Preserve their order." in inspect() and "return (a,b)" in inspect()


def test_nonliteral_probe_observation_requires_new_cited_review(monkeypatch):
    task = SimpleNamespace(user_prompt="Preserve the pair.", selected_model="local", timeout=30,
                           focused_tool_loop_diagnostics=[], focused_tool_loop_model_calls=0)
    source = "def pair(x):\n    return x"
    probes = [dict(example=f"pair({x})", expected=str(x), clause="Preserve the pair.") for x in (3, 5)]
    monkeypatch.setattr(loop, "generate_llm_response", lambda *a, **kw: json.dumps({
        "first":{"line":2,"observed":"unknown"}, "second":{"line":2,"observed":"5"}}))
    with pytest.raises(ValueError):
        loop._probe_observations(task, "local", source, probes)


def test_literal_review_binds_edited_function_preserves_nested_records_and_measures_disputes():
    request = "Group signed readings by station. Ignore disabled rows."
    source = '''"""Telemetry."""
def readings(rows: list) -> list:
    totals: dict = {}
    order: list = []
    for key, value, enabled in rows:
        if not enabled:
            continue
        if key not in totals:
            order.append(key)
            totals[key] = 0
        totals[key] = totals[key] + value
    output = []
    for key in order:
        output.append((key, totals[key]))
    return output

def version() -> str:
    return "5"
'''
    probes = [dict(clause="Group signed readings by station",
                   example="readings([('b', 4, True), ('a', 9, True), ('b', -1, True)])",
                   expected="[('b', 3), ('a', 9)]"),
              dict(clause="Ignore disabled rows", example="readings([('c', 1, False)])", expected="[]")]
    assert loop._verified_literal_probes(request, source, probes, target="readings")
    assert not loop._verified_literal_probes(request, source, probes, target="version")
    assert not loop._verified_literal_probes(request, source, probes)
    broken = source.replace(" + value", " - value")
    measured = loop._literal_probe_results(request, broken, probes, target="readings")
    assert [row.observed for row in measured] == ["[('b', -3), ('a', -9)]", "[]"]
    assert not loop._verified_literal_probes(request, broken, probes, target="readings")


@pytest.mark.parametrize("source,claimed,verdict,fails", [
    ("a - b", "9", "disputed", False),
    ("a + b", "3", "no_counterexample", True),
])
def test_literal_trace_overrides_false_rejections_and_false_agreement(monkeypatch, source, claimed, verdict, fails):
    task = SimpleNamespace(user_prompt="Subtract the second reading from the first.", timeout=30,
                           selected_model="local", focused_tool_loop_diagnostics=[])
    code = "def delta(a: int, b: int) -> int:\n    return " + source
    monkeypatch.setattr(loop, "generate_llm_response", lambda *a, **kw: json.dumps({
        "clause_id":"c1", "line":2, "example":"delta(6, 3)", "expected":"3",
        "observed":claimed, "status":verdict}))
    assert bool(loop._challenge_focused_change(task, "local", [], code, target="delta")) is fails
    assert task.focused_tool_loop_diagnostics == ["focused_source_prediction_contradicted"]


@pytest.mark.parametrize("prediction,reference,verdict", [
    ("10", "x + x", "confirm"), ("8", "x + x", "dispute"), ("unknown", "x + x", "unresolved"),
    ("9", "x + x", "unresolved"), ("10", "x + 3", "dispute"),
])
def test_contradicted_challenge_needs_independent_evidence(monkeypatch, prediction, reference, verdict):
    flow = SimpleNamespace(user_prompt="Double positives. Preserve negatives.", timeout=60,
                           selected_model="local", focused_tool_loop_diagnostics=[], focused_tool_loop_model_calls=1)
    posted = []
    def derive(model, packet, **kwargs):
        posted.append(json.loads(packet))
        if len(posted) == 1:
            assert "x + x" not in packet and "x + 3" not in packet
            return json.dumps(dict(clause_id="c1", example="adjust(5)", line=2,
                                   expected="8", observed="7", status="disputed"))
        assert posted[1] == {"request":flow.user_prompt, "signatures":["adjust(x)"],
                             "inputs":{"first":"adjust(5)"}}
        return json.dumps({"first":prediction})
    monkeypatch.setattr(loop, "generate_llm_response", derive)
    def review():
        return loop._challenge_focused_change(
            flow, "local", [], "def adjust(x):\n    return 2*x if x > 0 else x",
            target="adjust", reviewed=[dict(clause="Preserve negatives.", example="adjust(-3)")],
            independent=True, reference_source=f"def adjust(x): return {reference} if x > 0 else x")
    if verdict == "unresolved":
        with pytest.raises(ValueError, match="inconclusive"):
            review()
    elif verdict == "dispute":
        assert "Double positives" in review()
    else:
        assert review() == ""
        assert "focused_challenge_independently_confirmed" in flow.focused_tool_loop_diagnostics
    assert len(posted) == flow.focused_tool_loop_model_calls == (2 if reference == "x + x" else 1)


def test_repair_must_cover_a_different_requirement_with_a_new_input(monkeypatch):
    flow = SimpleNamespace(user_prompt="Double positive values. Preserve negative values.",
                           timeout=30, selected_model="local", focused_tool_loop_diagnostics=[])
    source = "def adjust(x):\n    return x * 2"
    reply = dict(clause_id="c2", example="adjust( 5 )", line=2, expected="10", observed="10",
                 status="no_counterexample")
    def generate(model, packet, **kwargs):
        data = json.loads(packet)
        assert data["request"] == flow.user_prompt
        assert data["clauses"] == {"c2":"Preserve negative values."}
        assert data["already_checked_inputs"] == ["adjust(5)"]
        assert kwargs["options"]["temperature"] == 0.0
        return json.dumps(reply)
    monkeypatch.setattr(loop, "generate_llm_response", generate)
    def challenge():
        return loop._challenge_focused_change(flow, "local", [], source, target="adjust",
            reviewed=[dict(clause="Double positive values.", example="adjust(5)")], independent=True)
    with pytest.raises(ValueError):
        challenge()
    reply.update(example="adjust(-2)", expected="-2", observed="-2")
    assert "Preserve negative values" in challenge()


def test_comprehension_preserves_outer_scope_and_only_explicit_exceptions_count():
    source = '''def readings(inputs: list):
    i = 25
    if not inputs:
        raise ValueError(f"No readings: {inputs!r}")
    return [i for i in inputs if i > 0], i
'''
    probes = [dict(example="readings([])", expected="ValueError", clause="reject empty"),
              dict(example="readings([-1, 2])", expected="([2], 25)", clause="filter")]
    assert loop._verified_literal_probes("filter and reject empty", source, probes)
    assert not loop._verified_literal_probes("filter and reject empty",
                                              source.replace("inputs!r", "inputs:9000000"), probes)


def test_example_ids_reference_exact_source_text_and_handle_optional_data(monkeypatch):
    task = SimpleNamespace(user_prompt="Normalize labels. Preserve ABC. Replace only None.",
                           selected_model="local", timeout=30)
    source = "def label(value):\n    if value is not None:\n        return value\n    return 'empty'"
    def answer(model, packet, **opts):
        props = opts["response_format"]["properties"]["probes"]["items"]["properties"]
        assert props["clause"]["enum"] == ["c1", "c2", "c3"]
        assert "empty" not in packet
        return json.dumps({"probes": [
            {"clause":"c2", "example":"label('ABC')", "expected":"'ABC'"},
            {"clause":"c3", "example":"label(None)", "expected":"'empty'"}]})
    monkeypatch.setattr(loop, "generate_llm_response", answer)
    probes = loop._focused_probe_inputs(task, "local", source)
    assert [row["clause"] for row in probes] == ["Preserve ABC.", "Replace only None."]
    assert loop._verified_literal_probes(task.user_prompt, source, probes)
    assert not loop._verified_literal_probes(task.user_prompt, source.replace("is not None", "is 'ABC'"), probes)


@pytest.mark.parametrize("statement", [
    "if False: open('missing')", "items.append(1)", "out.append(out)", "out.append(items.__class__)",
    "min([items]).append(1)",
    "while False: pass", "x = (0,) * 100000000", "x = '%100000000s' % 1", "x = list(range(999999999))",
    "for row in items: items[0] = row", "for row in items: out.append(items)",
    "for a in items:\n        for b in items:\n            for c in items: x = 0",
])
def test_literal_review_falls_back_on_side_effects_unsupported_syntax_or_limits(statement):
    source = "def f(items: list):\n    out = []\n    " + statement + "\n    return 0"
    probes = [dict(clause="test", example=f"f({list(range(n))})", expected="0") for n in (20, 21)]
    assert not loop._verified_literal_probes("test", source, probes)


@pytest.mark.parametrize("prediction,valid", [
    ("('secret', 4)", True), ("('secret', 4.0)", False), ("unknown", False),
    ("open('file')", False), ("('secret', False)", False),
])
def test_disputed_example_requires_two_blind_derivations(monkeypatch, prediction, valid):
    flow = SimpleNamespace(user_prompt="Return the matching pair.", timeout=60, selected_model="local")
    probes = [dict(example="pair(4)", expected="('secret',4)"), dict(example="pair(5)", expected="None")]

    def confirm(model, prompt, **kwargs):
        assert "secret" not in prompt and "implementation" not in prompt
        assert kwargs["provider_route"] == "pinned" and not kwargs["allow_cloud_fallback"]
        assert json.loads(prompt) == dict(request=flow.user_prompt, signatures=["pair(x)"],
                                          inputs={"first": "pair(4)", "second": "pair(5)"})
        return json.dumps({"first": prediction, "second": "None"})

    monkeypatch.setattr(loop, "generate_llm_response", confirm)
    assert loop._confirm_probe_contract(flow, "pinned", "def pair(x): return 'implementation'", probes) is valid


@pytest.mark.parametrize("fresh_finding", ["", "still disputed", None])
@pytest.mark.parametrize("invalid_probe", [False, True])
def test_inconsistent_example_needs_fresh_source_review(tmp_path, monkeypatch, fresh_finding, invalid_probe):
    source = "def clean(x): return x\n"
    after = "def clean(x: int) -> int:\n    return abs(x)\n"
    (tmp_path/"unit.py").write_text(source)
    route = SimpleNamespace(provider="llamacpp", model="pinned")
    flow = SimpleNamespace(
        user_prompt="Take absolute values in clean.", settings={"experimental_focused_tool_loop": True},
        selected_model="local", manifest=[{"path": "unit.py"}], approval_id="id",
        approved_plan_id="id", root=tmp_path, dry_run=True, timeout=30, status_callback=None,
        timings=[], implementation_plan={}, focused_tool_loop_diagnostics=[])
    probes = [{"example": "bad data"}] * 2
    seen = []

    def generate(model, payload, **kwargs):
        assert "bad data" not in payload
        return json.dumps({"action": "propose_changes", "changes": [
            dict(action="replace_symbol", path="unit.py", target_symbol="clean", new_content=after)]})

    def challenge(workflow, provider, context, implementation, ideas=(), *, target=None, reviewed=None):
        assert target == "clean"
        seen.append(bool(ideas))
        if ideas and invalid_probe:
            raise ValueError("unknown probe result")
        if ideas:
            return "questionable"
        if fresh_finding is None:
            raise ValueError("invalid review")
        return fresh_finding

    monkeypatch.setattr(loop, "current_model_provider_route", lambda: route)
    monkeypatch.setattr(loop, "generate_llm_response", generate)
    monkeypatch.setattr(loop, "_focused_probe_inputs", lambda *a: probes)
    monkeypatch.setattr(loop, "_confirm_probe_contract", lambda *a: False)
    monkeypatch.setattr(loop, "_challenge_focused_change", challenge)
    result = loop.try_focused_edit(flow)
    assert seen == [True, False]
    assert bool(result and result.ok) == (fresh_finding == "")
    assert (tmp_path/"unit.py").read_text() == source


@pytest.mark.parametrize("guard,check", [
    ("value <= lo or value >= hi", "lo < value < hi"),
    ("hi <= value or lo >= value", "value > lo and value < hi"),
    ("value < lo", "lo > value"),
])
def test_adjacent_guard_excludes_branch_on_ordered_data(guard, check):
    from tech_connector.services.prompt.literal_function_probe import guarded_branch_warning
    source = f"""def classify(value, lo, hi):
    if {guard}:
        return 0
    if {check}:
        return 1
    else:
        return 2
"""
    warning = guarded_branch_warning(source, "classify")
    assert "guard on line 2" in warning and "cannot run" in warning
    assert not guarded_branch_warning(source.replace("return 0", "value = hi"), "classify")
    assert not guarded_branch_warning(source.replace("    if " + check,
        "    value = lo\n    if " + check), "classify")


@pytest.mark.parametrize("guard,check", [
    ("value < lo and value > hi", "value >= lo"),
    ("value <= lo", "lo < value < hi"),
    ("value < lo", "lo < value"),
    ("value < lo", "value > hi"),
    ("abs(value) < lo", "abs(value) >= lo"),
    ("value < lo", "lo <= value < hi"),
])
def test_guard_does_not_assume_unknown_facts(guard, check):
    from tech_connector.services.prompt.literal_function_probe import guarded_branch_warning
    source = f"""def classify(value, lo, hi):
    if {guard}:
        raise ValueError()
    if {check}:
        return 1
    else:
        return 2
"""
    assert not guarded_branch_warning(source, "classify")


def test_review_targets_preserve_condition_scope_and_quoted_content():
    request = ("Normalize flags. Don't rewrite an absent or disabled entry. "
               "Reject 'on or off'. Keep keys.")
    units, targets = loop._review_targets(request)
    assert " ".join(units) == request
    assert targets == {"c1": "Normalize flags.", "c2_1": "Don't rewrite an absent",
                       "c2_2": "disabled entry.", "c3": "Reject 'on or off'.", "c4": "Keep keys."}
    schema = loop._single_owner_response("flags.py", targets)["oneOf"][0]
    assert schema["properties"]["outcomes"]["required"] == list(targets)
    assert schema["required"] == ["action", "outcomes", "changes"]
    assert "outcomes" not in loop._single_owner_response("flags.py")["oneOf"][0]["required"]


def test_trailing_qualifiers_are_cited_separately_with_original_context():
    request = "Keep edits in order, even after undo. Summarize all groups, including the last."
    units, clauses = loop._review_targets(request)
    assert " ".join(units) == request
    assert clauses == {"c1_1": "Keep edits in order", "c1_2": "even after undo.",
                       "c2_1": "Summarize all groups", "c2_2": "including the last."}


def test_long_edit_subtasks_keep_full_context_and_retry_only_unresolved_rules(monkeypatch):
    task = " ".join(f"Retain attribute {i}." for i in range(1, 15))
    context = ["module with its unchanged sibling", "selected project context"]
    _, targets = loop._review_targets(task)
    flow = SimpleNamespace(user_prompt=task, selected_model="local", timeout=120,
                           status_callback=None, settings={})
    calls, trace = [], []

    def answer(model, payload, **kwargs):
        packet = json.loads(payload)
        assert packet["source_context"] == context and packet["request"] == task
        assert packet["requirements"] == targets
        assert kwargs["provider_route"] == "pinned" and not kwargs["allow_cloud_fallback"]
        assert "unseen" not in payload
        ids = packet["focus"]
        calls.append(ids)
        if len(calls) == 2:
            assert "c1" in packet["prior_rules"]
        if len(calls) == 1:
            return json.dumps({"rules": {key: "retain" for key in ids if key != "c3"}})
        return json.dumps({"rules": dict.fromkeys(ids, "retain"),
                           "probe": {"id": ids[0], "example": f"keep({len(calls)})", "expected": "'unseen'"}})

    monkeypatch.setattr(loop, "generate_llm_response", answer)
    rules, probes = loop._focused_behavior_parts(flow, "pinned", context, targets, trace)
    assert list(rules) == list(targets)
    assert calls[1] == ["c3"] and calls[2][0] == "c6"
    assert all(len(ids) <= 5 for ids in calls)
    assert trace[0]["invalid"] == ["c3"] and trace[1]["retry"]
    assert len(probes) == 2
    assert all(p["expected"] == "'unseen'" for p in probes)


@pytest.mark.parametrize("conflict", [True, False])
def test_subtasks_crosscheck_predictions_without_teaching_the_writer(monkeypatch, conflict):
    targets = {k: "condition " + k for k in ("c1", "c2_1", "c2_2", "c3", "c4", "c5")}
    flow = SimpleNamespace(user_prompt="Keep interacting conditions consistent.", selected_model="local",
                           timeout=30, status_callback=None, focused_tool_loop_diagnostics=[])
    trace = []

    def answer(model, payload, **kwargs):
        packet = json.loads(payload)
        assert packet["request"] == flow.user_prompt and packet["source_context"] == ["source"]
        assert packet["requirements"] == targets
        assert "private" not in payload
        ids = packet["focus"]
        if len(trace) == 3:
            assert ids == ["c2_1", "c2_2", "c4"]
            assert packet["prior_rules"] == dict.fromkeys(["c1", "c3", "c5"], "original")
            assert "probe" in kwargs["response_format"]["properties"]
            assert kwargs["response_format"]["properties"]["dependencies"]["items"]["enum"] == [
                "c1", "c3", "c5"]
            return json.dumps({"rules": dict.fromkeys(ids, "revisited"), "dependencies":["c5", "c5"],
                               "probe":{"id":"c4","example":"check('private', 1)","expected":"[1]"}})
        if len(trace) == 4:
            assert ids == ["c5"] and packet["prior_rules"]["c4"] == "revisited"
            assert "dependencies" not in kwargs["response_format"]["properties"]
            return json.dumps({"rules": {"c5": "adjusted"},
                               "probe":{"id":"c5","example":"check('private', 2)","expected":"[2]"}})
        first = len(trace) == 1
        return json.dumps({"rules": dict.fromkeys(ids, "original"), "probe": {
            "id": "c2_1" if first else "c4",
            "example": "check('private', 0)" if first else '>>> check("private",0)',
            "expected": "['private']" if first else ('[]' if conflict else '["private"]')}})

    monkeypatch.setattr(loop, "generate_llm_response", answer)
    rules, probes = loop._focused_behavior_parts(flow, "local", ["source"], targets, trace)
    assert list(rules) == list(targets) and "private" not in str(rules)
    if conflict:
        assert len(trace) == 4 and rules["c5"] == "adjusted"
        assert trace[2]["dependencies"] == ["c5"]
        assert [p["expected"] for p in probes] == ["[1]", "[2]"]
        assert [k for k in rules if rules[k] == "revisited"] == ["c2_1", "c2_2", "c4"]
        assert flow.focused_tool_loop_diagnostics == [
            "focused_conflicting_predictions:c2_1,c2_2,c4", "focused_rechecked_dependencies:c5"]
    else:
        assert len(trace) == 2 and len(probes) == 1 and not flow.focused_tool_loop_diagnostics


def test_conflict_reopens_its_whole_condition_without_invalidating_other_work(monkeypatch):
    flow = SimpleNamespace(user_prompt="Read the profile. Never edit deleted or suspended users. Save changes.",
                           selected_model="local", timeout=30, status_callback=None)
    _, targets = loop._review_targets(flow.user_prompt)
    old = {"c1": "read once", "c2_1": "stale", "c2_2": "stale", "c3": "save once"}
    dispute = loop._focused_dispute({
        "status":"disputed", "clause":"suspended users.", "statement":"return 1",
        "example":"edit(0)", "expected":"0", "observed":"1"},
        "def edit(x):\n    return 1", flow.user_prompt)
    affected = loop._disputed_targets(dispute, targets)
    assert affected == ["c2_1", "c2_2"]
    def derive(model, payload, **kwargs):
        packet = json.loads(payload)
        assert packet["request"] == flow.user_prompt
        assert packet["requirements"] == targets
        assert packet["prior_rules"] == {"c1":"read once", "c3":"save once"}
        assert packet["focus"] == affected
        assert "stale" not in payload and "edit(0)" not in payload
        return json.dumps({"rules": dict.fromkeys(affected, "skip")})
    monkeypatch.setattr(loop, "generate_llm_response", derive)
    patch, probes = loop._focused_behavior_parts(flow, "local", ["source"], targets, [],
                                                 reconsider=affected, previous=old)
    assert patch == {"c2_1":"skip", "c2_2":"skip"} and not probes
    assert old["c2_1"] == "stale"


def test_truncated_call_cannot_trigger_a_rewrite_or_count_as_a_pass(monkeypatch):
    flow = SimpleNamespace(user_prompt="Read a value.", timeout=45, selected_model="local")
    for claimed in ("1", "2"):
        def answer(*args, **kwargs):
            return json.dumps(dict(clause_id="c1", example="value([1,2,", line=2, expected="1",
                                   observed=claimed, status="disputed" if claimed != "1" else "no_counterexample"))
        monkeypatch.setattr(loop, "generate_llm_response", answer)
        with pytest.raises(ValueError, match="Incomplete review input"):
            loop._challenge_focused_change(flow, "local", [], "def value(a):\n    return a[0]", target="value")


@pytest.mark.parametrize("reference,usable", [
    ("def check(xs):\n    return sum(xs)", True),
    ("def check(xs):\n    return len(xs)", True),
    ("def check(xs):\n    'Renamed'\n    n: int = 0\n    for i in xs:\n        n += i\n    return n", False),
    ("def check(ys):\n    return sum(ys)", False),
    ("def check(xs):\n    return open('not-a-file')", False),
    ("import external\ndef check(xs):\n    return sum(xs)", False),
    ("def check(xs):\n    pass", False),
    ("def check(", False),
])
def test_independent_calculation_is_blind_scoped_and_traced(monkeypatch, reference, usable):
    flow = SimpleNamespace(user_prompt="Sum the numbers.", timeout=60, selected_model="local")
    candidate = "def check(xs):\n    accum = 0\n    for item in xs:\n        accum += item\n    return accum"
    context = ["def check(xs): pass"]
    probes = [dict(clause=flow.user_prompt, example="check([918,4])", expected="922"),
              dict(clause=flow.user_prompt, example="check([-77])", expected="-77")]
    def derive(model, payload, **kwargs):
        assert json.loads(payload) == {"request":flow.user_prompt, "source_context":context,
                                       "function":"check"}
        assert kwargs["provider_route"] == "local" and not kwargs["allow_cloud_fallback"]
        return json.dumps({"calculation":reference})
    monkeypatch.setattr(loop, "generate_llm_response", derive)
    result = loop._independent_calculation(flow, "local", context, candidate, "check", probes)
    if usable:
        code, rows = result
        assert code == reference
        assert [r.observed for r in rows] == (["922", "-77"] if "sum" in reference else ["2", "1"])
    else:
        assert result is None


@pytest.mark.parametrize("second_reading,expected", [("1","1"), ("9","9"), ("7",None)])
def test_check_only_unsettled_replacement_and_withhold_outcomes(monkeypatch, second_reading, expected):
    flow = SimpleNamespace(user_prompt="Preserve the input.", timeout=60, selected_model="local",
                           focused_tool_loop_model_calls=0)
    initial = [{"example":"f(3)", "expected":"3"}, {"example":"f(4)", "expected":"4"}]
    current = [initial[0], {"example":"f(1)", "expected":"9"}]
    rows = [SimpleNamespace(observed="3"), SimpleNamespace(observed="1")]
    def derive(model, payload, **kwargs):
        assert json.loads(payload) == {"request":flow.user_prompt, "signatures":["f(x)"],
                                       "inputs":{"first":"f(1)"}}
        return json.dumps({"first":second_reading})
    monkeypatch.setattr(loop, "generate_llm_response", derive)
    def run():
        loop._confirm_replacements(flow, "local", "def f(x): return 'private'", initial, current, rows)
    if expected is None:
        with pytest.raises(ValueError):
            run()
    else:
        run()
        assert current[1]["expected"] == expected
    assert current[0] is initial[0] and flow.focused_tool_loop_model_calls == 1


def test_writer_receives_original_links_instead_of_disputed_rules():
    rules = {"c1":"safe", "c2_1":"guess", "c2_2":"alternate", "c3":"linked", "c4":"keep"}
    trace = [{"ids":["c1","c2_1"]}, {"ids":["c2_2"],"dependencies":["c3"]}]
    given, links = loop._writer_contract(rules, trace)
    assert given == {"c1":"safe", "c4":"keep"}
    assert links == [["c2_1", "c2_2", "c3"]]
    assert loop._writer_contract(rules, trace[:1]) == (rules, [])
    revised, _ = loop._writer_contract(rules, trace, rechecked={"c3"})
    assert revised == {**given, "c3":"linked"}
    assert len(rules) == 5


def test_disputed_sequence_recheck_indexes_only_bound_inputs(monkeypatch):
    flow = SimpleNamespace(user_prompt="Count qualifying visits.", selected_model="local", timeout=30)
    probe = {"example":"count([4, 2], minimum=3)", "expected":"private"}
    measurements = {"arg0[0]":{"eligible":"yes", "state":"4"},
                    "arg0[1]":{"eligible":"no", "state":"below minimum"}}
    def generate(model, payload, **kwargs):
        packet = json.loads(payload)
        assert "private" not in payload
        assert packet["indexed_inputs"] == {
            "arg0[0]": {"value":"4", "index":0, "prefix_count_including_current":1, "remaining_count":1},
            "arg0[1]": {"value":"2", "index":1, "prefix_count_including_current":2, "remaining_count":0},
        }
        assert kwargs["response_format"]["required"] == ["measurements", "first"]
        return json.dumps({"measurements":measurements, "first":"1"})
    monkeypatch.setattr(loop, "generate_llm_response", generate)
    def run():
        return loop._blind_probe_values(flow, "local", "def count(items, minimum): return 'private'",
                                        [probe], trace_input="([4, 2], 3)")
    assert run() == (loop._probe_value("1"),)
    for incomplete in ({"eligible":"unknown", "state":"below minimum"}, "2", {"state":"below minimum"}):
        measurements["arg0[1]"] = incomplete
        with pytest.raises(ValueError, match="Missing input measurements"):
            run()
    del measurements["arg0[1]"]
    with pytest.raises(ValueError, match="Missing input measurements"):
        run()


def test_prediction_echo_is_bound_to_its_own_supplied_input(monkeypatch):
    task = SimpleNamespace(user_prompt="Compare labels.", timeout=60, selected_model="local")
    inputs = [{"example":"f('a->b', limit=1)"}, {"example":"f('b', limit=2)"}]
    reply = "f('a->b', limit=1) -> [(1, 5, False)]"
    monkeypatch.setattr(loop, "generate_llm_response", lambda *a, **k:
                        json.dumps({"first":reply, "second":reply}))
    values = loop._blind_probe_values(task, "local", "def f(text, limit): pass", inputs)
    assert values == (loop._probe_value("[(1, 5, False)]"), None)
    assert loop._prediction_value("'x -> y'", "f(1)") == ("str", "x -> y")


@pytest.mark.parametrize("reply", ["g(1) -> 1", "f(True) -> 1", "f(1) -> 1 -> 2",
                             "f(1) -> unknown", "f(1) -> run()", "f(1) -> 1 + 1", "f(1) -> "])
def test_prediction_rejects_wrong_call_or_nonliteral(reply):
    with pytest.raises(ValueError):
        loop._prediction_value(reply, "f(1)")


def test_unknown_second_prediction_neither_confirms_nor_invalidates_first(monkeypatch):
    flow = SimpleNamespace(user_prompt="Resolve defaults.", timeout=60, selected_model="local")
    inputs = [{"example":"f(0)", "expected":"None"}, {"example":"f(1)", "expected":"1"}]
    def derive(model, request, **options):
        packet = json.loads(request)
        assert "expected" not in request and "private" not in request
        assert packet["inputs"] == {"first":"f(0)", "second":"f(1)"}
        return json.dumps({"first":"None", "second":"unknown"})
    monkeypatch.setattr(loop, "generate_llm_response", derive)
    source = "def f(x): return 'private'"
    got = loop._blind_probe_values(flow, "local", source, inputs)
    assert got == (loop._probe_value("None"), None)
    assert not loop._confirm_probe_contract(flow, "local", source, inputs)


@pytest.mark.parametrize("second", [1, 3])
def test_repeated_input_gets_at_most_one_blind_retry(monkeypatch, second):
    from tech_connector.services.prompt.literal_function_probe import DuplicateLiteralInput
    flow = SimpleNamespace(user_prompt="Triple the magnitude.", timeout=60, selected_model="local",
                           focused_tool_loop_model_calls=1, focused_tool_loop_diagnostics=[], status_callback=None)
    packets = []
    def derive(model, request, **options):
        assert "private" not in request and "abs(n)" not in request
        packets.append(json.loads(request))
        val = 1 if len(packets) == 1 else second
        return json.dumps({"arguments":{"n":val}, "expected":str(val*3)})
    monkeypatch.setattr(loop, "generate_llm_response", derive)
    def fresh():
        return loop._fresh_replacement(flow, "local", "f", "def f(n: int): return abs(n)*3",
                                       flow.user_prompt, [{"example":"f(n = 1)", "expected":"private"}])
    if second == 1:
        with pytest.raises(DuplicateLiteralInput):
            fresh()
    else:
        assert fresh()["example"] == "f(3)"
    assert flow.focused_tool_loop_model_calls == len(packets) == 2
    assert flow.focused_tool_loop_diagnostics == ["focused_duplicate_replacement"]
    assert "feedback" not in packets[0] and packets[1].pop("feedback")
    assert packets[0] == packets[1]


def test_literal_eager_projection_and_local_dictionary_preserve_source():
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    code = """def reorder(rows, lookup):
    latest: int | None = max(row[0] for row in rows)
    local = dict(lookup)
    local.pop(latest, None)
    local.pop(100, None)
    local.setdefault(1, 7)
    local.setdefault(2, 3)
    return (sorted(x[1] for x in rows if x[0] in local), lookup.get(latest), local.get(latest, -1))
"""
    row, = observe_literal_calls(code, "reorder", ["reorder([(4, 1), (1, 3), (2, 6)], {4: 2, 1: 4})"])
    assert row.observed == "([3, 6], 2, -1)"


@pytest.mark.parametrize("line", [
    "mapping.pop(2)", "clone = mapping; clone.pop(4, 1)",
    "mapping.setdefault(5, 0)",
    "out = mapping.get(1); out.sort()", "g = (x for x in mapping)",
    "g = any(x for x in mapping)", "g = max(k for k in mapping for v in mapping)",
    "out = {}; g = max(out.setdefault(x, 1) for x in mapping)",
    "g = (max([x]) for x in mapping)", "g = max(x for x in range(200000))",
])
def test_literal_map_and_projection_reject_side_effects_and_lazy_inputs(line):
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    source = "def inspect_data(mapping):\n    " + line + "\n    return mapping\n"
    with pytest.raises(ValueError):
        observe_literal_calls(source, "inspect_data", ["inspect_data({1:[3, 2], 2:4})"])


def test_literal_conditional_pass_and_local_sort_preserve_input():
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    source = """def ordered(values):
    out = list(values)
    if not out:
        pass
    else:
        out.sort()
    return (values, out)
"""
    results = observe_literal_calls(source, "ordered", ["ordered([3, 1, 2])", "ordered([])"])
    assert [r.observed for r in results] == ["([3, 1, 2], [1, 2, 3])", "([], [])"]


@pytest.mark.parametrize("stmt", [
    "pass", "while False: pass", "values.sort()", "out = values; out.sort()",
    "out = list(values); out.sort(reverse=True)", "out = list(values); out.sort(1)",
    "out = list(values)\n    for x in out: out.sort()",
    "if False: values.sort(key=abs)",
])
def test_literal_sort_and_pass_do_not_allow_placeholders_or_unsafe_writes(stmt):
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    source = "def ordered(values):\n    " + stmt + "\n    return values\n"
    with pytest.raises(ValueError):
        observe_literal_calls(source, "ordered", ["ordered([3, 1, 2])"])


def test_replacement_checks_arguments_without_exposing_source_or_earlier_answers(monkeypatch):
    flow = SimpleNamespace(user_prompt="Preserve input order. Include each element twice.",
                           timeout=60, selected_model="local")
    previous = [dict(clause=flow.user_prompt, example="repeat(items=[1])", expected="secret"),
                dict(clause=flow.user_prompt, example="repeat(items = [1])", expected="corrected")]
    reply = dict(arguments={"items": [4, 2]}, expected="[4, 4, 2, 2]")
    code = "def repeat(items: list):\n    return items + items"
    def generate(model, request, **kwargs):
        assert flow.user_prompt in request and "secret" not in request and "items + items" not in request
        assert json.loads(request)["already_tried"] == ["repeat(items=[1])"]
        assert "corrected" not in request
        assert kwargs["response_format"]["properties"]["arguments"]["properties"]["items"] == {
            "type": "array", "items": {"type": "integer"}}
        assert not kwargs["allow_cloud_fallback"]
        return json.dumps(reply)
    monkeypatch.setattr(loop, "generate_llm_response", generate)
    def check():
        return loop._replacement_probe(flow, "local", "repeat", code, "Include each element twice.", previous)
    probe = check()
    observed = loop._literal_probe_results(flow.user_prompt, code, [probe], "repeat")
    assert observed[0].observed == "[4, 2, 4, 2]"
    assert loop._literal_finding(flow.user_prompt, code, [probe], observed)
    for malformed in ([1], "load_project()", "list", [True], ["2"]):
        reply["arguments"]["items"] = malformed
        with pytest.raises(ValueError):
            check()


@pytest.mark.parametrize("annotation, example, expected", [
    ("list", "pick([1, 3])", "integer"),
    ("list", "pick(values=['A','B'])", "string"),
    ("list[bool]", "pick([])", "boolean"),
    ("list[float]", "pick([1])", "number"),
    ("list", "pick([('A',1)])", None),
    ("list", "pick([1, True])", None),
    ("list", "pick([])", None),
    ("list[tuple]", "pick([])", None),
])
def test_probe_uses_known_scalar_array_shapes_only(annotation, example, expected):
    import ast
    param = ast.parse(f"def pick(values: {annotation}): pass").body[0].args.args[0]
    kinds = {"int":"integer", "float":"number", "bool":"boolean", "str":"string"}
    assert loop._probe_list_type(param, 0, [{"example":example}], kinds) == expected


def test_replacement_binds_native_scalars_and_isolates_literal_values(monkeypatch):
    flow = SimpleNamespace(user_prompt="Keep all fields.", timeout=60, selected_model="local")
    code = ("def pack(pair: tuple, count: int, flag: bool, scale: float, tag: str):\n"
            "    return (pair, count, flag, scale, tag)")
    args = {"pair": "3, 7", "count": 4, "flag": True, "scale": 0.5, "tag": "x', code()"}
    expected = repr(((3, 7), 4, True, 0.5, args["tag"]))

    def generate(model, payload, **kwargs):
        fields = kwargs["response_format"]["properties"]["arguments"]["properties"]
        assert [field["type"] for field in fields.values()] == [
            "string", "integer", "boolean", "number", "string"]
        return json.dumps({"arguments": args, "expected": expected})

    monkeypatch.setattr(loop, "generate_llm_response", generate)

    def check():
        return loop._replacement_probe(flow, "local", "pack", code, flow.user_prompt, [])

    observed, = loop._literal_probe_results(flow.user_prompt, code, [check()], "pack")
    assert observed.observed == expected
    for key, malformed in (("count", True), ("count", ": 7,"), ("flag", 1),
                           ("scale", False), ("pair", "1, 2)"), ("pair", "fetch()")):
        original, args[key] = args[key], malformed
        with pytest.raises(ValueError):
            check()
        args[key] = original


def test_only_measured_progress_with_no_regression_earns_a_repair_attempt():
    request = "Keep positive values. Keep negative values."
    probes = [dict(clause="Keep positive values.", example="keep(4)", expected="4"),
              dict(clause="Keep negative values.", example="keep(-2)", expected="-2")]
    wrong = "def keep(x):\n    return 0"
    half = "def keep(x):\n    return abs(x)"
    swapped = "def keep(x):\n    return -abs(x)"
    fixed = "def keep(x):\n    return x"
    check = lambda old, new: loop._restored_conditions(request, old, new, probes, "keep")
    assert check(wrong, half) == {"Keep positive values."}
    assert check(half, fixed) == {"Keep negative values."}
    assert not check(half, swapped)
    assert not check(half, half)
    assert not check("", fixed)
    assert not check(wrong, "def keep(x):\n    return unknown(x)")


def test_set_algebra_observes_sizes_without_mutating_or_predicting_order():
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    code = """def compare(a, b):
    c = a & b
    c.add(15)
    return len(c), len(a | b), len(a ^ b), len(a - b), len(a), len(b)
"""
    row, = observe_literal_calls(code, "compare", ["compare({2,3,5}, {3,5,7})"])
    assert row.observed == "(3, 4, 2, 1, 3, 3)"
    for expr in ("a & 1", "a | [1]", "list(a & b)"):
        with pytest.raises(ValueError):
            observe_literal_calls("def compare(a,b): return " + expr, "compare",
                                  ["compare({2,3,5}, {3,5,7})"])


def test_literal_break_exits_only_the_inner_loop():
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    code = """def extract(data):
    result = []
    for row in data:
        i = 0
        while i < len(row):
            if row[i]:
                result.append(row[i])
                break
            i += 1
    return result
"""
    row, = observe_literal_calls(code, "extract", ["extract([[0, 2, 3], [], [4]])"])
    assert row.observed == "[2, 4]"


def test_keyword_examples_and_nested_annotations_keep_argument_identity():
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    code = """def read(rows: list[tuple[str, int]], /, offset: int, count: int) -> list[int]:
    if not isinstance(count, int) or isinstance(count, bool):
        raise TypeError()
    values: list[int] = [row[1] for row in rows]
    return values[offset:offset + count]
"""
    first = ">>> read([('x', 4), ('y', 9)], count=1, offset=1)"
    second = "read([], 0, count=False)"
    rows = observe_literal_calls(code, "read", [first, second])
    assert [r.observed for r in rows] == ["[9]", "TypeError"]
    for wrong in ("read(rows=[], offset=0, count=1)", "read([], 0, offset=1)",
                  "read([], off=1, count=1)", "read([], offset=1, **{})",
                  "read([], offset=1, count=get_count())"):
        with pytest.raises(ValueError):
            observe_literal_calls(code, "read", [wrong])
    with pytest.raises(ValueError):
        observe_literal_calls(code, "read", [first, "read([('x', 4), ('y', 9)], 1, 1)"])
    with pytest.raises(ValueError):
        observe_literal_calls(code.replace("list[int]", "list[loader()]"), "read", [first])


def test_planning_subtasks_pass_rules_but_no_examples_to_the_writer(tmp_path, monkeypatch):
    _exercise_partitioned_review(tmp_path, monkeypatch, disagree=False, independent=None)


@pytest.mark.parametrize("independent", [True, False])
def test_changed_predictions_need_fresh_review(tmp_path, monkeypatch, independent):
    _exercise_partitioned_review(tmp_path, monkeypatch, disagree=True, independent=independent)


def test_linked_clauses_require_joint_contract_without_leaking_probes(tmp_path, monkeypatch):
    _exercise_partitioned_review(tmp_path, monkeypatch, disagree=False, independent=None, linked=True)


def _exercise_partitioned_review(tmp_path, monkeypatch, *, disagree, independent, linked=False):
    source = "def price(x): return x\n"
    after = "def price(x: int) -> int:\n    return abs(x)\n"
    (tmp_path / "unit.py").write_text(source)
    route = SimpleNamespace(provider="llamacpp", model="local")
    flow = SimpleNamespace(
        user_prompt=("Revise price. Accept integers. Use the magnitude. Preserve zero. "
                     "Keep positive values. Preserve the input."),
        settings={"experimental_focused_tool_loop": True}, selected_model="local",
        manifest=[{"path": "unit.py"}], approval_id="id", approved_plan_id="id",
        root=tmp_path, dry_run=True, timeout=120, status_callback=None, timings=[],
        implementation_plan={}, focused_tool_loop_diagnostics=[])
    calls = []

    def generate(model, payload, **kwargs):
        calls.append(json.loads(payload))
        current = calls[-1]
        assert flow.user_prompt in payload and "def price(x)" in payload
        assert "71234" not in payload and "95876" not in payload
        assert kwargs["options"]["_fit_edit_reply"]
        if "focus" in current:
            n = -71234 if len(calls) == 1 else 95876
            return json.dumps({"rules":dict.fromkeys(current["focus"], "preserve magnitude"),
                               "probe":{"id":current["focus"][-1], "example":f"price({n})",
                                        "expected":str(n if disagree else abs(n))}})
        schema = kwargs["response_format"]["oneOf"][0]["properties"]
        proposal = {"action": "propose_changes", "changes": [
            dict(action="replace_symbol", path="unit.py", target_symbol="price", new_content=after)]}
        if linked:
            assert "withdrawn" not in payload
            assert list(current["behavior_rules"]) == ["c1", "c2", "c4", "c6"]
            assert current["linked_requirements"] == [["c3", "c5"]]
            assert len(current["focus_by_id"]) == 6
            assert schema["outcomes"]["required"] == ["c3", "c5"]
            proposal["outcomes"] = {"c3":"abs(x)", "c5":"unchanged if x > 0"}
        else:
            assert len(current["behavior_rules"]) == 6
            assert "outcomes" not in schema
        return json.dumps(proposal)

    challenges = []
    def challenge(*args, **kwargs):
        challenges.append(kwargs)
        if not independent:
            raise ValueError("no independent check available")
        return ""
    monkeypatch.setattr(loop, "current_model_provider_route", lambda: route)
    monkeypatch.setattr(loop, "generate_llm_response", generate)
    if linked:
        def disputed(workflow, provider, context, targets, trace):
            trace.append({"ids":["c3"], "dependencies":["c5"], "elapsed_ms":1})
            probes = [{"clause":targets[key], "example":f"price({value})", "expected":str(abs(value))}
                      for key, value in (("c3",-71234), ("c5",95876))]
            return {k:("withdrawn" if k in {"c3","c5"} else v) for k, v in targets.items()}, probes
        monkeypatch.setattr(loop, "_focused_behavior_parts", disputed)
    if disagree:
        monkeypatch.setattr(loop, "_blind_probe_values",
                            lambda *args: (loop._probe_value("71234"), loop._probe_value("95876")))
        monkeypatch.setattr(loop, "_challenge_focused_change", challenge)
    result = loop.try_focused_edit(flow)
    assert bool(result and result.ok) == (independent is not False)
    assert len(calls) == (1 if linked else 3)
    if disagree:
        assert "focused_recheck_matches_local_trace" in flow.focused_tool_loop_diagnostics
        assert len(challenges) == 1 and challenges[0]["independent"]
    else:
        assert "focused_probes_verified_locally" in flow.focused_tool_loop_diagnostics
        assert not challenges
    assert (tmp_path / "unit.py").read_text() == source


def test_only_bounded_local_collections_are_writable_in_a_loop():
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    source = """def totals(data: list) -> list:
    out = [0] * len(data)
    for i in range(1, len(data)):
        out[i] = sum(data[i - 1:i + 1])
    n = len(out)
    while n > 0:
        n -= 1
        out[n] = out[n] + n
    copy = out[:]
    copy[0] = 1
    return (copy, out)
"""
    rows = observe_literal_calls(source, "totals", ["totals([5, 4, 1])"])
    assert rows[0].observed == "([1, 10, 7], [0, 10, 7])"


@pytest.mark.parametrize("stmt", [
    "while True: x = 0", "x = [1] * 1000000000", "x = 1000000000 * [2]",
    "data[0] = []", "data[0][0] = 1", "copy = data[:]; copy[0][0] = 2",
    "x = data; x += [2]", "x = list(range(1000000))", "data[:] = [0]",
    "x = []; x.append(x)", "x = [[1]]; x[0] = x",
])
def test_literal_loops_reject_excessive_work_and_indirect_writes(stmt):
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    source = "def update(data):\n    " + stmt + "\n    return data\n"
    with pytest.raises(ValueError):
        observe_literal_calls(source, "update", ["update([[3]])"])


def test_review_can_challenge_a_second_exception_in_one_sentence(monkeypatch):
    flow = SimpleNamespace(user_prompt="Never charge a fee when suspended or exempt.",
                           selected_model="local", timeout=15)
    def answer(model, payload, **kwargs):
        packet = json.loads(payload)
        assert packet["request"] == flow.user_prompt
        assert packet["clauses"] == {"c1_2": "exempt."}
        return json.dumps(dict(clause_id="c1_2", example="fee(False, True)", expected="0",
                               line=2, observed="1", status="disputed"))
    monkeypatch.setattr(loop, "generate_llm_response", answer)
    finding = loop._challenge_focused_change(
        flow, "local", [], "def fee(suspended, exempt):\n    return 0 if suspended else 1",
        reviewed=[dict(clause="Never charge a fee when suspended", example="fee(True, False)")],
        independent=True, target="fee")
    assert "exempt" in finding


@pytest.mark.parametrize("truncated", [False, True])
def test_missing_blind_probes_cannot_collapse_complex_review_to_one_input(tmp_path, monkeypatch, truncated):
    source = "def weight(x): return x\n"
    after = "def weight(x: int) -> int:\n    return x * 2\n"
    (tmp_path / "unit.py").write_text(source)
    route = SimpleNamespace(provider="llamacpp", model="local")
    flow = SimpleNamespace(
        user_prompt="Revise weight. Double positives. Preserve negatives.",
        settings={"experimental_focused_tool_loop": True}, selected_model="local",
        manifest=[{"path": "unit.py"}], approval_id="id", approved_plan_id="id",
        root=tmp_path, dry_run=True, timeout=30, status_callback=None, timings=[],
        implementation_plan={}, focused_tool_loop_diagnostics=[])
    seen = []

    def generate(model, payload, **kwargs):
        assert not kwargs["allow_cloud_fallback"]
        assert kwargs["options"]["temperature"] == 0
        data = json.loads(payload)
        if "proposed_file" in data:
            seen.append(data)
            if len(seen) == 1:
                return json.dumps(dict(clause_id="c2", example="weight(3)", line=2,
                                       expected="6", observed="6", status="no_counterexample"))
            assert "c2" not in data["clauses"]
            assert data["already_checked_inputs"] == ["weight(3)"]
            return json.dumps(dict(clause_id="c3", example="weight(-2)", line=2,
                                   expected="-2", observed="-2", status="no_counterexample"))
        return json.dumps({"action": "propose_changes", "changes": [
            dict(action="replace_symbol", path="unit.py", target_symbol="weight", new_content=after)]})

    monkeypatch.setattr(loop, "current_model_provider_route", lambda: route)
    monkeypatch.setattr(loop, "generate_llm_response", generate)
    def inputs(*args):
        if truncated:
            raise loop.LocalReplyError("Truncated auxiliary example")
        return []
    monkeypatch.setattr(loop, "_focused_probe_inputs", inputs)
    assert loop.try_focused_edit(flow) is None
    assert len(seen) == 2
    assert "focused_review_disputed" in flow.focused_tool_loop_diagnostics
    if truncated:
        assert "focused_probe_unavailable:LocalReplyError" in flow.focused_tool_loop_diagnostics
    assert (tmp_path / "unit.py").read_text() == source


def test_local_set_and_group_operations_are_measured_without_input_mutation():
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    source = """def summarize(rows):
    items: set = set()
    groups = {}
    for group, label in rows:
        items.add(label)
        groups.setdefault(group, []).append(label)
    items.discard(None)
    return (len(groups), next(iter(items)))
"""
    row, = observe_literal_calls(source, "summarize", [
        "summarize([(0, None), (1, 'a'), (1, 'a')])"])
    assert row.observed == "(2, 'a')"
    with pytest.raises(ValueError):
        observe_literal_calls(source, "summarize", ["summarize([(1, 'a'), (2, 'b')])"])
    for stmt in ("data.setdefault(1, []).append(9)", "data[0].add(1)", "data[0].discard(1)"):
        with pytest.raises(ValueError):
            observe_literal_calls("def f(data):\n    " + stmt + "\n    return data",
                                  "f", ["f({0: []})"])
