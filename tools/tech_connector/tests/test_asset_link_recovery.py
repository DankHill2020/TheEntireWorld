import json
import sys
from types import SimpleNamespace as Obj

import pytest

from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.prompt.prompt_dispatch_service import _direct_observations
from tech_connector.services.submission_recovery import reconcile, require_recoverable


@pytest.mark.parametrize("remove",[True,False])
def test_dependency_mismatch(tmp_path, monkeypatch, remove):
    from tech_connector.models import constants
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    root = str(tmp_path)
    api = open_editor_api(root)
    owner = api.create_asset("tc.data","Roster",properties={"items":[]}).asset_id
    target = api.create_asset("tc.data","Entry").asset_id
    if remove:
        api.add_asset_array_reference(owner,"items",target)
    operation = "editor." + ("remove" if remove else "add") + "_asset_array_reference"
    write = {"id":"link","type":"execute_dcc","args":{"host":"tech_connector","operation":operation,
             "params":{"asset_id":owner,"property_name":"items","referenced_asset_id":target}}}
    graph = {"actions":_direct_observations([write],"Change membership"),
             "host_session_snapshot":{"host":"tech_connector","project_dir":root}}
    context = engine.ExecutionContext(project_root=root,approved=True,
        policy={"submission_id":"edge","require_recoverable_writes":True})
    report = engine.ActionExecutionEngine().execute_plan(graph,context)
    assert report["acceptance"]["verified"], str(report.get("validation"))[:500]
    assert reconcile(engine.ActionExecutionEngine(),graph,context,"edge")["status"] == "postconditions_observed"
    api.database.set_dependencies(owner, [(target,"property:items")] if remove else [])
    assert reconcile(engine.ActionExecutionEngine(),graph,context,"edge")["status"] == "reconciliation_required"


@pytest.mark.parametrize("operation",["asset.delete","asset.array_add_object_reference","asset.array_remove_object_reference"])
def test_unreal_contract(operation):
    params = {"asset_paths":["/Game/A","/Game/B"]} if operation == "asset.delete" else {
        "asset_path":"/Game/A","property_name":"Items","object_path":"/Game/B"}
    action = {"id":"update","requires_approval":True,"type":"execute_dcc",
              "args":{"host":"unreal","operation":operation,"params":params}}
    graph = {"actions":_direct_observations([action],"Update assets"),
             "host_session_snapshot":{"host":"unreal","pid":45},"dcc_session_ports":{"unreal":1234}}
    require_recoverable(graph,"start",None)
    graph["actions"][1]["expected_outcomes"] = [{"path":"result.ok","equals":True}]
    with pytest.raises(ValueError,match="reader"):
        require_recoverable(graph,"start",None)


def test_unreal_observed_membership(monkeypatch):
    from unreal_tools import assets
    members = []
    owner = Obj(get_path_name=lambda:"/Game/A.A",get_editor_property=lambda _:members)
    target = Obj(get_path_name=lambda:"/Game/B.B")
    inventory = {"/Game/A":owner,"/Game/B":target}
    registry = Obj(is_loading_assets=lambda:False)
    lib = Obj(load_asset=inventory.get, does_asset_exist=inventory.__contains__)
    monkeypatch.setitem(sys.modules,"unreal",Obj(Array=list,EditorAssetLibrary=lib,
                        AssetRegistryHelpers=Obj(get_asset_registry=lambda:registry)))
    def present():
        return json.loads(assets.inspect_array_reference("/Game/A","Items","/Game/B"))["present"]
    assert not present()
    members.append(target)
    assert present()
    inventory.pop("/Game/B")
    with pytest.raises(ValueError):
        present()
    assert json.loads(assets.inspect_asset_presence(["/Game/A","/Game/B"]))["remaining"] == ["/Game/A"]
    registry.is_loading_assets = lambda:True
    with pytest.raises(RuntimeError):
        assets.inspect_asset_presence("/Game/B")

