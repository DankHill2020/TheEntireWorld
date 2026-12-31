"""Discover and persist per-DCC bridge/MCP routing preferences."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from tech_connector.models.constants import TOOLS_ROOT
from tech_connector.services.mcp_config_service import (
    discover_mcp_configs,
    inspect_mcp_config,
)


DCC_TRANSPORT_HOSTS = frozenset({
    "maya", "unreal", "blender", "houdini", "substance_painter",
    "motionbuilder", "unity", "3dsmax", "photoshop", "gimp", "godot",
})

_HOST_ALIASES = {
    "maya": ("maya",),
    "unreal": ("unreal", "ue5", "enginewire", "ludus"),
    "blender": ("blender",),
    "houdini": ("houdini",),
    "substance_painter": ("substance", "painter"),
    "motionbuilder": ("motionbuilder", "mobu"),
    "unity": ("unity",),
    "3dsmax": ("3dsmax", "3ds_max", "max"),
    "photoshop": ("photoshop",),
    "gimp": ("gimp",),
    "godot": ("godot",),
}


def _normalized(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value or "").casefold()).strip("_")


def dcc_transport_preference(settings: dict[str, Any] | None, host: str) -> str:
    preferences = dict((settings or {}).get("dcc_transport_preferences") or {})
    value = str(preferences.get(_normalized(host)) or "bridge").strip()
    return value if value == "auto" or value == "bridge" or value.startswith("mcp:") else "bridge"


def set_dcc_transport_preference(
    settings: dict[str, Any], host: str, preference: str
) -> str:
    host_key = _normalized(host)
    value = str(preference or "auto").strip()
    if host_key not in DCC_TRANSPORT_HOSTS:
        raise ValueError(f"Unsupported DCC transport host: {host}")
    if value != "auto" and value != "bridge" and not value.startswith("mcp:"):
        raise ValueError(f"Unsupported DCC transport preference: {preference}")
    preferences = dict(settings.get("dcc_transport_preferences") or {})
    preferences[host_key] = value
    settings["dcc_transport_preferences"] = preferences
    return value


def external_mcp_providers(
    settings: dict[str, Any] | None,
    host: str,
    *,
    workspace: str | Path | None = None,
) -> list[dict[str, str]]:
    """Return display-safe external MCP providers relevant to one DCC."""
    host_key = _normalized(host)
    aliases = tuple(_normalized(alias) for alias in _HOST_ALIASES.get(host_key, (host_key,)))
    roots = []
    root_values = (
        (workspace,)
        if workspace is not None
        else (
            (settings or {}).get("tools_project_dir"),
            (settings or {}).get("active_project"),
            TOOLS_ROOT,
        )
    )
    for value in root_values:
        if value:
            root = Path(value).expanduser()
            if root not in roots:
                roots.append(root)
    providers: list[dict[str, str]] = []
    seen: set[str] = set()
    discovered: list[dict[str, str]] = []
    discovered_paths: set[str] = set()
    host_associated_servers: set[str] = set()
    for root in roots:
        for found in discover_mcp_configs(workspace=root):
            if found["path"] not in discovered_paths:
                discovered_paths.add(found["path"])
                discovered.append(found)
        try:
            from tech_connector.services.mcp_environment_detection_service import (
                detect_mcp_environment,
            )

            environment = detect_mcp_environment(root, probe=False)
            host_associated_servers.update(
                str(row.get("name") or "").casefold()
                for row in environment.get("servers") or []
                if str(row.get("host") or "").casefold() == host_key
                and row.get("declared")
            )
        except Exception:
            pass
    for found in discovered:
        report = inspect_mcp_config(found["path"])
        for server in report.get("servers", []):
            name = str(server.get("name") or "").strip()
            normalized_name = _normalized(name)
            if not server.get("valid") or not (
                any(alias in normalized_name for alias in aliases)
                or name.casefold() in host_associated_servers
            ):
                continue
            key = name.casefold()
            if key in seen:
                continue
            seen.add(key)
            providers.append({
                "id": f"mcp:{name}",
                "server": name,
                "label": f"MCP · {name}",
                "client": str(found.get("client") or "External"),
                "config": str(found["path"]),
                "transport": str(server.get("transport") or ""),
            })
    return providers


def dcc_transport_label(preference: str, *, bridge_connected: bool = False) -> str:
    if preference == "bridge":
        return "Bridge"
    if preference.startswith("mcp:"):
        return "MCP"
    return "Bridge"

