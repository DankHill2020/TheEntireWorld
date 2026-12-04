"""Deterministic evaluation for production animation assets."""

from __future__ import annotations

from copy import deepcopy
import bisect
import math
from typing import Any, Callable, Mapping, Optional, Tuple

from tech_connector.game_engine.assets.motion_matching_service import select_pose_search_vector


AssetResolver = Callable[[str], Optional[Tuple[str, Mapping[str, Any]]]]


def execute_animation_production(
    type_id: str, properties: Mapping[str, Any], context: Mapping[str, Any] | None = None,
    *, resolve_asset: AssetResolver | None = None,
) -> dict[str, Any]:
    values = deepcopy(dict(properties or {})); runtime = deepcopy(dict(context or {})); kind = str(type_id).casefold()
    if kind == "tc.animation_take": return _take(values, runtime)
    if kind == "tc.animation_layer_stack": return _layer_stack(values, runtime, resolve_asset)
    if kind == "tc.animation_montage": return _montage(values, runtime, resolve_asset)
    if kind == "tc.additive_animation": return _additive(values, runtime, resolve_asset)
    if kind == "tc.animation_event_track": return _events(values, runtime)
    if kind == "tc.curve_set": return _curves(values, runtime)
    if kind == "tc.motion_trajectory": return _trajectory(values, runtime)
    if kind == "tc.root_motion_profile": return _root_motion(values, runtime)
    if kind == "tc.pose_asset": return _pose(values, runtime)
    if kind == "tc.sync_marker_set": return _sync_markers(values, runtime)
    if kind == "tc.motion_matching_database": return _motion_matching(values, runtime)
    if kind == "tc.camera_animation": return _camera_animation(values, runtime)
    if kind == "tc.shot_sequence": return _shot_sequence(values, runtime)
    if kind == "tc.cinematic_camera": return _cinematic_camera(values, runtime)
    if kind == "tc.lens_calibration": return _lens_calibration(values, runtime)
    if kind == "tc.render_queue_preset": return _render_queue(values, runtime)
    raise ValueError(f"No animation-production runtime is registered for {type_id}.")


def _receipt(type_id: str, status: str, runtime: Mapping[str, Any], **extra: Any) -> dict[str, Any]:
    return {"schema": "tech_connector.animation_production_execution.v1", "type_id": type_id,
            "status": status, "runtime_state": deepcopy(dict(runtime)), **extra}


def _lerp_value(first: Any, second: Any, alpha: float) -> Any:
    if isinstance(first, (int, float)) and isinstance(second, (int, float)):
        return float(first) + (float(second) - float(first)) * alpha
    if isinstance(first, (list, tuple)) and isinstance(second, (list, tuple)) and len(first) == len(second):
        return [_lerp_value(a, b, alpha) for a, b in zip(first, second)]
    if isinstance(first, Mapping) and isinstance(second, Mapping):
        return {key: _lerp_value(first.get(key), second.get(key), alpha) if key in first and key in second else deepcopy(first.get(key, second.get(key))) for key in set(first) | set(second)}
    return deepcopy(first if alpha < 0.5 else second)


def _sample_frame_keys(keys: list[Mapping[str, Any]], frame: float) -> Any:
    ordered = sorted((dict(row) for row in keys), key=lambda row: float(row.get("frame", row.get("time", 0.0))))
    if not ordered: return 0.0
    frames = [float(row.get("frame", row.get("time", 0.0))) for row in ordered]; index = bisect.bisect_right(frames, frame)
    if index <= 0: return deepcopy(ordered[0].get("value", 0.0))
    if index >= len(ordered): return deepcopy(ordered[-1].get("value", 0.0))
    left, right = ordered[index - 1], ordered[index]; lo, hi = frames[index - 1], frames[index]
    return _lerp_value(left.get("value", 0.0), right.get("value", 0.0), (frame - lo) / max(1e-12, hi - lo))


def _camera_animation(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    rate = max(1e-9, float(values.get("sample_rate") or 30.0)); start, end = [float(value) for value in list(values.get("frame_range") or (0, 150))[:2]]
    frame = float(runtime.get("frame", start + float(runtime.get("time_seconds", 0.0)) * rate)); looping = bool(runtime.get("loop", False))
    if looping and end > start: frame = start + ((frame - start) % (end - start))
    frame = min(end, max(start, frame)); sampled = {}
    for row in values.get("channels") or ():
        if not isinstance(row, Mapping) or not row.get("name"): continue
        sampled[str(row["name"])] = _sample_frame_keys(list(row.get("keys") or ()), frame)
    return _receipt("tc.camera_animation", "playing" if frame < end else "completed", runtime, frame=frame, time_seconds=(frame - start) / rate, sampled_channels=sampled, camera_asset_id=str(values.get("camera_asset_id") or ""))


def _shot_sequence(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    rate = max(1e-9, float(values.get("display_rate") or 24.0)); frame = float(runtime.get("frame", float(runtime.get("time_seconds", 0.0)) * rate))
    shots = sorted((deepcopy(dict(row)) for row in values.get("shots") or () if isinstance(row, Mapping)), key=lambda row: float(row.get("start_frame", 0.0)))
    active = next((row for row in shots if float(row.get("start_frame", 0.0)) <= frame < float(row.get("end_frame", row.get("start_frame", 0.0)))), None)
    if active is not None: active["local_frame"] = frame - float(active.get("start_frame", 0.0)) + float(active.get("source_start_frame", 0.0))
    return _receipt("tc.shot_sequence", "playing" if active else "completed" if shots and frame >= float(shots[-1].get("end_frame", 0.0)) else "waiting", runtime, frame=frame, time_seconds=frame / rate, active_shot=active, shots=shots)


def _cinematic_camera(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    sensor = [float(value) for value in list(values.get("sensor_size") or (36.0, 24.0))[:2]]; focal = max(1e-9, float(runtime.get("focal_length", values.get("focal_length") or 50.0)))
    fov = [math.degrees(2.0 * math.atan(axis / (2.0 * focal))) for axis in sensor]; focus = float(runtime.get("focus_distance", values.get("focus_distance") or 1000.0)); subject = max(1e-9, float(runtime.get("subject_distance", focus))); aperture = max(1e-9, float(runtime.get("aperture", values.get("aperture") or 2.8)))
    return _receipt("tc.cinematic_camera", "succeeded", runtime, focal_length=focal, sensor_size=sensor, horizontal_fov_degrees=fov[0], vertical_fov_degrees=fov[1], aperture=aperture, focus_distance=focus, circle_of_confusion=abs(subject - focus) * focal / (aperture * subject), lens_calibration_asset_id=str(values.get("lens_calibration_asset_id") or ""))


def _lens_calibration(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    samples = [deepcopy(dict(row)) for row in values.get("samples") or () if isinstance(row, Mapping)]; target = float(runtime.get("focal_length", 50.0))
    if not samples: return _receipt("tc.lens_calibration", "failed", runtime, sample=None)
    samples.sort(key=lambda row: float(row.get("focal_length", 0.0))); index = bisect.bisect_right([float(row.get("focal_length", 0.0)) for row in samples], target)
    if index <= 0: selected = samples[0]
    elif index >= len(samples): selected = samples[-1]
    else:
        left, right = samples[index - 1], samples[index]; lo, hi = float(left.get("focal_length", 0.0)), float(right.get("focal_length", 0.0)); alpha = (target - lo) / max(1e-12, hi - lo)
        selected = {key: _lerp_value(left.get(key), right.get(key), alpha) if key in right else deepcopy(value) for key, value in left.items()}
    return _receipt("tc.lens_calibration", "succeeded", runtime, focal_length=target, sample=selected, model=str(values.get("model") or "brown_conrady"))


def _render_queue(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    width, height = [max(1, int(value)) for value in list(values.get("resolution") or (1920, 1080))[:2]]; start, end = [int(value) for value in list(runtime.get("frame_range") or (0, 0))[:2]]
    output = str(values.get("output_directory") or "Renders/{sequence}/{shot}")
    for token, value in dict(runtime.get("tokens") or {}).items(): output = output.replace("{" + str(token) + "}", str(value))
    return _receipt("tc.render_queue_preset", "succeeded", runtime, resolution=[width, height], format=str(values.get("format") or "exr").lower(), output_directory=output, temporal_samples=max(1, int(values.get("temporal_samples") or 1)), spatial_samples=max(1, int(values.get("spatial_samples") or 1)), include_audio=bool(values.get("include_audio", True)), frame_count=max(0, end - start + 1), renderer_started=bool(runtime.get("renderer_started", False)))


def _resolve(resolver: AssetResolver | None, asset_id: str, expected: tuple[str, ...] = ()) -> tuple[str, Mapping[str, Any]]:
    value = resolver(str(asset_id)) if resolver and asset_id else None
    if value is None: raise ValueError(f"Animation dependency is unavailable: {asset_id}")
    if expected and value[0] not in expected: raise ValueError(f"Animation dependency has incompatible type {value[0]}: {asset_id}")
    return value


def _montage(values: Mapping[str, Any], runtime: dict[str, Any], resolver: AssetResolver | None) -> dict[str, Any]:
    time_seconds = max(0.0, float(runtime.get("time_seconds", 0.0))); segments = []
    cursor = 0.0
    for index, raw in enumerate(values.get("segments") or ()):
        if not isinstance(raw, Mapping): continue
        row = dict(raw); clip_id = str(row.get("clip_asset_id") or row.get("asset_id") or "")
        _type, clip = _resolve(resolver, clip_id, ("tc.animation_clip", "tc.animation_take", "tc.additive_animation"))
        start = float(row.get("start_time", cursor)); source_start = float(row.get("source_start_time", 0.0))
        duration = float(row.get("duration_seconds", clip.get("duration_seconds", 0.0)))
        play_rate = max(0.000001, float(row.get("play_rate", 1.0))); end = start + duration / play_rate
        segments.append({"index": index, "clip_asset_id": clip_id, "slot": str(row.get("slot") or "DefaultSlot"),
                         "start_time": start, "end_time": end, "source_start_time": source_start,
                         "play_rate": play_rate, "blend_in": float(row.get("blend_in", 0.0)),
                         "blend_out": float(row.get("blend_out", 0.0))})
        cursor = end
    active = next((row for row in segments if row["start_time"] <= time_seconds < row["end_time"]), None)
    sections = [dict(row) for row in values.get("sections") or () if isinstance(row, Mapping)]
    section = next((row for row in sections if float(row.get("start_time", 0.0)) <= time_seconds < float(row.get("end_time", cursor))), None)
    if active:
        active = {**active, "local_time": active["source_start_time"] + (time_seconds - active["start_time"]) * active["play_rate"]}
    return _receipt("tc.animation_montage", "playing" if active else "completed" if time_seconds >= cursor else "waiting",
                    runtime, duration_seconds=cursor, active_segment=active, active_section=section, timeline=segments)


def _events(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    previous = float(runtime.get("previous_time_seconds", runtime.get("time_seconds", 0.0))); current = float(runtime.get("time_seconds", previous))
    lo, hi = sorted((previous, current)); fired = []
    for raw in values.get("events") or ():
        if not isinstance(raw, Mapping): continue
        row = deepcopy(dict(raw)); start = float(row.get("time", row.get("start_time", 0.0))); duration = max(0.0, float(row.get("duration", 0.0)))
        if lo < start <= hi or (previous == current == start): fired.append({**row, "phase": "begin", "_trigger_time": start})
        if duration > 0.0 and lo < start + duration <= hi: fired.append({**row, "phase": "end", "_trigger_time": start + duration})
        elif duration > 0.0 and start <= current < start + duration: fired.append({**row, "phase": "active", "_trigger_time": current})
    fired.sort(key=lambda row: (float(row["_trigger_time"]), str(row.get("name") or ""), row["phase"]))
    for row in fired: row.pop("_trigger_time", None)
    runtime.setdefault("events", []).extend(deepcopy(fired))
    return _receipt("tc.animation_event_track", "succeeded", runtime, fired_events=fired)


def _sample_keys(keys: list[Mapping[str, Any]], time_seconds: float) -> Any:
    ordered = sorted((dict(row) for row in keys), key=lambda row: float(row.get("time", 0.0)))
    if not ordered: return 0.0
    times = [float(row.get("time", 0.0)) for row in ordered]; index = bisect.bisect_right(times, time_seconds)
    if index <= 0: return deepcopy(ordered[0].get("value", 0.0))
    if index >= len(ordered): return deepcopy(ordered[-1].get("value", 0.0))
    first, second = ordered[index - 1], ordered[index]; span = times[index] - times[index - 1]
    alpha = 0.0 if span <= 0 else (time_seconds - times[index - 1]) / span
    a, b = first.get("value", 0.0), second.get("value", 0.0)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return [float(x) + (float(y) - float(x)) * alpha for x, y in zip(a, b)]
    if isinstance(a, (int, float)) and isinstance(b, (int, float)): return float(a) + (float(b) - float(a)) * alpha
    return deepcopy(a)


def _take(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    sample_rate = max(0.000001, float(values.get("sample_rate", 30.0)))
    frame_range = list(values.get("frame_range") or (0.0, 0.0))
    start_frame = float(frame_range[0]) if frame_range else 0.0
    end_frame = float(frame_range[1]) if len(frame_range) > 1 else start_frame
    time_seconds = max(0.0, float(runtime.get("time_seconds", 0.0)))
    frame = min(end_frame, max(start_frame, start_frame + time_seconds * sample_rate))
    sampled: dict[str, Any] = {}
    for raw in values.get("channels") or ():
        if not isinstance(raw, Mapping):
            continue
        row = dict(raw)
        name = str(row.get("name") or row.get("path") or row.get("bone") or "")
        if not name:
            continue
        keys = [
            {"time": float(key.get("frame", float(key.get("time", 0.0)) * sample_rate)),
             "value": deepcopy(key.get("value", 0.0))}
            for key in row.get("keys") or () if isinstance(key, Mapping)
        ]
        sampled[name] = _sample_keys(keys, frame)
    runtime["sampled_channels"] = deepcopy(sampled)
    return _receipt(
        "tc.animation_take", "succeeded" if sampled else "failed", runtime,
        frame=frame, time_seconds=time_seconds, sampled_channels=sampled,
        duration_seconds=max(0.0, (end_frame - start_frame) / sample_rate),
    )


def _animation_channels(
    type_id: str, properties: Mapping[str, Any], runtime: dict[str, Any], resolver: AssetResolver | None,
) -> dict[str, float]:
    if type_id == "tc.animation_take":
        result = _take(properties, runtime)
    elif type_id == "tc.additive_animation":
        result = _additive(properties, runtime, resolver)
    else:
        return {}
    return {
        str(key): float(value) for key, value in dict(
            result.get("sampled_channels") or result.get("additive_channels") or {}
        ).items() if isinstance(value, (int, float))
    }


def _layer_stack(values: Mapping[str, Any], runtime: dict[str, Any], resolver: AssetResolver | None) -> dict[str, Any]:
    result: dict[str, float] = {}
    evaluated: list[dict[str, Any]] = []
    for index, raw in enumerate(values.get("layers") or ()):
        if not isinstance(raw, Mapping) or bool(raw.get("muted", False)):
            continue
        row = dict(raw)
        asset_id = str(row.get("asset_id") or "")
        if not asset_id:
            continue
        type_id, properties = _resolve(resolver, asset_id, ("tc.animation_take", "tc.additive_animation"))
        channels = _animation_channels(type_id, properties, runtime, resolver)
        weight = min(1.0, max(0.0, float(row.get("weight", 1.0))))
        mode = str(row.get("mode") or "override").casefold()
        for name, value in channels.items():
            if mode == "additive":
                result[name] = result.get(name, 0.0) + value * weight
            else:
                result[name] = result.get(name, 0.0) + (value - result.get(name, 0.0)) * weight
        evaluated.append({"index": index, "name": str(row.get("name") or f"Layer {index}"),
                          "asset_id": asset_id, "mode": mode, "weight": weight})
    runtime["sampled_channels"] = deepcopy(result)
    return _receipt("tc.animation_layer_stack", "succeeded" if evaluated else "failed", runtime,
                    sampled_channels=result, evaluated_layers=evaluated)


def _additive(values: Mapping[str, Any], runtime: dict[str, Any], resolver: AssetResolver | None) -> dict[str, Any]:
    source_id = str(values.get("source_asset_id") or "")
    base_id = str(values.get("base_asset_id") or "")
    source_type, source = _resolve(resolver, source_id, ("tc.animation_take",))
    base_type, base = _resolve(resolver, base_id, ("tc.animation_take",))
    source_channels = _animation_channels(source_type, source, runtime, resolver)
    base_channels = _animation_channels(base_type, base, runtime, resolver)
    channels = {
        key: source_channels.get(key, 0.0) - base_channels.get(key, 0.0)
        for key in sorted(set(source_channels) | set(base_channels))
    }
    runtime["additive_channels"] = deepcopy(channels)
    return _receipt("tc.additive_animation", "succeeded" if channels else "failed", runtime,
                    additive_channels=channels, space=str(values.get("space") or "local"))


def _sync_markers(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    markers = sorted(
        (deepcopy(dict(row)) for row in values.get("markers") or () if isinstance(row, Mapping)),
        key=lambda row: float(row.get("time", 0.0)),
    )
    time_seconds = float(runtime.get("time_seconds", 0.0))
    previous = None
    following = None
    for marker in markers:
        if float(marker.get("time", 0.0)) <= time_seconds:
            previous = marker
        elif following is None:
            following = marker
    if previous is None and markers:
        previous = markers[0]
    if following is None and markers:
        following = markers[-1]
    start = float((previous or {}).get("time", 0.0))
    end = float((following or {}).get("time", start))
    phase = 0.0 if end <= start else min(1.0, max(0.0, (time_seconds - start) / (end - start)))
    runtime["sync_phase"] = phase
    return _receipt("tc.sync_marker_set", "succeeded" if markers else "failed", runtime,
                    previous_marker=previous, next_marker=following, phase=phase)


def _curves(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    time_seconds = float(runtime.get("time_seconds", 0.0)); sampled = {}
    for raw in values.get("curves") or ():
        if isinstance(raw, Mapping) and raw.get("name"):
            sampled[str(raw["name"])] = _sample_keys(list(raw.get("keys") or ()), time_seconds)
    runtime.setdefault("curves", {}).update(deepcopy(sampled))
    return _receipt("tc.curve_set", "succeeded", runtime, sampled_curves=sampled)


def _trajectory(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    samples = [dict(row) for row in values.get("samples") or () if isinstance(row, Mapping)]
    time_seconds = float(runtime.get("time_seconds", 0.0))
    channels = {}
    for channel in ("position", "facing", "velocity"):
        keys = [{"time": row.get("time", 0.0), "value": row.get(channel, [0.0, 0.0, 0.0])} for row in samples]
        channels[channel] = _sample_keys(keys, time_seconds)
    return _receipt("tc.motion_trajectory", "succeeded" if samples else "failed", runtime, sample={"time": time_seconds, **channels})


def _root_motion(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    translation = list(runtime.get("translation") or (0.0, 0.0, 0.0)); rotation = list(runtime.get("rotation") or (0.0, 0.0, 0.0))
    translation.extend([0.0] * (3 - len(translation))); rotation.extend([0.0] * (3 - len(rotation)))
    translation_axes = list(values.get("translation_axes") or (True, True, True)); rotation_axes = list(values.get("rotation_axes") or (False, True, False))
    mode = str(values.get("mode") or "extract").casefold()
    filtered_translation = [float(value) if index < len(translation_axes) and translation_axes[index] else 0.0 for index, value in enumerate(translation[:3])]
    filtered_rotation = [float(value) if index < len(rotation_axes) and rotation_axes[index] else 0.0 for index, value in enumerate(rotation[:3])]
    if mode == "remove": filtered_translation, filtered_rotation = [0.0] * 3, [0.0] * 3
    elif mode == "replace":
        filtered_translation = list(map(float, values.get("replacement_translation") or filtered_translation))[:3]
        filtered_rotation = list(map(float, values.get("replacement_rotation") or filtered_rotation))[:3]
    return _receipt("tc.root_motion_profile", "succeeded", runtime,
                    root_motion={"mode": mode, "translation": filtered_translation, "rotation": filtered_rotation})


def _blend_value(target: dict[str, float], values: Mapping[str, Any], weight: float) -> None:
    for key, value in values.items(): target[str(key)] = target.get(str(key), 0.0) + float(value) * weight


def _pose(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    weights = dict(runtime.get("pose_weights") or {}); blended: dict[str, dict[str, float]] = {}
    total = sum(max(0.0, float(value)) for value in weights.values()) or 1.0
    for raw in values.get("poses") or ():
        if not isinstance(raw, Mapping): continue
        name = str(raw.get("name") or ""); weight = max(0.0, float(weights.get(name, 0.0))) / total
        for bone, channels in dict(raw.get("bones") or raw.get("values") or {}).items():
            if isinstance(channels, Mapping): _blend_value(blended.setdefault(str(bone), {}), channels, weight)
    return _receipt("tc.pose_asset", "succeeded" if blended else "failed", runtime, blended_pose=blended)


def _motion_matching(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    entries = [dict(row) for row in values.get("pose_entries") or () if isinstance(row, Mapping)]
    state_tag = str(runtime.get("state_tag") or "")
    allowed = set(map(str, dict(values.get("state_tags") or {}).get(state_tag, ()))) if state_tag else set()
    if allowed: entries = [row for row in entries if str(row.get("clip_asset_id") or "") in allowed]
    query = list(map(float, runtime.get("query_features") or ())); vectors = [list(map(float, row.get("features") or ())) for row in entries]
    weights = list(map(float, runtime.get("weights_sqrt") or ())) or None
    decision = select_pose_search_vector(vectors, query, weights)
    selected = entries[decision.pose_index]
    return _receipt("tc.motion_matching_database", "succeeded", runtime,
                    decision={"clip_asset_id": str(selected.get("clip_asset_id") or ""),
                              "time_seconds": float(selected.get("time_seconds", 0.0)),
                              "pose_index": decision.pose_index, "cost": decision.cost})


__all__ = ["execute_animation_production"]
