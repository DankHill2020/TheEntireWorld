"""Cross-provider revision and execution boundaries, with no models or host sessions."""
from copy import deepcopy
import json

import pytest

from tech_connector.services.action_execution_engine import ActionExecutionEngine
from tech_connector.services.prompt.plan_completion_service import complete_reviewed_plan
from tech_connector.services.prompt.revision_bindings import carry_forward, rebind_positions
from tech_connector.services.task_graph import merge_repair


@pytest.mark.parametrize("host", ["unreal", "tech_connector", "maya", "blender", "other"])
def test_nested_scope_is_compared_after_all_repair_deltas(host):
    items = [{"target": "left", "settings": {"gain": 2}},
             {"target": "right", "settings": {"gain": 4}}]
    action = {"id": "adjust", "args": {"host": host, "operation": "edit",
              "params": {"batch": {"items": items}}}}
    before = deepcopy(action)
    revised = deepcopy(items)
    revised[0]["settings"]["gain"] = 0.5
    apply = ActionExecutionEngine()._apply_repair
    patch = {"params": {"batch": {"items": revised}}}
    assert apply(action, {"args": patch})["args"]["params"]["batch"]["items"] == revised
    for params in (None, {"batch": []}, {"batch": {"items": revised[:1]}},
                   {"batch": {"items": revised[::-1]}},
                   {"batch": {"items": [*revised, {"target": "extra"}]}},
                   {"batch": {"items": [dict(revised[0], path="elsewhere"), revised[1]]}}):
        with pytest.raises(ValueError, match="approved"):
            apply(action, {"action": {"input": patch}, "args": {"params": params}})
    assert action == before


def test_native_normalization_allows_a_value_fix_but_protects_lookups_and_rollback():
    from tech_connector.services.dcc.native_api_catalog_service import validate_native_transaction

    steps = [
        {"id": "node", "action": "call", "path": "bpy.data.objects.get",
         "args": ["Surface"], "read_only": True},
        {"action": "set", "target_ref": "node", "member": "scale", "value": [2, 2],
         "rollback": [{"action": "set", "target_ref": "node", "member": "scale", "value": [1, 1, 1]}]},
        {"action": "get", "target_ref": "node", "member": "scale",
         "expect": {"op": "approx", "value": [2, 2, 2]}},
    ]
    action = {"args": {"host": "blender", "operation": "native_api.transaction",
                       "params": {"session_port": 4271, "steps": steps}}}
    def revise(new):
        return merge_repair(action, {"args": {"params": {"steps": new}}})

    corrected = validate_native_transaction("blender", deepcopy(steps))
    corrected[1]["value"].append(2)
    assert revise(corrected)["args"]["params"]["steps"][1]["value"] == [2, 2, 2]
    assert steps[1]["value"] == [2, 2]
    for index, delta in [(0, {"path": "bpy.data.meshes.get"}), (0, {"args": ["Other"]}),
                         (0, {"args": [1, "Surface"]}), (1, {"rollback": []}),
                         (1, {"member": "location"}), (2, {"expect": {"op": "truthy"}})]:
        candidate = deepcopy(corrected)
        candidate[index].update(delta)
        with pytest.raises(ValueError, match="approved"):
            revise(candidate)


def call(operation, action="query_dcc", **fields):
    return dict(action_type=action, arguments={"operation": operation}, **fields)


@pytest.mark.parametrize("action,prefix", [("query_dcc", "planned"), ("mcp_read_tool", "mcp")])
def test_shared_unresolved_citation_does_not_invalidate_an_unchanged_producer(action, prefix):
    first = prefix + "_1"
    second = prefix + "_2"
    before = [call("collect", action),
              call("inspect", action, depends_on=[first], check_ids=["check-height"])]
    coverage = {"a": {"status": "covered", "call_ids": [second]},
                "b": {"status": "missing", "call_ids": [first]}}
    revision = [call("inventory", action), call("collect", action), call("inspect", action)]
    revised = carry_forward(before, revision, coverage)
    assert revised[-1]["depends_on"] == [second]
    assert revised[-1]["check_ids"] == ["check-height"]
    assert "depends_on" not in revision[-1]
    with pytest.raises(ValueError, match="Restore"):
        carry_forward(before, [*revision[:2], call("unrelated", action)], coverage)


def test_actual_producer_replacement_rechecks_descendants_without_transplanting_stale_proof():
    original = [call("outdated"), call("inspect", depends_on=["planned_1"], check_ids=["old"]),
                call("independent", check_ids=["retain"])]
    proposal = [call("updated"), call("inspect", check_ids=["different"]), call("independent")]
    coverage = {"a": {"status": "covered", "call_ids": ["planned_2", "planned_3"]},
                "b": {"status": "contradicted", "call_ids": ["planned_1"]}}
    result = carry_forward(original, proposal, coverage)
    assert result[:2] == proposal[:2]
    assert result[-1]["check_ids"] == ["retain"]


def test_conditions_follow_moved_owners_without_rewriting_host_data():
    host_data = {"conditional_on": "planned_1"}
    row = call("follow", conditional_on="planned_1", metadata={"conditional_on": "planned_1"},
               dependencies=("planned_1",), depends_on="planned_1")
    row["arguments"]["payload"] = host_data
    moved, = rebind_positions([row], {"planned_1": "planned_3"})
    assert moved["conditional_on"] == moved["metadata"]["conditional_on"] == "planned_3"
    assert moved["dependencies"] == ("planned_3",) and moved["depends_on"] == "planned_3"
    assert moved["arguments"]["payload"] == host_data == {"conditional_on": "planned_1"}
    with pytest.raises(ValueError, match="Missing dependency"):
        rebind_positions([{"metadata": {"conditional_on": "planned_1"}}], {})
    with pytest.raises(ValueError, match="Restore"):
        carry_forward([call("classify"), call("run", conditional_on="planned_1")],
                      [call("classify"), call("run")],
                      {"clause": {"status": "covered", "call_ids": ["planned_2"]}})


def test_scalar_dependency_keeps_its_whole_id_and_boolean_is_not_a_citation():
    coverage = {"a": {"status": "covered", "call_ids": ["planned_2"]}}
    previous = [call("list"), call("inspect", depends_on="planned_1")]
    proposal = [call("list"), call("inspect")]
    assert carry_forward(previous, proposal, coverage)[1]["depends_on"] == ["planned_1"]
    previous[1]["inspection_source_calls"] = [1]
    proposal[1]["inspection_source_calls"] = [True]
    with pytest.raises(ValueError, match="inspection binding"):
        carry_forward(previous, proposal, coverage)


def test_review_cannot_accept_a_repair_that_swaps_a_covered_consumer():
    original = {"function_calls": [call("measure"), call("compare", depends_on=["planned_1"])]}
    reviews = []
    def verify(candidate):
        reviews.append(candidate)
        assert candidate == original, "An unrelated replacement reached the verifier"
        return {"status": "mismatch", "matches_request": False,
                "reviewed_request_clauses": {"a": "Compare.", "b": "Publish."},
                "clause_coverage": {"a": {"status": "covered", "call_ids": ["planned_2"]},
                                    "b": {"status": "missing", "call_ids": ["planned_1"]}}}

    def revise(previous, feedback):
        return {"function_calls": [call("measure"), call("publish")]}

    best, verdict = complete_reviewed_plan(original, verify, revise)
    assert reviews == [original] and best == original and not verdict["matches_request"]


@pytest.mark.parametrize("kind", ["query_dcc", "mcp_read_tool"])
def test_completed_query_without_proof_is_unverified_and_cannot_borrow_a_sibling_check(kind):
    from tech_connector.services.execution_progress import execution_progress, outcome_summary

    graph = {"actions": [{"id": "sample", "type": kind}],
             "planning_review": {"coverage": [{"clause_id": "read", "call_ids": ["sample"]}]}}
    results = {"sample": {"ok": True}}
    pending = execution_progress(graph, results, {})
    assert pending["requirements"]["read"]["state"] == "pending"
    progress = execution_progress(graph, results, {"sample": {"status": "completed"}})
    clause = progress["requirements"]["read"]
    assert clause["state"] == "unverified" and clause["unresolved"] == ["sample"]
    clause["observations"].append("different_check")
    assert outcome_summary(graph, "completed", progress)["unobserved_requirements"] == ["read"]
    assert clause["state"] == "unverified"


@pytest.mark.parametrize("citation", [3, 2, 7, True, 3.0, "3"])
def test_retry_preserves_eligible_wire_ids_but_never_maps_guards_or_invalid_ids(monkeypatch, citation):
    from tech_connector.services import llm_router_service as router
    from tech_connector.services.prompt import prompt_plan_verification_service as review

    packet = {"request_clauses": {"a": "Read the bounds."}, "review_feedback": "Check the source.",
              "recheck_source_evidence": True, "automatic_preconditions_only": ["planned_2"],
              "candidate_plan": {"function_calls": [{"call_id": f"planned_{n}"} for n in (1, 2, 3)]}}

    def reply(**options):
        row = options["response_format"]["properties"]["clause_coverage"]["properties"]["a"]
        assert "call_ids" in row["oneOf"][0]["required"]
        return json.dumps({"clause_coverage": {"a": {"covered": [citation], "evidence": "Read bounds"}}})

    monkeypatch.setattr(router, "generate_llm_response", reply)
    with router.locked_model_provider_route(router.LLMProviderRoute("llamacpp", "test")):
        response = review._default_model_query("Review", json.dumps(packet), guarded=True)

    def validate():
        return review._normalize_verdict(json.loads(response), request_clauses=packet["request_clauses"],
                                         call_ids=["planned_1", "planned_3"])
    if type(citation) is int and citation == 3:
        assert validate()["clause_coverage"]["a"]["call_ids"] == ["planned_3"]
    else:
        with pytest.raises(ValueError):
            validate()
