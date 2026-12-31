"""Model-free regressions for the production scheduler, executor and private verifier."""
import copy

import pytest

from tech_connector.services.adaptive.execution_engine import AdaptiveExecutionEngine
from tech_connector.services.adaptive.execution_state import AdaptiveExecutionState
from tech_connector.services.action_execution_engine import (
    ActionExecutionEngine, ActionHandler, ActionHandlerRegistry, ExecutionContext,
)
from tech_connector.services.execution_progress import execution_progress
from tech_connector.services.prompt.literal_function_probe import invalid_example_positions, observe_literal_calls
from tech_connector.services.prompt.prompt_plan_verification_service import canonical_call_dependencies
from tech_connector.services.task_graph import merge_repair


def test_partial_outline_only_replans_missing_bindings_and_retains_the_whole_request():
    import ast
    import json
    from tech_connector.services.project_edit.source.input_coverage import flow_outline
    fn = ast.parse("def mix(channels: list, offsets: dict) -> list: pass").body[0]
    clauses = {str(i): f"Apply adjustment {i}." for i in range(6)}
    request = " ".join(clauses.values())
    calls = []

    def infer(system, payload, schema):
        packet = json.loads(payload)
        assert packet["request"] == request
        calls.append(schema["required"])
        if len(calls) == 2:
            assert len(packet["previous_steps"]) == 3
        return {key: {"phase": "per record", "effect": "-" if key == "1" and len(calls) == 1
                      else f"value += offsets.get({key}, 0)"} for key in schema["required"]}

    outline = flow_outline(fn, request, clauses, infer)
    assert calls == [["0", "1", "2", "3"], ["1"], ["4", "5"]]
    assert [line.split("] ")[1].split(" =>")[0] for line in outline.splitlines()] == list(clauses.values())


def test_staged_design_requires_an_ordered_handoff_without_copying_the_old_body():
    import ast
    import json
    from tech_connector.services.project_edit.source.input_coverage import staged_design
    fn = ast.parse("def blend(values: list) -> float: return stale()").body[0]
    request = "Sort the values and use adjacent differences to calculate a peak."
    obligations = {"start": "Sort the values", "end": "calculate a peak"}

    def infer(system, payload, schema):
        assert "stale" not in payload
        packet = json.loads(payload)
        assert packet["request"] == request and packet["requirements"] == obligations
        setup = "Sort a new list"
        if "previous_design" in packet:
            assert set(packet["unresolved_inputs"]) == {"values"}
            assert packet["previous_design"]["entry"] == [setup]
            setup = "Sort a new list from values"
        return {"result": ["Return the highest difference"], "entry": [setup],
                "processing": ["Compare each entry to its predecessor"]}

    design = staged_design(fn, request, obligations, infer)
    assert [line.split()[0] for line in design.splitlines()] == ["[entry]", "[processing]", "[result]"]
    assert "from values" in design
    for bad in ([], ["..."], ["calculate a peak"]):
        assert not staged_design(fn, request, obligations, lambda *a: dict(infer(*a), processing=bad))


def test_required_arguments_must_flow_beyond_unused_computations():
    import ast
    from tech_connector.services.project_edit.source.input_coverage import missing_design_inputs, unread
    rule = {"offsets": "Adjust samples by offsets"}
    steps = ["table = {key: value for key, value in offsets.items()}", "delta = table.get('x', 0)"]
    for end, expected in [("return samples", rule), ("return samples + delta", {}),
                          ("if delta: raise ValueError()", {}), ("publish(delta)", {})]:
        rows = [*steps, end]
        fn = ast.parse("def mix(samples, offsets):\n    " + "\n    ".join(rows)).body[0]
        assert missing_design_inputs(rows, rule) == expected
        assert unread(fn, rule) == list(expected)
    assert not missing_design_inputs([*steps, "Adjust the values by delta"], rule)


def test_sample_record_schema_only_binds_source_backed_fields():
    import ast
    from tech_connector.services.project_edit.source import tuple_contracts as tc
    fn = ast.parse("def process(clip: dict, filters: dict): pass").body[0]
    request = "Choose tracks by mode. Each tracks entry is a (name, weight) pair."
    fields = [{"name": n, "kind": "string", "evidence": request}
              for n in ("mode", "weight", "tracks", "unknown")]
    layout = tc.record_design(fn, request, {"tracks": ("name", "weight")},
                              lambda *_: {"owner":"clip", "fields":fields})
    assert layout["sample_fields"] == {"mode":"string"}
    schema = tc.sample_record_fields(fn, layout)
    assert tc.bind_example(schema, {"mode":"dry", "tracks":[["one", 3]]}) == {
        "mode":"'dry'", "tracks":"[('one', 3)]"}
    with pytest.raises(ValueError):
        tc.bind_example(schema, {"tracks":[]})


def test_long_valid_computation_is_not_rejected_for_source_or_step_count():
    source = ("# " + "x" * 8100 + "\ndef total(n):\n    amount = 0\n"
              + "    amount += 1\n" * 150
              + "    for i in range(n):\n        amount += i\n    return amount")
    row, = observe_literal_calls(source, "total", ["total(3000)"])
    assert row.observed == str(sum(range(3000)) + 150)


def test_checker_resource_failure_is_not_a_critique_of_the_draft(monkeypatch):
    from tech_connector.services.prompt import literal_function_probe as trace
    from tech_connector.services.project_edit_tool_loop_service import _literal_probe_results
    times = iter([0., 4.])
    monkeypatch.setattr(trace, "thread_time", lambda: next(times))
    errors, unavailable = [], []
    value = _literal_probe_results("count", "def count(n):\n    while n: n += 1\n    return n",
           [dict(example="count(1)", clause="count", expected="2")], "count",
           access_errors=errors, unavailable=unavailable)
    assert value is None and errors == [] and "CPU" in unavailable[0]


def test_terminal_record_construction_preserves_ownership_and_hides_branch_values():
    import ast
    from tech_connector.services.project_edit.source import tuple_contracts as tc, input_coverage as ic
    fn = ast.parse("def adjust(clip: dict): pass").body[0]
    steps = ["clip['level'] = gain", "return clip"]
    assert ic._isolate_returned_mapping(fn, steps) == ["return {**clip, 'level': gain}"]
    for write in ("clip['x'][0] = 1", "del clip['x']", "clip['x'] = clip['level']", "clip['a'] = act()"):
        assert ic._isolate_returned_mapping(fn, [*steps[:1], write, steps[1]]) == [steps[0], write, steps[1]]
    layout = {"record_argument":"clip", "nested_lists":{"tracks":("name","weight")}}
    fields = tc.sample_field_types(layout, "Use mode for preview", (
        "[entry] if clip['mode'] == 'private': return clip\n"
        "[entry] if clip['invented'] == 3: return clip"))
    assert fields == {"mode":"string"} and "sample_fields" not in layout


def test_ownership_is_applied_to_complete_drafts_before_review():
    from tech_connector.services.project_edit.source.input_coverage import protect_returned_mapping
    from tech_connector.services.prompt.literal_function_probe import direct_argument_write
    src = ("def publish(item: dict, tag: str) -> dict:\n"
           "    if not tag: return item\n    item['label'] = tag\n    item['enabled'] = True\n"
           "    return item\n")
    result = protect_returned_mapping(src, "publish")
    assert result != src and not direct_argument_write(result, "publish")
    assert protect_returned_mapping(result, "publish") == result
    calls = ["publish({'x': 3}, 'demo')", "publish({'x': 3}, '')"]
    assert [row.observed for row in observe_literal_calls(result, "publish", calls)] == [
        "{'x': 3, 'label': 'demo', 'enabled': True}", "{'x': 3}"]
    for unsafe in (src.replace(" = True", " = item['label']"), src.replace("item['label']", "item['x']['label']"),
                   src.replace("if not tag: return item", "item = another"), src.replace(" = tag", " = tag # user")):
        assert protect_returned_mapping(unsafe, "publish") == unsafe


@pytest.mark.parametrize("return_type", ["list", "dict"])
def test_record_examples_stay_private_and_bind_before_implementation(monkeypatch, return_type):
    import ast
    import json
    from types import SimpleNamespace
    from tech_connector.services import project_edit_tool_loop_service as loop
    source = f"def render(clip: dict, filters: dict) -> {return_type}: return stale()"
    task = SimpleNamespace(user_prompt="Filter tracks by mode. Keep enabled tracks. Reject unknown filters.",
                           selected_model="local", timeout=30)
    layout = {"record_argument":"clip", "nested_lists":{"tracks":("name", "weight")},
              "sample_fields":{"mode":"string"}}
    original = repr(layout)
    def answer(model, packet, **opts):
        assert "stale" not in packet
        samples = {}
        for kind, mode in (("ordinary","mono"), ("boundary","dry")):
            spec = opts["response_format"]["properties"][kind]["properties"]
            record = spec["example"]["properties"]["clip"]
            assert set(record["required"]) == {"mode", "tracks"}
            expected = "['private']"
            if return_type == "dict":
                expected = "{'name': 'private'}"
                if kind == "ordinary":
                    assert spec["expected"]["type"] == "array"
                    expected = [{"key":"'name'", "value":"'private'"}]
                else:
                    assert spec["expected"]["type"] == "string"
            samples[kind] = {"clause":"Keep enabled tracks.", "expected":expected,
                             "example":{"clip":{"mode":mode, "tracks":[["private", 2]]}, "filters":"{}"}}
        return json.dumps(samples)
    monkeypatch.setattr(loop, "_edit_response", answer)
    rules = {}
    probes = loop._focused_probe_inputs(task, "local", source, owner=ast.parse(source).body[0],
                                        shared_rules=rules, strategy=layout)
    assert [ast.literal_eval(ast.parse(row["example"]).body[0].value.args[0]) for row in probes] == [
        {"mode":mode, "tracks":[("private", 2)]} for mode in ("mono", "dry")]
    assert repr(layout) == original and "private" not in repr(rules)
    assert probes[0]["expected"] == probes[1]["expected"]


def test_immediate_generator_extension_requires_an_isolated_destination():
    source = "def expand(xs):\n    out = []\n    out.extend((x, 1) for x in xs)\n    return out"
    assert observe_literal_calls(source, "expand", ["expand([3,4])"])[0].observed == "[(3, 1), (4, 1)]"
    for bad in (source.replace("in xs", "in out"),
                source.replace("out.extend", "other = out\n    out.extend"),
                source.replace("out = []", "out = xs")):
        with pytest.raises(ValueError):
            observe_literal_calls(bad, "expand", ["expand([3,4])"])


def test_repeated_scalar_state_is_a_behavior_failure_and_progress_is_allowed():
    from tech_connector.services.prompt.literal_function_probe import RepeatedLoopState
    source = """def adjust(x: int, limit: int) -> int:
    while x < limit:
        x = 1 - x
    return x
"""
    with pytest.raises(RepeatedLoopState, match="line 2"):
        observe_literal_calls(source, "adjust", ["adjust(0, 6)"])
    finite = source.replace("1 - x", "x + 1")
    assert observe_literal_calls(finite, "adjust", ["adjust(0, 6)"])[0].observed == "6"
    assert observe_literal_calls(finite, "adjust", ["adjust(0, 9999)"])[0].observed == "9999"


def test_statement_repair_matches_structure_not_stale_line_numbers():
    import ast
    from tech_connector.services.project_edit.repair.revisions import StatementRevision
    source = "def drift(x):\n    x += 3\n    while x:\n        x += 1\n    return x\n"
    target = ast.parse("while x: x += 1").body[0]
    edit = StatementRevision.prepare(source, target, "nonterminating")
    assert edit.apply({"replacement": "while x:\n    x -= 1"}) == source.replace("+= 1", "-= 1")
    with pytest.raises(ValueError):
        edit.apply({"first": 2, "last": 3, "replacement": "pass"})
    assert StatementRevision.prepare(source + "    while x: x += 1\n", target, "ambiguous") is None


def test_progress_repair_preserves_original_loop_and_update():
    import ast
    from tech_connector.services.project_edit.repair.revisions import LoopRevision
    source = "def advance(position, limit):\n    while position < limit:\n        position += 2\n    return position\n"
    node = ast.parse(source).body[0].body[0]
    edit = LoopRevision.prepare(source, node, "guard")
    with pytest.raises(ValueError):
        edit.apply({"replacement": "position += 2"})
    changed = edit.apply({"setup": "count = 0", "guard": "count += 1\nif count > 20:\n    break"})
    loop = ast.parse(changed).body[0].body[1]
    assert ast.dump(loop.test) == ast.dump(node.test)
    assert ast.dump(loop.body[-1]) == ast.dump(node.body[0])


def test_planning_checks_statements_before_rendering_and_withholds_rejected_steps():
    import ast
    import json
    from tech_connector.services.project_edit.source.input_coverage import staged_design
    fn = ast.parse("def mix(tracks: dict) -> dict: pass").body[0]
    request = "Mix the tracks. Never mutate inputs."
    calls = []
    def design(guide, payload, schema):
        packet = json.loads(payload)
        calls.append(packet)
        if len(calls) == 1:
            return {"entry": ["gain = tracks.get('volume', 1)"],
                    "processing": ["tracks['volume'] = gain + 1"], "result": ["return tracks"]}
        assert packet["rejected_effects"] and "tracks" in packet["rejected_effects"][0]
        assert packet["previous_design"]["processing"] == []
        assert packet["previous_design"]["entry"]
        return {"entry": ["mixdown = dict(tracks)"], "processing": ["mixdown['volume'] = 3"],
                "result": ["return mixdown"]}
    result = staged_design(fn, request, {"r":request}, design)
    assert len(calls) == 2 and "return mixdown" in result
    assert "tracks['volume'] =" not in result


@pytest.mark.parametrize("kind", ["steps", "actions", "graph", "function_calls"])
def test_rejected_work_retains_original_finding_and_allows_new_evidence(kind):
    from tech_connector.services.prompt.plan_completion_service import _review_key
    from tech_connector.services.task_graph import RejectedWork
    def plan(reason):
        actions = [{"id": "measure", "args": {"name": "gain"}, "reason": reason}]
        return {kind: {"actions": actions} if kind == "graph" else actions}
    failures = RejectedWork()
    failures.reject(_review_key(plan("initial")), "missing measurement")
    failures.reject(_review_key(plan("different wording")), "generic failure")
    assert failures.cause(_review_key(plan("new label"))) == "missing measurement"
    assert not failures.cause(_review_key(dict(plan("initial"), context_evidence=["new readback"])))


def test_empty_plan_has_no_executable_identity_and_structured_failure_beats_rewording():
    from tech_connector.services.prompt.plan_completion_service import _review_key, diagnose_stall
    assert _review_key({"graph": {"actions": []}, "steps": [], "actions": []}) is None
    attempts = [{"reason": "Repeated arguments", "repeated_invocations": True}]
    assert diagnose_stall({}, {}, attempts)["cause"] == "repeated_invocations"


def jobs():
    return [
        {"goal_id": "scan", "args": {"layer": "mist"}},
        {"goal_id": "apply", "args": {"source": [{"from_action": "scan", "result_path": "uid"}]}},
        {"goal_id": "sample", "expected_outcomes": [{"equals": {"from_action": "apply", "result_path": "value"}}]},
        {"goal_id": "unrelated"},
    ]


def completed():
    state = AdaptiveExecutionState(original_prompt="Report results.", goal_graph=jobs())
    engine = AdaptiveExecutionEngine(scheduler=None, prompt_assembler=None)
    for goal in jobs():
        assert engine.next_executable_goal(state) == goal
        result = engine.commit_goal_result(state, goal, {"report": "Report results for " + goal["goal_id"],
                                                        "value": 4}, validated=True)
        assert result["validated"], result
    assert state.goal_execution_complete()
    assert engine.completed_goal_ids(state) == state.completed_goal_set()
    return state


def test_revision_invalidates_implicit_descendants_only_even_after_reload():
    state = completed()
    updated = jobs()
    updated[0]["args"]["layer"] = "rain"
    state.set_goal_graph(updated)
    updated[0]["args"]["layer"] = "fog"
    state = AdaptiveExecutionState.from_dict(state.to_dict())
    assert state.next_executable_goal()["args"]["layer"] == "rain"
    assert state.completed_goal_ids == ["unrelated"]
    assert set(state.artifacts["goal_outputs"]) == set(state.goal_outputs) == {"unrelated"}
    with pytest.raises(ValueError, match="superseded"):
        state.commit_goal_result("Stale callback", goal=jobs()[0], validated=True)
    with pytest.raises(ValueError, match="unfinished"):
        state.commit_goal_result("Out of order", goal=jobs()[1], validated=True)


def test_begin_attempt_does_not_replay_or_skip_prerequisites():
    state = completed()
    with pytest.raises(ValueError, match="already completed"):
        state.begin_goal_attempt(jobs()[0])
    staged = AdaptiveExecutionState(goal_graph=jobs())
    with pytest.raises(ValueError, match="unfinished"):
        staged.begin_goal_attempt(jobs()[2])
    assert not staged.goal_attempts


def test_failed_revalidation_does_not_supply_a_consumer_or_leave_false_completion():
    state = completed()
    result = state.commit_goal_result("Looks good.", goal=jobs()[0], validated=True,
                                      validation={"errors": ["No observation"]})
    assert not result["validated"] and not state.goal_execution_complete()
    assert state.next_executable_goal()["goal_id"] == "scan"
    assert state.dependency_outputs(jobs()[1]) == {}
    assert state.pending_evidence_escalation["failures"] == ["No observation"]


@pytest.mark.parametrize("broken", [
    [{"id": "x", "depends_on": ["x"]}], [{"id": "x"}, {"id": "x"}],
    [{"id": "x", "depends_on": ["missing"]}],
])
def test_bad_revision_never_displaces_last_good_graph(broken):
    state = completed()
    with pytest.raises(ValueError):
        state.set_goal_graph(broken)
    assert state.goal_execution_complete() and state.goal_graph == jobs()


def test_restore_requires_matching_validated_outputs():
    raw = completed().to_dict()
    raw["completed_goal_ids"].append("stale")
    del raw["goal_outputs"]["scan"]
    restored = AdaptiveExecutionState.from_dict(raw)
    assert not restored.goal_execution_complete()
    assert restored.completed_goal_set() == {"unrelated"}


@pytest.mark.parametrize("host", ["unreal", "blender", "maya", "tech_connector", "houdini", "unity", "substance"])
def test_nested_delta_keeps_target_contract_and_comparison(host):
    action = {"id": "edit", "type": "execute_dcc", "depends_on": ["read"],
              "args": {"host": host, "operation": "adjust",
                       "params": {"target": "retained", "settings": {"gain": 1, "offset": 8}}},
              "expected_outcomes": [{"path": "level", "equals": 1}]}
    revised = merge_repair(action, {"args": {"params": {"settings": {"gain": 2}}}})
    assert revised["args"]["params"] == {"target": "retained", "settings": {"gain": 2, "offset": 8}}
    assert action["args"]["params"]["settings"]["gain"] == 1
    for patch in ({"action": {"expected_outcomes": []}}, {"args": {"host": "other"}},
                  {"action": {"depends_on": []}}, {"args": {"params": {"from_action": "unknown"}}},
                  {"args": {"params": {"target": "another"}}}):
        with pytest.raises(ValueError):
            merge_repair(action, patch)


def test_repair_preserves_source_field_and_consumer_slot_even_for_shared_producer():
    first = {"from_action": "read", "result_path": "first"}
    second = {"from_action": "read", "result_path": "second"}
    original = {"id": "link", "args": {"ports": [first, second]}}
    for ports in ([second, first], [first], [first, first]):
        with pytest.raises(ValueError, match="dependency"):
            merge_repair(original, {"args": {"ports": ports}})
    assert merge_repair(original, {"args": {"gain": 2}})["args"]["ports"] == [first, second]


def test_boolean_and_number_are_distinct_in_prior_results():
    state = completed()
    state.commit_goal_result({"report": "Report results for scan", "value": 1}, goal=jobs()[0], validated=True)
    assert state.completed_goal_set() == {"scan", "unrelated"}
    for job in jobs()[1:3]:
        state.commit_goal_result({"report": "Report results for " + job["goal_id"], "value": 2}, goal=job, validated=True)
    assert state.goal_execution_complete()
    state.commit_goal_result({"report": "Report results for scan", "value": True}, goal=jobs()[0], validated=True)
    assert state.completed_goal_set() == {"scan", "unrelated"}


@pytest.mark.parametrize("receipt", [None, False, {}, "done", {"ok":True, "status":"outcome_unknown"}])
def test_uncertain_mutation_cannot_succeed_or_repeat(receipt):
    calls = []
    registry = ActionHandlerRegistry()
    registry.register(ActionHandler("example", "test", mutability="mutation",
        execute_fn=lambda *args: calls.append(1) or receipt,
        repair_fn=lambda *args: pytest.fail("Cannot replay an uncertain write")))
    result = ActionExecutionEngine(registry).execute_action(
        {"id":"x","type":"example","args":{}}, ExecutionContext(approved=True))
    assert not result["ok"] and result["raw_result"]["requires_reconciliation"] and calls == [1]


def test_handler_cannot_rewrite_the_expected_observation():
    def execute(action, ctx):
        action["expected_outcomes"][0]["equals"] = 5
        return {"ok":True, "value":5}
    registry = ActionHandlerRegistry()
    registry.register(ActionHandler("inspect", "test", execute_fn=execute))
    result = ActionExecutionEngine(registry).execute_action(
        {"id":"x","type":"inspect","args":{},"max_retries":0,
         "expected_outcomes":[{"path":"value","equals":4}]}, ExecutionContext())
    assert not result["ok"] and result["expected_outcomes"][0]["equals"] == 4


def test_repair_cannot_replace_the_resolved_target_in_execution():
    calls = []
    def execute(action, ctx):
        calls.append(action["args"]["entries"])
        return {"ok":False,"error":"Wrong value","failure_category":"outcome_failure"}
    registry = ActionHandlerRegistry()
    registry.register(ActionHandler("example", "test", execute_fn=execute,
        repair_fn=lambda *args: {"ok":True, "args":{"entries":[{"clip":2}]}}))
    report = ActionExecutionEngine(registry).execute_action(
        {"id":"x","type":"example","args":{"entries":[{"clip":{"from_action":"a","result_path":"id"}}]}},
        ExecutionContext(approved=True), previous_results={"a":{"id":1}})
    assert calls == [[{"clip":1}]] and "resolved dependency" in report["unresolved_blocker"]


def test_handler_cannot_mutate_a_failed_request_and_replay_it():
    calls = []
    registry = ActionHandlerRegistry()
    def execute(action, context):
        calls.append(copy.deepcopy(action["args"]))
        action["args"]["value"] = 2
        return {"ok": False, "failure_category": "outcome_failure", "error": "Wrong value"}
    registry.register(ActionHandler("example", "test", mutability="dcc_mutation", execute_fn=execute,
                                    repair_fn=lambda *args: {"ok": True, "summary": "same thing"}))
    report = ActionExecutionEngine(registry).execute_action(
        {"id": "x", "type": "example", "args": {"value": 1}}, ExecutionContext(approved=True))
    assert report["ok"] is False and calls == [{"value": 1}]
    assert "repeated" in report["unresolved_blocker"]


@pytest.mark.parametrize("kind,prefix", [("query_dcc", "planned"), ("mcp_read_tool", "mcp")])
def test_direct_data_edges_survive_serial_dispatch(kind, prefix):
    first, second = f"{prefix}_1", f"{prefix}_2"
    rows = canonical_call_dependencies([{"action_type": kind}, {"action_type": kind},
        {"action_type": kind, "expected_outcomes": [{"equals": {"from_action": first, "result_path": "value"}}]}])
    assert rows[2]["depends_on"] == [second, first]


def test_failed_branch_does_not_erase_observations_and_success_is_not_proof():
    graph = {"planning_review": {"coverage": [{"clause_id": "r", "call_ids": ["a", "b"]}]},
             "actions": [{"id": "a", "type": "execute_dcc"},
                         {"id": "b", "type": "query_dcc", "depends_on": ["a"],
                          "args": {"host": "blender", "operation": "read"},
                          "expected_outcomes": [{"path": "value", "equals": 4}]},
                         {"id": "c", "type": "execute_dcc"},
                         {"id": "d", "type": "execute_dcc", "depends_on": ["c"]}]}
    receipt = {"type": "outcome", "validation_origin": "controller", "passed": True,
               "observed": 4, "expected": {"path": "value", "equals": 4}}
    results = {"a": {"ok": True}, "b": {"ok": True, "action_id": "b", "action_type": "query_dcc",
               "raw_result": {"ok": True, "host": "blender", "operation": "read", "status": "completed", "value": 4},
               "validation_results": [receipt]}, "c": {"raw_result": {"requires_reconciliation": True}}}
    statuses = {k: {"status": v} for k, v in zip("abcd", ("completed", "completed", "failed", "skipped"))}
    progress = execution_progress(graph, results, statuses)
    assert progress["requirements"]["r"]["observations"] == ["b"]
    assert progress["steps"]["c"]["next_action"] == "reconcile_before_retry"
    assert progress["steps"]["d"]["state"] == "waiting"
    receipt["validation_origin"] = "host"
    assert execution_progress(graph, results, statuses)["requirements"]["r"]["state"] == "unverified"


def test_resume_matches_exact_request_and_bound_scope(tmp_path):
    from tech_connector.services.adaptive.checkpoint_store import AdaptiveExecutionCheckpointStore

    state = completed()
    state.active_file = "fx.py"
    state.host = "unreal"
    route = {"goal_graph": jobs(), "provider": "local", "host": "unreal",
             "execution_context": {"planning_result": {"dcc_session_ports": {"unreal": 1234}}}}
    state.artifacts["route_decision"] = route
    store = AdaptiveExecutionCheckpointStore(tmp_path)
    store.save(state)
    for prompt, file, decision in [
        ("report results.", "fx.py", route),
        ("Report  results.", "fx.py", route),
        ("Report results.", "other.py", route),
        ("Report results.", "fx.py", dict(route, host="blender")),
        ("Report results.", "fx.py", dict(route, execution_context={})),
    ]:
        assert store.find_resumable(prompt, decision=decision, active_file=file) is None
    new = dict(route, provider="another", goal_graph=jobs())
    new["goal_graph"][0]["args"]["layer"] = "embers"
    restored, _ = store.find_resumable("Report results.", decision=new, active_file="fx.py")
    assert restored.completed_goal_ids == ["unrelated"]


def test_changed_observation_cannot_reuse_an_older_controller_check():
    from tech_connector.services.execution_progress import checked_result
    expected = {"path": "result.value", "equals": 3}
    reader = {"host": "blender", "operation": "scene.snapshot"}
    action = {"id": "measure", "type": "query_dcc", "args": reader, "expected_outcomes": [expected]}
    receipt = {"ok": True, "action_id": "measure", "action_type": "query_dcc",
               "validation_results": [{"type": "outcome", "validation_origin": "controller",
                                       "passed": True, "expected": expected, "observed": 3}],
               "raw_result": {"ok": True, "result": {"value": 3}}}
    assert not checked_result(action, {"measure": receipt})
    receipt["raw_result"].update(reader, status="completed")
    assert checked_result(action, {"measure": receipt})
    receipt["raw_result"]["result"]["value"] = 4
    assert not checked_result(action, {"measure": receipt})


def test_verifier_preserves_isolated_helper_frames_and_exception_lines():
    source = """def peak(groups: list) -> int:
    def count(values):
        unique = set()
        for value in values:
            if value < 0:
                raise ValueError('negative')
            unique.add(value)
        return len(unique)
    return count(groups[0]) + count(groups[1])
"""
    calls = ["peak([[2, 2], [2]])", "peak([[3], [-1]])"]
    assert invalid_example_positions(source, "peak", calls + ["peak({})", calls[0]]) == [2, 3]
    rows = observe_literal_calls(source, "peak", calls)
    assert [r.observed for r in rows] == ["2", "ValueError"]
