"""Offline host doubles for the selection readers and their recovery plans."""
from importlib import import_module
import sys
from types import SimpleNamespace as Obj

import pytest

from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
from tech_connector.services.prompt.prompt_dispatch_service import _direct_observations
from tech_connector.services.submission_recovery import require_recoverable


@pytest.mark.parametrize("remaining,drift", [("ab",None),("a",None),("b",None),("",None),("ab",True),("ab",False)])
def test_interrupted_api_call_reconciles_without_replay(tmp_path, monkeypatch, remaining, drift):
    from tech_connector.models import constants
    from tech_connector.services import action_execution_engine as engine
    from tech_connector.services.submission_recovery import reconcile
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    session = {"ok":True,"port":7654,"pid":123}
    writer = {"host":"maya","operation":"api.call","params":{"function":"maya.cmds.select","args":["a","b"],"kwargs":{"replace":True}}}
    graph = {"host_session_snapshot":{"host":"maya","pid":123},"dcc_session_ports":{"maya":7654},
             "actions":[{"id":"edit","type":"execute_dcc","args":writer}]}
    contracts = {"edit":[]}
    for index, name in enumerate(["a","b"]):
        args = {"host":"maya","operation":"scene.inspect_selection","params":{"objects":[name],"replace":False}}
        checks = [{"path":"result.matched","equals":[name]}]
        graph["actions"].append({"id":name,"type":"query_dcc","args":args,"depends_on":["edit"],"expected_outcomes":checks})
        contracts["edit"].append({"reader":name,"write_args":writer,"read_args":args,"expected_outcomes":checks,
                                  "target_fields":{f"args.{index}":"objects.0"}})
    if drift is not None:
        contracts["edit"][0]["preserve_paths"] = ["result.unexpected_count"]
    calls = []
    def send(action, context, **kwargs):
        key = action["id"]
        calls.append(key)
        if key == "edit":
            raise RuntimeError("Lost transport")
        return engine._synchronous_dcc_receipt("maya","scene.inspect_selection",
            {"matched":[key] if key in remaining else [],"unexpected_count":int(bool(drift) and "edit" in calls)},mutating=False,session_port=7654)
    monkeypatch.setattr(engine, "_handle_execute_dcc", send)
    context = engine.ExecutionContext(approved=True,
        policy={"submission_id":"selection","require_recoverable_writes":True,"readback_contracts":contracts},
        services={"host_mcp_facade_factory":lambda _:Obj(sessions=lambda:{"sessions":[session]})})
    report = engine.ActionExecutionEngine().execute_plan(graph, context)
    before = ["observe"] if drift is not None else []
    assert calls == before + ["edit"], report["validation"]
    result = reconcile(engine.ActionExecutionEngine(),graph,context,"selection")
    assert calls == before + ["edit","a","b"] + before, result
    assert result["steps"]["edit"]["unconfirmed_readers"] == [k for k in "ab" if k not in remaining]
    assert result["status"] == ("postconditions_observed" if remaining=="ab" and not drift else "reconciliation_required")


@pytest.mark.parametrize("host", ["maya", "blender", "3dsmax", "houdini"])
def test_independent_selection(host, monkeypatch):
    names = ["/obj/a", "/obj/b", "/obj/c"] if host == "houdini" else ["a", "b", "c"]
    objects = {n: Obj(handle=i, name=n, path=lambda n=n:n, as_pointer=lambda i=i:i)
               for i,n in enumerate(names)}
    selected = list(objects.values())
    cmds = Obj(ls=lambda name=None, **kw: [item.name for item in selected] if kw.get("selection") else [name])
    monkeypatch.setitem(sys.modules, "maya", Obj(cmds=cmds))
    monkeypatch.setitem(sys.modules, "maya.cmds", cmds)
    monkeypatch.setitem(sys.modules, "hou", Obj(selectedNodes=lambda:selected, node=objects.get))
    monkeypatch.setitem(sys.modules, "bpy", Obj(context=Obj(selected_objects=selected, view_layer=Obj(objects=objects))))
    monkeypatch.setitem(sys.modules, "pymxs", Obj(runtime=Obj(selection=selected, objects=list(objects.values()))))
    registry = dcc_operation_registry(host)
    field, = registry["scene.select"].required
    write = {"id":"edit","type":"execute_dcc","requires_approval":True,
             "args":{"host":host,"operation":"scene.select","params":{field:names[:2]}}}
    actions = _direct_observations([write], "Select objects")
    graph = {"host_session_snapshot":{"host":host,"pid":123},"dcc_session_ports":{host:7654},"actions":actions}
    require_recoverable(graph, "run", None)
    args = actions[1]["args"]
    module, method = registry[args["operation"]].function.rsplit(".", 1)
    inspect = getattr(import_module(module), method)
    assert inspect(**args["params"]) == {"matched":names[:2],"unexpected_count":1}
    assert inspect(names[:2], replace=False)["unexpected_count"] == 0
    selected.pop()
    assert inspect(**args["params"]) == {"matched":names[:2],"unexpected_count":0}
    selected.pop()
    assert inspect(**args["params"])["matched"] == names[:1]
    with pytest.raises(ValueError):
        inspect(names[:1]*2)

