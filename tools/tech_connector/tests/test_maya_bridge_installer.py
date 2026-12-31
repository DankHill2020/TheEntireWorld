import base64
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from importlib.util import module_from_spec, spec_from_file_location

from tech_connector.bridges.maya.maya_bridge import MayaBridge
from tech_connector.bridges.maya.maya_livelink_plugin import (
    BLOCK_BEGIN,
    BLOCK_END,
    LEGACY_MAYA_USER_SETUP_CODE,
    install_maya_livelink_plugin,
    managed_bootstrap_block,
    render_user_setup,
    verify_maya_livelink_installation,
)


def test_managed_bootstrap_is_idempotent_and_preserves_unrelated_user_code() -> None:
    existing = "print('before')\n\nprint('after')\n"

    rendered = render_user_setup(existing)

    assert "print('before')" in rendered
    assert "print('after')" in rendered
    assert rendered.count(BLOCK_BEGIN) == 1
    assert rendered.count(BLOCK_END) == 1
    assert "maya_menu.initialize_command_port()" in rendered
    assert "def maya_execute_and_capture" not in rendered
    assert "cmds.commandPort(" not in rendered
    assert render_user_setup(rendered) == rendered


def test_legacy_bootstrap_is_migrated_without_duplication() -> None:
    rendered = render_user_setup(LEGACY_MAYA_USER_SETUP_CODE)

    assert "Tech Connector Maya Live Link Startup Script" not in rendered
    assert rendered.count(BLOCK_BEGIN) == 1
    assert 'TECH_CONNECTOR_MAYA_BRIDGE_VERSION = "6"' in rendered
    assert "maya_menu.initialize_command_port()" in rendered
    assert "cmds.commandPort(" not in rendered


def test_dry_run_reports_changes_without_touching_user_setup(tmp_path) -> None:
    script_dir = tmp_path / "maya" / "2026" / "scripts"

    result = install_maya_livelink_plugin([script_dir], dry_run=True)

    assert result["ok"]
    assert result["planned_paths"] == [str(script_dir / "userSetup.py")]
    assert not (script_dir / "userSetup.py").exists()


def test_install_is_atomic_verified_and_does_not_rewrite_current_file(tmp_path) -> None:
    script_dir = tmp_path / "maya" / "2026" / "scripts"
    script_dir.mkdir(parents=True)
    user_setup = script_dir / "userSetup.py"
    user_setup.write_text("print('studio startup')\n", encoding="utf-8")

    first = install_maya_livelink_plugin([script_dir])
    first_mtime = user_setup.stat().st_mtime_ns
    second = install_maya_livelink_plugin([script_dir])

    assert first["ok"]
    assert first["changed_paths"] == [str(user_setup)]
    assert second["ok"]
    assert second["changed_paths"] == []
    assert second["unchanged_paths"] == [str(user_setup)]
    assert user_setup.stat().st_mtime_ns == first_mtime
    assert verify_maya_livelink_installation([script_dir])["ok"]
    assert managed_bootstrap_block(user_setup).strip() in user_setup.read_text(encoding="utf-8")


def test_malformed_managed_block_fails_closed(tmp_path) -> None:
    script_dir = tmp_path / "scripts"
    script_dir.mkdir()
    user_setup = script_dir / "userSetup.py"
    user_setup.write_text(BLOCK_BEGIN + "\nprint('partial')\n", encoding="utf-8")

    result = install_maya_livelink_plugin([script_dir])

    assert not result["ok"]
    assert result["errors"]
    assert user_setup.read_text(encoding="utf-8").endswith("print('partial')\n")


def test_maya_bridge_constructor_does_not_mutate_installation_by_default(monkeypatch) -> None:
    called = []
    monkeypatch.delenv("TECH_CONNECTOR_AUTO_INSTALL_MAYA_BRIDGE", raising=False)
    monkeypatch.setattr(MayaBridge, "_auto_install_livelink_plugin", lambda self: called.append(True))

    MayaBridge()

    assert called == []


def test_generated_bootstrap_falls_back_to_free_port_and_installs_capture(monkeypatch, tmp_path) -> None:
    import maya_tools
    from tech_connector.bridges import session_authorization

    # Exercise the real startup script and menu implementation, isolating all network and user state.
    maya = ModuleType("maya")
    monkeypatch.setitem(sys.modules, "maya", maya)
    for name in ("cmds", "api", "api.OpenMaya", "utils", "mel"):
        part = ModuleType("maya." + name)
        monkeypatch.setitem(sys.modules, part.__name__, part)
        parent, _, short = part.__name__.rpartition(".")
        setattr(sys.modules[parent], short, part)
    warnings = []
    maya.cmds.commandPort = lambda **kwargs: []
    maya.cmds.about = lambda **kwargs: False
    maya.cmds.evalDeferred = lambda callback: callback()
    maya.cmds.pluginInfo = lambda *_args, **_kwargs: True
    maya.cmds.warning = warnings.append
    monkeypatch.setenv("MAYA_COMMAND_PORT", "7001")
    monkeypatch.setenv("MAYA_COMMAND_PORT_SCAN_COUNT", "2")
    monkeypatch.setenv("MAYA_COMMAND_PORT_FILE", str(tmp_path / "maya_port.txt"))
    monkeypatch.setenv("MAYA_COMMAND_SESSION_FILE", str(tmp_path / "maya_sessions.json"))
    monkeypatch.setattr(session_authorization, "bridge_session_token", lambda host: "offline")
    monkeypatch.setattr(session_authorization, "validate_bridge_session",
                        lambda token, host: (token, host) == ("offline", "maya"))
    root = Path(__file__).resolve().parents[2]
    spec = spec_from_file_location("offline_maya_menu", root / "maya_tools/maya_menu.py")
    menu = module_from_spec(spec)
    spec.loader.exec_module(menu)
    monkeypatch.setattr(maya_tools, "maya_menu", menu, raising=False)
    attempts = []

    def bind(address):
        attempts.append(address)
        if address[1] == 7001:
            raise OSError("address already in use")

    server = SimpleNamespace(bind=bind, setsockopt=lambda *_: None, close=lambda: None,
                             settimeout=lambda _: None, listen=lambda _: None)
    menu.socket = SimpleNamespace(AF_INET=2, SOCK_STREAM=1, SOL_SOCKET=1, SO_REUSEADDR=2,
                                  socket=lambda *_: server)
    menu.threading = SimpleNamespace(Thread=lambda **_: SimpleNamespace(start=lambda: None))
    menu.get_command_port = lambda: None
    opened = []
    menu.save_port_to_file = opened.append
    monkeypatch.setattr(sys, "path", sys.path.copy())
    namespace = {"__file__": str(tmp_path / "userSetup.py")}
    exec(compile(managed_bootstrap_block(), "<test_maya_bootstrap>", "exec"), namespace, namespace)
    assert not warnings
    assert attempts == [("127.0.0.1", 7001), ("127.0.0.1", 7002)]
    assert opened == [7002]
    assert menu.TECH_CONNECTOR_MAYA_BRIDGE_VERSION == "6"
    assert menu.TECH_CONNECTOR_MAYA_BRIDGE_BOOT_SOURCE == namespace["__file__"]
    payload = base64.b64encode(b"print('capture-ok')").decode("ascii")
    assert menu.maya_execute_and_capture(payload).startswith("ERROR:")
    assert menu.maya_execute_and_capture(payload, "offline").strip() == "capture-ok"
