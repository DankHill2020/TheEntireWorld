"""Shared plan review must work with imperfect small-model responses."""
import json

import pytest

from tech_connector.services.prompt.prompt_plan_verification_service import (
    _request_review_clauses, request_units, verify_prompt_plan_alignment, planning_block_reason,
)
from tech_connector.services.development_project_service import DevelopmentProjectService


def _claim(system, wire):
    packet = json.loads(wire)
    candidate = packet["candidate_plan"]
    ids = [call["call_id"] for call in candidate.get("function_calls", [])]
    refs = {"call_ids":ids} if ids else {"step_ids":["step_1"]}
    return json.dumps({"clause_coverage":{k:{"status":"covered","evidence":"Proposed by the plan.", **refs}
                                          for k in packet["request_clauses"]}})


@pytest.mark.parametrize("request_text,steps",[
    ("After archiving, clear the queue.", ["Clear the queue.", "Archiving the jobs."]),
    ("Compress before sending.", ["Sending the files.", "Compress the archive."]),
    ("Export only after the render succeeds.", ["Export the asset.", "Render the frames."]),
])
def test_optimistic_review_cannot_reverse_dependencies(request_text,steps):
    def review(system, wire):
        raw = json.loads(_claim(system,wire))
        for row in raw["clause_coverage"].values():
            row["step_ids"] = ["step_1","step_2"]
        return json.dumps(raw)
    for proposed,valid in ((steps,False),(steps[::-1],True)):
        result = verify_prompt_plan_alignment(request_text, {"operation_plan":{"steps":proposed}},
                                             model_query=review, require_clause_evidence=True)
        assert result["matches_request"] is valid, result


def test_task_graph_is_not_proof_and_evidence_is_local_to_requirement():
    from tech_connector.services.reasoning.semantic_execution_contract_service import (
        build_requirement_fulfillment_links, build_requirement_verification_chunks)
    chunks = build_requirement_verification_chunks("Check the archive.", semantic_contract={
        "goal":"Check the archive.", "constraints":["Keep the permission bits."]},
        task_graph={"goals":[{"objective":"Check the archive."}]})
    assert len(chunks)==2 and not any(row["evidence_score"] for row in chunks)
    links = build_requirement_fulfillment_links(chunks, validation_evidence=[
        {"ok":True}, {"passed":True,"requirement_id":chunks[0]["id"]},
        {"ok":False,"requirement_ids":[chunks[1]["id"]]}])
    assert [row["status"] for row in links]==["validated","unverified"]
    assert [len(row["validation_evidence"]) for row in links]==[1,1]
    assert all(row["status"]=="unfulfilled" for row in
               build_requirement_fulfillment_links(chunks,validation_evidence=[{"passed":True}]))


def test_literal_plan_checks_same_argument_invariant_without_second_model():
    from tech_connector.services.prompt.prompt_plan_verification_service import review_compiled_invocations
    plan = {"function_calls":[{"action_type":"mcp_call_tool","arguments":{
        "server":"reporting","tool":"summarize","arguments":{"precision":2}}}]}
    assert review_compiled_invocations("Set precision=2.",plan)["matches_request"]
    assert not review_compiled_invocations("Set precision=3.",plan)["matches_request"]


def test_outline_repair_cannot_request_execution_or_overwrite_calls(monkeypatch):
    from tech_connector.services.prompt import prompt_execution_context_service as planner
    review={"status":"mismatch","missing":[{"request_fragment":"measure cost"}],
            "reviewed_request_clauses":{"c1":"measure cost"}}
    plan={"steps":[{"step_id":"s1","objective":"gather timings"}], "execution_requested":True}
    def revise(system, packet, **kwargs):
        assert packet["unmet"]==review["missing"]
        return {"steps":[{"objective":"Measure", "success_condition":"Include observed timings"}]}
    monkeypatch.setattr(planner,"_model_json",revise)
    fixed=planner._repair_review_steps("measure cost",plan,review,{})
    assert not fixed["function_calls"] and not fixed["execution_requested"]
    assert plan["steps"][0]["step_id"]=="s1"
    assert not planner._repair_review_steps("measure cost",{**plan,"function_calls":[{}]},review,{})
    monkeypatch.setattr(planner,"_model_json",lambda *a, **kw:{"steps":[],"function_calls":[{}]})
    assert not planner._repair_review_steps("measure cost",plan,review,{})


def test_stale_verdict_cannot_authorize_new_arguments():
    plan = {"function_calls":[{"action_type":"query_dcc", "arguments":{
        "host":"maya", "operation":"scene.development_context", "params":{}}}]}
    plan["request_plan_verification"] = verify_prompt_plan_alignment("Inspect the selection.", plan,
        model_query=_claim,require_clause_evidence=True)
    assert not planning_block_reason(plan)
    plan["function_calls"][0]["arguments"]["params"]["targets"]=["Unrelated"]
    assert "changed after review" in planning_block_reason(plan)


def test_read_citation_cannot_cover_requested_edit():
    plan = {"requires_project_mutation":True, "function_calls":[
        {"action_type":"query_dcc","arguments":{"host":"unreal","operation":"material.inspect",
          "params":{"asset_path":"/Game/Preview/M"}}},
        {"action_type":"execute_dcc","arguments":{"host":"unreal","operation":"material.create_parameterized_pbr",
          "params":{"asset_path":"/Game/Preview/M"}}}]}
    def cite_read(system, wire):
        raw=json.loads(_claim(system,wire))
        raw["clause_coverage"]["c1"]["call_ids"]=["planned_1"]
        return json.dumps(raw)
    result=verify_prompt_plan_alignment("Create a material.", plan, model_query=cite_read)
    assert result["status"]=="mismatch" and "reads" in result["missing"][0]["reason"]


def test_shared_source_boundaries():
    text = '1. set the title to "A. B".\n2. end at 3.5. inspect it.\n- keep e.g. the source.'
    assert list(request_units(text)) == ['1. set the title to "A. B".', "2. end at 3.5.",
                                         "inspect it.", "- keep e.g. the source."]
    assert list(_request_review_clauses("In Maya, inspect the camera.").values()) == ["In Maya, inspect the camera."]
    assert len(_request_review_clauses("Create an asset and then connect a node. Inspect the result.")) >= 3


def test_unmerged_requirements_retry_only_unsubstantiated_ids():
    text = " ".join(f"Preserve entry {index}." for index in range(37))
    attempts = []

    def review(system, wire):
        packet = json.loads(wire)
        assert "function_calls" not in packet["candidate_plan"]
        assert packet["request"] == text
        attempts.append(list(packet["request_clauses"]))
        response = json.loads(_claim(system, wire))
        rows = response["clause_coverage"]
        if "c8" in rows and len(rows)>1:
            rows["c8"]["step_ids"] = ["step_999"]
        if "c37" in rows:
            rows["c37"].update(status="missing", evidence="No retention step for entry 36.")
        return json.dumps(response)

    result = verify_prompt_plan_alignment(text, {"operation_plan":{"steps":["Retain entries zero through 35."]}},
        model_query=review, fallback_model_query=review, require_clause_evidence=True)
    assert result["status"] == "mismatch", result
    assert attempts[2] == ["c8"]
    assert sum(map(len,attempts)) == 38
    assert len(result["covered"]) == 36
    assert result["missing"][0]["request_fragment"] == "Preserve entry 36."
    assert planning_block_reason({"request_plan_verification":result})


@pytest.mark.parametrize("target",["blender", "maya", "unreal"])
def test_optimistic_critic_cannot_substitute_other_host(target):
    other = "maya" if target != "maya" else "blender"
    plan = {"function_calls":[{"action_type":"query_dcc","arguments":{
        "host":other, "operation":"scene.development_context", "params":{}}}]}
    result = verify_prompt_plan_alignment(f"In {target}, inspect the workspace.", plan,
        model_query=_claim, require_clause_evidence=True)
    assert result["status"] == "mismatch" and "host" in result["missing"][0]["reason"]
    assert not result["covered"]


@pytest.mark.parametrize("actual,valid",[(0.45, True), (0.44,False), (False,False)])
def test_check_invocation_not_explanation(actual,valid):
    candidate = {"requires_project_mutation":True, "function_calls":[{"action_type":"execute_dcc",
        "reason":"Set roughness=0.45", "arguments":{"host":"unreal",
        "operation":"material.create_parameterized_pbr", "params":{"asset_path":"/Game/X","roughness":actual}}}]}
    result = verify_prompt_plan_alignment("Create a material with roughness=0.45.", candidate, model_query=_claim)
    assert result["matches_request"] is valid, result


def test_mcp_scalar_types_and_exact_field_names():
    candidate = {"function_calls":[{"action_type":"mcp_call_tool", "arguments":{
        "server":"workspace", "tool":"configure", "arguments":{"enabled":1}}}]}
    result = verify_prompt_plan_alignment("Set enabled=true.", candidate, model_query=_claim,
                                          require_clause_evidence=True)
    assert result["status"]=="mismatch"


def test_long_classification_repair_retains_other_assignments(tmp_path):
    service = DevelopmentProjectService(tmp_path)
    attempts = []
    def classify(system,packet,**kwargs):
        ids = kwargs["response_schema"]["required"]
        attempts.append(ids)
        assert len(ids) <= 10
        return {key:"packaging" if key=="clause_4" and len(ids)>1 else "gameplay" for key in ids}
    prompt = " ".join(f"activate switch {i}." for i in range(34)) + "\n- never replace the source\n- test reset"
    result = service.suggest(prompt,host="unreal",model_json=classify,persist=False)
    assert result["ok"], result
    project = result["project"]
    assert attempts[1] == ["clause_4"]
    assert len(project["requirements"]) == 36
    assert [r["role"] for r in project["requirements"][-2:]] == ["CONSTRAINT","VALIDATION"]
    stages = project["stages"][:-1]
    assert all(len(s["checks"]) <= 5 for s in stages)
    assert all(s["host"] == "unreal" for s in stages)
    assert len({key for stage in stages for key in stage["requirement_ids"]}) == 36
    assert not list(tmp_path.rglob("*.json"))


def test_repeated_missing_classification_never_saves(tmp_path):
    calls = []
    def broken(system, packet, **kwargs):
        calls.append([r["id"] for r in packet["requirements"]])
        return {"clause_1":"gameplay"}
    result = DevelopmentProjectService(tmp_path).suggest("count visits. reset the counter.",host="unreal",
                                                          model_json=broken)
    assert not result["ok"] and "clause_2" in result["error"]
    assert calls == [["clause_1","clause_2"],["clause_2"],["clause_2"]]
    assert not list(tmp_path.rglob("*.json"))
