"""Native MCP discovery and execution for Tech Connector action plans."""

from __future__ import annotations

import asyncio
import atexit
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


class _PersistentMcpSessionPool:
    """Keep default MCP transports alive on one background event loop."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._entries: dict[tuple[str, int, str], tuple[Any, Any]] = {}

    def _ensure_started(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._ready.clear()
                self._thread = threading.Thread(target=self._run_loop, daemon=True, name="MCP-session-pool")
                self._thread.start()
        self._ready.wait(timeout=3.0)
        if self._loop is None:
            raise RuntimeError("Could not start the MCP session pool.")
        return self._loop

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._ready.set()
        loop.run_forever()
        loop.close()

    def run(self, coroutine, *, timeout: float) -> Any:
        loop = self._ensure_started()
        future = asyncio.run_coroutine_threadsafe(coroutine, loop)
        try:
            return future.result(timeout=max(1.0, float(timeout)) + 2.0)
        except TimeoutError:
            future.cancel()
            raise

    async def session(self, key, spec, connector):
        entry = self._entries.get(key)
        if entry is not None:
            return entry[1]
        stale = [item for item in self._entries if item[0] == key[0] and item[2] == key[2]]
        for stale_key in stale:
            await self.invalidate(stale_key)
        context = connector(spec)
        session = await context.__aenter__()
        self._entries[key] = (context, session)
        return session

    async def invalidate(self, key) -> None:
        entry = self._entries.pop(key, None)
        if entry is not None:
            try:
                await entry[0].__aexit__(None, None, None)
            except BaseException:
                pass

    async def _close_all(self) -> None:
        for key in list(self._entries):
            await self.invalidate(key)

    def close(self) -> None:
        loop = self._loop
        if loop is None or not loop.is_running():
            return
        try:
            asyncio.run_coroutine_threadsafe(self._close_all(), loop).result(timeout=2.0)
        except Exception:
            pass
        loop.call_soon_threadsafe(loop.stop)


_PERSISTENT_SESSION_POOL = _PersistentMcpSessionPool()
atexit.register(_PERSISTENT_SESSION_POOL.close)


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
        self._persistent = connector is None
        self._connector = connector or self._default_connector

    def _connection_key(self, server: str) -> tuple[str, int, str]:
        path = Path(self.config_path).resolve()
        try:
            modified = path.stat().st_mtime_ns
        except OSError:
            modified = 0
        return str(path), modified, str(server)

    def _cache_inventory(self, server: str, result: dict[str, Any]) -> None:
        if result.get("ok"):
            with _INVENTORY_CACHE_LOCK:
                _INVENTORY_CACHE[self._connection_key(server)] = (time.monotonic(), dict(result))

    def _cached_descriptor(self, server: str, tool: str) -> dict[str, Any] | None:
        with _INVENTORY_CACHE_LOCK:
            cached = _INVENTORY_CACHE.get(self._connection_key(server))
        if not cached or time.monotonic() - cached[0] > 300.0:
            return None
        return next(
            (
                dict(item)
                for item in cached[1].get("tools") or []
                if str(item.get("name") or "") == str(tool or "")
            ),
            None,
        )

    def _cached_inventory(self, server: str) -> dict[str, Any] | None:
        with _INVENTORY_CACHE_LOCK:
            cached = _INVENTORY_CACHE.get(self._connection_key(server))
        if not cached or time.monotonic() - cached[0] > 300.0:
            return None
        result = dict(cached[1])
        result["cache_hit"] = True
        result["elapsed_ms"] = 0.0
        return result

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
        if self._persistent:
            cached = self._cached_inventory(server)
            if cached is not None:
                return cached
            result = _PERSISTENT_SESSION_POOL.run(
                self._list_tools_persistent(server, timeout=float(timeout)),
                timeout=float(timeout),
            )
        else:
            result = _run_async(self._list_tools(server, timeout=float(timeout)))
        self._cache_inventory(server, result)
        return result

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
        if self._persistent:
            return _PERSISTENT_SESSION_POOL.run(
                self._call_tool_persistent(
                    server,
                    tool,
                    dict(arguments or {}),
                    timeout=float(timeout),
                    require_read_only=bool(require_read_only),
                ),
                timeout=float(timeout),
            )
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

    async def _persistent_session(self, server: str, spec: dict[str, Any]):
        return await _PERSISTENT_SESSION_POOL.session(
            self._connection_key(server),
            spec,
            self._connector,
        )

    async def _list_tools_persistent(self, server: str, timeout: float) -> dict[str, Any]:
        name, spec = self._server_spec(server)
        key = self._connection_key(name)
        started = time.perf_counter()
        last_error = ""
        for attempt in range(2):
            try:
                reused = key in _PERSISTENT_SESSION_POOL._entries
                session = await self._persistent_session(name, spec)
                response = await asyncio.wait_for(session.list_tools(), timeout=timeout)
                tools = [_serialize(item) for item in list(response.tools or [])]
                return {
                    "schema": "tech_connector.native_mcp_tools.v1",
                    "ok": True,
                    "server": name,
                    "tools": tools,
                    "tool_count": len(tools),
                    "attempts": attempt + 1,
                    "connection_reused": reused,
                    "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
                }
            except Exception as exc:
                last_error = str(exc)
                await _PERSISTENT_SESSION_POOL.invalidate(key)
                if attempt == 0:
                    await asyncio.sleep(0.05)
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

    async def _call_tool_persistent(
        self,
        server: str,
        tool: str,
        arguments: dict[str, Any],
        *,
        timeout: float,
        require_read_only: bool,
    ) -> dict[str, Any]:
        name, spec = self._server_spec(server)
        key = self._connection_key(name)
        requested_tool = str(tool or "").strip()
        request_id = str(uuid.uuid4())
        started = time.perf_counter()
        for attempt in range(2):
            try:
                reused = key in _PERSISTENT_SESSION_POOL._entries
                session = await self._persistent_session(name, spec)
                cached_descriptor = self._cached_descriptor(name, requested_tool)
                return await self._call_tool_on_session(
                    session,
                    name,
                    requested_tool,
                    arguments,
                    timeout=timeout,
                    require_read_only=require_read_only,
                    request_id=request_id,
                    started=started,
                    connection_reused=reused,
                    descriptor=cached_descriptor,
                )
            except Exception as exc:
                await _PERSISTENT_SESSION_POOL.invalidate(key)
                if attempt == 0:
                    await asyncio.sleep(0.05)
                    continue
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
                return await self._call_tool_on_session(
                    session,
                    name,
                    requested_tool,
                    arguments,
                    timeout=timeout,
                    require_read_only=require_read_only,
                    request_id=request_id,
                    started=started,
                    connection_reused=False,
                )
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

    async def _call_tool_on_session(
        self,
        session: Any,
        name: str,
        requested_tool: str,
        arguments: dict[str, Any],
        *,
        timeout: float,
        require_read_only: bool,
        request_id: str,
        started: float,
        connection_reused: bool,
        descriptor: Any | None = None,
    ) -> dict[str, Any]:
        if descriptor is None:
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
        annotations = _serialize(
            descriptor.get("annotations", {})
            if isinstance(descriptor, dict)
            else getattr(descriptor, "annotations", None) or {}
        )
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
            "connection_reused": connection_reused,
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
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
