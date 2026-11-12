from __future__ import annotations

import json

from tech_connector.services.mcp_environment_detection_service import (
    detect_mcp_environment,
)


def test_editor_hosted_mcp_environment_is_detected_without_adopting_plugin_agent(tmp_path):
    repository = tmp_path / "goblinRaid"
    project = repository / "GoblinSiege 5.8"
    (repository / ".git").mkdir(parents=True)
    (project / "Config").mkdir(parents=True)
    (project / "Saved" / "Config" / "WindowsEditor").mkdir(parents=True)
    (project / "Tools").mkdir(parents=True)
    (project / "GoblinSiege.uproject").write_text("{}", encoding="utf-8")
    (project / "Tools" / "ue_python.py").write_text("# fallback", encoding="utf-8")

    missing_proxy = project / "Plugins" / "Monolith" / "Binaries" / "monolith_proxy.exe"
    (repository / ".mcp.json").write_text(json.dumps({
        "mcpServers": {
            "unreal": {"type": "http", "url": "http://127.0.0.1:8000/mcp"},
            "monolith": {"command": str(missing_proxy), "args": []},
        },
    }), encoding="utf-8")
    (project / "Config" / "DefaultEditorPerProjectUserSettings.ini").write_text(
        "\n".join((
            "[/Script/ModelContextProtocolEngine.ModelContextProtocolSettings]",
            "ServerUrlPath=/mcp",
            "ServerPortNumber=8000",
            "bAutoStartServer=True",
            "[MonolithSettings]",
            "Port=9316",
        )),
        encoding="utf-8",
    )
    (project / "Saved" / "Config" / "WindowsEditor" / "EditorPerProjectUserSettings.ini").write_text(
        "\n".join((
            "[/Script/AscentAIAgent.AscentAIAgentSettings]",
            "McpServerPort=8890",
            "DefaultContentFolder=/Game/Yarin",
        )),
        encoding="utf-8",
    )
    (repository / ".claude").mkdir()
    (repository / ".claude" / "settings.local.json").write_text(json.dumps({
        "enableAllProjectMcpServers": True,
        "enabledMcpjsonServers": ["unreal"],
    }), encoding="utf-8")

    report = detect_mcp_environment(
        project,
        home=tmp_path / "home",
        appdata=tmp_path / "appdata",
        probe=False,
    )

    by_name = {row["name"]: row for row in report["servers"]}
    assert by_name["unreal"]["declared"] is True
    assert by_name["unreal"]["backend"]["endpoint"] == "http://127.0.0.1:8000/mcp"
    assert by_name["monolith"]["health"] == "missing_dependency"
    assert by_name["monolith"]["backend"]["port"] == 9316
    assert by_name["yarin"]["declared"] is False
    assert by_name["yarin"]["suggested_action"] == "report_only"
    assert report["claude_policy"]["resolution"] == "all_declared_servers"
    assert set(report["claude_policy"]["effective_enabled_servers"]) == {"unreal", "monolith"}
    assert report["fallbacks"][0]["path"].endswith("ue_python.py")


def test_slow_http_probe_is_not_reported_as_down(tmp_path, monkeypatch):
    repository = tmp_path / "repo"
    repository.mkdir()
    (repository / ".git").mkdir()
    (repository / ".mcp.json").write_text(json.dumps({
        "mcpServers": {
            "unreal": {"type": "http", "url": "http://127.0.0.1:8000/mcp"},
        },
    }), encoding="utf-8")
    monkeypatch.setattr(
        "tech_connector.services.native_mcp_client_service.NativeMcpClientService.list_tools",
        lambda *_args, **_kwargs: {"ok": False, "error": "request timed out"},
    )

    report = detect_mcp_environment(
        repository,
        home=tmp_path / "home",
        appdata=tmp_path / "appdata",
        probe=True,
        timeout=0.1,
    )

    unreal = next(row for row in report["servers"] if row["name"] == "unreal")
    assert unreal["health"] == "busy_or_slow"
