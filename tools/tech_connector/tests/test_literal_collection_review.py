"""Verify concrete collection results without evaluating model-supplied code."""
import pytest

from tech_connector.services import project_edit_tool_loop_service as loop
from tech_connector.services.prompt.literal_function_probe import observe_literal_calls


def test_text_identifier_guidance_only_for_structured_arguments():
    import ast

    def guide(signature):
        return loop._probe_type_guidance(ast.parse(f"def sample({signature}): pass").body)

    assert "value and type" in guide("records: dict, name: str")
    assert "value and type" in guide("groups: list[tuple], *, key: str")
    assert not guide("records: list, radius: float")
    assert not guide("text: str")


def test_owned_priority_queue_and_direct_dictionary_pairs_use_builtin_semantics():
    code = """def choose(by_id):
    pending = []
    for ident, tags in by_id.items():
        pending.append((ident, tags))
    pending.sort(key=lambda entry: (len(entry[1]), entry[0]))
    ident, tags = pending.pop(0)
    return ident, tags, len(pending)
"""
    row, = observe_literal_calls(code, "choose", ["choose({'y':[1], 'z':[2,3], 'a':[4]})"])
    assert row.observed == "('a', [4], 2)"


@pytest.mark.parametrize("body", [
    "return records.pop(0)",
    "copied = list(records); return copied.pop().pop()",
    "return sorted(records, key=lambda r: len(r.pop()))",
    "return sorted(records, key=lambda len: len(len[0]))",
    "return sorted(records, key=lambda r: len(r[0], r[1]))",
    "return records.items()",
    "store = {'a': 1}\n    for k, v in store.items():\n        store.pop(k)\n    return store",
])
def test_new_trace_forms_still_refuse_arbitrary_calls_and_caller_mutations(body):
    with pytest.raises(ValueError):
        observe_literal_calls("def fn(records):\n    "+body, "fn", ["fn([[1,2]])"])


def test_missing_inner_key_is_checked_separately_from_a_known_group():
    from tech_connector.services.prompt.literal_function_probe import nested_lookup_warning
    source = """def record_minimum(samples):
    scores = {}
    for team, member, value in samples:
        if team not in scores or value < scores[team][member]:
            scores.setdefault(team, {})
            scores[team][member] = value
    return scores
"""
    assert "scores[team][member]" in nested_lookup_warning(source, "record_minimum")
    for variant in (
        source.replace("or value", "or member not in scores[team] or value"),
        source.replace("scores[team][member]:", "scores[team].get(member, value):"),
        source.replace("scores[team][member] = value", "totals[team][member] = value"),
        source.replace("scores = {}", "scores = defaults()"),
    ):
        assert nested_lookup_warning(variant, "record_minimum") == ""
    assert nested_lookup_warning(source, "another_owner") == ""


def test_typed_set_results_ignore_order_but_keep_shape_and_types():
    assert loop._probe_value("({'b', 'a'}, set())") == loop._probe_value("({'a','b'}, set())")
    assert loop._probe_value("{True}") != loop._probe_value("{1}")
    assert loop._probe_value("set()") != loop._probe_value("{}")
    assert loop._probe_value("{1}") != loop._probe_value("[1]")


@pytest.mark.parametrize("text", ["{True, 1}", "{1, 1}", "set(range(10))", "{x for x in y}",
                                  "{[]}", "set(*[])", "{foo()}", "set(unknown=())"])
def test_ambiguous_or_executable_set_text_is_rejected(text):
    with pytest.raises(ValueError):
        loop._probe_value(text)


def test_trace_copies_projects_and_sorts_stably_before_local_mutations():
    code = """def reduce_events(items, tags, initial):
    output = dict(initial)
    active = set(tags)
    ranked = [(v[0], i, v[1]) for i, v in enumerate(items)]
    ranked.sort(key=lambda v: (v[0], v[1]))
    result = []
    for t, i, name in ranked:
        if name in output:
            del output[name]
        active.add(name)
        result.append(name)
    return result, active, output"""
    call = "reduce_events([(8,'d'),(4,'b'),(4,'c')], {'a'}, {'c':3})"
    example = {"clause": "Record the sequence", "example": call, "expected": "([],set(),{})"}
    row, = loop._literal_probe_results("Record the sequence", code, [example], "reduce_events")
    assert loop._probe_value(row.observed) == loop._probe_value("(['b','c','d'],{'a','b','c','d'}, {})")


def test_sorted_with_static_key_and_direct_enumeration():
    code = """def view(data):
    result = []
    for i, row in enumerate(sorted(data, key=lambda r: r['n'])):
        result.append((i,row['n']))
    return result"""
    result, = observe_literal_calls(code, "view", ["view([{'n':5},{'n':2}])"])
    assert result.observed == "[(0, 2), (1, 5)]"


@pytest.mark.parametrize("body", [
    "del rows[0]", "copy = rows; del copy[0]", "del rows", "del rows[:]",
    "copy = list(rows); copy.sort(key=lambda x: x.pop(0))",
    "return sorted(rows, key=lambda x: rows[0])",
    "return sorted(rows, key=lambda x: x.__class__)",
    "if False: sorted(rows, key=lambda x: bad(x))",
    "if False: sorted(rows, key=lambda x, y=2: x[y])",
    "return list(enumerate(rows))", "return (lambda x: x[0])(rows)",
    "copy = list(rows)\n    for i,x in enumerate(copy): del copy[0]",
    "return [x for i,x in enumerate(set(rows))]",
])
def test_never_run_supplied_callables_or_mutate_inputs(body):
    with pytest.raises(ValueError):
        observe_literal_calls("def view(rows):\n    " + body + "\n    return rows", "view", ["view([1,2])"])


@pytest.mark.parametrize("constructor,write", [("set", "active.add(tag)"), ("dict", "active[tag] = 1")])
def test_copied_state_advice_requires_matching_read_and_write(constructor, write):
    from tech_connector.services.prompt.literal_function_probe import copied_state_warning
    source = f"""def accumulate(inputs, start):
    active = {constructor}(start)
    for tag, other in inputs:
        if tag in start:
            continue
        {write}
    return active"""
    message = copied_state_warning(source, "accumulate")
    assert message and "active" in message and "start" in message
    for variant in (source.replace("tag in start", "tag in active"),
                    source.replace("tag in start", "other in start"),
                    source.replace("tag in start", "tag not in start"),
                    source.replace("continue", "return active")):
        assert copied_state_warning(variant, "accumulate") == ""


def test_signed_sort_keys_preserve_ties_and_use_measured_results():
    code = """def arrange(frames):
    entries = list(frames)
    entries.sort(key=lambda img: -img['width'])
    return [img['label'] for img in entries]
"""
    request = "Arrange frames by decreasing width."
    probe = dict(clause=request, expected="['b','c','a']",
                 example="arrange([{'label':'a','width':2},{'label':'b','width':8},"
                         "{'label':'c','width':8}])")
    rows = loop._literal_probe_results(request, code, [probe], "arrange")
    assert rows and not loop._literal_finding(request, code, [probe], rows)
    ascending = code.replace("-img", "+img")
    rows = loop._literal_probe_results(request, ascending, [probe], "arrange")
    assert rows and loop._literal_finding(request, ascending, [probe], rows)


def test_mixed_sign_sort_on_lengths_and_numeric_fields():
    code = """def rank(points):
    return sorted(points, key=lambda p: (-len(p[0]), +p[1]))
"""
    row, = observe_literal_calls(code, "rank", ["rank([('a', 9), ('abc', 4), ('xyz', -2)])"])
    assert row.observed == "[('xyz', -2), ('abc', 4), ('a', 9)]"


@pytest.mark.parametrize("key", ["-record.pop(0)", "-len(record.pop())", "-rows[0]",
                                  "not record[0]", "~record[0]", "-record[0].value", "-f(record)"])
def test_signed_key_is_still_only_a_structural_projection(key):
    code = f"def order(rows):\n    if False: sorted(rows, key=lambda record: {key})\n    return rows"
    with pytest.raises(ValueError):
        observe_literal_calls(code, "order", ["order([[2]])"])


def test_signed_keys_do_not_coerce_non_numeric_values():
    code = "def order(rows): return sorted(rows, key=lambda row: -row[0])"
    with pytest.raises(ValueError):
        observe_literal_calls(code, "order", ["order([['2']])"])


@pytest.mark.parametrize("constructor,update", [
    ("set()", "seen.add(item[1])"), ("{}", "seen[item[1]] = True")
])
def test_precomputed_membership_advice_matches_key_and_collection(constructor, update):
    from tech_connector.services.prompt.literal_function_probe import copied_state_warning
    code = f"""def track(events):
    seen = {constructor}
    active = [e for e in events if e[0] and e[1] not in seen]
    active.sort(key=lambda e: -e[2])
    for item in active:
        {update}
    return seen
"""
    message = copied_state_warning(code, "track")
    assert "seen" in message and "item[1]" in message and "line 5" in message
    for variant in (
        code.replace("e[1] not in", "e[2] not in"),
        code.replace("not in seen", "not in other"),
        code.replace("for item in active", "for item in events"),
        code.replace("and e[1]", "or e[1]"),
        code.replace("for item in active:", "for item in active:\n        if item[1] in seen: continue"),
        code.replace("for item in active:", "active = list(events)\n    for item in active:"),
    ):
        assert not copied_state_warning(variant, "track")


def test_inline_membership_advice_handles_different_names_and_plain_values():
    from tech_connector.services.prompt.literal_function_probe import copied_state_warning
    source = """def count(words):
    indexed = set()
    for word in sorted([w for w in words if w not in indexed]):
        indexed.add(word)
    return len(indexed)
"""
    assert "indexed" in copied_state_warning(source, "count")
