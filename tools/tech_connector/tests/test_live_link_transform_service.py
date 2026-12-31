"""Offline Live Link checks for real bridge imports, generated code and typed dispatch."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tech_connector.game_engine.integration import dcc_host_qualification_service as hosts
from tech_connector.services import live_link_transform_service as live
from tech_connector.services.application_command_service import ApplicationCommandService


def test_editor_bridges_import_in_an_isolated_interpreter(tmp_path):
    root = Path(__file__).resolve().parents[2]
    work = tmp_path / "child job"
    work.mkdir()
    code = """
import sys
sys.path.insert(0, sys.argv[1])
def block_host_calls(event, args):
    if event in ('socket.connect', 'socket.getaddrinfo', 'subprocess.Popen', 'os.startfile'):
        raise AssertionError(event)
sys.addaudithook(block_host_calls)
from tech_connector.services import live_link_transform_service as live
from tech_connector.game_engine.integration.dcc_host_qualification_service import bridge_for_host
for host in ('maya', 'blender', 'houdini', 'motionbuilder', 'unity', 'unreal'):
    bridge = bridge_for_host(host)
    if host == 'unreal':
        bridge = type(bridge)(forced_port=61234)
        assert callable(bridge.execute_python)
    elif host == 'unity':
        assert callable(bridge.execute_command) and callable(bridge.session_info)
    else:
        assert callable(bridge.execute_on_port)
    assert callable(bridge.find_ports)
assert not live.transform_livelink.active_targets
"""
    subprocess.run([sys.executable, "-I", "-B", "-c", code, str(root)], cwd=work, check=True, timeout=45)


@pytest.fixture
def links(monkeypatch):
    service = live.LiveLinkTransformService()
    monkeypatch.setattr(live, "transform_livelink", service)
    monkeypatch.setattr(live, "preferred_session_port", lambda host: None)
    return service


def _evaluate(code):
    out = io.StringIO()
    with redirect_stdout(out):
        exec(compile(code, "<live-link>", "exec"), {})
    return out.getvalue()


def _mock_python_editor(monkeypatch):
    bridge = Mock()
    bridge.find_ports.return_value = [7102]
    bridge.execute_on_port.side_effect = lambda source, **kwargs: (True, _evaluate(source))
    monkeypatch.setattr(hosts, "bridge_for_host", lambda host: bridge)
    return bridge


def test_maya_checks_exact_target_and_scene_before_writing(monkeypatch, links):
    bridge = _mock_python_editor(monkeypatch)
    name = "Root:O'Brien"
    attrs = {}
    cmds = Mock()
    cmds.file.return_value = "rig.ma"
    cmds.ls.return_value = ["|Rig|" + name]
    cmds.getAttr.side_effect = lambda path, **kw: True if kw.get("settable") else [attrs[path]]
    cmds.setAttr.side_effect = lambda path, *args, **kw: attrs.update({path: args})
    monkeypatch.setitem(sys.modules, "maya", SimpleNamespace(cmds=cmds))
    monkeypatch.setitem(sys.modules, "maya.cmds", cmds)

    links.enable_target("maya")
    payload = {"node": name, "position": [1, 2, 3], "rotation": [90, -10, 0]}
    result = ApplicationCommandService.sync_transform(None, payload)
    assert result["ok"] and result["applied"] == ["maya"]
    assert attrs["|Rig|" + name + ".translate"] == (1, 2, 3)
    assert attrs["|Rig|" + name + ".rotate"] == (90, -10, 0)
    assert all(call.kwargs["port"] == 7102 for call in bridge.execute_on_port.call_args_list)
    cmds.ls.return_value.append("|Other|" + name)
    assert not ApplicationCommandService.sync_transform(None, payload)["ok"]
    cmds.file.return_value = "elsewhere.ma"
    assert "scene changed" in ApplicationCommandService.sync_transform(None, payload)["error"]
    assert cmds.setAttr.call_count == 3


def test_blender_round_trip_treats_unusual_names_as_data(monkeypatch, links):
    bridge = _mock_python_editor(monkeypatch)
    name = "x'); raise AssertionError('injected') #\n灯"
    obj = SimpleNamespace(rotation_mode="XYZ")
    scene = SimpleNamespace(name="View", objects={name: obj})
    bpy = SimpleNamespace(context=SimpleNamespace(scene=scene), data=SimpleNamespace(filepath="a.blend"))
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    links.enable_target("blender")
    env = live.TransformEnvelope(name, rotation=(180, 90, 45))
    assert links.broadcast_transform(env)["applied"] == ["blender"]
    assert obj.rotation_euler[0] == pytest.approx(3.14159265)
    assert links.broadcast_transform(env)["applied"] == ["blender"]
    assert bridge.execute_on_port.call_count == 3  # One probe, two writes.
    scene.name = "Other"
    assert "scene changed" in links.broadcast_transform(env)["errors"]["blender"]


def test_houdini_reports_incorrect_readback_and_rejects_escape(monkeypatch, links):
    _mock_python_editor(monkeypatch)
    channel = Mock()
    channel.eval.return_value = [0, 0, 0]
    node = Mock()
    node.parmTuple.return_value = channel
    hou = Mock()
    hou.hipFile.path.return_value = "shot.hip"
    hou.node.return_value = node
    monkeypatch.setitem(sys.modules, "hou", hou)
    links.enable_target("houdini")
    result = links.broadcast_transform(live.TransformEnvelope("root"))
    assert "did not match" in result["errors"]["houdini"]
    assert not result["applied"]
    assert links.broadcast_transform(live.TransformEnvelope("../root"))["errors"]
    hou.node.assert_called_once_with("/obj/root")


def test_motionbuilder_uses_exact_long_name(monkeypatch, links):
    _mock_python_editor(monkeypatch)
    model = SimpleNamespace(Name="Hand", LongName="Hero:Hand")
    other = SimpleNamespace(Name="Hand", LongName="Other:Hand")
    sdk = Mock(FBModel=SimpleNamespace, FBVector3d=lambda *v: v)
    sdk.FBSystem.return_value.Scene.Components = [model, other]
    sdk.FBApplication.return_value.FBXFileName = "character.fbx"
    monkeypatch.setitem(sys.modules, "pyfbsdk", sdk)
    links.enable_target("motionbuilder")
    assert links.broadcast_transform(live.TransformEnvelope("Hand"))["errors"]
    assert links.broadcast_transform(live.TransformEnvelope("Hero:Hand"))["applied"]
    assert model.Scaling == (1.0, 1.0, 1.0) and not hasattr(other, "Scaling")


def test_unreal_pins_an_editor_and_preserves_source_aliases(monkeypatch, links):
    class Unreal:
        def __init__(self, forced_port=None):
            self.port = forced_port

        def find_ports(self):
            return [4101, 4102]

        def execute_python(self, source, **kwargs):
            assert self.port == 4102
            return {"ok": True, "data": json.loads(_evaluate(source))}

    actor = Mock()
    actor.get_actor_label.return_value = "Hero"
    actor.get_path_name.return_value = "/Game/Level.Hero"
    unreal = Mock()
    unreal.Paths.get_project_file_path.return_value = "game.uproject"
    library = unreal.EditorLevelLibrary
    library.get_editor_world.return_value.get_path_name.return_value = "/Game/Level"
    library.get_all_level_actors.return_value = [actor]
    unreal.Vector.side_effect = lambda x, y, z: SimpleNamespace(x=x, y=y, z=z)
    unreal.Rotator.side_effect = SimpleNamespace
    actor.get_actor_location.side_effect = lambda: actor.set_actor_location.call_args.args[0]
    actor.get_actor_rotation.side_effect = lambda: actor.set_actor_rotation.call_args.args[0]
    actor.get_actor_scale3d.side_effect = lambda: actor.set_actor_scale3d.call_args.args[0]
    monkeypatch.setitem(sys.modules, "unreal", unreal)
    monkeypatch.setattr(hosts, "bridge_for_host", lambda host: Unreal())
    links.enable_target("ue5")
    env = live.TransformEnvelope("Hero", rotation=(9, 11, 21))
    assert "Choose" in links.broadcast_transform(env)["errors"]["unreal"]
    monkeypatch.setattr(live, "preferred_session_port", lambda host: 4102)
    assert links.broadcast_transform(env)["applied"] == ["unreal"]
    assert actor.get_actor_rotation().yaw == 21
    with pytest.raises(RuntimeError, match="destination"):
        links.broadcast_transform(env, source_app="UE5")
    monkeypatch.setattr(live, "preferred_session_port", lambda host: 4101)
    assert "preferred editor changed" in links.broadcast_transform(env)["errors"]["unreal"]
    actor.set_actor_location.assert_called_once()


def test_unity_uses_typed_updates_in_the_same_session_and_exposes_failures(monkeypatch, links):
    bridge = Mock()
    bridge.find_ports.return_value = [7047]
    bridge.session_info.return_value = {
        "ok": True, "active_port": 7047, "process_id": 12, "scene_handle": 32, "scene": "A.unity"
    }
    receipt = json.dumps({"name": "Light", "scene_handle": 32, "verified": True})
    bridge.execute_command.side_effect = [(True, receipt), (True, receipt),
                                          (False, "Scene changed"), (True, "no result")]
    monkeypatch.setattr(hosts, "bridge_for_host", lambda host: bridge)
    links.enable_target("unity")
    payload = {"node": "Light", "position": [1, 2, 0]}
    assert ApplicationCommandService.sync_transform(None, payload)["ok"]
    assert ApplicationCommandService.sync_transform(None, payload)["ok"]
    assert "Scene changed" in ApplicationCommandService.sync_transform(None, payload)["error"]
    assert not ApplicationCommandService.sync_transform(None, payload)["ok"]
    bridge.session_info.assert_called_once()
    for call in bridge.execute_command.call_args_list:
        command, params = call.args
        assert command == "scene.live_link_transform" and "code" not in params
        assert call.kwargs["port"] == 7047
        assert params["expected_scene_handle"] == 32 and params["expected_process_id"] == 12
        assert params["source_path"] == "A.unity" and params["position"] == (1, 2, 0)


def test_failed_endpoint_cannot_replay_or_redirect_other_writes(monkeypatch, links):
    bridge = _mock_python_editor(monkeypatch)
    bridge.find_ports.side_effect = [[7102], []]
    bridge.execute_on_port.side_effect = [
        (True, '{"pid": 2, "scene": ["A.blend", "View"]}'),
        (True, '{"name":"Node","observed":[[0,0,0],[0,0,0],[1,1,1]]}'),
    ]
    links.enable_target("blender")
    links.enable_target("maya")
    result = ApplicationCommandService.sync_transform(None, {"node": "Node"})
    assert result["applied"] == ["blender"] and not result["ok"]
    assert "maya" in result["error"]
    assert bridge.execute_on_port.call_count == 2
    links.enable_target("blender", False)
    assert not links._links


@pytest.mark.parametrize("payload", [
    {}, {"node": 3}, {"node": "A", "position": [1, 2]},
    {"node": "A", "position": "123"}, {"node": "A", "rotation": [False, 1, 2]},
    {"node": "A", "scale": [1, float("nan"), 1]},
])
def test_invalid_payload_is_rejected_before_host_contact(monkeypatch, links, payload):
    bridge = _mock_python_editor(monkeypatch)
    links.enable_target("blender")
    assert not ApplicationCommandService.sync_transform(None, payload)["ok"]
    bridge.find_ports.assert_not_called()
