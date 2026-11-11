import json
from pathlib import Path

from tech_connector.services.mcp_config_service import (
    discover_mcp_configs,
    inspect_mcp_config,
    load_mcp_servers,
    merge_mcp_configs,
    scoped_mcp_config,
)
from tech_connector.services.settings_service import managed_host_mcp_server_specs, update_mcp_config
from tech_connector.services import mcphost_service


def test_loads_json_and_codex_toml_shapes(tmp_path):
    claude = tmp_path / "claude.json"
    claude.write_text(json.dumps({"mcpServers": {"maya": {"command": "python", "args": ["maya.py"]}}}))
    codex = tmp_path / "config.toml"
    codex.write_text('[mcp_servers.blender]\ncommand = "python"\nargs = ["blender.py"]\n')

    assert list(load_mcp_servers(claude)) == ["maya"]
    assert list(load_mcp_servers(codex)) == ["blender"]


def test_inspection_redacts_environment_and_headers(tmp_path):
    source = tmp_path / "mcp.json"
    source.write_text(json.dumps({"servers": {"private": {
        "type": "http", "url": "https://example.test/mcp",
        "env": {"TOKEN": "secret"}, "headers": {"Authorization": "secret"},
    }}}))

    report = inspect_mcp_config(source)

    assert report["ok"] is True
    assert report["servers"][0]["has_environment"] is True
    assert report["servers"][0]["has_headers"] is True
    assert "secret" not in json.dumps(report)


def test_merge_preserves_existing_names_and_creates_backup(tmp_path):
    target = tmp_path / "target.json"
    target.write_text(json.dumps({"mcpServers": {"maya": {"command": "managed"}}}))
    source = tmp_path / "source.json"
    source.write_text(json.dumps({"mcpServers": {
        "maya": {"command": "custom"},
        "studio": {"command": "studio-server", "args": []},
    }}))

    result = merge_mcp_configs(target, [source])
    merged = json.loads(target.read_text())

    assert result["imported"] == ["studio"]
    assert result["skipped"] == ["maya"]
    assert merged["mcpServers"]["maya"]["command"] == "managed"
    assert merged["mcpServers"]["studio"]["type"] == "local"
    assert merged["mcpServers"]["studio"]["command"] == ["studio-server"]
    assert (tmp_path / "target.json.bak").is_file()


def test_discovery_finds_common_client_configs_without_duplicates(tmp_path):
    home = tmp_path / "home"
    appdata = tmp_path / "roaming"
    workspace = tmp_path / "work"
    (appdata / "Claude").mkdir(parents=True)
    (home / ".codex").mkdir(parents=True)
    (workspace / ".cursor").mkdir(parents=True)
    (appdata / "Claude" / "claude_desktop_config.json").write_text('{"mcpServers": {}}')
    (home / ".codex" / "config.toml").write_text("")
    (workspace / ".cursor" / "mcp.json").write_text('{"mcpServers": {}}')

    found = discover_mcp_configs(home=home, appdata=appdata, workspace=workspace)

    assert {row["client"] for row in found} == {"Claude Desktop", "Codex", "Cursor workspace"}


def test_merge_translates_remote_headers_and_environment_references(tmp_path):
    target = tmp_path / "target.json"
    source = tmp_path / "source.json"
    source.write_text(json.dumps({"servers": {"docs": {
        "type": "http",
        "url": "https://example.test/mcp",
        "headers": {"X-Token": "${env:DOCS_TOKEN}"},
    }}}))

    merge_mcp_configs(target, [source])
    spec = json.loads(target.read_text())["mcpServers"]["docs"]

    assert spec == {
        "type": "remote",
        "url": "https://example.test/mcp",
        "headers": ["X-Token: ${env://DOCS_TOKEN}"],
    }


def test_managed_sidecars_include_godot():
    assert "godot" in managed_host_mcp_server_specs()


def test_restoring_managed_servers_updates_selected_config_and_preserves_custom(tmp_path, monkeypatch):
    target = tmp_path / "selected.json"
    target.write_text(json.dumps({"mcpServers": {
        "maya": {"command": "stale"},
        "studio_custom": {"command": "custom"},
    }}))
    monkeypatch.setattr(
        "tech_connector.services.settings_service.resolve_mcp_python_command",
        lambda: "packaged-python",
    )

    restored = Path(update_mcp_config(target))
    servers = json.loads(restored.read_text())["mcpServers"]

    assert restored == target
    assert servers["studio_custom"] == {"command": "custom"}
    assert servers["maya"]["command"] == "packaged-python"
    assert (tmp_path / "selected.json.bak").is_file()


def test_scoped_configs_keep_custom_servers_and_only_relevant_managed_tools(tmp_path):
    source = tmp_path / "all.json"
    source.write_text(json.dumps({"mcpServers": {
        "knowledge": {"command": "python", "args": ["knowledge.py"]},
        "maya": {"command": "python", "args": ["maya.py"]},
        "unreal": {"command": "python", "args": ["unreal.py"]},
        "blender": {"command": "python", "args": ["blender.py"]},
        "studio_custom": {"command": "custom"},
    }}))

    general = json.loads(Path(scoped_mcp_config(source, "general", output_dir=tmp_path / "out")).read_text())
    maya = json.loads(Path(scoped_mcp_config(source, "maya", output_dir=tmp_path / "out")).read_text())
    code = json.loads(Path(scoped_mcp_config(source, "code", output_dir=tmp_path / "out")).read_text())

    assert set(general["mcpServers"]) == {"knowledge", "maya", "unreal", "studio_custom"}
    assert set(maya["mcpServers"]) == {"knowledge", "maya", "studio_custom"}
    assert set(code["mcpServers"]) == {"knowledge", "studio_custom"}


def test_mcphost_runtime_scope_does_not_replace_selected_config(tmp_path, monkeypatch):
    source = tmp_path / "selected.json"
    source.write_text(json.dumps({"mcpServers": {"knowledge": {"command": "python"}}}))
    executable = tmp_path / "mcphost.exe"
    executable.write_text("")
    monkeypatch.setattr(mcphost_service, "DEFAULT_MCPHOST", str(executable))
    monkeypatch.setattr(mcphost_service, "install_components_to_tools", lambda: None)
    monkeypatch.setattr(mcphost_service, "save_settings", lambda _settings: None)
    import tech_connector.services.mcp_config_service as config_service
    monkeypatch.setattr(config_service, "APP_DIR", tmp_path / "app")

    class Bridge:
        running = False

        def start(self, command, **_kwargs):
            self.command = command

    bridge = Bridge()
    settings = {}

    ok, _display, error = mcphost_service.start_mcphost(
        bridge, settings, "ollama:qwen3.5:4b", str(source), True, role="code"
    )

    assert ok is True and error == ""
    assert settings["config"] == str(source)
    assert bridge.command[-1] != str(source)
    assert Path(bridge.command[-1]).name == "runtime_code.json"
