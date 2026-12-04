"""Local example-based pose completion and contact-aware inbetweening.

This module intentionally uses an inspectable nearest-neighbour model.  It is
genuinely data-driven, runs without a cloud dependency, and can later be
replaced by an ONNX temporal model without changing the assistant transaction.
"""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

from tech_connector.game_engine.authoring.animation_assistant_service import (
    PinnedControl,
    pose_fingerprint,
    preview_assisted_pose,
)
from tech_connector.game_engine.authoring.tc_animation_take_service import (
    add_animation_layer,
    set_keyframe,
)


ANIMATION_LEARNING_SCHEMA = "tech_connector.animation_learning.v1"
TEMPORAL_ANIMATION_SCHEMA = "tech_connector.animation_temporal_learning.v2"
BUNDLED_TEMPORAL_ONNX_SCHEMA = "tech_connector.bundled_temporal_onnx.v1"
Vector3 = tuple[float, float, float]
Quaternion = tuple[float, float, float, float]


def bundled_temporal_model() -> dict[str, Any]:
    """Return the qualified bundled ONNX model after verifying its content hash.

    The small bundled model is intentionally scoped to John-compatible
    eight-control pose completion.  A missing, modified, or unqualified model
    fails closed so callers can use the deterministic temporal fallback.
    """
    root = Path(__file__).resolve().parents[1] / "assets" / "builtin" / "animation_ai"
    manifest_path = root / "john_temporal_rotation.manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError("The bundled animation model manifest is not installed.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if str(manifest.get("schema") or "") != BUNDLED_TEMPORAL_ONNX_SCHEMA:
        raise ValueError("The bundled animation model manifest has an unsupported schema.")
    if manifest.get("qualified") is not True:
        raise RuntimeError("The bundled animation model did not pass held-out qualification.")
    model_path = (root / str(manifest.get("model") or "")).resolve()
    if model_path.parent != root.resolve() or not model_path.is_file():
        raise FileNotFoundError("The bundled animation model file is not installed.")
    actual_hash = hashlib.sha256(model_path.read_bytes()).hexdigest()
    if actual_hash != str(manifest.get("model_sha256") or ""):
        raise RuntimeError("The bundled animation model hash does not match its reviewed manifest.")
    return {
        "status": "qualified", "model_path": str(model_path),
        "manifest_path": str(manifest_path), "manifest": manifest,
        "scope": str(manifest.get("scope") or ""),
    }


def train_animation_learning_model(
    pose_examples: Sequence[Mapping[str, Sequence[float]]],
    *,
    motion_examples: Sequence[Sequence[Mapping[str, Sequence[float]]]] = (),
    anchor_control: str = "hips",
    style: str = "general",
) -> dict[str, Any]:
    """Fit a portable local pose prior and timing profile from approved work."""
    if len(pose_examples) < 2:
        raise ValueError("Animation learning needs at least two approved pose examples.")
    normalized_examples = []
    controls: set[str] = set()
    for raw_pose in pose_examples:
        pose = _pose(raw_pose)
        if not pose:
            raise ValueError("Animation learning examples cannot be empty.")
        anchor = pose.get(anchor_control, (0.0, 0.0, 0.0))
        normalized = {control: list(_sub(position, anchor)) for control, position in pose.items()}
        normalized_examples.append(normalized)
        controls.update(normalized)
    timing_curves = [_motion_progress(sequence) for sequence in motion_examples if len(sequence) >= 2]
    timing_profile = _average_resampled_curves(timing_curves, 17) if timing_curves else [
        _smoothstep(index / 16.0) for index in range(17)
    ]
    model_core = {
        "schema": ANIMATION_LEARNING_SCHEMA,
        "kind": "local_knn_pose_and_timing",
        "style": str(style or "general"),
        "anchor_control": str(anchor_control or "hips"),
        "controls": sorted(controls),
        "pose_examples": normalized_examples,
        "timing_profile": timing_profile,
        "pose_example_count": len(normalized_examples),
        "motion_example_count": len(timing_curves),
    }
    digest = hashlib.sha256(
        json.dumps(model_core, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return {**model_core, "model_id": f"anim_local_{digest[:16]}", "training_fingerprint": digest}


def predict_learned_pose(
    model: Mapping[str, Any],
    base_pose: Mapping[str, Sequence[float]],
    sparse_targets: Mapping[str, Sequence[float]],
    *,
    locked_controls: Sequence[str] = (),
    strength: float = 0.8,
    neighbors: int = 4,
) -> dict[str, Any]:
    """Complete a pose from sparse targets using approved example poses."""
    _validate_model(model)
    base = _pose(base_pose)
    targets = _pose(sparse_targets)
    if not targets:
        raise ValueError("Learned pose completion requires at least one target control.")
    anchor_id = str(model.get("anchor_control") or "hips")
    anchor = targets.get(anchor_id, base.get(anchor_id, (0.0, 0.0, 0.0)))
    relative_targets = {control: _sub(position, anchor) for control, position in targets.items()}
    ranked = []
    for index, example in enumerate(model.get("pose_examples") or ()):
        squared = []
        for control, target in relative_targets.items():
            if control not in example:
                continue
            delta = _sub(_vec3(example[control]), target)
            squared.append(sum(value * value for value in delta))
        if squared:
            ranked.append((math.sqrt(sum(squared) / len(squared)), index, example))
    if not ranked:
        raise ValueError("The model has no controls matching the requested pose targets.")
    selected = sorted(ranked, key=lambda row: (row[0], row[1]))[:max(1, int(neighbors))]
    weights = [1.0 / max(1.0e-6, row[0]) for row in selected]
    weight_total = sum(weights)
    locked = {str(value) for value in locked_controls}
    blend = max(0.0, min(1.0, float(strength)))
    candidate = dict(base)
    for control in model.get("controls") or ():
        control_id = str(control)
        values = [(_vec3(row[2][control_id]), weights[i]) for i, row in enumerate(selected)
                  if control_id in row[2]]
        if not values:
            continue
        learned_relative = tuple(
            sum(position[axis] * weight for position, weight in values)
            / sum(weight for _position, weight in values)
            for axis in range(3)
        )
        learned = _add(anchor, learned_relative)  # type: ignore[arg-type]
        if control_id in base:
            candidate[control_id] = _lerp(base[control_id], learned, blend)
        else:
            candidate[control_id] = learned
    for control in locked:
        if control in base:
            candidate[control] = base[control]
    candidate.update(targets)
    nearest_distance = selected[0][0]
    confidence = 1.0 / (1.0 + nearest_distance)
    return {
        "schema": ANIMATION_LEARNING_SCHEMA,
        "model_id": str(model.get("model_id") or ""),
        "status": "predicted",
        "candidate_pose": {key: list(value) for key, value in candidate.items()},
        "target_controls": sorted(targets), "locked_controls": sorted(locked),
        "neighbors_used": len(selected), "nearest_example_distance": nearest_distance,
        "confidence": confidence,
        "source_pose_hash": pose_fingerprint(base),
    }


def preview_learned_assisted_pose(
    model: Mapping[str, Any],
    base_pose: Mapping[str, Sequence[float]],
    sparse_targets: Mapping[str, Sequence[float]],
    *,
    pins: Sequence[PinnedControl | Mapping[str, Any]] = (),
    chains: Sequence[Mapping[str, Any]] = (),
    locked_controls: Sequence[str] = (),
    pelvis_control: str = "",
    strength: float = 0.8,
    neighbors: int = 4,
    masses: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """Pass a learned proposal through the deterministic safety solver."""
    prediction = predict_learned_pose(
        model, base_pose, sparse_targets, locked_controls=locked_controls,
        strength=strength, neighbors=neighbors,
    )
    base = _pose(base_pose)
    proposal = _pose(prediction["candidate_pose"])
    learned_pins = [
        {"control_id": control, "target": list(position), "weight": 1.0}
        for control, position in proposal.items()
        if control in base and _distance(base[control], position) > 1.0e-7
    ]
    deterministic = preview_assisted_pose(
        base, pins=(*learned_pins, *pins), chains=chains, masses=masses,
        pelvis_control=pelvis_control, balance=1.0,
    )
    deterministic["learning"] = {
        key: prediction[key] for key in (
            "model_id", "confidence", "neighbors_used", "nearest_example_distance",
            "target_controls", "locked_controls",
        )
    }
    deterministic["proposal_kind"] = "learned_pose_completion"
    return deterministic


def generate_learned_inbetweens(
    model: Mapping[str, Any],
    start_pose: Mapping[str, Sequence[float]],
    end_pose: Mapping[str, Sequence[float]],
    *,
    frame_count: int,
    contact_holds: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Generate style-timed inbetweens with explicit planted-contact holds."""
    _validate_model(model)
    if int(frame_count) < 2 or int(frame_count) > 240:
        raise ValueError("Inbetweening frame_count must be between 2 and 240.")
    start, end = _pose(start_pose), _pose(end_pose)
    controls = sorted(set(start) & set(end))
    if not controls:
        raise ValueError("Inbetween poses do not share any controls.")
    timing = [float(value) for value in model.get("timing_profile") or (0.0, 1.0)]
    holds = dict(contact_holds or {})
    frames = []
    for index in range(int(frame_count)):
        linear = index / max(1, int(frame_count) - 1)
        alpha = _sample_curve(timing, linear)
        pose = {}
        for control in controls:
            control_alpha = alpha
            hold = holds.get(control)
            if isinstance(hold, Mapping):
                until = max(0.0, min(0.99, float(hold.get("until", 0.0))))
                if str(hold.get("hold") or "start").casefold() == "start":
                    control_alpha = 0.0 if linear <= until else (linear - until) / (1.0 - until)
                elif str(hold.get("hold") or "").casefold() == "end":
                    start_at = max(0.01, min(1.0, float(hold.get("from", until or 0.5))))
                    control_alpha = 1.0 if linear >= start_at else linear / start_at
            pose[control] = list(_lerp(start[control], end[control], control_alpha))
        frames.append({"frame_index": index, "normalized_time": linear, "style_alpha": alpha, "pose": pose})
    return {
        "schema": ANIMATION_LEARNING_SCHEMA,
        "model_id": str(model.get("model_id") or ""),
        "status": "generated", "style": str(model.get("style") or "general"),
        "frames": frames, "frame_count": len(frames),
        "contact_holds": holds,
        "source_start_hash": pose_fingerprint(start),
        "source_end_hash": pose_fingerprint(end),
    }


def apply_learned_inbetweens(
    graph: Any,
    take_id: str,
    generation: Mapping[str, Any],
    *,
    start_frame: int,
    current_start_pose: Mapping[str, Sequence[float]],
    current_end_pose: Mapping[str, Sequence[float]],
    layer_name: str = "AI Inbetweening",
) -> dict[str, Any]:
    """Atomically write reviewed generated frames to a new override layer."""
    if str(generation.get("schema") or "") != ANIMATION_LEARNING_SCHEMA:
        raise ValueError("Unsupported animation inbetween generation.")
    if str(generation.get("status") or "") != "generated":
        raise ValueError("Animation inbetweens have not been generated successfully.")
    if pose_fingerprint(current_start_pose) != str(generation.get("source_start_hash") or ""):
        raise RuntimeError("The starting pose changed after inbetween preview; generate it again.")
    if pose_fingerprint(current_end_pose) != str(generation.get("source_end_hash") or ""):
        raise RuntimeError("The ending pose changed after inbetween preview; generate it again.")
    take = graph.animation.get(str(take_id))
    if not isinstance(take, dict):
        raise KeyError(f"Unknown animation take: {take_id}")
    before_animation = deepcopy(graph.animation)
    resolved_layer = _unique_layer_name(take, layer_name)
    try:
        add_animation_layer(graph, take_id, resolved_layer, weight=1.0, additive=False)
        key_count = 0
        for generated_frame in generation.get("frames") or ():
            frame = int(start_frame) + int(generated_frame.get("frame_index", 0))
            for control_id, position in dict(generated_frame.get("pose") or {}).items():
                if str(control_id) not in graph.nodes:
                    raise KeyError(f"Animation control no longer exists: {control_id}")
                for axis, value in zip("XYZ", _vec3(position)):
                    set_keyframe(
                        graph, take_id, str(control_id), f"translate{axis}", frame, value,
                        layer=resolved_layer, interpolation="auto",
                    )
                    key_count += 1
    except Exception:
        graph.animation = before_animation
        raise
    return {
        "schema": ANIMATION_LEARNING_SCHEMA,
        "status": "applied", "model_id": str(generation.get("model_id") or ""),
        "take_id": str(take_id), "layer": resolved_layer,
        "start_frame": int(start_frame), "frame_count": int(generation.get("frame_count", 0)),
        "key_count": key_count, "undo_snapshot": before_animation,
    }


def train_temporal_animation_model(
    examples: Sequence[Mapping[str, Any]], *, anchor_control: str = "hips",
    timing_profile: Sequence[float] = (),
) -> dict[str, Any]:
    """Train an inspectable rotation/style/trajectory-aware local motion model.

    Every example may contain ``pose``, ``rotations`` (xyzw quaternions),
    ``style`` weights, a future ``trajectory`` and named ``contacts``.  The
    serialized result is deliberately portable and deterministic.
    """
    if len(examples) < 2:
        raise ValueError("Temporal animation learning needs at least two approved examples.")
    learned: list[dict[str, Any]] = []
    controls: set[str] = set(); rotation_controls: set[str] = set(); styles: set[str] = set()
    for index, raw in enumerate(examples):
        pose = _pose(dict(raw.get("pose") or {}))
        if not pose:
            raise ValueError(f"Temporal example {index} has no pose controls.")
        anchor = pose.get(anchor_control, (0.0, 0.0, 0.0))
        rotations = {str(key): _quat(value) for key, value in dict(raw.get("rotations") or {}).items()}
        style = {str(key): max(0.0, float(value)) for key, value in dict(raw.get("style") or {}).items()}
        trajectory = _trajectory(raw.get("trajectory") or (), anchor)
        learned.append({
            "pose": {key: list(_sub(value, anchor)) for key, value in pose.items()},
            "rotations": {key: list(value) for key, value in rotations.items()},
            "style": style, "trajectory": trajectory,
            "contacts": sorted({str(value) for value in raw.get("contacts") or ()}),
            "source_id": str(raw.get("source_id") or f"example_{index + 1}"),
        })
        controls.update(pose); rotation_controls.update(rotations); styles.update(style)
    timing = [float(value) for value in timing_profile] if timing_profile else [_smoothstep(i / 16.0) for i in range(17)]
    if len(timing) < 2 or any(not math.isfinite(value) for value in timing):
        raise ValueError("Temporal timing profile must contain at least two finite values.")
    core = {
        "schema": TEMPORAL_ANIMATION_SCHEMA, "kind": "local_temporal_knn",
        "anchor_control": str(anchor_control), "controls": sorted(controls),
        "rotation_controls": sorted(rotation_controls), "style_channels": sorted(styles),
        "examples": learned, "timing_profile": timing,
        "capabilities": ["translation", "quaternion", "style", "trajectory", "contacts"],
    }
    digest = hashlib.sha256(json.dumps(core, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {**core, "model_id": f"anim_temporal_{digest[:16]}", "training_fingerprint": digest}


def predict_temporal_animation(
    model: Mapping[str, Any], base_pose: Mapping[str, Sequence[float]],
    sparse_targets: Mapping[str, Sequence[float]], *,
    base_rotations: Mapping[str, Sequence[float]] | None = None,
    rotation_targets: Mapping[str, Sequence[float]] | None = None,
    desired_style: Mapping[str, float] | None = None,
    desired_trajectory: Sequence[Mapping[str, Any] | Sequence[float]] = (),
    environment_colliders: Sequence[Mapping[str, Any]] = (),
    control_radii: Mapping[str, float] | None = None,
    locked_controls: Sequence[str] = (), neighbors: int = 4, strength: float = 1.0,
    neural_model_path: str | Path | None = None,
    neural_manifest: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Predict a full transform pose with optional ONNX inference and safe fallback."""
    _validate_temporal_model(model)
    base, targets = _pose(base_pose), _pose(sparse_targets)
    base_q = {str(key): _quat(value) for key, value in dict(base_rotations or {}).items()}
    target_q = {str(key): _quat(value) for key, value in dict(rotation_targets or {}).items()}
    if not targets and not target_q and not desired_trajectory:
        raise ValueError("Temporal prediction needs a pose, rotation, or trajectory target.")
    anchor_id = str(model.get("anchor_control") or "hips")
    anchor = targets.get(anchor_id, base.get(anchor_id, (0.0, 0.0, 0.0)))
    relative = {key: _sub(value, anchor) for key, value in targets.items()}
    style = {str(key): max(0.0, float(value)) for key, value in dict(desired_style or {}).items()}
    trajectory = _trajectory(desired_trajectory, anchor)
    ranked: list[tuple[float, int, Mapping[str, Any], dict[str, float]]] = []
    for index, example in enumerate(model.get("examples") or ()):
        components = _temporal_distance(example, relative, target_q, style, trajectory)
        if components["matched_features"]:
            ranked.append((components["total"], index, example, components))
    if not ranked:
        raise ValueError("No learned temporal example matches the requested controls or trajectory.")
    selected = sorted(ranked, key=lambda row: (row[0], row[1]))[:max(1, int(neighbors))]
    weights = [1.0 / max(1.0e-5, row[0]) for row in selected]
    blend = max(0.0, min(1.0, float(strength))); locked = {str(value) for value in locked_controls}
    candidate = dict(base); candidate_q = dict(base_q)
    for control in model.get("controls") or ():
        values = [(_vec3(row[2]["pose"][control]), weights[i]) for i, row in enumerate(selected) if control in row[2]["pose"]]
        if values and control not in locked:
            learned = _add(anchor, _weighted_vec3(values))
            candidate[control] = _lerp(base.get(control, learned), learned, blend)
    for control in model.get("rotation_controls") or ():
        values = [(_quat(row[2]["rotations"][control]), weights[i]) for i, row in enumerate(selected) if control in row[2]["rotations"]]
        if values and control not in locked:
            learned_q = _weighted_quaternion(values)
            candidate_q[control] = _slerp(base_q.get(control, learned_q), learned_q, blend)
    candidate.update(targets); candidate_q.update(target_q)
    collision = solve_environment_pose_collisions(
        candidate, environment_colliders, control_radii=control_radii,
        locked_controls=locked,
    )
    candidate = _pose(collision["pose"])
    inference = {"backend": "local_temporal_knn", "fallback_used": False, "diagnostic": ""}
    if neural_model_path:
        try:
            if str(neural_model_path).casefold() == "bundled":
                bundled = bundled_temporal_model()
                neural_model_path = bundled["model_path"]
                neural_manifest = bundled["manifest"]
            neural = run_onnx_temporal_inference(
                neural_model_path, neural_manifest or {},
                pose=candidate, rotations=candidate_q, style=style, trajectory=trajectory,
            )
            candidate.update(_pose(neural.get("pose") or {}))
            candidate_q.update({str(key): _quat(value) for key, value in dict(neural.get("rotations") or {}).items()})
            inference["backend"] = "onnxruntime"
        except Exception as exc:
            inference.update({"fallback_used": True, "diagnostic": str(exc)})
    return {
        "schema": TEMPORAL_ANIMATION_SCHEMA, "model_id": str(model.get("model_id") or ""),
        "status": "predicted", "candidate_pose": {key: list(value) for key, value in candidate.items()},
        "candidate_rotations": {key: list(value) for key, value in candidate_q.items()},
        "confidence": 1.0 / (1.0 + selected[0][0]), "neighbors_used": len(selected),
        "nearest_example_distance": selected[0][0], "distance_breakdown": selected[0][3],
        "selected_examples": [str(row[2].get("source_id") or row[1]) for row in selected],
        "collision_solve": collision, "inference": inference,
        "source_pose_hash": pose_fingerprint(base),
    }


def generate_temporal_animation(
    model: Mapping[str, Any], start_pose: Mapping[str, Sequence[float]],
    end_pose: Mapping[str, Sequence[float]], *, frame_count: int,
    start_rotations: Mapping[str, Sequence[float]] | None = None,
    end_rotations: Mapping[str, Sequence[float]] | None = None,
    trajectory: Sequence[Mapping[str, Any] | Sequence[float]] = (),
    root_control: str = "hips", contact_holds: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Generate position, quaternion, trajectory and contact-aware animation frames."""
    _validate_temporal_model(model)
    if frame_count < 2 or frame_count > 480:
        raise ValueError("Temporal generation frame_count must be between 2 and 480.")
    start, end = _pose(start_pose), _pose(end_pose)
    start_q = {str(key): _quat(value) for key, value in dict(start_rotations or {}).items()}
    end_q = {str(key): _quat(value) for key, value in dict(end_rotations or {}).items()}
    controls = sorted(set(start) & set(end)); rotation_controls = sorted(set(start_q) & set(end_q))
    timing = [float(value) for value in model.get("timing_profile") or (0.0, 1.0)]
    path = _trajectory(trajectory, (0.0, 0.0, 0.0)); holds = dict(contact_holds or {})
    frames = []
    for index in range(frame_count):
        linear = index / (frame_count - 1); alpha = _sample_curve(timing, linear)
        pose = {}
        for control in controls:
            control_alpha = _contact_alpha(linear, alpha, holds.get(control))
            pose[control] = list(_lerp(start[control], end[control], control_alpha))
        if path and root_control in pose:
            path_sample = _sample_trajectory(path, linear)
            pose[root_control][0] = path_sample["x"]; pose[root_control][2] = path_sample["z"]
        rotations = {control: list(_slerp(start_q[control], end_q[control], alpha)) for control in rotation_controls}
        frames.append({"frame_index": index, "normalized_time": linear, "style_alpha": alpha, "pose": pose, "rotations": rotations})
    return {
        "schema": TEMPORAL_ANIMATION_SCHEMA, "model_id": str(model.get("model_id") or ""),
        "status": "generated", "frames": frames, "frame_count": frame_count,
        "source_start_hash": pose_fingerprint(start), "source_end_hash": pose_fingerprint(end),
        "channels": ["translation", "rotation_quaternion", "trajectory", "contacts"],
    }


def apply_temporal_animation(
    graph: Any, take_id: str, generation: Mapping[str, Any], *, start_frame: int,
    current_start_pose: Mapping[str, Sequence[float]], current_end_pose: Mapping[str, Sequence[float]],
    layer_name: str = "AI Temporal Animation",
) -> dict[str, Any]:
    """Atomically apply reviewed translation and quaternion animation channels."""
    if str(generation.get("schema") or "") != TEMPORAL_ANIMATION_SCHEMA or generation.get("status") != "generated":
        raise ValueError("Temporal animation has not been generated successfully.")
    if pose_fingerprint(current_start_pose) != str(generation.get("source_start_hash") or ""):
        raise RuntimeError("The starting pose changed after temporal preview; generate it again.")
    if pose_fingerprint(current_end_pose) != str(generation.get("source_end_hash") or ""):
        raise RuntimeError("The ending pose changed after temporal preview; generate it again.")
    take = graph.animation.get(str(take_id))
    if not isinstance(take, dict): raise KeyError(f"Unknown animation take: {take_id}")
    before = deepcopy(graph.animation); resolved_layer = _unique_layer_name(take, layer_name); key_count = 0
    try:
        add_animation_layer(graph, take_id, resolved_layer, weight=1.0, additive=False)
        for generated in generation.get("frames") or ():
            frame = int(start_frame) + int(generated.get("frame_index", 0))
            for control, position in dict(generated.get("pose") or {}).items():
                if str(control) not in graph.nodes: raise KeyError(f"Animation control no longer exists: {control}")
                for axis, value in zip("XYZ", _vec3(position)):
                    set_keyframe(graph, take_id, str(control), f"translate{axis}", frame, value, layer=resolved_layer, interpolation="auto"); key_count += 1
            for control, rotation in dict(generated.get("rotations") or {}).items():
                if str(control) not in graph.nodes: raise KeyError(f"Animation control no longer exists: {control}")
                for axis, value in zip("XYZW", _quat(rotation)):
                    set_keyframe(graph, take_id, str(control), f"rotationQuaternion{axis}", frame, value, layer=resolved_layer, interpolation="auto"); key_count += 1
    except Exception:
        graph.animation = before; raise
    return {"schema": TEMPORAL_ANIMATION_SCHEMA, "status": "applied", "take_id": str(take_id), "layer": resolved_layer, "start_frame": int(start_frame), "frame_count": int(generation.get("frame_count", 0)), "key_count": key_count, "undo_snapshot": before}


def solve_environment_pose_collisions(
    pose: Mapping[str, Sequence[float]], colliders: Sequence[Mapping[str, Any]], *,
    control_radii: Mapping[str, float] | None = None, locked_controls: Sequence[str] = (),
    iterations: int = 4,
) -> dict[str, Any]:
    """Project controls out of planes, spheres, and AABBs without moving locks."""
    solved = _pose(pose); radii = {str(key): max(0.0, float(value)) for key, value in dict(control_radii or {}).items()}
    locked = {str(value) for value in locked_controls}; changes: list[dict[str, Any]] = []
    maximum = 0.0
    for _iteration in range(max(1, min(12, int(iterations)))):
        changed = False
        for control, point in list(solved.items()):
            if control in locked: continue
            radius = radii.get(control, 0.03); current = point
            for collider in colliders:
                projected, penetration = _project_collider(current, radius, collider)
                if penetration > 1.0e-7:
                    current = projected; maximum = max(maximum, penetration); changed = True
            if current != point:
                solved[control] = current
                changes.append({"control_id": control, "before": list(point), "after": list(current)})
        if not changed: break
    return {"status": "solved", "pose": {key: list(value) for key, value in solved.items()}, "changes": changes, "maximum_penetration": maximum, "collider_count": len(colliders)}


def solve_multi_actor_interactions(
    actor_poses: Mapping[str, Mapping[str, Sequence[float]]],
    constraints: Sequence[Mapping[str, Any]], *, iterations: int = 6,
) -> dict[str, Any]:
    """Solve shared hand/prop/character contacts with deterministic pair corrections."""
    actors = {str(actor): _pose(pose) for actor, pose in actor_poses.items()}; residual = 0.0
    for _iteration in range(max(1, min(20, int(iterations)))):
        residual = 0.0
        for row in constraints:
            actor_a, actor_b = str(row.get("actor_a") or ""), str(row.get("actor_b") or "")
            control_a, control_b = str(row.get("control_a") or ""), str(row.get("control_b") or "")
            if actor_a not in actors or actor_b not in actors or control_a not in actors[actor_a] or control_b not in actors[actor_b]:
                raise KeyError(f"Unknown interaction endpoint: {actor_a}.{control_a} -> {actor_b}.{control_b}")
            first, second = actors[actor_a][control_a], actors[actor_b][control_b]
            desired = max(0.0, float(row.get("distance", 0.0))); delta = _sub(second, first); distance = max(1.0e-9, _length(delta))
            error = distance - desired; residual = max(residual, abs(error)); direction = _scale(delta, 1.0 / distance)
            weight_a = 0.0 if row.get("lock_a") else 0.5; weight_b = 0.0 if row.get("lock_b") else 0.5
            total = weight_a + weight_b
            if total <= 0.0: continue
            actors[actor_a][control_a] = _add(first, _scale(direction, error * weight_a / total))
            actors[actor_b][control_b] = _sub(second, _scale(direction, error * weight_b / total))
        if residual <= 1.0e-5: break
    return {"status": "solved", "actors": {actor: {key: list(value) for key, value in pose.items()} for actor, pose in actors.items()}, "maximum_residual": residual, "constraint_count": len(constraints)}


def run_onnx_temporal_inference(
    model_path: str | Path, manifest: Mapping[str, Any], *, pose: Mapping[str, Vector3],
    rotations: Mapping[str, Quaternion], style: Mapping[str, float], trajectory: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Run a packaged ONNX temporal model under an explicit feature manifest."""
    path = Path(model_path).expanduser().resolve()
    if not path.is_file(): raise FileNotFoundError(f"ONNX temporal model does not exist: {path}")
    controls = [str(value) for value in manifest.get("controls") or ()]
    rotation_controls = [str(value) for value in manifest.get("rotation_controls") or ()]
    styles = [str(value) for value in manifest.get("style_channels") or ()]
    horizons = int(manifest.get("trajectory_samples", 0) or 0)
    if not controls and not rotation_controls: raise ValueError("ONNX manifest must declare output controls.")
    try:
        import numpy as np
        import onnxruntime as ort
    except ImportError as exc: raise RuntimeError("ONNX Runtime is not installed; using the local temporal fallback.") from exc
    features: list[float] = []
    anchor_control = str(manifest.get("anchor_control") or "")
    relative_positions = bool(manifest.get("positions_relative_to_anchor"))
    anchor = pose.get(anchor_control, (0.0, 0.0, 0.0)) if relative_positions else (0.0, 0.0, 0.0)
    for control in controls:
        position = pose.get(control, anchor if relative_positions else (0.0, 0.0, 0.0))
        features.extend(_sub(position, anchor) if relative_positions else position)
    for control in rotation_controls: features.extend(rotations.get(control, (0.0, 0.0, 0.0, 1.0)))
    features.extend(float(style.get(channel, 0.0)) for channel in styles)
    for index in range(horizons):
        sample = trajectory[min(index, len(trajectory) - 1)] if trajectory else {}
        features.extend((float(sample.get("x", 0.0)), float(sample.get("z", 0.0)), float(sample.get("facing", 0.0))))
    feature_mean = manifest.get("input_feature_mean") or ()
    feature_std = manifest.get("input_feature_std") or ()
    if feature_mean or feature_std:
        if len(feature_mean) != len(features) or len(feature_std) != len(features):
            raise ValueError("ONNX manifest input statistics do not match its declared feature layout.")
        maximum_zscore = max(
            abs((features[index] - float(feature_mean[index])) / max(1.0e-8, float(feature_std[index])))
            for index in range(len(features))
        )
        allowed_zscore = float(manifest.get("maximum_input_zscore", 12.0))
        if maximum_zscore > allowed_zscore:
            raise ValueError(
                f"Animation controls are outside the bundled model's qualified distribution "
                f"(z-score {maximum_zscore:.2f} > {allowed_zscore:.2f}); using deterministic fallback."
            )
    session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    input_name = str(manifest.get("input_name") or session.get_inputs()[0].name)
    outputs = session.run(None, {input_name: np.asarray([features], dtype=np.float32)})
    flat = np.asarray(outputs[0], dtype=np.float64).reshape(-1)
    needed = len(controls) * 3 + len(rotation_controls) * 4
    if len(flat) < needed or not np.isfinite(flat[:needed]).all(): raise ValueError("ONNX temporal output is incomplete or non-finite.")
    cursor = 0; out_pose = {}; out_rotations = {}
    for control in controls:
        output_position = tuple(float(value) for value in flat[cursor:cursor + 3])
        out_pose[control] = list(_add(output_position, anchor) if relative_positions else output_position)
        cursor += 3
    for control in rotation_controls: out_rotations[control] = list(_quat(flat[cursor:cursor + 4].tolist())); cursor += 4
    return {"pose": out_pose, "rotations": out_rotations, "provider": "CPUExecutionProvider"}


def _motion_progress(sequence: Sequence[Mapping[str, Sequence[float]]]) -> list[float]:
    poses = [_pose(value) for value in sequence]
    distances = [0.0]
    for previous, current in zip(poses, poses[1:]):
        controls = set(previous) & set(current)
        step = sum(_distance(previous[key], current[key]) for key in controls) / max(1, len(controls))
        distances.append(distances[-1] + step)
    total = distances[-1]
    if total <= 1.0e-9:
        return [_smoothstep(index / max(1, len(distances) - 1)) for index in range(len(distances))]
    return [value / total for value in distances]


def _average_resampled_curves(curves: Sequence[Sequence[float]], count: int) -> list[float]:
    return [sum(_sample_curve(curve, index / max(1, count - 1)) for curve in curves) / len(curves)
            for index in range(count)]


def _sample_curve(curve: Sequence[float], normalized_time: float) -> float:
    if not curve:
        return max(0.0, min(1.0, normalized_time))
    position = max(0.0, min(1.0, float(normalized_time))) * (len(curve) - 1)
    first = int(math.floor(position))
    second = min(len(curve) - 1, first + 1)
    alpha = position - first
    return float(curve[first]) * (1.0 - alpha) + float(curve[second]) * alpha


def _validate_model(model: Mapping[str, Any]) -> None:
    if str(model.get("schema") or "") != ANIMATION_LEARNING_SCHEMA:
        raise ValueError("Unsupported animation learning model.")
    if not model.get("pose_examples"):
        raise ValueError("Animation learning model has no pose examples.")


def _unique_layer_name(take: Mapping[str, Any], requested: str) -> str:
    base = str(requested or "AI Inbetweening").strip() or "AI Inbetweening"
    layers = take.get("layers") if isinstance(take.get("layers"), Mapping) else {}
    if base not in layers:
        return base
    index = 2
    while f"{base} {index}" in layers:
        index += 1
    return f"{base} {index}"


def _pose(value: Mapping[str, Sequence[float]]) -> dict[str, Vector3]:
    return {str(control): _vec3(position) for control, position in value.items()}


def _vec3(value: Sequence[float]) -> Vector3:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("Animation learning positions must have three values.")
    result = tuple(float(component) for component in value)
    if not all(math.isfinite(component) for component in result):
        raise ValueError("Animation learning positions must be finite.")
    return result  # type: ignore[return-value]


def _lerp(first: Vector3, second: Vector3, alpha: float) -> Vector3:
    weight = max(0.0, min(1.0, float(alpha)))
    return tuple(first[index] + (second[index] - first[index]) * weight for index in range(3))  # type: ignore[return-value]


def _add(first: Vector3, second: Vector3) -> Vector3:
    return tuple(first[index] + second[index] for index in range(3))  # type: ignore[return-value]


def _sub(first: Vector3, second: Vector3) -> Vector3:
    return tuple(first[index] - second[index] for index in range(3))  # type: ignore[return-value]


def _distance(first: Vector3, second: Vector3) -> float:
    return math.sqrt(sum(value * value for value in _sub(first, second)))


def _smoothstep(value: float) -> float:
    alpha = max(0.0, min(1.0, float(value)))
    return alpha * alpha * (3.0 - 2.0 * alpha)


def _validate_temporal_model(model: Mapping[str, Any]) -> None:
    if str(model.get("schema") or "") != TEMPORAL_ANIMATION_SCHEMA:
        raise ValueError("Unsupported temporal animation model.")
    if not model.get("examples"):
        raise ValueError("Temporal animation model has no learned examples.")


def _quat(value: Sequence[float]) -> Quaternion:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise ValueError("Animation rotations must be xyzw quaternions with four values.")
    result = tuple(float(component) for component in value)
    length = math.sqrt(sum(component * component for component in result))
    if not math.isfinite(length) or length <= 1.0e-12:
        raise ValueError("Animation quaternion must be finite and non-zero.")
    return tuple(component / length for component in result)  # type: ignore[return-value]


def _quat_dot(first: Quaternion, second: Quaternion) -> float:
    return sum(first[index] * second[index] for index in range(4))


def _quat_distance(first: Quaternion, second: Quaternion) -> float:
    return 2.0 * math.acos(max(-1.0, min(1.0, abs(_quat_dot(first, second)))))


def _slerp(first: Quaternion, second: Quaternion, alpha: float) -> Quaternion:
    weight = max(0.0, min(1.0, float(alpha))); dot = _quat_dot(first, second)
    target = second
    if dot < 0.0:
        target = tuple(-value for value in second)  # type: ignore[assignment]
        dot = -dot
    if dot > 0.9995:
        return _quat(tuple(first[index] + (target[index] - first[index]) * weight for index in range(4)))
    angle = math.acos(max(-1.0, min(1.0, dot))); sine = math.sin(angle)
    return _quat(tuple((math.sin((1.0 - weight) * angle) * first[index] + math.sin(weight * angle) * target[index]) / sine for index in range(4)))


def _weighted_quaternion(values: Sequence[tuple[Quaternion, float]]) -> Quaternion:
    reference = values[0][0]; accumulated = [0.0, 0.0, 0.0, 0.0]
    for quaternion, weight in values:
        signed = quaternion if _quat_dot(reference, quaternion) >= 0.0 else tuple(-value for value in quaternion)
        for axis in range(4): accumulated[axis] += signed[axis] * weight
    return _quat(accumulated)


def _weighted_vec3(values: Sequence[tuple[Vector3, float]]) -> Vector3:
    total = sum(weight for _value, weight in values)
    return tuple(sum(value[axis] * weight for value, weight in values) / total for axis in range(3))  # type: ignore[return-value]


def _trajectory(values: Sequence[Mapping[str, Any] | Sequence[float]], anchor: Vector3) -> list[dict[str, float]]:
    result = []
    for index, raw in enumerate(values):
        if isinstance(raw, Mapping):
            time = float(raw.get("time", raw.get("normalized_time", index)))
            x, z, facing = float(raw.get("x", 0.0)), float(raw.get("z", 0.0)), float(raw.get("facing", 0.0))
        elif isinstance(raw, (list, tuple)) and len(raw) >= 2:
            time = float(raw[0]) if len(raw) >= 4 else float(index)
            offset = 1 if len(raw) >= 4 else 0
            x, z = float(raw[offset]), float(raw[offset + 1]); facing = float(raw[offset + 2]) if len(raw) > offset + 2 else 0.0
        else: raise ValueError("Trajectory samples must provide x and z coordinates.")
        if not all(math.isfinite(value) for value in (time, x, z, facing)): raise ValueError("Trajectory samples must be finite.")
        result.append({"time": time, "x": x - anchor[0], "z": z - anchor[2], "facing": facing})
    if result:
        minimum, maximum = result[0]["time"], result[-1]["time"]
        span = max(1.0e-9, maximum - minimum)
        for sample in result: sample["time"] = (sample["time"] - minimum) / span
    return result


def _sample_trajectory(trajectory: Sequence[Mapping[str, Any]], alpha: float) -> dict[str, float]:
    if not trajectory: return {"time": alpha, "x": 0.0, "z": 0.0, "facing": 0.0}
    target = max(0.0, min(1.0, alpha)); second = next((i for i, row in enumerate(trajectory) if float(row["time"]) >= target), len(trajectory) - 1)
    first = max(0, second - 1); a, b = trajectory[first], trajectory[second]
    span = max(1.0e-9, float(b["time"]) - float(a["time"])); weight = 0.0 if first == second else (target - float(a["time"])) / span
    return {"time": target, **{key: float(a[key]) + (float(b[key]) - float(a[key])) * weight for key in ("x", "z", "facing")}}


def _temporal_distance(example: Mapping[str, Any], targets: Mapping[str, Vector3], rotations: Mapping[str, Quaternion], style: Mapping[str, float], trajectory: Sequence[Mapping[str, Any]]) -> dict[str, float]:
    position_values = [_distance(_vec3(example["pose"][key]), value) for key, value in targets.items() if key in example["pose"]]
    rotation_values = [_quat_distance(_quat(example["rotations"][key]), value) for key, value in rotations.items() if key in example["rotations"]]
    style_values = [abs(float(dict(example.get("style") or {}).get(key, 0.0)) - value) for key, value in style.items()]
    trajectory_values = []
    example_trajectory = list(example.get("trajectory") or ())
    for sample in trajectory:
        other = _sample_trajectory(example_trajectory, float(sample["time"]))
        trajectory_values.append(math.hypot(float(sample["x"]) - other["x"], float(sample["z"]) - other["z"]) + abs(float(sample["facing"]) - other["facing"]) * 0.01)
    mean = lambda rows: sum(rows) / len(rows) if rows else 0.0
    matched = len(position_values) + len(rotation_values) + len(style_values) + len(trajectory_values)
    components = {"position": mean(position_values), "rotation": mean(rotation_values), "style": mean(style_values), "trajectory": mean(trajectory_values), "matched_features": float(matched)}
    components["total"] = components["position"] + components["rotation"] * 0.35 + components["style"] * 0.5 + components["trajectory"] * 0.75
    return components


def _contact_alpha(linear: float, styled: float, hold: Any) -> float:
    if not isinstance(hold, Mapping): return styled
    kind = str(hold.get("hold") or "start").casefold()
    if kind == "start":
        until = max(0.0, min(0.99, float(hold.get("until", 0.5))))
        return 0.0 if linear <= until else (linear - until) / (1.0 - until)
    if kind == "end":
        start = max(0.01, min(1.0, float(hold.get("from", 0.5))))
        return 1.0 if linear >= start else linear / start
    return styled


def _project_collider(point: Vector3, radius: float, collider: Mapping[str, Any]) -> tuple[Vector3, float]:
    kind = str(collider.get("type") or "plane").casefold()
    if kind == "plane":
        height = float(collider.get("height", collider.get("y", 0.0))) + radius
        return ((point[0], height, point[2]), height - point[1]) if point[1] < height else (point, 0.0)
    if kind == "sphere":
        center = _vec3(collider.get("center") or (0.0, 0.0, 0.0)); minimum = max(0.0, float(collider.get("radius", 1.0))) + radius
        delta = _sub(point, center); distance = _length(delta)
        if distance >= minimum: return point, 0.0
        direction = _scale(delta, 1.0 / distance) if distance > 1.0e-9 else (0.0, 1.0, 0.0)
        return _add(center, _scale(direction, minimum)), minimum - distance
    if kind in {"aabb", "box"}:
        minimum = _vec3(collider.get("minimum") or (-0.5, -0.5, -0.5)); maximum = _vec3(collider.get("maximum") or (0.5, 0.5, 0.5))
        expanded_min = tuple(value - radius for value in minimum); expanded_max = tuple(value + radius for value in maximum)
        if not all(expanded_min[i] < point[i] < expanded_max[i] for i in range(3)): return point, 0.0
        faces = [(point[i] - expanded_min[i], i, expanded_min[i]) for i in range(3)] + [(expanded_max[i] - point[i], i, expanded_max[i]) for i in range(3)]
        penetration, axis, value = min(faces, key=lambda row: row[0]); result = list(point); result[axis] = value
        return tuple(result), penetration  # type: ignore[return-value]
    raise ValueError(f"Unsupported animation environment collider: {kind}")


def _length(value: Vector3) -> float:
    return math.sqrt(sum(component * component for component in value))


def _scale(value: Vector3, amount: float) -> Vector3:
    return tuple(component * float(amount) for component in value)  # type: ignore[return-value]


__all__ = [
    "ANIMATION_LEARNING_SCHEMA", "TEMPORAL_ANIMATION_SCHEMA", "BUNDLED_TEMPORAL_ONNX_SCHEMA", "apply_learned_inbetweens", "generate_learned_inbetweens",
    "predict_learned_pose", "preview_learned_assisted_pose",
    "train_animation_learning_model", "train_temporal_animation_model", "predict_temporal_animation",
    "generate_temporal_animation", "apply_temporal_animation", "solve_environment_pose_collisions", "solve_multi_actor_interactions",
    "run_onnx_temporal_inference", "bundled_temporal_model",
]
