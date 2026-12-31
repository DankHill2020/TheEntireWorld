"""DCC-neutral multi-view anatomical landmark detection and triangulation."""

from __future__ import annotations

import base64
import json
import math
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence
import urllib.request


DEFAULT_BIPED_LANDMARKS = (
    "pelvis", "spine_01", "spine_02", "spine_03", "spine_04", "neck", "head",
    "l_clavicle", "l_upperarm", "l_lowerarm", "l_hand",
    "r_clavicle", "r_upperarm", "r_lowerarm", "r_hand",
    "l_thigh", "l_knee", "l_ankle", "l_toe", "l_toeTip",
    "r_thigh", "r_knee", "r_ankle", "r_toe", "r_toeTip",
)


def _number(value, field, *, normalized=False):
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f"{field} requires a finite number.") from exc
    if not math.isfinite(number) or isinstance(value, bool):
        raise ValueError(f"{field} requires a finite number.")
    if normalized and not 0.0 <= number <= 1.0:
        raise ValueError(f"{field} must be in [0, 1].")
    return number


def _coordinates(values, count, field):
    if isinstance(values, (str, bytes, Mapping)) or not hasattr(values, "__len__") or len(values) != count:
        raise ValueError(f"{field} requires {count} values.")
    return tuple(_number(value, field) for value in values)


def _calibration(matrix, depth):
    """Reject a collapsed camera even when individual pixels still produce rays."""
    matrix = _coordinates(matrix, 16, "inverse_view_projection")
    depth = _coordinates(depth, 2, "clip_depth_range")
    if depth[0] == depth[1]:
        raise ValueError("Camera near and far clip depths must differ.")
    # Check all four pivots with scaled rows. Embedded DCCs do not need
    # NumPy just to validate an inverse projection.
    rows = []
    for offset in range(0, 16, 4):
        row = matrix[offset:offset + 4]
        scale = max(map(abs, row)) or 1.0
        rows.append([value / scale for value in row])
    for col in range(4):
        pivot = max(range(col, 4), key=lambda i: abs(rows[i][col]))
        rows[col], rows[pivot] = rows[pivot], rows[col]
        if abs(rows[col][col]) <= 1.0e-12:
            raise ValueError("Camera inverse_view_projection is singular or ill-conditioned.")
        for i in range(col + 1, 4):
            factor = rows[i][col] / rows[col][col]
            for j in range(col + 1, 4):
                rows[i][j] -= factor * rows[col][j]
    return matrix, depth


def _vector_length(vector: Sequence[float]) -> float:
    return math.hypot(*vector)


def _normalize(vector: Sequence[float]) -> tuple[float, float, float]:
    length = _vector_length(vector)
    if not math.isfinite(length) or length <= 1.0e-12:
        raise ValueError("Cannot normalize a zero-length camera ray.")
    return tuple(float(value) / length for value in vector)


def _matrix_point(matrix, point):
    result = tuple(
        sum(matrix[row * 4 + column] * point[column] for column in range(4))
        for row in range(4)
    )
    if not all(math.isfinite(value) for value in result) or abs(result[3]) <= 1.0e-12:
        raise ValueError("Camera unprojection produced a zero homogeneous divisor.")
    return tuple(result[index] / result[3] for index in range(3)), result[3]


def _camera_segment(matrix, x, y, depth):
    clip_x = 2 * _number(x, "x", normalized=True) - 1
    clip_y = 1 - 2 * _number(y, "y", normalized=True)
    near, near_w = _matrix_point(matrix, (clip_x, clip_y, depth[0], 1.0))
    far, far_w = _matrix_point(matrix, (clip_x, clip_y, depth[1], 1.0))
    if (near_w < 0) != (far_w < 0):
        raise ValueError("Camera clip interval crosses a zero homogeneous divisor.")
    offset = tuple(b - a for a, b in zip(near, far))
    return near, _normalize(offset), _vector_length(offset)


def camera_ray_from_normalized_pixel(
    inverse_view_projection: Sequence[float],
    x: float,
    y: float,
    clip_depth_range: Sequence[float] = (-1.0, 1.0),
) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Return a world-space ray for top-left-origin normalized image coordinates."""
    matrix, depth = _calibration(inverse_view_projection, clip_depth_range)
    origin, direction, _length = _camera_segment(matrix, x, y, depth)
    return origin, direction


def _solve_linear_3x3(matrix: Sequence[Sequence[float]], vector: Sequence[float]):
    augmented = [
        [float(value) for value in matrix[row]] + [float(vector[row])]
        for row in range(3)
    ]
    for column in range(3):
        pivot = max(range(column, 3), key=lambda row: abs(augmented[row][column]))
        if abs(augmented[pivot][column]) <= 1.0e-10:
            return None
        augmented[column], augmented[pivot] = augmented[pivot], augmented[column]
        divisor = augmented[column][column]
        augmented[column] = [value / divisor for value in augmented[column]]
        for row in range(3):
            if row == column:
                continue
            factor = augmented[row][column]
            augmented[row] = [
                augmented[row][index] - factor * augmented[column][index]
                for index in range(4)
            ]
    return tuple(augmented[index][3] for index in range(3))


def _ray_distance(point, origin, direction, far):
    delta = tuple(float(point[index]) - float(origin[index]) for index in range(3))
    along = sum(delta[index] * float(direction[index]) for index in range(3))
    if not math.isfinite(along) or along < -1.0e-8 or (far is not None and along > far + 1.0e-8):
        raise ValueError("Landmark is behind a camera or outside its clip interval.")
    closest = tuple(float(origin[index]) + along * float(direction[index]) for index in range(3))
    return _number(math.dist(point, closest), "Ray distance")


def triangulate_rays(
    rays: Iterable[Mapping[str, Any]],
) -> tuple[tuple[float, float, float], dict[str, float]]:
    """Find the confidence-weighted least-squares intersection of 3D rays."""
    matrix = [[0.0] * 3 for _index in range(3)]
    vector = [0.0] * 3
    accepted = []
    for ray in rays:
        if not isinstance(ray, Mapping):
            raise ValueError("Each ray requires a mapping.")
        origin = _coordinates(ray.get("origin"), 3, "Ray origin")
        direction = _normalize(_coordinates(ray.get("direction"), 3, "Ray direction"))
        weight = _number(ray.get("confidence", 1.0), "confidence", normalized=True)
        far = _number(ray["far"], "Ray length") if "far" in ray else None
        if weight <= 0.0:
            continue
        projector = [
            [
                (1.0 if row == column else 0.0) - direction[row] * direction[column]
                for column in range(3)
            ]
            for row in range(3)
        ]
        for row in range(3):
            for column in range(3):
                matrix[row][column] += weight * projector[row][column]
            vector[row] += weight * sum(
                projector[row][column] * origin[column] for column in range(3)
            )
        accepted.append((origin, direction, weight, far))
    if len(accepted) < 2:
        raise ValueError("At least two confident calibrated views are required.")
    point = _solve_linear_3x3(matrix, vector)
    if point is None or not all(math.isfinite(value) for value in point):
        raise ValueError("The landmark camera rays are parallel or ill-conditioned.")
    distances = [_ray_distance(point, origin, direction, far) for origin, direction, _, far in accepted]
    return point, {
        "view_count": float(len(accepted)),
        "mean_ray_error": sum(distance / len(distances) for distance in distances),
        "max_ray_error": max(distances),
        "mean_confidence": sum(item[2] for item in accepted) / float(len(accepted)),
    }


def triangulate_multiview_landmarks(
    views: Iterable[Mapping[str, Any]],
    *,
    minimum_confidence: float = 0.35,
    maximum_ray_error: float | None = None,
) -> tuple[dict[str, tuple[float, float, float]], dict[str, Any]]:
    """Triangulate normalized 2D detections from calibrated DCC captures."""
    minimum_confidence = _number(minimum_confidence, "minimum_confidence", normalized=True)
    if maximum_ray_error is not None:
        maximum_ray_error = _number(maximum_ray_error, "maximum_ray_error")
        if maximum_ray_error < 0:
            raise ValueError("maximum_ray_error cannot be negative.")
    rays_by_landmark: dict[str, list[dict[str, Any]]] = {}
    view_names = []
    for view in views:
        if not isinstance(view, Mapping):
            raise ValueError("Each calibrated view requires a mapping.")
        name = str(view.get("name") or f"view_{len(view_names) + 1}")
        if name in view_names:
            raise ValueError(f"Duplicate calibrated view name: {name}.")
        view_names.append(name)
        inverse, depth = _calibration(view.get("inverse_view_projection"),
                                      view.get("clip_depth_range", (-1.0, 1.0)))
        detections = view.get("detections", {})
        if not isinstance(detections, Mapping):
            raise ValueError(f"{name} requires a mapping of landmark detections.")
        for landmark, detection in detections.items():
            if not isinstance(landmark, str) or not landmark.strip() or not isinstance(detection, Mapping):
                raise ValueError(f"{name} contains a malformed landmark detection.")
            confidence = _number(detection.get("confidence", 0.0), "confidence", normalized=True)
            if confidence < minimum_confidence:
                continue
            x = _number(detection.get("x"), "x")
            y = _number(detection.get("y"), "y")
            if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
                continue
            origin, direction, far = _camera_segment(inverse, x, y, depth)
            rays_by_landmark.setdefault(landmark, []).append({
                "origin": origin,
                "direction": direction,
                "far": far,
                "confidence": confidence,
                "view": name,
            })

    points = {}
    accepted = {}
    rejected = {}
    for landmark, rays in sorted(rays_by_landmark.items()):
        try:
            point, metrics = triangulate_rays(rays)
        except ValueError as exc:
            rejected[landmark] = str(exc)
            continue
        if maximum_ray_error is not None and metrics["max_ray_error"] > maximum_ray_error:
            rejected[landmark] = (
                "view disagreement {:.5f} exceeds {:.5f}".format(
                    metrics["max_ray_error"], float(maximum_ray_error)
                )
            )
            continue
        points[landmark] = point
        accepted[landmark] = metrics
    return points, {
        "views": view_names,
        "accepted": accepted,
        "rejected": rejected,
        "minimum_confidence": float(minimum_confidence),
        "maximum_ray_error": maximum_ray_error,
    }


def detect_landmarks_in_images(
    views: Iterable[Mapping[str, Any]],
    *,
    landmark_names: Sequence[str] = DEFAULT_BIPED_LANDMARKS,
    model: str = "",
    base_url: str = "",
    timeout_seconds: int = 180,
) -> list[dict[str, Any]]:
    """Run the configured local visual model and attach normalized detections."""
    prepared = [dict(view) for view in views]
    if not prepared:
        raise ValueError("At least one calibrated image view is required.")
    try:
        from tech_connector.services.ollama_service import (
            OLLAMA_BASE_URL,
            track_desktop_model,
            model_for_role, short_task_models,
        )
    except Exception as exc:
        raise RuntimeError(f"The local visual-model service is unavailable: {exc}") from exc
    target_model = str(model or model_for_role("visual_media") or "").strip()
    if not target_model:
        raise RuntimeError("No visual-media model is configured.")
    image_data = []
    ordered_names = []
    for view in prepared:
        image_path = Path(str(view.get("image_path") or "")).expanduser()
        if not image_path.is_file():
            raise FileNotFoundError(f"Missing landmark capture: {image_path}")
        image_data.append(base64.b64encode(image_path.read_bytes()).decode("ascii"))
        name = str(view.get("name") or image_path.stem)
        if name in ordered_names:
            raise ValueError(f"Duplicate image view name: {name}.")
        view["name"] = name
        ordered_names.append(name)
    prompt = (
        "Identify anatomical joint pivots in each character image. Images are ordered as: "
        + ", ".join(ordered_names)
        + ". Return strict JSON only: {\"views\":{\"view_name\":{\"landmark\":"
          "{\"x\":0..1,\"y\":0..1,\"confidence\":0..1}}}}. Coordinates use the "
          "top-left image origin. Do not invent hidden landmarks; omit uncertain ones. "
          "Requested landmarks: "
        + ", ".join(str(name) for name in landmark_names)
    )
    local = not base_url or base_url.rstrip("/") == OLLAMA_BASE_URL
    models = short_task_models("visual") if local and not model and target_model in {"qwen3.5:4b", "ministral-3:3b"} else []
    errors = []
    for candidate in models or [target_model]:
        if local:
            track_desktop_model(candidate)
        try:
            detected_views = _read_landmark_views(base_url or OLLAMA_BASE_URL, candidate, prompt, image_data, timeout_seconds)
            if not isinstance(detected_views, dict) or not all(
                    isinstance(detected_views.get(name), dict) for name in ordered_names):
                raise ValueError("Missing a requested image view")
            for view in prepared:
                view["detections"] = detected_views[view["name"]]
                view["model"] = candidate
            return prepared
        except (OSError, ValueError, KeyError, TypeError) as exc:
            errors.append(f"{candidate}: {exc}")
    raise RuntimeError("Visual landmark request failed. " + " | ".join(errors))


def _read_landmark_views(base_url, target_model, prompt, image_data, timeout_seconds):
    request = urllib.request.Request(
        base_url.rstrip("/") + "/api/chat",
        data=json.dumps({
            "model": target_model,
            "stream": False,
            "format": "json",
            "messages": [{"role": "user", "content": prompt, "images": image_data}],
            "options": {"temperature": 0},
        }).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=int(timeout_seconds)) as response:
        envelope = json.loads(response.read().decode("utf-8"))
    content = ((envelope.get("message") or {}).get("content") or "").strip()
    detected = json.loads(content)
    return detected["views"]


def detect_and_triangulate_landmarks(
    views: Iterable[Mapping[str, Any]],
    **options: Any,
) -> tuple[dict[str, tuple[float, float, float]], dict[str, Any]]:
    """Detect 2D image landmarks, then triangulate accepted scene-space pivots."""
    detection_keys = {"landmark_names", "model", "base_url", "timeout_seconds"}
    detection_options = {key: value for key, value in options.items() if key in detection_keys}
    triangulation_options = {
        key: value for key, value in options.items()
        if key in {"minimum_confidence", "maximum_ray_error"}
    }
    detected_views = detect_landmarks_in_images(views, **detection_options)
    points, report = triangulate_multiview_landmarks(
        detected_views, **triangulation_options
    )
    report["source"] = "multi_view_image_detection"
    return points, report


__all__ = [
    "DEFAULT_BIPED_LANDMARKS",
    "camera_ray_from_normalized_pixel",
    "detect_and_triangulate_landmarks",
    "detect_landmarks_in_images",
    "triangulate_multiview_landmarks",
    "triangulate_rays",
]
