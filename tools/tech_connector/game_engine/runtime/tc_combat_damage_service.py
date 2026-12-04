"""Authoritative hit, damage, reaction, and optional dismemberment contracts.

This module deliberately keeps gameplay damage independent from presentation.
Turning gore off may suppress severing and blood events, but it can never change
health, armor, stagger, death, score, or AI-facing hit facts.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import fnmatch
import math
from typing import Any, Iterable, Mapping, Sequence


HIT_RESULT_SCHEMA = "tech_connector.combat_hit_result.v1"
DAMAGE_PROFILE_SCHEMA = "tech_connector.combat_damage_profile.v1"
DAMAGE_RECEIPT_SCHEMA = "tech_connector.combat_damage_receipt.v1"
HIT_VOLUME_SCHEMA = "tech_connector.combat_hit_volume.v1"
GORE_MODES = frozenset({"none", "reduced", "full"})

Vector3 = tuple[float, float, float]


def _vector3(value: Sequence[float], label: str) -> Vector3:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{label} must contain three coordinates")
    result = tuple(float(item) for item in value)
    if not all(math.isfinite(item) for item in result):
        raise ValueError(f"{label} coordinates must be finite")
    return result  # type: ignore[return-value]


def _unit(value: Sequence[float], label: str) -> Vector3:
    result = _vector3(value, label)
    length = math.sqrt(sum(component * component for component in result))
    if length <= 1.0e-9:
        raise ValueError(f"{label} cannot be a zero vector")
    return tuple(component / length for component in result)  # type: ignore[return-value]


@dataclass(frozen=True)
class CombatHitResult:
    attacker_id: str
    target_id: str
    point: Vector3
    normal: Vector3
    direction: Vector3
    weapon_id: str = ""
    ability_id: str = ""
    collider_id: str = ""
    bone_id: str = ""
    body_zone: str = ""
    physical_material: str = "default"
    relative_speed: float = 0.0
    impulse: float = 0.0
    distance: float = 0.0
    authority_frame: int = 0
    damage_tags: tuple[str, ...] = ()
    trace_id: str = ""

    def __post_init__(self) -> None:
        if not str(self.attacker_id).strip() or not str(self.target_id).strip():
            raise ValueError("A combat hit requires attacker_id and target_id")
        object.__setattr__(self, "point", _vector3(self.point, "point"))
        object.__setattr__(self, "normal", _unit(self.normal, "normal"))
        object.__setattr__(self, "direction", _unit(self.direction, "direction"))
        for name in ("relative_speed", "impulse", "distance"):
            value = float(getattr(self, name))
            if not math.isfinite(value) or value < 0.0:
                raise ValueError(f"{name} must be finite and non-negative")
        if int(self.authority_frame) < 0:
            raise ValueError("authority_frame cannot be negative")
        object.__setattr__(self, "damage_tags", tuple(sorted({str(tag) for tag in self.damage_tags if str(tag)})))

    def to_dict(self) -> dict[str, Any]:
        return {"schema": HIT_RESULT_SCHEMA, **asdict(self)}


@dataclass(frozen=True)
class CombatBodyZone:
    zone_id: str
    bone_patterns: tuple[str, ...]
    damage_multiplier: float = 1.0
    armor: float = 0.0
    stagger_multiplier: float = 1.0
    critical: bool = False
    severable: bool = False
    sever_threshold: float = 100.0
    detached_mesh_asset_id: str = ""
    wound_cap_asset_id: str = ""
    blood_effect_asset_id: str = ""
    impact_effect_asset_id: str = ""
    impact_audio_asset_id: str = ""
    impact_decal_asset_id: str = ""
    blood_decal_asset_id: str = ""

    def __post_init__(self) -> None:
        if not str(self.zone_id).strip():
            raise ValueError("Body-zone IDs cannot be empty")
        patterns = tuple(str(value).strip() for value in self.bone_patterns if str(value).strip())
        if not patterns:
            raise ValueError(f"Body zone {self.zone_id} must match at least one bone")
        object.__setattr__(self, "bone_patterns", patterns)
        if not math.isfinite(float(self.damage_multiplier)) or self.damage_multiplier < 0.0:
            raise ValueError(f"Body zone {self.zone_id} has an invalid damage multiplier")
        if not math.isfinite(float(self.armor)) or self.armor < 0.0:
            raise ValueError(f"Body zone {self.zone_id} has invalid armor")
        if not math.isfinite(float(self.sever_threshold)) or self.sever_threshold <= 0.0:
            raise ValueError(f"Body zone {self.zone_id} has an invalid sever threshold")


@dataclass(frozen=True)
class CombatHitVolume:
    volume_id: str
    zone_id: str
    bone_id: str
    shape: str = "capsule"
    center_offset: Vector3 = (0.0, 0.0, 0.0)
    rotation: Vector3 = (0.0, 0.0, 0.0)
    half_extents: Vector3 = (0.15, 0.25, 0.15)
    radius: float = 0.15
    half_height: float = 0.25
    enabled: bool = True
    collision_layer: int = 1

    def __post_init__(self) -> None:
        if not str(self.volume_id).strip() or not str(self.zone_id).strip() or not str(self.bone_id).strip():
            raise ValueError("Hit volumes require volume_id, zone_id, and bone_id")
        if self.shape not in {"sphere", "capsule", "box"}:
            raise ValueError("Hit-volume shape must be sphere, capsule, or box")
        object.__setattr__(self, "center_offset", _vector3(self.center_offset, "center_offset"))
        object.__setattr__(self, "rotation", _vector3(self.rotation, "rotation"))
        object.__setattr__(self, "half_extents", _vector3(self.half_extents, "half_extents"))
        if any(value <= 0.0 for value in self.half_extents):
            raise ValueError("Hit-volume half_extents must be positive")
        if not math.isfinite(float(self.radius)) or self.radius <= 0.0:
            raise ValueError("Hit-volume radius must be finite and positive")
        if not math.isfinite(float(self.half_height)) or self.half_height <= 0.0:
            raise ValueError("Hit-volume half_height must be finite and positive")
        if int(self.collision_layer) <= 0:
            raise ValueError("Hit-volume collision_layer must be positive")


@dataclass(frozen=True)
class CombatDamageProfile:
    profile_id: str
    maximum_health: float = 100.0
    default_zone: str = "torso"
    body_zones: tuple[CombatBodyZone, ...] = ()
    hit_volumes: tuple[CombatHitVolume, ...] = ()
    reaction_clips: Mapping[str, str] = field(default_factory=dict)
    reaction_blend_seconds: float = 0.08
    reaction_cooldown_seconds: float = 0.12
    default_armor: float = 0.0
    critical_multiplier: float = 1.5
    stagger_threshold: float = 25.0
    knockdown_threshold: float = 65.0
    death_policy: str = "ragdoll"
    gore_mode: str = "full"
    detached_part_lifetime: float = 20.0
    maximum_detached_parts: int = 12
    maximum_surface_marks: int = 128
    surface_mark_lifetime: float = 45.0
    blood_pool_lifetime: float = 30.0

    def __post_init__(self) -> None:
        if not str(self.profile_id).strip():
            raise ValueError("Damage profile IDs cannot be empty")
        if not math.isfinite(float(self.maximum_health)) or self.maximum_health <= 0.0:
            raise ValueError("maximum_health must be finite and positive")
        if str(self.gore_mode) not in GORE_MODES:
            raise ValueError("gore_mode must be none, reduced, or full")
        if str(self.death_policy) not in {"animation", "ragdoll", "destroy", "custom"}:
            raise ValueError("death_policy must be animation, ragdoll, destroy, or custom")
        zone_ids = [zone.zone_id for zone in self.body_zones]
        if len(zone_ids) != len(set(zone_ids)):
            raise ValueError("Body-zone IDs must be unique")
        if self.body_zones and self.default_zone not in set(zone_ids):
            raise ValueError("default_zone must reference a configured body zone")
        if self.maximum_detached_parts < 0:
            raise ValueError("maximum_detached_parts cannot be negative")
        if self.maximum_surface_marks < 0:
            raise ValueError("maximum_surface_marks cannot be negative")
        if self.surface_mark_lifetime < 0.0 or self.blood_pool_lifetime < 0.0:
            raise ValueError("Surface-mark lifetimes cannot be negative")
        if self.reaction_blend_seconds < 0.0 or self.reaction_cooldown_seconds < 0.0:
            raise ValueError("Reaction blend and cooldown durations cannot be negative")
        volume_ids = [volume.volume_id for volume in self.hit_volumes]
        if len(volume_ids) != len(set(volume_ids)):
            raise ValueError("Hit-volume IDs must be unique")
        unknown_zones = sorted({volume.zone_id for volume in self.hit_volumes}.difference(zone_ids))
        if unknown_zones:
            raise ValueError("Hit volumes reference unknown body zones: " + ", ".join(unknown_zones))

    def zone_for(self, bone_id: str, requested_zone: str = "", collider_id: str = "") -> CombatBodyZone:
        by_id = {zone.zone_id: zone for zone in self.body_zones}
        if requested_zone and requested_zone in by_id:
            return by_id[requested_zone]
        if collider_id:
            matched = next((volume for volume in self.hit_volumes if volume.volume_id == collider_id), None)
            if matched is not None and matched.zone_id in by_id:
                return by_id[matched.zone_id]
        normalized = str(bone_id).casefold()
        for zone in self.body_zones:
            if any(fnmatch.fnmatchcase(normalized, pattern.casefold()) for pattern in zone.bone_patterns):
                return zone
        if self.default_zone in by_id:
            return by_id[self.default_zone]
        return CombatBodyZone(self.default_zone or "body", ("*",))


@dataclass
class CombatantDamageState:
    health: float
    zone_damage: dict[str, float] = field(default_factory=dict)
    severed_zones: set[str] = field(default_factory=set)
    dead: bool = False
    last_authority_frame: int = -1
    processed_trace_ids: set[str] = field(default_factory=set)

    @classmethod
    def fresh(cls, profile: CombatDamageProfile) -> "CombatantDamageState":
        return cls(health=float(profile.maximum_health))


@dataclass(frozen=True)
class CombatDamageReceipt:
    hit: CombatHitResult
    body_zone: str
    health_before: float
    health_after: float
    raw_damage: float
    armor_absorbed: float
    applied_damage: float
    critical: bool
    staggered: bool
    knocked_down: bool
    killed: bool
    severed: bool
    duplicate: bool
    gameplay_events: tuple[str, ...]
    presentation_events: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"schema": DAMAGE_RECEIPT_SCHEMA, **asdict(self)}


def humanoid_damage_profile(
    profile_id: str = "humanoid", *, gore_mode: str = "full",
) -> CombatDamageProfile:
    return CombatDamageProfile(
        profile_id=profile_id, gore_mode=gore_mode, default_zone="torso",
        body_zones=(
            CombatBodyZone("head", ("*head*", "*neck*"), 2.0, 0.0, 1.5, True, True, 85.0),
            CombatBodyZone("torso", ("*spine*", "*chest*", "*pelvis*", "*hips*"), 1.0, 4.0, 1.0),
            CombatBodyZone("left_arm", ("*left*arm*", "*l_*arm*", "*left*hand*"), 0.75, 1.0, 0.7, False, True, 120.0),
            CombatBodyZone("right_arm", ("*right*arm*", "*r_*arm*", "*right*hand*"), 0.75, 1.0, 0.7, False, True, 120.0),
            CombatBodyZone("left_leg", ("*left*leg*", "*l_*leg*", "*left*foot*"), 0.8, 1.0, 1.1, False, True, 135.0),
            CombatBodyZone("right_leg", ("*right*leg*", "*r_*leg*", "*right*foot*"), 0.8, 1.0, 1.1, False, True, 135.0),
        ),
    )


def damage_profile_from_mapping(values: Mapping[str, Any]) -> CombatDamageProfile:
    zones = tuple(CombatBodyZone(
        zone_id=str(row.get("zone_id") or row.get("id") or ""),
        bone_patterns=tuple(row.get("bone_patterns") or row.get("bones") or ()),
        damage_multiplier=float(row.get("damage_multiplier", 1.0)),
        armor=float(row.get("armor", 0.0)),
        stagger_multiplier=float(row.get("stagger_multiplier", 1.0)),
        critical=bool(row.get("critical", False)), severable=bool(row.get("severable", False)),
        sever_threshold=float(row.get("sever_threshold", 100.0)),
        detached_mesh_asset_id=str(row.get("detached_mesh_asset_id") or ""),
        wound_cap_asset_id=str(row.get("wound_cap_asset_id") or ""),
        blood_effect_asset_id=str(row.get("blood_effect_asset_id") or ""),
        impact_effect_asset_id=str(row.get("impact_effect_asset_id") or ""),
        impact_audio_asset_id=str(row.get("impact_audio_asset_id") or ""),
        impact_decal_asset_id=str(row.get("impact_decal_asset_id") or ""),
        blood_decal_asset_id=str(row.get("blood_decal_asset_id") or ""),
    ) for row in values.get("body_zones") or ())
    hit_volumes = tuple(CombatHitVolume(
        volume_id=str(row.get("volume_id") or row.get("id") or ""),
        zone_id=str(row.get("zone_id") or ""), bone_id=str(row.get("bone_id") or row.get("bone") or ""),
        shape=str(row.get("shape") or "capsule"),
        center_offset=tuple(row.get("center_offset") or (0.0, 0.0, 0.0)),
        rotation=tuple(row.get("rotation") or (0.0, 0.0, 0.0)),
        half_extents=tuple(row.get("half_extents") or (0.15, 0.25, 0.15)),
        radius=float(row.get("radius", 0.15)), half_height=float(row.get("half_height", 0.25)),
        enabled=bool(row.get("enabled", True)), collision_layer=int(row.get("collision_layer", 1)),
    ) for row in values.get("hit_volumes") or ())
    return CombatDamageProfile(
        profile_id=str(values.get("profile_id") or "combatant"),
        maximum_health=float(values.get("maximum_health", 100.0)),
        default_zone=str(values.get("default_zone") or "torso"), body_zones=zones,
        hit_volumes=hit_volumes,
        reaction_clips={str(key): str(value) for key, value in dict(values.get("reaction_clips") or {}).items()},
        reaction_blend_seconds=float(values.get("reaction_blend_seconds", 0.08)),
        reaction_cooldown_seconds=float(values.get("reaction_cooldown_seconds", 0.12)),
        default_armor=float(values.get("default_armor", 0.0)),
        critical_multiplier=float(values.get("critical_multiplier", 1.5)),
        stagger_threshold=float(values.get("stagger_threshold", 25.0)),
        knockdown_threshold=float(values.get("knockdown_threshold", 65.0)),
        death_policy=str(values.get("death_policy") or "ragdoll"),
        gore_mode=str(values.get("gore_mode") or "none"),
        detached_part_lifetime=float(values.get("detached_part_lifetime", 20.0)),
        maximum_detached_parts=int(values.get("maximum_detached_parts", 12)),
        maximum_surface_marks=int(values.get("maximum_surface_marks", 128)),
        surface_mark_lifetime=float(values.get("surface_mark_lifetime", 45.0)),
        blood_pool_lifetime=float(values.get("blood_pool_lifetime", 30.0)),
    )


def resolve_combat_damage(
    profile: CombatDamageProfile,
    state: CombatantDamageState,
    hit: CombatHitResult,
    base_damage: float,
    *,
    resistance: float = 1.0,
    gore_mode: str | None = None,
) -> CombatDamageReceipt:
    """Apply a hit once and return gameplay facts separately from presentation."""
    raw_base = float(base_damage)
    if not math.isfinite(raw_base) or raw_base < 0.0:
        raise ValueError("base_damage must be finite and non-negative")
    resistance_value = float(resistance)
    if not math.isfinite(resistance_value) or resistance_value < 0.0:
        raise ValueError("resistance must be finite and non-negative")
    selected_gore = str(gore_mode or profile.gore_mode)
    if selected_gore not in GORE_MODES:
        raise ValueError("gore_mode must be none, reduced, or full")
    zone = profile.zone_for(hit.bone_id, hit.body_zone, hit.collider_id)
    before = max(0.0, float(state.health))
    duplicate = bool(hit.trace_id and hit.trace_id in state.processed_trace_ids)
    if duplicate or hit.authority_frame < state.last_authority_frame:
        return CombatDamageReceipt(
            hit, zone.zone_id, before, before, raw_base, 0.0, 0.0, zone.critical,
            False, False, state.dead, False, True, (), (),
        )
    critical_scale = profile.critical_multiplier if zone.critical else 1.0
    scaled = raw_base * zone.damage_multiplier * critical_scale * resistance_value
    armor = max(0.0, profile.default_armor + zone.armor)
    absorbed = min(scaled, armor)
    applied = max(0.0, scaled - absorbed)
    after = max(0.0, before - applied)
    state.health = after
    state.last_authority_frame = max(state.last_authority_frame, hit.authority_frame)
    if hit.trace_id:
        state.processed_trace_ids.add(hit.trace_id)
    state.zone_damage[zone.zone_id] = state.zone_damage.get(zone.zone_id, 0.0) + applied
    killed = after <= 0.0 and before > 0.0
    state.dead = state.dead or killed
    staggered = applied * zone.stagger_multiplier >= profile.stagger_threshold
    knocked_down = applied * zone.stagger_multiplier >= profile.knockdown_threshold
    gameplay_events = [f"CombatHit:{hit.attacker_id}:{hit.target_id}:{zone.zone_id}"]
    if staggered: gameplay_events.append(f"CombatStaggered:{hit.target_id}:{zone.zone_id}")
    if knocked_down: gameplay_events.append(f"CombatKnockedDown:{hit.target_id}:{zone.zone_id}")
    if killed: gameplay_events.append(f"CombatKilled:{hit.attacker_id}:{hit.target_id}")
    presentation_events = [f"CombatImpactFX:{hit.target_id}:{zone.zone_id}:{hit.physical_material}"]
    severed = False
    can_sever = (
        selected_gore == "full" and zone.severable and zone.zone_id not in state.severed_zones and
        state.zone_damage[zone.zone_id] >= zone.sever_threshold and profile.maximum_detached_parts > 0
    )
    if can_sever:
        state.severed_zones.add(zone.zone_id); severed = True
        gameplay_events.append(f"CombatBodyZoneDisabled:{hit.target_id}:{zone.zone_id}")
        presentation_events.append(f"CombatSevered:{hit.target_id}:{zone.zone_id}")
    elif selected_gore == "reduced" and applied > 0.0:
        presentation_events.append(f"CombatReducedGore:{hit.target_id}:{zone.zone_id}")
    return CombatDamageReceipt(
        hit, zone.zone_id, before, after, raw_base, absorbed, applied, zone.critical,
        staggered, knocked_down, killed, severed, False,
        tuple(gameplay_events), tuple(presentation_events),
    )


def validate_damage_profile(values: Mapping[str, Any]) -> tuple[str, ...]:
    try:
        damage_profile_from_mapping(values)
    except (TypeError, ValueError) as exc:
        return (str(exc),)
    issues: list[str] = []
    for row in values.get("body_zones") or ():
        zone = dict(row or {})
        if bool(zone.get("severable")) and (
            not str(zone.get("detached_mesh_asset_id") or "") or
            not str(zone.get("wound_cap_asset_id") or "")
        ):
            issues.append(
                f"Severable zone {zone.get('zone_id') or zone.get('id') or '?'} needs detached mesh and wound cap assets."
            )
    return tuple(issues)


__all__ = [
    "DAMAGE_PROFILE_SCHEMA", "DAMAGE_RECEIPT_SCHEMA", "GORE_MODES", "HIT_RESULT_SCHEMA",
    "CombatBodyZone", "CombatDamageProfile", "CombatDamageReceipt", "CombatHitResult", "CombatHitVolume",
    "CombatantDamageState", "damage_profile_from_mapping", "humanoid_damage_profile",
    "resolve_combat_damage", "validate_damage_profile",
]
