"""MCP tools for Unreal Engine via the Tech Connector HTTP bridge.

This server intentionally sits beside the direct Unreal bridge instead of
replacing it. Direct calls stay useful for deterministic UI buttons; MCP tools
give the LLM a discoverable Unreal surface when it needs to inspect, plan, or
compose editor actions.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

logging.basicConfig(stream=sys.stderr, level=logging.ERROR)

_ROOT = next(candidate for candidate in Path(__file__).resolve().parents if candidate.name.lower() == "tools")
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from fastmcp import FastMCP

from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge
from tech_connector.bridges.unreal.unreal_scanner import UnrealScanner
from tech_connector.services.unreal.unreal_operation_service import (
    operation_catalog,
)
from tech_connector.services.unreal.unreal_cpp_wrapper_service import create_unreal_cpp_wrapper_plan
from tech_connector.services.unreal.unreal_action_surface_service import (
    search_unreal_actions,
    unreal_action_schema as build_unreal_action_schema,
    unreal_action_surface_summary,
)
from tech_connector.services.host_mcp_facade_service import (
    HostMcpFacade,
    MUTATION_ENV,
    RAW_EXECUTION_ENV,
)
from tech_connector.models.constants import APP_ROOT
from tech_connector.services.native_mcp_client_service import NativeMcpClientService

mcp = FastMCP("UnrealMCP")
_bridge = UnrealBridge()
_facade = HostMcpFacade("unreal", bridge=_bridge)
_epic_client = NativeMcpClientService(
    APP_ROOT / "knowledge" / "mcp_unreal_maya_knowledge_config.json"
)


def _json(data: Any) -> str:
    return json.dumps(data, indent=2, default=str)


def _policy_enabled(name: str) -> bool:
    return str(os.environ.get(name, "")).strip().casefold() in {"1", "true", "yes", "on"}


def _approval_error(*, raw: bool = False) -> str:
    controls = ["approved=true", f"{MUTATION_ENV}=1"]
    if raw:
        controls.append(f"{RAW_EXECUTION_ENV}=1")
    return _json({
        "ok": False,
        "status": "approval_required",
        "host": "unreal",
        "required_controls": controls,
        "error": "This Unreal MCP action is disabled until its per-call approval and installation policy allow it.",
    })


@mcp.tool()
def unreal_status() -> str:
    """Return Unreal HTTP bridge connection status and detected port."""
    health = _facade.status()
    health["message"] = "Unreal HTTP bridge is reachable." if health.get("connected") else "Unreal HTTP bridge is not reachable."
    return _json(health)


@mcp.tool()
def unreal_call(function: str, args: list | None = None, kwargs: dict | None = None, timeout: float = 30, approved: bool = False) -> str:
    """Call an arbitrary Unreal function only when raw execution policy allows it."""
    if not (approved is True and _policy_enabled(MUTATION_ENV) and _policy_enabled(RAW_EXECUTION_ENV)):
        return _approval_error(raw=True)
    reply = _bridge.safe_call(function, args=args or [], kwargs=kwargs or {}, timeout=timeout, label="mcp")
    ok, failure = _facade._normalize_response(reply, mutating=True)
    if not ok:
        return _json({"ok": False, "requires_reconciliation": True, "retryable": False,
                      "failure_payload": failure, "error": "Unconfirmed Unreal operation. Inspect before retrying."})
    return _json(reply)


@mcp.tool()
def unreal_execute_python(code: str, timeout: float = 30, approved: bool = False) -> str:
    """Execute Unreal Python only when raw execution and mutation policies allow it."""
    return _json(_facade.execute_python(code, approved=approved, timeout=timeout))


@mcp.tool()
def unreal_operation_catalog() -> str:
    """List Tech Connector's typed Unreal operations and their required parameters."""
    return _json(operation_catalog())


@mcp.tool()
def unreal_operation_search(
    query: str = "",
    category: str = "",
    mutates_project: bool | None = None,
    limit: int = 50,
    offset: int = 0,
) -> str:
    """Search the full typed Unreal operation surface without loading all schemas."""
    terms = [value for value in str(query or "").casefold().split() if value]
    category_key = str(category or "").strip().casefold()
    matches = []
    for row in operation_catalog(include_schema=False):
        key = str(row.get("key") or "")
        if category_key and not key.casefold().startswith(category_key.rstrip(".") + "."):
            continue
        if mutates_project is not None and bool(row.get("mutates_project")) != bool(mutates_project):
            continue
        haystack = " ".join((
            key,
            str(row.get("label") or ""),
            str(row.get("description") or ""),
            str(row.get("function") or ""),
        )).casefold()
        if terms and not all(term in haystack for term in terms):
            continue
        matches.append(row)
    start = max(0, int(offset))
    page_size = max(1, min(200, int(limit)))
    return _json({
        "schema": "tech_connector.unreal_operation_search.v1",
        "ok": True,
        "query": query,
        "category": category,
        "total": len(matches),
        "offset": start,
        "limit": page_size,
        "operations": matches[start:start + page_size],
    })


@mcp.tool()
def unreal_operation_schema(operation_key: str) -> str:
    """Return the exact schema, mutability, callable, and prompt examples for one operation."""
    requested = str(operation_key or "").strip()
    row = next(iter(operation_catalog(operation_key=requested)), None)
    return _json({
        "ok": row is not None,
        "operation": row,
        "error": "" if row is not None else f"Unknown Unreal operation: {requested}",
    })


@mcp.tool()
def unreal_action_surface() -> str:
    """Summarize the complete Unreal surface: typed operations, verified tools, plugin functions, capabilities, and native APIs."""
    return _json(unreal_action_surface_summary())


@mcp.tool()
def unreal_action_search(
    query: str = "",
    kinds: list[str] | None = None,
    domain: str = "",
    mutates_project: bool | None = None,
    limit: int = 50,
    offset: int = 0,
) -> str:
    """Search every known Unreal action layer instead of only the curated typed-operation registry."""
    return _json(search_unreal_actions(
        query,
        kinds=kinds or (),
        domain=domain,
        mutates_project=mutates_project,
        limit=limit,
        offset=offset,
    ))


@mcp.tool()
def unreal_action_schema(name: str) -> str:
    """Resolve one Unreal action and report its exact contract and safe execution route."""
    return _json(build_unreal_action_schema(name))


@mcp.tool()
def unreal_run_action(
    name: str,
    args: list | None = None,
    params: dict | None = None,
    timeout: float = 60,
    approved: bool = False,
) -> str:
    """Run a resolved Unreal action through its typed, indexed-tool, native-API, or guarded raw route."""
    schema = build_unreal_action_schema(name)
    if not schema.get("ok"):
        return _json(schema)
    action = dict(schema.get("action") or {})
    section = str(schema.get("section") or "")
    function = str(action.get("function") or action.get("python_call") or "")
    if args and (section == "operations" or action.get("operation")):
        return _json({"ok": False, "status": "invalid_arguments",
                      "error": "Typed Unreal operations accept named params only. Inspect the operation schema."})
    values = dict(params or {})
    if section == "operations":
        return _json(_facade.run_operation(
            str(action.get("name") or name), values,
            approved=approved, timeout=timeout,
        ))
    if section == "unreal_tools_functions":
        return _json(_facade.run_indexed_tool(
            function, args or [], values,
            approved=approved, timeout=timeout,
        ))
    if section == "base_unreal_python_api":
        return _json(_facade.run_native_api(
            function, args or [], values,
            approved=approved, timeout=timeout,
        ))
    operation_alias = str(action.get("operation") or "")
    if operation_alias:
        return _json(_facade.run_operation(
            operation_alias, values,
            approved=approved, timeout=timeout,
        ))
    raw_function = str(action.get("python_call") or function).split("(", 1)[0]
    return unreal_call(
        raw_function,
        args=args or [],
        kwargs=values,
        timeout=timeout,
        approved=approved,
    )


@mcp.tool()
def unreal_sessions() -> str:
    """List verified Unreal Editor sessions and their ports."""
    return _json(_facade.sessions())


@mcp.tool()
def unreal_select_session(port: int) -> str:
    """Pin subsequent calls to one verified Unreal Editor instance."""
    return _json(_facade.select_session(port))


@mcp.tool()
def unreal_capability_manifest() -> str:
    """Report official references, typed operations, workflows, and qualification evidence."""
    return _json(_facade.capability_manifest())


@mcp.tool()
def unreal_workflow_catalog() -> str:
    """List versioned Unreal workflows and their verification state."""
    return _json(_facade.workflow_catalog())


@mcp.tool()
def unreal_offline_api_qualification() -> str:
    """Validate Unreal schemas, safety gates, official API references, and workflow contracts."""
    return _json(_facade.offline_api_qualification())


@mcp.tool()
def unreal_validate_operation(operation_key: str, params: dict | None = None) -> str:
    """Validate an Unreal operation and parameters without executing it."""
    return _json(_facade.validate_operation(operation_key, params))


@mcp.tool()
def unreal_indexed_tool_catalog(query: str = "", limit: int = 50, offset: int = 0) -> str:
    """Search project-indexed Unreal functions without loading every tool schema."""
    return _json(_facade.indexed_tool_catalog(query, limit=limit, offset=offset))


@mcp.tool()
def unreal_indexed_tool_schema(entry_point: str) -> str:
    """Inspect one project-indexed Unreal callable and its exact invocation contract."""
    return _json(_facade.indexed_tool_schema(entry_point))


@mcp.tool()
def unreal_run_indexed_tool(
    entry_point: str,
    args: list | None = None,
    kwargs: dict | None = None,
    approved: bool = False,
    timeout: float = 60,
) -> str:
    """Run a verified indexed Unreal function through the controlled execution gate."""
    return _json(_facade.run_indexed_tool(
        entry_point, args, kwargs, approved=approved, timeout=timeout,
    ))


@mcp.tool()
def unreal_native_api_catalog(
    namespace: str = "",
    query: str = "",
    limit: int = 100,
    offset: int = 0,
    timeout: float = 20,
) -> str:
    """Browse live callables under approved Unreal Python namespaces."""
    return _json(_facade.native_api_catalog(
        namespace, query, limit=limit, offset=offset, timeout=timeout,
    ))


@mcp.tool()
def unreal_native_api_schema(path: str, timeout: float = 20) -> str:
    """Return the live signature and documentation for one Unreal Python callable."""
    return _json(_facade.native_api_schema(path, timeout=timeout))


@mcp.tool()
def unreal_run_native_api(
    path: str,
    args: list | None = None,
    kwargs: dict | None = None,
    approved: bool = False,
    timeout: float = 60,
) -> str:
    """Invoke a validated Unreal Python path through the controlled native API gate."""
    return _json(_facade.run_native_api(
        path, args, kwargs, approved=approved, timeout=timeout,
    ))


def _read_operation(operation_key: str, params: dict | None = None, timeout: float = 30) -> dict[str, Any]:
    result = _facade.run_operation(operation_key, params, approved=False, timeout=timeout)
    return dict(result or {})


@mcp.tool()
def unreal_context_snapshot(
    asset_paths: list[str] | None = None,
    blueprint_paths: list[str] | None = None,
    include_log_errors: bool = True,
) -> str:
    """Gather connected session, project, selection, assets, Blueprints, PIE, and log context."""
    packet: dict[str, Any] = {
        "schema": "tech_connector.unreal_context_snapshot.v1",
        "status": _facade.status(),
        "sessions": _facade.sessions(),
        "project": _read_operation("project.snapshot"),
        "selected_actors": _read_operation("level.get_selected_actors"),
        "pie": _read_operation("runtime.pie_status"),
        "assets": [],
        "blueprints": [],
    }
    for path in list(asset_paths or [])[:20]:
        packet["assets"].append(_read_operation("assets.inspect", {"asset_path": path}))
    for path in list(blueprint_paths or [])[:20]:
        packet["blueprints"].append(_read_operation("blueprint.scan", {
            "asset_path": path, "include_graphs": True, "include_defaults": True,
        }))
    if include_log_errors:
        packet["log_errors"] = _read_operation("diagnostics.read_log_errors")
    packet["ok"] = bool(packet["status"].get("connected"))
    return _json(packet)


@mcp.tool()
def unreal_debug_snapshot(
    blueprint_paths: list[str] | None = None,
    uproject_path: str = "",
) -> str:
    """Collect current PIE state, recent Unreal errors, latest log, and Blueprint compile errors."""
    packet: dict[str, Any] = {
        "schema": "tech_connector.unreal_debug_snapshot.v1",
        "pie": _read_operation("runtime.pie_status"),
        "log_errors": _read_operation("diagnostics.read_log_errors"),
        "blueprints": [],
    }
    if str(uproject_path or "").strip():
        packet["latest_log"] = _read_operation(
            "diagnostics.latest_unreal_log", {"uproject_path": uproject_path},
        )
    for path in list(blueprint_paths or [])[:20]:
        packet["blueprints"].append(_read_operation(
            "blueprint.get_compile_errors", {"blueprint_path": path},
        ))
    packet["ok"] = True
    return _json(packet)


@mcp.tool()
def unreal_epic_mcp_tools(query: str = "", limit: int = 100, timeout: float = 5) -> str:
    """Discover tools exposed by Epic's Unreal 5.9 MCP Toolset Registry."""
    result = _epic_client.list_tools("epic_unreal", timeout=timeout)
    terms = [value for value in str(query or "").casefold().split() if value]
    tools = list(result.get("tools") or [])
    if terms:
        tools = [tool for tool in tools if all(
            term in (str(tool.get("name") or "") + " " + str(tool.get("description") or "")).casefold()
            for term in terms
        )]
    result["tools"] = tools[:max(1, min(500, int(limit)))]
    result["returned"] = len(result["tools"])
    return _json(result)


@mcp.tool()
def unreal_epic_mcp_call(
    tool: str,
    arguments: dict | None = None,
    approved: bool = False,
    timeout: float = 60,
) -> str:
    """Call an Epic Unreal MCP tool; unapproved calls are restricted to declared read-only tools."""
    if type(approved) is not bool or (approved and not _policy_enabled(MUTATION_ENV)):
        return _approval_error()
    _epic_client.list_tools("epic_unreal", timeout=min(timeout, 10.0))
    return _json(_epic_client.call_tool(
        "epic_unreal",
        tool,
        arguments or {},
        timeout=timeout,
        require_read_only=not approved,
    ))


@mcp.tool()
def unreal_run_operation(operation_key: str, params: dict | None = None, timeout: float = 60, approved: bool = False) -> str:
    """Run a typed operation; mutations require per-call and installation approval."""
    return _json(_facade.run_operation(operation_key, params, approved=approved, timeout=timeout))


@mcp.tool()
def unreal_project_scan(directory: str = "/Game/", timeout_per_call: float = 30) -> str:
    """Inventory core Unreal asset classes under a Content Browser directory."""
    return _json(UnrealScanner().scan_all(mode="standard"))


@mcp.tool()
def unreal_project_snapshot(directory: str = "/Game/") -> str:
    """Gather loaded-level state plus core asset inventory for expert Unreal context."""
    return _json(UnrealScanner().scan_all(mode="standard"))


@mcp.tool()
def unreal_inspect_asset(asset_path: str, include_blueprint_graphs: bool = True) -> str:
    """Inspect an Unreal asset or scan Blueprint structure when the asset appears to be a Blueprint."""
    operation = "blueprint.scan" if "bp_" in asset_path.lower() or "blueprint" in asset_path.lower() else "assets.inspect"
    params = {"asset_path": asset_path}
    if operation == "blueprint.scan":
        params.update({"include_graphs": include_blueprint_graphs, "include_defaults": True})
    return unreal_run_operation(operation, params)


@mcp.tool()
def unreal_create_cpp_python_wrapper(
    project_root: str, request_text: str, apply: bool = False, approved: bool = False, review_signature: str = ""
) -> str:
    """Preview a reflected C++ wrapper. Pass the preview's review_signature when approving an update."""
    if apply and not (approved is True and _policy_enabled(MUTATION_ENV)):
        return _approval_error()
    plan = create_unreal_cpp_wrapper_plan(project_root, request_text, apply=apply, review_signature=review_signature)
    return _json(plan.to_dict())


if __name__ == "__main__":
    mcp.run()
