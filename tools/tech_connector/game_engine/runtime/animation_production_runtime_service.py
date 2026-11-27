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
    if kind == "tc.animation_montage": return _montage(values, runtime, resolve_asset)
    if kind == "tc.animation_event_track": return _events(values, runtime)
    if kind == "tc.curve_set": return _curves(values, runtime)
    if kind == "tc.motion_trajectory": return _trajectory(values, runtime)
    if kind == "tc.root_motion_profile": return _root_motion(values, runtime)
    if kind == "tc.pose_asset": return _pose(values, runtime)
    if kind == "tc.motion_matching_database": return _motion_matching(values, runtime)
    raise ValueError(f"No animation-production runtime is registered for {type_id}.")


def _receipt(type_id: str, status: str, runtime: Mapping[str, Any], **extra: Any) -> dict[str, Any]:
    return {"schema": "tech_connector.animation_production_execution.v1", "type_id": type_id,
            "status": status, "runtime_state": deepcopy(dict(runtime)), **extra}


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
