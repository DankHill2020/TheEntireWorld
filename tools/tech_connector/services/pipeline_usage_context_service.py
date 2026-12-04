"""Infer conservative pipeline bindings from real Python call sites.

This module never connects values solely because two annotations happen to
match.  A link is returned only when project code passes a value produced by
one selected callable into an argument of a later selected callable.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
import re
import textwrap
import time
from typing import Any


_SKIP_DIRS = {
    ".git", ".venv", "venv", "__pycache__", "build", "dist",
    "node_modules", "external_tools", "Intermediate", "Saved",
    "DerivedDataCache", "workflows",
}

_CONTEXT_INFRASTRUCTURE_ROLES = {
    "adapter", "bridge", "dispatcher", "infrastructure", "rpc", "transport",
}


def _context_visible_symbol(symbol: dict[str, Any]) -> bool:
    """Return whether a saved step belongs in an artist-facing context graph."""

    if symbol.get("context_visible") is False:
        return False
    role = _normalize(symbol.get("context_role") or symbol.get("graph_role"))
    visibility = _normalize(symbol.get("visibility"))
    category = _normalize(symbol.get("category"))
    kind = _normalize(symbol.get("kind"))
    return not (
        role in _CONTEXT_INFRASTRUCTURE_ROLES
        or visibility in {"hidden", "infrastructure", "internal"}
        or category == "bridge"
        or kind == "bridge"
    )


def _context_identity_values(symbol: dict[str, Any]) -> list[str]:
    values: list[str] = []
    kind = _normalize(symbol.get("kind") or symbol.get("source_kind"))
    fields = (
        ("pipeline_operation", "operation", "function_path", "qualified_name", "module", "name")
        if kind in {"dcc_operation", "operation", "saved_workflow_step"}
        else ("function_path", "qualified_name", "pipeline_operation", "operation", "module", "name")
    )
    for field in fields:
        value = str(symbol.get(field) or "").strip()
        if value and value.casefold() not in {item.casefold() for item in values}:
            values.append(value)
    return values


def _context_reference(symbol: dict[str, Any]) -> str:
    identities = _context_identity_values(symbol)
    return identities[0] if identities else ""


def _enrich_symbols_with_saved_workflow_context(
    rows: list[dict[str, Any]],
    roots: list[Path],
) -> list[dict[str, Any]]:
    """Register flat saved workflow recipes without indexing their bridge runners.

    Workflow manifests already contain the user-visible steps and logical graph
    edges.  Reading those records directly avoids treating dispatcher, RPC, or
    bridge implementation calls in generated Python as context nodes.
    """

    full_lookup: dict[str, list[dict[str, Any]]] = {}
    short_lookup: dict[tuple[str, str], list[dict[str, Any]]] = {}
    global_name_lookup: dict[str, list[dict[str, Any]]] = {}

    def register(symbol: dict[str, Any]) -> None:
        provider = _normalize(symbol.get("provider_id") or symbol.get("host") or "project")
        for identity in _context_identity_values(symbol):
            full_lookup.setdefault(identity.casefold(), []).append(symbol)
        name = str(symbol.get("name") or "").strip().casefold()
        if name:
            short_lookup.setdefault((provider, name), []).append(symbol)
            global_name_lookup.setdefault(name, []).append(symbol)

    for row in rows:
        register(row)

    def resolve(saved_symbol: dict[str, Any]) -> dict[str, Any] | None:
        for identity in _context_identity_values(saved_symbol):
            candidates = full_lookup.get(identity.casefold(), [])
            if len(candidates) == 1:
                return candidates[0]
        provider = _normalize(saved_symbol.get("provider_id") or saved_symbol.get("host") or "project")
        name = str(saved_symbol.get("name") or "").strip().casefold()
        candidates = short_lookup.get((provider, name), [])
        if name and len(candidates) == 1:
            return candidates[0]
        candidates = global_name_lookup.get(name, [])
        return candidates[0] if name and len(candidates) == 1 else None

    manifest_paths: list[Path] = []
    seen_paths: set[str] = set()
    for root in roots:
        workflow_root = root / "workflows"
        if not workflow_root.is_dir():
            continue
        for path in workflow_root.rglob("*.workflow.json"):
            key = str(path.resolve()).casefold()
            if key not in seen_paths:
                seen_paths.add(key)
                manifest_paths.append(path)

    for manifest_path in sorted(manifest_paths):
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            continue
        saved_steps = [step for step in manifest.get("steps") or [] if isinstance(step, dict)]
        if not saved_steps:
            continue

        step_rows: dict[int, dict[str, Any]] = {}
        visible_indexes: set[int] = set()
        for fallback_index, saved_step in enumerate(saved_steps, start=1):
            index = int(saved_step.get("step_index") or fallback_index)
            saved_symbol = dict(saved_step.get("symbol") or {})
            if not saved_symbol or not _context_visible_symbol(saved_symbol):
                continue
            visible_indexes.add(index)
            row = resolve(saved_symbol)
            if row is None:
                row = saved_symbol
                row.setdefault("kind", "dcc_operation")
                row["source_kind"] = "saved_workflow_step"
                row.setdefault("public_tool", True)
                row.setdefault("file_path", str(manifest_path))
                row.setdefault("project_contexts", []).append({
                    "kind": "saved_workflow_recipe",
                    "file": str(manifest_path),
                    "step_index": index,
                })
                rows.append(row)
                register(row)
            step_rows[index] = row

        if not step_rows:
            continue

        raw_flow = [link for link in manifest.get("flow_links") or [] if isinstance(link, dict)]
        raw_data = [link for link in manifest.get("data_links") or [] if isinstance(link, dict)]
        all_indexes = {
            int(step.get("step_index") or index)
            for index, step in enumerate(saved_steps, start=1)
        }
        hidden_indexes = all_indexes - visible_indexes

        # Collapse infrastructure-only flow paths so bridge helpers remain
        # execution details on an edge rather than context nodes.
        flow_adjacency: dict[int, list[int]] = {}
        for link in raw_flow:
            source = int(link.get("from_step") or 0)
            target = int(link.get("to_step") or 0)
            if source and target:
                flow_adjacency.setdefault(source, []).append(target)
        logical_flow: set[tuple[int, int]] = set()
        for source in visible_indexes:
            pending = list(flow_adjacency.get(source, []))
            visited: set[int] = set()
            while pending:
                target = pending.pop()
                if target in visited:
                    continue
                visited.add(target)
                if target in visible_indexes:
                    logical_flow.add((source, target))
                elif target in hidden_indexes:
                    pending.extend(flow_adjacency.get(target, []))

        data_adjacency: dict[int, list[dict[str, Any]]] = {}
        data_incoming: dict[int, list[dict[str, Any]]] = {}
        for link in raw_data:
            source = int(link.get("from_step") or 0)
            target = int(link.get("to_step") or 0)
            if source and target:
                data_adjacency.setdefault(source, []).append(link)
                data_incoming.setdefault(target, []).append(link)
        logical_data: list[dict[str, Any]] = []
        logical_data_keys: set[tuple[int, str, int, str]] = set()
        for source in visible_indexes:
            for first_link in data_adjacency.get(source, []):
                original_output = str(first_link.get("from_output") or "")
                pending: list[tuple[dict[str, Any], frozenset[int]]] = [(first_link, frozenset({source}))]
                while pending:
                    current, visited = pending.pop()
                    target = int(current.get("to_step") or 0)
                    if not target or target in visited:
                        continue
                    if target in visible_indexes:
                        key = (source, original_output, target, str(current.get("to_input") or ""))
                        if all(key) and key not in logical_data_keys:
                            logical_data_keys.add(key)
                            logical_data.append({
                                "from_step": source,
                                "from_output": original_output,
                                "to_step": target,
                                "to_input": key[3],
                                "connection": {
                                    "kind": "logical",
                                    "transport": "automatic",
                                    "collapsed_infrastructure": True,
                                },
                            })
                        continue
                    if target not in hidden_indexes:
                        continue
                    outgoing = data_adjacency.get(target, [])
                    # A transport helper with one inbound value is a transparent
                    # edge. With multiple inbound values, only follow an
                    # explicitly same-named port to avoid inventing data flow.
                    if len(data_incoming.get(target, [])) > 1:
                        inbound_name = _normalize(current.get("to_input"))
                        outgoing = [
                            item for item in outgoing
                            if _normalize(item.get("from_output")) == inbound_name
                        ]
                    pending.extend(
                        (item, visited | {target}) for item in outgoing
                    )

        recipe_id = str(manifest_path.resolve())
        workflow_name = str(manifest.get("goal") or manifest_path.name.removesuffix(".workflow.json"))
        literal_values = {
            _context_reference(step_rows[index]): dict(saved_step.get("literal_values") or {})
            for index, saved_step in (
                (int(step.get("step_index") or fallback), step)
                for fallback, step in enumerate(saved_steps, start=1)
            )
            if index in step_rows and _context_reference(step_rows[index])
            and isinstance(saved_step.get("literal_values") or {}, dict)
        }

        for target_index, consumer in step_rows.items():
            inputs: dict[str, dict[str, Any]] = {}
            predecessors: list[str] = []
            for link in logical_data:
                if int(link.get("to_step") or 0) != target_index:
                    continue
                producer = step_rows.get(int(link.get("from_step") or 0))
                producer_ref = _context_reference(producer or {})
                input_name = str(link.get("to_input") or "")
                output_name = str(link.get("from_output") or "")
                if not producer_ref or not input_name or not output_name:
                    continue
                predecessors.append(producer_ref)
                inputs[input_name] = {
                    "producer": producer_ref,
                    "output": output_name,
                    "confidence": "high",
                    "evidence": "Saved logical pipeline connection.",
                    "connection_kind": "cross_host" if _normalize(producer.get("provider_id")) != _normalize(consumer.get("provider_id")) else "local",
                }
            for source_index, flow_target in logical_flow:
                if flow_target != target_index:
                    continue
                producer_ref = _context_reference(step_rows.get(source_index) or {})
                if producer_ref:
                    predecessors.append(producer_ref)
            predecessors = list(dict.fromkeys(predecessors))
            if not predecessors and not inputs:
                continue
            pattern = {
                "title": f"{workflow_name} saved pipeline",
                "summary": f"Recreates the visible project steps leading to {consumer.get('name') or _context_reference(consumer)}.",
                "predecessors": predecessors,
                "inputs": inputs,
                "literal_values": literal_values,
                "evidence": [{
                    "kind": "saved_workflow_recipe",
                    "file": str(manifest_path),
                    "note": "Bridge and transport implementation calls are excluded.",
                }],
                "rank": 2,
                "confidence": "high",
                "context_id": f"{recipe_id}#step{target_index}",
                "recipe_id": recipe_id,
                "context_source": "saved_workflow_recipe",
            }
            existing = list(consumer.get("usage_patterns") or [])
            if not any(
                isinstance(item, dict)
                and str(item.get("context_id") or "") == pattern["context_id"]
                for item in existing
            ):
                existing.append(pattern)
                consumer["usage_patterns"] = existing
            consumer["common_predecessors"] = list(dict.fromkeys([
                *list(consumer.get("common_predecessors") or []), *predecessors,
            ]))
    return rows


def enrich_symbols_with_saved_workflow_context(
    symbols: list[dict[str, Any]],
    project_roots: list[str] | tuple[str, ...],
) -> list[dict[str, Any]]:
    """Attach saved logical recipes without rescanning project Python files."""

    rows = [dict(symbol) for symbol in symbols if isinstance(symbol, dict)]
    roots = [Path(root) for root in project_roots if root and Path(root).is_dir()]
    if not roots:
        return rows
    return _enrich_symbols_with_saved_workflow_context(rows, roots)


def _normalize(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value or "").lower()).strip("_")


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = _call_name(node.value)
        return f"{prefix}.{node.attr}" if prefix else node.attr
    return ""


def _step_aliases(step: dict[str, Any]) -> set[str]:
    symbol = step.get("symbol") or {}
    values = {
        symbol.get("name"),
        symbol.get("qualified_name"),
        symbol.get("function_path"),
        symbol.get("module"),
        symbol.get("operation"),
    }
    aliases: set[str] = set()
    for value in values:
        text = str(value or "").strip()
        if not text:
            continue
        aliases.add(text.casefold())
        aliases.add(text.rsplit(".", 1)[-1].casefold())
    return aliases


def _resolve_step_for_call(
    call: ast.Call,
    aliases: list[set[str]],
    import_aliases: dict[str, str] | None = None,
) -> int | None:
    name = _call_name(call.func).casefold()
    first, dot, rest = name.partition(".")
    imported = (import_aliases or {}).get(first)
    if imported:
        name = f"{imported}.{rest}" if dot else imported
    short = name.rsplit(".", 1)[-1]
    exact_matches = [
        index
        for index, names in enumerate(aliases, start=1)
        if name in names
    ]
    if len(exact_matches) == 1:
        return exact_matches[0]
    short_matches = [
        index for index, names in enumerate(aliases, start=1) if short in names
    ]
    return short_matches[0] if len(short_matches) == 1 else None


def _import_aliases(tree: ast.AST) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for item in node.names:
                local = str(item.asname or item.name.split(".", 1)[0]).casefold()
                # Conditional host/fallback imports can bind the same local
                # name to different modules. Preserve the first declared
                # binding so a later fallback branch cannot erase the native
                # host call path from static project-usage evidence.
                aliases.setdefault(local, str(item.name).casefold())
        elif isinstance(node, ast.ImportFrom):
            module = str(node.module or "").casefold()
            for item in node.names:
                if item.name == "*":
                    continue
                local = str(item.asname or item.name).casefold()
                aliases.setdefault(
                    local,
                    f"{module}.{item.name}".strip(".").casefold(),
                )
    return aliases


def _subscript_key(node: ast.Subscript) -> str:
    value = node.slice
    if isinstance(value, ast.Constant) and isinstance(value.value, (str, int)):
        return str(value.value)
    return ""


def _best_output(step: dict[str, Any], requested: str) -> str:
    outputs = list(step.get("outputs") or (step.get("symbol") or {}).get("outputs") or [])
    requested_n = _normalize(requested)
    for output in outputs:
        name = str(output.get("name") or "")
        if _normalize(name) == requested_n:
            return name
    for output in outputs:
        name = str(output.get("name") or "")
        output_n = _normalize(name)
        if requested_n and output_n and (
            requested_n in output_n or output_n in requested_n
        ):
            return name
    if len(outputs) == 1:
        return str(outputs[0].get("name") or "result")
    return ""


def _argument_bindings(
    value: ast.AST,
    assignments: dict[str, tuple[int, str, int]],
    aliases: list[set[str]],
    steps: list[dict[str, Any]],
    import_aliases: dict[str, str],
) -> tuple[int, str, int] | None:
    if isinstance(value, ast.Name):
        return assignments.get(value.id)
    if isinstance(value, ast.Subscript) and isinstance(value.value, ast.Name):
        source = assignments.get(value.value.id)
        if not source:
            return None
        output = _best_output(steps[source[0] - 1], _subscript_key(value))
        return (source[0], output, source[2]) if output else None
    if isinstance(value, ast.Attribute) and isinstance(value.value, ast.Name):
        source = assignments.get(value.value.id)
        if not source:
            return None
        output = _best_output(steps[source[0] - 1], value.attr)
        return (source[0], output, source[2]) if output else None
    if isinstance(value, ast.Call):
        source_step = _resolve_step_for_call(value, aliases, import_aliases)
        if source_step is None:
            return None
        output = _best_output(steps[source_step - 1], "result")
        return (source_step, output, getattr(value, "lineno", 0)) if output else None
    return None


def _links_from_tree(
    tree: ast.AST,
    steps: list[dict[str, Any]],
    aliases: list[set[str]],
    path: Path,
) -> list[dict[str, Any]]:
    class _OwnedVisitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.nodes: list[ast.AST] = []

        def visit_FunctionDef(self, node):  # noqa: N802 - ast visitor API
            return

        visit_AsyncFunctionDef = visit_FunctionDef
        visit_ClassDef = visit_FunctionDef
        visit_Lambda = visit_FunctionDef

        def generic_visit(self, node):
            self.nodes.append(node)
            super().generic_visit(node)

    scopes: list[list[ast.stmt]] = []
    if isinstance(tree, ast.Module):
        scopes.append(list(tree.body))
    scopes.extend(
        list(node.body)
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    )
    all_links: list[dict[str, Any]] = []
    import_aliases = _import_aliases(tree)
    for body in scopes:
        visitor = _OwnedVisitor()
        for statement in body:
            if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            visitor.visit(statement)
        owned_nodes = visitor.nodes
        assignments: dict[str, tuple[int, str, int]] = {}
        calls = sorted(
            (node for node in owned_nodes if isinstance(node, ast.Call)),
            key=lambda node: (getattr(node, "lineno", 0), getattr(node, "col_offset", 0)),
        )
        assignment_by_call: dict[int, list[tuple[str, str]]] = {}
        for node in owned_nodes:
            if not isinstance(node, (ast.Assign, ast.AnnAssign)) or not isinstance(node.value, ast.Call):
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            bindings: list[tuple[str, str]] = []
            for target in targets:
                if isinstance(target, ast.Name):
                    bindings.append((target.id, "result"))
                elif isinstance(target, (ast.Tuple, ast.List)):
                    # The producer step is resolved below. Preserve tuple
                    # position here and translate it once that step is known.
                    for position, item in enumerate(target.elts):
                        if isinstance(item, ast.Name):
                            bindings.append((item.id, f"@tuple:{position}"))
            if bindings:
                assignment_by_call[id(node.value)] = bindings

        for call in calls:
            step_index = _resolve_step_for_call(call, aliases, import_aliases)
            if step_index is None:
                continue
            line = int(getattr(call, "lineno", 0) or 0)
            producer_outputs = list(steps[step_index - 1].get("outputs") or [])
            for name, requested_output in assignment_by_call.get(id(call), []):
                if requested_output.startswith("@tuple:"):
                    position = int(requested_output.partition(":")[2])
                    output = (
                        str(producer_outputs[position].get("name") or "")
                        if position < len(producer_outputs)
                        else ""
                    )
                else:
                    output = _best_output(steps[step_index - 1], requested_output)
                if output or (requested_output == "result" and producer_outputs):
                    assignments[name] = (step_index, output, line)

            params = list(steps[step_index - 1].get("params") or [])
            arguments: list[tuple[str, ast.AST]] = []
            for position, value in enumerate(call.args):
                if position < len(params):
                    arguments.append((str(params[position].get("name") or ""), value))
            arguments.extend(
                (str(keyword.arg or ""), keyword.value)
                for keyword in call.keywords
                if keyword.arg
            )
            for input_name, value in arguments:
                source = _argument_bindings(
                    value, assignments, aliases, steps, import_aliases
                )
                if not source or source[0] >= step_index or not source[1] or not input_name:
                    continue
                all_links.append({
                    "from_step": source[0],
                    "from_output": source[1],
                    "to_step": step_index,
                    "to_input": input_name,
                    "reason": "Observed project call site passes this upstream result into the argument.",
                    "evidence": {
                        "kind": "project_call_site",
                        "file": str(path),
                        "line": line,
                        "producer_line": source[2],
                    },
                    "confidence": "high",
                })
    return all_links


def _literal_argument_value(node: ast.AST) -> tuple[bool, Any]:
    """Return only inert literals; never evaluate project expressions."""

    try:
        value = ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return False, None
    if isinstance(value, (str, int, float, bool, type(None))):
        return True, value
    if isinstance(value, (list, tuple, dict)):
        try:
            encoded = json.dumps(value, sort_keys=True, default=str)
        except (TypeError, ValueError):
            return False, None
        if len(encoded) <= 4096:
            return True, list(value) if isinstance(value, tuple) else value
    return False, None


def _live_context_kind(node: ast.AST) -> str:
    """Recognize established host-context expressions at real call sites."""

    name = _call_name(node.func).casefold() if isinstance(node, ast.Call) else _call_name(node).casefold()
    if name in {"bpy.context.selected_objects", "bpy.context.selected_editable_objects"}:
        return "selection"
    if name in {"bpy.context.object", "bpy.context.active_object"}:
        return "active_object"
    if isinstance(node, ast.Call):
        if name.endswith("cmds.ls") or name == "maya.cmds.ls":
            for keyword in node.keywords:
                if keyword.arg in {"selection", "sl"}:
                    ok, value = _literal_argument_value(keyword.value)
                    if ok and value is True:
                        return "selection"
        short = name.rsplit(".", 1)[-1]
        if short in {
            "get_selection", "current_selection", "selected_objects",
            "get_selected_objects", "get_selected_nodes", "get_selected_assets",
            "get_selected_actors", "get_selected_components",
        }:
            return "selection"
    return ""


def _usage_values_from_tree(
    tree: ast.AST,
    steps: list[dict[str, Any]],
    aliases: list[set[str]],
    path: Path,
) -> list[dict[str, Any]]:
    import_aliases = _import_aliases(tree)
    observations: list[dict[str, Any]] = []
    scopes: list[list[ast.stmt]] = []
    if isinstance(tree, ast.Module):
        scopes.append(list(tree.body))
    scopes.extend(
        list(node.body)
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    )
    for body in scopes:
        owned: list[ast.AST] = []

        class _ScopeVisitor(ast.NodeVisitor):
            def visit_FunctionDef(self, node):  # noqa: N802
                return

            visit_AsyncFunctionDef = visit_FunctionDef
            visit_ClassDef = visit_FunctionDef
            visit_Lambda = visit_FunctionDef

            def generic_visit(self, node):
                owned.append(node)
                super().generic_visit(node)

        visitor = _ScopeVisitor()
        for statement in body:
            if not isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                visitor.visit(statement)
        assigned: dict[str, list[tuple[int, ast.AST]]] = {}
        for node in owned:
            if not isinstance(node, (ast.Assign, ast.AnnAssign)):
                continue
            value = node.value
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    assigned.setdefault(target.id, []).append((int(getattr(node, "lineno", 0) or 0), value))

        for call in (node for node in owned if isinstance(node, ast.Call)):
            step_index = _resolve_step_for_call(call, aliases, import_aliases)
            if step_index is None:
                continue
            params = list(steps[step_index - 1].get("params") or [])
            arguments: list[tuple[str, ast.AST]] = []
            for position, value in enumerate(call.args):
                if position < len(params):
                    arguments.append((str(params[position].get("name") or ""), value))
            arguments.extend(
                (str(keyword.arg or ""), keyword.value)
                for keyword in call.keywords
                if keyword.arg
            )
            params_by_name = {
                str(param.get("name") or ""): param
                for param in params
                if isinstance(param, dict) and param.get("name")
            }
            for input_name, original_node in arguments:
                if not input_name:
                    continue
                value_node = original_node
                if isinstance(original_node, ast.Name):
                    candidates = [
                        item for item in assigned.get(original_node.id, [])
                        if item[0] < int(getattr(call, "lineno", 0) or 0)
                    ]
                    if candidates:
                        value_node = max(candidates, key=lambda item: item[0])[1]
                context_kind = _live_context_kind(value_node)
                if context_kind:
                    param = params_by_name.get(input_name, {})
                    annotation = str(param.get("annotation") or "")
                    multiple = (
                        input_name.endswith("s")
                        or input_name in {"selection", "selected"}
                        or any(word in annotation.lower() for word in ("list", "tuple", "set", "sequence"))
                    )
                    host = str((steps[step_index - 1].get("symbol") or {}).get("host") or "").lower()
                    observations.append({
                        "to_step": step_index,
                        "to_input": input_name,
                        "value": {
                            "$pipeline_context": "dcc_input_context_v1",
                            "host": host,
                            "context_kind": context_kind,
                            "input": input_name,
                            "multiple": multiple,
                            "label": "Current selection" if context_kind == "selection" else "Active object",
                        },
                        "reason": "Observed project call site resolves this argument from live DCC context.",
                        "evidence": {"kind": "project_call_site_context", "file": str(path), "line": int(getattr(call, "lineno", 0) or 0)},
                        "confidence": "high",
                    })
                    continue
                ok, value = _literal_argument_value(value_node)
                if ok:
                    observations.append({
                        "to_step": step_index,
                        "to_input": input_name,
                        "value": value,
                        "reason": "Observed project call site supplies this argument value.",
                        "evidence": {"kind": "project_call_site_value", "file": str(path), "line": int(getattr(call, "lineno", 0) or 0)},
                        "confidence": "high",
                    })
    return observations


def _consensus_usage_values(observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[int, str], list[dict[str, Any]]] = {}
    for row in observations:
        grouped.setdefault((int(row["to_step"]), str(row["to_input"])), []).append(row)
    resolved: list[dict[str, Any]] = []
    for rows in grouped.values():
        fingerprints: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            key = json.dumps(row.get("value"), sort_keys=True, default=str)
            fingerprints.setdefault(key, []).append(row)
        # Ambiguous project usage is evidence to show, not a value to guess.
        if len(fingerprints) != 1:
            continue
        selected = dict(rows[0])
        selected["evidence_count"] = len(rows)
        resolved.append(selected)
    return sorted(resolved, key=lambda row: (row["to_step"], row["to_input"]))


def _module_name_for_path(path: Path, roots: list[Path]) -> str:
    """Return the most specific importable module name for a source path."""

    candidates: list[Path] = []
    for root in roots:
        try:
            candidates.append(path.resolve().relative_to(root.resolve()))
        except (OSError, ValueError):
            continue
    if not candidates:
        return ""
    relative = min(candidates, key=lambda value: len(value.parts))
    parts = list(relative.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def enrich_symbols_with_project_usage(
    symbols: list[dict[str, Any]],
    project_roots: list[str] | tuple[str, ...],
    *,
    max_files: int | None = None,
) -> list[dict[str, Any]]:
    """Attach evidence-backed producer, consumer, and UI workflow metadata.

    The enrichment is intentionally conservative: a data binding is emitted
    only when one resolved call's assigned return value is passed to another
    resolved call.  Same-shaped annotations alone never create a relationship.
    """

    rows = [dict(symbol) for symbol in symbols if isinstance(symbol, dict)]
    roots = [Path(root) for root in project_roots if root and Path(root).is_dir()]
    if not roots:
        return rows
    rows = _enrich_symbols_with_saved_workflow_context(rows, roots)
    if not rows:
        return rows

    by_file: dict[str, list[dict[str, Any]]] = {}
    full_lookup: dict[str, list[dict[str, Any]]] = {}
    short_lookup: dict[str, list[dict[str, Any]]] = {}
    for symbol in rows:
        if str(symbol.get("source_kind") or "").casefold() == "saved_workflow_step":
            continue
        path_text = str(symbol.get("file_path") or "")
        name = str(symbol.get("name") or "")
        if not path_text or not name or str(symbol.get("kind") or "").lower() != "function":
            continue
        module = str(symbol.get("module") or "") or _module_name_for_path(Path(path_text), roots)
        qualname = str(symbol.get("qualified_name") or name)
        callable_scope = str(symbol.get("callable_scope") or "")
        function_path = str(symbol.get("function_path") or "")
        if not function_path and module:
            function_path = f"{module}.{qualname}" if callable_scope != "module_function" else f"{module}.{name}"
        if module:
            symbol.setdefault("module", module)
        if function_path:
            symbol.setdefault("function_path", function_path)
            full_lookup.setdefault(function_path.casefold(), []).append(symbol)
        short_lookup.setdefault(name.casefold(), []).append(symbol)
        by_file.setdefault(str(Path(path_text).resolve()).casefold(), []).append(symbol)

    def resolve_call(call: ast.Call, aliases: dict[str, str]) -> dict[str, Any] | None:
        raw = _call_name(call.func).casefold()
        first, dot, rest = raw.partition(".")
        imported = aliases.get(first)
        expanded = f"{imported}.{rest}" if imported and dot else (imported or raw)
        exact = full_lookup.get(expanded, [])
        if len(exact) == 1:
            return exact[0]
        short = expanded.rsplit(".", 1)[-1]
        candidates = short_lookup.get(short, [])
        return candidates[0] if len(candidates) == 1 else None

    pattern_evidence: dict[
        tuple[int, str, str, tuple[tuple[str, str, str, str], ...]],
        list[dict[str, Any]],
    ] = {}
    symbol_indexes = {id(symbol): index for index, symbol in enumerate(rows)}
    handler_calls: list[dict[str, Any]] = []
    scanned = 0

    for file_key, file_symbols in by_file.items():
        if max_files is not None and scanned >= max_files:
            break
        path = Path(str(file_symbols[0].get("file_path") or ""))
        try:
            source = path.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(source, filename=str(path))
        except (OSError, SyntaxError, ValueError):
            continue
        scanned += 1
        if max_files is None and scanned % 8 == 0:
            time.sleep(0.002)
        aliases = _import_aliases(tree)
        imported_modules = set(aliases.values())
        for import_node in ast.walk(tree):
            if isinstance(import_node, ast.Import):
                imported_modules.update(str(item.name).casefold() for item in import_node.names)
            elif isinstance(import_node, ast.ImportFrom):
                module = str(import_node.module or "").casefold()
                imported_modules.update(
                    f"{module}.{item.name}".strip(".").casefold()
                    for item in import_node.names if item.name != "*"
                )
        callbacks: dict[str, list[dict[str, Any]]] = {}
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute) or node.func.attr != "connect" or not node.args:
                continue
            callback = _call_name(node.args[0])
            handler = callback.rsplit(".", 1)[-1]
            signal = _call_name(node.func.value)
            if handler:
                callbacks.setdefault(handler, []).append({
                    "kind": "ui_signal",
                    "file": str(path),
                    "line": int(getattr(node, "lineno", 0) or 0),
                    "signal": signal,
                    "handler": handler,
                })

        declared_scopes = [
            node for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        scope_entries: list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, dict[str, str], str]] = [
            (node, aliases, "project_call_site") for node in declared_scopes
        ]
        # DCC operations commonly author Python as a multiline string for a
        # host process. Index that code as code, not as opaque prose. Formatted
        # values are replaced with inert None literals so the static call and
        # data-flow structure remains parseable without executing anything.
        for string_node in ast.walk(tree):
            embedded_source = ""
            if isinstance(string_node, ast.Constant) and isinstance(string_node.value, str):
                embedded_source = string_node.value
            elif isinstance(string_node, ast.JoinedStr):
                embedded_source = "".join(
                    value.value
                    if isinstance(value, ast.Constant) and isinstance(value.value, str)
                    else "None"
                    for value in string_node.values
                )
            if not embedded_source or "create_rig_mapping" not in embedded_source or "create_rig_from_mapping" not in embedded_source:
                continue
            try:
                embedded_tree = ast.parse(textwrap.dedent(embedded_source), filename=str(path))
            except (SyntaxError, ValueError):
                continue
            ast.increment_lineno(embedded_tree, int(getattr(string_node, "lineno", 1) or 1) - 1)
            container = min(
                (
                    candidate for candidate in declared_scopes
                    if int(getattr(candidate, "lineno", 0) or 0) <= int(getattr(string_node, "lineno", 0) or 0)
                    <= int(getattr(candidate, "end_lineno", 0) or 0)
                ),
                key=lambda candidate: int(getattr(candidate, "end_lineno", 0) or 0) - int(getattr(candidate, "lineno", 0) or 0),
                default=None,
            )
            synthetic = ast.FunctionDef(
                name=f"{getattr(container, 'name', 'module')} generated script",
                args=ast.arguments(posonlyargs=[], args=[], kwonlyargs=[], kw_defaults=[], defaults=[]),
                body=list(embedded_tree.body),
                decorator_list=[],
            )
            synthetic.lineno = int(getattr(string_node, "lineno", 1) or 1)
            synthetic.end_lineno = int(getattr(string_node, "end_lineno", synthetic.lineno) or synthetic.lineno)
            scope_entries.append((synthetic, _import_aliases(embedded_tree), "generated_project_call_site"))

        for scope, scope_aliases, evidence_kind in scope_entries:
            owner = next(
                (
                    symbol for symbol in file_symbols
                    if str(symbol.get("name") or "") == scope.name
                    and int(symbol.get("lineno") or 0) == int(getattr(scope, "lineno", 0) or 0)
                ),
                None,
            )
            owned_nodes: list[ast.AST] = []

            class ScopeVisitor(ast.NodeVisitor):
                def visit_FunctionDef(self, node):  # noqa: N802
                    return

                visit_AsyncFunctionDef = visit_FunctionDef
                visit_ClassDef = visit_FunctionDef
                visit_Lambda = visit_FunctionDef

                def generic_visit(self, node):
                    owned_nodes.append(node)
                    super().generic_visit(node)

            visitor = ScopeVisitor()
            for statement in scope.body:
                visitor.visit(statement)
            calls = sorted(
                (node for node in owned_nodes if isinstance(node, ast.Call)),
                key=lambda node: (int(getattr(node, "lineno", 0) or 0), int(getattr(node, "col_offset", 0) or 0)),
            )
            targets_by_call: dict[int, list[tuple[str, int | None]]] = {}
            for node in owned_nodes:
                if not isinstance(node, (ast.Assign, ast.AnnAssign)) or not isinstance(node.value, ast.Call):
                    continue
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                bindings: list[tuple[str, int | None]] = []
                for target in targets:
                    if isinstance(target, ast.Name):
                        bindings.append((target.id, None))
                    elif isinstance(target, (ast.Tuple, ast.List)):
                        bindings.extend(
                            (item.id, position)
                            for position, item in enumerate(target.elts)
                            if isinstance(item, ast.Name)
                        )
                if bindings:
                    targets_by_call[id(node.value)] = bindings

            assigned: dict[str, tuple[dict[str, Any], str, int]] = {}
            raw_call_names: set[str] = set()
            for call in calls:
                raw_name = _call_name(call.func)
                raw_call_names.add(raw_name.rsplit(".", 1)[-1])
                called = resolve_call(call, scope_aliases)
                if called is None:
                    continue
                line = int(getattr(call, "lineno", 0) or 0)
                outputs = list(called.get("outputs") or [])
                for variable, position in targets_by_call.get(id(call), []):
                    if position is not None:
                        output = str(outputs[position].get("name") or "") if position < len(outputs) else ""
                    else:
                        output = _best_output({"outputs": outputs}, "result")
                    if output or (position is None and outputs):
                        assigned[variable] = (called, output, line)

                params = list(called.get("params") or [])
                arguments: list[tuple[str, ast.AST]] = []
                arguments.extend(
                    (str(params[position].get("name") or ""), value)
                    for position, value in enumerate(call.args)
                    if position < len(params)
                )
                arguments.extend(
                    (str(keyword.arg or ""), keyword.value)
                    for keyword in call.keywords if keyword.arg
                )
                bindings: list[tuple[str, str, str, str]] = []
                producer_lines: list[int] = []
                for input_name, value in arguments:
                    source = assigned.get(value.id) if isinstance(value, ast.Name) else None
                    if isinstance(value, ast.Subscript) and isinstance(value.value, ast.Name):
                        base = assigned.get(value.value.id)
                        if base:
                            requested = _subscript_key(value)
                            output = _best_output({"outputs": list(base[0].get("outputs") or [])}, requested)
                            source = (base[0], output, base[2]) if output else None
                    if not source or not input_name:
                        continue
                    producer, output_name, producer_line = source
                    if producer is called:
                        continue
                    producer_name = str(producer.get("name") or "")
                    producer_ref = str(
                        producer.get("function_path")
                        or producer.get("qualified_name")
                        or producer_name
                    )
                    bindings.append((input_name, producer_name, producer_ref, output_name))
                    producer_lines.append(producer_line)
                if bindings:
                    owner_name = str((owner or {}).get("qualified_name") or scope.name)
                    evidence = {
                        "kind": evidence_kind,
                        "file": str(path),
                        "line": line,
                        "producer_lines": sorted(set(producer_lines)),
                        "owner": owner_name,
                    }
                    key = (
                        symbol_indexes[id(called)],
                        str(path),
                        owner_name,
                        tuple(sorted(bindings)),
                    )
                    pattern_evidence.setdefault(key, []).append(evidence)

                called.setdefault("call_sites", []).append({
                    "kind": "direct_call",
                    "file": str(path),
                    "line": line,
                    "owner": str((owner or {}).get("qualified_name") or scope.name),
                })

            if callbacks.get(scope.name):
                handler_calls.append({
                    "handler": str((owner or {}).get("qualified_name") or scope.name),
                    "short_handler": scope.name,
                    "file": str(path),
                    "calls": raw_call_names,
                    "callbacks": callbacks[scope.name],
                    "imported_modules": imported_modules,
                })

    for (consumer_index, context_file, context_owner, bindings_key), evidence in pattern_evidence.items():
        consumer = rows[consumer_index]
        inputs = {
            input_name: {
                "producer": producer_ref,
                "producer_name": producer_name,
                "output": output_name,
                "confidence": "high",
                "evidence": "Observed project call-site value flow.",
            }
            for input_name, producer_name, producer_ref, output_name in bindings_key
        }
        predecessors = list(dict.fromkeys(
            producer_ref for _input, _name, producer_ref, _output in bindings_key
        ))
        predecessor_names = {
            producer_name for _input, producer_name, _ref, _output in bindings_key
        }
        pattern = {
            "title": f"{context_owner} workflow",
            "summary": (
                f"Observed {', '.join(predecessors)} feeding {consumer.get('name')} "
                f"in {Path(context_file).name}."
            ),
            "predecessors": predecessors,
            "inputs": inputs,
            "evidence": evidence,
            "evidence_count": len(evidence),
            "rank": 1,
            "confidence": "high",
            "context_id": f"{context_file}:{context_owner}",
        }
        existing = list(consumer.get("usage_patterns") or [])
        fingerprint = json.dumps(
            {"inputs": inputs, "context_id": pattern["context_id"]},
            sort_keys=True,
            default=str,
        )
        if not any(
            json.dumps(
                {"inputs": item.get("inputs") or {}, "context_id": item.get("context_id") or ""},
                sort_keys=True,
                default=str,
            ) == fingerprint
            for item in existing if isinstance(item, dict)
        ):
            existing.append(pattern)
            consumer["usage_patterns"] = existing
        consumer["common_predecessors"] = list(dict.fromkeys([
            *list(consumer.get("common_predecessors") or []), *predecessors,
        ]))

        consumer_module = str(consumer.get("module") or "").casefold()
        consumer_name = str(consumer.get("name") or "")
        semantic_tokens = {
            token for token in _normalize(consumer_name).split("_")
            if token not in {"create", "build", "make", "from", "mapping", "map", "run", "execute"}
        }
        for handler in handler_calls:
            if not predecessor_names.intersection(handler["calls"]):
                continue
            direct_target_call = consumer_name in handler["calls"]
            handler_tokens = set(_normalize(handler["short_handler"]).split("_"))
            if not direct_target_call and not semantic_tokens.intersection(handler_tokens):
                continue
            if consumer_module and not any(
                imported == consumer_module or imported.startswith(consumer_module + ".")
                for imported in handler["imported_modules"]
            ):
                continue
            contexts = consumer.setdefault("project_contexts", [])
            context = {
                "kind": "ui_workflow_entrypoint",
                "file": handler["file"],
                "handler": handler["handler"],
                "signals": handler["callbacks"],
                "confidence": "high" if direct_target_call else "medium",
                "reason": (
                    "UI handler directly calls the consumer."
                    if direct_target_call
                    else "UI handler invokes an observed prerequisite, shares the consumer domain, and imports its module."
                ),
            }
            if context not in contexts:
                contexts.append(context)

    for symbol in rows:
        if symbol.get("call_sites"):
            unique = {
                (row.get("file"), row.get("line"), row.get("owner"), row.get("kind")): row
                for row in symbol["call_sites"] if isinstance(row, dict)
            }
            symbol["call_sites"] = sorted(unique.values(), key=lambda row: (str(row.get("file")), int(row.get("line") or 0)))
    return rows


def infer_project_usage_context(
    steps: list[dict[str, Any]],
    project_roots: list[str] | tuple[str, ...],
    *,
    max_files: int = 1500,
    time_budget_seconds: float = 2.0,
) -> dict[str, Any]:
    """Infer proven links and unambiguous argument context from real usage."""

    if not steps:
        return {"links": [], "values": [], "scanned_files": 0}
    aliases = [_step_aliases(step) for step in steps]
    searchable = {name for values in aliases for name in values if "." not in name}
    started = time.monotonic()
    scanned = 0
    found_links: list[dict[str, Any]] = []
    found_values: list[dict[str, Any]] = []
    for root_text in project_roots:
        root = Path(root_text)
        if not root.is_dir():
            continue
        for path in root.rglob("*.py"):
            if scanned >= max_files or time.monotonic() - started >= time_budget_seconds:
                break
            if any(part in _SKIP_DIRS for part in path.parts):
                continue
            scanned += 1
            try:
                source = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            # A plain substring check is a necessary condition for the
            # boundary/call regex and avoids scanning large files once for
            # every absent callable alias.
            present = [
                name for name in searchable
                if name in source and re.search(rf"\b{re.escape(name)}\s*\(", source)
            ]
            if not present:
                continue
            try:
                tree = ast.parse(source, filename=str(path))
            except SyntaxError:
                continue
            if len(present) >= 2:
                found_links.extend(_links_from_tree(tree, steps, aliases, path))
            found_values.extend(_usage_values_from_tree(tree, steps, aliases, path))

    by_target: dict[tuple[int, str], dict[str, Any]] = {}
    for link in found_links:
        key = (int(link["to_step"]), str(link["to_input"]))
        current = by_target.get(key)
        if current is None or int(link["from_step"]) > int(current["from_step"]):
            link["evidence_count"] = 1
            by_target[key] = link
        elif int(link["from_step"]) == int(current["from_step"]) and link["from_output"] == current["from_output"]:
            current["evidence_count"] = int(current.get("evidence_count") or 1) + 1
    return {
        "links": sorted(by_target.values(), key=lambda row: (row["to_step"], row["to_input"])),
        "values": _consensus_usage_values(found_values),
        "scanned_files": scanned,
    }


def infer_project_usage_links(
    steps: list[dict[str, Any]],
    project_roots: list[str] | tuple[str, ...],
    *,
    max_files: int = 1500,
    time_budget_seconds: float = 2.0,
) -> list[dict[str, Any]]:
    """Return links proven by data flow at real call sites in project Python."""

    if len(steps) < 2:
        return []
    return list(infer_project_usage_context(
        steps,
        project_roots,
        max_files=max_files,
        time_budget_seconds=time_budget_seconds,
    )["links"])


__all__ = [
    "enrich_symbols_with_project_usage",
    "infer_project_usage_context",
    "infer_project_usage_links",
]
