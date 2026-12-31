"""Project world coordinates and orbit, pan or frame a scene."""

from __future__ import annotations

from dataclasses import dataclass, field
import math


def saved_camera(document, previous: MayaViewportCamera) -> tuple[bool, MayaViewportCamera]:
    """Resolve the same authored lens and view for loading and native preview."""
    world = document.metadata.get("runtime_world") or {}
    camera = document.viewport.get("camera") or {}
    if not camera:
        runtime_camera = next((
            entity for entity in world.get("entities") or ()
            if isinstance(entity, dict) and dict(entity.get("camera") or {}).get("active")
        ), None)
        if runtime_camera is not None:
            camera_values = dict(runtime_camera.get("camera") or {})
            camera = {
                "eye": list(dict(runtime_camera.get("transform") or {}).get("position") or (0.0, 3.0, -12.0)),
                "target": list(camera_values.get("look_at") or (0.0, 1.0, 0.0)),
                "up": [0.0, 1.0, 0.0],
                "fov_degrees": float(camera_values.get("field_of_view", 58.0)),
            }
    result = MayaViewportCamera(
        eye=tuple(float(value) for value in camera.get("eye", previous.eye)),
        target=tuple(float(value) for value in camera.get("target", previous.target)),
        up=tuple(float(value) for value in camera.get("up", previous.up)),
        fov_degrees=float(camera.get("fov_degrees", previous.fov_degrees)),
        aspect_ratio=float(camera.get("aspect_ratio", previous.aspect_ratio)),
        near_clip=float(camera.get("near_clip", previous.near_clip)),
        far_clip=float(camera.get("far_clip", previous.far_clip)),
    )
    if any(len(vector) != 3 for vector in (result.eye, result.target, result.up)):
        raise ValueError("Camera eye, target and up must each contain three values.")
    return bool(camera), result


def camera_view_axes(eye, target, up, *, left_handed: bool):
    """Use the same screen basis for drawing, picking, dragging and navigation."""
    forward = _normalize_vector(_subtract_vectors(target, eye), (0.0, 0.0, 1.0))
    right = _normalize_vector(_cross_product(forward, up), _right_axis_for_view_direction(forward))
    vertical = _normalize_vector(_cross_product(right, forward), (0.0, 1.0, 0.0))
    # Garden's native player uses a left-handed view. Keep its up and depth
    # axes identical to the DCC view, including when the camera is pitched.
    return forward, _scale_vector(right, -1.0) if left_handed else right, vertical


@dataclass
class MayaViewportCamera:
    """Maya-style perspective camera: eye, pivot/target, up, and lens state."""

    eye: tuple[float, float, float] = (-1.9318516525781364, -1.035276180410083, -3.3460652149512318)
    target: tuple[float, float, float] = (0.0, 0.0, 0.0)
    up: tuple[float, float, float] = (-0.12940952255126034, 0.9659258262890683, -0.2241438680420134)
    fov_degrees: float = 45.0
    aspect_ratio: float = 0.0
    near_clip: float = 0.1
    far_clip: float = 100000.0
    left_handed: bool = field(default=False, init=False)

    def view_axes(self) -> tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]:
        return camera_view_axes(self.eye, self.target, self.up, left_handed=self.left_handed)

    @property
    def distance(self) -> float:
        return max(0.001, _vector_length(_subtract_vectors(self.eye, self.target)))

    def project_world_to_screen(self, point: tuple[float, float, float], view_w: float, view_h: float) -> tuple[float, float, float]:
        forward, right, up = self.view_axes()
        rel = _subtract_vectors(point, self.eye)
        cam_x = _dot_product(rel, right)
        cam_y = _dot_product(rel, up)
        cam_z = max(0.1, _dot_product(rel, forward))
        tan_half_fov = math.tan(math.radians(self.fov_degrees / 2.0))
        scale_y = 1.0 / max(1.0e-4, tan_half_fov)
        aspect = view_w / max(1.0, view_h)
        scale_x = scale_y / max(1.0e-4, aspect)
        sx = view_w * 0.5 + (cam_x * scale_x / cam_z) * (view_w * 0.5)
        sy = view_h * 0.5 - (cam_y * scale_y / cam_z) * (view_h * 0.5)
        return sx, sy, cam_z

    def tumble(self, delta_x: float, delta_y: float) -> None:
        offset = _subtract_vectors(self.eye, self.target)
        radius = max(0.001, _vector_length(offset))
        world_up = (0.0, 1.0, 0.0)
        # Treat drag as camera rotation: dragging right/down turns the camera
        # right/down, so projected scene content moves in the opposite direction.
        yaw = math.radians(float(delta_x) * (0.45 if self.left_handed else -0.45))
        pitch = math.radians(float(delta_y) * -0.45)

        yawed_offset = _rotate_vector_around_axis(offset, world_up, yaw)
        forward_after_yaw = _normalize_vector(_scale_vector(yawed_offset, -1.0), (0.0, 0.0, 1.0))
        right = _normalize_vector(_cross_product(forward_after_yaw, world_up), _right_axis_for_view_direction(forward_after_yaw))

        pitched_offset = _rotate_vector_around_axis(yawed_offset, right, pitch)
        pitched_forward = _normalize_vector(_scale_vector(pitched_offset, -1.0), forward_after_yaw)
        if abs(_dot_product(pitched_forward, world_up)) > 0.985:
            pitched_offset = yawed_offset
            pitched_forward = forward_after_yaw

        self.eye = _add_vectors(self.target, _scale_vector(_normalize_vector(pitched_offset, offset), radius))
        right = _normalize_vector(_cross_product(pitched_forward, world_up), right)
        self.up = _normalize_vector(_cross_product(right, pitched_forward), world_up)

    def track(self, delta_x: float, delta_y: float, view_w: float, view_h: float) -> None:
        _forward, right, up = self.view_axes()
        tan_half_fov = math.tan(math.radians(self.fov_degrees / 2.0))
        world_per_px_y = (2.0 * self.distance * tan_half_fov) / max(1.0, view_h)
        world_per_px_x = world_per_px_y * (view_w / max(1.0, view_h))
        move = _add_vectors(_scale_vector(right, -delta_x * world_per_px_x), _scale_vector(up, delta_y * world_per_px_y))
        self.eye = _add_vectors(self.eye, move)
        self.target = _add_vectors(self.target, move)

    def dolly(self, delta_y: float) -> None:
        factor = 1.0 + max(-0.75, min(0.75, float(delta_y) * 0.01))
        direction = _subtract_vectors(self.eye, self.target)
        distance = max(0.35, min(80.0, _vector_length(direction) * factor))
        self.eye = _add_vectors(self.target, _scale_vector(_normalize_vector(direction, (0.0, 0.0, -1.0)), distance))

    def frame_bounds(self, min_point: tuple[float, float, float], max_point: tuple[float, float, float]) -> None:
        center = tuple((min_point[i] + max_point[i]) * 0.5 for i in range(3))
        radius = max(0.001, _vector_length(tuple((max_point[i] - min_point[i]) * 0.5 for i in range(3))))
        view_dir = _normalize_vector(_subtract_vectors(self.eye, self.target), (0.0, 0.0, -1.0))
        distance = max(4.0, radius / max(0.1, math.tan(math.radians(self.fov_degrees / 2.0))) * 1.4)
        self.target = center
        self.eye = _add_vectors(center, _scale_vector(view_dir, distance))

    def focus(self, target: tuple[float, float, float]) -> None:
        view_dir = _normalize_vector(_subtract_vectors(self.eye, self.target), (0.0, 0.0, -1.0))
        distance = self.distance
        self.target = target
        self.eye = _add_vectors(target, _scale_vector(view_dir, distance))


def _add_vectors(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return a[0] + b[0], a[1] + b[1], a[2] + b[2]


def _subtract_vectors(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return a[0] - b[0], a[1] - b[1], a[2] - b[2]


def _scale_vector(v: tuple[float, float, float], scale: float) -> tuple[float, float, float]:
    return v[0] * scale, v[1] * scale, v[2] * scale


def _dot_product(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross_product(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _rotate_vector_around_axis(
    vector: tuple[float, float, float],
    axis: tuple[float, float, float],
    radians_: float,
) -> tuple[float, float, float]:
    axis = _normalize_vector(axis, (0.0, 1.0, 0.0))
    cos_a = math.cos(radians_)
    sin_a = math.sin(radians_)
    term_a = _scale_vector(vector, cos_a)
    term_b = _scale_vector(_cross_product(axis, vector), sin_a)
    term_c = _scale_vector(axis, _dot_product(axis, vector) * (1.0 - cos_a))
    return _add_vectors(_add_vectors(term_a, term_b), term_c)


def _vector_length(v: tuple[float, float, float]) -> float:
    return math.sqrt(_dot_product(v, v))


def _normalize_vector(
    v: tuple[float, float, float],
    fallback: tuple[float, float, float],
) -> tuple[float, float, float]:
    length = _vector_length(v)
    if length < 1.0e-6:
        return fallback
    return v[0] / length, v[1] / length, v[2] / length


def _right_axis_for_view_direction(forward: tuple[float, float, float]) -> tuple[float, float, float]:
    world_up = (0.0, 1.0, 0.0)
    right = _cross_product(forward, world_up)
    if _vector_length(right) < 1.0e-4:
        right = _cross_product(forward, (1.0, 0.0, 0.0))
    return _normalize_vector(right, (1.0, 0.0, 0.0))
