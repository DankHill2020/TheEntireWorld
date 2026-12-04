"""Skeletal combat hit-volume generation, validation, and visualization."""

from __future__ import annotations

from dataclasses import asdict
import re
from typing import Any, Mapping, Sequence

from .tc_combat_damage_service import CombatDamageProfile, CombatHitVolume


HIT_VOLUME_PREVIEW_SCHEMA = "tech_connector.combat_hit_volume_preview.v1"

_ZONE_COLORS = {
    "head": (1.0, 0.18, 0.12, 0.45),
    "torso": (0.15, 0.55, 1.0, 0.38),
    "left_arm": (1.0, 0.72, 0.12, 0.4),
    "right_arm": (1.0, 0.72, 0.12, 0.4),
    "left_leg": (0.25, 0.9, 0.35, 0.4),
    "right_leg": (0.25, 0.9, 0.35, 0.4),
}


def _bone_name(value: str | Mapping[str, Any]) -> str:
    if isinstance(value, Mapping):
        return str(value.get("name") or value.get("bone_id") or value.get("id") or "")
    return str(value)


def _safe_id(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.casefold()).strip("_") or "bone"


def automatic_combat_hit_volumes(
    profile: CombatDamageProfile,
    bones: Sequence[str | Mapping[str, Any]],
) -> tuple[CombatHitVolume, ...]:
    """Generate conservative editable volumes from mapped skeleton bone names."""

    volumes: list[CombatHitVolume] = []
    used_ids: set[str] = set()
    for raw_bone in bones:
        bone = _bone_name(raw_bone).strip()
        if not bone:
            continue
        lowered = bone.casefold()
        if any(term in lowered for term in ("finger", "thumb", "toe", "twist", "helper", "end")):
            continue
        zone = profile.zone_for(bone)
        shape, radius, half_height, half_extents = "capsule", 0.12, 0.24, (0.12, 0.24, 0.12)
        if zone.zone_id == "head" or "head" in lowered:
            shape, radius, half_height, half_extents = "sphere", 0.18, 0.18, (0.18, 0.18, 0.18)
        elif zone.zone_id == "torso" or any(term in lowered for term in ("spine", "chest", "pelvis", "hip")):
            shape, radius, half_height, half_extents = "capsule", 0.24, 0.32, (0.24, 0.32, 0.18)
        elif "hand" in lowered or "foot" in lowered:
            shape, radius, half_height, half_extents = "box", 0.11, 0.15, (0.13, 0.08, 0.2)
        base_id = f"hit_{_safe_id(bone)}"
        volume_id = base_id
        suffix = 2
        while volume_id in used_ids:
            volume_id = f"{base_id}_{suffix}"; suffix += 1
        used_ids.add(volume_id)
        volumes.append(CombatHitVolume(
            volume_id=volume_id, zone_id=zone.zone_id, bone_id=bone, shape=shape,
            radius=radius, half_height=half_height, half_extents=half_extents,
        ))
    return tuple(volumes)


def validate_combat_hit_volumes(profile: CombatDamageProfile) -> tuple[str, ...]:
    issues: list[str] = []
    enabled = [volume for volume in profile.hit_volumes if volume.enabled]
    seen_bones: set[str] = set()
    for volume in enabled:
        key = volume.bone_id.casefold()
        if key in seen_bones:
            issues.append(f"Bone {volume.bone_id} has more than one enabled combat hit volume.")
        seen_bones.add(key)
    covered = {volume.zone_id for volume in enabled}
    for zone in profile.body_zones:
        if zone.zone_id not in covered:
            issues.append(f"Body zone {zone.zone_id} has no enabled combat hit volume.")
    return tuple(issues)


def combat_hit_volume_preview(profile: CombatDamageProfile) -> dict[str, Any]:
    """Build viewport primitives without mutating the skeleton or profile."""

    primitives = []
    for volume in profile.hit_volumes:
        primitives.append({
            **asdict(volume),
            "color": _ZONE_COLORS.get(volume.zone_id, (0.75, 0.35, 1.0, 0.38)),
            "label": f"{volume.zone_id} · {volume.bone_id}",
            "selectable": True,
        })
    issues = validate_combat_hit_volumes(profile)
    return {
        "schema": HIT_VOLUME_PREVIEW_SCHEMA,
        "profile_id": profile.profile_id,
        "primitive_count": len(primitives),
        "primitives": primitives,
        "issues": list(issues),
        "ready": bool(primitives) and not issues,
    }


__all__ = [
    "HIT_VOLUME_PREVIEW_SCHEMA", "automatic_combat_hit_volumes",
    "combat_hit_volume_preview", "validate_combat_hit_volumes",
]
