"""Server-authoritative, tamper-resistant combat receipt replication."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
from typing import Any, Mapping

from .tc_combat_damage_service import CombatDamageReceipt


SCHEMA = "tech_connector.combat_receipt_replication.v1"
MAXIMUM_PACKET_BYTES = 32 * 1024


def _canonical(value: Mapping[str, Any]) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def combat_receipt_packet(
    receipt: CombatDamageReceipt, *, sequence: int, server_frame: int,
    session_secret: bytes,
) -> dict[str, Any]:
    if sequence < 0 or server_frame < 0:
        raise ValueError("Combat sequence and server frame cannot be negative")
    if not session_secret:
        raise ValueError("Combat replication requires a session secret")
    if not receipt.hit.trace_id:
        raise ValueError("Replicated combat receipts require a unique trace_id")
    payload: dict[str, Any] = {
        "schema": SCHEMA, "sequence": int(sequence), "server_frame": int(server_frame),
        "receipt": receipt.to_dict(),
    }
    payload["signature"] = hmac.new(session_secret, _canonical(payload), hashlib.sha256).hexdigest()
    if len(_canonical(payload)) > MAXIMUM_PACKET_BYTES:
        raise ValueError("Combat receipt packet exceeds the network safety limit")
    return payload


def decode_combat_receipt_packet(packet: Mapping[str, Any], *, session_secret: bytes) -> dict[str, Any]:
    if str(packet.get("schema") or "") != SCHEMA:
        raise ValueError("Unsupported combat receipt replication schema")
    unsigned = {str(key): value for key, value in packet.items() if key != "signature"}
    expected = hmac.new(session_secret, _canonical(unsigned), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, str(packet.get("signature") or "")):
        raise ValueError("Authoritative combat receipt signature is invalid")
    if len(_canonical(dict(packet))) > MAXIMUM_PACKET_BYTES:
        raise ValueError("Combat receipt packet exceeds the network safety limit")
    receipt = dict(packet.get("receipt") or {})
    hit = dict(receipt.get("hit") or {})
    if not str(hit.get("trace_id") or "") or not str(hit.get("target_id") or ""):
        raise ValueError("Replicated combat receipt is missing target or trace identity")
    before, after, applied = (
        float(receipt.get("health_before", 0.0)), float(receipt.get("health_after", 0.0)),
        float(receipt.get("applied_damage", 0.0)),
    )
    if not all(math.isfinite(value) and value >= 0.0 for value in (before, after, applied)):
        raise ValueError("Replicated combat health values must be finite and non-negative")
    if after > before + 1.0e-9:
        raise ValueError("A combat damage receipt cannot increase health")
    return {
        "sequence": int(packet.get("sequence", -1)),
        "server_frame": int(packet.get("server_frame", -1)),
        "receipt": receipt,
    }


class CombatReplicationSession:
    """Server authors receipts; clients apply each verified trace exactly once."""

    def __init__(self, *, authority: str, target_id: str, session_secret: bytes,
                 initial_health: float = 100.0) -> None:
        role = str(authority).casefold()
        if role not in {"server", "client"}:
            raise ValueError("Combat authority must be server or client")
        if not str(target_id) or not session_secret:
            raise ValueError("Combat replication requires target identity and session secret")
        self.authority = role
        self.target_id = str(target_id)
        self.session_secret = bytes(session_secret)
        self.health = max(0.0, float(initial_health))
        self.latest_sequence = -1
        self.latest_server_frame = -1
        self.processed_trace_ids: set[str] = set()

    def author(self, receipt: CombatDamageReceipt, *, sequence: int, server_frame: int) -> dict[str, Any]:
        if self.authority != "server":
            raise PermissionError("Only the server can author combat receipts")
        if receipt.hit.target_id != self.target_id:
            raise ValueError("Combat receipt targets a different replicated combatant")
        return combat_receipt_packet(
            receipt, sequence=sequence, server_frame=server_frame,
            session_secret=self.session_secret,
        )

    def apply_authoritative(self, packet: Mapping[str, Any]) -> dict[str, Any]:
        decoded = decode_combat_receipt_packet(packet, session_secret=self.session_secret)
        sequence, server_frame, receipt = (
            decoded["sequence"], decoded["server_frame"], dict(decoded["receipt"]),
        )
        hit = dict(receipt.get("hit") or {})
        trace_id, target_id = str(hit.get("trace_id") or ""), str(hit.get("target_id") or "")
        if target_id != self.target_id:
            raise ValueError("Authoritative combat receipt targets a different combatant")
        if sequence <= self.latest_sequence or server_frame < self.latest_server_frame:
            return {"accepted": False, "reason": "stale", "sequence": sequence, "trace_id": trace_id}
        if trace_id in self.processed_trace_ids:
            return {"accepted": False, "reason": "duplicate", "sequence": sequence, "trace_id": trace_id}
        self.latest_sequence, self.latest_server_frame = sequence, server_frame
        self.processed_trace_ids.add(trace_id)
        previous_health = self.health
        self.health = float(receipt["health_after"])
        return {
            "accepted": True, "corrected": abs(previous_health - self.health) > 1.0e-9,
            "sequence": sequence, "server_frame": server_frame, "trace_id": trace_id,
            "health": self.health, "killed": bool(receipt.get("killed", False)),
            "severed": bool(receipt.get("severed", False)),
            "gameplay_events": tuple(receipt.get("gameplay_events") or ()),
            "presentation_events": tuple(receipt.get("presentation_events") or ()),
        }


__all__ = [
    "MAXIMUM_PACKET_BYTES", "SCHEMA", "CombatReplicationSession",
    "combat_receipt_packet", "decode_combat_receipt_packet",
]
