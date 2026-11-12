"""Composite MCP inventory for external, native, indexed, and typed host tools."""

from __future__ import annotations

from typing import Any

from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
from tech_connector.services.api_catalog_service import DCC_HOST_PACKAGES, count_dcc_api_functions
from tech_connector.services.dcc.native_api_catalog_service import NATIVE_API_ROOTS


def composite_mcp_inventory(host: str, *, external_tool_count: int = 0) -> dict[str, Any]:
    key = "3dsmax" if str(host or "").casefold() == "max" else str(host or "").casefold()
    operations = dcc_operation_registry(key)
    native_roots = list(NATIVE_API_ROOTS.get(key, ()))
    packages = list(DCC_HOST_PACKAGES.get(key, ()))
    indexed_count = count_dcc_api_functions(key)
    from tech_connector.services.official_api_reference_service import official_api_index_status

    official = dict(official_api_index_status().get("hosts", {}).get(key) or {})
    official_count = int(official.get("reference_count") or 0)
    return {
        "schema": "tech_connector.composite_mcp_inventory.v1",
        "host": key,
        "external_tool_count": max(0, int(external_tool_count)),
        "typed_operation_count": len(operations),
        "indexed_tool_count": indexed_count,
        "indexed_packages": packages,
        "native_api_roots": native_roots,
        "native_api_root_count": len(native_roots),
        "official_api_reference_count": official_count,
        "official_api_families": list(official.get("families") or []),
        "known_addressable_count": max(0, int(external_tool_count)) + len(operations) + indexed_count,
        "discoverable_count": max(0, int(external_tool_count)) + len(operations) + indexed_count + official_count,
        "native_api_members": "live_search" if native_roots else "not_available",
    }


def composite_mcp_tool_descriptors(host: str) -> list[dict[str, Any]]:
    """Describe the lazy Tech Connector overlay added to an external host MCP."""
    inventory = composite_mcp_inventory(host)
    key = inventory["host"]
    prefix = key.replace("3dsmax", "max").replace("_", "")
    roots = ", ".join(inventory["native_api_roots"]) or "No native Python API roots"
    packages = ", ".join(inventory["indexed_packages"]) or "No indexed host package"
    read_only = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True}
    descriptors = []
    if inventory["official_api_reference_count"]:
        descriptors.append({
            "name": f"{prefix}_official_api_catalog",
            "description": (
                f"Search {inventory['official_api_reference_count']} bundled official API references "
                f"for {key}: {', '.join(inventory['official_api_families'])}."
            ),
            "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}}},
            "annotations": read_only,
            "source": "tech_connector_overlay",
        })
    if inventory["native_api_roots"]:
        descriptors.extend([{
            "name": f"{prefix}_native_api_catalog",
            "description": f"Search live native APIs for {key}: {roots}.",
            "inputSchema": {"type": "object", "properties": {"namespace": {"type": "string"}, "query": {"type": "string"}, "limit": {"type": "integer"}, "offset": {"type": "integer"}}},
            "annotations": read_only,
            "source": "tech_connector_overlay",
        },
        {
            "name": f"{prefix}_native_api_schema",
            "description": "Return the signature and documentation for one native API path.",
            "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
            "annotations": read_only,
            "source": "tech_connector_overlay",
        },
        {
            "name": f"{prefix}_run_native_api",
            "description": "Invoke one validated native API path through the controlled call gate.",
            "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}, "args": {"type": "array"}, "kwargs": {"type": "object"}, "approved": {"type": "boolean"}}, "required": ["path"]},
            "annotations": {"readOnlyHint": False, "destructiveHint": True},
            "source": "tech_connector_overlay",
        }])
    if inventory["indexed_packages"]:
        descriptors.extend([{
            "name": f"{prefix}_indexed_tool_catalog",
            "description": f"Search all indexed project functions in {packages} ({inventory['indexed_tool_count']} currently indexed).",
            "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}, "offset": {"type": "integer"}}},
            "annotations": read_only,
            "source": "tech_connector_overlay",
        },
        {
            "name": f"{prefix}_indexed_tool_schema",
            "description": "Return the exact signature and source evidence for one indexed project function.",
            "inputSchema": {"type": "object", "properties": {"entry_point": {"type": "string"}}, "required": ["entry_point"]},
            "annotations": read_only,
            "source": "tech_connector_overlay",
        },
        {
            "name": f"{prefix}_run_indexed_tool",
            "description": "Run one verified project-indexed host function through the controlled invocation gate.",
            "inputSchema": {"type": "object", "properties": {"entry_point": {"type": "string"}, "args": {"type": "array"}, "kwargs": {"type": "object"}, "approved": {"type": "boolean"}}, "required": ["entry_point"]},
            "annotations": {"readOnlyHint": False, "destructiveHint": True},
            "source": "tech_connector_overlay",
        }])
    for operation_key, operation in sorted(dcc_operation_registry(key).items()):
        safe = "".join(character if character.isalnum() else "_" for character in operation_key).strip("_")
        mutates = bool(getattr(operation, "mutates_project", False))
        descriptors.append({
            "name": f"{prefix}_operation_{safe}",
            "description": str(getattr(operation, "description", "") or f"Run {operation_key}."),
            "inputSchema": {"type": "object", "properties": {"params": {"type": "object"}, "approved": {"type": "boolean"}}},
            "annotations": {"readOnlyHint": not mutates, "destructiveHint": mutates},
            "source": "tech_connector_overlay",
            "operation_key": operation_key,
        })
    return descriptors


def execute_composite_mcp_tool(
    host: str,
    tool: str,
    arguments: dict[str, Any] | None = None,
    *,
    approved: bool = False,
) -> dict[str, Any]:
    """Execute one Tech Connector overlay tool through the canonical host facade."""
    from tech_connector.services.host_mcp_facade_service import HostMcpFacade

    key = "3dsmax" if str(host).casefold() == "max" else str(host).casefold()
    prefix = key.replace("3dsmax", "max").replace("_", "")
    name = str(tool or "")
    args = dict(arguments or {})
    if name == f"{prefix}_official_api_catalog":
        from tech_connector.services.official_api_reference_service import search_official_api_references

        return search_official_api_references(
            str(args.get("query") or ""),
            host=key,
            limit=int(args.get("limit") or 50),
        )
    facade = HostMcpFacade(key)
    if name == f"{prefix}_native_api_catalog":
        return facade.native_api_catalog(str(args.get("namespace") or ""), str(args.get("query") or ""), limit=int(args.get("limit") or 100), offset=int(args.get("offset") or 0))
    if name == f"{prefix}_native_api_schema":
        return facade.native_api_schema(str(args.get("path") or ""))
    if name == f"{prefix}_run_native_api":
        return facade.run_native_api(str(args.get("path") or ""), list(args.get("args") or []), dict(args.get("kwargs") or {}), approved=approved)
    if name == f"{prefix}_indexed_tool_catalog":
        return facade.indexed_tool_catalog(str(args.get("query") or ""), limit=int(args.get("limit") or 50), offset=int(args.get("offset") or 0))
    if name == f"{prefix}_indexed_tool_schema":
        return facade.indexed_tool_schema(str(args.get("entry_point") or ""))
    if name == f"{prefix}_run_indexed_tool":
        return facade.run_indexed_tool(str(args.get("entry_point") or ""), list(args.get("args") or []), dict(args.get("kwargs") or {}), approved=approved)
    operation_prefix = f"{prefix}_operation_"
    descriptor = next((item for item in composite_mcp_tool_descriptors(key) if item["name"] == name), None)
    if name.startswith(operation_prefix) and descriptor:
        return facade.run_operation(str(descriptor["operation_key"]), dict(args.get("params") or args), approved=approved)
    return {"ok": False, "host": key, "tool": name, "error": "Unknown composite MCP tool."}
