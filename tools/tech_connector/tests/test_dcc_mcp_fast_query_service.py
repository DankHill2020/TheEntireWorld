from __future__ import annotations

import json

from tech_connector.services.dcc_mcp_fast_query_service import (
    format_fast_mcp_dcc_result,
    resolve_fast_mcp_dcc_query,
)


def _settings(tmp_path):
    (tmp_path / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"studio_maya": {"command": "maya-mcp"}}}),
        encoding="utf-8",
    )
    return {
        "tools_project_dir": str(tmp_path),
        "dcc_transport_preferences": {"maya": "mcp:studio_maya"},
    }


def test_simple_maya_selection_question_uses_direct_mcp_query(tmp_path):
    query = resolve_fast_mcp_dcc_query("In Maya what's selected?", _settings(tmp_path))

    assert query is not None
    assert query["server"] == "studio_maya"
    assert query["tool_candidates"][0] == "selection.get"


def test_mutating_or_non_mcp_requests_do_not_use_fast_query(tmp_path):
    settings = _settings(tmp_path)

    assert resolve_fast_mcp_dcc_query("In Maya select the elbow", settings) is None
    settings["dcc_transport_preferences"]["maya"] = "bridge"
    assert resolve_fast_mcp_dcc_query("In Maya what's selected?", settings) is None


def test_fast_query_result_is_compact():
    message = format_fast_mcp_dcc_result({
        "ok": True,
        "host_label": "Maya",
        "result_key": "selection",
        "structured_content": {"selection": ["front_L_elbow", "front_R_elbow"]},
    })

    assert message == "Maya selection: front_L_elbow, front_R_elbow"
