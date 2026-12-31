"""Regression tests for request-local reuse, transport integrity and proof boundaries."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from tech_connector.services import dcc_compact_planning_service as wire
from tech_connector.services import local_model_performance_service as metrics
from tech_connector.services import project_edit_tool_loop_service as edits
from tech_connector.services.prompt import planning_budget as budget
from tech_connector.services.prompt.plan_completion_service import complete_reviewed_plan
from tech_connector.services.prompt import prompt_execution_context_service as context
from tech_connector.services.prompt import prompt_plan_verification_service as review
from tech_connector.services.prompt import quantity_review_service as numeric


def test_inventory_is_focused_once_for_both_roles_but_never_across_updates(monkeypatch):
    source = {"host": "blender", "age_seconds": 5, "assets": [
        {"context_key": "a", "name": "Pot", "kind": "object",
         "dependencies": [{"context_target": "b"}]},
        {"context_key": "b", "name": "Enamel", "kind": "material", "color": "indigo"},
        {"context_key": "c", "name": "Soil", "kind": "material"}]}
    raw = [{"kind": "dcc_project_context", "value": source},
           {"kind": "development_context", "source": "request_context",
            "value": {"note": "restore", "nested": {"api_key": "private"}}}]
    builds, hits = [], []
    original = context._mentioned_project_targets
    def counted(*args):
        builds.append(args[1])
        return original(*args)
    monkeypatch.setattr(context, "_mentioned_project_targets", counted)
    monkeypatch.setattr(metrics, "observe_projection_hit", hits.append)
    with budget.planning_budget(60):
        writer = context._planner_evidence(
            [{**raw[0], "value": context._project_inventory(source, "Inspect Pot")}, raw[1]])
        snapshot = deepcopy(writer)
        writer[0]["value"]["assets"].clear()
        writer[1]["value"]["note"] = "untrusted"
        with budget.planning_budget(30):
            critic = context._planner_evidence(deepcopy(raw), for_review=True, prompt="Inspect Pot")
        assert critic == snapshot and builds == ["Inspect Pot"] and len(hits) >= 3
        compact = review._compact_candidate({"context_evidence": critic})
        inventory = compact["context_evidence"][0]["observations"]
        assert [a["name"] for a in inventory["assets"]] == ["Pot", "Enamel"]
        assert "private" not in json.dumps(compact) and "age_seconds" not in inventory
        source["assets"][1]["color"] = "blue"
        assert context._project_inventory(source, "Inspect Pot")["assets"][1]["color"] == "blue"
        assert len(context._project_inventory(source, "Inspect every material")["assets"]) == 3
    with budget.planning_budget(60):
        context._project_inventory(source, "Inspect Pot")
    assert builds == ["Inspect Pot", "Inspect Pot", "Inspect every material", "Inspect Pot"]


def test_review_reuses_observed_blueprint_and_distinguishes_graph_changes(monkeypatch):
    source = {"ok":True, "session_port":13001, "target_asset":"/Game/Orbit",
              "assets":[{"asset_path":"/Game/Orbit", "variables":[{"name":"Pitch", "default":8}]}],
              "focused_graphs":[{"name":"Tick","nodes":[{"id":"A"}]}]}
    raw = [{"kind":"unreal_blueprint_context", "source":"live_semantic_collector", "value":source}]
    prepare = context._blueprint_outline
    calls = []
    def track(value, prompt):
        calls.append(prompt)
        return prepare(value, prompt)
    monkeypatch.setattr(context, "_blueprint_outline", track)
    with budget.planning_budget(60):
        plan = context._compact_unreal_context(source, "Update Pitch")
        critic = context._planner_evidence(raw, for_review=True, prompt="Update Pitch")
        live, = review._compact_candidate({"context_evidence":critic})["context_evidence"]
        assert live["observations"] == plan and live["phase"] == "blueprint_before_planning"
        assert len(calls) == 1 and "session_port" not in json.dumps(critic)
        source["focused_graphs"][0]["nodes"].append({"id":"B"})
        refreshed = context._planner_evidence(raw, for_review=True, prompt="Update Pitch")
        assert len(calls) == 2 and refreshed != critic
        source["reference_only"] = True
        evidence = context._planner_evidence(raw, for_review=True, prompt="Update Pitch")
        assert review._compact_candidate({"context_evidence":evidence})["context_evidence"][0][
            "phase"] == "read_only_reference"


def test_repeated_contracts_roundtrip_without_aliasing_distinct_rules():
    rule = {"source": "property value", "checks": [f"condition {i}" for i in range(25)]}
    args = {"config": {"type": "string", "enum": ["variant_" + str(i) for i in range(35)]}}
    packet = {"tools":[{"name": str(i), "controller_verification": {**rule, "default": i == 2},
                        "argument_contract": deepcopy(args)} for i in range(4)]}
    original = deepcopy(packet)
    system, smaller = wire._share_argument_schemas("", packet)
    system, smaller = wire.share_tool_contracts(system, smaller)
    assert len(json.dumps(smaller)) + len(system) < len(json.dumps(original))
    assert original == packet
    for i, tool in enumerate(smaller["tools"]):
        resolved = deepcopy(tool)
        if i != 2:
            key = resolved["controller_verification"]["$ref"].split("/")[-1]
            resolved["controller_verification"] = smaller["shared_contracts"][key]
        arg = resolved["argument_contract"]["config"]["$ref"].split("/")[-1]
        resolved["argument_contract"]["config"] = smaller["$defs"][arg]
        assert resolved == original["tools"][i]


def test_focused_review_factors_only_matching_queries():
    query = {"call_id": "planned_2", "action_type": "query_dcc",
             "arguments": {"host": "demo", "operation": "inspect"},
             "input_sources": {"item": {"call_id":"planned_1", "result_path":"id"}},
             "controller_tests": ["Read back result.a and check it"],
             "expected_outcomes": [{"path": "result.a", "approx": 4, "tolerance": 0.01}]}
    checks = [{"query":"planned_2", "operation":"inspect", "assertions":query["controller_tests"],
               "sources":query["input_sources"]}]
    packet = {"candidate_plan":{"function_calls":[query]}, "planned_checks":checks}
    sent = deepcopy(packet)
    review._deduplicate_review_packet(sent)
    projected = sent["candidate_plan"]["function_calls"][0]
    assert sent["planned_checks"] == ["planned_2"]
    assert projected["input_sources"] == query["input_sources"]
    assert projected["expected_outcomes"] == query["expected_outcomes"]
    assert "controller_tests" not in projected
    checks[0]["sources"] = {"item": {"call_id":"planned_3"}}
    sent = deepcopy(packet)
    review._deduplicate_review_packet(sent)
    assert sent["planned_checks"] == checks


def test_only_redundant_dependency_labels_are_removed():
    source = writer(35)
    read = {"action_type":"query_dcc", "call_id":"planned_2",
            "arguments":{"host":"test", "operation":"fetch", "params":{
                "target":{"from_action":"planned_1", "result_path":"id"}}},
            "expected_outcomes":[{"path":"result.width", "equals":35}]}
    calls = [source, read]
    review._annotate_review_dependencies(calls)
    original = {"candidate_plan":{"function_calls": calls, "diagnosis":"", "goals":[],
                                  "operation":"set_dimensions, fetch", "known_gaps":["material"]}}
    packet = deepcopy(original)
    review._deduplicate_review_packet(packet)
    candidate = packet["candidate_plan"]
    first, second = candidate["function_calls"]
    assert first["later_reads"] == [{"call_id":"planned_2", "result_path":"id"}]
    assert second["input_sources"]["target"] == {"call_id":"planned_1", "name":"Stand"}
    assert second["expected_outcomes"] == read["expected_outcomes"]
    assert first["arguments"] == source["arguments"] and second["arguments"] == read["arguments"]
    assert candidate["known_gaps"] == ["material"] and "operation" not in candidate
    assert len(json.dumps(packet)) < len(json.dumps(original))
    source["later_reads"][0]["compared_fields"] = ["result.depth"]
    read["input_sources"]["target"]["operation"] = "another"
    review._deduplicate_review_packet(original)
    assert source["later_reads"][0]["compared_fields"] == ["result.depth"]
    assert read["input_sources"]["target"]["operation"] == "another"


ROUTE = SimpleNamespace(provider="llamacpp", cloud_active=False, model="local")


def writer(value, target="Stand", ordinal=1):
    return {"call_id":f"planned_{ordinal}", "action_type":"execute_dcc", "arguments":{
        "host":"test", "operation":"set_dimensions", "params":{"name":target,"width":value}}}


@pytest.mark.parametrize("value,agrees", [(70, True), (55, False)])
def test_explicit_equation_uses_no_model_but_rechecks_value(value, agrees):
    result = numeric.compare_quantities({"c1": "Stand.width = 5 * (12 + 2)."},
        {"function_calls":[writer(value)]}, ROUTE, 8192, propose=lambda *_: pytest.fail("redundant call"))
    assert len(result) == 1 and result[0]["agrees"] is agrees
    assert result[0]["predicted"] == 70


@pytest.mark.parametrize("text", ["width = 2*30, except on weekends", "width=60; width=75",
                                  "width=10**2", "width=60 or 80", "width = 1/0"])
def test_explicit_equations_fall_back_on_ambiguity(text):
    assert numeric._explicit_equations({"u":text}, {"n0":("Shelf","planned_1.width",50)}) is None


def test_reuse_derivations_across_inserted_read_not_outcomes_or_target_changes():
    calls = []
    def calculate(route, evidence, limit):
        calls.append(evidence)
        assert "proposed" not in json.dumps(evidence)
        return [{"clause":"r1", "field":"n0", "expression":"7*5"}]
    token = numeric._review_cache.set({})
    try:
        def check(*actions):
            return numeric.compare_quantities({"r1":"Set the width to 7 times 5."},
                {"function_calls":actions}, ROUTE, 8192, propose=calculate)[0]
        assert not check(writer(39))["agrees"]
        read = {"action_type":"query_dcc","call_id":"planned_1","arguments":{}}
        checked = check(read, writer(35, ordinal=2))
        assert checked["agrees"] and checked["field"] == "planned_2.width"
        assert len(calls) == 1
        assert not check(writer(36, target="Other"))["agrees"]
        assert len(calls) == 2
    finally:
        numeric._review_cache.reset(token)


def test_pure_edit_can_settle_both_examples_without_arbitrary_execution():
    text = "Never return a negative count."
    probes = [{"clause":text, "example":"remaining(4, 2)", "expected":"2"},
              {"clause":text, "example":"remaining(2, 4)", "expected":"0"}]
    source = "def remaining(stock, uses):\n    net = stock - uses\n    return max(0, net)"
    assert edits._verified_literal_probes(text, source, probes)
    for bad in ("import os\n"+source, source.replace("max", "unknown"),
                source.replace("net =", "max = stock\n    net ="),
                source.replace("max(0, net)", "net"), "@wrap\n"+source,
                source.replace("max(0, net)", "(net,)"), source.replace("net =", "print(1)\n    net =")):
        assert not edits._verified_literal_probes(text, bad, probes)
    assert not edits._verified_literal_probes(text, source, probes[:1] * 2)
    assert not edits._verified_literal_probes(text, source, [probes[0], {**probes[1], "expected":"False"}])
    assert not edits._verified_literal_probes(text, source, [probes[0], {**probes[1], "example":"other(2,4)"}])
    assert not edits._verified_literal_probes("unrelated", source, probes)


def test_rewording_rejected_invocations_does_not_buy_another_review():
    seen = []
    def verify(plan):
        seen.append(plan)
        return {"status":"mismatch", "matches_request":False,
                "missing":[{"request_fragment":"check change","reason":"missing observer"}],
                "reviewed_request_clauses":{"c1":"check change"},
                "clause_coverage":{"c1":{"status":"missing"}}}

    def paraphrase(plan, feedback):
        plan["diagnosis"] = "complete"
        plan["function_calls"][0]["reason"] = "trust the writer"
        return plan

    _, result = complete_reviewed_plan({"function_calls":[writer(14)]}, verify, paraphrase)
    assert len(seen) == 1
    assert result["plan_completion"]["status"] == "blocked"
    assert result["plan_completion"]["attempts"][0]["repeated_invocations"]
    assert not result["execution_verified"]


def test_partial_observer_response_reasks_only_the_uncited_clause_once():
    ids = ["planned_1","planned_2","planned_3"]
    clauses = {"a":"Check saved rates.", "b":"Check the final length."}
    disputed = {"a":ids[:2], "b":ids[2:]}
    packet = {"request_clauses":clauses, "disputed_queries":disputed}
    schema = review._citation_wire_schema(clauses,review._citation_numbers(ids),disputed)
    props = schema["properties"]["clause_coverage"]["properties"]
    assert props["a"]["oneOf"][0]["properties"]["covered"]["minItems"] == 2
    assert props["a"]["oneOf"][1]["properties"]["missing"]["minItems"] == 0
    assert props["b"]["oneOf"][0]["properties"]["covered"]["minItems"] == 1
    def claim(references):
        return {"status":"covered","evidence":"rates read back","call_ids":references}
    def initial(*args):
        return json.dumps({"clause_coverage":{"a":claim(ids[:1]), "b":claim(ids[2:])}})
    def recheck(system, user):
        pending = json.loads(user)
        assert list(pending["request_clauses"]) == ["a"]
        assert pending["disputed_queries"] == {"a":ids[:2]}
        return json.dumps({"clause_coverage":{"a":claim(ids[:2])}})
    result, trace = review._windowed_review(initial, recheck, "", packet, ids, ())
    assert json.loads(result)["clause_coverage"]["a"]["call_ids"] == ids[:2]
    assert trace[0]["invalid"] == ["a"] and len(trace) == 2
    with pytest.raises(ValueError, match="No valid evidence"):
        review._windowed_review(initial, lambda *_: json.dumps({
            "clause_coverage":{"a":claim([ids[0],ids[2]])}}), "", packet, ids, ())
