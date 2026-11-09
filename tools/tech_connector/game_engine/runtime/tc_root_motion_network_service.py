from __future__ import annotations

"""Deterministic root-motion prediction and authoritative reconciliation."""

from dataclasses import dataclass
import hashlib
import json
import math
from typing import Any, Iterable


SCHEMA = "tech_connector.root_motion_replication.v1"


@dataclass(frozen=True)
class RootMotionDelta:
    translation: tuple[float, float, float]
    yaw_degrees: float = 0.0


@dataclass(frozen=True)
class RootMotionState:
    frame: int
    position: tuple[float, float, float]
    yaw_degrees: float


def _finite(values: Iterable[float]) -> tuple[float, ...]:
    result = tuple(float(value) for value in values)
    if not all(math.isfinite(value) for value in result):
        raise ValueError("Root-motion values must be finite.")
    return result


def _quantize(value: float) -> float:
    return round(float(value), 9)


def compose_root_motion(state: RootMotionState, delta: RootMotionDelta) -> RootMotionState:
    translation = _finite(delta.translation)
    yaw = math.radians(state.yaw_degrees)
    world_x = translation[0] * math.cos(yaw) - translation[2] * math.sin(yaw)
    world_z = translation[0] * math.sin(yaw) + translation[2] * math.cos(yaw)
    return RootMotionState(
        frame=state.frame + 1,
        position=tuple(_quantize(a + b) for a, b in zip(state.position, (world_x, translation[1], world_z))),
        yaw_degrees=_quantize((state.yaw_degrees + float(delta.yaw_degrees) + 180.0) % 360.0 - 180.0),
    )


def root_motion_packet(state: RootMotionState) -> dict[str, Any]:
    payload = {
        "schema": SCHEMA, "frame": int(state.frame),
        "position": list(_finite(state.position)), "yaw_degrees": float(state.yaw_degrees),
    }
    payload["state_hash"] = hashlib.sha256(json.dumps(
        payload, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")).hexdigest()
    return payload


class RootMotionPredictionSession:
    def __init__(self, initial: RootMotionState | None = None, *, history_frames: int = 240) -> None:
        self.state = initial or RootMotionState(0, (0.0, 0.0, 0.0), 0.0)
        self.history_frames = max(2, int(history_frames))
        self.states: dict[int, RootMotionState] = {self.state.frame: self.state}
        self.deltas: dict[int, RootMotionDelta] = {}
        self.latest_authoritative_frame = -1

    def advance(self, delta: RootMotionDelta) -> RootMotionState:
        next_state = compose_root_motion(self.state, delta)
        self.deltas[next_state.frame] = delta
        self.states[next_state.frame] = next_state
        self.state = next_state
        self._trim()
        return next_state

    def apply_authoritative(self, packet: dict[str, Any], *, position_tolerance: float = 0.001,
                            yaw_tolerance_degrees: float = 0.05) -> dict[str, Any]:
        if packet.get("schema") != SCHEMA:
            raise ValueError("Unsupported root-motion replication schema.")
        unsigned = {key: packet[key] for key in ("schema", "frame", "position", "yaw_degrees")}
        expected = hashlib.sha256(json.dumps(
            unsigned, sort_keys=True, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")).hexdigest()
        if expected != str(packet.get("state_hash") or ""):
            raise ValueError("Authoritative root-motion state hash is invalid.")
        frame = int(packet["frame"])
        if frame <= self.latest_authoritative_frame:
            return {"accepted": False, "corrected": False, "reason": "stale", "frame": frame}
        position = _finite(packet["position"])
        if len(position) != 3:
            raise ValueError("Authoritative root-motion position must have three values.")
        authoritative = RootMotionState(frame, position, float(packet["yaw_degrees"]))
        predicted = self.states.get(frame)
        position_error = math.sqrt(sum((a - b) ** 2 for a, b in zip(
            predicted.position if predicted else position, position,
        )))
        yaw_error = abs(((predicted.yaw_degrees if predicted else authoritative.yaw_degrees)
                         - authoritative.yaw_degrees + 180.0) % 360.0 - 180.0)
        corrected = predicted is None or position_error > position_tolerance or yaw_error > yaw_tolerance_degrees
        final_frame = self.state.frame
        self.states[frame] = authoritative
        if corrected:
            state = authoritative
            for replay_frame in range(frame + 1, final_frame + 1):
                delta = self.deltas.get(replay_frame)
                if delta is None:
                    break
                state = compose_root_motion(state, delta)
                self.states[replay_frame] = state
            self.state = self.states[max(self.states)]
        self.latest_authoritative_frame = frame
        self._trim()
        return {"accepted": True, "corrected": corrected, "frame": frame,
                "position_error": position_error, "yaw_error_degrees": yaw_error,
                "replayed_through_frame": self.state.frame}

    def _trim(self) -> None:
        minimum = self.state.frame - self.history_frames
        self.states = {frame: state for frame, state in self.states.items() if frame >= minimum}
        self.deltas = {frame: delta for frame, delta in self.deltas.items() if frame >= minimum}


__all__ = [
    "SCHEMA", "RootMotionDelta", "RootMotionPredictionSession", "RootMotionState",
    "compose_root_motion", "root_motion_packet",
]
