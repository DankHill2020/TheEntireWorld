"""Provider-neutral regression checks for grouping, linking, and partial corrections."""
import ast
import json
from types import SimpleNamespace

import pytest

from tech_connector.services.prompt import planning_window_service as windows
from tech_connector.services.prompt.prompt_plan_verification_service import _review_width
from tech_connector.services.project_edit.source import record_flow
from tech_connector.services import project_edit_tool_loop_service as editor


def test_unresolved_replacement_cannot_name_prompt_fields():
    schema = editor._single_owner_response("lighting.py", owner=["soften", "mix"])
    changes = schema["oneOf"][0]["properties"]["changes"]
    assert changes["items"]["oneOf"][0]["properties"]["target_symbol"] == {"enum":["soften","mix"]}


@pytest.mark.parametrize("winner", ["first", "last"])
@pytest.mark.parametrize("direction", ["after","through","before","starting"])
def test_ordered_view_preserves_keys_across_sort_and_selection(winner, direction):
    from tech_connector.services.project_edit.source import ordered_view as view
    owner = ast.parse("def ranked(picks: list, pivot: tuple, amount: int) -> tuple: pass").body[0]
    prompt = ("Each entry is (artist, score, sequence). Order by (score, sequence). "
              "Return (count, best).")
    frame = view._contract(owner, prompt)
    frame["operations"] = {"order score":"ascending", "order sequence":"descending",
                           "winner":winner, "on equal ranks":"earlier",
                           "filter by pivot":direction, "take":"suffix", "invalid limit":"negative",
                           "distinct by":"group sequence", "return count":"count", "return best":"first_key"}
    assert view._check(owner, prompt, frame)[1]


@pytest.mark.parametrize("commit", ["per key","partial","atomic"])
@pytest.mark.parametrize("priority", ["ascending","descending","source"])
def test_indexed_projection_compares_group_prefixes(commit, priority):
    from tech_connector.services.project_edit.source import mapping_query as mq
    fn = ast.parse("def quota(workers: list, tasks: dict, enabled: set) -> tuple: pass").body[0]
    plan = dict(rows="workers", table="tasks", key=1, mask="enabled", indexed={
        "commit":commit,"priority":priority,"ties":"last","quantity written":"applied",
        "eligible positions":"inside","summary":"excess","return order":"mapping then rows"})
    assert mq._join_probes(fn, plan, "Project work across enabled workers.")


def test_explicit_joins_and_rollback_do_not_rely_on_model_restatement():
    from tech_connector.services.prompt.request_evidence import atomic_branch, map_keys
    assert map_keys("Caps maps project IDs to limits.", "caps", ["project","budget"]) == "project"
    assert not map_keys("Caps maps project and budget to limits.", "caps", ["project","budget"])
    assert atomic_branch("If any transform fails, restore the original pose. Otherwise apply.")
    assert not atomic_branch("If any transform fails, restore only that limb. Otherwise apply.")


@pytest.mark.parametrize("side", ["all","right portion","left portion"])
@pytest.mark.parametrize("interior", ["preserve","partition","translate together"])
def test_range_arithmetic_and_per_unit_reconstruction(side, interior):
    from tech_connector.services.project_edit.source import range_projection as ranges
    fn = ast.parse("def offset(bins: list, axis: int, delta: int) -> list: pass").body[0]
    plan = dict(fields=["offset","width","phase","active","anchor"],start=0,extent=1,
                rows="bins",pivot="axis",amount="delta",operations={
                    "move":side, "sign":"decrease", "phase":"relative","active":"exclude when false",
                    "anchor":"translate", "negative displacement":"allow", "spanning boundary":interior})
    assert ranges._verify_transform(fn,"Shift selected bins",plan)[1]


def test_first_occurrence_precedes_consumption_and_preserves_original_sequence():
    from tech_connector.services.project_edit.source import tuple_contracts as tc
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    fn = ast.parse("def render(frames: list): pass").body[0]
    layout = "Frames are (asset, revision). "
    rule = tc.first_occurrences(fn,layout + "Render once per revision even on failure.")
    code = "def render(frames: list):\n    " + rule["setup"].replace("\n","\n    ") + "\n    return frames"
    call = "render([('b',2),('x',2),('a',1)])"
    assert observe_literal_calls(code,"render",[call])[0].observed == "[('b', 2), ('a', 1)]"
    assert not tc.first_occurrences(fn,layout + "Render once per revision only for valid frames.")


def test_passthrough_mapping_and_ordered_output_have_separate_transports():
    from tech_connector.services.project_edit.source import tuple_contracts as tc
    fn = ast.parse("def run(values: dict, row: list) -> tuple: return values, []").body[0]
    inputs = tc.example_schema(fn, {"row":2})
    fields = tc.returned_containers(fn, "Return (updated, log).", inputs)
    encoded = tc.bind_example(fields, dict(updated=[{"key":3,"value":False}], log=["a","a"]))
    assert encoded == {"updated":"{3: False}", "log":"['a', 'a']"}


def test_indexed_access_keeps_original_positions_not_business_ids():
    from tech_connector.services.project_edit.source.tuple_contracts import indexed_access
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    src = "def create(points: list, locked: set):"
    fn = ast.parse(src + " pass").body[0]
    request = "Points are (lon,lat). Locked contains vertex indices. Ignore locked vertices."
    code = src + "\n    " + indexed_access(fn, request) + "\n    return eligible"
    assert observe_literal_calls(code, "create", ["create([(3,7),(3,7)],{0})"])[0].observed == "{1: (3, 7)}"
    assert not indexed_access(fn, request.replace("indices", "names"))


def test_branch_dependency_is_retained_without_alternative_or_leaked_updates():
    from tech_connector.services.project_edit.source.tuple_contracts import guarded_prefix
    from tech_connector.services.prompt.request_evidence import branch_dependencies, positional_domains
    text = "Hidden holds row indices. If values are missing, return the errors. Otherwise draw."
    assert branch_dependencies(text)["only_if_not_taken"] == "Otherwise draw."
    assert positional_domains(text, ["Hidden", "values"]) == ["Hidden"]
    fn = ast.parse("def render(rows): pass").body[0]
    result = guarded_prefix(fn, "bad = not rows\nif bad: return False\nreturn True")
    assert "return False" in result and "return True" not in result
    assert not guarded_prefix(fn, "rows.append(1)\nif rows: return False")


def test_readonly_set_does_not_mask_nonprogress_of_nested_loops():
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls, RepeatedLoopState
    src = """def drain(locks):
    data = [1]
    while data[0]:
        for i in range(len(data)):
            if i not in locks:
                data[i] -= 1
    return data
"""
    assert observe_literal_calls(src, "drain", ["drain({1})"])[0].observed == "[0]"
    with pytest.raises(RepeatedLoopState):
        observe_literal_calls(src, "drain", ["drain({0})"])


def test_literal_next_default_handles_enumeration_and_preserves_short_circuit():
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls, TraceUnavailable
    src = "def f(items): return next((i for i, x in enumerate(items) if 10 / x > 1), None)"
    rows = observe_literal_calls(src, "f", ["f([50, 2, 0])", "f([100])"])
    assert [r.observed for r in rows] == ["1", "None"]
    with pytest.raises(TraceUnavailable):
        observe_literal_calls(src.replace("None", "items.pop()"), "f", ["f([2])"])


def test_review_only_allows_explicitly_optional_parameter_sentinels():
    from tech_connector.services.prompt.literal_function_probe import invalid_example_positions
    src = "def transform(items: list, pivot: tuple): return items"
    calls = ["transform([], None)", "transform(None, (0, 0))"]
    assert invalid_example_positions(src, "transform", calls) == [0,1]
    assert invalid_example_positions(src, "transform", calls, request="Output None for empty input.") == [0,1]
    assert invalid_example_positions(src, "transform", calls,
                                     request="Use optional (x,y) pivot. None means origin.") == [1]


def test_result_projection_and_threshold_follow_request_operands():
    from tech_connector.services.prompt.request_evidence import mapped_value, lower_bound_test, temporal_roles
    cols = ["name", "amount", "weight"]
    assert mapped_value("Return names mapped to the largest amount.", cols) == "amount"
    assert not mapped_value("Map name to amount or weight.", cols)
    assert not mapped_value("Map name to sum of amount.", cols)
    assert lower_bound_test("Require minimum frames or more.", "minimum") == "greater than or equal"
    assert lower_bound_test("Height exceeds threshold.", "threshold") == "greater than"
    assert temporal_roles("Report at anchor. Use a delay of width.", ["width", "anchor"]) == {
        "instant": "anchor", "duration": "width"}


def test_ordering_keeps_secondary_constraints_separate():
    from tech_connector.services.prompt.request_evidence import traversal_order
    assert traversal_order("Process by date, ties in source order.") == "chronological"
    assert traversal_order("Process by date, ties by revision.") is None
    assert traversal_order("Never sort by timestamp.") is None
    assert traversal_order("Apply in input order.") == "source"


def test_traversal_uses_subject_and_primary_key_before_stable_ties():
    from tech_connector.services.prompt.request_evidence import traversal_order
    request = ("Replay charges by date with source position as tie-breaker. "
               "Process receipts in arrival order. Display charges in source order.")
    for name, order in [("charges","chronological"),("receipts","source"),("items",None)]:
        assert traversal_order(request,subject=name,streams=("charges","receipts","items")) == order
    assert traversal_order(request) is None
    assert traversal_order("Sort by date, higher input index breaks ties.") is None
    assert traversal_order("Report in chronological order.") is None


def test_transition_history_uses_independent_clock_and_value():
    from tech_connector.services.project_edit.source import state_transitions as t
    fn = ast.parse("def sample(records: list, period: int, end: int) -> dict: pass").body[0]
    prompt = "Each row is (zone,verb,t,value), record or hold. Project measurements."
    decisions = iter([
        dict(result_key_column="zone", command_column="verb", timestamp_column="t",
             include_through="end", expire_after="period", replay="ascending time, stable",
             result="per key scalar from a record"),
        dict(expire_if_gap="greater than", record="replace with value retaining age", hold="refresh only")])
    def infer(guide, payload, schema):
        if "Independently predict" in guide:
            assert "replace with value" not in payload
            return dict(expire_if_gap="still valid at equality",
                        record="create or overwrite using incoming value without resetting age",
                        hold="extend validity of existing entry without changing its value")
        return next(decisions)
    code, probes, plan = t.interpret(fn, prompt, infer)
    assert probes and "sorted(" in code
    events = [(1,"hold",6,9), (1,"record",3,1), (1,"record",5,2)]
    assert t._history(plan, events, 9, 3) == {1:2}
    assert t._history(plan, events, 10, 3) == {}
    assert t._history(plan, events, 6, 2) == {}


def test_single_anonymous_stream_has_a_shape_without_a_sort_instruction():
    from tech_connector.services.project_edit.source import tuple_contracts as tc
    fn = ast.parse("def mix(data: list, limit: int): pass").body[0]
    text = "Each entry is (red, green, blue). Return the maximum."
    assert tc.row_shapes(fn, text) == {"data": ("red","green","blue")}
    assert not tc.row_shapes(fn, text + " Each record is (size, shade).")
    assert not tc.row_shapes(fn, "Return a list. Each output row is (x,y).")
    assert not tc.row_shapes(ast.parse("def mix(a: list, b: list): pass").body[0], text)


def test_bind_implicit_owner_only_for_uncontested_request_inputs():
    from tech_connector.services.project_edit.source.single_declaration import input_owner
    source = "def fade(samples, *, radius, strength): pass\ndef format_id(): pass"
    request = "Combine samples using radius and strength."
    assert input_owner(source, request).name == "fade"
    assert input_owner(source.replace("pass", "return samples", 1), request) is None
    assert input_owner(source, 'Display "radius strength".') is None
    assert input_owner(source, "Add a function to use radius and strength.") is None
    assert input_owner(source + "\ndef adjust(radius): pass", request) is None


def test_split_keeps_quoted_actions_and_conditions_and_all_reads():
    commands = ["Inspect channel " + str(i) for i in range(30)]
    assert windows.request_focuses(" and ".join(commands)) == commands
    protected = ['Create a label "keep, then replace and inspect assets".',
                 "If the link exists, update it and verify the source."]
    assert windows.request_focuses(" ".join(protected)) == protected


def test_full_review_fits_or_retains_small_windows():
    packet = {"request_clauses": {f"c{i}":"Keep height" for i in range(10)}}
    assert _review_width("", packet, 8192) == 10
    assert _review_width("large" * 2000, packet, 8192) == 6


@pytest.mark.parametrize("provider", ["ollama", "llamacpp", "openai"])
def test_grounded_choices_repair_only_invalid_fields(monkeypatch, provider):
    workflow = SimpleNamespace(user_prompt="Keep mesh. Drop cache.",
        focused_tool_loop_model_calls=0, selected_model="selected", timeout=30)
    route = SimpleNamespace(provider=provider)
    choices = {"geometry":{"a":"Keep mesh","b":"Drop mesh"},
               "storage":{"x":"Drop cache","y":"Keep cache"}}
    queries = []
    def answer(model, prompt, **kwargs):
        assert kwargs["provider_route"] is route
        packet = json.loads(prompt)
        assert packet["request"] == workflow.user_prompt
        queries.append(list(packet["decisions"]))
        good = {"decision":"Keep mesh (a)", "source_sentence":"Keep mesh."}
        if len(queries) == 1:
            return json.dumps({"geometry":good,
                "storage":{"decision":"Keep cache (y)", "source_sentence":"Drop cache."}})
        assert "storage" in packet["corrections"]
        return json.dumps({"decision":"Drop cache (x)", "source_sentence":"Drop cache."})
    monkeypatch.setattr(editor, "_edit_options", lambda *args: {})
    monkeypatch.setattr(editor, "_edit_response", answer)
    options = {key:{k:k for k in row} for key,row in choices.items()}
    assert editor._reconcile_choices(workflow, route, choices, options) == {
        "geometry":"a", "storage":"x"}
    assert queries == [["geometry","storage"], ["storage"]]
    assert workflow.focused_tool_loop_model_calls == 2


def test_independent_grouping_and_lookup_decisions_share_source_without_predicted_answers():
    request = "Compute the maximum level for each track. Multiply by weights. Missing weights use 1."
    fn = ast.parse("def mix(song: dict, weights: dict) -> dict: pass").body[0]
    layout = {"record_argument":"song", "nested_lists":{"samples":("track","level")}}
    queries = []
    def infer(system, payload, schema):
        packet = json.loads(payload)
        assert packet["request"] == request
        queries.append(packet)
        if "bypass_if_equal" in schema["properties"]:
            return {"set_on_return":[], "bypass_if_equal":[]}
        if "stages" in schema["properties"]:
            return {"stages":[{"operation":"group by track, aggregate level, first appearance order"},
                              {"operation":"multiply level by weights[track]"}]}
        if "questions" in packet:
            assert "last of level" not in payload
            return {"stage_1":{"combine":"maximum","evidence":"Compute the maximum level for each track."},
                    "stage_2":{"fallback":"1","invalid_bound":"unspecified","evidence":"Missing weights use 1."}}
        assert "maximum of level" in packet["proposal"]["stages"][0]
        return {"complete":True, "issues":[]}
    flow = record_flow.interpret(fn, request, layout, infer)
    assert len(queries) == 4
    assert record_flow.evaluate(flow, {"song":{"samples":[(1,7),(1,2)]}, "weights":{1:2}}) == {
        "samples":[(1,14)]}
    record_flow.checks(fn, flow, request)


def test_consequences_retain_each_trigger_and_original_scope():
    from tech_connector.services.prompt.request_evidence import conditional_outcomes, scalar_references
    source = "Cancel when locked or archived."
    assert conditional_outcomes(source) == [
        {"condition": state, "effect":"Cancel", "source":source} for state in ("locked", "archived")]
    assert conditional_outcomes('Provide a label "Cancel when locked or archived."') == []
    assert conditional_outcomes("Cancel if active unless approved.") == []
    assert scalar_references("Set priority 4. Leave p4 intact.") == {
        "p4":{"fields":["priority"], "literal":"4"}}
    assert not scalar_references("Set priority 4. Leave p4 = 9.")


def test_anonymous_records_bind_only_for_an_unambiguous_stream():
    from tech_connector.services.project_edit.source import input_coverage
    source = "Each row has date, amount and optionally region."
    shape = {"fields":["date","amount","region"],"optional":["region"],"source":source}
    fn = ast.parse("def report(data: list, month: int) -> list: pass").body[0]
    def infer(guide, packet, schema):
        assert json.loads(packet)["dictionary_rows"] == {"data":shape}
        return {"entry":["out = []"], "processing":["for row in data: out.append(row)"],
                "result":["return out"]}
    assert input_coverage.staged_design(fn, source, {"c1":source}, infer)
    ambiguous = ast.parse("def report(left: list, right: list) -> list: pass").body[0]
    assert not input_coverage.record_inputs(ambiguous, source)


def test_independent_error_witness_does_not_inherit_broken_policy():
    from tech_connector.services.project_edit.source import record_query as table
    task = "Each tier is (depth, price). Return (depth, price). Raise ValueError on repeated depth."
    fn = ast.parse("def quote(tiers: list, query: int) -> tuple: pass").body[0]
    def infer(guide, text, schema):
        options = json.loads(text)["available choices"]
        result = {k:v[0] for k,v in options.items()}
        if "condition 1" in result:
            result.update({"column for price":"price", "condition 1":"duplicates"})
        else:
            assert options["duplicates"] == ["error"]
        return {**result,"supported":True}
    plan = table.interpret(fn, task, infer, lambda _:None)
    plan["duplicates"] = "last"
    guard = table.checks(fn, plan, task)[0]
    assert guard["expected"] == "ValueError"
    assert guard["clause"] == "Raise ValueError on repeated depth."
    assert table.evaluate(plan, {"tiers":[(1,1),(1,1)], "query":1}) == (1,1)


def test_aggregate_selection_separates_member_and_group_scope():
    from dataclasses import replace
    from tech_connector.services.project_edit.source import record_selection as s
    import ast
    fn=ast.parse("def highlight(samples: list, target: int) -> list: pass").body[0]
    p=s.Selection("samples",("clip","band","weight","ready","rating"),("band",),"band",True,"ready","all true","rating","minimum",True,"clip","weight","selected",(("target","plus"),),">=","return selected")
    samples = [dict(clip=clip,band=band,weight=2,ready=ready,rating=rating)
               for clip,band,ready,rating in [("a",0,True,4),("b",1,True,3),("c",2,True,9),
                                               ("d",0,True,2),("e",2,False,6)]]
    args = dict(samples=samples, target=4)
    assert s.evaluate(p, args) == ["b","a","d"]
    for plan in (p, replace(p, measure="(count)", exhaustion="raise ValueError"),
                 replace(p, total="remaining", relation="<=", exhaustion="raise ValueError")):
        _, evidence = s.checks(fn,plan,"Select clips")
        assert evidence[0]["expected"] != evidence[1]["expected"]
    assert s.evaluate(replace(p, quantifier="any true"), args) == ["c","e"]
    assert s.evaluate(replace(p, rank=None, reduce=None), args) == ["a","d"]


def test_repeat_collisions_reduce_to_a_single_choice():
    calls = []
    def choose(options, fixed, conflicts):
        calls.append(tuple(options))
        return {key: options[key][0] for key in options}
    names = ["floor", "roof", "wall"]
    result = windows.distinct_bindings(dict.fromkeys("abc", names), choose)
    assert len(set(result.values())) == 3
    assert ("a",) in calls and ("b",) in calls


def test_distinct_bindings_do_not_redraft_resolved_dependencies():
    def choose(options, fixed, conflicts):
        if conflicts:
            assert fixed == {"z":"parent","p":"owner"}
            assert options == {"x":["mesh","camera"],"y":["mesh","camera"]}
            return {"x":"camera","y":"mesh"}
        assert all("parent" not in domain for domain in options.values())
        return {"x":"mesh","y":"mesh","p":"owner"}
    keys = dict.fromkeys("xyp", ["mesh","camera","parent","owner"])
    assert windows.distinct_bindings(dict(keys,z=["parent"]),choose) == {
        "z":"parent","p":"owner","x":"camera","y":"mesh"}
    assert windows.distinct_bindings({"a":[1],"b":[1]},choose) is None


def test_additive_bound_preserves_sides_and_refuses_invalid_progress():
    from tech_connector.services.prompt.request_evidence import additive_bound
    def check(src):
        return additive_bound(src, ["goal","credit"], {"processed":1,"left":-1})
    assert check("goal - credit <= processed") == check("processed + credit >= goal") == (
        "processed", ">=", (("goal","plus"),("credit","minus")))
    assert check("goal > left + credit")[1] == "<"
    for src in ["goal <= left + credit", "processed >= goal", "fn() > processed",
                "goal + credit < processed + credit", "processed + left > goal - credit"]:
        with pytest.raises(ValueError):
            check(src)


def test_nested_priority_retains_both_operators_across_packages():
    from tech_connector.services.prompt.request_evidence import ordering_evidence
    for request, reduction, order in [
        ("Choose the highest ranked shot by minimum contrast.", "minimum", "descending"),
        ("Pick the lowest cost sequence using maximum delay.", "maximum", "ascending"),
        ("Select the smallest set according to its lowest score.", "minimum", "ascending")]:
        evidence, = ordering_evidence(request)
        assert (evidence["reduce"],evidence["order"]) == (reduction,order)
    for text in ('Show "highest by minimum".', "Never pick lowest by highest.",
                 "Pick the smallest item.", "Select largest by maximum or minimum."):
        assert not ordering_evidence(text)


def test_nested_columns_survive_probe_transport_without_reordering():
    from tech_connector.services.project_edit.source import tuple_contracts as tuples
    fn = ast.parse("def annotate(scans: list, multiplier: int): pass").body[0]
    request = "Scans are provided as (channel, list_of_samples)."
    names = tuples.nested_columns(fn, request)
    assert names == {"scans":("channel","list_of_samples")}
    schema = tuples.example_schema(fn,tuples.layouts(fn,request),names)
    args = dict(scans=[dict(list_of_samples=[1.5,2],channel="red")],multiplier=3)
    assert tuples.bind_example(schema,args)["scans"] == "[('red', [1.5, 2])]"
    args["scans"][0]["list_of_samples"] = 3
    with pytest.raises(ValueError):
        tuples.bind_example(schema,args)


def test_traces_cannot_revise_other_inputs_or_erase_agreement():
    from tech_connector.services.project_edit_tool_loop_service import _resolve_trace_disputes
    def row(value, arg=1):
        return SimpleNamespace(arguments=(arg,), observed=str(value))
    prior = [{"expected":"1"},{"expected":"2"}]
    given = [row(1),row(3)]
    calc = [row(1),row(4)]
    assert _resolve_trace_disputes(prior,given,calc,[row(1),row(4)]) == {1:"4"}
    for other in [[], [row(1)], [row(1),row(5)], [row(1),row(4,2)], [row(2),row(4)]]:
        assert not _resolve_trace_disputes(prior,given,calc,other)


def test_nested_probe_only_requires_fields_in_its_own_schema(monkeypatch):
    from tech_connector.services import project_edit_tool_loop_service as loop
    workflow = SimpleNamespace(user_prompt="Scans come as (channel, list_of_labels). Return their count.",
                               selected_model="local", timeout=5)
    def predict(model, packet, **kw):
        assert "measurements" not in kw["response_format"]["properties"]
        assert json.loads(packet)["tuple_columns"]["scans"] == ["channel","list_of_labels"]
        return json.dumps({"first":"2"})
    monkeypatch.setattr(loop, "_edit_response", predict)
    source = "def scan(scans: list) -> int: pass"
    result = loop._blind_probe_values(workflow, "local", source,
        [{"example":"scan([(1, ['a', 'b'])])"}])
    assert result == (loop._probe_value("2"),)


def test_staged_outputs_keep_the_entire_brief_and_bind_prior_results():
    from tech_connector.services.project_edit.source.tuple_contracts import staged_outputs
    request = "Return a list of approved labels and a set of unique labels. Never edit the input."
    fn = ast.parse("def label(words: list) -> tuple: pass").body[0]
    packets = []
    def write(packet, guide):
        packets.append(packet)
        return "result_1 = words.copy()" if len(packets)==1 else "result_2 = set(result_1)"
    code = staged_outputs(fn,request,write)
    assert len(packets)==2 and all(request in p for p in packets)
    assert "result_1 = words.copy()" in packets[1]
    assert ast.unparse(ast.parse(code)).endswith("return (result_1, result_2)")
    assert not staged_outputs(fn,request,lambda *_:"result_1 = []\nresult_2 = []")
    assert not staged_outputs(fn,"Return a list of words.",write)


def test_staged_outputs_bind_each_nested_value_to_its_original_position():
    from tech_connector.services.project_edit.source.tuple_contracts import staged_outputs
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    request = ("Buckets come as (label, list_of_prices). Return a dictionary of positive prices "
               "by label and position plus a list of those keys.")
    fn = ast.parse("def collect(buckets: list) -> tuple: pass").body[0]
    bodies = iter(["if element > 0:\n    result_1[(label, position)] = element",
                   "result_2 = list(result_1)"])
    code = staged_outputs(fn,request,lambda *_:next(bodies))
    row, = observe_literal_calls(code,fn.name,["collect([('a', [-1, 2]), ('b', [3])])"])
    assert ast.literal_eval(row.observed) == ({("a",1):2, ("b",0):3}, [("a",1),("b",0)])


def test_write_guard_remains_scoped_and_rejects_unbound_names():
    from tech_connector.services.project_edit.source.write_guard import isolate
    source = """def f(records, low):
    out = {}
    for k,v in records:
        if k <= low:
            continue
        if v:
            out[k] = v
    return out"""
    packet, revise = isolate(source)
    assert "k <= low" not in str(packet)
    assert not revise("unverified > 2", "replace")
    assert not revise("run(v)", "replace")
    assert not revise("out[k] == v", "replace")
    assert not revise("v", "other")
    edited = revise("v and k >= low", "replace")
    assert "if v and k >= low:" in edited and "continue" not in edited
    assert "out[k] = v" in edited and edited.endswith("return out")


def test_typed_review_does_not_silently_normalize_disputes():
    from tech_connector.services.project_edit.source.tuple_contracts import result_transport, recover_parts
    a,b = "a mapping of owners", "a list of relationships"
    spec = result_transport([a,b])
    rows = {a:[{"key":"7","value":"'ann'"},{"key":"'7'","value":"False"}],
            b:["(8,9)", "[8,9]"]}
    restored = recover_parts(spec,rows)
    assert ast.literal_eval(restored[a]) == {7:"ann","7":False}
    assert ast.literal_eval(restored[b]) == [(8,9),[8,9]]
    rows[a].append(rows[a][0])
    with pytest.raises(ValueError):
        recover_parts(spec,rows)


def test_native_recheck_hides_answers_and_implementation(monkeypatch):
    from tech_connector.services import project_edit_tool_loop_service as loop
    workflow = SimpleNamespace(user_prompt="Give the length.", selected_model="local",
                               timeout=5,focused_tool_loop_model_calls=0)
    def predict(model, prompt, **kw):
        assert "private" not in prompt and "unsent" not in prompt
        assert "size('a')" in prompt
        return "1"
    monkeypatch.setattr(loop, "_edit_response", predict)
    result = loop._literal_recheck(workflow,"local","def size(s): return private(s)",
                                   "size",dict(example="size('a')",expected="unsent"))
    assert result == loop._probe_value("1")


def test_text_collection_trace_and_safe_method_dispatch():
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls, TraceUnavailable
    code = """def labels(names: list, ignored: set):
    existing = {word.casefold() for word in ignored}
    out = []
    for name in names:
        value = name.strip().replace('-', ' ').split()
        display = '_'.join(value)
        if display.lower() not in existing:
            out.append(display)
    return out"""
    row, = observe_literal_calls(code,"labels",["labels(['Sky-BLUE',' NEW '],{'new'})"])
    assert ast.literal_eval(row.observed) == ["Sky_BLUE"]
    with pytest.raises((TraceUnavailable,ValueError)):
        observe_literal_calls(code.replace("strip()", "format()"),"labels",["labels(['hi'],{'x'})"])


def test_native_collection_binding_preserves_order_and_shape():
    from tech_connector.services.project_edit.source.tuple_contracts import scalar_collections,bind_example
    fn=ast.parse("def labels(names:list, ignored:set): pass").body[0]
    spec = scalar_collections(fn)
    assert bind_example(spec,dict(names=["z","a"],ignored=["b"])) == {
        "names":"['z', 'a']","ignored":"{'b'}"}
    with pytest.raises(ValueError):
        bind_example(spec,dict(names="single",ignored=[]))


def test_literal_trace_only_accepts_known_bounded_text_patterns():
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    code = "import re\ndef transform(x):\n    return re.sub('[0-9]+', '/', x)"
    row, = observe_literal_calls(code,"transform",["transform('ab388d')"])
    assert ast.literal_eval(row.observed) == 'ab/d'
    for bad in [code.replace("[0-9]+","(.+)+"), code.replace("'[0-9]+'","x"),
                code.replace("import re","import sys"),code.replace("import re",""),
                code.replace("return","re = x\n    return")]:
        with pytest.raises(ValueError):
            observe_literal_calls(bad,"transform",["transform('a')"])

@pytest.mark.parametrize("action,history,order", [
    ("omit","include emitted values","number only"),
    ("include only matches","initial set only","number only"),
    ("try numbered alternatives","include emitted values","number then original"),
    ("try numbered alternatives","initial set only","original then number"),
])
def test_membership_change_is_committed_once_per_item(action,history,order):
    from tech_connector.services.project_edit.source.keyed_stream import compose
    from tech_connector.services.project_edit.source.stream_review import _resolve
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    import textwrap
    policy = dict(comparison="caseless",on_match=action,history=history,order=order,
                  separator="|",first=41,increment=-2)
    fn = "def select(prepared, blocked):\n" + textwrap.indent(compose(policy, "blocked"), "    ")
    items = ["Music","NOTES","Notes","music","Music"]
    blocked = {"music", "41|Music", "music|41"}
    row, = observe_literal_calls(fn, "select",[f"select({items!r}, {blocked!r})"])
    result = ast.literal_eval(row.observed)
    assert result == _resolve(items, blocked, policy)
    if order == "number then original":
        assert result == ["39|Music","NOTES","41|Notes","37|music","35|Music"]
    elif action == "omit":
        assert result == ["NOTES"]
    elif action == "include only matches":
        assert result == ["Music", "music", "Music"]


def test_operator_retry_does_not_reinterpret_valid_steps():
    from tech_connector.services.project_edit.source.text_steps import plan
    import json
    packets = []
    def ask(prompt, instruction, schema):
        packets.append(json.loads(prompt))
        if len(packets) == 1:
            return json.dumps({"x":{"operation":"trim whitespace","argument":""},
                               "y":{"operation":"no transformation","argument":"@"}})
        return json.dumps({"operation":"append"})
    tasks = dict(x="Trim whitespace",y="add @ to the end",z="Compare with other handles")
    steps = plan(". ".join(tasks.values()),tasks,[],ask)
    assert list(steps.values()) == ["value.strip()", "value + '@'", "value"]
    assert packets[-1]["operation to select"] == tasks["y"]
    assert packets[-1]["available actions"]["append"] == "value + {arg}"


@pytest.mark.parametrize("body,valid", [("return prepared",True),("return samples",False)])
def test_continuations_respect_scope_with_annotated_signatures(body,valid):
    from tech_connector.services.project_edit.source.tuple_contracts import staged_collections
    import json
    fn = ast.parse("def tags(samples:list, seen:set)->list: pass").body[0]
    def ask(prompt, instruction, schema=None):
        if "steps" in json.loads(prompt):
            return json.dumps(dict(operation="uppercase",argument=""))
        if schema:
            return json.dumps(dict(on_match="other"))
        return "def finish(prepared: list, seen: set) -> list:\n    " + body
    code = staged_collections(fn,"Uppercase strings. Return those in seen.", ask)
    assert bool(code) == valid


def test_tuple_transport_respects_caller_types_and_declared_return_order():
    from tech_connector.services.project_edit.source import tuple_contracts as tc
    fn = ast.parse("def accept(n:int, labels:dict)->tuple: return labels,n").body[0]
    fields = tc.example_schema(fn, {})
    assert not tc.returned_inputs(fn, "Return n and labels.", fields)
    result = tc.returned_inputs(fn, "Return updated labels and n.", fields)
    decoded = tc.bind_example(result, dict(n=4,labels=[dict(key=7,value="18")]))
    assert list(decoded.values()) == ["{7: '18'}", "4"]


def test_declared_row_shape_after_fields_is_not_the_return_shape():
    from tech_connector.services.project_edit.source import tuple_contracts as tc
    fn = ast.parse("def book(slots:list, excluded:set): pass").body[0]
    request = "Rank (code,seconds) slots. Return (code, cost), or (None, 0) if empty."
    assert tc.coupled_inputs([fn], request)
    assert tc.row_shapes(fn, request) == {"slots":("code","seconds")}
    assert tc.alternative_results(request)
    assert not tc.alternative_results("Return (size, result) sorted by cost.")


def test_ordered_worklist_respects_priority_not_storage_order():
    from tech_connector.services.project_edit.source.ordered_worklist import frame, relative_block
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    plan = dict(state_per_item="(name, labels, score)",priority_fields_in_order="-score, len(labels), name")
    _, block = frame(plan, [])
    code = "def choose():\n    pending = [('A',[1],2),('B',[2,4],3),('Z',[],3)]\n    result = []\n"
    code += "    " + block.replace("\n","\n    ") + "\n        result.append(name)\n    return result"
    row, = observe_literal_calls(code, "choose", ["choose()"])
    assert ast.literal_eval(row.observed) == ["Z","B","A"]
    with pytest.raises(ValueError):
        frame(dict(plan, priority_fields_in_order="missing"), [])
    assert relative_block("if a:\n        continue\n    break", 4) == "if a:\n    continue\nbreak"
    assert relative_block("if a:\n        continue", 4) == "if a:\n        continue"
    with pytest.raises(IndentationError):
        relative_block("if a:\n    continue\n  break",4)


def test_positional_probes_only_admit_literal_set_constructor():
    from tech_connector.services.prompt.literal_function_probe import bind_positional_probe
    fn = ast.parse("def select(items:list, ignored:set): pass").body
    assert bind_positional_probe(fn, "[], set()") == "select([], set())"
    # An explicitly wrapped tuple may be one argument, so preserve that ambiguity.
    for bad in ("([], set())","[], do()","[], set(run())","[], obj.set()"):
        assert bind_positional_probe(fn,bad) == bad
    unary = ast.parse("def group(v:list): pass").body
    assert bind_positional_probe(unary, "[('a', 3)]") == "group([('a', 3)])"
    assert bind_positional_probe(unary + ast.parse("def fold(t:list): pass").body, "[]") == "[]"
    assert bind_positional_probe(unary, "[fn()]") == "[fn()]"
    from tech_connector.services.project_edit.source.tuple_contracts import row_shapes
    assert row_shapes(unary[0],"Rows are (owner, group). Emit (group, size).") == {"v":("owner","group")}


def test_short_projection_preserves_independent_reductions_and_unrelated_names():
    from tech_connector.services.project_edit.source.tuple_contracts import coupled_inputs, projection_sources
    fn = ast.parse("def summarize(readings:list)->list: pass").body[0]
    request = ("Records are (station, temp, rain). "
               "Return (station, min_temp, max_temp, sum_rain, last_wind) per station.")
    assert coupled_inputs([fn], request)
    assert projection_sources(fn, request) == {
        output: {"collection":"readings","column":name,"reduction":rule}
        for output, rule, name in (("min_temp","min","temp"), ("max_temp","max","temp"),
                                    ("sum_rain","sum","rain"))}
    assert not projection_sources(fn, "Each item is (max_load, load). Emit (load, max_load).")


def test_nested_value_domain_ignores_parameter_order():
    from tech_connector.services.project_edit.source.tuple_contracts import nested_sequence
    fn = ast.parse("def runs(flag:bool, data:list): pass").body[0]
    layout = nested_sequence(fn, "Read a matrix of binary digits.")
    assert list(layout)==["data"]
    assert layout["data"]["items"]["items"] == {"enum":[0,1]}
    assert not nested_sequence(fn, "Return a matrix of integers.")


@pytest.mark.parametrize("mode",["column","row","value","single position","all",
                                 "connected vertical","connected diagonal","connected horizontal"])
def test_positional_reductions_independent_of_group_and_parameter_order(mode):
    from tech_connector.services.project_edit.source import spatial_groups
    fn = ast.parse("def sample(control:bool, data:list)->list: pass").body[0]
    source, checks, _ = spatial_groups.verify(fn, "Test", {
        "source":"data", "switch":"control","groups":[mode,"all"],"include":"all",
        "fields":["min value","internal vertical","extent column","count","sum row"],
        "order":[(1,True),(3,False)]})
    assert "range(len(data[0]))" not in source
    assert len(checks)==10


def test_snapshot_excludes_negated_or_quoted_requirements():
    from tech_connector.services.prompt.request_evidence import snapshot_requirements
    assert not snapshot_requirements('Do not apply all changes at once.')
    assert not snapshot_requirements('Show "simultaneous changes" on the label.')
    assert snapshot_requirements('Apply changes simultaneously.')


def test_scope_of_typed_time_and_scalar_links():
    from tech_connector.services.project_edit.source import tuple_contracts as tc
    fn = ast.parse("def read(rows:list, epoch:int): pass").body[0]
    columns = tc.linked_columns(fn,"Each row is (expected_epoch,payload).")
    fields = tc.example_schema(fn,{},columns)
    with pytest.raises(ValueError):
        tc.bind_example(fields,dict(rows=[dict(expected_epoch="epoch",payload=0)],epoch=7))


def test_projection_keys_do_not_depend_on_parameter_substrings_or_input_order():
    import json
    from tech_connector.services.project_edit.source.snapshot_map import build
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    fn = ast.parse("def project(values:dict, keytable:dict)->dict: pass").body[0]
    def writer(packet, system, schema):
        data = json.loads(packet)
        if "choices" in data:
            lookup = "lookup value in keytable, preserve if absent"
            assert lookup in data["choices"]["value_expression"]
            return json.dumps(dict(source="values",key_expression="key",value_expression=lookup))
        return json.dumps({"on_error":"no restrictions","acyclic_links":"none",
                           "key_conflict":"last wins", **{k:"unrestricted"
                           for k in data["constraints"] if "." in k}})
    code = build(fn,"Apply updates simultaneously.",{},writer,{"len(result)":"== len(values)"})
    observed, = observe_literal_calls(code,fn.name,["project({0:1, 2:3}, {1:3, 3:5})"])
    assert ast.literal_eval(observed.observed) == {0:3,2:5}


@pytest.mark.parametrize("cyclic", [True, False])
@pytest.mark.parametrize("relative", [True, False])
@pytest.mark.parametrize("bounds", [("include","exclude"), ("exclude","include"),
                                   ("include","include"), ("exclude","exclude")])
def test_sparse_slice_agrees_with_dense_iteration(cyclic, relative, bounds):
    from tech_connector.services.project_edit.source import axis_projection as ap
    extra = ", capacity:int" if cyclic else ""
    fn = ast.parse(f"def query(queue:list, end:int, first:int{extra}) -> list: "
                   "return [entry for entry,priority,slot in queue]").body[0]
    options = iter([dict(operation="periodic slice" if cyclic else "linear slice",
                         origin="first", extent="end", coordinate="slot", output="entry",
                         extent_type="relative change" if relative else "absolute endpoint"),
                    dict(first=bounds[0], last=bounds[1],ties="reverse source order",
                         invalid_coordinates="ValueError" if cyclic else "unbounded")])
    plan = ap.interpret(fn,"read the queue",lambda *_:next(options))
    assert plan.key == 2 and plan.value == 0
    assert ap.checks(fn,plan,"read the queue")[1]


def test_opposite_actions_keep_their_objects_and_scope():
    from tech_connector.services.prompt.request_evidence import contrast_evidence
    assert contrast_evidence("Disable fog and enable bloom.") == [{"disable":"fog","enable":"bloom"}]
    assert contrast_evidence("Exclude adults, include children.") == [{"exclude":"adults","include":"children"}]
    assert not contrast_evidence("Never show X and hide Y. 'Keep X and remove Y.'")
    from tech_connector.services.prompt.request_evidence import bind_contrasts
    choices = dict.fromkeys(("light","surface"), ["disable","enable"])
    keys = {"light":{"shadows"}, "surface":{"reflections"}}
    request = "Disable reflections and enable shadows."
    assert bind_contrasts(contrast_evidence(request),choices,keys) == dict(light=["enable"],surface=["disable"])
    request += " Enable reflections but disable shadows."
    assert bind_contrasts(contrast_evidence(request),choices,keys)==choices


def test_nested_loop_without_an_eligible_item_reports_no_progress():
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls, RepeatedLoopState
    source = """def fill(keys:list, target:int):
    made = {}
    while len(made) < target:
        for item in keys:
            if item not in made:
                made[item] = True
                break
    return len(made)
"""
    assert observe_literal_calls(source,"fill",["fill([1,2,3],3)"])[0].observed=="3"
    with pytest.raises(RepeatedLoopState, match="line 3"):
        observe_literal_calls(source,"fill",["fill([1,1,1],3)"])


def test_checkpoint_keeps_aliases_and_order():
    from tech_connector.services.prompt.literal_function_probe import _container_checkpoint
    a,b = {1:0,2:0}, {1:0,2:0}
    def snapshot(one,two):
        return _container_checkpoint(dict(x=one,y=two),{},set())
    assert snapshot(a,b)!=snapshot(a,a)
    assert snapshot(a,b)!=snapshot(a,dict(reversed(b.items())))


@pytest.mark.parametrize("mode",["equal shares","proportional shares"])
@pytest.mark.parametrize("order",["source","key descending","key ascending"])
@pytest.mark.parametrize("overflow",["clip","redistribute","raise ValueError"])
@pytest.mark.parametrize("precision",["floor","largest remainder"])
def test_joined_integer_transforms_keep_named_sources(mode,order,overflow,precision):
    from tech_connector.services.project_edit.source import mapping_query
    fn = ast.parse("def split(votes:dict, places:int, wards:dict)->dict: pass").body[0]
    plan = {"source":"wards","target":"places","domains":["wards","votes"],"weight":"votes",
            "ceiling":"wards","value transform":mode,"zero outputs":"include",
            "precision":precision,"tie break":order,"overflow":overflow,"unused":"allow"}
    assert mapping_query._joined_checks(fn,plan,"Split places.")


def test_projection_does_not_assume_any_input_is_retained():
    from tech_connector.services.project_edit.source import input_coverage as ic
    fn = ast.parse("def divide(m:dict,n:int)->dict: pass").body[0]
    rules = ic.dimensional_context(fn, {"n":"aggregate amount"}, {"bound by n":"upper bound"}, preserved=False)
    assert all("unchanged_entries" not in rule for rule in rules)


def test_ambiguous_owner_cannot_bind_a_projection():
    from tech_connector.services.project_edit.source import tuple_contracts
    assert tuple_contracts.selected_column(None) is None


def test_named_definitions_are_local_to_the_operand():
    from tech_connector.services.prompt.request_evidence import named_definitions
    prompt = "Rooms represent capacities. Rank is only a hint. Quantity is maximum if active."
    assert named_definitions(prompt)=={"rooms":["Rooms represent capacities."]}


def test_structured_mapping_predictions_reject_missing_values_and_collisions():
    assert editor._mapping_prediction([dict(key="'x'",value="True")])=="{'x': True}"
    with pytest.raises(ValueError):
        editor._mapping_prediction([dict(key="1",value="2"),dict(key="True",value="0")])


def test_implicit_row_declaration_does_not_capture_return_shape():
    from tech_connector.services.project_edit.source import tuple_contracts as tc
    from tech_connector.services.prompt.request_evidence import preserve_arguments
    prompt = ("Load a table encoded as unordered (code,level) rows. "
              "Return a report represented by (code,count,status) records. Never sort input data in place.")
    assert tc.row_shapes(ast.parse("def f(data:list, n:int): pass").body[0],prompt)=={"data":("code","level")}
    assert tc.row_shapes(ast.parse("def f(data:list, other:list): pass").body[0],prompt)=={}
    assert preserve_arguments(prompt)


def test_reverse_view_tracks_underlying_collection():
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    code = "def order(data:list):\n    return [x for x in reversed(data)]"
    assert observe_literal_calls(code, "order", ["order([1,5])"])[0].observed == "[5, 1]"
    with pytest.raises(ValueError):
        observe_literal_calls("def order(data:list):\n    return reversed(data)", "order", ["order([])"])


def test_first_item_generator_is_lazy_and_empty_is_an_exception():
    from tech_connector.services.prompt.literal_function_probe import observe_literal_calls
    source = "def first(xs:list):\n    return next(12 // x for x in xs if x >= 0)"
    rows = observe_literal_calls(source,"first",["first([3,0])","first([-1])"])
    assert [r.observed for r in rows]==["4","StopIteration"]


@pytest.mark.parametrize("edge",["nearest","ValueError","omit"])
@pytest.mark.parametrize("mode",["previous","following","nearest","linear"])
@pytest.mark.parametrize("endpoint",["always","exclude","when aligned"])
def test_ordered_lookup_coordinate_permutations(edge,mode,endpoint):
    from tech_connector.services.project_edit.source import axis_projection as axis
    fn = ast.parse("def lookup(high:int, data:list, low:int, stride:int)->list: pass").body[0]
    p = dict(rows="data", cols=("price","date"), coordinate="date", value="price",
             upper="high",origin="low",increment="stride",outside=edge,between=mode,
             endpoint=endpoint,duplicates="first",empty="empty")
    p.update({"descending bounds":"empty","nonpositive increment":"ValueError"})
    assert len(axis.grid_checks(fn,p,"Read price history")[1])==8


@pytest.mark.parametrize("mode",["one per input row","all in one","connected components"])
@pytest.mark.parametrize("comparison",["trim","trim and ignore case","exact","caseless"])
def test_group_projections_independent_of_display(mode,comparison):
    from tech_connector.services.project_edit.source import keyed_stream
    fn = ast.parse("def combine(groups:list)->list: pass").body[0]
    replies = iter([{"spelling":"original","whitespace":"trim" if "trim" in comparison else "preserve",
                     "equality":"exact" if comparison in ("trim","exact") else "caseless",
                     "representative":"last","empty strings":"drop"},
                    {"grouping":mode,"groups":"alphabetical","members":"alphabetical","coverage":"complete"}])
    assert keyed_stream.grouped(fn,"Each group is a list of strings.",lambda *_:next(replies))


def test_disjoint_effect_retains_planned_condition_without_blocking_sibling():
    from tech_connector.services.project_edit.source.tuple_contracts import _guard_independent_effects
    source = "if permitted:\n    cache[item] = 0\n    if cursor >= 0:\n        cursor = 8"
    tree = _guard_independent_effects(ast.parse(source),{"cursor":{"when":"item == cursor"}},
                                      ["cursor","cache"],["item"])
    assert ast.unparse(tree).splitlines()[1:3] == ["    cache[item] = 0","    if item == cursor:"]
    assert ast.unparse(_guard_independent_effects(ast.parse(source),
        {"cursor":{"when":"item == cursor or override"}},["cursor","cache"],["item"]))==source

