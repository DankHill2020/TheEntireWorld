from copy import deepcopy

import pytest
from tech_connector.api import prepare_recoverable_submission
from tech_connector.services.action_execution_engine import ActionExecutionEngine, ExecutionContext


@pytest.mark.parametrize("host,operation,params",[
    ("maya","node.connect_attr",{"source_attr":"a.tx","destination_attr":"b.tx"}),
    ("blender","scene.select",{"objects":["Light"]}),
    ("unreal","asset.array_remove_object_reference",{"asset_path":"/Game/A","object_path":"/Game/B","property_name":"Members"}),
    ("houdini","node.connect",{"source_path":"/obj/first","destination_path":"/obj/next"}),
    ("tech_connector","editor.cook_material",{"asset_id":"owner"}),
])
def test_prepare_never_dispatches(monkeypatch, tmp_path,host,operation,params):
    def forbidden(*a,**kw):
        pytest.fail("No dispatch during recovery planning")
    monkeypatch.setattr(ActionExecutionEngine,"execute_plan",forbidden)
    root = str(tmp_path)
    graph = {"actions":[{"type":"execute_dcc","id":"update",
                        "args":{"host":host,"operation":operation,"params":params}}],
             "host_session_snapshot":{"host":host,"pid":123,"project_dir":root},
             "dcc_session_ports":{host:8301}}
    if host == "tech_connector":
        graph.pop("dcc_session_ports")
        graph["host_session_snapshot"].pop("pid")
    original = deepcopy(graph)
    result = prepare_recoverable_submission(graph,project_root=root)
    assert graph == original
    assert result["ready"] and not result["live_verified"], result
    assert result["graph"]["actions"][0]["args"] == original["actions"][0]["args"]
    assert result["readers"]["update"] == [result["graph"]["actions"][1]["id"]]
    assert result["submission_id"] and result["policy"]["require_recoverable_writes"]
    repeated = prepare_recoverable_submission(result["graph"],project_root=root,submission_id=result["submission_id"])
    assert repeated == result
    if host == "tech_connector":
        graph["host_session_snapshot"]["project_dir"] = str(tmp_path/"other")
    else:
        graph["host_session_snapshot"].pop("pid")
    assert not prepare_recoverable_submission(graph,project_root=root)["ready"]


def test_prepared_policy_survives_roundtrip_and_blocks_replay(tmp_path,monkeypatch):
    import json
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api
    from tech_connector.models import constants
    from tech_connector.services.submission_recovery import reconcile
    monkeypatch.setattr(constants,"HISTORY_DIR",tmp_path)
    root = str(tmp_path)
    api = open_editor_api(root)
    owner = api.create_asset("tc.material","Wall").asset_id
    graph = {"host_session_snapshot":{"host":"tech_connector","project_dir":root},
             "actions":[{"id":"cache","type":"execute_dcc","args":{"host":"tech_connector",
                         "operation":"editor.cook_material","params":{"asset_id":owner}}}]}
    prepared = json.loads(json.dumps(prepare_recoverable_submission(graph,project_root=root)))
    context = ExecutionContext(project_root=root,approved=True,policy=prepared["policy"])
    initial = ActionExecutionEngine().execute_plan(prepared["graph"],context)
    assert initial["acceptance"]["verified"]
    duplicate = ActionExecutionEngine().execute_plan(prepared["graph"],context)
    assert duplicate["status"] == "blocked"
    outcome = reconcile(ActionExecutionEngine(),prepared["graph"],context,prepared["submission_id"])
    assert outcome["status"] == "postconditions_observed" and outcome["writes_dispatched"] == 0


def test_opaque_api_cannot_supply_its_own_observer():
    graph = {"actions":[{"type":"execute_dcc","id":"write","args":{"host":"maya","operation":"api.call",
                        "params":{"function":"maya.cmds.select","args":["node"]}}}],
             "host_session_snapshot":{"host":"maya","pid":10},"dcc_session_ports":{"maya":1234},
             "_approved_readbacks":{"write":"write"}}
    result = prepare_recoverable_submission(graph)
    assert not result["ready"] and result["readers"] == {"write":[]}
    assert "graph" not in result



def test_prepare_preserves_dependency_branches_and_existing_checks():
    def connect(key, deps):
        return {"id":key, "type":"execute_dcc", "depends_on":deps,
                "args":{"host":"maya", "operation":"node.connect_attr",
                        "params":{"source_attr":"a.tx","destination_attr":key+".tx"}}}

    actions = [connect("base", []), connect("left", ["base"]), connect("right", ["base"])]
    actions[1]["expected_outcomes"] = [{"path":"result.updated", "equals":True}]
    graph = {"actions":actions, "host_session_snapshot":{"host":"maya","pid":82},
             "dcc_session_ports":{"maya":8301}}
    original = deepcopy(graph)
    result = prepare_recoverable_submission(graph)
    assert result["ready"], result
    assert graph == original
    expanded = result["graph"]["actions"]
    assert [row for row in expanded if row["type"]=="execute_dcc"] == actions
    assert len(expanded) == 6
    for parent, reader in zip(actions, expanded[1::2]):
        assert reader["type"] == "query_dcc"
        assert reader["depends_on"] == [parent["id"]]
        assert result["readers"][parent["id"]] == [reader["id"]]
    assert prepare_recoverable_submission(result["graph"],submission_id=result["submission_id"]) == result
    expanded[1]["expected_outcomes"] = []
    assert not prepare_recoverable_submission(result["graph"])["ready"]
