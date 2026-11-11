"""Deterministic playback of evaluated solver-result capsules."""

from __future__ import annotations

import bisect
import json
from typing import Any

from tech_connector.game_engine.scene.solver_result_capsule_service import validate_solver_result_capsule


def load_solver_capsule_channels(
    capsule: dict[str, Any],
    blobs: dict[str, bytes | bytearray | memoryview],
) -> dict[str, Any]:
    """Verify and decode every immutable evaluated-result channel."""
    errors = validate_solver_result_capsule(capsule, blobs)
    if errors:
        raise ValueError("Invalid solver result capsule: " + "; ".join(errors))
    decoded: dict[str, Any] = {}
    for channel in capsule.get("channels") or []:
        name = str(channel.get("name") or channel.get("kind") or "channel")
        decoded[name] = json.loads(bytes(blobs[str(channel["blob"])]).decode("utf-8"))
    return decoded


def sample_solver_capsule(
    capsule: dict[str, Any],
    blobs: dict[str, bytes | bytearray | memoryview],
    frame: float,
    *,
    range_policy: str = "clamp",
) -> dict[str, Any]:
    """Sample captured channels without attempting to re-run a proprietary solver."""
    frame_range = dict(capsule.get("frame_range") or {})
    start = float(frame_range.get("start", 1.0))
    end = float(frame_range.get("end", start))
    requested = float(frame)
    if range_policy not in {"clamp", "loop", "error"}:
        raise ValueError("range_policy must be clamp, loop, or error")
    if range_policy == "error" and not start <= requested <= end:
        raise ValueError(f"Frame {requested} is outside the captured range {start}..{end}.")
    if range_policy == "loop" and end > start:
        sampled_frame = start + ((requested - start) % (end - start))
    else:
        sampled_frame = min(end, max(start, requested))
    channels = load_solver_capsule_channels(capsule, blobs)
    sampled = {name: _sample_payload(payload, sampled_frame) for name, payload in channels.items()}
    return {
        "schema": "tech_connector.solver_capsule_sample.v1",
        "requested_frame": requested,
        "sampled_frame": sampled_frame,
        "range_policy": range_policy,
        "frame_range": frame_range,
        "channels": sampled,
        "evaluated_result_replay": True,
        "proprietary_solver_executed": False,
    }


def execute_solver_capsule_replay(
    sample: dict[str, Any],
    bridge: Any,
    *,
    bindings: dict[str, str] | None = None,
    approved: bool,
    dry_run: bool = True,
    timeout: float = 120.0,
) -> dict[str, Any]:
    """Apply a sampled result through a target's transactional replay adapter."""
    if not approved:
        return {"ok": False, "status": "approval_required", "mutated": False}
    if dry_run:
        return {"ok": True, "status": "dry_run", "mutated": False, "channel_count": len(sample.get("channels") or {})}
    apply_sample = getattr(bridge, "apply_solver_capsule_sample", None)
    if not callable(apply_sample):
        return {"ok": False, "status": "adapter_unavailable", "mutated": False}
    response = apply_sample(dict(sample), bindings=dict(bindings or {}), timeout=float(timeout))
    if isinstance(response, tuple) and len(response) >= 2:
        ok, payload = bool(response[0]), response[1]
    elif isinstance(response, dict):
        ok, payload = bool(response.get("ok", True)), response
    else:
        ok, payload = True, response
    return {"ok": ok, "status": "applied" if ok else "apply_failed", "mutated": ok, "result": payload}


def _sample_payload(payload: Any, frame: float) -> Any:
    if isinstance(payload, dict):
        if isinstance(payload.get("samples"), list):
            return _sample_rows(payload["samples"], frame)
        if isinstance(payload.get("frames"), list):
            return _sample_rows(payload["frames"], frame)
        return {key: _sample_payload(value, frame) for key, value in payload.items()}
    if isinstance(payload, list) and payload and all(isinstance(row, dict) and "frame" in row for row in payload):
        return _sample_rows(payload, frame)
    return payload


def _sample_rows(rows: list[dict[str, Any]], frame: float) -> Any:
    ordered = sorted(rows, key=lambda row: float(row.get("frame", 0.0)))
    if not ordered:
        return []
    frames = [float(row.get("frame", 0.0)) for row in ordered]
    index = bisect.bisect_left(frames, frame)
    if index <= 0:
        return ordered[0]
    if index >= len(ordered):
        return ordered[-1]
    lower, upper = ordered[index - 1], ordered[index]
    low_frame, high_frame = frames[index - 1], frames[index]
    if high_frame <= low_frame:
        return lower
    alpha = (frame - low_frame) / (high_frame - low_frame)
    return _interpolate_rows(lower, upper, alpha, frame)


def _interpolate_rows(lower: dict[str, Any], upper: dict[str, Any], alpha: float, frame: float) -> dict[str, Any]:
    result: dict[str, Any] = {"frame": frame}
    for key in set(lower) | set(upper):
        if key == "frame":
            continue
        first, second = lower.get(key), upper.get(key)
        result[key] = _interpolate_value(first, second, alpha)
    return result


def _interpolate_value(first: Any, second: Any, alpha: float) -> Any:
    if isinstance(first, (int, float)) and not isinstance(first, bool) and isinstance(second, (int, float)) and not isinstance(second, bool):
        return float(first) + (float(second) - float(first)) * alpha
    if isinstance(first, list) and isinstance(second, list) and len(first) == len(second):
        return [_interpolate_value(a, b, alpha) for a, b in zip(first, second)]
    if isinstance(first, dict) and isinstance(second, dict):
        return {key: _interpolate_value(first.get(key), second.get(key), alpha) for key in set(first) | set(second)}
    return first if alpha < 0.5 else second


__all__ = ["execute_solver_capsule_replay", "load_solver_capsule_channels", "sample_solver_capsule"]
