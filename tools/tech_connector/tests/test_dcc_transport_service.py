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
                "unrelated": {"command": "tool"},
            }
        }),
        encoding="utf-8",
    )
    maya = external_mcp_providers({}, "maya", workspace=tmp_path)
    unreal = external_mcp_providers({}, "unreal", workspace=tmp_path)
    assert [item["server"] for item in maya] == ["third_party_maya"]
    assert [item["server"] for item in unreal] == ["unreal_enginewire"]
