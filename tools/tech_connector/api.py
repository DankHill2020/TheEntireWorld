"""Headless public API for licensed Tech Connector function access.

This module is intentionally UI-free. It is the supported Python entry point
for scripts, services, tests, and future local/hosted API servers that need to
use Tech Connector capabilities without starting the Qt desktop application.
"""

from __future__ import annotations

from tech_connector.services.prompt.planning_budget import bounded_planning
from tech_connector.services.prompt.planning_progress import report_planning

import importlib
import inspect
import json
import re
import sys
import time
from dataclasses import asdict, dataclass, is_dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from tech_connector.licensing.context import LicensingContext
from tech_connector.models.constants import APP_DIR, APP_ROOT, APP_VERSION
from tech_connector.router.command_router import CommandRouter
from tech_connector.services.action_execution_engine import (
    ActionExecutionEngine,
    ExecutionContext,
    default_action_handler_registry,
)
from tech_connector.services.action_planner_service import plan_prompt_to_action_graph, workflow_plan_from_action_graph
from tech_connector.services.api_feature_registry_service import (
    APIFeatureDescriptor,
    APIFeatureRegistry,
)
from tech_connector.services.conversation_workspace_service import compatibility_snapshot
from tech_connector.services.license_entitlement_service import (
    LICENSE_TOKEN_PREFIX,
    LicenseEntitlement,
    entitlement_from_signed_evaluation,
    entitlement_status_from_entitlement,
    entitlement_status_row,
    verify_entitlement,
)
from tech_connector.services.llm_request_queue_service import (
    cancel_llm_request as _cancel_llm_request,
    llm_request_queue_snapshot as _llm_request_queue_snapshot,
)
from tech_connector.services.project_validation_intent_service import classify_validation_intent
from tech_connector.services.project_intelligence_service import (
    ProjectIntelligenceStore,
    accessibility_profile as _project_accessibility_profile,
    build_change_preview as _build_project_change_preview,
    build_context_snapshot as _build_project_context_snapshot,
    build_creative_direction_profile as _build_creative_direction_profile,
    build_project_intelligence_dashboard as _build_project_intelligence_dashboard,
    build_review_packet as _build_project_review_packet,
    compare_context_snapshots as _compare_project_context_snapshots,
    creative_consistency_report as _creative_consistency_report,
    explain_capability as _explain_project_capability,
    first_hour_onboarding as _first_hour_onboarding,
    group_project_health_findings as _group_project_health_findings,
    plan_outcome_workflow as _plan_project_outcome_workflow,
    understand_intent as _understand_project_intent,
)
from tech_connector.services.prompt.prompt_resource_orchestration_service import (
    build_resource_orchestration_plan,
)
from tech_connector.services.reasoning.request_frame_service import analyze_request_frame
from tech_connector.services.settings_service import load_settings
from tech_connector.services.tool_discovery_service import list_internal_functions
from tech_connector.services.usage_provenance_service import (
    apply_python_provenance,
    build_usage_tag,
    write_project_provenance_marker,
)
from tech_connector.services.validation_planner_service import plan_validation_for_paths
from tech_connector.services.workflow_codegen_service import generate_pipeline_code_from_graph


DCC_API_ALIASES: dict[str, dict[str, str]] = {
    "maya": {
        "create_rig_mapping": "maya_tools.Rigging.mocap.setup_hik.create_rig_mapping",
        "create_rig_from_mapping": "maya_tools.Rigging.create_rig.create_rig_from_mapping",
        "create_rig": "maya_tools.Rigging.create_rig.create_rig_from_mapping",
        "transfer_fbx_animation_to_control_rig": "maya_tools.Rigging.mocap.fbx_to_control_rig.transfer_fbx_animation_to_control_rig",
        "transfer_fbx_animation_dialog": "maya_tools.Rigging.mocap.fbx_to_control_rig.transfer_fbx_animation_dialog",
    },
    "unreal": {
        "find_asset_path_by_name": "unreal_tools.assets.find_asset_path_by_name",
        "find_assets": "unreal_tools.assets.find_asset_path_by_name",
    },
}

_DEFAULT_UI_WINDOW: Any | None = None


def register_default_ui_window(window: Any | None) -> None:
    global _DEFAULT_UI_WINDOW
    _DEFAULT_UI_WINDOW = window


def get_default_ui_window() -> Any | None:
    return _DEFAULT_UI_WINDOW

API_VERSION = "2.0"
API_SCHEMA = "tech_connector.api.v2"


def unreal_api_index_status(version: str = "5.8") -> dict[str, Any]:
    """Return canonical Unreal API index location, provenance and record count.

    The checked-in official documentation cache is always reported separately
    from optional live reflection so callers do not confuse a missing
    project-local SQLite database with a missing Unreal API index.
    """
    from tech_connector.services.unreal.unreal_api_index_service import (
        unreal_api_index_status as _status,
    )

    return _status(version)


def dcc_api_status(host: str = "") -> dict[str, Any]:
    """Return native-reference, wrapper and operation health for DCC hosts."""
    from tech_connector.services.dcc_api_health_service import (
        dcc_api_health_status,
        dcc_api_host_status,
    )

    return dcc_api_host_status(host) if str(host or "").strip() else dcc_api_health_status()


def industry_readiness_report(*, refresh: bool = False) -> dict[str, Any]:
    """Return the shared Engine, DCC, FX, qualification, and performance assessment."""
    from tech_connector.game_engine.integration.industry_readiness_report_service import (
        build_industry_readiness_report,
    )

    return build_industry_readiness_report(refresh=refresh)


def gpu_compute_capabilities(*, probe_device: bool = True) -> dict[str, Any]:
    """Return qualified GPU solver stages, presets, limits, and optional device health."""
    from tech_connector.game_engine.runtime.tc_gpu_compute_service import (
        gpu_compute_capabilities as _capabilities,
    )

    return _capabilities(probe_device=probe_device)


def fx_debugger_capabilities() -> dict[str, Any]:
    """Return native FX preview, inspection, profiling, and breakpoint support."""
    from tech_connector.game_engine.runtime.tc_fx_debugger_service import (
        fx_debugger_capabilities as _capabilities,
    )

    return _capabilities()


def debug_effect_properties(
    properties: Mapping[str, Any],
    *,
    frame_count: int = 60,
    frame_rate: float = 60.0,
    breakpoints: Iterable[Mapping[str, Any]] = (),
    particle_limit: int = 256,
    capture_every: int = 1,
    backend_order: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Trace authored effect properties through the same runtime used by Garden."""
    from tech_connector.game_engine.runtime.tc_fx_debugger_service import (
        run_fx_debug_session,
    )

    return run_fx_debug_session(
        properties,
        frame_count=frame_count,
        frame_rate=frame_rate,
        breakpoints=breakpoints,
        particle_limit=particle_limit,
        capture_every=capture_every,
        backend_order=backend_order,
    )


def inspect_effect_particles(
    debug_session: Mapping[str, Any],
    *,
    frame: int = -1,
    emitter_id: str = "",
    attributes: Sequence[str] = (),
    limit: int = 256,
) -> dict[str, Any]:
    """Filter particle attributes from a native FX debug-session capture."""
    from tech_connector.game_engine.runtime.tc_fx_debugger_service import (
        inspect_fx_particles,
    )

    return inspect_fx_particles(
        debug_session,
        frame=frame,
        emitter_id=emitter_id,
        attributes=attributes,
        limit=limit,
    )


def qualify_fx_authoring(
    source_root: str | Path, output_directory: str | Path,
) -> dict[str, Any]:
    """Qualify native FX traces, inspection, profiling, and breakpoints."""
    from tech_connector.game_engine.integration.fx_authoring_qualification_service import (
        qualify_fx_authoring as _qualify,
    )

    return _qualify(source_root, output_directory)


from tech_connector.services._api_characters import (
    qualify_character_production as qualify_character_production,
    qualify_default_character as qualify_default_character,
    build_default_character_native_cache as build_default_character_native_cache,
    character_surface_material_profile as character_surface_material_profile,
    evaluate_character_surface_material_profile as evaluate_character_surface_material_profile,
    resolve_character_surface_material_lod as resolve_character_surface_material_lod,
    plan_character_surface_bindings as plan_character_surface_bindings,
    validate_character_surface_bindings as validate_character_surface_bindings,
    facial_corrective_joint_rig as facial_corrective_joint_rig,
    evaluate_facial_corrective_joint_rig as evaluate_facial_corrective_joint_rig,
    calibrate_facial_corrective_joint_rig as calibrate_facial_corrective_joint_rig,
    evaluate_facial_performance as evaluate_facial_performance,
    compile_facial_evaluation_plan as compile_facial_evaluation_plan,
    resolve_facial_control_interactions as resolve_facial_control_interactions,
    solve_eye_gaze as solve_eye_gaze,
    evaluate_eye_gaze_controls as evaluate_eye_gaze_controls,
    solve_tongue_oral_contact as solve_tongue_oral_contact,
    evaluate_eye_pupil_adaptation as evaluate_eye_pupil_adaptation,
    facial_expression_controls as facial_expression_controls,
    build_facial_dcc_transfer_package as build_facial_dcc_transfer_package,
    validate_facial_dcc_transfer_package as validate_facial_dcc_transfer_package,
    build_facial_dcc_application_plan as build_facial_dcc_application_plan,
    verify_facial_dcc_readback as verify_facial_dcc_readback,
)


def unreal_parity_scorecard(
    source_root: str | Path,
    *,
    unreal_reference: str = "5.8",
    evidence_directory: str | Path | None = None,
    playable_project_receipt: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return strict, evidence-backed progress toward the pinned Unreal baseline."""
    from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
        build_unreal_parity_scorecard,
        load_latest_playable_project_qualification,
        load_parity_evidence,
    )

    evidence_root = (
        Path(evidence_directory).expanduser().resolve()
        if evidence_directory is not None
        else Path(source_root).expanduser().resolve() / ".tech_connector" / "qualification"
    )
    evidence = load_parity_evidence(evidence_root)
    if playable_project_receipt is None:
        playable_project_receipt = load_latest_playable_project_qualification(
            source_root, evidence_root,
        ) or None
    return build_unreal_parity_scorecard(
        source_root,
        unreal_reference=unreal_reference,
        receipts=evidence,
        playable_project_receipt=playable_project_receipt,
    )


def unreal_parity_readiness(
    source_root: str | Path,
    *,
    unreal_reference: str = "5.8",
    evidence_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Return current parity plus exact prompt-accessible gate closure steps."""
    from tech_connector.game_engine.integration.unreal_parity_readiness_service import (
        assess_unreal_parity_readiness,
    )

    return assess_unreal_parity_readiness(
        source_root,
        unreal_reference=unreal_reference,
        evidence_directory=evidence_directory,
    )


from tech_connector.services._api_qualification import (
    qualify_prompt_context_parity as qualify_prompt_context_parity,
    qualify_code_edit_prompt_reliability as qualify_code_edit_prompt_reliability,
    qualify_local_model_parity as qualify_local_model_parity,
    qualify_native_editor_undo_recovery as qualify_native_editor_undo_recovery,
    qualify_native_editor_viewport as qualify_native_editor_viewport,
    qualify_native_editor_assets as qualify_native_editor_assets,
    qualify_native_editor_specialized_editors as qualify_native_editor_specialized_editors,
    qualify_native_editor_accessibility as qualify_native_editor_accessibility,
    qualify_native_editor_comparative_tasks as qualify_native_editor_comparative_tasks,
    qualify_prompt_multistep_recovery as qualify_prompt_multistep_recovery,
    qualify_cloud_model_parity as qualify_cloud_model_parity,
    preview_cloud_model_parity as preview_cloud_model_parity,
    qualify_animation_physics_runtime as qualify_animation_physics_runtime,
    qualify_animation_runtime_parity as qualify_animation_runtime_parity,
    qualify_audio_ui_runtime_parity as qualify_audio_ui_runtime_parity,
    qualify_world_ai_runtime_parity as qualify_world_ai_runtime_parity,
    qualify_content_production as qualify_content_production,
    qualify_rendering_runtime_parity as qualify_rendering_runtime_parity,
    qualify_production_save_recovery_parity as qualify_production_save_recovery_parity,
    qualify_production_asset_pipeline_parity as qualify_production_asset_pipeline_parity,
    qualify_production_profiling_parity as qualify_production_profiling_parity,
    qualify_production_large_world_parity as qualify_production_large_world_parity,
    qualify_production_shipping_parity as qualify_production_shipping_parity,
    qualify_template_task_parity as qualify_template_task_parity,
    device_template_target_contract as device_template_target_contract,
    qualify_device_template_matrix as qualify_device_template_matrix,
    qualify_template_visual_performance as qualify_template_visual_performance,
    qualify_production_soak_golden as qualify_production_soak_golden,
    qualify_production_renderer_parity as qualify_production_renderer_parity,
    qualify_physics_runtime_parity as qualify_physics_runtime_parity,
)


from tech_connector.services._api_player import (
    build_runtime_player as build_runtime_player,
    build_android_debug_apk as build_android_debug_apk,
    build_android_debug_app_bundle as build_android_debug_app_bundle,
    qualify_android_runtime as qualify_android_runtime,
    qualify_android_apk as qualify_android_apk,
    qualify_android_app_bundle as qualify_android_app_bundle,
    qualify_web_runtime as qualify_web_runtime,
    qualify_web_browser_matrix as qualify_web_browser_matrix,
    assess_runtime_platform_matrix as assess_runtime_platform_matrix,
    qualify_networked_runtime as qualify_networked_runtime,
    qualify_fighting_rollback_runtime as qualify_fighting_rollback_runtime,
    qualify_multiplayer_session_continuity as qualify_multiplayer_session_continuity,
    qualify_combat_replication_runtime as qualify_combat_replication_runtime,
    temporal_debug_capture as temporal_debug_capture,
    temporal_debug_query as temporal_debug_query,
    temporal_debug_rewind as temporal_debug_rewind,
    temporal_debug_why as temporal_debug_why,
    temporal_debug_frame as temporal_debug_frame,
    inspect_network_replication as inspect_network_replication,
    temporal_debug_memory as temporal_debug_memory,
    export_temporal_debug_capture as export_temporal_debug_capture,
    clear_temporal_debug_capture as clear_temporal_debug_capture,
    qualify_temporal_debug_runtime as qualify_temporal_debug_runtime,
    capture_local_crash_report as capture_local_crash_report,
    create_symbol_manifest as create_symbol_manifest,
    qualify_crash_reporting_runtime as qualify_crash_reporting_runtime,
    create_release_channel_manifest as create_release_channel_manifest,
    release_update_decision as release_update_decision,
    qualify_release_channel_runtime as qualify_release_channel_runtime,
    qualify_template_runtime_contracts as qualify_template_runtime_contracts,
    qualify_combat_templates as qualify_combat_templates,
    create_template_playtest_campaign as create_template_playtest_campaign,
    create_combat_playtest_campaign as create_combat_playtest_campaign,
    create_template_playtest_session as create_template_playtest_session,
    evaluate_template_playtests as evaluate_template_playtests,
    evaluate_combat_playtests as evaluate_combat_playtests,
    qualify_renderer_visibility_runtime as qualify_renderer_visibility_runtime,
    qualify_cpu_skinning_runtime as qualify_cpu_skinning_runtime,
    qualify_gpu_morph_runtime as qualify_gpu_morph_runtime,
    close_animation_physics_parity_gates as close_animation_physics_parity_gates,
    qualify_packaged_multi_client_transport as qualify_packaged_multi_client_transport,
    qualify_packaged_network_scale as qualify_packaged_network_scale,
    qualify_packaged_client_reconnect as qualify_packaged_client_reconnect,
    qualify_packaged_impaired_transport as qualify_packaged_impaired_transport,
    qualify_packaged_session_travel as qualify_packaged_session_travel,
    create_shipping_package_manifest as create_shipping_package_manifest,
    sign_windows_shipping_package as sign_windows_shipping_package,
    verify_shipping_package as verify_shipping_package,
    stage_shipping_package_update as stage_shipping_package_update,
    apply_staged_shipping_update as apply_staged_shipping_update,
    rollback_shipping_update as rollback_shipping_update,
)


def _normalize_host(value: str) -> str:
    return str(value or "").strip().lower().replace(" ", "_")


def _normalize_api_name(value: str) -> str:
    return str(value or "").strip().lower().replace("-", "_").replace(" ", "_")


class _WorkflowPlanView:
    def __init__(self, plan: dict[str, Any]) -> None:
        self._plan = plan

    def manifest_data_links(self) -> list[dict[str, str]]:
        links: list[dict[str, str]] = []
        for item in self._plan.get("data_links") or []:
            from_step = int(item.get("from_step") or 0)
            to_step = int(item.get("to_step") or 0)
            if not from_step or not to_step:
                continue
            links.append(
                {
                    "from": f"step{from_step}.{item.get('from_output') or 'result'}",
                    "to": f"step{to_step}.{item.get('to_input') or 'value'}",
                }
            )
        return links

    def manifest_flow_links(self) -> list[dict[str, str]]:
        links: list[dict[str, str]] = []
        for item in self._plan.get("flow_links") or []:
            from_step = int(item.get("from_step") or 0)
            to_step = int(item.get("to_step") or 0)
            if from_step and to_step:
                links.append({"from": f"step{from_step}", "to": f"step{to_step}"})
        return links


@dataclass(frozen=True)
class APIResult:
    ok: bool
    result: Any = None
    error: str = ""
    entitlement: dict[str, Any] | None = None
    provenance: dict[str, Any] | None = None
    error_detail: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if not self.ok and self.error and not self.error_detail:
            object.__setattr__(self, "error_detail", _classify_api_error(self.error))

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "result": self.result,
            "error": self.error,
            "error_detail": self.error_detail or {},
            "entitlement": self.entitlement or {},
            "provenance": self.provenance or {},
        }

    def unwrap(self) -> Any:
        """Return the result or raise a structured exception for simple scripts."""
        if self.ok:
            return self.result
        detail = self.error_detail or _classify_api_error(self.error)
        raise TechConnectorAPIError(
            str(detail.get("message") or self.error or "Tech Connector API request failed."),
            code=str(detail.get("code") or "api_error"),
            retryable=bool(detail.get("retryable")),
            suggestion=str(detail.get("suggestion") or ""),
        )

    def __bool__(self) -> bool:
        return self.ok


class TechConnectorAPIError(RuntimeError):
    """Exception raised by :meth:`APIResult.unwrap` with machine-readable context."""

    def __init__(
        self, message: str, *, code: str = "api_error", retryable: bool = False,
        suggestion: str = "",
    ) -> None:
        super().__init__(message)
        self.code = str(code)
        self.retryable = bool(retryable)
        self.suggestion = str(suggestion)


def _classify_api_error(message: str) -> dict[str, Any]:
    text = str(message or "Tech Connector API request failed.").strip()
    lowered = text.casefold()
    code = "internal_error"
    retryable = False
    suggestion = "Review the error and retry with valid inputs."
    if any(token in lowered for token in ("license", "permission", "approved=true", "not entitled")):
        code = "permission_denied"
        suggestion = "Verify entitlement or explicitly approve the requested mutation."
    elif any(token in lowered for token in ("not found", "unknown api", "unknown reasoning", "unknown asset", "unknown kingdom", "unknown feature", "unknown operation")):
        code = "not_found"
        suggestion = "Use API discovery to confirm the feature, operation, tool, or asset identifier."
    elif any(token in lowered for token in ("must not be empty", "required", "invalid", "unsupported", "choose one of")):
        code = "invalid_argument"
        suggestion = "Inspect the operation help and correct the supplied arguments."
    elif any(token in lowered for token in ("offline", "unavailable", "timed out", "timeout", "connection")):
        code = "temporarily_unavailable"
        retryable = True
        suggestion = "Check provider or bridge status, then retry the request."
    return {
        "schema": f"{API_SCHEMA}.error",
        "code": code,
        "message": text,
        "retryable": retryable,
        "suggestion": suggestion,
    }


def _serialize_public_value(value: Any) -> Any:
    """Convert runtime records into JSON-safe public API values."""
    if is_dataclass(value):
        return _serialize_public_value(asdict(value))
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {
            str(key): _serialize_public_value(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set)):
        return [_serialize_public_value(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


class AIAPINamespace:
    """Simple, provider-neutral model discovery, routing, and generation."""

    def __init__(self, api: "TechConnectorHeadlessAPI") -> None:
        self._api = api

    def _resolve(self, model: str, depth: str):
        from tech_connector.services.code_prompt_profile_service import (
            PROMPT_DEPTHS, openai_execution_options, preferred_openai_model,
        )
        from tech_connector.services.llm_router_service import resolve_llm_provider_route
        from tech_connector.services.model_provider_service import provider_for_model

        depth = str(depth or "balanced").strip().lower()
        if depth not in PROMPT_DEPTHS:
            raise ValueError(
                f"Unknown AI depth '{depth}'. Choose one of: {', '.join(PROMPT_DEPTHS)}."
            )
        selected = str(
            model or self._api.settings.get("model")
            or self._api.settings.get("cloud_provider_model")
            or self._api.settings.get("general_model")
            or "ollama:qwen3.5:4b"
        ).strip()
        selected_name = selected.partition(":")[2].lower()
        if (
            provider_for_model(selected) == "openai"
            and bool(self._api.settings.get("auto_select_openai_model_by_depth", True))
            and (
                not selected_name
                or selected_name.startswith(("gpt-6", "gpt-5.6", "gpt-5.3-codex"))
            )
        ):
            selected = "openai:" + preferred_openai_model(depth)
        route_settings = dict(self._api.settings)
        route_settings["code_prompt_depth"] = depth
        route = resolve_llm_provider_route(selected, route_settings)
        options = openai_execution_options({"depth": depth})
        options["store"] = bool(self._api.settings.get("openai_store_responses", True))
        return selected, depth, route, options

    @staticmethod
    def _public_route(route: Any) -> dict[str, Any]:
        return {
            "provider": str(route.provider),
            "model": str(route.model),
            "cloud_active": bool(route.cloud_active),
            "transport": str(
                route.transport or ("local" if not route.cloud_active else "api_key")
            ),
        }

    def models(self) -> APIResult:
        """List safe provider metadata and available model identifiers."""
        try:
            from tech_connector.services.model_provider_service import (
                PROVIDER_ORDER, PROVIDERS, models_for_provider, provider_api_key,
                provider_has_credentials,
            )
            entitlement = self._api._require_unlocked()
            cached = dict(self._api.settings.get("provider_model_catalog") or {})
            providers = [
                {
                    "id": provider_id,
                    "name": PROVIDERS[provider_id].display_name,
                    "connected": bool(
                        provider_has_credentials(provider_id, probe_account=False)
                        or provider_api_key(provider_id, self._api.settings)
                    ),
                    "local": provider_id == "ollama",
                    "models": list(models_for_provider(provider_id, cached)),
                    "setup_url": PROVIDERS[provider_id].setup_url,
                }
                for provider_id in PROVIDER_ORDER
            ]
            return APIResult(True, {
                "schema": f"{API_SCHEMA}.ai_models",
                "providers": providers,
                "depths": ["fast", "balanced", "deep", "maximum"],
                "source_mode": self._api.settings.get(
                    "model_source_mode", "auto_with_local_fallback"
                ),
            }, entitlement=entitlement.to_dict())
        except Exception as exc:
            return APIResult(False, error=str(exc))

    def local_recommendation(self) -> APIResult:
        """Describe the hardware-aware local model lanes without changing state."""
        try:
            from tech_connector.services.local_model_optimizer_service import (
                recommend_local_models,
            )
            from tech_connector.services.ollama_service import installed_ollama_models

            entitlement = self._api._require_unlocked()
            recommendation = recommend_local_models(installed_ollama_models())
            return APIResult(
                True,
                {
                    "schema": f"{API_SCHEMA}.ai_local_recommendation",
                    **recommendation,
                },
                entitlement=entitlement.to_dict(),
            )
        except Exception as exc:
            return APIResult(False, error=str(exc))

    def benchmark_local(
        self,
        *,
        model: str = "",
        prompt: str = "",
        num_predict: int = 128,
        num_ctx: int = 4096,
        timeout: int = 300,
    ) -> APIResult:
        """Measure a local Ollama model with a small deterministic speed probe."""
        try:
            from tech_connector.services.local_model_optimizer_service import (
                benchmark_local_model,
                recommend_local_models,
            )
            from tech_connector.services.ollama_service import installed_ollama_models

            entitlement = self._api._require_unlocked()
            installed = installed_ollama_models()
            recommendation = recommend_local_models(installed)
            selected = str(model or recommendation["active"]["general"])
            metrics = benchmark_local_model(
                selected,
                prompt=str(prompt or "Write a concise Python function that groups paths by extension."),
                num_predict=num_predict,
                num_ctx=num_ctx,
                timeout=timeout,
            )
            return APIResult(
                True,
                {"schema": f"{API_SCHEMA}.ai_local_benchmark", **metrics},
                entitlement=entitlement.to_dict(),
                provenance=self._api._tag(
                    entitlement, operation="ai.benchmark_local"
                ),
            )
        except Exception as exc:
            return APIResult(False, error=str(exc))

    def route(self, *, model: str = "", depth: str = "balanced") -> APIResult:
        """Preview the exact credential-free route used for generation."""
        try:
            entitlement = self._api._require_unlocked()
            selected, depth, route, options = self._resolve(model, depth)
            return APIResult(True, {
                "schema": f"{API_SCHEMA}.ai_route",
                "requested_model": selected,
                "depth": depth,
                "route": self._public_route(route),
                "options": options if route.provider == "openai" else {},
            }, entitlement=entitlement.to_dict())
        except Exception as exc:
            return APIResult(False, error=str(exc))

    def generate(
        self, prompt: str, *, system: str = "", model: str = "",
        depth: str = "balanced", response_format: dict[str, Any] | str | None = None,
        options: dict[str, Any] | None = None, timeout: int = 120,
        allow_local_fallback: bool = False,
    ) -> APIResult:
        """Generate text with one stable, inspectable provider route."""
        try:
            from tech_connector.services.llm_router_service import generate_llm_response
            if not str(prompt or "").strip():
                raise ValueError("prompt must not be empty")
            entitlement = self._api._require_unlocked()
            selected, depth, route, defaults = self._resolve(model, depth)
            effective_options = dict(defaults if route.provider == "openai" else {})
            effective_options.update(dict(options or {}))
            text = generate_llm_response(
                route.model, str(prompt), system=str(system or ""),
                response_format=response_format, options=effective_options,
                timeout=max(1, int(timeout)), provider_route=route,
                allow_cloud_fallback=bool(allow_local_fallback),
            )
            return APIResult(True, {
                "schema": f"{API_SCHEMA}.ai_response",
                "text": text,
                "requested_model": selected,
                "depth": depth,
                "route": self._public_route(route),
            }, entitlement=entitlement.to_dict(),
                provenance=self._api._tag(entitlement, operation="ai.generate"))
        except Exception as exc:
            return APIResult(False, error=str(exc))

class ReasoningRuntimeNamespace:
    """Public access to the shared Tech Connector reasoning runtime."""

    def __init__(self, api: "TechConnectorHeadlessAPI") -> None:
        self._api = api
        self._kernel = None

    def _kernel_instance(self):
        if self._kernel is None:
            from reasoning_runtime import ReasoningKernel
            from tech_connector.adapters.domain_package import TechConnectorDomainPackage

            kernel = self._api.runtime_kernel
            if kernel is None:
                kernel = ReasoningKernel()
                kernel.install(
                    TechConnectorDomainPackage(
                        command_router=self._api.command_router,
                        project_root=self._api.project_root,
                        settings=self._api.settings,
                    )
                )
            for runtime_package in self._api.runtime_packages:
                kernel.install(runtime_package)
            self._kernel = kernel
        return self._kernel

    def _request_context(
        self,
        prompt: str,
        context: dict[str, Any] | None = None,
    ):
        from reasoning_runtime.engine.request_context import (
            RequestContext,
            sanitize_prompt_context,
        )

        payload = dict(context or {})
        extras = dict(payload.pop("extras", {}) or {})
        thread = payload.pop("thread", payload.pop("messages", None))
        if thread is not None:
            extras["conversation_history"] = thread
        interaction_surface = str(payload.pop("interaction_surface", "") or "")
        surface_alias = str(payload.pop("surface", "") or "")
        if not payload.get("active_tab"):
            payload["active_tab"] = interaction_surface or surface_alias or "API"

        known_fields = {
            "active_tab",
            "current_file_path",
            "open_file_paths",
            "selection_text",
            "project_roots",
            "attached_images",
            "model",
            "index_state",
        }
        for key in list(payload):
            if key not in known_fields:
                extras[key] = payload.pop(key)

        roots = payload.get("project_roots")
        if roots is None:
            roots = _project_roots(self._api.project_root, self._api.settings)
        model = str(
            payload.get("model")
            or self._api.settings.get("model")
            or self._api.settings.get("general_model")
            or ""
        )
        return RequestContext(
            text=str(prompt or ""),
            active_tab=str(payload.get("active_tab") or "API"),
            current_file_path=str(payload.get("current_file_path") or ""),
            open_file_paths=tuple(str(item) for item in payload.get("open_file_paths") or ()),
            selection_text=str(payload.get("selection_text") or ""),
            project_roots=tuple(str(item) for item in roots or ()),
            attached_images=tuple(str(item) for item in payload.get("attached_images") or ()),
            model=model,
            index_state=str(payload.get("index_state") or "unknown"),
            extras=sanitize_prompt_context(extras),
        )

    @staticmethod
    def _adapter_counts(kernel) -> dict[str, int]:
        return {
            "context": len(kernel.context_adapters),
            "reasoning": len(kernel.reasoning_adapters),
            "capability": len(kernel.capability_bridges),
            "validation": len(kernel.validation_contracts),
            "evidence": len(kernel.evidence_policies),
            "escalation": len(kernel.escalation_policies),
            "code_intelligence": len(kernel.code_intelligence_adapters),
            "code_understanding": len(kernel.code_understanding_providers),
            "rules": len(kernel.rule_providers),
            "knowledge_sources": len(kernel.knowledge_sources),
            "index_providers": len(kernel.index_providers),
            "symbol_lookup_providers": len(kernel.symbol_lookup_providers),
            "action_planners": len(kernel.action_planners),
            "reasoning_layers": len(kernel.reasoning_pipeline.layers),
        }

    def capabilities(self) -> dict[str, Any]:
        entitlement = self._api._require_unlocked()
        kernel = self._kernel_instance()
        feature_manifest = self._api.features.manifest()
        return {
            "schema": f"{API_SCHEMA}.capabilities",
            "api_version": API_VERSION,
            "features": [
                feature["feature_id"]
                for feature in feature_manifest["features"]
                if feature["available"]
            ],
            "feature_manifest": feature_manifest,
            "adapter_counts": self._adapter_counts(kernel),
            "dcc_hosts": sorted(self._api.dcc.__dict__.keys() - {"_api"}),
            "entitlement": entitlement.to_dict(),
        }

    def snapshot(
        self,
        prompt: str = "",
        *,
        context: dict[str, Any] | None = None,
    ) -> APIResult:
        try:
            entitlement = self._api._require_unlocked()
            kernel = self._kernel_instance()
            result = kernel.run(str(prompt or ""))
            return APIResult(
                ok=bool(result.ok),
                result={
                    "schema": f"{API_SCHEMA}.reasoning_snapshot",
                    "request_context": _serialize_public_value(
                        self._request_context(prompt, context)
                    ),
                    "runtime": _serialize_public_value(result),
                },
                error="" if result.ok else "Runtime preconditions did not pass.",
                entitlement=entitlement.to_dict(),
            )
        except Exception as exc:
            return APIResult(ok=False, error=str(exc))

    def prepare(
        self,
        prompt: str,
        *,
        context: dict[str, Any] | None = None,
    ) -> APIResult:
        try:
            from reasoning_runtime import RuntimeRequestPreparation

            entitlement = self._api._require_unlocked()
            prepared, result = RuntimeRequestPreparation(
                self._kernel_instance()
            ).prepare(self._request_context(prompt, context))
            return APIResult(
                ok=bool(result.ok),
                result={
                    "schema": f"{API_SCHEMA}.prepared_request",
                    "context": _serialize_public_value(prepared),
                    "runtime": _serialize_public_value(result),
                },
                error="" if result.ok else "Runtime preconditions did not pass.",
                entitlement=entitlement.to_dict(),
            )
        except Exception as exc:
            return APIResult(ok=False, error=str(exc))

    def run(
        self,
        prompt: str,
        *,
        context: dict[str, Any] | None = None,
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
        activity_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> APIResult:
        try:
            from tech_connector.engine.request_engine import RequestEngine

            entitlement = self._api._require_unlocked()
            progress_events: list[dict[str, Any]] = []
            activity_events: list[dict[str, Any]] = []

            def capture_progress(event) -> None:
                payload = _serialize_public_value(event)
                progress_events.append(payload)
                if progress_callback is not None:
                    progress_callback(payload)

            def capture_activity(event) -> None:
                payload = _serialize_public_value(event)
                activity_events.append(payload)
                if activity_callback is not None:
                    activity_callback(payload)

            engine = RequestEngine(
                progress=capture_progress,
                activity=capture_activity,
                runtime_kernel=self._kernel_instance(),
            )
            response = engine.process(self._request_context(prompt, context))
            response_payload = _serialize_public_value(response)
            ok = str(response.action or "").lower() not in {"error", "failed"}
            production_readiness = dict(
                (response.metadata or {}).get("production_readiness") or {}
            )
            runtime_metadata = dict(
                (response.metadata or {}).get("reasoning_runtime") or {}
            )
            if production_readiness:
                runtime_metadata["production_readiness"] = production_readiness
            tag = self._api._tag(entitlement, operation="reasoning.run")
            return APIResult(
                ok=ok,
                result={
                    "schema": f"{API_SCHEMA}.reasoning_response",
                    "response": response_payload,
                    "progress": progress_events,
                    "activity": activity_events,
                    "runtime": runtime_metadata,
                    "production_readiness": production_readiness,
                },
                error="" if ok else str(response.text or "Reasoning request failed."),
                entitlement=entitlement.to_dict(),
                provenance=tag,
            )
        except Exception as exc:
            return APIResult(ok=False, error=str(exc))

    def run_chain(
        self,
        prompts: str | list[str] | tuple[str, ...],
        *,
        context: dict[str, Any] | None = None,
        stop_on_error: bool = True,
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
        activity_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> APIResult:
        """Run sequential requests with bounded history and reusable workspace state."""
        from tech_connector.services.operation_memory_service import update_operation_memory

        steps = _normalize_prompt_chain(prompts)
        if not steps:
            return APIResult(ok=False, error="Prompt chain is empty.")
        base_context = dict(context or {})
        memory = dict(base_context.pop("operation_memory", {}) or {})
        workspace = dict(base_context.pop("conversation_workspace", {}) or {})
        if workspace:
            memory["conversation_workspace"] = workspace
        prior_metadata = dict(base_context.pop("prior_result_metadata", {}) or {})
        history = list(base_context.pop("thread", base_context.pop("messages", [])) or [])[-12:]
        results: list[dict[str, Any]] = []
        stopped = False
        stop_reason = ""
        entitlement: dict[str, Any] | None = None
        provenance: dict[str, Any] | None = None
        for index, prompt in enumerate(steps, start=1):
            step_context = {
                **base_context,
                "operation_memory": memory,
                "conversation_workspace": workspace,
                "prior_result_metadata": prior_metadata,
                "thread": history,
            }

            def step_progress(event: dict[str, Any]) -> None:
                if progress_callback:
                    progress_callback({"chain_index": index, "chain_count": len(steps), **event})

            def step_activity(event: dict[str, Any]) -> None:
                if activity_callback:
                    activity_callback({"chain_index": index, "chain_count": len(steps), **event})

            response = self.run(
                prompt,
                context=step_context,
                progress_callback=step_progress,
                activity_callback=step_activity,
            )
            entitlement = response.entitlement or entitlement
            provenance = response.provenance or provenance
            payload = dict(response.result or {}) if isinstance(response.result, dict) else {}
            answer = dict(payload.get("response") or {})
            action = str(answer.get("action") or "").lower()
            results.append({"index": index, "prompt": prompt, "ok": response.ok, "response": answer, "error": response.error})
            if response.ok:
                metadata = dict(answer.get("metadata") or {})
                prior_metadata = metadata
                route = dict(metadata.get("route_decision") or {})
                memory = update_operation_memory(memory, route_decision=route, result=metadata)
                workspace = dict(memory.get("conversation_workspace") or workspace)
                history.extend((
                    {"role": "user", "content": prompt[:3000]},
                    {"role": "assistant", "content": str(answer.get("text") or "")[:3000]},
                ))
                history = history[-12:]
            if action == "clarify" or (not response.ok and stop_on_error):
                stopped = True
                stop_reason = (
                    f"Step {index} needs clarification."
                    if action == "clarify" else f"Step {index} failed: {response.error}"
                )
                break
        complete = len(results) == len(steps) and all(row["ok"] for row in results)
        return APIResult(
            ok=complete and not stopped,
            result={
                "schema": f"{API_SCHEMA}.reasoning_chain",
                "step_count": len(steps),
                "completed_steps": len(results),
                "stopped": stopped,
                "stop_reason": stop_reason,
                "steps": results,
                "state": {"operation_memory": memory, "conversation_workspace": workspace},
            },
            error="" if complete and not stopped else stop_reason or "One or more prompts failed.",
            entitlement=entitlement,
            provenance=provenance,
        )

    def tools(self) -> APIResult:
        try:
            entitlement = self._api._require_unlocked()
            tools = self._kernel_instance().list_tools()
            return APIResult(
                ok=True,
                result={
                    "schema": f"{API_SCHEMA}.runtime_tools",
                    "tools": _serialize_public_value(tools),
                },
                entitlement=entitlement.to_dict(),
            )
        except Exception as exc:
            return APIResult(ok=False, error=str(exc))

    def execute_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        approved: bool = False,
        dry_run: bool = False,
        permission_mode: str = "manual",
        permission_rules: list[dict[str, Any]] | None = None,
        allowed_roots: list[str] | None = None,
        granted_permissions: list[str] | None = None,
    ) -> APIResult:
        try:
            entitlement = self._api._require_unlocked()
            arguments = dict(arguments or {})
            for bridge in self._kernel_instance().capability_bridges:
                specs = {tool.name: tool for tool in bridge.get_tools()}
                spec = specs.get(str(tool_name or ""))
                if spec is None:
                    continue
                from tech_connector.services.agent_permission_policy_service import evaluate_tool_permission

                roots = list(allowed_roots or [])
                project_root = str(getattr(self._api, "project_root", "") or "")
                if not roots and project_root:
                    roots.append(project_root)
                permission = evaluate_tool_permission(
                    spec,
                    arguments,
                    approved=approved is True,
                    dry_run=dry_run,
                    mode=permission_mode,
                    rules=permission_rules or (),
                    allowed_roots=roots,
                    granted_permissions=granted_permissions,
                )
                if not permission.allowed:
                    return APIResult(
                        ok=False,
                        result={
                            "schema": f"{API_SCHEMA}.runtime_tool_permission",
                            "tool": _serialize_public_value(spec),
                            "permission": permission.to_dict(),
                            "executed": False,
                        },
                        error=permission.reason,
                        entitlement=entitlement.to_dict(),
                    )
                if dry_run:
                    return APIResult(
                        ok=True,
                        result={
                            "schema": f"{API_SCHEMA}.runtime_tool_dry_run",
                            "tool": _serialize_public_value(spec),
                            "arguments": _serialize_public_value(arguments),
                            "permission": permission.to_dict(),
                            "executed": False,
                        },
                        entitlement=entitlement.to_dict(),
                    )
                result = bridge.execute_tool(tool_name, arguments)
                tag = self._api._tag(
                    entitlement,
                    operation=f"reasoning.execute_tool:{tool_name}",
                )
                return APIResult(
                    ok=bool(result.ok),
                    result={
                        "schema": f"{API_SCHEMA}.runtime_tool_result",
                        "tool": _serialize_public_value(spec),
                        "permission": permission.to_dict(),
                        "execution": _serialize_public_value(result),
                    },
                    error=str(result.error or ""),
                    entitlement=entitlement.to_dict(),
                    provenance=tag,
                )
            return APIResult(
                ok=False,
                error=f"Unknown reasoning runtime tool: {tool_name}",
                entitlement=entitlement.to_dict(),
            )
        except Exception as exc:
            return APIResult(ok=False, error=str(exc))


class APIFeatureNamespace:
    """Discover and invoke independently registered Tech Connector API features."""

    def __init__(self, api: "TechConnectorHeadlessAPI") -> None:
        self._api = api
        self._registry = APIFeatureRegistry()
        self._populated = False

    def _ensure_populated(self) -> None:
        if self._populated:
            return
        registry = APIFeatureRegistry()
        self._api._populate_feature_registry(registry)
        self._registry = registry
        self._populated = True

    def register(
        self,
        descriptor: APIFeatureDescriptor,
        handlers: dict[str, Callable[..., Any]] | None = None,
        *,
        replace: bool = False,
    ) -> None:
        self._ensure_populated()
        self._registry.register(descriptor, handlers, replace=replace)

    def list(
        self,
        *,
        category: str = "",
        available_only: bool = True,
        access: str = "",
        lifecycle_stage: str = "",
        owner_feature_id: str = "",
    ) -> list[dict[str, Any]]:
        self._api._require_unlocked()
        self._ensure_populated()
        return [
            descriptor.to_dict()
            for descriptor in self._registry.list(
                category=category,
                available_only=available_only,
                access=access,
                lifecycle_stage=lifecycle_stage,
                owner_feature_id=owner_feature_id,
            )
        ]

    def get(self, feature_id: str) -> dict[str, Any]:
        self._api._require_unlocked()
        self._ensure_populated()
        descriptor = self._registry.get(feature_id)
        return descriptor.to_dict() if descriptor is not None else {}

    def search(
        self, query: str, *, category: str = "", available_only: bool = True,
    ) -> list[dict[str, Any]]:
        """Search feature IDs, descriptions, categories, and operation names."""
        self._api._require_unlocked()
        self._ensure_populated()
        return [
            descriptor.to_dict()
            for descriptor in self._registry.search(
                query, category=category, available_only=available_only,
            )
        ]

    def describe(self, feature_id: str, operation: str = "") -> dict[str, Any]:
        """Return callable signatures, defaults, docs, and explicit schemas."""
        self._api._require_unlocked()
        self._ensure_populated()
        descriptor = self._registry.get(feature_id)
        if descriptor is None:
            raise KeyError(f"Unknown API feature: {feature_id}")
        requested = str(operation or "").strip()
        if requested and requested not in descriptor.operations:
            raise KeyError(
                f"Feature '{feature_id}' does not declare operation '{requested}'."
            )
        operations = []
        for operation_name in descriptor.operations:
            if requested and operation_name != requested:
                continue
            handler = self._registry.handler(descriptor.feature_id, operation_name)
            parameters = []
            signature_text = ""
            documentation = ""
            if handler is not None:
                signature = inspect.signature(handler)
                signature_text = str(signature)
                documentation = inspect.getdoc(handler) or ""
                for parameter in signature.parameters.values():
                    annotation = parameter.annotation
                    annotation_name = (
                        ""
                        if annotation is inspect.Parameter.empty
                        else getattr(annotation, "__name__", str(annotation))
                    )
                    has_default = parameter.default is not inspect.Parameter.empty
                    parameters.append({
                        "name": parameter.name,
                        "kind": parameter.kind.name.lower(),
                        "required": not has_default
                        and parameter.kind not in {
                            inspect.Parameter.VAR_POSITIONAL,
                            inspect.Parameter.VAR_KEYWORD,
                        },
                        "annotation": annotation_name,
                        "has_default": has_default,
                        "default": (
                            _serialize_public_value(parameter.default)
                            if has_default else None
                        ),
                    })
            operations.append({
                "name": operation_name,
                "callable": handler is not None,
                "signature": signature_text,
                "parameters": parameters,
                "documentation": documentation,
                "schema": dict(descriptor.operation_schemas.get(operation_name) or {}),
            })
        return {
            "schema": f"{API_SCHEMA}.feature_help",
            "feature": descriptor.to_dict(),
            "operations": operations,
        }

    def manifest(self) -> dict[str, Any]:
        self._api._require_unlocked()
        self._ensure_populated()
        return self._registry.manifest()

    def invoke(
        self,
        feature_id: str,
        operation: str,
        **kwargs: Any,
    ) -> APIResult:
        try:
            entitlement = self._api._require_unlocked()
            self._ensure_populated()
            value = self._registry.invoke(feature_id, operation, **kwargs)
            if isinstance(value, APIResult):
                return value
            return APIResult(
                ok=True,
                result={
                    "schema": f"{API_SCHEMA}.feature_result",
                    "feature_id": feature_id,
                    "operation": operation,
                    "value": _serialize_public_value(value),
                },
                entitlement=entitlement.to_dict(),
            )
        except Exception as exc:
            return APIResult(ok=False, error=str(exc))


def _project_roots(project_root: str | Path | None, settings: dict[str, Any]) -> list[str]:
    roots: list[str] = []
    seen: set[str] = set()

    def add(value: str | Path | None) -> None:
        text = str(value or "").strip()
        if not text:
            return
        resolved = str(Path(text).expanduser().resolve())
        key = resolved.casefold()
        if key not in seen:
            seen.add(key)
            roots.append(resolved)

    add(project_root)
    add(settings.get("active_project"))
    for extra in settings.get("extra_dirs") or ():
        add(extra)
    add(APP_ROOT.parent)
    return roots


def _import_callable(entry_point: str, *, extra_roots: list[str] | None = None) -> Callable[..., Any]:
    entry = str(entry_point or "").strip()
    if ":" in entry:
        module_name, symbol_path = entry.split(":", 1)
    else:
        module_name, _, symbol_path = entry.rpartition(".")
    if not module_name or not symbol_path:
        raise ValueError("entry_point must look like 'package.module:function' or 'package.module.function'.")
    for root in reversed(extra_roots or []):
        if root and root not in sys.path:
            sys.path.insert(0, root)
    module = importlib.import_module(module_name)
    target: Any = module
    for part in symbol_path.split("."):
        target = getattr(target, part)
    if not callable(target):
        raise TypeError(f"Entry point is not callable: {entry_point}")
    return target


def _normalize_prompt_chain(prompts: str | list[str] | tuple[str, ...]) -> list[str]:
    if isinstance(prompts, str):
        text = prompts.replace("\r\n", "\n").strip()
        if not text:
            return []
        if "\n" in text:
            parts = text.splitlines()
        elif "->" in text:
            parts = text.split("->")
        elif "=>" in text:
            parts = text.split("=>")
        else:
            parts = re.split(r"\bthen\b", text, flags=re.IGNORECASE)
        cleaned = []
        for part in parts:
            step = re.sub(r"^\s*(?:[-*]|\d+[.)])\s*", "", str(part)).strip()
            if step:
                cleaned.append(step)
        return cleaned
    return [str(item).strip() for item in prompts if str(item).strip()]


def _acceptance(report, *, preview=False):
    from tech_connector.services.execution_acceptance import acceptance
    return acceptance(report, preview=preview)


def _pin_development_provider(method):
    """Keep API planning, review and repair on the explicitly configured provider."""
    from functools import wraps

    @wraps(method)
    def pinned(self, *args, **kwargs):
        from tech_connector.services.prompt.prompt_execution_context_service import _development_route_lock
        with _development_route_lock(getattr(self, "settings", None) or {}):
            return method(self, *args, **kwargs)

    return pinned


class TechConnectorHeadlessAPI:
    """Official, UI-independent API for Tech Connector automation."""

    def __init__(
        self,
        *,
        settings: dict[str, Any] | None = None,
        project_root: str | Path | None = None,
        license_secret: str | None = None,
        require_entitlement: bool = True,
        command_router: Any = None,
        runtime_kernel: Any = None,
        runtime_packages: Iterable[Any] | None = None,
        ui_window: Any | None = None,
        licensing_context: LicensingContext | None = None,
        commercial_use: bool = True,
        app_major_version: str | None = None,
    ) -> None:
        self.settings = dict(settings if settings is not None else load_settings())
        self.project_root = str(Path(project_root).expanduser().resolve()) if project_root else str(self.settings.get("active_project") or "")
        self.license_secret = license_secret
        from tech_connector.services.licensing_startup_policy import (
            development_entitlement_bypass_allowed,
        )

        # Source-development bypass remains explicit and is never honored by a
        # frozen production build.
        self.require_entitlement = bool(require_entitlement) or not development_entitlement_bypass_allowed()
        shared_context = licensing_context
        if shared_context is None and ui_window is not None:
            shared_context = getattr(
                getattr(ui_window, "service", None),
                "licensing_context",
                None,
            )
        self.licensing_context = shared_context or LicensingContext.from_defaults(APP_DIR)
        self.commercial_use = bool(commercial_use)
        self.app_major_version = str(
            app_major_version
            or str(APP_VERSION).lstrip("vV").split(".", 1)[0]
        )
        self.command_router = command_router if command_router is not None else CommandRouter()
        self.runtime_kernel = runtime_kernel
        self.runtime_packages = tuple(runtime_packages or ())
        self._ui_window = ui_window
        self.dcc = DccAPINamespace(self)
        self.kingdom = GameEngineAPINamespace(self)
        self.game_engine = self.kingdom
        self.scene_viewer = SceneViewerAPINamespace(self)
        self.garden = UnifiedGardenAPINamespace(self.kingdom, self.scene_viewer)
        self.ophanim = ImageEditorAPINamespace(self)
        self.image_editor = self.ophanim
        self.ui = UiAPINamespace(self, ui_window=self._ui_window)
        self.call_dcc_function = DccFunctionCaller(self)
        self.ai = AIAPINamespace(self)
        self.reasoning = ReasoningRuntimeNamespace(self)
        self.runtime = self.reasoning
        self.integrations = IntegrationsAPINamespace(self)
        self.features = APIFeatureNamespace(self)

    def entitlement(self) -> LicenseEntitlement:
        signed_token = self._signed_entitlement_token()
        if signed_token:
            evaluation = self.licensing_context.evaluate(
                token=signed_token,
                project_root=self.project_root or None,
                product=self.licensing_context.configuration.product,
                app_major_version=self.app_major_version,
                commercial_use=self.commercial_use,
            )
            return entitlement_from_signed_evaluation(evaluation)
        return verify_entitlement(self.settings, secret=self.license_secret)

    def entitlement_status(self) -> dict[str, Any]:
        signed_token = self._signed_entitlement_token()
        if signed_token:
            return entitlement_status_from_entitlement(
                self.entitlement(),
                configured=True,
            )
        return entitlement_status_row(self.settings, secret=self.license_secret)

    def _signed_entitlement_token(self) -> str:
        token = self.licensing_context.token(
            str(self.settings.get("tech_connector_license_token") or "")
        )
        return token if token and not token.startswith(f"{LICENSE_TOKEN_PREFIX}.") else ""

    def _require_unlocked(self) -> LicenseEntitlement:
        entitlement = self.entitlement()
        if self.require_entitlement and not entitlement.unlocked:
            raise PermissionError(entitlement.reason or "Tech Connector license login is required.")
        if self.require_entitlement and "official_api_access" not in entitlement.capabilities:
            raise PermissionError("This license tier does not include official API access.")
        signed_token = self._signed_entitlement_token()
        if signed_token:
            try:
                from tech_connector.bridges.session_authorization import (
                    bridge_session_path_for_context,
                    ensure_bridge_session_for_evaluation,
                )

                evaluation = self.licensing_context.evaluate(
                    token=signed_token,
                    project_root=self.project_root or None,
                    product=self.licensing_context.configuration.product,
                    app_major_version=self.app_major_version,
                    commercial_use=self.commercial_use,
                )
                ensure_bridge_session_for_evaluation(
                    evaluation,
                    path=bridge_session_path_for_context(self.licensing_context),
                )
            except Exception:
                # Non-DCC API operations remain usable. A real DCC endpoint
                # independently rejects requests without the local capability.
                pass
        return entitlement

    def _tag(self, entitlement: LicenseEntitlement, *, operation: str = "", output_path: str | Path = "") -> dict[str, Any]:
        return build_usage_tag(
            entitlement,
            project_root=self.project_root,
            operation=operation,
            output_path=output_path,
        )

    def verify_license(self) -> dict[str, Any]:
        return self.entitlement_status()

    def attach_ui_window(self, ui_window: Any | None) -> None:
        self._ui_window = ui_window
        self.ui.attach_window(ui_window)
        self.features._populated = False

    def capabilities(self) -> dict[str, Any]:
        return self.reasoning.capabilities()

    def describe(self, feature_id: str = "", operation: str = "") -> dict[str, Any]:
        """Describe the API or one discoverable feature operation."""
        if feature_id:
            return self.features.describe(feature_id, operation)
        return {
            "schema": f"{API_SCHEMA}.help",
            "api_version": API_VERSION,
            "app_version": str(APP_VERSION),
            "namespaces": {
                "ai": "Provider-neutral model discovery, routing, benchmarking, and generation.",
                "reasoning": "Project-aware reasoning, runtime tools, and progress events.",
                "features": "Searchable capability catalog and generic invocation.",
                "integrations": "Connected-account status, smart references, target discovery, and approved dispatch.",
                "dcc": "Maya, Blender, Unreal, Unity, Houdini, and other host operations.",
                "kingdom": "Game-engine authoring and runtime operations.",
                "garden": "DCC scene viewer and authoring operations.",
                "ophanim": "Image editor operations.",
                "ui": "Attached desktop UI actions.",
            },
            "aliases": {
                "runtime": "reasoning",
                "game_engine": "kingdom",
                "scene_viewer": "garden",
                "image_editor": "ophanim",
            },
            "discovery": {
                "search": "api.features.search('material')",
                "feature_help": "api.features.describe('ai.generate', 'generate')",
                "invoke": "api.features.invoke(feature_id, operation, **kwargs)",
            },
            "result_contract": {
                "check": "if result.ok",
                "serialize": "result.to_dict()",
                "raise_on_error": "result.unwrap()",
                "structured_error": "result.error_detail",
            },
        }

    def surface(self) -> dict[str, Any]:
        """Return every supported public namespace operation and signature."""

        self._require_unlocked()
        namespaces = {
            "ai": self.ai,
            "reasoning": self.reasoning,
            "features": self.features,
            "integrations": self.integrations,
            "dcc": self.dcc,
            "kingdom": self.kingdom,
            "garden": self.garden,
            "ophanim": self.ophanim,
            "ui": self.ui,
        }
        excluded = {
            "attach_window",
            "feature_handlers",
            "active_viewer_payload",
        }
        operations: list[dict[str, Any]] = []
        for namespace, instance in namespaces.items():
            for name, member in inspect.getmembers(type(instance), predicate=callable):
                if name.startswith("_") or name in excluded:
                    continue
                handler = getattr(instance, name, None)
                if not callable(handler):
                    continue
                operations.append({
                    "path": f"api.{namespace}.{name}",
                    "namespace": namespace,
                    "operation": name,
                    "signature": str(inspect.signature(handler)),
                    "documentation": inspect.getdoc(handler) or "",
                })
        core_methods = (
            "verify_license",
            "entitlement_status",
            "capabilities",
            "describe",
            "surface",
            "llm_queue_status",
            "cancel_llm_request",
            "plan_prompt",
            "plan_prompt_chain",
            "plan_development",
            "build_development",
            "plan_development_project",
            "preview_development_edit",
            "build_development_project",
            "plan_development_part",
            "plan_playable_game",
            "build_playable_game",
            "describe_operation_contract",
            "operation_coverage",
            "prepare_recoverable_submission",
            "capability_inventory",
            "reconcile_submission",
            "capture_execution",
            "replay_execution",
            "execute_action_graph",
            "execute_prompt_chain",
            "generate_pipeline_from_prompt",
            "call_function",
            "dry_run_prompt",
        )
        for name in core_methods:
            handler = getattr(self, name)
            operations.append({
                "path": f"api.{name}",
                "namespace": "core",
                "operation": name,
                "signature": str(inspect.signature(handler)),
                "documentation": inspect.getdoc(handler) or "",
            })
        operations.sort(key=lambda item: item["path"])
        by_namespace: dict[str, int] = {}
        for item in operations:
            by_namespace[item["namespace"]] = by_namespace.get(item["namespace"], 0) + 1
        return {
            "schema": f"{API_SCHEMA}.surface",
            "api_version": API_VERSION,
            "operation_count": len(operations),
            "namespace_counts": by_namespace,
            "operations": operations,
            "dynamic_surfaces": {
                "dcc_functions": "api.dcc.catalog()",
                "dcc_host_python_execution": "api.dcc.host(host).execute_python(source)",
                "kingdom_editor_operations": "api.kingdom.editor_capabilities()",
                "garden_scene_commands": "api.garden.commands()",
                "ui_actions": "api.ui.catalog()",
                "runtime_tools": "api.reasoning.tools()",
            },
        }

    def llm_queue_status(self) -> dict[str, Any]:
        """
            Returns process-wide LLM queue telemetry.
        :return: queue depth, capacity, counters, and request snapshots
        """
        return _llm_request_queue_snapshot()

    def cancel_llm_request(
        self,
        request_id: str,
        reason: str = "Cancelled by API request.",
    ) -> bool:
        """
            Cancels queued work or detaches from an active provider request.
        :param request_id: queue request correlation identifier
        :param reason: user-facing cancellation reason
        :return: whether an active request was found
        """
        return _cancel_llm_request(request_id, reason)

    def _populate_feature_registry(self, registry: APIFeatureRegistry) -> None:
        """Register public API modules plus each installed runtime adapter."""

        def add(
            feature_id: str,
            category: str,
            description: str,
            handlers: dict[str, Callable[..., Any]] | None = None,
            *,
            access: str = "direct",
            owner_feature_id: str = "",
            lifecycle_stage: str = "",
            stability: str = "stable",
            dependencies: tuple[str, ...] = (),
            permissions: tuple[str, ...] = (),
            source: str = "tech_connector.api",
            operation_schemas: dict[str, dict[str, Any]] | None = None,
            metadata: dict[str, Any] | None = None,
        ) -> None:
            operation_handlers = dict(handlers or {})
            registry.register(
                APIFeatureDescriptor(
                    feature_id=feature_id,
                    category=category,
                    version=API_VERSION,
                    description=description,
                    access=access,
                    owner_feature_id=owner_feature_id,
                    lifecycle_stage=lifecycle_stage,
                    stability=stability,
                    operations=tuple(operation_handlers),
                    dependencies=dependencies,
                    permissions=permissions,
                    source=source,
                    operation_schemas=dict(operation_schemas or {}),
                    metadata=dict(metadata or {}),
                ),
                operation_handlers,
            )

        from tech_connector.services.api_feature_catalog import (
            register_api_features, register_internal_features, register_runtime_adapters,
        )

        register_api_features(self, add)

        add(
            "understanding.request_frame",
            "understanding",
            "Deterministically classify request shape, host, scope, and constraints.",
            {"analyze": analyze_request_frame},
            lifecycle_stage="understanding",
            source="tech_connector.services.reasoning.request_frame_service.analyze_request_frame",
        )
        add(
            "prompt.resource_orchestration",
            "prompt",
            "Build a goal-aware resource and model-assignment policy.",
            {"plan": build_resource_orchestration_plan},
            lifecycle_stage="planning",
            source=(
                "tech_connector.services.prompt."
                "prompt_resource_orchestration_service.build_resource_orchestration_plan"
            ),
        )
        add(
            "context.conversation_workspace",
            "context",
            "Normalize a canonical conversation workspace into its compatibility snapshot.",
            {"snapshot": compatibility_snapshot},
            lifecycle_stage="context",
            source="tech_connector.services.conversation_workspace_service.compatibility_snapshot",
        )
        add(
            "quality.validation_plan",
            "quality",
            "Plan focused validation commands for the paths being changed.",
            {"plan": plan_validation_for_paths},
            lifecycle_stage="validation",
            source="tech_connector.services.validation_planner_service.plan_validation_for_paths",
        )
        add(
            "quality.validation_intent",
            "quality",
            "Classify explicit project-validation requests before execution.",
            {"classify": classify_validation_intent},
            lifecycle_stage="understanding",
            source=(
                "tech_connector.services.project_validation_intent_service."
                "classify_validation_intent"
            ),
        )
        add(
            "intelligence.tool_discovery",
            "intelligence",
            "Discover real callable symbols from project source without inventing targets.",
            {"list_internal": list_internal_functions},
            lifecycle_stage="evidence",
            source="tech_connector.services.tool_discovery_service.list_internal_functions",
        )

        register_internal_features(add)
        register_runtime_adapters(self.reasoning._kernel_instance(), add)


    def _invoke_python_feature(
        self,
        entry_point: str,
        args: list[Any] | None = None,
        kwargs: dict[str, Any] | None = None,
        **options: Any,
    ) -> APIResult:
        return self.call_function(
            entry_point,
            *(args or []),
            kwargs=kwargs,
            **options,
        )

    def _invoke_dcc_feature(
        self,
        entry_point: str,
        args: list[Any] | None = None,
        kwargs: dict[str, Any] | None = None,
        **options: Any,
    ) -> APIResult:
        return self._call_dcc_function_impl(
            entry_point,
            *(args or []),
            kwargs=kwargs,
            **options,
        )

    def plan_prompt(self, prompt: str, *, project_roots: list[str] | None = None) -> dict[str, Any]:
        self._require_unlocked()
        roots = list(project_roots or _project_roots(self.project_root, self.settings))
        return plan_prompt_to_action_graph(prompt, roots)

    def plan_prompt_chain(
        self,
        prompts: str | list[str] | tuple[str, ...],
        *,
        project_roots: list[str] | None = None,
    ) -> dict[str, Any]:
        """Plan a sequential prompt chain without executing it."""
        self._require_unlocked()
        steps = _normalize_prompt_chain(prompts)
        roots = list(project_roots or _project_roots(self.project_root, self.settings))
        planned_steps = []
        for index, prompt in enumerate(steps, start=1):
            graph = plan_prompt_to_action_graph(prompt, roots)
            planned_steps.append(
                {
                    "index": index,
                    "prompt": prompt,
                    "understanding": graph.get("goal") or graph.get("prompt") or prompt,
                    "intent": graph.get("intent") or "",
                    "confidence": graph.get("confidence"),
                    "graph": graph,
                }
            )
        return {
            "schema": "tech_connector.prompt_chain.v1",
            "ok": bool(planned_steps),
            "step_count": len(planned_steps),
            "steps": planned_steps,
        }

    def project_context(self, *, host: str, query: str = "", session_port: int | None = None,
                        refresh: bool = False, stop: bool = False) -> dict[str, Any]:
        """Read/maintain continuous discovery context through the shared monitor."""
        self._require_unlocked()
        if host != "tech_connector":
            result = self.dcc.host(host).project_context(query, session_port=session_port, refresh=refresh, stop=stop)
            return result.to_dict()
        from tech_connector.services.continuous_project_context_service import project_context_monitor
        monitor = project_context_monitor()
        if stop:
            monitor.unwatch(host, 0)
        else:
            monitor.watch(host, 0, project_root=self.project_root)
            if refresh:
                monitor.refresh(host, 0)
        return {"ok": True, **monitor.status(host, 0), "context": monitor.context(host, 0, query)}

    def build_development_project(
        self, *, build: dict[str, Any], build_inputs: list[str],
        approve_build_run: Callable[[dict[str, Any]], bool], cancel_event=None,
    ) -> dict[str, Any]:
        """Build only approved inputs and inspect fresh artifacts in a disposable directory."""
        self._require_unlocked()
        from tech_connector.services.development_agent import build_project

        return build_project(self.project_root, build=build, build_inputs=build_inputs,
                             approve_build_run=approve_build_run, cancel_event=cancel_event)

    @_pin_development_provider
    def preview_development_edit(
        self, prompt: str, *, targets: list[str], references: list[str] | None = None,
        host: str = "", session_port: int | None = None,
        inspections: dict[str, dict[str, Any]] | None = None, timeout: int = 300,
        test_files: list[str] | None = None, approve_test_run: Callable[[dict[str, Any]], bool] | None = None,
        compiler: bool = False,
        progress_callback: Callable[[str], None] | None = None,
        build: dict[str, Any] | None = None, build_inputs: list[str] | None = None,
        approve_build_run: Callable[[dict[str, Any]], bool] | None = None, cancel_event=None,
    ) -> dict[str, Any]:
        """Draft edits in an explicit file scope with optional named, read-only host observations.

        Files are relative to the selected project. Each observation contains a registered
        operation and literal params. A local callback can approve running named Python or JavaScript tests
        from references on each exact draft. Use build and approve_build_run for an isolated
        project build. Additional build_inputs stay outside the model's workspace.
        Nothing is applied to the project.
        """
        self._require_unlocked()
        from tech_connector.services.development_agent import preview_edit

        return preview_edit(
            prompt, project_root=self.project_root, targets=targets,
            references=() if references is None else references, host=host,
            session_port=session_port, inspections=inspections, timeout=timeout,
            settings=self.settings, progress=progress_callback,
            test_files=test_files or (), approve_test_run=approve_test_run, compiler=compiler,
            build=build, build_inputs=() if build_inputs is None else build_inputs,
            approve_build_run=approve_build_run, cancel_event=cancel_event,
        )

    @_pin_development_provider
    @report_planning
    @bounded_planning
    def plan_development_project(self, prompt: str, *, host: str, context: dict[str, Any] | None = None,
                                 progress_callback: Callable[[dict[str, str]], None] | None = None) -> dict[str, Any]:
        """Suggest and save bounded development parts; no host edits are executed."""
        self._require_unlocked()
        from tech_connector.services.development_project_service import DevelopmentProjectService
        if not self.project_root:
            return {"ok":False,"status":"context_required","error":"Select a local project workspace to save development progress."}
        from reasoning_runtime.engine.request_context import RequestContext
        from tech_connector.engine.request_engine import RequestEngine
        from tech_connector.engine.request_context import development_context
        request, pending = RequestEngine(settings=self.settings)._prepare_jira_task(
            ReasoningRuntimeNamespace(self)._request_context(prompt, context))
        context = {"development_context": development_context(request, host, workspace_bound=True)}
        if pending is not None:
            return {"ok":False,"status":"context_required","error":pending.text}
        packet = request.extras.get("jira_task_context") or {}
        if packet:
            # Comments, related issues and revision data remain available as
            # background. Only the selected issue's requirements become work.
            context["jira_task_context"] = packet
        from tech_connector.services.prompt.development_requirements import active_requirement_sources, is_history_source
        rows = active_requirement_sources(prompt, context["development_context"], jira=packet)
        for row in rows:
            if not is_history_source(row):
                prompt += "\n" + row["text"]
        return DevelopmentProjectService(self.project_root).suggest(prompt, host=host, settings=self.settings, context=context)

    @_pin_development_provider
    @report_planning
    @bounded_planning
    def plan_playable_game(self, project_id: str, *, progress_callback=None) -> dict[str, Any]:
        """Propose one portable spatial game from the original prompt in a saved development project."""
        self._require_unlocked()
        from tech_connector.services.development_project_service import DevelopmentProjectService
        if not self.project_root:
            raise ValueError("Select the workspace containing the development project.")
        return DevelopmentProjectService(self.project_root).plan_playable_game(project_id, self.settings)

    def build_playable_game(self, project_id: str, *, host: str, digest: str,
                            approved: bool = False, session_port: int | None = None) -> dict[str, Any]:
        """Build the reviewed game, then independently compare its saved state. Playtest separately."""
        self._require_unlocked()
        from tech_connector.services.development_project_service import DevelopmentProjectService
        from tech_connector.services.spatial_game_service import build_reviewed_game
        if not self.project_root:
            raise ValueError("Select the workspace containing the development project.")
        return build_reviewed_game(DevelopmentProjectService(self.project_root), project_id, host, digest,
                                   approved=approved, session_port=session_port)

    @_pin_development_provider
    @report_planning
    @bounded_planning
    def plan_development_part(self, project_id: str, *, session_port: int | None = None,
                              progress_callback: Callable[[dict[str, str]], None] | None = None) -> dict[str, Any]:
        """Plan only the next dependency-ready part, using saved observed results."""
        self._require_unlocked()
        from tech_connector.services.plan_development_stage import plan_next_stage

        return plan_next_stage(self, project_id, session_port=session_port)

    @report_planning
    @bounded_planning
    def plan_behavior(self, prompt: str, *, inputs: list[str] | None = None, output: str | None = None,
                      cases: list[dict[str, Any]] | None = None, candidate: str | None = None,
                      validation_cases: Sequence[dict[str, Any]] = (),
                      progress_callback: Callable[[dict[str, str]], None] | None = None) -> dict[str, Any]:
        """Infer an offline draft from prose alone, or check a complete supplied contract."""
        self._require_unlocked()
        if inputs is None and output is None and cases is None and not validation_cases:
            from tech_connector.services.prompt.freeform_behavior_service import draft_behavior
            return draft_behavior(prompt, self.settings, previous=candidate,
                                  strategy="review" if candidate else "autonomous")
        if inputs is None or output is None or cases is None:
            raise ValueError("Provide a prompt alone or the complete inputs, output and cases")
        from tech_connector.services.prompt.behavior_probe_service import probe_behavior
        return probe_behavior(prompt, inputs, output, cases, self.settings, candidate=candidate,
                              validation_cases=validation_cases)

    @_pin_development_provider
    def plan_blender_asset(self, prompt: str, *, session_port: int, preview_directory: str,
                           approve_previews: bool = False,
                           progress_callback: Callable[[dict[str, str]], None] | None = None,
                           style: str | dict | None = None, figure_design: dict | None = None) -> dict[str, Any]:
        """Preview an editable prop or figure. Reuse a figure design to compare new styles on a copy."""
        self._require_unlocked()
        if approve_previews is not True:
            return {"ok": False, "status": "approval_required",
                    "error": "Visual planning renders temporary Blender scenes and writes new PNG previews."}
        from tech_connector.services.prompt.asset_visual_review import plan_with_previews
        return plan_with_previews(self, prompt, preview_directory, session_port, progress_callback,
                                  style=style, figure_design=figure_design)

    @_pin_development_provider
    def plan_figure(self, prompt: str, *, host: str, session_port: int | None = None,
                    style: str | dict | None = None, figure_design: dict | None = None,
                    preview_directory: str | None = None, preview_session_port: int | None = None,
                    approve_previews: bool = False, allow_cloud_design: bool = False,
                    progress_callback: Callable[[dict[str, str]], None] | None = None) -> dict[str, Any]:
        """Plan a stylized character or creature with native readback and optional Blender previews."""
        self._require_unlocked()
        from tech_connector.services.prompt.asset_visual_review import plan_with_previews
        target = {"garden": "tech_connector", "max": "3dsmax", "3ds max": "3dsmax"}.get(
            host.strip().lower(), host.strip().lower())
        if target not in ("blender", "maya", "3dsmax", "tech_connector"):
            raise ValueError("Choose Blender, Maya, 3ds Max or Garden.")
        if target == "tech_connector":
            if session_port is not None:
                raise ValueError("Garden uses the active project. Omit session_port.")
        elif type(session_port) is not int or not 0 < session_port <= 65535:
            raise ValueError("Select the target application's bridge session.")
        if preview_directory is not None:
            if approve_previews is not True:
                return {"ok": False, "status": "approval_required",
                        "error": "Preview renders require a Blender session and write new PNG files."}
            if target == "blender" and preview_session_port not in (None, session_port):
                raise ValueError("Use the target Blender session for previews.")
            if target != "blender" and (type(preview_session_port) is not int or not 0 < preview_session_port <= 65535):
                raise ValueError("Select a Blender bridge session for the optional previews.")
        elif preview_session_port is not None:
            raise ValueError("Choose a preview directory or omit preview_session_port.")
        return plan_with_previews(self, prompt, preview_directory, session_port, progress_callback,
                                  host=target, figure_only=True, preview_session_port=preview_session_port,
                                  style=style, figure_design=figure_design, allow_cloud_design=allow_cloud_design)

    @staticmethod
    def figure_styles() -> dict:
        """List finish, color and proportion controls shared by all figure hosts."""
        from tech_connector.services.prompt.figure_design import style_options
        return style_options()

    @staticmethod
    def blender_figure_styles() -> dict:
        """List figure finishes, color controls and supported proportions without starting Blender."""
        from tech_connector.services.prompt.figure_design import style_options
        return style_options()

    @_pin_development_provider
    @report_planning
    @bounded_planning
    def plan_development(self, prompt: str, *, host: str, session_port: int | None = None,
                         context: dict[str, Any] | None = None,
                         stage_contract: dict[str, Any] | None = None,
                         behavior_contract: dict[str, Any] | None = None,
                         progress_callback: Callable[[dict[str, str]], None] | None = None) -> dict[str, Any]:
        """Plan a normal DCC request using canonical context, API discovery and model selection."""
        self._require_unlocked()
        from tech_connector.services.development_project_service import requires_development_parts
        behavior = None
        if behavior_contract is not None:
            behavior = self.plan_behavior(prompt, inputs=behavior_contract["inputs"],
                output=behavior_contract["output"], cases=behavior_contract["cases"],
                candidate=behavior_contract.get("candidate"),
                validation_cases=behavior_contract.get("validation_cases", ()))
            if behavior["status"] != "examples_passed":
                return {"ok":False, "status":"behavior_unresolved", "behavior_probe":behavior}
        if not stage_contract and requires_development_parts(prompt):
            if "reference_sessions" in (context or {}):
                return {"ok":False, "status":"context_required",
                        "error":"Attach live reference sessions to one development task at a time. Saved multi-part projects cannot retain live bindings."}
            project = self.plan_development_project(prompt,host=host,context=context)
            if behavior is not None:
                project = {**project, "behavior_probe":behavior}
            return project
        from reasoning_runtime.engine.request_context import RequestContext
        from tech_connector.engine.providers import ActionGraphProvider
        from tech_connector.services.host_mcp_facade_service import HostMcpFacade
        from tech_connector.services.universal_dcc_api_service import normalize_host
        from tech_connector.services.prompt.prompt_execution_context_service import plan_prompt_with_context
        from tech_connector.services.prompt.request_language_contract_service import explicit_request_constraints

        host = normalize_host(host)
        from tech_connector.engine.request_context import development_context
        request_context = ReasoningRuntimeNamespace(self)._request_context(prompt, context)
        references = []
        if "reference_sessions" in (context or {}):
            from tech_connector.services.dcc_development_context_service import read_reference_sessions
            try:
                references = read_reference_sessions(host, context["reference_sessions"])
            except (ValueError, OSError, RuntimeError) as exc:
                return {"ok":False, "status":"context_required", "error":str(exc)[:400]}
        selection = dict(request_context.extras.get("application_selection") or {})
        selected_host = normalize_host(selection.get("application") or selection.get("host") or host)
        if selected_host != host:
            selection = {}
        if selection.get("port") is not None:
            if session_port is not None and str(session_port) != str(selection["port"]):
                return {"ok":False,"status":"context_required","error":"The selection belongs to a different host session."}
            session_port = selection["port"]
        jira_packet = {}
        from tech_connector.services.jira_task_context_service import jira_issue_references
        if (jira_issue_references(prompt) or "atlassian.net" in prompt.lower()
                or request_context.extras.get("jira_task_context")):
            from tech_connector.engine.request_engine import RequestEngine
            request_context, pending = RequestEngine(settings=self.settings)._prepare_jira_task(request_context)
            if pending is not None:
                return {"ok":False,"status":"context_required","error":pending.text,"metadata":pending.metadata}
            jira_packet = dict(request_context.extras.get("jira_task_context") or {})
        retrieval_focus = str((stage_contract or {}).get("objective") or prompt)
        retrieval_request = retrieval_focus + ("\nTask requirements for focused API retrieval:\n" + jira_packet["planning_text"][:3000] if jira_packet else "")
        optional_asset_inventory = None
        planning_prompt = prompt
        planner_stage = stage_contract
        from tech_connector.services.prompt.asset_visual_review import figure_resolution
        from tech_connector.services.universal_dcc_api_service import development_stage_resolution
        figure_tools = figure_resolution(host, retrieval_request)
        if host == "tech_connector":
            if not self.project_root:
                return {"ok":False,"status":"context_required","error":"Select the engine project workspace first."}
            from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request, typed_operation_descriptors
            port, session = None, {"host":host,"project_dir":self.project_root}
            areas = set((stage_contract or {}).get("areas") or ())
            if figure_tools:
                resolution = figure_tools
            elif areas & {"levels", "player", "gameplay", "ui", "runtime"}:
                keys = {"editor.apply_playable_world_part", "editor.inspect_playable_world"}
                if "levels" in areas and not retrieval_focus.startswith("Populate the verified level"):
                    keys.add("editor.create_validation_world")
                if any(row.get("id") == "level_destination" for row in (stage_contract or {}).get("checks", ())):
                    keys.discard("editor.apply_playable_world_part")
                if "gameplay" in areas and "editor.apply_playable_world_part" in keys:
                    keys.update({"editor.gameplay_graph_operation_catalog", "editor.describe_gameplay_graph_operation",
                                 "editor.probe_gameplay_graph_operation", "editor.inspect_level_runtime_replay"})
                if "runtime" in areas:
                    keys = {"editor.inspect_playable_world", "editor.inspect_level_runtime_replay"}
                if "project" in areas:
                    keys.add("editor.project_snapshot")
                tools = [row for row in typed_operation_descriptors(host) if row["key"] in keys]
                discovery = None
                if "gameplay" in areas and "editor.apply_playable_world_part" in keys:
                    discovery = resolve_universal_api_request(host, retrieval_request, progressive=True)
                resolution = development_stage_resolution(host, retrieval_focus, tools, discovery=discovery)
            else:
                resolution = resolve_universal_api_request(host, retrieval_request)
        else:
            facade = HostMcpFacade(host)
            inspect_port = getattr(facade, "session_at", None)
            if session_port is not None:
                if not str(session_port).isascii() or not str(session_port).isdecimal() or not 0 < int(session_port) <= 65535:
                    return {"ok": False, "status": "session_required", "error": "Invalid bridge port."}
                session_port = int(session_port)
            sessions = ([inspect_port(session_port)] if session_port is not None and callable(inspect_port)
                        else facade.sessions().get("sessions") or [])
            sessions = [row for row in sessions if row.get("ok") is True
                        and (session_port is None or int(row["port"]) == session_port)]
            if len(sessions) != 1:
                return {"ok":False,"status":"session_required","error":"Select one connected session for this development request.", "sessions":sessions,
                        **({"behavior_probe":behavior} if behavior is not None else {})}
            session = dict(sessions[0])
            port = int(session["port"])
            facade.selected_port = port
            if any(selection.get(key) and selection[key] != session.get(key)
                   for key in ("session_id", "scene", "level", "pid", "project_dir", "project_path")):
                return {"ok":False,"status":"context_required",
                        "error":"The selected session or scene changed. Refresh the selection before planning edits."}
            unreal_areas = set((stage_contract or {}).get("areas") or ())
            if (host == "unreal" and "player" in unreal_areas and
                    "available" in retrieval_focus.lower() and "stand-in" in retrieval_focus.lower()):
                # Resolve the optional authored character once. If absent, a
                # requested stand-in is a plan branch, not missing context.
                facade.selected_port = port
                observed = facade.run_operation("project.snapshot", timeout=10)
                inventory = observed.get("result") if observed.get("ok") else None
                if isinstance(inventory, dict) and len(inventory.get("assets", ())) == inventory.get("asset_count"):
                    optional_asset_inventory = {
                        "scope": inventory.get("directory"), "complete": True,
                        "blueprints": [row for row in inventory["assets"]
                                       if "blueprint" in str(row.get("class", "")).lower()]}
                    import re
                    optional_clause = re.compile(
                        r"\bUse\s+([A-Za-z][A-Za-z0-9_]*)['’]s\s+[^.!?]{1,120}?\s+if\s+it\s+is\s+available[^.!?]*[.]?",
                        re.I)
                    match = optional_clause.search(retrieval_focus)
                    if match and not any(match[1].casefold() in str(row.get("name","")).casefold()
                                         for row in optional_asset_inventory["blueprints"]):
                        optional_asset_inventory["verified_optional_blueprint_absent"] = True
                        def bind_fallback(text):
                            text = optional_clause.sub("The live inventory selected the stand-in branch.", text)
                            return re.sub(r"\bIf (?:his|her|their|the) Blueprint is unavailable,\s*", "", text, flags=re.I)
                        planning_prompt = bind_fallback(prompt)
                        planning_prompt = re.sub(
                            r',?"planning_feedback"\s*:\s*"(?:\\.|[^"\\])*"',
                            "", planning_prompt)
                        planner_stage = {**stage_contract,"objective":bind_fallback(stage_contract["objective"]),
                                         "checks":[{**row,"description":bind_fallback(row["description"])}
                                                   for row in stage_contract["checks"]]}
                        planner_stage.pop("planning_feedback",None)
            if figure_tools:
                resolution = figure_tools
            elif host == "unreal" and unreal_areas in ({"levels"}, {"player"}):
                from tech_connector.services.universal_dcc_api_service import typed_operation_descriptors
                keys = {"level.create_validation_map", "level.inspect_actor", "project.snapshot"}
                if unreal_areas == {"player"}:
                    keys |= {"blueprint.create_from_template","blueprint.add_component","blueprint.apply_graph_spec",
                             "blueprint.development_context","input.create_action","input.add_mapping",
                             "input.create_mapping_context","input.inspect_mapping_context",
                             "blueprint.search_node_actions","blueprint.describe_node_action",
                             "runtime.inspect_character","runtime.pie_begin","runtime.pie_end",
                             "runtime.inject_key","script.run"}
                tools = [row for row in typed_operation_descriptors(host) if row["key"] in keys]
                discovery = (facade.resolve_api_request(retrieval_request, progressive=True)
                             if "player" in unreal_areas else None)
                resolution = development_stage_resolution(host, retrieval_focus, tools, discovery=discovery)
            else:
                resolution = facade.resolve_api_request(retrieval_request)
        candidates = [
            {"kind":"dcc_api_resolution","source":"offline_dcc_api_resolver","value":resolution,"confidence":1.0},
            {"kind":"host_session","source":"live_bridge","value":{**session,"host":host},"confidence":1.0},
            {"kind":"explicit_request_constraints","source":"user_request","value":explicit_request_constraints(prompt),"confidence":1.0},
        ]
        candidates.extend(references)
        if host == "unreal" and not stage_contract and optional_asset_inventory is None:
            from tech_connector.services.dcc_development_context_service import (
                asset_directory_evidence, needs_asset_directory)
            if needs_asset_directory(resolution):
                facade.selected_port = port
                try:
                    listing = facade.run_operation("project.snapshot", timeout=6)
                except (ConnectionError, TimeoutError, RuntimeError):
                    listing = None
                if isinstance(listing, dict) and listing.get("ok") is True:
                    directory = asset_directory_evidence(listing.get("result"))
                    if directory:
                        candidates.append(directory)
        if stage_contract:
            candidates.append({"kind":"development_part","source":"saved_development_plan",
                               "value":planner_stage,"confidence":1.0})
        if optional_asset_inventory is not None:
            candidates.append({"kind":"optional_asset_inventory","source":"live_project_snapshot",
                               "value":optional_asset_inventory,"confidence":1.0})
        if jira_packet:
            candidates.append({"kind":"jira_task_requirements","source":"jira_api_untrusted_requirements",
                               "value":jira_packet["planning_text"],"confidence":1.0})
        planning_settings = dict(self.settings)
        if stage_contract and host in {"unreal","tech_connector"}:
            # Saved parts already have a bounded deliverable. Reserve output
            # for the part, not a full multi-system game build.
            planning_settings.setdefault("dcc_planning_response_tokens", 2304)
        from tech_connector.services.prompt.prompt_execution_context_service import (
            attach_recovery_outline, rebind_recovered_plan, review_development_plan)
        from tech_connector.services.prompt.development_requirements import active_requirement_sources

        intent = {"host":host,"primary_route":"dcc_execute","live_host_execution_requested":True,
                  "mutation_requested":True,"confidence":.99}
        facts = {"settings":planning_settings,"host_hint":host,"project_root":self.project_root,
                 "application_selection":{**selection,"application":host,"port":port},
                 "prior_result_metadata":request_context.extras.get("prior_result_metadata") or {},
                 "development_context":development_context(request_context,host,workspace_bound=True,session=session)}
        if behavior is not None:
            facts["behavior_hint"] = {"inputs":behavior_contract["inputs"], "output":behavior_contract["output"],
                "expression":behavior["expression"], "example_count":behavior["cases"],
                "scope":"Pure state rule only. Bind to inspected host data and verify the actual behavior."}
        objective = ""
        if planner_stage:
            objective = "\n".join("- " + text for text in [planner_stage["objective"], *[
                row["description"] for row in planner_stage.get("checks", [])]])
        # Saved parts already contain the assigned issue requirements. Keep
        # full issue evidence but never turn every stage into the whole task.
        sources = active_requirement_sources(objective or planning_prompt, facts["development_context"],
                                             jira=None if planner_stage else jira_packet)
        if sources:
            facts["_requirement_sources"] = sources
        planning, evidence = plan_prompt_with_context(planning_prompt, intent, {}, {}, candidates, {}, facts=facts)
        planning, evidence = rebind_recovered_plan(planning_prompt, planning, evidence, intent,
            {}, {}, {}, facts, sources=sources, objective=objective)
        if planning.get("planning_failure") or not planning.get("function_calls"):
            if behavior is not None:
                planning = {**planning, "behavior_probe":behavior}
            return {"ok":False,"status":"planning_failed","error":planning.get("planning_failure") or "No executable development plan was produced.","planning_result":planning}
        planning = review_development_plan(planning_prompt, planning, intent, evidence, facts,
            objective=objective, sources=sources)
        if behavior is not None:
            planning = {**planning, "behavior_probe":behavior}
        review = planning["request_plan_verification"]
        if not review.get("matches_request"):
            if review.get("status") == "verifier_unavailable":
                return {"ok":False, "status":"verification_unavailable", "planning_result":planning,
                        "error":review.get("error") or review.get("reason") or "The planning review did not finish. No edit ran."}
            attach_recovery_outline(objective or planning_prompt, planning, facts, sources=sources)
            return {"ok":False, "status":"planning_failed", "planning_result":planning,
                    "error":review.get("reason") or "The proposed actions do not cover the complete request."}
        graph = ActionGraphProvider()._plan_from_route_decision(request_context,{"execution_context":{"planning_result":planning}})
        if not graph or not graph.get("actions"):
            return {"ok":False,"status":"planning_failed","error":"The development plan could not be compiled.","planning_result":planning}
        for action in graph["actions"]:
            arguments = action.get("args") or {}
            if (arguments.get("host") != host or arguments.get("session_port", port) != port
                    or (arguments.get("params") or {}).get("session_port",port) != port):
                return {"ok":False,"status":"planning_failed","error":"The generated plan changed the selected host or session. No edits were run.","planning_result":planning}
        if references:
            from tech_connector.services.dcc_development_context_service import retains_reference_bindings
            if not retains_reference_bindings(references, graph):
                return {"ok":False,"status":"context_required",
                        "error":"The plan lost a live reference. Refresh the reference sessions before editing."}
        graph["dcc_session_ports"] = {host:port} if port is not None else {}
        graph["host_session_snapshot"] = session
        return {"ok":True,"status":"planned","graph":graph,"planning_result":planning,
                "approval":ActionExecutionEngine().analyze_approval_requirements(graph)}

    @_pin_development_provider
    def build_development(self, prompt: str, *, host: str, session_port: int | None = None,
                          context: dict[str, Any] | None = None,
                          approved: bool = False, dry_run: bool = False,
                          behavior_contract: dict[str, Any] | None = None,
                          submission_id: str | None = None) -> dict[str, Any]:
        """Build from a prompt. Only covered, passing checks count as a successful build."""
        options = {"behavior_contract":behavior_contract} if behavior_contract is not None else {}
        if context is not None:
            options["context"] = context
        planned = self.plan_development(prompt,host=host,session_port=session_port,**options)
        if not planned.get("ok") or planned.get("status") == "project_planned":
            return planned
        report = self.execute_action_graph(planned["graph"], approved=approved is True, dry_run=dry_run,
                                           submission_id=submission_id, policy={"original_prompt":prompt})
        outcome = report.get("outcome") or {}
        decision = _acceptance(report, preview=dry_run)
        return {**planned, **decision, "report":report, "outcome":outcome,
                "submission_id":report.get("submission_id")}

    def prepare_recoverable_submission(self, graph, **kwargs):
        """Prepare a pinned graph with independent postconditions before approval."""
        kwargs.setdefault("project_root",self.project_root)
        return prepare_recoverable_submission(graph,**kwargs)

    def capability_inventory(self, **kwargs):
        kwargs.setdefault("project_root", self.project_root or None)
        return capability_inventory(**kwargs)

    @staticmethod
    def operation_coverage(hosts=None):
        return operation_coverage(hosts)

    @staticmethod
    def describe_operation_contract(host: str, operation: str) -> dict[str, Any]:
        """Return offline registration and readback details for one host operation."""
        return describe_operation_contract(host, operation)

    @staticmethod
    def capture_execution(*, include_payloads: bool = False):
        """Return a context manager for in-memory diagnostics in the calling context."""
        return capture_execution(include_payloads=include_payloads)

    @staticmethod
    def replay_execution(trace: dict, *, execution_id: str | None = None, responses: dict | None = None) -> dict:
        """Evaluate captured graph checks offline without application access."""
        return replay_execution(trace, execution_id=execution_id, responses=responses)

    @_pin_development_provider
    def execute_action_graph(
        self,
        graph: dict[str, Any],
        *,
        approved: bool = False,
        dry_run: bool = False,
        policy: dict[str, Any] | None = None,
        submission_id: str | None = None,
        state_readers=None, condition_review=None, branch_recovery=None,
    ) -> dict[str, Any]:
        """Reuse submission_id on a transport retry. Use a new ID for a deliberate new run."""
        from uuid import uuid4
        entitlement = self._require_unlocked()
        merged_policy = {
            "official_api": True,
            "settings": dict(self.settings),
            "license_tier": entitlement.tier,
            "original_prompt": graph.get("goal") or graph.get("prompt") or "",
            "pipeline_live_preflight": "required",
            **(policy or {}),
        }
        merged_policy["submission_id"] = str(submission_id or merged_policy.get("submission_id") or uuid4().hex)
        if self.project_root:
            merged_policy.setdefault("project_root", self.project_root)
        context = ExecutionContext(
            project_root=self.project_root,
            project_roots=_project_roots(self.project_root, self.settings),
            approved=approved is True,
            dry_run=dry_run,
            policy=merged_policy,
            services={"state_readers": state_readers or {}, "condition_review": condition_review,
                      "branch_recovery": branch_recovery},
        )
        report = ActionExecutionEngine(default_action_handler_registry()).execute_plan(graph, context)
        report["submission_id"] = merged_policy["submission_id"]
        return report

    def reconcile_submission(self, graph, *, submission_id, readback_contracts=None, original_prompt=None,
                             state_contracts=None, state_readers=None, policy=None, condition_review=None):
        """Reinspect a prior submission using its review policy, without replaying any edit."""
        from tech_connector.services.submission_recovery import reconcile
        from tech_connector.services.state_inspection import controller_review
        source = policy or {}
        review = controller_review(source)
        if readback_contracts is not None:
            review["readback_contracts"] = readback_contracts
        if state_contracts is not None:
            review["state_contracts"] = state_contracts
        if original_prompt is None:
            original_prompt = source.get("original_prompt") or source.get("goal")
        entitlement = self._require_unlocked()
        context = ExecutionContext(project_root=self.project_root,
            project_roots=_project_roots(self.project_root, self.settings),
            policy={"official_api":True, "settings":dict(self.settings), "license_tier":entitlement.tier,
                    "original_prompt":original_prompt, **review},
            services={"state_readers":state_readers or {}, "condition_review": condition_review})
        return reconcile(ActionExecutionEngine(default_action_handler_registry()), graph, context, submission_id)

    def execute_prompt_chain(
        self,
        prompts: str | list[str] | tuple[str, ...],
        *,
        approved: bool = False,
        dry_run: bool = False,
        stop_on_error: bool = True,
        policy: dict[str, Any] | None = None,
        project_roots: list[str] | None = None,
    ) -> APIResult:
        """Plan and execute a sequential natural-language prompt chain."""
        from uuid import uuid4
        from tech_connector.services.execution_journal import fingerprint
        chain_id = str((policy or {}).get("submission_id") or uuid4().hex)
        try:
            entitlement = self._require_unlocked()
            steps = _normalize_prompt_chain(prompts)
            if not steps:
                return APIResult(ok=False, error="Prompt chain is empty.", entitlement=entitlement.to_dict())
            roots = list(project_roots or _project_roots(self.project_root, self.settings))
            results = []
            stopped = False
            stop_reason = ""
            for index, prompt in enumerate(steps, start=1):
                graph = plan_prompt_to_action_graph(prompt, roots)
                step_policy = {
                    **(policy or {}),
                    "prompt_chain": True,
                    "original_prompt": prompt,
                    "chain_index": index,
                    "chain_count": len(steps),
                    "submission_id": fingerprint(["prompt_chain", chain_id, index]),
                }
                report = self.execute_action_graph(
                    graph,
                    approved=approved is True,
                    dry_run=dry_run,
                    policy=step_policy,
                )
                decision = _acceptance(report, preview=dry_run)
                success = decision["ok"]
                step_result = {
                    "index": index,
                    "prompt": prompt,
                    "understanding": graph.get("goal") or graph.get("prompt") or prompt,
                    "intent": graph.get("intent") or "",
                    "confidence": graph.get("confidence"),
                    "graph": graph,
                    "execution": report,
                    **decision,
                }
                results.append(step_result)
                if not success and (stop_on_error or decision["requires_inspection"]):
                    stopped = True
                    stop_reason = f"Step {index} ended with status {decision['status']}."
                    if decision["requires_inspection"]:
                        stop_reason += " Inspect existing state before continuing."
                    break
            ok = len(results) == len(steps) and all(step.get("ok") for step in results)
            tag = self._tag(entitlement, operation="execute_prompt_chain")
            if self.project_root:
                write_project_provenance_marker(self.project_root, tag)
            return APIResult(
                ok=ok,
                result={
                    "schema": "tech_connector.prompt_chain_execution.v1",
                    "submission_id": chain_id,
                    "verified": ok and not dry_run,
                    "preview_ok": ok and dry_run,
                    "verified_steps": sum(step["verified"] for step in results),
                    "step_count": len(steps),
                    "attempted_steps": len(results),
                    "completed_steps": sum(step["ok"] for step in results),
                    "stopped": stopped,
                    "stop_reason": stop_reason,
                    "steps": results,
                },
                error="" if ok else stop_reason or "One or more prompt chain steps failed.",
                entitlement=entitlement.to_dict(),
                provenance=tag,
            )
        except Exception as exc:
            return APIResult(ok=False, error=str(exc))

    def generate_pipeline_from_prompt(
        self,
        prompt: str,
        *,
        name: str = "headless_pipeline",
        stamp_provenance: bool = True,
    ) -> APIResult:
        try:
            entitlement = self._require_unlocked()
            graph = self.plan_prompt(prompt)
            workflow_plan = workflow_plan_from_action_graph(graph) or {}
            if not workflow_plan.get("success"):
                return APIResult(
                    ok=False,
                    error="Prompt did not resolve to a complete workflow plan.",
                    result={"graph": graph, "workflow_plan": workflow_plan},
                    entitlement=entitlement.to_dict(),
                )
            code = generate_pipeline_code_from_graph(
                name,
                prompt,
                workflow_plan.get("steps") or [],
                view=_WorkflowPlanView(workflow_plan),
            )
            tag = self._tag(entitlement, operation="generate_pipeline_from_prompt")
            if stamp_provenance:
                code = apply_python_provenance(code, tag)
            return APIResult(ok=True, result={"code": code, "graph": graph, "workflow_plan": workflow_plan}, entitlement=entitlement.to_dict(), provenance=tag)
        except Exception as exc:
            return APIResult(ok=False, error=str(exc))

    def call_function(
        self,
        entry_point: str,
        *args: Any,
        kwargs: dict[str, Any] | None = None,
        extra_roots: list[str] | None = None,
        stamp_project_provenance: bool = False,
    ) -> APIResult:
        """Call an approved Python function through the official API boundary."""
        try:
            entitlement = self._require_unlocked()
            roots = list(extra_roots or _project_roots(self.project_root, self.settings))
            fn = _import_callable(entry_point, extra_roots=roots)
            signature = str(inspect.signature(fn))
            result = fn(*args, **(kwargs or {}))
            tag = self._tag(entitlement, operation=f"call_function:{entry_point}")
            if stamp_project_provenance and self.project_root:
                write_project_provenance_marker(self.project_root, tag)
            return APIResult(
                ok=True,
                result={"value": result, "entry_point": entry_point, "signature": signature},
                entitlement=entitlement.to_dict(),
                provenance=tag,
            )
        except Exception as exc:
            return APIResult(ok=False, error=str(exc))

    def _call_dcc_function_impl(
        self,
        entry_point: str,
        *args: Any,
        host: str = "",
        kwargs: dict[str, Any] | None = None,
        stamp_project_provenance: bool = True,
    ) -> APIResult:
        """Call a DCC package function inside the target host process.

        This is the official API path for functions that require Maya, Unreal,
        Blender, MotionBuilder, Houdini, Substance Painter, or another host
        runtime. Unlike `call_function`, this does not import the target module
        in normal Python; it asks the host bridge to import and run it in the DCC.
        """
        try:
            entitlement = self._require_unlocked()
            host_key = _normalize_host(host)
            fn_args = list(args)
            fn_kwargs = dict(kwargs or {})
            router = self.command_router
            if not host_key and hasattr(router, "host_for_tool_function"):
                host_key = str(router.host_for_tool_function(entry_point) or "")
            if host_key:
                ok, output = self._call_dcc_bridge_function(host_key, entry_point, fn_args, fn_kwargs)
                label = f"{host_key.replace('_', ' ').title()} Function"
            else:
                payload = {"function": entry_point, "args": fn_args, "kwargs": fn_kwargs}
                label, ok, output = router.execute_tool_function_from_text(json.dumps(payload))
            tag = self._tag(entitlement, operation=f"call_dcc_function:{entry_point}")
            if stamp_project_provenance and self.project_root:
                write_project_provenance_marker(self.project_root, tag)
            return APIResult(
                ok=bool(ok),
                result={"label": label, "host": host_key, "entry_point": entry_point, "output": output},
                error="" if ok else str(output),
                entitlement=entitlement.to_dict(),
                provenance=tag,
            )
        except Exception as exc:
            return APIResult(ok=False, error=str(exc))

    def _call_dcc_bridge_function(
        self,
        host: str,
        entry_point: str,
        args: list[Any],
        kwargs: dict[str, Any],
    ) -> tuple[bool, str]:
        router = self.command_router
        host = _normalize_host(host)
        if host == "unreal":
            bridge = getattr(router, "unreal", None)
            if bridge and hasattr(bridge, "call"):
                return bridge.call(entry_point, args=args, kwargs=kwargs)
        bridge = None
        if hasattr(router, "_host_bridge_for_operation"):
            bridge = router._host_bridge_for_operation(host)
        if bridge and hasattr(bridge, "call_function"):
            return bridge.call_function(entry_point, args=args, kwargs=kwargs)
        if hasattr(router, "execute_tool_function_from_text"):
            import json

            label, ok, output = router.execute_tool_function_from_text(
                json.dumps({"function": entry_point, "args": args, "kwargs": kwargs})
            )
            return bool(ok), str(output)
        return False, f"No DCC bridge call function is configured for host: {host}"

    def dry_run_prompt(self, prompt: str) -> dict[str, Any]:
        graph = self.plan_prompt(prompt)
        return self.execute_action_graph(graph, dry_run=True)


class IntegrationsAPINamespace:
    """Connected services and chat smart-function operations."""

    def __init__(self, api: TechConnectorHeadlessAPI) -> None:
        self._api = api

    def jira_task_context(self, issue: str) -> APIResult:
        """Read task requirements and report missing context before development."""
        try:
            entitlement = self._api._require_unlocked()
            from tech_connector.services.jira_task_context_service import get_jira_task_context
            packet = get_jira_task_context(self._api.settings, issue)
            return APIResult(ok=bool(packet.get("ok")), result=packet,
                             error=str(packet.get("error") or ""), entitlement=entitlement.to_dict())
        except Exception as exc:
            return APIResult(ok=False, error=str(exc))

    def jira_tasks(self, query: str = "", *, jql: str = "", limit: int = 20) -> APIResult:
        """Find real tasks; search summaries are not executable requirements."""
        try:
            entitlement = self._api._require_unlocked()
            from tech_connector.services.atlassian_service import search_jira_issues
            ok, issues, message = search_jira_issues(self._api.settings, query, jql=jql, limit=limit)
            return APIResult(ok=ok, result={"issues": issues, "context_loaded": False},
                             error="" if ok else message, entitlement=entitlement.to_dict())
        except Exception as exc:
            return APIResult(ok=False, error=str(exc))

    def _run(self, operation: str, action: Callable[[], Any]) -> APIResult:
        entitlement = None
        try:
            entitlement = self._api._require_unlocked()
            return APIResult(
                ok=True,
                result={
                    "schema": f"{API_SCHEMA}.integrations",
                    "operation": operation,
                    "value": _serialize_public_value(action()),
                },
                entitlement=entitlement.to_dict(),
            )
        except Exception as exc:
            return APIResult(
                ok=False,
                error=str(exc),
                entitlement=entitlement.to_dict() if entitlement is not None else None,
            )

    def status(self, account_id: str = "") -> APIResult:
        """Return sanitized configuration status for one account or every account."""

        def _status() -> Any:
            from tech_connector.services.connected_account_service import (
                connected_account_status,
                connected_account_status_rows,
            )

            if str(account_id or "").strip():
                return connected_account_status(self._api.settings, account_id)
            return connected_account_status_rows(self._api.settings)

        return self._run("integrations.status", _status)

    def applications(self) -> APIResult:
        """Return combined DCC bridge, license, and connected-service status."""

        from tech_connector.services.connected_account_service import connected_application_status

        return self._run(
            "integrations.applications",
            lambda: connected_application_status(self._api.settings, self._api.command_router),
        )

    def suggest(
        self,
        query: str = "",
        *,
        active_hosts: Iterable[str] = (),
        limit: int = 20,
    ) -> APIResult:
        """Return typed chat smart-function completions such as Slack and Maya targets."""

        def _suggest() -> Any:
            from tech_connector.game_engine.integration.dcc_smart_search_service import (
                smart_search_suggestions,
            )

            return smart_search_suggestions(
                query,
                active_hosts=active_hosts,
                limit=max(1, min(int(limit), 100)),
                settings=self._api.settings,
            )

        return self._run("integrations.suggest", _suggest)

    def resolve(self, text: str) -> APIResult:
        """Resolve selected smart references into deterministic, setup-aware context."""

        def _resolve() -> str:
            from tech_connector.game_engine.integration.dcc_smart_search_service import (
                smart_search_context_block,
            )

            return smart_search_context_block(text, settings=self._api.settings)

        return self._run("integrations.resolve", _resolve)

    def targets(self, provider: str, *, refresh: bool = False) -> APIResult:
        """List cached or live Slack/Discord channels and users without returning tokens."""

        provider_id = str(provider or "").strip().lower()

        def _targets() -> dict[str, Any]:
            if provider_id not in {"slack", "discord"}:
                raise ValueError("provider must be 'slack' or 'discord'.")
            channel_key = f"{provider_id}_channels"
            user_key = f"{provider_id}_users"
            if not refresh:
                return {
                    "provider": provider_id,
                    "source": "cache",
                    "channels": list(self._api.settings.get(channel_key) or []),
                    "users": list(self._api.settings.get(user_key) or []),
                }
            from tech_connector.services.notification_service import (
                fetch_discord_channels_and_users,
                fetch_slack_channels_and_users,
            )

            fetch = (
                fetch_slack_channels_and_users
                if provider_id == "slack"
                else fetch_discord_channels_and_users
            )
            ok, data, message = fetch(self._api.settings)
            if not ok:
                raise RuntimeError(message)
            self._api.settings[channel_key] = list(data.get("channels") or [])
            self._api.settings[user_key] = list(data.get("users") or [])
            return {"provider": provider_id, "source": "live", **data, "message": message}

        return self._run("integrations.targets", _targets)

    def oauth_url(
        self,
        provider: str,
        *,
        client_id: str = "",
        redirect_uri: str = "",
    ) -> APIResult:
        """Return the official setup or OAuth authorization URL for a provider."""

        provider_id = str(provider or "").strip().lower()

        def _url() -> dict[str, str]:
            from tech_connector.services.connected_account_service import (
                get_atlassian_oauth_authorize_url,
                get_clickup_oauth_authorize_url,
                get_discord_oauth_authorize_url,
                get_slack_oauth_authorize_url,
            )

            handlers = {
                "slack": get_slack_oauth_authorize_url,
                "discord": get_discord_oauth_authorize_url,
                "atlassian": get_atlassian_oauth_authorize_url,
                "jira": get_atlassian_oauth_authorize_url,
                "confluence": get_atlassian_oauth_authorize_url,
                "clickup": get_clickup_oauth_authorize_url,
            }
            handler = handlers.get(provider_id)
            if handler is None:
                raise ValueError(f"Unsupported integration provider: {provider_id or '<empty>'}")
            return {
                "provider": provider_id,
                "url": handler(client_id=client_id, redirect_uri=redirect_uri),
            }

        return self._run("integrations.oauth_url", _url)

    def dispatch(
        self,
        text: str,
        *,
        default_title: str = "Tech Connector Output",
        approved: bool = False,
        dry_run: bool = False,
    ) -> APIResult:
        """Preview or execute inline Slack, Discord, Jira, Confluence, or ClickUp actions."""

        references = [
            {
                "provider": match.group(1).lower(),
                "target": str(match.group(2) or "").strip(),
            }
            for match in re.finditer(
                r"(?<!\w)@(slack|discord|jira|confluence|clickup|docs)(?:\.([A-Za-z0-9_.-]+))?",
                str(text or ""),
                re.IGNORECASE,
            )
        ]
        if not references:
            return APIResult(ok=False, error="No supported inline integration reference was found.")
        if dry_run:
            return self._run(
                "integrations.dispatch.preview",
                lambda: {
                    "dry_run": True,
                    "approved": False,
                    "references": references,
                    "text": str(text or ""),
                    "default_title": default_title,
                },
            )
        if approved is not True:
            return APIResult(
                ok=False,
                error="Integration dispatch requires approved=True; use dry_run=True to preview.",
            )

        entitlement = None
        try:
            entitlement = self._api._require_unlocked()
            from tech_connector.services.notification_service import parse_and_dispatch_inline_messaging

            results = parse_and_dispatch_inline_messaging(
                text,
                self._api.settings,
                default_title=default_title,
            )
            failures = [item for item in results if not item.get("ok")]
            payload = {
                "schema": f"{API_SCHEMA}.integrations",
                "operation": "integrations.dispatch",
                "value": {"references": references, "results": results},
            }
            if failures:
                return APIResult(
                    ok=False,
                    result=payload,
                    error="; ".join(str(item.get("message") or "Dispatch failed") for item in failures),
                    entitlement=entitlement.to_dict(),
                )
            return APIResult(ok=True, result=payload, entitlement=entitlement.to_dict())
        except Exception as exc:
            return APIResult(
                ok=False,
                error=str(exc),
                entitlement=entitlement.to_dict() if entitlement is not None else None,
            )


class DccHostAPINamespace:
    """Dynamic host namespace for official DCC API aliases."""

    def __init__(self, api: TechConnectorHeadlessAPI, host: str) -> None:
        self._api = api
        self._host = _normalize_host(host)

    def aliases(self) -> dict[str, str]:
        return dict(DCC_API_ALIASES.get(self._host, {}))

    def capabilities(self) -> dict[str, Any]:
        """Return the evidence-separated capability manifest for this host."""
        from tech_connector.game_engine.integration.dcc_capability_manifest_service import (
            build_dcc_capability_manifest,
        )

        return build_dcc_capability_manifest(host=self._host)

    def workflows(self) -> list[dict[str, Any]]:
        """Return versioned production workflows and their verification state."""
        manifest = self.capabilities()
        return list((manifest.get("hosts", {}).get(self._host, {}) or {}).get("workflows") or [])

    def plan_operation(self, prompt, operation_key, *, fields, context=None, constraints=None):
        """Plan one local typed action using an already inspected target."""
        from tech_connector.services.host_mcp_facade_service import HostMcpFacade
        self._api._require_unlocked()
        return HostMcpFacade(self._host).plan_operation(
            operation_key, prompt, fields=fields, context=context, constraints=constraints)

    def offline_qualification(self, *, refresh: bool = False) -> dict[str, Any]:
        """Qualify this host against official API and workflow contracts without launching it."""
        return self._api.dcc.offline_qualification(self._host, refresh=refresh)

    def develop(self, prompt: str, *, session_port: int | None = None, approved: bool = False,
                dry_run: bool = False, context: dict[str, Any] | None = None) -> dict[str, Any]:
        """Build from prose using the shared planner, bridge, checks and bounded repair."""
        return self._api.build_development(prompt,host=self._host,session_port=session_port,
                                          approved=approved is True,dry_run=dry_run,**({"context":context} if context is not None else {}))

    def native_catalog(self, namespace: str = "", *, limit: int = 0) -> APIResult:
        """List callable official Python members in an already connected host.

        Start at the host's default module, then pass a returned class or
        submodule path to inspect its members. This is live discovery, not a
        claim that every member can be serialized across the bridge.
        """
        try:
            entitlement = self._api._require_unlocked()
            from tech_connector.services.dcc.native_api_catalog_service import (
                native_catalog_source,
                parse_native_catalog_output,
                validate_native_namespace,
            )

            target = validate_native_namespace(self._host, namespace)
            router = self._api.command_router
            bridge = getattr(router, "unreal", None) if self._host == "unreal" else None
            if bridge is None and hasattr(router, "_host_bridge_for_operation"):
                bridge = router._host_bridge_for_operation(self._host)
            if bridge is None:
                raise RuntimeError(f"No connected {self._host} bridge is available.")
            source = native_catalog_source(target, limit=limit)
            if self._host == "unreal":
                if not hasattr(bridge, "execute_python"):
                    raise RuntimeError("The Unreal bridge does not support Python discovery.")
                response = bridge.execute_python(source, timeout=30.0, reset_globals=True)
                if not response.get("ok"):
                    raise RuntimeError(str(response.get("error") or "Unreal discovery failed."))
                payload = parse_native_catalog_output(response)
            else:
                if not hasattr(bridge, "execute"):
                    raise RuntimeError(f"The {self._host} bridge does not support Python discovery.")
                ok, output = bridge.execute(source, timeout=30.0)
                if not ok:
                    raise RuntimeError(str(output))
                payload = parse_native_catalog_output(output)
            return APIResult(ok=True, result={"host": self._host, **payload}, entitlement=entitlement.to_dict())
        except Exception as exc:
            return APIResult(ok=False, error=str(exc))

    def project_context(self, query: str = "", *, session_port: int | None = None,
                        refresh: bool = False, stop: bool = False) -> APIResult:
        """Start/read/stop bridge-bound continuous context; does not approve edits."""
        try:
            entitlement = self._api._require_unlocked()
            if stop:
                from tech_connector.services.continuous_project_context_service import project_context_monitor
                project_context_monitor().unwatch(self._host, session_port)
                return APIResult(ok=True, result=project_context_monitor().status(self._host, session_port), entitlement=entitlement.to_dict())
            from tech_connector.services.host_mcp_facade_service import HostMcpFacade
            facade = HostMcpFacade(self._host)
            if session_port is not None:
                selected = facade.select_session(session_port)
                if not selected.get("ok"):
                    return APIResult(ok=False, error=selected["error"], result=selected)
            value = facade.project_context(query, refresh=refresh, stop=stop, project_root=self._api.project_root)
            return APIResult(ok=bool(value.get("ok")), result=value,
                error=str(value.get("error") or ""), entitlement=entitlement.to_dict())
        except Exception as exc:
            return APIResult(ok=False, error=str(exc))

    def native_schemas(
        self, paths: list[str], *, session_port: int | None = None, timeout: float = 20.0,
    ) -> APIResult:
        """Read up to sixteen live native signatures through the shared MCP facade."""
        try:
            entitlement = self._api._require_unlocked()
            from tech_connector.services.host_mcp_facade_service import HostMcpFacade

            router = self._api.command_router
            bridge = getattr(router, "unreal", None) if self._host == "unreal" else None
            if bridge is None and hasattr(router, "_host_bridge_for_operation"):
                bridge = router._host_bridge_for_operation(self._host)
            if bridge is None:
                raise RuntimeError(f"No connected {self._host} bridge is available.")
            facade = HostMcpFacade(self._host, bridge=bridge)
            if session_port is not None:
                selected = facade.select_session(session_port)
                if not selected.get("ok"):
                    return APIResult(ok=False, error=selected["error"], result=selected)
            receipt = facade.native_api_schemas(paths, timeout=timeout)
            return APIResult(ok=bool(receipt.get("ok")), result=receipt,
                error=str(receipt.get("error") or ""), entitlement=entitlement.to_dict())
        except Exception as exc:
            return APIResult(ok=False, error=str(exc))

    def run_native_transaction(
        self,
        steps: list[dict[str, Any]],
        *,
        approved: bool = False,
        timeout: float = 120.0,
        session_port: int | None = None,
    ) -> APIResult:
        """Use the same verified multi-step executor as the host MCP gateway.

        Installation mutation/raw-execution policy still applies. Native
        objects stay inside one host request. Postconditions and recovery
        receipts are returned even when execution fails part way through.
        """
        try:
            entitlement = self._api._require_unlocked()
            from tech_connector.services.host_mcp_facade_service import HostMcpFacade

            router = self._api.command_router
            bridge = getattr(router, "unreal", None) if self._host == "unreal" else None
            if bridge is None and hasattr(router, "_host_bridge_for_operation"):
                bridge = router._host_bridge_for_operation(self._host)
            if bridge is None:
                raise RuntimeError(f"No connected {self._host} bridge is available.")
            facade = HostMcpFacade(self._host, bridge=bridge)
            if session_port is not None:
                selected = facade.select_session(session_port)
                if not selected.get("ok"):
                    return APIResult(ok=False, error=selected["error"], result=selected)
            receipt = facade.run_native_transaction(steps, approved=approved is True, timeout=timeout)
            return APIResult(
                ok=bool(receipt.get("ok")), result=receipt,
                error=str(receipt.get("error") or ""), entitlement=entitlement.to_dict(),
            )
        except Exception as exc:
            return APIResult(ok=False, error=str(exc))

    def resolve(self, name: str) -> str:
        key = _normalize_api_name(name)
        aliases = DCC_API_ALIASES.get(self._host, {})
        if key in aliases:
            return aliases[key]
        if "." in str(name):
            return str(name)
        from tech_connector.services.api_catalog_service import resolve_dcc_api_name

        return resolve_dcc_api_name(self._host, str(name), aliases=DCC_API_ALIASES)

    def call(self, name: str, *args: Any, kwargs: dict[str, Any] | None = None, **options: Any) -> APIResult:
        entry_point = self.resolve(name)
        return self._api._call_dcc_function_impl(
            entry_point,
            *args,
            host=self._host,
            kwargs=kwargs,
            stamp_project_provenance=bool(options.pop("stamp_project_provenance", True)),
        )

    def execute_python(self, source: str, *, timeout: float = 30.0) -> APIResult:
        """Run one Python script in a connected host, keeping host objects local.

        The script should print a JSON value when the caller needs structured
        output. Host objects cannot be carried between separate bridge calls.
        """
        try:
            entitlement = self._api._require_unlocked()
            if not isinstance(source, str) or not source.strip():
                raise ValueError("A non-empty Python script is required.")
            if self._host not in {"maya", "unreal", "blender", "houdini", "motionbuilder", "substance_painter", "3dsmax", "gimp"}:
                raise ValueError(f"Python execution is not configured for {self._host}.")
            router = self._api.command_router
            bridge = getattr(router, "unreal", None) if self._host == "unreal" else None
            if bridge is None and hasattr(router, "_host_bridge_for_operation"):
                bridge = router._host_bridge_for_operation(self._host)
            if bridge is None:
                raise RuntimeError(f"No connected {self._host} bridge is available.")
            if self._host == "unreal":
                if not hasattr(bridge, "execute_python"):
                    raise RuntimeError("The Unreal bridge does not support Python execution.")
                response = bridge.execute_python(source, timeout=timeout, reset_globals=True)
                ok = bool(response.get("ok"))
                output = response
                error = "" if ok else str(response.get("error") or "Unreal Python execution failed.")
            else:
                if not hasattr(bridge, "execute"):
                    raise RuntimeError(f"The {self._host} bridge does not support Python execution.")
                ok, output = bridge.execute(source, timeout=timeout)
                error = "" if ok else str(output)
            tag = self._api._tag(entitlement, operation=f"dcc.execute_python:{self._host}")
            if self._api.project_root:
                write_project_provenance_marker(self._api.project_root, tag)
            return APIResult(
                ok=ok,
                result={"host": self._host, "output": output},
                error=error,
                entitlement=entitlement.to_dict(),
                provenance=tag,
            )
        except Exception as exc:
            return APIResult(ok=False, error=str(exc))

    def __getattr__(self, name: str) -> Callable[..., APIResult]:
        if name.startswith("_"):
            raise AttributeError(name)

        def _caller(*args: Any, **kwargs: Any) -> APIResult:
            api_kwargs = kwargs.pop("kwargs", None)
            call_kwargs = dict(api_kwargs or {})
            call_kwargs.update(kwargs)
            return self.call(name, *args, kwargs=call_kwargs)

        _caller.__name__ = name
        return _caller


class DccAPINamespace:
    """Root namespace for DCC-specific official API calls."""

    def __init__(self, api: TechConnectorHeadlessAPI) -> None:
        self._api = api
        self.maya = DccHostAPINamespace(api, "maya")
        self.unreal = DccHostAPINamespace(api, "unreal")
        self.blender = DccHostAPINamespace(api, "blender")
        self.motionbuilder = DccHostAPINamespace(api, "motionbuilder")
        self.substance_painter = DccHostAPINamespace(api, "substance_painter")
        self.houdini = DccHostAPINamespace(api, "houdini")
        self.unity = DccHostAPINamespace(api, "unity")

    def host(self, host: str) -> DccHostAPINamespace:
        return DccHostAPINamespace(self._api, host)

    def aliases(self) -> dict[str, dict[str, str]]:
        return {host: dict(items) for host, items in DCC_API_ALIASES.items()}

    def catalog(self) -> dict[str, Any]:
        from tech_connector.services.api_catalog_service import discover_dcc_api_catalog

        return discover_dcc_api_catalog(aliases=DCC_API_ALIASES)

    def capabilities(self, host: str = "") -> dict[str, Any]:
        """Combine official references, native access, typed operations, workflows, and proof."""
        from tech_connector.game_engine.integration.dcc_capability_manifest_service import (
            build_dcc_capability_manifest,
        )

        return build_dcc_capability_manifest(host=host)

    def workflows(self, host: str = "") -> list[dict[str, Any]]:
        """List versioned production workflows without contacting a live host."""
        manifest = self.capabilities(host)
        return [
            workflow
            for row in manifest.get("hosts", {}).values()
            for workflow in row.get("workflows") or []
        ]

    def offline_qualification(self, host: str = "", *, refresh: bool = False) -> dict[str, Any]:
        """Run host-free official API, schema, safety, and workflow-contract checks."""
        from tech_connector.game_engine.integration.dcc_offline_api_qualification_service import (
            qualify_offline_dcc_api_contracts,
        )

        report = qualify_offline_dcc_api_contracts(refresh=refresh)
        if not str(host or "").strip():
            return report
        key = _normalize_host(host)
        selected = [row for row in report.get("hosts") or [] if row.get("host") == key]
        if not selected:
            raise ValueError(f"Unsupported DCC capability host: {host}")
        return {**report, "hosts": selected, "summary": {
            **dict(report.get("summary") or {}),
            "host_count": 1,
            "offline_api_qualified": sum(row.get("status") == "offline_api_qualified" for row in selected),
            "failed": sum(row.get("status") == "failed" for row in selected),
            "official_reference_count": sum(int(row.get("official_references", {}).get("count") or 0) for row in selected),
            "typed_operation_count": sum(int(row.get("typed_operation_count") or 0) for row in selected),
            "workflow_count": sum(len(row.get("workflows") or []) for row in selected),
        }}

    def prompt_qualification(self, host: str = "") -> dict[str, Any]:
        """Qualify scene-independent request grounding for every registered DCC operation."""
        from tech_connector.game_engine.integration.dcc_prompt_surface_qualification_service import (
            qualify_dcc_prompt_surfaces,
        )

        report = qualify_dcc_prompt_surfaces()
        if not str(host or "").strip():
            return report
        key = _normalize_host(host)
        if key == "unreal":
            from tech_connector.services.unreal.unreal_prompt_surface_service import (
                audit_unreal_prompt_surface,
            )

            return audit_unreal_prompt_surface()
        selected = [row for row in report.get("hosts") or [] if row.get("host") == key]
        if not selected:
            raise ValueError(f"Unsupported DCC prompt host: {host}")
        operation_count = sum(int(row.get("operation_count") or 0) for row in selected)
        qualified = sum(int(row.get("qualified_operation_count") or 0) for row in selected)
        return {
            **report,
            "hosts": selected,
            "operation_count": operation_count,
            "qualified_operation_count": qualified,
            "success_rate": qualified / operation_count if operation_count else 1.0,
            "prompt_grounding_complete": qualified == operation_count,
            "failures": [
                operation
                for row in selected
                for operation in row.get("operations") or []
                if not (
                    operation.get("label_grounded")
                    and operation.get("key_grounded")
                    and operation.get("polite_label_grounded")
                    and operation.get("contract_qualified")
                )
            ],
        }

    def release_readiness(self, host: str = "", *, verify_live_sessions: bool = False) -> dict[str, Any]:
        """Read durable host, source-parity, and production-workflow evidence.

        ``verify_live_sessions=False`` validates signed, fingerprint-bound
        receipts without requiring every vendor application to be open at the
        same time. Set it to ``True`` for an active-session continuity check.
        """
        from tech_connector.game_engine.integration.dcc_release_readiness_service import (
            audit_dcc_release_readiness,
        )

        report = audit_dcc_release_readiness(
            verify_live_host_sessions=bool(verify_live_sessions),
            verify_live_source_sessions=bool(verify_live_sessions),
        )
        if not str(host or "").strip():
            return report
        key = _normalize_host(host)
        selected = [row for row in report.get("hosts") or [] if row.get("host") == key]
        if not selected:
            raise ValueError(f"Unsupported DCC capability host: {host}")
        return {
            **report,
            "hosts": selected,
            "summary": {
                "host_count": 1,
                "release_qualified": sum(row.get("status") == "release_qualified" for row in selected),
                "structural": sum(row.get("status") == "structural" for row in selected),
                "incomplete": sum(row.get("status") == "incomplete" for row in selected),
            },
        }

    def qualify_release_host(
        self,
        host: str,
        *,
        workspace: str | Path,
        session_port: int | None = None,
        confirm_mutating: bool = False,
        install_recovery_verified: bool = False,
    ) -> dict[str, Any]:
        """Collect live release evidence against one selected host session.

        Identity and source-parity stages are read-only. Production workflow
        mutations remain disabled unless ``confirm_mutating=True`` is supplied.
        """
        from tech_connector.game_engine.integration.dcc_release_qualification_runner import (
            qualify_dcc_release_host,
        )

        return qualify_dcc_release_host(
            _normalize_host(host),
            workspace=workspace,
            session_port=session_port,
            confirm_mutating=bool(confirm_mutating),
            install_recovery_verified=bool(install_recovery_verified),
        )

    def native_catalog(self, host: str, namespace: str = "", *, limit: int = 0) -> APIResult:
        """Discover official Python callables from a connected DCC host."""
        return self.host(host).native_catalog(namespace, limit=limit)

    def native_schemas(self, host: str, paths: list[str], *, session_port: int | None = None,
                       timeout: float = 20.0) -> APIResult:
        """Read multiple exact native signatures in one host request."""
        return self.host(host).native_schemas(paths, session_port=session_port, timeout=timeout)

    def reference_search(self, query: str, *, host: str = "", limit: int = 50) -> dict[str, Any]:
        """Search bundled vendor API names offline; results are documentation links."""
        from tech_connector.services.official_api_reference_service import search_official_api_references

        return search_official_api_references(query, host=host, limit=limit)

    def open_source_mcp_options(self, *, host: str = "") -> dict[str, dict[str, Any]]:
        """Browse license-evidenced free MCP options offline; does not install or start them."""
        from tech_connector.services.vendor_mcp_service import free_open_source_mcp_options

        return free_open_source_mcp_options(_normalize_host(host) if host else "")


class DccFunctionCaller:
    """Callable namespace supporting both call_dcc_function(...) and host aliases."""

    def __init__(self, api: TechConnectorHeadlessAPI) -> None:
        self._api = api
        self.maya = DccHostAPINamespace(api, "maya")
        self.unreal = DccHostAPINamespace(api, "unreal")
        self.blender = DccHostAPINamespace(api, "blender")
        self.motionbuilder = DccHostAPINamespace(api, "motionbuilder")
        self.substance_painter = DccHostAPINamespace(api, "substance_painter")
        self.houdini = DccHostAPINamespace(api, "houdini")
        self.unity = DccHostAPINamespace(api, "unity")

    def __call__(self, entry_point: str, *args: Any, **kwargs: Any) -> APIResult:
        return self._api._call_dcc_function_impl(entry_point, *args, **kwargs)

    def host(self, host: str) -> DccHostAPINamespace:
        return DccHostAPINamespace(self._api, host)

    def aliases(self) -> dict[str, dict[str, str]]:
        return self._api.dcc.aliases()


def _run_namespace_action(
    api: TechConnectorHeadlessAPI,
    operation: str,
    action: Callable[[], Any],
    *,
    schema: str,
) -> APIResult:
    """Apply the same entitlement, serialization and provenance rules to editor actions."""
    entitlement = None
    try:
        entitlement = api._require_unlocked()
        result = action()
        tag = api._tag(entitlement, operation=operation)
        if api.project_root:
            write_project_provenance_marker(api.project_root, tag)
        return APIResult(
            ok=True,
            result={
                "schema": schema,
                "operation": operation,
                "value": _serialize_public_value(result),
            },
            entitlement=entitlement.to_dict(),
            provenance=tag,
        )
    except Exception as exc:
        return APIResult(
            ok=False,
            error=str(exc),
            entitlement=entitlement.to_dict() if entitlement is not None else None,
        )


class GameEngineAPINamespace:
    """High-level namespace for Kingdom game-engine operations."""

    def __init__(self, api: TechConnectorHeadlessAPI) -> None:
        self._api = api
        self._editor_api_instance: Any | None = None

    def _run(self, operation: str, action: Callable[[], Any], *, schema: str) -> APIResult:
        return _run_namespace_action(self._api, operation, action, schema=schema)

    def _engine(self):
        from tech_connector.game_engine.runtime import tc_engine_api

        return tc_engine_api.engine

    def _access_contract(self):
        from tech_connector.game_engine.runtime.tc_engine_api import engine_access_contract

        return engine_access_contract()

    def _editor_api(self):
        if not self._api.project_root:
            raise ValueError("project_root is required for Kingdom editor operations.")
        if self._editor_api_instance is None:
            from tech_connector.game_engine.assets import open_editor_api

            self._editor_api_instance = open_editor_api(self._api.project_root)
        return self._editor_api_instance

    @staticmethod
    def _editor_operation_names(editor: Any) -> tuple[str, ...]:
        contract = editor.capability_contract()
        names = {
            str(operation)
            for key, operations in contract.items()
            if key.endswith("_operations") and isinstance(operations, (list, tuple))
            for operation in operations
        }
        return tuple(sorted(names))

    def editor_capabilities(self) -> APIResult:
        """List the complete asset, level, build, and production editor contract."""
        return self._run(
            "kingdom.editor_capabilities",
            lambda: self._editor_api().capability_contract(),
            schema=f"{API_SCHEMA}.game_engine.editor_capabilities",
        )

    def capability_report(self) -> APIResult:
        """Inspect asset maturity and callable editor coverage for this project."""
        return self._run(
            "kingdom.capability_report",
            lambda: self._editor_api().capability_report(),
            schema=f"{API_SCHEMA}.game_engine.capability_report",
        )

    def competitive_readiness_report(self) -> APIResult:
        """Explain adopter-ready workflows, external dependencies, and shipping gaps."""
        return self._run(
            "kingdom.competitive_readiness_report",
            lambda: self._editor_api().competitive_readiness_report(),
            schema=f"{API_SCHEMA}.game_engine.competitive_readiness",
        )

    def editor_describe(self, operation: str = "") -> APIResult:
        """Inspect a Kingdom editor operation signature before calling it."""
        def _describe() -> dict[str, Any]:
            editor = self._editor_api()
            names = self._editor_operation_names(editor)
            requested = str(operation or "").strip()
            if requested and requested not in names:
                raise KeyError(f"Unknown Kingdom editor operation: {requested}")
            selected = (requested,) if requested else names
            rows = []
            for name in selected:
                handler = getattr(editor, name, None)
                if not callable(handler):
                    continue
                rows.append({
                    "name": name,
                    "signature": str(inspect.signature(handler)),
                    "documentation": inspect.getdoc(handler) or "",
                })
            return {"operation_count": len(rows), "operations": rows}

        return self._run(
            "kingdom.editor_describe",
            _describe,
            schema=f"{API_SCHEMA}.game_engine.editor_help",
        )

    def editor_call(self, operation: str, **kwargs: Any) -> APIResult:
        """Invoke a declared Kingdom editor operation with keyword arguments."""
        requested = str(operation or "").strip()

        def _invoke() -> Any:
            editor = self._editor_api()
            if requested not in self._editor_operation_names(editor):
                raise KeyError(f"Unknown Kingdom editor operation: {requested}")
            handler = getattr(editor, requested, None)
            if not callable(handler):
                raise RuntimeError(f"Kingdom editor operation is unavailable: {requested}")
            return handler(**dict(kwargs))

        return self._run(
            f"kingdom.editor_call:{requested or 'unknown'}",
            _invoke,
            schema=f"{API_SCHEMA}.game_engine.editor_result",
        )

    def access_contract(self) -> APIResult:
        return self._run(
            "kingdom.access_contract",
            lambda: self._access_contract(),
            schema=f"{API_SCHEMA}.game_engine_access_contract",
        )

    def configure_runtime(
        self,
        world: Any,
        *,
        target: str = "desktop",
        goal: str = "balanced",
        quality: str = "auto",
        backend: str = "auto",
        adaptive: bool = True,
        tick_rate: int | None = None,
    ) -> APIResult:
        return self._run(
            "kingdom.configure_runtime",
            lambda: self._engine().configure_runtime(
                world,
                target=target,
                goal=goal,
                quality=quality,
                backend=backend,
                adaptive=adaptive,
                tick_rate=tick_rate,
            ),
            schema=f"{API_SCHEMA}.game_engine.configure_runtime",
        )

    def create_effect(
        self,
        preset: str,
        *,
        target: str = "desktop",
        goal: str = "balanced",
        quality: str = "auto",
        seed: int = 1,
    ) -> APIResult:
        return self._run(
            "kingdom.create_effect",
            lambda: self._engine().create_effect(
                preset,
                target=target,
                goal=goal,
                quality=quality,
                seed=seed,
            ),
            schema=f"{API_SCHEMA}.game_engine.create_effect",
        )

    def update_running_game(
        self,
        scene_document: Any,
        scene_path: str | Path,
        *,
        force_full: bool = False,
    ) -> APIResult:
        return self._run(
            "kingdom.update_running_game",
            lambda: self._engine().update_running_game(
                scene_document,
                scene_path,
                force_full=force_full,
            ),
            schema=f"{API_SCHEMA}.game_engine.update_running_game",
        )

    def plan_playtest(
        self,
        *,
        target: str = "desktop",
        session_mode: str = "play_in_editor",
        changed_modes: list[str] | tuple[str, ...] = (),
        session_connected: bool = False,
    ) -> APIResult:
        return self._run(
            "kingdom.plan_playtest",
            lambda: self._engine().plan_playtest(
                target=target,
                session_mode=session_mode,
                changed_modes=changed_modes,
                session_connected=session_connected,
            ),
            schema=f"{API_SCHEMA}.game_engine.plan_playtest",
        )

    def audit_runtime(
        self, runtime: Any, *, determinism_receipt: dict[str, Any] | None = None,
        minimum_performance_samples: int = 30,
    ) -> APIResult:
        """Audit an existing engine runtime and return its readiness receipt."""
        return self._run(
            "kingdom.audit_runtime",
            lambda: self._engine().audit_runtime(
                runtime, determinism_receipt=determinism_receipt,
                minimum_performance_samples=minimum_performance_samples,
            ),
            schema=f"{API_SCHEMA}.game_engine.audit_runtime",
        )

    def qualify_runtime(
        self, runtime: Any, *, ticks: int = 30, repeats: int = 2,
        minimum_performance_samples: int = 30,
    ) -> APIResult:
        """Collect determinism and readiness receipts for an existing runtime."""
        return self._run(
            "kingdom.qualify_runtime",
            lambda: self._engine().qualify_runtime(
                runtime, ticks=ticks, repeats=repeats,
                minimum_performance_samples=minimum_performance_samples,
            ),
            schema=f"{API_SCHEMA}.game_engine.qualify_runtime",
        )

    def solve_grounded_animation(
        self, runtime: Any, limb_settings: Any, bone_positions: Any,
        ground_query: Any, **options: Any,
    ) -> APIResult:
        """Evaluate post-animation ground IK on an existing engine runtime."""
        return self._run(
            "kingdom.solve_grounded_animation",
            lambda: self._engine().solve_grounded_animation(
                runtime, limb_settings, bone_positions, ground_query, **options,
            ),
            schema=f"{API_SCHEMA}.game_engine.solve_grounded_animation",
        )

    def step_vehicle(
        self, runtime: Any, wheels: Any, chassis_position: Any,
        chassis_velocity: Any, controls: Any, ground_query: Any, **options: Any,
    ) -> APIResult:
        """Evaluate one vehicle simulation step on an existing engine runtime."""
        return self._run(
            "kingdom.step_vehicle",
            lambda: self._engine().step_vehicle(
                runtime, wheels, chassis_position, chassis_velocity, controls,
                ground_query, **options,
            ),
            schema=f"{API_SCHEMA}.game_engine.step_vehicle",
        )

    def create_character(self, world: Any, profile: Any) -> APIResult:
        return self._run(
            "kingdom.create_character",
            lambda: self._engine().create_character(world, profile),
            schema=f"{API_SCHEMA}.game_engine.create_character",
        )

    def decide_character(
        self,
        world: Any,
        character_id: str,
        actions: Any,
        *,
        available_affordances: Any = (),
        now: float = 0.0,
        model_proposal: Any = None,
    ) -> APIResult:
        return self._run(
            "kingdom.decide_character",
            lambda: self._engine().decide_character(
                world,
                character_id,
                actions,
                available_affordances=available_affordances,
                now=now,
                model_proposal=model_proposal,
            ),
            schema=f"{API_SCHEMA}.game_engine.decide_character",
        )

    def execute_world_intelligence(
        self,
        world: Any,
        runtime_state: Any,
        command: str,
        **payload: Any,
    ) -> APIResult:
        return self._run(
            "kingdom.execute_world_intelligence",
            lambda: self._engine().execute_world_intelligence(world, runtime_state, command, **payload),
            schema=f"{API_SCHEMA}.game_engine.execute_world_intelligence",
        )

    def create_game_experience(self, profile_id: str, game_types: Any, **options: Any) -> APIResult:
        return self._run(
            "kingdom.create_game_experience",
            lambda: self._engine().create_game_experience(profile_id, game_types, **options),
            schema=f"{API_SCHEMA}.game_engine.create_game_experience",
        )

    def validate_game_experience(self, profile: Any) -> APIResult:
        return self._run(
            "kingdom.validate_game_experience",
            lambda: self._engine().validate_game_experience(profile),
            schema=f"{API_SCHEMA}.game_engine.validate_game_experience",
        )

    def create_presentation(self, profile_id: str, visual_style: str, **options: Any) -> APIResult:
        return self._run(
            "kingdom.create_presentation",
            lambda: self._engine().create_presentation(profile_id, visual_style, **options),
            schema=f"{API_SCHEMA}.game_engine.create_presentation",
        )

    def preview_presentation(self, profile: Any, **options: Any) -> APIResult:
        return self._run(
            "kingdom.preview_presentation",
            lambda: self._engine().preview_presentation(profile, **options),
            schema=f"{API_SCHEMA}.game_engine.preview_presentation",
        )

    def graph_to_code(self, program: Any) -> APIResult:
        return self._run(
            "kingdom.graph_to_code",
            lambda: self._engine().graph_to_code(program),
            schema=f"{API_SCHEMA}.game_engine.graph_to_code",
        )

    def code_to_graph(self, source_code: str, previous: Any = None) -> APIResult:
        return self._run(
            "kingdom.code_to_graph",
            lambda: self._engine().code_to_graph(source_code, previous=previous),
            schema=f"{API_SCHEMA}.game_engine.code_to_graph",
        )

    def compile_graph(self, program_or_manifest: Any) -> APIResult:
        return self._run(
            "kingdom.compile_graph",
            lambda: self._engine().compile_graph(program_or_manifest),
            schema=f"{API_SCHEMA}.game_engine.compile_graph",
        )

    def execute_graph(self, program_or_manifest: Any, context: Any, **options: Any) -> APIResult:
        return self._run(
            "kingdom.execute_graph",
            lambda: self._engine().execute_graph(program_or_manifest, context, **options),
            schema=f"{API_SCHEMA}.game_engine.execute_graph",
        )

    def create_graph_runtime(self, program_or_manifest: Any, context: Any, **options: Any) -> APIResult:
        return self._run(
            "kingdom.create_graph_runtime",
            lambda: self._engine().create_graph_runtime(program_or_manifest, context, **options),
            schema=f"{API_SCHEMA}.game_engine.create_graph_runtime",
        )


class SceneViewerAPINamespace:
    """High-level namespace for The Garden / live scene command operations."""

    def __init__(self, api: TechConnectorHeadlessAPI) -> None:
        self._api = api

    def _run(self, operation: str, action: Callable[[], Any], *, schema: str) -> APIResult:
        return _run_namespace_action(self._api, operation, action, schema=schema)

    def _viewer(self):
        from tech_connector import viewer_cmds
        return viewer_cmds

    def commands(self) -> APIResult:
        return self._run(
            "garden.commands",
            lambda: self._viewer().commands(),
            schema=f"{API_SCHEMA}.scene_viewer.commands",
        )

    def search(self, query: str = "", *, department: str = "", limit: int = 50) -> APIResult:
        """Find registered scene commands by key, label, subject, or department."""
        def _search() -> dict[str, Any]:
            needle = str(query or "").strip().casefold()
            department_key = str(department or "").strip().casefold()
            if limit < 1:
                raise ValueError("limit must be positive")
            matches = [
                command for command in self._viewer().commands()
                if (not department_key or str(command.get("department", "")).casefold() == department_key)
                and (not needle or needle in " ".join(
                    str(command.get(key, "")) for key in ("key", "label", "department", "subjects", "notes")
                ).casefold())
            ]
            return {"total": len(matches), "commands": matches[:limit]}

        return self._run(
            "garden.search", _search,
            schema=f"{API_SCHEMA}.scene_viewer.search",
        )

    def describe(self, command: str) -> APIResult:
        """Return a scene command's target types, hosts, maturity, and gates."""
        def _describe() -> dict[str, Any]:
            requested = str(command or "").strip()
            for item in self._viewer().commands():
                if item.get("key") == requested:
                    return item
            raise KeyError(f"Unknown Garden scene command: {requested}")

        return self._run(
            "garden.describe", _describe,
            schema=f"{API_SCHEMA}.scene_viewer.describe",
        )

    def route(self, command: str, command_target: Any, **kwargs: Any) -> APIResult:
        return self._run(
            "garden.route",
            lambda: self._viewer().route(command, command_target, **kwargs),
            schema=f"{API_SCHEMA}.scene_viewer.route",
        )

    def execute_active(self, command: str, **kwargs: Any) -> APIResult:
        return self._run(
            "garden.execute_active",
            lambda: self._viewer().execute_active(command, **kwargs),
            schema=f"{API_SCHEMA}.scene_viewer.execute_active",
        )

    def target(self, *args: Any, **kwargs: Any) -> APIResult:
        return self._run(
            "garden.target",
            lambda: self._viewer().target(*args, **kwargs),
            schema=f"{API_SCHEMA}.scene_viewer.target",
        )

    def target_from_proxy(self, *args: Any, **kwargs: Any) -> APIResult:
        return self._run(
            "garden.target_from_proxy",
            lambda: self._viewer().target_from_proxy(*args, **kwargs),
            schema=f"{API_SCHEMA}.scene_viewer.target_from_proxy",
        )

    def active_viewer(self) -> APIResult:
        def _snapshot() -> dict[str, Any]:
            viewer_payload = self.active_viewer_payload()
            return {
                "viewer": viewer_payload,
                "has_active_viewer": bool(viewer_payload),
            }

        return self._run(
            "garden.active_viewer",
            _snapshot,
            schema=f"{API_SCHEMA}.scene_viewer.active_viewer",
        )

    def active_viewer_payload(self) -> Any:
        from tech_connector.game_engine.integration.active_viewer_command_service import active_viewer as _active_viewer

        viewer = _active_viewer()
        if viewer is None:
            return None
        return {
            "type": viewer.__class__.__name__,
            "module": viewer.__class__.__module__,
            "repr": str(viewer),
        }

    def register_active_viewer(self, viewer: Any) -> APIResult:
        def _run_register() -> dict[str, Any]:
            from tech_connector.game_engine.integration.active_viewer_command_service import register_active_viewer

            register_active_viewer(viewer)
            return {"registered": True}

        return self._run(
            "garden.register_active_viewer",
            _run_register,
            schema=f"{API_SCHEMA}.scene_viewer.register_active_viewer",
        )

    def unregister_active_viewer(self, viewer: Any) -> APIResult:
        def _run_unregister() -> dict[str, Any]:
            from tech_connector.game_engine.integration.active_viewer_command_service import unregister_active_viewer

            unregister_active_viewer(viewer)
            return {"unregistered": True}

        return self._run(
            "garden.unregister_active_viewer",
            _run_unregister,
            schema=f"{API_SCHEMA}.scene_viewer.unregister_active_viewer",
        )


class UnifiedGardenAPINamespace:
    """One public Garden API spanning engine authoring and its scene viewport.

    ``api.kingdom`` and ``api.scene_viewer`` remain compatibility aliases. New
    integrations should use ``api.garden`` so the Python surface matches the
    unified desktop workspace.
    """

    def __init__(self, editor: GameEngineAPINamespace, scene: SceneViewerAPINamespace) -> None:
        self._editor = editor
        self._scene = scene

    def capabilities(self) -> APIResult:
        editor_result = self._editor.editor_capabilities()
        scene_result = self._scene.commands()
        if not editor_result.ok:
            return editor_result
        if not scene_result.ok:
            return scene_result
        return APIResult(
            ok=True,
            result={
                "schema": f"{API_SCHEMA}.garden.capabilities",
                "operation": "garden.capabilities",
                "value": {
                    "workspace": "The Garden",
                    "editor": editor_result.result,
                    "scene": scene_result.result,
                    "compatibility_aliases": ["kingdom", "game_engine", "scene_viewer"],
                },
            },
            entitlement=editor_result.entitlement,
            provenance=editor_result.provenance,
        )

    def __getattr__(self, name: str) -> Any:
        editor_value = getattr(self._editor, name, None)
        if editor_value is not None:
            return editor_value
        scene_value = getattr(self._scene, name, None)
        if scene_value is not None:
            return scene_value
        raise AttributeError(f"Garden API has no operation {name!r}")


OPHANIM_EDITOR_ACTIONS: dict[str, str] = {
    "undo": "History", "redo": "History",
    "add_new_layer": "Layers", "duplicate_active_layer": "Layers",
    "delete_active_layer": "Layers", "toggle_active_layer_lock": "Layers",
    "move_active_layer": "Layers", "rename_active_layer": "Layers",
    "add_text_layer": "Layers", "edit_active_text": "Layers",
    "refresh_active_link": "Layers", "align_active_smart_layer": "Layers",
    "link_image_layer": "Layers", "add_layer_mask_to_active": "Layers",
    "toggle_layer_mask_edit": "Layers",
    "invert_selection": "Selection", "clear_selection": "Selection",
    "copy_selection_to_new_layer": "Selection", "delete_selected_pixels": "Selection",
    "paste_image_as_layer": "Selection", "crop_to_selection": "Selection",
    "copy_selection_to_clipboard": "Selection",
    "fit_image_to_view": "View", "zoom_image_view": "View",
    "flip_canvas_horizontal": "View", "flip_canvas_vertical": "View",
    "invert_active_layer_colors": "Color", "apply_gradient_map": "Color",
    "apply_brightness_contrast_adjustment": "Color",
    "apply_curves_levels_adjustment": "Color",
    "apply_hsv_vibrance_adjustment": "Color",
    "apply_exposure_gamma_adjustment": "Color",
    "apply_color_balance_adjustment": "Color",
    "add_drop_shadow_layer": "Effects",
    "apply_cel_shaded_filter": "Effects",
    "apply_notebook_sketch_filter": "Effects",
    "apply_sepia_vintage_filter": "Effects",
    "apply_pixel_art_filter": "Effects",
    "apply_posterize_threshold": "Effects",
    "apply_magic_cutout_segmentation": "Effects",
    "remove_background_ai": "Effects", "content_aware_fill": "Effects",
    "flip_normal_map_green_channel": "Textures",
    "import_pbr_texture_set": "Textures",
    "export_channel_packed_orm": "Textures",
    "bake_textures_to_material": "Textures", "bake_material_to_textures": "Textures",
    "apply_fix_to_dcc": "DCC", "apply_dcc_fix": "DCC",
}


class ImageEditorAPINamespace:
    """High-level namespace for Ophanim image-editor and viewport capture tooling."""

    def __init__(self, api: TechConnectorHeadlessAPI) -> None:
        self._api = api

    def _run(self, operation: str, action: Callable[[], Any], *, schema: str) -> APIResult:
        return _run_namespace_action(self._api, operation, action, schema=schema)

    def _editor(self):
        from tech_connector.ui.image_editor_widget import ImageEditorWindow

        return ImageEditorWindow

    @staticmethod
    def _active_editor_widget():
        from PySide6.QtWidgets import QApplication
        from tech_connector.ui.image_editor_widget import ImageEditorWidget, ImageEditorWindow

        application = QApplication.instance()
        if application is None:
            return None
        windows = list(getattr(ImageEditorWindow, "_instances", ()))
        window = next((item for item in reversed(windows) if item.isVisible()), None)
        if window is not None and window.current_editor() is not None:
            return window.current_editor()
        # Ophanim is normally embedded in the Tech Connector workspace rather
        # than hosted by ImageEditorWindow. Include that first-class surface.
        editors = [item for item in application.allWidgets() if isinstance(item, ImageEditorWidget)]
        return next((item for item in reversed(editors) if item.isVisible()), editors[-1] if editors else None)

    def actions(self) -> APIResult:
        """List supported actions on the currently open Ophanim editor tab."""
        def _actions() -> list[dict[str, Any]]:
            from tech_connector.ui.image_editor_widget import ImageEditorWidget

            rows = []
            for name, category in sorted(OPHANIM_EDITOR_ACTIONS.items()):
                handler = getattr(ImageEditorWidget, name, None)
                rows.append({
                    "name": name,
                    "category": category,
                    "signature": str(inspect.signature(handler)) if callable(handler) else "unavailable",
                    "documentation": inspect.getdoc(handler) or "" if callable(handler) else "",
                    "requires_open_editor": True,
                    "available": callable(handler),
                })
            return rows

        return self._run(
            "ophanim.actions",
            _actions,
            schema=f"{API_SCHEMA}.ophanim.actions",
        )

    def invoke(self, action: str, *args: Any, kwargs: dict[str, Any] | None = None) -> APIResult:
        """Call an allowlisted action on an open editor tab; never opens a window."""
        name = str(action or "").strip()
        if name not in OPHANIM_EDITOR_ACTIONS:
            return APIResult(ok=False, error=f"Unsupported Ophanim action: {name or '<empty>'}")

        def _invoke() -> dict[str, Any]:
            from PySide6.QtCore import QThread
            from PySide6.QtWidgets import QApplication

            application = QApplication.instance()
            if application is None or QThread.currentThread() != application.thread():
                raise RuntimeError("Ophanim actions must run on the desktop UI thread.")
            editor = self._active_editor_widget()
            if editor is None:
                raise RuntimeError("No active Ophanim document is available.")
            method = getattr(editor, name, None)
            if not callable(method):
                raise RuntimeError(f"The open editor does not support {name}.")
            return {"action": name, "value": method(*args, **dict(kwargs or {}))}

        return self._run("ophanim.invoke", _invoke, schema=f"{API_SCHEMA}.ophanim.invoke")

    def capture_viewport(self, dcc_name: str = "Autodesk Maya", *, as_data_url: bool = True, return_path: bool = False) -> APIResult:
        def _capture() -> dict[str, Any]:
            from pathlib import Path
            from PySide6.QtCore import QByteArray, QBuffer, QIODevice
            import base64
            import tempfile
            from tech_connector.ui.image_editor_widget import capture_dcc_viewport_to_image

            qimg = capture_dcc_viewport_to_image(dcc_name)
            if qimg is None or qimg.isNull():
                return {"ok": False, "error": f"Viewport capture returned empty image for {dcc_name}."}
            result: dict[str, Any] = {
                "width": int(qimg.width()),
                "height": int(qimg.height()),
                "format": str(qimg.format()),
            }
            if return_path:
                path = Path(tempfile.gettempdir()) / f"tc_ophanim_capture_{int(time.time()*1000)}.png"
                if qimg.save(str(path), "PNG"):
                    result.update({"path": str(path), "saved": True})
                else:
                    result.update({"saved": False, "path": str(path)})
            if as_data_url:
                ba = QByteArray()
                buffer = QBuffer(ba)
                buffer.open(QIODevice.WriteOnly)
                qimg.save(buffer, "PNG")
                result["data_url"] = "data:image/png;base64," + base64.b64encode(ba.data()).decode("ascii")
                result["ok"] = True
            else:
                result["ok"] = True
            return result

        return self._run(
            "ophanim.capture_viewport",
            _capture,
            schema=f"{API_SCHEMA}.ophanim.capture_viewport",
        )

    def open_image(self, image_path: str = "", *, show: bool = True) -> APIResult:
        def _open() -> dict[str, Any]:
            editor = self._editor().open_for_image(image_path)
            if show:
                if not editor.isVisible():
                    editor.show()
                editor.raise_()
                editor.activateWindow()
            result: dict[str, Any] = {
                "opened": bool(editor),
                "window_id": id(editor),
                "image_path": str(image_path or ""),
            }
            if show:
                result["visible"] = bool(editor.isVisible())
            return result

        return self._run(
            "ophanim.open_image",
            _open,
            schema=f"{API_SCHEMA}.ophanim.open_image",
        )

    def capture_and_open(self, dcc_name: str = "Autodesk Maya") -> APIResult:
        def _open_capture() -> dict[str, Any]:
            from tech_connector.ui.image_editor_widget import capture_dcc_viewport_to_image

            qimg = capture_dcc_viewport_to_image(dcc_name)
            if qimg is None or qimg.isNull():
                return {"ok": False, "error": f"Viewport capture returned empty image for {dcc_name}."}
            editor = self._editor()
            win = editor._instances[-1] if editor._instances else editor.open_for_image("")
            now = int(time.time())
            if hasattr(win, "add_new_canvas_tab"):
                win.add_new_canvas_tab(title=f"Capture_{dcc_name.replace(' ', '')}_{now}.png", qimage=qimg)
                win.show()
                win.raise_()
                win.activateWindow()
            return {
                "ok": True,
                "dcc_name": dcc_name,
                "window_id": id(win),
            }

        return self._run(
            "ophanim.capture_and_open",
            _open_capture,
            schema=f"{API_SCHEMA}.ophanim.capture_and_open",
        )


class UiAPINamespace:
    """Mirror the attached desktop UI action surface through API calls."""

    _MODULE_PREFIX = "tech_connector.app."

    def __init__(self, api: TechConnectorHeadlessAPI, ui_window: Any | None = None) -> None:
        self._api = api
        self._ui_window = ui_window

    def attach_window(self, ui_window: Any | None) -> None:
        self._ui_window = ui_window

    def _run(self, operation: str, action: Callable[[], Any], *, schema: str) -> APIResult:
        return _run_namespace_action(self._api, operation, action, schema=schema)

    def _require_window(self) -> Any:
        if self._ui_window is None:
            raise RuntimeError("No UI window is attached to this API instance.")
        return self._ui_window

    def _action_names(self) -> list[str]:
        window = self._ui_window
        if window is None:
            return []

        names: list[str] = []
        seen: set[str] = set()
        for name in dir(window):
            if not name or name.startswith("_"):
                continue
            attr = getattr(window, name, None)
            if not callable(attr):
                continue
            module = str(getattr(attr, "__module__", ""))
            if not module.startswith(self._MODULE_PREFIX):
                continue
            qualname = str(getattr(attr, "__qualname__", ""))
            if "." not in qualname:
                continue
            if name in seen:
                continue
            seen.add(name)
            names.append(name)
        names.sort()
        return names

    def _action_handler(self, action: str) -> Callable[..., APIResult]:
        def _invoke(*args: Any, **kwargs: Any) -> APIResult:
            return self.invoke(action, *args, **kwargs)

        _invoke.__name__ = action
        return _invoke

    def feature_handlers(self) -> dict[str, Callable[..., Any]]:
        handlers: dict[str, Callable[..., Any]] = {
            "catalog": self.catalog,
            "actions": self.actions,
            "invoke": self.invoke,
        }
        for action in self._action_names():
            handlers[action] = self._action_handler(action)
        return handlers

    def catalog(self) -> APIResult:
        return self._run(
            "ui.catalog",
            lambda: {
                "attached": bool(self._ui_window),
                "actions": self._action_names(),
            },
            schema=f"{API_SCHEMA}.ui.catalog",
        )

    def actions(self) -> APIResult:
        return self.catalog()

    def invoke(self, action: str, *args: Any, **kwargs: Any) -> APIResult:
        action = str(action or "").strip()
        if not action:
            return APIResult(ok=False, error="UI action is required.")

        def _invoke_action() -> Any:
            window = self._require_window()
            method = getattr(window, action, None)
            if method is None or not callable(method):
                raise AttributeError(f"UI action not found: {action}")
            return method(*args, **kwargs)

        return self._run(
            f"ui.invoke:{action}",
            _invoke_action,
            schema=f"{API_SCHEMA}.ui.invoke",
        )

    def __getattr__(self, name: str) -> Callable[..., APIResult]:
        if name.startswith("_"):
            raise AttributeError(name)
        if name in ("catalog", "actions", "invoke", "feature_handlers"):
            raise AttributeError(name)
        if name in self._action_names():

            def _caller(*args: Any, **kwargs: Any) -> APIResult:
                return self.invoke(name, *args, **kwargs)

            _caller.__name__ = name
            return _caller
        raise AttributeError(name)


def create_api(**kwargs: Any) -> TechConnectorHeadlessAPI:
    if "ui_window" not in kwargs:
        kwargs = dict(kwargs)
        kwargs["ui_window"] = get_default_ui_window()
    return TechConnectorHeadlessAPI(**kwargs)


def llm_queue_status() -> dict[str, Any]:
    """
        Returns process-wide LLM queue telemetry.
    :return: queue depth, capacity, counters, and request snapshots
    """
    return _llm_request_queue_snapshot()


def cancel_llm_request(
    request_id: str,
    reason: str = "Cancelled by API request.",
) -> bool:
    """
        Cancels queued work or detaches from an active provider request.
    :param request_id: queue request correlation identifier
    :param reason: user-facing cancellation reason
    :return: whether an active request was found
    """
    return _cancel_llm_request(request_id, reason)


def verify_license(settings: dict[str, Any] | None = None, *, license_secret: str | None = None) -> dict[str, Any]:
    return TechConnectorHeadlessAPI(settings=settings, license_secret=license_secret, require_entitlement=False).verify_license()


def plan_behavior(prompt: str, *, inputs: list[str] | None = None, output: str | None = None,
                  cases: list[dict[str, Any]] | None = None,
                  candidate: str | None = None, validation_cases: Sequence[dict[str, Any]] = (),
                  **kwargs: Any) -> dict[str, Any]:
    """Draft from a story, review a previous draft, or check examples with a full contract."""
    progress = kwargs.pop("progress_callback", None)
    return TechConnectorHeadlessAPI(**kwargs).plan_behavior(
        prompt, progress_callback=progress, inputs=inputs, output=output, cases=cases, candidate=candidate,
        validation_cases=validation_cases)


def plan_prompt(prompt: str, **kwargs: Any) -> dict[str, Any]:
    if "ui_window" not in kwargs:
        kwargs = dict(kwargs)
        kwargs["ui_window"] = get_default_ui_window()
    return TechConnectorHeadlessAPI(**kwargs).plan_prompt(prompt)


def plan_prompt_chain(prompts: str | list[str] | tuple[str, ...], **kwargs: Any) -> dict[str, Any]:
    if "ui_window" not in kwargs:
        kwargs = dict(kwargs)
        kwargs["ui_window"] = get_default_ui_window()
    return TechConnectorHeadlessAPI(**kwargs).plan_prompt_chain(prompts)


def prepare_recoverable_submission(graph, **kwargs):
    """Return strict policy, graph and stable ID to retain before dispatch. No live calls."""
    from tech_connector.services.submission_recovery import prepare_submission
    return prepare_submission(graph,**kwargs)


def capability_inventory(**kwargs):
    """Search across versioned vendor, application, project, registry and MCP evidence."""
    from tech_connector.services.capability_inventory import capability_inventory as inventory
    return inventory(**kwargs)


def operation_coverage(hosts=None):
    """Inspect declared operation and verification coverage without contacting hosts."""
    from tech_connector.services.execution_contracts import operation_coverage as census
    return census(hosts)


def describe_operation_contract(host: str, operation: str) -> dict[str, Any]:
    """Describe a registered operation, its declared results and available inspection bindings."""
    from tech_connector.services.execution_contracts import describe_operation_contract as describe
    return describe(host, operation)


def capture_execution(*, include_payloads: bool = False):
    """Capture a request in memory. Opt-in payloads can contain private project data."""
    from tech_connector.services.execution_diagnostics import capture_execution as capture
    return capture(include_payloads=include_payloads)


def replay_execution(trace: dict, *, execution_id: str | None = None, responses: dict | None = None) -> dict:
    """Compare captured assertions offline, optionally substituting raw response envelopes by ID."""
    from tech_connector.services.execution_diagnostics import replay_execution as replay
    return replay(trace, execution_id=execution_id, responses=responses)


def execute_action_graph(graph: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    if "ui_window" not in kwargs:
        kwargs = dict(kwargs)
        kwargs["ui_window"] = get_default_ui_window()
    api = TechConnectorHeadlessAPI(
        settings=kwargs.pop("settings", None),
        project_root=kwargs.pop("project_root", None),
        license_secret=kwargs.pop("license_secret", None),
        require_entitlement=kwargs.pop("require_entitlement", True),
        ui_window=kwargs.pop("ui_window", None),
        licensing_context=kwargs.pop("licensing_context", None),
        commercial_use=kwargs.pop("commercial_use", True),
        app_major_version=kwargs.pop("app_major_version", None),
    )
    return api.execute_action_graph(graph, **kwargs)


def reconcile_submission(graph, *, submission_id, readback_contracts=None, original_prompt=None, **kwargs):
    state_contracts = kwargs.pop("state_contracts", None)
    state_readers = kwargs.pop("state_readers", None)
    policy = kwargs.pop("policy", None)
    condition_review = kwargs.pop("condition_review", None)
    return TechConnectorHeadlessAPI(**kwargs).reconcile_submission(
        graph, submission_id=submission_id, readback_contracts=readback_contracts, policy=policy,
        original_prompt=original_prompt, state_contracts=state_contracts, state_readers=state_readers,
        condition_review=condition_review)


def execute_prompt_chain(prompts: str | list[str] | tuple[str, ...], **kwargs: Any) -> APIResult:
    if "ui_window" not in kwargs:
        kwargs = dict(kwargs)
        kwargs["ui_window"] = get_default_ui_window()
    api = TechConnectorHeadlessAPI(
        settings=kwargs.pop("settings", None),
        project_root=kwargs.pop("project_root", None),
        license_secret=kwargs.pop("license_secret", None),
        require_entitlement=kwargs.pop("require_entitlement", True),
        command_router=kwargs.pop("command_router", None),
        ui_window=kwargs.pop("ui_window", None),
        licensing_context=kwargs.pop("licensing_context", None),
        commercial_use=kwargs.pop("commercial_use", True),
        app_major_version=kwargs.pop("app_major_version", None),
    )
    return api.execute_prompt_chain(prompts, **kwargs)


def call_function(entry_point: str, *args: Any, **kwargs: Any) -> APIResult:
    if "ui_window" not in kwargs:
        kwargs = dict(kwargs)
        kwargs["ui_window"] = get_default_ui_window()
    api_kwargs = {
        key: kwargs.pop(key)
        for key in list(kwargs.keys())
        if key in {
            "settings", "project_root", "license_secret", "require_entitlement", "ui_window",
            "licensing_context", "commercial_use", "app_major_version",
        }
    }
    call_kwargs = kwargs.pop("kwargs", None)
    return TechConnectorHeadlessAPI(**api_kwargs).call_function(entry_point, *args, kwargs=call_kwargs, **kwargs)


def call_dcc_function(entry_point: str, *args: Any, **kwargs: Any) -> APIResult:
    if "ui_window" not in kwargs:
        kwargs = dict(kwargs)
        kwargs["ui_window"] = get_default_ui_window()
    api_kwargs = {
        key: kwargs.pop(key)
        for key in list(kwargs.keys())
        if key in {
            "settings", "project_root", "license_secret", "require_entitlement",
            "command_router", "ui_window", "licensing_context", "commercial_use",
            "app_major_version",
        }
    }
    call_kwargs = kwargs.pop("kwargs", None)
    return TechConnectorHeadlessAPI(**api_kwargs).call_dcc_function(entry_point, *args, kwargs=call_kwargs, **kwargs)


def integration_status(account_id: str = "", **kwargs: Any) -> APIResult:
    """Module-level convenience wrapper for ``api.integrations.status``."""

    return _reasoning_api_from_kwargs(kwargs).integrations.status(account_id)


def integration_suggestions(query: str = "", **kwargs: Any) -> APIResult:
    """Module-level convenience wrapper for smart integration completions."""

    api = _reasoning_api_from_kwargs(kwargs)
    return api.integrations.suggest(
        query,
        active_hosts=kwargs.pop("active_hosts", ()),
        limit=kwargs.pop("limit", 20),
    )


def dispatch_integration(text: str, **kwargs: Any) -> APIResult:
    """Module-level convenience wrapper for approval-aware integration dispatch."""

    api = _reasoning_api_from_kwargs(kwargs)
    return api.integrations.dispatch(
        text,
        default_title=kwargs.pop("default_title", "Tech Connector Output"),
        approved=kwargs.pop("approved", False) is True,
        dry_run=bool(kwargs.pop("dry_run", False)),
    )


def _reasoning_api_from_kwargs(kwargs: dict[str, Any]) -> TechConnectorHeadlessAPI:
    kwargs = dict(kwargs)
    if "ui_window" not in kwargs:
        kwargs["ui_window"] = get_default_ui_window()
    api_kwargs = {
        key: kwargs.pop(key)
        for key in list(kwargs.keys())
        if key in {
            "settings",
            "project_root",
            "license_secret",
            "require_entitlement",
            "command_router",
            "runtime_kernel",
            "runtime_packages",
            "ui_window",
            "licensing_context",
            "commercial_use",
            "app_major_version",
        }
    }
    return TechConnectorHeadlessAPI(**api_kwargs)


def reasoning_capabilities(**kwargs: Any) -> dict[str, Any]:
    if "ui_window" not in kwargs:
        kwargs = dict(kwargs)
        kwargs["ui_window"] = get_default_ui_window()
    return _reasoning_api_from_kwargs(kwargs).reasoning.capabilities()


def reasoning_snapshot(prompt: str = "", **kwargs: Any) -> APIResult:
    if "ui_window" not in kwargs:
        kwargs = dict(kwargs)
        kwargs["ui_window"] = get_default_ui_window()
    api = _reasoning_api_from_kwargs(kwargs)
    return api.reasoning.snapshot(prompt, context=kwargs.pop("context", None))


def prepare_reasoning_request(prompt: str, **kwargs: Any) -> APIResult:
    if "ui_window" not in kwargs:
        kwargs = dict(kwargs)
        kwargs["ui_window"] = get_default_ui_window()
    api = _reasoning_api_from_kwargs(kwargs)
    return api.reasoning.prepare(prompt, context=kwargs.pop("context", None))


def run_reasoning(prompt: str, **kwargs: Any) -> APIResult:
    if "ui_window" not in kwargs:
        kwargs = dict(kwargs)
        kwargs["ui_window"] = get_default_ui_window()
    api = _reasoning_api_from_kwargs(kwargs)
    return api.reasoning.run(
        prompt,
        context=kwargs.pop("context", None),
        progress_callback=kwargs.pop("progress_callback", None),
        activity_callback=kwargs.pop("activity_callback", None),
    )


def run_reasoning_chain(prompts: str | list[str] | tuple[str, ...], **kwargs: Any) -> APIResult:
    if "ui_window" not in kwargs:
        kwargs = dict(kwargs)
        kwargs["ui_window"] = get_default_ui_window()
    api = _reasoning_api_from_kwargs(kwargs)
    return api.reasoning.run_chain(
        prompts,
        context=kwargs.pop("context", None),
        stop_on_error=kwargs.pop("stop_on_error", True),
        progress_callback=kwargs.pop("progress_callback", None),
        activity_callback=kwargs.pop("activity_callback", None),
    )


reason = run_reasoning


def ui_performance_health() -> dict[str, Any]:
    """Return recent p50/p95/max interaction latency and budget violations."""

    from tech_connector.services.ui_performance_service import (
        ui_performance_health as _health,
    )

    return _health()


def local_model_performance_health() -> dict[str, Any]:
    """Return bounded local inference latency and repair-waste diagnostics."""

    from tech_connector.services.local_model_performance_service import (
        local_model_performance_health as _health,
    )

    return _health()


def list_runtime_tools(**kwargs: Any) -> APIResult:
    return _reasoning_api_from_kwargs(kwargs).reasoning.tools()


def execute_runtime_tool(
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    **kwargs: Any,
) -> APIResult:
    api = _reasoning_api_from_kwargs(kwargs)
    return api.reasoning.execute_tool(
        tool_name,
        arguments,
        approved=kwargs.pop("approved", False) is True,
        dry_run=bool(kwargs.pop("dry_run", False)),
    )


def capability_platform(
    *, project_root: str | Path | None = None, state_directory: str | Path | None = None
):
    """Return the unified capability platform used by prompts, DCCs, engine, and API."""

    from tech_connector.services.capability_platform import CapabilityPlatform

    root = Path(project_root or Path.cwd())
    state = Path(state_directory) if state_directory else root / ".tech_connector" / "capability-platform"
    return CapabilityPlatform(state)


def register_capability_spec(
    spec: dict[str, Any], *, project_root: str | Path | None = None,
    state_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Register a validated v2 capability contract."""

    from tech_connector.services.capability_platform import CapabilitySpec

    parsed = CapabilitySpec.from_dict(spec)
    stored = capability_platform(project_root=project_root, state_directory=state_directory).registry.upsert(parsed)
    return {"ok": stored, "capability_id": parsed.id, "version": parsed.version, "digest": parsed.digest}


def compile_capability_program(
    program: dict[str, Any], *, project_root: str | Path | None = None,
    state_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Validate and compile a configuration program without executing it."""

    from dataclasses import asdict

    plan = capability_platform(project_root=project_root, state_directory=state_directory).compile(program)
    return {
        "program_id": plan.program_id,
        "fingerprint": plan.fingerprint,
        "steps": [asdict(step) for step in plan.ordered_steps],
        "capability_ids": [spec.id for spec in plan.specs],
        "requires_approval": any(call.requires_approval for call in plan.calls),
    }


def execute_capability_program(
    program: dict[str, Any], *, approved: bool = False,
    context: dict[str, Any] | None = None, project_root: str | Path | None = None,
    state_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Execute a deterministic program through registered functions and approval boundaries."""

    receipt = capability_platform(project_root=project_root, state_directory=state_directory).execute(
        program, approval_granted=approved, context=context
    )
    return receipt.to_dict()


def preview_capability_program(
    program: dict[str, Any], *, context: dict[str, Any] | None = None,
    project_root: str | Path | None = None, state_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Return the presentation-ready context, safety, trust, and action preview card."""

    return capability_platform(project_root=project_root, state_directory=state_directory).preview(
        program, context=context
    ).to_dict()


def search_capabilities(
    query: str = "", *, category: str = "", limit: int = 50,
    project_root: str | Path | None = None, state_directory: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Search canonical capability contracts rather than raw indexed symbols."""

    platform = capability_platform(project_root=project_root, state_directory=state_directory)
    return [spec.to_dict() for spec in platform.registry.search(query, category=category, limit=limit)]


def bootstrap_capability_catalogs(
    *, hosts: list[str] | tuple[str, ...] | None = None, include_native: bool = True,
    project_root: str | Path | None = None, state_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Import the current typed native-engine and DCC catalogs into the canonical registry."""

    from dataclasses import asdict

    report = capability_platform(project_root=project_root, state_directory=state_directory).bootstrap_existing_catalogs(
        include_native=include_native,
        hosts=tuple(hosts) if hosts is not None else None,
    )
    return {**asdict(report), "total": report.total}


def discover_capabilities(
    query: str, *, host: str = "", limit: int = 20,
    project_root: str | Path | None = None, state_directory: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Return ranked, host-aware capability suggestions with safety and trust labels."""

    platform = capability_platform(project_root=project_root, state_directory=state_directory)
    return [item.to_dict() for item in platform.suggest(query, host=host, limit=limit)]


def capability_platform_health(
    *, sample_limit: int = 500, project_root: str | Path | None = None,
    state_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Return execution success, failure categories, latency, and recovery guidance."""

    return capability_platform(project_root=project_root, state_directory=state_directory).health(
        sample_limit=sample_limit
    )


def understand_project_intent(
    request: str, *, context: dict[str, Any] | None = None, previous_request: str = "",
) -> dict[str, Any]:
    """Return the shared goal, target, constraints, success, and clarification contract."""

    return _understand_project_intent(
        request, context=context, previous_request=previous_request,
    ).to_dict()


def build_project_context_snapshot(
    project_root: str | Path, *, editor: dict[str, Any] | None = None,
    application: dict[str, Any] | None = None, selection: dict[str, Any] | None = None,
    diagnostics: Sequence[dict[str, Any]] = (), pinned: Sequence[dict[str, Any]] = (),
) -> dict[str, Any]:
    """Return a bounded, visible snapshot of active project context."""

    return _build_project_context_snapshot(
        project_root=project_root, editor=editor, application=application,
        selection=selection, diagnostics=diagnostics, pinned=pinned,
    )


def save_project_context_snapshot(
    project_root: str | Path, snapshot: dict[str, Any], *, name: str = "",
) -> dict[str, Any]:
    """Save a named project context checkpoint for later comparison or restoration."""

    return ProjectIntelligenceStore(Path(project_root)).save_snapshot(snapshot, name=name)


def compare_project_context_snapshots(
    before: dict[str, Any], after: dict[str, Any],
) -> dict[str, Any]:
    """Describe active-context changes without modifying project or editor state."""

    return _compare_project_context_snapshots(before, after)


def remember_project_knowledge(
    project_root: str | Path, *, kind: str, subject: str, value: Any,
    source: str = "user", evidence: Sequence[str] = (),
    fingerprints: dict[str, str] | None = None, confidence: float = 1.0,
) -> dict[str, Any]:
    """Record a project decision, convention, hazard, asset fact, or known-good workflow."""

    return ProjectIntelligenceStore(Path(project_root)).remember(
        kind=kind, subject=subject, value=value, source=source, evidence=evidence,
        fingerprints=fingerprints, confidence=confidence,
    )


def relevant_project_knowledge(
    project_root: str | Path, query: str, *,
    current_fingerprints: dict[str, str] | None = None, limit: int = 12,
) -> list[dict[str, Any]]:
    """Return relevant, non-stale project memory within a bounded result set."""

    return ProjectIntelligenceStore(Path(project_root)).relevant_memory(
        query, current_fingerprints=current_fingerprints, limit=limit,
    )


def plan_project_outcome_workflow(
    request: str, *, context: dict[str, Any] | None = None, permission_mode: str = "manual",
) -> dict[str, Any]:
    """Plan inspection, preview, execution, validation, presentation, and rollback."""

    return _plan_project_outcome_workflow(
        request, context=context, permission_mode=permission_mode,
    )


def preview_project_changes(
    *, intent: dict[str, Any], changes: Sequence[dict[str, Any]],
    permission_level: str = "manual", context_fingerprint: str = "",
    validation: Sequence[str] = (), checkpoint: str = "",
) -> dict[str, Any]:
    """Show exact targets, approval, stale-context guard, validation, and rollback."""

    return _build_project_change_preview(
        intent=intent, changes=changes, permission_level=permission_level,
        context_fingerprint=context_fingerprint, validation=validation,
        checkpoint=checkpoint,
    )


def project_health_summary(findings: Sequence[dict[str, Any]] = ()) -> dict[str, Any]:
    """Group noisy diagnostics by root cause and expose repair/rollback boundaries."""

    return _group_project_health_findings(findings)


def project_creative_direction(
    *, name: str, references: Sequence[str] = (), palette: Sequence[str] = (),
    lighting: Sequence[str] = (), materials: Sequence[str] = (), audio: Sequence[str] = (),
    motion: Sequence[str] = (), rules: Sequence[str] = (),
) -> dict[str, Any]:
    """Create a portable project direction contract for consistent creative decisions."""

    return _build_creative_direction_profile(
        name=name, references=references, palette=palette, lighting=lighting,
        materials=materials, audio=audio, motion=motion, rules=rules,
    )


def save_project_creative_direction(
    project_root: str | Path, profile: dict[str, Any],
) -> dict[str, Any]:
    """Persist an approved creative direction profile in the project-local store."""

    return ProjectIntelligenceStore(Path(project_root)).save_creative_profile(profile)


def assess_creative_consistency(
    profile: dict[str, Any], asset: dict[str, Any],
) -> dict[str, Any]:
    """Compare available asset evidence with a creative direction profile."""

    return _creative_consistency_report(profile, asset)


def build_project_review_packet(
    *, outcome: str, changes: Sequence[dict[str, Any]] = (),
    validation: Sequence[dict[str, Any]] = (), decisions: Sequence[str] = (),
    unresolved: Sequence[str] = (),
) -> dict[str, Any]:
    """Create a concise reviewer or teammate handoff with evidence and open items."""

    return _build_project_review_packet(
        outcome=outcome, changes=changes, validation=validation,
        decisions=decisions, unresolved=unresolved,
    )


def record_project_review(
    project_root: str | Path, review: dict[str, Any],
) -> dict[str, Any]:
    """Persist a compact review/handoff record without duplicating project assets."""

    return ProjectIntelligenceStore(Path(project_root)).save_review(review)


def project_accessibility_profile(**options: bool) -> dict[str, Any]:
    """Return the cross-UI accessibility behavior contract for enabled options."""

    return _project_accessibility_profile(**options)


def project_first_hour_onboarding(
    *, project_exists: bool, connected_hosts: Sequence[str] = (),
) -> dict[str, Any]:
    """Return a progressive first-hour path that starts with a visible safe outcome."""

    return _first_hour_onboarding(
        project_exists=project_exists, connected_hosts=connected_hosts,
    )


def explain_project_capability(
    request: str, *, registered_operations: Sequence[str] = (),
    connected_hosts: Sequence[str] = (), required_host: str = "",
    native_fallback: bool = False, controlled_script: bool = False,
    missing_dependencies: Sequence[str] = (),
) -> dict[str, Any]:
    """Answer what works now, what context is required, and honest alternatives."""

    return _explain_project_capability(
        request, registered_operations=registered_operations,
        connected_hosts=connected_hosts, required_host=required_host,
        native_fallback=native_fallback, controlled_script=controlled_script,
        missing_dependencies=missing_dependencies,
    ).to_dict()


def project_intelligence_dashboard(
    project_root: str | Path, *, request: str = "", context: dict[str, Any] | None = None,
    health_findings: Sequence[dict[str, Any]] = (),
    registered_operations: Sequence[str] = (), connected_hosts: Sequence[str] = (),
) -> dict[str, Any]:
    """Return one cheap dashboard contract for context, memory, health, and capability."""

    return _build_project_intelligence_dashboard(
        project_root=project_root, request=request, context=context,
        health_findings=health_findings, registered_operations=registered_operations,
        connected_hosts=connected_hosts,
    )


def maintenance_system(*, state_directory: str | Path | None = None):
    """Return the shared incident-learning and approval-gated maintenance service."""

    from tech_connector.services.maintenance_service import maintenance_service

    return maintenance_service(state_directory)


def maintenance_capture_incident(
    subsystem: str, error_type: str, message: str, *,
    environment: dict[str, Any] | None = None, context: dict[str, Any] | None = None,
    source: str = "api", state_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Record a redacted failure so verified repairs can be suggested later."""

    return maintenance_system(state_directory=state_directory).capture_incident(
        subsystem=subsystem, error_type=error_type, message=message,
        environment=environment, context=context, source=source,
    )


def maintenance_capture_capability_gap(
    gap_id: str, domain: str, capability: str, *, expected: Any, observed: Any,
    evidence: dict[str, Any] | None = None,
    environment: dict[str, Any] | None = None, severity: str = "medium",
    code_completable: bool = True, state_directory: str | Path | None = None,
    improvement_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Record a verified missing capability for approval-gated improvement."""

    return maintenance_system(state_directory=state_directory).capture_capability_gap(
        gap_id=gap_id, domain=domain, capability=capability,
        expected=expected, observed=observed, evidence=evidence,
        environment=environment, severity=severity,
        code_completable=code_completable,
        improvement_plan=improvement_plan,
    )


def maintenance_resolve_capability_gap(
    gap_id: str, *, state_directory: str | Path | None = None,
) -> dict[str, Any] | None:
    """Resolve a previously observed capability gap after reevaluation passes."""

    return maintenance_system(state_directory=state_directory).resolve_capability_gap(gap_id)


def maintenance_diagnose(
    incident_id: str, *, state_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Return ranked compatible repair recipes without changing project state."""

    return maintenance_system(state_directory=state_directory).diagnose(incident_id)


def maintenance_research_incident(
    incident_id: str, *, approved: bool = False,
    state_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Use the configured research adapter after local evidence is insufficient."""

    return maintenance_system(state_directory=state_directory).research_incident(
        incident_id, approved=approved is True,
    )


def maintenance_stage_github_candidate(
    incident_id: str, research_receipt_id: str, candidate_url: str, *,
    approved: bool = False, state_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Stage an approved researched GitHub repository for inert local review only."""

    return maintenance_system(state_directory=state_directory).stage_github_candidate(
        incident_id, research_receipt_id, candidate_url, approved=approved is True,
    )


def maintenance_cancel_github_staging(
    receipt_id: str, *, state_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Request cancellation of an active isolated GitHub staging download."""

    return maintenance_system(state_directory=state_directory).cancel_github_staging(receipt_id)


def maintenance_execute_repair(
    incident_id: str, recipe_id: str, *, approved: bool = False,
    approval_source: str = "user", state_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Run a registered repair through approval, checkpoint, validation, and rollback."""

    return maintenance_system(state_directory=state_directory).execute_repair(
        incident_id, recipe_id, approved=approved is True, approval_source=approval_source,
    )


def maintenance_set_approval_mode(
    mode: str, *, state_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Select diagnose-only, ask-before-changes, or safe-proven automatic repair."""

    return maintenance_system(state_directory=state_directory).set_approval_mode(mode)


def maintenance_status(*, state_directory: str | Path | None = None) -> dict[str, Any]:
    """Return current incidents, learned recipes, receipts, and approval policy."""

    return maintenance_system(state_directory=state_directory).status()


def qualify_self_improvement_gaps(
    output_directory: str | Path, *, source_root: str | Path,
    state_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Evaluate semantic, coding, and art-pipeline gaps and retain findings."""

    from tech_connector.services.self_improvement_gap_evaluation_service import (
        run_self_improvement_gap_evaluation,
    )

    return run_self_improvement_gap_evaluation(
        output_directory, source_root=source_root,
        state_directory=state_directory,
    )
