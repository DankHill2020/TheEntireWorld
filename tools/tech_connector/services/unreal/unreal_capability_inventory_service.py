from __future__ import annotations

"""Canonical Unreal capability inventory.

Every planner-facing Unreal callable should be discoverable here, regardless of
whether its implementation lives in Python, the AIStudioBridge plugin, or a
declared domain C++ wrapper requirement.
"""

from contextlib import closing
from pathlib import Path
from typing import Any
import ast
from functools import lru_cache
import json
import logging
import re
import sqlite3


ROOT = Path(__file__).resolve().parents[3]
PLUGIN_MANIFEST_PATH = ROOT / "plugins" / "AIStudioBridge" / "AIStudioBridgeCapabilities.json"
PLUGIN_HEADER_PATH = ROOT / "plugins" / "AIStudioBridge" / "Source" / "AIStudioBridge" / "Public" / "AIStudioBridgeLibrary.h"
PLUGIN_CPP_PATH = ROOT / "plugins" / "AIStudioBridge" / "Source" / "AIStudioBridge" / "Private" / "AIStudioBridgeLibrary.cpp"


@lru_cache(maxsize=8)
def build_unreal_capability_inventory(project_root: str | None = None) -> dict[str, Any]:
    from tech_connector.services.dcc_argument_schema_service import operation_argument_schema
    from tech_connector.services.unreal.capability_registry import UNREAL_CAPABILITIES
    from tech_connector.services.unreal.cpp_domain_wrapper_requirements_service import (
        DOMAIN_WRAPPER_REQUIREMENTS,
    )
    from tech_connector.services.unreal.domain_operation_coverage_service import (
        classify_domain_operation,
    )
    from tech_connector.services.unreal.unreal_operation_service import (
        UNREAL_OPERATIONS,
        UNREAL_OPERATIONS_REQUIRING_IMPLEMENTATION_STRATEGY,
    )

    manifest = _load_plugin_manifest()
    header_functions = _parse_header_functions(PLUGIN_HEADER_PATH)
    cpp_functions = _parse_cpp_functions()
    unreal_tools_rows = _discover_unreal_tools_functions()
    base_unreal_api_count = _count_base_unreal_python_api(project_root)
    base_unreal_api_rows = _load_base_unreal_python_api(project_root)
    base_unreal_api_provider = _base_unreal_python_api_provider_status(
        project_root, base_unreal_api_count,
    )

    plugin_by_function = {
        row["function"]: {
            "kind": "plugin_function",
            "name": row["name"],
            "function": row["function"],
            "python_call": row.get("python_call") or "",
            "aliases": list(row.get("operation_aliases") or []),
            "location": "plugin",
            "source": str(PLUGIN_MANIFEST_PATH),
            "in_header": row["function"] in header_functions,
            "in_cpp": row["function"] in cpp_functions,
            "implementation_state": "implemented" if row["function"] in cpp_functions else "missing_cpp_body",
        }
        for row in manifest.get("capabilities") or []
    }
    operation_rows: dict[str, dict[str, Any]] = {}
    for key, op in UNREAL_OPERATIONS.items():
        plugin_function = _plugin_function_from_python_call(op.function)
        operation_rows[key] = {
            "kind": "operation",
            "name": key,
            "label": op.label,
            "function": op.function,
            "required": list(op.required),
            "optional": dict(op.optional),
            "input_schema": operation_argument_schema(op),
            "execution_mode": op.execution_mode,
            "execution_host": op.execution_host,
            **({"delegation": dict(op.delegation)} if op.delegation else {}),
            "mutates_project": op.mutates_project,
            "description": op.description,
            "location": "plugin" if plugin_function in plugin_by_function else "python",
            "plugin_function": plugin_function,
            "source": "tech_connector.services.unreal.unreal_operation_service.UNREAL_OPERATIONS",
            "implementation_state": "user_delegated" if op.execution_mode == "user_delegated" else "implemented",
        }

    capability_rows = {
        key: {
            "kind": "capability",
            "name": key,
            "domain": spec.domain,
            "phase": spec.phase,
            "mode": spec.mode,
            "function": spec.function,
            "operation": spec.operation,
            "aliases": list(spec.aliases),
            "enabled": spec.enabled,
            "location": "plugin" if _plugin_function_from_python_call(spec.function) in plugin_by_function else spec.mode,
            "source": "tech_connector.services.unreal.capability_registry.UNREAL_CAPABILITIES",
            "implementation_state": "implemented" if spec.enabled else "disabled",
        }
        for key, spec in UNREAL_CAPABILITIES.items()
    }

    retired_rows = {
        key: {
            "kind": "retired_operation",
            "name": key,
            "location": "needs_cpp_wrapper",
            "source": "tech_connector.services.unreal.unreal_operation_service.UNREAL_OPERATIONS_REQUIRING_IMPLEMENTATION_STRATEGY",
            "implementation_state": "requires_implementation_strategy",
        }
        for key in sorted(UNREAL_OPERATIONS_REQUIRING_IMPLEMENTATION_STRATEGY)
    }
    wrapper_rows: dict[str, dict[str, Any]] = {}
    for row in DOMAIN_WRAPPER_REQUIREMENTS:
        coverage = classify_domain_operation(row.operation, project_root)
        state = {
            "python_native": "implemented_python",
            "implement_python_first": "python_api_available_wrapper_stubbed",
            "cpp_preferred": "cpp_preferred_with_context_readback",
            "cpp_required": "requires_cpp_body",
        }.get(coverage["decision"], "requires_strategy")
        wrapper_rows[row.operation] = {
            "kind": "cpp_domain_wrapper_requirement",
            "name": row.operation,
            "domain": row.domain,
            "function": row.wrapper_function,
            "python_call": row.python_call,
            "location": "plugin_required",
            "source": "tech_connector.services.unreal.cpp_domain_wrapper_requirements_service.DOMAIN_WRAPPER_REQUIREMENTS",
            "implementation_state": state,
            "coverage_decision": coverage["decision"],
            "python_implementation": coverage["python_implementation"],
            "python_status": coverage["python_status"],
            "context_builder": coverage["context_builder"],
            "context_builder_exists": coverage["context_builder_exists"],
            "reflected_api_evidence": coverage["reflected_api_evidence"],
            "required_modules": list(row.required_modules),
            "minimum_contract": list(row.minimum_contract),
            "validation_fixture": row.validation_fixture,
        }

    alias_rows: dict[str, dict[str, Any]] = {}
    for function, row in plugin_by_function.items():
        for alias in row["aliases"]:
            alias_rows[alias] = {
                "kind": "plugin_alias",
                "name": alias,
                "function": row["python_call"],
                "plugin_function": function,
                "location": "plugin",
                "source": str(PLUGIN_MANIFEST_PATH),
                "implementation_state": row["implementation_state"],
                "operation": alias if alias in operation_rows else "",
                "capability": alias if alias in capability_rows else "",
            }

    # The action runner dispatches these aliases through the registered operation.
    # Publish the same arguments and handoff state on the qualified alias too.
    for item in (*capability_rows.values(), *alias_rows.values()):
        target = operation_rows.get(item.get("operation"))
        if target:
            for field in ("input_schema", "required", "optional", "mutates_project",
                          "execution_host", "execution_mode", "delegation"):
                if field in target:
                    item[field] = target[field]
            if target["execution_mode"] == "user_delegated":
                item["implementation_state"] = "user_delegated"

    callables, lookup, lookup_index, lookup_collisions = _build_unified_callable_lookup(
        operations=operation_rows,
        plugin_functions=plugin_by_function,
        capabilities=capability_rows,
        plugin_aliases=alias_rows,
        unreal_tools_functions=unreal_tools_rows,
        base_unreal_python_api=base_unreal_api_rows,
        retired_operations=retired_rows,
        cpp_domain_wrapper_requirements=wrapper_rows,
    )

    missing_from_manifest = sorted((header_functions | cpp_functions) - set(plugin_by_function))
    manifest_without_header = sorted(set(plugin_by_function) - header_functions)
    manifest_without_cpp = sorted(set(plugin_by_function) - cpp_functions)
    alias_without_entry = sorted(
        alias
        for alias in alias_rows
        if alias not in operation_rows and alias not in capability_rows
    )
    retired_without_wrapper_requirement = sorted(
        key
        for key in retired_rows
        if key not in wrapper_rows and not key.startswith("project.")
    )
    unreal_tools_placeholders = [
        {
            "function": key,
            "source": row.get("source"),
            "quality": dict(row.get("implementation_quality") or {}),
        }
        for key, row in unreal_tools_rows.items()
        if row.get("implementation_state") != "implemented"
    ]

    return {
        "ok": not missing_from_manifest
        and not manifest_without_header
        and not manifest_without_cpp
        and not alias_without_entry
        and not retired_without_wrapper_requirement
        and not unreal_tools_placeholders,
        "sources": {
            "plugin_manifest": str(PLUGIN_MANIFEST_PATH),
            "plugin_header": str(PLUGIN_HEADER_PATH),
            "plugin_cpp": str(PLUGIN_CPP_PATH),
            "plugin_implementation_files": [
                str(path) for path in _plugin_implementation_paths()
            ],
            "operations": "tech_connector.services.unreal.unreal_operation_service.UNREAL_OPERATIONS",
            "capabilities": "tech_connector.services.unreal.capability_registry.UNREAL_CAPABILITIES",
            "wrapper_requirements": "tech_connector.services.unreal.cpp_domain_wrapper_requirements_service.DOMAIN_WRAPPER_REQUIREMENTS",
            "base_unreal_python_api": base_unreal_api_provider,
        },
        "counts": {
            "plugin_functions": len(plugin_by_function),
            "operations": len(operation_rows),
            "capabilities": len(capability_rows),
            "unreal_tools_functions": len(unreal_tools_rows),
            "unreal_tools_placeholder_functions": len(unreal_tools_placeholders),
            "base_unreal_python_api": base_unreal_api_count,
            "base_unreal_python_api_materialized": len(base_unreal_api_rows),
            "plugin_aliases": len(alias_rows),
            "retired_operations": len(retired_rows),
            "cpp_domain_wrapper_requirements": len(wrapper_rows),
            "total_callable_surface": len(operation_rows)
            + len(plugin_by_function)
            + len(unreal_tools_rows)
            + base_unreal_api_count,
            "total_inventory_rows": len(callables),
            "lookup_keys": len(lookup),
            "ambiguous_lookup_keys": len(lookup_collisions),
        },
        "callables": callables,
        "lookup": lookup,
        "lookup_index": lookup_index,
        "lookup_collisions": lookup_collisions,
        "plugin_functions": plugin_by_function,
        "operations": operation_rows,
        "capabilities": capability_rows,
        "unreal_tools_functions": unreal_tools_rows,
        "base_unreal_python_api": base_unreal_api_rows,
        "plugin_aliases": alias_rows,
        "retired_operations": retired_rows,
        "cpp_domain_wrapper_requirements": wrapper_rows,
        "gaps": {
            "plugin_functions_missing_from_manifest": missing_from_manifest,
            "manifest_functions_missing_from_header": manifest_without_header,
            "manifest_functions_missing_cpp_body": manifest_without_cpp,
            "plugin_aliases_without_operation_or_capability": alias_without_entry,
            "retired_operations_without_cpp_requirement": retired_without_wrapper_requirement,
            "unreal_tools_placeholder_functions": unreal_tools_placeholders,
            "base_unreal_python_api_provider": (
                {} if base_unreal_api_provider["available"] else base_unreal_api_provider
            ),
        },
        "lazy_provider_status": {
            "unreal_python_api": base_unreal_api_provider,
        },
    }


def resolve_unreal_inventory_item(name: str, project_root: str | None = None) -> dict[str, Any]:
    inventory = build_unreal_capability_inventory(project_root)
    query = str(name or "").strip()
    canonical_key = query if query in inventory["callables"] else inventory["lookup"].get(query)
    if canonical_key:
        item = (inventory.get("callables") or {}).get(canonical_key)
        if item:
            return {
                "ok": True,
                "section": item.get("inventory_section"),
                "canonical_key": canonical_key,
                "item": item,
                "inventory_ok": inventory["ok"],
                "ambiguous_alternates": (inventory.get("lookup_index") or {}).get(query, [])[1:],
            }
    native_name = query.removeprefix("base_unreal_python_api.")
    base_api_item = _resolve_base_unreal_python_api_item(native_name, project_root)
    if base_api_item:
        return {
            "ok": True,
            "section": "base_unreal_python_api",
            "canonical_key": f"base_unreal_python_api.{native_name}",
            "item": base_api_item,
            "inventory_ok": inventory["ok"],
            "ambiguous_alternates": [],
        }
    lowered = query.lower()
    matches = []
    for key, row in (inventory.get("callables") or {}).items():
            haystack = json.dumps(row, default=str).lower()
            if lowered and lowered in haystack:
                matches.append({"section": row.get("inventory_section"), "key": key, "item": row})
    return {"ok": False, "query": query, "matches": matches[:25], "inventory_ok": inventory["ok"]}


def _build_unified_callable_lookup(
    **sections: dict[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], dict[str, str], dict[str, list[str]], dict[str, list[str]]]:
    priorities = {
        "operations": 10,
        "plugin_aliases": 20,
        "plugin_functions": 30,
        "unreal_tools_functions": 40,
        "base_unreal_python_api": 50,
        "capabilities": 60,
        "cpp_domain_wrapper_requirements": 70,
        "retired_operations": 80,
    }
    callables: dict[str, dict[str, Any]] = {}
    lookup_candidates: dict[str, list[tuple[int, str]]] = {}

    def add_lookup(value: Any, priority: int, canonical_key: str) -> None:
        key = str(value or "").strip()
        if not key:
            return
        lookup_candidates.setdefault(key, []).append((priority, canonical_key))
        lowered = key.lower()
        if lowered != key:
            lookup_candidates.setdefault(lowered, []).append((priority + 1, canonical_key))

    def add_row(section: str, key: str, row: dict[str, Any]) -> None:
        priority = priorities.get(section, 100)
        canonical_key = f"{section}.{key}"
        item = dict(row)
        item["inventory_section"] = section
        item["canonical_key"] = canonical_key
        callables[canonical_key] = item
        add_lookup(key, 0, canonical_key)
        if item.get("name") != key:
            add_lookup(item.get("name"), priority, canonical_key)
        add_lookup(item.get("function"), priority + 1, canonical_key)
        add_lookup(item.get("python_call"), priority + 1, canonical_key)
        if item.get("python_call"):
            add_lookup(str(item["python_call"]).split("(", 1)[0], priority, canonical_key)
        if item.get("plugin_function"):
            add_lookup(item["plugin_function"], priority + 1, canonical_key)
        for alias in item.get("aliases") or []:
            add_lookup(alias, priority, canonical_key)

    for section, rows in sections.items():
        for key, row in (rows or {}).items():
            add_row(section, key, row)

    lookup_index: dict[str, list[str]] = {}
    lookup: dict[str, str] = {}
    collisions: dict[str, list[str]] = {}
    for key, candidates in lookup_candidates.items():
        ordered = []
        seen = set()
        # Bare keys outrank aliases. Break ties using the declared order of
        # providers, so a same-named capability cannot mask a typed operation.
        for _, canonical_key in sorted(candidates, key=lambda pair: (
                pair[0], priorities.get(pair[1].split(".", 1)[0], 100), pair[1])):
            if canonical_key in seen:
                continue
            seen.add(canonical_key)
            ordered.append(canonical_key)
        lookup_index[key] = ordered
        if ordered:
            lookup[key] = ordered[0]
        if len(ordered) > 1:
            collisions[key] = ordered
    return callables, lookup, lookup_index, collisions


def _load_plugin_manifest() -> dict[str, Any]:
    if not PLUGIN_MANIFEST_PATH.is_file():
        return {"capabilities": []}
    return json.loads(PLUGIN_MANIFEST_PATH.read_text(encoding="utf-8"))


def _parse_header_functions(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    return set(re.findall(
        r"static\s+FString\s+(\w+)\s*\(",
        path.read_text(encoding="utf-8", errors="replace"),
    ))


def _plugin_implementation_paths() -> tuple[Path, ...]:
    from tech_connector.services.unreal.plugin_source_service import plugin_implementation_paths

    return plugin_implementation_paths()


def _parse_cpp_functions(path: Path | None = None) -> set[str]:
    from tech_connector.services.unreal.plugin_source_service import read_plugin_implementation

    text = (
        path.read_text(encoding="utf-8", errors="replace")
        if path is not None
        else read_plugin_implementation()
    )
    return set(re.findall(
        r"FString\s+UAIStudioBridgeLibrary::(\w+)\s*\(",
        text,
    ))


def _discover_unreal_tools_functions() -> dict[str, dict[str, Any]]:
    from tech_connector.services.unreal.python_callable_quality_service import (
        inspect_python_function_quality,
    )

    root = ROOT / "unreal_tools"
    rows: dict[str, dict[str, Any]] = {}
    if not root.is_dir():
        # The optional Tools bundle can be installed outside the Core tree.
        # Inspect the import search path without importing DCC host code.
        import importlib.util
        try:
            spec = importlib.util.find_spec("unreal_tools")
        except (ImportError, ValueError):
            spec = None
        locations = list(spec.submodule_search_locations or []) if spec else []
        if not locations:
            return rows
        root = Path(locations[0])
    for path in sorted(root.glob("*.py")):
        if (
            path.name.startswith("_")
            or path.name == "__init__.py"
            or path.stem.endswith(("_head", "_tail"))
        ):
            continue
        module = f"unreal_tools.{path.stem}"
        source = path.read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        source_lines = source.splitlines(keepends=True)
        # Preserve the quality check's original first-definition lookup for
        # modules that define the same top-level name more than once.
        quality_nodes = {}
        for candidate in tree.body:
            if isinstance(candidate, (ast.FunctionDef, ast.AsyncFunctionDef)):
                quality_nodes.setdefault(candidate.name, candidate)
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if node.name.startswith("_"):
                continue
            qualified = f"{module}.{node.name}"
            args = [arg.arg for arg in node.args.args]
            quality = inspect_python_function_quality(
                source, node.name,
                function_node=quality_nodes[node.name], source_lines=source_lines,
            )
            rows[qualified] = {
                "kind": "unreal_tools_function",
                "name": qualified,
                "module": module,
                "function": qualified,
                "location": "unreal_tools",
                "source": str(path),
                "required": args,
                "implementation_state": quality["state"],
                "implementation_quality": quality,
                "docstring": ast.get_docstring(node) or "",
            }
    return rows


def _reflection_rows(project_root, columns, clause="", params=()):
    """Stream only this project's Unreal rows, even with a shared intelligence directory."""
    from tech_connector.bridges.unreal.unreal_intelligence import resolve_db_path, resolve_project_root

    db = resolve_db_path(project_root)
    if not db.is_file():
        return
    try:
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=0.5)) as conn:
            conn.row_factory = sqlite3.Row
            project = conn.execute("SELECT id FROM projects WHERE root_path=?",
                                   (str(resolve_project_root(project_root)),)).fetchone()
            if project:
                # Columns and clause are fixed by the callers. User input is always bound.
                yield from conn.execute(
                    f"SELECT {columns} FROM python_api WHERE project_id=? AND dcc='Unreal' {clause}",
                    (project["id"], *params),
                )
    except sqlite3.Error as error:
        logging.getLogger(__name__).warning("Could not read Unreal reflection index %s: %s", db, error)


def reflected_unreal_names(project_root=None, terms=()):
    """Use the covering name index without loading any schemas or docstrings."""
    clause = " ".join("AND instr(lower(qualified_name), ?) > 0" for _ in terms)
    for row in _reflection_rows(project_root, "qualified_name", clause, terms):
        if row[0]:
            yield row[0]


def _count_base_unreal_python_api(project_root: str | None = None) -> int:
    from tech_connector.services.unreal.unreal_api_index_service import load_cached_unreal_api_records

    documented = load_cached_unreal_api_records()
    # The database enforces a unique name per project and host.
    return len(documented) + sum(name not in documented for name in reflected_unreal_names(project_root))


def _base_unreal_python_api_provider_status(
    project_root: str | None,
    count: int,
) -> dict[str, Any]:
    from tech_connector.services.unreal.unreal_api_index_service import (
        unreal_api_index_status,
    )

    cached_status = unreal_api_index_status()
    try:
        from tech_connector.bridges.unreal.unreal_intelligence import resolve_db_path

        db_path = resolve_db_path(project_root)
    except Exception as exc:
        return {
            "available": False,
            "count": 0,
            "database": "",
            "reason": f"provider_import_failed: {exc}",
        }
    live_database_available = db_path.is_file() and db_path.stat().st_size > 0
    if not cached_status["available"] and not live_database_available:
        return {
            "available": False,
            "count": 0,
            "database": str(db_path),
            "reason": "reflection_index_missing",
            "canonical_cache": cached_status,
        }
    return {
        "available": int(count) > 0,
        "count": int(count),
        "database": str(db_path),
        "live_database_available": live_database_available,
        "canonical_cache": cached_status,
        "reason": "" if int(count) > 0 else "unreal_api_index_has_no_rows",
    }


def _load_base_unreal_python_api(project_root: str | None = None, *, limit: int = 0) -> dict[str, dict[str, Any]]:
    """Materialize a bounded preview of the reflected Unreal Python API.

    The full API can exceed hundreds of thousands of rows. The SQLite index is
    still part of the canonical inventory, but loading every row into normal
    planning payloads causes timeouts and enormous traces.
    """
    if limit <= 0:
        return {}
    return _reflection_items(project_root, "ORDER BY qualified_name LIMIT ?", (int(limit),))


def _reflection_items(project_root, clause, params):
    columns = "qualified_name, object_type, signature, docstring, source, tags_json, metadata_json"
    items = {}
    for row in _reflection_rows(project_root, columns, clause, params):
        qualified = row["qualified_name"]
        items[qualified] = {
            "kind": "base_unreal_python_api",
            "name": qualified,
            "function": qualified,
            "object_type": row["object_type"],
            "signature": row["signature"],
            "docstring": row["docstring"],
            "location": "base_unreal_api",
            "source": row["source"],
            "tags": _json_loads(row["tags_json"], []),
            "metadata": _json_loads(row["metadata_json"], {}),
            "implementation_state": "documented_or_reflected",
        }
    return items


def reflected_unreal_items(names, project_root=None):
    """Batch exact lookups independently of the ranked search budget."""
    pending = list(dict.fromkeys(names))
    result = {}
    for index in range(0, len(pending), 500):
        page = pending[index:index + 500]
        placeholders = ",".join("?" for _ in page)
        result.update(_reflection_items(project_root, f"AND qualified_name IN ({placeholders})", page))
    return result


def unreal_reflection_hints(names, *, terms=(), limit=0, project_root=None):
    """Supply public signatures as discovery evidence. Verify live before invoking."""
    explicit = list(dict.fromkeys(
        name for name in names if re.fullmatch(r"unreal(?:\.[A-Za-z]\w*)+", name)))
    items = reflected_unreal_items(explicit, project_root)
    words = [term for term in terms if re.fullmatch(r"[a-z][a-z0-9]*", term)]
    if limit and len(words) >= 2:
        # Match all the terms in a name. Searching every inherited docstring
        # here would inflate results and hide the member the user asked about.
        query = "qualified_name : (" + " AND ".join(f'"{word}"' for word in words) + ")"
        items.update(_reflection_items(project_root,
            "AND id IN (SELECT rowid FROM python_api_fts WHERE python_api_fts MATCH ?) LIMIT ?",
            (query, limit)))
    return [
        {"name": name, "host": "unreal", "version": None, "family": item.get("object_type"),
         "source": "project_reflection", "signature": item.get("signature") or "",
         "requires_live_schema": True}
        for name, item in items.items() if re.fullmatch(r"unreal(?:\.[A-Za-z]\w*)+", name)
    ]


def _resolve_base_unreal_python_api_item(name: str, project_root: str | None = None) -> dict[str, Any] | None:
    if not name:
        return None
    reflected = reflected_unreal_items([name], project_root)
    if name in reflected:
        return reflected[name]

    from tech_connector.services.unreal.unreal_api_index_service import (
        resolve_cached_unreal_api_item,
    )

    cached = resolve_cached_unreal_api_item(name)
    if not cached:
        return None
    qualified = str(cached.get("qualified_name") or name)
    return {
        "kind": "base_unreal_python_api",
        "name": qualified,
        "function": qualified,
        "object_type": cached.get("object_type") or "unknown",
        "signature": cached.get("signature") or "",
        "docstring": cached.get("summary") or "",
        "location": "canonical_unreal_docs_cache",
        "source": cached.get("url") or cached.get("cache_file") or "",
        "tags": ["unreal", "python_api", "official_docs_cache"],
        "metadata": {
            "docs_version": cached.get("docs_version"),
            "source_kind": cached.get("source_kind"),
            "requires_live_schema": bool(cached.get("requires_live_schema") or not cached.get("signature")),
            "cache_file": cached.get("cache_file"),
        },
        "implementation_state": "documented_or_reflected",
    }


def _plugin_function_from_python_call(function: str) -> str:
    prefix = "unreal.AIStudioBridgeLibrary."
    if not str(function or "").startswith(prefix):
        return ""
    method = str(function)[len(prefix):]
    return "".join(part[:1].upper() + part[1:] for part in method.split("_") if part)


def _json_loads(value: Any, fallback: Any) -> Any:
    try:
        return json.loads(value or "")
    except Exception:
        return fallback
