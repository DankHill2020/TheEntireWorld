from __future__ import annotations

"""Executable qualification for common authored game-content workflows."""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time
from typing import Any, Callable, Mapping

from PIL import Image

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.assets.asset_graph_compile_service import AssetGraphCompileService
from tech_connector.game_engine.assets.tc_collision_cook_service import cook_collision_asset, inspect_collision_asset
from tech_connector.game_engine.integration.playable_project_qualification_service import playable_project_source_fingerprint
from tech_connector.game_engine.integration.qualification_artifact_retention_service import prune_stale_qualification_runs
from tech_connector.game_engine.runtime import (
    ProceduralAnimationRuntime, VehicleControlInput, VehicleDynamicsRuntime,
    solve_two_bone_ik,
)
from tech_connector.game_engine.runtime.tc_simulation_service import create_cloth_grid


CONTENT_PRODUCTION_QUALIFICATION_SCHEMA = "tech_connector.content_production_qualification.v1"
DEFAULT_MAX_AGE_SECONDS = 7.0 * 24.0 * 60.0 * 60.0


def qualify_content_production(
    source_root: str | Path, output_root: str | Path, *, maximum_total_seconds: float = 30.0,
) -> dict[str, Any]:
    source = Path(source_root).expanduser().resolve()
    output = Path(output_root).expanduser().resolve()
    run_id = f"run-{time.time_ns()}"
    runs_root = output / "runs"
    prune_stale_qualification_runs(runs_root, keep_run_names=(run_id,))
    workspace = runs_root / run_id / "workspace"
    output.mkdir(parents=True, exist_ok=True)
    api = TCEditorAPI(workspace)
    started = time.perf_counter()
    rows: list[dict[str, Any]] = []

    def qualify(asset: Any, validate: Callable[[str], list[dict[str, Any]]], cook: Callable[[str], Any], *, extra: Mapping[str, bool] | None = None) -> None:
        record = api.database.asset(asset.asset_id)
        assert record is not None
        item_started = time.perf_counter()
        issues = validate(asset.asset_id)
        first = cook(asset.asset_id)
        first_bytes = first.path.read_bytes()
        second_bytes = cook(asset.asset_id).path.read_bytes()
        checks = {
            "validation": not any(str(issue.get("severity") or "").casefold() == "error" for issue in issues),
            "deterministic_cook": first_bytes == second_bytes,
            **dict(extra or {}),
        }
        rows.append({
            "asset_id": asset.asset_id, "type_id": record.asset_type,
            "status": "passed" if all(checks.values()) else "blocked", "checks": checks,
            "cook_sha256": hashlib.sha256(first_bytes).hexdigest(),
            "elapsed_seconds": round(time.perf_counter() - item_started, 6),
        })

    animation_skeleton = api.create_asset("tc.skeleton", "AnimationSkeleton", properties={
        "bones": [{"name": "root", "parent": ""}, {"name": "spine", "parent": "root"}],
    })
    clip = api.create_animation_clip("Run", skeleton_id=animation_skeleton.asset_id, duration_seconds=0.8, sample_rate=30.0)
    blend = api.create_blend_space("Locomotion", samples=[{"clip_asset_id": clip.asset_id, "position": [0.0, 0.0]}])
    mask = api.create_animation_mask("UpperBody", weights={"spine": 1.0, "pelvis": 0.0})
    controller = api.create_animation_controller("HeroController")
    for asset in (clip, blend, mask, controller):
        extra = {"preview_evaluation": bool(api.evaluate_blend_space(asset.asset_id, 0.0))} if asset.asset_id == blend.asset_id else None
        qualify(asset, api.validate_animation_asset, api.cook_animation_asset, extra=extra)
    animation_interchange = api.export_animation_interchange([clip.asset_id, blend.asset_id, mask.asset_id, controller.asset_id])
    animation_roundtrip = api.import_animation_interchange(animation_interchange)

    montage = api.create_animation_production_asset("tc.animation_montage", "AttackMontage", properties={
        "segments": [{"clip_asset_id": clip.asset_id, "start_time": 0.0, "duration_seconds": 0.8,
                      "play_rate": 1.0, "slot": "UpperBody"}],
        "sections": [{"name": "Attack", "start_time": 0.0, "end_time": 0.8}],
    })
    events = api.create_animation_production_asset("tc.animation_event_track", "FootstepEvents", properties={
        "events": [{"name": "Footstep.Left", "time": 0.2}, {"name": "Footstep.Right", "time": 0.6}],
    })
    curves = api.create_animation_production_asset("tc.curve_set", "LocomotionCurves", properties={
        "curves": [{"name": "Stride", "keys": [{"time": 0.0, "value": 0.0}, {"time": 1.0, "value": 1.0}]}],
    })
    trajectory = api.create_animation_production_asset("tc.motion_trajectory", "RunTrajectory", properties={
        "samples": [{"time": 0.0, "position": [0, 0, 0], "facing": [0, 0, 1], "velocity": [0, 0, 4]},
                    {"time": 1.0, "position": [0, 0, 4], "facing": [0, 0, 1], "velocity": [0, 0, 4]}],
    })
    root_motion = api.create_animation_production_asset("tc.root_motion_profile", "RunRootMotion", properties={
        "mode": "extract", "translation_axes": [True, False, True], "rotation_axes": [False, True, False],
    })
    motion_schema = api.create_motion_matching_schema("LocomotionSchema", skeleton_asset_id=animation_skeleton.asset_id, channels=(
        {"id": "trajectory", "type": "trajectory", "weight": 1.0},
        {"id": "velocity", "type": "velocity", "weight": 1.0},
    ))
    motion_database = api.create_animation_production_asset("tc.motion_matching_database", "LocomotionDatabase", properties={
        "schema_asset_id": motion_schema.asset_id, "clip_asset_ids": [clip.asset_id],
        "skeleton_asset_id": animation_skeleton.asset_id,
        "features": ["trajectory", "velocity"],
        "pose_entries": [
            {"clip_asset_id": clip.asset_id, "time_seconds": 0.0, "features": [0.0, 0.0]},
            {"clip_asset_id": clip.asset_id, "time_seconds": 0.4, "features": [1.0, 1.0]},
        ],
        "state_tags": {"locomotion.run": [clip.asset_id]}, "sample_rate": 30.0,
    })
    base_take = api.create_animation_production_asset("tc.animation_take", "BaseTake", properties={
        "skeleton_asset_id": animation_skeleton.asset_id, "frame_range": [0, 30], "sample_rate": 30.0,
        "channels": [{"name": "root.x", "keys": [{"frame": 0, "value": 0.0}, {"frame": 30, "value": 10.0}]}],
    })
    source_take = api.create_animation_production_asset("tc.animation_take", "SourceTake", properties={
        "skeleton_asset_id": animation_skeleton.asset_id, "frame_range": [0, 30], "sample_rate": 30.0,
        "channels": [{"name": "root.x", "keys": [{"frame": 0, "value": 0.0}, {"frame": 30, "value": 14.0}]}],
    })
    additive = api.create_animation_production_asset("tc.additive_animation", "LeanAdditive", properties={
        "source_asset_id": source_take.asset_id, "base_asset_id": base_take.asset_id, "space": "local",
    })
    layer_stack = api.create_animation_production_asset("tc.animation_layer_stack", "LayeredTake", properties={
        "skeleton_asset_id": animation_skeleton.asset_id,
        "layers": [
            {"name": "Base", "asset_id": base_take.asset_id, "mode": "override", "weight": 1.0, "muted": False},
            {"name": "Lean", "asset_id": additive.asset_id, "mode": "additive", "weight": 0.5, "muted": False},
        ],
    })
    pose_asset = api.create_animation_production_asset("tc.pose_asset", "FacialPoses", properties={
        "skeleton_asset_id": animation_skeleton.asset_id,
        "poses": [{"name": "Smile", "bones": {"jaw": {"x": 1.0}}},
                  {"name": "Frown", "bones": {"jaw": {"x": -1.0}}}],
    })
    sync_markers = api.create_animation_production_asset("tc.sync_marker_set", "WalkMarkers", properties={
        "markers": [{"name": "LeftPlant", "time": 0.0}, {"name": "RightPlant", "time": 0.5},
                    {"name": "LeftPlantEnd", "time": 1.0}],
    })
    animation_runtime_checks = {
        montage.asset_id: api.execute_animation_production_asset(montage.asset_id, context={"time_seconds": 0.4})["active_segment"] is not None,
        events.asset_id: len(api.execute_animation_production_asset(events.asset_id, context={"previous_time_seconds": 0.0, "time_seconds": 0.7})["fired_events"]) == 2,
        curves.asset_id: api.execute_animation_production_asset(curves.asset_id, context={"time_seconds": 0.5})["sampled_curves"]["Stride"] == 0.5,
        trajectory.asset_id: api.execute_animation_production_asset(trajectory.asset_id, context={"time_seconds": 0.5})["sample"]["position"] == [0.0, 0.0, 2.0],
        root_motion.asset_id: api.execute_animation_production_asset(root_motion.asset_id, context={"translation": [1, 2, 3], "rotation": [10, 20, 30]})["root_motion"]["translation"] == [1.0, 0.0, 3.0],
        motion_database.asset_id: api.execute_animation_production_asset(motion_database.asset_id, context={"query_features": [0.9, 1.0], "state_tag": "locomotion.run"})["decision"]["pose_index"] == 1,
        base_take.asset_id: api.execute_animation_production_asset(base_take.asset_id, context={"time_seconds": 0.5})["sampled_channels"]["root.x"] == 5.0,
        additive.asset_id: api.execute_animation_production_asset(additive.asset_id, context={"time_seconds": 0.5})["additive_channels"]["root.x"] == 2.0,
        layer_stack.asset_id: api.execute_animation_production_asset(layer_stack.asset_id, context={"time_seconds": 0.5})["sampled_channels"]["root.x"] == 6.0,
        pose_asset.asset_id: api.execute_animation_production_asset(pose_asset.asset_id, context={"pose_weights": {"Smile": 0.75, "Frown": 0.25}})["blended_pose"]["jaw"]["x"] == 0.5,
        sync_markers.asset_id: api.execute_animation_production_asset(sync_markers.asset_id, context={"time_seconds": 0.25})["phase"] == 0.5,
    }
    for asset in (
        montage, events, curves, trajectory, root_motion, motion_database,
        base_take, additive, layer_stack, pose_asset, sync_markers,
    ):
        qualify(asset, api.validate_animation_production_asset, api.cook_animation_production_asset,
                extra={"runtime_execution": animation_runtime_checks[asset.asset_id]})
    qualify(motion_schema, api.validate_animation_production_asset, api.cook_animation_production_asset,
            extra={"runtime_database_dependency": any(
                dependency_id == motion_schema.asset_id
                for dependency_id, _kind in api.database.dependency_edges(motion_database.asset_id)
            )})

    lens_calibration = api.create_animation_production_asset("tc.lens_calibration", "QualificationLensCalibration", properties={
        "model": "brown_conrady", "samples": [
            {"focal_length": 35, "distortion": {"k1": 0.1}, "nodal_offset": [0, 0, 0]},
            {"focal_length": 50, "distortion": {"k1": 0.05}, "nodal_offset": [0, 0, 0.1]},
        ],
    })
    cinematic_camera = api.create_animation_production_asset("tc.cinematic_camera", "QualificationCinematicCamera", properties={
        "focal_length": 50, "sensor_size": [36, 24], "aperture": 2.8, "focus_distance": 1000,
        "lens_calibration_asset_id": lens_calibration.asset_id,
    })
    camera_animation = api.create_animation_production_asset("tc.camera_animation", "QualificationCameraAnimation", properties={
        "camera_asset_id": cinematic_camera.asset_id, "frame_range": [0, 30], "sample_rate": 30,
        "channels": [{"name": "focal_length", "keys": [{"frame": 0, "value": 35}, {"frame": 30, "value": 50}]}],
    })
    shot_sequence = api.create_animation_production_asset("tc.shot_sequence", "QualificationShotSequence", properties={
        "display_rate": 24, "shots": [{"name": "Opening", "start_frame": 0, "end_frame": 48, "camera_asset_id": cinematic_camera.asset_id}],
    })
    render_queue = api.create_animation_production_asset("tc.render_queue_preset", "QualificationRenderQueue", properties={
        "resolution": [1920, 1080], "format": "exr", "output_directory": "Renders/{sequence}/{shot}",
        "temporal_samples": 2, "spatial_samples": 2, "include_audio": True,
    })
    cinematic_checks = {
        lens_calibration.asset_id: api.execute_animation_production_asset(lens_calibration.asset_id, context={"focal_length": 42.5})["sample"]["distortion"]["k1"] == 0.07500000000000001,
        cinematic_camera.asset_id: round(api.execute_animation_production_asset(cinematic_camera.asset_id)["horizontal_fov_degrees"], 3) == 39.598,
        camera_animation.asset_id: api.execute_animation_production_asset(camera_animation.asset_id, context={"frame": 15})["sampled_channels"]["focal_length"] == 42.5,
        shot_sequence.asset_id: api.execute_animation_production_asset(shot_sequence.asset_id, context={"frame": 24})["active_shot"]["name"] == "Opening",
        render_queue.asset_id: api.execute_animation_production_asset(render_queue.asset_id, context={"frame_range": [0, 47], "tokens": {"sequence": "Seq", "shot": "A"}, "renderer_started": False})["frame_count"] == 48,
    }
    for cinematic_asset in (lens_calibration, cinematic_camera, camera_animation, shot_sequence, render_queue):
        qualify(cinematic_asset, api.validate_animation_production_asset, api.cook_animation_production_asset,
                extra={"runtime_execution": cinematic_checks[cinematic_asset.asset_id]})

    cue = api.create_sound_cue("PlayerCue")
    mixer = api.create_audio_mixer("MainMixer")
    attenuation = api.create_audio_attenuation("WorldAttenuation")
    reverb = api.create_audio_reverb("RoomReverb", preset="room")
    for asset in (cue, mixer, attenuation, reverb):
        qualify(asset, api.validate_audio_asset, api.cook_audio_asset)
    unreal_audio = api.convert_unreal_audio({"engine_version": "qualification", "sound_cues": []})
    unity_audio = api.convert_unity_audio({"unity_version": "qualification", "audio_mixers": []})

    fields = [
        {"name": "id", "type": "string", "required": True, "default": ""},
        {"name": "power", "type": "int", "required": True, "default": 0},
    ]
    settings = api.create_project_settings("ProjectSettings")
    schema = api.create_data_schema("ItemSchema", fields=fields)
    struct = api.create_struct("ItemStruct", fields=fields)
    enum = api.create_enum("ItemRarity", entries=("Common", "Rare", "Legendary"))
    data = api.create_typed_data_asset("Sword", schema_asset_id=schema.asset_id, values={"id": "sword", "power": 10})
    table = api.create_data_table("Items", row_schema_id=schema.asset_id, rows=[{"id": "sword", "power": 10}])
    archetype = api.create_component_archetype("Pickup")
    character = api.create_character_definition("Hero")
    for asset in (settings, schema, struct, enum, data, table, archetype, character):
        qualify(asset, api.validate_gameplay_foundation_asset, api.cook_gameplay_foundation_asset)
    gameplay_class = api.create_gameplay_class("PickupActor", components=[{"id": "root", "name": "Root", "type": "transform", "parent_id": "", "properties": {}}])
    qualify(gameplay_class, api.validate_gameplay_class, api.compile_gameplay_class,
            extra={"debug_runtime": bool(api.debug_gameplay_class(gameplay_class.asset_id))})
    unreal_data = api.convert_unreal_data_assets({"engine_version": "qualification", "data_assets": [{"name": "UEItem", "object_path": "/Game/UEItem", "values": {"power": 7}}]})
    unity_data = api.convert_unity_scriptable_objects({"unity_version": "qualification", "scriptable_objects": [{"name": "UnityItem", "guid": "unity-item", "fields": {"power": 8}}]})

    material = api.create_material("HeroMaterial", preset="default_lit")
    instance = api.create_material_instance("HeroMaterialBlue", material.asset_id, overrides={"base_color": "#4080ff"})
    for asset in (material, instance):
        qualify(asset, api.validate_material, api.cook_material, extra={"resolved": bool(api.resolve_material(asset.asset_id))})
    shader = api.create_shader_graph("SurfaceShader", graph={
        "nodes": [{"id": "color", "title": "Uniform Parameter", "opcode": "parameter"},
                  {"id": "out", "title": "Shader Output", "opcode": "shader_output"}],
        "connections": [{"source": "color", "target": "out"}],
    })
    shader_first = api.compile_shader_graph(shader.asset_id, target="windows")
    shader_second = api.compile_shader_graph(shader.asset_id, target="windows")
    shader_checks = {"validation": not api.validate_shader_graph(shader.asset_id), "compile": bool(shader_first.get("succeeded")),
                     "deterministic_compile": json.dumps(shader_first, sort_keys=True, default=str) == json.dumps(shader_second, sort_keys=True, default=str)}
    rows.append({"asset_id": shader.asset_id, "type_id": "tc.shader_graph", "status": "passed" if all(shader_checks.values()) else "blocked", "checks": shader_checks})

    sequence = api.create_level_sequence("GameplayIntro", duration_frames=150, fps=30)
    binding = api.add_sequence_binding(sequence.asset_id, "Hero", object_id="level.hero")
    track = api.add_sequence_track(sequence.asset_id, "translation", "Hero Translation", binding_id=binding["id"])
    section = api.add_sequence_section(sequence.asset_id, track["id"], "Move", 0, 60)
    api.add_sequence_key(sequence.asset_id, track["id"], section["id"], "translation.x", 0, 0.0)
    api.add_sequence_key(sequence.asset_id, track["id"], section["id"], "translation.x", 30, 10.0)
    qualify(sequence, lambda asset_id: [], api.cook_level_sequence, extra={
        "timeline_evaluation": api.evaluate_level_sequence(sequence.asset_id, 15)["active_sections"][0]["evaluated_channels"]["translation.x"] == 5.0,
        "unreal_export": bool(api.sequence_to_unreal(api.get_level_sequence(sequence.asset_id))),
        "unity_export": bool(api.sequence_to_unity(api.get_level_sequence(sequence.asset_id))),
    })

    # Character simulation and optimization assets use direct editors rather
    # than generic node graphs.  Exercise their authored dependencies and
    # deterministic runtime products as one dependency-connected character.
    bones = [
        {"name": "pelvis", "parent": ""}, {"name": "spine", "parent": "pelvis"},
        {"name": "head", "parent": "spine"},
        {"name": "upperarm_l", "parent": "spine"}, {"name": "lowerarm_l", "parent": "upperarm_l"},
        {"name": "hand_l", "parent": "lowerarm_l"},
        {"name": "upperarm_r", "parent": "spine"}, {"name": "lowerarm_r", "parent": "upperarm_r"},
        {"name": "hand_r", "parent": "lowerarm_r"},
        {"name": "thigh_l", "parent": "pelvis"}, {"name": "calf_l", "parent": "thigh_l"},
        {"name": "foot_l", "parent": "calf_l"},
        {"name": "thigh_r", "parent": "pelvis"}, {"name": "calf_r", "parent": "thigh_r"},
        {"name": "foot_r", "parent": "calf_r"},
    ]
    source_skeleton = api.create_asset("tc.skeleton", "SourceSkeleton", properties={"bones": bones})
    target_skeleton = api.create_asset("tc.skeleton", "TargetSkeleton", properties={"bones": bones})
    source_ik = api.create_ik_rig("SourceIK", skeleton_id=source_skeleton.asset_id, bones=bones, retarget_root="pelvis")
    target_ik = api.create_ik_rig("TargetIK", skeleton_id=target_skeleton.asset_id, bones=bones, retarget_root="pelvis")
    retargeter = api.create_ik_retargeter("SourceToTarget", source_ik_rig_id=source_ik.asset_id, target_ik_rig_id=target_ik.asset_id)
    qualify(retargeter, api.validate_rig_asset, api.cook_rig_asset,
            extra={"automatic_mapping": bool(api.auto_map_ik_retargeter(retargeter.asset_id))})

    _qualify_portable_rigs(api, qualify)
    _qualify_rendering_assets(api, qualify)
    _qualify_simulation_assets(api, qualify)
    _qualify_physics_products(api, qualify)
    _qualify_canonical_geometry(api, qualify)
    _qualify_imported_runtime_assets(api, qualify, workspace)
    _qualify_source_dependencies(api, qualify, workspace)
    _qualify_pipeline_assets(api, qualify)
    _qualify_audio_assets(api, qualify)
    _qualify_media_assets(api, qualify)
    _qualify_character_simulation(api, qualify, target_skeleton, bones)
    _qualify_runtime_graphs(api, qualify, workspace)
    _qualify_gameplay_systems(api, qualify)
    _qualify_ui_and_image_assets(api, qualify, source, rows)

    interchange_checks = {
        "animation_roundtrip": bool(animation_roundtrip.get("succeeded")) and len(animation_roundtrip.get("asset_ids") or ()) == 4,
        "unreal_audio": bool(unreal_audio.get("succeeded")), "unity_audio": bool(unity_audio.get("succeeded")),
        "unreal_data": len(unreal_data.get("asset_ids") or ()) == 2, "unity_data": len(unity_data.get("asset_ids") or ()) == 2,
    }
    elapsed = time.perf_counter() - started
    qualified = sorted({row["type_id"] for row in rows})
    passed = all(row["status"] == "passed" for row in rows) and all(interchange_checks.values()) and elapsed <= float(maximum_total_seconds)
    receipt = {
        "schema": CONTENT_PRODUCTION_QUALIFICATION_SCHEMA, "status": "passed" if passed else "blocked",
        "verified_at": datetime.now(timezone.utc).isoformat(), "run_id": run_id,
        "source_fingerprint": playable_project_source_fingerprint(source),
        "maximum_total_seconds": float(maximum_total_seconds), "elapsed_seconds": round(elapsed, 6),
        "assets": rows, "interchange_checks": interchange_checks,
        "qualified_asset_types": qualified if passed else [],
    }
    report = output / "content_production_qualification.json"
    temporary = report.with_suffix(".tmp")
    temporary.write_text(json.dumps(receipt, indent=2, sort_keys=True, default=str), encoding="utf-8")
    temporary.replace(report)
    return receipt | {"report": str(report)}


def _qualify_portable_rigs(api: TCEditorAPI, qualify: Callable[..., None]) -> None:
    # Portable rig content must execute outside its authoring DCC.  Cover
    # controls, constraints, deformation, correctives, FACS, body controls,
    # poses, and calibration with concrete runtime state changes.
    rig_definition = api.create_first_class_rig_asset("tc.rig_definition", "QualificationRig", properties={
        "match_mode": "custom",
        "joints": [{"name": "root", "parent": ""}, {"name": "hand_l", "parent": "root"}],
        "controls": [{"name": "hand_open", "minimum": 0.0, "maximum": 1.0, "default": 0.0}],
    })
    rig_mapping = api.create_first_class_rig_asset("tc.rig_mapping", "QualificationMapping", properties={
        "match_mode": "custom", "roles": {"Root": "root", "LeftHand": "hand_l"}, "confidence": 1.0,
    })
    rig_module = api.create_first_class_rig_asset("tc.rig_module", "QualificationModule", properties={
        "module_type": "hand", "nodes": [{"name": "finger_solver"}],
        "inputs": [{"name": "curl"}], "outputs": [{"name": "finger_curl", "scale": 2.0}],
        "settings": {"operation": "sum"},
    })
    control_shapes = api.create_first_class_rig_asset("tc.control_shape_library", "QualificationControls", properties={
        "shapes": [{"name": "Circle", "degree": 3, "cvs": [[1, 0, 0], [0, 1, 0], [-1, 0, 0]]}],
    })
    constraints = api.create_first_class_rig_asset("tc.constraint_graph", "QualificationConstraints", properties={
        "constraints": [{"name": "HandToProp", "type": "parent", "source": "hand", "target": "prop", "weight": 1.0}],
    })
    smile_target = {
        "target_id": "smile", "name": "Smile",
        "frames": [{"weight": 1.0, "deltas": {"0": [0.0, 0.2, 0.0]}}],
    }
    deformer_graph = api.create_first_class_rig_asset("tc.deformer_graph", "QualificationDeformers", properties={
        "deformers": [{"name": "FaceBlend", "type": "blend_shape", "enabled": True,
                       "settings": {"targets": [smile_target]}}],
    })
    elbow_corrective = {
        "name": "ElbowFix", "corrective_id": "elbow_fix", "target_id": "elbow_shape",
        "center": {"elbow_bend": 1.0}, "radius": 0.5, "gain": 1.0,
    }
    corrective_shapes = api.create_first_class_rig_asset("tc.corrective_shape_set", "QualificationCorrectives", properties={
        "shapes": [{"name": "ElbowShape", "deltas": {"0": [0.0, 0.1, 0.0]}}],
        "drivers": [elbow_corrective],
    })
    blend_shapes = api.create_first_class_rig_asset("tc.blend_shape_rig", "QualificationBlendShapes", properties={
        "vertex_count": 2, "channels": [smile_target],
    })
    pose_space = api.create_first_class_rig_asset("tc.pose_space_deformer", "QualificationPoseSpace", properties={
        "deformers": [{"name": "ElbowPSD", "correctives": [elbow_corrective]}],
    })
    facial_rig = api.create_first_class_rig_asset("tc.facial_rig", "QualificationFace", properties={
        "controls": [{
            "name": "Smile Left", "control_id": "smile_l", "label": "Smile Left",
            "action_unit": "AU12", "region": "mouth", "side": "left",
            "minimum": 0.0, "maximum": 1.0,
            "outputs": [{"target": "mouthSmileLeft", "scale": 1.0, "combine": "add"}],
        }],
        "solver": {"type": "facs"},
    })
    body_rig = api.create_first_class_rig_asset("tc.body_rig", "QualificationBody", properties={
        "controls": [{"name": "arm_ik_fk", "minimum": 0.0, "maximum": 1.0, "default": 0.0}],
        "modules": [{"name": "left_arm"}],
    })
    pose_library = api.create_first_class_rig_asset("tc.pose_library", "QualificationPoses", properties={
        "poses": [{"name": "Hero", "controls": {"chest": 10.0, "arm": 20.0}}],
    })
    calibration = api.create_first_class_rig_asset("tc.rig_calibration_profile", "QualificationCalibration", properties={
        "measurements": {"height": 1.8}, "neutral_pose": {"root": [0, 0, 0]},
        "axis_conventions": {"up": "Y"},
    })
    rig_tests = api.create_first_class_rig_asset("tc.rig_test_pose_set", "QualificationRigTests", properties={
        "tests": [{"name": "Neutral", "expected": {"root_y": 0.0, "arm": 45.0}, "tolerance": 0.01}],
    })
    muscle_rig = api.create_first_class_rig_asset("tc.muscle_rig", "QualificationMuscles", properties={
        "muscles": [{"name": "biceps_l", "activation_driver": "elbow_l", "bulge": 1.5}],
        "tissue_layers": [{"name": "skin", "stiffness": 0.8}],
    })
    retarget_profile = api.create_first_class_rig_asset("tc.retarget_profile", "QualificationRetarget", properties={
        "chain_mapping": [{"source": "arm_l", "target": "upperarm_l", "translation_mode": "scaled", "weight": 1.0}],
        "target_pose": {"upperarm_l": {"translation": [0, 0, 0], "rotation": [0, 0, 0]}},
        "root_settings": {"scale": 2.0},
    })
    deformed = api.execute_rig_asset(deformer_graph.asset_id, context={
        "positions": [[0, 0, 0], [1, 0, 0]], "weights": {"smile": 1.0},
    })
    rig_runtime_checks = {
        rig_definition.asset_id: api.execute_rig_asset(rig_definition.asset_id, context={
            "control_values": {"hand_open": 2.0},
        })["control_values"]["hand_open"] == 1.0,
        rig_mapping.asset_id: api.execute_rig_asset(rig_mapping.asset_id, context={
            "scene_nodes": ["root", "hand_l"],
        })["missing_roles"] == [],
        rig_module.asset_id: api.execute_rig_asset(rig_module.asset_id, context={
            "inputs": {"curl": 0.25, "offset": 0.25},
        })["outputs"]["finger_curl"] == 1.0,
        control_shapes.asset_id: api.execute_rig_asset(control_shapes.asset_id, context={"shape_name": "Circle"})["selected_shape"]["name"] == "Circle",
        constraints.asset_id: api.execute_rig_asset(constraints.asset_id, context={"transforms": {
            "hand": {"translation": [2, 1, 0]}, "prop": {"translation": [0, 0, 0]},
        }})["transforms"]["prop"]["translation"] == [2.0, 1.0, 0.0],
        deformer_graph.asset_id: (
            deformed.get("status") == "succeeded" and not deformed.get("skipped_deformers")
            and deformed.get("executed_deformers") == ["FaceBlend"]
            and list(map(tuple, deformed["positions"])) == [(0., .2, 0.), (1., 0., 0.)]
        ),
        corrective_shapes.asset_id: api.execute_rig_asset(corrective_shapes.asset_id, context={
            "pose_values": {"elbow_bend": 1.0},
        })["weights"]["elbow_shape"] == 1.0,
        blend_shapes.asset_id: api.execute_rig_asset(blend_shapes.asset_id, context={
            "positions": [[0, 0, 0], [1, 0, 0]], "weights": {"smile": 0.5},
        })["positions"][0][1] == 0.1,
        pose_space.asset_id: api.execute_rig_asset(pose_space.asset_id, context={
            "pose_values": {"elbow_bend": 1.0},
        })["weights"]["elbow_shape"] == 1.0,
        facial_rig.asset_id: api.execute_rig_asset(facial_rig.asset_id, context={
            "control_values": {"smile_l": 0.75},
        })["output"]["shape_weights"]["mouthSmileLeft"] == 0.75,
        body_rig.asset_id: api.execute_rig_asset(body_rig.asset_id, context={
            "control_values": {"arm_ik_fk": 2.0},
        })["controls"]["arm_ik_fk"] == 1.0,
        pose_library.asset_id: api.execute_rig_asset(pose_library.asset_id, context={
            "pose_name": "Hero", "weight": 0.5,
        })["controls"] == {"chest": 5.0, "arm": 10.0},
        calibration.asset_id: api.execute_rig_asset(calibration.asset_id, context={
            "scale": 2.0,
        })["measurements"]["height"] == 3.6,
        rig_tests.asset_id: api.execute_rig_asset(rig_tests.asset_id, context={
            "pose_values": {"root_y": 0.0, "arm": 45.005},
        })["passed"] is True,
        muscle_rig.asset_id: api.execute_rig_asset(muscle_rig.asset_id, context={
            "driver_values": {"elbow_l": 0.5},
        })["muscles"]["biceps_l"]["bulge"] == 0.75,
        retarget_profile.asset_id: api.execute_rig_asset(retarget_profile.asset_id, context={
            "source_pose": {"arm_l": {"translation": [1, 2, 3], "rotation": [10, 20, 30]}},
        })["target_pose"]["upperarm_l"]["translation"] == [2.0, 4.0, 6.0],
    }
    for rig_asset in (
        rig_definition, rig_mapping, rig_module,
        control_shapes, constraints, deformer_graph, corrective_shapes, blend_shapes,
        pose_space, facial_rig, body_rig, pose_library, calibration,
        rig_tests, muscle_rig, retarget_profile,
    ):
        qualify(rig_asset, api.validate_rig_asset, api.cook_rig_asset,
                extra={"runtime_execution": rig_runtime_checks[rig_asset.asset_id]})


def _qualify_rendering_assets(api: TCEditorAPI, qualify: Callable[..., None]) -> None:
    # Rendering products must do more than preserve property sheets: qualify
    # their portable graph, sampling, layout, lighting, pipeline, and bake
    # semantics through the same public API available to prompts and tools.
    render_source = api.create_asset("tc.data", "QualificationRenderSource")
    render_graph = {"nodes": [
        {"id": "value", "type": "input", "name": "value", "default": 1.0},
        {"id": "scaled", "type": "multiply", "a": "$value", "b": 0.5},
        {"id": "output", "type": "output", "name": "result", "value": "$scaled"},
    ], "connections": []}
    material_function = api.create_rendering_asset("tc.material_function", "QualificationMaterialFunction", properties={"graph": render_graph})
    shader_function = api.create_rendering_asset("tc.shader_function", "QualificationShaderFunction", properties={"graph": render_graph})
    parameter_collection = api.create_rendering_asset("tc.material_parameter_collection", "QualificationParameters", properties={"parameters": [{"name": "weather", "type": "scalar", "default": 0.25}]})
    texture_2d = api.create_rendering_asset("tc.texture_2d", "QualificationTexture", properties={"source_asset_id": render_source.asset_id, "dimensions": [2, 2]})
    texture_cube = api.create_rendering_asset("tc.texture_cube", "QualificationCube", properties={"source_asset_id": texture_2d.asset_id, "resolution": 64})
    texture_array = api.create_rendering_asset("tc.texture_array", "QualificationArray", properties={"layers": [texture_2d.asset_id], "dimensions": [2, 2]})
    volume_texture = api.create_rendering_asset("tc.volume_texture", "QualificationVolume", properties={"source_asset_id": render_source.asset_id, "dimensions": [2, 2, 2]})
    virtual_texture = api.create_rendering_asset("tc.virtual_texture", "QualificationVirtual", properties={"source_asset_id": texture_2d.asset_id, "tile_size": 64})
    render_target = api.create_rendering_asset("tc.render_target", "QualificationTarget", properties={"dimensions": [320, 180], "samples": 2})
    texture_atlas = api.create_rendering_asset("tc.texture_atlas", "QualificationAtlas", properties={"entries": [{"name": "source", "asset_id": texture_2d.asset_id, "dimensions": [32, 16]}], "maximum_size": 64})
    channel_pack = api.create_rendering_asset("tc.channel_pack", "QualificationChannels", properties={"channels": {"r": texture_2d.asset_id, "g": texture_2d.asset_id, "b": texture_2d.asset_id, "a": 1.0}})
    color_lut = api.create_rendering_asset("tc.color_lut", "QualificationLUT", properties={"size": 16})
    environment_hdri = api.create_rendering_asset("tc.environment_hdri", "QualificationEnvironment", properties={"source_asset_id": render_source.asset_id, "rotation": 90.0, "exposure": 1.0})
    light_profile = api.create_rendering_asset("tc.light_profile", "QualificationLight", properties={"source_asset_id": render_source.asset_id, "samples": [1.0, 3.0], "brightness_scale": 2.0})
    decal_material = api.create_rendering_asset("tc.decal_material", "QualificationDecal", properties={"graph": render_graph})
    post_process_material = api.create_rendering_asset("tc.post_process_material", "QualificationPost", properties={"graph": render_graph})
    light_function = api.create_rendering_asset("tc.light_function", "QualificationLightFunction", properties={"graph": render_graph})
    render_pipeline = api.create_rendering_asset("tc.render_pipeline_profile", "QualificationPipeline", properties={"passes": [{"name": "depth", "enabled": True}, {"name": "main", "enabled": True}]})
    color_management = api.create_rendering_asset("tc.color_management_profile", "QualificationColor", properties={"display": "sRGB"})
    shader_library = api.create_rendering_asset("tc.shader_library", "QualificationShaderLibrary", properties={"root_asset_ids": [material_function.asset_id, shader_function.asset_id], "platforms": ["windows"], "quality_levels": ["high", "low"]})
    bake_set = api.create_rendering_asset("tc.bake_set", "QualificationBake", properties={"material_asset_ids": [material_function.asset_id], "resolution": [128, 64], "samples": 4, "outputs": [{"name": "base_color", "format": "rgba8"}, {"name": "normal", "format": "rgba8"}]})
    rendering_assets = (
        material_function, shader_function, parameter_collection, texture_2d,
        texture_cube, texture_array, volume_texture, virtual_texture, render_target,
        texture_atlas, channel_pack, color_lut, environment_hdri, light_profile,
        decal_material, post_process_material, light_function, render_pipeline,
        color_management, shader_library, bake_set,
    )
    rendering_contexts = {
        material_function.asset_id: {"inputs": {"value": 0.8}}, shader_function.asset_id: {"inputs": {"value": 0.8}},
        parameter_collection.asset_id: {"overrides": {"weather": 0.75}}, texture_2d.asset_id: {"uv": [1, 1], "pixels": [1, 2, 3, 4]},
        texture_cube.asset_id: {"direction": [-1, 0, 0]}, texture_array.asset_id: {"layer": 0},
        volume_texture.asset_id: {"uvw": [1, 1, 1], "voxels": list(range(8))}, virtual_texture.asset_id: {"source_dimensions": [256, 128], "uv": [0.75, 0.25]},
        channel_pack.asset_id: {"samples": {texture_2d.asset_id: 0.5}}, color_lut.asset_id: {"color": [0.25, 0.5, 0.75]},
        environment_hdri.asset_id: {"direction": [0, 0, 1]}, light_profile.asset_id: {"angle_degrees": 90},
        decal_material.asset_id: {"inputs": {"value": 0.8}}, post_process_material.asset_id: {"inputs": {"value": 0.8}}, light_function.asset_id: {"inputs": {"value": 0.8}},
        color_management.asset_id: {"color": [0.0, 0.18, 1.0]},
    }
    for rendering_asset in rendering_assets:
        execution = api.execute_rendering_asset(rendering_asset.asset_id, context=rendering_contexts.get(rendering_asset.asset_id))
        qualify(rendering_asset, api.validate_rendering_asset, api.cook_rendering_asset,
                extra={"runtime_execution": execution.get("status") == "succeeded" and execution.get("type_id") == api.database.asset(rendering_asset.asset_id).asset_type})


def _qualify_simulation_assets(api: TCEditorAPI, qualify: Callable[..., None]) -> None:
    simulation_source = api.create_asset("tc.data", "QualificationSimulationSource")
    fx_graph = {"nodes": [{"id": "x", "type": "input", "name": "x", "default": 1.0}, {"id": "out", "type": "output", "value": "$x"}], "connections": []}
    fx_module = api.create_simulation_asset("tc.fx_module", "QualificationFXModule", properties={"graph": fx_graph})
    emitter = api.create_simulation_asset("tc.emitter", "QualificationEmitter", properties={"modules": [{"module_asset_id": fx_module.asset_id}], "renderers": [{"type": "sprite"}], "capacity": 100})
    simulation_assets = [
        api.create_simulation_asset("tc.particle_system", "QualificationParticles", properties={"emitter_asset_ids": [emitter.asset_id]}), emitter, fx_module,
        api.create_simulation_asset("tc.fx_parameter_collection", "QualificationFXParameters", properties={"parameters": [{"name": "wind", "default": 1.0}]}),
        api.create_simulation_asset("tc.simulation_cache", "QualificationCache", properties={"frame_range": [0, 30], "channels": ["position"]}),
        api.create_simulation_asset("tc.cloth_cache", "QualificationClothCache", properties={"cloth_asset_id": simulation_source.asset_id, "frame_range": [0, 30]}),
        api.create_simulation_asset("tc.groom_cache", "QualificationGroomCache", properties={"groom_asset_id": simulation_source.asset_id, "frame_range": [0, 30]}),
        api.create_simulation_asset("tc.rigid_body_simulation", "QualificationRigid", properties={"body_asset_ids": [simulation_source.asset_id], "solver": {"gravity": [0, -9.81, 0]}}),
        api.create_simulation_asset("tc.soft_body_simulation", "QualificationSoft", properties={
            "mesh_asset_id": simulation_source.asset_id, "solver": {"gravity": [0., 0., 0.]},
            "constraints": [{"type": "pin", "vertex": 0},
                            {"type": "distance", "first": 0, "second": 1, "rest_length": .5}],
        }),
        api.create_simulation_asset("tc.rope_cable", "QualificationRope", properties={"points": [[0, 0, 0], [1, 0, 0], [2, 0, 0]]}),
        api.create_simulation_asset("tc.fluid_simulation", "QualificationFluid", properties={"domain": {"resolution": [8, 8, 8]}, "sources": [{"rate": 2.0}]}),
        api.create_simulation_asset("tc.pyro_simulation", "QualificationPyro", properties={"domain": {"resolution": [8, 8, 8]}, "sources": [{"density": 1.0, "temperature": 800.0}]}),
        api.create_simulation_asset("tc.ocean_simulation", "QualificationOcean", properties={"spectrum": {"amplitude": 1.0, "wavelength": 10.0}}),
        api.create_simulation_asset("tc.destruction_fracture", "QualificationFracture", properties={"source_mesh_asset_id": simulation_source.asset_id, "pieces": [{"id": "piece", "damage_threshold": 1.0}]}),
        api.create_simulation_asset("tc.crowd_simulation", "QualificationCrowd", properties={"agent_asset_ids": [simulation_source.asset_id]}),
        api.create_simulation_asset("tc.force_field", "QualificationForce", properties={"field_type": "directional", "parameters": {"strength": 2.0, "direction": [1, 0, 0]}}),
        api.create_simulation_asset("tc.vector_field", "QualificationVector", properties={"dimensions": [1, 1, 1], "vectors": [[0, 1, 0]]}),
        api.create_simulation_asset("tc.flipbook", "QualificationFlipbook", properties={"texture_asset_id": simulation_source.asset_id, "frame_grid": [4, 4], "frame_rate": 8.0}),
        api.create_simulation_asset("tc.vertex_animation_texture", "QualificationVAT", properties={"mesh_asset_id": simulation_source.asset_id, "position_texture_asset_id": simulation_source.asset_id, "frame_range": [0, 30]}),
        api.create_simulation_asset("tc.procedural_simulation_graph", "QualificationSimulationGraph", properties={"graph": fx_graph, "outputs": [{"name": "result"}]}),
    ]
    simulation_contexts = {
        emitter.asset_id: {"delta_time": 0.5, "spawn_rate": 10.0}, fx_module.asset_id: {"parameters": {"x": 2.0}},
    }
    for simulation_asset in simulation_assets:
        type_id = api.database.asset(simulation_asset.asset_id).asset_type
        context = simulation_contexts.get(simulation_asset.asset_id, {})
        if type_id.endswith("_cache") or type_id == "tc.vertex_animation_texture": context = {"time": 0.5}
        elif type_id == "tc.rigid_body_simulation": context = {"delta_time": 0.1}
        elif type_id == "tc.soft_body_simulation": context = {"positions": [[0, 1, 0], [2, 1, 0]]}
        elif type_id == "tc.crowd_simulation": context = {"agents": [{"position": [0, 0, 0], "goal": [1, 0, 0]}]}
        elif type_id == "tc.destruction_fracture": context = {"damage": 2.0}
        elif type_id == "tc.flipbook": context = {"time": 0.5}
        execution = api.execute_simulation_asset(simulation_asset.asset_id, context=context)
        verified = execution.get("status") == "succeeded" and execution.get("type_id") == type_id
        if type_id == "tc.soft_body_simulation":
            verified = (verified and execution.get("applied_constraints") == 2
                        and execution.get("positions") == [[0., 1., 0.], [.5, 1., 0.]])
        qualify(simulation_asset, api.validate_simulation_asset, api.cook_simulation_asset,
                extra={"runtime_execution": verified})


def _qualify_physics_products(api: TCEditorAPI, qualify: Callable[..., None]) -> None:
    physics_source = api.create_asset("tc.data", "QualificationPhysicsSource")
    collision_product = api.create_physics_product("tc.collision_profile", "QualificationCollisionProfile", properties={"default_response": "block", "channel_responses": {"Camera": "ignore"}})
    tire_product = api.create_physics_product("tc.vehicle_tire", "QualificationTire", properties={"radius": 35, "width": 20, "friction_curve": [[0, 1], [1, 0.5]]})
    fracture_product = api.create_physics_product("tc.fracture_collection", "QualificationFractureCollection", properties={"source_mesh_asset_id": physics_source.asset_id, "pieces": [{"id": "piece", "strain_threshold": 2}]})
    physics_products = [
        collision_product,
        api.create_physics_product("tc.collision_channel_set", "QualificationChannels", properties={"channels": [{"name": "Player"}]}),
        api.create_physics_product("tc.physical_material_mask", "QualificationMaterialMask", properties={"texture_asset_id": physics_source.asset_id, "materials": [{"index": 1, "material": "Mud"}]}),
        api.create_physics_product("tc.joint_profile", "QualificationJoint", properties={"joint_type": "hinge", "drive": {"strength": 10, "force_limit": 100}}),
        api.create_physics_product("tc.destructible_asset", "QualificationDestructible", properties={"source_mesh_asset_id": physics_source.asset_id, "fracture_collection_asset_id": fracture_product.asset_id, "damage": {"threshold": 5}}),
        fracture_product,
        api.create_physics_product("tc.physics_field", "QualificationPhysicsField", properties={"field_type": "force", "shape": {"origin": [0, 0, 0], "radius": 10}, "parameters": {"magnitude": 2, "direction": [1, 0, 0]}}),
        tire_product,
        api.create_physics_product("tc.vehicle_drive_profile", "QualificationDrive", properties={"tire_asset_ids": [tire_product.asset_id], "engine": {"torque": 400}, "transmission": {"ratios": [3], "final_drive": 4}}),
        api.create_physics_product("tc.buoyancy_profile", "QualificationBuoyancy", properties={"density": 1, "pontoons": [{"position": [0, 0, 0], "radius": 1, "coefficient": 2}]}),
    ]
    physics_contexts = {
        "tc.collision_profile": {"channel": "Camera"}, "tc.collision_channel_set": {"channel": "Player"},
        "tc.physical_material_mask": {"mask_index": 1}, "tc.joint_profile": {"target": 2},
        "tc.destructible_asset": {"damage": 6}, "tc.fracture_collection": {"strain": 3},
        "tc.physics_field": {"point": [5, 0, 0]}, "tc.vehicle_tire": {"slip": 0.5},
        "tc.vehicle_drive_profile": {"throttle": 1}, "tc.buoyancy_profile": {"water_height": 1},
    }
    for physics_product in physics_products:
        type_id = api.database.asset(physics_product.asset_id).asset_type
        execution = api.execute_physics_product(physics_product.asset_id, context=physics_contexts[type_id])
        qualify(physics_product, api.validate_physics_product, api.cook_physics_product,
                extra={"runtime_execution": execution.get("status") == "succeeded" and execution.get("type_id") == type_id})


def _qualify_canonical_geometry(api: TCEditorAPI, qualify: Callable[..., None]) -> None:
    canonical_mesh = api.create_canonical_geometry("tc.editable_mesh", "QualificationEditableMesh", properties={"topology": {"vertices": [[0, 0, 0], [1, 0, 0], [0, 1, 0]], "faces": [[0, 1, 2]]}})
    canonical_geometry_assets = [canonical_mesh,
        api.create_canonical_geometry("tc.curve", "QualificationCurve", properties={"degree": 1, "control_points": [[0, 0, 0], [2, 0, 0]]}),
        api.create_canonical_geometry("tc.nurbs_surface", "QualificationSurface", properties={"u_degree": 1, "v_degree": 1, "u_count": 2, "v_count": 2, "control_points": [[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0]]}),
        api.create_canonical_geometry("tc.morph_target_set", "QualificationMorphs", properties={"base_mesh_asset_id": canonical_mesh.asset_id, "targets": [{"name": "Up", "deltas": [{"index": 0, "position": [0, 1, 0]}]}]}),
        api.create_canonical_geometry("tc.vertex_attribute_set", "QualificationAttributes", properties={"mesh_asset_id": canonical_mesh.asset_id, "attributes": [{"name": "weight", "domain": "point", "values": [0.25, 0.5, 1]}]}),
        api.create_canonical_geometry("tc.uv_layout", "QualificationUV", properties={"mesh_asset_id": canonical_mesh.asset_id, "sets": [{"name": "map1", "coordinates": [[0, 0], [1, 0], [0, 1]]}]}),
        api.create_canonical_geometry("tc.mesh_lod_set", "QualificationLODs", properties={"source_mesh_asset_id": canonical_mesh.asset_id, "levels": [{"mesh_asset_id": canonical_mesh.asset_id, "screen_size": 1.0}, {"mesh_asset_id": canonical_mesh.asset_id, "screen_size": 0.25}]}),
        api.create_canonical_geometry("tc.instancer_set", "QualificationInstances", properties={"prototype_asset_ids": [canonical_mesh.asset_id], "instances": [{"prototype_index": 0, "id": "one"}]}),
        api.create_canonical_geometry("tc.mesh_deformer_stack", "QualificationDeformers", properties={"mesh_asset_id": canonical_mesh.asset_id, "deformers": [{"type": "cluster", "offset": [1, 0, 0]}]}),
        api.create_canonical_geometry("tc.mesh_collection", "QualificationCollection", properties={"mesh_asset_ids": [canonical_mesh.asset_id]}),
        api.create_canonical_geometry("tc.subdivision_surface", "QualificationSubdivision", properties={"control_mesh_asset_id": canonical_mesh.asset_id, "scheme": "catmull_clark", "levels": 2}),
        api.create_canonical_geometry("tc.point_cloud", "QualificationPoints", properties={"points": [[0, 0, 0], [5, 0, 0]], "point_count": 2}),
        api.create_canonical_geometry("tc.volume_geometry", "QualificationVolumeGeometry", properties={"voxel_size": [1, 1, 1], "grids": [{"name": "density", "samples": [0.2, 0.8]}]}),
        api.create_canonical_geometry("tc.heightfield", "QualificationHeightfield", properties={"dimensions": [2, 2], "heights": [1, 2, 3, 4]}),
        api.create_canonical_geometry("tc.cad_model", "QualificationCAD", properties={"bodies": [{"id": "body"}], "tessellation": {"chord_tolerance": 0.1}}),
        api.create_canonical_geometry("tc.photogrammetry_source", "QualificationScan", properties={"images": ["a", "b"], "cameras": [{}, {}], "reconstruction": {"quality": "high"}}),
        api.create_canonical_geometry("tc.sculpt_layer_stack", "QualificationSculpt", properties={"base_mesh_asset_id": canonical_mesh.asset_id, "layers": [{"name": "Detail", "deltas": [{"index": 0, "position": [0, 0, 1]}]}]}),
        api.create_canonical_geometry("tc.procedural_modeling_graph", "QualificationModelingGraph", properties={"output_node_id": "out", "nodes": [{"id": "cube", "kind": "cube", "size": 2}, {"id": "out", "kind": "output", "inputs": ["cube"]}]}),
    ]
    canonical_contexts = {
        "tc.curve": {"alpha": 0.5}, "tc.nurbs_surface": {"u": 0.9, "v": 0.9},
        "tc.morph_target_set": {"positions": [[0, 0, 0]], "weights": {"Up": 1}},
        "tc.vertex_attribute_set": {"name": "weight", "index": 1}, "tc.uv_layout": {"set_name": "map1", "corner_index": 2},
        "tc.mesh_lod_set": {"screen_size": 0.2}, "tc.mesh_deformer_stack": {"positions": [[0, 0, 0]]},
        "tc.subdivision_surface": {"base_face_count": 1}, "tc.point_cloud": {"point": [4, 0, 0]},
        "tc.volume_geometry": {"grid": "density", "index": 1}, "tc.heightfield": {"x": 1, "y": 1},
        "tc.sculpt_layer_stack": {"positions": [[0, 0, 0]]},
    }
    for geometry_asset in canonical_geometry_assets:
        type_id = api.database.asset(geometry_asset.asset_id).asset_type
        execution = api.execute_canonical_geometry(geometry_asset.asset_id, context=canonical_contexts.get(type_id))
        qualify(geometry_asset, api.validate_canonical_geometry, api.cook_canonical_geometry,
                extra={"runtime_execution": execution.get("status") == "succeeded" and execution.get("type_id") == type_id})


def _qualify_imported_runtime_assets(
    api: TCEditorAPI, qualify: Callable[..., None], workspace: Path,
) -> None:
    static_mesh_source = workspace / "QualificationStaticMesh.obj"
    static_mesh_source.write_text(
        "\n".join((
            "v -1 0 -1", "v 1 0 -1", "v 1 0 1", "v -1 0 1",
            "vt 0 0", "vt 1 0", "vt 1 1", "vt 0 1",
            "f 1/1 2/2 3/3 4/4", "",
        )),
        encoding="utf-8",
    )
    static_mesh = api.import_asset(static_mesh_source, folder="Assets/Qualification", type_id="tc.static_mesh")
    static_mesh_inspection = api.inspect_static_mesh_runtime(static_mesh.asset_id)
    static_mesh_execution = api.execute_static_mesh_runtime(static_mesh.asset_id, context={
        "ray_origin": [0.0, 1.0, 0.0], "ray_direction": [0.0, -1.0, 0.0],
    })
    qualify(
        static_mesh,
        lambda _asset_id: [],
        api.cook_static_mesh_runtime,
        extra={
            "decoded_geometry": static_mesh_inspection.get("vertex_count") == 4 and static_mesh_inspection.get("triangle_count") == 2,
            "generated_normals": all(len(vertex.get("normal") or ()) == 3 for vertex in static_mesh_inspection.get("vertices") or ()),
            "runtime_raycast": static_mesh_execution.get("status") == "succeeded" and bool(static_mesh_execution.get("ray_hit")),
        },
    )

    video_source = workspace / "QualificationVideo.gif"
    first_frame = Image.new("RGBA", (2, 2), (255, 0, 0, 255))
    second_frame = Image.new("RGBA", (2, 2), (0, 0, 255, 255))
    first_frame.save(video_source, format="GIF", save_all=True, append_images=[second_frame], duration=[80, 120], loop=0)
    video = api.import_asset(video_source, folder="Assets/Qualification", type_id="tc.video")
    video_inspection = api.inspect_video_runtime(video.asset_id)
    video_first = api.execute_video_runtime(video.asset_id, context={"time_ms": 0, "sample_pixel": [0, 0]})
    video_second = api.execute_video_runtime(video.asset_id, context={"time_ms": 100, "sample_pixel": [0, 0]})
    qualify(
        video,
        lambda _asset_id: [],
        api.cook_video_runtime,
        extra={
            "decoded_timing": video_inspection.get("frame_count") == 2 and video_inspection.get("duration_ms") == 200,
            "runtime_sampling": video_first.get("frame_index") == 0 and video_second.get("frame_index") == 1,
            "runtime_pixels": video_first.get("sampled_pixel") != video_second.get("sampled_pixel"),
        },
    )

    font_source = next((candidate for candidate in (
        Path("C:/Windows/Fonts/segoeui.ttf"), Path("C:/Windows/Fonts/arial.ttf"),
        Path("C:/Windows/Fonts/calibri.ttf"),
    ) if candidate.is_file()), None)
    if font_source is None:
        raise RuntimeError("Content qualification requires an installed TrueType font.")
    font = api.import_asset(font_source, folder="Assets/Qualification", type_id="tc.font")
    font_inspection = api.inspect_font_runtime(font.asset_id, size=32)
    font_raster = api.execute_font_runtime(font.asset_id, context={"text": "Tech Connector", "size": 32})
    qualify(
        font,
        lambda _asset_id: [],
        api.cook_font_runtime,
        extra={
            "font_metrics": bool(font_inspection.get("family")) and font_inspection.get("ascent", 0) > 0,
            "runtime_raster": font_raster.get("status") == "succeeded" and font_raster.get("coverage_pixels", 0) > 0,
            "runtime_advance": font_raster.get("advance", 0.0) > 0.0,
        },
    )


def _qualify_source_dependencies(
    api: TCEditorAPI, qualify: Callable[..., None], workspace: Path,
) -> None:
    source_specs = (
        ("tc.dcc_scene", "QualificationScene.ma", b"//Maya ASCII source\n"),
        ("tc.usd_stage", "QualificationStage.usda", b"#usda 1.0\ndef Xform \"Root\" {}\n"),
        ("tc.geometry_cache", "QualificationGeometry.abc", b"TC_ABC_QUALIFICATION\x00"),
        ("tc.volume_cache", "QualificationVolume.vdb", b"TC_VDB_QUALIFICATION\x00"),
        ("tc.usd_layer", "QualificationLayer.usda", b"#usda 1.0\nover \"Root\" {}\n"),
        ("tc.point_cache", "QualificationPoints.pc2", b"TC_PC2_QUALIFICATION\x00"),
        ("tc.material_exchange_package", "QualificationMaterial.mtlx", b"<materialx version=\"1.38\"/>\n"),
        ("tc.animation_take_package", "QualificationAnimation.take", b"TC_ANIMATION_TAKE\x00"),
    )
    source_assets: dict[str, Any] = {}
    for source_type, filename, payload in source_specs:
        source_path = workspace / filename
        source_path.write_bytes(payload)
        source_asset = api.ingest_source_asset(source_path, type_id=source_type, provider="qualification")
        source_assets[source_type] = source_asset
        qualify(
            source_asset,
            lambda asset_id: api.validate_source_asset(asset_id, deep_hash=True),
            api.cook_source_asset,
            extra={"pinned_provenance": bool(api.source_assets.properties(source_asset.asset_id).get("source_hash"))},
        )

    source_reference = api.create_source_reference(
        "QualificationReference", source_assets["tc.dcc_scene"].asset_id,
        namespace="qualification", load_mode="loaded",
    )
    source_manifest = api.create_source_dependency_manifest(
        "QualificationDependencies",
        [source_assets["tc.dcc_scene"].asset_id, source_assets["tc.usd_stage"].asset_id],
        strict=True,
    )
    source_variants = api.create_source_variant_set(
        "QualificationVariants", source_assets["tc.dcc_scene"].asset_id,
        [
            {"name": "maya", "asset_id": source_assets["tc.dcc_scene"].asset_id},
            {"name": "usd", "asset_id": source_assets["tc.usd_stage"].asset_id},
        ],
        selection="maya", fallback="usd",
    )
    source_publish = api.create_dcc_publish_package(
        "QualificationPublish",
        [source_reference.asset_id, source_manifest.asset_id, source_variants.asset_id],
        version="1.0.0", status="approved",
    )
    for source_product in (source_reference, source_manifest, source_variants, source_publish):
        qualify(
            source_product,
            lambda asset_id: api.validate_source_asset(asset_id, deep_hash=True),
            api.cook_source_asset,
            extra={"dependency_closure": bool(api.database.dependencies(source_product.asset_id))},
        )


def _qualify_pipeline_assets(api: TCEditorAPI, qualify: Callable[..., None]) -> None:
    pipeline_source = api.create_asset("tc.data", "QualificationPipelineSource")
    platform_product = api.create_pipeline_asset("tc.platform_profile", "QualificationPlatform", properties={"platform": "windows", "overrides": {"renderer": "d3d11"}})
    quality_product = api.create_pipeline_asset("tc.quality_profile", "QualificationQuality", properties={"quality_level": "high", "rendering": {"shadows": 3}})
    bundle_product = api.create_pipeline_asset("tc.asset_bundle", "QualificationBundle", properties={"root_asset_ids": [pipeline_source.asset_id]})
    cook_product = api.create_pipeline_asset("tc.cook_manifest", "QualificationCook", properties={"root_asset_ids": [pipeline_source.asset_id], "platform_profile_asset_id": platform_product.asset_id, "quality_profile_asset_id": quality_product.asset_id})
    pipeline_assets = [platform_product,
        api.create_pipeline_asset("tc.device_profile", "QualificationDevice", properties={"device_class": "desktop", "overrides": {"texture_quality": 3}}), quality_product, bundle_product,
        api.create_pipeline_asset("tc.asset_label", "QualificationLabel", properties={"label": "content.core", "asset_ids": [pipeline_source.asset_id]}), cook_product,
        api.create_pipeline_asset("tc.packaging_manifest", "QualificationPackage", properties={"cook_manifest_asset_id": cook_product.asset_id, "bundles": [bundle_product.asset_id]}),
        api.create_pipeline_asset("tc.patch_definition", "QualificationPatch", properties={"base_version": "1.0", "target_version": "1.1", "asset_ids": [pipeline_source.asset_id]}),
        api.create_pipeline_asset("tc.localization_build_target", "QualificationLocalization", properties={"cultures": ["en-US", "es"], "source_asset_ids": [pipeline_source.asset_id]}),
        api.create_pipeline_asset("tc.automated_test", "QualificationTest", properties={"steps": [{"action": "open_project"}, {"action": "play"}]}),
        api.create_pipeline_asset("tc.performance_budget", "QualificationBudget", properties={"budgets": {"frame_ms": 16.67, "memory_mb": 2048}}),
        api.create_pipeline_asset("tc.import_preset", "QualificationImport", properties={"asset_type": "tc.static_mesh", "source_patterns": ["*.fbx"]}),
        api.create_pipeline_asset("tc.export_preset", "QualificationExport", properties={"target": "usd", "asset_types": ["tc.static_mesh"]}),
        api.create_pipeline_asset("tc.validation_rule_set", "QualificationRules", properties={"rules": [{"id": "valid_name", "severity": "error", "check": "name"}]}),
        api.create_pipeline_asset("tc.plugin_manifest", "QualificationPlugin", properties={"plugin_id": "example", "version": "1.0.0", "modules": [{"name": "Runtime"}], "dependencies": [{"plugin_id": "core"}]}),
    ]
    pipeline_contexts = {"tc.asset_bundle": {"dependency_closure": [pipeline_source.asset_id]}, "tc.asset_label": {"query_matches": [pipeline_source.asset_id]}, "tc.cook_manifest": {"dependency_closure": [pipeline_source.asset_id]}, "tc.patch_definition": {"dependency_closure": [pipeline_source.asset_id]}, "tc.localization_build_target": {"available_cultures": ["en-US"]}, "tc.automated_test": {"step_outcomes": [True, True]}, "tc.performance_budget": {"measurements": {"frame_ms": 10, "memory_mb": 500}}, "tc.import_preset": {"source_path": "hero.fbx"}, "tc.export_preset": {"asset_type": "tc.static_mesh"}, "tc.validation_rule_set": {"subject": {"name": "Hero"}}, "tc.plugin_manifest": {"available_dependencies": ["core"]}}
    for pipeline_asset in pipeline_assets:
        type_id = api.database.asset(pipeline_asset.asset_id).asset_type
        execution = api.execute_pipeline_asset(pipeline_asset.asset_id, context=pipeline_contexts.get(type_id))
        qualify(pipeline_asset, api.validate_pipeline_asset, api.cook_pipeline_asset,
                extra={"runtime_execution": execution.get("status") == "succeeded" and execution.get("type_id") == type_id})


def _qualify_audio_assets(api: TCEditorAPI, qualify: Callable[..., None]) -> None:
    audio_source = api.create_asset("tc.data", "QualificationAudioSource")
    audio_assets = [
        api.create_audio_production_asset("tc.audio_graph", "QualificationAudioGraph", properties={"output_node_id": "out", "nodes": [{"id": "gain", "kind": "gain", "gain_db": 6}, {"id": "out", "kind": "output", "inputs": ["gain"]}]}),
        api.create_audio_production_asset("tc.audio_submix", "QualificationSubmix", properties={"sends": [{"target": "reverb", "level": 0.5}], "gain_db": -6}),
        api.create_audio_production_asset("tc.dsp_effect_chain", "QualificationDSP", properties={"effects": [{"type": "gain", "gain_db": 6}, {"type": "clip", "threshold": 1}]}),
        api.create_audio_production_asset("tc.audio_modulation_patch", "QualificationModulation", properties={"inputs": [{"name": "x"}], "operators": [{"id": "double", "type": "multiply", "a": "x", "b": 2}], "outputs": [{"name": "gain", "source": "double"}]}),
        api.create_audio_production_asset("tc.audio_parameter_collection", "QualificationAudioParameters", properties={"parameters": [{"name": "intensity", "default": 0.5}]}),
        api.create_audio_production_asset("tc.audio_concurrency_profile", "QualificationConcurrency", properties={"max_voices": 2, "resolution_rule": "stop_oldest"}),
        api.create_audio_production_asset("tc.dialogue_wave", "QualificationDialogue", properties={"speaker_asset_id": audio_source.asset_id, "text_key": "line.hello", "takes": [{"locale": "en", "audio_asset_id": audio_source.asset_id}, {"locale": "es", "audio_asset_id": audio_source.asset_id}]}),
        api.create_audio_production_asset("tc.voice_profile", "QualificationVoice", properties={"speaker_id": "hero", "language": "en"}),
        api.create_audio_production_asset("tc.music_sequence", "QualificationMusic", properties={"tempo": 120, "time_signature": [4, 4], "sections": [{"name": "A", "start_beat": 0, "end_beat": 8}]}),
        api.create_audio_production_asset("tc.impulse_response", "QualificationImpulse", properties={"audio_asset_id": audio_source.asset_id, "channels": 1, "length_seconds": 1}),
        api.create_audio_production_asset("tc.audio_bus", "QualificationBus", properties={"channels": 2, "format": "stereo", "gain_db": 6}),
        api.create_audio_production_asset("tc.audio_capture_profile", "QualificationCapture", properties={"device": "default", "channels": 1, "buffer_frames": 256}),
    ]
    audio_contexts = {"tc.audio_graph": {"samples": [0.25]}, "tc.audio_submix": {"samples": [1]}, "tc.dsp_effect_chain": {"samples": [0.75]}, "tc.audio_modulation_patch": {"inputs": {"x": 3}}, "tc.audio_parameter_collection": {"overrides": {"intensity": 1}}, "tc.audio_concurrency_profile": {"requested_voices": 5}, "tc.dialogue_wave": {"locale": "es"}, "tc.music_sequence": {"time": 2}, "tc.impulse_response": {"samples": [1, 0], "impulse": [1, 0.5]}, "tc.audio_bus": {"samples": [0.25]}, "tc.audio_capture_profile": {"hardware_opened": False}}
    for audio_asset in audio_assets:
        type_id = api.database.asset(audio_asset.asset_id).asset_type
        execution = api.execute_audio_production_asset(audio_asset.asset_id, context=audio_contexts.get(type_id))
        portable_runtime = execution.get("status") == "succeeded" and execution.get("type_id") == type_id
        if type_id == "tc.audio_capture_profile": portable_runtime = portable_runtime and execution.get("hardware_opened") is False
        qualify(audio_asset, api.validate_audio_production_asset, api.cook_audio_production_asset,
                extra={"portable_runtime_execution": portable_runtime})


def _qualify_media_assets(api: TCEditorAPI, qualify: Callable[..., None]) -> None:
    media_source_data = api.create_asset("tc.data", "QualificationMediaSource")
    media_assets = [
        api.create_media_production_asset("tc.media_source", "QualificationMedia", properties={"uri": "qualification.mp4", "source_kind": "file", "duration": 2, "frame_rate": [24, 1]}),
        api.create_media_production_asset("tc.media_playlist", "QualificationPlaylist", properties={"items": [{"asset_id": media_source_data.asset_id}], "loop": True}),
        api.create_media_production_asset("tc.media_proxy_set", "QualificationProxies", properties={"source_asset_id": media_source_data.asset_id, "default_tier": "preview", "proxies": [{"asset_id": media_source_data.asset_id, "tier": "preview", "platform": "desktop", "bitrate_mbps": 2}]}),
        api.create_media_production_asset("tc.subtitle_track", "QualificationCaptions", properties={"locale": "en", "kind": "captions", "cues": [{"start": 0, "end": 1, "text": "Hello"}]}),
        api.create_media_production_asset("tc.image_sequence", "QualificationSequence", properties={"pattern": "shot_{frame:04d}.png", "first_frame": 10, "last_frame": 20, "frame_rate": [10, 1]}),
        api.create_media_production_asset("tc.capture_profile", "QualificationCaptureProfile", properties={"source": "viewport", "resolution": [1920, 1080], "frame_rate": [30, 1], "codec": "h264", "container": "mp4"}),
        api.create_media_production_asset("tc.compositing_graph", "QualificationComposite", properties={"output_node_id": "out", "nodes": [{"id": "fg", "kind": "source", "color": [1, 0, 0, 0.5]}, {"id": "bg", "kind": "source", "color": [0, 0, 1, 1]}, {"id": "out", "kind": "over", "inputs": ["fg", "bg"]}], "resolution": [1920, 1080]}),
        api.create_media_production_asset("tc.camera_profile", "QualificationCamera", properties={"sensor_size": [36, 24], "focal_length": 50, "aperture": 2.8}),
        api.create_media_production_asset("tc.lens_distortion_profile", "QualificationLens", properties={"model": "brown_conrady", "coefficients": {"k1": 0.1, "k2": 0, "k3": 0, "p1": 0, "p2": 0}, "principal_point": [0.5, 0.5]}),
        api.create_media_production_asset("tc.color_transform", "QualificationColor", properties={"input_space": "srgb", "output_space": "linear_srgb", "matrix": [[2, 0, 0], [0, 1, 0], [0, 0, 1]], "offset": [0, 0, 0]}),
    ]
    media_contexts = {
        "tc.media_source": {"time_seconds": 1.5, "decoder_opened": False},
        "tc.media_playlist": {"index": 0},
        "tc.media_proxy_set": {"tier": "preview", "platform": "desktop", "bandwidth_mbps": 3},
        "tc.subtitle_track": {"time_seconds": 0.5},
        "tc.image_sequence": {"time_seconds": 0.5},
        "tc.capture_profile": {"encoder_opened": False, "capture_device_opened": False},
        "tc.lens_distortion_profile": {"point": [1, 0.5]},
        "tc.color_transform": {"rgb": [0.25, 0.5, 1]},
    }
    for media_asset in media_assets:
        type_id = api.database.asset(media_asset.asset_id).asset_type
        execution = api.execute_media_production_asset(media_asset.asset_id, context=media_contexts.get(type_id))
        portable_runtime = execution.get("status") == "succeeded" and execution.get("type_id") == type_id
        if type_id == "tc.capture_profile":
            portable_runtime = portable_runtime and execution.get("encoder_opened") is False and execution.get("capture_device_opened") is False
        qualify(media_asset, api.validate_media_production_asset, api.cook_media_production_asset,
                extra={"portable_runtime_execution": portable_runtime})


def _qualify_character_simulation(
    api: TCEditorAPI, qualify: Callable[..., None],
    target_skeleton: Any, bones: list[dict[str, Any]],
) -> None:
    mesh = api.create_skeletal_mesh_asset("GarmentMesh", skeleton_id=target_skeleton.asset_id, bones=bones)
    skin = api.create_skin_binding("GarmentSkin", mesh_id=mesh.asset_id, skeleton_id=target_skeleton.asset_id,
                                   dcc_payload={"topology": {"vertex_count": 4, "face_count": 2, "fingerprint": "qualification"},
                                                "cluster": {"influences": [{"name": "pelvis"}],
                                                            "vertex_weights": [{"vertex_index": index, "weights": {"pelvis": 1.0}} for index in range(4)],
                                                            "max_influences": 4, "normalize": True}})
    api.assign_skin_binding(mesh.asset_id, skin.asset_id)
    fabric = api.create_fabric_material("Denim", preset="denim")
    graph_compiler = AssetGraphCompileService(api.database, api.registry)
    qualify(fabric, lambda asset_id: [], lambda asset_id: graph_compiler.compile_asset(asset_id, target="windows").artifact)
    cloth = api.create_cloth("Jacket", source_mesh_id=mesh.asset_id, skin_binding_id=skin.asset_id,
                             fabric_material_id=fabric.asset_id, vertex_count=4, fixed_vertices=[0],
                             transition_vertices={1: 0.5})
    api.set_cloth_map(cloth.asset_id, "drag", [1.0, 0.8, 0.6, 0.4])
    qualify(cloth, lambda asset_id: api.validate_cloth(asset_id, vertex_count=4), api.cook_cloth,
            extra={"skinning_preserved": bool(api.properties(cloth.asset_id).get("preserve_imported_skinning"))})

    hair = api.create_hair_material("BrownHair", preset="brown_hair")
    groom = api.create_groom("HeroGroom", groups=[{"name": "Scalp", "preset": "scalp", "curve_count": 1200,
                                                   "point_count": 19200, "guide_count": 120}],
                             material_ids=[hair.asset_id], lod_count=5)
    binding_asset = api.create_groom_binding("HeroGroomBinding", groom_id=groom.asset_id,
                                             target_skeletal_mesh_id=mesh.asset_id)
    projections = api.project_groom_binding(binding_asset.asset_id, [(0.2, 0.2, 0.02)],
                                            [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)], [(0, 1, 2)])
    for asset in (hair, groom, binding_asset):
        qualify(asset, api.validate_groom, api.cook_groom,
                extra={"root_projection": bool(projections)} if asset.asset_id == binding_asset.asset_id else None)

    optimization = api.create_geometry_optimization_profile("CharacterOptimization", source_asset_ids=[mesh.asset_id])
    qualify(optimization, api.validate_geometry_optimization, api.cook_geometry_optimization,
            extra={"execution_plan": bool(api.plan_geometry_optimization(optimization.asset_id))})
    constraint = api.create_physics_constraint("DoorHinge", first_body="Frame", second_body="Door", preset="door_hinge")
    qualify(constraint, api.validate_physics, api.cook_physics)


def _qualify_runtime_graphs(api: TCEditorAPI, qualify: Callable[..., None], workspace: Path) -> None:
    # Direct-runtime asset families: compile the authored asset to stable IR and
    # execute the corresponding runtime backend, rather than treating a valid
    # property sheet as production evidence.
    def compiled(asset_id: str):
        receipt = AssetGraphCompileService(api.database, api.registry).compile_asset(asset_id, target="windows")
        if not receipt.succeeded or receipt.artifact is None:
            raise ValueError(f"Asset IR compilation failed for {asset_id}: {receipt.diagnostics}")
        return receipt.artifact

    procedural_animation = api.create_asset("tc.procedural_animation_profile", "Grounding", properties={
        "limbs": [{"name": "left", "root": "thigh_l", "joint": "calf_l", "end": "foot_l", "pole": [0, 0, 1]}],
        "pelvis_smoothing": 14.0, "maximum_pelvis_drop": 0.45, "global_weight": 1.0,
    })
    solved_joint, solved_end, stretch = solve_two_bone_ik(
        (0.0, 2.0, 0.0), (0.0, 1.0, 0.25), (0.0, 0.0, 0.0),
        (0.4, 0.2, 0.0), (0.0, 1.0, 1.0), maximum_stretch=1.05,
    )
    qualify(procedural_animation, lambda asset_id: [], compiled,
            extra={"runtime_solver": bool(ProceduralAnimationRuntime()) and solved_joint != solved_end and 1.0 <= stretch <= 1.05})

    simulation_profile = api.create_asset("tc.simulation_profile", "RealtimeCloth", properties={
        "solver": "cloth", "time_step": 1.0 / 60.0, "substeps": 2, "cache_policy": "live",
        "solver_graph": {"nodes": [], "connections": []},
    })
    simulation_world = create_cloth_grid(3, 3, spacing=0.25)
    before_y = simulation_world.particles[-1].position[1]
    simulation_world.step(1.0 / 60.0)
    qualify(simulation_profile, lambda asset_id: [], compiled,
            extra={"runtime_step": simulation_world.particles[-1].position[1] < before_y})

    collision = api.create_asset("tc.collision", "QualificationCollision", properties={
        "kind": "triangle_mesh", "source": "authored", "usage": ["query", "simulation"],
    })
    collision_path = workspace / "Derived" / "QualificationCollision.tccollision"
    collision_vertices = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)]
    collision_triangles = [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)]
    cook_collision_asset(collision_path, kind="triangle_mesh", vertices=collision_vertices, triangles=collision_triangles)
    first_collision = collision_path.read_bytes()
    cook_collision_asset(collision_path, kind="triangle_mesh", vertices=collision_vertices, triangles=collision_triangles)
    summary = inspect_collision_asset(collision_path)
    qualify(collision, lambda asset_id: [], compiled, extra={
        "native_collision_cook": first_collision == collision_path.read_bytes(),
        "native_collision_load": summary.vertex_count == 4 and summary.triangle_count == 4,
    })

    physical_material = api.create_asset("tc.physical_material", "Rubber", properties={
        "friction": 0.9, "restitution": 0.65, "density": 1100.0, "surface_type": "rubber",
    })
    material_values = api.properties(physical_material.asset_id)
    qualify(physical_material, lambda asset_id: [], compiled, extra={
        "runtime_coefficients": 0.0 <= float(material_values["friction"]) <= 1.0
                                and 0.0 <= float(material_values["restitution"]) <= 1.0
                                and float(material_values["density"]) > 0.0,
    })

    wheels = [
        {"name": "front_l", "mount": [-0.8, 0.0, 1.2], "steerable": True, "axle": "front"},
        {"name": "front_r", "mount": [0.8, 0.0, 1.2], "steerable": True, "axle": "front"},
        {"name": "rear_l", "mount": [-0.8, 0.0, -1.2], "axle": "rear"},
        {"name": "rear_r", "mount": [0.8, 0.0, -1.2], "axle": "rear"},
    ]
    vehicle = api.create_asset("tc.vehicle_rig", "SportsCar", properties={"mass": 1350.0, "engine_force": 8000.0, "wheels": wheels})
    # Exercise the same serialized asset and compiler that the editor will publish.
    cooked_rig = json.loads(compiled(vehicle.asset_id).path.read_bytes())["executable"]["properties"]
    runtime = VehicleDynamicsRuntime.from_definition(cooked_rig)

    def validate_vehicle(asset_id):
        return [{"severity": issue.severity, "message": issue.message}
                for issue in api.assets.validate_asset(asset_id).issues]

    def flat_ground(origin, _direction, maximum_distance, _mask):
        if origin[1] < 0.0 or origin[1] > maximum_distance: return None
        return {"hit": True, "point": (origin[0], 0.0, origin[2]), "normal": (0.0, 1.0, 0.0),
                "distance": origin[1], "collider": "ground"}
    vehicle_frame = runtime.step_definition(
        (0.0, 0.55, 0.0), (0.0, 0.0, 4.0), VehicleControlInput(throttle=1.0, steering=0.5),
        flat_ground, delta_time=1.0 / 60.0,
    )
    qualify(vehicle, validate_vehicle, compiled, extra={
        "loaded_wheels": {wheel.wheel_id: wheel.mount_world for wheel in vehicle_frame.wheels}
        == {item["name"]: (item["mount"][0], 0.55, item["mount"][2]) for item in wheels},
        "runtime_dynamics": vehicle_frame.grounded_wheels == 4
        and sum(w.drive_force for w in vehicle_frame.wheels) > 0.0
        and abs(vehicle_frame.total_torque[1]) > 0.01,
    })

    behavior_program = {
        "schema": "tech_connector.engine_graph_program.v1", "program_id": "qualification_behavior",
        "display_name": "Qualification Behavior", "entry_event": "On Begin Play", "version": 1,
        "flow": ["set_ready"], "nodes": [{
            "node_id": "set_ready", "operation": "variable.set", "display_name": "Set Ready",
            "inputs": {"name": {"mode": "literal", "literal": "ready"},
                       "value": {"mode": "literal", "literal": True}},
            "output_name": "result", "position": [0, 0], "enabled": True,
        }],
    }
    behavior = api.create_behavior("ReadyBehavior", program=behavior_program)
    behavior_run = api.execute_behavior_graph(behavior.asset_id)
    qualify(behavior, api.validate_behavior_graph, api.cook_behavior_graph, extra={
        "runtime_execution": behavior_run["status"] == "complete"
                             and behavior_run["runtime_state"]["metadata"]["variables"]["ready"] is True,
    })
    gameplay_program = {
        "schema": "tech_connector.engine_graph_program.v1", "program_id": "qualification_gameplay",
        "display_name": "Qualification Gameplay", "entry_event": "On Begin Play", "version": 1,
        "flow": ["emit_started"], "nodes": [{
            "node_id": "emit_started", "operation": "event.emit", "display_name": "Emit Started",
            "inputs": {"event": {"mode": "literal", "literal": "qualification.started"},
                       "payload": {"mode": "literal", "literal": {"source": "gameplay_graph"}}},
            "output_name": "result", "position": [0, 0], "enabled": True,
        }],
    }
    gameplay_graph = api.create_gameplay_graph("StartupGameplay", program=gameplay_program)
    gameplay_run = api.execute_behavior_graph(gameplay_graph.asset_id)
    qualify(gameplay_graph, api.validate_behavior_graph, api.cook_behavior_graph,
            extra={"runtime_execution": gameplay_run["status"] == "complete" and gameplay_run["events_emitted"] == 1})


def _qualify_gameplay_systems(api: TCEditorAPI, qualify: Callable[..., None]) -> None:
    # Qualify the gameplay families as one dependency-connected vertical slice.
    # This deliberately exercises runtime selection, state mutation, dependency
    # resolution, and combat presentation instead of promoting property-only
    # assets merely because they serialize successfully.
    attributes = api.create_gameplay_system_asset("tc.attribute_set", "HeroAttributes", properties={
        "attributes": [
            {"name": "Health", "default": 100.0, "minimum": 0.0, "maximum": 100.0},
            {"name": "Stamina", "default": 50.0, "minimum": 0.0, "maximum": 50.0},
        ],
    })
    attribute_run = api.execute_gameplay_system_asset(attributes.asset_id)
    qualify(attributes, api.validate_gameplay_system_asset, api.cook_gameplay_system_asset, extra={
        "runtime_execution": attribute_run["status"] == "succeeded"
                             and attribute_run["runtime_state"]["attributes"]["Health"] == 100.0,
    })

    damage_effect = api.create_gameplay_system_asset("tc.gameplay_effect", "SwordDamage", properties={
        "duration_policy": "instant",
        "modifiers": [{"attribute": "Health", "operation": "add", "magnitude": -25.0, "min": 0.0}],
        "granted_tags": ["State.Damaged"],
    })
    effect_run = api.execute_gameplay_system_asset(damage_effect.asset_id, context={"attributes": {"Health": 100.0}})
    qualify(damage_effect, api.validate_gameplay_system_asset, api.cook_gameplay_system_asset, extra={
        "runtime_execution": effect_run["status"] == "succeeded"
                             and effect_run["runtime_state"]["attributes"]["Health"] == 75.0
                             and "State.Damaged" in effect_run["runtime_state"]["tags"],
    })

    ability = api.create_gameplay_ability(
        "PowerStrike", activation_tags=("State.Armed",),
        effects=({"effect_asset_id": damage_effect.asset_id},),
        events=({"name": "Combat.PowerStrike"},),
    )
    ability_run = api.execute_gameplay_system_asset(
        ability.asset_id, context={"tags": ["State.Armed"], "attributes": {"Health": 100.0}},
    )
    qualify(ability, api.validate_gameplay_system_asset, api.cook_gameplay_system_asset, extra={
        "runtime_execution": ability_run["status"] == "succeeded"
                             and ability_run["runtime_state"]["attributes"]["Health"] == 75.0
                             and ability_run["runtime_state"]["events"][0]["name"] == "Combat.PowerStrike",
    })

    sword = api.create_item_definition(
        "QualificationSword", item_id="qualification.sword", category="sword", properties={
            "use_action": "swing", "damage": 25.0, "range": 2.0, "cooldown": 0.35,
        },
    )
    inventory = api.create_inventory_definition("HeroInventory", capacity=12)
    api.assign_inventory_slot(inventory.asset_id, "quick_1", sword.asset_id)
    api.assign_inventory_slot(inventory.asset_id, "quick_2", ability.asset_id)
    item_run = api.execute_gameplay_system_asset(inventory.asset_id, context={"select_slot": "quick_1", "activate": True})
    ability_slot_run = api.execute_gameplay_system_asset(
        inventory.asset_id,
        context={"select_slot": "quick_1", "switch_direction": 1, "activate": True,
                 "tags": ["State.Armed"], "attributes": {"Health": 100.0}},
    )
    qualify(sword, api.validate_gameplay_system_asset, api.cook_gameplay_system_asset, extra={
        "runtime_inventory_activation": item_run["status"] == "succeeded"
                                        and item_run["runtime_state"]["events"][0]["name"] == "Inventory.ItemActivated",
    })
    qualify(inventory, api.validate_gameplay_system_asset, api.cook_gameplay_system_asset, extra={
        "runtime_slot_switch": ability_slot_run["status"] == "succeeded"
                               and ability_slot_run["active_quick_slot"] == "quick_2"
                               and ability_slot_run["runtime_state"]["attributes"]["Health"] == 75.0,
    })

    behavior_tree = api.create_gameplay_system_asset("tc.behavior_tree", "EnemyCombatBehavior", properties={
        "root_node_id": "root",
        "nodes": [
            {"id": "root", "kind": "sequence", "children": ["set_alert", "emit_attack"]},
            {"id": "set_alert", "kind": "set_blackboard", "key": "alert", "value": True, "children": []},
            {"id": "emit_attack", "kind": "emit_event", "event": "AI.Attack", "children": []},
        ],
    })
    behavior_tree_run = api.execute_gameplay_system_asset(behavior_tree.asset_id)
    qualify(behavior_tree, api.validate_gameplay_system_asset, api.cook_gameplay_system_asset, extra={
        "runtime_execution": behavior_tree_run["status"] == "succeeded"
                             and behavior_tree_run["runtime_state"]["blackboard"]["alert"] is True
                             and behavior_tree_run["runtime_state"]["events"][0]["name"] == "AI.Attack",
    })

    state_tree = api.create_gameplay_system_asset("tc.state_tree", "EnemyStateTree", properties={
        "initial_state_id": "idle",
        "states": [
            {"id": "idle", "tasks": [{"id": "scan", "result": "succeeded"}],
             "transitions": [{"target_state_id": "engage", "priority": 1,
                              "conditions": [{"key": "target_visible", "value": True}]}]},
            {"id": "engage", "tasks": [{"id": "attack", "result": "succeeded"}], "transitions": []},
        ],
    })
    state_tree_run = api.execute_gameplay_system_asset(state_tree.asset_id, context={"blackboard": {"target_visible": True}})
    qualify(state_tree, api.validate_gameplay_system_asset, api.cook_gameplay_system_asset, extra={
        "runtime_transition": state_tree_run["status"] == "succeeded"
                              and state_tree_run["active_state_id"] == "engage",
    })

    query = api.create_gameplay_system_asset("tc.environment_query", "FindCombatPosition", properties={
        "result_mode": "best",
        "tests": [{"kind": "reachable", "expected": True, "filter": True, "weight": 2.0},
                  {"kind": "distance", "prefer": "near", "filter": False, "weight": 1.0}],
    })
    query_run = api.execute_gameplay_system_asset(query.asset_id, context={
        "origin": [0.0, 0.0, 0.0],
        "candidates": [{"id": "far", "position": [10.0, 0.0, 0.0], "reachable": True},
                       {"id": "near", "position": [2.0, 0.0, 0.0], "reachable": True}],
    })
    qualify(query, api.validate_gameplay_system_asset, api.cook_gameplay_system_asset, extra={
        "runtime_scoring": query_run["status"] == "succeeded"
                           and query_run["results"][0]["candidate"]["id"] == "near",
    })

    perception = api.create_gameplay_system_asset("tc.ai_perception_profile", "EnemyPerception", properties={
        "senses": [{"type": "sight", "range": 30.0, "peripheral_angle": 120.0, "max_age": 1.0},
                   {"type": "hearing", "range": 20.0, "max_age": 2.0}],
        "affiliation": {"friendly": False, "neutral": True, "hostile": True},
    })
    perception_run = api.execute_gameplay_system_asset(perception.asset_id, context={
        "stimuli": [{"actor_id": "enemy", "sense": "sight", "affiliation": "hostile",
                     "distance": 12.0, "angle": 20.0, "age": 0.1},
                    {"actor_id": "friend", "sense": "sight", "affiliation": "friendly",
                     "distance": 2.0, "angle": 0.0, "age": 0.0}],
    })
    qualify(perception, api.validate_gameplay_system_asset, api.cook_gameplay_system_asset, extra={
        "runtime_filtering": perception_run["status"] == "succeeded"
                             and [row["actor_id"] for row in perception_run["perceived"]] == ["enemy"],
    })

    damage_profile = api.create_combat_damage_profile("QualificationCombatant", gore_mode="reduced")
    damage_preview = api.preview_combat_hit(
        damage_profile.asset_id,
        hit={"bone_id": "head", "attacker_id": "player", "target_id": "enemy",
             "point": [0.0, 1.8, 0.0], "normal": [0.0, 1.0, 0.0], "direction": [0.0, -1.0, 0.0]},
        base_damage=20.0,
    )
    qualify(damage_profile, api.validate_gameplay_system_asset, api.cook_gameplay_system_asset, extra={
        "runtime_hit_resolution": damage_preview["applied_damage"] > 0.0
                                  and damage_preview["health_after"] < 100.0
                                  and bool(damage_preview["presentation_plan"]),
    })

    blackboard = api.create_gameplay_system_asset("tc.blackboard", "EnemyBlackboard", properties={
        "keys": [{"name": "TargetVisible", "type": "bool", "default": False},
                 {"name": "TargetDistance", "type": "float", "default": 0.0}],
    })
    blackboard_run = api.execute_gameplay_system_asset(blackboard.asset_id)
    qualify(blackboard, api.validate_gameplay_system_asset, api.cook_gameplay_system_asset, extra={
        "runtime_defaults": blackboard_run["status"] == "succeeded"
                            and blackboard_run["runtime_state"]["blackboard"]["TargetVisible"] is False,
    })

    tag_dictionary = api.create_gameplay_system_asset("tc.gameplay_tag_dictionary", "GameplayTags", properties={
        "tags": [{"tag": "State.Armed", "description": "Character has an active weapon."},
                 {"tag": "State.Damaged", "description": "Character received damage."}],
    })
    tag_run = api.execute_gameplay_system_asset(tag_dictionary.asset_id)
    qualify(tag_dictionary, api.validate_gameplay_system_asset, api.cook_gameplay_system_asset, extra={
        "runtime_catalog": tag_run["runtime_state"]["tag_catalog"] == ["State.Armed", "State.Damaged"],
    })

    dialogue = api.create_gameplay_system_asset("tc.dialogue", "GuardDialogue", properties={
        "entry_node_id": "greeting",
        "nodes": [
            {"id": "greeting", "kind": "line", "text_key": "guard.greeting", "next": ["farewell"]},
            {"id": "farewell", "kind": "line", "text_key": "guard.farewell", "next": []},
        ],
    })
    dialogue_run = api.execute_gameplay_system_asset(dialogue.asset_id)
    qualify(dialogue, api.validate_gameplay_system_asset, api.cook_gameplay_system_asset, extra={
        "runtime_progression": dialogue_run["status"] == "succeeded"
                               and dialogue_run["active_node_id"] == "farewell"
                               and dialogue_run["runtime_state"]["events"][0]["name"] == "Dialogue.Line",
    })

    quest = api.create_gameplay_system_asset("tc.quest", "TrainingQuest", properties={
        "initial_stage_id": "collect",
        "stages": [
            {"id": "collect", "objectives": [{"id": "pickups", "target": 3}],
             "transitions": [{"target_stage_id": "return"}]},
            {"id": "return", "objectives": [], "transitions": []},
        ],
        "rewards": [{"kind": "experience", "amount": 100}],
    })
    quest_run = api.execute_gameplay_system_asset(quest.asset_id, context={"objective_progress": {"pickups": 3}})
    qualify(quest, api.validate_gameplay_system_asset, api.cook_gameplay_system_asset, extra={
        "runtime_progression": quest_run["stage_completed"] is True and quest_run["active_stage_id"] == "return",
    })

    loot = api.create_gameplay_system_asset("tc.loot_table", "EnemyLoot", properties={
        "rolls": 2,
        "entries": [{"item_asset_id": sword.asset_id, "weight": 3.0, "quantity": 1},
                    {"item_asset_id": sword.asset_id, "weight": 1.0, "quantity": 2}],
    })
    loot_first = api.execute_gameplay_system_asset(loot.asset_id, context={"seed": 42})
    loot_second = api.execute_gameplay_system_asset(loot.asset_id, context={"seed": 42})
    qualify(loot, api.validate_gameplay_system_asset, api.cook_gameplay_system_asset, extra={
        "deterministic_runtime": loot_first["status"] == "succeeded"
                                 and loot_first["drops"] == loot_second["drops"]
                                 and len(loot_first["drops"]) == 2,
    })

    save_schema = api.create_gameplay_system_asset("tc.save_game_schema", "PlayerSave", properties={
        "version": 2,
        "fields": [{"name": "checkpoint", "type": "string", "default": "start"},
                   {"name": "score", "type": "int", "default": 0}],
        "migrations": [],
    })
    save_run = api.execute_gameplay_system_asset(save_schema.asset_id, context={"save_data": {"score": 25}})
    qualify(save_schema, api.validate_gameplay_system_asset, api.cook_gameplay_system_asset, extra={
        "runtime_defaults": save_run["save_data"] == {"checkpoint": "start", "score": 25, "_schema_version": 2},
    })

    difficulty = api.create_gameplay_system_asset("tc.difficulty_profile", "HardDifficulty", properties={
        "scalar": 1.5, "overrides": {"player_damage": 0.8},
    })
    difficulty_run = api.execute_gameplay_system_asset(
        difficulty.asset_id, context={"base_values": {"enemy_health": 100.0, "player_damage": 20.0}},
    )
    qualify(difficulty, api.validate_gameplay_system_asset, api.cook_gameplay_system_asset, extra={
        "runtime_scaling": difficulty_run["values"] == {"enemy_health": 150.0, "player_damage": 16.0},
    })

    camera = api.create_gameplay_system_asset("tc.camera_mode", "ThirdPersonCamera", properties={
        "projection": "perspective", "field_of_view": 75.0,
        "offset": [0.0, 1.8, -4.0], "blend_time": 0.2,
    })
    camera_run = api.execute_gameplay_system_asset(camera.asset_id)
    qualify(camera, api.validate_gameplay_system_asset, api.cook_gameplay_system_asset, extra={
        "runtime_camera": camera_run["camera"]["field_of_view"] == 75.0
                          and camera_run["camera"]["offset"] == [0.0, 1.8, -4.0],
    })

    interaction = api.create_gameplay_system_asset("tc.interaction_definition", "OpenLockedDoor", properties={
        "prompt": "Open", "requirements": [{"tag": "Inventory.Key"}],
        "actions": [{"action": "door.open", "target": "focused"}], "duration": 0.25,
    })
    interaction_run = api.execute_gameplay_system_asset(interaction.asset_id, context={"tags": ["Inventory.Key"]})
    qualify(interaction, api.validate_gameplay_system_asset, api.cook_gameplay_system_asset, extra={
        "runtime_requirements": interaction_run["status"] == "succeeded"
                                and interaction_run["runtime_state"]["events"][0]["name"] == "Interaction.Action",
    })

    damage_type = api.create_gameplay_system_asset("tc.damage_type", "FireDamage", properties={
        "tags": ["Damage.Fire"], "multiplier": 1.25, "resistances": {}, "impulse": 20.0,
    })
    damage_type_run = api.execute_gameplay_system_asset(
        damage_type.asset_id, context={"base_damage": 40.0, "resistance": 0.5},
    )
    qualify(damage_type, api.validate_gameplay_system_asset, api.cook_gameplay_system_asset, extra={
        "runtime_damage": damage_type_run["damage"] == 25.0,
    })

    localization = api.create_gameplay_system_asset("tc.localization_data_table", "GameplayText", properties={
        "source_locale": "en", "locales": ["en", "es"],
        "entries": {"guard.greeting": {"en": "Hello", "es": "Hola"}},
    })
    localization_run = api.execute_gameplay_system_asset(
        localization.asset_id, context={"locale": "es", "key": "guard.greeting"},
    )
    qualify(localization, api.validate_gameplay_system_asset, api.cook_gameplay_system_asset, extra={
        "runtime_lookup": localization_run["status"] == "succeeded" and localization_run["text"] == "Hola",
    })


def _qualify_ui_and_image_assets(
    api: TCEditorAPI, qualify: Callable[..., None],
    source: Path, rows: list[dict[str, Any]],
) -> None:
    # Reusable UI and 2D content is qualified as a dependency-connected runtime
    # chain so atlas, tile, cursor, localization, font, accessibility, and input
    # products cannot pass on serialization alone.
    ui_texture = api.import_asset(
        source / "tech_connector" / "assets" / "tech_green.png",
        folder="Assets/UI/Qualification", type_id="tc.texture",
    )
    component = api.create_ui_2d_asset("tc.ui_component", "HealthBar", properties={
        "root": {"id": "root", "type": "panel", "children": [
            {"id": "label", "type": "text", "children": []},
            {"id": "bar", "type": "progress", "children": []},
        ]},
        "parameters": [{"name": "health", "type": "float", "default": 100.0}],
    })
    style = api.create_ui_2d_asset("tc.ui_style", "PrimaryButton", properties={
        "selector": "button.primary", "properties": {"color": "#ffffff", "background": "#2864d7", "padding": 12},
    })
    theme = api.create_ui_2d_asset("tc.ui_theme", "GameTheme", properties={
        "tokens": {"color.primary": "#2864d7", "spacing.medium": 12, "motion.fast": 0.12},
        "style_asset_ids": [style.asset_id],
    })
    ui_animation = api.create_ui_2d_asset("tc.ui_animation", "DamageFlash", properties={
        "duration": 0.5, "loop": False,
        "tracks": [{"property": "opacity", "keys": [{"time": 0.0, "value": 0.0}, {"time": 0.5, "value": 1.0}]}],
    })
    font_family = api.create_ui_2d_asset("tc.font_family", "QualificationFontFamily", properties={
        "faces": [{"asset_id": "builtin://sans-regular", "weight": 400, "style": "normal"},
                  {"asset_id": "builtin://sans-bold", "weight": 700, "style": "normal"}],
    })
    font_atlas = api.create_ui_2d_asset("tc.font_atlas", "QualificationFontAtlas", properties={
        "font_family_asset_id": font_family.asset_id, "glyph_ranges": [[32, 126]],
        "atlas_size": [1024, 1024], "distance_field": True,
    })
    ui_localization = api.create_ui_2d_asset("tc.localization_table", "HUDText", properties={
        "source_locale": "en", "locales": ["en", "es"],
        "entries": {"hud.health": {"en": "Health", "es": "Salud"}},
    })
    localization_target = api.create_ui_2d_asset("tc.localization_target", "GameLocalization", properties={
        "native_locale": "en", "cultures": ["en", "es"],
        "table_asset_ids": [ui_localization.asset_id], "gather_paths": ["Assets/UI"],
    })
    sprite = api.create_ui_2d_asset("tc.sprite", "PlayerIcon", properties={
        "texture_asset_id": ui_texture.asset_id, "region": [0, 0, 64, 64], "pivot": [0.5, 0.5], "pixels_per_unit": 100.0,
    })
    sprite_atlas = api.create_ui_2d_asset("tc.sprite_atlas", "GameAtlas", properties={
        "sprite_asset_ids": [sprite.asset_id], "max_size": [1024, 1024], "padding": 2,
    })
    tile_set = api.create_ui_2d_asset("tc.tile_set", "PlatformTiles", properties={
        "sprite_atlas_asset_id": sprite_atlas.asset_id, "tile_size": [32, 32],
        "tiles": [{"id": 1, "sprite_asset_id": sprite.asset_id, "collision": "solid"}],
    })
    tile_map = api.create_ui_2d_asset("tc.tile_map", "PlatformMap", properties={
        "tile_set_asset_id": tile_set.asset_id, "map_size": [4, 2],
        "layers": [{"name": "visual", "kind": "tile", "cells": [1, 1, 0, 0]},
                   {"name": "collision", "kind": "collision", "cells": [1, 1, 0, 0]}],
    })
    sprite_animation = api.create_ui_2d_asset("tc.sprite_animation", "PickupPulse", properties={
        "frames_per_second": 10.0, "loop": True,
        "frames": [{"sprite_asset_id": sprite.asset_id, "duration": 0.1},
                   {"sprite_asset_id": sprite.asset_id, "duration": 0.2}],
    })
    vector_image = api.create_ui_2d_asset("tc.vector_image", "Reticle", properties={
        "source": "M 0 50 L 100 50 M 50 0 L 50 100", "view_box": [0, 0, 100, 100],
        "tessellation_tolerance": 0.2,
    })
    cursor = api.create_ui_2d_asset("tc.cursor", "GameCursor", properties={
        "sprite_asset_id": sprite.asset_id, "hotspot": [8, 8], "scale": 1.0,
    })
    accessibility = api.create_ui_2d_asset("tc.accessibility_profile", "Accessibility", properties={
        "minimum_touch_target": [44, 44], "contrast_ratio": 4.5, "text_scale": 1.25,
        "reduced_motion": False, "screen_reader": True,
    })
    glyphs = api.create_ui_2d_asset("tc.input_glyph_set", "KeyboardGlyphs", properties={
        "device": "keyboard_mouse", "glyphs": {"Jump": sprite.asset_id},
    })
    ui_assets = (
        component, style, theme, ui_animation, font_family, font_atlas, ui_localization,
        localization_target, sprite, sprite_atlas, tile_set, tile_map, sprite_animation,
        vector_image, cursor, accessibility, glyphs,
    )
    ui_context = {
        component.asset_id: {}, style.asset_id: {}, theme.asset_id: {},
        ui_animation.asset_id: {"time": 0.25},
        font_family.asset_id: {"weight": 700, "style": "normal"}, font_atlas.asset_id: {},
        ui_localization.asset_id: {"key": "hud.health", "locale": "es"},
        localization_target.asset_id: {}, sprite.asset_id: {}, sprite_atlas.asset_id: {},
        tile_set.asset_id: {}, tile_map.asset_id: {}, sprite_animation.asset_id: {"time": 0.15},
        vector_image.asset_id: {}, cursor.asset_id: {}, accessibility.asset_id: {},
        glyphs.asset_id: {"action": "Jump"},
    }
    for asset in ui_assets:
        preview = api.preview_ui_2d_asset(asset.asset_id, context=ui_context[asset.asset_id])
        qualify(asset, api.validate_ui_2d_asset, api.cook_ui_2d_asset, extra={
            "runtime_preview": bool(preview) and preview.get("enabled") is True,
        })
    # Assert representative semantics across the UI runtime rather than merely
    # accepting non-empty preview dictionaries.
    rows_by_id = {row["asset_id"]: row for row in rows}
    semantic_checks = {
        component.asset_id: api.preview_ui_2d_asset(component.asset_id)["widget_count"] == 3,
        ui_animation.asset_id: abs(api.preview_ui_2d_asset(ui_animation.asset_id, context={"time": 0.25})["values"]["opacity"] - 0.5) < 1.0e-6,
        font_family.asset_id: api.execute_ui_2d_asset(font_family.asset_id, context={"weight": 700})["selected_face"]["weight"] == 700,
        font_atlas.asset_id: api.execute_ui_2d_asset(font_atlas.asset_id)["distance_field"] is True,
        ui_localization.asset_id: api.preview_ui_2d_asset(ui_localization.asset_id, context={"key": "hud.health", "locale": "es"})["text"] == "Salud",
        tile_map.asset_id: api.preview_ui_2d_asset(tile_map.asset_id)["collision_layer_count"] == 1,
        glyphs.asset_id: api.preview_ui_2d_asset(glyphs.asset_id, context={"action": "Jump"})["glyph_asset_id"] == sprite.asset_id,
    }
    for asset_id, passed_semantics in semantic_checks.items():
        row = rows_by_id[asset_id]; row["checks"]["runtime_semantics"] = bool(passed_semantics)
        row["status"] = "passed" if all(row["checks"].values()) else "blocked"

    ui_document = api.create_ui_document("RuntimeHUD", values={
        "canvas": {"size": [1280, 720], "safe_area": [16, 16, 16, 16]},
        "widgets": [
            {"id": "health", "type": "text", "anchor": [0.0, 0.0], "pivot": [0.0, 0.0],
             "offset": [24, 24], "size": [180, 40], "text": "100", "binding": "health", "precision": 0},
            {"id": "continue_button", "type": "button", "anchor": [0.5, 0.5], "pivot": [0.5, 0.5],
             "offset": [0, 0], "size": [180, 52], "accessible_name": "Continue",
             "on_activate": "continue_game", "tab_index": 0},
        ],
    })
    ui_runtime = api.execute_ui_document(ui_document.asset_id, context={
        "viewport": [1280, 720], "bindings": {"health": 75}, "activate": True, "focus_index": 0,
    })
    qualify(
        ui_document,
        lambda asset_id: api.validate_ui_document(asset_id)["issues"],
        api.cook_ui_document,
        extra={
            "runtime_frame": ui_runtime.get("status") == "succeeded" and len(ui_runtime.get("render_commands") or ()) == 2,
            "runtime_binding": (ui_runtime.get("render_commands") or [{}])[0].get("text") == "75",
            "runtime_activation": (ui_runtime.get("activated") or {}).get("event") == "continue_game",
        },
    )

    image_project = api.create_image_project("HeroIcon", width=32, height=32, layers=[
        {"name": "Background", "color": [20, 24, 32, 255]},
        {"name": "Accent", "color": [64, 128, 255, 192], "opacity": 0.75, "blend_mode": "Screen"},
    ])
    flattened = api.flatten_image_project(image_project.asset_id)
    qualify(image_project, api.validate_image_project, api.cook_image_project, extra={
        "ophanim_schema": api.properties(image_project.asset_id).get("schema") == "tech_connector_image_project_v1",
        "flattened_png": flattened.startswith(b"\x89PNG\r\n\x1a\n"),
    })


def validate_content_production_qualification(
    source_root: str | Path, receipt: Mapping[str, Any] | None, *,
    max_age_seconds: float = DEFAULT_MAX_AGE_SECONDS,
    source_fingerprint: str | None = None,
) -> dict[str, Any]:
    row = dict(receipt or {}); gates: list[str] = []
    if row.get("schema") != CONTENT_PRODUCTION_QUALIFICATION_SCHEMA: gates.append("schema")
    if row.get("status") != "passed": gates.append("status")
    if not row.get("assets") or any(dict(item).get("status") != "passed" for item in row.get("assets") or ()): gates.append("assets")
    if not all(dict(row.get("interchange_checks") or {}).values()): gates.append("interchange")
    verified = _timestamp(row.get("verified_at")); now = datetime.now(timezone.utc).timestamp()
    if verified <= 0.0 or now - verified > max(0.0, float(max_age_seconds)): gates.append("freshness")
    expected = (
        playable_project_source_fingerprint(source_root)
        if source_fingerprint is None else source_fingerprint
    )
    if str(row.get("source_fingerprint") or "") != expected: gates.append("source_fingerprint")
    return {"valid": not gates, "gates": sorted(set(gates)), "age_seconds": max(0.0, now - verified) if verified > 0 else None,
            "source_fingerprint": expected}


def load_content_production_qualification(path: str | Path) -> dict[str, Any]:
    candidate = Path(path)
    if not candidate.is_file(): return {}
    try: value = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError): return {}
    return dict(value) if isinstance(value, dict) else {}


def _timestamp(value: Any) -> float:
    try: return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError): return 0.0


__all__ = ["CONTENT_PRODUCTION_QUALIFICATION_SCHEMA", "load_content_production_qualification", "qualify_content_production", "validate_content_production_qualification"]
