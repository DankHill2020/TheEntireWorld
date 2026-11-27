"""Release-time coverage guarantees for preinstalled MCP services."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tech_connector.services.host_mcp_facade_service import MCP_HOSTS
from tech_connector.services.mcp_config_service import load_mcp_servers
from tech_connector.services.vendor_mcp_service import OFFICIAL_VENDOR_MCP_SERVER_NAMES


TECH_CONNECTOR_MCP_SERVICES = frozenset({"knowledge", *MCP_HOSTS})
PREINSTALLED_MCP_SERVICES = TECH_CONNECTOR_MCP_SERVICES | OFFICIAL_VENDOR_MCP_SERVER_NAMES


def preinstalled_mcp_coverage(config_path: str | Path) -> dict[str, Any]:
    """Report exact managed/vendor MCP coverage for a packaged configuration."""
    configured = load_mcp_servers(config_path)
    required = set(PREINSTALLED_MCP_SERVICES)
    available = required.intersection(configured)
    missing = required.difference(configured)
    return {
        "schema": "tech_connector.mcp_coverage.v1",
        "ok": not missing,
        "required_count": len(required),
        "configured_count": len(available),
        "tech_connector_services": sorted(TECH_CONNECTOR_MCP_SERVICES),
        "official_vendor_services": sorted(OFFICIAL_VENDOR_MCP_SERVER_NAMES),
        "missing": sorted(missing),
        "extra": sorted(set(configured).difference(required)),
    }


def require_preinstalled_mcp_coverage(config_path: str | Path) -> dict[str, Any]:
    report = preinstalled_mcp_coverage(config_path)
    if not report["ok"]:
        raise RuntimeError(
            "Packaged MCP configuration is missing required services: "
            + ", ".join(report["missing"])
        )
    return report
