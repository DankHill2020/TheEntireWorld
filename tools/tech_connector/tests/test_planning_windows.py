"""Exercise proposed calls and authority boundaries without a host or a model."""
import json
from types import SimpleNamespace

import pytest
from jsonschema.exceptions import ValidationError
from tech_connector.services.prompt.planning_window_service import can_window, propose_windows, request_focuses


def test_initial_multi_stage_request_is_partitioned_without_a_failed_attempt():
    wire = {"raw_prompt": "Create the set. Attach lights. Animate the camera. Bake the keys. Verify the render.",
            "tools": [{"id": "a", "operation": "example"}]}
    codec = SimpleNamespace(property_focused=False, registered_focused=False, composition_focused=False,
                            required_calls={}, total_call_limit=9, schema={"properties":{"calls":{"type":"array"}}})
    assert can_window(codec, wire)
    assert not can_window(codec, {**wire, "raw_prompt": "Create one cube. Verify the transform."})
    assert not can_window(codec, {**wire, "required_build_actions": ["coupled"]})
    # A text outline has no bindings to protect, unlike an existing graph.
    feedback = {"repair_strategy": "bind_reviewed_outcomes",
                "proposed_actions_and_checks": [["create a set", "reopen it"]]}
    rebind = {**wire, "verification_failure": feedback}
    assert can_window(codec, rebind)
    assert not can_window(codec, {**rebind, "previous_plan": {"function_calls": [{"call_id": "planned_1"}]}})
    assert not can_window(codec, {**rebind, "required_build_actions": ["coupled"]})
    assert not can_window(codec, {**rebind, "verification_failure": {"repair_strategy": "repair_arguments"}})


@pytest.mark.parametrize("interruption", ["length", "timeout"])
def test_review_subdivision_preserves_completed_groups_and_negative_findings(interruption):
    from tech_connector.services.llama_cpp_service import LocalReplyError
    from tech_connector.services.prompt.prompt_plan_verification_service import _windowed_review
    clauses = {f"c{i}": f"condition {i}" for i in range(6)}
    packet = {"request": "Full request with its constraints.", "request_clauses": clauses,
              "candidate_plan": {"review_steps": {"step_1": "Compare snapshots."}}}
    seen = []

    def answer(system, user):
        current = json.loads(user)
        assert current["request"] == packet["request"]
        assert current["candidate_plan"] == packet["candidate_plan"]
        group = list(current["request_clauses"])
        seen.append(group)
        if group == ["c3", "c4", "c5"]:
            raise (LocalReplyError("incomplete answer") if interruption == "length" else TimeoutError())
        return json.dumps({"clause_coverage":{
            key: ({"status": "missing", "evidence": "No readback.", "step_ids": []} if key == "c1"
                  else {"status":"covered", "evidence":"Compare snapshots.", "step_ids":["step_1"]})
            for key in group}})

    response, trace = _windowed_review(answer, answer, "", packet, (), ("step_1",), group_size=3)
    assert seen == [["c0", "c1", "c2"], ["c3", "c4", "c5"], ["c3", "c4"], ["c5"]]
    results = json.loads(response)["clause_coverage"]
    assert results["c1"]["status"] == "missing"
    assert list(results) == list(clauses)
    assert "interrupted" in trace[1]


def test_invalid_provider_does_not_start_a_tree_of_retries():
    from tech_connector.services.prompt.planning_window_service import collect_parts
    attempts = []
    def offline(ids, retry):
        raise RuntimeError("worker alias mismatch")
    with pytest.raises(RuntimeError, match="alias"):
        collect_parts(["a","b","c"], offline, group_size=3, trace=attempts)
    assert len(attempts) == 1


def test_width_is_a_hint_and_qualifiers_stay_with_their_rule():
    from tech_connector.services.prompt.planning_window_service import collect_parts
    ids = ["c1", "c2", "c3_1", "c3_2", "c4", "c5"]
    trace = []
    assert list(collect_parts(ids, lambda keys, _: dict.fromkeys(keys, True), group_size=3,
                              trace=trace)) == ids
    assert [part["ids"] for part in trace] == [ids[:4], ids[4:]]


def test_expired_parent_request_cannot_start_another_group():
    from tech_connector.services.prompt.planning_window_service import collect_parts
    def expired(*args):
        raise TimeoutError("Planning deadline reached")
    trace = []
    with pytest.raises(TimeoutError, match="deadline"):
        collect_parts(["c1", "c2", "c3"], expired, group_size=3, trace=trace)
    assert len(trace) == 1


def run_windows(responses, trace, packets, *, maximum=4096, query=False, pending=None, revision=7, op="example",
                directory=None, source_context=(), safe_read=False, previous=None, allow_repair=False,
                preflight=None):
    wire = {
        "host": "unreal", "raw_prompt": "Create a marker. Set its size. Do not move the selection.",
        "execution_scope": {"selection": ["original"]},
        "context_candidates": [{"kind": "observed", "value": {"revision": revision}}],
        "tools": [{"id": "a", "operation": op}],
    }
    if directory is not None:
        wire["tool_directory"] = directory
    if previous is not None:
        wire["previous_plan"] = previous
    codec = SimpleNamespace(
        property_focused=False, registered_focused=False, composition_focused=False, required_calls={},
        total_call_limit=3,
        bindings={"a": {"action_type": "query_dcc" if query else "execute_dcc",
                        "fixed_arguments": {"host": "unreal", "operation": op}}},
        schema={"type": "object", "required": ["calls"], "$defs": {"operation": {"const": "a"}},
                "properties": {"calls": {"type": "array", "items": {
                    "type": "object", "required": ["op", "args"],
                    "properties": {"op": {"$ref": "#/$defs/operation"}, "args": {"type": "object"}}}}}})
    if pending is not None:
        codec.schema["properties"]["needs"] = {"type": "array", "minItems": 1}
    if safe_read:
        wire["tools"][0].update(read_only=True, context_read_safe=True)
    def generate(system, encoded, schema, tokens):
        packet = json.loads(encoded)
        assert packet["raw_prompt"] == wire["raw_prompt"]
        assert packet["execution_scope"] == wire["execution_scope"]
        assert packet["context_candidates"] == wire["context_candidates"]
        packets.append(packet)
        reply = responses.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply
    return propose_windows(codec, wire, maximum=maximum, predict=512, generate=generate, trace=trace,
                           repair_window=generate if allow_repair else None, preflight=preflight,
                           pending=pending, source_context=source_context)


def test_progress_decision_is_private_to_call_batches():
    from jsonschema import Draft202012Validator
    from tech_connector.services.prompt.planning_window_service import window_decoder_schema
    schema = {"type":"object", "required":["calls"], "additionalProperties": False,
              "properties":{"calls":{"type":"array", "items":{"type":"object"}},
                            "needs":{"type":"array"}, "blocker":{"type":"string"}}}
    check = Draft202012Validator(window_decoder_schema(schema)).is_valid
    assert "focus_state" not in schema["properties"]
    assert check({"calls":[{}], "focus_state":"complete"})
    assert not check({"calls":[{}], "focus_state":"continue"})
    assert check({"calls":[{}], "focus_state":{"remaining":"still needs a reader"}})
    assert not check({"calls":[{}], "focus_state":{"remaining":""}})
    assert not check({"calls":[{}]})
    assert check({"calls":[], "needs":[{}]})
    assert not check({"calls":[], "needs":[{}], "focus_state":"continue"})


def test_truncated_repair_preserves_valid_prefix_and_rejects_unfinished_calls():
    from tech_connector.services.local_decoder_service import LocalTruncatedReplyError
    trace, packets = [], []
    first, second, last = [{"op":"a","args":{"step":i}} for i in range(3)]
    responses = [{"calls":[first]}, {"calls":[first]}, LocalTruncatedReplyError("cut"),
                 {"calls":[second],"focus_state":{"remaining":"check the change"}},
                 {"calls":[last],"focus_state":"complete"}]
    assert run_windows(responses, trace, packets, allow_repair=True) == {"calls":[first,second,last]}
    assert packets[3]["window_feedback"] == packets[2]["window_feedback"]
    assert packets[3]["earlier_proposals"] == packets[1]["earlier_proposals"]
    assert trace[1]["split_after_truncation"]
    with pytest.raises(ValueError, match="declare progress"):
        run_windows([LocalTruncatedReplyError("cut"), {"calls":[first]}], [], [], allow_repair=True)


def test_partial_focus_keeps_its_own_work_ahead_of_the_next_part():
    trace, packets = [], []
    calls = [{"op":"a", "args":{"stage":n}} for n in range(3)]
    responses = [{"calls":[call], "focus_state": "continue" if i == 0 else "complete"}
                 for i,call in enumerate(calls)]
    assert run_windows(responses, trace, packets) == {"calls":calls}
    assert [packet["focus"]["number"] for packet in packets] == [1,1,2]
    assert packets[0]["agenda"]["2"] == packets[2]["focus"]["task"]
    assert packets[1]["focus"]["continue_after"] == 1
    assert packets[1]["earlier_proposals"][0]["args"] == calls[0]["args"]
    assert trace[0]["status"] == "continuing"


def test_only_the_active_focus_receives_its_unfinished_work():
    packets = []
    calls = [{"op":"a", "args":{"stage":n}} for n in range(3)]
    responses = [{"calls":[calls[0]], "focus_state":{"remaining":"audit the result"}},
                 {"calls":[calls[1]], "focus_state":"complete"},
                 {"calls":[calls[2]], "focus_state":"complete"}]
    assert run_windows(responses, [], packets) == {"calls":calls}
    assert [p["focus"].get("proposed_gap") for p in packets] == [None, "audit the result", None]


def test_schema_retry_keeps_previous_work_and_corrects_only_current_focus():
    from tech_connector.services.local_decoder_service import LocalReplyError
    def generate(system, encoded, schema, tokens):
        focus = json.loads(encoded)["focus"]
        if focus["number"] == 2 and "window_feedback" not in json.loads(encoded):
            raise LocalReplyError("Invalid operand type")
        return {"calls":[{"op":"a","args":{"i":focus["number"]}}]}
    from types import SimpleNamespace
    codec = SimpleNamespace(required_calls={}, property_focused=False, registered_focused=False,
        composition_focused=False, total_call_limit=4,
        bindings={"a":{"fixed_arguments":{}, "action_type":"query_dcc", "label":"a"}},
        schema={"type":"object","properties":{"calls":{"type":"array","items":{"type":"object"}}}})
    trace = []
    plan = propose_windows(codec, {"raw_prompt":"Inspect the collection. Then inspect the report.",
                           "tools":[{"id":"a","operation":"inspect"}]}, maximum=8192, predict=512,
                           generate=generate, repair_window=generate, trace=trace)
    assert [c["args"]["i"] for c in plan["calls"]] == [1,2]
    assert trace[-1]["rejected_schema"] == "Invalid operand type"


def test_unfinished_cannot_be_rubber_stamped_or_spin_on_identical_reads():
    partial = {"calls":[{"op":"a", "args":{}}], "focus_state":"continue"}
    with pytest.raises(ValidationError):
        run_windows([partial, {"covered_by":[1]}], [], [])
    with pytest.raises(ValueError, match="Repeated observation"):
        run_windows([partial, partial], [], [], query=True)
    with pytest.raises(ValueError, match="explicitly declare progress"):
        run_windows([partial, {"calls":[{"op":"a", "args":{"next":True}}]}], [], [])
    with pytest.raises(ValueError, match="Unfinished part"):
        run_windows([{"calls":[{"op":"a", "args":{"i":i}}], "focus_state":"continue"}
                     for i in range(3)], [], [])


def test_later_focus_sees_prior_observation_contract_without_claiming_a_result():
    packets = []
    query = {"op":"a", "args":{}, "expected_outcomes":[{"path":"result.size", "measure":"number"}],
             "check_ids":["size"]}
    run_windows([{"calls":[query]}, {"covered_by":[1]}], [], packets, query=True)
    prior, = packets[1]["earlier_proposals"]
    assert prior["action_type"] == "query_dcc" and prior["check_ids"] == ["size"]
    assert prior["expected_outcomes"] == query["expected_outcomes"] and "result" not in prior


def test_invalid_batch_is_replanned_once_without_replaying_or_keeping_partial_edits():
    packets, trace = [], []
    a,b,c = [{"op":"a", "args":{"v":i}} for i in range(3)]
    result = run_windows([{"calls":[a]}, {"calls":[b, a]}, {"calls":[c]}],
                         trace, packets, allow_repair=True)
    assert result == {"calls":[a,c]}
    assert packets[1]["earlier_proposals"] == packets[2]["earlier_proposals"]
    assert packets[1]["focus"] == packets[2]["focus"]
    assert packets[2]["window_feedback"]["repeated_edit"] == 1
    assert trace[-1]["repeated_edit"] == 1
    with pytest.raises(ValueError, match="Repeated invocation"):
        run_windows([{"calls":[a]}] * 3, [], [], allow_repair=True)


def test_discovery_after_partial_work_retains_only_finished_prefix():
    a,b,c = [{"op":"a", "args":{"v":i}} for i in range(3)]
    pending = {}
    lookup = {"calls":[], "needs":[{"kind":"dcc_api_resolution","target":"contract"}]}
    assert run_windows([{"calls":[a]}, {"calls":[b], "focus_state":"continue"}, lookup],
                       [], [], pending=pending) == lookup
    packets = []
    assert run_windows([{"calls":[c]}], [], packets, pending=pending) == {"calls":[a,c]}
    assert packets[0]["focus"]["number"] == 2


def test_impossible_dependency_stops_before_generating_a_downstream_window():
    packets, trace = [], []
    first = {"op": "a", "args": {"entries": [{"id": {"from_action":"planned_2", "result_path":"id"}}]}}
    with pytest.raises(ValueError, match="earlier proposal"):
        run_windows([{"calls":[first]}], trace, packets)
    assert len(packets) == 1 and trace[-1]["status"] == "rejected"


def test_retry_choices_come_only_from_selected_producer():
    from tech_connector.services.prompt.planning_window_service import _ground_identity_repair
    rule = {"parameter":"source", "payload":"change", "unique_collections":{"channels":"key"},
            "update_collections":{"channels":"adjustments"}}
    binding = {"mix":{"generated_input":rule}}
    row = {"key":{"type":"string"}}
    args = {"source":{}, "change":{"properties":{"adjustments":{"items":{"properties":row}}}}}
    field = {"items":{"oneOf":[{"properties":{"op":{"const":"mix"}, "args":{"properties":args}}}]}}
    target = {"from_action":"planned_1","result_path":"stream"}
    batch = [{"op":"mix","args":{"source":target}}]
    state = {"planned_1":{"channels":[{"key":"bass"}]}, "planned_2":{"channels":[{"key":"treble"}]}}
    assert not _ground_identity_repair(field, batch * 2, binding, state)
    assert not _ground_identity_repair(field, batch, binding, {})
    assert row["key"] == {"type":"string"}
    assert _ground_identity_repair(field, batch, binding, state) == {"adjustments.key":["bass"]}
    assert row["key"]["enum"] == ["bass"]
    assert args["source"]["properties"]["from_action"]["const"] == "planned_1"


def test_repair_forward_reference_keeps_producer_and_commits_only_corrected_batch():
    packets, trace = [], []
    first = {"op":"a", "args":{"name":"source"}}
    def linked(index):
        return {"op":"a", "args":{"inputs":[{"from_action":f"planned_{index}", "result_path":"asset"}]}}
    calls = run_windows([{"calls":[first]}, {"calls":[linked(1), linked(3)]},
                         {"calls":[linked(1), linked(2)]}], trace, packets, allow_repair=True)
    assert calls["calls"] == [first, linked(1), linked(2)]
    assert packets[2]["earlier_proposals"] == packets[1]["earlier_proposals"]
    assert "planned_3" in packets[2]["window_feedback"]["invalid_references"][0]
    assert packets[2]["rejected_calls"] == [linked(1), linked(3)]
    assert trace[-1]["rejected_links"] == 1


def test_new_diagnosis_repairs_only_current_part_without_resetting_earlier_work():
    first = {"op":"a","args":{"subject":"source"}}
    invalid = {"op":"a","args":{"input":{"from_action":"planned_5","result_path":"path"}}}
    last = {"op":"a","args":{"input":{"from_action":"planned_1","result_path":"path"}}}
    packets, trace = [], []
    result = run_windows([{"calls":[c]} for c in (first,first,invalid,last)], trace, packets, allow_repair=True)
    assert result["calls"] == [first,last]
    assert trace[-1]["repair_causes"] == ["repeated_edit","dependency"]
    assert all(packet["earlier_proposals"] == packets[1]["earlier_proposals"] for packet in packets[2:])
    with pytest.raises(ValueError, match="Repeated invocation"):
        run_windows([{"calls":[c]} for c in (first,first,invalid,first)], [], [], allow_repair=True)


def test_discovery_resumes_only_an_unchanged_unexecuted_typed_draft():
    first = {"op": "a", "args": {"v": "draft"}}
    second = {"op": "a", "args": {"v": "continued"}}
    read = {"calls": [], "needs": [{"kind":"dcc_api_resolution", "target":"look up a contract"}]}
    for changes in ({}, {"revision": 8}, {"op":"other"}, {"op":"script.run"}, {"query":True}):
        pending, trace, packets = {}, [], []
        partial = run_windows([{"calls":[first]}, read], trace, packets, pending=pending)
        assert partial == read and not partial["calls"]
        responses = [{"calls":[second]}]
        if changes:
            responses.insert(0, {"calls":[first]})
        full = run_windows(responses, trace, packets, pending=pending, **changes)
        assert full == {"calls":[first, second]} and not pending
        assert len(packets) == (4 if changes else 3)
        assert any(event["status"] == "resumed_draft" for event in trace) is (not changes)
        assert packets[-1]["earlier_proposals"][0]["args"] == first["args"]


def test_resumed_draft_still_blocks_duplicate_edits():
    pending = {}
    edit = {"calls":[{"op":"a", "args":{"create":True}}]}
    read = {"calls":[], "needs":[{"kind":"dcc_api_resolution", "target":"contract"}]}
    run_windows([edit, read], [], [], pending=pending)
    with pytest.raises(ValueError, match="Repeated invocation"):
        run_windows([edit], [], [], pending=pending)
    assert not pending


def test_unknown_native_calls_request_evidence_before_planning_dependents():
    missing = [{"kind":"dcc_native_api_schema", "target":"studio.operation"}]
    packets, trace = [], []
    result = run_windows([{"calls":[{"op":"a", "args":{"code":"studio.operation()"}}]}],
                         trace, packets, preflight=lambda rows: ([], missing), pending={})
    assert result == {"calls":[], "needs":missing}
    assert len(packets) == 1 and trace[0]["pending_contracts"] == 1


def test_bad_api_replans_only_the_offending_part_and_rechecks_the_replacement():
    bad = {"calls":[{"op":"a", "args":{"code":"wrong()"}}]}
    good = {"calls":[{"op":"a", "args":{"code":"right()"}}]}
    def verify(rows):
        return (["unbound method"] if rows == bad["calls"] else []), []
    packets = []
    result = run_windows([bad, good, {"covered_by":[1]}], [], packets, preflight=verify, allow_repair=True)
    assert result == good
    assert packets[1]["window_feedback"]["unverified_apis"] == ["unbound method"]
    assert packets[2]["earlier_proposals"][0]["args"] == {"code":"right()"}
    with pytest.raises(ValueError, match="unbound method"):
        run_windows([bad,bad], [], [], preflight=verify, allow_repair=True)


@pytest.mark.parametrize("host,path", [("unreal","unreal.load_asset"), ("blender","bpy.ops.mesh.primitive_cube_add")])
def test_before_and_after_session_bound_schema_lookup(host, path):
    from tech_connector.services.prompt.prompt_execution_context_service import _window_script_preflight
    binding = {"action_type":"execute_dcc", "fixed_arguments":{"host":host, "operation":"script.run"}}
    codec = SimpleNamespace(bindings={"k":binding})
    batch = [{"op":"k","args":{"code":"import " + path.split(".")[0] + "\n" + path + "()"}}]
    candidates = [{"source":"live_dcc_development_context","value":{"host":host,"session_port":1200}}]
    assert _window_script_preflight(codec, batch, candidates) == (
        [], [{"kind":"dcc_native_api_schema","target":path}])
    candidates.append({"kind":"dcc_native_api_schema","source":"live_native_api",
        "metadata":{"host":host, "session_port":1200, "path":path}, "value":{"ok":False}})
    errors, needs = _window_script_preflight(codec, batch, candidates)
    assert not needs and path in errors[0]
    candidates[-1]["value"] = {"ok":True, "native_api":{"callable":True}}
    assert _window_script_preflight(codec, batch, candidates) == ([], [])
    candidates[-1]["metadata"]["session_port"] = 5678
    errors, needs = _window_script_preflight(codec, batch, candidates)
    assert errors and "session" in errors[0] and not needs
    assert _window_script_preflight(codec, batch, candidates, ports={host:1200}) == (
        [], [{"kind":"dcc_native_api_schema","target":path}])
    assert _window_script_preflight(codec, batch, [], ports={host:1200}) == (
        [], [{"kind":"dcc_native_api_schema","target":path}])


def test_compound_work_has_room_for_dependencies_without_function_names():
    from tech_connector.services.dcc_compact_planning_service import mcp_canonical_schema
    from tech_connector.services.tool_retrieval_service import planning_call_limit
    text = "Create a scene. Animate the targets. Check for discontinuities."
    assert planning_call_limit([], request=text) == 64
    context = {"selected_server":"studio", "tools":[
        {"name":"motion.sample", "read_only":True,"input_schema":{"type":"object"}}]}
    assert mcp_canonical_schema(context, request=text)["properties"]["function_calls"]["maxItems"] == 64


@pytest.mark.parametrize("changed", [False, True])
def test_scheduled_safe_reads_survive_only_catalog_changes(changed):
    pending, trace, packets = {}, [], []
    query = {"op": "a", "args": {"v": "inspect"}}
    later = {"op": "a", "args": {"v": "verify"}}
    lookup = {"calls": [], "needs": [{"kind": "dcc_api_resolution", "target": "inspection"}]}
    options = dict(query=True, safe_read=True, pending=pending, source_context=[{"scene_revision": 8}])
    run_windows([{"calls": [query]}, lookup], trace, packets, **options)
    assert trace[-1]["draft_parts"] == 1
    responses = [{"calls": [later]}]
    if changed:
        options["source_context"] = [{"scene_revision": 9}]
        responses.insert(0, {"calls": [query]})
    plan = run_windows(responses, trace, packets, directory={"families": ["more"]}, **options)
    assert plan == {"calls": [query, later]} and not pending
    assert len(packets) == (4 if changed else 3)
    assert trace[2]["status"] == ("discarded_draft" if changed else "resumed_draft")
    if changed:
        assert trace[2]["reason"] == "changed_context"


def test_unsafe_query_is_never_saved_as_a_draft():
    pending, trace = {}, []
    lookup = {"calls": [], "needs": [{"kind": "dcc_api_resolution", "target": "inspection"}]}
    run_windows([{"calls": [{"op": "a", "args": {}}]}, lookup], trace, [], query=True, pending=pending)
    assert not pending and trace[-1]["draft_excluded"] == "repair_or_ineligible_binding"


@pytest.mark.parametrize("prior_target", ["original", "other", None])
def test_catalog_expansion_pins_prerequisite_proposal_without_replaying_it(prior_target):
    pending, trace, packets = {}, [], []
    def previous(target):
        return {"function_calls": [{"call_id": "planned_1", "arguments": {"target": target}}]}
    lookup = {"calls": [], "needs": [{"kind": "dcc_api_resolution", "target": "additional"}]}
    first = {"op": "a", "args": {"v": "fresh"}}
    last = {"op": "a", "args": {"v": "last"}}
    run_windows([{"calls": [first]}, lookup], trace, packets, pending=pending, previous=previous("original"))
    assert trace[-1]["draft_parts"] == 1
    responses = [{"calls": [last]}]
    if prior_target != "original":
        responses.insert(0, {"calls": [first]})
    plan = run_windows(responses, trace, packets, pending=pending,
                       previous=previous(prior_target) if prior_target else None, directory={"families": ["more"]})
    assert plan == {"calls": [first, last]} and not pending
    assert len(packets) == (3 if prior_target == "original" else 4)
    assert trace[2]["status"] == ("resumed_draft" if prior_target == "original" else "discarded_draft")


def test_draft_compares_original_contracts_when_tool_documentation_is_refactored():
    from tech_connector.services.prompt.planning_window_service import _draft_key
    from tech_connector.services.dcc_compact_planning_service import _share_argument_schemas
    schema = {"type": "string", "description": "A shared argument. " * 32}
    tool = {"id": "a", "operation": "example", "argument_contract": {"value": schema}}
    original = {"host": "blender", "tools": [tool]}
    codec = SimpleNamespace(packet=original, bindings={"a": {"action_type": "execute_dcc",
        "fixed_arguments": {"host": "blender", "operation": "example"}}})
    args = ([{"op": "a", "args": {"value": "blue"}}], ["first", "second"])
    saved = _draft_key(codec, original, *args)
    expanded = dict(original, tools=[tool, dict(tool, id="b", operation="another")])
    codec.packet = expanded
    _, compressed = _share_argument_schemas("", expanded)
    assert "$defs" in compressed and saved and saved == _draft_key(codec, compressed, *args)
    codec.packet = dict(expanded, tools=[dict(tool, required_arguments=["value"])])
    assert saved != _draft_key(codec, compressed, *args)


def test_later_parts_still_require_an_exclusive_response():
    from jsonschema import Draft202012Validator
    from tech_connector.services.dcc_compact_planning_service import compact_decoder_schema
    base = {"type":"object", "required":["calls"], "additionalProperties":False, "properties":{
        "calls":{"type":"array", "items":{"$ref":"#/$defs/call"}},
        "needs":{"type":"array", "items":{"type":"object"}},
        "blocker":{"type":"string"}}}
    wrapper = {"$defs":{"call":{"type":"object", "required":["op"]}}, "oneOf":[base, {
        "type":"object", "required":["covered_by"], "additionalProperties":False,
        "properties":{"covered_by":{"type":"array", "items":{"enum":[1]}}}}]}
    check = Draft202012Validator(compact_decoder_schema(wrapper)).is_valid
    edit = [{"op":"a"}]
    lookup = [{"kind":"dcc_api_resolution", "target":"new"}]
    assert check({"calls":edit}) and check({"covered_by":[1]})
    assert check({"calls":[], "needs":lookup}) and check({"calls":[], "blocker":"Missing context"})
    assert not check({"calls":edit, "needs":lookup})
    assert not check({"calls":edit, "blocker":"Missing context"})
    assert not check({"calls":edit, "covered_by":[1]})
    assert not check({"calls":[{}]}) and not check({"covered_by":[2]})


def test_mixed_catalog_request_discards_only_the_incomplete_window():
    pending, trace, packets = {}, [], []
    prior = {"op":"a", "args":{"v":"first"}}
    partial = {"op":"a", "args":{"v":"incomplete"}}
    revised = {"op":"a", "args":{"v":"second"}}
    needs = [{"kind":"dcc_api_resolution", "target":"new"}]
    result = run_windows([{"calls":[prior]}, {"calls":[partial], "needs":needs}],
                         trace, packets, pending=pending, directory={"families":["new"]})
    assert result == {"calls":[], "needs":needs}
    assert trace[-1]["discarded_partial_calls"] == 1 and "incomplete" not in str(pending)
    result = run_windows([{"calls":[revised]}], trace, packets, pending=pending,
                         directory={"families":["other"]})
    assert result == {"calls":[prior, revised]}
    assert len(packets) == 3 and not pending
    with pytest.raises(ValueError, match="partial actions"):
        run_windows([{"calls":[prior]}, {"calls":[partial], "needs":[{"kind":"dcc_registered_inspection"}]}],
                    [], [], pending={})


def test_context_and_bindings_survive_without_duplicating_an_action():
    trace, packets = [], []
    call = {"op": "a", "args": {"scale": 8}}
    result = run_windows([{"calls": [call]}, {"covered_by": [1]}], trace, packets)
    assert result == {"calls": [call]}
    assert packets[1]["earlier_proposals"][0]["args"] == call["args"]
    assert packets[1]["earlier_proposals"][0]["host"] == "unreal"
    assert trace[-1]["status"] == "reuse"
    assert len(request_focuses("In a scene, create a marker with width, height and length.")) == 1


def test_long_freeform_request_uses_the_executable_plan_capacity():
    codec = SimpleNamespace(property_focused=False, registered_focused=False,
        composition_focused=False, required_calls={}, total_call_limit=64,
        schema={"properties":{"calls":{"type":"array", "maxItems":48}}})
    wire = {"raw_prompt":" ".join(f"Create layer named L{i}." for i in range(35)),
            "tools":[{"operation":"make.layer"}]}
    assert len(request_focuses(wire["raw_prompt"])) == 35
    assert can_window(codec, wire, output_tokens=512)
    codec.schema["properties"]["calls"]["maxItems"] = 32
    assert not can_window(codec, wire, output_tokens=512)


@pytest.mark.parametrize("read_kind,write_kind", [
    ("query_dcc","execute_dcc"), ("mcp_read_tool","mcp_call_tool")])
def test_window_batches_reuse_context_but_keep_before_and_after_observations(monkeypatch, read_kind, write_kind):
    from tech_connector.services import dcc_compact_planning_service as compact
    original = compact.project_discovery_evidence
    projections = []

    def project(packet):
        projections.append(packet)
        return original(packet)

    monkeypatch.setattr(compact, "project_discovery_evidence", project)
    prompt = "Inspect the scene. Create a curve. Attach a driver. Verify the scene. Bake the keys. Verify the scene."
    focuses = request_focuses(prompt)
    assert len(focuses) == 6
    tools = [{"id": key, "operation": key, "argument_contract": {"name": {"type": "string"}}}
             for key in ("read", "create", "attach", "bake")]
    evidence = {"scene": [{"id": "observed_" + str(i)} for i in range(80)]}
    wire = {"raw_prompt": prompt, "tools": tools, "context_candidates": [
        {"kind": "observed", "value": evidence, "source": source} for source in ("a", "b")]}
    codec = SimpleNamespace(
        property_focused=False, registered_focused=False, composition_focused=False, required_calls={},
        total_call_limit=6, bindings={t["id"]: {
            "action_type": read_kind if t["id"] == "read" else write_kind,
            "fixed_arguments": ({"host": "blender", "operation": t["operation"]} if read_kind == "query_dcc"
                                else {"server":"studio", "tool":t["operation"]})} for t in tools},
        schema={"type": "object", "required": ["calls"], "properties": {
            "calls": {"type": "array", "items": {"type": "object"}}}})
    read = {"op": "read", "args": {}}
    calls = [read, {"op": "create", "args": {"name": "curve"}},
             {"op": "attach", "args": {"target": {"from_action": "planned_2", "result_path": "id"}}},
             read, {"op": "bake", "args": {}}, read]
    requests, trace = [], []

    def generate(system, encoded, schema, tokens):
        packet = json.loads(encoded)
        start = len(requests) * 2
        assert packet["raw_prompt"] == prompt
        assert packet["focus"]["task"].splitlines() == focuses[start:start+2]
        assert [p["call_id"] for p in packet["earlier_proposals"]] == [
            f"planned_{i+1}" for i in range(start)]
        requests.append(encoded)
        return {"calls": calls[start:start+2]}

    assert propose_windows(codec, wire, maximum=8192, predict=512, generate=generate,
                           trace=trace) == {"calls": calls}
    assert projections == [wire]
    assert trace[0] == {"status": "grouped", "clauses": 6, "windows": 3}
    assert len(requests) == 3
    prefixes = {request.split('"earlier_proposals":', 1)[0] for request in requests}
    assert len(prefixes) == 1 and '"shared_observations"' in prefixes.pop()


def test_repair_and_opaque_contracts_keep_separate_windows():
    from tech_connector.services.prompt.planning_window_service import _group_focuses
    focuses = ["Inspect", "Edit", "Verify", "Bake"]
    wire = {"tools": [{"operation": "author", "argument_contract": {}}]}
    for changes in ({"rejected_response": {"reason": "bad arguments"}},
                    {"verification_failure": {"repair_focus": {"a": "Bake"}}},
                    {"tools": [{"operation": "script.run", "argument_contract": {}}]},
                    {"tools": [{"operation": "author", "argument_contract": {"$ref": "#/unknown"}}]}):
        assert _group_focuses({**wire, **changes}, focuses, 8192) == focuses


def test_refuses_unknown_ids_overflow_and_empty_responses():
    call = {"calls": [{"op": "a", "args": {}}]}
    for bad in ({"covered_by": [2]}, {"calls": [{"op": "unknown", "args": {}}]}, {"calls": []}):
        with pytest.raises(ValidationError):
            run_windows([call, bad], [], [])
    with pytest.raises(ValueError, match="Repeated invocation"):
        run_windows([call, call], [], [])
    with pytest.raises(ValueError, match="Repeated observation"):
        run_windows([call, call], [], [], query=True)
    assert run_windows([call, {"covered_by":[1]}], [], [], query=True) == call
    packets = []
    assert run_windows([], [], packets, maximum=300) is None
    assert not packets


def test_code_scope_and_real_model_tags(monkeypatch):
    from tech_connector.services import ollama_service
    from tech_connector.services.project_edit_agent_part_05 import _requested_public_symbol_names
    from tech_connector.services.project_edit_workflow_part_07 import _manifest_symbol_name
    from tech_connector.services.project_edit_workflow_part_08 import _strong_task_model
    from tech_connector.services.explicit_edit_scope_service import protected_declarations
    assert _requested_public_symbol_names("Add a helper called fold_edges(keys)") == {"fold_edges"}
    assert _manifest_symbol_name({"name": "fold_edges", "kind": "function"}) == "fold_edges"
    assert protected_declarations("Edit merge but leave sort_keys unchanged.", ["merge","sort_keys"]) == {"sort_keys"}
    assert protected_declarations("Keep current data unchanged", ["data"]) == set()
    monkeypatch.setattr(ollama_service, "installed_ollama_models", lambda: ["other:7b"])
    assert _strong_task_model("family:3b") == "family:3b"
    monkeypatch.setattr(ollama_service, "installed_ollama_models", lambda: ["family:7b"])
    assert _strong_task_model("family:3b") == "family:7b"


def test_unreal_inventory_keeps_duplicates_across_folders_and_marks_missing_data():
    from unreal_tools.level import _level_inventory
    world = object()
    ue = SimpleNamespace(LevelStreaming=object, ObjectIterator=lambda _: [])
    actors = [dict(name="Actor" + path, label="Repeated", folder_path=path, components=[],
                   path=path, components_complete=True) for path in ("A","B")]
    report = _level_inventory(ue, world, actors, True)
    assert report["inventory_complete"]
    assert all(f["duplicate_labels"][0]["count"] == 2 for f in report["folders"].values())
    actors[0]["components_complete"] = False
    assert not _level_inventory(ue, world, actors, True)["inventory_complete"]
    assert not _level_inventory(ue, None, actors, True)["streaming_complete"]

def test_repair_reuses_only_exact_contiguous_coverage_and_rechecks_fixed_arguments():
    from tech_connector.services.prompt.planning_window_service import _verified_prefix

    params = {"a": 5}
    args = {"operation": "set_amount", "host": "one", "params": params}
    wire = {"previous_plan": {"function_calls": [
        {"call_id": "planned_1", "action_type": "execute_dcc", "arguments": args}]},
        "verification_failure": {"preserve": {"c1": ["planned_1"]}, "repair_focus": {"c2": "inspect"}}}
    codec = SimpleNamespace(bindings={"x": {"action_type": "execute_dcc", "nested_field": "params",
                            "fixed_arguments": {"operation": "set_amount"}}},
                            expand=lambda response: {"function_calls": [{"arguments": {
                                "operation": "set_amount", "host": "one", "params": {"a": 5}}}]})
    assert _verified_prefix(codec, wire) == ([{"op": "x", "args": {"a": 5}}], ["inspect"])
    params["a"] = 6
    assert _verified_prefix(codec, wire) == ([], [])
    params["a"] = 5
    wire["verification_failure"]["preserve"]["c1"] = ["planned_2"]
    assert _verified_prefix(codec, wire) == ([], [])


def test_repair_reuses_inspection_only_when_checks_roundtrip_exactly():
    from tech_connector.services.prompt.planning_window_service import _verified_prefix
    args = {"host":"studio","operation":"read_mix","params":{"track":"fx"}}
    checks = [{"path":"result.volume","equals":8}]
    read = {"call_id":"planned_1","action_type":"query_dcc","arguments":args,
            "check_ids":["volume"],"expected_outcomes":checks}
    wire = {"previous_plan":{"function_calls":[read]},
            "verification_failure":{"preserve":{"a":["planned_1"]},"repair_focus":{"b":"Export audio"}}}
    binding = {"action_type":"query_dcc","nested_field":"params","fixed_arguments":{"operation":"read_mix"},
               "metadata":["expected_outcomes","check_ids"]}
    codec = SimpleNamespace(bindings={"r":binding},expand=lambda data:{"function_calls":[dict(read)]})
    prefix, focus = _verified_prefix(codec, wire)
    assert focus == ["Export audio"]
    assert prefix == [{"op":"r","args":{"track":"fx"},"check_ids":["volume"],"expected_outcomes":checks}]
    codec.expand = lambda data:{"function_calls":[dict(read,expected_outcomes=[])]}
    assert _verified_prefix(codec, wire) == ([], [])
    codec.expand = lambda data:{"function_calls":[dict(read)]}
    binding["metadata"] = ["check_ids"]
    assert _verified_prefix(codec, wire) == ([], [])


def test_first_fitting_repair_stays_joint_unless_an_exact_prefix_can_be_kept():
    args = {"host": "one", "operation": "adjust", "params": {"amount": 5}}
    codec = SimpleNamespace(
        property_focused=False, registered_focused=False, composition_focused=False, required_calls={},
        total_call_limit=8, schema={"properties": {"calls": {"type": "array"}}},
        bindings={"x": {"action_type": "execute_dcc", "nested_field": "params",
                        "fixed_arguments": {"operation": "adjust"}}},
        expand=lambda response: {"function_calls": [{"arguments": args}]})
    feedback = {"repair_strategy": "rediscover_contracts", "previous_rejection": "",
                "repair_focus": {"c1": "Adjust the amount."}, "preserve": {"c2": ["planned_2"]}}
    wire = {"raw_prompt": "Adjust the amount. Check the result.", "tools": [{"operation": "adjust"}],
            "previous_plan": {"function_calls": [
                {"call_id": "planned_1", "action_type": "execute_dcc", "arguments": args},
                {"call_id": "planned_2", "action_type": "query_dcc", "arguments": {"operation": "read"}}]},
            "verification_failure": feedback}
    # A verified read depends on a disputed write. It cannot stand alone as a prefix.
    assert not can_window(codec, wire)
    assert can_window(codec, wire, oversized=True)
    assert can_window(codec, {**wire, "rejected_response": {"finding": "Invalid argument"}})
    feedback["previous_rejection"] = "Revision lost coverage"
    assert can_window(codec, wire)
    feedback.update(previous_rejection="", preserve={"c1": ["planned_1"]}, repair_focus={"c2": "Check the result."})
    assert can_window(codec, wire)
    feedback["repair_strategy"] = "rebuild_dependencies"
    assert not can_window(codec, wire)
    codec.required_calls = {"required": "x"}
    assert not can_window(codec, wire, oversized=True)


def test_window_scope_keeps_constraints_and_does_not_request_the_whole_sequence():
    from tech_connector.services.prompt.planning_window_service import _focus_packet

    wire = {"raw_prompt": "Add a marker. Verify it.", "tools": [],
            "execution_scope": "Plan the COMPLETE sequence. Reads cannot replace edits."}
    part = _focus_packet(wire, "Verify it.", [], 2, 2)
    assert "COMPLETE sequence" not in part["execution_scope"]
    assert "Reads cannot replace edits." in part["execution_scope"]
    assert part["raw_prompt"] == wire["raw_prompt"]
    assert wire["execution_scope"].startswith("Plan the COMPLETE sequence.")


def test_windowed_response_does_not_mask_a_contract_failure_as_context_overflow():
    from tech_connector.services.prompt.plan_completion_service import diagnose_stall
    profile = {"estimated_required_context": 12000, "configured_max_context": 8192,
               "handled_in_windows": True}
    plan = {"planning_timing": {"input_preparations": [profile]}}
    review = {"reason": "Unknown operation in proposed plan"}
    assert diagnose_stall(plan, review)["cause"] == "capability_gap"
    assert diagnose_stall(plan, {"reason": "Context window exceeded"})["cause"] == "context_overflow"
    profile.pop("handled_in_windows")
    assert diagnose_stall(plan, review)["cause"] == "context_overflow"


def test_declarations_and_inspections_cannot_implement_event_responses():
    from tech_connector.services.prompt.prompt_plan_verification_service import _citation_conflict
    calls = [
        {"action_type": "execute_dcc", "arguments": {"host": "unreal",
         "operation": "blueprint.create_from_template", "params": {"template": "actor", "asset_path": "/Game/A"}}},
        {"action_type": "query_dcc", "arguments": {"host": "unreal",
         "operation": "blueprint.development_context", "params": {"asset_path": "/Game/A"}}},
    ]
    request = "Create an actor that changes color whenever the clock ticks."
    assert "Only declarations" in _citation_conflict(request, calls, mutation=True)
    assert not _citation_conflict("Create an empty actor.", calls, mutation=True)
    assert not _citation_conflict("Create an actor when the package is ready.", calls, mutation=True)
    calls[0]["arguments"]["params"]["parent_class"] = "/Game/ClockBase"
    assert not _citation_conflict(request, calls, mutation=True)


def test_review_attaches_readback_to_the_correct_writer_only():
    from tech_connector.services.prompt.prompt_plan_verification_service import _annotate_review_dependencies
    calls = [
        {"call_id": key, "arguments": {"operation": "write", "host": "one", "params": {"name": key}}}
        for key in ("a", "b")
    ]
    calls.append({"call_id": "c", "action_type": "query_dcc", "arguments": {"operation": "read",
                  "host": "one", "params": {"target": {"from_action": "b", "result_path": "id"}}},
                  "expected_outcomes": [{"path": "result.angle", "equals": 42}]})
    _annotate_review_dependencies(calls)
    assert "later_reads" not in calls[0]
    assert calls[1]["later_reads"][0]["compared_fields"] == ["result.angle"]
    assert calls[1]["later_reads"][0]["call_id"] == "c"


def test_source_guards_do_not_replace_mutable_input_tests():
    from tech_connector.services.behavior_counterexample_service import attach_counterexample_obligations
    rows = attach_counterexample_obligations([
        {"requirement_text": "Leave existing_helper unchanged", "protected_source_names": ["existing_helper"]},
        {"requirement_text": "Leave existing_helper unchanged and keep inputs unchanged",
         "protected_source_names": ["existing_helper"]},
    ])
    assert not rows[0].get("counterexample_obligations")
    assert rows[1]["counterexample_obligations"][0]["case"] == "aliasing_and_mutation"


def test_only_identical_data_is_shared_across_observations():
    from tech_connector.services.prompt.planning_window_service import _share_observations
    payload = {"nodes": list(range(145))}
    rows = [{"kind": "blueprint", "value": {"graph": payload, "path": path}} for path in ("x", "y")]
    rows.append({"kind": "blueprint", "value": {"graph": {"nodes": list(range(146))}}})
    compact, shared = _share_observations(rows)
    assert compact[0]["value"]["graph"] == compact[1]["value"]["graph"]
    assert compact[0]["value"]["path"] != compact[1]["value"]["path"]
    assert shared[compact[1]["value"]["graph"]["shared_observation"]] == payload
    assert compact[2] == rows[2]
    assert rows[0]["value"]["graph"] is payload


@pytest.mark.parametrize("recheck_status", ["covered", "missing"])
def test_reviewer_disputes_an_absent_query_claim_without_auto_passing(recheck_status):
    from tech_connector.services.prompt.prompt_plan_verification_service import verify_prompt_plan_alignment
    plan = {"function_calls": [
        {"action_type":"execute_dcc", "arguments":{"host":"tech_connector", "operation":"editor.create_asset",
            "params":{"type_id":"tc.material","name":"Surf","properties":{"roughness":0.25}}}},
        {"action_type":"query_dcc", "arguments":{"host":"tech_connector","operation":"editor.properties",
            "params":{"asset_id":{"from_action":"planned_1","result_path":"asset_id"}}},
            "expected_outcomes":[{"path":"result.roughness","approx":0.25}]},
    ]}
    visits = []
    def query(system, user):
        packet = json.loads(user)
        visits.append(packet)
        response = {}
        for key, text in packet["request_clauses"].items():
            if "Read" not in text:
                status, ids, reason = "covered", ["planned_1"], "Create Surf with roughness 0.25."
            elif not packet.get("planned_checks"):
                status, ids, reason = "missing", [], "There is no editor.properties query."
            else:
                status, ids, reason = recheck_status, ["planned_1", "planned_2"], "Check Surf roughness 0.25."
            response[key] = {"status": status, "call_ids":ids, "evidence":reason}
        return json.dumps({"clause_coverage":response})
    review = verify_prompt_plan_alignment(
        "Create a material named Surf with roughness 0.25. Read back roughness 0.25.",
        plan, model_query=query, fallback_model_query=query)
    assert visits[-1]["planned_checks"][0]["sources"]["asset_id"]["name"] == "Surf"
    assert review["matches_request"] == (recheck_status == "covered")
