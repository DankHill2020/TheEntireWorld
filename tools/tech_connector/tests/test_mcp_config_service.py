import json
import shutil
from pathlib import Path

import pytest

from tech_connector.services.mcp_config_service import (
    discover_mcp_configs,
    inspect_mcp_config,
    save_external_mcp_server,
    load_mcp_servers,
    merge_mcp_configs,
    runtime_mcp_config,
    scoped_mcp_config,
)
from tech_connector.services.settings_service import managed_host_mcp_server_specs, update_mcp_config
from tech_connector.services import mcphost_service
from tech_connector.packaging.stage_package import validate_staged_package
from tech_connector.services.vendor_mcp_service import (
    OFFICIAL_VENDOR_MCP_CATALOG,
    official_vendor_mcp_server_specs,
)
from tech_connector.services.mcp_coverage_service import (
    PREINSTALLED_MCP_SERVICES,
    preinstalled_mcp_coverage,
)
from tech_connector.services.host_mcp_facade_service import MCP_HOSTS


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


def test_workspace_discovery_walks_up_to_repository_config(tmp_path):
    repository = tmp_path / "repo"
    workspace = repository / "Game Project"
    (repository / ".git").mkdir(parents=True)
    workspace.mkdir()
    config = repository / ".mcp.json"
    config.write_text('{"mcpServers": {"unreal": {"type": "http", "url": "http://127.0.0.1:8000/mcp"}}}')

    found = discover_mcp_configs(
        home=tmp_path / "home",
        appdata=tmp_path / "appdata",
        workspace=workspace,
    )

    portable = next(row for row in found if row["path"] == str(config.resolve()))
    assert portable["client"] == "Portable workspace (parent)"


def test_inspection_reports_missing_absolute_stdio_command(tmp_path):
    missing = tmp_path / "Plugin Folder" / "missing_proxy.exe"
    config = tmp_path / ".mcp.json"
    config.write_text(json.dumps({"mcpServers": {"proxy": {"command": str(missing)}}}))

    row = inspect_mcp_config(config)["servers"][0]

    assert row["valid"] is False
    assert row["command_exists"] is False
    assert "does not exist" in row["errors"][0]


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


def test_every_supported_service_has_a_preinstalled_mcp_definition(tmp_path, monkeypatch):
    target = tmp_path / "all-services.json"
    monkeypatch.setattr(
        "tech_connector.services.settings_service.resolve_mcp_python_command",
        lambda: "packaged-python",
    )

    update_mcp_config(target)
    report = preinstalled_mcp_coverage(target)

    assert report["ok"] is True
    assert report["missing"] == []
    assert report["configured_count"] == len(PREINSTALLED_MCP_SERVICES)

    for host in MCP_HOSTS:
        scoped = json.loads(Path(scoped_mcp_config(
            target, host, output_dir=tmp_path / "roles",
        )).read_text(encoding="utf-8"))
        assert "knowledge" in scoped["mcpServers"]
        assert host in scoped["mcpServers"]


def test_core_package_validation_fails_closed_when_mcp_coverage_regresses(tmp_path):
    relative = Path("tech_connector/knowledge/mcp_unreal_maya_knowledge_config.json")
    package = tmp_path / "package"
    target = package / relative
    target.parent.mkdir(parents=True)
    source = Path(__file__).resolve().parents[1] / "knowledge" / relative.name
    shutil.copy2(source, target)

    validate_staged_package(package, required_files=(relative.as_posix(),))
    payload = json.loads(target.read_text(encoding="utf-8"))
    payload["mcpServers"].pop("unreal")
    target.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(RuntimeError, match="missing required services: unreal"):
        validate_staged_package(package, required_files=(relative.as_posix(),))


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
    assert servers["epic_unreal"] == {
        "type": "remote", "url": "http://127.0.0.1:8000/mcp",
    }
    assert servers["autodesk_product_help"] == {
        "type": "remote",
        "url": "https://developer.api.autodesk.com/knowledge/public/v1/mcp",
    }
    assert servers["unity_cli"] == {
        "type": "stdio",
        "command": "unity",
        "args": ["mcp", "--exclude-tools", "eval"],
    }
    assert (tmp_path / "selected.json.bak").is_file()


def test_official_vendor_catalog_is_provenance_checked_and_safety_gates_blender():
    assert set(OFFICIAL_VENDOR_MCP_CATALOG) == {
        "epic_unreal", "autodesk_product_help", "blender_lab", "unity_cli",
        "adobe_creative_cloud_preview", "autodesk_maya", "autodesk_3dsmax",
    }
    assert all(
        entry["provenance"] == "official_vendor"
        for entry in OFFICIAL_VENDOR_MCP_CATALOG.values()
    )
    blender = OFFICIAL_VENDOR_MCP_CATALOG["blender_lab"]
    assert blender["default_enabled"] is True
    assert blender["risk"] == "unrestricted_generated_code"
    assert official_vendor_mcp_server_specs()["blender_lab"]["args"] == [
        "-m", "tech_connector.services.blender_lab_mcp_launcher",
    ]
    assert OFFICIAL_VENDOR_MCP_CATALOG["autodesk_product_help"]["risk"] == "read_only"
    assert "unity_cli" in official_vendor_mcp_server_specs()
    assert "adobe_creative_cloud_preview" not in official_vendor_mcp_server_specs()
    assert "autodesk_maya" not in official_vendor_mcp_server_specs()
    assert "authentication token" in OFFICIAL_VENDOR_MCP_CATALOG["autodesk_maya"]["note"]


def test_vendor_servers_are_role_scoped_away_from_general_chat(tmp_path):
    source = tmp_path / "vendor.json"
    source.write_text(json.dumps({"mcpServers": {
        "knowledge": {"command": "python"},
        "maya": {"command": "maya"},
        "unreal": {"command": "unreal"},
        **official_vendor_mcp_server_specs(),
    }}))

    general = json.loads(Path(scoped_mcp_config(source, "general", output_dir=tmp_path / "g")).read_text())
    maya = json.loads(Path(scoped_mcp_config(source, "maya", output_dir=tmp_path / "m")).read_text())
    unreal = json.loads(Path(scoped_mcp_config(source, "unreal", output_dir=tmp_path / "u")).read_text())
    unity = json.loads(Path(scoped_mcp_config(source, "unity", output_dir=tmp_path / "y")).read_text())

    assert "epic_unreal" not in general["mcpServers"]
    assert "autodesk_product_help" not in general["mcpServers"]
    assert "autodesk_product_help" in maya["mcpServers"]
    assert "epic_unreal" in unreal["mcpServers"]
    assert "unity_cli" in unity["mcpServers"]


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


def test_runtime_overlay_adds_external_servers_without_rewriting_source(tmp_path, monkeypatch):
    source = tmp_path / "selected.json"
    source_payload = {"mcpServers": {
        "knowledge": {"command": "python", "args": ["knowledge.py"]},
        "blender": {"command": "managed-blender"},
    }}
    source.write_text(json.dumps(source_payload))
    external = tmp_path / "blender-user.json"
    external_payload = {"mcpServers": {
        "blender": {"command": "user-blender"},
        "studio_tools": {"command": "studio-tools", "args": ["--mcp"]},
        "disabled_tool": {"command": "do-not-run", "enabled": False},
    }}
    external.write_text(json.dumps(external_payload))
    monkeypatch.setattr(
        "tech_connector.services.mcp_config_service.discover_mcp_configs",
        lambda **_kwargs: [{"client": "Blender Add-on", "path": str(external)}],
    )

    runtime = Path(runtime_mcp_config(
        {"config": str(source), "include_discovered_mcp_servers": True},
        role="dcc",
        output_dir=tmp_path / "runtime",
    ))
    servers = json.loads(runtime.read_text())["mcpServers"]

    assert set(servers) == {"knowledge", "blender", "blender_add_on__blender", "studio_tools"}
    assert servers["blender"]["command"] == "managed-blender"
    assert servers["blender_add_on__blender"]["command"] == ["user-blender"]
    assert json.loads(source.read_text()) == source_payload
    assert json.loads(external.read_text()) == external_payload


def test_runtime_overlay_can_be_disabled_and_is_not_duplicated_across_worker_roles(tmp_path, monkeypatch):
    source = tmp_path / "selected.json"
    source.write_text(json.dumps({"mcpServers": {"knowledge": {"command": "python"}}}))
    external = tmp_path / "external.json"
    external.write_text(json.dumps({"mcpServers": {"user_server": {"command": "external"}}}))
    monkeypatch.setattr(
        "tech_connector.services.mcp_config_service.discover_mcp_configs",
        lambda **_kwargs: [{"client": "Unreal", "path": str(external)}],
    )

    disabled = Path(runtime_mcp_config(
        {"config": str(source), "include_discovered_mcp_servers": False},
        output_dir=tmp_path / "disabled",
    ))
    worker = Path(runtime_mcp_config(
        {"config": str(source), "include_discovered_mcp_servers": True},
        role="code",
        output_dir=tmp_path / "worker",
    ))

    assert set(json.loads(disabled.read_text())["mcpServers"]) == {"knowledge"}
    assert set(json.loads(worker.read_text())["mcpServers"]) == {"knowledge"}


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


def test_save_external_mcp_server_preserves_existing_servers_and_backs_up(tmp_path):
    target = tmp_path / ".mcp.json"
    target.write_text(json.dumps({"mcpServers": {"existing": {"command": "existing-tool"}}}))

    result = save_external_mcp_server(
        target,
        "third_party_maya",
        {"command": "maya-mcp", "args": [], "env": {"MAYA_MCP_PORT": "7002"}},
    )

    assert result["ok"] is True
    assert Path(result["backup"]).is_file()
    assert set(load_mcp_servers(target)) == {"existing", "third_party_maya"}
