"""Prepare an unsaved patch and render evidence for review."""
from __future__ import annotations

from pathlib import Path

from tech_connector.services.project_edit.models import ProjectEditApplyResult


def preview_project_edit_agent_response(
    model_response: str,
    *,
    project_root: str | None = None,
    request_prompt: str = "",
    allowed_external_paths: set[str] | None = None,
    behavioral_proof_deferred: bool = False,
    implementation_plan: dict | None = None,
) -> ProjectEditApplyResult:
    """Parse and resolve model-produced file changes without writing them."""

    from tech_connector.services.project_edit.source.patches import _resolve_model_changes
    from tech_connector.services.project_edit.validation.candidate import _validate_candidate_changes

    changes, errors = _resolve_model_changes(
        model_response,
        project_root=project_root,
        allowed_external_paths=allowed_external_paths,
        implementation_plan=implementation_plan,
    )
    if changes and not errors:
        from tech_connector.services.project_edit.source.formatting import format_project_edit_generated_python
        from tech_connector.services.project_edit.source.normalization import ensure_project_edit_requested_docstrings

        generated_records = [
            (
                str(item.get("path") or ""),
                str(item.get("before") or ""),
                str(item.get("after") or ""),
            )
            for item in changes
            if str(item.get("path") or "").lower().endswith(".py")
        ]
        normalized_records, _docstring_fixes = ensure_project_edit_requested_docstrings(
            generated_records,
            request_prompt=request_prompt,
            force=False,
        )
        normalized_records, _formatting_fixes = format_project_edit_generated_python(
            normalized_records,
        )
        normalized_by_path = {
            path: source for path, _original, source in normalized_records
        }
        for item in changes:
            path = str(item.get("path") or "")
            if path in normalized_by_path:
                item["after"] = normalized_by_path[path]
                item["new_content"] = normalized_by_path[path]
    validation = _validate_candidate_changes(
        changes,
        project_root=project_root,
        request_prompt=request_prompt,
        allowed_external_paths=allowed_external_paths,
        behavioral_proof_deferred=behavioral_proof_deferred,
    ) if changes and not errors else []
    validation_errors = [
        str(item.get("message") or item.get("check") or "Candidate quality validation failed.")
        for item in validation
        if not item.get("ok")
    ]
    errors.extend(validation_errors)
    return ProjectEditApplyResult(
        ok=not errors and bool(changes),
        status="preview_ready" if changes and not errors else "preview_failed",
        changes=changes,
        validation=validation,
        errors=errors or ([] if changes else ["No <modify_file> or <create_file> changes found."]),
    )


def _line_delta(before: str, after: str) -> str:
    before_lines = len((before or "").splitlines())
    after_lines = len((after or "").splitlines())
    delta = after_lines - before_lines
    return f"{before_lines} -> {after_lines} lines, delta {delta:+d}"


def render_project_edit_agent_report(result: ProjectEditApplyResult) -> str:
    """Render a concise Codex-style report for chat."""

    from tech_connector.services.project_edit_truth_service import verify_result

    applied = result.status == "applied"
    proof = verify_result(result, applied=applied)
    issues = result.errors or proof.errors
    outcome = ("needs attention" if issues else "saved changes verified" if applied
               else "existing source checked" if result.status == "no_changes_needed"
               else "unsaved preview ready for review")
    lines = [
        "Project Edit Agent Report",
        f"Status: {'verification_incomplete' if issues and result.ok else result.status}",
        f"Outcome: {outcome}",
        "",
        "Attempted files:" if issues else "Files:",
    ]
    if not result.changes:
        lines.append("- No file changes were applied.")
    for item in result.changes:
        before = item.get("before", "")
        after = item.get("after", "")
        delta = _line_delta(before, after)
        lines.append(f"- {item.get('action')} {item.get('path')} ({delta})")
    if result.change_session_path and Path(result.change_session_path).is_file():
        lines.extend(["", f"Undo session: {result.change_session_path}"])
    if proof.tests and not issues:
        for scope, count in proof.tests.items():
            label = "test" if count == 1 else "tests"
            lines.append(f"- {count} unique {label} passed in the {scope} workspace.")
    else:
        lines.append("No verified passing test run for these changes.")
    if issues:
        lines.append("")
        lines.append("Warnings / Errors:")
        lines.extend(f"- {error}" for error in issues)
    return "\n".join(lines)
