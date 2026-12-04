"""Unified searchable Unreal action surface without inflating the typed registry."""

from __future__ import annotations

from typing import Any, Iterable

from tech_connector.services.unreal.unreal_api_index_service import (
    load_cached_unreal_api_records,
)
from tech_connector.services.unreal.unreal_capability_inventory_service import (
    build_unreal_capability_inventory,
    resolve_unreal_inventory_item,
)


ACTION_KIND_ROUTES = {
    "operation": "unreal_run_operation",
    "unreal_tools_function": "unreal_run_indexed_tool",
    "base_unreal_python_api": "unreal_run_native_api",
    "plugin_alias": "unreal_run_operation_or_unreal_call",
    "plugin_function": "unreal_call",
    "capability": "unreal_run_operation_or_unreal_call",
    "cpp_domain_wrapper_requirement": "unreal_create_cpp_python_wrapper",
}


def unreal_action_surface_summary(project_root: str | None = None) -> dict[str, Any]:
    inventory = build_unreal_capability_inventory(project_root)
    counts = dict(inventory.get("counts") or {})
    return {
        "schema": "tech_connector.unreal_action_surface.v1",
        "ok": bool(inventory.get("ok")),
        "typed_operations": int(counts.get("operations") or 0),
        "verified_unreal_tools": int(counts.get("unreal_tools_functions") or 0),
        "plugin_functions": int(counts.get("plugin_functions") or 0),
        "declared_capabilities": int(counts.get("capabilities") or 0),
        "native_unreal_python_api": int(counts.get("base_unreal_python_api") or 0),
        "total_callable_surface": int(counts.get("total_callable_surface") or 0),
        "materialized_inventory_rows": int(counts.get("total_inventory_rows") or 0),
        "native_api_provider": dict(
            (inventory.get("lazy_provider_status") or {}).get("unreal_python_api") or {}
        ),
        "execution_routes": dict(ACTION_KIND_ROUTES),
        "inventory_gaps": dict(inventory.get("gaps") or {}),
    }


def _terms(value: str) -> tuple[str, ...]:
    return tuple(part for part in str(value or "").casefold().split() if part)


def _matches(row: dict[str, Any], terms: Iterable[str], domain: str) -> bool:
    domain_key = str(domain or "").strip().casefold().rstrip(".")
    name = str(row.get("name") or row.get("function") or "")
    if domain_key and not (
        name.casefold().startswith(domain_key + ".")
        or str(row.get("domain") or "").casefold() == domain_key
        or f".{domain_key}." in f".{name.casefold()}."
    ):
        return False
    haystack = " ".join(
        str(row.get(key) or "")
        for key in ("name", "label", "function", "description", "docstring", "summary", "source")
    ).casefold()
    return all(term in haystack for term in terms)


def _compact(row: dict[str, Any]) -> dict[str, Any]:
    kind = str(row.get("kind") or "")
    return {
        "canonical_key": str(row.get("canonical_key") or row.get("name") or ""),
        "kind": kind,
        "name": str(row.get("name") or ""),
        "label": str(row.get("label") or row.get("name") or ""),
        "function": str(row.get("function") or row.get("python_call") or ""),
        "description": " ".join(
            str(row.get("description") or row.get("docstring") or row.get("summary") or "").split()
        )[:420],
        "required": list(row.get("required") or []),
        "mutates_project": row.get("mutates_project"),
        "implementation_state": str(row.get("implementation_state") or ""),
        "execution_route": ACTION_KIND_ROUTES.get(kind, "inspect_schema_before_execution"),
    }


def search_unreal_actions(
    query: str = "",
    *,
    kinds: Iterable[str] = (),
    domain: str = "",
    mutates_project: bool | None = None,
    limit: int = 50,
    offset: int = 0,
    project_root: str | None = None,
) -> dict[str, Any]:
    inventory = build_unreal_capability_inventory(project_root)
    requested_kinds = {str(value).strip().casefold() for value in kinds if str(value).strip()}
    terms = _terms(query)
    matches: list[dict[str, Any]] = []
    for row in (inventory.get("callables") or {}).values():
        kind = str(row.get("kind") or "").casefold()
        if requested_kinds and kind not in requested_kinds:
            continue
        if mutates_project is not None and kind == "operation":
            if bool(row.get("mutates_project")) != bool(mutates_project):
                continue
        elif mutates_project is not None and kind != "operation":
            continue
        if _matches(row, terms, domain):
            matches.append(_compact(row))

    if terms and (not requested_kinds or "base_unreal_python_api" in requested_kinds):
        for qualified_name, record in load_cached_unreal_api_records().items():
            row = {
                "kind": "base_unreal_python_api",
                "name": qualified_name,
                "function": qualified_name,
                "description": record.get("summary") or record.get("docstring") or "",
                "source": record.get("url") or record.get("cache_file") or "",
                "implementation_state": "documented_or_reflected",
                "canonical_key": f"base_unreal_python_api.{qualified_name}",
            }
            if _matches(row, terms, domain):
                matches.append(_compact(row))

    kind_priority = {
        "operation": 0,
        "unreal_tools_function": 1,
        "plugin_alias": 2,
        "plugin_function": 3,
        "capability": 4,
        "base_unreal_python_api": 5,
    }
    matches.sort(key=lambda row: (
        kind_priority.get(str(row.get("kind") or ""), 20),
        str(row.get("name") or "").casefold(),
    ))
    start = max(0, int(offset))
    page_size = max(1, min(200, int(limit)))
    return {
        "schema": "tech_connector.unreal_action_search.v1",
        "ok": True,
        "query": str(query or ""),
        "domain": str(domain or ""),
        "kinds": sorted(requested_kinds),
        "total": len(matches),
        "offset": start,
        "limit": page_size,
        "actions": matches[start:start + page_size],
        "surface": unreal_action_surface_summary(project_root),
    }


def unreal_action_schema(name: str, project_root: str | None = None) -> dict[str, Any]:
    resolved = resolve_unreal_inventory_item(name, project_root)
    if not resolved.get("ok"):
        return {
            "schema": "tech_connector.unreal_action_schema.v1",
            "ok": False,
            "query": str(name or ""),
            "matches": list(resolved.get("matches") or []),
            "error": f"Unknown or ambiguous Unreal action: {name}",
        }
    item = dict(resolved.get("item") or {})
    kind = str(item.get("kind") or "")
    return {
        "schema": "tech_connector.unreal_action_schema.v1",
        "ok": True,
        "canonical_key": str(resolved.get("canonical_key") or ""),
        "section": str(resolved.get("section") or ""),
        "action": item,
        "execution_route": ACTION_KIND_ROUTES.get(kind, "inspect_schema_before_execution"),
        "ambiguous_alternates": list(resolved.get("ambiguous_alternates") or []),
    }


__all__ = [
    "ACTION_KIND_ROUTES",
    "search_unreal_actions",
    "unreal_action_schema",
    "unreal_action_surface_summary",
]
