from __future__ import annotations

import json
from pathlib import Path
from hashlib import sha256

import pytest

from tech_connector.bridges.godot import godot_bridge as godot

from tech_connector.bridges.godot.godot_bridge import GodotBridge
from tech_connector.game_engine.integration.dcc_host_qualification_service import (
    HOST_ROLE_PROFILES,
    bridge_for_host,
)
from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
from tech_connector.installers.install_godot_bridge import install_godot_bridge
from tech_connector.services.host_mcp_facade_service import HostMcpFacade, MCP_HOSTS


class _Socket:
    def __init__(self, response: dict):
        self.response = (json.dumps(response) + "\n").encode("utf-8")
        self.sent = b""

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def settimeout(self, _timeout):
        return None

    def sendall(self, payload: bytes):
        self.sent += payload

    def recv(self, _size: int):
        response, self.response = self.response, b""
        return response


def test_godot_registry_and_qualification_profile_are_executable():
    registry = dcc_operation_registry("godot")
    profile = HOST_ROLE_PROFILES["godot"]

    assert set(profile.representative_operations) <= set(registry)
    assert registry["scene.snapshot"].mutates_project is False
    assert registry["scene.create_node"].mutates_project is True
    assert registry["workflow.inspect_scene_assembly"].mutates_project is False
    assert "godot" in MCP_HOSTS
    assert isinstance(bridge_for_host("godot"), GodotBridge)


def test_godot_bridge_sends_authenticated_typed_command(monkeypatch):
    bridge = GodotBridge()
    monkeypatch.setattr(bridge, "session_info", lambda **kwargs: {"ok": True, "process_id": 123, "godot_version": "4.4", "project_path": "C:/Game"})
    socket = _Socket({"ok": True, "result": {"scene": "res://main.tscn"}})
    monkeypatch.setattr(bridge, "find_port", lambda: 7071)
    monkeypatch.setattr(
        "tech_connector.bridges.godot.godot_bridge.bridge_session_token",
        lambda host: "x" * 64 if host == "godot" else "",
    )
    monkeypatch.setattr(
        "tech_connector.bridges.godot.godot_bridge.socket.create_connection",
        lambda *_args, **_kwargs: socket,
    )

    ok, raw = bridge.execute_command("scene.snapshot", {"limit": 25})

    assert ok is True
    assert json.loads(raw)["scene"] == "res://main.tscn"
    request = json.loads(socket.sent.decode("utf-8"))
    assert request == {
        "command": "scene.snapshot",
        "params": {"limit": 25},
        "bridge_session": "x" * 64,
    }


def test_godot_mcp_facade_uses_typed_command_path(monkeypatch):
    bridge = GodotBridge()
    monkeypatch.setattr(bridge, "find_ports", lambda: [7071])
    monkeypatch.setattr(
        bridge,
        "execute_command",
        lambda command, params, **_kwargs: (True, json.dumps({"command": command, "params": params})),
    )
    facade = HostMcpFacade("godot", bridge=bridge, environment={})

    result = facade.run_operation("scene.snapshot", {"limit": 12})

    assert result["ok"] is True
    assert result["result"]["command"] == "scene.snapshot"
    assert result["result"]["params"]["limit"] == 12


def test_godot_installer_copies_editor_plugin(tmp_path: Path):
    (tmp_path / "project.godot").write_text("[application]\n", encoding="utf-8")

    destination = install_godot_bridge(tmp_path)

    assert destination == tmp_path / "addons" / "tech_connector"
    assert (destination / "plugin.cfg").is_file()
    plugin = (destination / "tech_connector_bridge.gd").read_text(encoding="utf-8")
    assert '"scene.snapshot"' in plugin
    assert "bridge_session" in plugin


@pytest.fixture
def scene(tmp_path, monkeypatch):
    target = tmp_path / "Main.tscn"
    target.write_bytes(b"[gd_scene format=3]")
    monkeypatch.setattr(godot, "bridge_session_token", lambda host: "x" * 64)
    identity = {"ok": True, "project_path": tmp_path.as_posix() + "/", "scene": "res://Main.tscn",
                "session_id": "a7ce6", "process_id": 401, "scene_root_id": "67113991134087712",
                "godot_version": "4.4", "active_port": 7071, "port": 7071,
                "scene_save_protocol": "scene.save_reviewed.v1"}
    monkeypatch.setattr(GodotBridge, "session_info", lambda self, **kwargs: dict(identity))
    snapshot = {"pid": 401, "project_path": str(tmp_path), "scene": identity["scene"]}
    return target, identity, snapshot


def test_reviewed_save_uses_distinct_command_and_resets_context(scene, monkeypatch):
    from tech_connector.game_engine.integration.pipeline_operation_runtime_service import execute_pipeline_operation

    target, identity, session = scene
    seen = godot.read_scene_save(target.parent, session, 7071)
    assert seen["sha256"] == sha256(target.read_bytes()).hexdigest()
    assert seen["scene_root_id"] == identity["scene_root_id"]
    receipt = {"saved": True, "absolute_path": target.as_posix(), "scene_path": identity["scene"]}
    guarded = _Socket({"ok": True, "result": {**receipt, "protocol": identity["scene_save_protocol"]}})
    ordinary = _Socket({"ok": True, "result": receipt})
    sockets = iter([guarded, ordinary])
    monkeypatch.setattr(godot.socket, "create_connection", lambda *args, **kwargs: next(sockets))
    with godot.guard_scene_save(seen):
        result = execute_pipeline_operation("godot", "scene.save", "godot.command.scene.save", {},
                                            session_port=7071)
        assert result == receipt
    request = json.loads(guarded.sent)
    assert request["command"] == "scene.save_reviewed.v1"
    assert request["params"] == {**seen, "process_id": "401", "absolute_path": target.as_posix(),
                                 "project_path": identity["project_path"]}
    assert GodotBridge().execute_command("scene.save", port=7071)[0] is True
    assert json.loads(ordinary.sent)["command"] == "scene.save"


@pytest.mark.parametrize("field, replacement", [
    ("scene_save_protocol", ""), ("process_id", 999), ("session_id", "restarted"), ("scene", "res://Other.tscn"),
    ("project_path", "Other"), ("active_port", 7072), ("scene_root_id", "another"),
])
def test_stale_or_obsolete_plugin_never_gets_a_save_request(scene, monkeypatch, field, replacement):
    target, identity, session = scene
    before = godot.read_scene_save(target.parent, session, 7071)
    identity[field] = replacement
    monkeypatch.setattr(godot.socket, "create_connection", lambda *a, **kw: pytest.fail("Sent a save request"))
    with godot.guard_scene_save(before):
        ok, error = GodotBridge().execute_command("scene.save", port=7071)
    assert not ok and error


def test_guard_detects_disk_change_without_a_write(scene, monkeypatch):
    target, identity, session = scene
    before = godot.read_scene_save(target.parent, session, 7071)
    target.write_bytes(b"another edit")
    monkeypatch.setattr(godot.socket, "create_connection", lambda *a, **kw: pytest.fail("Sent a save request"))
    with godot.guard_scene_save(before):
        assert not GodotBridge().execute_command("scene.save", port=7071)[0]
        assert not GodotBridge().execute_command("scene.save", port=7072)[0]
    assert target.read_bytes() == b"another edit"


def test_old_plugin_cannot_acknowledge_a_reviewed_save(scene, monkeypatch):
    target, identity, session = scene
    before = godot.read_scene_save(target.parent, session, 7071)
    fake = _Socket({"ok": True, "result": {
        "saved": True, "absolute_path": str(target), "scene_path": identity["scene"]}})
    monkeypatch.setattr(godot.socket, "create_connection", lambda *a, **kw: fake)
    with godot.guard_scene_save(before):
        assert not GodotBridge().execute_command("scene.save", port=7071)[0]
    assert json.loads(fake.sent)["command"] == "scene.save_reviewed.v1"


def test_reject_redirected_scene_and_inconsistent_approval(scene):
    target, identity, session = scene
    with pytest.raises(ValueError, match="session"):
        godot.read_scene_save(target.parent, {**session, "session_id": "unrelated"}, 7071)
    for name in ("res://../main.tscn", "res://objects.gd", "res://Main.tscn:alternate", "user://Main.tscn"):
        identity["scene"] = name
        with pytest.raises(ValueError):
            godot.read_scene_save(target.parent, {**session, "scene": name}, 7071)


def test_installed_plugin_checks_review_before_saving(tmp_path):
    (tmp_path / "project.godot").write_text("[application]", encoding="utf-8")
    script = (install_godot_bridge(tmp_path) / "tech_connector_bridge.gd").read_text(encoding="utf-8")
    assert 'const SAVE_PROTOCOL := "scene.save_reviewed.v1"' in script
    body = script.split("func _save_reviewed_scene", 1)[1].split("func _scene_snapshot", 1)[0]
    prior = body.split("var response := _save_scene()", 1)[0]
    for required in ("OS.get_process_id()", "get_edited_scene_root()", "get_instance_id()", "_save_session_id",
                     "ProjectSettings.globalize_path", "FileAccess.get_sha256", 'params.get("sha256")'):
        assert required in prior
