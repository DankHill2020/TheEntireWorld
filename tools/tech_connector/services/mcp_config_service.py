"""Safe discovery, inspection, and import of existing MCP client configs."""

from __future__ import annotations

import json
import os
import re
import shutil
from copy import deepcopy
from pathlib import Path
from typing import Any, Iterable

from tech_connector.models.constants import APP_DIR
from tech_connector.services.host_mcp_facade_service import MCP_HOSTS
from tech_connector.services.vendor_mcp_service import (
    OFFICIAL_VENDOR_MCP_SERVER_NAMES,
    official_vendor_mcp_roles,
)

try:
    import tomllib
except ImportError:  # Python 3.9 packaged runtime
    import tomli as tomllib


class McpConfigError(ValueError):
    """Raised when an MCP config cannot be read without guessing."""


MANAGED_MCP_SERVERS = frozenset({"knowledge", *MCP_HOSTS}) | OFFICIAL_VENDOR_MCP_SERVER_NAMES


def discover_mcp_configs(
    *,
    home: str | Path | None = None,
    appdata: str | Path | None = None,
    workspace: str | Path | None = None,
) -> list[dict[str, str]]:
    """Find common MCP configs without reading or copying their secrets."""
    home_path = Path(home or Path.home())
    appdata_path = Path(appdata or os.environ.get("APPDATA") or home_path / "AppData" / "Roaming")
    workspace_path = Path(workspace).resolve() if workspace else None
    candidates: list[tuple[str, Path]] = [
        ("Claude Desktop", appdata_path / "Claude" / "claude_desktop_config.json"),
        ("Claude", home_path / ".claude.json"),
        ("Cursor", home_path / ".cursor" / "mcp.json"),
        ("GitHub Copilot", home_path / ".copilot" / "mcp-config.json"),
        ("Windsurf", home_path / ".codeium" / "windsurf" / "mcp_config.json"),
        ("Codex", home_path / ".codex" / "config.toml"),
    ]
    if workspace_path is not None:
        start = workspace_path.parent if workspace_path.is_file() else workspace_path
        search_roots = (start, *start.parents)
        # Explicit user-location roots define an isolation boundary, not a ban
        # on repository-parent discovery. Walk to a repository inside that
        # boundary, but never leak configs from an enclosing checkout.
        if home is not None or appdata is not None:
            try:
                boundary = Path(os.path.commonpath((str(start), str(home_path), str(appdata_path)))).resolve()
                search_roots = tuple(candidate for candidate in search_roots if candidate == boundary or candidate.is_relative_to(boundary))
            except (OSError, ValueError):
                search_roots = (start,)
        repository_root = next(
            (candidate for candidate in search_roots if (candidate / ".git").exists()),
            None,
        )
        workspace_roots: list[Path] = [start]
        if repository_root is not None:
            current = start
            while current != repository_root:
                current = current.parent
                workspace_roots.append(current)
        for index, root in enumerate(workspace_roots):
            suffix = "" if index == 0 else " (parent)"
            candidates.extend(
                (
                    (f"Cursor workspace{suffix}", root / ".cursor" / "mcp.json"),
                    (f"VS Code workspace{suffix}", root / ".vscode" / "mcp.json"),
                    (f"Portable workspace{suffix}", root / ".mcp.json"),
                    (f"Codex workspace{suffix}", root / ".codex" / "config.toml"),
                )
            )
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    for client, path in candidates:
        resolved = str(path.expanduser().resolve())
        key = os.path.normcase(resolved)
        if key in seen or not path.is_file():
            continue
        seen.add(key)
        found.append({"client": client, "path": resolved})
    return found


def _read_payload(path: str | Path) -> dict[str, Any]:
    source = Path(path).expanduser()
    if not source.is_file():
        raise McpConfigError(f"MCP config does not exist: {source}")
    try:
        if source.suffix.casefold() == ".toml":
            with source.open("rb") as stream:
                payload = tomllib.load(stream)
        else:
            payload = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, tomllib.TOMLDecodeError) as exc:
        raise McpConfigError(f"Could not read MCP config: {exc}") from exc
    if not isinstance(payload, dict):
        raise McpConfigError("MCP config root must be an object.")
    return payload


def load_mcp_servers(path: str | Path) -> dict[str, dict[str, Any]]:
    """Load Claude/Cursor/MCPHost JSON, VS Code JSON, or Codex TOML servers."""
    payload = _read_payload(path)
    containers = [payload.get("mcpServers"), payload.get("mcp_servers"), payload.get("servers")]
    selected = next((value for value in containers if isinstance(value, dict)), None)
    if selected is None:
        raise McpConfigError("No MCP server collection was found (mcpServers, mcp_servers, or servers).")
    servers: dict[str, dict[str, Any]] = {}
    for raw_name, raw_spec in selected.items():
        name = str(raw_name or "").strip()
        if not name:
            continue
        if not isinstance(raw_spec, dict):
            servers[name] = {"_invalid": "Server definition must be an object."}
            continue
        servers[name] = deepcopy(raw_spec)
    return servers


def _transport(spec: dict[str, Any]) -> str:
    declared = str(spec.get("type") or "").strip().casefold()
    if spec.get("command"):
        return "stdio"
    if declared in {"sse", "http", "streamable-http", "streamable_http"}:
        return "http" if declared.startswith("streamable") else declared
    if spec.get("url"):
        return "http"
    return declared or "unknown"


_ENV_REFERENCE = re.compile(r"\$\{env:([A-Za-z_][A-Za-z0-9_]*)\}")


def _mcphost_value(value: Any) -> str:
    return _ENV_REFERENCE.sub(r"${env://\1}", str(value))


def to_mcphost_spec(spec: dict[str, Any]) -> dict[str, Any]:
    """Translate common client fields into MCPHost 0.34's explicit schema."""
    transport = _transport(spec)
    if spec.get("cwd"):
        raise McpConfigError("MCPHost cannot preserve this server's working directory (cwd).")
    if transport == "stdio":
        command = spec.get("command")
        if isinstance(command, list):
            command_parts = [_mcphost_value(value) for value in command]
        elif isinstance(command, str) and command.strip():
            args = spec.get("args") or []
            if not isinstance(args, list):
                raise McpConfigError("args must be a list.")
            command_parts = [_mcphost_value(command), *[_mcphost_value(value) for value in args]]
        else:
            raise McpConfigError("stdio server requires a command string or command list.")
        environment = spec.get("environment", spec.get("env", {})) or {}
        if not isinstance(environment, dict):
            raise McpConfigError("env/environment must be an object.")
        result: dict[str, Any] = {
            "type": "local",
            "command": command_parts,
        }
        if environment:
            result["environment"] = {str(key): _mcphost_value(value) for key, value in environment.items()}
    elif transport in {"http", "sse"}:
        url = spec.get("url")
        if not isinstance(url, str) or not url.strip():
            raise McpConfigError(f"{transport} server requires a URL string.")
        result = {"type": "remote", "url": _mcphost_value(url)}
        headers: list[str] = []
        raw_headers = spec.get("headers", spec.get("http_headers", {})) or {}
        if isinstance(raw_headers, dict):
            headers.extend(f"{key}: {_mcphost_value(value)}" for key, value in raw_headers.items())
        elif isinstance(raw_headers, list):
            headers.extend(_mcphost_value(value) for value in raw_headers)
        else:
            raise McpConfigError("headers/http_headers must be an object or list.")
        env_headers = spec.get("env_http_headers") or {}
        if not isinstance(env_headers, dict):
            raise McpConfigError("env_http_headers must be an object.")
        headers.extend(f"{key}: ${{env://{value}}}" for key, value in env_headers.items())
        bearer_env = str(spec.get("bearer_token_env_var") or "").strip()
        if bearer_env:
            headers.append(f"Authorization: Bearer ${{env://{bearer_env}}}")
        if headers:
            result["headers"] = headers
    else:
        raise McpConfigError("Server needs either command/args or a supported URL transport.")
    for source_key, target_key in (("allowed_tools", "allowedTools"), ("enabled_tools", "allowedTools"), ("disabled_tools", "excludedTools")):
        values = spec.get(source_key)
        if values is not None:
            if not isinstance(values, list):
                raise McpConfigError(f"{source_key} must be a list.")
            result[target_key] = [str(value) for value in values]
    return result


def inspect_mcp_config(path: str | Path) -> dict[str, Any]:
    """Return a display-safe report. Commands are shown, env/header values are not."""
    source = str(Path(path).expanduser().resolve())
    try:
        servers = load_mcp_servers(source)
    except McpConfigError as exc:
        return {"ok": False, "path": source, "servers": [], "errors": [str(exc)]}
    rows = []
    for name, spec in sorted(servers.items(), key=lambda item: item[0].casefold()):
        errors: list[str] = []
        transport = _transport(spec)
        if "_invalid" in spec:
            errors.append(str(spec["_invalid"]))
        elif transport == "stdio":
            command = spec.get("command")
            if not (
                isinstance(command, str) and command.strip()
                or isinstance(command, list) and command
            ):
                errors.append("stdio server requires a command string or command list.")
            if "args" in spec and not isinstance(spec.get("args"), list):
                errors.append("args must be a list.")
        elif transport in {"http", "sse"}:
            if not isinstance(spec.get("url"), str) or not str(spec.get("url") or "").strip():
                errors.append(f"{transport} server requires a URL string.")
        else:
            errors.append("Server needs either command/args or a supported URL transport.")
        if "env" in spec and not isinstance(spec.get("env"), dict):
            errors.append("env must be an object.")
        if "environment" in spec and not isinstance(spec.get("environment"), dict):
            errors.append("environment must be an object.")
        try:
            to_mcphost_spec(spec)
        except McpConfigError as exc:
            errors.append(str(exc))
        command_exists: bool | None = None
        command_text = ""
        if transport == "stdio":
            command = spec.get("command")
            command_text = str(command[0] if isinstance(command, list) and command else command or "")
            expanded = Path(os.path.expandvars(os.path.expanduser(command_text))) if command_text else None
            path_like = bool(
                expanded
                and (expanded.is_absolute() or "/" in command_text or "\\" in command_text)
                and "${" not in command_text
            )
            if path_like:
                command_exists = expanded.is_file()
                if not command_exists:
                    errors.append(f"Declared MCP command does not exist: {expanded}")
        rows.append(
            {
                "name": name,
                "transport": transport,
                "command": str(spec.get("command") or ""),
                "command_exists": command_exists,
                "url": str(spec.get("url") or ""),
                "has_environment": bool(spec.get("env")),
                "has_headers": bool(spec.get("headers") or spec.get("http_headers") or spec.get("env_http_headers")),
                "valid": not errors,
                "errors": errors,
            }
        )
    return {
        "ok": all(row["valid"] for row in rows),
        "path": source,
        "server_count": len(rows),
        "servers": rows,
        "errors": [],
    }


def save_external_mcp_server(
    target: str | Path,
    name: str,
    spec: dict[str, Any],
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Safely add one user-defined server to a portable MCP JSON config."""
    target_path = Path(target).expanduser()
    server_name = str(name or "").strip()
    if not server_name:
        raise McpConfigError("MCP server name is required.")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", server_name):
        raise McpConfigError("Use letters, numbers, dots, dashes, or underscores for the server name.")
    candidate = deepcopy(dict(spec or {}))
    validation_payload = {"mcpServers": {server_name: candidate}}
    target_path.parent.mkdir(parents=True, exist_ok=True)
    validation_path = target_path.with_name(f".{target_path.name}.validate")
    try:
        validation_path.write_text(json.dumps(validation_payload, indent=2) + "\n", encoding="utf-8")
        report = inspect_mcp_config(validation_path)
    finally:
        validation_path.unlink(missing_ok=True)
    if not report.get("ok"):
        errors = report.get("servers", [{}])[0].get("errors", [])
        raise McpConfigError("; ".join(errors) or "Invalid MCP server definition.")

    payload = _read_payload(target_path) if target_path.exists() else {}
    servers = payload.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        raise McpConfigError("Target mcpServers value must be an object.")
    if server_name in servers and not overwrite:
        raise McpConfigError(f"MCP server already exists: {server_name}")
    backup = ""
    if target_path.exists():
        backup_path = target_path.with_suffix(target_path.suffix + ".bak")
        shutil.copy2(target_path, backup_path)
        backup = str(backup_path)
    servers[server_name] = candidate
    temporary = target_path.with_suffix(target_path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    temporary.replace(target_path)
    return {"ok": True, "path": str(target_path), "name": server_name, "backup": backup}


def merge_mcp_configs(
    target: str | Path,
    sources: Iterable[str | Path],
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Import servers into an MCPHost JSON config with a recoverable backup."""
    target_path = Path(target).expanduser()
    if target_path.exists():
        payload = _read_payload(target_path)
    else:
        payload = {}
    target_servers = payload.setdefault("mcpServers", {})
    if not isinstance(target_servers, dict):
        raise McpConfigError("Target mcpServers value must be an object.")
    imported: list[str] = []
    skipped: list[str] = []
    invalid: list[str] = []
    for source in sources:
        source_servers = load_mcp_servers(source)
        report = {row["name"]: row for row in inspect_mcp_config(source).get("servers", [])}
        for name, spec in source_servers.items():
            if not report.get(name, {}).get("valid", False):
                invalid.append(name)
                continue
            if name in target_servers and not overwrite:
                skipped.append(name)
                continue
            try:
                target_servers[name] = to_mcphost_spec(spec)
            except McpConfigError:
                invalid.append(name)
                continue
            imported.append(name)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    backup = ""
    if target_path.exists():
        backup_path = target_path.with_suffix(target_path.suffix + ".bak")
        shutil.copy2(target_path, backup_path)
        backup = str(backup_path)
    temporary = target_path.with_suffix(target_path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    temporary.replace(target_path)
    return {
        "ok": not invalid,
        "target": str(target_path.resolve()),
        "backup": backup,
        "imported": sorted(set(imported), key=str.casefold),
        "skipped": sorted(set(skipped), key=str.casefold),
        "invalid": sorted(set(invalid), key=str.casefold),
    }


def scoped_mcp_config(
    source: str | Path,
    role: str,
    *,
    output_dir: str | Path | None = None,
    external_sources: Iterable[dict[str, str]] = (),
) -> str:
    """Create a role-sized config with managed and discovered user MCP servers."""
    source_path = Path(source).expanduser()
    payload = _read_payload(source_path)
    servers = load_mcp_servers(source_path)
    role_key = str(role or "general").strip().casefold()
    if role_key == "max":
        role_key = "3dsmax"
    if role_key == "dcc":
        allowed_managed = set(MANAGED_MCP_SERVERS)
    elif role_key in MCP_HOSTS:
        allowed_managed = {"knowledge", role_key}
        allowed_managed.update(
            name for name in OFFICIAL_VENDOR_MCP_SERVER_NAMES
            if role_key in official_vendor_mcp_roles(name)
        )
    elif role_key == "general":
        # General chat keeps the fast Tech Connector defaults. Vendor endpoints
        # are loaded only for the corresponding DCC role so a closed editor or
        # offline documentation service cannot slow unrelated prompts.
        allowed_managed = {"knowledge", "maya", "unreal"}
    else:
        allowed_managed = {"knowledge"}
    selected = {
        name: spec
        for name, spec in servers.items()
        if name not in MANAGED_MCP_SERVERS or name in allowed_managed
    }
    fingerprints = {
        json.dumps(spec, sort_keys=True, separators=(",", ":"), default=str)
        for spec in selected.values()
    }
    for source_info in external_sources:
        external_path = str(source_info.get("path") or "").strip()
        client = str(source_info.get("client") or "External").strip()
        if not external_path:
            continue
        try:
            external_servers = load_mcp_servers(external_path)
        except McpConfigError:
            continue
        client_slug = re.sub(r"[^a-z0-9]+", "_", client.casefold()).strip("_") or "external"
        for raw_name, raw_spec in external_servers.items():
            if raw_spec.get("disabled") is True or raw_spec.get("enabled") is False:
                continue
            try:
                translated = to_mcphost_spec(raw_spec)
            except McpConfigError:
                continue
            fingerprint = json.dumps(
                translated,
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            )
            if fingerprint in fingerprints:
                continue
            name = str(raw_name or "").strip()
            if not name:
                continue
            if name in selected:
                name = f"{client_slug}__{name}"
                suffix = 2
                base_name = name
                while name in selected:
                    name = f"{base_name}_{suffix}"
                    suffix += 1
            selected[name] = translated
            fingerprints.add(fingerprint)
    scoped_payload = deepcopy(payload)
    scoped_payload.pop("mcp_servers", None)
    scoped_payload.pop("servers", None)
    scoped_payload["mcpServers"] = selected
    destination_root = Path(output_dir) if output_dir else APP_DIR / "mcp"
    destination_root.mkdir(parents=True, exist_ok=True)
    safe_role = re.sub(r"[^a-z0-9_.-]+", "_", role_key) or "general"
    destination = destination_root / f"runtime_{safe_role}.json"
    temporary = destination.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(scoped_payload, indent=2), encoding="utf-8")
    temporary.replace(destination)
    return str(destination)


def runtime_mcp_config(
    settings: dict[str, Any],
    *,
    role: str = "general",
    source: str | Path | None = None,
    output_dir: str | Path | None = None,
) -> str:
    """Build the non-destructive runtime overlay used by MCPHost and native MCP calls."""
    selected_source = str(source or settings.get("config") or "").strip()
    if not selected_source:
        raise McpConfigError("No MCP configuration is selected.")
    include_external = bool(settings.get("include_discovered_mcp_servers", True))
    discovered = []
    if include_external and str(role or "general").casefold() in {"general", "dcc"}:
        workspace = (
            settings.get("tools_project_dir")
            or settings.get("active_project")
            or None
        )
        selected_resolved = os.path.normcase(str(Path(selected_source).expanduser().resolve()))
        discovered = [
            item
            for item in discover_mcp_configs(workspace=workspace)
            if os.path.normcase(str(Path(item["path"]).expanduser().resolve())) != selected_resolved
        ]
    return scoped_mcp_config(
        selected_source,
        role,
        output_dir=output_dir,
        external_sources=discovered,
    )
