from __future__ import annotations

import pytest

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI


def _api(tmp_path):
    return TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3"))


def test_montage_evaluates_resolved_clip_timeline_and_local_time(tmp_path):
    api = _api(tmp_path)
    clip = api.create_animation_clip("Attack", duration_seconds=2.0, loop=False)
    montage = api.create_animation_production_asset("tc.animation_montage", "Combo", properties={
        "segments": [{"clip_asset_id": clip.asset_id, "slot": "UpperBody", "start_time": 0.5, "play_rate": 2.0}],
        "sections": [{"name": "Attack", "start_time": 0.5, "end_time": 1.5}],
    })
    result = api.execute_animation_production_asset(montage.asset_id, context={"time_seconds": 1.0})
    assert result["status"] == "playing"
    assert result["active_segment"]["clip_asset_id"] == clip.asset_id
    assert result["active_segment"]["local_time"] == 1.0
    assert result["duration_seconds"] == 1.5


def test_animation_notifies_emit_begin_active_and_end_phases(tmp_path):
    api = _api(tmp_path)
    track = api.create_animation_production_asset("tc.animation_event_track", "CombatNotifies", properties={
        "events": [{"name": "HitWindow", "time": 0.2, "duration": 0.3}, {"name": "Footstep", "time": 0.4}],
    })
    result = api.execute_animation_production_asset(track.asset_id, context={"previous_time_seconds": 0.1, "time_seconds": 0.55})
    assert [(row["name"], row["phase"]) for row in result["fired_events"]] == [
        ("HitWindow", "begin"), ("Footstep", "begin"), ("HitWindow", "end"),
    ]


def test_curve_and_trajectory_sampling_interpolate_authored_values(tmp_path):
    api = _api(tmp_path)
    curves = api.create_animation_production_asset("tc.curve_set", "LocomotionCurves", properties={
        "curves": [{"name": "Stride", "keys": [{"time": 0, "value": 0}, {"time": 1, "value": 2}]}],
    })
    trajectory = api.create_animation_production_asset("tc.motion_trajectory", "Path", properties={
        "samples": [
            {"time": 0, "position": [0, 0, 0], "facing": [0, 0, 1], "velocity": [0, 0, 1]},
            {"time": 1, "position": [2, 0, 0], "facing": [1, 0, 0], "velocity": [2, 0, 0]},
        ],
    })
    assert api.execute_animation_production_asset(curves.asset_id, context={"time_seconds": 0.25})["sampled_curves"]["Stride"] == 0.5
    assert api.execute_animation_production_asset(trajectory.asset_id, context={"time_seconds": 0.5})["sample"]["position"] == [1.0, 0.0, 0.0]


def test_root_motion_profile_masks_axes_and_pose_asset_blends(tmp_path):
    api = _api(tmp_path)
    root = api.create_animation_production_asset("tc.root_motion_profile", "PlanarRoot", properties={
        "mode": "extract", "translation_axes": [True, False, True], "rotation_axes": [False, True, False],
    })
    pose = api.create_animation_production_asset("tc.pose_asset", "Faces", properties={
        "skeleton_asset_id": "skeleton", "poses": [
            {"name": "Smile", "bones": {"jaw": {"x": 1.0}}},
            {"name": "Frown", "bones": {"jaw": {"x": -1.0}}},
        ],
    })
    root_result = api.execute_animation_production_asset(root.asset_id, context={"translation": [1, 2, 3], "rotation": [10, 20, 30]})
    assert root_result["root_motion"] == {"mode": "extract", "translation": [1.0, 0.0, 3.0], "rotation": [0.0, 20.0, 0.0]}
    pose_result = api.execute_animation_production_asset(pose.asset_id, context={"pose_weights": {"Smile": 0.75, "Frown": 0.25}})
    assert pose_result["blended_pose"]["jaw"]["x"] == 0.5


def test_motion_matching_search_honors_state_tag_and_stable_lowest_cost(tmp_path):
    api = _api(tmp_path)
    clip_a = api.create_animation_clip("Idle")
    clip_b = api.create_animation_clip("Run")
    database = api.create_animation_production_asset("tc.motion_matching_database", "HeroSearch", properties={
        "clip_asset_ids": [clip_a.asset_id, clip_b.asset_id],
        "state_tags": {"grounded": [clip_a.asset_id, clip_b.asset_id], "moving": [clip_b.asset_id]},
        "pose_entries": [
            {"clip_asset_id": clip_a.asset_id, "time_seconds": 0.0, "features": [0.0, 0.0]},
            {"clip_asset_id": clip_b.asset_id, "time_seconds": 0.2, "features": [4.0, 1.0]},
        ],
    })
    result = api.execute_animation_production_asset(database.asset_id, context={"state_tag": "moving", "query_features": [3.5, 1.0]})
    assert result["decision"]["clip_asset_id"] == clip_b.asset_id
    assert result["decision"]["pose_index"] == 0


def test_motion_matching_rejects_feature_cardinality_mismatch(tmp_path):
    api = _api(tmp_path)
    clip = api.create_animation_clip("Idle")
    database = api.create_animation_production_asset("tc.motion_matching_database", "BrokenSearch", properties={
        "clip_asset_ids": [clip.asset_id], "pose_entries": [{"clip_asset_id": clip.asset_id, "features": [0, 1]}],
    })
    with pytest.raises(ValueError, match="cardinality"):
        api.execute_animation_production_asset(database.asset_id, context={"query_features": [0]})


def test_animation_runtime_documents_fail_validation_before_cook(tmp_path):
    api = _api(tmp_path)
    clip = api.create_animation_clip("Idle")
    database = api.create_animation_production_asset("tc.motion_matching_database", "InvalidSearch", properties={
        "clip_asset_ids": [clip.asset_id], "pose_entries": [
            {"clip_asset_id": clip.asset_id, "features": [0, 1]},
            {"clip_asset_id": "missing", "features": [0]},
        ],
    })
    issues = api.validate_animation_production_asset(database.asset_id)
    assert {row["code"] for row in issues} >= {"motion_feature_cardinality", "motion_entry_clip"}


def test_animation_runtime_is_prompt_accessible():
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog, native_editor_operation_from_text,
    )
    operation = native_editor_operation_catalog()["native.execute_animation_production_asset"]
    assert operation.mutates_project is False
    assert native_editor_operation_from_text("Debug this animation montage at the current time") == "native.execute_animation_production_asset"


def test_animation_take_layers_and_additive_channels_execute(tmp_path):
    api = _api(tmp_path)
    skeleton = api.create_asset("tc.skeleton", "HeroSkeleton", properties={
        "bones": [{"name": "root", "parent": ""}],
    })
    base = api.create_animation_production_asset("tc.animation_take", "BaseTake", properties={
        "skeleton_asset_id": skeleton.asset_id, "frame_range": [0, 30], "sample_rate": 30.0,
        "channels": [{"name": "root.x", "keys": [{"frame": 0, "value": 0.0}, {"frame": 30, "value": 10.0}]}],
    })
    source = api.create_animation_production_asset("tc.animation_take", "SourceTake", properties={
        "skeleton_asset_id": skeleton.asset_id, "frame_range": [0, 30], "sample_rate": 30.0,
        "channels": [{"name": "root.x", "keys": [{"frame": 0, "value": 0.0}, {"frame": 30, "value": 14.0}]}],
    })
    additive = api.create_animation_production_asset("tc.additive_animation", "LeanAdditive", properties={
        "source_asset_id": source.asset_id, "base_asset_id": base.asset_id, "space": "local",
    })
    layers = api.create_animation_production_asset("tc.animation_layer_stack", "LayeredTake", properties={
        "skeleton_asset_id": skeleton.asset_id,
        "layers": [
            {"name": "Base", "asset_id": base.asset_id, "mode": "override", "weight": 1.0, "muted": False},
            {"name": "Lean", "asset_id": additive.asset_id, "mode": "additive", "weight": 0.5, "muted": False},
        ],
    })

    assert api.execute_animation_production_asset(base.asset_id, context={"time_seconds": 0.5})["sampled_channels"]["root.x"] == 5.0
    assert api.execute_animation_production_asset(additive.asset_id, context={"time_seconds": 0.5})["additive_channels"]["root.x"] == 2.0
    assert api.execute_animation_production_asset(layers.asset_id, context={"time_seconds": 0.5})["sampled_channels"]["root.x"] == 6.0
    assert {edge[0] for edge in api.database.dependency_edges(layers.asset_id)} == {base.asset_id, additive.asset_id, skeleton.asset_id}


def test_sync_markers_resolve_neighboring_markers_and_phase(tmp_path):
    api = _api(tmp_path)
    markers = api.create_animation_production_asset("tc.sync_marker_set", "WalkMarkers", properties={
        "markers": [
            {"name": "LeftPlant", "time": 0.0},
            {"name": "RightPlant", "time": 0.5},
            {"name": "LeftPlantEnd", "time": 1.0},
        ],
    })

    result = api.execute_animation_production_asset(markers.asset_id, context={"time_seconds": 0.25})
    assert result["previous_marker"]["name"] == "LeftPlant"
    assert result["next_marker"]["name"] == "RightPlant"
    assert result["phase"] == 0.5
