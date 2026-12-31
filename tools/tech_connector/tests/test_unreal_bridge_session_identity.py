from __future__ import annotations

from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge


def test_ephemeral_bridge_does_not_replace_normal_editor_discovery(tmp_path):
    import ast
    import os
    from pathlib import Path
    from types import SimpleNamespace

    source = Path(__file__).resolve().parents[2] / "unreal_tools" / "http_server.py"
    functions = [node for node in ast.parse(source.read_text(encoding="utf-8")).body
                 if isinstance(node, ast.FunctionDef) and node.name == "_write_port_files"]
    normal = tmp_path / "tech_connector" / "bridges" / "ports" / "unreal_http_port.txt"
    normal.parent.mkdir(parents=True)
    normal.write_text("12347")
    scope = {"PUBLISH_DISCOVERY": False, "tools_dir": str(tmp_path), "os": os,
             "unreal": SimpleNamespace(log=lambda *a: None)}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(source), "exec"), scope)
    scope["_write_port_files"](23457)
    assert normal.read_text() == "12347"


def test_unreal_session_info_has_stable_exact_identity(monkeypatch) -> None:
    bridge = UnrealBridge(forced_port=12347)
    monkeypatch.setattr(
        bridge,
        "health_check",
        lambda **_kwargs: {
            "connected": True,
            "python_available": True,
            "engine_version": "5.8.4",
            "project_dir": "C:/Projects/Qualification.uproject",
            "project_name": "Qualification",
            "loaded_level": "/Game/Maps/Test",
        },
    )

    import sys
    from types import SimpleNamespace
    from unreal_tools.change_inspection import _editor_observation

    monkeypatch.setattr(sys, "_tech_connector_unreal_session_nonce", "a" * 32, raising=False)
    state = {"scene": "/Game/Maps/Test"}
    world = SimpleNamespace(get_outermost=lambda: SimpleNamespace(get_path_name=lambda: state["scene"]))
    monkeypatch.setitem(sys.modules, "unreal", SimpleNamespace(
        UnrealEditorSubsystem=object(),
        get_editor_subsystem=lambda _: SimpleNamespace(get_editor_world=lambda: world),
        Paths=SimpleNamespace(project_dir=lambda: "C:/Projects/Qualification/",
                              convert_relative_path_to_full=lambda path: path),
    ))
    packets = []

    def sample(function, *, kwargs, **options):
        assert function == "unreal_tools.change_inspection._editor_observation"
        packets.append({"ok": True, "data": _editor_observation(**kwargs)})
        return packets[-1]

    monkeypatch.setattr(bridge, "safe_call", sample)
    first = bridge.session_info(port=12347)
    second = bridge.session_info(port=12347)

    assert first["ok"] is True
    assert first["session_id"] == second["session_id"]
    assert first["session_id"].endswith(":12347")
    assert first["scene"] == "/Game/Maps/Test"

    state["scene"] = "/Game/Other/Test"
    moved = bridge.session_info()
    assert moved["scene"] == state["scene"]
    assert moved["session_id"] == first["session_id"]
    monkeypatch.setattr(sys, "_tech_connector_unreal_session_nonce", "b" * 32)
    assert bridge.session_info()["session_id"] != first["session_id"]
    monkeypatch.setattr(bridge, "safe_call", lambda *a, **kw: packets[0])
    stale = bridge.session_info()
    assert not stale["ok"] and not stale["session_id"] and not stale["scene"]
