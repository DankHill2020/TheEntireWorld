"""Build, qualify, debug and ship runtime players.

Keep service imports inside each function so headless discovery does not
load game engine or host dependencies.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence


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
    correlation_id: str = "", limit: int = 1000, timeline_id: str | None = None,
) -> list[dict[str, Any]]:
    """Query the shared temporal timeline without pausing runtime producers."""
    from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
        default_temporal_debug_recorder,
    )

    return default_temporal_debug_recorder().query(
        start_frame=start_frame, end_frame=end_frame, subsystems=subsystems,
        entity_id=entity_id, correlation_id=correlation_id, limit=limit, timeline_id=timeline_id,
    )


def temporal_debug_rewind(frame: int, *, timeline_id: str | None = None) -> dict[str, Any]:
    """Reconstruct the nearest checkpoint and events leading to a frame."""
    from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
        default_temporal_debug_recorder,
    )

    return default_temporal_debug_recorder().rewind(frame, timeline_id=timeline_id)


def temporal_debug_why(field_path: str, *, frame: int | None = None, timeline_id: str | None = None) -> dict[str, Any]:
    """Explain the most recent recorded change to an exact runtime field."""
    from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
        default_temporal_debug_recorder,
    )

    return default_temporal_debug_recorder().why(field_path, frame=frame, timeline_id=timeline_id)


def temporal_debug_frame(frame: int, *, timeline_id: str | None = None) -> dict[str, Any]:
    """Summarize correlated subsystem and thread work for one frame."""
    from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
        default_temporal_debug_recorder,
    )

    return default_temporal_debug_recorder().frame_summary(frame, timeline_id=timeline_id)


def inspect_network_replication(
    *, entity_id: str = "", correlation_id: str = "", limit: int = 1000, timeline_id: str | None = None,
) -> dict[str, Any]:
    """Inspect recorded replication, ownership, travel, reconnect, and rollback events."""
    from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
        default_temporal_debug_recorder,
    )

    return default_temporal_debug_recorder().network_replication_inspector(
        entity_id=entity_id, correlation_id=correlation_id, limit=limit, timeline_id=timeline_id,
    )


def temporal_debug_memory(*, correlation_id: str = "", timeline_id: str | None = None) -> dict[str, Any]:
    """Summarize recorded allocation and free events."""
    from tech_connector.game_engine.runtime.tc_temporal_debug_service import (
        default_temporal_debug_recorder,
    )

    return default_temporal_debug_recorder().memory_summary(correlation_id=correlation_id, timeline_id=timeline_id)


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
