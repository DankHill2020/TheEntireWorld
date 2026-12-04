"""Production collision, interaction, synthesis, and qualification for animation AI."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

from tech_connector.game_engine.authoring.animation_learning_service import (
    predict_temporal_animation, solve_multi_actor_interactions,
)
from tech_connector.game_engine.runtime.tc_collision_acceleration_service import TriangleBvh


Vector3 = tuple[float, float, float]
Quaternion = tuple[float, float, float, float]
PRODUCTION_ANIMATION_AI_SCHEMA = "tech_connector.animation_ai_production.v1"


def build_animation_mesh_collider(
    vertices: Sequence[Sequence[float]], faces: Sequence[Sequence[int]], *, collider_id: str = "environment",
) -> dict[str, Any]:
    """Build a serializable mesh collider and validate it with the shared BVH."""
    bvh = TriangleBvh.build(vertices, faces)
    return {
        "schema": "tech_connector.animation_mesh_collider.v1", "id": str(collider_id), "type": "mesh",
        "vertices": [list(value) for value in bvh.vertices], "triangles": [list(value) for value in bvh.triangles],
        "bvh_diagnostics": bvh.diagnostics(),
    }


def solve_pose_against_geometry(
    pose: Mapping[str, Sequence[float]], colliders: Sequence[Mapping[str, Any]], *,
    control_radii: Mapping[str, float] | None = None, locked_controls: Sequence[str] = (),
    maximum_distance: float = 2.0,
) -> dict[str, Any]:
    """Project controls out of triangle meshes and trilinear SDF volumes."""
    solved = {str(key): _vec3(value) for key, value in pose.items()}
    radii = {str(key): max(0.0, float(value)) for key, value in dict(control_radii or {}).items()}
    locked = {str(value) for value in locked_controls}; changes = []; maximum_penetration = 0.0
    mesh_cache: dict[int, TriangleBvh] = {}
    for control, original in list(solved.items()):
        if control in locked: continue
        point = original; radius = radii.get(control, 0.03)
        for collider_index, collider in enumerate(colliders):
            kind = str(collider.get("type") or "mesh").casefold()
            if kind == "mesh":
                bvh = mesh_cache.get(collider_index)
                if bvh is None:
                    faces = collider.get("triangles") or collider.get("faces") or ()
                    bvh = TriangleBvh.build(collider.get("vertices") or (), faces); mesh_cache[collider_index] = bvh
                closest, normal, signed_distance = _closest_mesh_surface(bvh, point, maximum_distance)
                solid = bool(collider.get("solid", False))
                inside = solid and _point_inside_mesh(point, bvh)
                penetration = radius - signed_distance if not inside else radius + signed_distance
                if penetration > 0.0:
                    direction = normal if not inside else _scale(normal, -1.0)
                    point = _add(closest, _scale(direction, radius)); maximum_penetration = max(maximum_penetration, penetration)
            elif kind == "sdf":
                distance, gradient = sample_sdf_volume(collider, point)
                penetration = radius - distance
                if penetration > 0.0:
                    point = _add(point, _scale(gradient, penetration)); maximum_penetration = max(maximum_penetration, penetration)
            else:
                continue
        if _distance(point, original) > 1.0e-8:
            solved[control] = point; changes.append({"control_id": control, "before": list(original), "after": list(point)})
    return {"schema": PRODUCTION_ANIMATION_AI_SCHEMA, "status": "solved", "pose": {key: list(value) for key, value in solved.items()}, "changes": changes, "maximum_penetration": maximum_penetration, "collider_count": len(colliders)}


def sample_sdf_volume(volume: Mapping[str, Any], point: Sequence[float]) -> tuple[float, Vector3]:
    """Trilinearly sample ``tc.sdf_volume.v1`` data and its central gradient."""
    resolution = tuple(int(value) for value in volume.get("resolution") or ())
    if len(resolution) != 3 or any(value < 2 for value in resolution): raise ValueError("SDF resolution must contain three values of at least two.")
    lower, upper = _vec3(volume.get("bounds_min") or ()), _vec3(volume.get("bounds_max") or ())
    values = [float(value) for value in volume.get("values") or ()]
    if len(values) != resolution[0] * resolution[1] * resolution[2]: raise ValueError("SDF value count does not match its resolution.")
    p = _vec3(point)
    def sample(sample_point: Vector3) -> float:
        coords = [max(0.0, min(resolution[i] - 1.0, (sample_point[i] - lower[i]) / max(1.0e-9, upper[i] - lower[i]) * (resolution[i] - 1))) for i in range(3)]
        lo = [int(math.floor(value)) for value in coords]; hi = [min(resolution[i] - 1, lo[i] + 1) for i in range(3)]; weights = [coords[i] - lo[i] for i in range(3)]
        def at(x: int, y: int, z: int) -> float: return values[z * resolution[0] * resolution[1] + y * resolution[0] + x]
        c00 = at(lo[0], lo[1], lo[2]) * (1 - weights[0]) + at(hi[0], lo[1], lo[2]) * weights[0]
        c10 = at(lo[0], hi[1], lo[2]) * (1 - weights[0]) + at(hi[0], hi[1], lo[2]) * weights[0]
        c01 = at(lo[0], lo[1], hi[2]) * (1 - weights[0]) + at(hi[0], lo[1], hi[2]) * weights[0]
        c11 = at(lo[0], hi[1], hi[2]) * (1 - weights[0]) + at(hi[0], hi[1], hi[2]) * weights[0]
        c0 = c00 * (1 - weights[1]) + c10 * weights[1]; c1 = c01 * (1 - weights[1]) + c11 * weights[1]
        return c0 * (1 - weights[2]) + c1 * weights[2]
    distance = sample(p); steps = tuple(max(1.0e-5, (upper[i] - lower[i]) / (resolution[i] - 1)) for i in range(3))
    gradient_values = []
    for axis in range(3):
        before, after = list(p), list(p); before[axis] -= steps[axis]; after[axis] += steps[axis]
        gradient_values.append((sample(tuple(after)) - sample(tuple(before))) / (2.0 * steps[axis]))
    return distance, _normalize(tuple(gradient_values), fallback=(0.0, 1.0, 0.0))


def solve_prop_interactions(
    actors: Mapping[str, Mapping[str, Any]], constraints: Sequence[Mapping[str, Any]], *, iterations: int = 8,
) -> dict[str, Any]:
    """Solve one/two-hand grips, sockets, look-at targets, and distance constraints."""
    state = deepcopy({str(key): dict(value) for key, value in actors.items()})
    poses = {actor: {str(key): list(value) for key, value in dict(row.get("pose") or {}).items()} for actor, row in state.items()}
    pair_constraints = []
    for row in constraints:
        kind = str(row.get("type") or "distance").casefold()
        if kind in {"distance", "grip", "socket", "two_hand_grip"}:
            pair_constraints.append({
                "actor_a": row.get("actor_a"), "control_a": row.get("control_a"),
                "actor_b": row.get("actor_b"), "control_b": row.get("control_b"),
                "distance": float(row.get("distance", 0.0)), "lock_a": bool(row.get("lock_a", False)),
                "lock_b": bool(row.get("lock_b", kind in {"grip", "socket", "two_hand_grip"})),
            })
            if kind == "two_hand_grip" and row.get("secondary_control") and row.get("secondary_socket"):
                pair_constraints.append({"actor_a": row.get("actor_a"), "control_a": row.get("secondary_control"), "actor_b": row.get("actor_b"), "control_b": row.get("secondary_socket"), "distance": 0.0, "lock_b": True})
    solved = solve_multi_actor_interactions(poses, pair_constraints, iterations=iterations) if pair_constraints else {"actors": poses, "maximum_residual": 0.0}
    rotations = {actor: deepcopy(dict(row.get("rotations") or {})) for actor, row in state.items()}
    for row in constraints:
        if str(row.get("type") or "").casefold() != "look_at": continue
        actor, control = str(row.get("actor_a") or ""), str(row.get("control_a") or "")
        target_actor, target_control = str(row.get("actor_b") or ""), str(row.get("control_b") or "")
        source = _vec3(solved["actors"][actor][control]); target = _vec3(solved["actors"][target_actor][target_control])
        rotations.setdefault(actor, {})[control] = list(_look_rotation(_sub(target, source)))
    return {"schema": PRODUCTION_ANIMATION_AI_SCHEMA, "status": "solved", "actors": {actor: {"pose": pose, "rotations": rotations.get(actor, {})} for actor, pose in solved["actors"].items()}, "maximum_residual": solved.get("maximum_residual", 0.0), "constraint_count": len(constraints)}


def synthesize_multi_actor_motion(
    models: Mapping[str, Mapping[str, Any]], actors: Mapping[str, Mapping[str, Any]], *,
    interactions: Sequence[Mapping[str, Any]] = (), iterations: int = 8,
) -> dict[str, Any]:
    """Predict each actor from its learned model, then solve shared contacts."""
    predictions = {}
    for actor, request in actors.items():
        if actor not in models: raise KeyError(f"No temporal model is assigned to actor: {actor}")
        predictions[actor] = predict_temporal_animation(
            models[actor], request.get("base_pose") or {}, request.get("targets") or {},
            base_rotations=request.get("base_rotations"), rotation_targets=request.get("rotation_targets"),
            desired_style=request.get("style"), desired_trajectory=request.get("trajectory") or (),
            environment_colliders=request.get("environment_colliders") or (), neighbors=int(request.get("neighbors", 4)),
        )
    solved = solve_prop_interactions(
        {actor: {"pose": prediction["candidate_pose"], "rotations": prediction["candidate_rotations"]} for actor, prediction in predictions.items()},
        interactions, iterations=iterations,
    )
    return {"schema": PRODUCTION_ANIMATION_AI_SCHEMA, "status": "synthesized", "actors": solved["actors"], "predictions": predictions, "interactions": {"constraint_count": len(interactions), "maximum_residual": solved["maximum_residual"]}}


def evaluate_animation_quality(
    frames: Sequence[Mapping[str, Any]], *, contacts: Mapping[str, Sequence[int]] | None = None,
    expected_trajectory: Sequence[Sequence[float]] = (), frame_rate: float = 30.0,
) -> dict[str, Any]:
    """Measure foot slide, penetration, jerk, quaternion continuity and trajectory error."""
    if len(frames) < 2: raise ValueError("Animation evaluation requires at least two frames.")
    fps = max(1.0, float(frame_rate)); contact_map = dict(contacts or {})
    foot_slide = 0.0; contact_samples = 0; penetration = 0.0; quaternion_flips = 0
    for control, indices in contact_map.items():
        ordered = sorted({int(value) for value in indices if 0 <= int(value) < len(frames)})
        for first, second in zip(ordered, ordered[1:]):
            if second != first + 1: continue
            a = _vec3(dict(frames[first].get("pose") or {})[control]); b = _vec3(dict(frames[second].get("pose") or {})[control])
            foot_slide += math.hypot(b[0] - a[0], b[2] - a[2]); contact_samples += 1
        for index in ordered:
            point = _vec3(dict(frames[index].get("pose") or {})[control]); penetration = max(penetration, max(0.0, -point[1]))
    jerk_values = []
    common = set.intersection(*(set(dict(frame.get("pose") or {})) for frame in frames))
    for control in common:
        values = [_vec3(dict(frame.get("pose") or {})[control]) for frame in frames]
        for index in range(3, len(values)):
            jerk = tuple((values[index][axis] - 3 * values[index - 1][axis] + 3 * values[index - 2][axis] - values[index - 3][axis]) * fps ** 3 for axis in range(3))
            jerk_values.append(_length(jerk))
    rotation_controls = set.intersection(*(set(dict(frame.get("rotations") or {})) for frame in frames))
    for control in rotation_controls:
        previous = _quat(dict(frames[0].get("rotations") or {})[control])
        for frame in frames[1:]:
            current = _quat(dict(frame.get("rotations") or {})[control])
            if _dot4(previous, current) < 0.0: quaternion_flips += 1
            previous = current
    trajectory_error = 0.0
    if expected_trajectory:
        root = "hips" if "hips" in common else next(iter(common), "")
        samples = min(len(frames), len(expected_trajectory))
        if root and samples:
            trajectory_error = math.sqrt(sum((_vec3(dict(frames[i].get("pose") or {})[root])[0] - float(expected_trajectory[i][0])) ** 2 + (_vec3(dict(frames[i].get("pose") or {})[root])[2] - float(expected_trajectory[i][1])) ** 2 for i in range(samples)) / samples)
    metrics = {"foot_slide_per_contact": foot_slide / max(1, contact_samples), "maximum_ground_penetration": penetration, "mean_jerk": sum(jerk_values) / max(1, len(jerk_values)), "quaternion_sign_flips": quaternion_flips, "trajectory_rmse": trajectory_error}
    thresholds = {"foot_slide_per_contact": 0.025, "maximum_ground_penetration": 0.01, "mean_jerk": 1500.0, "quaternion_sign_flips": 0, "trajectory_rmse": 0.1}
    failures = [key for key, limit in thresholds.items() if metrics[key] > limit]
    score = max(0.0, 100.0 - 20.0 * len(failures))
    return {"schema": "tech_connector.animation_quality_report.v1", "passed": not failures, "score": score, "metrics": metrics, "thresholds": thresholds, "failures": failures, "frame_count": len(frames), "frame_rate": fps}


def audit_motion_training_library(manifest: Mapping[str, Any], *, root: str | Path = ".") -> dict[str, Any]:
    """Refuse unlicensed, unattributed, missing, or hash-mismatched training clips."""
    base = Path(root).expanduser().resolve(); license_name = str(manifest.get("license") or "").strip()
    issues = []
    if not license_name: issues.append("Library license is missing.")
    attribution_required = bool(license_name) and license_name not in {"CC0", "CC0-1.0", "Public-Domain"}
    attributions = list(manifest.get("attributions") or ())
    if attribution_required and not attributions: issues.append("Licensed library attribution records are missing.")
    clips = list(manifest.get("clips") or ()) if isinstance(manifest.get("clips"), list) else [{"id": key, **dict(value)} for key, value in dict(manifest.get("clips") or {}).items()]
    verified = []
    for clip in clips:
        path = (base / str(clip.get("file") or clip.get("path") or "")).resolve()
        if not path.is_file(): issues.append(f"Motion clip is missing: {clip.get('id') or path.name}"); continue
        expected = str(clip.get("sha256") or "")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if not expected: issues.append(f"Motion clip has no content hash: {clip.get('id') or path.name}")
        elif digest != expected: issues.append(f"Motion clip hash changed: {clip.get('id') or path.name}")
        else: verified.append(str(clip.get("id") or path.stem))
    return {"schema": "tech_connector.animation_training_library_audit.v1", "qualified": bool(clips) and not issues, "license": license_name, "clip_count": len(clips), "verified_clips": verified, "issues": issues}


def _closest_mesh_surface(bvh: TriangleBvh, point: Vector3, maximum_distance: float) -> tuple[Vector3, Vector3, float]:
    radius = 0.05; candidates = []
    while radius <= maximum_distance and not candidates:
        candidates = bvh.query_sphere(point, radius).triangle_indices; radius *= 2.0
    if not candidates: candidates = list(range(len(bvh.triangles)))
    best = None
    for index in candidates:
        triangle = bvh.triangles[index]; a, b, c = (bvh.vertices[value] for value in triangle)
        closest = _closest_point_triangle(point, a, b, c); distance = _distance(point, closest)
        normal = _normalize(_cross(_sub(b, a), _sub(c, a)), fallback=(0.0, 1.0, 0.0))
        candidate = (distance, index, closest, normal)
        if best is None or candidate[:2] < best[:2]: best = candidate
    assert best is not None
    return best[2], best[3], best[0]


def _point_inside_mesh(point: Vector3, bvh: TriangleBvh) -> bool:
    # Odd/even +X ray test; deterministic edge epsilon avoids double hits.
    hits = 0
    for triangle in bvh.triangles:
        a, b, c = (bvh.vertices[index] for index in triangle)
        if _ray_triangle_x(point, a, b, c): hits += 1
    return bool(hits % 2)


def _ray_triangle_x(origin: Vector3, a: Vector3, b: Vector3, c: Vector3) -> bool:
    direction = (1.0, 0.00000013, 0.00000037); edge1, edge2 = _sub(b, a), _sub(c, a)
    h = _cross(direction, edge2); determinant = _dot(edge1, h)
    if abs(determinant) < 1.0e-9: return False
    inverse = 1.0 / determinant; s = _sub(origin, a); u = inverse * _dot(s, h)
    if u < 0.0 or u > 1.0: return False
    q = _cross(s, edge1); v = inverse * _dot(direction, q)
    return v >= 0.0 and u + v <= 1.0 and inverse * _dot(edge2, q) > 1.0e-8


def _closest_point_triangle(p: Vector3, a: Vector3, b: Vector3, c: Vector3) -> Vector3:
    ab, ac, ap = _sub(b, a), _sub(c, a), _sub(p, a); d1, d2 = _dot(ab, ap), _dot(ac, ap)
    if d1 <= 0 and d2 <= 0: return a
    bp = _sub(p, b); d3, d4 = _dot(ab, bp), _dot(ac, bp)
    if d3 >= 0 and d4 <= d3: return b
    vc = d1 * d4 - d3 * d2
    if vc <= 0 and d1 >= 0 and d3 <= 0: return _add(a, _scale(ab, d1 / (d1 - d3)))
    cp = _sub(p, c); d5, d6 = _dot(ab, cp), _dot(ac, cp)
    if d6 >= 0 and d5 <= d6: return c
    vb = d5 * d2 - d1 * d6
    if vb <= 0 and d2 >= 0 and d6 <= 0: return _add(a, _scale(ac, d2 / (d2 - d6)))
    va = d3 * d6 - d5 * d4
    if va <= 0 and d4 - d3 >= 0 and d5 - d6 >= 0: return _add(b, _scale(_sub(c, b), (d4 - d3) / ((d4 - d3) + (d5 - d6))))
    denominator = 1.0 / (va + vb + vc); v, w = vb * denominator, vc * denominator
    return _add(a, _add(_scale(ab, v), _scale(ac, w)))


def _look_rotation(direction: Vector3) -> Quaternion:
    value = _normalize(direction, fallback=(0.0, 0.0, 1.0)); yaw = math.atan2(value[0], value[2]); pitch = -math.asin(max(-1.0, min(1.0, value[1])))
    cy, sy, cp, sp = math.cos(yaw * 0.5), math.sin(yaw * 0.5), math.cos(pitch * 0.5), math.sin(pitch * 0.5)
    return _quat((sp * cy, cp * sy, -sp * sy, cp * cy))


def _vec3(value: Sequence[float]) -> Vector3:
    if not isinstance(value, (list, tuple)) or len(value) != 3: raise ValueError("Expected three finite coordinates.")
    result = tuple(float(item) for item in value)
    if not all(math.isfinite(item) for item in result): raise ValueError("Coordinates must be finite.")
    return result  # type: ignore[return-value]


def _quat(value: Sequence[float]) -> Quaternion:
    if not isinstance(value, (list, tuple)) or len(value) != 4: raise ValueError("Expected an xyzw quaternion.")
    result = tuple(float(item) for item in value); length = math.sqrt(sum(item * item for item in result))
    if length <= 1.0e-12 or not math.isfinite(length): raise ValueError("Quaternion must be finite and non-zero.")
    return tuple(item / length for item in result)  # type: ignore[return-value]


def _add(a: Vector3, b: Vector3) -> Vector3: return tuple(a[i] + b[i] for i in range(3))  # type: ignore[return-value]
def _sub(a: Vector3, b: Vector3) -> Vector3: return tuple(a[i] - b[i] for i in range(3))  # type: ignore[return-value]
def _scale(a: Vector3, value: float) -> Vector3: return tuple(item * value for item in a)  # type: ignore[return-value]
def _dot(a: Vector3, b: Vector3) -> float: return sum(a[i] * b[i] for i in range(3))
def _dot4(a: Quaternion, b: Quaternion) -> float: return sum(a[i] * b[i] for i in range(4))
def _cross(a: Vector3, b: Vector3) -> Vector3: return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
def _length(a: Vector3) -> float: return math.sqrt(_dot(a, a))
def _distance(a: Vector3, b: Vector3) -> float: return _length(_sub(a, b))
def _normalize(a: Vector3, *, fallback: Vector3) -> Vector3:
    length = _length(a); return fallback if length <= 1.0e-12 else _scale(a, 1.0 / length)


__all__ = [
    "PRODUCTION_ANIMATION_AI_SCHEMA", "build_animation_mesh_collider", "solve_pose_against_geometry",
    "sample_sdf_volume", "solve_prop_interactions", "synthesize_multi_actor_motion",
    "evaluate_animation_quality", "audit_motion_training_library",
]
