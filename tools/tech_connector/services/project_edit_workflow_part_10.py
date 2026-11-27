"""Public entry point for the multi-file project-edit workflow."""

from __future__ import annotations

from pathlib import Path
import time
from types import SimpleNamespace
from typing import Any, Callable, cast

from tech_connector.services import project_edit_workflow_runner_dependencies as _deps
from tech_connector.services.project_edit_workflow_runner_control import (
    _WorkflowBreak,
    _WorkflowContinue,
    _WorkflowReturn,
)
from tech_connector.services.project_edit_workflow_runner_dependencies import (
    ProjectEditWorkflowResult,
    StatusCallback,
)
from tech_connector.services.project_edit_workflow_runner_planning import (
    _ProjectEditPlanningPhase,
)
from tech_connector.services.project_edit_workflow_runner_contracts import (
    _ProjectEditContractPhase,
)
from tech_connector.services.project_edit_workflow_runner_requirements import (
    _ProjectEditRequirementPhase,
)
from tech_connector.services.project_edit_workflow_runner_generation import (
    _ProjectEditGenerationPhase,
)
from tech_connector.services.project_edit_workflow_runner_verification import (
    _ProjectEditVerificationPhase,
)
from tech_connector.services.project_edit_workflow_runner_complete import (
    _ProjectEditCompletionPhase,
)
from tech_connector.services.project_edit_workflow_runner_attempt_prepare import (
    _ProjectEditAttemptPreparePhase,
)
from tech_connector.services.project_edit_workflow_runner_attempt_synthesize import (
    _ProjectEditAttemptSynthesizePhase,
)
from tech_connector.services.project_edit_workflow_runner_attempt_validate import (
    _ProjectEditAttemptValidatePhase,
)
from tech_connector.services.project_edit_workflow_runner_attempt_finalize import (
    _ProjectEditAttemptFinalizePhase,
)


def _bounded_attempt_indices(starting_attempt: int, max_attempts: int) -> range:
    """Return a non-empty, strictly bounded retry sequence.

    ``max_attempts`` is an absolute cap for a fresh run.  A resumed checkpoint
    at or beyond that cap receives one final convergence check, but can never
    turn the configured retry budget into an unbounded loop.
    """

    start = max(0, int(starting_attempt))
    stop = max(start + 1, max(1, int(max_attempts)))
    return range(start, stop)


class _ProjectEditWorkflowRunner(
    _ProjectEditPlanningPhase,
    _ProjectEditContractPhase,
    _ProjectEditRequirementPhase,
    _ProjectEditGenerationPhase,
    _ProjectEditVerificationPhase,
    _ProjectEditCompletionPhase,
    _ProjectEditAttemptPreparePhase,
    _ProjectEditAttemptSynthesizePhase,
    _ProjectEditAttemptValidatePhase,
    _ProjectEditAttemptFinalizePhase,
):
    """Execute project-edit workflow phases against shared explicit state."""

    def __init__(
        self,
        prompt: str,
        *,
        project_root: str,
        active_path: str,
        selected_model: str,
        settings: dict[str, Any] | None,
        timeout: int,
        dry_run: bool,
        max_attempts: int,
        status_callback: StatusCallback | None,
        approved_plan_id: str,
        plan_only: bool,
        original_prompt: str,
        grounding_evidence: list[dict[str, Any]] | None = None,
    ) -> None:
        """Initialize shared workflow state.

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
        """

        self.prompt = prompt
        self.project_root = project_root
        self.active_path = active_path
        self.selected_model = selected_model
        self.settings = settings
        self.timeout = timeout
        self.dry_run = dry_run
        self.max_attempts = max_attempts
        self.status_callback = status_callback
        self.approved_plan_id = approved_plan_id
        self.plan_only = plan_only
        self.original_prompt = original_prompt
        self.grounding_evidence = [dict(item) for item in (grounding_evidence or [])]
        self.harness_source = ""

    def run(self) -> ProjectEditWorkflowResult:
        """Run every phase and preserve the legacy return contract.

        :return: Project-edit workflow result.
        """

        fast_preview = self._try_approved_codex_fast_path()
        if fast_preview is not None:
            return fast_preview

        def run_timed_phase(name: str, phase: Callable[[], None]) -> None:
            started = time.perf_counter()
            try:
                phase()
            finally:
                timings = getattr(self, "timings", None)
                if isinstance(timings, list):
                    timings.append({
                        "stage": "workflow_phase_wall",
                        "label": name,
                        "model": "phase_timer",
                        "attempt": getattr(self, "attempt", None),
                        "elapsed_ms": (time.perf_counter() - started) * 1000.0,
                    })
        try:
            run_timed_phase("planning", self._run_planning_phase)
            run_timed_phase("contract", self._run_contract_phase)
            run_timed_phase("requirements", self._run_requirement_phase)
            run_timed_phase("generation", self._run_generation_phase)
            run_timed_phase("verification", self._run_verification_phase)
            for self.attempt in _bounded_attempt_indices(
                self.starting_attempt, self.max_attempts
            ):
                try:
                    run_timed_phase("attempt_prepare", self._run_attempt_prepare_phase)
                    run_timed_phase("attempt_synthesize", self._run_attempt_synthesize_phase)
                    run_timed_phase("attempt_validate", self._run_attempt_validate_phase)
                    run_timed_phase("attempt_finalize", self._run_attempt_finalize_phase)
                except _WorkflowContinue:
                    continue
                except _WorkflowBreak:
                    break
            run_timed_phase("completion", self._run_completion_phase)
        except _WorkflowReturn as signal:
            return cast(ProjectEditWorkflowResult, signal.value)
        raise RuntimeError("Project-edit workflow completed without a result.")

    def _try_approved_codex_fast_path(self) -> ProjectEditWorkflowResult | None:
        """Reuse an exact approved plan before invoking planning models again."""

        if not self.dry_run or self.plan_only or not self.approved_plan_id:
            return None
        fast_setup_started = time.perf_counter()
        from tech_connector.services.llm_router_service import (
            resolve_llm_provider_route,
        )
        from tech_connector.services.implementation_plan_quality_service import (
            load_approved_plan_candidate,
        )
        from tech_connector.services.project_edit_codex_preview_service import (
            try_codex_cloud_preview,
        )

        route_started = time.perf_counter()
        route = resolve_llm_provider_route(self.selected_model, dict(self.settings or {}))
        route_resolution_ms = (time.perf_counter() - route_started) * 1000
        if not (
            route.cloud_active
            and route.provider == "openai"
            and route.transport == "account"
        ):
            return None
        root = str(Path(self.project_root).resolve())
        user_prompt = str(self.original_prompt or self.prompt)
        started = time.perf_counter()
        cached = load_approved_plan_candidate(
            self.approved_plan_id, prompt=user_prompt, project_root=root
        )
        if not cached:
            return None
        workflow = SimpleNamespace(
            settings=dict(self.settings or {}),
            root=root,
            manifest=[dict(item) for item in cached.get("manifest") or []],
            dry_run=True,
            approved_plan_id=self.approved_plan_id,
            approval_id=self.approved_plan_id,
            resolved_route=route,
            requirement_ledger=[
                dict(item) for item in cached.get("requirement_ledger") or []
            ],
            user_prompt=user_prompt,
            timeout=self.timeout,
            timings=[{
                "stage": "approved_plan_cache",
                "model": "deterministic",
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
            },{
                "stage": "approved_plan_setup",
                "model": "deterministic",
                "elapsed_ms": round((time.perf_counter() - fast_setup_started) * 1000, 3),
                "route_resolution_ms": round(route_resolution_ms, 3),
                "cache_load_ms": round((time.perf_counter() - started) * 1000, 3),
            }],
            implementation_plan=dict(cached["implementation_plan"]),
            status_callback=self.status_callback,
        )
        result = try_codex_cloud_preview(workflow)
        if result is None and any(t.get('stage') == 'codex_single_turn_preview' for t in workflow.timings):
            self._cached_codex_failure_timings = list(workflow.timings)
        return result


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
    :param grounding_evidence: Exact source-verified callables discovered before planning.
    :return: Project-edit workflow result.
    """

    return _ProjectEditWorkflowRunner(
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
        grounding_evidence=grounding_evidence,
    ).run()
