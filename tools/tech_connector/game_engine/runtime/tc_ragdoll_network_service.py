from __future__ import annotations

"""Authoritative, tamper-evident replication for the ragdoll lifecycle."""

from dataclasses import asdict, dataclass
import hashlib
import json
import math
from typing import Any, Iterable


SCHEMA = "tech_connector.ragdoll_replication.v1"
PHASES = ("active", "entering", "ragdoll", "recovering", "getting_up")
_TRANSITIONS = {
    "active": {"entering", "ragdoll"},
    "entering": {"ragdoll", "recovering"},
    "ragdoll": {"recovering"},
    "recovering": {"getting_up", "ragdoll"},
    "getting_up": {"active", "ragdoll"},
}


def _vector(values: Iterable[float]) -> tuple[float, float, float]:
    result = tuple(float(value) for value in values)
    if len(result) != 3 or not all(math.isfinite(value) for value in result):
        raise ValueError("Ragdoll recovery position must contain three finite values.")
    return result  # type: ignore[return-value]


@dataclass(frozen=True)
class RagdollNetworkState:
    sequence: int
    server_frame: int
    character_id: str
    skeleton_id: str
    phase: str
    phase_alpha: float
    movement_locked: bool
    face_up: bool
    selected_get_up_clip: str
    recovery_position: tuple[float, float, float]

    def __post_init__(self) -> None:
        if self.sequence < 0 or self.server_frame < 0:
            raise ValueError("Ragdoll sequence and server frame cannot be negative.")
        if self.phase not in PHASES:
            raise ValueError(f"Unsupported ragdoll phase: {self.phase}")
        if not math.isfinite(self.phase_alpha) or not 0.0 <= self.phase_alpha <= 1.0:
            raise ValueError("Ragdoll phase alpha must be between zero and one.")
        if not self.character_id or not self.skeleton_id:
            raise ValueError("Ragdoll replication requires character and skeleton IDs.")
        object.__setattr__(self, "recovery_position", _vector(self.recovery_position))


def ragdoll_packet(state: RagdollNetworkState) -> dict[str, Any]:
    payload: dict[str, Any] = {"schema": SCHEMA, **asdict(state)}
    payload["recovery_position"] = list(state.recovery_position)
    payload["state_hash"] = hashlib.sha256(json.dumps(
        payload, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")).hexdigest()
    return payload


def _decode_packet(packet: dict[str, Any]) -> RagdollNetworkState:
    if packet.get("schema") != SCHEMA:
        raise ValueError("Unsupported ragdoll replication schema.")
    unsigned = {key: value for key, value in packet.items() if key != "state_hash"}
    expected = hashlib.sha256(json.dumps(
        unsigned, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")).hexdigest()
    if expected != str(packet.get("state_hash") or ""):
        raise ValueError("Authoritative ragdoll state hash is invalid.")
    return RagdollNetworkState(
        sequence=int(packet["sequence"]), server_frame=int(packet["server_frame"]),
        character_id=str(packet["character_id"]), skeleton_id=str(packet["skeleton_id"]),
        phase=str(packet["phase"]), phase_alpha=float(packet["phase_alpha"]),
        movement_locked=bool(packet["movement_locked"]), face_up=bool(packet["face_up"]),
        selected_get_up_clip=str(packet.get("selected_get_up_clip") or ""),
        recovery_position=_vector(packet["recovery_position"]),
    )


class RagdollAuthoritySession:
    """Server authors transitions; clients only accept newer verified snapshots."""

    def __init__(self, *, authority: str, initial: RagdollNetworkState) -> None:
        role = str(authority).casefold()
        if role not in {"server", "client"}:
            raise ValueError("Ragdoll authority must be server or client.")
        self.authority = role
        self.state = initial

    def transition(
        self, phase: str, *, server_frame: int, phase_alpha: float = 0.0,
        movement_locked: bool | None = None, face_up: bool | None = None,
        selected_get_up_clip: str | None = None,
        recovery_position: Iterable[float] | None = None,
    ) -> RagdollNetworkState:
        if self.authority != "server":
            raise PermissionError("Only the server can author ragdoll lifecycle transitions.")
        next_phase = str(phase)
        if next_phase != self.state.phase and next_phase not in _TRANSITIONS[self.state.phase]:
            raise ValueError(f"Invalid ragdoll transition: {self.state.phase} -> {next_phase}")
        self.state = RagdollNetworkState(
            sequence=self.state.sequence + 1, server_frame=int(server_frame),
            character_id=self.state.character_id, skeleton_id=self.state.skeleton_id,
            phase=next_phase, phase_alpha=float(phase_alpha),
            movement_locked=(next_phase != "active") if movement_locked is None else bool(movement_locked),
            face_up=self.state.face_up if face_up is None else bool(face_up),
            selected_get_up_clip=(self.state.selected_get_up_clip
                                  if selected_get_up_clip is None else str(selected_get_up_clip)),
            recovery_position=(self.state.recovery_position
                               if recovery_position is None else _vector(recovery_position)),
        )
        return self.state

    def apply_authoritative(self, packet: dict[str, Any]) -> dict[str, Any]:
        authoritative = _decode_packet(packet)
        if authoritative.character_id != self.state.character_id or authoritative.skeleton_id != self.state.skeleton_id:
            raise ValueError("Authoritative ragdoll state targets a different character or skeleton.")
        if authoritative.sequence <= self.state.sequence:
            return {"accepted": False, "reason": "stale", "sequence": authoritative.sequence}
        previous = self.state
        self.state = authoritative
        return {
            "accepted": True, "corrected": previous != authoritative,
            "sequence": authoritative.sequence, "phase": authoritative.phase,
            "movement_locked": authoritative.movement_locked,
        }


__all__ = [
    "PHASES", "SCHEMA", "RagdollAuthoritySession", "RagdollNetworkState", "ragdoll_packet",
]
