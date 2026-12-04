"""Train the bundled next-frame position/quaternion ONNX animation model."""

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


def _quaternion(matrix: np.ndarray) -> np.ndarray:
    """Convert a possibly uniformly scaled 3x3 row-vector matrix to xyzw."""
    rows = matrix.astype(np.float64)
    rows /= np.maximum(np.linalg.norm(rows, axis=1, keepdims=True), 1.0e-12)
    # Polar cleanup prevents scale/shear noise from entering quaternion targets.
    u, _singular, vh = np.linalg.svd(rows)
    rotation = u @ vh
    if np.linalg.det(rotation) < 0.0:
        u[:, -1] *= -1.0
        rotation = u @ vh
    trace = float(np.trace(rotation))
    if trace > 0.0:
        s = np.sqrt(trace + 1.0) * 2.0
        q = np.array([
            (rotation[2, 1] - rotation[1, 2]) / s,
            (rotation[0, 2] - rotation[2, 0]) / s,
            (rotation[1, 0] - rotation[0, 1]) / s,
            0.25 * s,
        ])
    else:
        axis = int(np.argmax(np.diag(rotation)))
        if axis == 0:
            s = np.sqrt(1.0 + rotation[0, 0] - rotation[1, 1] - rotation[2, 2]) * 2.0
            q = np.array([0.25 * s, (rotation[0, 1] + rotation[1, 0]) / s,
                          (rotation[0, 2] + rotation[2, 0]) / s, (rotation[2, 1] - rotation[1, 2]) / s])
        elif axis == 1:
            s = np.sqrt(1.0 + rotation[1, 1] - rotation[0, 0] - rotation[2, 2]) * 2.0
            q = np.array([(rotation[0, 1] + rotation[1, 0]) / s, 0.25 * s,
                          (rotation[1, 2] + rotation[2, 1]) / s, (rotation[0, 2] - rotation[2, 0]) / s])
        else:
            s = np.sqrt(1.0 + rotation[2, 2] - rotation[0, 0] - rotation[1, 1]) * 2.0
            q = np.array([(rotation[0, 2] + rotation[2, 0]) / s,
                          (rotation[1, 2] + rotation[2, 1]) / s, 0.25 * s,
                          (rotation[1, 0] - rotation[0, 1]) / s])
    q /= max(np.linalg.norm(q), 1.0e-12)
    if q[3] < 0.0:
        q *= -1.0
    return q.astype(np.float32)


def _clip_features(matrices: np.ndarray, indices: list[int], horizon: int = 8):
    positions = matrices[:, indices, 3, :3].astype(np.float32)
    root = positions[:, :1, :].copy()
    relative = positions - root
    rotations = np.asarray([
        [_quaternion(matrices[frame, joint, :3, :3]) for joint in indices]
        for frame in range(len(matrices))
    ], dtype=np.float32)
    # Keep quaternion signs continuous before forming temporal pairs.
    for joint in range(rotations.shape[1]):
        for frame in range(1, len(rotations)):
            if float(np.dot(rotations[frame - 1, joint], rotations[frame, joint])) < 0.0:
                rotations[frame, joint] *= -1.0
    current = np.concatenate((relative[:-horizon].reshape((-1, 24)), rotations[:-horizon].reshape((-1, 32))), axis=1)
    target = np.concatenate((relative[horizon:].reshape((-1, 24)), rotations[horizon:].reshape((-1, 32))), axis=1)
    root_delta = root[horizon:, 0] - root[:-horizon, 0]
    trajectory = np.stack((root_delta[:, 0], root_delta[:, 2], np.zeros(len(root_delta), np.float32)), axis=1)
    return np.concatenate((current, trajectory), axis=1), target


def _dataset(seed: int):
    library = json.loads((SOURCE / "library.json").read_text(encoding="utf-8"))
    audit = audit_motion_training_library(library, root=SOURCE)
    if not audit["qualified"]:
        raise RuntimeError("John motion corpus failed training audit: " + "; ".join(audit["issues"]))
    indices = [library["joint_names"].index(name) for name in CONTROL_JOINTS.values()]
    clips = []
    for clip_id, metadata in sorted(library["clips"].items()):
        raw = np.frombuffer(
            read_pose_cache(
                SOURCE / metadata["file"],
                expected_sha256=str(metadata.get("uncompressed_sha256") or metadata["sha256"]),
            ),
            dtype=np.float32,
        )
        matrices = raw.reshape((int(metadata["frames"]), len(library["joint_names"]), 4, 4))
        inputs, targets = _clip_features(matrices, indices)
        stride = max(1, len(inputs) // 90)
        clips.append((clip_id, inputs[::stride], targets[::stride]))
    source_by_clip = {}
    for source_index, attribution in enumerate(library.get("attributions") or ()):
        for role in attribution.get("roles") or ():
            source_by_clip[str(role)] = f"source_{source_index}"
    grouped = {}
    for clip_id, _x, _y in clips:
        grouped.setdefault(source_by_clip.get(clip_id, "unassigned"), []).append(clip_id)
    validation_ids = {
        clip_id for group in grouped.values()
        for index, clip_id in enumerate(sorted(group)) if index % 5 == 0
    }
    train_x = np.concatenate([x for clip_id, x, _y in clips if clip_id not in validation_ids])
    train_y = np.concatenate([y for clip_id, _x, y in clips if clip_id not in validation_ids])
    valid_x = np.concatenate([x for clip_id, x, _y in clips if clip_id in validation_ids])
    valid_y = np.concatenate([y for clip_id, _x, y in clips if clip_id in validation_ids])
    return library, audit, train_x, train_y, valid_x, valid_y, sorted(validation_ids), np.random.default_rng(seed)


def train(*, steps: int = 1400, hidden: int = 96, seed: int = 9137) -> dict:
    import onnx
    from onnx import TensorProto, helper, numpy_helper

    library, audit, train_x, train_y, valid_x, valid_y, validation_ids, rng = _dataset(seed)
    input_mean = train_x.mean(axis=0).astype(np.float32)
    input_std = np.maximum(train_x.std(axis=0), 1.0e-4).astype(np.float32)
    output_mean = train_y.mean(axis=0).astype(np.float32)
    output_std = np.maximum(train_y.std(axis=0), 1.0e-4).astype(np.float32)
    train_delta = train_y - train_x[:, :56]
    delta_mean = train_delta.mean(axis=0).astype(np.float32)
    delta_std = np.maximum(train_delta.std(axis=0), 1.0e-5).astype(np.float32)
    x = ((train_x - input_mean) / input_std).astype(np.float32)
    y = ((train_delta - delta_mean) / delta_std).astype(np.float32)
    w1 = rng.normal(0, 0.10, (x.shape[1], hidden)).astype(np.float32)
    b1 = np.zeros(hidden, np.float32)
    w2 = rng.normal(0, 0.07, (hidden, y.shape[1])).astype(np.float32)
    b2 = np.zeros(y.shape[1], np.float32)
    parameters = [w1, b1, w2, b2]
    moments = [np.zeros_like(value) for value in parameters]
    variances = [np.zeros_like(value) for value in parameters]
    batch_size = min(320, len(x))
    for step in range(1, steps + 1):
        rows = rng.integers(0, len(x), batch_size)
        batch_x, batch_y = x[rows].copy(), y[rows]
        joint_mask = rng.random((batch_size, len(CONTROL_JOINTS))) < 0.18
        position_view = batch_x[:, :24].reshape((batch_size, len(CONTROL_JOINTS), 3))
        position_view[joint_mask] = 0.0
        batch_x[:, :56] += rng.normal(0, 0.018, batch_x[:, :56].shape).astype(np.float32)
        hidden_values = np.tanh(batch_x @ w1 + b1)
        prediction = hidden_values @ w2 + b2
        delta = (prediction - batch_y) * (2.0 / batch_size)
        hidden_delta = (delta @ w2.T) * (1.0 - hidden_values ** 2)
        gradients = [batch_x.T @ hidden_delta, hidden_delta.sum(axis=0), hidden_values.T @ delta, delta.sum(axis=0)]
        for index, (parameter, gradient) in enumerate(zip(parameters, gradients)):
            moments[index] = 0.9 * moments[index] + 0.1 * gradient
            variances[index] = 0.999 * variances[index] + 0.001 * gradient * gradient
            parameter -= 0.0025 * (moments[index] / (1.0 - 0.9 ** step)) / (
                np.sqrt(variances[index] / (1.0 - 0.999 ** step)) + 1.0e-8
            )

    normalized_valid = ((valid_x - input_mean) / input_std).astype(np.float32)
    expected = ((valid_y - output_mean) / output_std).astype(np.float32)
    local_rng = np.random.default_rng(seed + 1)
    mask = local_rng.random((len(valid_x), len(CONTROL_JOINTS))) < 0.18
    normalized_valid[:, :24].reshape((-1, len(CONTROL_JOINTS), 3))[mask] = 0.0
    normalized_valid[:, :56] += local_rng.normal(0, 0.018, normalized_valid[:, :56].shape).astype(np.float32)
    predicted_delta = (np.tanh(normalized_valid @ w1 + b1) @ w2 + b2) * delta_std + delta_mean
    predicted_future = valid_x[:, :56] + predicted_delta
    predicted = ((predicted_future - output_mean) / output_std).astype(np.float32)
    # Persistence is the honest temporal baseline: current pose predicts the future pose.
    current_output = np.concatenate((valid_x[:, :24], valid_x[:, 24:56]), axis=1)
    persistence = ((current_output - output_mean) / output_std).astype(np.float32)
    baseline_rmse = float(np.sqrt(np.mean((persistence - expected) ** 2)))
    validation_rmse = float(np.sqrt(np.mean((predicted - expected) ** 2)))
    position_rmse = float(np.sqrt(np.mean((predicted[:, :24] - expected[:, :24]) ** 2)))
    rotation_rmse = float(np.sqrt(np.mean((predicted[:, 24:] - expected[:, 24:]) ** 2)))

    OUTPUT.mkdir(parents=True, exist_ok=True)
    model_path = OUTPUT / "john_temporal_rotation.onnx"
    arrays = (("input_mean", input_mean), ("input_std", input_std), ("delta_mean", delta_mean),
              ("delta_std", delta_std), ("w1", w1), ("b1", b1), ("w2", w2), ("b2", b2),
              ("slice_starts", np.asarray([0], dtype=np.int64)),
              ("slice_ends", np.asarray([56], dtype=np.int64)),
              ("slice_axes", np.asarray([1], dtype=np.int64)),
              ("slice_steps", np.asarray([1], dtype=np.int64)))
    nodes = [
        helper.make_node("Sub", ["animation_features", "input_mean"], ["centered"]),
        helper.make_node("Div", ["centered", "input_std"], ["normalized"]),
        helper.make_node("MatMul", ["normalized", "w1"], ["hidden_linear"]),
        helper.make_node("Add", ["hidden_linear", "b1"], ["hidden_biased"]),
        helper.make_node("Tanh", ["hidden_biased"], ["hidden"]),
        helper.make_node("MatMul", ["hidden", "w2"], ["decoded_linear"]),
        helper.make_node("Add", ["decoded_linear", "b2"], ["decoded"]),
        helper.make_node("Mul", ["decoded", "delta_std"], ["scaled_delta"]),
        helper.make_node("Add", ["scaled_delta", "delta_mean"], ["motion_delta"]),
        helper.make_node("Slice", ["animation_features", "slice_starts", "slice_ends", "slice_axes", "slice_steps"], ["current_pose"]),
        helper.make_node("Add", ["current_pose", "motion_delta"], ["animation_output"]),
    ]
    graph = helper.make_graph(
        nodes, "TC John Temporal Rotation",
        [helper.make_tensor_value_info("animation_features", TensorProto.FLOAT, [None, train_x.shape[1]])],
        [helper.make_tensor_value_info("animation_output", TensorProto.FLOAT, [None, train_y.shape[1]])],
        [numpy_helper.from_array(value, name) for name, value in arrays],
    )
    model = helper.make_model(graph, producer_name="Tech Connector", opset_imports=[helper.make_opsetid("", 18)])
    model.ir_version = 10
    onnx.checker.check_model(model)
    onnx.save(model, model_path)
    manifest = {
        "schema": "tech_connector.bundled_temporal_onnx.v1", "model": model_path.name,
        "model_sha256": hashlib.sha256(model_path.read_bytes()).hexdigest(),
        "input_name": "animation_features", "output_name": "animation_output",
        "controls": list(CONTROL_JOINTS), "rotation_controls": list(CONTROL_JOINTS),
        "style_channels": [], "trajectory_samples": 1, "anchor_control": "hips",
        "positions_relative_to_anchor": True, "prediction_horizon_frames": 8,
        "feature_count": int(train_x.shape[1]), "output_count": int(train_y.shape[1]),
        "hidden_units": hidden, "training_steps": steps, "seed": seed,
        "input_feature_mean": input_mean.tolist(), "input_feature_std": input_std.tolist(),
        "maximum_input_zscore": 12.0,
        "qualification_sample_input": valid_x[0].tolist(),
        "training_library": "John", "training_library_schema": library["schema"],
        "license": library["license"], "credit": library.get("credit", ""),
        "attributions": library.get("attributions", []), "source_sha256": library.get("source_sha256", ""),
        "verified_clip_count": len(audit["verified_clips"]),
        "validation_split": "whole_clips_modulo_5_stratified_by_source",
        "validation_clips": validation_ids, "baseline_persistence_rmse_normalized": baseline_rmse,
        "validation_rmse_normalized": validation_rmse, "position_rmse_normalized": position_rmse,
        "rotation_rmse_normalized": rotation_rmse,
        "qualified": validation_rmse < baseline_rmse * 0.95,
        "capabilities": ["next_frame_prediction", "translation", "quaternion_rotation", "root_trajectory"],
        "scope": "John-compatible eight-control eight-frame temporal prediction with quaternion rotations; not general motion synthesis",
    }
    manifest_path = OUTPUT / "john_temporal_rotation.manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    if not manifest["qualified"]:
        raise RuntimeError(f"Temporal model did not beat persistence: {validation_rmse:.5f} >= {baseline_rmse:.5f}")
    return manifest


if __name__ == "__main__":
    result = train()
    print(json.dumps({key: result[key] for key in (
        "model_sha256", "baseline_persistence_rmse_normalized", "validation_rmse_normalized",
        "position_rmse_normalized", "rotation_rmse_normalized", "qualified",
    )}, indent=2))
