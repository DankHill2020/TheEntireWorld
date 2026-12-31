"""Author combat damage profiles, hit volumes and reaction settings."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict
from typing import Any, Mapping


def damage_profile_values(name, *, profile_id, maximum_health, body_zones, gore_mode, properties):
    from tech_connector.game_engine.runtime.tc_combat_damage_service import (
        GORE_MODES, humanoid_damage_profile,
    )

    selected_gore = str(gore_mode).casefold()
    if selected_gore not in GORE_MODES:
        raise ValueError("gore_mode must be none, reduced, or full")
    values = dict(properties or {})
    if body_zones is None:
        default_profile = humanoid_damage_profile(
            profile_id=str(profile_id or name), gore_mode=selected_gore,
        )
        default_zones = []
        for zone in default_profile.body_zones:
            row = asdict(zone)
            # Dismemberment is opt-in after detached mesh and wound-cap assets exist.
            row["severable"] = False
            default_zones.append(row)
        values.setdefault("body_zones", default_zones)
        values.setdefault("default_zone", default_profile.default_zone)
    else:
        values["body_zones"] = [dict(row) for row in body_zones]
    values.update({
        "profile_id": str(profile_id or name),
        "maximum_health": max(1.0, float(maximum_health)),
        "gore_mode": selected_gore,
    })
    return values


def preview_combat_hit(editor, profile_asset_id, *, hit, base_damage, health, resistance, gore_mode):
    context: dict[str, Any] = {
        "hit": dict(hit), "base_damage": float(base_damage),
        "resistance": float(resistance),
    }
    if health is not None:
        context["health"] = float(health)
    if gore_mode:
        context["gore_mode"] = str(gore_mode).casefold()
    preview = editor.gameplay_systems.preview(profile_asset_id, context=context)
    if "receipt" not in preview:
        raise ValueError(f"Asset is not a combat damage profile: {profile_asset_id}")
    result = dict(preview["receipt"])
    result["presentation_plan"] = deepcopy(preview.get("presentation_plan") or {})
    return result


def configure_combat_body_zone(
    editor, profile_asset_id, zone_id, *, bone_patterns, damage_multiplier, armor, stagger_multiplier,
    critical, severable, sever_threshold, detached_mesh_asset_id, wound_cap_asset_id,
    blood_effect_asset_id, impact_effect_asset_id, impact_audio_asset_id, impact_decal_asset_id,
    blood_decal_asset_id,
):
    from tech_connector.game_engine.runtime.tc_combat_damage_service import validate_damage_profile

    record = editor.database.asset(str(profile_asset_id))
    if record is None or record.asset_type != "tc.combat_damage_profile":
        raise ValueError(f"Combat damage profile is unavailable: {profile_asset_id}")
    identifier = str(zone_id).strip()
    if not identifier:
        raise ValueError("zone_id is required")
    values = editor.gameplay_systems.properties(record.asset_id)
    zones = [dict(row) for row in values.get("body_zones") or () if isinstance(row, Mapping)]
    index = next((i for i, row in enumerate(zones) if str(row.get("zone_id") or row.get("id")) == identifier), -1)
    zone = dict(zones[index]) if index >= 0 else {
        "zone_id": identifier, "bone_patterns": (), "damage_multiplier": 1.0,
        "armor": 0.0, "stagger_multiplier": 1.0, "critical": False,
        "severable": False, "sever_threshold": 100.0,
    }
    updates = {
        "damage_multiplier": damage_multiplier, "armor": armor,
        "stagger_multiplier": stagger_multiplier, "critical": critical,
        "severable": severable, "sever_threshold": sever_threshold,
        "detached_mesh_asset_id": detached_mesh_asset_id,
        "wound_cap_asset_id": wound_cap_asset_id,
        "blood_effect_asset_id": blood_effect_asset_id,
        "impact_effect_asset_id": impact_effect_asset_id,
        "impact_audio_asset_id": impact_audio_asset_id,
        "impact_decal_asset_id": impact_decal_asset_id,
        "blood_decal_asset_id": blood_decal_asset_id,
    }
    if bone_patterns is not None:
        zone["bone_patterns"] = [str(value) for value in bone_patterns if str(value)]
    for key, value in updates.items():
        if value is not None:
            zone[key] = value
    zone["zone_id"] = identifier
    if index >= 0:
        zones[index] = zone
    else:
        zones.append(zone)
    candidate = {**values, "body_zones": zones}
    issues = validate_damage_profile(candidate)
    if issues:
        raise ValueError("Invalid combat body zone: " + "; ".join(issues))
    for reference_key in ("detached_mesh_asset_id", "wound_cap_asset_id", "blood_effect_asset_id",
                          "impact_effect_asset_id", "impact_audio_asset_id", "impact_decal_asset_id",
                          "blood_decal_asset_id"):
        reference = str(zone.get(reference_key) or "")
        if reference and editor.database.asset(reference) is None:
            raise ValueError(f"{reference_key} does not reference an existing asset: {reference}")
    return editor.gameplay_systems.update(record.asset_id, {"body_zones": zones})


def set_combat_gore_mode(editor, profile_asset_id, gore_mode):
    selected = str(gore_mode).casefold()
    if selected not in {"none", "reduced", "full"}:
        raise ValueError("gore_mode must be none, reduced, or full")
    return editor.gameplay_systems.update(profile_asset_id, {"gore_mode": selected})


def generate_combat_hit_volumes(editor, profile_asset_id, skeleton_asset_id, *, replace):
    from tech_connector.game_engine.runtime.tc_combat_damage_service import damage_profile_from_mapping
    from tech_connector.game_engine.runtime.tc_combat_hit_volume_service import automatic_combat_hit_volumes

    profile_record = editor.database.asset(str(profile_asset_id))
    if profile_record is None or profile_record.asset_type != "tc.combat_damage_profile":
        raise ValueError(f"Combat damage profile is unavailable: {profile_asset_id}")
    skeleton_record = editor.database.asset(str(skeleton_asset_id))
    if skeleton_record is None or skeleton_record.asset_type != "tc.skeleton":
        raise ValueError(f"Skeleton asset is unavailable: {skeleton_asset_id}")
    skeleton_values = editor.properties(skeleton_record.asset_id)
    bones = list(skeleton_values.get("bones") or skeleton_values.get("hierarchy") or ())
    if not bones:
        raise ValueError("Skeleton has no authored bones to generate hit volumes from")
    profile_values = editor.gameplay_systems.properties(profile_record.asset_id)
    generated = [asdict(volume) for volume in automatic_combat_hit_volumes(
        damage_profile_from_mapping(profile_values), bones,
    )]
    if not generated:
        raise ValueError("No skeleton bones matched the configured combat body zones")
    if not replace:
        existing = [dict(row) for row in profile_values.get("hit_volumes") or () if isinstance(row, Mapping)]
        existing_ids = {str(row.get("volume_id") or row.get("id") or "") for row in existing}
        generated = existing + [row for row in generated if row["volume_id"] not in existing_ids]
    updated = editor.gameplay_systems.update(profile_record.asset_id, {
        "hit_volumes": generated, "skeleton_asset_id": skeleton_record.asset_id,
    })
    return {"asset_id": profile_record.asset_id, "skeleton_asset_id": skeleton_record.asset_id,
            "hit_volumes": deepcopy(updated["hit_volumes"]), "volume_count": len(updated["hit_volumes"])}


def preview_combat_hit_volumes(editor, profile_asset_id):
    from tech_connector.game_engine.runtime.tc_combat_damage_service import damage_profile_from_mapping
    from tech_connector.game_engine.runtime.tc_combat_hit_volume_service import combat_hit_volume_preview

    return combat_hit_volume_preview(damage_profile_from_mapping(
        editor.gameplay_systems.properties(profile_asset_id),
    ))


def configure_combat_hit_reaction(
    editor, profile_asset_id, reaction_key, clip_asset_id, *, blend_seconds, cooldown_seconds,
):
    record = editor.database.asset(str(profile_asset_id))
    if record is None or record.asset_type != "tc.combat_damage_profile":
        raise ValueError(f"Combat damage profile is unavailable: {profile_asset_id}")
    key = str(reaction_key).strip().casefold()
    if not key:
        raise ValueError("reaction_key is required")
    clip_id = str(clip_asset_id).strip()
    if clip_id and editor.database.asset(clip_id) is None:
        raise ValueError(f"Reaction clip asset is unavailable: {clip_id}")
    values = editor.gameplay_systems.properties(record.asset_id)
    clips = {str(k): str(v) for k, v in dict(values.get("reaction_clips") or {}).items()}
    if clip_id:
        clips[key] = clip_id
    else:
        clips.pop(key, None)
    updates: dict[str, Any] = {"reaction_clips": clips}
    if blend_seconds is not None:
        if float(blend_seconds) < 0.0: raise ValueError("blend_seconds cannot be negative")
        updates["reaction_blend_seconds"] = float(blend_seconds)
    if cooldown_seconds is not None:
        if float(cooldown_seconds) < 0.0: raise ValueError("cooldown_seconds cannot be negative")
        updates["reaction_cooldown_seconds"] = float(cooldown_seconds)
    return editor.gameplay_systems.update(record.asset_id, updates)
