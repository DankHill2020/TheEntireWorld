"""Deterministic, bounded presentation plans for authoritative combat receipts."""

from __future__ import annotations

from typing import Any, Mapping

from .tc_combat_damage_service import CombatDamageProfile, CombatDamageReceipt


COMBAT_PRESENTATION_SCHEMA = "tech_connector.combat_presentation_plan.v1"


def build_combat_presentation_plan(
    profile: CombatDamageProfile,
    receipt: CombatDamageReceipt,
    *,
    gore_mode: str | None = None,
    active_detached_parts: int = 0,
) -> dict[str, Any]:
    """Translate gameplay facts into optional, budgeted visual/audio commands."""

    selected_gore = str(gore_mode or profile.gore_mode)
    if selected_gore not in {"none", "reduced", "full"}:
        raise ValueError("gore_mode must be none, reduced, or full")
    zone = profile.zone_for(receipt.hit.bone_id, receipt.body_zone)
    commands: list[dict[str, Any]] = []
    if zone.impact_effect_asset_id:
        commands.append({
            "command": "spawn_effect", "asset_id": zone.impact_effect_asset_id,
            "point": receipt.hit.point, "normal": receipt.hit.normal,
            "attach_to": receipt.hit.target_id, "body_zone": zone.zone_id,
        })
    if zone.impact_audio_asset_id:
        commands.append({
            "command": "play_audio", "asset_id": zone.impact_audio_asset_id,
            "point": receipt.hit.point, "physical_material": receipt.hit.physical_material,
        })
    if zone.impact_decal_asset_id and profile.maximum_surface_marks > 0:
        commands.append({
            "command": "spawn_decal", "asset_id": zone.impact_decal_asset_id,
            "point": receipt.hit.point, "normal": receipt.hit.normal,
            "size": 0.08, "lifetime": profile.surface_mark_lifetime,
            "pool_limit": profile.maximum_surface_marks,
        })
    if receipt.applied_damage > 0.0:
        from .tc_hit_reaction_service import select_hit_reaction
        reaction = select_hit_reaction(profile, receipt)
        commands.append({
            "command": "hit_reaction", "target_id": receipt.hit.target_id,
            "body_zone": zone.zone_id, "direction": receipt.hit.direction,
            "impulse": receipt.hit.impulse, "staggered": receipt.staggered,
            "knocked_down": receipt.knocked_down,
            "reaction": reaction,
        })
    if selected_gore != "none" and zone.blood_effect_asset_id:
        commands.append({
            "command": "spawn_effect", "asset_id": zone.blood_effect_asset_id,
            "point": receipt.hit.point, "normal": receipt.hit.normal,
            "attach_to": receipt.hit.target_id, "body_zone": zone.zone_id,
            "intensity": "reduced" if selected_gore == "reduced" else "full",
        })
    if selected_gore != "none" and zone.blood_decal_asset_id and profile.maximum_surface_marks > 0:
        commands.append({
            "command": "spawn_decal", "asset_id": zone.blood_decal_asset_id,
            "point": receipt.hit.point, "normal": receipt.hit.normal,
            "size": 0.13, "lifetime": profile.surface_mark_lifetime,
            "pool_limit": profile.maximum_surface_marks,
        })
        if receipt.killed:
            commands.append({
                "command": "spawn_blood_pool", "asset_id": zone.blood_decal_asset_id,
                "target_id": receipt.hit.target_id, "size": 0.55,
                "lifetime": profile.blood_pool_lifetime,
                "pool_limit": profile.maximum_surface_marks,
            })
    detached_budget_available = (
        max(0, int(active_detached_parts)) < max(0, profile.maximum_detached_parts)
    )
    if (receipt.severed and selected_gore == "full" and detached_budget_available and
            zone.detached_mesh_asset_id and zone.wound_cap_asset_id):
        commands.extend((
            {
                "command": "hide_body_zone", "target_id": receipt.hit.target_id,
                "body_zone": zone.zone_id,
            },
            {
                "command": "attach_wound_cap", "target_id": receipt.hit.target_id,
                "body_zone": zone.zone_id, "asset_id": zone.wound_cap_asset_id,
            },
            {
                "command": "spawn_detached_part", "asset_id": zone.detached_mesh_asset_id,
                "point": receipt.hit.point, "direction": receipt.hit.direction,
                "impulse": receipt.hit.impulse,
                "lifetime": profile.detached_part_lifetime,
            },
        ))
    if receipt.killed:
        commands.append({
            "command": "death_reaction", "target_id": receipt.hit.target_id,
            "policy": profile.death_policy, "direction": receipt.hit.direction,
            "impulse": receipt.hit.impulse,
        })
    return {
        "schema": COMBAT_PRESENTATION_SCHEMA,
        "target_id": receipt.hit.target_id,
        "body_zone": zone.zone_id,
        "gore_mode": selected_gore,
        "detached_part_budget": profile.maximum_detached_parts,
        "detached_part_budget_available": detached_budget_available,
        "commands": commands,
    }


def presentation_plan_asset_ids(plan: Mapping[str, Any]) -> tuple[str, ...]:
    """Return referenced assets for validation, preload, and cook dependency tracing."""

    return tuple(dict.fromkeys(
        str(command.get("asset_id"))
        for command in plan.get("commands") or ()
        if isinstance(command, Mapping) and command.get("asset_id")
    ))


__all__ = [
    "COMBAT_PRESENTATION_SCHEMA", "build_combat_presentation_plan",
    "presentation_plan_asset_ids",
]
