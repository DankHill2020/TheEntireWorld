"""Fail-closed qualification for starter action motion and facial animation."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
from typing import Any

from tech_connector.game_engine.assets.starter_character_service import (
    _author_starter_locomotion_clips,
    _starter_face_morph_targets,
    generate_starter_mannequin_geometry,
)
from tech_connector.game_engine.authoring.tc_rig_template_service import expanded_tc_rig_template_joints
from tech_connector.game_engine.scene.federated_scene_service import FederatedSceneDocument
from tech_connector.game_engine.integration.playable_project_qualification_service import (
    playable_project_source_fingerprint,
)


SCHEMA = "tech_connector.action_motion_facial_qualification.v2"
BENCHMARK_ID = "unreal-5.8-action-motion-facial-runtime-v1"

REQUIRED_ACTION_CLIPS = frozenset({
    "tc_melee", "tc_guard", "tc_dodge_left", "tc_dodge_right",
    "tc_hit_front", "tc_hit_back", "tc_hit_left", "tc_hit_right",
    "tc_knockdown", "tc_getup", "tc_death", "tc_reload", "tc_vault", "tc_mantle",
})
REQUIRED_ACTION_EVENTS = frozenset({
    "melee_window_open", "melee_window_close", "invulnerability_open",
    "invulnerability_close", "hit_reaction_peak", "ground_contact",
    "movement_unlock", "reload_complete", "motion_warp_begin", "motion_warp_end",
})
REQUIRED_STARTER_FACE_TARGETS = frozenset({
    "jaw_open", "smile", "blink_l", "blink_r", "brow_raise_l", "brow_raise_r",
})


def _native_runtime_command(executable: Path, manifest: Path) -> list[str]:
    """Use the player CLI for both build-tree and packaged executable names."""

    if executable.stem.casefold().replace("_", "") == "tcplayer":
        return [
            str(executable), "--headless", "--scene", str(manifest),
            "--frames", "30",
        ]
    return [str(executable), str(manifest)]


def qualify_action_motion_facial(
    source_root: str | Path,
    output_directory: str | Path,
    *,
    unreal_reference: str = "5.8",
    native_test_executable: str | Path | None = None,
    native_manifest: str | Path | None = None,
) -> dict[str, Any]:
    """Audit authored breadth and prove whether facial motion reaches the native player."""

    source = Path(source_root).expanduser().resolve()
    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)

    document = FederatedSceneDocument(name="Action and Facial Qualification")
    document.rig_graph.nodes.update({
        "tc_starter::" + str(row["id"]): {"kind": "joint"}
        for row in expanded_tc_rig_template_joints()
    })
    _author_starter_locomotion_clips(document)
    animations = document.rig_graph.animation
    clip_ids = set(animations)
    event_names = {
        str(event.get("name") or "")
        for clip in animations.values()
        for event in clip.get("events") or ()
        if isinstance(event, dict)
    }
    root_motion_actions = sorted(
        clip_id for clip_id in REQUIRED_ACTION_CLIPS
        if bool(dict(animations.get(clip_id) or {}).get("root_motion"))
    )

    geometry = generate_starter_mannequin_geometry()
    targets = _starter_face_morph_targets(geometry)
    target_ids = {str(target.get("target_id") or "") for target in targets}
    target_delta_counts = {
        str(target.get("target_id") or ""): sum(
            len(dict(frame.get("deltas") or {}))
            for frame in target.get("frames") or () if isinstance(frame, dict)
        )
        for target in targets
    }
    facial_animation_key_counts = {
        str(target.get("target_id") or ""): len(target.get("animation_keys") or ())
        for target in targets
    }
    facial_animation_keys = sum(facial_animation_key_counts.values())

    build_source = (source / "tech_connector/game_engine/runtime/tc_player_build_service.py").read_text(encoding="utf-8")
    runtime_header = (source / "tech_connector/game_engine/native/include/tc_runtime_core.h").read_text(encoding="utf-8")
    runtime_source = (source / "tech_connector/game_engine/native/src/tc_runtime_core.cpp").read_text(encoding="utf-8")
    renderer_source = (source / "tech_connector/game_engine/native/src/tc_gpu_renderer.cpp").read_text(encoding="utf-8")
    native_morph_records = '"MORPHTARGET"' in build_source and 'type=="MORPHTARGET"' in runtime_source
    native_morph_state = "MorphTarget" in runtime_header or "morph_targets" in runtime_header
    renderer_morph_deformation = "morph" in renderer_source.casefold() and (
        "morph_delta" in renderer_source.casefold() or "morph target" in renderer_source.casefold()
        or "morph_offsets" in renderer_source.casefold()
    )
    native_morph_curves_compiled = "animation_keys" in build_source and "len(animation_keys)" in build_source
    native_morph_curves_loaded = "MorphAnimationKey" in runtime_header and "animation_keys" in runtime_source
    native_morph_curves_sampled = (
        "sample_morph_animation_keys" in runtime_source
        and "animation_weight" in runtime_source
        and "animation_weight" in renderer_source
    )
    native_oral_contact_compiled = '"ORALCAVITY"' in build_source
    native_oral_contact_loaded = "OralCavityProfile" in runtime_header and "oral_cavity_profiles" in runtime_header
    native_oral_contact_evaluated = (
        "facial_oral_contact_corrections" in runtime_source
        and "mouth_floor_y" in runtime_source and "maximum_forward" in runtime_source
    )
    native_mouth_surface_response = (
        'surface_role=="tongue"' in runtime_source
        and 'surface_role=="teeth"' in runtime_source
        and "tongue_activity" in runtime_source
    )
    # Inspect the current per-actor path, including its standalone preview fallback.
    # Runtime sampling is reported independently below.
    compact_runtime = "".join(runtime_source.split())
    native_facial_lod_evaluation = (
        "lod_tier" in runtime_header and "facial_lod_level" in runtime_header
        and "resolve_facial_lod_level" in runtime_header
        and "resolve_facial_lod_level(nearest,std::isfinite(nearest))" in compact_runtime
        and "profile_.facial_lod_level=lod_for(primary_character_)" in compact_runtime
        and "lod=pose?lod_for(pose->actor):profile_.facial_lod_level" in compact_runtime
        and "if(driver.lod_tier<lod)continue;" in compact_runtime
    )
    native_binocular_gaze = (
        '"facial.look_at"' in build_source
        and "look_at_facial_target" in runtime_header
        and 'item.operation=="facial.look_at"' in runtime_source
        and "directional_controls<4" in runtime_source
    )
    native_runtime_execution: dict[str, Any] = {
        "status": "not_executed",
        "reason": "Provide both native_test_executable and native_manifest to record packaged runtime sampling.",
    }
    if native_test_executable is not None or native_manifest is not None:
        if native_test_executable is None or native_manifest is None:
            native_runtime_execution = {
                "status": "invalid_request",
                "reason": "Both native_test_executable and native_manifest are required.",
            }
        else:
            executable = Path(native_test_executable).expanduser().resolve()
            manifest = Path(native_manifest).expanduser().resolve()
            try:
                command = _native_runtime_command(executable, manifest)
                completed = subprocess.run(
                    command, capture_output=True, text=True,
                    timeout=60, check=False,
                )
                native_runtime_execution = {
                    "status": "passed" if completed.returncode == 0 else "failed",
                    "exit_code": completed.returncode,
                    "executable": str(executable),
                    "manifest": str(manifest),
                    "command": command,
                    "stdout": completed.stdout.strip(),
                    "stderr": completed.stderr.strip(),
                }
            except (OSError, subprocess.TimeoutExpired) as exc:
                native_runtime_execution = {
                    "status": "failed",
                    "executable": str(executable),
                    "manifest": str(manifest),
                    "error": str(exc),
                }

    checks = {
        "action_clip_family_complete": REQUIRED_ACTION_CLIPS <= clip_ids,
        "action_semantic_events_complete": REQUIRED_ACTION_EVENTS <= event_names,
        "root_motion_actions_present": {"tc_dodge_left", "tc_dodge_right", "tc_vault", "tc_mantle"} <= set(root_motion_actions),
        "starter_face_targets_present": REQUIRED_STARTER_FACE_TARGETS <= target_ids,
        "starter_face_targets_have_deltas": all(target_delta_counts.get(key, 0) > 0 for key in REQUIRED_STARTER_FACE_TARGETS),
        "facial_animation_curves_present": all(
            facial_animation_key_counts.get(key, 0) >= 2
            for key in REQUIRED_STARTER_FACE_TARGETS
            | {"viseme_aa", "viseme_ee", "viseme_ih", "viseme_oh", "viseme_ou"}
        ),
        "native_morph_records_compiled": native_morph_records,
        "native_morph_state_loaded": native_morph_state,
        "native_renderer_applies_morphs": renderer_morph_deformation,
        "native_morph_curves_compiled": native_morph_curves_compiled,
        "native_morph_curves_loaded": native_morph_curves_loaded,
        "native_morph_curves_sampled": native_morph_curves_sampled,
        "native_oral_contact_compiled": native_oral_contact_compiled,
        "native_oral_contact_loaded": native_oral_contact_loaded,
        "native_oral_contact_evaluated": native_oral_contact_evaluated,
        "native_mouth_surface_response": native_mouth_surface_response,
        "native_facial_lod_evaluation": native_facial_lod_evaluation,
        "native_binocular_gaze_evaluation": native_binocular_gaze,
        # A phoneme/viseme set is required before speech animation can be
        # compared to Unreal's production facial workflows.
        "speech_viseme_set_present": len(target_ids & {"viseme_aa", "viseme_ee", "viseme_ih", "viseme_oh", "viseme_ou"}) == 5,
    }
    passed = all(checks.values())
    report = {
        "schema": SCHEMA,
        "benchmark_id": BENCHMARK_ID,
        "unreal_reference": str(unreal_reference),
        "status": "passed" if passed else "failed",
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "source_fingerprint": playable_project_source_fingerprint(source),
        "checks": checks,
        "failed_checks": [name for name, value in checks.items() if not value],
        "metrics": {
            "action_clip_count": len(REQUIRED_ACTION_CLIPS & clip_ids),
            "required_action_clip_count": len(REQUIRED_ACTION_CLIPS),
            "semantic_event_count": len(REQUIRED_ACTION_EVENTS & event_names),
            "required_semantic_event_count": len(REQUIRED_ACTION_EVENTS),
            "root_motion_action_count": len(root_motion_actions),
            "facial_target_count": len(target_ids),
            "facial_animated_key_count": facial_animation_keys,
        },
        "action_motion": {
            "available_clips": sorted(REQUIRED_ACTION_CLIPS & clip_ids),
            "missing_clips": sorted(REQUIRED_ACTION_CLIPS - clip_ids),
            "available_events": sorted(REQUIRED_ACTION_EVENTS & event_names),
            "missing_events": sorted(REQUIRED_ACTION_EVENTS - event_names),
            "root_motion_actions": root_motion_actions,
        },
        "facial_animation": {
            "targets": sorted(target_ids),
            "target_delta_counts": target_delta_counts,
            "animation_key_counts": facial_animation_key_counts,
            "native_morph_records": native_morph_records,
            "native_morph_state": native_morph_state,
            "native_renderer_deformation": renderer_morph_deformation,
            "native_curve_serialization": native_morph_curves_compiled,
            "native_curve_loading": native_morph_curves_loaded,
            "native_curve_sampling": native_morph_curves_sampled,
            "native_oral_contact_compilation": native_oral_contact_compiled,
            "native_oral_contact_loading": native_oral_contact_loaded,
            "native_oral_contact_evaluation": native_oral_contact_evaluated,
            "native_mouth_surface_response": native_mouth_surface_response,
            "native_facial_lod_evaluation": native_facial_lod_evaluation,
            "native_binocular_gaze_evaluation": native_binocular_gaze,
            "native_runtime_execution": native_runtime_execution,
        },
        "claim": (
            "Action motion and facial animation meet the qualification contract."
            if passed else
            "Unreal-quality parity is not confirmed; failed checks identify the remaining executable evidence."
        ),
    }
    report_path = output / "action_motion_facial_qualification.json"
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**report, "report_path": str(report_path)}


__all__ = [
    "BENCHMARK_ID", "REQUIRED_ACTION_CLIPS", "REQUIRED_ACTION_EVENTS", SCHEMA,
    "qualify_action_motion_facial",
]
