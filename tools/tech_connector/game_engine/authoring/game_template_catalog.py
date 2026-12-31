"""Lightweight project template choices and return types shared by the editor and planner."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import re
from typing import Any

GAME_TEMPLATE_RECEIPT_SCHEMA = "tech_connector.game_template_instantiation.v1"


@dataclass(frozen=True)
class GameTemplateVariant:
    template_id: str
    variant_id: str
    display_name: str
    description: str
    dimensionality: str
    game_types: tuple[str, ...]
    camera_mode: str
    movement_mode: str
    default_visual_style: str = "stylized_pbr"
    maturity: str = "production"
    unreal_variant: str = "None"
    features: tuple[str, ...] = ()

    @property
    def qualified_id(self) -> str:
        return f"{self.template_id}/{self.variant_id}"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self) | {"qualified_id": self.qualified_id}


@dataclass(frozen=True)
class GameTemplateReceipt:
    template_id: str
    variant_id: str
    visual_style: str
    quality_profile: str
    level_asset_id: str
    player_prefab_asset_id: str
    input_map_asset_id: str
    locomotion_controller_asset_id: str
    skeleton_asset_id: str
    skeletal_mesh_asset_id: str
    skin_binding_asset_id: str
    character_material_asset_id: str
    character_texture_asset_id: str
    ik_rig_asset_id: str
    control_rig_asset_id: str
    character_physics_asset_id: str
    physics_scene_asset_id: str
    ruleset_asset_id: str
    build_profile_asset_id: str
    behavior_tree_asset_id: str
    blackboard_asset_id: str
    environment_query_asset_id: str
    created_asset_ids: tuple[str, ...]
    validation: dict[str, Any]

    @property
    def ready_to_play(self) -> bool:
        return bool(self.validation.get("ready_to_play"))

    def to_dict(self) -> dict[str, Any]:
        return {"schema": GAME_TEMPLATE_RECEIPT_SCHEMA, **asdict(self), "ready_to_play": self.ready_to_play}


_TEMPLATES: tuple[GameTemplateVariant, ...] = (
    GameTemplateVariant(
        "blank", "none", "Blank", "A minimal lit level for building a game without starter gameplay assumptions.",
        "3d", ("sandbox",), "third_person", "free_3d", maturity="production",
        features=("empty_level", "basic_lighting", "basic_floor"),
    ),
    GameTemplateVariant(
        "playable_sandbox", "standard", "Playable Sandbox", "A safe, lit physics playground that starts in Play immediately.",
        "3d", ("sandbox", "action"), "third_person", "free_3d",
        features=("character_movement", "jump", "orbit_camera", "physics_playground"),
    ),
    GameTemplateVariant(
        "third_person", "none", "Third Person", "Over-the-shoulder traversal with a reusable player prefab and basic scene geometry.",
        "3d", ("action",), "third_person", "free_3d", maturity="production",
        features=("character_movement", "jump", "orbit_camera", "basic_level_geometry"),
    ),
    GameTemplateVariant(
        "third_person", "combat", "Third Person — Combat", "Third-person movement with combat-ready input actions and targeting.",
        "3d", ("action",), "third_person", "free_3d", maturity="preview", unreal_variant="Combat",
        features=("character_movement", "jump", "orbit_camera", "melee_combo", "targeting", "enemy_ai", "health_ui"),
    ),
    GameTemplateVariant(
        "third_person", "platforming", "Third Person — Platforming", "Advanced jumping, dash, wall-jump, and platforming geometry.",
        "3d", ("platformer", "action"), "third_person", "free_3d", maturity="preview", unreal_variant="Platforming",
        features=("character_movement", "jump", "orbit_camera", "dash", "wall_jump", "platforming_level"),
    ),
    GameTemplateVariant(
        "third_person", "side_scroller", "Third Person — Side Scroller", "A locked side view with constrained movement, pickups, and platform interactions.",
        "2.5d", ("platformer", "action"), "side", "plane_2d", maturity="preview", unreal_variant="Side Scroller",
        features=("character_movement", "jump", "fixed_side_camera", "plane_constraint", "pickups", "drop_through_platforms"),
    ),
    GameTemplateVariant(
        "first_person", "none", "First Person", "First-person full-body movement and a basic level with ramps and platforms.",
        "3d", ("action",), "first_person", "free_3d", maturity="production",
        features=("character_movement", "jump", "first_person_camera", "first_person_body", "basic_level_geometry"),
    ),
    GameTemplateVariant(
        "first_person", "arena_shooter", "First Person — Arena Shooter", "Weapons, projectile combat, AI opponents, jump pads, ammo, score, and crosshair UI.",
        "3d", ("action", "shooter"), "first_person", "free_3d", maturity="preview", unreal_variant="Arena Shooter",
        features=("character_movement", "jump", "first_person_camera", "weapons", "projectiles", "weapon_pickups", "enemy_ai", "jump_pads", "ammo_ui", "score_ui", "crosshair"),
    ),
    GameTemplateVariant(
        "first_person", "survival_horror", "First Person — Survival Horror", "A dark traversal level with flashlight, automatic doors, sprint stamina, and stamina UI.",
        "3d", ("action", "horror"), "first_person", "free_3d", maturity="preview", unreal_variant="Survival Horror",
        features=("character_movement", "jump", "first_person_camera", "first_person_body", "flashlight", "automatic_doors", "sprint_stamina", "stamina_ui", "horror_lighting"),
    ),
    GameTemplateVariant(
        "side_scroller", "platformer", "Side Scroller — Platformer", "A constrained movement plane with a side-on camera and platforming assists.",
        "2.5d", ("platformer", "action"), "side", "plane_2d", maturity="preview",
        features=("character_movement", "jump", "fixed_side_camera", "plane_constraint",
                  "dash", "wall_jump", "pickups", "drop_through_platforms"),
    ),
    GameTemplateVariant(
        "fighting", "versus", "Fighting — Versus", "A two-fighter round with attacks, guard, throws, opponent AI, and match scoring.",
        "2.5d", ("action",), "fighting", "plane_2d", maturity="preview",
        features=("character_movement", "jump", "fixed_fighting_camera", "plane_constraint",
                  "melee_attacks", "guard", "throw", "opponent_ai", "round_timer", "match_score"),
    ),
    GameTemplateVariant(
        "top_down", "none", "Top Down", "A fixed high-angle camera with click/tap navigation and camera follow.",
        "3d", ("action",), "top_down", "free_3d", maturity="preview",
        features=("click_to_move", "fixed_top_down_camera", "navigation"),
    ),
    GameTemplateVariant(
        "top_down", "strategy", "Top Down — Strategy", "Group selection, command movement, camera controls, fog of war, and strategy UI foundations.",
        "3d", ("strategy",), "top_down", "free_3d", maturity="preview", unreal_variant="Strategy",
        features=("group_selection", "control_groups", "command_move", "strategy_camera", "fog_of_war", "strategy_ui"),
    ),
    GameTemplateVariant(
        "top_down", "twin_stick", "Top Down — Twin Stick", "Independent movement and aiming with projectile combat and a fixed high-angle camera.",
        "3d", ("action", "shooter"), "top_down", "free_3d", maturity="preview", unreal_variant="Twin Stick",
        features=("directional_movement", "independent_aim", "projectiles", "fixed_top_down_camera", "gamepad_twin_stick"),
    ),
    GameTemplateVariant(
        "pixel_platformer", "8bit", "8-Bit Platformer", "A pixel-perfect 2.5D platformer with an integer-scaled 320 × 180 presentation.",
        "2.5d", ("platformer", "action"), "side", "plane_2d", default_visual_style="pixel_8bit", maturity="preview",
        features=("character_movement", "jump", "fixed_side_camera", "plane_constraint",
                  "dash", "wall_jump", "pickups", "drop_through_platforms", "pixel_perfect_presentation"),
    ),
    GameTemplateVariant(
        "vehicle", "none", "Vehicle", "A drivable-vehicle starter scene with chase camera, reset, handbrake, and headlights.",
        "3d", ("racing",), "third_person", "vehicle", maturity="experimental",
        features=("vehicle_pawn", "vehicle_physics", "chase_camera", "handbrake", "headlights", "vehicle_reset"),
    ),
    GameTemplateVariant(
        "vehicle", "time_trial", "Vehicle — Time Trial", "A checkpoint race course with lap timing and best-time UI.",
        "3d", ("racing",), "third_person", "vehicle", maturity="experimental", unreal_variant="Timetrial",
        features=("vehicle_pawn", "vehicle_physics", "checkpoints", "lap_timer", "best_time_ui"),
    ),
    GameTemplateVariant(
        "vehicle", "offroad", "Vehicle — Offroad", "An off-road course with uneven terrain and suspension-focused setup.",
        "3d", ("racing",), "third_person", "vehicle", maturity="experimental", unreal_variant="Offroad",
        features=("vehicle_pawn", "vehicle_physics", "offroad_terrain", "suspension", "chase_camera"),
    ),
    GameTemplateVariant(
        "virtual_reality", "standard", "Virtual Reality", "A room-scale XR scene with teleport locomotion and grab-ready objects.",
        "3d", ("sandbox",), "first_person", "vr", maturity="experimental",
        features=("xr_origin", "motion_controllers", "teleport_locomotion", "object_grabbing"),
    ),
    GameTemplateVariant(
        "handheld_ar", "standard", "Handheld AR", "A mobile AR session with tracked camera, surface placement, and touch interaction.",
        "3d", ("sandbox",), "first_person", "ar", maturity="experimental",
        features=("ar_session", "tracked_camera", "plane_detection", "touch_placement"),
    ),
)


def available_game_templates() -> tuple[dict[str, Any], ...]:
    """Return the user-facing catalog with explicit maturity per variant."""

    return tuple(item.to_dict() for item in _TEMPLATES)


def resolve_game_template(template_id: str, variant_id: str = "") -> GameTemplateVariant:
    template_key = str(template_id).strip().casefold().replace(" ", "_")
    variant_key = str(variant_id).strip().casefold().replace(" ", "_")
    # Round-trip the qualified_id exposed by available_game_templates. Never
    # silently choose one of two conflicting variants.
    if "/" in template_key:
        template_key, _, variant = template_key.partition("/")
        if not variant or (variant_key and variant_key != variant):
            raise KeyError(f"Invalid or conflicting game template variant: {template_id!r}, {variant_id!r}")
        variant_key = variant
    aliases = {
        ("third_person", "exploration"): "none",
        ("first_person", "shooter"): "arena_shooter",
        ("top_down", "action"): "twin_stick",
        ("side_scroller", "none"): "platformer",
    }
    variant_key = aliases.get((template_key, variant_key), variant_key)
    candidates = [item for item in _TEMPLATES if item.template_id == template_key]
    if not candidates:
        raise KeyError(f"Unknown game template: {template_id}")
    if not variant_key:
        return candidates[0]
    for item in candidates:
        if item.variant_id == variant_key:
            return item
    raise KeyError(f"Unknown variant '{variant_id}' for template '{template_id}'.")


_PROJECT_NAME = re.compile(
    r"""\b(?:named|called|project name)\s+(?:['"]([^'"]+)['"]|([A-Za-z_][A-Za-z0-9_]*))""", re.I,
)


def _words(value: str) -> str:
    return " ".join(re.findall(r"[a-z]+|[0-9]+", value.casefold()))


def _template_labels() -> dict[str, GameTemplateVariant]:
    # Index visible menu labels, qualified IDs and unique variant names.
    labels = {}
    for item in _TEMPLATES:
        labels.setdefault(_words(item.template_id), item)
        labels[_words(item.qualified_id)] = item
        labels[_words(item.display_name)] = item
    for item in _TEMPLATES:
        if sum(other.variant_id == item.variant_id for other in _TEMPLATES) == 1:
            labels.setdefault(_words(item.variant_id), item)
    # Keep existing alternative terms that are not themselves menu labels.
    for synonym, key in {
        "pixel platformer": "pixel_platformer", "8 bit": "pixel_platformer",
        "driving": "vehicle", "off road": "vehicle/offroad", "versus fighter": "fighting",
        "third person platform": "third_person/platforming",
    }.items():
        labels[synonym] = resolve_game_template(key)
    return labels


_LABELS = _template_labels()
_TEMPLATE_LABEL = re.compile(r"\b(?:" + "|".join(map(re.escape, sorted(_LABELS, key=len, reverse=True))) + r")\b")


def template_request(text: str) -> tuple[str, dict[str, str]]:
    """Select a catalog operation and arguments together for explicit starter requests."""
    name = _PROJECT_NAME.search(text)
    words = _words(_PROJECT_NAME.sub(" ", text))
    if not re.search(r"\b(?:games?|templates?|platformer)\b", words):
        return "", {}
    matches = list(_TEMPLATE_LABEL.finditer(words))
    if "game template" not in words and not any(
        re.match(r" (?:game|template)\b", words[match.end():])
        or (match.group().endswith(" platformer") and _words(_LABELS[match.group()].display_name) == match.group())
        for match in matches
    ):
        return "", {}
    candidates = {_LABELS[match.group()] for match in matches}
    if len(candidates) > 1:
        # A family followed by one explicit variant can name the same choice.
        candidates = {item for item in candidates if not any(
            item.template_id == other.template_id and item.variant_id == "none" and other != item
            for other in candidates
        )}
    request = re.search(r"\b(preview|inspect|compare|list|show|which|what|available|create|make|start|generate)\b", words)
    verb = request.group() if request else ""
    if not verb:
        if not words.startswith("new "):
            return "", {}
    elif verb in {"create", "make", "generate", "start"}:
        # A template can be the context of another edit. Do not turn the
        # object of a preposition into the output of a creation request.
        target = matches[0].start() if matches else words.index("game template")
        before = words[request.end():target]
        if re.search(r"\b(?:in|into|inside|for|within|on)\b", before):
            return "", {}
    if len(candidates) > 1 or verb in {"compare", "list", "available", "which"}:
        return "available_game_templates", {}
    reading = verb in {"preview", "inspect", "show", "what"} or re.search(
        r"\b(?:do not|don t|without|before|never)\b", words[:request.start()] if request else words,
    )
    if reading and not candidates:
        # Let exact tool labels bind their structured arguments or request
        # a missing required selector instead of substituting the catalog.
        if verb == "preview":
            return "", {}
        return "available_game_templates", {}
    selected = next(iter(candidates)) if candidates else resolve_game_template("playable_sandbox")
    arguments = {"template_id": selected.template_id, "variant_id": selected.variant_id}
    if reading:
        return "preview_game_template", arguments
    if name:
        arguments["project_name"] = name.group(1) or name.group(2)
    return "create_game_project_from_template", arguments
