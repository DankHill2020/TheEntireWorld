import pytest

from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.game_engine.assets.member_readback import MEMBERS
from tech_connector.services import action_execution_engine as engine
from tech_connector.services.prompt.prompt_dispatch_service import _direct_observations
from tech_connector.services.submission_recovery import reconcile, require_recoverable


def plan(root, member, params):
    write = {"id":"edit","type":"execute_dcc","requires_approval":True,"args":{
        "host":"tech_connector","operation":"editor.set_"+member,"params":params}}
    return {"host_session_snapshot":{"host":"tech_connector","project_dir":root},
            "actions":_direct_observations([write],"Edit asset")}


@pytest.mark.parametrize("member",sorted(MEMBERS))
def test_bound_selector(member,tmp_path):
    _,_,keys,field = MEMBERS[member]
    values = {k:k for k in keys.split()}
    if field:
        values[field] = "strength"
    graph = plan(str(tmp_path),member,dict(values,asset_id="owner",value=False))
    require_recoverable(graph,"job",str(tmp_path))
    graph["actions"][1]["args"]["params"]["field"] = "other"
    with pytest.raises(ValueError,match="reader"):
        require_recoverable(graph,"job",str(tmp_path))


@pytest.mark.parametrize("member,params", [
    ("effect_emitter_property",dict(emitter_id="Mist",property_name="capacity",value=2048)),
    ("effect_renderer_property",dict(emitter_id="Mist",renderer_id="Mist_sprite",property_name="blend_mode",value="alpha")),
    ("effect_module_input",dict(emitter_id="Mist",module_id="Mist_initialize",input_name="lifetime",value=2.5)),
    ("effect_user_parameter",dict(parameter_name="Wind",value=0.5)),
    ("physics_profile_property",dict(profile_name="Impact",profile_type="physical_animation",property_name="strength",value=0.8)),
])
def test_saved_values(member,params,tmp_path,monkeypatch):
    from tech_connector.models import constants
    monkeypatch.setattr(constants,"HISTORY_DIR",tmp_path)
    root = str(tmp_path)
    api = open_editor_api(root)
    if member.startswith("effect"):
        asset_id = api.create_effect_system("Rain").asset_id
        api.add_effect_emitter(asset_id,"Mist")
    else:
        skeleton = api.create_skeleton("Bird",bones=[{"name":"root"}])
        asset_id = api.create_physics_asset("Body",skeleton_id=skeleton.asset_id).asset_id
        api.add_physics_body(asset_id,"root")
        api.add_physics_profile(asset_id,"Impact","physical_animation",values={"strength":0.3})
    graph = plan(root,member,dict(params,asset_id=asset_id))
    context = engine.ExecutionContext(project_root=root,approved=True,
        policy={"submission_id":"field","require_recoverable_writes":True})
    result = engine.ActionExecutionEngine().execute_plan(graph,context)
    assert result["acceptance"]["verified"], str(result["acceptance"])[:500]
    assert reconcile(engine.ActionExecutionEngine(),graph,context,"field")["status"] == "postconditions_observed"
    new_value = {"alpha":"additive",2048:1024}.get(params["value"],0.25)
    getattr(api,"set_"+member)(asset_id,**dict(params,value=new_value))
    assert reconcile(engine.ActionExecutionEngine(),graph,context,"field")["status"] == "reconciliation_required"

