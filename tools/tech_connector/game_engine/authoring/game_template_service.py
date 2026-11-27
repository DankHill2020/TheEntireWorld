"""Versioned, playable project templates assembled from first-class TC assets.

The template layer deliberately contains recipes, not a second gameplay runtime.
Every generated project is editable through the same Level, Prefab, Input Map,
Physics Scene, Ruleset, and Build Profile assets used by the rest of the editor.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
from pathlib import Path
import re
from typing import Any, Mapping

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.asset_operations_service import AssetOperationsService
from tech_connector.game_engine.assets.asset_type_registry import AssetTypeRegistry, builtin_asset_type_registry
from tech_connector.game_engine.assets.build_profile_service import plan_build_profile
from tech_connector.game_engine.assets.default_character_service import (
    DEFAULT_CHARACTER_ID, DEFAULT_CHARACTER_SKIN_ID, attach_default_character,
)
from tech_connector.game_engine.assets.character_asset_service import (
    validate_character_lods,
    validate_skin_binding_properties,
)
from tech_connector.game_engine.assets.input_map_service import audit_input_map
from tech_connector.game_engine.assets.locomotion_service import locomotion_preset, validate_locomotion_controller
from tech_connector.game_engine.assets.physics_asset_service import validate_physics_asset_properties
from tech_connector.game_engine.assets.prefab_service import PrefabService
from tech_connector.game_engine.assets.rig_asset_service import validate_control_rig_properties, validate_ik_rig_properties
from tech_connector.game_engine.assets.starter_character_service import (
    STARTER_SKIN_RUNTIME_ID, StarterCharacterReceipt, StarterCharacterService,
    build_starter_motion_database,
)
from tech_connector.game_engine.authoring.game_experience_service import (
    attach_game_experience,
    create_game_experience_profile,
)
from tech_connector.game_engine.authoring.presentation_profile_service import (
    compile_presentation_plan,
    create_presentation_profile,
    validate_presentation_profile,
)
from tech_connector.game_engine.runtime.tc_player_build_service import compile_tcscene_for_runtime
from tech_connector.game_engine.scene.federated_scene_service import load_federated_scene, save_federated_scene


GAME_TEMPLATE_SCHEMA = "tech_connector.game_template_catalog.v1"
GAME_TEMPLATE_RECEIPT_SCHEMA = "tech_connector.game_template_instantiation.v1"
PLAY_READINESS_SCHEMA = "tech_connector.play_readiness.v1"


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
class GameQualityProfile:
    profile_id: str
    display_name: str
    description: str
    output_width: int
    output_height: int
    target_frame_ms: float
    scalability: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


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
        features=("character_movement", "jump", "first_person_camera", "flashlight", "automatic_doors", "sprint_stamina", "stamina_ui", "horror_lighting"),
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


_QUALITY_PROFILES: tuple[GameQualityProfile, ...] = (
    GameQualityProfile("cinematic", "Cinematic", "Maximum visual fidelity for high-end capture and powerful hardware.", 3840, 2160, 33.3333, "cinematic"),
    GameQualityProfile("high", "High", "High-detail desktop and console presentation.", 2560, 1440, 16.6667, "high"),
    GameQualityProfile("balanced", "Balanced", "A dependable 1080p default for broad desktop hardware.", 1920, 1080, 16.6667, "balanced"),
    GameQualityProfile("performance", "Performance", "Reduced rendering cost while preserving a responsive 60 FPS target.", 1600, 900, 16.6667, "performance"),
    GameQualityProfile("low_spec", "Low Spec", "A conservative 720p profile for integrated and older GPUs.", 1280, 720, 33.3333, "low"),
    GameQualityProfile("retro", "Retro / Pixel Perfect", "A 320 × 180 nearest-filtered canvas for 8-bit and retro games.", 320, 180, 16.6667, "retro"),
)


def available_game_templates() -> tuple[dict[str, Any], ...]:
    """Return the user-facing catalog with explicit maturity per variant."""

    return tuple(item.to_dict() for item in _TEMPLATES)


_UNREAL_TEMPLATE_MATRIX: dict[str, tuple[str, ...]] = {
    "blank": ("none",),
    "first_person": ("none", "arena_shooter", "survival_horror"),
    "third_person": ("none", "combat", "platforming", "side_scroller"),
    "top_down": ("none", "strategy", "twin_stick"),
    "vehicle": ("none", "time_trial", "offroad"),
    "virtual_reality": ("standard",),
    "handheld_ar": ("standard",),
}


def audit_game_template_parity() -> dict[str, Any]:
    """Compare native TC starter projects with Unreal's game-template matrix.

    Catalog presence and runtime completeness are reported separately: an editable
    feature scaffold is not claimed as native parity until its behavior is executable.
    """

    catalog = {(item.template_id, item.variant_id): item for item in _TEMPLATES}
    families: list[dict[str, Any]] = []
    missing: list[str] = []
    for template_id, variants in _UNREAL_TEMPLATE_MATRIX.items():
        rows: list[dict[str, Any]] = []
        for variant_id in variants:
            recipe = catalog.get((template_id, variant_id))
            if recipe is None:
                missing.append(f"{template_id}/{variant_id}")
                rows.append({"variant_id": variant_id, "catalog_status": "missing", "runtime_status": "missing"})
                continue
            contract = _template_contract(recipe)
            rows.append({
                "variant_id": variant_id, "catalog_status": "implemented",
                "runtime_status": contract["runtime_status"], "features": contract["features"],
                "required_actions": contract["required_actions"],
                "required_entity_roles": contract["required_entity_roles"],
                "required_operations": contract["required_operations"],
                "default_state": contract["default_state"],
            })
        families.append({"template_id": template_id, "variants": rows})
    return {
        "schema": "tech_connector.game_template_parity.v1",
        "reference": "Unreal Engine game templates and variants",
        "families": families, "missing_variants": missing, "catalog_parity": not missing,
        "runtime_parity": not missing and all(
            row["runtime_status"] == "playable" for family in families for row in family["variants"]
        ),
    }


def available_game_quality_profiles() -> tuple[dict[str, Any], ...]:
    """Return stable quality choices shared by the New Game UI and Python API."""

    return tuple(item.to_dict() for item in _QUALITY_PROFILES)


def resolve_game_quality_profile(profile_id: str, visual_style: str = "") -> GameQualityProfile:
    key = str(profile_id or _quality_for_style(visual_style)).strip().casefold().replace(" ", "_")
    aliases = {"low": "low_spec", "pixel": "retro", "8bit": "retro", "8_bit": "retro"}
    key = aliases.get(key, key)
    for profile in _QUALITY_PROFILES:
        if profile.profile_id == key:
            return profile
    raise KeyError(f"Unknown game quality profile: {profile_id}")


def resolve_game_template(template_id: str, variant_id: str = "") -> GameTemplateVariant:
    template_key = str(template_id).strip().casefold().replace(" ", "_")
    variant_key = str(variant_id).strip().casefold().replace(" ", "_")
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


class GameTemplateService:
    """Create an editable, dependency-closed playable project slice."""

    def __init__(
        self,
        project_root: str | Path,
        database: AssetDatabase,
        registry: AssetTypeRegistry | None = None,
    ) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.database = database
        self.registry = registry or builtin_asset_type_registry()
        self.operations = AssetOperationsService(self.project_root, database, self.registry)
        self.prefabs = PrefabService(self.project_root, database)

    def project_name_availability(
        self, project_name: str, *, root_folder: str | Path = "Assets",
    ) -> dict[str, Any]:
        """Check both indexed assets and on-disk remnants for an exact project prefix.

        Template generation writes several assets and a generated mesh.  Looking at
        the database alone misses a mesh left by an interrupted older build, while
        substring matching incorrectly treats ``Game`` and ``MyGame`` as the same
        project.  Token boundaries match the names authored by this service.
        """
        safe_prefix = _safe_prefix(project_name)
        token = re.compile(rf"(?:^|_){re.escape(safe_prefix)}(?:_|$)", re.IGNORECASE)
        conflicts: set[str] = set()
        for record in self.database.list_assets():
            path = Path(record.source_path)
            if token.search(path.name.split(".", 1)[0]):
                conflicts.add(str(path))

        root = (self.project_root / Path(root_folder)).resolve()
        try:
            root.relative_to(self.project_root)
        except ValueError as exc:
            raise ValueError("Template root folder must be inside the project.") from exc
        if root.is_dir():
            for path in root.rglob("*"):
                if path.is_file() and token.search(path.name.split(".", 1)[0]):
                    conflicts.add(str(path.resolve()))
        return {
            "project_name": str(project_name), "safe_prefix": safe_prefix,
            "available": not conflicts, "conflicts": sorted(conflicts),
        }

    def available_project_name(
        self, requested: str = "StarterGame", *, root_folder: str | Path = "Assets",
    ) -> str:
        """Return the first authoritative collision-free template name."""
        base = str(requested or "StarterGame").strip() or "StarterGame"
        if self.project_name_availability(base, root_folder=root_folder)["available"]:
            return base
        numbered = re.match(r"^(.*?)(\d+)$", base)
        if numbered and numbered.group(1):
            stem = numbered.group(1)
            suffix = int(numbered.group(2)) + 1
        else:
            stem = base
            suffix = 2
        while not self.project_name_availability(
            f"{stem}{suffix}", root_folder=root_folder,
        )["available"]:
            suffix += 1
        return f"{stem}{suffix}"

    def create_project(
        self,
        *,
        template_id: str = "playable_sandbox",
        variant_id: str = "",
        visual_style: str = "",
        quality_profile: str = "",
        project_name: str = "StarterGame",
        platform: str = "windows",
        root_folder: str | Path = "Assets",
    ) -> GameTemplateReceipt:
        recipe = resolve_game_template(template_id, variant_id)
        style = str(visual_style or recipe.default_visual_style)
        quality = resolve_game_quality_profile(quality_profile, style)
        safe_prefix = _safe_prefix(project_name)
        availability = self.project_name_availability(project_name, root_folder=root_folder)
        if not availability["available"]:
            examples = ", ".join(Path(value).name for value in availability["conflicts"][:3])
            raise FileExistsError(
                f"Starter game '{project_name}' already has project assets"
                + (f": {examples}" if examples else ".")
            )
        root = Path(root_folder)
        created: list[str] = []
        character_source_path = ""
        try:
            inputs = self.operations.create_asset(
                "tc.input_map", f"IM_{safe_prefix}", folder=root / "Input", properties=_input_properties(recipe),
            )
            created.append(inputs.asset_id)
            locomotion_properties = locomotion_preset(
                _locomotion_preset_id(recipe), movement_mode=recipe.movement_mode,
            )
            locomotion_properties["animation_slots"].update({
                "idle": "tc_idle", "walk_forward": "tc_walk",
                "walk_forward_left": "tc_walk_forward_left", "walk_forward_right": "tc_walk_forward_right",
                "walk_backward": "tc_walk_backward", "walk_backward_left": "tc_walk_backward_left",
                "walk_backward_right": "tc_walk_backward_right",
                "strafe_left": "tc_walk_left", "strafe_right": "tc_walk_right", "run_forward": "tc_run",
                "sprint_forward": "tc_sprint", "melee": "tc_melee",
                "jump_start": "tc_jump_start", "jump_loop": "tc_jump_loop", "land": "tc_land",
                "start_forward": "tc_start_forward", "stop_forward": "tc_stop_forward",
                "pivot_left": "tc_pivot_left", "pivot_right": "tc_pivot_right",
                "crouch_idle": "tc_crouch_idle", "crouch_walk": "tc_crouch_walk",
                "crawl_idle": "tc_crawl_idle", "crawl": "tc_crawl_walk", "fall": "tc_fall",
            })
            for suffix in ("forward_right", "right", "backward_right", "backward", "backward_left", "left", "forward_left"):
                locomotion_properties["animation_slots"]["run_" + suffix] = "tc_run_" + suffix
            locomotion = self.operations.create_asset(
                "tc.animation_controller", f"AC_{safe_prefix}_Locomotion",
                folder=root / "Animation" / "Locomotion",
                properties=locomotion_properties,
            )
            created.append(locomotion.asset_id)
            starter_characters = StarterCharacterService(self.project_root, self.database, self.registry)
            character = starter_characters.create(
                f"{safe_prefix}_Mannequin", visual_style=style,
                dimensionality=recipe.dimensionality, folder=root / "Characters" / "Starter",
            )
            character_source_path = character.mesh_source_path
            created.extend(character.created_asset_ids)
            physics = self.operations.create_asset(
                "tc.physics_scene", f"PS_{safe_prefix}", folder=root / "Physics", properties=_physics_properties(),
            )
            created.append(physics.asset_id)
            behavior_tree_asset_id = ""
            blackboard_asset_id = ""
            environment_query_asset_id = ""
            if (recipe.template_id, recipe.variant_id) == ("first_person", "arena_shooter"):
                query = self.operations.create_asset(
                    "tc.environment_query", f"EQS_{safe_prefix}_ArenaCover",
                    folder=root / "Gameplay" / "AI",
                    properties=deepcopy(_arena_cover_query_properties()),
                )
                environment_query_asset_id = query.asset_id
                created.append(query.asset_id)
            if (recipe.template_id, recipe.variant_id) == ("first_person", "survival_horror"):
                blackboard = self.operations.create_asset(
                    "tc.blackboard", f"BB_{safe_prefix}_Stalker", folder=root / "Gameplay" / "AI",
                    properties={"keys": [
                        {"name": "target_visible", "type": "bool", "default": False},
                        {"name": "has_last_known_target", "type": "bool", "default": False},
                        {"name": "investigation_arrived", "type": "bool", "default": False},
                        {"name": "behavior_action", "type": "float", "default": 0.0},
                    ]},
                )
                blackboard_asset_id = blackboard.asset_id
                created.append(blackboard.asset_id)
                behavior = self.operations.create_asset(
                    "tc.behavior_tree", f"BT_{safe_prefix}_Stalker", folder=root / "Gameplay" / "AI",
                    properties={
                        "root_node_id": "root", "blackboard_asset_id": blackboard.asset_id,
                        "nodes": deepcopy(_stalker_behavior_nodes()),
                    },
                )
                behavior_tree_asset_id = behavior.asset_id
                created.append(behavior.asset_id)
                self.database.set_dependencies(
                    behavior.asset_id, [(blackboard.asset_id, "blackboard")],
                )
            player = self.prefabs.create_from_entities(
                f"PF_{safe_prefix}_Player", [_player_entity(recipe, locomotion.asset_id, character)],
                folder=root / "Gameplay" / "Players",
                exposed_properties={
                    "move_speed": 7.4, "walk_speed": 2.2, "jog_speed": 4.1,
                    "run_speed": 5.5, "sprint_speed": 7.4,
                    "jump_impulse": 6.5, "camera_mode": recipe.camera_mode,
                    "movement_mode": recipe.movement_mode, "input_map_asset_id": inputs.asset_id,
                    "locomotion_controller_asset_id": locomotion.asset_id,
                    "skeleton_asset_id": character.skeleton_asset_id,
                    "skeletal_mesh_asset_id": character.skeletal_mesh_asset_id,
                    "skin_binding_asset_id": character.skin_binding_asset_id,
                    "material_asset_id": character.material_asset_id,
                    "texture_asset_id": character.texture_asset_id,
                    "ik_rig_asset_id": character.ik_rig_asset_id,
                    "control_rig_asset_id": character.control_rig_asset_id,
                    "physics_asset_id": character.physics_asset_id,
                },
                dependencies=[
                    inputs.asset_id, locomotion.asset_id, character.skeleton_asset_id,
                    character.skeletal_mesh_asset_id, character.skin_binding_asset_id,
                    character.material_asset_id, character.texture_asset_id,
                    character.ik_rig_asset_id, character.control_rig_asset_id, character.physics_asset_id,
                ],
            )
            created.append(player.asset_id)
            level = self.operations.create_asset("tc.level", f"L_{safe_prefix}_Default", folder=root / "Levels")
            created.append(level.asset_id)
            self._author_level(
                level.asset_id, recipe, style, player.asset_id, inputs.asset_id,
                locomotion.asset_id, physics.asset_id, character, quality,
                behavior_tree_asset_id=behavior_tree_asset_id,
                blackboard_asset_id=blackboard_asset_id,
                environment_query_asset_id=environment_query_asset_id,
            )
            rules = self.operations.create_asset(
                "tc.game_ruleset", f"GR_{safe_prefix}", folder=root / "Gameplay", properties={
                    "default_level": level.asset_id,
                    "default_player": player.asset_id,
                    "input_map": inputs.asset_id,
                    "physics_scene": physics.asset_id,
                    "default_locomotion": locomotion.asset_id,
                    "default_skeleton": character.skeleton_asset_id,
                    "default_skeletal_mesh": character.skeletal_mesh_asset_id,
                    "default_skin_binding": character.skin_binding_asset_id,
                    "default_character_material": character.material_asset_id,
                    "default_character_texture": character.texture_asset_id,
                    "default_ik_rig": character.ik_rig_asset_id,
                    "default_control_rig": character.control_rig_asset_id,
                    "default_character_physics": character.physics_asset_id,
                    "default_behavior_tree": behavior_tree_asset_id,
                    "default_blackboard": blackboard_asset_id,
                    "default_environment_query": environment_query_asset_id,
                },
            )
            created.append(rules.asset_id)
            self.database.set_dependencies(rules.asset_id, [
                (level.asset_id, "default_level"), (player.asset_id, "default_player"),
                (inputs.asset_id, "input_map"), (physics.asset_id, "physics_scene"),
                (locomotion.asset_id, "default_locomotion"),
                (character.skeleton_asset_id, "default_skeleton"),
                (character.skeletal_mesh_asset_id, "default_skeletal_mesh"),
                (character.skin_binding_asset_id, "default_skin_binding"),
                (character.material_asset_id, "default_character_material"),
                (character.texture_asset_id, "default_character_texture"),
                (character.ik_rig_asset_id, "default_ik_rig"),
                (character.control_rig_asset_id, "default_control_rig"),
                (character.physics_asset_id, "default_character_physics"),
                *(([(behavior_tree_asset_id, "default_behavior_tree")]
                   if behavior_tree_asset_id else [])),
                *(([(blackboard_asset_id, "default_blackboard")]
                   if blackboard_asset_id else [])),
                *(([(environment_query_asset_id, "default_environment_query")]
                   if environment_query_asset_id else [])),
            ])
            build = self.operations.create_asset(
                "tc.build_profile", f"BP_{safe_prefix}_Development", folder=root / "Build", properties={
                    "platform": str(platform).casefold(), "configuration": "development",
                    "entry_level": level.asset_id, "quality_profile": quality.profile_id,
                    "included_levels": [level.asset_id], "incremental": True,
                    "output_directory": "Build", "include_debug_symbols": True,
                },
            )
            created.append(build.asset_id)
            self.database.set_dependencies(build.asset_id, [
                (level.asset_id, "entry_level"), (rules.asset_id, "ruleset"),
            ])
            validation = self.validate_project(rules.asset_id, build.asset_id)
            return GameTemplateReceipt(
                template_id=recipe.template_id, variant_id=recipe.variant_id,
                visual_style=style, quality_profile=quality.profile_id,
                level_asset_id=level.asset_id, player_prefab_asset_id=player.asset_id,
                input_map_asset_id=inputs.asset_id, locomotion_controller_asset_id=locomotion.asset_id,
                skeleton_asset_id=character.skeleton_asset_id,
                skeletal_mesh_asset_id=character.skeletal_mesh_asset_id,
                skin_binding_asset_id=character.skin_binding_asset_id,
                character_material_asset_id=character.material_asset_id,
                character_texture_asset_id=character.texture_asset_id,
                ik_rig_asset_id=character.ik_rig_asset_id,
                control_rig_asset_id=character.control_rig_asset_id,
                character_physics_asset_id=character.physics_asset_id,
                physics_scene_asset_id=physics.asset_id, ruleset_asset_id=rules.asset_id,
                build_profile_asset_id=build.asset_id,
                behavior_tree_asset_id=behavior_tree_asset_id,
                blackboard_asset_id=blackboard_asset_id,
                environment_query_asset_id=environment_query_asset_id,
                created_asset_ids=tuple(created),
                validation=validation,
            )
        except Exception:
            self._rollback(created)
            if character_source_path:
                Path(character_source_path).unlink(missing_ok=True)
            raise

    def validate_project(self, ruleset_asset_id: str, build_profile_asset_id: str = "") -> dict[str, Any]:
        issues: list[dict[str, str]] = []
        rules = self._properties(ruleset_asset_id, "tc.game_ruleset")
        expected = {
            "default_level": "tc.level", "default_player": "tc.prefab",
            "input_map": "tc.input_map", "physics_scene": "tc.physics_scene",
            "default_locomotion": "tc.animation_controller",
            "default_skeleton": "tc.skeleton",
            "default_skeletal_mesh": "tc.skeletal_mesh",
            "default_skin_binding": "tc.skin_binding",
            "default_character_material": "tc.material",
            "default_character_texture": "tc.texture",
            "default_ik_rig": "tc.ik_rig",
            "default_control_rig": "tc.control_rig",
            "default_character_physics": "tc.physics_asset",
        }
        records: dict[str, Any] = {}
        for field, asset_type in expected.items():
            asset_id = str(rules.get(field) or "")
            record = self.database.asset(asset_id) if asset_id else None
            records[field] = record
            if record is None:
                issues.append(_issue("error", f"missing_{field}", f"Ruleset has no available {field.replace('_', ' ')} asset."))
            elif record.asset_type != asset_type:
                issues.append(_issue("error", f"invalid_{field}_type", f"{field.replace('_', ' ').title()} must be {asset_type}."))

        input_record = records.get("input_map")
        input_action_names: set[str] = set()
        if input_record is not None and input_record.asset_type == "tc.input_map":
            input_properties = self._properties(input_record.asset_id, "tc.input_map")
            input_action_names = {str(name) for name in dict(input_properties.get("actions") or {})}
            audit = audit_input_map(input_properties)
            issues.extend(item.to_dict() for item in audit.diagnostics if item.severity == "error")

        locomotion_record = records.get("default_locomotion")
        if locomotion_record is not None and locomotion_record.asset_type == "tc.animation_controller":
            issues.extend(
                item.to_dict() for item in validate_locomotion_controller(
                    self._properties(locomotion_record.asset_id, "tc.animation_controller")
                )
            )
        mesh_record = records.get("default_skeletal_mesh")
        if mesh_record is not None and mesh_record.asset_type == "tc.skeletal_mesh":
            issues.extend(
                asdict(item) for item in validate_character_lods(
                    self._properties(mesh_record.asset_id, "tc.skeletal_mesh")
                )
            )
        skin_record = records.get("default_skin_binding")
        if skin_record is not None and skin_record.asset_type == "tc.skin_binding":
            issues.extend(
                asdict(item) for item in validate_skin_binding_properties(
                    self._properties(skin_record.asset_id, "tc.skin_binding")
                )
            )
        ik_record = records.get("default_ik_rig")
        if ik_record is not None and ik_record.asset_type == "tc.ik_rig":
            issues.extend(
                asdict(item) for item in validate_ik_rig_properties(
                    self._properties(ik_record.asset_id, "tc.ik_rig")
                )
            )
        control_rig_record = records.get("default_control_rig")
        if control_rig_record is not None and control_rig_record.asset_type == "tc.control_rig":
            issues.extend(
                asdict(item) for item in validate_control_rig_properties(
                    self._properties(control_rig_record.asset_id, "tc.control_rig")
                )
            )
        character_physics_record = records.get("default_character_physics")
        if character_physics_record is not None and character_physics_record.asset_type == "tc.physics_asset":
            issues.extend(
                asdict(item) for item in validate_physics_asset_properties(
                    self._properties(character_physics_record.asset_id, "tc.physics_asset")
                )
            )
        player_record = records.get("default_player")
        if player_record is not None and player_record.asset_type == "tc.prefab" and locomotion_record is not None:
            player_properties = self._properties(player_record.asset_id, "tc.prefab")
            exposed = dict(player_properties.get("exposed_properties") or {})
            if str(exposed.get("locomotion_controller_asset_id") or "") != locomotion_record.asset_id:
                issues.append(_issue(
                    "error", "player_locomotion_not_bound",
                    "The default player prefab is not bound to the Ruleset's Locomotion Controller.",
                ))
            for field, exposed_field, label in (
                ("default_skeleton", "skeleton_asset_id", "Skeleton"),
                ("default_skeletal_mesh", "skeletal_mesh_asset_id", "Skeletal Mesh"),
                ("default_skin_binding", "skin_binding_asset_id", "Skin Binding"),
                ("default_character_material", "material_asset_id", "Character Material"),
                ("default_character_texture", "texture_asset_id", "Character Texture"),
                ("default_ik_rig", "ik_rig_asset_id", "IK Rig"),
                ("default_control_rig", "control_rig_asset_id", "Control Rig"),
                ("default_character_physics", "physics_asset_id", "Character Physics Asset"),
            ):
                expected_record = records.get(field)
                if expected_record is not None and str(exposed.get(exposed_field) or "") != expected_record.asset_id:
                    issues.append(_issue(
                        "error", f"player_{field}_not_bound",
                        f"The default player prefab is not bound to the Ruleset's {label}.",
                    ))

        level_record = records.get("default_level")
        runtime_receipt: dict[str, Any] = {}
        template_validation: dict[str, Any] = {}
        if level_record is not None and level_record.asset_type == "tc.level":
            document, _blobs = load_federated_scene(level_record.source_path)
            runtime = dict(document.metadata.get("runtime_world") or {})
            entities = [dict(item) for item in runtime.get("entities") or () if isinstance(item, Mapping)]
            template_source = dict(document.metadata.get("template_source") or {})
            try:
                recipe = resolve_game_template(
                    str(template_source.get("template_id") or ""),
                    str(template_source.get("variant_id") or ""),
                )
            except KeyError:
                recipe = None
                issues.append(_issue("error", "unknown_template_source", "The entry Level references an unknown project template."))
            if not any(dict(item.get("camera") or {}).get("active") for item in entities):
                issues.append(_issue("error", "missing_active_camera", "The entry Level needs an active camera."))
            if not any(item.get("light") for item in entities) and not dict(runtime.get("rendering") or {}).get("environment_texture"):
                issues.append(_issue("error", "missing_lighting", "The entry Level needs a light or environment."))
            template_family = recipe.template_id if recipe is not None else ""
            requires_character = template_family not in {"blank", "vehicle", "virtual_reality", "handheld_ar"}
            playable_roles = {"player", "player_vehicle", "xr_origin", "ar_session"}
            player_entities = [item for item in entities if item.get("role") in playable_roles or item.get("name") == "Player"]
            if not player_entities and template_family != "blank":
                issues.append(_issue("error", "missing_player_spawn", "The entry Level needs a player spawn."))
            elif player_entities and not dict(player_entities[0].get("collider") or {}):
                issues.append(_issue("error", "player_has_no_collider", "The default player needs collision."))
            elif requires_character and str(dict(player_entities[0].get("render") or {}).get("skin_binding") or "") not in {
                STARTER_SKIN_RUNTIME_ID, DEFAULT_CHARACTER_SKIN_ID,
            }:
                issues.append(_issue(
                    "error", "player_has_no_runtime_skin",
                    "The default player's mesh is not connected to its runtime Skin Binding.",
                ))
            elif requires_character and str(runtime.get("default_character_id") or "") != DEFAULT_CHARACTER_ID:
                issues.append(_issue(
                    "error", "default_character_not_john",
                    "The default player's production character is not John.",
                ))
            if not any(item.get("role") == "walkable_surface" and item.get("collider") for item in entities):
                issues.append(_issue("error", "missing_walkable_surface", "The entry Level needs a collidable walkable surface."))
            runtime_operations = {
                str(row.get("operation") or "") for row in runtime.get("tick") or () if isinstance(row, Mapping)
            }
            if recipe is not None:
                contract = _template_contract(recipe)
                entity_roles = {str(item.get("role") or "") for item in entities}
                entity_names = {str(item.get("name") or "") for item in entities}
                missing_template_actions = sorted(set(contract["required_actions"]) - input_action_names)
                missing_template_roles = sorted(set(contract["required_entity_roles"]) - entity_roles)
                missing_template_operations = sorted(set(contract["required_operations"]) - runtime_operations)
                invalid_operation_targets: list[str] = []
                for row in runtime.get("tick") or ():
                    if not isinstance(row, Mapping):
                        continue
                    operation = str(row.get("operation") or "")
                    arguments = list(row.get("arguments") or ())
                    for argument_index in _template_operation_entity_arguments(operation):
                        target = str(arguments[argument_index]) if argument_index < len(arguments) else ""
                        if not target or target not in entity_names:
                            invalid_operation_targets.append(
                                f"{operation}[{argument_index}]={target or '<missing>'}"
                            )
                default_state_mismatches = _template_default_state_mismatches(runtime, contract["default_state"])
                player = player_entities[0] if player_entities else {}
                controller = dict(player.get("character_controller") or {})
                expected_camera = recipe.camera_mode
                expected_movement = recipe.movement_mode
                active_camera = next((item for item in entities if dict(item.get("camera") or {}).get("active")), {})
                actual_camera = str(controller.get("camera_mode") or dict(active_camera.get("camera") or {}).get("mode") or "")
                actual_movement = str(
                    controller.get("movement_mode") or (recipe.movement_mode if not requires_character else "")
                )
                if missing_template_actions:
                    issues.append(_issue(
                        "error", "missing_template_actions",
                        f"{recipe.display_name} is missing input actions: " + ", ".join(missing_template_actions),
                    ))
                if missing_template_roles:
                    issues.append(_issue(
                        "error", "missing_template_scene_roles",
                        f"{recipe.display_name} is missing scene roles: " + ", ".join(missing_template_roles),
                    ))
                if missing_template_operations:
                    issues.append(_issue(
                        "error", "missing_template_operations",
                        f"{recipe.display_name} is missing native operations: "
                        + ", ".join(missing_template_operations),
                    ))
                if invalid_operation_targets:
                    issues.append(_issue(
                        "error", "invalid_template_operation_target",
                        f"{recipe.display_name} has dangling native operation targets: "
                        + ", ".join(sorted(invalid_operation_targets)),
                    ))
                if default_state_mismatches:
                    issues.append(_issue(
                        "warning", "template_default_state_modified",
                        f"{recipe.display_name} no longer matches its generated default state: "
                        + ", ".join(default_state_mismatches),
                    ))
                if actual_camera != expected_camera:
                    issues.append(_issue(
                        "error", "incorrect_template_camera",
                        f"{recipe.display_name} requires camera mode '{expected_camera}', not '{actual_camera}'.",
                    ))
                if actual_movement != expected_movement:
                    issues.append(_issue(
                        "error", "incorrect_template_movement",
                        f"{recipe.display_name} requires movement mode '{expected_movement}', not '{actual_movement}'.",
                    ))
                template_validation = {
                    **contract,
                    "actions_present": not missing_template_actions,
                    "scene_roles_present": not missing_template_roles,
                    "operations_present": not missing_template_operations,
                    "operation_targets_resolve": not invalid_operation_targets,
                    "default_state_matches": not default_state_mismatches,
                    "camera_matches": actual_camera == expected_camera,
                    "movement_matches": actual_movement == expected_movement,
                }
                native_runtime_pending = template_family in {"virtual_reality", "handheld_ar"}
                if native_runtime_pending:
                    issues.append(_issue(
                        "error", "template_native_runtime_pending",
                        f"{recipe.display_name} authoring defaults are present, but its device-backed "
                        f"{recipe.movement_mode.upper()} runtime is not implemented yet.",
                    ))
            if requires_character and not runtime.get("tick"):
                issues.append(_issue("error", "missing_player_control", "The entry Level needs a runtime player-control graph."))
            if template_family == "vehicle":
                missing_vehicle_runtime = sorted(
                    {"vehicle.drive", "vehicle.suspension", "camera.follow"} - runtime_operations
                )
                if missing_vehicle_runtime:
                    issues.append(_issue(
                        "error", "incomplete_vehicle_runtime",
                        "The Vehicle template is missing native operations: " + ", ".join(missing_vehicle_runtime),
                    ))
            if template_family == "virtual_reality":
                missing_xr_fallback = sorted({"xr.teleport", "xr.grab", "camera.follow"} - runtime_operations)
                if missing_xr_fallback:
                    issues.append(_issue(
                        "error", "incomplete_xr_fallback_runtime",
                        "The VR template is missing fallback operations: " + ", ".join(missing_xr_fallback),
                    ))
            if template_family == "handheld_ar":
                missing_ar_fallback = sorted({"ar.place", "ar.reset_session", "camera.follow"} - runtime_operations)
                if missing_ar_fallback:
                    issues.append(_issue(
                        "error", "incomplete_ar_fallback_runtime",
                        "The AR template is missing fallback operations: " + ", ".join(missing_ar_fallback),
                    ))
            if recipe is not None and (recipe.template_id, recipe.variant_id) == ("first_person", "arena_shooter"):
                missing_arena_runtime = sorted({
                    "combat.weapon_state", "combat.weapon_inventory", "combat.weapon_pickup", "combat.fire_projectile",
                    "gameplay.proximity_interactions", "gameplay.arena_match", "gameplay.player_respawn",
                    "ai.chase", "ai.navigate_to", "ai.melee_attack", "ai.perception",
                    "ai.evaluate_environment_query", "ai.move_to_environment_query",
                    "ai.ranged_attack", "ai.respawn_enemy",
                } - runtime_operations)
                if missing_arena_runtime:
                    issues.append(_issue(
                        "error", "incomplete_arena_combat_runtime",
                        "Arena Shooter is missing native operations: " + ", ".join(missing_arena_runtime),
                    ))
            if recipe is not None and (recipe.template_id, recipe.variant_id) == ("top_down", "twin_stick"):
                missing_twin_stick_runtime = sorted({
                    "character.aim", "combat.fire_projectile", "ai.chase",
                } - runtime_operations)
                if missing_twin_stick_runtime:
                    issues.append(_issue(
                        "error", "incomplete_twin_stick_runtime",
                        "Twin Stick is missing native operations: " + ", ".join(missing_twin_stick_runtime),
                    ))
            if recipe is not None and (recipe.template_id, recipe.variant_id) == ("first_person", "survival_horror"):
                missing_survival_runtime = sorted({
                    "survival.stamina", "light.toggle", "interaction.automatic_doors",
                    "ai.perception", "ai.evaluate_behavior", "ai.guard_behavior",
                } - runtime_operations)
                if missing_survival_runtime:
                    issues.append(_issue(
                        "error", "incomplete_survival_horror_runtime",
                        "Survival Horror is missing native operations: " + ", ".join(missing_survival_runtime),
                    ))
            if recipe is not None and (recipe.template_id, recipe.variant_id) == ("fighting", "versus"):
                missing_fighting_runtime = sorted({
                    "fighting.versus", "camera.frame_pair",
                } - runtime_operations)
                if missing_fighting_runtime:
                    issues.append(_issue(
                        "error", "incomplete_fighting_runtime",
                        "Fighting Versus is missing native operations: " + ", ".join(missing_fighting_runtime),
                    ))
            if recipe is not None and (recipe.template_id, recipe.variant_id) == ("third_person", "combat"):
                missing_third_person_combat = sorted({
                    "combat.target_lock", "combat.melee_combo", "combat.dodge",
                    "ai.chase", "ai.melee_attack",
                } - runtime_operations)
                if missing_third_person_combat:
                    issues.append(_issue(
                        "error", "incomplete_third_person_combat_runtime",
                        "Third Person Combat is missing native operations: "
                        + ", ".join(missing_third_person_combat),
                    ))
            if recipe is not None and (recipe.template_id, recipe.variant_id) == ("third_person", "platforming"):
                missing_platforming_runtime = sorted({
                    "character.dash", "character.wall_jump",
                } - runtime_operations)
                if missing_platforming_runtime:
                    issues.append(_issue(
                        "error", "incomplete_third_person_platforming_runtime",
                        "Third Person Platforming is missing native operations: "
                        + ", ".join(missing_platforming_runtime),
                    ))
            if recipe is not None and (recipe.template_id, recipe.variant_id) in {
                ("third_person", "side_scroller"),
                ("side_scroller", "platformer"),
                ("pixel_platformer", "8bit"),
            }:
                missing_side_scroller_runtime = sorted({
                    "gameplay.collect_pickups", "platform.drop_through",
                } - runtime_operations)
                if recipe.template_id != "third_person":
                    missing_side_scroller_runtime.extend(sorted({
                        "character.dash", "character.wall_jump",
                    } - runtime_operations))
                if missing_side_scroller_runtime:
                    issues.append(_issue(
                        "error", "incomplete_side_scroller_runtime",
                        "Side Scroller is missing native operations: "
                        + ", ".join(missing_side_scroller_runtime),
                    ))
            if recipe is not None and (recipe.template_id, recipe.variant_id) == ("top_down", "none"):
                missing_top_down_runtime = sorted({"navigation.click_move"} - runtime_operations)
                if missing_top_down_runtime:
                    issues.append(_issue(
                        "error", "incomplete_top_down_runtime",
                        "Top Down is missing native operations: " + ", ".join(missing_top_down_runtime),
                    ))
            if recipe is not None and (recipe.template_id, recipe.variant_id) == ("top_down", "strategy"):
                missing_strategy_runtime = sorted({
                    "strategy.select_units", "strategy.control_groups", "strategy.command_move",
                    "strategy.camera_zoom",
                } - runtime_operations)
                if missing_strategy_runtime:
                    issues.append(_issue(
                        "error", "incomplete_top_down_strategy_runtime",
                        "Top Down Strategy is missing native operations: " + ", ".join(missing_strategy_runtime),
                    ))
            required_camera_operation = (
                "camera.frame_pair" if recipe is not None and
                (recipe.template_id, recipe.variant_id) == ("fighting", "versus") else "camera.follow"
            )
            required_locomotion = {"character.move", "character.jump", required_camera_operation}
            required_locomotion.add("animation.locomotion")
            missing_locomotion = sorted(required_locomotion - runtime_operations) if requires_character else []
            if missing_locomotion:
                issues.append(_issue(
                    "error", "incomplete_locomotion_runtime",
                    "The entry Level is missing locomotion operations: " + ", ".join(missing_locomotion),
                ))
            input_bindings = dict(runtime.get("input_bindings") or {})
            required_actions = {"jump", "crouch", "crawl", "walk", "sprint", "melee"} if requires_character else set()
            if recipe is not None and (recipe.template_id, recipe.variant_id) == ("first_person", "survival_horror"):
                required_actions.discard("melee")
            if recipe is not None and (recipe.template_id, recipe.variant_id) == ("fighting", "versus"):
                required_actions = {"jump", "attack", "guard", "throw"}
            if recipe is not None and recipe.template_id == "vehicle":
                required_actions = {"throttle", "brake", "steer", "handbrake", "reset_vehicle"}
                if recipe.variant_id == "none":
                    required_actions.add("headlights")
            if recipe is not None and recipe.template_id == "virtual_reality":
                required_actions = {"teleport", "grab"}
            if recipe is not None and recipe.template_id == "handheld_ar":
                required_actions = {"place_object", "reset_ar_session"}
            missing_actions = sorted(required_actions - set(input_bindings))
            if missing_actions:
                issues.append(_issue(
                    "error", "incomplete_default_actions",
                    "The entry Level is missing default actions: " + ", ".join(missing_actions),
                ))
            motion_frames = list(dict(runtime.get("motion_database") or {}).get("frames") or ())
            motion_clips = {str(row.get("clip_id") or "") for row in motion_frames if isinstance(row, Mapping)}
            required_motion = {
                "tc_idle", "tc_walk", "tc_run", "tc_sprint", "tc_crouch_idle",
                "tc_crouch_walk", "tc_crawl_idle", "tc_crawl_walk",
                "tc_crouch_left", "tc_crouch_right", "tc_crawl_left", "tc_crawl_right",
                "tc_jump_start", "tc_jump_loop", "tc_land",
            }
            missing_motion = sorted(required_motion - motion_clips) if requires_character else []
            if missing_motion:
                issues.append(_issue(
                    "error", "incomplete_motion_matching_database",
                    "The default motion-matching database is missing: " + ", ".join(missing_motion),
                ))
            try:
                compiled = compile_tcscene_for_runtime(
                    level_record.source_path,
                    self.project_root / ".tech_connector" / "template_validation" / f"{level_record.asset_id}.tcruntime",
                )
                runtime_receipt = compiled.to_dict()
                issues.extend(_issue("warning", "runtime_compile_warning", message) for message in compiled.warnings)
            except Exception as exc:
                issues.append(_issue("error", "runtime_compile_failed", f"The entry Level could not compile: {exc}"))

        build_plan: dict[str, Any] = {}
        if build_profile_asset_id:
            try:
                planned_build = plan_build_profile(
                    self.database, self._properties(build_profile_asset_id, "tc.build_profile")
                )
                build_plan = planned_build.to_dict()
                issues.extend(asdict(item) for item in planned_build.diagnostics)
            except (KeyError, ValueError) as exc:
                issues.append(_issue("error", "invalid_build_profile", str(exc)))

        ready = not any(item.get("severity") == "error" for item in issues)
        return {
            "schema": PLAY_READINESS_SCHEMA,
            "ready_to_play": ready,
            "ruleset_asset_id": str(ruleset_asset_id),
            "build_profile_asset_id": str(build_profile_asset_id),
            "entry_level_asset_id": str(rules.get("default_level") or ""),
            "issues": issues,
            "runtime_compile": runtime_receipt,
            "build_plan": build_plan,
            "template_validation": template_validation,
            "checks": {
                "asset_references": all(records.values()),
                "input_conflicts": not any(item.get("code") == "binding_conflict" for item in issues),
                "runtime_compiles": bool(runtime_receipt),
                "default_actions_bound": not any(item.get("code") == "incomplete_default_actions" for item in issues),
                "motion_matching_ready": not any(item.get("code") == "incomplete_motion_matching_database" for item in issues),
                "package_dependency_closure": bool(build_plan.get("asset_ids")),
                "template_defaults_match": bool(template_validation) and all(
                    template_validation.get(key) for key in (
                        "actions_present", "scene_roles_present", "operations_present",
                        "operation_targets_resolve",
                        "default_state_matches",
                        "camera_matches", "movement_matches",
                    )
                ),
            },
        }

    def _author_level(
        self,
        level_asset_id: str,
        recipe: GameTemplateVariant,
        visual_style: str,
        player_prefab_id: str,
        input_map_id: str,
        locomotion_controller_id: str,
        physics_scene_id: str,
        character: StarterCharacterReceipt,
        quality: GameQualityProfile,
        *,
        behavior_tree_asset_id: str = "",
        blackboard_asset_id: str = "",
        environment_query_asset_id: str = "",
    ) -> None:
        record = self.database.asset(level_asset_id)
        if record is None:
            raise KeyError(level_asset_id)
        document, blobs = load_federated_scene(record.source_path)
        presentation = create_presentation_profile(
            f"{recipe.template_id}_{recipe.variant_id}_presentation", visual_style,
            dimensionality=recipe.dimensionality,
            overrides={"metadata": {"quality_profile": quality.profile_id}},
        )
        presentation_plan = compile_presentation_plan(
            presentation, viewport_size=(quality.output_width, quality.output_height),
        )
        presentation_plan["quality_profile"] = quality.to_dict()
        presentation_validation = validate_presentation_profile(presentation)
        experience = create_game_experience_profile(
            f"{recipe.template_id}_{recipe.variant_id}_experience", recipe.game_types,
        )
        experience.presentation = presentation
        attach_game_experience(document, experience)
        document.metadata["presentation_profile"] = presentation.to_dict()
        document.metadata["presentation_compile_plan"] = presentation_plan
        document.metadata["presentation_validation"] = presentation_validation
        document.metadata["template_source"] = {
            "schema": GAME_TEMPLATE_SCHEMA, "template_id": recipe.template_id,
            "variant_id": recipe.variant_id, "catalog_version": 1,
        }
        character_blobs = StarterCharacterService(self.project_root, self.database, self.registry).attach_to_level(
            document, character,
        )
        blobs.update(character_blobs)
        document.metadata["starter_character"] = character.to_dict()
        runtime_world = _runtime_world(
            recipe, visual_style, locomotion_controller_id, character, quality,
        )
        if behavior_tree_asset_id:
            behavior = self._properties(behavior_tree_asset_id, "tc.behavior_tree")
            runtime_world["behavior_trees"] = [{
                "id": "StalkerDecision", "actor": "Stalker",
                "root": str(behavior.get("root_node_id") or "root"),
                "nodes": deepcopy(list(behavior.get("nodes") or ())),
                "source_asset_id": behavior_tree_asset_id,
                "blackboard_asset_id": str(behavior.get("blackboard_asset_id") or blackboard_asset_id),
            }]
            document.metadata["runtime_ai_assets"] = {
                "behavior_tree_asset_id": behavior_tree_asset_id,
                "blackboard_asset_id": blackboard_asset_id,
            }
        if environment_query_asset_id:
            query = self._properties(environment_query_asset_id, "tc.environment_query")
            runtime_world["environment_queries"] = [{
                "id": "ArenaCoverQuery",
                "actor": str(query.get("actor") or "ArenaRangedEnemy"),
                "target": str(query.get("target") or "Player"),
                "result_mode": str(query.get("result_mode") or "best"),
                "generators": deepcopy(list(query.get("generators") or ())),
                "tests": deepcopy(list(query.get("tests") or ())),
                "source_asset_id": environment_query_asset_id,
            }]
            document.metadata.setdefault("runtime_ai_assets", {})[
                "environment_query_asset_id"
            ] = environment_query_asset_id
        runtime_world["motion_database"] = build_starter_motion_database(document)
        document.metadata["runtime_world"] = runtime_world
        if recipe.template_id not in {"blank", "vehicle", "virtual_reality", "handheld_ar"}:
            default_character = attach_default_character(document, self.project_root)
            blobs.update(default_character["blobs"])
        save_federated_scene(record.source_path, document, blobs=blobs)
        self.database.register_asset(
            record.source_path, record.asset_type, asset_id=record.asset_id, metadata=record.metadata,
            dependencies=[
                (player_prefab_id, "default_player"), (input_map_id, "input_map"),
                (locomotion_controller_id, "locomotion_controller"),
                (character.skeleton_asset_id, "skeleton"),
                (character.skeletal_mesh_asset_id, "skeletal_mesh"),
                (character.skin_binding_asset_id, "skin_binding"),
                (character.material_asset_id, "character_material"),
                (character.texture_asset_id, "character_texture"),
                (character.ik_rig_asset_id, "ik_rig"),
                (character.control_rig_asset_id, "control_rig"),
                (character.physics_asset_id, "character_physics"),
                (physics_scene_id, "physics_scene"),
                *(([(behavior_tree_asset_id, "behavior_tree")]
                   if behavior_tree_asset_id else [])),
                *(([(blackboard_asset_id, "blackboard")]
                   if blackboard_asset_id else [])),
                *(([(environment_query_asset_id, "environment_query")]
                   if environment_query_asset_id else [])),
            ],
        )

    def _properties(self, asset_id: str, expected_type: str) -> dict[str, Any]:
        import json

        record = self.database.asset(str(asset_id))
        if record is None or record.asset_type != expected_type:
            raise KeyError(f"Expected {expected_type} asset: {asset_id}")
        payload = json.loads(record.source_path.read_text(encoding="utf-8"))
        return dict(payload.get("properties") or {})

    def _rollback(self, created_asset_ids: list[str]) -> None:
        for asset_id in reversed(created_asset_ids):
            if self.database.asset(asset_id) is None:
                continue
            try:
                self.operations.delete_asset(asset_id, _record_undo=False)
            except Exception:
                # Preserve the original generation exception. Reverse dependency
                # order normally makes every generated asset removable.
                pass


def _input_properties(recipe: GameTemplateVariant) -> dict[str, Any]:
    context = [{"id": "Gameplay", "priority": 0, "enabled": True}]

    def binding(
        key: str, *, device: str = "keyboard_mouse", scale: float = 1.0, binding_context: str = "Gameplay",
        player_slot: int = 0,
    ) -> dict[str, Any]:
        return {
            "context": binding_context, "device": device, "key": key, "scale": scale,
            "consume": True, "player_slot": max(0, int(player_slot)),
        }

    actions: dict[str, dict[str, Any]] = {
        "Move": {"value_type": "axis2d", "bindings": [
            binding("W"), binding("S", scale=-1.0), binding("A", scale=-1.0), binding("D"),
            binding("LeftStick", device="gamepad"),
        ]},
        "Look": {"value_type": "axis2d", "bindings": [
            binding("MouseDelta"), binding("RightStick", device="gamepad"),
        ]},
        "Jump": {"value_type": "button", "bindings": [binding("Space"), binding("GamepadSouth", device="gamepad")]},
        "Crouch": {"value_type": "button", "bindings": [binding("C"), binding("LeftStickPress", device="gamepad")]},
        "Crawl": {"value_type": "button", "bindings": [binding("V"), binding("RightStickPress", device="gamepad")]},
        "Walk": {"value_type": "button", "bindings": [binding("LeftControl")]},
        "Sprint": {"value_type": "button", "bindings": [binding("LeftShift"), binding("LeftBumper", device="gamepad")]},
        "Melee": {"value_type": "button", "bindings": [binding("F"), binding("RightBumper", device="gamepad")]},
        "Pause": {"value_type": "button", "bindings": [binding("Escape"), binding("GamepadStart", device="gamepad")]},
    }
    if recipe.template_id in {"first_person", "third_person", "fighting"}:
        actions.update({
            "PrimaryAction": {"value_type": "button", "bindings": [binding("MouseLeft"), binding("RightTrigger", device="gamepad")]},
            "SecondaryAction": {"value_type": "button", "bindings": [binding("MouseRight"), binding("LeftTrigger", device="gamepad")]},
        })
    if recipe.template_id == "first_person":
        actions["Reload"] = {"value_type": "button", "bindings": [binding("R"), binding("GamepadWest", device="gamepad")]}
    if recipe.template_id == "fighting":
        for action in ("Crouch", "Crawl", "Walk", "Sprint", "Melee"):
            actions.pop(action, None)
        actions.update({
            "Guard": {"value_type": "button", "bindings": [binding("LeftShift"), binding("LeftBumper", device="gamepad")]},
            "Throw": {"value_type": "button", "bindings": [binding("E"), binding("RightBumper", device="gamepad")]},
            "Player2Move": {"value_type": "axis1d", "bindings": [
                binding("J", scale=-1.0, binding_context="Player2", player_slot=1),
                binding("L", binding_context="Player2", player_slot=1),
                binding("LeftStickX", device="gamepad", binding_context="Player2", player_slot=1),
            ]},
            "Player2Jump": {"value_type": "button", "bindings": [
                binding("I", binding_context="Player2", player_slot=1),
                binding("GamepadSouth", device="gamepad", binding_context="Player2", player_slot=1),
            ]},
            "Player2Attack": {"value_type": "button", "bindings": [
                binding("U", binding_context="Player2", player_slot=1),
                binding("RightTrigger", device="gamepad", binding_context="Player2", player_slot=1),
            ]},
            "Player2Guard": {"value_type": "button", "bindings": [
                binding("O", binding_context="Player2", player_slot=1),
                binding("LeftBumper", device="gamepad", binding_context="Player2", player_slot=1),
            ]},
            "Player2Throw": {"value_type": "button", "bindings": [
                binding("P", binding_context="Player2", player_slot=1),
                binding("RightBumper", device="gamepad", binding_context="Player2", player_slot=1),
            ]},
        })
        context.append({"id": "Player2", "priority": 20, "enabled": True, "player_slot": 1})
    variant_actions: dict[tuple[str, str], dict[str, tuple[str, str, str]]] = {
        ("first_person", "arena_shooter"): {
            "Fire": ("button", "MouseLeft", "RightTrigger"), "Aim": ("button", "MouseRight", "LeftTrigger"),
            "NextWeapon": ("axis1d", "MouseWheelUp", "DPadRight"),
            "PreviousWeapon": ("axis1d", "MouseWheelDown", "DPadLeft"),
        },
        ("first_person", "survival_horror"): {
            "Flashlight": ("button", "F", "DPadUp"), "Interact": ("button", "E", "GamepadWest"),
        },
        ("third_person", "combat"): {
            "Attack": ("button", "MouseLeft", "RightTrigger"),
            "TargetLock": ("button", "MouseMiddle", "RightStickPress"),
            "Dodge": ("button", "LeftAlt", "GamepadEast"),
        },
        ("third_person", "platforming"): {
            "Dash": ("button", "LeftShift", "GamepadEast"), "WallJump": ("button", "Space", "GamepadSouth"),
        },
        ("third_person", "side_scroller"): {
            "DropThrough": ("button", "S", "DPadDown"), "Interact": ("button", "E", "GamepadWest"),
        },
        ("side_scroller", "platformer"): {
            "Dash": ("button", "LeftShift", "GamepadEast"),
            "WallJump": ("button", "Space", "GamepadSouth"),
            "DropThrough": ("button", "S", "DPadDown"),
        },
        ("pixel_platformer", "8bit"): {
            "Dash": ("button", "LeftShift", "GamepadEast"),
            "WallJump": ("button", "Space", "GamepadSouth"),
            "DropThrough": ("button", "S", "DPadDown"),
        },
        ("fighting", "versus"): {
            "Attack": ("button", "MouseLeft", "RightTrigger"),
            "Guard": ("button", "LeftShift", "LeftBumper"),
            "Throw": ("button", "E", "RightBumper"),
        },
        ("top_down", "none"): {"ClickMove": ("button", "MouseLeft", "GamepadSouth")},
        ("top_down", "strategy"): {
            "Select": ("button", "MouseLeft", "GamepadSouth"),
            "CommandMove": ("button", "MouseRight", "RightTrigger"),
            "CameraZoom": ("axis1d", "MouseWheel", "RightStickY"),
        },
        ("top_down", "twin_stick"): {
            "Aim": ("axis2d", "MousePosition", "RightStick"), "Fire": ("button", "MouseLeft", "RightTrigger"),
        },
        ("vehicle", "none"): {
            "Throttle": ("axis1d", "W", "RightTrigger"), "Brake": ("axis1d", "S", "LeftTrigger"),
            "Steer": ("axis1d", "A", "LeftStickX"), "Handbrake": ("button", "Space", "GamepadSouth"),
            "Headlights": ("button", "L", "DPadUp"), "ResetVehicle": ("button", "Backspace", "GamepadWest"),
        },
        ("vehicle", "time_trial"): {
            "Throttle": ("axis1d", "W", "RightTrigger"), "Brake": ("axis1d", "S", "LeftTrigger"),
            "Steer": ("axis1d", "A", "LeftStickX"), "Handbrake": ("button", "Space", "GamepadSouth"),
            "ResetVehicle": ("button", "Backspace", "GamepadWest"),
        },
        ("vehicle", "offroad"): {
            "Throttle": ("axis1d", "W", "RightTrigger"), "Brake": ("axis1d", "S", "LeftTrigger"),
            "Steer": ("axis1d", "A", "LeftStickX"), "Handbrake": ("button", "Space", "GamepadSouth"),
            "ResetVehicle": ("button", "Backspace", "GamepadWest"),
        },
        ("virtual_reality", "standard"): {
            "Teleport": ("button", "RightTrigger", "GamepadSouth"),
            "GrabLeft": ("axis1d", "LeftGrip", "LeftTrigger"), "GrabRight": ("axis1d", "RightGrip", "RightTrigger"),
        },
        ("handheld_ar", "standard"): {
            "PlaceObject": ("button", "Touch1", "GamepadSouth"), "ResetARSession": ("button", "R", "GamepadWest"),
        },
    }
    selected_variant_actions = variant_actions.get((recipe.template_id, recipe.variant_id), {})
    if selected_variant_actions:
        context.append({"id": "TemplateVariant", "priority": 10, "enabled": True})
    for name, (value_type, keyboard_key, gamepad_key) in selected_variant_actions.items():
        actions[name] = {"value_type": value_type, "bindings": [
            binding(keyboard_key, binding_context="TemplateVariant"),
            binding(gamepad_key, device="gamepad", binding_context="TemplateVariant"),
        ]}
    if (recipe.template_id, recipe.variant_id) == ("top_down", "strategy"):
        actions.pop("Walk", None)
        actions["AssignControlGroup"] = {
            "value_type": "button",
            "bindings": [binding("LeftControl", binding_context="TemplateVariant")],
        }
        for group in range(1, 10):
            actions[f"ControlGroup{group}"] = {
                "value_type": "button",
                "bindings": [binding(str(group), binding_context="TemplateVariant")],
            }
    return {"contexts": context, "actions": actions}


def _physics_properties() -> dict[str, Any]:
    return {
        "gravity": [0.0, -9.80665, 0.0], "fixed_time_step": 1.0 / 120.0,
        "solver_iterations": 12,
        "collision_layers": {
            "WorldStatic": {"collides_with": ["Player", "WorldDynamic"]},
            "WorldDynamic": {"collides_with": ["WorldStatic", "Player", "WorldDynamic"]},
            "Player": {"collides_with": ["WorldStatic", "WorldDynamic"]},
            "Trigger": {"overlaps_with": ["Player"]},
        },
    }


def _player_entity(
    recipe: GameTemplateVariant,
    locomotion_controller_id: str = "",
    character: StarterCharacterReceipt | None = None,
) -> dict[str, Any]:
    mesh_source = character.mesh_source_path if character is not None else "builtin:capsule"
    return {
        "name": "Player", "role": "player",
        "transform": {
            "position": [0.0, 0.04, 0.0],
            "rotation": [-90.0, 0.0, 0.0] if character is not None else [0.0, 0.0, 0.0],
        },
        "render": {
            "mesh": mesh_source, "skin_binding": STARTER_SKIN_RUNTIME_ID if character is not None else "",
            "material_asset_id": character.material_asset_id if character is not None else "",
            "base_color_texture": character.texture_source_path if character is not None else "",
            "base_color": [0.12, 0.48, 0.82], "roughness": 0.42, "metallic": 0.05,
            "presentation_variant": character.presentation_variant if character is not None else "proxy",
        },
        "rigid_body": {"mass": 80.0, "dynamic": True, "continuous_collision": True, "linear_damping": 0.08},
        "collider": {"shape": "capsule", "radius": 0.35, "half_height": 0.55,
                     "half_extents": [0.35, 0.9, 0.35], "center_offset": [0.0, 0.9, 0.0],
                     "world_up": True, "layer": 4},
        "character_controller": {
            "locomotion_controller_asset_id": str(locomotion_controller_id),
            "movement_mode": recipe.movement_mode, "camera_mode": recipe.camera_mode,
            "move_speed": 7.4, "walk_speed": 2.2, "jog_speed": 4.1,
            "run_speed": 5.5, "sprint_speed": 7.4,
            "acceleration": 30.0, "deceleration": 38.0,
            "jump_impulse": 6.5, "air_control": 0.35, "step_height": 0.35,
            "slope_limit_degrees": 48.0, "coyote_time_seconds": 0.1,
            "jump_buffer_seconds": 0.12,
            "ik_rig_asset_id": character.ik_rig_asset_id if character is not None else "",
            "control_rig_asset_id": character.control_rig_asset_id if character is not None else "",
            "physics_asset_id": character.physics_asset_id if character is not None else "",
        },
    }


def _arena_cover_query_properties() -> dict[str, Any]:
    return {
        "actor": "ArenaRangedEnemy", "target": "Player", "result_mode": "best",
        "generators": [{
            "kind": "navigation_obstacle_edges", "radius": 30.0, "count": 16, "offset": 0.75,
        }],
        "tests": [
            {"kind": "reachable", "weight": 15.0, "require": True},
            {"kind": "cover", "reference": "Player", "weight": 100.0, "require": True},
            {"kind": "distance", "reference": "ArenaRangedEnemy", "ideal": 8.0, "weight": 10.0},
        ],
    }


def _stalker_behavior_nodes() -> list[dict[str, Any]]:
    return [
        {"id": "root", "kind": "selector", "children": ["chase", "investigate", "patrol"]},
        {"id": "chase", "kind": "action", "action": 3.0, "utility": 100.0,
         "conditions": [{"variable": "Stalker.target_visible", "comparison": "greater", "value": 0.5}]},
        {"id": "investigate", "kind": "action", "action": 2.0, "utility": 50.0,
         "conditions": [
             {"variable": "Stalker.has_last_known_target", "comparison": "greater", "value": 0.5},
             {"variable": "Stalker.investigation_arrived", "comparison": "less", "value": 0.5},
         ]},
        {"id": "patrol", "kind": "action", "action": 1.0, "utility": 10.0},
    ]


def _runtime_world(
    recipe: GameTemplateVariant, visual_style: str, locomotion_controller_id: str,
    character: StarterCharacterReceipt, quality: GameQualityProfile,
) -> dict[str, Any]:
    camera_position = {
        "first_person": [0.0, 1.65, 0.05], "side": [0.0, 3.0, -14.0],
        "fighting": [0.0, 3.2, -13.0], "third_person": [0.0, 4.2, -9.5],
        "top_down": [0.0, 13.0, -7.0],
    }[recipe.camera_mode]
    pixel = visual_style.casefold().startswith("pixel_")
    native_motion_preview = pixel or quality.profile_id in {"high", "cinematic"}
    toon = visual_style.casefold() in {"toon", "vector_flat", "hand_painted", "low_poly", "retro_3d"}
    world = {
        "hud_text": f"{recipe.display_name} — WASD walk, Shift run/sprint, mouse drag camera, Space jump, C crouch, V prone, F melee",
        "input_bindings": {
            "move_right": "D", "move_left": "A", "move_forward": "W", "move_backward": "S",
            "jump": "SPACE", "crouch": "C", "crawl": "V", "walk": "CTRL",
            "sprint": "SHIFT", "melee": "F",
        },
        "save_slot": f"{recipe.template_id}_{recipe.variant_id}_autosave",
        "locomotion_controller_asset_id": str(locomotion_controller_id),
        "rendering": {
            "upscaler": "native" if native_motion_preview else "tc_temporal",
            "quality": "native" if native_motion_preview else {
                "cinematic": "quality", "high": "quality", "balanced": "balanced",
                "performance": "performance", "low_spec": "ultra_performance", "retro": "native",
            }[quality.profile_id],
            "quality_profile": quality.profile_id,
            "scalability": quality.scalability,
            "output_width": 320 if visual_style == "pixel_8bit" else quality.output_width,
            "output_height": 180 if visual_style == "pixel_8bit" else quality.output_height,
            "sharpness": 0.0 if pixel else 0.18, "exposure": 1.05,
            "lighting_model": "toon" if toon else "stylized_pbr",
            "global_illumination": "probe", "dynamic_diffuse_gi": not pixel,
            "sky_color": [0.12, 0.28, 0.58], "ground_color": [0.035, 0.05, 0.075],
            "atmosphere_enabled": not pixel, "target_frame_ms": quality.target_frame_ms,
        },
        "simulation": {
            "domain": "everyday", "meters_per_world_unit": 1.0,
            "gravity_meters_per_second_squared": [0.0, -9.80665, 0.0],
            "fixed_timestep_seconds": 1.0 / 120.0, "maximum_substeps": 8,
            "floor_enabled": False, "contact_solver_iterations": 6,
        },
        "entities": [
            _player_entity(recipe, locomotion_controller_id, character),
            {
                "name": "Ground", "role": "walkable_surface",
                "transform": {"position": [0.0, -0.5, 2.0], "scale": [96.0, 1.0, 96.0]},
                "render": {"mesh": "builtin:cube", "base_color": [0.12, 0.16, 0.2], "roughness": 0.82},
                "collider": {"shape": "box", "half_extents": [0.5, 0.5, 0.5], "layer": 1},
            },
            {
                "name": "Ramp", "role": "walkable_surface",
                "transform": {"position": [4.0, 0.25, 3.5], "rotation": [0.0, 0.0, -12.0], "scale": [4.0, 0.5, 3.0]},
                "render": {"mesh": "builtin:cube", "base_color": [0.24, 0.34, 0.42], "roughness": 0.7},
                # Collider extents are local to the unit cube and are scaled by
                # the transform in the runtime. Supplying final world extents
                # here scaled the ramp twice and collapsed follow cameras whose
                # look ray then started inside the oversized collider.
                "collider": {"shape": "box", "half_extents": [0.5, 0.5, 0.5], "layer": 1},
            },
            {
                "name": "PhysicsCube", "role": "interactive_prop",
                "transform": {"position": [-3.0, 1.25, 3.0]},
                "render": {"mesh": "builtin:cube", "base_color": [0.92, 0.34, 0.08], "roughness": 0.46},
                "rigid_body": {"mass": 12.0, "dynamic": True, "continuous_collision": True},
                "collider": {"shape": "box", "half_extents": [0.5, 0.5, 0.5], "layer": 2},
            },
            {
                "name": "KillVolume", "role": "reset_volume",
                "transform": {"position": [0.0, -8.0, 0.0]},
                "collider": {"shape": "box", "half_extents": [30.0, 1.0, 30.0], "trigger": True, "layer": 8},
            },
            {
                "name": "RuntimeCamera", "role": "player_camera",
                "transform": {"position": camera_position},
                "camera": {"active": True, "field_of_view": 58.0, "look_at": [0.0, 1.0, 2.0], "mode": recipe.camera_mode},
            },
            {
                "name": "Sun", "role": "directional_light",
                "light": {"direction": [-0.35, -1.0, 0.65], "color": [1.0, 0.96, 0.88], "intensity": 5.5, "casts_shadow": True},
            },
        ],
        "begin_play": [
            {"node_id": "template_ready", "operation": "event.emit", "arguments": ["TemplateReady"]},
            {"node_id": "locomotion_idle", "operation": "animation.play", "arguments": ["tc_idle", "restart"]},
        ],
        "tick": [
            {"node_id": "player_move", "operation": "character.move", "arguments": [
                "Player", 7.4, 30.0, 38.0, 0.35, recipe.movement_mode,
                0.25 if recipe.movement_mode != "plane_2d" else 0.0, 0.25, 45.0,
            ]},
            {"node_id": "player_jump", "operation": "character.jump", "arguments": ["Player", 6.5, 0.1, 0.12]},
            {"node_id": "locomotion_animation", "operation": "animation.locomotion", "arguments": [
                "Player", "tc_idle", "tc_walk", "tc_walk_forward_right", "tc_walk_right",
                "tc_walk_backward_right", "tc_walk_backward", "tc_walk_backward_left", "tc_walk_left",
                "tc_walk_forward_left", "tc_run", "tc_jump_loop", "tc_land", 0.15, 2.4, 0.22,
                "tc_crouch_idle", "tc_crouch_walk", "tc_crawl_idle", "tc_crawl_walk",
                "tc_jump_start", "tc_fall",
                "tc_run_forward_right", "tc_run_right", "tc_run_backward_right", "tc_run_backward",
                "tc_run_backward_left", "tc_run_left", "tc_run_forward_left",
                "tc_sprint", 6.25, "tc_melee",
                "tc_crouch_forward_right", "tc_crouch_right", "tc_crouch_backward_right",
                "tc_crouch_backward", "tc_crouch_backward_left", "tc_crouch_left",
                "tc_crouch_forward_left",
                "tc_crawl_forward_right", "tc_crawl_right", "tc_crawl_backward_right",
                "tc_crawl_backward", "tc_crawl_backward_left", "tc_crawl_left",
                "tc_crawl_forward_left",
            ]},
            {"node_id": "camera_follow", "operation": "camera.follow", "arguments": [
                "RuntimeCamera", "Player", *({
                    "first_person": [0.0, 0.7, 0.05], "side": [0.0, 2.2, -12.0],
                    "fighting": [0.0, 2.4, -11.0], "third_person": [0.0, 1.8, -4.2],
                    "top_down": [0.0, 12.0, -6.0],
                }[recipe.camera_mode]), 1.0, 5.0 if recipe.camera_mode == "first_person" else 0.0, 14.0,
            ]},
        ],
    }
    _apply_template_variant_defaults(world, recipe)
    if recipe.movement_mode == "plane_2d":
        world["movement_constraints"] = {"player": "Player", "locked_axis": "z", "plane_origin": 0.0}
    return world


def _template_contract(recipe: GameTemplateVariant) -> dict[str, Any]:
    key = (recipe.template_id, recipe.variant_id)
    base_actions: tuple[str, ...] = ()
    base_roles: tuple[str, ...] = ()
    base_operations: tuple[str, ...] = ()
    if recipe.template_id == "blank":
        base_roles = ("walkable_surface", "player_camera", "directional_light")
    elif recipe.template_id == "vehicle":
        base_roles = ("player_vehicle", "player_camera", "walkable_surface")
        base_operations = ("vehicle.drive", "vehicle.suspension", "camera.follow")
    elif recipe.template_id == "virtual_reality":
        base_roles = ("xr_origin", "player_camera", "walkable_surface")
        base_operations = ("xr.teleport", "xr.grab", "camera.follow")
    elif recipe.template_id == "handheld_ar":
        base_roles = ("ar_session", "player_camera", "walkable_surface")
        base_operations = ("ar.place", "ar.reset_session", "camera.follow")
    else:
        base_actions = ("Move", "Look", "Jump")
        base_roles = ("player", "player_camera", "walkable_surface")
        base_operations = (
            "character.move", "character.jump", "animation.locomotion",
            "camera.frame_pair" if recipe.camera_mode == "fighting" else "camera.follow",
        )
    requirements: dict[
        tuple[str, str], tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]
    ] = {
        ("first_person", "arena_shooter"): (
            ("Fire", "Aim", "Reload"), ("enemy", "weapon_pickup", "jump_pad", "player_spawn"),
            ("combat.weapon_state", "combat.weapon_inventory", "combat.weapon_pickup", "combat.fire_projectile",
            "gameplay.proximity_interactions", "gameplay.arena_match", "gameplay.player_respawn",
            "ai.chase", "ai.navigate_to", "ai.melee_attack", "ai.perception",
            "ai.evaluate_environment_query", "ai.move_to_environment_query",
            "ai.ranged_attack", "ai.respawn_enemy"),
        ),
        ("first_person", "survival_horror"): (
            ("Flashlight", "Interact", "Sprint"),
            ("flashlight", "automatic_door", "enemy", "navigation_obstacle"),
            ("survival.stamina", "light.toggle", "interaction.automatic_doors",
             "ai.perception", "ai.evaluate_behavior", "ai.guard_behavior"),
        ),
        ("third_person", "combat"): (
            ("Attack", "TargetLock", "Dodge"), ("enemy",),
            ("combat.target_lock", "combat.melee_combo", "combat.dodge", "ai.chase", "ai.melee_attack"),
        ),
        ("third_person", "platforming"): (
            ("Dash", "WallJump"), ("platforming_obstacle",), ("character.dash", "character.wall_jump"),
        ),
        ("third_person", "side_scroller"): (
            ("DropThrough", "Interact"), ("pickup", "drop_through_platform", "interactable"),
            ("gameplay.collect_pickups", "platform.drop_through", "gameplay.interact_nearby"),
        ),
        ("side_scroller", "platformer"): (
            ("Dash", "WallJump", "DropThrough"),
            ("pickup", "drop_through_platform", "platforming_obstacle"),
            ("gameplay.collect_pickups", "platform.drop_through", "character.dash", "character.wall_jump"),
        ),
        ("pixel_platformer", "8bit"): (
            ("Dash", "WallJump", "DropThrough"),
            ("pickup", "drop_through_platform", "platforming_obstacle"),
            ("gameplay.collect_pickups", "platform.drop_through", "character.dash", "character.wall_jump"),
        ),
        ("fighting", "versus"): ((
            "Attack", "Guard", "Throw", "Player2Move", "Player2Jump",
            "Player2Attack", "Player2Guard", "Player2Throw",
        ), ("fighter_opponent",), ("fighting.versus",)),
        ("top_down", "none"): (
            ("ClickMove",), ("navigation_target", "navigation_obstacle"), ("navigation.click_move",),
        ),
        ("top_down", "strategy"): (
            ("Select", "CommandMove", "CameraZoom", "AssignControlGroup",
             "ControlGroup1", "ControlGroup2", "ControlGroup3", "ControlGroup4",
             "ControlGroup5", "ControlGroup6", "ControlGroup7", "ControlGroup8", "ControlGroup9"),
            ("strategy_unit", "navigation_target", "navigation_obstacle", "navigation_area", "navigation_link"),
            ("strategy.select_units", "strategy.control_groups", "strategy.command_move", "strategy.camera_zoom"),
        ),
        ("top_down", "twin_stick"): (
            ("Aim", "Fire"), ("enemy",), ("character.aim", "combat.fire_projectile", "ai.chase"),
        ),
        ("vehicle", "none"): (("Throttle", "Brake", "Steer", "Handbrake", "Headlights", "ResetVehicle"), (), ()),
        ("vehicle", "time_trial"): (
            ("Throttle", "Brake", "Steer", "Handbrake", "ResetVehicle"), ("race_checkpoint",),
            ("race.time_trial",),
        ),
        ("vehicle", "offroad"): (
            ("Throttle", "Brake", "Steer", "Handbrake", "ResetVehicle"), ("offroad_obstacle",), (),
        ),
        ("virtual_reality", "standard"): (("Teleport", "GrabLeft", "GrabRight"), ("grabbable",), ()),
        ("handheld_ar", "standard"): (("PlaceObject", "ResetARSession"), ("ar_placeable",), ()),
    }
    variant_actions, variant_roles, variant_operations = requirements.get(key, ((), (), ()))
    actions = tuple(dict.fromkeys((*base_actions, *variant_actions)))
    roles = tuple(dict.fromkeys((*base_roles, *variant_roles)))
    operations = tuple(dict.fromkeys((*base_operations, *variant_operations)))
    runtime_status = "scaffolded" if actions or roles else "playable"
    if recipe.template_id == "blank":
        runtime_status = "playable"
    elif recipe.template_id == "vehicle":
        runtime_status = "playable_core"
    elif recipe.template_id in {"virtual_reality", "handheld_ar"}:
        runtime_status = "playable_fallback"
    elif key == ("first_person", "arena_shooter"):
        runtime_status = "playable_combat_core"
    elif key == ("top_down", "twin_stick"):
        runtime_status = "playable_combat_core"
    elif key == ("third_person", "combat"):
        runtime_status = "playable_combat_core"
    elif key == ("third_person", "platforming"):
        runtime_status = "playable_core"
    elif key in {
        ("third_person", "side_scroller"),
        ("side_scroller", "platformer"),
        ("pixel_platformer", "8bit"),
    }:
        runtime_status = "playable_core"
    elif key in {("top_down", "none"), ("top_down", "strategy")}:
        runtime_status = "playable_core"
    elif key == ("first_person", "survival_horror"):
        runtime_status = "playable_core"
    elif key == ("fighting", "versus"):
        runtime_status = "playable_fighting_core"
    elif key in {("first_person", "none"), ("third_person", "none")}:
        runtime_status = "playable_core"
    return {
        "template_id": recipe.template_id, "variant_id": recipe.variant_id,
        "unreal_variant": recipe.unreal_variant, "features": list(recipe.features),
        "required_actions": list(actions), "required_entity_roles": list(roles),
        "required_operations": list(operations),
        "default_state": _template_default_state(recipe),
        "runtime_status": runtime_status,
    }


def _template_default_state(recipe: GameTemplateVariant) -> dict[str, Any]:
    camera_position = {
        "first_person": [0.0, 1.65, 0.05], "side": [0.0, 3.0, -14.0],
        "fighting": [0.0, 3.2, -13.0], "third_person": [0.0, 4.2, -9.5],
        "top_down": [0.0, 13.0, -7.0],
    }[recipe.camera_mode]
    spawn: dict[str, Any] | None
    if recipe.template_id == "blank":
        spawn = None
    elif recipe.template_id == "vehicle":
        spawn = {"name": "PlayerVehicle", "role": "player_vehicle", "position": [0.0, 0.04, 0.0]}
    elif recipe.template_id == "virtual_reality":
        spawn = {"name": "XROrigin", "role": "xr_origin", "position": [0.0, 0.04, 0.0]}
    elif recipe.template_id == "handheld_ar":
        spawn = {"name": "ARSession", "role": "ar_session", "position": [0.0, 0.04, 0.0]}
    elif recipe.camera_mode == "fighting":
        spawn = {
            "name": "Player", "role": "player", "position": [-3.0, 0.04, 0.0],
            "rotation": [-90.0, 90.0, 0.0],
        }
    else:
        spawn = {
            "name": "Player", "role": "player", "position": [0.0, 0.04, 0.0],
            "rotation": [-90.0, 0.0, 0.0],
        }
    controller = {} if recipe.template_id in {"blank", "vehicle", "virtual_reality", "handheld_ar"} else {
        "movement_mode": recipe.movement_mode, "camera_mode": recipe.camera_mode,
        "move_speed": 7.4, "acceleration": 30.0, "deceleration": 38.0,
        "jump_impulse": 6.5, "air_control": 0.35, "step_height": 0.35,
        "slope_limit_degrees": 48.0, "coyote_time_seconds": 0.1,
        "jump_buffer_seconds": 0.12,
    }
    if recipe.camera_mode == "fighting":
        controller.update({
            "move_speed": 6.8, "acceleration": 22.0,
            "deceleration": 30.0, "air_control": 0.18,
        })
    starter_entities = ["Ground", "RuntimeCamera", "Sun"]
    if recipe.camera_mode == "fighting":
        starter_entities = [
            "FightingStage", "StageBackdrop", "StageLeftPillar", "StageRightPillar",
            "RuntimeCamera", "Sun",
        ]
    elif recipe.template_id != "blank":
        starter_entities.extend(["Ramp", "PhysicsCube", "KillVolume"])
    return {
        "spawn": spawn,
        "camera": {
            "name": "RuntimeCamera", "role": "player_camera", "mode": recipe.camera_mode,
            "field_of_view": 58.0, "position": camera_position,
        },
        "controller": controller,
        "starter_entities": starter_entities,
    }


def _template_default_state_mismatches(runtime: Mapping[str, Any], expected: Mapping[str, Any]) -> list[str]:
    entities = {
        str(item.get("name") or ""): item for item in runtime.get("entities") or () if isinstance(item, Mapping)
    }
    mismatches: list[str] = []

    def equal_value(actual: Any, wanted: Any) -> bool:
        if isinstance(wanted, (int, float)) and not isinstance(wanted, bool):
            try:
                return abs(float(actual) - float(wanted)) <= 1.0e-6
            except (TypeError, ValueError):
                return False
        if isinstance(wanted, list):
            return isinstance(actual, (list, tuple)) and len(actual) == len(wanted) and all(
                equal_value(left, right) for left, right in zip(actual, wanted)
            )
        return actual == wanted

    for name in expected.get("starter_entities") or ():
        if str(name) not in entities:
            mismatches.append(f"missing {name}")
    spawn = expected.get("spawn")
    if isinstance(spawn, Mapping):
        entity = entities.get(str(spawn.get("name") or ""))
        if entity is None:
            mismatches.append("missing spawn")
        else:
            if entity.get("role") != spawn.get("role"):
                mismatches.append("spawn role")
            transform = dict(entity.get("transform") or {})
            for field in ("position", "rotation"):
                if field in spawn and not equal_value(transform.get(field, [0.0, 0.0, 0.0]), spawn[field]):
                    mismatches.append(f"spawn {field}")
            controller = dict(entity.get("character_controller") or {})
            for field, value in dict(expected.get("controller") or {}).items():
                if not equal_value(controller.get(field), value):
                    mismatches.append(f"controller {field}")
    camera_expected = dict(expected.get("camera") or {})
    camera = entities.get(str(camera_expected.get("name") or ""))
    if camera is None:
        mismatches.append("missing camera")
    else:
        if camera.get("role") != camera_expected.get("role"):
            mismatches.append("camera role")
        camera_values = dict(camera.get("camera") or {})
        transform = dict(camera.get("transform") or {})
        if not equal_value(camera_values.get("mode"), camera_expected.get("mode")):
            mismatches.append("camera mode")
        if not equal_value(camera_values.get("field_of_view"), camera_expected.get("field_of_view")):
            mismatches.append("camera field_of_view")
        if not equal_value(transform.get("position"), camera_expected.get("position")):
            mismatches.append("camera position")
    return sorted(set(mismatches))


def _template_operation_entity_arguments(operation: str) -> tuple[int, ...]:
    """Entity-name argument positions used by generated starter graph operations."""

    return {
        "character.move": (0,), "character.jump": (0,), "animation.locomotion": (0,),
        "camera.follow": (0, 1), "character.aim": (0,), "character.dash": (0,),
        "character.wall_jump": (0,), "combat.weapon_state": (0,), "combat.weapon_inventory": (0,),
        "combat.weapon_pickup": (0, 1),
        "ai.respawn_enemy": (0,),
        "gameplay.arena_match": (0,),
        "gameplay.player_respawn": (0,),
        "ai.ranged_attack": (0, 1),
        "ai.keep_range": (0, 1),
        "ai.perception": (0, 1),
        "ai.navigate_to": (0, 1),
        "ai.patrol": (0,),
        "ai.guard_behavior": (0, 1),
        "combat.fire_projectile": (0,),
        "gameplay.proximity_interactions": (0,), "gameplay.interact_nearby": (0,), "ai.chase": (0,),
        "survival.stamina": (0,), "light.toggle": (0,), "interaction.automatic_doors": (0,),
        "combat.target_lock": (0,), "combat.melee_combo": (0,), "combat.dodge": (0,),
        "ai.melee_attack": (0,), "gameplay.collect_pickups": (0,), "platform.drop_through": (0,),
        "navigation.click_move": (0,), "strategy.select_units": (0,),
        "strategy.control_groups": (0,), "strategy.camera_zoom": (0,),
        "fighting.versus": (0, 1), "camera.frame_pair": (0, 1, 2),
        "vehicle.drive": (0,), "vehicle.suspension": (0,), "race.time_trial": (0,),
        "xr.teleport": (0,), "xr.grab": (0,), "ar.place": (0, 1), "ar.reset_session": (0,),
    }.get(str(operation), ())


def _apply_template_variant_defaults(world: dict[str, Any], recipe: GameTemplateVariant) -> None:
    """Author visible, editable defaults that distinguish every starter variant."""

    world["template_contract"] = _template_contract(recipe)
    world["gameplay_state"] = {"template": recipe.qualified_id}
    world["ui"] = {"widgets": []}
    entities = world["entities"]
    bindings = world["input_bindings"]
    key = (recipe.template_id, recipe.variant_id)

    def prop(name: str, role: str, position: list[float], color: list[float], **extra: Any) -> None:
        item: dict[str, Any] = {
            "name": name, "role": role, "transform": {"position": position},
            "render": {"mesh": "builtin:cube", "base_color": color, "roughness": 0.5},
            "collider": {"shape": "box", "half_extents": [0.5, 0.5, 0.5], "layer": 2},
        }
        item.update(extra)
        entities.append(item)

    if key == ("blank", "none"):
        world["hud_text"] = "Blank — add gameplay, actors, and rules from the editor"
        world["entities"] = [
            entity for entity in entities if entity.get("role") in {"walkable_surface", "player_camera", "directional_light"}
            and entity.get("name") != "Ramp"
        ]
        world["begin_play"] = []
        world["tick"] = []
        world["input_bindings"] = {}
        world["template_contract"]["runtime_status"] = "playable"
    elif key == ("first_person", "arena_shooter"):
        bindings.update({"fire": "MOUSE_LEFT", "aim": "MOUSE_RIGHT", "reload": "R"})
        world["hud_text"] = "Arena Shooter — WASD move, mouse aim, fire, R reload, wheel/D-pad switch"
        world["gameplay_state"].update({
            "health": 100.0, "alive": True, "deaths": 0,
            "ammo": 30, "reserve_ammo": 120, "score": 0,
        })
        world["ui"]["widgets"] = [
            "crosshair", "match_timer", "health_bar", "ammo_counter", "weapon_slot", "score_counter",
        ]
        prop("ArenaEnemy", "enemy", [7.0, 1.0, 6.0], [0.82, 0.1, 0.08], health=100,
             rigid_body={"mass": 80.0, "dynamic": True, "linear_damping": 0.1},
             navigation_agent={"radius": 0.45, "allowed_link_modes": ["walk"]})
        prop("ArenaRangedEnemy", "enemy", [-6.0, 1.0, 8.0], [0.72, 0.18, 0.08], health=100,
             rigid_body={"mass": 80.0, "dynamic": True, "linear_damping": 0.1},
             navigation_agent={"radius": 0.45, "allowed_link_modes": ["walk"]})
        prop("ArenaCover", "navigation_obstacle", [3.5, 1.0, 3.0], [0.28, 0.3, 0.38],
             transform={"position": [3.5, 1.0, 3.0], "scale": [2.0, 2.0, 3.0]},
             navigation_obstacle=True)
        prop("HeavyLauncherPickup", "weapon_pickup", [-5.0, 0.75, 4.0], [0.1, 0.8, 0.28], weapon_id="heavy_launcher")
        prop("JumpPad", "jump_pad", [0.0, 0.15, 8.0], [0.12, 0.6, 1.0], launch_impulse=12.0)
        entities.extend([
            {"name": "ArenaPlayerStartA", "role": "player_spawn", "transform": {"position": [0.0, 1.0, -8.0]}},
            {"name": "ArenaPlayerStartB", "role": "player_spawn", "transform": {"position": [-10.0, 1.0, 4.0]}},
            {"name": "ArenaPlayerStartC", "role": "player_spawn", "transform": {"position": [10.0, 1.0, -4.0]}},
        ])
        world["navigation"] = {
            "enabled": True, "bounds": [-24.0, -24.0, 24.0, 24.0], "cell_size": 0.5,
            "agent_radius": 0.45, "tile_size_cells": 16, "obstacles": ["ArenaCover"],
        }
        world["environment_queries"] = [{
            "id": "ArenaCoverQuery", **deepcopy(_arena_cover_query_properties()),
        }]
        world["tick"].append({
            "node_id": "arena_weapon_inventory", "operation": "combat.weapon_inventory",
            "arguments": ["Player", "starter_rifle", 30, 120, "heavy_launcher", 6, 18, 80.0, 22.0, 0.75, 0],
        })
        world["tick"].append({
            "node_id": "arena_heavy_launcher_pickup", "operation": "combat.weapon_pickup",
            "arguments": ["Player", "HeavyLauncherPickup", "heavy_launcher", 1.5],
        })
        world["tick"].append({
            "node_id": "arena_weapon", "operation": "combat.weapon_state",
            "arguments": ["Player", 30, 120, 1.5, 1, "RuntimeCamera", 58.0, 42.0, 72.0, 1.25, 0.18],
        })
        world["tick"].append({
            "node_id": "arena_fire", "operation": "combat.fire_projectile",
            "arguments": ["Player", 34.0, 42.0, 3.0, 30, 0.12],
        })
        world["tick"].append({
            "node_id": "arena_enemy_respawn", "operation": "ai.respawn_enemy",
            "arguments": ["ArenaEnemy", 7.0, 1.0, 6.0, 100.0, 3.0],
        })
        world["tick"].append({
            "node_id": "arena_ranged_enemy_respawn", "operation": "ai.respawn_enemy",
            "arguments": ["ArenaRangedEnemy", -6.0, 1.0, 8.0, 100.0, 3.0],
        })
        world["tick"].append({
            "node_id": "arena_match", "operation": "gameplay.arena_match",
            "arguments": ["Player", 180.0, 1000.0, 5.0],
        })
        world["tick"].append({
            "node_id": "arena_interactions", "operation": "gameplay.proximity_interactions",
            "arguments": ["Player", 1.5, 2.0, 12.0, 30],
        })
        world["tick"].append({
            "node_id": "arena_enemy_ai", "operation": "ai.chase",
            "arguments": ["Player", 2.4, 1.8],
        })
        world["tick"].append({
            "node_id": "arena_enemy_navigation", "operation": "ai.navigate_to",
            "arguments": ["ArenaEnemy", "Player", 2.4, 1.8, 0.75],
        })
        world["tick"].append({
            "node_id": "arena_enemy_attack", "operation": "ai.melee_attack",
            "arguments": ["Player", 1.8, 20.0, 0.8],
        })
        world["tick"].append({
            "node_id": "arena_ranged_enemy_perception", "operation": "ai.perception",
            "arguments": ["ArenaRangedEnemy", "Player", 30.0, 2.0, 360.0, 12.0, 0.75],
        })
        world["tick"].append({
            "node_id": "arena_ranged_enemy_cover_query",
            "operation": "ai.evaluate_environment_query",
            "arguments": ["ArenaCoverQuery"],
        })
        world["tick"].append({
            "node_id": "arena_ranged_enemy_cover_move", "operation": "ai.move_to_environment_query",
            "arguments": ["ArenaCoverQuery", 3.2, 0.75, 0.75],
        })
        world["tick"].append({
            "node_id": "arena_ranged_enemy_attack", "operation": "ai.ranged_attack",
            "arguments": ["ArenaRangedEnemy", "Player", 28.0, 14.0, 1.25, 18.0],
        })
        world["tick"].append({
            "node_id": "arena_player_respawn", "operation": "gameplay.player_respawn",
            "arguments": ["Player", 100.0, 3.0, 1.5, 0.0, 1.0, -8.0],
        })
    elif key == ("first_person", "survival_horror"):
        bindings.update({"flashlight": "F", "interact": "E"})
        bindings.pop("melee", None)
        world["hud_text"] = "Survival Horror — WASD move, Shift sprint, F flashlight, E interact"
        world["gameplay_state"].update({"stamina": 100.0, "flashlight_enabled": True})
        world["ui"]["widgets"] = ["stamina_meter", "interaction_prompt"]
        world["rendering"].update({"exposure": 0.45, "sky_color": [0.015, 0.02, 0.035]})
        entities.append({"name": "PlayerFlashlight", "role": "flashlight", "light": {
            "type": "spot", "direction": [0.0, -0.08, 1.0], "intensity": 8.0,
            "range": 18.0, "inner_cone_degrees": 22.0, "outer_cone_degrees": 36.0,
            "casts_shadow": True, "enabled": True,
        }, "attachment": {
            "parent": "Player", "socket": "head", "position_offset": [0.0, 1.55, 0.28],
        }})
        entities.append({
            "name": "EmergencyLight", "role": "emergency_light",
            "transform": {"position": [0.0, 3.2, 7.0]},
            "light": {
                "type": "point", "color": [1.0, 0.08, 0.025], "intensity": 5.0,
                "range": 12.0, "casts_shadow": True, "enabled": True,
            },
        })
        prop("AutomaticDoor", "automatic_door", [0.0, 1.5, 10.0], [0.16, 0.18, 0.2], trigger_distance=2.5)
        prop("Stalker", "enemy", [-6.0, 1.0, 8.0], [0.24, 0.025, 0.035], health=100,
             rigid_body={"mass": 85.0, "dynamic": True, "linear_damping": 0.12},
             navigation_agent={"radius": 0.45, "allowed_link_modes": ["walk"]})
        prop("CorridorBlocker", "navigation_obstacle", [0.0, 1.0, 4.0], [0.12, 0.14, 0.18],
             transform={"position": [0.0, 1.0, 4.0], "scale": [3.0, 2.0, 1.0]},
             navigation_obstacle=True)
        world["navigation"] = {
            "enabled": True, "bounds": [-20.0, -20.0, 20.0, 20.0], "cell_size": 0.5,
            "agent_radius": 0.45, "tile_size_cells": 16, "obstacles": ["CorridorBlocker"],
        }
        world["behavior_trees"] = [{
            "id": "StalkerDecision", "actor": "Stalker", "root": "root",
            "nodes": deepcopy(_stalker_behavior_nodes()),
        }]
        world["tick"].insert(0, {
            "node_id": "survival_stamina", "operation": "survival.stamina",
            "arguments": ["Player", 100.0, 24.0, 18.0, 20.0],
        })
        world["tick"].extend([
            {"node_id": "flashlight_toggle", "operation": "light.toggle", "arguments": ["PlayerFlashlight"]},
            {"node_id": "automatic_doors", "operation": "interaction.automatic_doors", "arguments": [
                "Player", 2.5, 3.0, 5.0,
            ]},
            {"node_id": "stalker_perception", "operation": "ai.perception", "arguments": [
                "Stalker", "Player", 24.0, 3.0, 130.0, 12.0, 0.65,
            ]},
            {"node_id": "stalker_decision", "operation": "ai.evaluate_behavior", "arguments": [
                "StalkerDecision",
            ]},
            {"node_id": "stalker_behavior", "operation": "ai.guard_behavior", "arguments": [
                "Stalker", "Player", 2.15, 1.6, 0.75, 1.25,
                -6.0, 1.0, 8.0, 6.0, 1.0, 8.0, 6.0, 1.0, -6.0, -6.0, 1.0, -6.0,
            ]},
        ])
    elif key == ("third_person", "combat"):
        bindings.update({"attack": "MOUSE_LEFT", "target_lock": "MOUSE_MIDDLE", "dodge": "LEFT_ALT"})
        world["gameplay_state"].update({"health": 100.0, "combo_count": 0, "target": ""})
        world["ui"]["widgets"] = ["health_bar", "target_reticle", "combo_counter"]
        prop("CombatEnemy", "enemy", [5.0, 1.0, 5.0], [0.75, 0.12, 0.1], health=100, ai_profile="melee",
             rigid_body={"mass": 80.0, "dynamic": True, "linear_damping": 0.1})
        world["tick"].extend([
            {"node_id": "combat_target_lock", "operation": "combat.target_lock", "arguments": ["Player", 18.0]},
            {"node_id": "combat_melee", "operation": "combat.melee_combo", "arguments": ["Player", 38.0, 2.4, 0.8]},
            {"node_id": "combat_dodge", "operation": "combat.dodge", "arguments": ["Player", 11.0, 0.65]},
            {"node_id": "combat_enemy_chase", "operation": "ai.chase", "arguments": ["Player", 2.8, 1.6]},
            {"node_id": "combat_enemy_attack", "operation": "ai.melee_attack", "arguments": ["Player", 1.8, 12.0, 1.0]},
        ])
    elif key == ("third_person", "platforming"):
        bindings.update({"dash": "LEFT_SHIFT", "wall_jump": "SPACE"})
        for index, position in enumerate(([3.0, 1.0, 4.0], [6.0, 2.2, 5.0], [9.0, 3.4, 6.0])):
            prop(f"Platform{index + 1}", "platforming_obstacle", list(position), [0.18, 0.55, 0.85])
        world["gameplay_state"].update({"dash_charges": 1, "wall_jump_enabled": True})
        world["tick"].extend([
            {"node_id": "platform_dash", "operation": "character.dash", "arguments": ["Player", 14.0, 0.55]},
            {"node_id": "platform_wall_jump", "operation": "character.wall_jump", "arguments": [
                "Player", 7.5, 7.5, 0.2,
            ]},
        ])
    elif key in {
        ("third_person", "side_scroller"),
        ("side_scroller", "platformer"),
        ("pixel_platformer", "8bit"),
    }:
        bindings.update({"drop_through": "S", "interact": "E"})
        if recipe.template_id != "third_person":
            bindings.update({"dash": "LEFT_SHIFT", "wall_jump": "SPACE"})
        prop("Coin", "pickup", [4.0, 1.5, 0.0], [1.0, 0.75, 0.05], pickup_value=1)
        prop("DropPlatform", "drop_through_platform", [7.0, 2.0, 0.0], [0.28, 0.65, 0.42], one_way=True)
        if recipe.template_id != "third_person":
            for index, position in enumerate(([2.5, 1.0, 0.0], [5.0, 2.2, 0.0], [9.0, 3.4, 0.0])):
                prop(f"Platform{index + 1}", "platforming_obstacle", list(position), [0.18, 0.55, 0.85])
        world["gameplay_state"]["pickups_collected"] = 0
        world["tick"].extend([
            {"node_id": "side_scroller_pickups", "operation": "gameplay.collect_pickups", "arguments": ["Player", 1.5]},
            {"node_id": "side_scroller_drop", "operation": "platform.drop_through", "arguments": ["Player", 0.35]},
        ])
        if recipe.template_id == "third_person":
            prop("InteractionSwitch", "interactable", [2.0, 1.0, 0.0], [0.95, 0.35, 0.12], active=False)
            world["tick"].append({
                "node_id": "side_scroller_interact", "operation": "gameplay.interact_nearby",
                "arguments": ["Player", 2.5],
            })
        if recipe.template_id != "third_person":
            world["tick"].extend([
                {"node_id": "platform_dash", "operation": "character.dash", "arguments": ["Player", 14.0, 0.55]},
                {"node_id": "platform_wall_jump", "operation": "character.wall_jump", "arguments": [
                    "Player", 7.5, 7.5, 0.2,
                ]},
            ])
        if recipe.template_id == "pixel_platformer":
            world["hud_text"] = "8-Bit Platformer — A/D move, Space jump, Shift dash, S drop through"
            world["rendering"].update({
                "upscaler": "native", "quality": "native", "quality_profile": "retro",
                "scalability": "retro", "output_width": 320, "output_height": 180,
                "sharpness": 0.0, "dynamic_diffuse_gi": False, "atmosphere_enabled": False,
                "texture_filter": "nearest", "integer_scale": True, "motion_blur": False,
            })
    elif key == ("fighting", "versus"):
        for action in ("crouch", "crawl", "walk", "sprint", "melee"):
            bindings.pop(action, None)
        bindings.update({
            "attack": "MOUSE_LEFT", "guard": "LEFT_SHIFT", "throw": "E",
            "player2_move_left": "J", "player2_move_right": "L", "player2_jump": "I",
            "player2_attack": "U", "player2_guard": "O", "player2_throw": "P",
        })
        player = next(entity for entity in entities if entity.get("role") == "player")
        player["rigid_body"].update({"mass": 82.0, "linear_damping": 0.22, "angular_damping": 0.9})
        player["collider"].update({"friction": 0.82, "restitution": 0.0})
        player["character_controller"].update({
            "move_speed": 6.8, "run_speed": 6.8, "sprint_speed": 6.8,
            "acceleration": 22.0, "deceleration": 30.0, "air_control": 0.18,
        })
        player["transform"]["position"] = [-3.0, 0.04, 0.0]
        player["transform"]["rotation"] = [-90.0, 90.0, 0.0]
        opponent = deepcopy(player)
        opponent["name"] = "Opponent"
        opponent["role"] = "fighter_opponent"
        opponent["transform"]["position"] = [3.0, 0.04, 0.0]
        opponent["transform"]["rotation"] = [-90.0, -90.0, 0.0]
        opponent["render"] = dict(opponent.get("render") or {})
        opponent["render"]["base_color"] = [0.82, 0.16, 0.12]
        entities.append(opponent)
        entities[:] = [
            entity for entity in entities
            if entity.get("name") not in {"Ground", "Ramp", "PhysicsCube"}
        ]
        prop(
            "FightingStage", "walkable_surface", [0.0, -0.5, 0.0], [0.08, 0.12, 0.2],
            transform={"position": [0.0, -0.5, 0.0], "scale": [14.0, 1.0, 6.0]},
        )
        prop(
            "StageBackdrop", "stage_backdrop", [0.0, 3.0, 4.75], [0.09, 0.18, 0.34],
            transform={"position": [0.0, 3.0, 4.75], "scale": [18.0, 7.0, 0.35]},
        )
        entities[-1].pop("collider", None)
        for name, x in (("StageLeftPillar", -7.0), ("StageRightPillar", 7.0)):
            prop(
                name, "stage_boundary", [x, 1.5, 4.35], [0.78, 0.48, 0.12],
                transform={"position": [x, 1.5, 4.35], "scale": [0.55, 4.0, 0.55]},
            )
            entities[-1].pop("collider", None)
        camera = next(entity for entity in entities if entity.get("name") == "RuntimeCamera")
        camera["camera"]["look_at"] = [0.0, 1.1, 0.0]
        world["rendering"].update({
            "sky_color": [0.035, 0.07, 0.16], "ground_color": [0.015, 0.02, 0.04],
            "exposure": 1.18,
        })
        world["hud_text"] = (
            "Fighting — P1: A/D, Space, mouse attack, Shift guard, E throw · "
            "P2: J/L, I jump, U attack, O guard, P throw · gamepads 1 and 2"
        )
        world["local_multiplayer"] = {
            "enabled": True, "maximum_players": 2,
            "join_policy": "player_2_input_or_second_gamepad",
            "opponent_mode_before_join": "ai",
            "players": [
                {"slot": 0, "entity": "Player", "gamepad_index": 0},
                {"slot": 1, "entity": "Opponent", "gamepad_index": 1},
            ],
        }
        world["gameplay_state"].update({
            "player_health": 100.0, "opponent_health": 100.0,
            "player_rounds": 0, "opponent_rounds": 0, "round_time": 90.0,
        })
        world["ui"]["widgets"] = ["player_health_bar", "opponent_health_bar", "round_timer", "round_score"]
        world["tick"] = [
            row for row in world["tick"] if row.get("operation") != "camera.follow"
        ]
        world["tick"].extend([
            {"node_id": "fighting_versus", "operation": "fighting.versus", "arguments": [
                "Player", "Opponent", 90.0, 2, 12.0, 20.0, 1.8, 1.0,
            ]},
            {"node_id": "fighting_camera", "operation": "camera.frame_pair", "arguments": [
                "RuntimeCamera", "Player", "Opponent", 2.4, -13.0, 7.0, 12.0,
            ]},
        ])
    elif key == ("top_down", "none"):
        bindings["click_move"] = "MOUSE_LEFT"
        prop("MoveTarget", "navigation_target", [5.0, 0.1, 5.0], [0.1, 0.75, 0.9], visible_in_game=False)
        prop("NavigationBlocker", "navigation_obstacle", [4.0, 1.0, 0.0], [0.48, 0.2, 0.16],
             transform={"position": [4.0, 1.0, 0.0], "scale": [2.0, 2.0, 6.0]}, navigation_obstacle=True)
        world["navigation"] = {
            "enabled": True, "bounds": [-48.0, -48.0, 48.0, 48.0], "cell_size": 0.5,
            "agent_radius": 0.35, "tile_size_cells": 16,
            "click_to_move": True, "obstacles": ["NavigationBlocker"],
        }
        world["tick"].append({
            "node_id": "top_down_click_move", "operation": "navigation.click_move",
            "arguments": ["Player", 7.4, 0.25, 18.0],
        })
    elif key == ("top_down", "strategy"):
        bindings.update({
            "select": "MOUSE_LEFT", "command_move": "MOUSE_RIGHT", "camera_zoom": "MOUSE_WHEEL",
            "control_group_assign": "CTRL",
            **{f"control_group_{group}": str(group) for group in range(1, 10)},
        })
        for unit_name, position in (
            ("StrategyUnit", [2.25, 0.75, 2.25]),
            ("StrategyUnit2", [3.75, 0.75, 2.25]),
            ("StrategyUnit3", [2.25, 0.75, 3.75]),
            ("StrategyUnit4", [3.75, 0.75, 3.75]),
        ):
            agent_profile = {
                "radius": 0.25 if unit_name == "StrategyUnit4" else 0.35,
                "allowed_link_modes": ["walk", "vault"] if unit_name == "StrategyUnit4" else ["walk"],
                "avoidance_horizon": 2.0 if unit_name == "StrategyUnit4" else 1.5,
                "avoidance_weight": 1.0,
                "avoidance_priority": 70 if unit_name == "StrategyUnit4" else 50,
                "avoidance_radius_multiplier": 1.1,
            }
            if unit_name == "StrategyUnit4":
                agent_profile["area_costs"] = {"TacticalSlowZone": 2.0}
            prop(unit_name, "strategy_unit", position, [0.15, 0.58, 0.92], team=1, selected=False,
                 rigid_body={"mass": 60.0, "dynamic": True, "linear_damping": 0.15},
                 navigation_agent=agent_profile)
        prop("CommandTarget", "navigation_target", [7.0, 0.1, 7.0], [0.1, 0.85, 0.35], visible_in_game=False)
        prop("NavigationBlocker", "navigation_obstacle", [5.5, 1.0, 3.0], [0.48, 0.2, 0.16],
             transform={"position": [5.5, 1.0, 3.0], "scale": [2.0, 2.0, 4.0]}, navigation_obstacle=True)
        prop("TacticalSlowZone", "navigation_area", [10.0, 0.02, 0.0], [0.72, 0.38, 0.08],
             transform={"position": [10.0, 0.02, 0.0], "scale": [6.0, 0.04, 6.0]},
             navigation_area={"cost": 6.0, "priority": 10})
        entities[-1].pop("collider", None)
        prop("TacticalBridge", "navigation_link", [10.0, 0.08, 0.0], [0.18, 0.72, 0.8],
             transform={"position": [10.0, 0.08, 0.0], "scale": [7.0, 0.08, 1.0]},
             navigation_link={"cost": 1.0, "bidirectional": True})
        entities[-1].pop("collider", None)
        prop("TacticalVault", "navigation_link", [16.0, 0.45, -4.0], [0.78, 0.62, 0.12],
             transform={"position": [16.0, 0.45, -4.0], "scale": [4.0, 0.9, 0.35]},
             navigation_link={
                 "cost": 0.5, "bidirectional": True, "traversal_mode": "vault",
                 "traversal_duration": 0.65, "traversal_height": 0.8,
             })
        entities[-1].pop("collider", None)
        world["navigation"] = {
            "enabled": True, "bounds": [-48.0, -48.0, 48.0, 48.0], "cell_size": 0.5,
            "agent_radius": 0.35, "tile_size_cells": 16,
            "group_commands": True, "obstacles": ["NavigationBlocker"],
            "areas": [{
                "name": "TacticalSlowZone", "bounds": [7.0, -3.0, 13.0, 3.0],
                "cost": 6.0, "priority": 10,
            }],
            "links": [{
                "name": "TacticalBridge", "start": [6.5, 0.0], "end": [13.5, 0.0],
                "cost": 1.0, "bidirectional": True,
            }, {
                "name": "TacticalVault", "start": [14.0, -4.0], "end": [18.0, -4.0],
                "cost": 0.5, "bidirectional": True, "traversal_mode": "vault",
                "traversal_duration": 0.65, "traversal_height": 0.8,
            }],
        }
        world["ui"]["widgets"] = ["selection_marquee", "command_panel", "control_group_status", "minimap"]
        world["hud_text"] = (
            "Strategy — drag to select, right click to move, Ctrl+1–9 assign groups, 1–9 recall"
        )
        world["rendering"]["fog_of_war"] = True
        world["tick"].extend([
            {"node_id": "strategy_select", "operation": "strategy.select_units", "arguments": ["Player", 2.0, 18.0]},
            {"node_id": "strategy_control_groups", "operation": "strategy.control_groups", "arguments": ["Player"]},
            {"node_id": "strategy_command", "operation": "strategy.command_move", "arguments": [6.0, 0.2, 18.0]},
            {"node_id": "strategy_zoom", "operation": "strategy.camera_zoom", "arguments": ["RuntimeCamera", 8.0, 28.0, 2.0]},
        ])
    elif key == ("top_down", "twin_stick"):
        bindings.update({"aim": "MOUSE_POSITION", "fire": "MOUSE_LEFT"})
        prop("TwinStickEnemy", "enemy", [6.0, 0.75, 6.0], [0.82, 0.1, 0.08], health=50,
             rigid_body={"mass": 60.0, "dynamic": True, "linear_damping": 0.1})
        world["gameplay_state"].update({"aim_mode": "independent", "projectile_speed": 24.0})
        world["ui"]["widgets"] = ["aim_reticle"]
        world["tick"].extend([
            {"node_id": "twin_stick_aim", "operation": "character.aim", "arguments": ["Player"]},
            {"node_id": "twin_stick_fire", "operation": "combat.fire_projectile", "arguments": [
                "Player", 50.0, 24.0, 3.0, 24, 0.16,
            ]},
            {"node_id": "twin_stick_enemy_ai", "operation": "ai.chase", "arguments": ["Player", 1.8, 1.5]},
        ])
    elif recipe.template_id == "vehicle":
        bindings.update({
            "throttle": "W", "brake": "S", "steer": "A/D", "handbrake": "SPACE",
            "headlights": "L", "reset_vehicle": "BACKSPACE",
        })
        player = next(entity for entity in entities if entity.get("role") == "player")
        player.update({
            "name": "PlayerVehicle", "role": "player_vehicle",
            "render": {"mesh": "builtin:cube", "base_color": [0.08, 0.32, 0.78], "roughness": 0.3},
            "rigid_body": {"mass": 1500.0, "dynamic": True, "continuous_collision": True, "linear_damping": 0.04},
            "collider": {"shape": "box", "half_extents": [0.95, 0.55, 2.1], "center_offset": [0.0, 0.55, 0.0], "layer": 4},
            "vehicle_controller": {
                "drive_type": "four_wheel", "mass": 1500.0, "max_steer_degrees": 35.0,
                "engine_torque": 500.0, "handbrake_enabled": True,
            },
        })
        player.pop("character_controller", None)
        for side, x_offset in (("Left", -0.62), ("Right", 0.62)):
            entities.append({
                "name": f"VehicleHeadlight{side}", "role": "vehicle_headlight",
                "light": {
                    "type": "spot", "direction": [0.0, -0.06, 1.0],
                    "color": [1.0, 0.92, 0.76], "intensity": 24.0, "range": 36.0,
                    "inner_cone_degrees": 16.0, "outer_cone_degrees": 27.0,
                    "casts_shadow": True, "enabled": False,
                },
                "attachment": {
                    "parent": "PlayerVehicle", "position_offset": [x_offset, 0.72, 1.9],
                },
            })
        world["tick"] = [
            {"node_id": "vehicle_drive", "operation": "vehicle.drive", "arguments": [
                "PlayerVehicle", 32.0, 14.0, 22.0, 85.0, 1.2, 40.0,
            ]},
            {"node_id": "vehicle_suspension", "operation": "vehicle.suspension", "arguments": [
                "PlayerVehicle", 0.34, 0.32, 0.18,
                38000.0 if recipe.variant_id == "offroad" else 32000.0,
                5200.0 if recipe.variant_id == "offroad" else 4200.0,
                9000.0 if recipe.variant_id == "offroad" else 7500.0,
            ]},
            {"node_id": "vehicle_camera", "operation": "camera.follow", "arguments": [
                "RuntimeCamera", "PlayerVehicle", 0.0, 3.0, -8.0, 1.0, 0.0, 10.0,
            ]},
        ]
        world["hud_text"] = "Vehicle — W/S accelerate and brake, A/D steer, Space handbrake, Backspace reset"
        world["gameplay_state"] = {"template": recipe.qualified_id, "speed_kph": 0.0, "headlights": False}
        world["ui"]["widgets"] = ["speedometer"]
        if recipe.variant_id == "time_trial":
            world["gameplay_state"].update({"lap_time": 0.0, "best_time": None, "checkpoint": 0})
            world["ui"]["widgets"].extend(["lap_timer", "best_time"])
            for index, z in enumerate((8.0, 18.0, 28.0)):
                prop(
                    f"Checkpoint{index + 1}", "race_checkpoint", [0.0, 1.0, z],
                    [0.1, 0.85, 0.3], checkpoint_index=index,
                    collider={
                        "shape": "box", "half_extents": [3.0, 2.0, 0.6],
                        "trigger": True, "layer": 8, "mask": 4,
                    },
                )
            world["tick"].append({
                "node_id": "time_trial", "operation": "race.time_trial",
                "arguments": ["PlayerVehicle", 2.5],
            })
        elif recipe.variant_id == "offroad":
            world["simulation"]["surface_profile"] = "offroad"
            for index, x in enumerate((-5.0, 0.0, 5.0)):
                prop(f"OffroadMound{index + 1}", "offroad_obstacle", [x, 0.5, 10.0], [0.32, 0.22, 0.12])
    elif key == ("virtual_reality", "standard"):
        player = next(entity for entity in entities if entity.get("role") == "player")
        player.update({"name": "XROrigin", "role": "xr_origin", "xr_origin": {
            "tracking_space": "floor", "room_scale": True, "teleport_enabled": True,
            "left_controller": True, "right_controller": True,
        }})
        player.pop("character_controller", None)
        player.pop("render", None)
        world["tick"] = [
            {"node_id": "xr_teleport", "operation": "xr.teleport", "arguments": ["XROrigin", 4.0]},
            {"node_id": "xr_grab", "operation": "xr.grab", "arguments": ["XROrigin", 2.0]},
            {"node_id": "xr_camera", "operation": "camera.follow", "arguments": [
                # The packaged desktop fallback needs an observer camera. A
                # device-backed build replaces this with the tracked HMD pose.
                "RuntimeCamera", "XROrigin", 0.0, 2.8, -5.5, 1.0, 0.0, 14.0,
            ]},
        ]
        bindings.update({"teleport": "SPACE", "grab": "F"})
        world["hud_text"] = "VR — point and teleport; grip with either controller to grab"
        prop("GrabCube", "grabbable", [1.2, 1.0, 2.0], [0.9, 0.35, 0.08], grabbable=True)
    elif key == ("handheld_ar", "standard"):
        player = next(entity for entity in entities if entity.get("role") == "player")
        player.update({"name": "ARSession", "role": "ar_session", "ar_session": {
            "plane_detection": ["horizontal", "vertical"], "light_estimation": True,
            "tracked_camera": True, "autostart": True,
        }})
        player.pop("character_controller", None)
        player.pop("render", None)
        world["tick"] = [
            {"node_id": "ar_place", "operation": "ar.place", "arguments": ["ARSession", "PlaceableObject", 2.0]},
            {"node_id": "ar_reset", "operation": "ar.reset_session", "arguments": ["ARSession"]},
            {"node_id": "ar_camera", "operation": "camera.follow", "arguments": [
                # Desktop qualification previews the tracked-camera scene from
                # outside the origin; real mobile builds use the device pose.
                "RuntimeCamera", "ARSession", 0.0, 2.8, -5.5, 1.0, 0.0, 14.0,
            ]},
        ]
        bindings.update({"place_object": "SPACE", "reset_ar_session": "F"})
        world["hud_text"] = "Handheld AR — scan a surface, then tap to place"
        prop("PlaceableObject", "ar_placeable", [0.0, 0.5, 2.0], [0.15, 0.7, 0.9], placement_mode="detected_plane")

    widget_ids = list(dict(world.get("ui") or {}).get("widgets") or ())
    if widget_ids:
        world["ui_document"] = _template_ui_document(widget_ids)


def _template_ui_document(widget_ids: list[str]) -> dict[str, Any]:
    """Lower starter HUD declarations into the runtime's real UI document contract."""

    labels = {
        "crosshair": "+", "match_timer": "03:00", "ammo_counter": "Ammo 30", "weapon_slot": "Weapon 1 / 1", "score_counter": "Score 0",
        "stamina_meter": "Stamina 100", "interaction_prompt": "E  Interact",
        "health_bar": "Health 100", "target_reticle": "Target", "combo_counter": "Combo 0",
        "selection_marquee": "Selection", "command_panel": "Commands", "control_group_status": "Group 0",
        "minimap": "Minimap",
        "aim_reticle": "+", "speedometer": "0 km/h", "lap_timer": "Lap 00:00.000",
        "best_time": "Best --:--.---", "player_health_bar": "P1  100",
        "opponent_health_bar": "P2  100", "round_timer": "90", "round_score": "0  -  0",
    }
    bindings: dict[str, dict[str, Any]] = {
        "ammo_counter": {
            "binding": "Player.ammo", "prefix": "Ammo ",
            "secondary_binding": "Player.reserve_ammo", "separator": " / ",
        },
        "weapon_slot": {
            "binding": "Player.weapon_number", "prefix": "Weapon ",
            "secondary_binding": "Player.weapon_count", "separator": " / ",
        },
        "score_counter": {"binding": "Player.score", "prefix": "Score "},
        "match_timer": {"binding": "Player.match_remaining", "value_format": "clock"},
        "stamina_meter": {"binding": "Player.stamina", "prefix": "Stamina "},
        "health_bar": {"binding": "Player.health", "prefix": "Health "},
        "combo_counter": {"binding": "Player.combo_count", "prefix": "Combo "},
        "command_panel": {"binding": "Player.selected_unit_count", "prefix": "Selected ", "suffix": " units"},
        "control_group_status": {"binding": "Player.active_control_group", "prefix": "Group "},
        "speedometer": {"binding": "PlayerVehicle.speed_kph", "suffix": " km/h"},
        "lap_timer": {"binding": "PlayerVehicle.lap_time", "prefix": "Lap ", "precision": 3, "value_format": "clock"},
        "best_time": {"binding": "PlayerVehicle.best_time", "prefix": "Best ", "precision": 3, "value_format": "clock"},
        "player_health_bar": {"binding": "Player.health", "prefix": "P1  "},
        "opponent_health_bar": {"binding": "Opponent.health", "prefix": "P2  "},
        "round_timer": {"binding": "Fighting.round_time", "precision": 1},
        "round_score": {
            "binding": "Player.rounds", "prefix": "P1  ",
            "secondary_binding": "Opponent.rounds", "separator": "  -  ", "suffix": "  P2",
        },
    }
    widgets: list[dict[str, Any]] = []
    for index, identifier in enumerate(widget_ids):
        anchor, pivot, offset, size = [1, 0], [1, 0], [-28, 24 + index * 42], [240, 34]
        if identifier in {"crosshair", "aim_reticle", "target_reticle"}:
            anchor, pivot, offset, size = [0.5, 0.5], [0.5, 0.5], [0, 0], [96, 48]
        elif identifier == "player_health_bar":
            anchor, pivot, offset, size = [0, 0], [0, 0], [32, 24], [300, 40]
        elif identifier == "opponent_health_bar":
            anchor, pivot, offset, size = [1, 0], [1, 0], [-32, 24], [300, 40]
        elif identifier == "round_timer":
            anchor, pivot, offset, size = [0.5, 0], [0.5, 0], [0, 24], [100, 40]
        elif identifier == "round_score":
            anchor, pivot, offset, size = [0.5, 0], [0.5, 0], [0, 68], [160, 34]
        widgets.append({
            "id": identifier, "type": "text", "parent_id": "", "anchor": anchor,
            "pivot": pivot, "offset": offset, "size": size,
            "text": labels.get(identifier, identifier.replace("_", " ").title()),
            "accessible_name": identifier.replace("_", " ").title(),
            **bindings.get(identifier, {}),
        })
    return {"canvas": {"size": [1280, 720], "safe_area": [24, 24, 24, 24]}, "widgets": widgets}


def _quality_for_style(visual_style: str) -> str:
    style = str(visual_style).casefold()
    if style in {"pixel_8bit", "pixel_16bit", "retro_3d"}:
        return "retro"
    if style in {"vector_flat", "low_poly"}:
        return "performance"
    if style in {"photoreal", "hyperreal"}:
        return "cinematic"
    return "high"


def _locomotion_preset_id(recipe: GameTemplateVariant) -> str:
    if recipe.camera_mode == "first_person":
        return "first_person"
    if recipe.camera_mode == "side":
        return "side_scroller"
    if recipe.camera_mode == "fighting":
        return "fighting"
    return "third_person"


def _safe_prefix(value: str) -> str:
    cleaned = "".join(character if character.isalnum() else "_" for character in str(value).strip())
    cleaned = "_".join(part for part in cleaned.split("_") if part)
    if not cleaned:
        raise ValueError("Project name must contain a letter or number.")
    return cleaned[:80]


def _issue(severity: str, code: str, message: str) -> dict[str, str]:
    return {"severity": severity, "code": code, "message": message}


__all__ = [
    "GAME_TEMPLATE_SCHEMA", "GAME_TEMPLATE_RECEIPT_SCHEMA", "PLAY_READINESS_SCHEMA",
    "GameTemplateReceipt", "GameTemplateService", "GameTemplateVariant",
    "audit_game_template_parity", "available_game_templates", "resolve_game_template",
]
