"""Resolve structured edits against exact file paths, symbols, and text anchors."""
from __future__ import annotations

import ast
import json
import os
import re
import textwrap
from pathlib import Path
from typing import Any

from tech_connector.services.project_edit.models import ProjectEditLeafWorkUnits
from tech_connector.services.project_edit.validation.presentation import _sanitize_python_candidate_text


def build_project_edit_multi_file_candidate(
    generated_files: list[tuple[str, str, str]],
) -> str:
    """Compose validated full-file worker outputs into one structured candidate."""

    changes = [
        {
            "action": "modify" if original else "create",
            "path": path,
            "target_symbol": "",
            "original_content": original,
            "new_content": generated,
        }
        for path, original, generated in generated_files
    ]
    return json.dumps(
        {
            "changes": changes,
            "report": {
                "changed": [Path(path).name for path, _original, _generated in generated_files],
                "reused": [],
                "verification": ["parse", "compile", "cross-file imports", "focused unittest"],
                "remaining_gaps": [],
                "requirement_coverage": [],
            },
            "blocked_reason": "",
        },
        ensure_ascii=True,
    )


def build_project_edit_leaf_candidate(
    work_units: ProjectEditLeafWorkUnits,
    *,
    helper_source: str,
    integration_source: str,
    test_source: str,
) -> str:
    """Compose validated leaf sources into one typed, preview-only candidate."""

    changes = [
        {
            "action": "insert_before_symbol",
            "path": work_units.target_path,
            "target_symbol": work_units.integration_symbol,
            "original_content": "",
            "new_content": helper_source,
        },
        {
            "action": "replace_symbol",
            "path": work_units.target_path,
            "target_symbol": work_units.integration_symbol,
            "original_content": "",
            "new_content": integration_source,
        },
        {
            "action": "ensure_import",
            "path": work_units.test_path,
            "target_symbol": work_units.owner_module,
            "original_content": "",
            "new_content": work_units.helper_name,
        },
        {
            "action": "insert_after_symbol",
            "path": work_units.test_path,
            "target_symbol": work_units.test_anchor_symbol,
            "original_content": "",
            "new_content": test_source,
        },
    ]
    return json.dumps(
        {
            "changes": changes,
            "report": {
                "changed": [work_units.helper_name, work_units.integration_symbol],
                "reused": [work_units.test_anchor_symbol],
                "verification": ["parse", "compile", "focused unittest"],
                "remaining_gaps": [],
                "requirement_coverage": [],
            },
            "blocked_reason": "",
        },
        ensure_ascii=True,
    )


def project_edit_preview_error_score(errors: list[str]) -> int:
    """Rank candidate failures so a nearly complete patch beats malformed output."""

    score = 0
    for error in errors:
        lowered = str(error or "").lower()
        if any(marker in lowered for marker in ("json did not parse", "syntax validation failed", "did not parse")):
            score += 100
        elif any(marker in lowered for marker in ("requested public symbols", "cannot import its requested")):
            score += 70
        elif any(marker in lowered for marker in ("symbol was not found", "cannot resolve", "missing file")):
            score += 50
        elif any(marker in lowered for marker in ("docstring", "focused test file")):
            score += 5
        elif "import" in lowered:
            score += 20
        else:
            score += 30
    return score


def _edit_python_symbol_source(
    source: str,
    *,
    target_symbol: str,
    replacement: str,
    filename: str,
    operation: str,
) -> tuple[bool, str, str]:
    """Edit a top-level or ``Class.method`` symbol using AST-owned boundaries."""

    if not replacement.strip():
        return False, source, f"Replacement source is empty for symbol {target_symbol}: {filename}"
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as exc:
        return False, source, f"Cannot resolve {target_symbol}; existing Python did not parse: {exc}"

    parts = target_symbol.split(".")
    if not all(part.isidentifier() for part in parts):
        return False, source, f"Unsupported target symbol path: {target_symbol}"
    body = tree.body
    for depth, part in enumerate(parts):
        matches = [child for child in body if getattr(child, "name", None) == part]
        if not matches and len(parts) == 1:
            matches = [child for parent in tree.body if isinstance(parent, ast.ClassDef)
                       for child in parent.body if getattr(child, "name", None) == part]
        if len(matches) > 1:
            return False, source, f"Ambiguous Python symbol: {target_symbol} in {filename}"
        if not matches:
            return False, source, f"Indexed Python symbol was not found: {target_symbol} in {filename}"
        node = matches[0]
        if depth + 1 < len(parts) and not isinstance(node, ast.ClassDef):
            return False, source, f"Invalid class owner for {target_symbol} in {filename}"
        body = node.body

    decorators = list(getattr(node, "decorator_list", []) or [])
    start_line = min([int(getattr(item, "lineno", node.lineno)) for item in decorators] + [int(node.lineno)])
    end_line = int(getattr(node, "end_lineno", 0) or 0)
    if end_line < start_line:
        return False, source, f"Python symbol has invalid source bounds: {target_symbol} in {filename}"
    lines = source.splitlines(keepends=True)
    start_offset = sum(len(line) for line in lines[: start_line - 1])
    end_offset = sum(len(line) for line in lines[:end_line])
    indent = " " * int(getattr(node, "col_offset", 0) or 0)
    replacement_text = textwrap.dedent(replacement).strip("\r\n")
    if indent:
        replacement_text = textwrap.indent(replacement_text, indent)
    replacement_text += "\n"
    if operation == "replace_symbol":
        return True, source[:start_offset] + replacement_text + source[end_offset:], ""
    separator = "\n" if indent else "\n\n"
    if operation == "insert_before_symbol":
        return True, source[:start_offset] + replacement_text.rstrip() + separator + source[start_offset:], ""
    if operation == "insert_after_symbol":
        return True, source[:end_offset] + separator + replacement_text.lstrip("\r\n") + source[end_offset:], ""
    return False, source, f"Unsupported Python symbol operation: {operation}"


_FORBIDDEN_EDIT_ROOT_MARKERS = tuple(
    marker.strip().lower()
    for marker in re.split(r"[;,]", os.getenv("TECH_CONNECTOR_FORBIDDEN_EDIT_PATH_MARKERS", "time_fighters 5.8"))
    if marker.strip()
)


def _is_forbidden_edit_path(path_text: str) -> bool:
    """Return true when a candidate edit path should never be written by design."""
    normalized = str(path_text or "").replace("\\", "/").lower()
    if not normalized:
        return False
    return any(marker in normalized for marker in _FORBIDDEN_EDIT_ROOT_MARKERS)


def _edit_error_for_forbidden_path(path_text: str) -> str:
    return (
        "Attempted edit target is inside a forbidden project root: "
        f"{path_text}. Set TECH_CONNECTOR_FORBIDDEN_EDIT_PATH_MARKERS to include/remove scope."
    )


def _parse_structured_project_changes(
    model_response: str,
    *,
    project_root: str | None,
    allowed_external_paths: set[str] | None = None,
) -> tuple[list[dict[str, Any]], list[str], bool]:
    """Parse the typed JSON change payload used by staged local coders."""

    text = str(model_response or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    if not text.startswith("{"):
        return [], [], False
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        return [], [f"Structured change JSON did not parse: {exc.msg} at line {exc.lineno}."], True
    if not isinstance(payload, dict):
        return [], ["Structured change payload must be a JSON object."], True

    raw_changes = payload.get("changes")
    if not isinstance(raw_changes, list):
        return [], ["Structured change payload is missing a changes list."], True
    errors: list[str] = []
    parsed: list[dict[str, Any]] = []
    root = Path(project_root).resolve() if project_root else None
    allowed_external = {
        str(Path(path).resolve()).casefold()
        for path in (allowed_external_paths or set())
    }
    for index, item in enumerate(raw_changes, start=1):
        if not isinstance(item, dict):
            errors.append(f"Structured change {index} must be an object.")
            continue
        action = str(item.get("action") or "").strip().lower()
        raw_path = str(item.get("path") or "").strip()
        if action not in {
            "create",
            "modify",
            "replace_symbol",
            "insert_before_symbol",
            "insert_after_symbol",
            "replace_text",
            "insert_before_text",
            "insert_after_text",
            "ensure_import",
        }:
            errors.append(f"Structured change {index} has unsupported action: {action or '(missing)' }.")
            continue
        if not raw_path:
            errors.append(f"Structured change {index} is missing a path.")
            continue
        if _is_forbidden_edit_path(raw_path):
            errors.append(_edit_error_for_forbidden_path(raw_path))
            continue
        path = Path(raw_path)
        if not path.is_absolute() and root is not None:
            path = root / path
        try:
            resolved_path = path.resolve()
        except OSError:
            resolved_path = path
        if path.is_symlink():
            errors.append(f"Structured change path is linked: {raw_path}")
            continue
        if root is not None:
            try:
                resolved_path.relative_to(root)
            except ValueError:
                if str(resolved_path).casefold() not in allowed_external:
                    errors.append(
                        "Structured change path is outside the project root: "
                        f"{resolved_path}"
                    )
                    continue
        new_content = item.get("new_content")
        if not isinstance(new_content, str):
            errors.append(f"Structured change {index} is missing string new_content.")
            continue
        raw_target = str(item.get("target_symbol") or "")
        change = {
            "action": action,
            "path": str(resolved_path),
            "target_symbol": raw_target if action in {"replace_text", "insert_before_text", "insert_after_text"} else raw_target.strip(),
            "new_content": new_content,
        }
        if action == "modify":
            original_content = item.get("original_content")
            if not isinstance(original_content, str) or not original_content:
                errors.append(f"Structured modify change {index} is missing exact original_content.")
                continue
            change["original_content"] = original_content
        parsed.append(change)

    blocked_reason = str(payload.get("blocked_reason") or "").strip()
    if blocked_reason:
        errors.append(f"Coder reported a blocker: {blocked_reason}")
    report = payload.get("report") or {}
    if isinstance(report, dict) and report.get("remaining_gaps"):
        errors.append(f"Coder reported unresolved gaps: {report['remaining_gaps']}")
    if errors:
        return [], errors, True
    return parsed, errors, True


def _is_self_import(
    target_path: Path,
    module: str,
    level: int,
    *,
    project_root: str | None,
) -> bool:
    if level or not module:
        return False
    try:
        root = Path(project_root).resolve() if project_root else target_path.parent.resolve()
        relative = target_path.resolve().relative_to(root).with_suffix("")
    except (OSError, ValueError):
        return False
    current_module = ".".join(relative.parts)
    return module == current_module


def _ensure_python_from_import(
    source: str,
    *,
    module: str,
    symbol: str,
    filename: str,
) -> tuple[bool, str, str]:
    """Insert one validated from-import without rewriting existing imports."""

    if not re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", module):
        return False, source, f"Invalid import module for {filename}: {module or '(missing)'}"
    if not symbol.isidentifier():
        return False, source, f"Invalid imported symbol for {filename}: {symbol or '(missing)'}"
    if _is_self_import(Path(filename), module, 0, project_root=None):
        return True, source, ""
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as exc:
        return False, source, f"Cannot ensure import; existing Python did not parse: {exc}"

    matching_imports = [
        node for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == module
    ]
    if any(alias.name == symbol for node in matching_imports for alias in node.names):
        return True, source, ""

    anchors: list[ast.AST] = [
        node for node in tree.body if isinstance(node, (ast.Import, ast.ImportFrom))
    ]
    if matching_imports:
        anchor = matching_imports[-1]
    elif anchors:
        anchor = anchors[-1]
    elif tree.body and isinstance(tree.body[0], ast.Expr) and isinstance(tree.body[0].value, ast.Constant) and isinstance(tree.body[0].value.value, str):
        anchor = tree.body[0]
    else:
        anchor = None

    lines = source.splitlines(keepends=True)
    offset = sum(len(line) for line in lines[: int(getattr(anchor, "end_lineno", 0) or 0)]) if anchor else 0
    prefix = source[:offset]
    suffix = source[offset:]
    if prefix and not prefix.endswith(("\n", "\r")):
        prefix += "\n"
    statement = f"from {module} import {symbol}\n"
    if anchor and not isinstance(anchor, (ast.Import, ast.ImportFrom)):
        statement = "\n" + statement
    if suffix and not suffix.startswith(("\n", "\r")) and not statement.endswith(("\n", "\r")):
        statement += "\n"
    return True, prefix + statement + suffix, ""


def _ensure_python_plain_import(
    source: str,
    *,
    module: str,
    filename: str,
) -> tuple[bool, str, str]:
    """Insert one validated plain module import, without duplicating it."""

    if not re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", module):
        return False, source, f"Invalid import module for {filename}: {module or '(missing)'}"
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as exc:
        return False, source, f"Cannot ensure import; existing Python did not parse: {exc}"
    if any(
        isinstance(node, ast.Import)
        and any(alias.name == module and alias.asname is None for alias in node.names)
        for node in tree.body
    ):
        return True, source, ""
    anchors: list[ast.AST] = [
        node for node in tree.body if isinstance(node, (ast.Import, ast.ImportFrom))
    ]
    if anchors:
        anchor = anchors[-1]
    elif (
        tree.body and isinstance(tree.body[0], ast.Expr)
        and isinstance(tree.body[0].value, ast.Constant)
        and isinstance(tree.body[0].value.value, str)
    ):
        anchor = tree.body[0]
    else:
        anchor = None
    lines = source.splitlines(keepends=True)
    offset = sum(len(line) for line in lines[: int(getattr(anchor, "end_lineno", 0) or 0)]) if anchor else 0
    prefix = source[:offset]
    suffix = source[offset:]
    if prefix and not prefix.endswith(("\n", "\r")):
        prefix += "\n"
    statement = f"import {module}\n"
    if anchor and not isinstance(anchor, (ast.Import, ast.ImportFrom)):
        statement = "\n" + statement
    return True, prefix + statement + suffix, ""


def _resolve_model_changes(
    model_response: str,
    *,
    project_root: str | None = None,
    allowed_external_paths: set[str] | None = None,
    implementation_plan: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    from tech_connector.knowledge.search import parse_multi_file_changes, replace_content_resilient

    root = Path(project_root).resolve() if project_root else None

    external = {Path(p).resolve() for p in allowed_external_paths or ()}
    changes, errors, structured = _parse_structured_project_changes(
        model_response,
        project_root=project_root,
        allowed_external_paths=allowed_external_paths,
    )
    if not structured:
        changes = parse_multi_file_changes(model_response or "", project_root or "")
    if not errors and implementation_plan and "files" in implementation_plan:
        from tech_connector.services.project_edit_truth_service import manifest_scope_errors

        def resolve(value):
            path = Path(value)
            if not path.is_absolute() and root is None:
                raise ValueError("Relative path without a trusted project root")
            return (root / path if root else path).resolve()

        try:
            errors.extend(manifest_scope_errors(
                implementation_plan, (resolve(row["path"]) for row in changes), resolve,
            ))
        except (ValueError, TypeError, KeyError, AttributeError, OSError, RuntimeError) as exc:
            errors.append(f"Invalid implementation plan: {exc}")
    if errors:
        return [], errors
    states: dict[str, dict[str, Any]] = {}
    for change in changes:
        action = str(change.get("action") or "")
        path = str(change.get("path") or "").strip()
        if not path:
            errors.append("Change is missing a path.")
            continue
        if _is_forbidden_edit_path(path):
            errors.append(_edit_error_for_forbidden_path(path))
            continue
        if not action:
            action = "modify"
        p = Path(path).resolve()
        if root and not p.is_relative_to(root) and p not in external:
            errors.append(f"Change path is outside the project root: {path}")
            continue
        path = str(p)
        if action == "create":
            if p.exists() or path in states:
                errors.append(f"Create target already exists: {path}")
                continue
            states[path] = {
                "action": "create",
                "path": path,
                "before": "",
                "after": _sanitize_python_candidate_text(change.get("new_content")),
            }
            continue
        if not p.is_file() and path not in states:
            errors.append(f"Cannot modify missing file: {path}. Use create or provide the exact existing path.")
            continue
        state = states.get(path)
        if state is None:
            before = p.read_text(encoding="utf-8", errors="replace")
            state = {"action": "modify", "path": path, "before": before, "after": before}
            states[path] = state
        current = str(state.get("after") or "")
        if action == "ensure_import":
            if p.suffix.lower() != ".py":
                errors.append(f"Cannot ensure a Python import in a non-Python file: {path}")
                continue
            module = str(change.get("target_symbol") or "").strip()
            symbol = str(change.get("new_content") or "").strip()
            plain_import = re.fullmatch(
                r"import\s+([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)", symbol,
            )
            if plain_import and (not module or module == plain_import.group(1)):
                matched, after, error = _ensure_python_plain_import(
                    current, module=plain_import.group(1), filename=str(p),
                )
            else:
                matched, after, error = _ensure_python_from_import(
                    current, module=module, symbol=symbol, filename=str(p),
                )
            if not matched:
                errors.append(error or f"Could not ensure import {module}.{symbol}: {path}")
                continue
            state["after"] = after
            continue
        if action in {"replace_text", "insert_before_text", "insert_after_text"}:
            anchor = str(change.get("target_symbol") or "")
            if not anchor:
                errors.append(f"{action} change is missing exact text anchor: {path}")
                continue
            occurrences = current.count(anchor)
            if occurrences != 1:
                errors.append(
                    f"{action} requires one exact anchor occurrence, found {occurrences}: {path}"
                )
                continue
            # Exact-text operations are language-neutral. Preserve leading and
            # trailing newlines because they are part of the requested splice;
            # Python snippet normalization would collapse C++/shader spacing.
            replacement = str(change.get("new_content") or "")
            if action == "insert_before_text":
                replacement = replacement + anchor
            elif action == "insert_after_text":
                replacement = anchor + replacement
            state["after"] = current.replace(anchor, replacement, 1)
            continue
        if action in {"replace_symbol", "insert_before_symbol", "insert_after_symbol"}:
            if p.suffix.lower() != ".py":
                errors.append(f"Cannot edit a Python symbol in a non-Python file: {path}")
                continue
            target_symbol = str(change.get("target_symbol") or "").strip()
            if not target_symbol:
                errors.append(f"{action} change is missing target_symbol: {path}")
                continue
            matched, after, error = _edit_python_symbol_source(
                current,
                target_symbol=target_symbol,
                replacement=_sanitize_python_candidate_text(change.get("new_content")),
                filename=str(p),
                operation=action,
            )
            if not matched:
                errors.append(error or f"Could not resolve symbol {target_symbol}: {path}")
                continue
            state["after"] = after
            continue
        if action != "modify":
            errors.append(f"Unsupported change action for {path}: {action}")
            continue
        matched, after = replace_content_resilient(
            current,
            str(change.get("original_content") or ""),
            _sanitize_python_candidate_text(change.get("new_content")),
        )
        if not matched:
            errors.append(f"Original block did not match: {path}")
            continue
        state["after"] = after
    return list(states.values()), errors
