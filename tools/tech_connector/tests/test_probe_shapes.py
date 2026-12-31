"""Replacement input schemas must describe data the local checker can actually read."""
import json
from types import SimpleNamespace

import pytest

from tech_connector.services import project_edit_tool_loop_service as loop


@pytest.fixture
def flow():
    return SimpleNamespace(user_prompt="Preserve vertices in order.", selected_model="local", timeout=60,
                           focused_tool_loop_diagnostics=[], focused_tool_loop_model_calls=0, status_callback=None)


def test_reinterpreted_rule_rebuilds_without_rejected_body_or_test_answers():
    import jsonschema
    changes = [{"action":"replace_symbol", "path":"shop.py", "target_symbol":"total",
                "new_content":"def total(prices): return bad_old_prediction"}]
    info, schema = loop._replanned_owner_request("shop.py", changes, [["a","b"]], ["b","c"])
    assert "bad_old_prediction" not in info and "expected" not in info
    assert json.loads(info)["declarations"] == ["total"]
    validate = jsonschema.Draft202012Validator(schema).is_valid
    rules = {"a":"select", "b":"group", "c":"accumulate"}
    reply = {"action":"propose_changes", "changes":[dict(changes[0],new_content="def total(prices): return sum(prices)")],
             "outcomes":rules}
    assert validate(reply)
    assert not validate(dict(reply, outcomes={"a":"select", "b":"group"}))
    assert not validate(dict(reply, changes=[dict(changes[0], path="other.py")]))


@pytest.mark.parametrize("omit", [False, True])
def test_blind_dispute_preserves_argument_and_call_identity(monkeypatch, flow, omit):
    rows = [SimpleNamespace(arguments=t, observed="private") for t in
            ["([(1, 2), (2, 4)], [8])", "([(2, 4), (4, 6)], [7])"]]
    probes = [dict(example="bind" + row.arguments, expected="hidden") for row in rows]

    def generate(model, payload, **kw):
        assert "private" not in payload and "hidden" not in payload
        index = json.loads(payload)["indexed_inputs"]
        assert len(index) == 6
        assert index["first.arg0[1]"]["value"] == index["second.arg0[0]"]["value"] == "(2, 4)"
        assert index["first.arg1[0]"]["value"] == "8"
        result = {key: {"eligible":"yes", "state":"unchanged"} for key in index}
        if omit:
            del result["second.arg1[0]"]
        return json.dumps(dict(measurements=result, first="1", second="2"))

    monkeypatch.setattr(loop, "generate_llm_response", generate)
    values = loop._read_disputed_inputs(flow, "local", "def bind(data, flags): return 'private'", probes, rows)
    if omit:
        assert values is None
        assert "focused_record_reading_incomplete" in flow.focused_tool_loop_diagnostics
    else:
        assert values == (loop._probe_value("1"), loop._probe_value("2"))


def generate_probe(monkeypatch, flow, history, replies, source="def copy(points: list) -> list: return points"):
    packets = []

    def generate(model, payload, **options):
        assert "private" not in payload and "return points" not in payload
        packets.append((json.loads(payload), options["response_format"]["properties"]["arguments"]["properties"]))
        return json.dumps(replies.pop(0))

    monkeypatch.setattr(loop, "generate_llm_response", generate)
    data = [{"example": ex, "expected": "private"} for ex in history]
    return loop._fresh_replacement(flow, "local", "copy", source, flow.user_prompt, data), packets


@pytest.mark.parametrize("sample, result", [("[(8, 4)]", "[(2, 9)]"), ("[[8, 4]]", "[[2, 9]]")])
def test_blind_nested_replacement_preserves_record_kind(monkeypatch, flow, sample, result):
    reply = {"arguments": {"points": [[2, 9]]}, "expected": result}
    probe, packets = generate_probe(monkeypatch, flow, ["copy([])", f"copy(points={sample})"], [reply])
    assert probe["example"] == f"copy({result})"
    assert packets[0][1]["points"]["items"] == {
        "type":"array", "minItems":2, "maxItems":2, "items":{"type":"integer"}}


@pytest.mark.parametrize("bad", [[2, 9], [[2]], [[2, True]], "(2, 9)"])
def test_reject_bad_records_before_trace(monkeypatch, flow, bad):
    with pytest.raises(loop._ProbeShapeError):
        generate_probe(monkeypatch, flow, ["copy([(1, 3)])"],
                       [{"arguments":{"points":bad}, "expected":"[]"}]*2)
    assert flow.focused_tool_loop_model_calls == 1


@pytest.mark.parametrize("sample", ["[(1, 2), [1, 3]]", "[('a', 2)]", "[(1, 2), (1, 2, 3)]", "[]"])
def test_do_not_guess_ambiguous_records(monkeypatch, flow, sample):
    probe, packets = generate_probe(monkeypatch, flow, [f"copy({sample})"],
        [{"arguments":{"points":"(1, 3)"}, "expected":"[]"},
         {"arguments":{"points":"[(1, 3)]"}, "expected":"[(1, 3)]"}])
    assert packets[0][1]["points"]["type"] == "string"
    assert "list literal" in packets[1][0]["feedback"]
    assert probe["example"] == "copy([(1, 3)])"


def test_return_annotation_checked_before_comparing_results(monkeypatch, flow):
    _, packets = generate_probe(monkeypatch, flow, ["copy([1])"],
        [{"arguments":{"points":[2]}, "expected":"(2,)"},
         {"arguments":{"points":[2]}, "expected":"[2]"}])
    assert "return annotation" in packets[1][0]["feedback"]
    assert flow.focused_tool_loop_diagnostics == ["focused_invalid_probe_shape"]


@pytest.mark.parametrize("lines,valid", [
    (["out = []", "for v in points:", "    out.append(v)", "return out"], True),
    (["    out = []", "    for v in points:", "        out.append(v)", "    return out"], True),
    (["The answer is the same as the input."], False),
    (["return points"], False),
    (["return points\nimport sys"], False),
    (["return open('fiction')"], False),
    (["return (lambda: points)()"], False),
])
def test_only_traceable_independent_body_is_evidence(monkeypatch, flow, lines, valid):
    def generate(model, packet, **kw):
        assert "return points" not in packet and "423" not in packet
        assert kw["response_format"]["required"] == ["python_body_lines"]
        return json.dumps({"python_body_lines":lines})

    monkeypatch.setattr(loop, "generate_llm_response", generate)
    probes = [{"example":"copy([423])","expected":"[423]","clause":flow.user_prompt}]
    result = loop._independent_calculation(flow, "local", ["def copy(points: list): pass"],
                                           "def copy(points: list): return points", "copy", probes)
    assert bool(result) is valid
    if valid:
        assert result[1][0].observed == "[423]"
