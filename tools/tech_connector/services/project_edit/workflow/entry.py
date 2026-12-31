"""Public workflow entry point. Only load execution phases when starting an edit."""
from __future__ import annotations

from typing import Any

from tech_connector.services.project_edit.models import StatusCallback
from tech_connector.services.project_edit.readiness import ProjectEditWorkflowResult


def run_multi_file_project_edit_workflow(
    prompt: str,
    *,
    project_root: str,
    active_path: str = "",
    selected_model: str,
    settings: dict[str, Any] | None = None,
    timeout: int = 120,
    dry_run: bool = True,
    max_attempts: int = 5,
    status_callback: StatusCallback | None = None,
    approved_plan_id: str = "",
    plan_only: bool = False,
    original_prompt: str = "",
    require_plan_approval: bool = True,
    grounding_evidence: list[dict[str, Any]] | None = None,
) -> ProjectEditWorkflowResult:
    """Run the shared one-or-many-file project-edit workflow.

    :param prompt: Project-edit request.
    :param project_root: Absolute or resolvable project root.
    :param active_path: Optional active editor path.
    :param selected_model: Requested model identifier.
    :param settings: Optional provider and workflow settings.
    :param timeout: Model request timeout in seconds.
    :param dry_run: Whether edits must remain in a disposable workspace.
    :param max_attempts: Maximum generation and repair attempts.
    :param status_callback: Optional workflow status callback.
    :param approved_plan_id: Optional approved implementation plan identifier.
    :param plan_only: Whether to stop after implementation planning.
    :param original_prompt: Original user prompt before workflow augmentation.
    :param require_plan_approval: Whether generation must pause after planning.
    :param grounding_evidence: Exact source-verified callables discovered before planning.
    :return: Project-edit workflow result.
    """

    from tech_connector.services.project_edit.workflow.runner import _ProjectEditWorkflowRunner

    runner = _ProjectEditWorkflowRunner(
        prompt,
        project_root=project_root,
        active_path=active_path,
        selected_model=selected_model,
        settings=settings,
        timeout=timeout,
        dry_run=dry_run,
        max_attempts=max_attempts,
        status_callback=status_callback,
        approved_plan_id=approved_plan_id,
        plan_only=plan_only,
        original_prompt=original_prompt,
        require_plan_approval=require_plan_approval,
        grounding_evidence=grounding_evidence,
    )
    result = runner.run()
    if not result.implementation_plan:
        result.implementation_plan = dict(getattr(runner, "implementation_plan", None) or {})
    return result.enforce_completion(project_root)
