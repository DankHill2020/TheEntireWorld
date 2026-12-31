"""Offline request anchors and preservation, independent of model proposals."""
from types import SimpleNamespace
import pytest

from tech_connector.api import prepare_recoverable_submission
from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.submission_recovery import reconcile


@pytest.fixture
def setup(tmp_path,monkeypatch):
    from tech_connector.models import constants
    monkeypatch.setattr(constants,"HISTORY_DIR",tmp_path)
    root = str(tmp_path)
    api = open_editor_api(root)
    owner = api.create_asset("tc.material","Wall",properties={"roughness":0.25,"metallic":0.1}).asset_id
    def prepare(goal, values, target=owner):
        clauses = dict(enumerate(goal.split(" and ")))
        clauses = {str(i):s for i,s in clauses.items()}
        graph = {"goal":goal,"host_session_snapshot":{"host":"tech_connector","project_dir":root},
                 "planning_review":{"reviewed_request_clauses":clauses,
                    "coverage":[dict(clause_id=k,request=v,status="covered",call_ids=["edit"]) for k,v in clauses.items()]},
                 "actions":[{"id":"edit","type":"execute_dcc","args":{"host":"tech_connector",
                     "operation":"editor.set_properties","params":{"asset_id":target,"values":values}}}]}
        result = prepare_recoverable_submission(graph,project_root=root)
        context = engine.ExecutionContext(project_root=root,approved=True,policy=result["policy"])
        return result,context
    return api,owner,prepare


@pytest.mark.parametrize("host,op,params",[
    ("unreal","asset.set_reflected_property",{"asset_path":"/Game/Patch","property_name":"gain","value":2}),
    ("houdini","node.set_parm",{"node_path":"/obj/patch","parm_name":"gain","value":2}),
])
@pytest.mark.parametrize("drift",[True,False])
def test_scalar_host_protection(tmp_path,monkeypatch,host,op,params,drift):
    from tech_connector.models import constants
    monkeypatch.setattr(constants,"HISTORY_DIR",tmp_path)
    graph = {"goal":"Set gain to 2 and keep offset unchanged",
        "host_session_snapshot":{"host":host,"pid":9},"dcc_session_ports":{host:8301},
        "actions":[{"id":"write","type":"execute_dcc","args":{"host":host,"operation":op,"params":params}}]}
    state = {"gain":0,"offset":-1}
    def send(action,ctx,**kw):
        args = action["args"]
        p = args["params"]
        mutating = action["type"]=="execute_dcc"
        if mutating:
            state["gain"] = p["value"]
            if drift:
                state["offset"] += 1
            data = {**p,"changed":True}
        elif host=="unreal":
            field = p["property_names"][0]
            data = {"asset_path":p["asset_path"],"properties":[{"name":field,"typed_value":state[field]}]}
        else:
            data = {**p,"value":state[p["parm_name"]]}
        return engine._synchronous_dcc_receipt(host,args["operation"],data,mutating=mutating,session_port=8301)
    monkeypatch.setattr(engine,"_handle_execute_dcc",send)
    sessions = lambda:{"sessions":[{"ok":True,"port":8301,"pid":9}]}
    result = prepare_recoverable_submission(graph)
    assert result["ready"],result["errors"]
    ctx = engine.ExecutionContext(approved=True,policy=result["policy"],
        services={"host_mcp_facade_factory":lambda _:SimpleNamespace(sessions=sessions)})
    report = engine.ActionExecutionEngine().execute_plan(result["graph"],ctx)
    assert state["gain"] == 2, report["validation"]["errors"]
    assert report["acceptance"]["verified"] is (not drift),report["outcome"]
    assert report["outcome"]["request_evidence"] == ("discrepancy" if drift else "constraints_observed"), [(k,v.get("error"),v.get("status")) for k,v in report["results"].items()]
    assert reconcile(engine.ActionExecutionEngine(),result["graph"],ctx,result["submission_id"])["status"] == (
        "reconciliation_required" if drift else "postconditions_observed")


GOAL = "Set Wall roughness to 0.65 and keep metallic unchanged at 0.1"


@pytest.mark.parametrize("values",[{"roughness":0.35},{"roughness":0.65,"metallic":0.8},{"metallic":0.2}])
def test_wrong_proposal(setup,values):
    api,owner,prepare = setup
    result,ctx = prepare(GOAL,values)
    assert not result["ready"] and result["errors"]
    assert api.properties(owner)["roughness"] == 0.25


def test_preserve_and_reconcile(setup):
    api,owner,prepare = setup
    result,ctx = prepare(GOAL,{"roughness":0.65})
    assert result["ready"], result["errors"]
    graph = result["graph"]
    report = engine.ActionExecutionEngine().execute_plan(graph,ctx)
    assert report["acceptance"]["verified"], report["validation"].get("errors")
    assert report["outcome"]["request_evidence"] == "constraints_observed"
    assert reconcile(engine.ActionExecutionEngine(),graph,ctx,result["submission_id"])["status"] == "postconditions_observed"
    ctx.policy["original_prompt"] = GOAL + ". Review the history."
    assert reconcile(engine.ActionExecutionEngine(),graph,ctx,result["submission_id"])["status"] == "scope_mismatch"
    ctx.policy["original_prompt"] = GOAL
    api.set_properties(owner,{"metallic":0.2})
    assert reconcile(engine.ActionExecutionEngine(),graph,ctx,result["submission_id"])["status"] == "reconciliation_required"
    assert engine.ActionExecutionEngine().execute_plan(graph,ctx)["status"] == "blocked"
    assert api.properties(owner)["metallic"] == 0.2


def test_preflight_checks_identity_and_original(setup):
    api,owner,prepare = setup
    for goal in (GOAL.replace("Wall","Door"),GOAL.replace("0.1","0.8"),
                 "Set roughness to 0.65 on Door", "Set W_all roughness to 0.65"):
        p,c = prepare(goal,{"roughness":0.65})
        report = engine.ActionExecutionEngine().execute_plan(p["graph"],c)
        assert report["status"] == "preflight_failed"
        assert api.properties(owner)["roughness"] == 0.25


def test_unrelated_state_drift(setup,monkeypatch):
    api,owner,prepare = setup
    p,c = prepare("Change exposure to -2 and keep everything else unchanged",{"exposure":-2})
    send = engine._handle_execute_dcc
    def change(action,*a,**kw):
        receipt = send(action,*a,**kw)
        if action["type"]=="execute_dcc":
            api.set_properties(owner,{"metallic":0.9})
        return receipt
    monkeypatch.setattr(engine,"_handle_execute_dcc",change)
    report = engine.ActionExecutionEngine().execute_plan(p["graph"],c)
    assert api.properties(owner)["metallic"] == 0.9
    assert not report["acceptance"]["verified"]
    assert report["outcome"]["state"]=="reconciliation_required"
    assert reconcile(engine.ActionExecutionEngine(),p["graph"],c,p["submission_id"])["status"]=="reconciliation_required"


def test_multiple_preserved_fields(setup):
    _,_,prepare = setup
    p,_ = prepare("Change gain to 2 and keep roughness and metallic unchanged",{"gain":2,"metallic":0.8})
    assert not p["ready"] and "protected field" in str(p["errors"])


def test_split_edits_share_preservation_scope(setup):
    api,owner,prepare = setup
    result,_ = prepare("Set roughness to 0.5",{"roughness":0.5})
    graph = result["graph"]
    graph.pop("planning_review")
    graph["goal"] = "Set roughness to 0.5 and exposure to -1 and keep everything else unchanged"
    graph["actions"] = [graph["actions"][0],{"id":"more","type":"execute_dcc","depends_on":["edit"],
        "args":{"host":"tech_connector","operation":"editor.set_properties",
                "params":{"asset_id":owner,"values":{"exposure":-1}}}}]
    ctx = engine.ExecutionContext(project_root=graph["host_session_snapshot"]["project_dir"],approved=True)
    report = engine.ActionExecutionEngine().execute_plan(graph,ctx)
    assert report["outcome"]["request_evidence"] == "constraints_observed", report["validation"].get("errors")
    assert api.properties(owner)["metallic"] == 0.1


def test_bypass_preparation(setup):
    api,owner,prepare = setup
    p,c = prepare("Set roughness to 0.35",{"roughness":0.35})
    c.policy = {"original_prompt":GOAL}
    report = engine.ActionExecutionEngine().execute_plan(p["graph"],c)
    assert report["status"]=="rejected" and api.properties(owner)["roughness"]==0.25

