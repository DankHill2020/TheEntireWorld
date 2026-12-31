"""Limit suggested changes to the selected project files and approved definitions."""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path
from typing import Any

from tech_connector.services.project_edit.repair.revisions import merge_changes


_MAX_CONTEXT_CHARS = 5_000


def resolve_project_path(root: Path, raw_path: str) -> Path | None:
    """Resolve a model-supplied path without allowing workspace escape."""

    if not raw_path or "\x00" in raw_path:
        return None
    path = Path(raw_path)
    try:
        resolved = (path if path.is_absolute() else root / path).resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    try:
        resolved.relative_to(root)
    except ValueError:
        return None
    return resolved


def read_requested_context(root: Path, action: dict[str, Any]) -> str | None:
    """Execute only bounded, read-only repository queries requested by the model."""

    kind = str(action.get("action") or "")
    if kind == "read_file":
        target = resolve_project_path(root, str(action.get("path") or ""))
        if target is None or not target.is_file() or target.suffix != ".py":
            return "read_file rejected: path is unavailable or outside this Python project."
        try:
            lines = target.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            return "read_file rejected: source cannot be read as UTF-8."
        try:
            requested_line = int(action.get("start_line") or 1)
        except (TypeError, ValueError):
            return "read_file rejected: start_line must be an integer."
        start = max(1, min(requested_line, len(lines) or 1))
        end = min(len(lines), start + 79)
        excerpt = "\n".join(f"{number}: {lines[number - 1]}" for number in range(start, end + 1))
        return f"{target.relative_to(root).as_posix()} lines {start}-{end}:\n{excerpt}"[:_MAX_CONTEXT_CHARS]
    if kind == "search_text":
        query = str(action.get("query") or "").strip()
        if not 2 <= len(query) <= 120 or any(char in query for char in "\r\n\x00"):
            return "search_text rejected: supply a short literal query."
        try:
            completed = subprocess.run(
                ["rg", "-n", "-F", "-m", "3", "--glob", "*.py", "--glob", "!**/benchmarks/**", "--", query, str(root)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=4,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return "search_text unavailable or timed out."
        return (completed.stdout or "No literal match found.")[:_MAX_CONTEXT_CHARS]
    return None


def extract_approved_definition(source: str, candidate: str, symbol: str) -> str:
    """Accept a whole-file reply only when everything outside the approved owner is identical."""
    try:
        prior, proposed = ast.parse(source), ast.parse(candidate)
    except (ValueError, SyntaxError, RecursionError):
        return candidate
    if len(proposed.body) <= 1 or len(prior.body) != len(proposed.body):
        return candidate
    owners = []
    for old, new in zip(prior.body, proposed.body):
        if (isinstance(old, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                and type(old) is type(new) and old.name == new.name == symbol):
            owners.append(new)
        elif ast.dump(old) != ast.dump(new):
            return candidate
    if len(owners) != 1:
        return candidate
    owner = owners[0]
    start = min([owner.lineno, *(item.lineno for item in owner.decorator_list)])
    return "".join(candidate.splitlines(keepends=True)[start - 1:owner.end_lineno]).rstrip("\r\n")


def prepare_approved_changes(
    root: Path,
    allowed: set[Path],
    raw_changes: list[Any],
    rejection_reasons: list[str] | None = None,
) -> list[dict[str, Any]] | None:
    """Repair only unambiguous schema aliases; semantic edits still need proof."""

    normalized: list[dict[str, Any]] = []
    for raw_change in raw_changes:
        if not isinstance(raw_change, dict):
            if rejection_reasons is not None:
                rejection_reasons.append("non_object_change")
            return None
        change = dict(raw_change)
        raw_path = str(change.get("path") or "")
        if not raw_path and rejection_reasons is not None:
            rejection_reasons.append("missing_path")
        target = resolve_project_path(root, raw_path)
        if target is None or target not in allowed:
            if raw_path and rejection_reasons is not None:
                rejection_reasons.append("out_of_scope_path")
            return None
        if not isinstance(change.get("new_content"), str) and isinstance(
            change.get("content"), str
        ):
            change["new_content"] = change["content"]
        content = change.get("new_content")
        if not isinstance(content, str):
            if rejection_reasons is not None:
                rejection_reasons.append("missing_source_content")
            return None
        symbol = str(change.get("target_symbol") or "").strip()
        if change.get("action") == "replace_symbol" and not symbol and target.is_file():
            # A single replacement declaration matching a top-level owner is
            # unambiguous; do not guess a symbol for new or nested callables.
            try:
                replacement = ast.parse(content).body
                existing = ast.parse(target.read_text(encoding="utf-8")).body
            except (OSError, UnicodeError, SyntaxError, ValueError):
                replacement = []
                existing = []
            declaration_types = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
            if (
                len(replacement) == 1
                and isinstance(replacement[0], declaration_types)
                and any(
                    isinstance(node, declaration_types)
                    and node.name == replacement[0].name
                    and type(node) is type(replacement[0])
                    for node in existing
                )
            ):
                symbol = replacement[0].name
                change["target_symbol"] = symbol
        prefixed_symbol = re.fullmatch(
            r"(?:function|def|class)[ _]+([A-Za-z_]\w*)", symbol,
            flags=re.IGNORECASE,
        )
        if prefixed_symbol and target.is_file():
            bare_symbol = prefixed_symbol.group(1)
            try:
                existing = target.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                existing = ""
            declaration_kind = (
                "class" if symbol.casefold().startswith(("class ", "class_")) else "def"
            )
            exact_declaration = re.search(
                rf"(?m)^\s*(?:def|class)\s+{re.escape(symbol)}\b",
                existing,
            )
            if not exact_declaration and re.search(
                rf"(?m)^\s*{declaration_kind}\s+{re.escape(bare_symbol)}\b",
                existing,
            ):
                symbol = bare_symbol
                change["target_symbol"] = bare_symbol
        if (
            change.get("action") in {None, "", "replace_text"}
            and symbol.isidentifier()
            and target.is_file()
            and re.match(rf"\s*(?:async\s+)?def\s+{re.escape(symbol)}\s*\(|\s*class\s+{re.escape(symbol)}\b", content)
        ):
            change["action"] = "replace_symbol"
        elif not change.get("action") and not target.exists() and target.name.startswith("test_"):
            change["action"] = "create"
        elif (
            change.get("action") == "create_symbol"
            and not target.exists()
            and target.name.startswith("test_")
        ):
            change["action"] = "create"
        if change.get("action") == "replace_symbol" and symbol.isidentifier() and target.is_file():
            try:
                original = target.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                return None
            change["new_content"] = extract_approved_definition(original, content, symbol)
            # A symbol replacement owns a single declaration. In particular,
            # extra siblings can shadow an unrelated function later in the file.
            # Do not strip or relocate them: either can change name resolution.
            if len(allowed) == 1 and target.suffix == ".py":
                try:
                    nodes = ast.parse(change["new_content"]).body
                except (SyntaxError, ValueError, RecursionError):
                    # Leave incomplete source to the syntax repair path.
                    nodes = None
                if nodes is not None and (
                    len(nodes) != 1
                    or not isinstance(nodes[0], (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                    or nodes[0].name != symbol
                ):
                    if rejection_reasons is not None:
                        rejection_reasons.append("replacement_outside_symbol")
                    return None
        change["path"] = target.relative_to(root).as_posix()
        normalized.append(change)
    return normalized


def merge_retry_changes(
    previous: list[dict[str, Any]], current: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return merge_changes(previous, current)


def correct_test_imports(
    changes: list[dict[str, Any]], owner_module: str,
    owner_symbols: list[str],
) -> int:
    """Point a test's unambiguous owner import at the approved module.

    Small local models sometimes import an existing owner symbol from the
    package root. This only rewrites a one-name import in an approved test
    change; it does not invent a callable or alter production source.
    """

    repaired = 0
    for change in changes:
        if not Path(str(change.get("path") or "")).name.startswith("test_"):
            continue
        source = change.get("new_content")
        if not isinstance(source, str):
            continue
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        lines = source.splitlines(keepends=True)
        replacements = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom) or len(node.names) != 1:
                continue
            if node.end_lineno != node.lineno:
                continue
            alias = node.names[0]
            if alias.name not in owner_symbols:
                continue
            if node.level == 0 and node.module == owner_module:
                continue
            original = lines[node.lineno - 1]
            indent = original[:len(original) - len(original.lstrip())]
            as_name = f" as {alias.asname}" if alias.asname else ""
            newline = "\r\n" if original.endswith("\r\n") else "\n"
            replacement = (
                f"{indent}from {owner_module} import {alias.name}{as_name}{newline}"
            )
            replacements.append((node.lineno - 1, replacement))
        for index, replacement in replacements:
            lines[index] = replacement
            repaired += 1
        if replacements:
            change["new_content"] = "".join(lines)
    return repaired


def skip_empty_revisions(
    root: Path,
    allowed: set[Path],
    raw_changes: list[Any],
    previous_changes: list[dict[str, Any]],
) -> tuple[list[Any], int]:
    """Treat source-free scoped retry placeholders as omitted edits.

    A partial repair may return only changed files; prior approved-path edits
    are carried forward and the complete candidate is revalidated. Never do
    this for an initial proposal, an entirely empty retry, or an out-of-scope
    placeholder, so schema/scope errors remain visible.
    """

    if not previous_changes:
        return raw_changes, 0
    kept: list[Any] = []
    omitted = 0
    for change in raw_changes:
        if not isinstance(change, dict):
            kept.append(change)
            continue
        content = change.get("new_content")
        if not isinstance(content, str) and isinstance(change.get("content"), str):
            content = change["content"]
        target = resolve_project_path(root, str(change.get("path") or ""))
        if content is None and target in allowed:
            omitted += 1
            continue
        kept.append(change)
    if not kept:
        return raw_changes, 0
    return kept, omitted
