import pytest
from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.game_engine.assets.collection_readback import EDITS
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.prompt.prompt_dispatch_service import _direct_observations
from tech_connector.services.submission_recovery import reconcile, require_recoverable


def plan(root, op, params):
    write = {"id":"update","type":"execute_dcc","requires_approval":True,"args":{
        "host":"tech_connector","operation":"editor."+op,"params":params}}
    return {"actions":_direct_observations([write],"Edit collection"),
            "host_session_snapshot":{"host":"tech_connector","project_dir":root}}


@pytest.mark.parametrize("op",sorted(EDITS))
def test_specific_key(tmp_path,op):
    collection, key, parent, present, fields = EDITS[op]
    params = {key:"entry","asset_id":"owner",**{v:"motion" for v in fields.values()}}
    if parent and parent != "layer_id":
        params[parent] = "group"
    if op == "set_animation_transition":
        params["values"] = {"duration":0.4}
    graph = plan(str(tmp_path),op,params)
    require_recoverable(graph,"check",str(tmp_path))
    graph["actions"][1]["args"]["params"]["key"] = "other"
    with pytest.raises(ValueError,match="reader"):
        require_recoverable(graph,"check",str(tmp_path))


@pytest.mark.parametrize("op",["rename_animation_state","set_animation_state_motion","set_animation_slot",
                               "delete_animation_state","delete_effect_emitter","remove_sequence_track",
                               "remove_sequence_section","add_motion_matching_animation","remove_motion_matching_animation"])
def test_reopen_collection(op,tmp_path,monkeypatch):
    from tech_connector.models import constants
    monkeypatch.setattr(constants,"HISTORY_DIR",tmp_path)
    root = str(tmp_path)
    api = open_editor_api(root)
    skeleton = api.create_skeleton("Athlete",bones=[{"name":"root"}]).asset_id
    clip = api.create_animation_clip("Dive",skeleton_id=skeleton).asset_id
    if op == "delete_effect_emitter":
        target = api.create_effect_system("Splash").asset_id
        api.add_effect_emitter(target,"Water")
        params = {"emitter_id":"Water"}
    elif "sequence" in op:
        target = api.create_level_sequence("Cliff").asset_id
        track = api.add_sequence_track(target,"event","Press")
        params = {"track_id":track["id"]}
        if op.endswith("section"):
            params["section_id"] = api.add_sequence_section(target,track["id"],"Spark",1,10)["id"]
    elif "motion_matching" in op:
        target = api.create_motion_matching_database("Jump",skeleton_asset_id=skeleton).asset_id
        if op.startswith("remove"):
            api.add_motion_matching_animation(target,clip)
        params = {"animation_asset_id":clip}
    else:
        target = api.create_animation_controller("Movement",skeleton_id=skeleton).asset_id
        api.add_animation_state(target,"Jump",state_id="rise")
        params = {"state_id":"rise"}
        if op.startswith("rename"):
            params["new_name"] = "Leap"
        if op.endswith("motion"):
            params["motion_asset_id"] = clip
        if op.endswith("slot"):
            params = {"slot_name":"Torso","animation_asset_id":clip}
    graph = plan(root,op,dict(params,asset_id=target))
    context = engine.ExecutionContext(project_root=root,approved=True,
        policy={"submission_id":"collection","require_recoverable_writes":True})
    result = engine.ActionExecutionEngine().execute_plan(graph,context)
    assert result["acceptance"]["verified"], str(result["acceptance"])[:450]
    assert reconcile(engine.ActionExecutionEngine(),graph,context,"collection")["status"] == "postconditions_observed"
    if op == "delete_animation_state":
        record, payload = api._authored_payload(target)
        payload["properties"]["layers"][0]["state_machine"]["transitions"].append({"from":"entry","to":"rise"})
        api._write_payload(record.source_path,payload)
    else:
        api.database.asset(target).source_path.write_text("{}",encoding="utf8")
    assert reconcile(engine.ActionExecutionEngine(),graph,context,"collection")["status"] == "reconciliation_required"

