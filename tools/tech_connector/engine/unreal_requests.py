"""Handle Unreal follow-ups and direct requests before general provider routing."""
from __future__ import annotations

from typing import Callable

from reasoning_runtime.engine.progress_events import EngineResult
from reasoning_runtime.engine.request_context import RequestContext


def _resume_unreal_animation(context: RequestContext) -> EngineResult | None:
    """Resume bound animation research/download/retarget choices without rerouting."""
    extras = dict(context.extras or {})
    prior = dict(extras.get("prior_result_metadata") or {})
    binding = dict(extras.get("clarification_binding") or {})
    settings = dict(extras.get("settings") or {})
    result_type = str(prior.get("result_type") or "")
    if result_type == "unreal_animation_knowledge_continuation":
        from tech_connector.services.unreal.animation_knowledge_continuation_service import (
            resolve_animation_knowledge_next_action,
        )
        from tech_connector.services.unreal.open_animation_source_service import (
            render_open_animation_candidate_research,
            search_open_animation_candidates,
        )

        action = resolve_animation_knowledge_next_action(
            context.text,
            prior,
            binding,
        )
        if not action:
            return None
        if action == "cancel":
            return EngineResult(
                action="answer",
                label="Animation Research",
                text="Animation research was cancelled.",
                metadata={
                    "result_type": "unreal_animation_research_cancelled",
                    "completion_allowed": False,
                },
            )
        knowledge = dict(prior.get("knowledge_result") or {})
        if action == "research_online":
            research = search_open_animation_candidates(
                str(knowledge.get("request") or ""),
                list(knowledge.get("animation_roles") or []),
            )
            return EngineResult(
                action="clarify",
                label="Open Animation Research",
                text=render_open_animation_candidate_research(research),
                metadata={
                    "result_type": "unreal_animation_candidate_research",
                    "candidate_research": research,
                    "knowledge_result": knowledge,
                    "plan": dict(prior.get("plan") or {}),
                    "completion_allowed": False,
                    "ui_controls": [{
                        "slot": "animation_candidate_action",
                        "choices": [
                            "download_recommended_open_matches",
                            "continue_offline",
                            "cancel",
                        ],
                        "recommended_choice": "download_recommended_open_matches",
                    }],
                },
            )
        return None

    if result_type == "unreal_animation_candidate_research":
        from tech_connector.services.unreal.open_animation_source_service import (
            discover_live_retarget_target_options,
            download_recommended_open_animation_candidates,
            render_open_animation_download,
            resolve_open_animation_candidate_action,
        )

        action = resolve_open_animation_candidate_action(
            context.text,
            prior,
            binding,
        )
        if not action:
            return None
        if action == "cancel":
            return EngineResult(
                action="answer",
                label="Animation Download",
                text="Animation acquisition was cancelled.",
                metadata={
                    "result_type": "unreal_animation_download_cancelled",
                    "completion_allowed": False,
                },
            )
        if action != "download_recommended_open_matches":
            return None
        project_root = str(settings.get("active_project") or settings.get("project_root") or "")
        if not project_root:
            return EngineResult(
                action="error",
                label="Animation Download",
                text="Select an active project before downloading animation sources.",
                metadata={
                    "result_type": "unreal_animation_download_blocked",
                    "completion_allowed": False,
                },
            )
        research = dict(prior.get("candidate_research") or {})
        download = download_recommended_open_animation_candidates(
            research,
            project_root,
        )
        knowledge = dict(prior.get("knowledge_result") or {})
        target_options = discover_live_retarget_target_options(
            preferred_skeleton=str(knowledge.get("target_skeleton") or ""),
            preferred_mesh=str(knowledge.get("target_mesh") or ""),
        )
        recommended = str(target_options.get("default_target_skeleton") or "")
        return EngineResult(
            action="clarify",
            label="Retarget Target",
            text=render_open_animation_download(download),
            metadata={
                "result_type": "unreal_animation_retarget_target_selection",
                "download_result": download,
                "target_options": target_options,
                "candidate_research": research,
                "knowledge_result": knowledge,
                "plan": dict(prior.get("plan") or {}),
                "completion_allowed": False,
                "ui_controls": [{
                    "slot": "target_skeleton",
                    "choices": [
                        str(row.get("skeleton") or "")
                        for row in target_options.get("options") or []
                        if row.get("skeleton")
                    ],
                    "recommended_choice": recommended,
                }],
            },
        )

    if result_type == "unreal_animation_retarget_target_selection":
        from tech_connector.services.unreal.animation_asset_pipeline_service import (
            execute_animation_retarget_import_handoff,
            render_animation_retarget_import_handoff,
            resolve_retarget_target_selection,
        )

        target_skeleton = resolve_retarget_target_selection(
            context.text,
            prior,
            binding,
        )
        if not target_skeleton:
            return None
        project_root = str(settings.get("active_project") or settings.get("project_root") or "")
        if not project_root:
            return EngineResult(
                action="error",
                label="Animation Retarget",
                text="Select an active project before importing retargeted animation.",
                metadata={
                    "result_type": "unreal_animation_retarget_blocked",
                    "completion_allowed": False,
                },
            )
        handoff = execute_animation_retarget_import_handoff(
            download_result=dict(prior.get("download_result") or {}),
            target_options=dict(prior.get("target_options") or {}),
            target_skeleton=target_skeleton,
            project_root=project_root,
            settings=settings,
        )
        return EngineResult(
            action="answer" if handoff.get("ok") else "error",
            label="Animation Retarget Import",
            text=render_animation_retarget_import_handoff(handoff),
            metadata={
                "result_type": (
                    "unreal_animation_imported_pending_context"
                    if handoff.get("ok")
                    else "unreal_animation_retarget_failed"
                ),
                "handoff_result": handoff,
                "completion_allowed": False,
            },
        )
    return None


def _route_live_unreal(
    context: RequestContext,
    emit: Callable[[str, str], None],
) -> EngineResult | None:
    """Run known read-only Unreal Python functions before semantic/model work."""
    from tech_connector.services.unreal.feature_planning_service import (
        build_live_unreal_feature_plan,
        execute_approved_unreal_feature_plan,
        inspect_live_unreal_blueprint,
        is_approved_unreal_feature_execution_request,
        is_direct_unreal_blueprint_inspection,
        is_unreal_feature_plan_request,
        render_unreal_feature_execution,
        render_unreal_blueprint_inspection,
        render_unreal_feature_plan,
    )

    prior_metadata = dict((context.extras or {}).get("prior_result_metadata") or {})
    if is_approved_unreal_feature_execution_request(context.text, prior_metadata):
        emit("approval", "Matched approval to the prior Unreal feature plan")
        result = execute_approved_unreal_feature_plan(
            dict(prior_metadata.get("plan") or {}),
            progress=lambda message: emit("unreal_execution", message),
        )
        completed = result.get("status") == "completed"
        return EngineResult(
            action="answer" if completed else "error",
            label="Unreal Feature Execution",
            text=render_unreal_feature_execution(result),
            metadata={
                "engine_path": "unreal_live_bridge_approved_execution",
                "result_type": "unreal_feature_execution_completed" if completed else "unreal_feature_execution_failed",
                "execution": result,
                "route_decision": {
                    "route": "unreal_capability",
                    "execution_route": "unreal.capability_pipeline",
                    "host": "unreal",
                    "intent_category": "approved_unreal_feature_execution",
                    "operation_mode": "execute",
                    "mutation_scope": "unreal_assets",
                    "requires_dcc_connection": True,
                    "requires_confirmation": False,
                },
            },
        )

    if is_unreal_feature_plan_request(context.text):
        emit("unreal_bridge", "Inspecting the named Blueprint through the live Unreal bridge")
        plan = build_live_unreal_feature_plan(
            context.text,
            progress=lambda message: emit("unreal_bridge", message),
        )
        status = str(plan.get("status") or "")
        plan_ready = status in {
            "approval_ready",
            "capability_acquisition_required",
            "knowledge_choice_required",
            "semantic_task_repair_required",
            "implementation_spec_incomplete",
        }
        try:
            from tech_connector.services.unreal.development_eval_service import record_unreal_development_eval

            record_unreal_development_eval(
                case="prompt_to_unreal_feature_plan",
                stage="live_evidence_and_plan",
                status="passed" if plan_ready else "failed",
                issue="" if plan_ready else "Live Unreal evidence was insufficient.",
                evidence={
                    "target_asset": plan.get("target_asset"),
                    "bridge_seconds": plan.get("bridge_seconds"),
                    "missing_capabilities": plan.get("missing_capabilities") or [],
                },
                remediation="Resolve live inspection errors before allowing asset mutation.",
            )
        except Exception:
            pass
        if status == "knowledge_choice_required":
            emit("approval", "Partial sight requires a knowledge choice; no code or Unreal assets were changed")
            return EngineResult(
                action="clarify",
                label="Unreal Knowledge Choice",
                text=render_unreal_feature_plan(plan),
                metadata={
                    "engine_path": "unreal_live_bridge_knowledge_choice",
                    "result_type": "unreal_feature_knowledge_choice",
                    "plan": plan,
                    "knowledge_choice": plan.get("knowledge_choice") or {},
                    "confirmation_request": {
                        "operation": "unreal_knowledge_choice",
                        "risk_level": "none",
                        "mutation_scope": "read_only",
                        "recommended": dict(plan.get("knowledge_choice") or {}).get("recommended"),
                        "options": list(dict(plan.get("knowledge_choice") or {}).get("options") or []),
                    },
                    "pending_clarification": {
                        "unresolved_slots": [
                            {
                                "name": "knowledge_strategy",
                                "choices": list(dict(plan.get("knowledge_choice") or {}).get("options") or []),
                            }
                        ]
                    },
                    "ui_controls": [
                        {
                            "type": "choice",
                            "name": "knowledge_strategy",
                            "recommended_choice": dict(plan.get("knowledge_choice") or {}).get("recommended"),
                            "choices": list(dict(plan.get("knowledge_choice") or {}).get("options") or []),
                        }
                    ],
                    "route_decision": {
                        "route": "unreal_capability",
                        "execution_route": "unreal.knowledge_choice",
                        "host": "unreal",
                        "intent_category": "unreal_partial_sight",
                        "operation_mode": "plan",
                        "mutation_scope": "read_only",
                        "requires_dcc_connection": True,
                        "requires_confirmation": True,
                    },
                },
            )
        if status == "capability_acquisition_required":
            emit("approval", "Capability acquisition plan is ready; no code or Unreal assets were changed")
            return EngineResult(
                action="clarify",
                label="Unreal Capability Plan",
                text=render_unreal_feature_plan(plan),
                metadata={
                    "engine_path": "unreal_live_bridge_capability_plan",
                    "result_type": "unreal_feature_capability_plan_approval",
                    "plan": plan,
                    "confirmation_request": {
                        "operation": "unreal_capability_acquisition_plan",
                        "risk_level": "high",
                        "mutation_scope": "bridge_code_then_unreal_assets",
                        "target_asset": plan.get("target_asset"),
                        "missing_capabilities": plan.get("missing_capabilities") or [],
                    },
                    "route_decision": {
                        "route": "unreal_capability",
                        "execution_route": "unreal.capability_acquisition_pipeline",
                        "host": "unreal",
                        "intent_category": "unreal_capability_acquisition_planning",
                        "operation_mode": "plan",
                        "mutation_scope": "read_only",
                        "requires_dcc_connection": True,
                        "requires_confirmation": True,
                    },
                },
            )
        if status == "semantic_task_repair_required":
            emit(
                "validation",
                "Focused task verification found repair work; no Unreal assets were changed",
            )
            return EngineResult(
                action="clarify",
                label="Unreal Task Repair",
                text=render_unreal_feature_plan(plan),
                metadata={
                    "engine_path": "unreal_live_bridge_task_repair",
                    "result_type": "unreal_feature_task_repair_required",
                    "plan": plan,
                    "route_decision": {
                        "route": "unreal_capability",
                        "execution_route": "unreal.task_repair",
                        "host": "unreal",
                        "intent_category": "unreal_task_alignment_repair",
                        "operation_mode": "plan",
                        "mutation_scope": "read_only",
                        "requires_dcc_connection": True,
                        "requires_confirmation": False,
                    },
                },
            )
        if status == "implementation_spec_incomplete":
            emit(
                "planning",
                "Detailed task plan is ready; project-specific inputs remain unresolved",
            )
            return EngineResult(
                action="clarify",
                label="Unreal Detailed Plan",
                text=render_unreal_feature_plan(plan),
                metadata={
                    "engine_path": "unreal_live_bridge_detailed_plan",
                    "result_type": "unreal_feature_plan_resolution_required",
                    "plan": plan,
                    "route_decision": {
                        "route": "unreal_capability",
                        "execution_route": "unreal.resolve_plan_inputs",
                        "host": "unreal",
                        "intent_category": "unreal_feature_input_resolution",
                        "operation_mode": "plan",
                        "mutation_scope": "read_only",
                        "requires_dcc_connection": True,
                        "requires_confirmation": False,
                    },
                },
            )
        if status != "approval_ready":
            return EngineResult(
                action="error",
                label="Unreal Feature Planning",
                text=render_unreal_feature_plan(plan),
                metadata={
                    "engine_path": "unreal_live_bridge_fast_path",
                    "result_type": "unreal_feature_plan_evidence_failed",
                    "plan": plan,
                },
            )
        emit("approval", "Implementation plan is ready; no Unreal assets were changed")
        return EngineResult(
            action="clarify",
            label="Unreal Feature Plan",
            text=render_unreal_feature_plan(plan),
            metadata={
                "engine_path": "unreal_live_bridge_fast_path",
                "result_type": "unreal_feature_plan_approval",
                "plan": plan,
                "confirmation_request": {
                    "operation": "unreal_feature_plan",
                    "risk_level": "high",
                    "mutation_scope": "unreal_assets",
                    "target_asset": plan.get("target_asset"),
                    "affected_assets": plan.get("affected_assets") or [],
                },
                "route_decision": {
                    "route": "unreal_capability",
                    "execution_route": "unreal.capability_pipeline",
                    "host": "unreal",
                    "intent_category": "unreal_feature_planning",
                    "operation_mode": "plan",
                    "mutation_scope": "read_only",
                    "requires_dcc_connection": True,
                },
            },
        )

    if is_direct_unreal_blueprint_inspection(context.text):
        emit("unreal_bridge", "Calling Blueprint inspection through the live Unreal bridge")
        result = inspect_live_unreal_blueprint(context.text)
        if not result.get("ok"):
            return EngineResult(
                action="error",
                label="Unreal Blueprint Inspection",
                text="Live Unreal Blueprint inspection failed; no project assets were changed.",
                metadata={
                    "engine_path": "unreal_live_bridge_fast_path",
                    "result_type": "unreal_blueprint_inspection_failed",
                    **result,
                },
            )
        return EngineResult(
            action="answer",
            label="Unreal Blueprint Inspection",
            text=render_unreal_blueprint_inspection(
                dict(result.get("evidence") or {}),
                float(result.get("bridge_seconds") or 0.0),
            ),
            metadata={
                "engine_path": "unreal_live_bridge_fast_path",
                "result_type": "unreal_blueprint_inspection",
                **result,
            },
        )
    return None
