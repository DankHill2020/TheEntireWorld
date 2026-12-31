"""Apply reviewed changes atomically, validate the result, and roll back failed writes."""
from __future__ import annotations

import os
import py_compile
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Mapping

from tech_connector.services.project_edit.models import ProjectEditApplyResult
from tech_connector.services.project_edit.planning.manifest import _is_test_path
from tech_connector.services.project_edit.preview import preview_project_edit_agent_response
from tech_connector.services.project_edit.publication import (
    PublishedWriteError as _PublishedWriteError, RecoveryRequired, write_reviewed_file,
)
from tech_connector.services.project_edit.source.patches import (
    _edit_error_for_forbidden_path,
    _is_forbidden_edit_path,
)
from tech_connector.services.project_edit.validation.candidate import _validate_candidate_changes


def _validate_changes(
    changes: list[dict[str, Any]],
    *,
    project_root: str | None = None,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    test_paths: list[Path] = []
    for item in changes:
        path = Path(str(item.get("path") or ""))
        if path.suffix.lower() != ".py":
            continue
        try:
            py_compile.compile(str(path), doraise=True)
            results.append(
                {
                    "ok": True,
                    "path": str(path),
                    "command": f"py_compile {path.name}",
                    "message": "Python syntax check passed.",
                }
            )
        except Exception as exc:
            results.append(
                {
                    "ok": False,
                    "path": str(path),
                    "command": f"py_compile {path.name}",
                    "message": str(exc),
                }
            )
        scope = Path(project_root).resolve() if project_root else None
        relative = path.resolve().relative_to(scope) if scope and path.resolve().is_relative_to(scope) else path
        if _is_test_path(relative):
            test_paths.append(path)

    for path in test_paths:
        root = Path(project_root) if project_root else path.parent
        env = os.environ.copy()
        python_paths = [str(root), str(path.parent)]
        if env.get("PYTHONPATH"):
            python_paths.append(env["PYTHONPATH"])
        env["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(python_paths))
        command = [
            sys.executable,
            "-m",
            "unittest",
            "discover",
            "-s",
            str(path.parent),
            "-p",
            path.name,
        ]
        from tech_connector.services.native_proof_command_service import run_unit_tests
        run = None
        try:
            completed, run = run_unit_tests(command, cwd=str(root), env=env, timeout=120)
            output = "\n".join(part.strip() for part in (completed.stdout, completed.stderr) if part.strip())
            ran_tests = run["passed"]
            ok = run["ok"]
            message = (
                f"Focused behavior tests passed ({ran_tests} test{'s' if ran_tests != 1 else ''})."
                if ok
                else f"Focused behavior test failed or ran no tests: {run['reason']}. {output[-2000:]}"
            )
        except subprocess.TimeoutExpired:
            ok = False
            message = "Focused behavior test exceeded the 120 second timeout."
        except OSError as exc:
            ok = False
            message = f"Focused behavior test could not start: {exc}"
        results.append({
            "ok": ok,
            "path": str(path),
            "check": "applied_unittest",
            "command": " ".join(command),
            "message": message,
            **({"test_run": run.bind(changes)} if run is not None else {}),
        })
    return results


def _change_staleness_error(item: dict[str, Any]) -> str:
    """Return an error when source changed after preview generation.

    :param item: Resolved project-edit change.
    :return: Staleness error or an empty string.
    """

    path = Path(str(item.get("path") or ""))
    action = str(item.get("action") or "modify")
    if action == "create":
        return f"{path}: create target now exists; refusing to overwrite it." if path.exists() else ""
    if not path.exists():
        return f"{path}: source was removed after preview."
    try:
        current = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"{path}: source could not be re-read before apply: {exc}"
    if current != str(item.get("before") or ""):
        return f"{path}: source changed after preview; regenerate the edit against current content."
    return ""


def _write_text_atomically(path: Path, content: str | Mapping[str, Any]) -> None:
    """Publish one reviewed change after staging and rechecking its approved baseline."""

    if isinstance(content, str):
        # Direct legacy callers supply text. Reviewed transactions supply their own baseline.
        existing = path.exists()
        change = {"action": "modify" if existing else "create", "after": content,
                  "before": path.read_text(encoding="utf-8") if existing else ""}
    else:
        change = content
    if change["action"] not in {"modify", "create"}:
        raise ValueError("A staged write must be a creation or a modification")
    before = change["before"] if change["action"] == "modify" else None
    write_reviewed_file(path, before, change["after"])


def _rollback_written_changes(
    session: Any, written: list[dict[str, Any]], *, recovery_required: bool = False,
) -> tuple[bool, str, list[str]]:
    from tech_connector.services.change_history_service import deactivate_change_session

    restored, message, paths = _restore_written_files(session, written)
    if recovery_required:
        return False, message + " A captured file still needs review.", paths
    if restored:
        try:
            deactivate_change_session(session)
        except Exception as exc:
            return False, f"{message} Could not retire the undo record: {exc}", paths
    return restored, message, paths


def _restore_written_files(session: Any, written: list[dict[str, Any]]) -> tuple[bool, str, list[str]]:
    """Rollback only changes that reached their destination paths.

    :param session: Saved change session.
    :param written: Successfully written change rows.
    :return: Rollback status, message, and restored paths.
    """

    if not written:
        return True, "No files required rollback.", []
    from tech_connector.services.change_history_service import undo_change_session

    # Resolve nothing after publication. A replaced link could redirect or hide a written row.
    written_paths = {Path(item["path"]).absolute() for item in written}
    snapshots = [item for item in session.files if Path(item.path) in written_paths]
    if len(snapshots) != len(written) or {Path(s.path) for s in snapshots} != written_paths:
        return False, "Written paths do not match the saved undo records.", []
    rollback_session = type(session)(
        session_id=session.session_id,
        created_at=session.created_at,
        summary=session.summary,
        files=snapshots,
    )
    return undo_change_session(rollback_session)


def _apply_resolved_project_changes(
    changes: list[dict[str, Any]],
    *,
    project_root: str | None,
    validation_before_apply: list[dict[str, Any]] | None = None,
    validate: bool = True,
    summary: str = "Project Edit Agent changes",
    implementation_plan: dict[str, Any] | None = None,
) -> ProjectEditApplyResult:
    """Atomically apply already-resolved changes with staleness and rollback gates."""

    from tech_connector.services.project_edit_truth_service import verify_edit

    pending = {
        item["path"]: {
            "action": item["action"],
            "original_content": item.get("before", ""),
            "new_content": item.get("after", ""),
            "current": item.get("after", ""),
        }
        for item in changes
    }
    stale_errors = [
        error for item in changes if (error := _change_staleness_error(item))
    ]
    if stale_errors:
        return ProjectEditApplyResult(
            ok=False,
            status="stale_source",
            changes=changes,
            validation=list(validation_before_apply or []),
            errors=stale_errors,
        )

    proposed = verify_edit(changes, validation_before_apply, project_root=project_root,
                           plan=implementation_plan)
    if proposed.errors:
        return ProjectEditApplyResult(
            ok=False, status="verification_incomplete", changes=changes,
            validation=list(validation_before_apply or []), errors=proposed.errors,
        )

    change_session_path = ""
    try:
        from tech_connector.services.change_history_service import create_change_session, save_change_session

        session = create_change_session(pending, summary=summary)
        change_session_path = str(save_change_session(session))
    except Exception as exc:
        return ProjectEditApplyResult(
            ok=False,
            status="undo_session_failed",
            changes=changes,
            validation=list(validation_before_apply or []),
            errors=[f"Could not save undo session: {exc}"],
        )

    write_errors: list[str] = []
    recovery_required = False
    written: list[dict[str, Any]] = []
    for item in changes:
        path = Path(item["path"])
        stale_error = _change_staleness_error(item)
        if stale_error:
            write_errors.append(stale_error)
            break
        try:
            _write_text_atomically(path, item)
            written.append(item)
        except Exception as exc:
            recovery_required = isinstance(exc, RecoveryRequired)
            if isinstance(exc, _PublishedWriteError):
                written.append(item)
            write_errors.append(f"{path}: {exc}")
            break

    if write_errors:
        rollback_ok, rollback_message, _restored = _rollback_written_changes(
            session, written, recovery_required=recovery_required,
        )
        return ProjectEditApplyResult(
            ok=False,
            status="write_failed_rolled_back" if rollback_ok else "write_failed_rollback_incomplete",
            changes=written,
            validation=list(validation_before_apply or []),
            change_session_path=change_session_path,
            errors=[*write_errors, f"Rollback: {rollback_message}"],
        )

    try:
        validation = _validate_changes(written, project_root=project_root) if validate else []
        saved = verify_edit(written, validation, project_root=project_root, plan=implementation_plan,
                            applied=True)
        if saved.errors and not any(row.get("ok") is not True for row in validation):
            validation.append({"ok": False, "check": "written_snapshot",
                               "message": " ".join(saved.errors)})
        validation_failed = [item for item in validation if item.get("ok") is not True]
    except Exception as exc:
        validation = validation_failed = [{"ok": False, "check": "post_write_validation",
                                          "message": f"{type(exc).__name__}: {exc}"}]
    if validation_failed:
        rollback_ok, rollback_message, _restored = _rollback_written_changes(session, written)
        return ProjectEditApplyResult(
            ok=False,
            status="validation_failed_rolled_back" if rollback_ok else "validation_failed_rollback_incomplete",
            changes=written,
            validation=validation,
            change_session_path=change_session_path,
            errors=[
                *[str(item.get("message")) for item in validation_failed],
                f"Rollback: {rollback_message}",
            ],
        )
    return ProjectEditApplyResult(
        ok=True,
        status="applied",
        changes=written,
        validation=[*list(validation_before_apply or []), *validation],
        change_session_path=change_session_path,
        errors=[],
    )


def apply_reviewed_project_changes(
    pending_changes: Mapping[str, Mapping[str, Any]],
    *,
    project_root: str,
    request_prompt: str = "",
    validate: bool = True,
) -> ProjectEditApplyResult:
    """Apply user-reviewed diff content through the safe project-edit transaction."""

    root = Path(str(project_root or "")).resolve()
    if not str(project_root or "").strip() or not root.is_dir():
        return ProjectEditApplyResult(
            ok=False,
            status="invalid_project_root",
            errors=["A valid active project root is required before applying reviewed changes."],
        )
    changes: list[dict[str, Any]] = []
    errors: list[str] = []
    for raw_path, raw_data in pending_changes.items():
        data = dict(raw_data or {})
        path = Path(str(raw_path or "")).resolve()
        try:
            path.relative_to(root)
        except ValueError:
            errors.append(f"{path}: reviewed target is outside the active project root.")
            continue
        if _is_forbidden_edit_path(str(path)):
            errors.append(_edit_error_for_forbidden_path(str(path)))
            continue
        action = str(data.get("action") or "modify").casefold()
        if action not in {"create", "modify"}:
            errors.append(f"{path}: unsupported reviewed action `{action}`.")
            continue
        before_keys = ("original", "original_content", "previous")
        after_keys = ("current", "new_content")
        has_before = any(key in data for key in before_keys)
        has_after = any(key in data for key in after_keys)
        before = str(next((data[key] for key in before_keys if key in data), "") or "")
        after = str(next((data[key] for key in after_keys if key in data), "") or "")
        if action == "modify" and not has_before:
            errors.append(f"{path}: reviewed modification has no original-content snapshot.")
            continue
        if not has_after:
            errors.append(f"{path}: reviewed change has no edited-content snapshot.")
            continue
        if before == after:
            errors.append(f"{path}: reviewed change is identical to the original content.")
            continue
        changes.append({
            "path": str(path),
            "action": action,
            "before": before,
            "after": after,
            "new_content": after,
            "validation_profile": str(data.get("validation_profile") or ""),
        })
    if errors or not changes:
        return ProjectEditApplyResult(
            ok=False,
            status="review_invalid",
            changes=changes,
            errors=errors or ["No reviewed changes were selected."],
        )

    stale_errors = [
        error for item in changes if (error := _change_staleness_error(item))
    ]
    if stale_errors:
        return ProjectEditApplyResult(
            ok=False,
            status="stale_source",
            changes=changes,
            errors=stale_errors,
        )
    validation = _validate_candidate_changes(
        changes,
        project_root=str(root),
        request_prompt=request_prompt,
        behavioral_proof_deferred=False,
    )
    failed = [item for item in validation if not item.get("ok")]
    if failed:
        return ProjectEditApplyResult(
            ok=False,
            status="validation_failed_before_apply",
            changes=changes,
            validation=validation,
            errors=[str(item.get("message") or item.get("check")) for item in failed],
        )
    return _apply_resolved_project_changes(
        changes,
        project_root=str(root),
        validation_before_apply=validation,
        validate=validate,
        summary="Accepted reviewed AI code changes",
    )


def apply_project_edit_agent_response(
    model_response: str,
    *,
    project_root: str | None = None,
    validate: bool = True,
    request_prompt: str = "",
    behavioral_proof_satisfied: bool = False,
    implementation_plan: dict[str, Any] | None = None,
    proof_rows: list[dict[str, Any]] | None = None,
) -> ProjectEditApplyResult:
    """Apply a validated model edit as a rollback-safe transaction.

    :param model_response: Structured model-produced changes.
    :param project_root: Optional project boundary.
    :param validate: Whether to run post-write validation.
    :param request_prompt: Original user request.
    :param behavioral_proof_satisfied: Whether to reuse disposable proof from the exact preview.
    :param implementation_plan: Declared paths and owners to verify before writing.
    :param proof_rows: Controller-recorded test outcomes from the proposed changes.
    :return: Application, validation, and rollback result.
    """

    preview = preview_project_edit_agent_response(
        model_response,
        project_root=project_root,
        request_prompt=request_prompt,
        behavioral_proof_deferred=bool(behavioral_proof_satisfied and proof_rows),
        implementation_plan=implementation_plan,
    )
    if not preview.ok:
        return preview
    if proof_rows:
        preview.validation.extend(row for row in proof_rows if row.get("check") == "disposable_unittest")
        preview.validation.append({"check": "required_proof", "ok": True, "requires_test_run": True})

    return _apply_resolved_project_changes(
        preview.changes,
        project_root=project_root,
        validation_before_apply=preview.validation,
        validate=validate,
        implementation_plan=implementation_plan,
    )


def validate_project_edit_paths(paths: list[str]) -> list[dict[str, Any]]:
    """Validate changed files using the same checks as the project edit agent."""

    return _validate_changes([{"path": path} for path in paths])
