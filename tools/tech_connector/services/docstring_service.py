"""Deterministic Python docstring insertion utilities."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Iterable


@dataclass
class AddedDocstring:
    """Record a generated docstring insertion."""

    name: str
    line: int
    params: list[str] = field(default_factory=list)
    has_return: bool = False
    updated_existing: bool = False


@dataclass
class DocstringResult:
    """Result of adding missing docstrings to Python source."""

    source: str
    changed: bool
    added: list[AddedDocstring] = field(default_factory=list)
    updated_existing: list[str] = field(default_factory=list)
    skipped_out_of_scope: list[str] = field(default_factory=list)
    error: str = ""


VERB_PREFIXES = {
    "add": "Adds",
    "apply": "Applies",
    "build": "Builds",
    "calculate": "Calculates",
    "check": "Checks",
    "clean": "Cleans",
    "collect": "Collects",
    "connect": "Connects",
    "convert": "Converts",
    "create": "Creates",
    "delete": "Deletes",
    "detect": "Detects",
    "execute": "Executes",
    "export": "Exports",
    "find": "Finds",
    "format": "Formats",
    "generate": "Generates",
    "get": "Gets",
    "handle": "Handles",
    "import": "Imports",
    "initialize": "Initializes",
    "load": "Loads",
    "make": "Makes",
    "normalize": "Normalizes",
    "open": "Opens",
    "parse": "Parses",
    "populate": "Populates",
    "prepare": "Prepares",
    "refresh": "Refreshes",
    "remove": "Removes",
    "render": "Renders",
    "resolve": "Resolves",
    "run": "Runs",
    "save": "Saves",
    "set": "Sets",
    "show": "Shows",
    "sync": "Syncs",
    "toggle": "Toggles",
    "update": "Updates",
    "validate": "Validates",
    "write": "Writes",
}


def looks_like_docstring_request(text: str) -> bool:
    """Return whether a chat prompt asks to add missing docstrings."""
    lower = (text or "").lower()
    return bool(
        re.search(r"\b(add|create|generate|insert|write)\b", lower)
        and re.search(r"\b(docstring|docstrings|function docs|function documentation)\b", lower)
    )


def add_missing_docstrings_to_file(
    path: str | Path,
    *,
    selection_start_line: int | None = None,
    selection_end_line: int | None = None,
) -> DocstringResult:
    """Read a Python file and return updated source with missing function docs."""
    source = Path(path).read_text(encoding="utf-8")
    return add_missing_docstrings(
        source,
        selection_start_line=selection_start_line,
        selection_end_line=selection_end_line,
    )


def add_missing_docstrings(
    source: str,
    *,
    selection_start_line: int | None = None,
    selection_end_line: int | None = None,
) -> DocstringResult:
    """Add missing docstrings and repair missing parameter docs."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return DocstringResult(source=source, changed=False, error=f"Python syntax error: {exc}")

    newline = "\r\n" if "\r\n" in source else "\n"
    lines = source.splitlines()
    edits: list[tuple[int, int, list[str], AddedDocstring]] = []
    result = DocstringResult(source=source, changed=False)

    for node in _iter_functions(tree):
        if not _in_selection(node, selection_start_line, selection_end_line):
            result.skipped_out_of_scope.append(node.name)
            continue
        if not node.body:
            continue
        body_line_index = max(0, node.body[0].lineno - 1)
        body_indent = _line_indent(lines[body_line_index]) if body_line_index < len(lines) else _node_indent(lines, node) + "    "
        params = _function_param_names(node)
        has_return = _has_return_value(node)
        existing_doc = _existing_docstring_node(node)
        if existing_doc is None:
            doc_lines = _build_docstring_lines(node, params, has_return, body_indent)
            record = AddedDocstring(
                name=node.name,
                line=node.lineno,
                params=params,
                has_return=has_return,
            )
            edits.append((body_line_index, body_line_index, doc_lines, record))
            continue

        replacement = _repair_existing_docstring_lines(lines, existing_doc, node, params, has_return)
        if replacement is None:
            continue
        record = AddedDocstring(
            name=node.name,
            line=node.lineno,
            params=params,
            has_return=has_return,
            updated_existing=True,
        )
        edits.append((existing_doc.lineno - 1, existing_doc.end_lineno or existing_doc.lineno, replacement, record))
        result.updated_existing.append(node.name)

    if not edits:
        return result

    for start, end, doc_lines, record in sorted(edits, key=lambda item: item[0], reverse=True):
        lines[start:end] = doc_lines
        result.added.append(record)

    result.added.sort(key=lambda item: item.line)
    result.source = newline.join(lines)
    if source.endswith(("\n", "\r\n")):
        result.source += newline
    result.changed = result.source != source
    return result


def _iter_functions(tree: ast.AST) -> Iterable[ast.FunctionDef | ast.AsyncFunctionDef]:
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node


def _in_selection(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    selection_start_line: int | None,
    selection_end_line: int | None,
) -> bool:
    if not selection_start_line or not selection_end_line:
        return True
    start = min(selection_start_line, selection_end_line)
    end = max(selection_start_line, selection_end_line)
    node_end = getattr(node, "end_lineno", node.lineno)
    return node.lineno <= end and node_end >= start


def _line_indent(line: str) -> str:
    match = re.match(r"\s*", line or "")
    return match.group(0) if match else ""


def _node_indent(lines: list[str], node: ast.AST) -> str:
    index = max(0, getattr(node, "lineno", 1) - 1)
    if index < len(lines):
        return _line_indent(lines[index])
    return ""


def _function_param_names(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    args = node.args
    names: list[str] = []
    for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs]:
        if arg.arg not in {"self", "cls"}:
            names.append(arg.arg)
    if args.vararg and args.vararg.arg not in {"self", "cls"}:
        names.append(args.vararg.arg)
    if args.kwarg and args.kwarg.arg not in {"self", "cls"}:
        names.append(args.kwarg.arg)
    return names


def _has_return_value(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    class ReturnVisitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.found = False

        def visit_FunctionDef(self, child: ast.FunctionDef) -> None:
            if child is node:
                self.generic_visit(child)

        def visit_AsyncFunctionDef(self, child: ast.AsyncFunctionDef) -> None:
            if child is node:
                self.generic_visit(child)

        def visit_Lambda(self, child: ast.Lambda) -> None:
            return

        def visit_Return(self, child: ast.Return) -> None:
            if child.value is not None:
                self.found = True

    visitor = ReturnVisitor()
    visitor.visit(node)
    return visitor.found


def _build_docstring_lines(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    params: list[str],
    has_return: bool,
    indent: str,
) -> list[str]:
    summary = _summary_for_function(node.name)
    lines = [
        f'{indent}"""{summary}',
        "",
    ]
    for param in params:
        lines.append(f"{indent}:param {param}: {_param_description_for_node(node, param)}")
    lines.append(f"{indent}:return: {_return_description(node, has_return)}")
    lines.append(f'{indent}"""')
    return lines


def _existing_docstring_node(node: ast.FunctionDef | ast.AsyncFunctionDef) -> ast.Constant | None:
    if not node.body:
        return None
    first = node.body[0]
    if not isinstance(first, ast.Expr):
        return None
    value = first.value
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        return value
    return None


def _repair_existing_docstring_lines(
    lines: list[str],
    doc_node: ast.Constant,
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    params: list[str],
    has_return: bool,
) -> list[str] | None:
    start = doc_node.lineno - 1
    end = doc_node.end_lineno or doc_node.lineno
    original = lines[start:end]
    if not original:
        return None

    original = _replace_vague_contract_lines(original, node, params, has_return)
    existing_text = "\n".join(original)
    missing_params = [param for param in params if not re.search(rf":param\s+{re.escape(param)}\s*:", existing_text)]
    missing_return = ":return:" not in existing_text
    changed_existing = original != lines[start:end]
    if not missing_params and not missing_return and not changed_existing:
        return None

    indent = _line_indent(original[-1])
    if len(original) == 1 and _line_contains_docstring_close(original[0]):
        body_text = str(doc_node.value or "").strip()
        expanded = [
            f'{indent}"""',
        ]
        if body_text:
            for line in body_text.splitlines():
                expanded.append(f"{indent}    {line.strip()}")
        expanded.extend(f"{indent}:param {param}: {_param_description_for_node(node, param)}" for param in missing_params)
        if missing_return:
            expanded.append(f"{indent}:return: {_return_description(node, has_return)}")
        expanded.append(f'{indent}"""')
        return expanded

    insert_at = len(original) - 1 if _line_contains_docstring_close(original[-1]) else len(original)
    additions = [f"{indent}:param {param}: {_param_description_for_node(node, param)}" for param in missing_params]
    if missing_return:
        additions.append(f"{indent}:return: {_return_description(node, has_return)}")
    return original[:insert_at] + additions + original[insert_at:]


def _replace_vague_contract_lines(
    lines: list[str],
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    params: list[str],
    has_return: bool,
) -> list[str]:
    """Replace placeholder contract text while preserving meaningful prose."""

    updated: list[str] = []
    for line in lines:
        param_match = re.match(r"(\s*):param\s+([A-Za-z_]\w*)\s*:\s*(.*)", line)
        if param_match and param_match.group(2) in params:
            name = param_match.group(2)
            if _is_vague_description(param_match.group(3), name=name):
                line = f"{param_match.group(1)}:param {name}: {_param_description_for_node(node, name)}"
        return_match = re.match(r"(\s*):returns?\s*:\s*(.*)", line)
        if return_match and _is_vague_description(return_match.group(2)):
            line = f"{return_match.group(1)}:return: {_return_description(node, has_return)}"
        updated.append(line)
    return updated


def _is_vague_description(text: str, *, name: str = "") -> bool:
    normalized = re.sub(r"[^a-z0-9_ ]+", "", str(text or "").casefold()).strip()
    readable = name.strip("_").replace("_", " ").casefold()
    return normalized in {
        "", "arg", "argument", "input", "name", "parameter", "path", "result",
        "return value", "value", readable,
    }


def _line_contains_docstring_close(line: str) -> bool:
    stripped = (line or "").strip()
    return stripped.endswith('"""') or stripped.endswith("'''")


def _summary_for_function(name: str) -> str:
    clean = name.strip("_")
    parts = [part for part in clean.split("_") if part]
    if not parts:
        return "Describe this function."
    first = parts[0].lower()
    remainder = " ".join(parts[1:]) if len(parts) > 1 else "the requested operation"
    verb = VERB_PREFIXES.get(first)
    if verb:
        return f"{verb} {remainder}."
    return f"{clean.replace('_', ' ').capitalize()}."


def _param_description_for_node(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    name: str,
) -> str:
    """Describe a parameter from its name, annotation, default, and source use."""

    roles = {
        "name": "Name used to identify the target object.",
        "path": "Filesystem or project path to the target resource.",
        "source": "Source value to read or transform.",
        "source_path": "Filesystem path of the source resource.",
        "destination": "Destination that receives the produced result.",
        "destination_path": "Filesystem path where the result is written.",
        "output_path": "Filesystem path where output is written.",
        "project_root": "Root directory that bounds project discovery.",
        "timeout": "Maximum time to wait before the operation is treated as failed.",
        "limit": "Maximum number of results to produce.",
        "enabled": "Whether the optional behavior is enabled.",
        "overwrite": "Whether an existing destination may be replaced.",
        "callback": "Callable invoked when the operation reports progress or completion.",
        "predicate": "Callable used to decide whether an item is accepted.",
        "mapping": "Mapping that supplies keys and their associated values.",
        "settings": "Configuration values that control the operation.",
        "context": "Context object containing state required by the operation.",
        "data": "Data payload processed by the function.",
        "value": "Value inspected or transformed by the function.",
    }
    readable = name.strip("_").replace("_", " ") or "value"
    description = roles.get(name)
    if description is None:
        if node.args.vararg and node.args.vararg.arg == name:
            description = "Additional positional values processed in order."
        elif node.args.kwarg and node.args.kwarg.arg == name:
            description = "Additional named options forwarded to the underlying operation."
        elif name.endswith(("_path", "_file", "_filename")):
            description = f"Filesystem path for the {readable.removesuffix(' path').removesuffix(' file').removesuffix(' filename')}."
        elif name.endswith(("_dir", "_directory", "_root")):
            description = f"Directory that contains or bounds the {readable.rsplit(' ', 1)[0]}."
        elif name.endswith(("_ids", "_names", "_items", "_rows", "_values")) or name in {"items", "rows", "values"}:
            description = f"Ordered {readable} processed by the function."
        elif name.startswith(("is_", "has_", "allow_", "include_", "use_")):
            description = f"Whether to {readable.replace('_', ' ')}."
        elif "map" in name or "dict" in name:
            description = f"Mapping used to resolve {readable}."
        else:
            description = f"{readable.capitalize()} consumed by the function."

    annotation, default = _parameter_contract(node, name)
    details = [description.rstrip()]
    if annotation:
        details.append(f"Expected type: ``{annotation}``.")
    if default is not None:
        details.append(f"Defaults to ``{default}``.")
    return " ".join(details)


def _parameter_contract(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    name: str,
) -> tuple[str, str | None]:
    positional = [*node.args.posonlyargs, *node.args.args]
    positional_defaults = [None] * (len(positional) - len(node.args.defaults)) + list(node.args.defaults)
    entries: list[tuple[ast.arg, ast.expr | None]] = list(zip(positional, positional_defaults))
    entries.extend(zip(node.args.kwonlyargs, node.args.kw_defaults))
    if node.args.vararg:
        entries.append((node.args.vararg, None))
    if node.args.kwarg:
        entries.append((node.args.kwarg, None))
    for argument, default in entries:
        if argument.arg != name:
            continue
        annotation = _unparse(argument.annotation) if argument.annotation is not None else ""
        return annotation, _unparse(default) if default is not None else None
    return "", None


def _return_description(node: ast.FunctionDef | ast.AsyncFunctionDef, has_return: bool) -> str:
    annotation = _unparse(node.returns) if node.returns is not None else ""
    if annotation in {"None", "NoneType"} or not has_return:
        return "None. The function completes its work through side effects."
    if node.name.startswith(("is_", "has_", "can_", "should_", "check_")):
        subject = node.name.split("_", 1)[-1].replace("_", " ")
        return f"``True`` when {subject}; otherwise ``False``."
    noun = node.name.split("_", 1)[-1].replace("_", " ") if "_" in node.name else "result"
    if annotation:
        return f"The {noun} produced by the function as ``{annotation}``."
    return f"The {noun} produced by the function."


def _unparse(node: ast.AST | None) -> str:
    if node is None:
        return ""
    try:
        return ast.unparse(node)
    except Exception:
        return type(node).__name__
