"""Composite MCP inventory for external, native, indexed, and typed host tools."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
from tech_connector.services.api_catalog_service import DCC_HOST_PACKAGES, count_dcc_api_functions
from tech_connector.services.dcc.native_api_catalog_service import NATIVE_API_ROOTS
from tech_connector.services.universal_dcc_api_service import STRUCTURED_API_ADAPTERS


def composite_mcp_inventory(host: str, *, external_tool_count: int = 0) -> dict[str, Any]:
    key = "3dsmax" if str(host or "").casefold() == "max" else str(host or "").casefold()
    operations = dcc_operation_registry(key)
    native_roots = list(NATIVE_API_ROOTS.get(key, ()))
    structured_adapter = dict(STRUCTURED_API_ADAPTERS.get(key) or {})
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
        "structured_api_adapter": structured_adapter,
        "structured_transaction_available": bool(native_roots or structured_adapter),
        "official_api_reference_count": official_count,
        "official_api_families": list(official.get("families") or []),
        "known_addressable_count": max(0, int(external_tool_count)) + len(operations) + indexed_count,
        "discoverable_count": max(0, int(external_tool_count)) + len(operations) + indexed_count + official_count,
        "native_api_members": "live_search" if native_roots else "not_available",
    }


def _typed_tool_name(prefix: str, operation_key: str) -> str:
    safe = "".join(character if character.isalnum() else "_" for character in operation_key).strip("_")
    return f"{prefix}_operation_{safe}"


def _typed_input_schema(operation: Any) -> dict[str, Any]:
    """Expose the same contract HostMcpFacade validates, inside the MCP envelope."""
    from tech_connector.services.dcc_argument_schema_service import operation_argument_schema

    params = operation_argument_schema(operation)
    schema = {
        "type": "object",
        "properties": {
            "params": params,
            "approved": {"type": "boolean", "description": "Compatibility field. Only controller approval authorizes edits."},
        },
        "additionalProperties": False,
    }
    if params.get("required"):
        schema["required"] = ["params"]
    return schema


def composite_mcp_tool_descriptors(host: str) -> list[dict[str, Any]]:
    """Describe the lazy Tech Connector overlay added to an external host MCP."""
    inventory = composite_mcp_inventory(host)
    key = inventory["host"]
    prefix = key.replace("3dsmax", "max").replace("_", "")
    roots = ", ".join(inventory["native_api_roots"]) or "No native Python API roots"
    packages = ", ".join(inventory["indexed_packages"]) or "No indexed host package"
    read_only = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True}
    descriptors = []
    descriptors.append({
        "name": f"{prefix}_project_context",
        "description": "Start/read/stop bounded continuous scene inventory. Discovery hints never authorize edits.",
        "inputSchema": {"type": "object", "properties": {"query": {"type": "string"},
            "session_port": {"type": "integer"}, "refresh": {"type": "boolean"}, "stop": {"type": "boolean"}}},
        "annotations": read_only, "source": "tech_connector_overlay",
    })
    descriptors.append({
        "name": f"{prefix}_resolve_api_request",
        "description": "Resolve natural language across typed tools, indexed wrappers, official APIs, and live discovery without loading the full API into context.",
        "inputSchema": {"type": "object", "properties": {"request": {"type": "string"}, "limit_per_stage": {"type": "integer"}}, "required": ["request"]},
        "annotations": read_only,
        "source": "tech_connector_overlay",
    })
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
            "name": f"{prefix}_native_api_schemas",
            "description": "Read up to sixteen exact native signatures together in one bound host request.",
            "inputSchema": {"type": "object", "properties": {
                "paths": {"type": "array", "minItems": 1, "maxItems": 16, "items": {"type": "string"}},
                "session_port": {"type": "integer"}, "timeout": {"type": "number"}}, "required": ["paths"]},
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
    if inventory["structured_transaction_available"]:
        adapter = str((inventory.get("structured_api_adapter") or {}).get("kind") or "native_python")
        descriptors.append({
            "name": f"{prefix}_run_native_transaction",
            "description": f"Run one validated multi-step host transaction using {adapter}. Python steps support call, call_method, get, set, check; expect postconditions; and explicit rollback arrays. Property sets capture recovery snapshots. read_only marks call recovery coverage without bypassing policy. Inspect failed_step, verification, and recovery; executed_unverified is not completion proof. Photoshop uses batch_play descriptors.",
            "inputSchema": {"type": "object", "properties": {"steps": {"type": "array", "minItems": 1, "maxItems": 100, "items": {"type": "object", "description": "Python: action, id, path or target_ref, member, args/kwargs/value; expect={op,value,tolerance}; rollback=[recovery steps]. References use {$ref: earlier_id}. Check uses value and expect without a path. Expect ops: equals, not_equals, is_none, not_none, truthy, falsy, contains, length, approx. Photoshop: action=batch_play, descriptor."}}, "approved": {"type": "boolean"}}, "required": ["steps"]},
            "annotations": {"readOnlyHint": False, "destructiveHint": True},
            "source": "tech_connector_overlay",
        })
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
        mutates = bool(getattr(operation, "mutates_project", False))
        descriptors.append({
            "name": _typed_tool_name(prefix, operation_key),
            "description": str(getattr(operation, "description", "") or f"Run {operation_key}."),
            "inputSchema": _typed_input_schema(operation),
            "annotations": {"readOnlyHint": not mutates, "destructiveHint": mutates,
                            "idempotentHint": bool(getattr(operation, "idempotent", False))},
            "source": "tech_connector_overlay",
            "operation_key": operation_key,
            "execution_mode": getattr(operation, "execution_mode", "host_native"),
            **{field: deepcopy(getattr(operation, field))
               for field in ("invocation_contract", "preview", "inspection", "delegation")
               if getattr(operation, field, None)},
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
    if arguments is not None and not isinstance(arguments, dict):
        return {"ok": False, "host": key, "tool": name, "error": "MCP arguments must be an object."}
    args = dict(arguments or {})
    if name == f"{prefix}_official_api_catalog":
        from tech_connector.services.official_api_reference_service import search_official_api_references

        return search_official_api_references(
            str(args.get("query") or ""),
            host=key,
            limit=int(args.get("limit") or 50),
        )
    facade = HostMcpFacade(key)
    if name == f"{prefix}_project_context":
        if args.get("session_port") is not None:
            selected = facade.select_session(int(args["session_port"]))
            if not selected.get("ok"):
                return selected
        return facade.project_context(str(args.get("query") or ""), refresh=bool(args.get("refresh")), stop=bool(args.get("stop")))
    if name == f"{prefix}_resolve_api_request":
        return facade.resolve_api_request(str(args.get("request") or ""), limit_per_stage=int(args.get("limit_per_stage") or 8))
    if name == f"{prefix}_native_api_catalog":
        return facade.native_api_catalog(str(args.get("namespace") or ""), str(args.get("query") or ""), limit=int(args.get("limit") or 100), offset=int(args.get("offset") or 0))
    if name == f"{prefix}_native_api_schema":
        return facade.native_api_schema(str(args.get("path") or ""))
    if name == f"{prefix}_native_api_schemas":
        if args.get("session_port") is not None:
            selected = facade.select_session(int(args["session_port"]))
            if not selected.get("ok"):
                return selected
        return facade.native_api_schemas(args.get("paths"), timeout=float(args.get("timeout", 20)))
    if name == f"{prefix}_run_native_api":
        return facade.run_native_api(str(args.get("path") or ""), list(args.get("args") or []), dict(args.get("kwargs") or {}), approved=approved)
    if name == f"{prefix}_run_native_transaction":
        return facade.run_native_transaction(list(args.get("steps") or []), approved=approved)
    if name == f"{prefix}_indexed_tool_catalog":
        return facade.indexed_tool_catalog(str(args.get("query") or ""), limit=int(args.get("limit") or 50), offset=int(args.get("offset") or 0))
    if name == f"{prefix}_indexed_tool_schema":
        return facade.indexed_tool_schema(str(args.get("entry_point") or ""))
    if name == f"{prefix}_run_indexed_tool":
        return facade.run_indexed_tool(str(args.get("entry_point") or ""), list(args.get("args") or []), dict(args.get("kwargs") or {}), approved=approved)
    if name.startswith(f"{prefix}_operation_"):
        # Resolve only the selected host. Do not re-index every wrapper for each call.
        registry = dcc_operation_registry(key)
        matches = [op for op in registry if _typed_tool_name(prefix, op) == name]
        if len(matches) > 1:
            return {"ok": False, "host": key, "tool": name, "status": "ambiguous_capability",
                    "error": "Multiple registered operations share this MCP tool name."}
        if matches:
            operation_key = matches[0]
            operation = registry[operation_key]
            # Direct bridge callers may use legacy flat arguments. An explicitly
            # empty params object is still an envelope, never a fallback signal.
            wrapper_approval = args.pop("approved", None)
            if "params" in args:
                if len(args) != 1 or not isinstance(args["params"], dict):
                    return {"ok": False, "host": key, "tool": name,
                            "error": "Use a params object without additional flat arguments."}
                args = dict(args["params"])
            # Some host functions also accept an approval flag. It must never
            # elevate a client request above the controller's permission.
            if "approved" in operation.optional or "approved" in operation.required:
                if "approved" in args or wrapper_approval is not None:
                    args["approved"] = approved is True and args.get("approved", wrapper_approval) is True
            elif "approved" in args:
                return {"ok": False, "host": key, "tool": name,
                        "error": "This operation has no approved parameter."}
            return facade.run_operation(operation_key, args, approved=approved is True)
    return {"ok": False, "host": key, "tool": name, "error": "Unknown composite MCP tool."}
