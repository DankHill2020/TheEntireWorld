"""Coverage tests use unrelated inputs and do not contact a provider."""
import ast
from types import SimpleNamespace

from tech_connector.services.project_edit.source.input_coverage import bindings, unread, unexercised


def test_transport_arrays_are_decoded_only_at_declared_input_positions():
    import pytest
    from tech_connector.services.project_edit.source.tuple_contracts import bind_record_literal
    layout = {"readings": ["sensor", "time"]}
    source = "{'readings': [['a', 5], ('b', 6)], 'labels': [['x', 'y']]}"
    assert ast.literal_eval(bind_record_literal(source, layout)) == {
        "readings": [("a", 5), ("b", 6)], "labels": [["x", "y"]]}
    with pytest.raises(ValueError):
        bind_record_literal("{'readings': [[1]]}", layout)


def test_flow_outline_keeps_request_and_interface_independent_of_implementation():
    import json
    from tech_connector.services.project_edit.source.input_coverage import flow_outline
    fn = ast.parse("def group(samples: list, channels: dict) -> list: return rejected_body()").body[0]
    request = "Collect peaks by channel. Skip muted channels. Leave disconnected samples alone."

    clauses = {"c1": "Collect peaks by channel.", "c2": "Skip muted channels.", "c3": "Leave disconnected samples alone."}

    def infer(guide, packet, schema):
        assert json.loads(packet) == {"request": request, "clauses": clauses,
                                      "interface": "group(samples: list, channels: dict) -> list"}
        assert "rejected_body" not in guide
        return {key: {"phase": "per record", "effect": f"apply_{key}(samples, channels)"}
                for key in reversed(schema["required"])}

    result = flow_outline(fn, request, clauses, infer)
    assert result.splitlines() == [f"[per record] {v} => apply_{k}(samples, channels)" for k, v in clauses.items()]
    missing = {k: {"phase": "per record", "effect": "read samples"} for k in clauses}
    assert not flow_outline(fn, request, clauses, lambda *_: missing)
    echoed = {k: {"phase": "invariant", "effect": v} for k, v in clauses.items()}
    assert not flow_outline(fn, request, clauses, lambda *_: echoed)
    assert not flow_outline(fn, request, clauses, lambda *_: {"c1": "partial"})


def test_parameter_roles_determine_units_for_multiple_simultaneous_bounds():
    from tech_connector.services.project_edit.source.input_coverage import dimensional_context
    fn = ast.parse("def budgets(costs: dict, grants: set, seats: int, cash: float) -> dict: pass").body[0]
    roles = {"seats":"number of entries", "cash":"aggregate amount", "grants":"costs keys"}
    facts = dimensional_context(fn, roles, {"bound by seats":"lower bound", "bound by cash":"upper bound",
                                          "ranking":"value ascending", "ties":"key descending"})
    description = " ".join(facts)
    assert "len(result) >= seats" in description and "seats - len(unchanged_entries)" in description
    assert "sum(result.values()) <= cash" in description
    assert "cash - sum(unchanged_entries.values())" in description
    assert "value ascending" in description and "key descending" in description
    assert "factor =" not in description


def test_contract_dependencies_are_bound_by_name():
    fn = ast.parse("def combine(samples, offsets, legacy):\n    return samples[:]").body[0]
    request = "Fix combine. Use the samples. Every offset changes the result. Ignore legacy."
    required = bindings(fn, request)
    assert set(required) == {"samples", "offsets"}
    assert unread(fn, required) == ["offsets"]
    assert not unread(ast.parse("def combine(samples, offsets, legacy):\n    return samples+offsets").body[0], required)


def test_partial_exclusion_needs_the_collection():
    fn = ast.parse("def summarize(prices, rates, cache): pass").body[0]
    request = ("Read prices and rates. Ignore negative prices. "
               "Ignore rates with no date. Ignore the cache.")
    assert set(bindings(fn, request)) == {"prices", "rates"}


def test_collection_coverage_needs_a_nonempty_observation():
    fn = ast.parse("def merge(records, annotations): pass").body[0]
    rows = [SimpleNamespace(arguments="([1], {})"), SimpleNamespace(arguments="([2], {})")]
    assert unexercised(fn, ["records", "annotations"], rows) == ["annotations"]
    rows.append(SimpleNamespace(arguments="([], {'x': 2})"))
    assert not unexercised(fn, ["records", "annotations"], rows)


def test_protection_alone_does_not_imply_an_input_must_be_used():
    fn = ast.parse("def measure(samples, metadata): pass").body[0]
    assert list(bindings(fn, "Measure samples. Leave metadata untouched.")) == ["samples"]


def test_eager_constructors_consume_only_bounded_pure_generators():
    import pytest
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls

    def observe(expr):
        src = "def f(data):\n    return " + expr
        return observe_literal_calls(src, "f", ["f([1, 2, 1])"])[0].observed

    assert observe("len(set(x for x in data))") == "2"
    assert observe("len({x for x in data})") == "2"
    with pytest.raises(ValueError):
        observe("list({x for x in data})")
    assert observe("list(x for x in data)") == "[1, 2, 1]"
    assert observe("tuple(x for x in data)") == "(1, 2, 1)"
    with pytest.raises(ValueError):
        observe("set(data.pop() for x in data)")
    with pytest.raises(ValueError):
        observe("list(set(x for x in data))")


def test_entry_dependencies_follow_only_field_requirements():
    from tech_connector.services.project_edit.source import input_coverage as ic
    fn = ast.parse("def join(samples: list, prior: list, budgets: dict, size: int) -> list: pass").body[0]
    request = ("Samples rows have token, track, gain and active. "
               "Prior rows have token and track and reduce size and each track's budget. "
               "Keep only active rows in ascending gain. Never repeat a token. "
               "Return the tokens.")
    assert ic.related_records(fn, request) == {"prior": ["token", "track"]}
    assert ic.traversal(fn, request) == "sorted(samples, key=lambda row: row['gain'])"
    assert ic.field_evidence(["Return the tokens.", "Never repeat a token."], "token") == [
        "Never repeat a token."]
    assert ic.missing_dependencies(fn, request, "len(result) >= size")["prior"].startswith("Prior")
    assert not ic.missing_dependencies(fn, request, "len(result) + len(prior) >= size")


def test_reductions_are_driven_by_selected_operations():
    import pytest
    from tech_connector.services.project_edit.source import input_coverage as ic
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    source = 'def collect(rows: list) -> list:\n    """Collect observations."""\n    return []'
    fn = ast.parse(source).body[0]
    terms = {"event": "membership", "kind": "frequency", "cost": "sum", "key": "values"}
    init = ic.index_setup(fn, "rows", list(terms), terms)
    body = "return [len(seen_event), count_kind, sum_cost, values_key]"
    code = ic.complete_body(fn, init, body)
    sample = {"event": "a", "kind": "b", "cost": 3, "key": 4}
    result = observe_literal_calls(code, "collect", [f"collect([{sample}, {sample}])"])[0]
    assert ast.literal_eval(result.observed) == [1, {"b": 2}, 6, [4, 4]]
    with pytest.raises(ValueError):
        ic.index_setup(fn, "rows", ["abc"], {"abc": "exec"})
    with pytest.raises(ValueError):
        ic.index_setup(fn, "rows", list(terms), {"cost": "sum"})


def test_scope_and_copy_isolation():
    import pytest
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    valid = "def f(data):\n    x = data.copy()\n    x.append(3)\n    return data"
    assert observe_literal_calls(valid, "f", ["f([1])"])[0].observed == "[1]"
    invalid = valid.replace("x.append", "x[0].append")
    with pytest.raises(ValueError):
        observe_literal_calls(invalid, "f", ["f([[1]])"])


def test_stream_rejects_invalid_expressions_and_preserves_skip_semantics():
    import pytest
    from tech_connector.services.project_edit.source import input_coverage as ic
    setup = "seen = set()\nfor record in earlier:\n    seen.add(record['key'])"
    data = {"stop_if": "record['key'] in seen", "reject_if": {"key": "(record['key'] in seen)"},
            "update_indexes": True, "emit": "record['key']"}
    assert ic.conflicting_stop(data)
    data["stop_if"] = "False"
    assert not ic.conflicting_stop(data)
    body = ic.stream_body(data, ["key"], setup)
    assert "continue" in body and "break" not in body
    with pytest.raises((ValueError, SyntaxError)):
        ic.stream_body(dict(data, emit="42; return []"), ["key"], setup)
    with pytest.raises(ValueError):
        ic.stream_body(data, ["key", "amount"], setup)


def test_comparison_repair_must_retain_the_missing_source():
    import pytest
    from tech_connector.services.project_edit.source import input_coverage as ic
    parts = {"baseline": "sum(baseline)", "combine_baseline": "-", "boundary": "lower_bound"}
    expr = ic.compose_comparison("total == minimum", ["baseline"], parts)
    assert ast.unparse(ast.parse(expr, mode="eval")) == "total - sum(baseline) <= minimum"
    with pytest.raises(ValueError):
        ic.compose_comparison("total == minimum", ["baseline"], dict(parts, baseline="0"))


def test_scalar_measurements_and_probe_shape_keep_example_data_private():
    from tech_connector.services.project_edit.source import input_coverage as ic
    fn = ast.parse("def choose(new: list, saved: list, max_size: int) -> list: pass").body[0]
    request = ("New records have serial and score. Saved records have serial and score. "
               "Keep each serial once. Use descending score.")
    calls = [{"example": "choose([{'serial': 'secret', 'score': 91}], [], 5)"}]
    schema = ic.example_shapes(fn, request, calls, {"str":"string", "int":"integer"})
    assert schema["saved"] == {"serial": {"type":"string"}, "score": {"type":"integer"}}
    assert "secret" not in repr(schema)
    calls.append({"example": "choose([{'serial': 42, 'score': 15}], [], 3)"})
    assert ic.example_shapes(fn, request, calls, {"str":"string", "int":"integer"}) == schema
    assert not ic.traversal(fn, request)  # same key in both sources


def test_history_is_measured_when_a_third_input_is_added():
    from tech_connector.services import project_edit_tool_loop_service as loop
    source = "def total(data):\n    return sum(data)"
    clause = "Add the inputs."
    probes = [dict(clause=clause, expected=str(k), example=f"total([{k}])") for k in (1, 2, 3)]
    rows = loop._literal_probe_results(clause, source, probes, "total")
    assert [r.observed for r in rows] == ["1", "2", "3"]
    assert not loop._literal_probe_results(clause, source, probes + [probes[0]], "total")


def test_unrelated_record_transform_keeps_probes_out_of_writer(tmp_path, monkeypatch):
    import json
    from tech_connector.services import project_edit_tool_loop_service as loop
    from tech_connector.tests.test_focused_edit_providers import workflow

    flow, _ = workflow(tmp_path, monkeypatch, "ollama")
    original = ('def rank(samples: list, muted: list, threshold: int) -> list:\n'
                '    """Rank recordings."""\n    return []\n')
    (tmp_path / "tool.py").write_text(original)
    flow.user_prompt = ("Fix rank in the current module. Samples rows have channel, gain and valid. "
                        "Muted rows have channel and reason and are independent of threshold. "
                        "Exclude any muted channel. Use descending gain. Only valid entries qualify. "
                        "Drop gain below threshold. Leave all arguments untouched. Return channels.")
    stages = []

    def answer(model, prompt, **kwargs):
        schema = kwargs["response_format"]
        assert not kwargs["allow_cloud_fallback"]
        if "channel" in schema["properties"]:
            stages.append("index")
            choices = schema["properties"]["channel"]["properties"]["requirement"]["enum"]
            return json.dumps({"channel": {"requirement": choices[0], "index": "membership"}})
        if "rules" in schema["properties"]:
            ids = schema["properties"]["rules"]["required"]
            options = schema["properties"]["probe"]["properties"]["id"]["enum"]
            stages.append("probe")
            value = 970 if stages.count("probe") == 1 else 980
            example = f"rank([{{'channel': 79, 'gain': {value}, 'valid': True}}], [{{'channel': 13}}], 50)"
            return json.dumps({"rules": dict.fromkeys(ids, "="),
                               "probe": {"id": options[0], "example": example, "expected": "[79]"}})
        assert "970" not in prompt and "980" not in prompt and "79" not in prompt
        stages.append("transform")
        return json.dumps({"stop_if": "False", "update_indexes": False,
                           "reject_if": {"channel": "record['channel'] in seen_channel",
                                         "valid": "not record['valid']",
                                         "gain": "record['gain'] < threshold"},
                           "emit": "record['channel']"})

    monkeypatch.setattr(loop, "generate_llm_response", answer)
    result = loop.try_focused_edit(flow)
    assert result and result.ok, flow.focused_tool_loop_diagnostics
    assert stages == ["index", "probe", "probe", "transform"]
    assert "focused_probes_verified_locally" in flow.focused_tool_loop_diagnostics
    assert (tmp_path / "tool.py").read_text() == original
