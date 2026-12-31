"""Independent request bindings across writers, assets and sessions."""
import pytest
from tech_connector.api import prepare_recoverable_submission
from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.request_postconditions import compile_request
from tech_connector.services.request_literals import facts
from tech_connector.services.submission_recovery import reconcile


@pytest.mark.parametrize("interrupted",[False,True])
def test_new_properties_recovered_by_destination(tmp_path,monkeypatch,interrupted):
    from tech_connector.models import constants
    from tech_connector.services.execution_journal import ExecutionJournal
    monkeypatch.setattr(constants,"HISTORY_DIR",tmp_path)
    root=str(tmp_path)
    action = dict(id="write",type="execute_dcc",args=dict(host="tech_connector",operation="editor.create_asset",
                  params=dict(name="Grain",type_id="tc.material",properties=dict(roughness=0.4))))
    graph = dict(goal="Create a material and set roughness to 0.4",actions=[action],
                 host_session_snapshot=dict(host="tech_connector",project_dir=root))
    prep = prepare_recoverable_submission(graph,project_root=root)
    assert prep["ready"],prep["errors"]
    ctx = engine.ExecutionContext(project_root=root,approved=True,policy=prep["policy"])
    if interrupted:
        checkpoint = ExecutionJournal.checkpoint
        def lose(self, position, action, state, **kwargs):
            if state=="acknowledged":
                raise OSError("lost write acknowledgement")
            checkpoint(self,position,action,state,**kwargs)
        monkeypatch.setattr(ExecutionJournal,"checkpoint",lose)
    report = engine.ActionExecutionEngine().execute_plan(prep["graph"],ctx)
    assert report["acceptance"]["verified"] is (not interrupted), report["outcome"]
    api = open_editor_api(root)
    record, = api.database.list_assets()
    def inspect():
        return reconcile(engine.ActionExecutionEngine(),prep["graph"],ctx,prep["submission_id"])
    result = inspect()
    assert result["status"]=="postconditions_observed",result
    assert result["writes_dispatched"]==0
    api.set_properties(record.asset_id,{"roughness":0.6})
    assert inspect()["status"]=="reconciliation_required"
    assert len(api.database.list_assets())==1


def test_reviewed_property_binding_requires_agreement(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from tech_connector.models import constants
    monkeypatch.setattr(constants,"HISTORY_DIR",tmp_path)
    name = "/mat/Slate"
    writer = dict(host="houdini",operation="material.assign",
        params=dict(node_path="/obj/House",material_path=name))
    reader = dict(host="houdini",operation="node.inspect_parameter",
        params=dict(node_path="/obj/House",parm_name="shop_materialpath"))
    checks = [{"path":"result.value","equals":name}]
    graph = dict(goal='Set material path to "/mat/Slate"',host_session_snapshot=dict(host="houdini",pid=42),
        dcc_session_ports={"houdini":7901},actions=[
        dict(id="assign",type="execute_dcc",args=writer),
        dict(id="read",type="query_dcc",args=reader,expected_outcomes=checks,depends_on=["assign"])])
    contract = dict(reader="read",write_args=writer,read_args=reader,target_fields={"node_path":"node_path"},
        expected_outcomes=checks,request_fields={"material_path":{"argument":"material_path","result":"result.value"}})
    def prepare():
        return prepare_recoverable_submission(graph,readback_contracts={"assign":contract})
    original = prepare()
    assert original["ready"],original["errors"]
    state = {"assigned":None}
    def send(action,context,**kw):
        args = action["args"]
        writing = action["type"]=="execute_dcc"
        if writing:
            state["assigned"] = args["params"]["material_path"]
        data = {**args["params"],"value":state["assigned"]}
        return engine._synchronous_dcc_receipt("houdini",args["operation"],data,mutating=writing,session_port=7901)
    monkeypatch.setattr(engine,"_handle_execute_dcc",send)
    ctx = engine.ExecutionContext(approved=True,policy=original["policy"],
        services={"host_mcp_facade_factory":lambda _:SimpleNamespace(sessions=lambda:{
            "sessions":[dict(pid=42,port=7901,ok=True)]})})
    report = engine.ActionExecutionEngine().execute_plan(original["graph"],ctx)
    assert report["acceptance"]["verified"],report["outcome"]
    assert report["outcome"]["request_evidence"]=="constraints_observed"
    state["assigned"] = "/mat/Glass"
    result = reconcile(engine.ActionExecutionEngine(),original["graph"],ctx,original["submission_id"])
    assert result["status"]=="reconciliation_required"
    assert state["assigned"]=="/mat/Glass"
    checks[0]["equals"] = "/mat/Brick"
    assert not prepare()["ready"]
    writer["params"]["material_path"] = "/mat/Brick"
    assert not prepare()["ready"]
    graph["goal"] = 'Set material path to "/mat/Brick"'
    assert prepare()["ready"]
    reader["params"]["node_path"] = "/obj/Other"
    assert not prepare()["ready"]


def test_no_additional_writes_in_closed_assignment_scope():
    action = property_action("tech_connector","asset","tint",0.2)
    graph = dict(goal="Please set tint to 0.2",actions=[action])
    assert compile_request(graph)[0]["assignment_scope"]
    graph["actions"].append(property_action("tech_connector","other","hidden",True,"extra"))
    with pytest.raises(ValueError,match="outside"):
        compile_request(graph)
    graph["actions"].pop()
    action["args"]["params"]["values"]["hidden"] = True
    with pytest.raises(ValueError,match="additional"):
        compile_request(graph)


def test_registered_conversion_on_final_state():
    from tech_connector.services.request_postconditions import observe
    graph = dict(goal="Set Pearl color to [1, 0.75, 0.5]",actions=[
        dict(id="shade",type="execute_dcc",requires_approval=True,args=dict(host="blender",
            operation="material.set_color",params=dict(material_name="Pearl",color=[1,0.75,0.5])))])
    rgba = [1,0.75,0.5,1.0]
    class Reader:
        def execute_plan(self,probe,ctx):
            return dict(status="completed",results={"observe":dict(ok=True,action_type="query_dcc",
                action_id="observe",raw_result=dict(ok=True,host="blender",operation="material.inspect",
                    status="completed",result={"color":rgba}))})
    checks = compile_request(graph)
    assert observe(Reader(),graph,engine.ExecutionContext(),checks,{}) == {}
    rgba[-1] = 0.5
    with pytest.raises(ValueError,match="Final state"):
        observe(Reader(),graph,engine.ExecutionContext(),checks,{})


@pytest.mark.parametrize("state,verified",[("checks_passed",True),("unverified",False),("executed",False)])
def test_dispatch_respects_independent_checks(monkeypatch,state,verified):
    from tech_connector.services.prompt.prompt_dispatch_service import DccExecutionRouteHandler
    from tech_connector.services.execution_acceptance import acceptance
    handler = DccExecutionRouteHandler()
    def dispatch(actions,*args):
        report = {"status":"completed","results":{actions[0]["id"]:{"ok":True,"status":"completed"}},
                  "outcome":{"state":state}}
        report["acceptance"] = acceptance(report)
        return report
    monkeypatch.setattr(handler,"_dispatch_graph",dispatch)
    result = handler._execute_supervised({"host":"maya","operation":"scene.move"},None)
    assert result["ok"] is verified
    if not verified:
        assert result["requires_inspection"] and not result["retryable"]
        assert result["status"] == "executed_unverified"
    query = handler._execute_supervised({"host":"maya","operation":"scene.snapshot","operation_mode":"query"},None)
    assert query["ok"]


def property_action(host, owner, field, value, key="edit"):
    if host == "unreal":
        op = "asset.set_reflected_property"
        params = dict(asset_path=owner,property_name=field,value=value)
    elif host == "houdini":
        op = "node.set_parm"
        params = dict(node_path=owner,parm_name=field,value=value)
    else:
        op = "editor.set_properties"
        params = dict(asset_id=owner,values={field:value})
    return dict(id=key,type="execute_dcc",requires_approval=True,
                args=dict(host=host,operation=op,params=params))


@pytest.mark.parametrize("host,folder",[("unreal","/Game"),("houdini","/obj")])
def test_values_cannot_select_targets(host,folder):
    a = property_action(host,folder+"/First","intensity",0.7,"a")
    b = property_action(host,folder+"/Second","intensity",0.2,"b")
    graph = dict(goal="Set First intensity to 0.7 and set Second intensity to 0.2",actions=[b,a])
    checks = compile_request(graph)
    assert [s["write"] for s in checks]==["a","b"]
    a["args"]["params"]["value"],b["args"]["params"]["value"] = 0.2,0.7
    with pytest.raises(ValueError,match="disagrees"):
        compile_request(graph)
    graph["goal"] = "Set intensity to 0.7"
    with pytest.raises(ValueError,match="Ambiguous"):
        compile_request(graph)


@pytest.mark.parametrize("host,owner",[("unreal","/Game/Wind"),("houdini","/obj/Cloud")])
def test_preservation_across_single_field_readers(host,owner):
    actions=[property_action(host,owner,"speed",1.25,"a"),property_action(host,owner,"spread",0,"b")]
    graph = dict(goal="Set speed to 1.25 and spread to 0, preserve seed and strength",actions=actions)
    checks = compile_request(graph)
    preserved = [c for c in checks if c.get("protected_paths")]
    assert len(preserved)==2
    assert all(owner in c["reader"]["params"].values() for c in preserved)
    graph["goal"] = "Set speed to 1.25 and spread to 0, don't touch spread"
    with pytest.raises(ValueError,match="protected field"):
        compile_request(graph)


@pytest.mark.parametrize("prompt",[
    "Adjust power to 3.75 dB", "Set power to 3.2 * frequency",
    "Set power to 3.42 seconds", "Set power to 3.21%"])
def test_incomplete_numbers_cannot_be_verified(prompt):
    with pytest.raises(ValueError):
        compile_request(dict(goal=prompt,actions=[property_action("unreal","/Game/A","power",3)]))
    assert facts("Adjust power to 3.75.")[0] == [("power",3.75)]


@pytest.mark.parametrize("swap,duplicate",[(False,False),(True,False),(False,True)])
def test_real_assets_are_bound_by_observed_name(tmp_path,monkeypatch,swap,duplicate):
    from tech_connector.models import constants
    monkeypatch.setattr(constants,"HISTORY_DIR",tmp_path)
    api = open_editor_api(str(tmp_path))
    first,second = [api.create_asset("tc.material",name,properties={"roughness":0.3,"metallic":0.2}).asset_id
                    for name in ("Clay","Steel")]
    actions = [property_action("tech_connector",second,"roughness",0.4 if swap else 0.1,"first"),
               property_action("tech_connector",second if duplicate else first,"roughness",0.1 if swap else 0.4,"next")]
    graph = dict(goal="Change Clay roughness to 0.4 and set Steel roughness to 0.1. Keep everything else unchanged.",
                 host_session_snapshot=dict(host="tech_connector",project_dir=str(tmp_path)),actions=actions)
    prep = prepare_recoverable_submission(graph,project_root=str(tmp_path))
    assert prep["ready"],prep["errors"]
    ctx = engine.ExecutionContext(project_root=str(tmp_path),approved=True,policy=prep["policy"])
    report = engine.ActionExecutionEngine().execute_plan(prep["graph"],ctx)
    if swap or duplicate:
        assert report["status"]=="preflight_failed"
        assert [api.properties(k)["roughness"] for k in (first,second)]==[0.3,0.3]
    else:
        assert report["acceptance"]["verified"],report.get("outcome")
        assert report["outcome"]["request_scope"] == {"assignments":2,"protected":2,"assignment_only":True}
        assert [api.properties(k)["roughness"] for k in (first,second)]==[0.4,0.1]
        assert [api.properties(k)["metallic"] for k in (first,second)]==[0.2,0.2]
        api.set_properties(second,{"metallic":0.8})
        assert reconcile(engine.ActionExecutionEngine(),prep["graph"],ctx,prep["submission_id"])["status"]=="reconciliation_required"

