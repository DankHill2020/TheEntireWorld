import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from tech_connector.game_engine.assets.pose_cache_service import read_pose_cache

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.authoring.animation_learning_service import (
    bundled_temporal_model,
    predict_temporal_animation,
    run_onnx_temporal_inference,
    train_temporal_animation_model,
)


CONTROLS = ["hips", "spine", "hand_l", "hand_r", "foot_l", "foot_r", "neck", "head"]


def _pose(offset=0.0):
    return {
        "hips": [offset + 10.0, 1.0, 5.0],
        "spine": [offset + 10.0, 1.5, 5.0],
        "hand_l": [offset + 9.4, 1.4, 5.0],
        "hand_r": [offset + 10.6, 1.4, 5.0],
        "foot_l": [offset + 9.8, 0.0, 5.0],
        "foot_r": [offset + 10.2, 0.0, 5.0],
        "neck": [offset + 10.0, 1.8, 5.0],
        "head": [offset + 10.0, 2.0, 5.0],
    }


def test_bundled_model_is_qualified_hashed_and_licensed():
    receipt = bundled_temporal_model()
    manifest = receipt["manifest"]
    model_path = Path(receipt["model_path"])
    assert receipt["status"] == "qualified"
    assert manifest["qualified"] is True
    baseline = manifest.get("baseline_persistence_rmse_normalized", manifest.get("baseline_rmse_normalized"))
    assert manifest["validation_rmse_normalized"] < baseline * 0.95
    assert manifest["validation_split"] == "whole_clips_modulo_5_stratified_by_source"
    assert len(manifest["validation_clips"]) >= 35
    assert manifest["verified_clip_count"] >= 167
    assert manifest["attributions"]
    assert all(row.get("license") and row.get("credit") and row.get("url") for row in manifest["attributions"])
    assert hashlib.sha256(model_path.read_bytes()).hexdigest() == manifest["model_sha256"]
    assert "not general motion synthesis" in receipt["scope"]


def test_bundled_onnx_inference_is_finite_and_preserves_world_anchor():
    receipt = bundled_temporal_model()
    sample = receipt["manifest"]["qualification_sample_input"]
    anchor = [10.0, 1.0, 5.0]
    pose = {
        control: [sample[index * 3 + axis] + anchor[axis] for axis in range(3)]
        for index, control in enumerate(CONTROLS)
    }
    rotations = {
        control: sample[24 + index * 4:28 + index * 4]
        for index, control in enumerate(CONTROLS)
    }
    trajectory = [{"x": sample[56], "z": sample[57], "facing": sample[58]}]
    result = run_onnx_temporal_inference(
        receipt["model_path"], receipt["manifest"], pose=pose,
        rotations=rotations, style={}, trajectory=trajectory,
    )
    assert result["provider"] == "CPUExecutionProvider"
    assert set(result["pose"]) == set(CONTROLS)
    assert set(result["rotations"]) == set(CONTROLS)
    assert np.isfinite(np.asarray(list(result["pose"].values()))).all()
    assert np.linalg.norm(np.asarray(result["pose"]["hips"]) - np.asarray(anchor)) < 20.0
    assert np.linalg.norm(np.asarray(result["pose"]["head"]) - np.asarray(anchor)) < 200.0


def test_temporal_prediction_outside_training_distribution_falls_back_safely():
    examples = [
        {"source_id": "a", "pose": _pose(), "rotations": {}, "style": {}, "trajectory": []},
        {"source_id": "b", "pose": _pose(0.15), "rotations": {}, "style": {}, "trajectory": []},
    ]
    model = train_temporal_animation_model(examples)
    result = predict_temporal_animation(
        model, _pose(), {"hand_l": [9.5, 1.45, 5.0]},
        base_rotations={control: [0.0, 0.0, 0.0, 1.0] for control in CONTROLS},
        desired_trajectory=[{"x": 10.1, "z": 5.0, "facing": 0.0}],
        neural_model_path="bundled",
    )
    assert result["status"] == "predicted"
    assert result["inference"]["backend"] == "local_temporal_knn"
    assert result["inference"]["fallback_used"] is True
    assert "outside the bundled model's qualified distribution" in result["inference"]["diagnostic"]
    assert np.isfinite(np.asarray(list(result["candidate_pose"].values()))).all()


def test_editor_api_reports_the_same_verified_bundled_model():
    direct = bundled_temporal_model()
    public = TCEditorAPI.bundled_temporal_animation_model()
    assert public["manifest"]["model_sha256"] == direct["manifest"]["model_sha256"]
    assert Path(public["model_path"]).is_file()


def test_packaged_runtime_declares_onnx_dependencies():
    requirements = (
        Path(__file__).parents[1] / "packaging" / "requirements-runtime.txt"
    ).read_text(encoding="utf-8")
    assert "onnx>=" in requirements
    assert "onnxruntime>=" in requirements


def test_expanded_motion_corpus_is_licensed_hashed_and_source_diverse():
    library_path = (
        Path(__file__).parents[1] / "game_engine" / "assets" / "builtin"
        / "default_character" / "motions" / "library.json"
    )
    library = json.loads(library_path.read_text(encoding="utf-8"))
    assert library["corpus_summary"] == {
        "base_clip_count": 40, "added_clip_count": 127,
        "total_clip_count": 167, "added_prefix": "kaykit_",
    }
    assert len(library["attributions"]) == 4
    assert library["corpus_archives"][0]["sha256"] == "65882f31f905ad2e953819648a59287cdeab8f623908d5ef701971d3758be20f"
    assert "KayKit Character Animations by Kay Lousberg" in library["credit"]
    assert "kaykit_ranged_bow_release" in library["clips"]
    assert "kaykit_fishing_cast" in library["clips"]
    storage = library["pose_cache_storage"]
    assert storage["schema"] == "tech_connector.pose_cache.v1"
    assert storage["clip_count"] == 167
    assert storage["compressed_bytes"] < storage["uncompressed_bytes"] * 0.5
    assert storage["saved_bytes"] > 55_000_000
    for metadata in library["clips"].values():
        path = library_path.parent / metadata["file"]
        assert path.is_file()
        assert path.suffix == ".tcpc"
        assert hashlib.sha256(path.read_bytes()).hexdigest() == metadata["sha256"]
        payload = read_pose_cache(path, expected_sha256=metadata["uncompressed_sha256"])
        assert len(payload) == metadata["uncompressed_bytes"]
