"""Choose visible scene objects and convert between shared and host coordinates."""

from __future__ import annotations

from typing import Any
from PySide6.QtGui import QColor, QImage
from tech_connector.game_engine.scene.coordinate_space_service import (
    provider_native_to_shared,
    shared_to_provider_native,
)
from tech_connector.ui.dcc_viewer.mesh_painter.workers import SceneProxyInstance


def dcc_provider_base_key(provider_id: str) -> str:
    return str(provider_id or "").strip().lower().split(":", 1)[0]


LIVE_SOURCE_SELECTION_PROVIDERS = frozenset({"maya", "blender", "unreal"})


def scene_proxy_uses_live_source(proxy: SceneProxyInstance | dict[str, Any] | None) -> bool:
    """Return whether selecting the proxy should also select it in a live DCC.

    Converted scenes retain source provenance, but their provider is Tech
    Connector and their data is embedded.  They must never wake a bridge just
    because the original object came from Maya or another DCC.
    """
    return bool(
        isinstance(proxy, (dict, SceneProxyInstance))
        and dcc_provider_base_key(str(proxy.get("provider_id") or ""))
        in LIVE_SOURCE_SELECTION_PROVIDERS
    )


PROVIDER_VIEW_COLORS: dict[str, tuple[QColor, QColor]] = {
    "maya": (QColor(74, 170, 255, 190), QColor(130, 215, 255, 235)),
    "blender": (QColor(255, 145, 55, 190), QColor(255, 195, 125, 235)),
    "motionbuilder": (QColor(78, 220, 145, 190), QColor(155, 255, 205, 235)),
    "houdini": (QColor(110, 205, 235, 190), QColor(175, 240, 255, 235)),
    "unreal": (QColor(170, 125, 255, 190), QColor(215, 190, 255, 235)),
    "unity": (QColor(210, 210, 220, 190), QColor(245, 245, 255, 235)),
    "3dsmax": (QColor(95, 205, 180, 190), QColor(160, 245, 220, 235)),
    "tech_connector": (QColor(235, 215, 90, 190), QColor(255, 238, 145, 235)),
}


def provider_view_colors(provider_id: str) -> tuple[QColor, QColor]:
    return PROVIDER_VIEW_COLORS.get(
        dcc_provider_base_key(provider_id),
        (QColor(120, 155, 190, 190), QColor(185, 230, 255, 235)),
    )


def active_dcc_plate_provider(owner: Any) -> str:
    """Use a live DCC plate only when its image belongs to the selected source."""
    if str(getattr(owner, "viewport_display_source", "compiled") or "compiled").lower() != "dcc":
        return ""
    selected = str(getattr(owner, "active_dcc_view_provider", "") or "").lower()
    frame = getattr(owner, "_dcc_stream_frame", None)
    frame_provider = str(getattr(owner, "_dcc_stream_provider", "") or "").lower()
    if selected and selected == frame_provider and isinstance(frame, QImage) and not frame.isNull():
        return selected
    return ""


def scene_proxy_draws_filled_surface(proxy: SceneProxyInstance | dict[str, Any] | None) -> bool:
    if not isinstance(proxy, (dict, SceneProxyInstance)):
        return True
    if str(proxy.get("representation") or "").lower() == "mesh":
        return True
    values = " ".join(
        [
            str(proxy.get("object_type") or ""),
            str(proxy.get("type") or ""),
            " ".join(str(item) for item in (proxy.get("shape_types") or [])),
            str(proxy.get("name") or ""),
        ]
    ).lower()
    return not any(
        token in values
        for token in (
            "joint",
            "constraint",
            "nurbssurface",
            "nurbscurve",
            "nurbs",
            "curve",
            "ctrl",
            "control",
            "space",
            "target",
            "locator",
            "ikhandle",
        )
    )


def scene_proxy_bounds_visible(
    proxy: SceneProxyInstance | dict[str, Any] | None,
    *,
    selected: bool = False,
) -> bool:
    """Hide wire-only bounds placeholders until their source object is selected."""
    if not isinstance(proxy, (dict, SceneProxyInstance)):
        return True
    if str(proxy.get("representation") or "").lower() != "bounds":
        return True
    if proxy.get("curve_paths"):
        return False
    if dcc_provider_base_key(str(proxy.get("provider_id") or "")) == "maya":
        shape_types = {str(value).lower() for value in (proxy.get("shape_types") or [])}
        if str(proxy.get("object_type") or "").lower() != "mesh" and "mesh" not in shape_types:
            return selected
    return scene_proxy_draws_filled_surface(proxy) or selected


def scene_proxy_needs_control_marker(proxy: SceneProxyInstance | dict[str, Any] | None) -> bool:
    """Show a selectable point when Maya did not return a control curve path."""
    if not isinstance(proxy, (dict, SceneProxyInstance)) or proxy.get("curve_paths"):
        return False
    if dcc_provider_base_key(str(proxy.get("provider_id") or "")) != "maya":
        return False
    if str(proxy.get("representation") or "").lower() != "bounds":
        return False
    kinds = " ".join([str(proxy.get("object_type") or proxy.get("type") or ""),
                      " ".join(str(kind) for kind in (proxy.get("shape_types") or []))]).lower()
    return any(token in kinds for token in ("nurbscurve", "joint", "locator", "ikhandle"))


def frameable_scene_points(mesh: Any) -> list[tuple[float, float, float]]:
    """Frame actual visible scene content, excluding hidden rig bounds boxes."""
    vertices = getattr(mesh, "vertices", []) or []
    proxies = getattr(mesh, "scene_proxy_objects", []) or []
    if not proxies:
        return [(float(v.x), float(v.y), float(v.z)) for v in vertices]
    points: list[tuple[float, float, float]] = []
    curve_points: list[tuple[float, float, float]] = []
    for proxy in proxies:
        if not isinstance(proxy, (dict, SceneProxyInstance)) or not bool(proxy.get("visible", True)):
            continue
        for path in proxy.get("curve_paths") or []:
            curve_points.extend(
                (float(point[0]), float(point[1]), float(point[2]))
                for point in path if isinstance(point, (list, tuple)) and len(point) >= 3
            )
        if scene_proxy_needs_control_marker(proxy):
            center = proxy.get("center") or ()
            if isinstance(center, (list, tuple)) and len(center) >= 3:
                curve_points.append((float(center[0]), float(center[1]), float(center[2])))
        if not scene_proxy_bounds_visible(proxy):
            continue
        mesh_data = proxy.get("mesh_data")
        start = int(mesh_data.get("vertex_start", 0) if isinstance(mesh_data, dict) else getattr(mesh_data, "vertex_start", 0) or 0)
        count = int(mesh_data.get("vertex_count", 0) if isinstance(mesh_data, dict) else getattr(mesh_data, "vertex_count", 0) or 0)
        points.extend(
            (float(v.x), float(v.y), float(v.z))
            for v in vertices[max(0, start):min(len(vertices), start + max(0, count))]
        )
    if not points:
        return curve_points
    limits = [(min(p[axis] for p in points), max(p[axis] for p in points)) for axis in range(3)]
    extent = max(maximum - minimum for minimum, maximum in limits)
    margin = max(0.1, extent * 2.0)
    points.extend(
        point for point in curve_points
        if all(minimum - margin <= point[axis] <= maximum + margin for axis, (minimum, maximum) in enumerate(limits))
    )
    return points


def normalization_scene_objects(objects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep large rig helpers from shrinking visible meshes to a speck."""
    meshes = [
        obj for obj in objects
        if bool(obj.get("visible", True)) and (
            str((obj.get("geometry") if isinstance(obj.get("geometry"), dict) else {}).get("representation") or "").lower() == "mesh"
            or "mesh" in str(obj.get("type") or "").lower()
            or any("mesh" in str(kind).lower() for kind in (obj.get("shape_types") or []))
        )
    ]
    return meshes or [obj for obj in objects if bool(obj.get("visible", True))] or objects


def provider_world_to_view(
    provider_id: str,
    x: float,
    y: float,
    z: float,
    unit_linear: str | None = None,
    up_axis: str | None = None,
) -> tuple[float, float, float]:
    """Convert provider-native coordinates into canonical Tech Connector shared space."""
    return provider_native_to_shared(dcc_provider_base_key(provider_id), (x, y, z), unit_linear, up_axis)


def provider_view_to_world(
    provider_id: str,
    x: float,
    y: float,
    z: float,
    unit_linear: str | None = None,
    up_axis: str | None = None,
) -> tuple[float, float, float]:
    """Convert canonical Tech Connector shared coordinates back into provider-native space."""
    return shared_to_provider_native(dcc_provider_base_key(provider_id), (x, y, z), unit_linear, up_axis)
