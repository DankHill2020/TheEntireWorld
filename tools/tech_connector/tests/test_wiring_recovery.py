import sys
from types import SimpleNamespace as Obj
import pytest
from tech_connector.services.prompt.prompt_dispatch_service import _direct_observations
from tech_connector.services.submission_recovery import require_recoverable


@pytest.mark.parametrize("host,operation,params", [
    ("houdini","node.connect",{"source_path":"/obj/a","destination_path":"/obj/b"}),
    ("houdini","node.set_parm",{"node_path":"/obj/a","parm_name":"gain","value":0}),
    ("maya","node.connect_attr",{"source_attr":"a.tx","destination_attr":"b.ty"}),
    ("maya","node.disconnect_attr",{"source_attr":"a.tx","destination_attr":"b.ty"}),
])
def test_checked_wiring(host,operation,params):
    write = {"id":"edit","type":"execute_dcc","requires_approval":True,
             "args":{"host":host,"operation":operation,"params":params}}
    graph = {"actions":_direct_observations([write],"Edit network"),"host_session_snapshot":{"host":host,"pid":5},
             "dcc_session_ports":{host:8123}}
    require_recoverable(graph,"job",None)
    reader = graph["actions"][1]
    reader["args"]["params"][next(iter(params))] = "different"
    with pytest.raises(ValueError,match="reader"):
        require_recoverable(graph,"job",None)


def test_maya_missing_endpoint_is_not_disconnected(monkeypatch):
    from maya_tools.connection_readback import inspect_connection
    cmds = Obj(ls=lambda name,long:[name],objExists=lambda _:True,isConnected=lambda *a,**kw:False)
    monkeypatch.setitem(sys.modules,"maya",Obj(cmds=cmds))
    monkeypatch.setitem(sys.modules,"maya.cmds",cmds)
    assert inspect_connection("a.tx","b.ty") == {"connected":False}
    cmds.objExists = lambda _:False
    with pytest.raises(ValueError):
        inspect_connection("a.tx","b.ty")


def test_distinct_wrappers_and_wrong_output(monkeypatch):
    from houdini_tools import operations
    def source():
        return Obj(path=lambda:"/obj/a")
    wire = Obj(inputIndex=lambda:1,outputIndex=lambda:3,inputNode=source)
    take = object()
    monkeypatch.setitem(sys.modules, "hou", Obj(takes=Obj(currentTake=lambda: take)))
    dest = Obj(path=lambda:"/obj/b",inputConnections=lambda:[wire],setInput=lambda *a:None,input=lambda i:source(),
               sessionId=lambda: 17)
    gain = Obj(name=lambda: "gain", node=lambda: dest, eval=lambda: 0, getReferencedParm=lambda: gain,
               keyframes=lambda: (), isTimeDependent=lambda: False, isPending=lambda: False)
    dest.parm = lambda name: gain if name == "gain" else None
    monkeypatch.setattr(operations,"_node",lambda path:dest if path=="/obj/b" else source())
    assert operations.node_connect("/obj/a","/obj/b",3,1)["ok"]
    assert operations.inspect_connection("/obj/a","/obj/b",3,1)["connected"]
    assert not operations.inspect_connection("/obj/a","/obj/b",2,1)["connected"]
    assert not operations.inspect_connection("/obj/a","/obj/b",3,0)["connected"]
    assert operations.inspect_parameter("/obj/b","gain")["value"] == 0

