from __future__ import annotations

import json

import pytest

from tech_connector.services.dcc_transport_service import (
    dcc_transport_label,
    dcc_transport_preference,
    external_mcp_providers,
    set_dcc_transport_preference,
)


def test_transport_preference_defaults_and_persists():
    settings = {}
    assert dcc_transport_preference(settings, "maya") == "bridge"
    assert set_dcc_transport_preference(settings, "maya", "mcp:studio_maya") == "mcp:studio_maya"
    assert dcc_transport_preference(settings, "maya") == "mcp:studio_maya"
    assert dcc_transport_label("mcp:studio_maya", bridge_connected=True) == "MCP"


def test_transport_preference_rejects_unknown_host():
    with pytest.raises(ValueError):
        set_dcc_transport_preference({}, "unknown_dcc", "bridge")


def test_external_mcp_providers_are_filtered_by_host(tmp_path):
    (tmp_path / ".mcp.json").write_text(
        json.dumps({
            "mcpServers": {
                "third_party_maya": {"command": "maya-mcp"},
                "unreal_enginewire": {"command": "node", "args": ["server.js"]},
                "ludus-mcp": {"url": "https://mcp.ludusengine.com/mcp"},
                "unrelated": {"command": "tool"},
            }
        }),
        encoding="utf-8",
    )
    maya = external_mcp_providers({}, "maya", workspace=tmp_path)
    unreal = external_mcp_providers({}, "unreal", workspace=tmp_path)
    maya_servers = [item["server"] for item in maya]
    unreal_servers = [item["server"] for item in unreal]
    # Discovery intentionally merges workspace and user-level MCP clients. The
    # test must prove host filtering without assuming the developer has no
    # globally configured provider.
    assert "third_party_maya" in maya_servers
    assert "unreal_enginewire" in unreal_servers
    assert "ludus-mcp" in unreal_servers
    assert "unrelated" not in maya_servers
    assert "unrelated" not in unreal_servers
    assert len(maya_servers) == len(set(maya_servers))
    assert len(unreal_servers) == len(set(unreal_servers))


def test_unreal_host_settings_associate_neutrally_named_stdio_proxy(tmp_path):
    repository = tmp_path / "repo"
    project = repository / "Game 5.8"
    proxy = project / "Plugins" / "Monolith" / "Binaries" / "monolith_proxy.exe"
    proxy.parent.mkdir(parents=True)
    proxy.write_text("", encoding="utf-8")
    (repository / ".git").mkdir()
    (project / "Game.uproject").write_text("{}", encoding="utf-8")
    (project / "Config").mkdir()
    (project / "Config" / "DefaultEditorPerProjectUserSettings.ini").write_text(
        "[MonolithSettings]\nPort=9316\n",
        encoding="utf-8",
    )
    (repository / ".mcp.json").write_text(json.dumps({
        "mcpServers": {"monolith": {"command": str(proxy), "args": []}},
    }), encoding="utf-8")

    unreal = external_mcp_providers({}, "unreal", workspace=project)

    assert [item["server"] for item in unreal] == ["monolith"]
