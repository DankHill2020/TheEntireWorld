from __future__ import annotations

import subprocess
import zipfile
from pathlib import Path

from tech_connector.services import blender_lab_mcp_service as service


def _completed(command, output=""):
    return subprocess.CompletedProcess(command, 0, output, "")


def test_builds_official_extension_archive_with_manifest_at_root(tmp_path):
    addon = tmp_path / "source" / "addon" / "blender_mcp_addon"
    addon.mkdir(parents=True)
    (addon / "blender_manifest.toml").write_text('id = "mcp"\n', encoding="utf-8")
    (addon / "__init__.py").write_text("# official addon\n", encoding="utf-8")
    output = tmp_path / "mcp.zip"

    service._build_addon_archive(tmp_path / "source", output)

    with zipfile.ZipFile(output) as archive:
        assert set(archive.namelist()) == {"blender_manifest.toml", "__init__.py"}


def test_verified_install_pins_commit_and_keeps_server_isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "APP_DIR", tmp_path / "app")
    commands = []

    def fake_run(command, **_kwargs):
        commands.append(command)
        if command[:2] == ["git", "clone"]:
            source = Path(command[-1])
            addon = source / "addon" / "blender_mcp_addon"
            addon.mkdir(parents=True)
            (addon / "blender_manifest.toml").write_text('id = "mcp"\n', encoding="utf-8")
            (addon / "__init__.py").write_text("", encoding="utf-8")
            (source / "mcp").mkdir()
        elif command[:2] == ["git", "rev-parse"]:
            return _completed(command, service.BLENDER_MCP_COMMIT + "\n")
        elif "pip" in command:
            target = Path(command[command.index("--target") + 1])
            package = target / "blmcp"
            package.mkdir(parents=True)
            (package / "__init__.py").write_text("def main(): return 0\n", encoding="utf-8")
        return _completed(command)

    monkeypatch.setattr(service, "_run", fake_run)

    result = service.ensure_blender_lab_mcp_server(python_command="packaged-python")

    assert result["ok"] is True
    assert result["commit"] == service.BLENDER_MCP_COMMIT
    assert any(command[:3] == ["git", "checkout", "--quiet"] for command in commands)
    pip_command = next(command for command in commands if "pip" in command)
    assert pip_command[0] == "packaged-python"
    assert "--target" in pip_command


def test_addon_install_uses_blenders_extension_manager_and_records_result(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "APP_DIR", tmp_path / "app")
    root = service._install_root()
    (service._site_packages() / "blmcp").mkdir(parents=True)
    (service._site_packages() / "blmcp" / "__init__.py").write_text("", encoding="utf-8")
    root.mkdir(parents=True, exist_ok=True)
    service._addon_archive().write_bytes(b"zip")
    service._manifest_path().write_text("{}", encoding="utf-8")
    commands = []
    monkeypatch.setattr(service, "_run", lambda command, **_kwargs: commands.append(command) or _completed(command))

    result = service.install_blender_lab_mcp(blender_executable="Blender 5.1/blender.exe")

    assert result["installed_blenders"] == ["Blender 5.1/blender.exe"]
    assert commands == [[
        "Blender 5.1/blender.exe", "--command", "extension", "install-file",
        "-r", "user_default", "-e", str(service._addon_archive()),
    ]]
