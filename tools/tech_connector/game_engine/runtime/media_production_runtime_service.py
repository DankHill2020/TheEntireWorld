"""Portable execution semantics for authored media-production products.

This module deliberately evaluates timing, selection, optical, color and
compositing contracts without claiming that a platform decoder, encoder or
capture device was opened.  Native backend evidence is reported separately.
"""

from __future__ import annotations

from copy import deepcopy
import math
from typing import Any, Mapping


def execute_media_production(
    type_id: str,
    properties: Mapping[str, Any],
    context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    values = deepcopy(dict(properties or {}))
    runtime = deepcopy(dict(context or {}))
    resolved = str(type_id).casefold()
    handlers = {
        "tc.media_source": _media_source,
        "tc.media_playlist": _playlist,
        "tc.media_proxy_set": _proxy_set,
        "tc.subtitle_track": _subtitles,
        "tc.image_sequence": _image_sequence,
        "tc.capture_profile": _capture,
        "tc.compositing_graph": _compositing_graph,
        "tc.camera_profile": _camera,
        "tc.lens_distortion_profile": _lens_distortion,
        "tc.color_transform": _color_transform,
    }
    handler = handlers.get(resolved)
    if handler is None:
        raise ValueError(f"No portable media runtime is registered for {type_id}.")
    return {
        "schema": "tech_connector.media_production_execution.v1",
        "type_id": resolved,
        "status": "succeeded",
        "runtime_state": runtime,
        **handler(values, runtime),
    }


def _frame_rate(values: Mapping[str, Any]) -> float:
    numerator, denominator = list(values.get("frame_rate") or (24, 1))[:2]
    return float(numerator) / max(1e-12, float(denominator))


def _media_source(values: Mapping[str, Any], runtime: Mapping[str, Any]) -> dict[str, Any]:
    duration = max(0.0, float(values.get("duration") or 0.0))
    requested = max(0.0, float(runtime.get("time_seconds", runtime.get("time", 0.0))))
    looping = bool(runtime.get("loop", False))
    time_seconds = requested % duration if duration > 0.0 and looping else min(requested, duration) if duration > 0.0 else requested
    fps = _frame_rate(values)
    return {
        "uri": str(values.get("uri") or ""),
        "source_kind": str(values.get("source_kind") or "file"),
        "time_seconds": time_seconds,
        "frame_index": max(0, int(math.floor(time_seconds * fps + 1e-9))),
        "frame_rate": fps,
        "duration": duration,
        "ended": duration > 0.0 and not looping and requested >= duration,
        "decoder_opened": bool(runtime.get("decoder_opened", False)),
    }


def _playlist(values: Mapping[str, Any], runtime: Mapping[str, Any]) -> dict[str, Any]:
    items = [deepcopy(dict(row)) if isinstance(row, Mapping) else deepcopy(row) for row in values.get("items") or ()]
    order = list(range(len(items)))
    if bool(values.get("shuffle")) and order:
        import random
        random.Random(int(runtime.get("seed", 0))).shuffle(order)
    requested = max(0, int(runtime.get("index", 0)))
    if order and bool(values.get("loop")):
        requested %= len(order)
    valid = 0 <= requested < len(order)
    source_index = order[requested] if valid else None
    return {
        "item": deepcopy(items[source_index]) if source_index is not None else None,
        "playlist_index": requested,
        "source_index": source_index,
        "order": order,
        "ended": bool(items) and not valid,
    }


def _proxy_set(values: Mapping[str, Any], runtime: Mapping[str, Any]) -> dict[str, Any]:
    requested_tier = str(runtime.get("tier") or values.get("default_tier") or "preview")
    platform = str(runtime.get("platform") or "desktop")
    bandwidth = float(runtime.get("bandwidth_mbps", math.inf))
    candidates = []
    for row in values.get("proxies") or ():
        if not isinstance(row, Mapping):
            continue
        item = deepcopy(dict(row))
        row_platform = str(item.get("platform") or "any")
        if row_platform not in {"", "any", platform}:
            continue
        required = float(item.get("minimum_bandwidth_mbps", item.get("bitrate_mbps", 0.0)) or 0.0)
        if required <= bandwidth:
            candidates.append(item)
    selected = next((row for row in candidates if str(row.get("tier") or "") == requested_tier), None)
    if selected is None and candidates:
        selected = max(candidates, key=lambda row: float(row.get("bitrate_mbps", 0.0) or 0.0))
    return {
        "selected_proxy": selected,
        "selected_asset_id": str((selected or {}).get("asset_id") or values.get("source_asset_id") or ""),
        "fell_back_to_source": selected is None,
        "requested_tier": requested_tier,
    }


def _subtitles(values: Mapping[str, Any], runtime: Mapping[str, Any]) -> dict[str, Any]:
    time_seconds = float(runtime.get("time_seconds", runtime.get("time", 0.0)))
    active = [deepcopy(dict(row)) for row in values.get("cues") or () if isinstance(row, Mapping) and float(row.get("start", 0.0)) <= time_seconds < float(row.get("end", 0.0))]
    return {"time_seconds": time_seconds, "active_cues": active, "locale": str(values.get("locale") or "en"), "kind": str(values.get("kind") or "subtitles")}


def _image_sequence(values: Mapping[str, Any], runtime: Mapping[str, Any]) -> dict[str, Any]:
    first = int(values.get("first_frame", 0)); last = int(values.get("last_frame", first)); fps = _frame_rate(values)
    raw = first + max(0, int(math.floor(float(runtime.get("time_seconds", runtime.get("time", 0.0))) * fps + 1e-9)))
    looping = bool(runtime.get("loop", False)); count = max(1, last - first + 1)
    frame = first + ((raw - first) % count) if looping else min(last, raw)
    pattern = str(values.get("pattern") or "")
    try:
        path = pattern.format(frame=frame)
    except (IndexError, KeyError, ValueError):
        path = pattern.replace("####", f"{frame:04d}").replace("%04d", f"{frame:04d}")
    return {"frame": frame, "path": path, "frame_rate": fps, "ended": not looping and raw > last, "missing_frame_policy": str(values.get("missing_frame_policy") or "hold")}


def _capture(values: Mapping[str, Any], runtime: Mapping[str, Any]) -> dict[str, Any]:
    width, height = [max(1, int(value)) for value in list(values.get("resolution") or (1920, 1080))[:2]]
    fps = _frame_rate(values)
    return {
        "source": str(values.get("source") or "viewport"), "resolution": [width, height],
        "frame_rate": fps, "codec": str(values.get("codec") or "h264"),
        "container": str(values.get("container") or "mp4"), "audio": bool(values.get("audio", True)),
        "frame_duration_seconds": 1.0 / fps, "encoder_opened": bool(runtime.get("encoder_opened", False)),
        "capture_device_opened": bool(runtime.get("capture_device_opened", False)),
    }


def _pixel(value: Any) -> list[float]:
    result = [float(component) for component in (value or (0.0, 0.0, 0.0, 0.0))]
    return (result + [0.0, 0.0, 0.0, 1.0])[:4]


def _compositing_graph(values: Mapping[str, Any], runtime: Mapping[str, Any]) -> dict[str, Any]:
    state = {str(key): _pixel(value) for key, value in dict(runtime.get("inputs") or {}).items()}
    for row in values.get("nodes") or ():
        if not isinstance(row, Mapping):
            continue
        node = dict(row); node_id = str(node.get("id") or ""); kind = str(node.get("kind") or "output"); inputs = [state.get(str(key), [0.0, 0.0, 0.0, 0.0]) for key in node.get("inputs") or ()]
        if kind in {"source", "constant"}:
            state[node_id] = _pixel(node.get("color", runtime.get("inputs", {}).get(node_id)))
        elif kind in {"over", "blend"} and inputs:
            foreground = inputs[0]; background = inputs[1] if len(inputs) > 1 else [0.0, 0.0, 0.0, 0.0]; alpha = max(0.0, min(1.0, foreground[3] * float(node.get("opacity", 1.0))))
            state[node_id] = [foreground[i] * alpha + background[i] * (1.0 - alpha) for i in range(3)] + [alpha + background[3] * (1.0 - alpha)]
        elif kind == "multiply" and inputs:
            other = inputs[1] if len(inputs) > 1 else _pixel(node.get("color", [1, 1, 1, 1])); state[node_id] = [inputs[0][i] * other[i] for i in range(4)]
        else:
            state[node_id] = list(inputs[0]) if inputs else state.get(node_id, [0.0, 0.0, 0.0, 0.0])
    output_id = str(values.get("output_node_id") or "output")
    return {"pixel": state.get(output_id, [0.0, 0.0, 0.0, 0.0]), "node_values": state, "output_node_id": output_id}


def _camera(values: Mapping[str, Any], runtime: Mapping[str, Any]) -> dict[str, Any]:
    width, height = [float(value) for value in list(values.get("sensor_size") or (36.0, 24.0))[:2]]; focal = float(values.get("focal_length") or 50.0)
    horizontal = math.degrees(2.0 * math.atan(width / (2.0 * focal))); vertical = math.degrees(2.0 * math.atan(height / (2.0 * focal)))
    distance = max(1e-9, float(runtime.get("subject_distance", values.get("focus_distance") or 1000.0))); aperture = float(values.get("aperture") or 2.8)
    return {"horizontal_fov_degrees": horizontal, "vertical_fov_degrees": vertical, "aperture": aperture, "focus_distance": float(values.get("focus_distance") or 1000.0), "circle_of_confusion": abs(distance - float(values.get("focus_distance") or 1000.0)) * focal / (aperture * distance)}


def _distort(point: list[float], values: Mapping[str, Any]) -> list[float]:
    x, y = point; cx, cy = [float(value) for value in list(values.get("principal_point") or (0.5, 0.5))[:2]]; c = dict(values.get("coefficients") or {})
    dx, dy = x - cx, y - cy; r2 = dx * dx + dy * dy; radial = 1.0 + float(c.get("k1", 0.0)) * r2 + float(c.get("k2", 0.0)) * r2 * r2 + float(c.get("k3", 0.0)) * r2 * r2 * r2
    p1, p2 = float(c.get("p1", 0.0)), float(c.get("p2", 0.0))
    return [cx + dx * radial + 2.0 * p1 * dx * dy + p2 * (r2 + 2.0 * dx * dx), cy + dy * radial + p1 * (r2 + 2.0 * dy * dy) + 2.0 * p2 * dx * dy]


def _lens_distortion(values: Mapping[str, Any], runtime: Mapping[str, Any]) -> dict[str, Any]:
    point = [float(value) for value in list(runtime.get("point") or (0.5, 0.5))[:2]]
    if bool(runtime.get("undistort", False)):
        estimate = list(point)
        for _ in range(max(1, int(runtime.get("iterations", 8)))):
            projected = _distort(estimate, values); estimate[0] += point[0] - projected[0]; estimate[1] += point[1] - projected[1]
        output = estimate
    else:
        output = _distort(point, values)
    return {"point": output, "input_point": point, "undistorted": bool(runtime.get("undistort", False)), "model": str(values.get("model") or "brown_conrady")}


def _color_transform(values: Mapping[str, Any], runtime: Mapping[str, Any]) -> dict[str, Any]:
    rgb = [float(value) for value in list(runtime.get("rgb") or (0.0, 0.0, 0.0))[:3]]; matrix = values.get("matrix") or [[1, 0, 0], [0, 1, 0], [0, 0, 1]]; offset = values.get("offset") or [0, 0, 0]
    transformed = [sum(float(matrix[row][column]) * rgb[column] for column in range(3)) + float(offset[row]) for row in range(3)]
    return {"rgb": transformed, "input_rgb": rgb, "input_space": str(values.get("input_space") or "srgb"), "output_space": str(values.get("output_space") or "linear_srgb")}


__all__ = ["execute_media_production"]
