"""A transport page is not a plan or a measure of real progress."""
from __future__ import annotations

import pytest

from tech_connector.services import host_mcp_facade_service as facade
from tech_connector.services.prompt import prompt_context_request_service as reads
from tech_connector.services.prompt import prompt_execution_context_service as planner
from tech_connector.services.dcc import native_api_catalog_service as catalog


@pytest.mark.parametrize("host,root", [("maya","maya.cmds"), ("blender","bpy.types"), ("unreal","unreal")])
@pytest.mark.parametrize("defect", [None, "duplicate", "session"])
def test_pages_are_ordered_and_bound_or_not_cached(monkeypatch, host, root, defect):
    worker = facade.HostMcpFacade(host, bridge=object())
    worker.selected_port = 4321
    pages = []
    monkeypatch.setattr(catalog, "native_api_schemas_source", list)
    def inspect(page, timeout):
        pages.append((page,timeout))
        results = [{"path":path, "ok":True, "native_api":{
            "schema":"tech_connector.native_api_schema.v1","path":path}} for path in page]
        if len(pages) == 2:
            if defect=="duplicate":
                results[0] = results[-1]
            if defect=="session":
                worker.selected_port = 1234
        return {"schema":"tech_connector.native_api_schemas.v1", "results":results}
    monkeypatch.setattr(worker, "_execute_native_inspection", inspect)
    names = [root+".Item"+str(i) for i in range(49)]
    reply = worker.native_api_schemas([*names,names[0]])
    if defect:
        assert not reply["ok"] and len(pages)==2, reply
        assert worker._native_schema_cache == {}
        return
    assert reply["ok"], reply
    assert [len(p) for p, _ in pages] == [16,16,16,1]
    assert 0 < pages[-1][1] <= pages[0][1] <= 20
    assert [r["native_api"]["path"] for r in reply["results"]] == names
    assert worker.native_api_schemas(names)["cache_hits"] == 49
    assert len(pages) == 4


def test_registered_inspections_keep_all_requests_with_explicit_failures(tmp_path):
    requests = [{"kind":"dcc_registered_inspection","host":"tech_connector","target":"editor.properties",
                 "params":{"asset_id": f"Asset{i}"}} for i in range(39)]
    facts = {"project_root":str(tmp_path)}
    failed = reads.read_registered_inspection_context(requests,facts=facts,budget_seconds=0)
    assert len(failed)==39 and all(not row["read_completed"] for row in failed.values())
    assert not reads.confirmed_prerequisites([{"kind":"dcc_registered_inspection",
        "source":"live_registered_inspection","value":v} for v in failed.values()])


def test_batch_expansion_preserves_all_native_definitions(monkeypatch):
    requests = [{"kind":"dcc_native_api_schema","host":"unreal","target":"unreal.Item"+str(i),
                 "session_port":2134} for i in range(40)]
    def fetch(rows, **kw):
        return {("unreal",2134,r["target"]):({"ok":True,"native_api":{"path":r["target"]}},2134)
                for r in rows}
    monkeypatch.setattr(reads, "read_native_schema_context", fetch)
    candidates = planner.expand_prompt_context_candidates([],requests,prompt="Inspect the interfaces",
                                                         facts={"host_hint":"unreal"})
    assert [c["metadata"]["path"] for c in candidates] == [r["target"] for r in requests]
    assert len(reads.confirmed_prerequisites(candidates))==len(requests)


@pytest.mark.parametrize("progress", ["new", "noise", "failure"])
def test_only_new_successful_observations_advance_preflight(monkeypatch, tmp_path, progress):
    generated=[]
    def propose(packet):
        index = len(generated)
        generated.append(index)
        step = {"step_id":"s1","objective":"Inspect the referenced type","action":"inspect"}
        if index<4:
            return {"primary_route":"action_graph","interpreted_request":"Inspect the referenced type",
                    "host":"unreal","function_calls":[], "steps":[step],
                    "context_requests":[{"kind":"dcc_native_api_schema","host":"unreal",
                                         "target":"unreal.Source"+str(index)}]}
        return {"primary_route":"action_graph","interpreted_request":"Inspect the level",
                "host":"unreal","steps":[step],"context_requests":[],
                "function_calls":[{"action_type":"query_dcc","arguments":{"host":"unreal",
                    "operation":"level.inspect_actor","params":{"query":"Target"}}}]}
    def expand(candidates, requests, **kw):
        if requests[0]["kind"] != "dcc_native_api_schema":
            return candidates
        target = "unreal.Source0" if progress=="noise" else requests[0]["target"]
        return [*candidates,{"kind":"dcc_native_api_schema","source":"live_native_api",
            "metadata":{"path":target,"host":"unreal","session_port":1234},
            "value":{"ok":progress!="failure","native_api":{"path":target},"timestamp":len(generated)}}]
    monkeypatch.setattr(planner,"_cached_planning_model_json",propose)
    monkeypatch.setattr(planner,"expand_prompt_context_candidates",expand)
    plan,_ = planner.plan_prompt_with_context("Inspect the referenced object",
        {"host":"unreal","primary_route":"dcc_execute","mutation_requested":False,
         "live_host_execution_requested":True}, {}, {}, [], {}, {"settings":{}, "project_root":str(tmp_path)})
    if progress=="new":
        assert len(generated)==5, plan
        assert sum(r.get("new_prerequisites",0) for r in plan["preflight_history"])==4
        assert plan["function_calls"] and not plan.get("planning_failure"), plan
    else:
        assert 1 < len(generated)<5 and not plan["function_calls"], plan
