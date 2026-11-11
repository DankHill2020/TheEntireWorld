"""Native MCP discovery and execution for Tech Connector action plans."""

from __future__ import annotations

import asyncio
import os
import re
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Callable

from tech_connector.services.mcp_config_service import McpConfigError, load_mcp_servers


_ENV_PATTERNS = (
    re.compile(r"\$\{env://([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}"),
    re.compile(r"\$\{env:([A-Za-z_][A-Za-z0-9_]*)\}"),
    re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}"),
)

_INVENTORY_CACHE: dict[tuple[str, int, str], tuple[float, dict[str, Any]]] = {}
_INVENTORY_CACHE_LOCK = threading.Lock()


def _expand_environment(value: Any) -> str:
    text = str(value)
    for pattern in _ENV_PATTERNS:
        def replace(match):
            name = match.group(1)
            default = match.group(2) if match.lastindex and match.lastindex >= 2 else None
            if name in os.environ:
                return os.environ[name]
            if default is not None:
                return default
            raise McpConfigError(f"Required MCP environment variable is not set: {name}")

        text = pattern.sub(replace, text)
    return text


def _headers(spec: dict[str, Any]) -> dict[str, str]:
    raw = spec.get("headers", spec.get("http_headers", {})) or {}
    if isinstance(raw, dict):
        result = {str(key): _expand_environment(value) for key, value in raw.items()}
    elif isinstance(raw, list):
        result = {}
        for item in raw:
            name, separator, value = _expand_environment(item).partition(":")
            if not separator or not name.strip():
                raise McpConfigError("Remote MCP headers must use 'Name: value'.")
            result[name.strip()] = value.strip()
    else:
        raise McpConfigError("Remote MCP headers must be an object or list.")
    bearer_env = str(spec.get("bearer_token_env_var") or "").strip()
    if bearer_env:
        if bearer_env not in os.environ:
            raise McpConfigError(f"Required MCP environment variable is not set: {bearer_env}")
        result.setdefault("Authorization", f"Bearer {os.environ[bearer_env]}")
    for name, env_name in dict(spec.get("env_http_headers") or {}).items():
        if str(env_name) not in os.environ:
            raise McpConfigError(f"Required MCP environment variable is not set: {env_name}")
        result[str(name)] = os.environ[str(env_name)]
    return result


def _serialize(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json", exclude_none=True)
    if isinstance(value, list):
        return [_serialize(item) for item in value]
    if isinstance(value, tuple):
        return [_serialize(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _serialize(item) for key, item in value.items()}
    return value


def _redact_sensitive(value: Any) -> Any:
    if isinstance(value, dict):
        redacted = {}
        for key, item in value.items():
            normalized = str(key).casefold().replace("-", "_")
            if any(marker in normalized for marker in (
                "password", "passwd", "secret", "token", "api_key", "apikey",
                "authorization", "credential", "private_key",
            )):
                redacted[str(key)] = "[REDACTED]"
            else:
                redacted[str(key)] = _redact_sensitive(item)
        return redacted
    if isinstance(value, list):
        return [_redact_sensitive(item) for item in value]
    if isinstance(value, tuple):
        return [_redact_sensitive(item) for item in value]
    return value


def _run_async(coro):
    """Run an MCP coroutine from worker or UI threads without nesting event loops."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    result: list[Any] = []
    failure: list[BaseException] = []

    def worker():
        try:
            result.append(asyncio.run(coro))
        except BaseException as exc:
            failure.append(exc)

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    thread.join()
    if failure:
        raise failure[0]
    return result[0]


class NativeMcpClientService:
    """Connect to configured MCP servers without routing the model through MCPHost."""

    def __init__(
        self,
        config_path: str | Path,
        *,
        connector: Callable[[dict[str, Any]], Any] | None = None,
    ) -> None:
        self.config_path = str(Path(config_path).expanduser())
        self._connector = connector or self._default_connector

    def configured_servers(self) -> list[dict[str, Any]]:
        servers = load_mcp_servers(self.config_path)
        return [
            {
                "name": name,
                "transport": "stdio" if spec.get("command") else str(spec.get("type") or "http"),
            }
            for name, spec in sorted(servers.items(), key=lambda item: item[0].casefold())
        ]

    def list_tools(self, server: str, *, timeout: float = 15.0) -> dict[str, Any]:
        return _run_async(self._list_tools(server, timeout=float(timeout)))

    def compact_inventory(
        self,
        prompt: str = "",
        *,
        timeout: float = 4.0,
        cache_ttl: float = 300.0,
        max_tools: int = 128,
    ) -> dict[str, Any]:
        """Return a credential-free capability packet for prompt planning.

        Server names are always cheap to report. Live tool discovery is limited
        to a server explicitly named by the prompt, or the sole configured
        server when the prompt explicitly asks for MCP.
        """
        servers = self.configured_servers()
        packet: dict[str, Any] = {
            "schema": "tech_connector.mcp_prompt_context.v1",
            "configured": bool(servers),
            "servers": servers,
            "selected_server": "",
            "tools": [],
            "discovery_status": "not_requested",
        }
        normalized = str(prompt or "").casefold()
        explicit_mcp = bool(re.search(r"\bmcp\b", normalized))
        named = [item for item in servers if str(item["name"]).casefold() in normalized]
        selected = named[0] if len(named) == 1 else (servers[0] if explicit_mcp and len(servers) == 1 else None)
        if selected is None or (not explicit_mcp and not named):
            return packet

        server = str(selected["name"])
        packet["selected_server"] = server
        try:
            modified = Path(self.config_path).resolve().stat().st_mtime_ns
        except OSError:
            modified = 0
        cache_key = (str(Path(self.config_path).resolve()), modified, server)
        now = time.monotonic()
        with _INVENTORY_CACHE_LOCK:
            cached = _INVENTORY_CACHE.get(cache_key)
        if cached and now - cached[0] <= max(0.0, float(cache_ttl)):
            listing = dict(cached[1])
            packet["discovery_status"] = "cached"
        else:
            listing = self.list_tools(server, timeout=timeout)
            if listing.get("ok"):
                with _INVENTORY_CACHE_LOCK:
                    stale_keys = [
                        key
                        for key in _INVENTORY_CACHE
                        if key[0] == cache_key[0] and key[1] != cache_key[1]
                    ]
                    for key in stale_keys:
                        _INVENTORY_CACHE.pop(key, None)
                    _INVENTORY_CACHE[cache_key] = (now, dict(listing))
            packet["discovery_status"] = "completed" if listing.get("ok") else "unavailable"

        packet["discovery_elapsed_ms"] = float(listing.get("elapsed_ms") or 0.0)
        if not listing.get("ok"):
            packet["discovery_error"] = str(listing.get("error") or "Tool discovery failed.")
            return packet
        compact_tools = []
        for item in list(listing.get("tools") or [])[: max(0, int(max_tools))]:
            annotations = dict(item.get("annotations") or {})
            compact_tools.append(
                {
                    "name": str(item.get("name") or ""),
                    "description": str(item.get("description") or "")[:240],
                    "input_schema": dict(item.get("inputSchema") or item.get("input_schema") or {}),
                    "read_only": bool(
                        annotations.get("readOnlyHint") or annotations.get("read_only_hint")
                    ),
                    "destructive": bool(
                        annotations.get("destructiveHint") or annotations.get("destructive_hint")
                    ),
                }
            )
        packet["tools"] = compact_tools
        packet["tool_count"] = int(listing.get("tool_count") or len(compact_tools))
        packet["truncated"] = packet["tool_count"] > len(compact_tools)
        return packet

    def call_tool(
        self,
        server: str,
        tool: str,
        arguments: dict[str, Any] | None = None,
        *,
        timeout: float = 30.0,
        require_read_only: bool = False,
    ) -> dict[str, Any]:
        return _run_async(
            self._call_tool(
                server,
                tool,
                dict(arguments or {}),
                timeout=float(timeout),
                require_read_only=bool(require_read_only),
            )
        )

    def _server_spec(self, server: str) -> tuple[str, dict[str, Any]]:
        requested = str(server or "").strip()
        servers = load_mcp_servers(self.config_path)
        if requested not in servers:
            raise McpConfigError(f"Unknown MCP server: {requested}")
        return requested, servers[requested]

    async def _list_tools(self, server: str, timeout: float) -> dict[str, Any]:
        name, spec = self._server_spec(server)
        started = time.perf_counter()
        last_error = ""
        for attempt in range(2):
            try:
                async with self._connector(spec) as session:
                    response = await asyncio.wait_for(session.list_tools(), timeout=timeout)
                    tools = [_serialize(item) for item in list(response.tools or [])]
                    return {
                        "schema": "tech_connector.native_mcp_tools.v1",
                        "ok": True,
                        "server": name,
                        "tools": tools,
                        "tool_count": len(tools),
                        "attempts": attempt + 1,
                        "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
                    }
            except Exception as exc:
                last_error = str(exc)
                if attempt == 0:
                    await asyncio.sleep(0.15)
        return {
            "schema": "tech_connector.native_mcp_tools.v1",
            "ok": False,
            "server": name,
            "tools": [],
            "tool_count": 0,
            "attempts": 2,
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
            "error": last_error or "MCP tool discovery failed.",
        }

    async def _call_tool(
        self,
        server: str,
        tool: str,
        arguments: dict[str, Any],
        *,
        timeout: float,
        require_read_only: bool,
    ) -> dict[str, Any]:
        name, spec = self._server_spec(server)
        requested_tool = str(tool or "").strip()
        request_id = str(uuid.uuid4())
        started = time.perf_counter()
        try:
            async with self._connector(spec) as session:
                listing = await asyncio.wait_for(session.list_tools(), timeout=min(timeout, 15.0))
                descriptor = next((item for item in listing.tools or [] if item.name == requested_tool), None)
                if descriptor is None:
                    return {
                        "ok": False,
                        "status": "not_found",
                        "request_id": request_id,
                        "server": name,
                        "tool": requested_tool,
                        "error": "The requested MCP tool is not exposed by this server.",
                    }
                annotations = _serialize(getattr(descriptor, "annotations", None) or {})
                read_only = bool(annotations.get("readOnlyHint") or annotations.get("read_only_hint"))
                if require_read_only and not read_only:
                    return {
                        "ok": False,
                        "status": "approval_required",
                        "request_id": request_id,
                        "server": name,
                        "tool": requested_tool,
                        "error": "The MCP server did not declare this tool read-only. Use the approved MCP call path.",
                    }
                response = await asyncio.wait_for(
                    session.call_tool(requested_tool, arguments),
                    timeout=timeout,
                )
                is_error = bool(getattr(response, "isError", False) or getattr(response, "is_error", False))
                return {
                    "schema": "tech_connector.native_mcp_receipt.v1",
                    "ok": not is_error,
                    "status": "completed" if not is_error else "failed",
                    "request_id": request_id,
                    "server": name,
                    "tool": requested_tool,
                    "read_only": read_only,
                    "arguments": _redact_sensitive(arguments),
                    "content": _serialize(getattr(response, "content", []) or []),
                    "structured_content": _serialize(
                        getattr(response, "structuredContent", None)
                        or getattr(response, "structured_content", None)
                    ),
                    "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
                }
        except Exception as exc:
            return {
                "schema": "tech_connector.native_mcp_receipt.v1",
                "ok": False,
                "status": "failed",
                "request_id": request_id,
                "server": name,
                "tool": requested_tool,
                "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
                "error": str(exc),
            }

    @staticmethod
    @asynccontextmanager
    async def _default_connector(spec: dict[str, Any]) -> AsyncIterator[Any]:
        from mcp import ClientSession, StdioServerParameters

        command = spec.get("command")
        if command:
            from mcp.client.stdio import stdio_client

            if isinstance(command, list):
                parts = [_expand_environment(value) for value in command]
                executable, args = parts[0], parts[1:]
            else:
                executable = _expand_environment(command)
                args = [_expand_environment(value) for value in list(spec.get("args") or [])]
            environment = spec.get("environment", spec.get("env", {})) or {}
            if not isinstance(environment, dict):
                raise McpConfigError("MCP env/environment must be an object.")
            env = {str(key): _expand_environment(value) for key, value in environment.items()}
            params = StdioServerParameters(
                command=executable,
                args=args,
                env=env or None,
                cwd=spec.get("cwd") or None,
                encoding_error_handler="replace",
            )
            with open(os.devnull, "w", encoding="utf-8") as errlog:
                async with stdio_client(params, errlog=errlog) as (reader, writer):
                    async with ClientSession(reader, writer) as session:
                        await session.initialize()
                        yield session
            return

        url = _expand_environment(spec.get("url") or "")
        if not url:
            raise McpConfigError("Remote MCP server requires a URL.")
        transport = str(spec.get("type") or spec.get("transport") or "http").casefold()
        if transport == "sse":
            from mcp.client.sse import sse_client

            context = sse_client(url, headers=_headers(spec))
        else:
            from mcp.client.streamable_http import streamablehttp_client

            context = streamablehttp_client(url, headers=_headers(spec))
        async with context as streams:
            reader, writer = streams[0], streams[1]
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                yield session
