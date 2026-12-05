"""Headless public API for licensed Tech Connector function access.

This module is intentionally UI-free. It is the supported Python entry point
for scripts, services, tests, and future local/hosted API servers that need to
use Tech Connector capabilities without starting the Qt desktop application.
"""

from __future__ import annotations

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

PROMPT_CHAIN_SUCCESS_STATUSES = {"completed", "dry_run"}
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


def qualify_character_production(
    source_root: str | Path, output_directory: str | Path,
) -> dict[str, Any]:
    """Qualify FACS, facial performance, groom, and scalable character LODs."""
    from tech_connector.game_engine.integration.character_production_qualification_service import (
        qualify_character_production as _qualify,
    )

    return _qualify(source_root, output_directory)


def qualify_default_character() -> dict[str, Any]:
    """Verify the bundled character, source binding, and DCC-free native cache."""
    from tech_connector.game_engine.assets.default_character_service import (
        qualify_default_character as _qualify,
    )

    return _qualify()


def build_default_character_native_cache(
    output_path: str | Path | None = None,
) -> dict[str, Any]:
    """Rebuild the deterministic native character cache used by release packages."""
    from tech_connector.game_engine.assets.default_character_service import (
        build_default_character_native_cache as _build,
    )

    return _build(output_path)


def character_surface_material_profile(*, quality: str = "cinematic") -> dict[str, Any]:
    """Return the editable production skin, eye, mouth, and hair material set."""
    from tech_connector.game_engine.assets.character_surface_material_service import (
        default_character_surface_material_set,
    )

    return default_character_surface_material_set(quality=quality)


def evaluate_character_surface_material_profile(
    profile: Mapping[str, Any], controls: Mapping[str, float], **options: Any,
) -> dict[str, Any]:
    """Resolve facial controls into wrinkle, skin, eye, and mouth shading values."""
    from tech_connector.game_engine.assets.character_surface_material_service import (
        evaluate_character_surface_materials,
    )

    return evaluate_character_surface_materials(profile, controls, **options)


def resolve_character_surface_material_lod(
    profile: Mapping[str, Any], *, distance_m: float = 0.0,
    requested_quality: str | None = None, platform: str = "desktop",
) -> dict[str, Any]:
    """Resolve character material quality, fallbacks, and texture budget at runtime."""
    from tech_connector.game_engine.assets.character_surface_material_service import (
        resolve_character_surface_runtime_profile,
    )

    return resolve_character_surface_runtime_profile(
        profile, distance_m=distance_m, requested_quality=requested_quality,
        platform=platform,
    )


def plan_character_surface_bindings(
    mesh_slots: Sequence[str | Mapping[str, Any]], *,
    material_set: Mapping[str, Any] | None = None,
    overrides: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Infer imported skin, eye, mouth, and hair slots without guessing ambiguous rows."""
    from tech_connector.game_engine.assets.character_surface_material_service import (
        infer_character_surface_bindings,
    )

    return infer_character_surface_bindings(
        mesh_slots, material_set=material_set, overrides=overrides,
    )


def validate_character_surface_bindings(plan: Mapping[str, Any]) -> list[dict[str, str]]:
    """Return blocking ambiguity/errors and non-blocking missing-surface warnings."""
    from tech_connector.game_engine.assets.character_surface_material_service import (
        validate_character_surface_bindings as _validate,
    )

    return _validate(plan)


def facial_corrective_joint_rig() -> dict[str, Any]:
    """Return the default layered facial corrective skeleton and driver network."""
    from tech_connector.game_engine.authoring.facial_corrective_joint_service import (
        build_facial_corrective_joint_rig,
    )

    return build_facial_corrective_joint_rig()


def evaluate_facial_corrective_joint_rig(
    rig: Mapping[str, Any], controls: Mapping[str, float], *,
    corrective_weights: Mapping[str, float] | None = None,
    lod_level: int = 0,
) -> dict[str, Any]:
    """Evaluate additive corrective-joint transforms from semantic controls."""
    from tech_connector.game_engine.authoring.facial_corrective_joint_service import (
        evaluate_facial_corrective_joints,
    )

    return evaluate_facial_corrective_joints(
        rig, controls, corrective_weights=corrective_weights, lod_level=lod_level,
    )


def calibrate_facial_corrective_joint_rig(
    rig: Mapping[str, Any], landmarks: Mapping[str, Sequence[float]], **options: Any,
) -> dict[str, Any]:
    """Fit the corrective skeleton and driver scale to head-local anatomical landmarks."""
    from tech_connector.game_engine.authoring.facial_corrective_joint_service import (
        calibrate_facial_corrective_joint_rig as _calibrate,
    )

    return _calibrate(rig, landmarks, **options)


def evaluate_facial_performance(
    rig: Mapping[str, Any], controls: Mapping[str, float] | None = None, **options: Any,
) -> dict[str, Any]:
    """Evaluate FACS, expressions, corrective joints, wrinkles, skin, eyes, and mouth together."""
    from tech_connector.game_engine.authoring.facial_performance_service import (
        evaluate_facial_performance as _evaluate,
    )

    return _evaluate(rig, controls, **options)


def compile_facial_evaluation_plan(rig: Mapping[str, Any]) -> dict[str, Any]:
    """Compile immutable facial data for fast repeated in-process evaluation."""
    from tech_connector.game_engine.authoring.facs_facial_rig_service import (
        compile_facs_evaluation_plan,
    )

    return compile_facs_evaluation_plan(rig)


def resolve_facial_control_interactions(controls: Mapping[str, float]) -> dict[str, Any]:
    """Reconcile contradictory directional, eyelid, jaw, and lip controls."""
    from tech_connector.game_engine.authoring.facial_corrective_joint_service import (
        resolve_facial_control_interactions as _resolve,
    )

    return _resolve(controls)


def solve_eye_gaze(
    left_eye: Sequence[float], right_eye: Sequence[float], target: Sequence[float], **options: Any,
) -> dict[str, Any]:
    """Solve bounded binocular rotation, vergence, and eyelid-follow values."""
    from tech_connector.game_engine.authoring.facial_performance_service import solve_eye_gaze as _solve

    return _solve(left_eye, right_eye, target, **options)


def evaluate_eye_gaze_controls(
    gaze_solution: Mapping[str, Any], **options: Any,
) -> dict[str, Any]:
    """Convert a gaze solution into collision-safe semantic FACS controls."""
    from tech_connector.game_engine.authoring.facial_performance_service import eye_gaze_facs_controls

    return eye_gaze_facs_controls(gaze_solution, **options)


def solve_tongue_oral_contact(
    tongue_solution: Mapping[str, Any], **options: Any,
) -> dict[str, Any]:
    """Constrain a tongue solution against the oral cavity without changing volume."""
    from tech_connector.game_engine.authoring.facial_performance_service import (
        solve_tongue_oral_contact as _solve,
    )

    return _solve(tongue_solution, **options)


def evaluate_eye_pupil_adaptation(
    iris_profile: Mapping[str, Any], *, scene_luminance_lux: float, **options: Any,
) -> dict[str, Any]:
    """Evaluate temporal light and near-focus pupil adaptation."""
    from tech_connector.game_engine.assets.character_surface_material_service import (
        evaluate_eye_pupil_adaptation as _evaluate,
    )

    return _evaluate(iris_profile, scene_luminance_lux=scene_luminance_lux, **options)


def facial_expression_controls(
    rig: Mapping[str, Any], expression: str | Mapping[str, Any], *, weight: float = 1.0,
) -> dict[str, float]:
    """Resolve a named or inline facial expression into bounded semantic controls."""
    from tech_connector.game_engine.authoring.facial_performance_service import (
        facial_expression_controls as _resolve,
    )

    return _resolve(rig, expression, weight=weight)


def build_facial_dcc_transfer_package(
    rig: Mapping[str, Any], destination: str,
) -> dict[str, Any]:
    """Package FACS, correctives, calibration, wrinkles, and surfaces without silent loss."""
    from tech_connector.game_engine.authoring.facs_facial_rig_service import (
        build_facial_dcc_transfer_package as _build,
    )

    return _build(rig, destination)


def validate_facial_dcc_transfer_package(
    package: Mapping[str, Any],
) -> list[dict[str, str]]:
    """Verify facial transfer completeness, feature routes, and content integrity."""
    from tech_connector.game_engine.authoring.facs_facial_rig_service import (
        validate_facial_dcc_transfer_package as _validate,
    )

    return _validate(package)


def build_facial_dcc_application_plan(package: Mapping[str, Any]) -> dict[str, Any]:
    """Return transactional host/export steps and their required readback proof."""
    from tech_connector.game_engine.authoring.facs_facial_rig_service import (
        build_facial_dcc_application_plan as _build,
    )

    return _build(package)


def verify_facial_dcc_readback(
    package: Mapping[str, Any], readback: Mapping[str, Any],
) -> dict[str, Any]:
    """Fail closed unless the destination readback proves every facial layer."""
    from tech_connector.game_engine.authoring.facs_facial_rig_service import (
        verify_facial_dcc_readback as _verify,
    )

    return _verify(package, readback)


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


def qualify_prompt_context_parity(
    output_directory: str | Path,
    *,
    unreal_reference: str = "5.8",
) -> dict[str, Any]:
    """Qualify active editor and creative-application context references."""
    from tech_connector.game_engine.integration.prompt_context_qualification_service import (
        qualify_prompt_context_resolution,
    )

    return qualify_prompt_context_resolution(
        output_directory,
        unreal_reference=unreal_reference,
    )


def qualify_code_edit_prompt_reliability(
    output_directory: str | Path,
    *,
    active_path: str | Path = "C:/qualification/sample.py",
) -> dict[str, Any]:
    """Qualify editor actions and context-aware code-edit prompt routing."""
    from tech_connector.game_engine.integration.code_edit_prompt_qualification_service import (
        qualify_code_edit_prompts,
    )

    return qualify_code_edit_prompts(
        output_directory,
        active_path=active_path,
    )


def qualify_local_model_parity(
    summary_path: str | Path,
    results_path: str | Path,
    output_directory: str | Path,
    *,
    unreal_reference: str = "5.8",
) -> dict[str, Any]:
    """Validate local-model prompt results against strict parity thresholds."""
    from tech_connector.game_engine.integration.local_model_parity_qualification_service import (
        qualify_local_model_prompt_parity,
    )

    return qualify_local_model_prompt_parity(
        summary_path,
        results_path,
        output_directory,
        unreal_reference=unreal_reference,
    )


def qualify_native_editor_undo_recovery(
    output_directory: str | Path,
    *,
    unreal_reference: str = "5.8",
) -> dict[str, Any]:
    """Qualify persistent native undo/redo, recovery, and target locking."""
    from tech_connector.game_engine.integration.native_editor_undo_qualification_service import (
        qualify_native_editor_undo_recovery as _qualify,
    )

    return _qualify(output_directory, unreal_reference=unreal_reference)


def qualify_native_editor_viewport(
    output_directory: str | Path,
    *,
    unreal_reference: str = "5.8",
) -> dict[str, Any]:
    """Qualify prompt and user-tool viewport placement, selection, and transforms."""
    from tech_connector.game_engine.integration.native_editor_viewport_qualification_service import (
        qualify_native_editor_viewport as _qualify,
    )

    return _qualify(output_directory, unreal_reference=unreal_reference)


def qualify_native_editor_assets(
    output_directory: str | Path,
    *,
    unreal_reference: str = "5.8",
    scale_sample_count: int = 10_000,
) -> dict[str, Any]:
    """Qualify shared prompt and Content Browser asset lifecycle workflows."""
    from tech_connector.game_engine.integration.native_editor_asset_qualification_service import (
        qualify_native_editor_assets as _qualify,
    )

    return _qualify(
        output_directory, unreal_reference=unreal_reference,
        scale_sample_count=scale_sample_count,
    )


def qualify_native_editor_specialized_editors(
    output_directory: str | Path,
    *,
    unreal_reference: str = "5.8",
) -> dict[str, Any]:
    """Qualify shared graph, animation, VFX, and sequence prompt/user workflows."""
    from tech_connector.game_engine.integration.native_editor_specialized_editors_qualification_service import (
        qualify_native_editor_specialized_editors as _qualify,
    )

    return _qualify(output_directory, unreal_reference=unreal_reference)


def qualify_native_editor_accessibility(
    output_directory: str | Path,
    *,
    unreal_reference: str = "5.8",
    interaction_budget_ms: float = 50.0,
    sample_count: int = 30,
) -> dict[str, Any]:
    """Qualify editor accessibility metadata, keyboard paths, DPI, and latency."""
    from tech_connector.game_engine.integration.native_editor_accessibility_qualification_service import (
        qualify_native_editor_accessibility as _qualify,
    )

    return _qualify(
        output_directory, unreal_reference=unreal_reference,
        interaction_budget_ms=interaction_budget_ms, sample_count=sample_count,
    )


def qualify_native_editor_comparative_tasks(
    output_directory: str | Path,
    *,
    unreal_editor: str | Path = r"C:\Program Files\Epic Games\UE_5.8\Engine\Binaries\Win64\UnrealEditor-Cmd.exe",
    unreal_reference: str = "5.8",
    timeout_seconds: float = 300.0,
) -> dict[str, Any]:
    """Run matched native and real-Unreal editor authoring tasks."""
    from tech_connector.game_engine.integration.native_editor_comparative_qualification_service import (
        qualify_native_editor_comparative_tasks as _qualify,
    )

    return _qualify(
        output_directory, unreal_editor=unreal_editor,
        unreal_reference=unreal_reference, timeout_seconds=timeout_seconds,
    )


def qualify_prompt_multistep_recovery(
    output_directory: str | Path,
    *,
    unreal_reference: str = "5.8",
    timeout_seconds: float = 60.0,
) -> dict[str, Any]:
    """Qualify repository exploration, multi-file repair, tests, and recovery."""
    from tech_connector.game_engine.integration.prompt_multistep_recovery_qualification_service import (
        qualify_prompt_multistep_recovery as _qualify,
    )

    return _qualify(
        output_directory, unreal_reference=unreal_reference, timeout_seconds=timeout_seconds,
    )


def qualify_cloud_model_parity(
    output_directory: str | Path,
    *,
    project_root: str | Path,
    provider_id: str = "openai",
    model: str = "gpt-6.1-sol",
    unreal_reference: str = "5.8",
    cases_path: str | Path | None = None,
    approved_external_data_transfer: bool = False,
) -> dict[str, Any]:
    """Qualify a connected official cloud provider against the shared prompt corpus."""
    from tech_connector.game_engine.integration.cloud_model_parity_qualification_service import (
        qualify_cloud_model_prompt_parity,
    )

    return qualify_cloud_model_prompt_parity(
        output_directory, project_root=project_root, provider_id=provider_id,
        model=model, unreal_reference=unreal_reference, cases_path=cases_path,
        approved_external_data_transfer=approved_external_data_transfer,
    )


def preview_cloud_model_parity(
    output_directory: str | Path,
    *,
    project_root: str | Path,
    provider_id: str = "openai",
    model: str = "gpt-6.1-sol",
    cases_path: str | Path | None = None,
) -> dict[str, Any]:
    """Write the exact bounded cloud payloads locally without contacting a provider."""
    from tech_connector.game_engine.integration.cloud_model_parity_qualification_service import (
        preview_cloud_model_prompt_parity,
    )

    return preview_cloud_model_prompt_parity(
        output_directory, project_root=project_root, provider_id=provider_id,
        model=model, cases_path=cases_path,
    )


def qualify_animation_physics_runtime(
    output_dir: str | Path,
    *,
    include_native_player: bool = True,
    include_unreal: bool = True,
    include_character_fixture: bool = False,
    character_animation_fbx: str | Path = "",
    unreal_timeout_seconds: float = 180.0,
) -> dict[str, Any]:
    """Qualify TC animation/physics systems and the installed Unreal feature API."""
    from tech_connector.game_engine.integration.animation_physics_runtime_qualification_service import (
        qualify_animation_physics_runtime as _qualify,
    )

    return _qualify(
        output_dir,
        include_native_player=include_native_player,
        include_unreal=include_unreal,
        include_character_fixture=include_character_fixture,
        character_animation_fbx=character_animation_fbx,
        unreal_timeout_seconds=unreal_timeout_seconds,
    )


def qualify_animation_runtime_parity(
    source_root: str | Path, output_directory: str | Path,
    animation_qualification: str | Path, *, unreal_reference: str = "5.8",
) -> dict[str, Any]:
    """Promote a complete native plus Maya/Unreal character qualification."""
    from tech_connector.game_engine.integration.runtime_parity_qualification_service import (
        qualify_animation_runtime_parity as _qualify,
    )
    return _qualify(
        source_root, output_directory, animation_qualification,
        unreal_reference=unreal_reference,
    )


def qualify_audio_ui_runtime_parity(
    source_root: str | Path, output_directory: str | Path, *, unreal_reference: str = "5.8",
) -> dict[str, Any]:
    """Qualify mixer, spatial audio, responsive UI, and accessibility behavior."""
    from tech_connector.game_engine.integration.runtime_parity_qualification_service import (
        qualify_audio_ui_runtime_parity as _qualify,
    )
    return _qualify(source_root, output_directory, unreal_reference=unreal_reference)


def qualify_world_ai_runtime_parity(
    source_root: str | Path, output_directory: str | Path, *,
    unreal_reference: str = "5.8", maximum_total_seconds: float = 20.0,
) -> dict[str, Any]:
    """Qualify large-world streaming, navigation, crowds, perception, and AI."""
    from tech_connector.game_engine.integration.runtime_parity_qualification_service import (
        qualify_world_ai_runtime_parity as _qualify,
    )
    return _qualify(
        source_root, output_directory, unreal_reference=unreal_reference,
        maximum_total_seconds=maximum_total_seconds,
    )


def qualify_content_production(
    source_root: str | Path, output_directory: str | Path, *, maximum_total_seconds: float = 30.0,
) -> dict[str, Any]:
    """Qualify deterministic authoring, cook, and runtime execution for production asset families."""
    from tech_connector.game_engine.integration.content_production_qualification_service import (
        qualify_content_production as _qualify,
    )

    return _qualify(
        source_root, output_directory, maximum_total_seconds=maximum_total_seconds,
    )


def qualify_rendering_runtime_parity(
    source_root: str | Path, output_directory: str | Path,
    content_production_qualification: str | Path,
    renderer_qualification: str | Path, renderer_repeat_qualification: str | Path,
    playable_project_qualification: str | Path, *, unreal_reference: str = "5.8",
) -> dict[str, Any]:
    """Qualify materials, shaders, lighting, D3D rendering, and golden frames."""
    from tech_connector.game_engine.integration.runtime_parity_qualification_service import (
        qualify_rendering_runtime_parity as _qualify,
    )
    return _qualify(
        source_root, output_directory, content_production_qualification,
        renderer_qualification, renderer_repeat_qualification,
        playable_project_qualification, unreal_reference=unreal_reference,
    )


def qualify_production_save_recovery_parity(
    source_root: str | Path, output_directory: str | Path,
    packaged_project: str | Path, *, frames: int = 120,
    unreal_reference: str = "5.8",
) -> dict[str, Any]:
    """Qualify save migration, crash recovery, checkpoints, undo, and rollback."""
    from tech_connector.game_engine.integration.runtime_parity_qualification_service import (
        qualify_production_save_recovery_parity as _qualify,
    )
    return _qualify(
        source_root, output_directory, packaged_project,
        frames=frames, unreal_reference=unreal_reference,
    )


def qualify_production_asset_pipeline_parity(
    source_root: str | Path, output_directory: str | Path,
    content_production_qualification: str | Path, *, asset_count: int = 100,
    unreal_reference: str = "5.8",
) -> dict[str, Any]:
    """Qualify incremental cook, reimport, derived data, and large-depot behavior."""
    from tech_connector.game_engine.integration.runtime_parity_qualification_service import (
        qualify_production_asset_pipeline_parity as _qualify,
    )
    return _qualify(
        source_root, output_directory, content_production_qualification,
        asset_count=asset_count, unreal_reference=unreal_reference,
    )


def qualify_production_profiling_parity(
    source_root: str | Path, output_directory: str | Path,
    packaged_project: str | Path, asset_pipeline_receipt: str | Path, *,
    frames: int = 180, unreal_reference: str = "5.8",
) -> dict[str, Any]:
    """Qualify correlated CPU/GPU/memory/asset/UI/audio/network profiling."""
    from tech_connector.game_engine.integration.production_profiling_qualification_service import (
        qualify_production_profiling_parity as _qualify,
    )
    return _qualify(
        source_root, output_directory, packaged_project, asset_pipeline_receipt,
        frames=frames, unreal_reference=unreal_reference,
    )


def qualify_production_large_world_parity(
    source_root: str | Path, output_directory: str | Path, *, cell_count: int = 10_000,
    participant_count: int = 8, collaboration_operations: int = 1_000,
    source_control_assets: int = 2_000, unreal_reference: str = "5.8",
) -> dict[str, Any]:
    """Qualify partitioning, HLODs, data layers, collaboration, and depot scale."""
    from tech_connector.game_engine.integration.production_large_world_qualification_service import (
        qualify_production_large_world_parity as _qualify,
    )
    return _qualify(
        source_root, output_directory, cell_count=cell_count,
        participant_count=participant_count,
        collaboration_operations=collaboration_operations,
        source_control_assets=source_control_assets, unreal_reference=unreal_reference,
    )


def qualify_production_shipping_parity(
    source_root: str | Path, output_directory: str | Path,
    installed_package: str | Path, candidate_package: str | Path, *,
    product_id: str, installed_version: str, candidate_version: str,
    require_authenticode: bool = True,
    trusted_signer_thumbprints: Iterable[str] = (), require_timestamp: bool = True,
    unreal_reference: str = "5.8",
) -> dict[str, Any]:
    """Qualify signed Windows shipping, staged update, and rollback on copies."""
    from tech_connector.game_engine.integration.production_shipping_qualification_service import (
        qualify_production_shipping_parity as _qualify,
    )

    return _qualify(
        source_root, output_directory, installed_package, candidate_package,
        product_id=product_id, installed_version=installed_version,
        candidate_version=candidate_version,
        require_authenticode=require_authenticode,
        trusted_signer_thumbprints=tuple(trusted_signer_thumbprints),
        require_timestamp=require_timestamp,
        unreal_reference=unreal_reference,
    )


def qualify_template_task_parity(
    source_root: str | Path, output_directory: str | Path,
    playable_project_qualification: str | Path, *, frames: int = 100,
    timeout_per_run: float = 90.0, unreal_reference: str = "5.8",
) -> dict[str, Any]:
    """Drive and verify matched user tasks in every packaged starter template."""
    from tech_connector.game_engine.integration.template_task_parity_qualification_service import (
        qualify_template_task_parity as _qualify,
    )
    return _qualify(
        source_root, output_directory, playable_project_qualification,
        frames=frames, timeout_per_run=timeout_per_run, unreal_reference=unreal_reference,
    )


def device_template_target_contract() -> dict[str, Any]:
    """Return the strict physical OpenXR and handheld-AR adapter contract."""
    from tech_connector.game_engine.integration.device_template_matrix_qualification_service import (
        device_template_target_contract as _contract,
    )
    return _contract()


def qualify_device_template_matrix(
    openxr_qualification: str | Path, handheld_ar_qualification: str | Path,
    output_directory: str | Path, *, unreal_reference: str = "5.8",
) -> dict[str, Any]:
    """Qualify physical VR and handheld-AR starter-template runs."""
    from tech_connector.game_engine.integration.device_template_matrix_qualification_service import (
        qualify_device_template_matrix as _qualify,
    )
    return _qualify(
        openxr_qualification, handheld_ar_qualification, output_directory,
        unreal_reference=unreal_reference,
    )


def qualify_template_visual_performance(
    source_root: str | Path, output_directory: str | Path,
    playable_project_qualification: str | Path, template_task_parity_receipt: str | Path, *,
    unreal_editor: str | Path = r"C:\Program Files\Epic Games\UE_5.8\Engine\Binaries\Win64\UnrealEditor-Cmd.exe",
    timeout_seconds: float = 300.0, unreal_reference: str = "5.8",
) -> dict[str, Any]:
    """Compare template visuals and frame performance with a real Unreal render."""
    from tech_connector.game_engine.integration.template_visual_performance_qualification_service import (
        qualify_template_visual_performance as _qualify,
    )
    return _qualify(
        source_root, output_directory, playable_project_qualification, template_task_parity_receipt,
        unreal_editor=unreal_editor, timeout_seconds=timeout_seconds,
        unreal_reference=unreal_reference,
    )


def qualify_production_soak_golden(
    source_root: str | Path, output_directory: str | Path,
    playable_project_qualification: str | Path, template_task_parity_receipt: str | Path,
    template_visual_performance_receipt: str | Path, *, seconds_per_template: float = 60.0,
    minimum_total_seconds: float = 300.0, unreal_reference: str = "5.8",
) -> dict[str, Any]:
    """Soak representative packaged projects and validate memory plus golden output."""
    from tech_connector.game_engine.integration.production_soak_golden_qualification_service import (
        qualify_production_soak_golden as _qualify,
    )
    return _qualify(
        source_root, output_directory, playable_project_qualification, template_task_parity_receipt,
        template_visual_performance_receipt, seconds_per_template=seconds_per_template,
        minimum_total_seconds=minimum_total_seconds, unreal_reference=unreal_reference,
    )


def qualify_production_renderer_parity(
    source_root: str | Path, output_directory: str | Path,
    package_directory: str | Path, content_production_qualification: str | Path, *,
    visible_count: int = 10_000, culled_count: int = 10_000, frames: int = 90,
    unreal_reference: str = "5.8",
) -> dict[str, Any]:
    """Qualify streamed high-density rendering and production shader/material paths."""
    from tech_connector.game_engine.integration.production_renderer_qualification_service import (
        qualify_production_renderer_parity as _qualify,
    )
    return _qualify(
        source_root, output_directory, package_directory, content_production_qualification,
        visible_count=visible_count, culled_count=culled_count, frames=frames,
        unreal_reference=unreal_reference,
    )


def qualify_physics_runtime_parity(
    source_root: str | Path, output_directory: str | Path,
    world_physics_qualification: str | Path, animation_physics_qualification: str | Path,
    playable_project_qualification: str | Path, *, unreal_reference: str = "5.8",
) -> dict[str, Any]:
    """Promote complete physics, collision, vehicle, replay, and Chaos evidence."""
    from tech_connector.game_engine.integration.runtime_parity_qualification_service import (
        qualify_physics_runtime_parity as _qualify,
    )
    return _qualify(
        source_root, output_directory, world_physics_qualification,
        animation_physics_qualification, playable_project_qualification,
        unreal_reference=unreal_reference,
    )


def build_runtime_player(
    scene_path: str | Path, output_directory: str | Path, *, target: str,
) -> dict[str, Any]:
    """Build a content-bound runtime player for an explicitly supported target."""
    from tech_connector.game_engine.runtime.tc_player_build_service import build_player_for_target
    receipt = build_player_for_target(scene_path, output_directory, target=target)
    return {
        "scene": str(receipt.scene), "runtime_manifest": str(receipt.runtime_manifest),
        "player_executable": str(receipt.player_executable),
        "output_directory": str(receipt.output_directory), "assets": list(receipt.assets),
        "entities": receipt.entities, "graph_operations": receipt.graph_operations,
        "warnings": list(receipt.warnings), "validation": dict(receipt.validation),
    }


def build_android_debug_apk(
    bundle_directory: str | Path, output_directory: str | Path, *,
    package_name: str = "com.techconnector.runtime.qualification", target_sdk: int = 36,
) -> dict[str, Any]:
    """Build a debug-only APK without claiming production signing or store readiness."""
    from tech_connector.game_engine.integration.android_apk_build_service import build_android_debug_apk_from_bundle
    return build_android_debug_apk_from_bundle(
        bundle_directory, output_directory, package_name=package_name, target_sdk=target_sdk,
    )


def build_android_debug_app_bundle(
    apk_build_report: str | Path, output_directory: str | Path, *, bundletool_jar: str | Path,
) -> dict[str, Any]:
    """Build a debug AAB and universal APK set from a qualified debug APK."""
    from tech_connector.game_engine.integration.android_apk_build_service import build_android_debug_app_bundle as _build
    return _build(apk_build_report, output_directory, bundletool_jar=bundletool_jar)


def qualify_android_runtime(
    package_directory: str | Path, output_directory: str | Path, *,
    adb_executable: str | Path = "adb", serial: str = "", frames: int = 120,
    timeout_seconds: float = 180.0,
) -> dict[str, Any]:
    """Execute a native Android bundle on one selected device."""
    from tech_connector.game_engine.integration.android_runtime_qualification_service import qualify_android_headless_runtime
    return qualify_android_headless_runtime(
        package_directory, output_directory, adb_executable=adb_executable,
        serial=serial, frames=frames, timeout_seconds=timeout_seconds,
    )


def qualify_android_apk(
    apk_build_report: str | Path, output_directory: str | Path, *,
    adb_executable: str | Path = "adb", serial: str = "", timeout_seconds: float = 120.0,
) -> dict[str, Any]:
    """Qualify a debug APK's runtime, renderer, input, storage, audio, and lifecycle."""
    from tech_connector.game_engine.integration.android_runtime_qualification_service import qualify_android_apk_lifecycle
    return qualify_android_apk_lifecycle(
        apk_build_report, output_directory, adb_executable=adb_executable,
        serial=serial, timeout_seconds=timeout_seconds,
    )


def qualify_android_app_bundle(
    aab_build_report: str | Path, output_directory: str | Path, *, bundletool_jar: str | Path,
    adb_executable: str | Path = "adb", serial: str = "", timeout_seconds: float = 120.0,
) -> dict[str, Any]:
    """Qualify deployment and execution of an AAB-derived APK set."""
    from tech_connector.game_engine.integration.android_runtime_qualification_service import qualify_android_app_bundle as _qualify
    return _qualify(
        aab_build_report, output_directory, bundletool_jar=bundletool_jar,
        adb_executable=adb_executable, serial=serial, timeout_seconds=timeout_seconds,
    )


def qualify_web_runtime(
    package_directory: str | Path, output_directory: str | Path, *,
    browser_executable: str | Path | None = None, renderer_mode: str = "hardware",
    timeout_seconds: float = 30.0,
) -> dict[str, Any]:
    """Execute and qualify a WebAssembly/WebGL player in a real browser."""
    from tech_connector.game_engine.integration.web_runtime_qualification_service import qualify_web_runtime as _qualify
    return _qualify(
        package_directory, output_directory, browser_executable=browser_executable,
        renderer_mode=renderer_mode, timeout_seconds=timeout_seconds,
    )


def qualify_web_browser_matrix(
    qualification_reports: Sequence[str | Path], output_directory: str | Path,
) -> dict[str, Any]:
    """Combine browser receipts without overstating cross-engine coverage."""
    from tech_connector.game_engine.integration.web_runtime_qualification_service import qualify_web_browser_matrix as _qualify
    return _qualify(tuple(qualification_reports), output_directory)


def assess_runtime_platform_matrix(
    output_directory: str | Path,
    *,
    package_directory: str | Path | None = None,
    android_runtime_qualification: str | Path | None = None,
    android_aab_qualification: str | Path | None = None,
    web_runtime_qualification: str | Path | None = None,
    web_browser_matrix_qualification: str | Path | None = None,
    windows_renderer_qualification: str | Path | None = None,
    frames: int = 60,
    unreal_reference: str = "5.8",
) -> dict[str, Any]:
    """Report truthful build/runtime readiness across the Unreal reference targets."""
    from tech_connector.game_engine.integration.runtime_platform_matrix_service import (
        assess_runtime_platform_matrix as _assess,
    )

    return _assess(
        output_directory, package_directory=package_directory,
        android_runtime_qualification=android_runtime_qualification,
        android_aab_qualification=android_aab_qualification,
        web_runtime_qualification=web_runtime_qualification,
        web_browser_matrix_qualification=web_browser_matrix_qualification,
        windows_renderer_qualification=windows_renderer_qualification,
        frames=frames, unreal_reference=unreal_reference,
    )


def qualify_networked_runtime(
    output_dir: str | Path | None = None,
    *, seed: int = 24051984, frames: int = 240, snapshot_interval: int = 3,
) -> dict[str, Any]:
    """Qualify prediction and reconciliation under deterministic adverse networking."""
    from tech_connector.game_engine.integration.network_runtime_qualification_service import (
        qualify_networked_runtime as _qualify,
    )

    return _qualify(
        seed=seed, frames=frames, snapshot_interval=snapshot_interval,
        output_dir=output_dir,
    )


def qualify_fighting_rollback_runtime(
    output_dir: str | Path | None = None,
    *,
    frames: int = 240,
) -> dict[str, Any]:
    """Qualify deterministic two-player late-input rollback and convergence."""
    from tech_connector.game_engine.integration.network_runtime_qualification_service import (
        qualify_fighting_rollback_runtime as _qualify,
    )

    return _qualify(frames=frames, output_dir=output_dir)


def qualify_multiplayer_session_continuity(
    output_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Qualify lobby identity, host migration, travel, and reconnect safety."""
    from tech_connector.game_engine.integration.network_runtime_qualification_service import (
        qualify_multiplayer_session_continuity as _qualify,
    )

    return _qualify(output_dir=output_dir)


def qualify_combat_replication_runtime(
    output_dir: str | Path | None = None,
    *, seed: int = 24051984,
) -> dict[str, Any]:
    """Qualify authoritative combat health and presentation under adverse networking."""
    from tech_connector.game_engine.integration.network_runtime_qualification_service import (
        qualify_combat_replication_runtime as _qualify,
    )

    return _qualify(seed=seed, output_dir=output_dir)


def temporal_debug_capture() -> dict[str, Any]:
    """Return the shared bounded cross-subsystem runtime timeline."""
    from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
        default_temporal_debug_recorder,
    )

    return default_temporal_debug_recorder().capture()


def temporal_debug_query(
    *, start_frame: int = 0, end_frame: int | None = None,
    subsystems: Sequence[str] = (), entity_id: str = "",
    correlation_id: str = "", limit: int = 1000,
) -> list[dict[str, Any]]:
    """Query the shared temporal timeline without pausing runtime producers."""
    from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
        default_temporal_debug_recorder,
    )

    return default_temporal_debug_recorder().query(
        start_frame=start_frame, end_frame=end_frame, subsystems=subsystems,
        entity_id=entity_id, correlation_id=correlation_id, limit=limit,
    )


def temporal_debug_rewind(frame: int) -> dict[str, Any]:
    """Reconstruct the nearest checkpoint and events leading to a frame."""
    from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
        default_temporal_debug_recorder,
    )

    return default_temporal_debug_recorder().rewind(frame)


def temporal_debug_why(field_path: str, *, frame: int | None = None) -> dict[str, Any]:
    """Explain the most recent recorded change to an exact runtime field."""
    from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
        default_temporal_debug_recorder,
    )

    return default_temporal_debug_recorder().why(field_path, frame=frame)


def temporal_debug_frame(frame: int) -> dict[str, Any]:
    """Summarize correlated subsystem and thread work for one frame."""
    from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
        default_temporal_debug_recorder,
    )

    return default_temporal_debug_recorder().frame_summary(frame)


def inspect_network_replication(
    *, entity_id: str = "", correlation_id: str = "", limit: int = 1000,
) -> dict[str, Any]:
    """Inspect recorded replication, ownership, travel, reconnect, and rollback events."""
    from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
        default_temporal_debug_recorder,
    )

    return default_temporal_debug_recorder().network_replication_inspector(
        entity_id=entity_id, correlation_id=correlation_id, limit=limit,
    )


def temporal_debug_memory(*, correlation_id: str = "") -> dict[str, Any]:
    """Summarize recorded allocation and free events."""
    from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
        default_temporal_debug_recorder,
    )

    return default_temporal_debug_recorder().memory_summary(correlation_id=correlation_id)


def export_temporal_debug_capture(path: str | Path) -> dict[str, Any]:
    """Export the shared temporal timeline as portable JSON."""
    from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
        default_temporal_debug_recorder,
    )

    return default_temporal_debug_recorder().export(path)


def clear_temporal_debug_capture() -> dict[str, Any]:
    """Clear temporal debug history without modifying project assets."""
    from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
        default_temporal_debug_recorder,
    )

    recorder = default_temporal_debug_recorder()
    before = recorder.capture()
    recorder.clear()
    return {"cleared": True, "removed_event_count": before["event_count"], "removed_checkpoint_count": before["checkpoint_count"]}


def qualify_temporal_debug_runtime(
    output_dir: str | Path | None = None, *, maximum_record_p95_ms: float = 1.0,
) -> dict[str, Any]:
    """Qualify bounded cross-subsystem capture, rewind, causality, and export."""
    from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
        qualify_temporal_debug_runtime as _qualify,
    )

    return _qualify(output_dir=output_dir, maximum_record_p95_ms=maximum_record_p95_ms)


def capture_local_crash_report(
    output_directory: str | Path, *, exception_type: str, message: str,
    traceback_text: str = "", app_version: str = "", build_id: str = "",
    context: Mapping[str, Any] | None = None, breadcrumb_limit: int = 200,
) -> dict[str, Any]:
    """Capture a redacted local crash report without uploading it."""
    from tech_connector.game_engine.integration.crash_reporting_service import write_local_crash_report
    from tech_connector.game_engine.runtime.tc_temporal_debug_service import default_temporal_debug_recorder

    return write_local_crash_report(
        output_directory, exception_type=exception_type, message=message,
        traceback_text=traceback_text, app_version=app_version, build_id=build_id,
        context=context, temporal_recorder=default_temporal_debug_recorder(),
        breadcrumb_limit=breadcrumb_limit,
    )


def create_symbol_manifest(
    build_directory: str | Path, output_path: str | Path, *,
    product_id: str, version: str, build_id: str,
) -> dict[str, Any]:
    """Hash local debug symbols into a deterministic, non-uploading manifest."""
    from tech_connector.game_engine.integration.crash_reporting_service import create_symbol_manifest as _create

    return _create(
        build_directory, output_path, product_id=product_id,
        version=version, build_id=build_id,
    )


def qualify_crash_reporting_runtime(output_directory: str | Path) -> dict[str, Any]:
    """Qualify crash redaction, temporal breadcrumbs, and symbol hashing."""
    from tech_connector.game_engine.integration.crash_reporting_service import qualify_crash_reporting_runtime as _qualify

    return _qualify(output_directory)


def create_release_channel_manifest(
    package_manifest: str | Path, output_path: str | Path, *,
    channel: str, rollout_percent: float = 100.0,
    minimum_supported_version: str = "0.0.0", rollout_salt: str,
) -> dict[str, Any]:
    """Bind a deterministic staged-rollout policy to a shipping manifest."""
    from tech_connector.game_engine.integration.release_channel_service import create_release_channel_manifest as _create

    return _create(
        package_manifest, output_path, channel=channel,
        rollout_percent=rollout_percent,
        minimum_supported_version=minimum_supported_version,
        rollout_salt=rollout_salt,
    )


def release_update_decision(
    channel_manifest: str | Path, *, installation_id: str,
    current_version: str, requested_channel: str,
) -> dict[str, Any]:
    """Evaluate update-channel eligibility without downloading or activating it."""
    from tech_connector.game_engine.integration.release_channel_service import release_update_decision as _decide

    return _decide(
        channel_manifest, installation_id=installation_id,
        current_version=current_version, requested_channel=requested_channel,
    )


def qualify_release_channel_runtime(output_directory: str | Path) -> dict[str, Any]:
    """Qualify deterministic channel and staged-rollout selection."""
    from tech_connector.game_engine.integration.release_channel_service import qualify_release_channel_runtime as _qualify

    return _qualify(output_directory)


def qualify_template_runtime_contracts(
    output_directory: str | Path, *, unreal_reference: str = "5.8",
) -> dict[str, Any]:
    """Qualify inputs, roles, native operations, targets, and defaults for every template."""
    from tech_connector.game_engine.integration.template_runtime_contract_qualification_service import (
        qualify_template_runtime_contracts as _qualify,
    )

    return _qualify(output_directory, unreal_reference=unreal_reference)


def qualify_combat_templates(
    output_directory: str | Path, *, unreal_reference: str = "5.8",
) -> dict[str, Any]:
    """Qualify combat-template wiring, bounded presentation, and inspection speed."""
    from tech_connector.game_engine.integration.combat_template_qualification_service import (
        qualify_combat_templates as _qualify,
    )

    return _qualify(output_directory, unreal_reference=unreal_reference)


def create_template_playtest_campaign(
    output_directory: str | Path, *, sessions_per_template: int = 5,
) -> dict[str, Any]:
    """Create the full 20-template human playtest collection plan."""
    from tech_connector.game_engine.integration.template_playtest_evaluation_service import (
        create_playtest_campaign,
    )
    return create_playtest_campaign(output_directory, sessions_per_template=sessions_per_template)


def create_combat_playtest_campaign(
    output_directory: str | Path, *, sessions_per_template: int = 5,
) -> dict[str, Any]:
    """Create a real-participant campaign for combat feel and presentation."""
    from tech_connector.game_engine.integration.template_playtest_evaluation_service import (
        create_combat_playtest_campaign as _create,
    )
    return _create(output_directory, sessions_per_template=sessions_per_template)


def create_template_playtest_session(
    output_directory: str | Path, template_id: str, *, player_id: str,
) -> dict[str, Any]:
    """Start one real participant session for a representative template."""
    from tech_connector.game_engine.integration.template_playtest_evaluation_service import (
        create_playtest_session,
    )
    return create_playtest_session(output_directory, template_id, player_id=player_id)


def evaluate_template_playtests(output_directory: str | Path) -> dict[str, Any]:
    """Report remaining human sessions and fail-closed fun-parity status."""
    from tech_connector.game_engine.integration.template_playtest_evaluation_service import (
        evaluate_template_playtests as _evaluate,
    )
    return _evaluate(output_directory)


def evaluate_combat_playtests(output_directory: str | Path) -> dict[str, Any]:
    """Fail closed until real sessions observe every required combat behavior."""
    from tech_connector.game_engine.integration.template_playtest_evaluation_service import (
        evaluate_combat_playtests as _evaluate,
    )
    return _evaluate(output_directory)


def qualify_renderer_visibility_runtime(
    package_directory: str | Path,
    *,
    output_directory: str | Path | None = None,
    executable: str | Path | None = None,
    frames: int = 60,
    visible_count: int = 256,
    culled_count: int = 256,
    maximum_p95_preparation_ms: float = 5.0,
    renderer_backend: str = "d3d11",
) -> dict[str, Any]:
    """Qualify native parallel visibility preparation on D3D11 or D3D12."""
    from tech_connector.game_engine.runtime.tc_renderer_visibility_qualification_service import (
        qualify_renderer_visibility_runtime as _qualify,
    )

    return _qualify(
        package_directory, output_directory=output_directory, executable=executable,
        frames=frames, visible_count=visible_count, culled_count=culled_count,
        maximum_p95_preparation_ms=maximum_p95_preparation_ms,
        renderer_backend=renderer_backend,
    )


def qualify_cpu_skinning_runtime(
    package_directory: str | Path,
    *,
    scene: str | Path | None = None,
    output_directory: str | Path | None = None,
    executable: str | Path | None = None,
    frames: int = 60,
    warmup_frames: int = 5,
    maximum_p95_skinning_ms: float = 5.0,
) -> dict[str, Any]:
    """Qualify deterministic parallel CPU skinning on an imported character."""
    from tech_connector.game_engine.runtime.tc_renderer_visibility_qualification_service import (
        qualify_cpu_skinning_runtime as _qualify,
    )

    return _qualify(
        package_directory, scene=scene, output_directory=output_directory,
        executable=executable, frames=frames, warmup_frames=warmup_frames,
        maximum_p95_skinning_ms=maximum_p95_skinning_ms,
    )


def qualify_gpu_morph_runtime(
    package_directory: str | Path,
    *,
    scene: str | Path | None = None,
    output_directory: str | Path | None = None,
    executable: str | Path | None = None,
    frames: int = 120,
    warmup_frames: int = 15,
    minimum_active_fraction: float = 0.25,
    maximum_p95_render_ms: float = 5.0,
    maximum_p95_gpu_ms: float = 10.0,
    maximum_private_growth_bytes: int = 8 * 1024 * 1024,
) -> dict[str, Any]:
    """Qualify sparse GPU facial morphs, frame cost, resources, and memory stability."""
    from tech_connector.game_engine.runtime.tc_renderer_visibility_qualification_service import (
        qualify_gpu_morph_runtime as _qualify,
    )

    return _qualify(
        package_directory, scene=scene, output_directory=output_directory,
        executable=executable, frames=frames, warmup_frames=warmup_frames,
        minimum_active_fraction=minimum_active_fraction,
        maximum_p95_render_ms=maximum_p95_render_ms,
        maximum_p95_gpu_ms=maximum_p95_gpu_ms,
        maximum_private_growth_bytes=maximum_private_growth_bytes,
    )


def close_animation_physics_parity_gates(
    output_directory: str | Path,
    package_directory: str | Path,
    *,
    unreal_timeout_seconds: float = 300.0,
) -> dict[str, Any]:
    """Close Control Rig, multiplayer root motion, Chaos, and graphical package gates."""

    from tech_connector.game_engine.integration.animation_physics_gate_closure_service import (
        close_animation_physics_parity_gates as _close,
    )

    return _close(
        output_directory, package_directory,
        unreal_timeout_seconds=unreal_timeout_seconds,
    )


def qualify_packaged_multi_client_transport(
    package_directory: str | Path,
    *,
    frames: int = 240,
    soak_seconds: float = 0.0,
    pacing_ms: int = 5,
    client_owned_entities: tuple[str, ...] = ("Player", "PhysicsCube"),
    replicated_variables: tuple[str, ...] = ("Network.probe_value",),
    endpoint_addresses: tuple[str, ...] = (),
    client_bind_addresses: tuple[str, ...] = (),
    network_session_token_file: str | Path | None = None,
    output_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Qualify simultaneous packaged clients and connection-scoped ownership."""

    from tech_connector.game_engine.integration.animation_physics_gate_closure_service import (
        qualify_packaged_multi_client_transport as _qualify,
    )

    return _qualify(
        package_directory, frames=frames, soak_seconds=soak_seconds, pacing_ms=pacing_ms,
        client_owned_entities=client_owned_entities,
        replicated_variables=replicated_variables,
        endpoint_addresses=endpoint_addresses,
        client_bind_addresses=client_bind_addresses,
        network_session_token_file=network_session_token_file,
        output_directory=output_directory,
    )


def qualify_packaged_network_scale(
    package_directory: str | Path, *, network_session_token_file: str | Path,
    soak_seconds: float = 60.0, pacing_ms: int = 5,
    client_owned_entities: tuple[str, ...] = (
        "Player", "PhysicsCube", "Ground", "Ramp", "KillVolume", "RuntimeCamera", "Sun", "Stalker",
    ),
    replicated_variables: tuple[str, ...] = ("Network.probe_value",),
    output_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Qualify an authenticated eight-client local packaged-runtime soak."""
    from tech_connector.game_engine.integration.animation_physics_gate_closure_service import (
        qualify_packaged_network_scale as _qualify,
    )
    return _qualify(
        package_directory,
        network_session_token_file=network_session_token_file,
        soak_seconds=soak_seconds,
        pacing_ms=pacing_ms,
        client_owned_entities=client_owned_entities,
        replicated_variables=replicated_variables,
        output_directory=output_directory,
    )


def qualify_packaged_client_reconnect(
    package_directory: str | Path, *, network_session_token_file: str | Path,
    client_owned_entity: str = "Player",
    replicated_variable: str = "Network.reconnect_probe",
    initial_client_seconds: float = 10.0,
    disconnect_seconds: float = 2.0,
    restarted_client_seconds: float = 10.0,
    pacing_ms: int = 5,
    output_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Qualify authenticated client restart while a packaged server remains live."""
    from tech_connector.game_engine.integration.animation_physics_gate_closure_service import (
        qualify_packaged_client_reconnect as _qualify,
    )
    return _qualify(
        package_directory,
        network_session_token_file=network_session_token_file,
        client_owned_entity=client_owned_entity,
        replicated_variable=replicated_variable,
        initial_client_seconds=initial_client_seconds,
        disconnect_seconds=disconnect_seconds,
        restarted_client_seconds=restarted_client_seconds,
        pacing_ms=pacing_ms,
        output_directory=output_directory,
    )


def qualify_packaged_impaired_transport(
    package_directory: str | Path, *, network_session_token_file: str | Path,
    soak_seconds: float = 15.0, pacing_ms: int = 5, seed: int = 90210,
    minimum_delivery_ratio: float = 0.5,
    client_owned_entity: str = "Player",
    replicated_variable: str = "Network.impairment_probe",
    output_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Qualify the packaged UDP transport under real path impairment."""
    from tech_connector.game_engine.integration.animation_physics_gate_closure_service import (
        qualify_packaged_impaired_transport as _qualify,
    )
    return _qualify(
        package_directory,
        network_session_token_file=network_session_token_file,
        soak_seconds=soak_seconds,
        pacing_ms=pacing_ms,
        seed=seed,
        minimum_delivery_ratio=minimum_delivery_ratio,
        client_owned_entity=client_owned_entity,
        replicated_variable=replicated_variable,
        output_directory=output_directory,
    )


def qualify_packaged_session_travel(
    package_directory: str | Path, *, travel_scene: str | Path,
    network_session_token_file: str | Path, frames: int = 420,
    travel_frame: int = 150, pacing_ms: int = 5,
    client_owned_entity: str = "Player",
    replicated_variable: str = "Network.travel_probe",
    output_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Qualify authoritative packaged scene travel with session state preserved."""
    from tech_connector.game_engine.integration.animation_physics_gate_closure_service import (
        qualify_packaged_session_travel as _qualify,
    )
    return _qualify(
        package_directory,
        travel_scene=travel_scene,
        network_session_token_file=network_session_token_file,
        frames=frames,
        travel_frame=travel_frame,
        pacing_ms=pacing_ms,
        client_owned_entity=client_owned_entity,
        replicated_variable=replicated_variable,
        output_directory=output_directory,
    )


def create_shipping_package_manifest(
    package_directory: str | Path, *, product_id: str, version: str,
) -> dict[str, Any]:
    """Bind every file in a shipping package to a deterministic integrity manifest."""
    from tech_connector.game_engine.integration.shipping_package_service import (
        create_shipping_package_manifest as _create,
    )
    return _create(package_directory, product_id=product_id, version=version)


def sign_windows_shipping_package(
    package_directory: str | Path, *, certificate_thumbprint: str,
    timestamp_url: str = "https://timestamp.digicert.com",
    description: str = "Tech Connector", signtool_path: str | Path | None = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Preview or apply certificate-store Authenticode signing before manifest creation."""
    from tech_connector.game_engine.integration.shipping_package_service import (
        sign_windows_shipping_package as _sign,
    )
    return _sign(
        package_directory, certificate_thumbprint=certificate_thumbprint,
        timestamp_url=timestamp_url, description=description,
        signtool_path=signtool_path, dry_run=dry_run,
    )


def verify_shipping_package(
    package_directory: str | Path, *, require_authenticode: bool = False,
) -> dict[str, Any]:
    """Verify package contents and optionally require valid Windows code signatures."""
    from tech_connector.game_engine.integration.shipping_package_service import (
        verify_shipping_package as _verify,
    )
    return _verify(package_directory, require_authenticode=require_authenticode)


def stage_shipping_package_update(
    installed_package: str | Path, candidate_package: str | Path,
    staging_directory: str | Path, *, require_authenticode: bool = False,
) -> dict[str, Any]:
    """Verify and stage a newer package without changing the installed build."""
    from tech_connector.game_engine.integration.shipping_package_service import (
        stage_shipping_package_update as _stage,
    )
    return _stage(
        installed_package, candidate_package, staging_directory,
        require_authenticode=require_authenticode,
    )


def apply_staged_shipping_update(
    installed_package: str | Path, staging_directory: str | Path,
    rollback_directory: str | Path, *, require_authenticode: bool = False,
) -> dict[str, Any]:
    """Activate a verified staged package while retaining a rollback checkpoint."""
    from tech_connector.game_engine.integration.shipping_package_service import (
        apply_staged_shipping_update as _apply,
    )
    return _apply(
        installed_package, staging_directory, rollback_directory,
        require_authenticode=require_authenticode,
    )


def rollback_shipping_update(
    installed_package: str | Path, rollback_directory: str | Path,
    replaced_directory: str | Path, *, require_authenticode: bool = False,
) -> dict[str, Any]:
    """Restore a retained shipping checkpoint without deleting either build."""
    from tech_connector.game_engine.integration.shipping_package_service import (
        rollback_shipping_update as _rollback,
    )
    return _rollback(
        installed_package, rollback_directory, replaced_directory,
        require_authenticode=require_authenticode,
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
                    approved=approved,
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


def _execution_report_succeeded(report: dict[str, Any]) -> bool:
    status = str((report or {}).get("status") or "").strip().lower()
    return status in PROMPT_CHAIN_SUCCESS_STATUSES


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

        def adapter_description(adapter: Any, adapter_name: str) -> str:
            lines = str(adapter.__class__.__doc__ or "").strip().splitlines()
            return lines[0] if lines else f"Runtime adapter: {adapter_name}."

        add(
            "api.discovery",
            "api",
            "Search features and inspect callable operation signatures before invocation.",
            {
                "search": self.features.search,
                "describe": self.features.describe,
                "manifest": self.features.manifest,
            },
            lifecycle_stage="discovery",
        )
        add(
            "api.surface",
            "api",
            "List every supported public namespace operation and its signature.",
            {"list": self.surface},
            lifecycle_stage="discovery",
        )
        add(
            "reasoning.runtime",
            "reasoning",
            "Shared request preparation, reasoning, routing, and response runtime.",
            {
                "snapshot": self.reasoning.snapshot,
                "prepare": self.reasoning.prepare,
                "run": self.reasoning.run,
                "run_chain": self.reasoning.run_chain,
            },
            dependencies=("runtime.context", "runtime.validation"),
            lifecycle_stage="orchestration",
        )
        add(
            "ai.generate",
            "models",
            "List models, preview routing, and generate through one provider-neutral API.",
            {
                "models": self.ai.models,
                "local_recommendation": self.ai.local_recommendation,
                "benchmark_local": self.ai.benchmark_local,
                "route": self.ai.route,
                "generate": self.ai.generate,
            },
            dependencies=("reasoning.runtime",),
            lifecycle_stage="generation",
        )
        add(
            "reasoning.tools",
            "reasoning",
            "Registered runtime tool discovery and approval-aware execution.",
            {
                "list": self.reasoning.tools,
                "execute": self.reasoning.execute_tool,
            },
            permissions=("explicit_approval_for_mutation",),
            lifecycle_stage="execution",
        )
        add(
            "llm.queue",
            "reasoning",
            "Provider-aware LLM scheduling telemetry and targeted cancellation.",
            {
                "status": self.llm_queue_status,
                "cancel": self.cancel_llm_request,
            },
            dependencies=("reasoning.runtime",),
            lifecycle_stage="orchestration",
        )
        add(
            "planning.action_graph",
            "planning",
            "Natural-language action graph planning and execution.",
            {
                "plan": self.plan_prompt,
                "execute": self.execute_action_graph,
            },
            lifecycle_stage="planning",
        )
        add(
            "planning.prompt_chain",
            "planning",
            "Sequential prompt-chain planning and execution.",
            {
                "plan": self.plan_prompt_chain,
                "execute": self.execute_prompt_chain,
            },
            lifecycle_stage="planning",
        )
        add(
            "code.pipeline_generation",
            "code",
            "Generate pipeline Python from a planned prompt.",
            {"generate": self.generate_pipeline_from_prompt},
            dependencies=("planning.action_graph",),
            lifecycle_stage="generation",
        )
        add(
            "execution.python",
            "execution",
            "Execute an approved normal-Python callable.",
            {"call": self._invoke_python_feature},
            permissions=("official_api_access",),
            lifecycle_stage="execution",
        )
        add(
            "execution.dcc",
            "execution",
            "Execute a DCC callable through its host bridge.",
            {"call": self._invoke_dcc_feature},
            permissions=("official_api_access", "connected_dcc_bridge"),
            lifecycle_stage="execution",
        )
        add(
            "execution.game_engine",
            "execution",
            "Drive game-engine authoring, runtime setup, and graph execution in Kingdom.",
            {
                "access_contract": self.kingdom.access_contract,
                "editor_capabilities": self.kingdom.editor_capabilities,
                "capability_report": self.kingdom.capability_report,
                "competitive_readiness_report": self.kingdom.competitive_readiness_report,
                "editor_describe": self.kingdom.editor_describe,
                "editor_call": self.kingdom.editor_call,
                "configure_runtime": self.kingdom.configure_runtime,
                "create_effect": self.kingdom.create_effect,
                "update_running_game": self.kingdom.update_running_game,
                "plan_playtest": self.kingdom.plan_playtest,
                "create_character": self.kingdom.create_character,
                "decide_character": self.kingdom.decide_character,
                "execute_world_intelligence": self.kingdom.execute_world_intelligence,
                "create_game_experience": self.kingdom.create_game_experience,
                "validate_game_experience": self.kingdom.validate_game_experience,
                "create_presentation": self.kingdom.create_presentation,
                "preview_presentation": self.kingdom.preview_presentation,
                "graph_to_code": self.kingdom.graph_to_code,
                "code_to_graph": self.kingdom.code_to_graph,
                "compile_graph": self.kingdom.compile_graph,
                "execute_graph": self.kingdom.execute_graph,
                "create_graph_runtime": self.kingdom.create_graph_runtime,
            },
            permissions=("official_api_access",),
            lifecycle_stage="execution",
            source="tech_connector.game_engine.runtime.tc_engine_api.engine",
        )
        add(
            "execution.scene_viewer",
            "execution",
            "Issue commands against the active scene viewer session and route adaptive scene graph operations.",
            {
                "commands": self.garden.commands,
                "route": self.garden.route,
                "execute": self.garden.execute_active,
                "target": self.garden.target,
                "target_from_proxy": self.garden.target_from_proxy,
                "active_viewer": self.garden.active_viewer,
                "register_active_viewer": self.garden.register_active_viewer,
                "unregister_active_viewer": self.garden.unregister_active_viewer,
            },
            permissions=("official_api_access", "connected_viewer_bridge"),
            lifecycle_stage="execution",
            source="tech_connector.viewer_cmds",
        )
        add(
            "interaction.image_editor",
            "interaction",
            "Capture DCC viewport buffers, open/save image documents, and launch Ophanim tabs.",
            {
                "capture_viewport": self.ophanim.capture_viewport,
                "open_image": self.ophanim.open_image,
                "capture_and_open": self.ophanim.capture_and_open,
            },
            permissions=("official_api_access",),
            lifecycle_stage="interaction",
            source="tech_connector.ui.image_editor_widget",
        )
        add(
            "interaction.ui",
            "interaction",
            "Execute desktop UI actions by name, stream the mirrored action catalog, and call discovered actions directly.",
            self.ui.feature_handlers(),
            permissions=("official_api_access",),
            lifecycle_stage="interaction",
            source="tech_connector.api",
        )
        add(
            "intelligence.dcc_catalog",
            "intelligence",
            "Discover current DCC API aliases and indexed functions.",
            {
                "catalog": self.dcc.catalog,
                "aliases": self.dcc.aliases,
            },
            lifecycle_stage="evidence",
        )
        add(
            "integrations.connected_services",
            "integrations",
            "Inspect connected applications, resolve smart references, discover live targets, and dispatch approved integration actions.",
            {
                "status": self.integrations.status,
                "applications": self.integrations.applications,
                "suggest": self.integrations.suggest,
                "resolve": self.integrations.resolve,
                "targets": self.integrations.targets,
                "oauth_url": self.integrations.oauth_url,
                "dispatch": self.integrations.dispatch,
            },
            permissions=("official_api_access", "explicit_approval_for_mutation"),
            lifecycle_stage="integration",
            source="tech_connector.api.IntegrationsAPINamespace",
        )
        add(
            "api.license",
            "api",
            "Inspect the current API entitlement.",
            {"status": self.verify_license},
            lifecycle_stage="access",
        )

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

        owned_features = (
            (
                "prompt.stage_quality",
                "prompt",
                "Audit understanding, routing, and plan quality before generation.",
                "reasoning.runtime",
                "planning",
                "tech_connector.services.prompt.prompt_stage_quality_service.audit_prompt_stage_quality",
            ),
            (
                "planning.implementation_contract",
                "planning",
                "Enrich and verify per-symbol implementation plans and cross-file interfaces.",
                "code.project_edit_workflow",
                "planning",
                "tech_connector.services.implementation_plan_quality_service.enrich_implementation_plan",
            ),
            (
                "code.project_edit_workflow",
                "code",
                "Generate and converge one or many project files through scoped validation.",
                "reasoning.runtime",
                "generation",
                "tech_connector.services.project_edit_workflow_service.run_multi_file_project_edit_workflow",
            ),
            (
                "quality.project_edit_passes",
                "quality",
                "Run separate syntax, import, API, signal, dead-code, behavior, and final checks.",
                "code.project_edit_workflow",
                "validation",
                "tech_connector.services.project_edit_workflow_service",
            ),
            (
                "intelligence.project_index",
                "intelligence",
                "Maintain exact project-index updates and project-aware search evidence.",
                "reasoning.runtime",
                "evidence",
                "tech_connector.services.project_service.queue_project_index_updates",
            ),
            (
                "models.provider_routing",
                "models",
                "Resolve local or login-backed model providers and route inference.",
                "reasoning.runtime",
                "routing",
                "tech_connector.services.llm_router_service.resolve_llm_provider_route",
            ),
            (
                "models.inference_telemetry",
                "models",
                "Capture prompt, first-token, generation, token, and throughput metrics.",
                "reasoning.runtime",
                "telemetry",
                "tech_connector.services.llm_router_service.pop_last_inference_metrics",
            ),
            (
                "execution.adaptive_goals",
                "execution",
                "Track per-goal evidence, confidence, predictions, and observed outcomes.",
                "reasoning.runtime",
                "orchestration",
                "tech_connector.services.adaptive.execution_state.AdaptiveExecutionState",
            ),
            (
                "execution.supervised_actions",
                "execution",
                "Execute action graphs with cancellation, output references, and repair supervision.",
                "planning.action_graph",
                "execution",
                "tech_connector.services.action_execution_engine.ActionExecutionEngine",
            ),
            (
                "provenance.usage",
                "provenance",
                "Tag generated Python, projects, and sidecars with usage provenance.",
                "code.pipeline_generation",
                "completion",
                "tech_connector.services.usage_provenance_service",
            ),
        )
        for (
            feature_id,
            category,
            description,
            owner_feature_id,
            lifecycle_stage,
            source,
        ) in owned_features:
            add(
                feature_id,
                category,
                description,
                access="owned",
                owner_feature_id=owner_feature_id,
                lifecycle_stage=lifecycle_stage,
                source=source,
            )

        internal_features = (
            (
                "repair.symbol_chunks",
                "repair",
                "Enforce exact class/function repair boundaries and reject unchanged repairs.",
                "code.project_edit_workflow",
                "repair",
                "tech_connector.services.repair_prompt_enforcement_service",
            ),
            (
                "ui.pipeline_node_graph",
                "ui.pipeline",
                "Render and edit pipeline nodes, links, attributes, and smart tool menus.",
                "planning.action_graph",
                "interaction",
                "tech_connector.ui.pipeline_node_view",
            ),
            (
                "ui.pipeline_utility_nodes",
                "ui.pipeline",
                "Provide built-in dictionary, list, string, filesystem, and value nodes.",
                "planning.action_graph",
                "interaction",
                "tech_connector.ui.pipeline_utility_nodes",
            ),
        )
        for (
            feature_id,
            category,
            description,
            owner_feature_id,
            lifecycle_stage,
            source,
        ) in internal_features:
            add(
                feature_id,
                category,
                description,
                access="internal",
                owner_feature_id=owner_feature_id,
                lifecycle_stage=lifecycle_stage,
                stability="internal",
                source=source,
            )

        kernel = self.reasoning._kernel_instance()
        adapter_groups = [
            (
                "runtime.context",
                kernel.context_adapters,
                {
                    "active_context": "get_active_context",
                    "interaction_surface": "get_interaction_surface",
                    "permission_context": "get_permission_context",
                },
            ),
            (
                "runtime.reasoning",
                kernel.reasoning_adapters,
                {
                    "system_instructions": "get_system_instructions",
                    "prompt_overlays": "get_prompt_overlays",
                    "domain_vocabulary": "get_domain_vocabulary",
                },
            ),
            (
                "runtime.capability",
                kernel.capability_bridges,
                {"tools": "get_tools"},
            ),
            (
                "runtime.validation",
                kernel.validation_contracts,
                {
                    "preconditions": "validate_preconditions",
                    "plan": "validate_plan",
                    "execution_result": "validate_execution_result",
                    "side_effects": "validate_side_effects",
                    "completion": "validate_completion",
                },
            ),
            (
                "runtime.code_policy",
                kernel.code_intelligence_adapters,
                {"generation_policy": "get_generation_policy"},
            ),
            (
                "runtime.rules",
                kernel.rule_providers,
                {"rule_sets": "get_rule_sets"},
            ),
        ]
        for category, adapters, operation_methods in adapter_groups:
            for adapter in adapters:
                adapter_name = re.sub(
                    r"[^a-z0-9_.-]+",
                    "_",
                    str(getattr(adapter, "name", adapter.__class__.__name__)).lower(),
                ).strip("_")
                handlers = {
                    operation: getattr(adapter, method_name)
                    for operation, method_name in operation_methods.items()
                    if callable(getattr(adapter, method_name, None))
                }
                add(
                    f"{category}.{adapter_name}",
                    category,
                    adapter_description(adapter, adapter_name),
                    handlers,
                    lifecycle_stage="orchestration",
                    source=f"{adapter.__class__.__module__}.{adapter.__class__.__name__}",
                    metadata={"adapter_name": adapter_name},
                )

        passive_groups = [
            ("runtime.code_understanding", kernel.code_understanding_providers),
            ("runtime.knowledge", kernel.knowledge_sources),
            ("runtime.index", kernel.index_providers),
            ("runtime.symbol_lookup", kernel.symbol_lookup_providers),
            ("runtime.escalation", kernel.escalation_policies),
        ]
        for category, adapters in passive_groups:
            for adapter in adapters:
                adapter_name = re.sub(
                    r"[^a-z0-9_.-]+",
                    "_",
                    str(getattr(adapter, "name", adapter.__class__.__name__)).lower(),
                ).strip("_")
                registry.register(
                    APIFeatureDescriptor(
                        feature_id=f"{category}.{adapter_name}",
                        category=category,
                        version=API_VERSION,
                        description=adapter_description(adapter, adapter_name),
                        access="owned",
                        owner_feature_id="reasoning.runtime",
                        lifecycle_stage="evidence",
                        source=f"{adapter.__class__.__module__}.{adapter.__class__.__name__}",
                        metadata={"adapter_name": adapter_name},
                    )
                )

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

    def execute_action_graph(
        self,
        graph: dict[str, Any],
        *,
        approved: bool = False,
        dry_run: bool = False,
        policy: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        entitlement = self._require_unlocked()
        merged_policy = {
            "official_api": True,
            "license_tier": entitlement.tier,
            "original_prompt": graph.get("goal") or graph.get("prompt") or "",
            "pipeline_live_preflight": "required",
            **(policy or {}),
        }
        if self.project_root:
            merged_policy.setdefault("project_root", self.project_root)
        context = ExecutionContext(
            project_root=self.project_root,
            project_roots=_project_roots(self.project_root, self.settings),
            approved=approved,
            dry_run=dry_run,
            policy=merged_policy,
        )
        return ActionExecutionEngine(default_action_handler_registry()).execute_plan(graph, context)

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
                    "prompt_chain": True,
                    "chain_index": index,
                    "chain_count": len(steps),
                    **(policy or {}),
                }
                report = self.execute_action_graph(
                    graph,
                    approved=approved,
                    dry_run=dry_run,
                    policy=step_policy,
                )
                success = _execution_report_succeeded(report)
                step_result = {
                    "index": index,
                    "prompt": prompt,
                    "understanding": graph.get("goal") or graph.get("prompt") or prompt,
                    "intent": graph.get("intent") or "",
                    "confidence": graph.get("confidence"),
                    "graph": graph,
                    "execution": report,
                    "ok": success,
                }
                results.append(step_result)
                if not success and stop_on_error:
                    stopped = True
                    stop_reason = f"Step {index} ended with status {report.get('status') or 'unknown'}."
                    break
            ok = len(results) == len(steps) and all(step.get("ok") for step in results)
            tag = self._tag(entitlement, operation="execute_prompt_chain")
            if self.project_root:
                write_project_provenance_marker(self.project_root, tag)
            return APIResult(
                ok=ok,
                result={
                    "schema": "tech_connector.prompt_chain_execution.v1",
                    "step_count": len(steps),
                    "completed_steps": len(results),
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
        if not approved:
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

    def offline_qualification(self, *, refresh: bool = False) -> dict[str, Any]:
        """Qualify this host against official API and workflow contracts without launching it."""
        return self._api.dcc.offline_qualification(self._host, refresh=refresh)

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

    def reference_search(self, query: str, *, host: str = "", limit: int = 50) -> dict[str, Any]:
        """Search bundled vendor API names offline; results are documentation links."""
        from tech_connector.services.official_api_reference_service import search_official_api_references

        return search_official_api_references(query, host=host, limit=limit)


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


class GameEngineAPINamespace:
    """High-level namespace for Kingdom game-engine operations."""

    def __init__(self, api: TechConnectorHeadlessAPI) -> None:
        self._api = api
        self._editor_api_instance: Any | None = None

    def _run(self, operation: str, action: Callable[[], Any], *, schema: str) -> APIResult:
        entitlement = None
        try:
            entitlement = self._api._require_unlocked()
            result = action()
            tag = self._api._tag(entitlement, operation=operation)
            if self._api.project_root:
                write_project_provenance_marker(self._api.project_root, tag)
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
        entitlement = None
        try:
            entitlement = self._api._require_unlocked()
            result = action()
            tag = self._api._tag(entitlement, operation=operation)
            if self._api.project_root:
                write_project_provenance_marker(self._api.project_root, tag)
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
        entitlement = None
        try:
            entitlement = self._api._require_unlocked()
            result = action()
            tag = self._api._tag(entitlement, operation=operation)
            if self._api.project_root:
                write_project_provenance_marker(self._api.project_root, tag)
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
        entitlement = None
        try:
            entitlement = self._api._require_unlocked()
            result = action()
            tag = self._api._tag(entitlement, operation=operation)
            if self._api.project_root:
                write_project_provenance_marker(self._api.project_root, tag)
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
        approved=bool(kwargs.pop("approved", False)),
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
        approved=bool(kwargs.pop("approved", False)),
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
        incident_id, approved=approved,
    )


def maintenance_stage_github_candidate(
    incident_id: str, research_receipt_id: str, candidate_url: str, *,
    approved: bool = False, state_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Stage an approved researched GitHub repository for inert local review only."""

    return maintenance_system(state_directory=state_directory).stage_github_candidate(
        incident_id, research_receipt_id, candidate_url, approved=approved,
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
        incident_id, recipe_id, approved=approved, approval_source=approval_source,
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
