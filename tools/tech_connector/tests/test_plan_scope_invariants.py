"""Execution invariants on synthetic, unrelated input domains."""
import ast

import pytest

from tech_connector.services.project_edit.source import (
    input_coverage, range_projection, record_selection, state_transitions, tuple_contracts, write_guard,
)
from tech_connector.services.prompt.request_evidence import bind_conditional_choices


def test_conditional_binding_keeps_independent_effects_and_abstains_on_conflict():
    menus = dict(device=["sleep","wake"], network=["sleep","wake"])
    triggers = dict(device={"battery"}, network={"offline"})
    actions = {"sleep":{"disable notifications"}, "wake":{"enable notifications"}}
    def bind(request):
        return bind_conditional_choices(request, menus, triggers, actions)
    text = "Disable notifications on low battery or offline, with details in the report."
    assert bind(text) == dict(device="sleep",network="sleep")
    assert bind(text+" Enable notifications on low battery.") == {"network":"sleep"}
    assert not bind("Disable notifications if offline unless connected to power.")
    assert not bind("Disable notifications on offline battery.")


def test_unknown_nouns_keep_collection_shape_when_operations_establish_element_type():
    fn = ast.parse("def filter_data(groups:list)->list: pass").body[0]
    layout = tuple_contracts.nested_sequence(fn, "Every row contains an array of tags. Trim whitespace.")
    assert layout["groups"]["items"]["items"] == {"type":"string"}
    assert not tuple_contracts.nested_sequence(fn,"Every row contains an array of tags.")
    layout = tuple_contracts.nested_sequence(fn, "Every row contains an array of integers.")
    assert layout["groups"]["items"]["items"] == {"type":"integer"}


def test_identifier_columns_do_not_trigger_text_processing_by_type_alone():
    from tech_connector.services.prompt.request_evidence import text_processing
    assert not text_processing("Take (origin, destination) pairs and order by distance.")
    assert not text_processing('Find links in "prefix" and "suffix".')
    assert text_processing("Return rows matching all whitespace separated search terms.")


def test_restricted_updates_keep_accepted_branches_and_review_each_missing_outcome():
    from tech_connector.services.prompt.request_evidence import precondition_contract
    request = ("Open only when authorized. Bookmark only when visible. "
               "Reject unauthorized access with PermissionError. Ignore hidden bookmarks.")
    assert len(precondition_contract(request)["requirements"]) == 2
    assert not precondition_contract('Draw the label "Open only if visible".')
    source = """def act(command, authorized, visible):
    state = {}
    if command == "open":
        if authorized:
            state["open"] = True
    elif command == "bookmark":
        if visible:
            state["saved"] = True
    return state"""
    def choose(_, packet, schema):
        assert "authorized" in packet
        assert schema["required"] == ["line_4", "line_7"]
        assert "KeyError" not in schema["properties"]["line_4"]["enum"]
        return {"line_4":"PermissionError","line_7":"keep"}
    revision = write_guard.complete_rejections(source,"act",request,choose)
    before, after = (ast.parse(s).body[0].body[1] for s in (source,revision))
    assert ast.dump(after.orelse[0]) == ast.dump(before.orelse[0])
    assert ast.dump(after.body[0].body[0]) == ast.dump(before.body[0].body[0])
    assert after.body[0].orelse[0].exc.func.id == "PermissionError"
    assert write_guard.complete_rejections(source,"act","Open only when authorized.",
                                           lambda *_:pytest.fail("no error policy")) == source


def test_dependent_decisions_share_search_priority_but_not_storage():
    import json
    fn = ast.parse("def tickets(claims:list, limit:int)->tuple: pass").body[0]
    request = ("Claims are (user, amount). Give out limited vouchers in arrival order. "
               "Return a map of recipients plus a list of declined users.")
    seen = []
    def writer(packet, system, schema=None):
        if schema:
            return json.dumps({"mode":"partition by success","dependency":"prior successes consume availability",
                               "order":"given","key":"none"})
        seen.append((json.loads(packet)["state"],system))
        return "failure.append(user)"
    for reference in (False, True):
        assert tuple_contracts.partition_outputs(fn,request,writer,reference=reference)
    assert seen[0][0] != seen[1][0]
    assert all("Preserve search priority" in instruction for _,instruction in seen)


def test_nested_records_preserve_local_iteration_before_any_distribution_decision():
    fn = ast.parse("def mix(layers:list)->tuple: pass").body[0]
    text = "Layers are (gain, list_of_samples). Return a map of amplitudes plus a list of peaks."
    assert tuple_contracts.nested_columns(fn, text)
    assert len(tuple_contracts.output_parts(fn, text)) == 2
    assert tuple_contracts.partition_outputs(fn, text, lambda *_: pytest.fail("flat plan")) is None
    assert "enumerate(list_of_samples)" in tuple_contracts.iteration_context(fn, text)


def test_write_repair_can_recover_an_omitted_formal_without_leaking_sibling_scope():
    packet, revise = write_guard.isolate("""
def unrelated(secret):
    return secret

def color(colors, low, /, *, high):
    palette = {}
    for index, rgb in colors:
        if rgb:
            palette[index] = rgb
    return palette
""")
    assert set(packet["symbols"]) >= {"low","high","index"}
    assert not revise("secret", "replace")
    assert "low <= index < high" in revise("rgb and low <= index < high", "replace")


def test_lookup_fallback_is_bound_without_replacing_explicit_sentinels():
    fn = ast.parse("def quote(fees:dict, base:int)->tuple: pass").body[0]
    source = {"reject_if":{"charge":"fees.get(item, fees['unknown']) > 5"}}
    decision = lambda *_: {"fees['unknown']":"base"}
    fixed = input_coverage.ground_lookup_defaults(fn, "Use base for absent prices.", source, decision)
    assert fixed["reject_if"]["charge"] == "fees.get(item, base) > 5"
    assert input_coverage.ground_lookup_defaults(fn, "Use 'unknown' as a default price.", source,
        lambda *_:pytest.fail("altered an explicit key")) == source


@pytest.mark.parametrize("preference", ["earliest start","latest end","all active","input order"])
@pytest.mark.parametrize("coordinates", ["original","clipped"])
def test_sparse_timesheets_agree_with_direct_sampling(preference,coordinates):
    fn = ast.parse("def minutes(lo:int, shifts:list, hi:int)->dict: pass").body[0]
    plan = dict(source="shifts", lower="lo", upper="hi", group=3, width=4, begin=1,
                end=0, key=2, preference=preference, coordinates=coordinates)
    plan["input tie"] = "last"
    assert len(range_projection._coverage_checks(fn,"Compare working time.",plan)[1]) == 5


@pytest.mark.parametrize("relation", ["both nonempty","common member","first only","identical groups"])
@pytest.mark.parametrize("expiry", ["include","exclude"])
def test_group_signals_with_permuted_record_fields(relation,expiry):
    fn = ast.parse("def sync(delay:int, readings:list)->list: pass").body[0]
    plan = dict(source="readings", duration="delay", groups=("heater","cooler"), relation=relation,
                offsets=dict(time=3, group=0, member=1, switch=2), true="add", false="discard",
                delay="duration", emit="due time once")
    plan.update({"equal times":"arrival","end exactly at due time":expiry,
                 "unfinished interval":"allow later outputs"})
    assert len(state_transitions._interval_checks(fn,"Detect sensor activity.",plan)[1]) == 10


@pytest.mark.parametrize("mode", ["prefix first","suffix first","exact first","length"])
def test_rank_and_projection_have_distinct_owners(mode):
    fn = ast.parse("def titles(query:str, books:list, size:int)->list: pass").body[0]
    plan = dict(text="query", source="books", limit="size", unit="whole value", trim="strip",
                normalize="casefold", roles=["compare","ignore","skip when false"], test="contains",
                columns="any", quantifier="every unit", rank=[(mode,0),("original",1)], unique=True,
                project=[1], scalar=True, empty="no results")
    plan["nonpositive limit"] = "no results"
    assert len(record_selection._text_checks(fn,"Rank book titles.",plan)[1]) == 7


def test_newer_numeric_evidence_survives_the_quantity_projection():
    from tech_connector.services.prompt.quantity_review_service import _chronological_packet
    old = "Saffron gets nine channels."
    current = "Increase Saffron by five channels."
    packet = dict(earlier_user_details=[old], request_clauses={"c1":current,"j1_c1":old},
                  fields={"n0":["Saffron", "track.count"],"n1":["Saff", "track.count"]})
    view = _chronological_packet(packet)
    assert list(view["request_clauses"].values()) == [old, current]
    assert view["current_measurements_by_subject"] == {"Saffron":["c1"]}
    assert view["prior_turns_unverified"] == [dict(role="user",content=old)]
    assert list(packet["request_clauses"])[0] == "c1"


@pytest.mark.parametrize("transport", ["execute_dcc","mcp_call_tool"])
def test_matching_old_calculations_cannot_roll_back_a_newer_update(transport):
    from tech_connector.services.prompt.quantity_review_service import confirm_disputed_quantities
    args = {"name":"Violet", "volume":0.4}
    call = dict(action_type=transport, call_id="mix", arguments={
        "params" if transport == "execute_dcc" else "arguments": args})
    values = [dict(agrees=False, clause="j1_c1", target="Violet", field="mix.volume",
                   predicted=0.8, basis="inferred_formula")]
    def read(*_):
        return [dict(field="n0", expression="0.8", clause="j1_c1")]
    clauses = dict(c1="Set Violet to 0.4 instead.", j1_c1="Violet starts at 0.8.")
    with pytest.raises(ValueError, match="Historical values"):
        confirm_disputed_quantities(values, clauses, dict(function_calls=[call]), None, 4096, propose=read)
    assert values[0]["basis"] == "inferred_formula"


def test_indexed_result_links_preserve_sparse_positions_and_exact_keys():
    from tech_connector.services.prompt.independent_authoring import IndexedLinks
    layout = IndexedLinks("node", "rack", "slug", "uid", "device", "ports", "size", 256)
    line = {"position":"last", "slug":"fx_bus", "level":0.8}
    plan = dict(definitions=[dict(name="Studio FX", slug="fx_bus")],
                collection=dict(name="Stage", size=3, ports=[line]))
    assert layout.expand(plan)["calls"][1]["args"]["ports"] == [
        None, None, dict(device="planned_1.uid", level=0.8)]
    for bad in ("FX_BUS", "Studio FX", "fx_bus_2"):
        line["slug"] = bad
        assert layout.expand(plan) is None
    line["slug"] = "fx_bus"
    plan["collection"]["ports"].append(dict(line, position=3))
    assert layout.expand(plan) is None


def test_nested_result_references_reach_review_without_altering_execution():
    from tech_connector.services.prompt.prompt_plan_verification_service import _annotate_review_dependencies
    ref = {"from_action":"build", "result_path":"serial"}
    actions = [
        dict(call_id="build", action_type="execute_dcc",
             arguments=dict(host="example", operation="create", params={"name":"Drum"})),
        dict(call_id="inspect", action_type="query_dcc", expected_outcomes=[dict(path="result.a", equals=2)],
             arguments=dict(host="example", operation="read", params={"inlets":[None,{"link":ref}]}))]
    _annotate_review_dependencies(actions)
    assert actions[1]["input_sources"]["inlets[1].link"]["name"] == "Drum"
    assert actions[0]["later_reads"][0]["result_path"] == "serial"
    assert actions[1]["arguments"]["params"] == {"inlets":[None,{"link":ref}]}

def test_scaling_and_axis_exchange_use_named_inputs_without_rounding():
    from tech_connector.services.prompt.independent_authoring import PairedMeasures
    pair = PairedMeasures("new",("u","v"),dict(u="integer",v="integer"))
    base = dict(name="Stencil",ratio="5:2",known="v",amount="18")
    derived = dict(name="Sample",source="Stencil",exchange_axes=True,scale="1/3")
    request = dict(originals=[base],derivatives=[derived])
    assert pair.expand(request)["calls"][1]["args"] == dict(name="Sample",u=6,v=15)
    derived["scale"]="1/2"
    assert pair.expand(request) is None
    derived.update(source="missing",scale="1")
    assert pair.expand(request) is None


def test_named_coverage_keeps_all_conflict_evidence():
    from tech_connector.services.prompt.prompt_plan_verification_service import _citation_wire_schema
    calls = [dict(call_id=f"planned_{n}", arguments=dict(params=dict(name=name)))
             for n,name in enumerate(["Cedar","Maple"],1)]
    schema = _citation_wire_schema(dict(c1="Edit Maple.",c2="Compare Maple and Cedar."),
                                   {1:"planned_1",2:"planned_2"}, calls=calls)
    options = schema["properties"]["clause_coverage"]["properties"]
    def choices(key, index, verdict):
        return options[key]["oneOf"][index]["properties"][verdict]["items"]["enum"]
    assert choices("c1",0,"covered")==[2]
    assert choices("c1",2,"contradicted")==[1,2]
    assert choices("c2",0,"covered")==[1,2]


def test_independent_reviewer_keeps_transitive_contributors_and_literal_units():
    from tech_connector.services.prompt.quantity_review_service import (
        _relative_subjects, contribution_roles, contribution_pattern,
    )
    import re
    clauses = {"c1":"Buses have 40 seats and coaches need thrice that, while a train needs a bus and four coaches combined."}
    labels = ["BusCapacity","CoachCapacity","TrainCapacity"]
    roles = contribution_roles(clauses.values(), labels)
    assert "40" not in roles["multipliers"]
    assert "3" in roles["multipliers"]
    assert not re.fullmatch(contribution_pattern(labels, [], roles),"40 * TrainCapacity")
    assert _relative_subjects({"c1":"If a train needs twice the usual seating, wait."},labels) == {}


def test_derived_numeric_plan_requires_ordered_sources():
    from tech_connector.services.prompt.independent_authoring import expand
    def proposal(names):
        return {"complete":True,"assets":[dict(op="op",name=n,values={"watts":v}) for n,v in names]}
    contracts = {"op":{"watts":"integer"}}
    lamp = ("Lamp","11")
    rig = ("Rig","3 * Lamp")
    setup = ("Setup","Lamp + 5 * Rig")
    assert expand(proposal([lamp,rig,setup]), contracts)["calls"][-1]["args"]["watts"] == 176
    with pytest.raises(ValueError, match="earlier"):
        expand(proposal([lamp,setup,rig]),contracts)


def test_draft_permits_only_authorized_unresolved_inputs(tmp_path):
    from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.services.prompt.independent_authoring import draft_permissions

    assert not draft_permissions("Save a finished package and report unresolved references.")
    assert not draft_permissions("Do not save a draft.")
    assert draft_permissions("Keep a partial build for now.")
    api = TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3"))
    source = api.create_motion_matching_schema("DriftFeatures", sample_rate=48)
    make = api.create_motion_matching_database
    with pytest.raises(ValueError, match="skeleton"):
        make("Drift", schema_asset_id=source.asset_id)
    with pytest.raises(ValueError, match="skeleton"):
        make("Drift", allow_draft=True)
    with pytest.raises(ValueError, match="skeleton"):
        make("Drift", allow_draft=True, schema_asset_id=source.asset_id, animation_asset_ids=[source.asset_id])
    draft = make("Drift", schema_asset_id=source.asset_id, allow_draft=True, sample_rate=48)
    report = api.inspect_motion_matching_database(draft.asset_id)
    assert report["valid"] is False
    assert {issue["subject"] for issue in report["issues"] if issue["code"] == "required_value"} == {
        "clip_asset_ids", "skeleton_asset_id"}
    assert report["properties"]["schema_asset_id"] == source.asset_id
    assert report["properties"]["clip_asset_ids"] == []
    assert report["missing_inputs"] == {"clip_asset_ids":True, "skeleton_asset_id":True}


def test_scoped_availability_requires_complete_single_host_inventory():
    from tech_connector.services.prompt.request_evidence import availability_conditions
    calls = [{"arguments":{"host":"a"}}]
    clauses = {"a":"Use matching assets if available.", "b":"Create a new preset.",
               "c":"Download remote assets if available.", "d":'Label it "assets if available".'}
    state = {"host":"a","complete":True,"assets":[]}
    def evaluate(**updates):
        return availability_conditions(clauses,calls,
            [{"phase":"project_inventory","observations":{**state, **updates}}])
    assert set(evaluate()) == {"a"}
    assert not evaluate(complete=False)
    assert not evaluate(assets=["id"])
    assert not evaluate(host="b")
    calls.append({"arguments":{"host":"b"}})
    assert not evaluate()


def test_unsupported_review_cannot_initiate_repair():
    import json
    from tech_connector.services.prompt.review_findings import bind_findings, IncompleteReview
    for status, detail in [("covered","planned_1"), ("contradicted","missing")]:
        row = {"status":status,"evidence":detail,"call_ids":["planned_1"]}
        if status != "covered":
            row["gap"] = {"kind":"target","unmet":"Draw"}
        result = bind_findings(json.dumps({"clause_coverage":{"c1":row}}), {"c1":"Draw a line."}, "call_ids")
        assert isinstance(result, IncompleteReview)


def test_fractional_source_units_and_typed_default_scope():
    from tech_connector.services.prompt.quantity_review_service import numeric_context, property_subjects
    from tech_connector.services.prompt.independent_authoring import RateFields, expand
    labels, properties = ["MainPanel","SidePanel"], ["edge_offsets","spacing"]
    source = ["The side should have a half-meter offset on both sides."]
    assert numeric_context(source) == ["The side should have 0.5 meter offset on both sides."]
    assert numeric_context(["Take three quarters of a minute."]) == ["Take 0.75 minute."]
    assert not numeric_context(['label "half-second"'])
    assert property_subjects(source,labels,properties)[0]["subject"] == "SidePanel"
    assert not property_subjects(["Give all panels offsets.",*source],labels,properties)
    assert not property_subjects(source,labels+["SideWall"],properties)
    fields = RateFields({"op":{"density":"integer","padding":"integer"}},
                        {"op":{"padding":{"rate":"density","input":"meters"}}},
                        {"pad":{"op":"op","slot":"padding_in_meters","subject":"SidePanel"}})
    answer = {"complete":True, "assets":[{"name":name, "op":"op", "values":{"density":rate}}
               for name, rate in zip(labels, ["48","16"])],
              "overrides":[{"field":"pad","target":"SidePanel","amount":"0.5"}]}
    assert [c["args"]["padding"] for c in expand(answer,fields)["calls"]] == [0,8]
    answer["overrides"][0]["target"] = "MainPanel"
    with pytest.raises(ValueError,match="target"):
        expand(answer,fields)


def test_decimal_grammar_survives_projection_without_rewriting_classes():
    import re
    from tech_connector.services.local_decoder_service import local_decoder_schema
    schema = {"pattern":r"^(0\.125|8)$"}
    projected = local_decoder_schema(schema)
    assert re.fullmatch(projected["pattern"], "0.125")
    assert not re.fullmatch(projected["pattern"], "0a125")
    assert "\\" in schema["pattern"]
    assert local_decoder_schema({"pattern":r"^[\.]$"}) == {}


def test_render_padding_is_not_playback_time(tmp_path):
    from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.game_engine.assets.sequence_asset_service import build_render_jobs
    api = TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3"))
    plain = api.create_level_sequence("Plain", duration_frames=275, fps=50)
    standard = api.get_level_sequence(plain.asset_id)
    assert standard["display_rate"] == {"numerator":50,"denominator":1}
    assert standard["playback_range"] == {"start":0,"end":275}
    assert standard["render_settings"]["frame_handles"] == 0
    shot = api.create_level_sequence("Eclipse", duration_frames=80, fps=40, frame_handles=5)
    props = api.get_level_sequence(shot.asset_id)
    assert props["playback_range"] == {"start":0, "end":80}
    job, = build_render_jobs(props)
    assert (job["start_frame"], job["end_frame"]) == (-5,85)
    with pytest.raises(ValueError):
        api.create_level_sequence("Invalid",frame_handles=-1)

