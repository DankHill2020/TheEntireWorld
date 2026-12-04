"""Combat-specific perception and threat decisions derived from damage receipts."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from .tc_combat_damage_service import CombatDamageReceipt
from .world_intelligence_runtime_service import PerceivedStimulus


SCHEMA = "tech_connector.combat_ai_perception.v1"


@dataclass
class CombatThreatState:
    observer_id: str
    threats: dict[str, float] = field(default_factory=dict)
    last_known_positions: dict[str, tuple[float, float, float]] = field(default_factory=dict)
    last_seen_at: dict[str, float] = field(default_factory=dict)


def combat_damage_stimuli(
    receipt: CombatDamageReceipt, *, timestamp: float,
    hearing_strength: float = 1.0,
) -> tuple[PerceivedStimulus, ...]:
    """Expose direct damage and nearby hearing facts without granting AI authority."""

    identity = receipt.hit.trace_id or f"{receipt.hit.attacker_id}:{receipt.hit.target_id}:{timestamp:.6f}"
    common_tags = tuple(sorted({"combat", "damage", *receipt.hit.damage_tags}))
    return (
        PerceivedStimulus(
            stimulus_id=f"damage:{identity}", modality="damage",
            source_id=receipt.hit.attacker_id, position=receipt.hit.point,
            strength=min(1.0, max(0.05, receipt.applied_damage / 100.0)),
            tags=common_tags, value={
                "target_id": receipt.hit.target_id, "body_zone": receipt.body_zone,
                "applied_damage": receipt.applied_damage, "killed": receipt.killed,
            }, timestamp=float(timestamp),
        ),
        PerceivedStimulus(
            stimulus_id=f"hearing:{identity}", modality="hearing",
            source_id=receipt.hit.attacker_id, position=receipt.hit.point,
            strength=max(0.0, min(1.0, float(hearing_strength))),
            tags=tuple(sorted({*common_tags, "weapon_report"})),
            value={"target_id": receipt.hit.target_id}, timestamp=float(timestamp),
        ),
    )


def apply_damage_threat(
    state: CombatThreatState, receipt: CombatDamageReceipt, *, timestamp: float,
    current_health: float, maximum_health: float,
    flee_health_fraction: float = 0.2, cover_damage_threshold: float = 35.0,
) -> dict[str, Any]:
    """Update threat memory and choose retaliate, cover, flee, or incapacitated."""

    if receipt.hit.target_id != state.observer_id:
        return {"schema": SCHEMA, "accepted": False, "reason": "not_target", "action": "none"}
    attacker = receipt.hit.attacker_id
    state.threats[attacker] = state.threats.get(attacker, 0.0) + receipt.applied_damage
    state.last_known_positions[attacker] = receipt.hit.point
    state.last_seen_at[attacker] = float(timestamp)
    health_fraction = max(0.0, float(current_health)) / max(1.0, float(maximum_health))
    if receipt.killed or health_fraction <= 0.0:
        action = "incapacitated"
    elif health_fraction <= max(0.0, min(1.0, float(flee_health_fraction))):
        action = "flee"
    elif receipt.applied_damage >= max(0.0, float(cover_damage_threshold)):
        action = "take_cover"
    else:
        action = "retaliate"
    return {
        "schema": SCHEMA, "accepted": True, "observer_id": state.observer_id,
        "attacker_id": attacker, "action": action,
        "threat_score": state.threats[attacker],
        "last_known_position": receipt.hit.point,
        "health_fraction": health_fraction, "state": asdict(state),
    }


__all__ = ["SCHEMA", "CombatThreatState", "apply_damage_threat", "combat_damage_stimuli"]
