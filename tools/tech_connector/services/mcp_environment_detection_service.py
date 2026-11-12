"""Layered MCP discovery for editor-hosted and project-local servers."""

from __future__ import annotations

import json
import re
import socket
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from tech_connector.services.mcp_config_service import (
    discover_mcp_configs,
    inspect_mcp_config,
    load_mcp_servers,
)


def _workspace_chain(workspace: str | Path) -> list[Path]:
    start = Path(workspace).expanduser().resolve()
    if start.is_file():
        start = start.parent
    repository_root = next(
        (candidate for candidate in (start, *start.parents) if (candidate / ".git").exists()),
        None,
    )
    if repository_root is None:
        return [start]
    roots = [start]
    current = start
    while current != repository_root:
        current = current.parent
        roots.append(current)
    return roots


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _claude_project_policy(workspace: str | Path) -> dict[str, Any]:
    records = []
    for root in _workspace_chain(workspace):
        path = root / ".claude" / "settings.local.json"
        if not path.is_file():
            continue
        payload = _read_json(path)
        records.append({
            "path": str(path),
            "enable_all_project_servers": bool(payload.get("enableAllProjectMcpServers")),
            "enabled_servers": [str(value) for value in payload.get("enabledMcpjsonServers") or []],
        })
    enable_all = any(row["enable_all_project_servers"] for row in records)
    enabled = list(dict.fromkeys(
        server for row in records for server in row["enabled_servers"]
    ))
    return {
        "files": records,
        "enable_all_project_servers": enable_all,
        "enabled_servers": enabled,
        "resolution": (
            "all_declared_servers"
            if enable_all
            else ("allow_list_only" if enabled else "client_default")
        ),
    }


def _candidate_unreal_projects(workspace: str | Path) -> list[Path]:
    roots = _workspace_chain(workspace)
    candidates: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        if list(root.glob("*.uproject")):
            key = str(root).casefold()
            if key not in seen:
                seen.add(key)
                candidates.append(root)
        if root == roots[-1]:
            # The repository root may contain the Unreal project one folder
            # below it. Keep this bounded; plugin and build trees are not
            # recursively searched.
            for child in root.iterdir() if root.is_dir() else ():
                if child.is_dir() and list(child.glob("*.uproject")):
                    key = str(child.resolve()).casefold()
                    if key not in seen:
                        seen.add(key)
                        candidates.append(child.resolve())
    return candidates


def _parse_unreal_ini(path: Path) -> list[dict[str, str]]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    sections: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith((";", "#")):
            continue
        if line.startswith("[") and line.endswith("]"):
            current = {"section": line[1:-1].strip()}
            sections.append(current)
            continue
        if current is not None and "=" in line:
            key, value = line.split("=", 1)
            current[key.strip()] = value.strip()
    return sections


def _valid_port(value: Any) -> int | None:
    try:
        port = int(str(value or "").strip())
    except (TypeError, ValueError):
        return None
    return port if 1 <= port <= 65535 else None


def discover_unreal_mcp_settings(workspace: str | Path) -> list[dict[str, Any]]:
    """Read declared Unreal editor MCP ports without adopting them automatically."""

    records: list[dict[str, Any]] = []
    for project in _candidate_unreal_projects(workspace):
        ini_paths = (
            project / "Config" / "DefaultEditorPerProjectUserSettings.ini",
            project / "Saved" / "Config" / "WindowsEditor" / "EditorPerProjectUserSettings.ini",
        )
        for ini_path in ini_paths:
            if not ini_path.is_file():
                continue
            for section in _parse_unreal_ini(ini_path):
                section_name = str(section.get("section") or "")
                section_key = section_name.casefold()
                epic_port = _valid_port(section.get("ServerPortNumber"))
                if "modelcontextprotocol" in section_key and epic_port:
                    port = epic_port
                    route = str(section.get("ServerUrlPath") or "/mcp")
                    if not route.startswith("/"):
                        route = "/" + route
                    records.append({
                        "name": "unreal",
                        "owner": "Unreal ModelContextProtocol plugin",
                        "host": "unreal",
                        "transport": "streamable_http",
                        "endpoint": f"http://127.0.0.1:{port}{route}",
                        "port": port,
                        "auto_start": str(section.get("bAutoStartServer") or "").casefold() == "true",
                        "config": str(ini_path),
                        "declared_for_external_client": True,
                        "suggested_action": "match_or_offer",
                    })
                assistant_port = _valid_port(section.get("McpServerPort"))
                if assistant_port:
                    port = assistant_port
                    records.append({
                        "name": "yarin",
                        "owner": section_name or "Unreal plugin-owned assistant",
                        "host": "unreal",
                        "transport": "plugin_owned",
                        "endpoint": f"127.0.0.1:{port}",
                        "port": port,
                        "config": str(ini_path),
                        "default_content_folder": str(section.get("DefaultContentFolder") or ""),
                        "declared_for_external_client": False,
                        "suggested_action": "report_only",
                    })
                if "monolith" in section_key:
                    port_value = next((
                        value for key, value in section.items()
                        if key.casefold() in {"port", "serverport", "mcpserverport"}
                        and str(value).isdigit()
                    ), "")
                    port = _valid_port(port_value)
                    if port:
                        records.append({
                            "name": "monolith",
                            "owner": section_name,
                            "host": "unreal",
                            "transport": "http_backend",
                            "endpoint": f"127.0.0.1:{port}",
                            "port": port,
                            "config": str(ini_path),
                            "declared_for_external_client": False,
                            "suggested_action": "associate_with_stdio_proxy",
                        })
    unique: dict[tuple[str, int, str], dict[str, Any]] = {}
    for record in records:
        unique[(record["name"], int(record["port"]), record["config"])] = record
    return list(unique.values())


def _endpoint_port(spec: dict[str, Any]) -> int | None:
    url = str(spec.get("url") or "")
    if url:
        parsed = urlparse(url)
        return parsed.port or (443 if parsed.scheme == "https" else 80)
    return None


def _socket_status(port: int, timeout: float) -> str:
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=max(0.05, timeout)):
            return "listening"
    except TimeoutError:
        return "busy_or_slow"
    except OSError:
        return "offline"


def _classify_probe_failure(error: str) -> str:
    text = str(error or "").casefold()
    if not text or any(token in text for token in ("timeout", "timed out", "cancel scope")):
        return "busy_or_slow"
    if any(token in text for token in ("refused", "actively refused", "connecterror", "connection failed")):
        return "offline"
    return "unavailable"


def detect_mcp_environment(
    workspace: str | Path,
    *,
    home: str | Path | None = None,
    appdata: str | Path | None = None,
    probe: bool = False,
    timeout: float = 1.0,
) -> dict[str, Any]:
    """Combine client declarations, host settings, policy, and safe health evidence."""

    workspace_path = Path(workspace).expanduser().resolve()
    configs = discover_mcp_configs(
        workspace=workspace_path,
        home=home,
        appdata=appdata,
    )
    unreal_settings = discover_unreal_mcp_settings(workspace_path)
    inferred_by_name = {str(row["name"]).casefold(): row for row in unreal_settings}
    servers: list[dict[str, Any]] = []
    declared_names: set[str] = set()
    for found in configs:
        report = inspect_mcp_config(found["path"])
        try:
            raw_specs = load_mcp_servers(found["path"])
        except Exception:
            raw_specs = {}
        for row in report.get("servers") or []:
            name = str(row.get("name") or "")
            declared_names.add(name.casefold())
            spec = dict(raw_specs.get(name) or {})
            inferred = inferred_by_name.get(name.casefold())
            health = "not_probed"
            if row.get("command_exists") is False:
                health = "missing_dependency"
            elif probe and row.get("transport") in {"http", "sse"}:
                try:
                    from tech_connector.services.native_mcp_client_service import NativeMcpClientService

                    listing = NativeMcpClientService(found["path"]).list_tools(name, timeout=max(0.1, timeout))
                    health = "healthy" if listing.get("ok") else _classify_probe_failure(str(listing.get("error") or ""))
                except Exception as exc:
                    health = _classify_probe_failure(str(exc))
            elif probe and inferred and inferred.get("port"):
                health = _socket_status(int(inferred["port"]), timeout)
            servers.append({
                **dict(row),
                "declared": True,
                "client": str(found.get("client") or ""),
                "config": str(found["path"]),
                "health": health,
                "host": "unreal" if name.casefold() in {"unreal", "monolith"} else "",
                "endpoint_port": _endpoint_port(spec) or int((inferred or {}).get("port") or 0) or None,
                "backend": dict(inferred or {}),
            })

    for inferred in unreal_settings:
        if str(inferred["name"]).casefold() in declared_names:
            continue
        health = _socket_status(int(inferred["port"]), timeout) if probe else "not_probed"
        servers.append({
            **dict(inferred),
            "declared": False,
            "valid": True,
            "health": health,
        })

    fallbacks = []
    for project in _candidate_unreal_projects(workspace_path):
        helper = project / "Tools" / "ue_python.py"
        if helper.is_file():
            fallbacks.append({
                "kind": "unreal_mcp_python_fallback",
                "path": str(helper),
                "host": "unreal",
                "automatic": False,
            })

    policy = _claude_project_policy(workspace_path)
    declared_server_names = [str(row.get("name") or "") for row in servers if row.get("declared")]
    policy["effective_enabled_servers"] = (
        declared_server_names
        if policy["enable_all_project_servers"]
        else [name for name in declared_server_names if name in policy["enabled_servers"]]
    )
    return {
        "schema": "tech_connector.mcp_environment.v1",
        "workspace": str(workspace_path),
        "configs": configs,
        "servers": servers,
        "claude_policy": policy,
        "fallbacks": fallbacks,
        "requires_host_application": any(
            row.get("host") == "unreal" for row in servers
        ),
    }


__all__ = [
    "detect_mcp_environment",
    "discover_unreal_mcp_settings",
]
