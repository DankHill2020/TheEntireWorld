from __future__ import annotations

import json
from pathlib import Path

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
