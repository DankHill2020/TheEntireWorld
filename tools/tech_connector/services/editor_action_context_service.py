"""Request-time editor bindings shared by prompts and toolbar code actions."""

from __future__ import annotations

import ast
from collections import OrderedDict
import hashlib
from pathlib import Path
from threading import RLock
from typing import Any


_PYTHON_SYMBOL_CACHE_LIMIT = 32
_python_symbol_cache: OrderedDict[
    tuple[str, str],
    tuple[tuple[tuple[int, int, str, str], ...], tuple[str, ...]],
] = OrderedDict()
_python_symbol_cache_lock = RLock()


def active_editor(window: Any) -> Any | None:
    """Return the editor associated with the active file, not a stale UI alias."""

    path = str(getattr(window, "current_file_path", "") or "")
    editors = getattr(window, "open_editors", {}) or {}
    editor = editors.get(path)
    if editor is not None:
        return editor
    fallback = getattr(window, "code_editor", None)
    fallback_path = str(getattr(fallback, "file_path", "") or "")
    if fallback is not None and (not path or not fallback_path or fallback_path == path):
        return fallback
    return None


def _fingerprint(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8", errors="replace")).hexdigest()


def _language_for_path(path: str) -> str:
    suffix = Path(path).suffix.lower()
    return {
        ".py": "python",
        ".cpp": "cpp",
        ".cc": "cpp",
        ".cxx": "cpp",
        ".c": "c",
        ".h": "cpp",
        ".hpp": "cpp",
        ".js": "javascript",
        ".ts": "typescript",
        ".json": "json",
    }.get(suffix, suffix.lstrip(".") or "text")


def _python_symbol_index(
    source: str,
    path: str,
    fingerprint: str,
) -> tuple[tuple[tuple[int, int, str, str], ...], tuple[str, ...]]:
    cache_key = (str(path or "").casefold(), fingerprint)
    with _python_symbol_cache_lock:
        cached = _python_symbol_cache.get(cache_key)
        if cached is not None:
            _python_symbol_cache.move_to_end(cache_key)
            return cached
    try:
        tree = ast.parse(source or "", filename=path or "<editor>")
    except SyntaxError:
        result = ((), ())
    else:
        spans: list[tuple[int, int, str, str]] = []
        for node in ast.walk(tree):
            if not isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            start = int(getattr(node, "lineno", 0) or 0)
            end = int(getattr(node, "end_lineno", start) or start)
            kind = "class" if isinstance(node, ast.ClassDef) else "function"
            spans.append((start, end, kind, node.name))
        imports: list[str] = []
        for node in tree.body:
            if isinstance(node, ast.Import):
                imports.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                module = str(node.module or "")
                imports.extend(
                    f"{module}.{alias.name}".strip(".")
                    for alias in node.names
                )
        result = (tuple(spans), tuple(imports[:80]))
    with _python_symbol_cache_lock:
        _python_symbol_cache[cache_key] = result
        _python_symbol_cache.move_to_end(cache_key)
        while len(_python_symbol_cache) > _PYTHON_SYMBOL_CACHE_LIMIT:
            _python_symbol_cache.popitem(last=False)
    return result


def _enclosing_python_symbols(
    source: str,
    line: int,
    path: str,
    *,
    fingerprint: str = "",
) -> dict[str, Any]:
    if Path(path).suffix.lower() != ".py" or line <= 0:
        return {}
    spans, imports = _python_symbol_index(
        source,
        path,
        fingerprint or _fingerprint(source),
    )
    matches: list[tuple[int, int, str, str]] = []
    for start, end, kind, name in spans:
        if start <= line <= end:
            matches.append((end - start, -start, kind, name))
    matches.sort(key=lambda item: (item[0], item[1]))
    current_function = ""
    current_class = ""
    for _span, _start, kind, name in matches:
        if kind == "class" and not current_class:
            current_class = name
        elif kind == "function" and not current_function:
            current_function = name
    return {
        "current_function": current_function,
        "current_class": current_class,
        "imports": list(imports),
    }


def editor_action_context_from_source(
    path: str,
    source: str,
    *,
    cursor_line: int = 0,
    cursor_column: int = 1,
    selection_start: int = 0,
    selection_end: int = 0,
    selection_start_line: int = 0,
    selection_end_line: int = 0,
    selection_text: str = "",
    modified: bool = False,
    revision: int = 0,
    max_buffer_chars: int = 24_000,
    source_fingerprint: str = "",
) -> dict[str, Any]:
    """Build the canonical editor binding without requiring a Qt editor."""

    text = str(source or "")
    selected = str(selection_text or "")
    fingerprint = str(source_fingerprint or _fingerprint(text))
    context = {
        "schema": "tech_connector.editor_action_context.v1",
        "path": str(path or ""),
        "language": _language_for_path(path),
        "buffer_fingerprint": fingerprint,
        "buffer_revision": int(revision or 0),
        "buffer_chars": len(text),
        "buffer_text": text[:max_buffer_chars],
        "buffer_truncated": len(text) > max_buffer_chars,
        "modified": bool(modified),
        "cursor_line": int(cursor_line or 0),
        "cursor_column": int(cursor_column or 0),
        "selection_start": int(selection_start or 0),
        "selection_end": int(selection_end or 0),
        "selection_start_line": int(selection_start_line or 0),
        "selection_end_line": int(selection_end_line or 0),
        "selection_text": selected[:12_000],
        "selection_truncated": len(selected) > 12_000,
        "available_actions": ["analyze", "format", "fix_issues", "debug", "comment"],
    }
    context.update(
        _enclosing_python_symbols(
            text,
            int(cursor_line or 0),
            str(path or ""),
            fingerprint=fingerprint,
        )
    )
    return context


def capture_editor_action_context(
    window: Any,
    *,
    editor: Any | None = None,
    path: str = "",
    max_buffer_chars: int = 24_000,
    include_runtime_output: bool = True,
) -> dict[str, Any]:
    """Capture a serializable immutable binding for one editor request."""

    target_editor = editor or active_editor(window)
    if target_editor is None:
        return {}
    target_path = str(path or getattr(target_editor, "file_path", "") or getattr(window, "current_file_path", "") or "")
    try:
        document = target_editor.document()
        modified = bool(document.isModified())
        revision = int(document.revision()) if hasattr(document, "revision") else 0
    except Exception:
        document = None
        modified = False
        revision = 0
    source_fingerprint = ""
    cached_source = getattr(target_editor, "_tech_connector_source_snapshot", None)
    can_cache_source = bool(document is not None and hasattr(document, "characterCount"))
    if (
        can_cache_source
        and isinstance(cached_source, tuple)
        and len(cached_source) == 4
        and cached_source[0] == target_path
        and cached_source[1] == revision
    ):
        source = str(cached_source[2])
        source_fingerprint = str(cached_source[3])
    else:
        try:
            source = str(target_editor.toPlainText() or "")
        except Exception:
            return {}
        source_fingerprint = _fingerprint(source)
        if can_cache_source:
            try:
                target_editor._tech_connector_source_snapshot = (
                    target_path,
                    revision,
                    source,
                    source_fingerprint,
                )
            except Exception:
                pass
    try:
        cursor = target_editor.textCursor()
        selection_start = int(cursor.selectionStart())
        selection_end = int(cursor.selectionEnd())
        cursor_line = int(cursor.blockNumber()) + 1
        cursor_column = int(cursor.positionInBlock()) + 1
        selection_text = str(cursor.selectedText() or "").replace("\u2029", "\n")
    except Exception:
        selection_start = selection_end = 0
        cursor_line = cursor_column = 0
        selection_text = ""
    try:
        start_block = target_editor.document().findBlock(selection_start)
        end_block = target_editor.document().findBlock(selection_end)
        selection_start_line = int(start_block.blockNumber()) + 1
        selection_end_line = int(end_block.blockNumber()) + 1
    except Exception:
        selection_start_line = selection_end_line = 0
    context = editor_action_context_from_source(
        target_path,
        source,
        cursor_line=cursor_line,
        cursor_column=cursor_column,
        selection_start=selection_start,
        selection_end=selection_end,
        selection_start_line=selection_start_line,
        selection_end_line=selection_end_line,
        selection_text=selection_text,
        modified=modified,
        revision=revision,
        max_buffer_chars=max_buffer_chars,
        source_fingerprint=source_fingerprint,
    )
    if not include_runtime_output:
        return context
    for name in ("engine_console_output", "backend_log_output"):
        output = getattr(window, name, None)
        if output is None or not hasattr(output, "toPlainText"):
            continue
        try:
            value = str(output.toPlainText() or "")
        except Exception:
            continue
        if value.strip():
            context["runtime_output"] = value[-8_000:]
            context["runtime_output_truncated"] = len(value) > 8_000
            break
    return context


def capture_editor_context_label(window: Any) -> dict[str, Any]:
    """Capture only cheap facts suitable for cursor/tab UI updates.

    Full editor action capture intentionally hashes and parses the complete
    buffer.  A context label must never do that work on the Qt event thread.
    """

    target_editor = active_editor(window)
    if target_editor is None:
        return {}
    target_path = str(
        getattr(target_editor, "file_path", "")
        or getattr(window, "current_file_path", "")
        or ""
    )
    try:
        cursor = target_editor.textCursor()
        selected = str(cursor.selectedText() or "").replace("\u2029", "\n")
        cursor_line = int(cursor.blockNumber()) + 1
        cursor_column = int(cursor.positionInBlock()) + 1
    except Exception:
        selected = ""
        cursor_line = 0
        cursor_column = 0
    current_function = ""
    current_class = ""
    cached = getattr(target_editor, "_tech_connector_structure_cache", None)
    if isinstance(cached, tuple) and len(cached) == 2:
        for entry in list(cached[1] or ()):
            try:
                start = int(getattr(entry, "line", 0) or 0)
                end = int(getattr(entry, "end_line", start) or start)
                if not (start <= cursor_line <= end):
                    continue
                kind = str(getattr(entry, "kind", "") or "")
                name = str(getattr(entry, "name", "") or "")
                if kind == "class":
                    current_class = name
                elif kind in {"function", "async function"}:
                    current_function = name
            except Exception:
                continue
    return {
        "schema": "tech_connector.editor_context_label.v1",
        "path": target_path,
        "language": _language_for_path(target_path),
        "cursor_line": cursor_line,
        "cursor_column": cursor_column,
        "selection_text": selected[:12_000],
        "selection_truncated": len(selected) > 12_000,
        "current_function": current_function,
        "current_class": current_class,
    }


def resolve_bound_editor(
    window: Any,
    context: dict[str, Any] | None,
    *,
    require_unchanged: bool = True,
) -> tuple[Any | None, str]:
    """Resolve a captured target and reject closed or stale buffers."""

    binding = dict(context or {})
    path = str(binding.get("path") or "")
    editor = (getattr(window, "open_editors", {}) or {}).get(path)
    if editor is None:
        fallback = getattr(window, "code_editor", None)
        if fallback is not None and str(getattr(fallback, "file_path", "") or "") == path:
            editor = fallback
    if editor is None:
        return None, f"The original editor target is no longer open: {path or 'unknown file'}"
    if require_unchanged:
        try:
            current = str(editor.toPlainText() or "")
        except Exception:
            return None, "The original editor buffer is no longer readable."
        expected = str(binding.get("buffer_fingerprint") or "")
        if expected and _fingerprint(current) != expected:
            return None, f"The original editor buffer changed after the request was submitted: {path}"
    return editor, ""


__all__ = [
    "active_editor",
    "capture_editor_action_context",
    "editor_action_context_from_source",
    "resolve_bound_editor",
]
