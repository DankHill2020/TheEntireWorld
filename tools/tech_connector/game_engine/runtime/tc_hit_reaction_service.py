"""Directional, severity-aware combat reaction selection."""

from __future__ import annotations

import math
from typing import Any, Sequence

from .tc_combat_damage_service import CombatDamageProfile, CombatDamageReceipt


HIT_REACTION_SCHEMA = "tech_connector.hit_reaction_selection.v1"


def _unit_xz(value: Sequence[float], fallback: tuple[float, float]) -> tuple[float, float]:
    x, z = float(value[0]), float(value[2])
    length = math.hypot(x, z)
    return fallback if length <= 1.0e-8 else (x / length, z / length)


def classify_hit_direction(
    hit_direction: Sequence[float], *,
    target_forward: Sequence[float] = (0.0, 0.0, 1.0),
    target_right: Sequence[float] = (1.0, 0.0, 0.0),
) -> str:
    """Classify the attack source relative to target orientation."""

    travel = _unit_xz(hit_direction, (0.0, 1.0))
    source = (-travel[0], -travel[1])
    forward = _unit_xz(target_forward, (0.0, 1.0))
    right = _unit_xz(target_right, (1.0, 0.0))
    forward_dot = source[0] * forward[0] + source[1] * forward[1]
    right_dot = source[0] * right[0] + source[1] * right[1]
    if abs(forward_dot) >= abs(right_dot):
        return "front" if forward_dot >= 0.0 else "back"
    return "right" if right_dot >= 0.0 else "left"


def select_hit_reaction(
    profile: CombatDamageProfile,
    receipt: CombatDamageReceipt,
    *,
    target_forward: Sequence[float] = (0.0, 0.0, 1.0),
    target_right: Sequence[float] = (1.0, 0.0, 0.0),
) -> dict[str, Any]:
    direction = classify_hit_direction(
        receipt.hit.direction, target_forward=target_forward, target_right=target_right,
    )
    severity = "death" if receipt.killed else "knockdown" if receipt.knocked_down else \
        "heavy" if receipt.staggered else "light"
    candidates = (
        f"{receipt.body_zone}.{direction}.{severity}",
        f"{receipt.body_zone}.{direction}", f"{receipt.body_zone}.{severity}",
        f"default.{direction}.{severity}", f"default.{direction}",
        f"default.{severity}", "default",
    )
    selected_key = next((key for key in candidates if profile.reaction_clips.get(key)), "")
    return {
        "schema": HIT_REACTION_SCHEMA, "body_zone": receipt.body_zone,
        "direction": direction, "severity": severity,
        "selection_key": selected_key,
        "clip_asset_id": str(profile.reaction_clips.get(selected_key) or ""),
        "blend_seconds": profile.reaction_blend_seconds,
        "cooldown_seconds": profile.reaction_cooldown_seconds,
        "fallback_chain": list(candidates),
    }


__all__ = ["HIT_REACTION_SCHEMA", "classify_hit_direction", "select_hit_reaction"]
