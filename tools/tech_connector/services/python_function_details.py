"""Read parameters, calls, assignments and returns from Python definitions."""

from __future__ import annotations

import ast
from pathlib import Path


def _signature_from_ast(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    def default_text(default: ast.AST) -> str:
        try:
            return ast.unparse(default)
        except Exception:
            return "..."

    names = [arg.arg for arg in [*node.args.posonlyargs, *node.args.args]]
    defaults = [None] * (len(names) - len(node.args.defaults)) + list(node.args.defaults)
    parts: list[str] = []
    for name, default in zip(names, defaults):
        if default is None:
            parts.append(name)
        else:
            parts.append(f"{name}={default_text(default)}")
    if node.args.vararg:
        parts.append("*" + node.args.vararg.arg)
    elif node.args.kwonlyargs:
        parts.append("*")
    for arg, default in zip(node.args.kwonlyargs, node.args.kw_defaults or []):
        parts.append(arg.arg if default is None else f"{arg.arg}={default_text(default)}")
    if node.args.kwarg:
        parts.append("**" + node.args.kwarg.arg)
    return f"{node.name}({', '.join(parts)})"


def _find_ast_symbol(tree: ast.AST, symbol_tail: list[str], *, exact: bool = False) -> ast.AST | None:
    if not symbol_tail:
        return None
    if not exact and len(symbol_tail) == 1:
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == symbol_tail[0]:
                return node
        return None
    current: ast.AST = tree
    for part in symbol_tail:
        body = getattr(current, "body", [])
        found = None
        for child in body:
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and child.name == part:
                found = child
                break
        if found is None:
            return None
        current = found
    return current


def _callable_signature_from_ast(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    return _signature_from_ast(node)


def _parameter_rows_from_ast(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[tuple[str, bool]]:
    args = list(node.args.posonlyargs) + list(node.args.args)
    if args and args[0].arg in {"self", "cls"}:
        args = args[1:]
    default_start = len(args) - len(node.args.defaults)
    rows = [(arg.arg, index >= default_start) for index, arg in enumerate(args)]
    rows.extend((arg.arg, default is not None) for arg, default in zip(node.args.kwonlyargs, node.args.kw_defaults))
    return rows


def _function_behavior_summary(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    summary: list[str] = []
    calls: list[str] = []
    host_effects: set[str] = set()
    raises = False
    for child in _walk_function_body_without_nested_defs(node):
        if isinstance(child, ast.Call):
            name = _call_name(child.func)
            if name and name not in calls:
                calls.append(name)
            if name.startswith("cmds.") or name.startswith("maya.cmds."):
                host_effects.add("Uses Maya cmds and can mutate/query the current Maya scene.")
        elif isinstance(child, ast.Raise):
            raises = True

    maya_scene_calls = any(
        name.startswith(("cmds.", "maya.cmds."))
        for name in calls
    )
    if maya_scene_calls and any(
        name.endswith((".get", ".objExists", ".nodeType", ".listRelatives"))
        for name in calls
    ):
        summary.append("Resolves mapped scene objects and validates that the required Maya nodes/hierarchy exist before building.")
    stage_calls = [
        name for name in calls
        if name.rsplit(".", 1)[-1].startswith(("create_", "setup_", "build_", "bake_", "save_"))
    ]
    if stage_calls:
        summary.append(
            "Runs the main build stages through "
            + ", ".join(f"`{name}`" for name in stage_calls[:12])
            + "."
        )
    other_calls = [
        name for name in calls
        if name not in stage_calls
        and not name.startswith(("cmds.", "maya.cmds."))
        and name not in {"print", "len", "zip", "all", "RuntimeError"}
    ]
    if other_calls and not stage_calls:
        summary.append("Calls project helpers including " + ", ".join(f"`{name}`" for name in other_calls[:10]) + ".")
    summary.extend(sorted(host_effects))
    if raises:
        summary.append("Raises an error when required source data or scene structure is invalid instead of silently producing a partial result.")
    if not summary:
        summary.append("The body is small or mostly declarative; inspect the implementation excerpt for exact behavior.")
    return summary[:6]


def _function_callees(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    calls: list[str] = []
    for child in _walk_function_body_without_nested_defs(node):
        if not isinstance(child, ast.Call):
            continue
        name = _call_name(child.func)
        if name and name not in calls:
            calls.append(name)
    return calls[:40]


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _call_name(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    return ""


def _target_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return _call_name(node)
    if isinstance(node, (ast.Tuple, ast.List)):
        return ", ".join(filter(None, (_target_name(item) for item in node.elts)))
    return ""


def _usage_lines(symbol: str, node: ast.FunctionDef | ast.AsyncFunctionDef, source: str, path: Path) -> list[str]:
    params = [name for name, _defaulted in _parameter_rows_from_ast(node)]
    example_args = ", ".join(f"{name}={name}" for name in params)
    lines = [f"Call it as `{symbol}({example_args})`." if example_args else f"Call it as `{symbol}()`."]
    if params:
        lines.append("Provide " + ", ".join(f"`{name}`" for name in params) + " before calling it.")
    related = _nearby_mapping_builders(source, node.name)
    if related:
        lines.append("Nearby source also defines likely prerequisite/helper functions: " + ", ".join(f"`{name}`" for name in related[:6]) + ".")
    lines.append(f"Because this comes from `{path.name}`, run it in the host/context expected by that module; inspect imports and helper calls before invoking it outside that environment.")
    return lines


def _nearby_mapping_builders(source: str, target_name: str) -> list[str]:
    try:
        tree = ast.parse(source)
    except Exception:
        return []
    names = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name == target_name:
            continue
        lowered = node.name.lower()
        if "mapping" in lowered or "map" in lowered:
            names.append(node.name)
    return names


def _return_summary(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    values: list[str] = []
    has_bare = False
    for child in _walk_function_body_without_nested_defs(node):
        if not isinstance(child, ast.Return):
            continue
        if child.value is None:
            has_bare = True
            continue
        try:
            text = ast.unparse(child.value)
        except Exception:
            text = type(child.value).__name__
        if text not in values:
            values.append(text)
    if values:
        return "Returns " + ", ".join(f"`{value}`" for value in values[:8]) + "."
    if has_bare:
        return "Contains a bare `return`; no explicit value is returned from that path."
    return "No explicit `return` value was detected, so Python returns `None` unless helper calls raise."


def _walk_function_body_without_nested_defs(node: ast.FunctionDef | ast.AsyncFunctionDef):
    stack = list(reversed(node.body))
    while stack:
        child = stack.pop()
        if child is not node and isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        yield child
        stack.extend(reversed(list(ast.iter_child_nodes(child))))
