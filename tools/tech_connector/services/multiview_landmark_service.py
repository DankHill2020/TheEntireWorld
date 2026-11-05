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


def _vector_length(vector: Sequence[float]) -> float:
    return math.sqrt(sum(float(value) * float(value) for value in vector))


def _normalize(vector: Sequence[float]) -> tuple[float, float, float]:
    length = _vector_length(vector)
    if length <= 1.0e-12:
        raise ValueError("Cannot normalize a zero-length camera ray.")
    return tuple(float(value) / length for value in vector)


def _matrix_point(matrix: Sequence[float], point: Sequence[float]) -> tuple[float, float, float]:
    if len(matrix) != 16:
        raise ValueError("inverse_view_projection must contain 16 row-major values.")
    x, y, z, w = (float(value) for value in point)
    result = tuple(
        sum(float(matrix[row * 4 + column]) * (x, y, z, w)[column] for column in range(4))
        for row in range(4)
    )
    if abs(result[3]) <= 1.0e-12:
        raise ValueError("Camera unprojection produced a zero homogeneous divisor.")
    return tuple(result[index] / result[3] for index in range(3))


def camera_ray_from_normalized_pixel(
    inverse_view_projection: Sequence[float],
    x: float,
    y: float,
    clip_depth_range: Sequence[float] = (-1.0, 1.0),
) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Return a world-space ray for top-left-origin normalized image coordinates."""
    if len(clip_depth_range) != 2:
        raise ValueError("clip_depth_range must contain near and far clip Z values.")
    clip_x = (float(x) * 2.0) - 1.0
    clip_y = 1.0 - (float(y) * 2.0)
    near = _matrix_point(
        inverse_view_projection,
        (clip_x, clip_y, float(clip_depth_range[0]), 1.0),
    )
    far = _matrix_point(
        inverse_view_projection,
        (clip_x, clip_y, float(clip_depth_range[1]), 1.0),
    )
    return near, _normalize(tuple(far[index] - near[index] for index in range(3)))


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


def _ray_distance(point: Sequence[float], origin: Sequence[float], direction: Sequence[float]) -> float:
    delta = tuple(float(point[index]) - float(origin[index]) for index in range(3))
    along = sum(delta[index] * float(direction[index]) for index in range(3))
    closest = tuple(float(origin[index]) + along * float(direction[index]) for index in range(3))
    return _vector_length(tuple(float(point[index]) - closest[index] for index in range(3)))


def triangulate_rays(
    rays: Iterable[Mapping[str, Any]],
) -> tuple[tuple[float, float, float], dict[str, float]]:
    """Find the confidence-weighted least-squares intersection of 3D rays."""
    matrix = [[0.0] * 3 for _index in range(3)]
    vector = [0.0] * 3
    accepted = []
    for ray in rays:
        origin = tuple(float(value) for value in ray["origin"])
        direction = _normalize(ray["direction"])
        weight = max(0.0, float(ray.get("confidence", 1.0)))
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
        accepted.append((origin, direction, weight))
    if len(accepted) < 2:
        raise ValueError("At least two confident calibrated views are required.")
    point = _solve_linear_3x3(matrix, vector)
    if point is None:
        raise ValueError("The landmark camera rays are parallel or ill-conditioned.")
    distances = [_ray_distance(point, origin, direction) for origin, direction, _weight in accepted]
    return point, {
        "view_count": float(len(accepted)),
        "mean_ray_error": sum(distances) / float(len(distances)),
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
    rays_by_landmark: dict[str, list[dict[str, Any]]] = {}
    view_names = []
    for view in views:
        name = str(view.get("name") or "view")
        view_names.append(name)
        inverse = view.get("inverse_view_projection")
        if not isinstance(inverse, (list, tuple)) or len(inverse) != 16:
            raise ValueError(f"{name} is missing a 16-value inverse_view_projection matrix.")
        depth_range = view.get("clip_depth_range") or (-1.0, 1.0)
        for landmark, detection in (view.get("detections") or {}).items():
            confidence = float((detection or {}).get("confidence", 0.0))
            if confidence < minimum_confidence:
                continue
            x = float(detection["x"])
            y = float(detection["y"])
            if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
                continue
            origin, direction = camera_ray_from_normalized_pixel(
                inverse, x, y, depth_range
            )
            rays_by_landmark.setdefault(str(landmark), []).append({
                "origin": origin,
                "direction": direction,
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
            model_for_role,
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
        ordered_names.append(str(view.get("name") or image_path.stem))
    prompt = (
        "Identify anatomical joint pivots in each character image. Images are ordered as: "
        + ", ".join(ordered_names)
        + ". Return strict JSON only: {\"views\":{\"view_name\":{\"landmark\":"
          "{\"x\":0..1,\"y\":0..1,\"confidence\":0..1}}}}. Coordinates use the "
          "top-left image origin. Do not invent hidden landmarks; omit uncertain ones. "
          "Requested landmarks: "
        + ", ".join(str(name) for name in landmark_names)
    )
    request = urllib.request.Request(
        (base_url or OLLAMA_BASE_URL).rstrip("/") + "/api/chat",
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
    detected_views = detected.get("views") or {}
    for view in prepared:
        name = str(view.get("name") or "")
        view["detections"] = detected_views.get(name) or {}
    return prepared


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
