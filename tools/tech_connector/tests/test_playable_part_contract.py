"""A prototype part should use the same contract in planning and in the native editor."""
import copy
from pathlib import Path

import pytest

from tech_connector.game_engine.authoring.playable_level_service import (
    ENTITY_FIELDS, LEVEL_FIELDS, playable_patch_schema, validate_playable_patch,
)
from tech_connector.services.engine_editor_operation_service import (
    editor_operation_registry, native_editor_argument_findings,
)


def test_empty_appends_and_updates_cannot_claim_work_but_replacements_can_clear():
    for key in ("entities", "transforms", "begin_play", "tick"):
        with pytest.raises(ValueError):
            validate_playable_patch({key:[]})
    validate_playable_patch({"input_bindings":{}, "hud_text":""})


def _findings(tmp_path, patch):
    def action(key, **params):
        return {"arguments":{"host":"tech_connector", "operation":key, "params":params}}
    ref = {"from_action":"planned_1", "result_path":"level_asset_id"}
    plan = {"function_calls":[
        action("editor.create_validation_world", name="Lab"),
        action("editor.apply_playable_world_part", level_asset_id=ref, patch=patch)]}
    return native_editor_argument_findings(plan, tmp_path)


def test_world_patch_contract_is_shared_and_preflights_multiple_errors(tmp_path):
    operation = "editor.apply_playable_world_part"
    spec = editor_operation_registry(only=operation)[operation].input_schema["properties"]["patch"]
    assert spec == playable_patch_schema()
    assert spec["properties"].keys() == LEVEL_FIELDS
    assert spec["properties"]["entities"]["items"]["properties"].keys() == ENTITY_FIELDS
    patch = {"entities":[{"name":"Beacon", "geometry":"cube", "collider":True}],
             "simulation":{"fake_setting":1}, "input_bindings":{"invented":"H"}}
    message = " ".join(_findings(tmp_path, patch))
    for token in ("geometry", "collider", "fake_setting", "invented"):
        assert token in message
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("patch", [
    {"entities":[{"name":"Tower", "render":{"mesh":"made_up"}}]},
    {"entities":[{"name":"View", "camera":{}}]},
    {"entities":[{"name":"Top", "transform":{"position":[1,2]}}]},
    {"entities":[{"name":"Tower"}, {"name":"TOWER"}]},
    {"input_bindings":{"jump":"NotAKey"}},
    {"tick":[{"node_id":"follow", "operation":"camera.follow", "arguments":["A","B"]}]},
    {"begin_play":[{"node_id":"p", "operation":"event.emit", "arguments":["Start"]}],
     "tick":[{"node_id":"p", "operation":"event.emit", "arguments":["Tick"]}]},
])
def test_preflight_rejects_invalid_parts_before_level_creation(tmp_path, patch):
    assert _findings(tmp_path, patch)
    with pytest.raises(ValueError):
        validate_playable_patch(patch)
    assert not list(tmp_path.iterdir())


def test_registered_actor_components_roundtrip_and_failed_part_leaves_file_intact(tmp_path):
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api
    patch = {"entities":[{"name":"Beacon", "role":"landmark",
                          "transform":{"position":[0,3,0], "scale":[1,1,1]},
                          "render":{"mesh":"builtin:cube", "base_color":[1,0.7,0.3]},
                          "light":{"type":"point", "intensity":4},
                          "rigid_body":{"dynamic":False}, "collider":{"half_extents":[0.5,0.5,0.5]}}],
             "simulation":{"time_scale":1}, "input_bindings":{"jump":"SPACE"}}
    assert not _findings(tmp_path, patch)
    api = open_editor_api(tmp_path)
    created = api.create_validation_world(name="Lab")
    level_id = created["level_asset_id"]
    api.apply_playable_world_part(level_id, patch)
    seen = api.inspect_playable_world(level_id)
    expected = copy.deepcopy(patch["entities"][0])
    assert seen["actors"][expected.pop("name")] == expected
    assert seen["simulation"] == patch["simulation"]
    assert seen["input_bindings"] == patch["input_bindings"]
    move = {"name":"Beacon","position":[1,2,3]}
    api.apply_playable_world_part(level_id, {"transforms":[move]})
    expected["transform"]["position"] = move["position"]
    assert api.inspect_playable_world(level_id)["actors"]["Beacon"] == expected
    path = Path(created["path"])
    before = path.read_bytes()
    with pytest.raises(ValueError):
        api.apply_playable_world_part(level_id, {"transforms":[dict(move,position=[4,5,6]), dict(move,name="Absent")]})
    assert path.read_bytes() == before
    with pytest.raises(ValueError):
        api.apply_playable_world_part(level_id, patch)
    assert path.read_bytes() == before


def test_trace_events_are_bounded_and_not_claimed_as_success(tmp_path):
    from tech_connector.game_engine.authoring.playable_level_service import _event_trace
    log = tmp_path / "player.log"
    log.write_bytes(b"noise\nTC_EVENT Ready\r\n" + b"TC_EVENT Step\n" * 256)
    assert _event_trace(log) == {"events":["Ready"] + ["Step"] * 255, "events_truncated":True}
    log.write_bytes(b"TC_EVENT " + b"A" * 513)
    assert _event_trace(log) == {"events":[], "events_truncated":True}
    op = "editor.inspect_level_runtime_replay"
    fields = editor_operation_registry(only=op)[op].input_schema["properties"]
    assert fields["trace_events"]["type"] == "boolean" and not fields["trace_events"]["default"]


def test_real_replay_exposes_transition_alongside_state_when_player_installed(tmp_path):
    import os
    if os.name != "nt":
        pytest.skip("Requires the Windows native player.")
    from tech_connector.game_engine.assets.editor_python_api import open_editor_api
    from tech_connector.game_engine.runtime.tc_player_build_service import _resolve_player_executable
    try:
        _resolve_player_executable(None)
    except FileNotFoundError:
        pytest.skip("Build a native player to exercise real input replay.")
    api = open_editor_api(tmp_path)
    level = api.create_validation_world("MotionTest")["level_asset_id"]
    api.apply_playable_world_part(level, {"entities":[
        {"name":"Probe", "role":"player", "transform":{"position":[0,4,0]},
         "rigid_body":{"dynamic":True}, "collider":{"shape":"box", "half_extents":[0.3,0.5,0.3]}},
        {"name":"Threshold", "role":"reset_volume", "transform":{"position":[0,1,0]},
         "collider":{"shape":"box", "half_extents":[2,0.3,2], "trigger":True}}],
        "simulation":{"floor_enabled":False}})
    def height(result):
        return next(actor["position"][1] for actor in result["state"]["entities"] if actor["name"]=="Probe")
    middle = api.inspect_level_runtime_replay(level, [{"frames":30}])
    assert "events" not in middle and 1 < height(middle) < 3
    end = api.inspect_level_runtime_replay(level, [{"frames":60}], trace_events=True)
    assert end["frames"] == 60 and not end["events_truncated"]
    assert end["events"].count("CharacterReset:Probe") == 1
    assert height(end) > height(middle)
