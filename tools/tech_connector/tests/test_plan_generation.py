import copy
import json
import pytest
from jsonschema import Draft202012Validator

from tech_connector.services.prompt.plan_generation import (
    PlanStream, RepeatedTarget, keyed_updates, restore_updates, declare_collections, document_updates)
from tech_connector.services.prompt.planning_window_service import (
    _repeated_read, _ground_identity_repair, _focus_choices, _defer_automatic_inspection,
    _ground_available_updates, _alternative_read, _isolate_identity_repair)


def mixer():
    rule = {"parameter":"source","payload":"changes","unique_collections":{"channels":"label"},
            "update_collections":{"channels":"volumes"}}
    row = {"type":"object","required":["label"],"minProperties":2,"additionalProperties":False,
           "properties":{"label":{"type":"string"},"volume":{"type":"number"}}}
    arr = {"type":"array","items":row}
    props = {"source":{}, "changes":{"type":"object","properties":{"volumes":arr}},
             "indices":{"type":"array","uniqueItems":True}, "samples":{"type":"array"}}
    declare_collections(props,rule)
    choice = {"type":"object","properties":{"op":{"const":"mix"},
              "args":{"type":"object","properties":props}}}
    field = {"type":"array","items":{"oneOf":[choice]}}
    return {"type":"object","properties":{"calls":field}}, rule


def test_append_stops_at_known_identity_without_excluding_new_members():
    schema, rule = mixer()
    rule["independent_appends"] = ["channels"]
    calls = schema["properties"]["calls"]
    props = calls["items"]["oneOf"][0]["properties"]["args"]["properties"]
    groups = props["changes"]["properties"]
    groups["channels"] = copy.deepcopy(groups["volumes"])
    call = {"op":"mix","args":{"source":{"from_action":"a","result_path":"source"}}}
    _ground_identity_repair(calls, [call], {"mix":{"generated_input":rule}},
                            {"a":{"channels":[{"label":"Vocals"}]}})
    prefix = '{"calls":[{"op":"mix","args":{"changes":{"channels":[{"label":'
    PlanStream(schema).feed(prefix + '"Percussion"')
    with pytest.raises(RepeatedTarget, match="volumes"):
        PlanStream(schema).feed(prefix + '"VOCALS"')
    PlanStream(schema).feed(prefix.replace("channels", "volumes") + '"Vocals"')


def test_interval_compilation_preserves_duration_changes_and_ordinary_sequences():
    from tech_connector.services.prompt.plan_generation import compact_runs
    schema, _ = mixer()
    spec = schema["properties"]["calls"]["items"]["oneOf"][0]["properties"]["args"]["properties"]["samples"]
    samples = [{"beats":2}, {"beats":2,"gain":0}, {"beats":2,"gain":1}]
    assert compact_runs(samples, spec) == samples
    spec.update({"x-tc-run-length":{"duration":"beats", "defaults":{"gain":0}, "total":12},
                 "items":{"type":"object","properties":{"beats":{"maximum":8}}}})
    assert compact_runs(samples, spec) == [{"beats":4}, samples[-1]]
    with pytest.raises(ValueError, match="exceeds"):
        compact_runs(samples * 3, spec)
    packet = json.dumps({"calls":[{"op":"mix","args":{"samples":[samples[0]]*4}}]})
    with pytest.raises(RepeatedTarget, match="Combine"):
        PlanStream(schema).feed(packet)
    spec["items"]["properties"]["beats"]["maximum"] = 2
    PlanStream(schema).feed(packet)
    assert compact_runs(samples, spec) == samples


def test_llama_stream_uses_same_contract_and_never_promotes_partial_content():
    import io
    from tech_connector.services.llama_cpp_service import _read_plan_stream, LocalTruncatedReplyError
    def event(text, reason=None):
        row = {"model":"local", "choices":[{"delta":{"content":text}, "finish_reason":reason}]}
        return b"data: " + json.dumps(row).encode() + b"\n\n"
    def read(data):
        return json.loads(_read_plan_stream(io.BytesIO(data), PlanStream(mixer()[0]), "local", float("inf")))
    start = event('{"calls":[{"op":"mix","args":{"indices":[1,')
    end = event('2]}}]}', "stop")
    with pytest.raises(RepeatedTarget):
        read(start + event("1,") + b"data: invalid\n")
    with pytest.raises(LocalTruncatedReplyError):
        read(start + end)
    result = read(start + end + b'data: {"choices":[],"usage":{"completion_tokens":20}}\ndata: [DONE]\n')
    assert result["usage"]["completion_tokens"] == 20
    assert json.loads(result["choices"][0]["message"]["content"])["calls"][0]["args"]["indices"] == [1,2]


@pytest.mark.parametrize("provider",["llamacpp","ollama"])
@pytest.mark.parametrize("required",[[],["channel"]])
def test_local_grammar_makes_empty_changes_unrepresentable(provider,required):
    from itertools import combinations
    from tech_connector.services.local_decoder_service import LocalDecoder
    props = {key:{"type":"string"} for key in ("gain","channel","pan")}
    contract = {"type":"object","properties":props,"required":required,
                "minProperties":len(required)+1,"additionalProperties":False}
    decoder = LocalDecoder(provider,"test",contract)
    assert len(decoder.wire["oneOf"]) == len(props) - len(required)
    canonical = Draft202012Validator(contract)
    for branch in decoder.wire["oneOf"]:
        branch.pop("minProperties")  # simulate a decoder ignoring the hint
    generated = Draft202012Validator(decoder.wire)
    for n in range(4):
        for keys in combinations(props,n):
            row = dict.fromkeys(keys,"test")
            assert canonical.is_valid(row) == generated.is_valid(row)
    assert not generated.is_valid({"unknown":"bad"})


def test_dynamic_target_map_preserves_every_choice_without_an_empty_alternative():
    from tech_connector.services.local_decoder_service import LocalDecoder
    change = {"type":"object","properties":{"gain":{"type":"number","description":"dB"*70}},
              "required":["gain"],"additionalProperties":False}
    schema = {"type":"object","properties":{f"Bus{i}":change for i in range(32)},
              "minProperties":1,"additionalProperties":False}
    wire = LocalDecoder("llamacpp","test",schema).wire
    assert len(wire["$defs"]) == 1
    for option in wire["oneOf"]:
        option.pop("minProperties")
    validator = Draft202012Validator(wire)
    assert not validator.is_valid({})
    for i in range(32):
        assert validator.is_valid({f"Bus{i}":{"gain":1}})
    assert validator.is_valid({"Bus31":{"gain":2},"Bus0":{"gain":3}})
    assert not validator.is_valid({"Bus32":{"gain":1}})


def test_nested_choice_reuses_definitions_and_keeps_stream_constraints():
    from tech_connector.services.local_decoder_service import LocalDecoder
    schema, rule = mixer()
    args = schema["properties"]["calls"]["items"]["oneOf"][0]["properties"]["args"]
    patch = args["properties"]["changes"]
    patch.update(minProperties=1,additionalProperties=False)
    patch["properties"] = {"mute":{"type":"boolean"},**patch["properties"],"solo":{"type":"boolean"}}
    wire = LocalDecoder("ollama","test",schema).wire
    assert wire.get("$defs")
    row = {"label":"voice","volume":1}
    change = {"volumes":[row]}
    call = {"calls":[{"op":"mix","args":{"changes":change}}]}
    Draft202012Validator(wire).validate(call)
    change["volumes"].append(dict(row,volume=2))
    with pytest.raises(RepeatedTarget):
        PlanStream(wire).feed(json.dumps(call))
    change.clear()
    assert not Draft202012Validator(wire).is_valid(call)


def test_aliases_follow_latest_values_without_mutating_prior_edits(monkeypatch):
    from types import SimpleNamespace
    from tech_connector.services.operation_links import projected_conflicts
    from tech_connector.services import result_contracts
    grammar, rule = mixer()
    field = grammar["properties"]["calls"]
    source = field["items"]["oneOf"][0]["properties"]["args"]["properties"]["source"]
    source.update(type="object",required=["from_action","result_path"])
    state = {"channels":[{"label":"music","volume":1}]}
    monkeypatch.setattr(result_contracts,"selected_projection",
                        lambda c,p:copy.deepcopy(state) if c.get("creates") else {})
    actions = [{"id":"a"},{"id":"b","args":{"params":{"source":{"from_action":"a","result_path":"source"},
               "changes":{"volumes":[{"label":"music","volume":4}]}}}}]
    ops = {"a":SimpleNamespace(invocation_contract={"creates":True}),
           "b":SimpleNamespace(invocation_contract={"inspect_generated_input":rule})}
    projections = {}
    original = copy.deepcopy(actions)
    assert not projected_conflicts(actions,ops,projections=projections)
    assert actions == original
    assert projections["a"] is projections["b"]
    assert projections["b"]["channels"][0]["volume"] == 4
    prior = [{"call_id":k,"result_fields":["source"],"host":"audio"} for k in ("a","b")]
    bindings = {"mix":{"fixed_arguments":{"host":"audio"},"generated_input":rule}}
    distinct = dict(projections,b=copy.deepcopy(projections["b"]))
    assert not _ground_available_updates(field,prior,bindings,distinct)
    assert _ground_available_updates(field,prior,bindings,projections)
    assert source is not field["items"]["oneOf"][0]["properties"]["args"]["properties"]["source"]
    assert field["items"]["oneOf"][0]["properties"]["args"]["properties"]["source"]["properties"]["from_action"]["const"] == "b"
    rule["update_fields_from"] = {"channels":"settings"}
    actions[1]["args"]["params"]["changes"]["channels"] = [{"label":"voice","settings":{"volume":2}}]
    assert not projected_conflicts(actions,ops,projections=projections)
    assert projections["a"]["channels"][1]["volume"] == 2


def test_creation_identity_uses_registered_defaults_and_host_path_semantics():
    from tech_connector.services.prompt.planning_window_service import _repeated_edit
    binding = {"action_type":"execute_dcc","creation_identity":["folder","name"],
               "identity_fields":{"folder":{"default":"Media/Audio"}},
               "fixed_arguments":{"host":"tech_connector"}}
    bindings = {"create":binding}
    first = [{"op":"create","args":{"name":"Tide"}}]
    second = [{"op":"create","args":{"name":"Tide","folder":"media\\audio/","rate":48000}}]
    assert _repeated_edit(first,second,bindings) == 1
    binding["fixed_arguments"]["host"] = "case_sensitive"
    assert not _repeated_edit(first,second,bindings)
    second[0]["args"]["folder"] = "Media/Audio"
    assert _repeated_edit(first,second,bindings) == 1
    second[0]["args"]["name"] = "Foam"
    assert not _repeated_edit(first,second,bindings)


def test_duplicate_retry_only_reuses_an_explicitly_bound_write():
    from tech_connector.services.prompt.planning_window_service import _reuse_created_target
    grammar, rule = mixer()
    field = grammar["properties"]["calls"]
    options = field["items"]["oneOf"]
    options.append({"properties":{"op":{"const":"create"}}})
    bindings = {"mix":{"generated_input":rule,"action_type":"execute_dcc"}}
    grounded = {"mix":["volumes.label"]}
    source = options[0]["properties"]["args"]["properties"]["source"]
    source["properties"] = {"from_action":{"const":"planned_2"}}
    assert not _reuse_created_target(field,"planned_1",grounded,bindings)
    assert len(field["items"]["oneOf"]) == 2
    assert _reuse_created_target(field,"planned_2",grounded,bindings) == ["mix"]
    assert len(field["items"]["oneOf"]) == 1


def test_keyed_updates_roundtrip_only_current_targets_and_validate_original():
    grammar, rule = mixer()
    canonical = copy.deepcopy(grammar)
    ref = {"from_action":"planned_1","result_path":"stream"}
    call = {"op":"mix","args":{"source":ref}}
    _ground_identity_repair(grammar["properties"]["calls"], [call], {"mix":{"generated_input":rule}},
                            {"planned_1":{"channels":[{"label":"voice"},{"label":"music"}]}})
    slots = keyed_updates(grammar)
    assert slots == {("mix","changes","volumes"):"label"}
    args = canonical["properties"]["calls"]["items"]["oneOf"][0]["properties"]["args"]["properties"]
    packet = {"tools":[{"id":"mix","argument_contract":args}]}
    wire = json.loads(document_updates(json.dumps(packet),slots))
    update = wire["tools"][0]["argument_contract"]["changes"]["properties"]["volumes"]
    assert update["type"] == "object"
    assert "label" not in update["additionalProperties"]["properties"]
    updates = {"voice":{"volume":0.4}}
    call["args"]["changes"] = {"volumes":updates}
    reply = {"calls":[call]}
    valid = Draft202012Validator(grammar).is_valid
    assert valid(reply)
    updates["missing"] = {"volume":1}
    assert not valid(reply)
    del updates["missing"]
    restore_updates(reply,slots)
    assert Draft202012Validator(canonical).is_valid(reply)
    assert call["args"]["changes"] == {"volumes":[{"label":"voice","volume":0.4}]}


def test_projected_delta_omits_only_proven_unchanged_rows():
    from tech_connector.services.prompt.plan_generation import projected_delta
    _, rule = mixer()
    bindings = {"mix":{"generated_input":rule}}
    fixed = {"label":"left","volume":1}
    state = {"a":{"channels":[fixed,{"label":"right"}]}}
    rows = [dict(fixed,volume=1.0)]
    call = {"op":"mix","args":{"source":{"from_action":"a"},"changes":{"volumes":rows}}}
    assert projected_delta(call,bindings,state) == (None,1)
    assert projected_delta(call,bindings,{}) == (call,0)
    rows.append({"label":"right","volume":2})
    delta, skipped = projected_delta(call,bindings,state)
    assert skipped == 1 and delta["args"]["changes"]["volumes"] == [rows[1]]
    assert len(rows) == 2
    rows[0]["volume"] = 3
    assert projected_delta(call,bindings,state) == (call,0)


def test_noop_review_is_restricted_to_pure_value_updates_of_proposed_members():
    from tech_connector.services.prompt.plan_generation import unchanged_source
    _,rule = mixer()
    bindings = {"mix":{"generated_input":rule}}
    state = {"a":{"channels":[{"label":"voice","volume":1}]}}
    row = {"label":"voice","volume":1.0}
    args = {"source":{"from_action":"a","result_path":"source"},"changes":{"volumes":[row]}}
    call = {"op":"mix","args":args}
    assert unchanged_source(call,bindings,state) is None
    rule["independent_appends"] = ["channels"]
    assert unchanged_source(call,bindings,state) == "a"
    assert unchanged_source(call,bindings,{}) is None
    assert unchanged_source(dict(call,check_ids=["listen"]),bindings,state) is None
    assert unchanged_source(dict(call,args=dict(args,emit=True)),bindings,state) is None
    for value in (True, 2, None):
        row["volume"] = value
        assert unchanged_source(call,bindings,state) is None


def test_mixed_change_keeps_new_rows_and_unknown_properties():
    from tech_connector.services.prompt.plan_generation import projected_delta, snapshot_table
    _, rule = mixer()
    bindings = {"mix":{"generated_input":rule}}
    rows = [{"label":"left","volume":1},{"label":"right","pan":None}]
    assert snapshot_table(rows,"label")["records"] == [
        ["left",{"absent":True},1],["right",None,{"absent":True}]]
    new = [{"label":"aux"}]
    patch = {"channels":new, "volumes":[dict(rows[0],pan=2)]}
    call = {"op":"mix","args":{"source":{"from_action":"p"},"changes":patch}}
    state = {"p":{"channels":rows}}
    assert projected_delta(call,bindings,state) == (call,0)
    rule["independent_appends"] = ["channels"]
    result, count = projected_delta(call,bindings,state)
    assert result["args"]["changes"] == {"channels":new,"volumes":[{"label":"left","pan":2}]}
    patch["volumes"] = [rows[0]]
    assert projected_delta(call,bindings,state)[0]["args"]["changes"] == {"channels":new}


def test_delta_wire_excludes_stable_rows_and_restores_them_for_validation():
    from tech_connector.services.prompt.plan_generation import repair_remainder, combine_repair, isolate_row_delta
    grammar,rule = mixer()
    field = grammar["properties"]["calls"]
    props = field["items"]["oneOf"][0]["properties"]["args"]["properties"]["changes"]["properties"]
    props["channels"] = copy.deepcopy(props["volumes"])
    rule["independent_appends"] = ["channels"]
    bindings = {"mix":{"generated_input":rule}}
    state = {"a":{"channels":[{"label":"left"},{"label":"right"}]}}
    ref = {"from_action":"a","result_path":"stream"}
    before = {"channels":[{"label":"left","volume":2},{"label":"new","volume":1}],
              "volumes":[{"label":"right","volume":5}]}
    original = {"op":"mix","args":{"source":ref,"changes":before}}
    canonical = copy.deepcopy(grammar)
    _ground_identity_repair(field,[original],bindings,state)
    held = repair_remainder([original],bindings,state)
    delta = isolate_row_delta(field,original,bindings,state,held)
    assert delta["targets"] == {"left":{"volume":2}}
    slots = keyed_updates(grammar)
    scoped = field["items"]["oneOf"][0]["properties"]["args"]["properties"]["changes"]
    assert set(scoped["properties"]) == {"volumes"}
    call = {"op":"mix","args":{"source":ref,"changes":{"volumes":{"left":{"volume":3}}}}}
    reply = {"calls":[call]}
    assert Draft202012Validator(grammar).is_valid(reply)
    restore_updates(reply,slots)
    merged = combine_repair([call],original,bindings,held)
    assert Draft202012Validator(canonical).is_valid({"calls":merged})
    assert merged[0]["args"]["changes"] == {"channels":[{"label":"new","volume":1}],
        "volumes":[{"label":"right","volume":5},{"label":"left","volume":3}]}


def test_only_an_opted_in_resettable_read_can_extend_its_sequence():
    from tech_connector.services.prompt.plan_generation import replay_extension, extend_probe
    doc = {"read_only":True, "observation":{}}
    spec = {"type":"object","properties":{"samples":{"type":"array","maxItems":3}},
            "required":["samples"]}
    field = {"items":{"oneOf":[{"properties":{"op":{"const":"play"},"args":spec}}]}}
    prior = {"op":"play","args":{"clip":"voice","samples":[0,1]}}
    assert not replay_extension(field,prior,{"play":doc})
    doc["observation"]["replay_from_start"] = "samples"
    assert not replay_extension(field,prior,{"play":dict(doc,read_only=False)})
    assert replay_extension(field,prior,{"play":doc}) == "samples"
    updated = field["items"]["oneOf"][0]["properties"]["args"]
    assert updated["properties"]["samples"]["maxItems"] == 1
    result = extend_probe(prior,{"op":"play","args":{"samples":[3]}},"samples")
    assert result["args"] == {"clip":"voice","samples":[0,1,3]}
    assert prior["args"]["samples"] == [0,1]
    with pytest.raises(ValueError):
        extend_probe(prior,{"op":"play","args":{"samples":[3],"clip":"other"}},"samples")


def test_public_stream_interrupts_on_second_identity_even_when_values_differ():
    stream = PlanStream(mixer()[0])
    text = json.dumps({"calls":[{"op":"mix","args":{"changes":{"volumes":[
        {"label":'a"}', "volume":i} for i in range(12)]}}}]})
    with pytest.raises(RepeatedTarget):
        for i, char in enumerate(text):
            stream.feed(char)
    assert i < text.index('"volume": 2')


def test_identity_repair_preserves_unrelated_new_rows_without_crossing_targets():
    from tech_connector.services.prompt.plan_generation import repair_remainder, combine_repair
    _, rule = mixer()
    source = {"from_action":"p","result_path":"mix"}
    bindings = {"mix":{"generated_input":rule}}
    state = {"p":{"channels":[{"label":"left"}]}}
    def proposal(rows):
        return {"op":"mix","args":{"source":source,"changes":{"channels":rows}}}
    fresh = {"label":"drums","gain":1}
    initial = proposal([fresh,{"label":"Left"}])
    assert not repair_remainder([initial],bindings,state)
    rule["independent_appends"] = ["channels"]
    keep = repair_remainder([initial],bindings,state)
    assert keep == {"channels":[fresh]}
    patch = proposal([{"label":"bass"}])
    merged, = combine_repair([patch],initial,bindings,keep)
    assert merged == proposal([fresh,{"label":"bass"}])
    revised = proposal([{"label":"drums","gain":0.5}])
    assert combine_repair([revised],initial,bindings,keep) == [revised]
    patch["args"]["source"] = {"from_action":"other","result_path":"mix"}
    assert combine_repair([patch],initial,bindings,keep) == [patch]


def test_stale_read_alternatives_do_not_authorize_edits_or_exclude_new_sample_times():
    docs = {key:{"read_only":key!="modify","observation":{"kind":mode}} for key,mode in
            (("snapshot","saved_state"),("sample","runtime"),("modify","runtime"))}
    field = {"items":{"oneOf":[{"properties":{"op":{"const":key},
        "args":{"properties":{"clip":{}}}}} for key in docs]}}
    assert not _alternative_read(field,[{"op":"sample","args":{"clip":"x"}}],docs)
    assert not _alternative_read(field,[{"op":"snapshot","args":{"clip":"x","frame":3}}],docs)
    assert _alternative_read(field,[{"op":"snapshot","args":{"clip":"x"}}],docs) == ["sample"]
    assert len(field["items"]["oneOf"]) == 1


def test_identity_repair_cannot_repeat_the_upstream_creation():
    grammar, _ = mixer()
    field = grammar["properties"]["calls"]
    field["items"]["oneOf"].append({"properties":{"op":{"const":"create"}}})
    assert not _isolate_identity_repair(field, "unknown")
    assert len(field["items"]["oneOf"]) == 2
    assert _isolate_identity_repair(field, "mix")
    validator = Draft202012Validator(grammar)
    assert validator.is_valid({"calls":[{"op":"mix"}]})
    assert not validator.is_valid({"calls":[{"op":"create"}]})
    assert not validator.is_valid({"calls":[{"op":"mix"}]*2})


def test_ground_once_without_removing_explicit_reads_or_guessing_targets():
    grammar, rule = mixer()
    field = grammar["properties"]["calls"]
    options = field["items"]["oneOf"]
    from tech_connector.services.observation_report import measurement_schema
    options.append({"properties":{"op":{"const":"read"}, "expected_outcomes":measurement_schema()}})
    source = options[0]["properties"]["args"]["properties"]["source"]
    source.update(type="object",required=["from_action","result_path"])
    prior = [{"call_id":key,"result_fields":["source"],"host":"audio"} for key in ("a","b")]
    bindings = {"mix":{"fixed_arguments":{"host":"audio"},"generated_input":rule}}
    state = {"a":{"channels":[{"label":"left"}]}}
    assert not _ground_available_updates(field,prior,bindings,state)
    grounded = _ground_available_updates(field,prior[:1],bindings,state)
    assert grounded == {"mix":["volumes.label"]}
    docs = {"read":{"operation":"view","read_only":True,"observation":{"kind":"saved_state"}},
            "mix":{"automatic_input_inspection":"view"}}
    assert not _defer_automatic_inspection(field,grounded,docs,"Inspect the mixer.")
    assertion = copy.deepcopy(field)
    assertion["items"]["oneOf"][1]["properties"]["expected_outcomes"]["items"]["properties"]["equals"] = {}
    assert not _defer_automatic_inspection(assertion,grounded,docs,"Adjust gains.")
    assert _defer_automatic_inspection(field,grounded,docs,"Adjust gains.") == ["read"]
    assert len(field["items"]["oneOf"]) == 1


def test_behavior_observation_keeps_assertions_and_unrelated_inspectors():
    from tech_connector.services.prompt.planning_window_service import _prefer_runtime_observation
    def option(key, param):
        return {"properties":{"op":{"const":key},"args":{"properties":{param:{}},"required":[param]}}}
    options = [option("play","track"),option("snapshot","track"),option("proof","track"),option("read","device")]
    options[2]["properties"]["expected_outcomes"] = {}
    field = {"items":{"oneOf":options}}
    docs = {key:{"read_only":True,"observation":{"kind":"saved_state"}} for key in ("snapshot","proof","read")}
    docs["play"] = {"read_only":True,"observation":{"kind":"runtime"}}
    assert _prefer_runtime_observation(field,docs,{"play"}) == ["snapshot"]
    assert field["items"]["oneOf"] == [options[0],options[2],options[3]]


def test_schema_sets_preserve_regular_sequences_and_independent_calls():
    stream = PlanStream(mixer()[0])
    item = {"op":"mix","args":{"samples":[42]*200,"indices":[0,False,2]}}
    stream.feed(json.dumps({"calls":[item,item]}))
    with pytest.raises(RepeatedTarget):
        PlanStream(mixer()[0]).feed('{"calls":[{"op":"mix","args":{"indices":[1,2,1.0,')
    with pytest.raises(RepeatedTarget):
        PlanStream(mixer()[0]).feed('{"calls":[{"op":"mix","args":{"x":1,"x"')


def test_run_length_monitor_distinguishes_durations_from_indexed_samples():
    from tech_connector.services.prompt.planning_window_service import window_decoder_schema
    schema, _ = mixer()
    args = schema["properties"]["calls"]["items"]["oneOf"][0]["properties"]["args"]
    def send(rows):
        stream = PlanStream(window_decoder_schema(schema))
        for ch in json.dumps({"calls":[{"op":"mix","args":{"samples":rows}}]}):
            stream.feed(ch)
    rows = [{"beats":1},{"beats":2,"gain":0},{"beats":3}]
    send(rows)
    args["properties"]["samples"]["x-tc-run-length"] = {
        "duration":"beats","total":12,"defaults":{"gain":0}}
    with pytest.raises(RepeatedTarget,match="Unchanged inputs"):
        send(rows)
    send([rows[0],{"beats":2,"gain":1},rows[2]])
    send([{"beats":4}]*3)
    with pytest.raises(RepeatedTarget,match="exceeds"):
        send([{"beats":6},{"beats":7}])


def test_ollama_closes_violating_stream_before_next_token(monkeypatch):
    from tech_connector.services.llm_router_service import _query_ollama
    from contextlib import closing
    import io
    chunk = json.dumps({"message":{"content":'{"calls":[{"op":"mix","args":{"indices":[2,2,'}})
    source = io.BytesIO((chunk + "\ninvalid event\n").encode())
    class Opener:
        def open(self,*a,**kw):
            return closing(source)
    monkeypatch.setattr("tech_connector.services.ollama_service.ensure_ollama_server",lambda:(True,"ok"))
    monkeypatch.setattr("tech_connector.services.ollama_service.resolve_ollama_model_name",lambda m:m)
    monkeypatch.setattr("tech_connector.services.llm_router_service.urllib.request.build_opener",lambda *a:Opener())
    with pytest.raises(RepeatedTarget):
        _query_ollama("test", "mix", system="plan", timeout=10, response_format=mixer()[0])
    assert source.closed


@pytest.mark.parametrize("read,write",[("query_dcc","execute_dcc"),("mcp_read_tool","mcp_call_tool")])
def test_read_progress_is_scoped_to_mutation_and_evidence(read,write):
    bindings = {"r":{"action_type":read},"w":{"action_type":write},"run":{"action_type":read}}
    prior = {"op":"r","args":{"id":"abc"}}
    assert _repeated_read([prior],[dict(prior,why="new reason")],bindings) == 1
    assert not _repeated_read([prior],[{"op":"w"},prior],bindings)
    assert not _repeated_read([prior],[dict(prior,expected_outcomes=[{"path":"energy","equals":2}])],bindings)
    docs = {"r":{"observation":{"kind":"saved_state"}},"run":{"observation":{"kind":"runtime"}}}
    assert _focus_choices("Test the compressor envelope",bindings,docs) == ("runtime",{"run"})
    assert _focus_choices("Create a new mix",bindings,docs) == ("edit",{"w"})
    assert _focus_choices("Inspect the master track",bindings,docs) == (None,set())

