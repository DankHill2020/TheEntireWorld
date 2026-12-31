"""Unified searchable Unreal action surface without inflating the typed registry."""

from __future__ import annotations

from heapq import nsmallest
from typing import Any, Iterable

from tech_connector.services.unreal.unreal_api_index_service import (
    load_cached_unreal_api_records,
)
from tech_connector.services.unreal.unreal_capability_inventory_service import (
    build_unreal_capability_inventory,
    reflected_unreal_items,
    reflected_unreal_names,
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
        "counting_note": (
            "The legacy total sums overlapping catalogs. Native Python names include types, properties "
            "and inherited members. Inspect the active host schema before use."
        ),
        "materialized_inventory_rows": int(counts.get("total_inventory_rows") or 0),
        "native_api_provider": dict(
            (inventory.get("lazy_provider_status") or {}).get("unreal_python_api") or {}
        ),
        "execution_routes": dict(ACTION_KIND_ROUTES),
        "inventory_gaps": dict(inventory.get("gaps") or {}),
    }


def _terms(value: str) -> tuple[str, ...]:
    return tuple(part for part in str(value or "").casefold().split() if part)


def _in_domain(name: str, domain: str, row_domain: str = "") -> bool:
    domain_key = str(domain or "").strip().casefold().rstrip(".")
    return (
        not domain_key
        or name.casefold().startswith(domain_key + ".")
        or row_domain.casefold() == domain_key
        or f".{domain_key}." in f".{name.casefold()}."
    )


def _matches(row: dict[str, Any], terms: Iterable[str], domain: str) -> bool:
    name = str(row.get("name") or row.get("function") or "")
    if not _in_domain(name, domain, str(row.get("domain") or "")):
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
        "execution_route": "user_delegated" if row.get("execution_mode") == "user_delegated"
                           else ACTION_KIND_ROUTES.get(kind, "inspect_schema_before_execution"),
    }


def _native_action_page(project_root, terms, domain, offset, limit):
    docs = load_cached_unreal_api_records()
    count = 0

    def matching_names():
        nonlocal count
        for name, record in docs.items():
            if domain and not _in_domain(name, domain):
                continue
            if terms:
                evidence = {
                    "name": name,
                    "summary": record.get("summary"),
                    "docstring": record.get("docstring"),
                    "source": record.get("url") or record.get("cache_file"),
                }
                if not _matches(evidence, terms, ""):
                    continue
            count += 1
            yield name
        for name in reflected_unreal_names(project_root, terms):
            if name in docs or (domain and not _in_domain(name, domain)):
                continue
            count += 1
            yield name

    if not limit:
        return sum(1 for _ in matching_names()), []
    query = " ".join(terms)
    names = nsmallest(offset + limit, matching_names(),
                      key=lambda name: (name.casefold() != query, name.casefold(), name))[offset:]
    reflected = reflected_unreal_items(names, project_root)
    rows = []
    for name in names:
        record = reflected.get(name) or docs.get(name) or {}
        row = _compact(dict(kind="base_unreal_python_api", name=name, function=name,
                            description=record.get("docstring") or docs.get(name, {}).get("summary"),
                            implementation_state="documented_or_reflected",
                            canonical_key=f"base_unreal_python_api.{name}"))
        row.update(object_type=record.get("object_type"), signature=record.get("signature") or "",
                   source=record.get("source") or record.get("source_kind"), requires_live_schema=True)
        rows.append(row)
    return count, rows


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
    total = len(matches)
    actions = matches[start:start + page_size]
    native_kind = "base_unreal_python_api"
    if mutates_project is None and (not requested_kinds or native_kind in requested_kinds):
        # Native symbols have unknown mutation semantics. They follow typed tools
        # and wrappers. Keep only a page of detailed schemas in memory.
        native_offset = max(0, start - total)
        if not terms and not domain and len(actions) == page_size:
            total += inventory["counts"]["base_unreal_python_api"]
        else:
            native_total, native_page = _native_action_page(
                project_root, terms, domain, native_offset, page_size - len(actions))
            total += native_total
            actions.extend(native_page)
    return {
        "schema": "tech_connector.unreal_action_search.v1",
        "ok": True,
        "query": str(query or ""),
        "domain": str(domain or ""),
        "kinds": sorted(requested_kinds),
        "total": total,
        "offset": start,
        "limit": page_size,
        "actions": actions,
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
        "execution_route": "user_delegated" if item.get("execution_mode") == "user_delegated"
                           else ACTION_KIND_ROUTES.get(kind, "inspect_schema_before_execution"),
        "ambiguous_alternates": list(resolved.get("ambiguous_alternates") or []),
    }


__all__ = [
    "ACTION_KIND_ROUTES",
    "search_unreal_actions",
    "unreal_action_schema",
    "unreal_action_surface_summary",
]
