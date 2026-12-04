"""Train and export Tech Connector's bundled John pose-completion ONNX model."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

import numpy as np


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tech_connector.game_engine.authoring.animation_production_ai_service import audit_motion_training_library
from tech_connector.game_engine.assets.pose_cache_service import read_pose_cache


SOURCE = ROOT / "tech_connector" / "game_engine" / "assets" / "builtin" / "default_character" / "motions"
OUTPUT = ROOT / "tech_connector" / "game_engine" / "assets" / "builtin" / "animation_ai"
CONTROL_JOINTS = {
    "hips": "john_version1_retarget:pelvis", "spine": "john_version1_retarget:spine5",
    "hand_l": "john_version1_retarget:l_hand", "hand_r": "john_version1_retarget:r_hand",
    "foot_l": "john_version1_retarget:l_ankle", "foot_r": "john_version1_retarget:r_ankle",
    "neck": "john_version1_retarget:neck2", "head": "john_version1_retarget:head1",
}


def _dataset(seed: int = 7127):
    library = json.loads((SOURCE / "library.json").read_text(encoding="utf-8"))
    audit = audit_motion_training_library(library, root=SOURCE)
    if not audit["qualified"]:
        raise RuntimeError("John motion corpus failed training audit: " + "; ".join(audit["issues"]))
    indices = [library["joint_names"].index(name) for name in CONTROL_JOINTS.values()]
    clips = []
    for clip_id, metadata in sorted(library["clips"].items()):
        raw = read_pose_cache(
            SOURCE / metadata["file"],
            expected_sha256=str(metadata.get("uncompressed_sha256") or metadata["sha256"]),
        )
        matrices = np.frombuffer(raw, dtype=np.float32).reshape((int(metadata["frames"]), len(library["joint_names"]), 4, 4))
        positions = matrices[:, indices, 3, :3].astype(np.float32)
        positions -= positions[:, :1, :]
        clips.append((clip_id, positions.reshape((len(positions), -1))))
    source_by_clip = {}
    for source_index, attribution in enumerate(library.get("attributions") or ()):
        for role in attribution.get("roles") or ():
            source_by_clip[str(role)] = f"source_{source_index}"
    grouped = {}
    for clip_id, _values in clips:
        grouped.setdefault(source_by_clip.get(clip_id, "unassigned"), []).append(clip_id)
    validation_ids = {
        clip_id for group in grouped.values()
        for index, clip_id in enumerate(sorted(group)) if index % 5 == 0
    }
    train = np.concatenate([values[::max(1, len(values) // 45)] for clip_id, values in clips if clip_id not in validation_ids])
    validation = np.concatenate([values[::max(1, len(values) // 45)] for clip_id, values in clips if clip_id in validation_ids])
    rng = np.random.default_rng(seed)
    return library, audit, train, validation, rng, sorted(validation_ids)


def train(*, steps: int = 900, hidden: int = 64, seed: int = 7127) -> dict:
    import onnx
    from onnx import TensorProto, helper, numpy_helper

    library, audit, train_values, validation_values, rng, validation_ids = _dataset(seed)
    mean = train_values.mean(axis=0).astype(np.float32)
    std = np.maximum(train_values.std(axis=0), 1.0e-3).astype(np.float32)
    targets = ((train_values - mean) / std).astype(np.float32)
    dimension = targets.shape[1]
    w1 = (rng.normal(0, 0.12, (dimension, hidden))).astype(np.float32); b1 = np.zeros(hidden, np.float32)
    w2 = (rng.normal(0, 0.08, (hidden, dimension))).astype(np.float32); b2 = np.zeros(dimension, np.float32)
    moments = [np.zeros_like(value) for value in (w1, b1, w2, b2)]; variances = [np.zeros_like(value) for value in (w1, b1, w2, b2)]
    batch_size = min(256, len(targets)); learning_rate = 0.004
    for step in range(1, steps + 1):
        indices = rng.integers(0, len(targets), batch_size); y = targets[indices]; x = y.copy()
        joint_mask = rng.random((batch_size, len(CONTROL_JOINTS))) < 0.28
        x.reshape((batch_size, len(CONTROL_JOINTS), 3))[joint_mask] = 0.0
        x += rng.normal(0, 0.035, x.shape).astype(np.float32)
        hidden_values = np.tanh(x @ w1 + b1); predicted = hidden_values @ w2 + b2
        delta = (predicted - y) * (2.0 / batch_size)
        gradients = [x.T @ ((delta @ w2.T) * (1.0 - hidden_values ** 2)), ((delta @ w2.T) * (1.0 - hidden_values ** 2)).sum(axis=0), hidden_values.T @ delta, delta.sum(axis=0)]
        parameters = [w1, b1, w2, b2]
        for i, (parameter, gradient) in enumerate(zip(parameters, gradients)):
            moments[i] = 0.9 * moments[i] + 0.1 * gradient
            variances[i] = 0.999 * variances[i] + 0.001 * gradient * gradient
            corrected_m = moments[i] / (1.0 - 0.9 ** step); corrected_v = variances[i] / (1.0 - 0.999 ** step)
            parameter -= learning_rate * corrected_m / (np.sqrt(corrected_v) + 1.0e-8)

    def corrupt(values, validation_seed):
        local = np.random.default_rng(validation_seed); normalized = ((values - mean) / std).astype(np.float32); corrupted = normalized.copy()
        mask = local.random((len(values), len(CONTROL_JOINTS))) < 0.28; corrupted.reshape((len(values), len(CONTROL_JOINTS), 3))[mask] = 0.0
        corrupted += local.normal(0, 0.035, corrupted.shape).astype(np.float32)
        return normalized, corrupted
    expected, validation_input = corrupt(validation_values, seed + 1)
    predicted = np.tanh(validation_input @ w1 + b1) @ w2 + b2
    baseline_rmse = float(np.sqrt(np.mean((validation_input - expected) ** 2)))
    validation_rmse = float(np.sqrt(np.mean((predicted - expected) ** 2)))

    OUTPUT.mkdir(parents=True, exist_ok=True); model_path = OUTPUT / "john_pose_completion.onnx"
    nodes = [
        helper.make_node("Sub", ["pose_features", "mean"], ["centered"]),
        helper.make_node("Div", ["centered", "std"], ["normalized"]),
        helper.make_node("MatMul", ["normalized", "w1"], ["hidden_linear"]),
        helper.make_node("Add", ["hidden_linear", "b1"], ["hidden_biased"]),
        helper.make_node("Tanh", ["hidden_biased"], ["hidden"]),
        helper.make_node("MatMul", ["hidden", "w2"], ["decoded_linear"]),
        helper.make_node("Add", ["decoded_linear", "b2"], ["decoded"]),
        helper.make_node("Mul", ["decoded", "std"], ["scaled"]),
        helper.make_node("Add", ["scaled", "mean"], ["pose_output"]),
    ]
    initializers = [numpy_helper.from_array(value, name) for name, value in (("mean", mean), ("std", std), ("w1", w1), ("b1", b1), ("w2", w2), ("b2", b2))]
    graph = helper.make_graph(nodes, "TC John Pose Completion", [helper.make_tensor_value_info("pose_features", TensorProto.FLOAT, [None, dimension])], [helper.make_tensor_value_info("pose_output", TensorProto.FLOAT, [None, dimension])], initializers)
    model = helper.make_model(graph, producer_name="Tech Connector", opset_imports=[helper.make_opsetid("", 18)])
    model.ir_version = 10; onnx.checker.check_model(model); onnx.save(model, model_path)
    model_hash = hashlib.sha256(model_path.read_bytes()).hexdigest()
    manifest = {
        "schema": "tech_connector.bundled_temporal_onnx.v1", "model": model_path.name,
        "model_sha256": model_hash, "input_name": "pose_features", "output_name": "pose_output",
        "controls": list(CONTROL_JOINTS), "rotation_controls": [], "style_channels": [], "trajectory_samples": 0,
        "anchor_control": "hips", "positions_relative_to_anchor": True,
        "feature_count": dimension, "hidden_units": hidden, "training_steps": steps, "seed": seed,
        "training_library": "John", "training_library_schema": library["schema"], "license": library["license"],
        "credit": library.get("credit", ""), "attributions": library.get("attributions", []),
        "source_sha256": library.get("source_sha256", ""), "verified_clip_count": len(audit["verified_clips"]),
        "validation_split": "whole_clips_modulo_5_stratified_by_source", "validation_clips": validation_ids,
        "baseline_rmse_normalized": baseline_rmse, "validation_rmse_normalized": validation_rmse,
        "qualified": validation_rmse < baseline_rmse * 0.9,
        "scope": "John-compatible eight-control pose completion; not a general temporal motion generator",
    }
    (OUTPUT / "john_pose_completion.manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    if not manifest["qualified"]:
        raise RuntimeError(f"Bundled model did not beat the masked-input baseline: {validation_rmse:.5f} >= {baseline_rmse:.5f}")
    return manifest


if __name__ == "__main__":
    result = train()
    print(json.dumps({key: result[key] for key in ("model_sha256", "baseline_rmse_normalized", "validation_rmse_normalized", "qualified")}, indent=2))
