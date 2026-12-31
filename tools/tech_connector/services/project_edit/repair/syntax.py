"""Prepare, parse, and apply localized syntax repairs."""
from __future__ import annotations

import ast
import json
import re
import textwrap
from dataclasses import replace
from pathlib import Path
from typing import Any

from tech_connector.services.project_edit.models import ProjectEditPromptStage
from tech_connector.services.project_edit.schemas import PROJECT_EDIT_SYNTAX_REPAIR_SCHEMA


def inspect_project_edit_structured_syntax(model_response: str) -> list[dict[str, Any]]:
    """Find independently parseable Python snippets with syntax errors in a change payload."""

    text = str(model_response or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    try:
        payload = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return []
    if not isinstance(payload, dict) or not isinstance(payload.get("changes"), list):
        return []

    failures: list[dict[str, Any]] = []
    parseable_actions = {
        "create",
        "modify",
        "replace_symbol",
        "insert_before_symbol",
        "insert_after_symbol",
    }
    for index, change in enumerate(payload["changes"]):
        if not isinstance(change, dict):
            continue
        action = str(change.get("action") or "")
        path = str(change.get("path") or "")
        source = str(change.get("new_content") or "")
        if action not in parseable_actions or not path.lower().endswith(".py") or not source.strip():
            continue
        candidate = source if action == "create" else textwrap.dedent(source)
        try:
            ast.parse(candidate, filename=path)
        except SyntaxError as exc:
            failures.append(
                {
                    "change_index": index,
                    "action": action,
                    "path": path,
                    "target_symbol": str(change.get("target_symbol") or ""),
                    "source": source,
                    "error": f"{exc.msg} at line {exc.lineno}",
                }
            )
    return failures


def build_project_edit_syntax_repair_stage(
    issue: dict[str, Any],
    *,
    attempt: int,
) -> ProjectEditPromptStage:
    """Build a bounded small-model task that repairs one generated Python snippet."""

    profile = "small" if attempt <= 1 else "standard"
    source = str(issue.get("source") or "")
    prompt = f"""Repair only the Python syntax in this generated change snippet.

Operation: {issue.get('action')}
Target: {issue.get('path')}::{issue.get('target_symbol') or '(file)'}
Parser error: {issue.get('error')}

Generated source:
```python
{source}
```

Preserve the intended behavior, names, signature, docstring, and indentation semantics.
Do not add imports, placeholders, ellipses, new behavior, Markdown, or explanation.
Return exactly one JSON object containing corrected_source.
"""
    return ProjectEditPromptStage(
        key=f"syntax_subagent_{attempt}",
        label=f"Repairing one generated syntax defect ({attempt}/2)",
        system_prompt=(
            "You are a bounded Python syntax repair worker. Fix only the supplied parser error and "
            "return source that ast.parse accepts without changing behavior."
        ),
        user_prompt=prompt,
        model_tier="local_code",
        num_ctx=5120 if profile == "small" else 6144,
        num_predict=1400 if profile == "small" else 1800,
        timeout=90 if profile == "small" else 120,
        no_progress_seconds=15,
        prefer_coder=True,
        coder_preference=profile,
        response_format=PROJECT_EDIT_SYNTAX_REPAIR_SCHEMA,
    )


def apply_project_edit_syntax_repair(
    model_response: str,
    *,
    change_index: int,
    repair_response: str,
) -> str:
    """Replace one structured change snippet with a syntax worker's corrected source."""

    try:
        payload = json.loads(str(model_response or "").strip())
        repair = json.loads(str(repair_response or "").strip())
        corrected = repair.get("corrected_source")
        changes = payload.get("changes")
        if not isinstance(corrected, str) or not isinstance(changes, list):
            return model_response
        if not 0 <= int(change_index) < len(changes) or not isinstance(changes[int(change_index)], dict):
            return model_response
        try:
            ast.parse(textwrap.dedent(corrected), filename=str(changes[int(change_index)].get("path") or "<generated>"))
        except SyntaxError:
            return model_response
        changes[int(change_index)]["new_content"] = corrected
        return json.dumps(payload, ensure_ascii=True)
    except (TypeError, ValueError, json.JSONDecodeError):
        return model_response


def _build_syntax_region_repair_stage(
    base_stage: ProjectEditPromptStage,
    *,
    source: str,
    path: str,
    failures: list[str],
    attempt: int,
) -> tuple[ProjectEditPromptStage, int, int]:
    """Build a bounded repair for only the source region containing a syntax error."""

    source_lines = source.splitlines()
    syntax_line = 1
    syntax_end_line = 1
    syntax_message = next(
        (str(failure) for failure in failures if str(failure).strip()),
        "Python syntax validation failed.",
    )
    try:
        ast.parse(source, filename=path)
    except SyntaxError as exc:
        syntax_line = max(1, int(exc.lineno or 1))
        syntax_end_line = max(
            syntax_line,
            int(getattr(exc, "end_lineno", None) or syntax_line),
        )
        syntax_message = f"{exc.msg} at line {syntax_line}"

    def line_indent(line: str) -> int:
        return len(line) - len(line.lstrip(" \t"))

    target_index = min(
        max(0, syntax_line - 1),
        max(0, len(source_lines) - 1),
    )
    compound_header = re.compile(
        r"^\s*(?:async\s+def|def|class|if|elif|else|for|while|try|except|"
        r"finally|with|match|case)\b"
    )
    enclosing_headers: list[int] = []
    current_indent = (
        line_indent(source_lines[target_index])
        if source_lines
        else 0
    )
    for index in range(target_index, -1, -1):
        line = source_lines[index]
        if not line.strip() or not compound_header.match(line):
            continue
        indent = line_indent(line)
        if not enclosing_headers or indent < current_indent:
            enclosing_headers.append(index)
            current_indent = indent
    if enclosing_headers:
        owner_index = enclosing_headers[
            min(max(0, attempt - 1), len(enclosing_headers) - 1)
        ]
        owner_indent = line_indent(source_lines[owner_index])
        end_index = max(owner_index, syntax_end_line - 1)
        for index in range(owner_index + 1, len(source_lines)):
            line = source_lines[index]
            if not line.strip():
                end_index = index
                continue
            if line_indent(line) <= owner_indent:
                break
            end_index = index
        start_line = owner_index + 1
        end_line = end_index + 1
    else:
        start_line = syntax_line
        end_line = syntax_end_line
    context_start = max(1, start_line - 4)
    context_end = min(max(1, len(source_lines)), end_line + 4)
    numbered_context = "\n".join(
        f"{line_number:>5}: {source_lines[line_number - 1]}"
        for line_number in range(context_start, context_end + 1)
    )
    metadata = dict(base_stage.metadata or {})
    metadata.update({
        "symbol": f"{Path(path).name}:{start_line}-{end_line}",
        "repair_temperature": min(0.2, max(0, attempt - 1) * 0.1),
        "disable_thinking": True,
        "syntax_region_start": start_line,
        "syntax_region_end": end_line,
    })
    stage = replace(
        base_stage,
        key="syntax_region_repair",
        label=(
            f"Repairing syntax region {Path(path).name}:"
            f"{start_line}-{end_line}"
        ),
        system_prompt=(
            "You repair one exact Python source region. Preserve indentation and "
            "behavior. Do not return the whole file, explanations, line numbers, "
            "or markdown fences. Return exactly two marker lines containing the "
            "replacement source between them:\n"
            "<<<REPLACEMENT>>>\n"
            "<replacement source>\n"
            "<<<END_REPLACEMENT>>>"
        ),
        user_prompt=(
            f"File: {path}\n"
            f"Syntax failure: {syntax_message}\n"
            f"Replace exactly lines {start_line}-{end_line}. Nearby source:\n"
            f"{numbered_context}\n\n"
            "Return only a syntactically valid replacement for the specified lines. "
            "Keep every unrelated line unchanged."
        ),
        response_format="",
        metadata=metadata,
        num_predict=min(int(base_stage.num_predict), 1200),
    )
    return stage, start_line, end_line


def _apply_syntax_region_repair(
    source: str,
    response: str,
    *,
    start_line: int,
    end_line: int,
) -> tuple[str, list[str]]:
    """Apply one explicitly bounded syntax replacement without replacing a file."""

    response_text = str(response or "").strip()
    outer_fence = re.fullmatch(
        r"```(?:python|py)?\s*\r?\n?(.*?)\r?\n?```",
        response_text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if outer_fence:
        response_text = outer_fence.group(1).strip("\r\n")
    marker_match = re.search(
        r"<<<REPLACEMENT>>>\s*\r?\n?(.*?)\r?\n?<<<END_REPLACEMENT>>>",
        response_text,
        flags=re.DOTALL,
    )
    replacement = (
        marker_match.group(1)
        if marker_match
        else response_text
    ).strip("\r\n")
    inner_fence = re.fullmatch(
        r"```(?:python|py)?\s*\r?\n?(.*?)\r?\n?```",
        replacement,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if inner_fence:
        replacement = inner_fence.group(1).strip("\r\n")
    source_lines = source.splitlines()
    if not source_lines or start_line < 1 or end_line > len(source_lines):
        return source, ["Syntax-region repair boundaries are outside the source."]
    replacement_lines = replacement.splitlines()
    replaced_line_count = end_line - start_line + 1
    if len(replacement_lines) > replaced_line_count + 12:
        return source, [
            "Syntax-region repair expanded beyond the bounded replacement region."
        ]
    candidate_lines = (
        source_lines[: start_line - 1]
        + replacement_lines
        + source_lines[end_line:]
    )
    candidate = "\n".join(candidate_lines)
    if source.endswith(("\n", "\r")):
        candidate += "\n"
    if candidate == source:
        return source, ["Syntax-region repair returned unchanged source."]
    return candidate, []
