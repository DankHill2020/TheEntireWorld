"""Model proposals can change. The resolved source and requirement order must survive."""
import json
from types import SimpleNamespace

from tech_connector.services import project_edit_tool_loop_service as edits
from tech_connector.services.project_edit.source.single_declaration import direct_owner


def test_source_fields_and_order_are_independent_of_their_names():
    import ast
    from tech_connector.services.project_edit.source.tuple_contracts import input_layout

    fn = ast.parse("def grade(takes: list, gain: dict, muted: set): pass").body[0]
    prompt = "Takes are (track, frame, volume). Sort by volume descending. Preserve the inputs."
    layout = input_layout(fn, prompt)
    assert layout["record_fields"] == {"takes": ["track", "frame", "volume"]}
    assert layout["setup"].splitlines() == [
        "ordered_takes = sorted(takes, key=lambda row: row[2], reverse=True)",
        "work_gain = gain.copy()", "work_muted = muted.copy()"]
    from tech_connector.services.project_edit.source.tuple_contracts import loop_body

    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    from tech_connector.services.project_edit.source.tuple_contracts import example_schema, bind_example
    fields = example_schema(fn, {"takes": 3})
    args = bind_example(fields, {"takes": [[1, 5, 2]], "gain": [{"key": 3, "value": 2}], "muted": ["red"]})
    assert args == {"takes": "[(1, 5, 2)]", "gain": "{3: 2}", "muted": "{'red'}"}
    from tech_connector.services.project_edit.source.tuple_contracts import loop_outline
    proposal = (loop_outline(fn, layout).replace("# initialize additional state", "result = []")
                .replace("...", "if volume:\n            result.append(track)")
                .replace("# return the complete result", "return result"))
    # The reader changed the sort and copy. Neither echo owns those bindings.
    proposal = proposal.replace("row[2], reverse=True", "(row[2], row[0])").replace(
        "work_gain = gain.copy()", "work_gain = gain").replace("result.append(track)", "result.extend([track])")
    generated = loop_body(layout, proposal)
    assert "row[2], reverse=True" in generated and "work_gain = gain.copy()" in generated
    [row] = observe_literal_calls(generated, "grade", ["grade([(9,4,3),(2,1,4),(7,3,3)], {}, set())"])
    assert row.observed == "[2, 9, 7]"
    for ambiguous in ("Do not sort by volume descending.", "Sort by missing ascending.",
                      "Sort by frame ascending then by volume descending."):
        assert input_layout(fn, "Process (track, frame, volume). " + ambiguous) == {}
    assert not input_layout(fn, "Return (track, frame) in ascending frame.")


def test_output_projection_uses_source_order_without_sharing_candidate_code():
    import ast
    from tech_connector.services.project_edit.source import tuple_contracts as tc
    fn = ast.parse("def edit(mix: dict, cues: list, muted: set): return [], muted, mix").body[0]
    request = ("Cues are (gain, frame). Play by frame ascending. "
               "Return played frames in order, muted tracks and mix. Preserve the inputs.")
    layout = tc.input_layout(fn, request)
    assert not tc.result_fields(fn, layout, request)  # unannotated return
    fn.returns = ast.Name(id="tuple", ctx=ast.Load())
    fields = tc.result_fields(fn, layout, request)
    assert fields == ("part_1_list", "part_2_muted_set", "part_3_mix_dict")
    assert edits._assembled_return(fields, {fields[2]: "{}", fields[0]: "[4, 1]", fields[1]: "{3}"}) == (
        "([4, 1], {3}, {})")
    writer = tc.loop_outline(fn, layout, source_stub=True)
    assert "output_1 = []" in writer
    assert writer.endswith("return output_1, work_muted, work_mix")
    blind = tc.loop_outline(fn, layout)
    assert "Return played frames in order" in blind and "output_1" not in blind
    fn.body[0].value = ast.parse("external(mix), muted", mode="eval").body
    assert tc.loop_outline(fn, layout, source_stub=True) == blind
    assert not tc.input_layout(fn, request.replace("gain", "work_mix"))


def test_retry_uses_declared_fields_even_with_no_previous_example(monkeypatch):
    workflow = SimpleNamespace(user_prompt="Cues are (gain, frame). Play by frame ascending.",
                               selected_model="local", timeout=15)
    def generate(model, prompt, **options):
        fields = options["response_format"]["properties"]["arguments"]["properties"]
        assert fields["cues"]["items"]["minItems"] == 2
        return json.dumps({"arguments":{"cues":[[4,7]], "mix":[{"key":"A","value":2}]},
                           "expected":"[7]"})
    monkeypatch.setattr(edits, "generate_llm_response", generate)
    probe = edits._replacement_probe(workflow, "local", "mixdown",
        "def mixdown(cues: list, mix: dict): return [cues[0][1]]", workflow.user_prompt, [])
    assert probe["example"] == "mixdown([(4, 7)], {'A': 2})"


def test_fresh_input_targets_unexercised_state_without_repeating_the_prior_data(monkeypatch):
    workflow = SimpleNamespace(user_prompt="Cues are (gain, frame). Play by frame ascending. Preserve inputs.",
                               selected_model="local", timeout=15)
    def generate(model, prompt, **options):
        fields = options["response_format"]["properties"]["arguments"]["properties"]
        assert "775" not in prompt
        assert fields["mix"]["minItems"] == 1
        assert fields["cues"]["items"]["minItems"] == 2 and fields["cues"]["maxItems"] == 1
        return json.dumps({"arguments":{"cues":[[4,7]], "mix":[{"key":4,"value":2}]},
                           "expected":"[2]"})
    monkeypatch.setattr(edits, "generate_llm_response", generate)
    probe = edits._replacement_probe(workflow, "local", "mixdown",
        "def mixdown(cues: list, mix: dict): return [mix.get(cues[0][0])]", workflow.user_prompt,
        [{"example":"mixdown([(775, 3)], {})"}])
    assert probe["example"] == "mixdown([(4, 7)], {4: 2})"


def test_independent_calculation_reuses_original_layout_and_isolates_state(monkeypatch):
    import ast
    request = "Cues are (frame, clip). Play by frame descending. Preserve the inputs."
    workflow = SimpleNamespace(user_prompt=request, selected_model="local", timeout=15,
                               focused_tool_loop_diagnostics=[])
    source = "def score(cues: list, counts: dict) -> tuple: return [], counts"
    candidate = "def score(cues: list, counts: dict) -> tuple: return private()"
    def generate(model, prompt, **options):
        assert "private" not in prompt and "rain" not in prompt and "wrong" not in prompt
        assert "return output_1, work_counts" in prompt
        return prompt[prompt.index("def score"):].replace("...", "output_1.append(clip)")
    monkeypatch.setattr(edits, "generate_llm_response", generate)
    examples = ["score([(1, 'fog'), (3, 'rain'), (3, 'hail')], {})", "score([(2, 'sun')], {})"]
    probes = [dict(example=e, expected="'wrong'", clause="Play by frame descending.") for e in examples]
    _, rows = edits._independent_calculation(workflow, "local", [], candidate, "score", probes,
                                             owner=ast.parse(source).body[0])
    assert [row.observed for row in rows] == ["(['rain', 'hail', 'fog'], {})", "(['sun'], {})"]


def test_long_requests_keep_source_order_and_repair_target():
    request = ("Process the response. Preserve unknown tags. Keep names. Clear stale data. "
               "Reject invalid types. Trim strings. Normalize the keys. Skip empty results. "
               "Keep the earliest duplicate. Sort by size. Return a new object. "
               "Never mutate a caller's payload.")
    workflow = SimpleNamespace(user_prompt=request, settings={"ollama_max_num_ctx":16384})
    _, targets = edits._review_targets(request)
    source = "def transform(data: dict, labels: dict) -> dict: return data"
    assert len(targets) > 10
    assert edits._can_share_clause_plan(workflow, source, targets)
    assert edits._preserve_arguments(request)
    changes = [{"target_symbol":"transform", "action":"replace_symbol"}]
    for _, schema in (edits._rebuild_after_contract_error("unit.py", changes, targets, [], source=source),
                      edits._replanned_owner_request("unit.py", changes, [], targets)):
        replace, extra = schema["oneOf"][0]["properties"]["changes"]["items"]["oneOf"]
        assert replace["properties"]["target_symbol"]["enum"] == ["transform"]
        assert extra["properties"]["action"]["enum"] == ["ensure_import"]


def test_nested_record_probes_keep_declared_row_order_and_input_metadata():
    import ast
    from tech_connector.services.project_edit.source import tuple_contracts as tc
    fn = ast.parse("def adjust(offsets: dict, clip: dict) -> dict: pass").body[0]
    task = "Each tracks row is a (frame, channel, value) triple. Return tracks as a list of tuples."
    layouts = tc.nested_layouts(fn, task)
    assert layouts == {"tracks": ("frame", "channel", "value")}
    schema = tc.record_schema(fn, "clip", layouts)
    bound = tc.bind_example(schema, {"offsets":[{"key":"x","value":2}],
                            "clip":{"metadata":[{"key":"label","value":"take"}], "tracks":[[1,"x",-4]]}})
    assert ast.literal_eval(bound["clip"]) == {"label":"take", "tracks":[(1,"x",-4)]}
    assert ast.literal_eval(bound["offsets"]) == {"x":2}


def test_direct_context_keeps_dependencies_but_hides_unrelated_constants():
    import ast
    from tech_connector.services.project_edit.source.single_declaration import writer_source
    source = ("def run():\n    return helper()\n\ndef helper():\n    return rate()\n\n"
              "def rate():\n    return 37\n\ndef other():\n    return 92\n")
    fn = ast.parse(source).body[0]
    visible = writer_source(source, fn, "Update run.")
    assert "return 37" in visible and "92" not in visible and "def other()" in visible
    assert writer_source(source, fn, "Use other as well.") == source
    assert "92" not in writer_source(source, fn, "Keep the other 12 records.")
    assert writer_source(source, fn, "Delegate to other().") == source


def test_nested_binding_never_invents_a_parameter():
    import ast
    from tech_connector.services.project_edit.source import tuple_contracts as tc

    fn = ast.parse("def adjust(offsets: dict, clip: dict) -> dict: pass").body[0]
    fields = {"frames": ("start", "end")}
    assert tc.record_design(fn, "", fields, lambda *_: {"owner":"missing"}) == {}
    assert tc.record_design(fn, "", fields, lambda *_: {"owner":"clip"}) == {
        "record_argument":"clip", "nested_lists":fields}


def test_scope_rejection_describes_extra_declarations_and_preserves_approved_name():
    import ast
    from tech_connector.services.project_edit.source.single_declaration import single_change
    source = "def pick(xs: list) -> int: return len(xs)"
    fn = ast.parse(source).body[0]
    extra = "def extract(xs): return 0\n" + source
    reasons, findings = set(), []
    assert single_change("lib.py", fn, extra, findings=findings, rejected=reasons) is None
    assert reasons == {"scope"} and "extract" in findings[0] and "pick" in findings[0]
    reasons.clear()
    assert single_change("lib.py", fn, source.replace("xs", "ys"), rejected=reasons) is None
    assert reasons == {"interface"}


def test_mapping_spread_preserves_field_order_and_input_ownership():
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    code = "def relabel(d: dict) -> dict:\n    return {**d, 'name': 'sun'}"
    row, = observe_literal_calls(code, "relabel", ["relabel({'name': 'moon', 'pos': [7]})"])
    assert row.observed == "{'name': 'sun', 'pos': [7]}"
    unsafe = code.replace("return {", "out = {") + "\n    out['pos'].append(0)\n    return out"
    import pytest
    with pytest.raises(ValueError, match="Outside the literal probe subset"):
        observe_literal_calls(unsafe, "relabel", ["relabel({'pos': [7]})"])


def test_bound_owner_must_be_unique_and_in_scope():
    source = "def reduce_rows(rows): pass\ndef backup(): pass"
    assert direct_owner(source, "Edit the reducer.", bound=["reduce_rows"]).name == "reduce_rows"
    assert direct_owner(source, "Edit backup.", bound=["reduce_rows"]) is None
    assert direct_owner(source, "Keep backup unchanged.", bound=["backup"]) is None
    assert direct_owner(source, "Edit the reducer.", bound=["other"]) is None


def test_replanning_keeps_original_order_when_a_later_group_fails_first():
    _, schema = edits._replanned_owner_request(
        "labels.py", [], [["third", "first"]], ["second"], source_ids=["first", "second", "third"])
    assert schema["oneOf"][0]["properties"]["outcomes"]["required"] == ["first", "second", "third"]


def test_repair_keeps_resolved_owner_and_does_not_regenerate_signature(tmp_path, monkeypatch):
    source = ('def colorize(colors: list, /, tint: int) -> list:\n'
              '    """Make a tinted palette."""\n    return colors\n\n'
              'def header() -> str:\n    return "palette"\n')
    path = tmp_path / "palette.py"
    path.write_text(source)
    prompt = ("Fix the palette generator. Append the tint to the colors. Keep duplicates. "
              "Keep the original order. Return the resulting list. Preserve the inputs.")
    flow = SimpleNamespace(
        user_prompt=prompt, selected_model="local", root=tmp_path, timeout=120,
        manifest=[{"path":path.name}], approval_id="ok", approved_plan_id="ok",
        settings={"experimental_focused_tool_loop":True, "llamacpp_max_num_ctx":16384},
        dry_run=True, status_callback=None, timings=[], implementation_plan={},
        focused_tool_loop_diagnostics=[])
    calls = []
    def infer(model, payload, **kwargs):
        if (kwargs.get("response_format") or {}).get("required") == ["owner"]:
            assert kwargs["response_format"]["properties"]["owner"]["enum"] == ["", "colorize", "header"]
            return json.dumps({"owner": ""})  # Exercise later binding from a valid proposal.
        calls.append(payload)
        if len(calls) == 1:
            rules = json.loads(payload)["requirements"]
            return json.dumps({"rules":dict.fromkeys(rules, "="), "probes":[
                {"clause":"c2", "example":"colorize([207], 808)", "expected":"[207,808]"},
                {"clause":"c3", "example":"colorize([19], 19)", "expected":"[19,19]"}]})
        assert "808" not in payload
        if len(calls) == 2:
            return json.dumps({"action":"propose_changes","changes":[
                {"action":"replace_symbol","path":path.name,"target_symbol":"colorize",
                 "new_content":source.split("\n\ndef header")[0].replace(
                     "return colors", "colors.append(tint)\n    return colors")}]})
        assert prompt in payload and source in payload
        assert "function body" in kwargs["system"]
        return "return colors + [tint]"

    monkeypatch.setattr(edits, "current_model_provider_route",
                        lambda: SimpleNamespace(provider="llamacpp", model="local"))
    monkeypatch.setattr(edits, "generate_llm_response", infer)
    result = edits.try_focused_edit(flow)
    assert result and result.ok, flow.focused_tool_loop_diagnostics
    assert len(calls) == 3
    assert "focused_argument_write" in flow.focused_tool_loop_diagnostics
    assert "focused_probes_verified_locally" in flow.focused_tool_loop_diagnostics
    assert path.read_text() == source
