"""Prompt, editor and production parity checks.

Keep service imports inside each function so headless discovery does not
load game engine or host dependencies.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable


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
