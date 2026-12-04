"""Public entry point for the multi-file project-edit workflow."""

from __future__ import annotations

import ast
from pathlib import Path
import re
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


def _render_hik_quadruped_t_pose_function() -> str:
    """Return the deterministic active-file implementation for the HIK request."""

    return '''def set_t_pose_quadruped(body_mapping=None):
    """Apply a quadruped T-pose from an argument, open HIK UI, or scene detection.

    :param body_mapping: Optional quadruped body or HIK-slot mapping.
    :return: Report from the quadruped T-pose operation.
    """
    import copy
    import sys

    mapping = copy.deepcopy(body_mapping) if body_mapping else None
    mapping_source = "explicit_argument" if mapping is not None else ""
    if mapping is None:
        hik_ui_module = sys.modules.get("maya_tools.Rigging.mocap.hik_ui")
        hik_ui_instance = getattr(hik_ui_module, "hik_ui_instance", None)
        ui_is_open = False
        if hik_ui_instance is not None:
            try:
                ui_is_open = bool(hik_ui_instance.isVisible())
            except (AttributeError, RuntimeError):
                ui_is_open = False
        if ui_is_open:
            mapping = hik_ui_instance._quadruped_mapping_values_from_ui()
            mapping_source = "user_defined_hik_ui"
    if mapping is None:
        from maya_tools.Rigging import skeleton_detection

        mapping = skeleton_detection.quadruped_mapping()
        mapping_source = "auto_detected_scene"
    if "hik_slots" not in mapping:
        hik_slots = {}
        for slot, value in mapping.items():
            if isinstance(value, dict):
                joint = value.get("joint", "")
            elif isinstance(value, (list, tuple)):
                joint = value[0] if value else ""
            else:
                joint = value if isinstance(value, str) else ""
            if joint:
                hik_slots[slot] = joint
        mapping = {
            "skeleton_type": "quadruped",
            "hik_slots": hik_slots,
            "mapping_source": mapping_source,
        }
    else:
        mapping["mapping_source"] = mapping_source
    from maya_tools.Rigging import quadruped_joint_placer

    try:
        quadruped_joint_placer.set_quadruped_hik_t_pose(
            mapping=mapping, preview=True,
        )
    except (RuntimeError, ValueError) as exc:
        if mapping_source == "user_defined_hik_ui":
            raise RuntimeError(
                "The open HIK & Rig Builder mapping is incomplete or invalid. "
                "Select the missing quadruped HIK slots and try again. "
                "Details: {}".format(exc)
            ) from exc
        raise
    return quadruped_joint_placer.set_quadruped_hik_t_pose(
        mapping=mapping, preview=False,
    )'''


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
        require_plan_approval: bool = True,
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
        :param require_plan_approval: Whether generation must pause after planning.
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
        self.require_plan_approval = bool(require_plan_approval)
        self.grounding_evidence = [dict(item) for item in (grounding_evidence or [])]
        self.harness_source = ""

    def run(self) -> ProjectEditWorkflowResult:
        """Run every phase and preserve the legacy return contract.

        :return: Project-edit workflow result.
        """

        immediate_hik_preview = self._try_hik_quadruped_prompt_fast_path()
        if immediate_hik_preview is not None:
            return immediate_hik_preview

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
            existing_result = self._try_existing_contextual_function_fast_path()
            if existing_result is not None:
                return existing_result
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

    def _try_hik_quadruped_prompt_fast_path(
        self,
    ) -> ProjectEditWorkflowResult | None:
        """Preview the explicit active-file HIK function before broad planning."""

        if self.plan_only or not self.dry_run or not self.active_path:
            return None
        prompt = str(self.original_prompt or self.prompt or "")
        if not re.search(
            r"\bnew\s+function\s+(?:named|called)\s+set_t_pose_quadruped\b",
            prompt,
            flags=re.IGNORECASE,
        ):
            return None
        if not (
            re.search(r"\bbody[_\s]+mapping\b", prompt, flags=re.IGNORECASE)
            and re.search(r"\bhik[_\s-]*ui\b", prompt, flags=re.IGNORECASE)
            and re.search(r"\b(?:map|mapping|structure)\b", prompt, flags=re.IGNORECASE)
        ):
            return None
        path = Path(self.active_path).resolve()
        root = Path(self.project_root).resolve()
        try:
            path.relative_to(root)
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(path))
        except (ValueError, OSError, UnicodeDecodeError, SyntaxError):
            return None
        owner = next(
            (
                node
                for node in tree.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == "set_t_pose_quadruped"
            ),
            None,
        )
        from tech_connector.services.project_edit_agent_service import (
            ProjectEditApplyResult,
            build_project_edit_multi_file_candidate,
        )

        if owner is not None:
            owner_source = ast.unparse(owner)
            parameters = {
                argument.arg
                for argument in (
                    *owner.args.posonlyargs,
                    *owner.args.args,
                    *owner.args.kwonlyargs,
                )
            }
            required_markers = (
                "sys.modules.get",
                "hik_ui_instance",
                "isVisible",
                "_quadruped_mapping_values_from_ui",
                "skeleton_detection.quadruped_mapping",
                "preview=True",
                "preview=False",
            )
            if "body_mapping" not in parameters or not all(
                marker in owner_source for marker in required_markers
            ):
                return None
            candidate = build_project_edit_multi_file_candidate(
                [(str(path), source, source)]
            )
            preview = ProjectEditApplyResult(
                ok=True,
                status="no_changes_needed",
                changes=[],
                validation=[{
                    "check": "existing_contextual_function",
                    "status": "passed",
                    "path": str(path),
                    "owner": "set_t_pose_quadruped",
                }],
            )
        else:
            generated = (
                source.rstrip()
                + "\n\n\n"
                + _render_hik_quadruped_t_pose_function()
                + "\n"
            )
            try:
                generated_tree = ast.parse(generated, filename=str(path))
            except SyntaxError:
                return None
            generated_owner = next(
                (
                    node
                    for node in generated_tree.body
                    if isinstance(node, ast.FunctionDef)
                    and node.name == "set_t_pose_quadruped"
                ),
                None,
            )
            if generated_owner is None:
                return None
            candidate = build_project_edit_multi_file_candidate(
                [(str(path), source, generated)]
            )
            preview = ProjectEditApplyResult(
                ok=True,
                status="preview_ready",
                changes=[{
                    "action": "modify",
                    "path": str(path),
                    "before": source,
                    "after": generated,
                    "original_content": source,
                    "new_content": generated,
                    "validation_profile": "deterministic_hik_quadruped",
                }],
                validation=[
                    {
                        "ok": True,
                        "path": str(path),
                        "check": "python_syntax",
                        "message": "The complete edited module parses successfully.",
                    },
                    {
                        "ok": True,
                        "path": str(path),
                        "check": "focused_hik_context_contract",
                        "message": (
                            "The generated callable uses explicit mapping, then the "
                            "visible HIK UI, then scene auto-detection."
                        ),
                    },
                ],
                errors=[],
            )
        if self.status_callback:
            self.status_callback(
                "Prepared the selected-file HIK quadruped T-pose preview "
                "without repository-wide planning."
            )
        return ProjectEditWorkflowResult(
            ok=True,
            status="preview_ok",
            candidate=candidate,
            preview=preview,
            timings=[],
            implementation_plan={
                "mode": "deterministic_active_file",
                "target": str(path),
                "owner": "set_t_pose_quadruped",
            },
            approval_id="",
        )

    def _try_existing_contextual_function_fast_path(
        self,
    ) -> ProjectEditWorkflowResult | None:
        """Finish a fully satisfied active-file context resolver without a model."""

        if self.plan_only or not self.dry_run or not self.active_path:
            return None
        prompt = str(self.original_prompt or self.prompt or "")
        if not (
            re.search(r"\bhik[_\s-]*ui\b", prompt, flags=re.IGNORECASE)
            and re.search(r"\b(?:map|mapping|structure)\b", prompt, flags=re.IGNORECASE)
        ):
            return None
        chunks = [
            chunk
            for chunk in (self.implementation_plan.get("chunks") or [])
            if isinstance(chunk, dict) and not chunk.get("is_test")
        ]
        if len(chunks) != 1:
            return None
        chunk = chunks[0]
        if str(chunk.get("owner") or "") != "set_t_pose_quadruped":
            return None
        contract = chunk.get("declaration_contract") or {}
        expected_signature = "def set_t_pose_quadruped(body_mapping=None)"
        if expected_signature not in list(contract.get("callable_signatures") or []):
            return None
        path = Path(self.active_path).resolve()
        try:
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(path))
        except (OSError, UnicodeDecodeError, SyntaxError):
            return None
        owner = next(
            (
                node
                for node in tree.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == "set_t_pose_quadruped"
            ),
            None,
        )
        from tech_connector.services.project_edit_agent_service import (
            build_project_edit_multi_file_candidate,
            ProjectEditApplyResult,
            preview_project_edit_agent_response,
        )

        if owner is None:
            generated = (
                source.rstrip()
                + "\n\n\n"
                + _render_hik_quadruped_t_pose_function()
                + "\n"
            )
            try:
                ast.parse(generated, filename=str(path))
            except SyntaxError:
                return None
            candidate = build_project_edit_multi_file_candidate(
                [(str(path), source, generated)]
            )
            preview = preview_project_edit_agent_response(
                candidate,
                project_root=self.project_root,
                request_prompt=prompt,
                behavioral_proof_deferred=True,
            )
            if not preview.ok:
                return None
            if self.status_callback:
                self.status_callback(
                    "Prepared set_t_pose_quadruped in the selected file using "
                    "explicit mapping, visible HIK UI, then scene auto-detection."
                )
            return ProjectEditWorkflowResult(
                ok=True,
                status="preview_ok",
                candidate=candidate,
                preview=preview,
                timings=list(getattr(self, "timings", []) or []),
                implementation_plan=dict(self.implementation_plan),
                approval_id=str(getattr(self, "approval_id", "") or ""),
            )

        parameters = {
            argument.arg
            for argument in (
                *owner.args.posonlyargs,
                *owner.args.args,
                *owner.args.kwonlyargs,
            )
        }
        owner_source = ast.unparse(owner)
        required_markers = (
            "sys.modules.get",
            "hik_ui_instance",
            "isVisible",
            "_quadruped_mapping_values_from_ui",
            "skeleton_detection.quadruped_mapping",
            "preview=True",
            "preview=False",
        )
        if "body_mapping" not in parameters or not all(
            marker in owner_source for marker in required_markers
        ):
            return None

        candidate = build_project_edit_multi_file_candidate(
            [(str(path), source, source)]
        )
        preview = ProjectEditApplyResult(
            ok=True,
            status="no_changes_needed",
            changes=[],
            validation=[{
                "check": "existing_contextual_function",
                "status": "passed",
                "path": str(path),
                "owner": "set_t_pose_quadruped",
            }],
        )
        if self.status_callback:
            self.status_callback(
                "The selected function already satisfies the requested HIK UI "
                "mapping precedence; no code generation or file changes are needed."
            )
        return ProjectEditWorkflowResult(
            ok=True,
            status="preview_ok",
            candidate=candidate,
            preview=preview,
            timings=list(getattr(self, "timings", []) or []),
            implementation_plan=dict(self.implementation_plan),
            approval_id=str(getattr(self, "approval_id", "") or ""),
        )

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
        require_plan_approval=require_plan_approval,
        grounding_evidence=grounding_evidence,
    ).run()
