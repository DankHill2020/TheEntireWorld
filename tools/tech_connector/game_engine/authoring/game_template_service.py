"""Versioned, playable project templates assembled from first-class TC assets.

The template layer deliberately contains recipes, not a second gameplay runtime.
Every generated project is editable through the same Level, Prefab, Input Map,
Physics Scene, Ruleset, and Build Profile assets used by the rest of the editor.
"""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
import hashlib
import math
from tempfile import TemporaryDirectory

from copy import deepcopy
from dataclasses import asdict, dataclass
from pathlib import Path
import re
from typing import Any, Mapping

from tech_connector.game_engine.authoring.game_template_catalog import (
    GAME_TEMPLATE_RECEIPT_SCHEMA, GameTemplateReceipt, GameTemplateVariant, _TEMPLATES,
    available_game_templates, resolve_game_template,
)

from tech_connector.game_engine.authoring.template_environment import add_starter_art
from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.asset_operations_service import AssetOperationsService
from tech_connector.game_engine.assets.asset_type_registry import AssetTypeRegistry, builtin_asset_type_registry
from tech_connector.game_engine.assets.build_profile_service import plan_build_profile
from tech_connector.game_engine.assets.default_character_service import (
    DEFAULT_CHARACTER_ID, DEFAULT_CHARACTER_SKIN_ID, attach_default_character as attach_default_character,
    prepare_default_character, publish_character_files,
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
from tech_connector.game_engine.authoring.game_template_upgrade_service import (
    first_person_viewmodel_entities,
)
from tech_connector.game_engine.authoring.presentation_profile_service import (
    compile_presentation_plan,
    create_presentation_profile,
    normalize_visual_style,
    validate_presentation_profile,
)
from tech_connector.game_engine.rendering.lighting_profile_service import apply_render_look, lighting_profile
from tech_connector.game_engine.runtime.tc_player_build_service import compile_tcscene_for_runtime
from tech_connector.game_engine.scene.federated_scene_service import load_federated_scene, save_federated_scene


GAME_TEMPLATE_SCHEMA = "tech_connector.game_template_catalog.v1"
PLAY_READINESS_SCHEMA = "tech_connector.play_readiness.v1"

_STARTER_TEMPLATE_ART = Path(__file__).resolve().parents[1] / "assets" / "starter_template_art"
_STARTER_TEMPLATE_AUDIO = Path(__file__).resolve().parents[1] / "assets" / "starter_template_audio"
_STARTER_TEMPLATE_EFFECTS = Path(__file__).resolve().parents[1] / "assets" / "starter_template_effects"
_TEMPLATE_PRESENTATION_ASSETS = {
    ("third_person", "none"): (
        _STARTER_TEMPLATE_AUDIO / "adventure_ridge_theme_v1.wav",
        _STARTER_TEMPLATE_EFFECTS / "adventure_beacon_fx_v1.json",
    ),
    ("first_person", "arena_shooter"): (
        _STARTER_TEMPLATE_AUDIO / "reactor_arena_theme_v1.wav",
        _STARTER_TEMPLATE_EFFECTS / "arena_combat_fx_v1.json",
    ),
    ("first_person", "survival_horror"): (
        _STARTER_TEMPLATE_AUDIO / "maintenance_horror_ambience_v1.wav",
        _STARTER_TEMPLATE_EFFECTS / "maintenance_horror_fx_v1.json",
    ),
    ("fighting", "versus"): (
        _STARTER_TEMPLATE_AUDIO / "versus_stage_theme_v1.wav",
        _STARTER_TEMPLATE_EFFECTS / "versus_impact_fx_v1.json",
    ),
    ("side_scroller", "platformer"): (
        _STARTER_TEMPLATE_AUDIO / "canopy_run_theme_v1.wav",
        _STARTER_TEMPLATE_EFFECTS / "canopy_motion_fx_v1.json",
    ),
    ("vehicle", "time_trial"): (
        _STARTER_TEMPLATE_AUDIO / "switchback_circuit_theme_v1.wav",
        _STARTER_TEMPLATE_EFFECTS / "switchback_race_fx_v1.json",
    ),
}
_TEMPLATE_RUNTIME_FEEDBACK = {
    ("third_person", "none"): {
        "pickup": "PickupCollected:", "objective_complete": "PickupCollected:",
        "fall": "CharacterReset:", "respawn": "CharacterReset:",
        "pickup_burst": "PickupCollected:", "objective_pulse": "PickupCollected:",
        "respawn_flash": "CharacterReset:",
    },
    ("first_person", "arena_shooter"): {
        "weapon_fire": "WeaponFired:", "weapon_reload": "WeaponReloaded:",
        "enemy_hit": "EnemyHit:", "player_hit": "PlayerDamaged:",
        "respawn": "PlayerRespawned:", "match_end": "MatchEnded:",
        "muzzle_flash": "WeaponFired:", "impact_spark": "EnemyHit:",
        "damage_vignette": "PlayerDamaged:", "respawn_flash": "PlayerRespawned:",
    },
    ("first_person", "survival_horror"): {
        "flashlight_toggle": "LightToggled:", "stalker_alert": "PerceptionChanged:",
        "door_unlock": "AutomaticDoorOpened:", "player_caught": "PlayerDamaged:",
        "checkpoint": "CheckpointReached:", "flashlight_flicker": "LightToggled:",
        "alert_pulse": "PerceptionChanged:", "door_release": "AutomaticDoorOpened:",
        "damage_vignette": "PlayerDamaged:", "checkpoint_flash": "CheckpointReached:",
    },
    ("fighting", "versus"): {
        "round_start": "FightingRoundStarted", "hit_light": "FightingHit:",
        "hit_heavy": "FightingHit:", "guard": "FightingGuard:",
        "throw": "FightingThrow:", "knockout": "FightingRoundWon:",
        "hit_spark": "FightingHit:", "guard_flash": "FightingGuard:",
        "camera_shake": "FightingHit:", "knockout_freeze": "FightingRoundWon:",
    },
    ("side_scroller", "platformer"): {
        "jump": "CharacterJump:", "dash": "CharacterDash:", "coin": "PickupCollected:",
        "fall": "CharacterReset:", "respawn": "CharacterReset:",
        "route_complete": "PickupCollected:", "dash_trail": "CharacterDash:",
        "coin_burst": "PickupCollected:", "landing_dust": "CharacterJump:",
        "route_complete_burst": "PickupCollected:",
    },
    ("vehicle", "time_trial"): {
        "engine_idle": "RaceCheckpoint:", "engine_load": "RaceCheckpoint:",
        "tire_scrub": "VehicleReset:", "checkpoint": "RaceCheckpoint:",
        "lap_complete": "RaceLapComplete:", "tire_dust": "RaceCheckpoint:",
        "brake_light": "VehicleReset:", "checkpoint_flash": "RaceCheckpoint:",
        "lap_complete_burst": "RaceLapComplete:",
    },
}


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


_QUALITY_PROFILES: tuple[GameQualityProfile, ...] = (
    GameQualityProfile("cinematic", "Cinematic", "Maximum visual fidelity for high-end capture and powerful hardware.", 3840, 2160, 33.3333, "cinematic"),
    GameQualityProfile("high", "High", "High-detail desktop and console presentation.", 2560, 1440, 16.6667, "high"),
    GameQualityProfile("balanced", "Balanced", "A dependable 1080p default for broad desktop hardware.", 1920, 1080, 16.6667, "balanced"),
    GameQualityProfile("performance", "Performance", "Reduced rendering cost while preserving a responsive 60 FPS target.", 1600, 900, 16.6667, "performance"),
    GameQualityProfile("low_spec", "Low Spec", "A conservative 720p profile for integrated and older GPUs.", 1280, 720, 33.3333, "low"),
    GameQualityProfile("retro", "Retro / Pixel Perfect", "A 320 × 180 nearest-filtered canvas for 8-bit and retro games.", 320, 180, 16.6667, "retro"),
)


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
        # The writer truncates the safe prefix. Leave room for the suffix,
        # otherwise every collision at the length boundary repeats forever.
        while True:
            digits = str(suffix)
            if len(digits) >= 80:
                raise ValueError("The numeric suffix leaves no room for the project name.")
            candidate = f"{stem}{digits}"
            if len(candidate) > 80:
                # Trim the sanitized stem only. Spaces and separators may
                # have shortened the name enough to keep the whole stem.
                token = _project_token(stem)
                if token:
                    candidate = token[:80 - len(digits)] + digits
            if self.project_name_availability(candidate, root_folder=root_folder)["available"]:
                return candidate
            suffix += 1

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
        style = normalize_visual_style(visual_style or recipe.default_visual_style)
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
        with self._track_project_creation(created):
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
                platform=platform,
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
                    if operation == "gameplay.collect_pickups" and len(arguments) >= 3:
                        available = sum(actor.get("role") == "pickup" for actor in entities)
                        try:
                            goal = float(arguments[2])
                        except (TypeError, ValueError, OverflowError):
                            goal = 0.0
                        if not goal.is_integer() or not 1 <= goal <= available:
                            issues.append(_issue(
                                "error", "unreachable_pickup_goal",
                                f"This level has {available} pickups. Add pickups or set a reachable positive whole goal.",
                            ))
                    for argument_index in _template_operation_entity_arguments(operation, len(arguments)):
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
                    "combat.weapon_state", "combat.weapon_inventory", "combat.weapon_pickup",
                    "combat.fire_penetrating_hitscan", "ai.react_to_damage",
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
                    "combat.target_lock", "combat.melee_sweep", "combat.dodge",
                    "ai.chase", "ai.melee_attack", "ai.react_to_damage",
                    "ai.respawn_enemy", "gameplay.player_respawn",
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
        platform: str = "windows",
        behavior_tree_asset_id: str = "",
        blackboard_asset_id: str = "",
        environment_query_asset_id: str = "",
    ) -> None:
        record = self.database.asset(level_asset_id)
        if record is None:
            raise KeyError(level_asset_id)
        from ..integration.native_editor_undo_service import NativeEditorUndoJournal
        from tech_connector.services.project_edit.publication import write_reviewed_file
        from tech_connector.services.state_inspection import _file_identity

        journal = NativeEditorUndoJournal(self.project_root, self.database)
        before = journal.expected_state(level_asset_id)
        tracking = getattr(self.database._capture, "assets", None)
        if tracking is not None:
            owned = tracking.get(level_asset_id, {})
            if (not owned.get("created") or not tracking.matches_files(level_asset_id)
                    or any(before.get(k) != v for k, v in owned.items() if k != "created")):
                raise RuntimeError("The template no longer owns the new level.")
        source = record.source_path
        identity = _file_identity(source)
        original = source.read_bytes()
        if hashlib.sha256(original).hexdigest() != record.content_hash:
            raise RuntimeError("The template level changed during creation.")
        document, blobs = load_federated_scene(source, expected_sha256=record.content_hash)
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
        active_camera = next((
            entity for entity in runtime_world.get("entities") or ()
            if isinstance(entity, dict) and dict(entity.get("camera") or {}).get("active")
        ), None)
        if active_camera is not None:
            camera_data = dict(active_camera.get("camera") or {})
            camera_position = list(dict(active_camera.get("transform") or {}).get("position") or (0.0, 3.0, -12.0))
            camera_target = list(camera_data.get("look_at") or (0.0, 1.0, 0.0))
            if recipe.camera_mode == "side":
                # The editor should open on a useful level-composition view,
                # not a distant generic DCC camera. Runtime follow still takes
                # over when Play starts.
                camera_position = [7.0, 4.2, -18.0]
                camera_target = [7.0, 1.6, 0.0]
            document.viewport = {
                **dict(document.viewport or {}),
                "display_source": "compiled",
                "coordinate_system": "maya",
                "camera": {
                    "eye": camera_position,
                    "target": camera_target,
                    "up": [0.0, 1.0, 0.0],
                    "fov_degrees": float(camera_data.get("field_of_view", 58.0)),
                    "aspect_ratio": 16.0 / 9.0,
                    "near_clip": 0.1,
                    "far_clip": 100000.0,
                },
            }
        dependencies = [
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
        ]
        with TemporaryDirectory(prefix=".tc-level-", dir=self.project_root) as tmp:
            stage = Path(tmp) / "character"
            needs_character = recipe.template_id not in {"blank", "vehicle", "virtual_reality", "handheld_ar"}
            if needs_character:
                character_data = prepare_default_character(
                    document, self.project_root, stage, quality=quality.profile_id, platform=platform,
                )
                blobs.update(character_data["blobs"])
            archive = save_federated_scene(Path(tmp) / "level.tcscene", document, blobs=blobs)
            replacement = archive.read_bytes()
            digest = hashlib.sha256(replacement).hexdigest()
            with self._register_level(journal, record, original, replacement, tracking) as batch:
                if (journal._asset_state(batch, level_asset_id) != before or identity != _file_identity(source)
                        or tracking is not None and not tracking.matches_files(level_asset_id)):
                    raise RuntimeError("The level changed while preparing its assets.")
                outputs = (publish_character_files(self.project_root, stage, document, batch)
                           if needs_character else nullcontext({}))
                written = None
                try:
                    with outputs as created_sources:
                        if identity != _file_identity(source) or tracking is not None and not tracking.matches_files(level_asset_id):
                            raise RuntimeError("The template changed while publishing the character.")
                        write_reviewed_file(source, original, replacement)
                        written = _file_identity(source)
                        # Preserve the original identity sidecar, including any user metadata.
                        batch._record_asset(
                            source, record.asset_type, {"asset_id": level_asset_id}, True,
                            level_asset_id, record.metadata, dependencies,
                        )
                        actual = journal._asset_state(batch, level_asset_id)
                        if (actual["content_hash"] != digest or actual["sidecar_hash"] != before["sidecar_hash"]
                                or set(map(tuple, actual["dependencies"])) != set(dependencies)
                                or written != _file_identity(source)):
                            raise RuntimeError("The generated level or its dependencies changed.")
                except Exception:
                    if written and written == _file_identity(source):
                        write_reviewed_file(source, replacement, original)
                        if tracking is not None:
                            tracking.versions[level_asset_id] = tracking.file_versions(source)
                    raise
                if tracking is not None:
                    batch._capture.assets.created_sources.update(created_sources)
            if tracking is not None:
                tracking.created_sources.update(created_sources)

    @contextmanager
    def _register_level(self, journal, record, original, replacement, tracking):
        """Reconcile a lost SQLite commit response without adopting somebody else's work."""
        from ..integration.native_editor_operation_service import NativeRollbackIncomplete
        from tech_connector.services.project_edit.publication import write_reviewed_file

        pending = None
        key, source = record.asset_id, record.source_path
        try:
            with self.database.recovery_batch() as batch:
                yield batch
                pending = getattr(batch._capture, "assets", None)
        except Exception as failure:
            if pending is None:
                raise
            try:
                with self.database.recovery_batch() as recovery:
                    current = recovery.asset(key)
                    if current is None or not pending.matches_files(key) or source.read_bytes() != replacement:
                        raise RuntimeError("The level changed while committing its registration.")
                    journal.check_sources(pending.created_sources, database=recovery)
                    if current == record:
                        # SQLite rolled back. Only restore files we can still attribute.
                        journal._check_shared_sources(recovery, pending.created_sources, {
                            key: {"source_path": str(source), "asset_type": "tc.level"},
                        })
                        write_reviewed_file(source, replacement, original)
                        tracking.versions[key] = tracking.file_versions(source)
                        for raw, evidence in pending.created_sources.items():
                            data = Path(raw).read_bytes()
                            if hashlib.sha256(data).hexdigest() != evidence["sha256"]:
                                raise RuntimeError(f"Edited character file: {raw}")
                            journal.check_sources({raw: evidence}, database=recovery)
                            write_reviewed_file(Path(raw), data, None)
                    else:
                        # Commit completed. The outer rollback needs the committed states.
                        actual = journal._asset_state(recovery, key)
                        if any(actual.get(k) != v for k, v in pending[key].items() if k != "created"):
                            raise RuntimeError("Another level registration replaced the attempted commit.")
                        pending[key]["created"] = tracking[key]["created"]
                        tracking.include(pending)
            except Exception as conflict:
                raise NativeRollbackIncomplete(
                    f"Inspect the level transaction at {source} before retrying: {conflict}"
                ) from failure
            raise

    def _properties(self, asset_id: str, expected_type: str) -> dict[str, Any]:
        import json

        record = self.database.asset(str(asset_id))
        if record is None or record.asset_type != expected_type:
            raise KeyError(f"Expected {expected_type} asset: {asset_id}")
        payload = json.loads(record.source_path.read_text(encoding="utf-8"))
        return dict(payload.get("properties") or {})

    @contextmanager
    def _track_project_creation(self, created):
        """Attribute only this call's writes, even when an outer sequence owns the undo."""
        from ..integration.native_editor_operation_service import NativeRollbackIncomplete, _confirmed_assets
        from ..integration.native_editor_undo_service import NativeEditorUndoJournal

        journal = NativeEditorUndoJournal(self.project_root, self.database)
        outer = getattr(self.database._capture, "assets", None)
        before = set(self.database.asset_ids())
        checkpoint = journal.begin("native.create_game_project_from_template", {})
        with self.database.track_registrations() as registrations:
            try:
                yield
                states, owned = _confirmed_assets(journal, registrations, before)
                if owned != set(created) or owned != set(states):
                    raise NativeRollbackIncomplete("The generated project has unconfirmed asset owners.")
                journal.check_sources(registrations.created_sources)
            except NativeRollbackIncomplete:
                raise
            except Exception as exc:
                try:
                    self._rollback(created, journal=journal, checkpoint=checkpoint,
                                   registrations=registrations, before=before)
                except Exception as conflict:
                    raise NativeRollbackIncomplete(
                        f"Project changed during creation. Inspect checkpoint {checkpoint}: {conflict}"
                    ) from exc
                journal.discard(checkpoint)
                raise
        if outer is not None:
            outer.include(registrations)
        journal.discard(checkpoint)

    def _rollback(self, created_asset_ids: list[str], *, journal=None, checkpoint=None,
                  registrations=None, before=None) -> None:
        from ..integration.native_editor_operation_service import _confirmed_assets

        if not checkpoint or journal is None or registrations is None or before is None:
            raise ValueError("A template rollback requires verified registration evidence.")
        states, owned = _confirmed_assets(journal, registrations, before)
        if owned != set(created_asset_ids) or owned != set(states):
            raise RuntimeError("Cannot attribute the entire template. Inspect before removing any assets.")
        if owned:
            journal.commit(checkpoint, created=owned, expected_states=states,
                           created_sources=registrations.created_sources)
            journal.undo(checkpoint, rollback=True)


from tech_connector.game_engine.authoring.template_inputs import (
    _input_properties as _input_properties,
    _physics_properties as _physics_properties,
    _player_entity as _player_entity,
    _arena_cover_query_properties as _arena_cover_query_properties,
    _stalker_behavior_nodes as _stalker_behavior_nodes,
)


def _template_lighting_profile(recipe: GameTemplateVariant) -> str:
    """Choose an art-directed shared lighting preset for each playable genre."""

    key = (recipe.template_id, recipe.variant_id)
    return {
        ("blank", "none"): "studio_neutral",
        ("playable_sandbox", "standard"): "daylight",
        ("third_person", "none"): "golden_hour",
        ("third_person", "combat"): "cinematic_teal_orange",
        ("third_person", "platforming"): "anime_day",
        ("third_person", "side_scroller"): "toon",
        ("first_person", "none"): "daylight",
        ("first_person", "arena_shooter"): "sci_fi",
        ("first_person", "survival_horror"): "horror",
        ("side_scroller", "platformer"): "toon",
        ("pixel_platformer", "8bit"): "toon",
        ("fighting", "versus"): "neon_night",
        ("top_down", "none"): "overcast",
        ("top_down", "strategy"): "midday_hard",
        ("top_down", "twin_stick"): "sci_fi",
        ("vehicle", "none"): "daylight",
        ("vehicle", "time_trial"): "golden_hour",
        ("vehicle", "offroad"): "desert",
        ("virtual_reality", "standard"): "studio_softbox",
        ("handheld_ar", "standard"): "daylight",
    }.get(key, "daylight")


def preview_template_world(
    template_id: str, variant_id: str = "", visual_style: str = "", quality_profile: str = "",
) -> dict[str, Any]:
    """Describe the playable world without writing a project or generating its character assets."""

    recipe = resolve_game_template(template_id, variant_id)
    style = normalize_visual_style(visual_style or recipe.default_visual_style)
    return _runtime_world(recipe, style, "", None, resolve_game_quality_profile(quality_profile, style))


def _uses_courtyard(recipe: GameTemplateVariant) -> bool:
    return (
        recipe.movement_mode == "free_3d" and recipe.template_id in {"third_person", "playable_sandbox"}
    ) or (recipe.template_id, recipe.variant_id) == ("first_person", "none")


def _runtime_world(
    recipe: GameTemplateVariant, visual_style: str, locomotion_controller_id: str,
    character: StarterCharacterReceipt | None, quality: GameQualityProfile,
) -> dict[str, Any]:
    authored_lighting = lighting_profile(_template_lighting_profile(recipe))
    lighting_rendering = deepcopy(dict(authored_lighting.rendering))
    lighting_rendering["lighting_profile"] = authored_lighting.profile_id
    lighting_sun = deepcopy(dict(authored_lighting.sun))
    if (recipe.template_id, recipe.variant_id) == ("third_person", "none"):
        # Keep the warm time of day and light the side facing the follow camera.
        lighting_sun.update(direction=[-0.52, -0.78, 0.38], color=[1.0, 0.84, 0.66], intensity=3.4)
        lighting_rendering.update(sky_color=[0.20, 0.38, 0.64], ground_color=[0.14, 0.13, 0.16],
                                  indirect_intensity=1.18, atmospheric_haze=0.65)
    elif recipe.camera_mode == "side":
        # Illuminate platform faces and pickups from the side camera.
        lighting_sun.update(direction=[-0.44, -0.81, 0.57], intensity=2.1)
    elif recipe.camera_mode == "fighting":
        # Keep the neon skyline, with a softer front light for readable silhouettes.
        lighting_sun.update(direction=[-0.48, -0.57, 0.71], color=[1.0, 0.62, 0.82], intensity=2.24)
    elif "weapons" in recipe.features or "gamepad_twin_stick" in recipe.features:
        lighting_sun.update(direction=[0.58, -0.73, 0.39], color=[0.82, 0.9, 1.0], intensity=3.1)
        lighting_rendering.update(sky_color=[0.055, 0.15, 0.26], ground_color=[0.045, 0.065, 0.09])
    sky_color = list(lighting_rendering.get("sky_color") or (0.08, 0.18, 0.42))[:3]
    sun_color = list(lighting_sun.get("color") or (1.0, 0.95, 0.86))[:3]
    lighting_rendering["horizon_color"] = [
        float(sky_color[index]) * 0.58 + float(sun_color[index]) * 0.42 for index in range(3)
    ]
    # Share the editable starting camera with validation. Dynamic framing is
    # applied by the native camera graph after spawning the players.
    defaults = _template_default_state(recipe)
    camera_position = defaults["camera"]["position"]
    at_eye = bool(defaults["controller"]) and recipe.camera_mode == "first_person"
    follow_mode = "first_person" if at_eye else "fixed" if recipe.camera_mode in {"side", "top_down"} else "orbit"
    look_height = camera_position[1] if at_eye else 1.0
    look_ahead = 5.0 if at_eye else 0.0
    camera_target = [0.0, look_height, camera_position[2] + look_ahead if at_eye else 0.0]
    if recipe.template_id == "blank":
        camera_target = [0.0, 1.0, 2.0]
    # The shared player prefab may contain an imported character even when
    # the level uses a vehicle or tracking origin. Its mesh-axis correction
    # belongs only to character controllers, never to the physical chassis.
    pawn_character = character if defaults["controller"] else None
    if recipe.template_id == "pixel_platformer" and not visual_style.startswith("pixel_"):
        visual_style = recipe.default_visual_style
    pixel = visual_style in {"pixel_8bit", "pixel_16bit"}
    # Pixel profiles own the low-resolution canvas. A later switch to filmic
    # should restore a desktop resolution or the explicit quality override.
    baseline = resolve_game_quality_profile("balanced") if pixel and quality.profile_id == "retro" else quality
    native_motion_preview = baseline.profile_id in {"high", "cinematic"}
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
            **lighting_rendering,
            "upscaler": "native" if native_motion_preview else "tc_temporal",
            "quality": "native" if native_motion_preview else {
                "cinematic": "quality", "high": "quality", "balanced": "balanced",
                "performance": "performance", "low_spec": "ultra_performance", "retro": "native",
            }[baseline.profile_id],
            "quality_profile": quality.profile_id,
            "scalability": quality.scalability,
            "output_width": baseline.output_width,
            "output_height": baseline.output_height,
            "sharpness": 0.18,
            "lighting_model": "toon" if toon else lighting_rendering.get("lighting_model", "physically_based"),
            "dynamic_diffuse_gi": not pixel and quality.profile_id in {"cinematic", "high"},
            "target_frame_ms": quality.target_frame_ms,
            "dynamic_resolution": baseline.profile_id in {"balanced", "performance", "low_spec"},
            "minimum_render_scale": 0.72 if baseline.profile_id == "balanced" else 0.6,
            "maximum_render_scale": 1.0,
            "bloom_intensity": 0.22 if baseline.profile_id == "cinematic" else 0.14,
            "bloom_threshold": 1.05,
            "color_saturation": 1.05,
            "color_contrast": 1.04,
            "vignette_intensity": 0.07,
            "realistic_sky": not pixel,
            "cloud_coverage": 0.0 if pixel else (
                0.68 if recipe.variant_id == "survival_horror" else
                0.52 if recipe.variant_id in {"offroad", "time_trial"} else 0.42
            ),
            "cloud_density": 0.0 if pixel else 0.72,
            "cloud_scale": 1.35,
            "cloud_speed": 0.018,
        },
        "simulation": {
            "domain": "everyday", "meters_per_world_unit": 1.0,
            "gravity_meters_per_second_squared": [0.0, -9.80665, 0.0],
            "fixed_timestep_seconds": 1.0 / 120.0, "maximum_substeps": 8,
            "floor_enabled": False, "contact_solver_iterations": 6,
        },
        "entities": [
            _player_entity(recipe, locomotion_controller_id, pawn_character),
            {
                "name": "Ground", "role": "walkable_surface",
                "transform": {"position": [0.0, -0.5, 2.0], "scale": [96.0, 1.0, 96.0]},
                "render": {"mesh": "builtin:cube", "base_color": [0.12, 0.16, 0.2], "roughness": 0.82,
                           "surface_role": "paving"},
                "collider": {"shape": "box", "half_extents": [0.5, 0.5, 0.5], "layer": 1},
            },
            {
                "name": "Ramp", "role": "walkable_surface",
                "transform": {"position": [4.0, 0.25, 3.5], "rotation": [0.0, 0.0, -12.0], "scale": [4.0, 0.5, 3.0]},
                "render": {"mesh": "builtin:cube", "base_color": [0.24, 0.34, 0.42], "roughness": 0.7,
                           "surface_role": "incline"},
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
                "camera": {"active": True, "field_of_view": 58.0, "look_at": camera_target, "mode": recipe.camera_mode},
            },
            {
                "name": "Sun", "role": "directional_light",
                "light": lighting_sun,
            },
        ],
        "begin_play": [
            {"node_id": "template_ready", "operation": "event.emit", "arguments": ["TemplateReady"]},
            *([{"node_id": "locomotion_idle", "operation": "animation.play",
                "arguments": ["tc_idle", "restart"]}] if defaults["controller"] else []),
        ],
        "tick": [
            {"node_id": "player_move", "operation": "character.move", "arguments": [
                "Player", 7.4, 30.0, 38.0, 0.35, recipe.movement_mode,
                0.25 if recipe.movement_mode != "plane_2d" else 0.12, 0.3, 45.0,
                "face_travel" if recipe.camera_mode == "side" else "directional",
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
                "face_travel" if recipe.camera_mode == "side" else "directional",
            ]},
            {"node_id": "camera_follow", "operation": "camera.follow", "arguments": [
                "RuntimeCamera", "Player", *camera_position, look_height, look_ahead,
                0.0 if at_eye else 14.0, follow_mode,
            ]},
        ],
    }
    # Resolve the same display profile used by World Settings before binding
    # environment materials. Gameplay recipes keep their own lights and sky.
    settings = world["rendering"]
    if pixel:
        settings["atmosphere_enabled"] = False
        world["rendering"] = apply_render_look(settings, visual_style)
    elif visual_style in {"toon", "vector_flat"}:
        world["rendering"] = apply_render_look(settings, "graphic")
    elif visual_style in {"photoreal", "hyperreal"} or (
        visual_style == "stylized_pbr" and settings["lighting_model"] == "physically_based"
    ):
        world["rendering"] = apply_render_look(settings, "filmic")
    if at_eye:
        world["entities"].extend(first_person_viewmodel_entities())
    _apply_template_variant_defaults(world, recipe)
    if recipe.movement_mode == "plane_2d":
        world["movement_constraints"] = {"player": "Player", "locked_axis": "z", "plane_origin": 0.0}
    if recipe.camera_mode == "side":
        world["entities"] = [
            entity for entity in world["entities"]
            if entity.get("name") not in {"Ramp", "PhysicsCube"}
        ]
        ground = next(entity for entity in world["entities"] if entity.get("name") == "Ground")
        ground["transform"] = {"position": [7.0, -0.5, 0.0], "scale": [36.0, 1.0, 6.0]}
        camera = next(entity for entity in world["entities"] if entity.get("name") == "RuntimeCamera")
        camera["camera"]["field_of_view"] = 50.0
    # Cover the whole playable floor plus horizontal travel while falling.
    # A fixed 30 m half-width missed players leaving larger levels.
    floor = next((a for a in world["entities"] if a["name"] == "Ground"), None)
    if floor:
        sx, _, sz = floor["transform"]["scale"]
        for actor in world["entities"]:
            if actor["role"] == "reset_volume":
                actor["collider"]["half_extents"] = [sx / 2 + 32.0, 1.0, sz / 2 + 32.0]
    # Allocate once when authoring the level. Renames and edits retain the saved
    # identity, while separate projects and templates have independent actors.
    for entity in world["entities"]:
        if not entity.get("entity_id"):
            identity = f"{recipe.qualified_id}\0{locomotion_controller_id}\0{entity['name']}"
            entity["entity_id"] = "actor_" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]
    return world


from tech_connector.game_engine.authoring.template_gameplay import (
    _template_contract as _template_contract,
    _template_default_state as _template_default_state,
    _template_default_state_mismatches as _template_default_state_mismatches,
    _template_operation_entity_arguments as _template_operation_entity_arguments,
)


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

    def gameplay_item(
        name: str,
        item_id: str,
        kind: str,
        position: list[float],
        color: list[float],
        *,
        amount: int = 1,
        scale: list[float] | None = None,
        mesh: str = "builtin:cube",
        auto_equip: bool = True,
    ) -> None:
        """Place one visible item using the shared native inventory contract."""

        role = f"{kind}_pickup" if kind in {"health", "ammo", "weapon"} else "item_pickup"
        prop(
            name, role, list(position), list(color),
            item={
                "item_id": item_id, "kind": kind, "amount": int(amount),
                "auto_equip": bool(auto_equip), "pickup_radius": 1.65,
            },
            transform={"position": list(position), "scale": list(scale or [0.5, 0.5, 0.5])},
            render={
                "mesh": mesh, "base_color": list(color), "roughness": 0.34,
                "metallic": 0.58 if kind in {"sword", "shield", "gun"} else 0.08,
            },
            collider={
                "shape": "sphere" if mesh == "builtin:sphere" else "box",
                "radius": 0.42, "half_extents": [0.45, 0.45, 0.45],
                "trigger": True, "layer": 8,
            },
        )

    def record_goal(variable: str, *conditions: tuple[str, int], sticky: bool = True) -> None:
        """Expose objective state to HUDs and replays from authored gameplay signals."""
        reset = {"node_id": "goal_reset", "operation": "variable.set", "arguments": [variable, 0]}
        world.setdefault("begin_play" if sticky else "tick", []).append(reset)
        world["tick"].append({
            "node_id": "goal_reached", "operation": "variable.set", "arguments": [variable, 1],
            "guards": [{"variable": key, "comparison": "ge", "value": amount}
                       for key, amount in conditions],
        })

    def combat_test_encounter(
        enemy_position: list[float], pickup_position: list[float],
    ) -> None:
        """Add one repeatable, visible encounter to a general-purpose template."""

        bindings.update({"attack": "MOUSE_LEFT", "interact": "E", "guard": "Q"})
        world["gameplay_state"].update({"health": 100.0, "alive": True, "score": 0})
        prop(
            "TrainingEnemy", "enemy", list(enemy_position), [0.86, 0.1, 0.08],
            health=100, ai_profile="training_melee",
            transform={"position": list(enemy_position), "scale": [0.9, 1.8, 0.9]},
            rigid_body={
                "mass": 80.0, "dynamic": True, "continuous_collision": True,
                "linear_damping": 0.14, "angular_damping": 0.9,
            },
            navigation_agent={"radius": 0.45, "allowed_link_modes": ["walk"]},
        )
        gameplay_item(
            "TrainingSwordPickup", "training_sword", "sword", list(pickup_position),
            [0.78, 0.84, 0.94], scale=[0.14, 0.14, 1.15],
        )
        for widget in ("health_bar", "inventory_bar", "score_counter"):
            if widget not in world["ui"]["widgets"]:
                world["ui"]["widgets"].append(widget)
        from .template_gameplay import wait_for_player_movement
        wait_for_player_movement(world, [
            {
                "node_id": "training_enemy_chase", "operation": "ai.chase",
                "arguments": ["Player", 2.35, 1.7],
            },
            {
                "node_id": "training_enemy_attack", "operation": "ai.melee_attack",
                "arguments": ["Player", 1.85, 10.0, 1.1],
            },
        ])
        world["tick"].extend([
            {
                "node_id": "training_enemy_respawn", "operation": "ai.respawn_enemy",
                "arguments": ["TrainingEnemy", *list(enemy_position), 100.0, 3.0],
            },
            {
                "node_id": "training_player_respawn", "operation": "gameplay.player_respawn",
                "arguments": [
                    "Player", 100.0, 2.0, 1.5,
                    *next(actor for actor in entities if actor["role"] == "player")["transform"]["position"],
                ],
            },
        ])
        world["hud_text"] = (
            f"{world['hud_text']} · Pick up the training sword, click to attack; "
            "move to start the encounter, the training enemy respawns"
        )

    # Shared practice geometry must stay out of planned paths, sight lines and spawn footprints.
    if recipe.template_id == "top_down" or key == ("third_person", "platforming"):
        for actor in entities:
            if actor["name"] == "Ramp":
                actor["transform"]["position"] = [-7.0, 0.25, -7.0]
            elif actor["role"] == "interactive_prop":
                actor["transform"]["position"] = [-9.0, 1.25, 7.0]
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
        bindings.update({
            "fire": "MOUSE_LEFT", "aim": "MOUSE_RIGHT", "reload": "R",
            "interact": "E", "guard": "Q",
        })
        world["hud_text"] = (
            "Arena Shooter — survive 5:00 and build score · WASD move, mouse aim, "
            "fire, R reload, wheel/D-pad switch"
        )
        world["gameplay_state"].update({
            "health": 100.0, "alive": True, "deaths": 0,
            "ammo": 30, "reserve_ammo": 120, "score": 0,
        })
        world["combat"] = {
            "damage_profile": "humanoid_default", "gore_mode": "reduced",
            "hit_volume_preview": True, "authoritative_damage": True,
            "surface_marks": {"impact_limit": 128, "blood_pool_limit": 128},
        }
        world["ui"]["widgets"] = [
            "crosshair", "match_timer", "health_bar", "ammo_counter", "weapon_slot", "score_counter",
        ]
        # Put the first opponent on the initial sight line so a new player can
        # immediately verify firing, damage, reaction, and scoring before the
        # navigation encounter spreads enemies through the arena.
        prop("ArenaEnemy", "enemy", [0.0, 1.0, 6.0], [0.82, 0.1, 0.08], health=100,
             transform={"position": [0.0, 1.1, 6.0], "scale": [0.9, 2.2, 0.9]},
             rigid_body={"mass": 80.0, "dynamic": True, "linear_damping": 0.1},
             navigation_agent={"radius": 0.45, "allowed_link_modes": ["walk"]})
        prop("ArenaRangedEnemy", "enemy", [-6.0, 1.0, 8.0], [0.72, 0.18, 0.08], health=100,
             transform={"position": [-6.0, 1.1, 8.0], "scale": [0.9, 2.2, 0.9]},
             rigid_body={"mass": 80.0, "dynamic": True, "linear_damping": 0.1},
             navigation_agent={"radius": 0.45, "allowed_link_modes": ["walk"]})
        prop("ArenaCover", "navigation_obstacle", [3.5, 1.0, 3.0], [0.28, 0.3, 0.38],
             transform={"position": [3.5, 1.0, 3.0], "scale": [2.0, 2.0, 3.0]},
             navigation_obstacle=True)
        prop(
            "HeavyLauncherPickup", "weapon_pickup", [-5.0, 0.75, 4.0], [0.1, 0.8, 0.28],
            weapon_id="heavy_launcher",
            item={"item_id": "heavy_launcher", "kind": "gun", "amount": 1, "auto_equip": True},
            transform={"position": [-5.0, 0.75, 4.0], "scale": [0.28, 0.3, 1.15]},
        )
        gameplay_item(
            "GrenadePickup", "grenade", "throwable", [-2.5, 0.55, 5.0], [0.22, 0.48, 0.12],
            amount=3, scale=[0.42, 0.42, 0.42], mesh="builtin:sphere",
        )
        gameplay_item(
            "RiotShieldPickup", "shield", "shield", [3.0, 0.85, 5.5], [0.08, 0.42, 0.78],
            scale=[0.18, 1.0, 0.72], auto_equip=False,
        )
        gameplay_item(
            "AmmoPickup", "rifle_ammo", "ammo", [1.5, 0.45, 1.5], [0.95, 0.68, 0.12],
            amount=45, scale=[0.65, 0.35, 0.5], auto_equip=False,
        )
        gameplay_item(
            "MedkitPickup", "medkit", "health", [-1.5, 0.45, 1.5], [0.82, 0.12, 0.16],
            amount=35, scale=[0.55, 0.35, 0.55], auto_equip=False,
        )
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
            "node_id": "arena_fire", "operation": "combat.fire_penetrating_hitscan",
            "arguments": ["Player", 42.0, 120.0, 2, 0.72, 3.0, 30, 0.12],
        })
        world["tick"].append({
            "node_id": "arena_enemy_respawn", "operation": "ai.respawn_enemy",
            "arguments": ["ArenaEnemy", 0.0, 1.0, 6.0, 100.0, 3.0],
        })
        world["tick"].append({
            "node_id": "arena_ranged_enemy_respawn", "operation": "ai.respawn_enemy",
            "arguments": ["ArenaRangedEnemy", -6.0, 1.0, 8.0, 100.0, 3.0],
        })
        world["tick"].append({
            "node_id": "arena_match", "operation": "gameplay.arena_match",
            "arguments": ["Player", 300.0, 1000.0, 5.0],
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
            "node_id": "arena_enemy_damage_reaction", "operation": "ai.react_to_damage",
            "arguments": ["ArenaEnemy", 0.18, 30.0, 6.0, 4.8],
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
            "node_id": "arena_ranged_enemy_damage_reaction", "operation": "ai.react_to_damage",
            "arguments": ["ArenaRangedEnemy", 0.22, 26.0, 7.0, 5.2],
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
        world["rendering"].update({
            "exposure": 0.82,
            "sky_color": [0.012, 0.018, 0.03],
            "ambient_color": [0.055, 0.075, 0.105],
        })
        entities.append({"name": "PlayerFlashlight", "role": "flashlight", "light": {
            "type": "spot", "direction": [0.0, -0.08, 1.0], "intensity": 8.0,
            "range": 18.0, "inner_cone_degrees": 22.0, "outer_cone_degrees": 36.0,
            "casts_shadow": True, "enabled": True,
        }, "attachment": {
            # Use the camera basis for aim. Imported character roots can have a
            # bind-pose axis conversion that would rotate this beam away from the view.
            "parent": "RuntimeCamera", "position_offset": [0.0, -0.05, 0.26], "inherit_rotation": True,
        }})
        entities.append({
            "name": "EmergencyLight", "role": "emergency_light",
            "transform": {"position": [0.0, 3.2, 7.0]},
            "light": {
                "type": "point", "color": [1.0, 0.16, 0.08], "intensity": 1.65,
                # Keep the moving player flashlight as the single shadowed local light.
                # A second overlapping dynamic shadow map pushed this starter scene over
                # the pinned Unreal-relative GPU envelope without improving navigation.
                "range": 8.0, "casts_shadow": False, "enabled": True,
            },
        })
        corridor_material = [0.095, 0.12, 0.15]
        corridor_trim = [0.16, 0.2, 0.24]
        prop("CorridorLeftWall", "environment_architecture", [-3.6, 2.0, 7.5], corridor_material,
             transform={"position": [-3.6, 2.0, 7.5], "scale": [0.35, 4.0, 19.0]})
        prop("CorridorRightWall", "environment_architecture", [3.6, 2.0, 7.5], corridor_material,
             transform={"position": [3.6, 2.0, 7.5], "scale": [0.35, 4.0, 19.0]})
        prop("CorridorCeiling", "environment_architecture", [0.0, 4.15, 7.5], [0.06, 0.075, 0.095],
             transform={"position": [0.0, 4.15, 7.5], "scale": [7.5, 0.3, 19.0]})
        prop("IntakeBulkhead", "environment_architecture", [0.0, 2.0, -2.2], corridor_trim,
             transform={"position": [0.0, 2.0, -2.2], "scale": [7.5, 4.0, 0.35]})
        prop("ServicePartitionLeft", "navigation_obstacle", [-2.1, 1.5, 5.2], corridor_trim,
             transform={"position": [-2.1, 1.5, 5.2], "scale": [2.2, 3.0, 0.35]}, navigation_obstacle=True)
        prop("ServicePartitionRight", "navigation_obstacle", [2.3, 1.5, 10.5], corridor_trim,
             transform={"position": [2.3, 1.5, 10.5], "scale": [2.0, 3.0, 0.35]}, navigation_obstacle=True)
        prop("PipeRackLeft", "environment_prop", [-3.1, 2.7, 8.0], [0.2, 0.23, 0.25],
             transform={"position": [-3.1, 2.7, 8.0], "scale": [0.28, 0.28, 10.0]})
        # Start travel far enough ahead for the door to clear a sprinting
        # character and the viewmodel. The trigger measures pivot distance in 3D.
        height, lift_speed = 3.0, 5.0
        approach_speed = world["template_contract"]["default_state"]["controller"]["move_speed"]
        trigger = math.hypot(height / 2, 1.2 + approach_speed * height / lift_speed)
        prop("AutomaticDoor", "automatic_door", [0.0, height / 2, 15.5], [0.12, 0.16, 0.2],
             transform={"position": [0.0, height / 2, 15.5], "scale": [3.2, height, 0.3]}, trigger_distance=trigger)
        prop("Stalker", "enemy", [-1.6, 1.0, 9.0], [0.2, 0.035, 0.04], health=100,
             rigid_body={"mass": 85.0, "dynamic": True, "linear_damping": 0.12},
             navigation_agent={"radius": 0.45, "allowed_link_modes": ["walk"]})
        prop("CorridorBlocker", "navigation_obstacle", [1.8, 0.65, 4.0], [0.12, 0.14, 0.18],
             transform={"position": [1.8, 0.65, 4.0], "scale": [2.0, 1.3, 1.0]},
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
                "Player", trigger, height, lift_speed,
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
    elif key == ("third_person", "none"):
        world["hud_text"] = (
            "Third Person Adventure — collect all 5 trail beacons · WASD move, Space jump, mouse camera"
        )
        world["gameplay_state"].update({"pickups_collected": 0, "pickup_goal": 5, "objective_complete": False})
        world["ui"]["widgets"] = ["objective_tracker", "pickup_counter"]
        for index, position in enumerate((
            [-5.0, 1.0, 4.0], [-1.0, 1.0, 8.0], [4.0, 1.6, 7.0],
            [8.0, 2.7, 5.0], [11.0, 3.8, 8.0],
        ), start=1):
            prop(
                f"TrailBeacon{index}", "pickup", list(position),
                [0.08, 0.82, 1.0], pickup_value=1,
                collider={"shape": "sphere", "radius": 0.25, "trigger": True, "layer": 8},
                transform={"position": list(position), "rotation": [0.0, 15.0, 45.0],
                           "scale": [0.45, 0.45, 0.45]},
            )
        for index, (position, scale) in enumerate((
            ((-2.0, 0.25, 7.0), (4.0, 0.5, 3.0)),
            ((4.0, 0.55, 7.0), (3.0, 1.1, 3.0)),
            ((8.0, 0.9, 5.0), (3.0, 1.8, 3.0)),
            ((11.0, 1.35, 8.0), (3.0, 2.7, 3.0)),
        ), start=1):
            prop(
                f"AdventurePlatform{index}", "walkable_surface", list(position),
                [0.16, 0.34, 0.48],
                transform={"position": list(position), "scale": list(scale)},
            )
        from .template_gameplay import build_trail_environment
        entities.extend(build_trail_environment())
        world["tick"].append({
            "node_id": "adventure_pickups", "operation": "gameplay.collect_pickups",
            "arguments": [
                "Player", 1.5, world["gameplay_state"]["pickup_goal"], "objective_tracker", "Trail complete!",
            ],
        })
    elif key == ("third_person", "combat"):
        bindings.update({
            "attack": "MOUSE_LEFT", "target_lock": "MOUSE_MIDDLE", "dodge": "LEFT_ALT",
            "interact": "E", "guard": "Q",
        })
        world["hud_text"] = (
            "Third Person Combat — E pick up sword, shield, bombs, and healing · "
            "left click use equipped item, Q shield, middle click lock, Left Alt dodge"
        )
        world["gameplay_state"].update({
            "health": 100.0, "combo_count": 0, "target": "", "inventory_count": 0,
        })
        world["combat"] = {
            "damage_profile": "humanoid_default", "gore_mode": "reduced",
            "hit_volume_preview": True, "authoritative_damage": True,
            "melee_trace": {"shape": "capsule_sweep", "arc_degrees": 112.0},
        }
        world["ui"]["widgets"] = ["health_bar", "target_reticle", "combo_counter", "inventory_bar"]
        # Start within the forward melee sweep so the template's first attack
        # visibly demonstrates hit detection and AI damage response.
        prop("CombatEnemy", "enemy", [0.0, 1.0, 2.2], [0.75, 0.12, 0.1], health=100, ai_profile="melee",
             rigid_body={"mass": 80.0, "dynamic": True, "linear_damping": 0.1})
        gameplay_item(
            "SwordPickup", "sword", "sword", [1.5, 0.65, 1.0], [0.78, 0.82, 0.9],
            scale=[0.14, 0.14, 1.25],
        )
        gameplay_item(
            "ShieldPickup", "shield", "shield", [-1.5, 0.85, 1.0], [0.12, 0.38, 0.76],
            scale=[0.18, 1.05, 0.78], auto_equip=False,
        )
        gameplay_item(
            "BombPickup", "bomb", "throwable", [0.0, 0.5, 2.5], [0.18, 0.42, 0.12],
            amount=4, scale=[0.42, 0.42, 0.42], mesh="builtin:sphere",
        )
        gameplay_item(
            "HealthPotionPickup", "health_potion", "health", [3.0, 0.45, 1.5], [0.88, 0.08, 0.22],
            amount=30, scale=[0.35, 0.55, 0.35], mesh="builtin:sphere", auto_equip=False,
        )
        world["tick"].extend([
            {"node_id": "combat_target_lock", "operation": "combat.target_lock", "arguments": ["Player", 18.0]},
            {"node_id": "combat_melee", "operation": "combat.melee_sweep", "arguments": [
                "Player", 38.0, 2.55, 0.5, 112.0, 4, 0.42,
            ]},
            {"node_id": "combat_dodge", "operation": "combat.dodge", "arguments": ["Player", 11.0, 0.65]},
            {"node_id": "combat_enemy_chase", "operation": "ai.chase", "arguments": ["Player", 2.8, 1.6]},
            {"node_id": "combat_enemy_attack", "operation": "ai.melee_attack", "arguments": ["Player", 1.8, 12.0, 1.0]},
            {"node_id": "combat_enemy_damage_reaction", "operation": "ai.react_to_damage", "arguments": [
                "CombatEnemy", 0.2, 30.0, 6.0, 4.6,
            ]},
            {"node_id": "combat_enemy_respawn", "operation": "ai.respawn_enemy", "arguments": [
                "CombatEnemy", 0.0, 1.0, 2.2, 100.0, 3.0,
            ]},
            {"node_id": "combat_player_respawn", "operation": "gameplay.player_respawn", "arguments": [
                "Player", 100.0, 2.5, 1.25, 0.0, 1.0, 0.0,
            ]},
        ])
    elif key == ("third_person", "platforming"):
        bindings.update({"dash": "LEFT_SHIFT", "wall_jump": "SPACE"})
        world["hud_text"] = (
            "Third Person Platforming — WASD move, Space jump or wall-jump, Left Shift dash"
        )
        for index, position in enumerate(([3.0, 1.0, 4.0], [6.0, 2.2, 5.0], [9.0, 3.4, 6.0])):
            prop(f"Platform{index + 1}", "platforming_obstacle", list(position), [0.18, 0.55, 0.85],
                 transform={"position": list(position), "scale": [2.6, 1.0, 2.6]})
        # The finish is a player-only trigger above the last landing.
        finish = [position[0], position[1] + 1.1, position[2]]
        prop("SummitBeacon", "route_goal", finish, [0.98, 0.73, 0.14],
             transform={"position": finish, "scale": [0.45, 0.7, 0.45]},
             collider={"shape": "box", "half_extents": [1.6, 0.8, 1.6],
                       "trigger": True, "layer": 8, "mask": 4})
        record_goal("Player.reached_route_goal", ("SummitBeacon.overlapping", 1))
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
        bindings.update({"drop_through": "S", "interact": "E", "attack": "MOUSE_LEFT"})
        if recipe.template_id != "third_person":
            bindings.update({"dash": "LEFT_SHIFT", "wall_jump": "SPACE"})
        for index, position in enumerate((
            [2.5, 1.3, 0.0], [5.0, 2.2, 0.0], [7.0, 3.0, 0.0],
            [9.5, 3.8, 0.0], [12.5, 2.0, 0.0],
        ), start=1):
            prop(
                f"Coin{index}", "pickup", list(position), [1.0, 0.72, 0.06],
                pickup_value=1,
                transform={"position": list(position), "scale": [0.28, 0.28, 0.28]},
                render={"mesh": "builtin:sphere", "base_color": [1.0, 0.72, 0.06],
                        "roughness": 0.24, "metallic": 0.55},
                collider={"shape": "sphere", "radius": 0.28, "trigger": True, "layer": 8},
            )
        gameplay_item(
            "HealthPickup", "health_potion", "health", [6.0, 2.15, 0.0], [0.9, 0.08, 0.2],
            amount=25, scale=[0.34, 0.46, 0.34], mesh="builtin:sphere",
            auto_equip=False,
        )
        gameplay_item(
            "ThrowingOrbPickup", "throwing_orb", "throwable", [10.5, 3.1, 0.0], [0.3, 0.65, 1.0],
            amount=3, scale=[0.38, 0.38, 0.38], mesh="builtin:sphere",
        )
        prop(
            "DropPlatform", "drop_through_platform", [7.0, 2.25, 0.0], [0.24, 0.58, 0.28],
            one_way=True,
            transform={"position": [7.0, 2.25, 0.0], "scale": [2.8, 0.3, 2.0]},
        )
        if recipe.template_id != "third_person":
            for index, (position, scale) in enumerate((
                ([2.5, 0.35, 0.0], [3.2, 0.7, 2.0]),
                ([5.0, 1.15, 0.0], [2.2, 0.45, 2.0]),
                ([9.5, 2.05, 0.0], [2.8, 0.45, 2.0]),
                ([13.0, 0.75, 0.0], [3.0, 1.5, 2.0]),
            )):
                prop(
                    f"Platform{index + 1}", "platforming_obstacle", list(position),
                    [0.18, 0.48, 0.22], transform={"position": list(position), "scale": list(scale)},
                )
        else:
            # Leave a take-off point within the unaided jump arc of the
            # one-way ledge. This variant does not grant a dash or wall jump.
            prop("LaunchStep", "platforming_obstacle", [4.2, 0.48, 0.0], [0.18, 0.48, 0.22],
                 transform={"position": [4.2, 0.48, 0.0], "scale": [2.4, 0.96, 2.0]})
        # The native collector owns scoring pickups. Health and weapons go
        # through the item system and cannot advance the objective.
        goal = sum(actor.get("role") == "pickup" for actor in entities)
        world["gameplay_state"].update(pickups_collected=0, pickup_goal=goal, objective_complete=False)
        world["ui"]["widgets"].extend(["objective_tracker", "pickup_counter"])
        world["tick"].extend([
            {"node_id": "side_scroller_pickups", "operation": "gameplay.collect_pickups",
             "arguments": ["Player", 1.5, goal, "objective_tracker", "All coins collected!"]},
            {"node_id": "side_scroller_drop", "operation": "platform.drop_through", "arguments": ["Player", 0.35]},
        ])
        if recipe.template_id == "third_person":
            world["hud_text"] = (
                "Third Person Side Scroller — A/D move, Space jump, S drop through, E interact"
            )
            # Keep the solid silhouette behind the 2D movement plane. Extend
            # the trigger to the lane and preserve its original in-plane reach.
            panel_depth = 1.0
            prop("InteractionSwitch", "interactable", [2.0, 1.0, panel_depth], [0.95, 0.35, 0.12], active=False,
                 collider={"shape": "box", "half_extents": [0.5, 0.5, panel_depth + 0.5], "trigger": True,
                           "layer": 8, "mask": 4})
            world["tick"].append({
                "node_id": "side_scroller_interact", "operation": "gameplay.interact_nearby",
                "arguments": ["Player", math.hypot(2.5, panel_depth)],
            })
            record_goal("Player.route_complete", ("InteractionSwitch.active", 1),
                        ("Player.pickups_collected", goal))
        if recipe.template_id != "third_person":
            world["tick"].extend([
                {"node_id": "platform_dash", "operation": "character.dash", "arguments": ["Player", 14.0, 0.55]},
                {"node_id": "platform_wall_jump", "operation": "character.wall_jump", "arguments": [
                    "Player", 7.5, 7.5, 0.2,
                ]},
            ])
        if recipe.template_id == "pixel_platformer":
            world["hud_text"] = (
                "8-Bit Platformer — collect all 5 coins · A/D move, Space jump, Shift dash, S drop through"
            )
        elif recipe.template_id == "side_scroller":
            world["hud_text"] = (
                "Side Scroller — collect all 5 coins · A/D move, Space jump or wall-jump, "
                "Shift dash, S drop through"
            )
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
        world["combat"] = {
            "damage_profile": "fighter_default", "gore_mode": "none",
            "hit_volume_preview": True, "authoritative_damage": True,
            "directional_reactions": True, "rollback_safe": True,
        }
        world["ui"]["widgets"] = ["player_health_bar", "opponent_health_bar", "round_timer", "round_score"]
        world["tick"] = [
            row for row in world["tick"] if row.get("operation") != "camera.follow"
        ]
        world["tick"].extend([
            {"node_id": "fighting_versus", "operation": "fighting.versus", "arguments": [
                "Player", "Opponent", 90.0, 2, 12.0, 20.0, 1.8, 1.0,
            ]},
            {"node_id": "fighting_camera", "operation": "camera.frame_pair", "arguments": [
                "RuntimeCamera", "Player", "Opponent", 2.0, -7.2, 5.5, 12.0,
            ]},
        ])
    elif key == ("top_down", "none"):
        bindings["click_move"] = "MOUSE_LEFT"
        world["hud_text"] = "Top Down — left click a reachable point to move; WASD also moves directly"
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
        record_goal("Squad.reached_command_target", *(
            (actor["name"] + ".reached_move_target", 1) for actor in entities
            if actor["role"] == "strategy_unit"
        ), sticky=False)
    elif key == ("top_down", "twin_stick"):
        bindings.update({"aim": "MOUSE_POSITION", "fire": "MOUSE_LEFT"})
        world["hud_text"] = "Twin Stick — WASD move, mouse or right stick aim, left click or trigger fire"
        prop("TwinStickEnemy", "enemy", [6.0, 0.9, 6.0], [0.82, 0.1, 0.08], health=50,
             transform={"position": [6.0, 0.9, 6.0], "scale": [0.9, 1.8, 0.9]},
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
            "throttle": "W", "brake": "S", "reverse": "R", "steer": "A/D", "handbrake": "SPACE",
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
        from ..runtime.tc_vehicle_dynamics_service import vehicle_rig_preset
        from ..runtime.vehicle_linkage import fit_steering_linkage

        rig = vehicle_rig_preset()
        rig.update(mass=1500., maximum_steer_angle=35., center_of_mass_offset=[0., .25, 0.],
                   anti_roll_stiffness=9000. if recipe.variant_id == "offroad" else 7500.)
        # Match the existing laden ride height. This starter is balanced between
        # both axles, so the static squash follows the quarter-car wheel load.
        radial_stiffness = 300_000.0
        static_squash = rig["mass"] * 9.81 / (len(rig["wheels"]) * radial_stiffness)
        for wheel in rig["wheels"]:
            x, _, z = wheel["mount_position"]
            wheel.update(mount_position=[math.copysign(.815, x), .56 - static_squash, math.copysign(1.31, z)],
                         radius=.35, radial_stiffness=radial_stiffness)
            if recipe.variant_id == "offroad":
                wheel.update(spring_stiffness=38000., spring_damping=5200.)
        player["vehicle_rig"] = fit_steering_linkage(rig)
        player["create_wheel_meshes"] = True
        # The tires support the chassis. Keep the body collider above their contact plane.
        player["collider"].update(half_extents=[.93, .435, 2.10], center_offset=[0., .61, 0.])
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
                "RuntimeCamera", "PlayerVehicle", *world["template_contract"]["default_state"]["camera"]["position"], 1.0, 0.0, 10.0,
            ]},
        ]
        world["hud_text"] = (
            "Vehicle — W accelerate, S brake, R reverse, A/D steer, Space handbrake, "
            "L headlights, Backspace reset"
        )
        world["gameplay_state"] = {"template": recipe.qualified_id, "speed_kph": 0.0, "headlights": False}
        world["ui"]["widgets"] = ["speedometer"]
        if recipe.variant_id == "time_trial":
            world["gameplay_state"].update({"lap_time": 0.0, "best_time": None, "checkpoint": 0})
            world["ui"]["widgets"].extend(["lap_timer", "best_time", "lap_count"])
            for index, (x, z) in enumerate((
                (0.0, 8.0), (4.0, 16.0), (-4.0, 24.0),
                (0.0, 34.0), (5.0, 44.0), (0.0, 56.0),
            )):
                prop(
                    f"Checkpoint{index + 1}", "race_checkpoint", [x, 1.0, z],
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
        else:
            prop("CourseFinish", "course_finish", [0.0, 1.0, 30.0], [0.1, 0.85, 0.3],
                 collider={"shape": "box", "half_extents": [3.0, 2.0, 0.6],
                           "trigger": True, "layer": 8, "mask": 4})
            world["tick"][0]["arguments"].append("CourseFinish")
            world["hud_text"] += " · Drive through the finish arch"
            world["ui"]["widgets"].append("course_progress")
        if recipe.variant_id == "offroad":
            world["simulation"]["surface_profile"] = "offroad"
            for index, x in ((1, -5.0), (3, 5.0)):
                prop(f"OffroadMound{index}", "offroad_obstacle", [x, 0.5, 10.0], [0.32, 0.22, 0.12])
            # The centre obstacle has sloped collision on both faces. Its leading
            # edge starts below grade so the chassis can climb from either end.
            for name, role, z, pitch in (
                ("OffroadMound2", "offroad_obstacle", 9.0, -4.0),
                ("MoundDescent", "walkable_surface", 15.0, 4.0),
            ):
                position = [0.0, 0.09, z]
                prop(name, role, position, [0.45, 0.31, 0.19],
                     transform={"position": position, "rotation": [pitch, 0.0, 0.0],
                                "scale": [7.2, 0.2, 6.05]},
                     render={"mesh": "builtin:cube", "surface_role": "incline",
                             "base_color": [0.45, 0.31, 0.19]},
                     collider={"shape": "box", "half_extents": [0.5, 0.5, 0.5], "layer": 1})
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
            {"node_id": "xr_grab", "operation": "xr.grab",
             "arguments": ["XROrigin", 2.0, "PlacementGoal", "GrabCube"]},
            {"node_id": "xr_camera", "operation": "camera.follow", "arguments": [
                # The packaged desktop fallback needs an observer camera. A
                # device-backed build replaces this with the tracked HMD pose.
                "RuntimeCamera", "XROrigin", *world["template_contract"]["default_state"]["camera"]["position"], 1.0, 0.0, 14.0,
            ]},
        ]
        bindings.update({"teleport": "SPACE", "grab": "F", "reload": "R"})
        world["ui"]["widgets"] = ["crate_progress"]
        world["hud_text"] = (
            "VR · Space to teleport to the crate · Hold F and teleport again · "
            "Release over the green pad · R to reset"
        )
        prop("GrabTable", "xr_table", [1.1, 0.35, 5.0], [0.25, 0.42, 0.68],
             transform={"position": [1.1, 0.35, 5.0], "scale": [1.2, 0.7, 1.2]})
        prop("GrabCube", "grabbable", [1.1, 1.05, 5.0], [0.9, 0.35, 0.08], grabbable=True,
             transform={"position": [1.1, 1.05, 5.0], "scale": [0.7, 0.7, 0.7]})
        prop("PlacementPad", "xr_table", [0.0, 0.28, 9.0], [0.1, 0.95, 0.5],
             transform={"position": [0.0, 0.28, 9.0], "scale": [1.1, 0.56, 1.1]},
             collider={"shape": "box", "half_extents": [0.5, 0.5, 0.5], "layer": 1},
             render={"mesh": "builtin:cube", "base_color": [0.1, 0.95, 0.5],
                     "emissive": [0.03, 0.32, 0.15]})
        prop("PlacementGoal", "xr_drop_zone", [0.0, 0.91, 9.0], [0.1, 0.95, 0.5],
             render={}, collider={"shape": "box", "half_extents": [0.58, 0.55, 0.58],
                                  "trigger": True, "layer": 8, "mask": 2})
    elif key == ("handheld_ar", "standard"):
        player = next(entity for entity in entities if entity.get("role") == "player")
        player.update({"name": "ARSession", "role": "ar_session", "ar_session": {
            "plane_detection": ["horizontal", "vertical"], "light_estimation": True,
            "tracked_camera": True, "autostart": True,
        }})
        player.pop("character_controller", None)
        player.pop("render", None)
        world["tick"] = [
            {"node_id": "ar_place", "operation": "ar.place", "arguments": ["ARSession", "PlaceableObject", 2.0, 1]},
            {"node_id": "ar_reset", "operation": "ar.reset_session", "arguments": ["ARSession", "PlaceableObject"]},
            {"node_id": "ar_camera", "operation": "camera.follow", "arguments": [
                # Desktop qualification previews the tracked-camera scene from
                # outside the origin; real mobile builds use the device pose.
                "RuntimeCamera", "ARSession", *world["template_contract"]["default_state"]["camera"]["position"], 1.0, 0.0, 14.0,
            ]},
        ]
        bindings.update({"place_object": "SPACE", "reset_ar_session": "F"})
        world["ui"]["widgets"] = ["ar_progress"]
        world["hud_text"] = (
            "Handheld AR — scan a surface, tap to place, reset the session from the AR menu · "
            "desktop preview: Space place, F reset"
        )
        prop("PlaceableObject", "ar_placeable", [-1.75, 0.5, 1.0], [0.15, 0.7, 0.9], placement_mode="detected_plane")

    combat_test_layouts = {
        ("playable_sandbox", "standard"): ([6.0, 0.9, 6.0], [1.5, 0.65, 1.2]),
        ("first_person", "none"): ([6.0, 0.9, 6.0], [1.5, 0.65, 1.2]),
        ("third_person", "none"): ([6.0, 0.9, 2.0], [1.5, 0.65, 1.2]),
        ("third_person", "platforming"): ([5.0, 0.9, 1.5], [1.5, 0.65, 1.0]),
        ("third_person", "side_scroller"): ([4.0, 0.9, 0.0], [1.2, 0.65, 0.0]),
        ("side_scroller", "platformer"): ([4.0, 0.9, 0.0], [1.2, 0.65, 0.0]),
        ("pixel_platformer", "8bit"): ([4.0, 0.9, 0.0], [1.2, 0.65, 0.0]),
    }
    if key in combat_test_layouts:
        enemy, sword = combat_test_layouts[key]
        # Start above authored solids, including raised platform courses.
        for actor in entities:
            if actor.get("role") != "platforming_obstacle":
                continue
            x, y, z = actor["transform"]["position"]
            w, h, depth = actor["transform"].get("scale", [1.0] * 3)
            for spawn, clearance in ((enemy, 0.9), (sword, 0.65)):
                if abs(spawn[0] - x) <= w / 2 + 0.45 and abs(spawn[2] - z) <= depth / 2 + 0.45:
                    spawn[1] = max(spawn[1], y + h / 2 + clearance)
        combat_test_encounter(enemy, sword)
    if key in {("first_person", "survival_horror"), ("top_down", "twin_stick")}:
        world["tick"].extend([
            {"node_id": "pursuer_strike", "operation": "ai.melee_attack",
             "arguments": ["Player", 2.0, 25.0, 0.85]},
            {"node_id": "return_to_spawn", "operation": "gameplay.player_respawn",
             "arguments": ["Player", 100.0, 2.0, 1.5, 0.0, 0.0, 0.0]},
        ])
        if recipe.variant_id == "twin_stick":
            world["tick"].append({"node_id": "restart_pursuit", "operation": "ai.respawn_enemy",
                                  "arguments": ["TwinStickEnemy", 6.0, 0.9, 6.0, 50.0, 3.0]})

    world["vertical_slice"] = _representative_vertical_slice(world, recipe)
    world["level_map"] = _representative_level_map(world, recipe)
    if "checkpoints" in recipe.features:
        _fit_course_floor(world)
    widgets = world["ui"].setdefault("widgets", [])
    if world["level_map"].get("minimap_enabled") is True and "minimap" not in widgets:
        widgets.append("minimap")
    elif world["level_map"].get("minimap_enabled") is False:
        widgets[:] = [widget for widget in widgets if widget != "minimap"]
    add_starter_art(world, _STARTER_TEMPLATE_ART, recipe, courtyard=_uses_courtyard(recipe))
    _apply_representative_presentation(world, recipe)
    world["player_experience"] = _template_player_experience(world, recipe)
    widget_ids = list(dict(world.get("ui") or {}).get("widgets") or ())
    if widget_ids:
        world["ui_document"] = _template_ui_document(widget_ids, world=world)
        if world["gameplay_state"].get("pickup_goal"):
            for widget in world["ui_document"]["widgets"]:
                if widget["id"] == "objective_tracker":
                    widget["text"] = "Collect all coins" if recipe.camera_mode == "side" else "Collect the trail beacons"
                elif widget["id"] == "pickup_counter":
                    widget.update(secondary_binding="Player.pickup_goal", separator=" / ", suffix="")


def _template_player_experience(world: Mapping[str, Any], recipe: GameTemplateVariant) -> dict[str, Any]:
    """Describe the playable first minute using the same authored bindings as runtime."""

    objectives = {
        ("blank", "none"): "Build the first playable rule or actor in this intentionally empty level.",
        ("playable_sandbox", "standard"): "Move, jump, pick up the sword, and defeat the respawning training enemy.",
        ("third_person", "none"): "Collect all five trail beacons. Fight the training enemy or run past it.",
        ("third_person", "combat"): "Lock onto the enemy, evade its attacks, and complete a melee combo.",
        ("third_person", "platforming"): "Defeat the training enemy, then reach the highest platform using jumps, wall-jumps, and the air dash.",
        ("third_person", "side_scroller"): "Collect all five coins. Use the switch and cross the one-way platform.",
        ("first_person", "none"): "Pick up the sword and defeat the respawning enemy while testing first-person movement.",
        ("first_person", "arena_shooter"): "Defeat enemies, collect the heavy launcher, and build score before time expires.",
        ("first_person", "survival_horror"): "Manage stamina and the flashlight while reaching the automatic door past the stalker.",
        ("side_scroller", "platformer"): "Collect all five coins using dash and wall-jump. Avoid or fight the training enemy.",
        ("pixel_platformer", "8bit"): "Collect all five coins. Dash across the platforms and dodge or fight the training enemy.",
        ("fighting", "versus"): "Win two rounds using movement, attacks, guard, and throws.",
        ("top_down", "none"): "Click a reachable destination and navigate around the obstacle.",
        ("top_down", "strategy"): "Select the squad, assign a control group, and command it across the tactical route.",
        ("top_down", "twin_stick"): "Move independently from aim and defeat the pursuing enemy with projectiles.",
        ("vehicle", "none"): "Drive the course, test steering and handbrake control, then reset the vehicle.",
        ("vehicle", "time_trial"): "Pass every checkpoint in order and improve the recorded lap time.",
        ("vehicle", "offroad"): "Cross the uneven obstacle route while keeping the vehicle under control.",
        ("virtual_reality", "standard"): "Teleport to the table, carry the crate to the green pad and release it.",
        ("handheld_ar", "standard"): "Detect a surface, place the object, and verify session reset.",
    }
    key = (recipe.template_id, recipe.variant_id)
    bindings = dict(world.get("input_bindings") or {})
    roles = {str(row.get("role") or "") for row in world.get("entities") or () if isinstance(row, Mapping)}
    if recipe.template_id == "blank":
        recovery = "Use editor undo or reset the scene after authoring changes."
    elif recipe.template_id == "vehicle":
        recovery = "Press Backspace to restore the vehicle to its starting transform."
    elif recipe.template_id == "handheld_ar":
        recovery = "Reset the AR session from the device menu; use F in desktop preview."
    elif recipe.template_id == "virtual_reality":
        recovery = "Press R in desktop preview to restore the origin and crate."
    elif key == ("third_person", "none"):
        recovery = "After defeat you respawn with your beacons. Stop and play again to start a fresh run."
    elif "reset_volume" in roles:
        recovery = "Falling out of the level restores the player to the authored spawn."
    else:
        recovery = "Restart Play in Editor to restore the authored starting state."
    widgets = list(dict(world.get("ui") or {}).get("widgets") or ())
    return {
        "first_play_ready": True,
        "objective": objectives[key],
        "controls": [
            {"action": str(action), "binding": str(binding)}
            for action, binding in sorted(bindings.items())
        ],
        "hud_hint": str(world.get("hud_text") or ""),
        "feedback": widgets or ["world_motion", "camera_response"],
        "recovery": recovery,
    }


def _representative_vertical_slice(world: Mapping[str, Any], recipe: GameTemplateVariant) -> dict[str, Any]:
    """Define an honest playable loop: showcase slice or minimum viable template."""

    key = (recipe.template_id, recipe.variant_id)
    profiles: dict[tuple[str, str], dict[str, Any]] = {
        ("third_person", "none"): {
            "loop": "exploration_collectathon", "objective_seconds": 300,
            "steps": ["learn_movement", "cross_ramp", "collect_5_beacons", "reach_high_platform"],
            "success": "Player.pickups_collected >= 5", "failure": "enter_reset_volume",
            "restart": "automatic_spawn_restore",
            "audio_events": ["pickup", "objective_complete", "fall", "respawn"],
            "effect_events": ["pickup_burst", "objective_pulse", "respawn_flash"],
        },
        ("first_person", "arena_shooter"): {
            "loop": "five_minute_arena", "objective_seconds": 300,
            "steps": ["collect_heavy_launcher", "survive_enemy_pressure", "build_score", "finish_match"],
            "success": "Player.match_over and Player.score > 0", "failure": "Player.health <= 0",
            "restart": "timed_safe_spawn_respawn",
            "audio_events": ["weapon_fire", "weapon_reload", "enemy_hit", "player_hit", "respawn", "match_end"],
            "effect_events": ["muzzle_flash", "impact_spark", "damage_vignette", "respawn_flash"],
        },
        ("fighting", "versus"): {
            "loop": "best_of_three_fight", "objective_seconds": 300,
            "steps": ["approach", "attack_or_throw", "guard_or_evade", "win_two_rounds"],
            "success": "Player.rounds >= 2 or Opponent.rounds >= 2", "failure": "round_health_reaches_zero",
            "restart": "automatic_round_reset",
            "audio_events": ["round_start", "hit_light", "hit_heavy", "guard", "throw", "knockout"],
            "effect_events": ["hit_spark", "guard_flash", "camera_shake", "knockout_freeze"],
        },
        ("side_scroller", "platformer"): {
            "loop": "five_coin_platform_route", "objective_seconds": 300,
            "steps": ["learn_jump", "collect_5_coins", "use_dash", "wall_jump", "reach_route_end"],
            "success": "Player.pickups_collected >= 5", "failure": "enter_reset_volume",
            "restart": "automatic_spawn_restore",
            "audio_events": ["jump", "dash", "coin", "fall", "respawn", "route_complete"],
            "effect_events": ["dash_trail", "coin_burst", "landing_dust", "route_complete_burst"],
        },
        ("vehicle", "time_trial"): {
            "loop": "six_checkpoint_time_trial", "objective_seconds": 300,
            "steps": ["launch", "clear_6_checkpoints", "finish_lap", "beat_best_time"],
            "success": "PlayerVehicle.lap_count >= 1", "failure": "vehicle_stalled_or_overturned",
            "restart": "reset_vehicle_action",
            "audio_events": ["engine_idle", "engine_load", "tire_scrub", "checkpoint", "lap_complete"],
            "effect_events": ["tire_dust", "brake_light", "checkpoint_flash", "lap_complete_burst"],
        },
    }
    profiles.update({
        ("blank", "none"): {
            "loop": "blank_authoring_start", "objective_seconds": 60,
            "steps": ["place_actor", "save_level", "enter_play_mode"],
            "success": "authored_actor_visible_in_play", "failure": "level_has_no_spawn_or_camera",
            "restart": "return_to_editor", "audio_events": ["template_start", "save", "play"],
            "effect_events": ["selection_pulse", "play_transition"],
        },
        ("playable_sandbox", "standard"): {
            "loop": "sandbox_training_encounter", "objective_seconds": 120,
            "steps": ["learn_movement", "pick_up_sword", "defeat_training_enemy"],
            "success": "TrainingEnemy.health <= 0", "failure": "Player.health <= 0",
            "restart": "player_and_enemy_respawn", "audio_events": ["pickup", "enemy_hit", "victory"],
            "effect_events": ["pickup_burst", "hit_spark", "victory_pulse"],
        },
        ("third_person", "combat"): {
            "loop": "lock_on_combat_trial", "objective_seconds": 120,
            "steps": ["lock_target", "dodge_attack", "complete_combo"],
            "success": "CombatEnemy.health <= 0", "failure": "Player.health <= 0",
            "restart": "combatants_respawn", "audio_events": ["target_lock", "melee_hit", "victory"],
            "effect_events": ["lock_reticle", "hit_spark", "dodge_trail"],
        },
        ("third_person", "platforming"): {
            "loop": "movement_ability_ascent", "objective_seconds": 150,
            "steps": ["clear_jump", "wall_jump", "air_dash_to_goal"],
            "success": "Player.reached_route_goal", "failure": "enter_reset_volume",
            "restart": "automatic_spawn_restore", "audio_events": ["jump", "dash", "goal"],
            "effect_events": ["landing_dust", "dash_trail", "goal_burst"],
        },
        ("third_person", "side_scroller"): {
            "loop": "side_route_switch", "objective_seconds": 120,
            "steps": ["collect_pickup", "activate_switch", "cross_one_way_platform"],
            "success": "Player.route_complete", "failure": "enter_reset_volume",
            "restart": "automatic_spawn_restore", "audio_events": ["pickup", "switch", "goal"],
            "effect_events": ["pickup_burst", "switch_flash", "goal_burst"],
        },
        ("first_person", "none"): {
            "loop": "first_person_training", "objective_seconds": 120,
            "steps": ["pick_up_sword", "approach_enemy", "defeat_enemy"],
            "success": "TrainingEnemy.health <= 0", "failure": "Player.health <= 0",
            "restart": "player_and_enemy_respawn", "audio_events": ["pickup", "melee_hit", "victory"],
            "effect_events": ["pickup_burst", "hit_spark", "victory_pulse"],
        },
        ("first_person", "survival_horror"): {
            "loop": "maintenance_corridor_escape", "objective_seconds": 180,
            "steps": ["manage_flashlight", "evade_stalker", "reach_and_open_exit"],
            "success": "AutomaticDoor.open_fraction >= 1", "failure": "Player.health <= 0",
            "restart": "checkpoint_spawn_restore",
            "audio_events": ["flashlight_toggle", "stalker_alert", "door_unlock", "player_caught", "checkpoint"],
            "effect_events": ["flashlight_flicker", "alert_pulse", "door_release", "damage_vignette", "checkpoint_flash"],
        },
        ("top_down", "none"): {
            "loop": "click_navigation_trial", "objective_seconds": 90,
            "steps": ["choose_destination", "navigate_obstacle", "reach_marker"],
            "success": "Player.reached_move_target", "failure": "path_unreachable",
            "restart": "choose_new_destination", "audio_events": ["move_order", "path_blocked", "goal"],
            "effect_events": ["destination_marker", "path_preview", "goal_burst"],
        },
        ("top_down", "strategy"): {
            "loop": "squad_command_trial", "objective_seconds": 150,
            "steps": ["select_squad", "assign_control_group", "cross_tactical_route"],
            "success": "Squad.reached_command_target", "failure": "Squad.alive_count == 0",
            "restart": "reset_squad", "audio_events": ["selection", "move_order", "objective_complete"],
            "effect_events": ["selection_ring", "command_marker", "objective_pulse"],
        },
        ("top_down", "twin_stick"): {
            "loop": "independent_aim_survival", "objective_seconds": 120,
            "steps": ["move_and_aim", "kite_enemy", "defeat_enemy"],
            "success": "TwinStickEnemy.health <= 0", "failure": "Player.health <= 0",
            "restart": "combatants_respawn", "audio_events": ["weapon_fire", "enemy_hit", "victory"],
            "effect_events": ["muzzle_flash", "impact_spark", "victory_pulse"],
        },
        ("pixel_platformer", "8bit"): {
            "loop": "pixel_coin_route", "objective_seconds": 150,
            "steps": ["collect_coins", "use_dash", "reach_pixel_goal"],
            "success": "Player.pickups_collected >= 5", "failure": "enter_reset_volume",
            "restart": "automatic_spawn_restore", "audio_events": ["jump", "coin", "route_complete"],
            "effect_events": ["coin_burst", "dash_trail", "route_complete_burst"],
        },
        ("vehicle", "none"): {
            "loop": "vehicle_handling_trial", "objective_seconds": 120,
            "steps": ["accelerate", "steer_course", "handbrake_and_reset"],
            "success": "PlayerVehicle.reached_course_end", "failure": "vehicle_stalled_or_overturned",
            "restart": "reset_vehicle_action", "audio_events": ["engine_idle", "engine_load", "reset"],
            "effect_events": ["tire_dust", "brake_light", "reset_flash"],
        },
        ("vehicle", "offroad"): {
            "loop": "offroad_obstacle_crossing", "objective_seconds": 150,
            "steps": ["climb_mound", "control_suspension", "reach_route_end"],
            "success": "PlayerVehicle.reached_course_end", "failure": "vehicle_stalled_or_overturned",
            "restart": "reset_vehicle_action", "audio_events": ["engine_load", "suspension_hit", "goal"],
            "effect_events": ["tire_dust", "suspension_dust", "goal_burst"],
        },
        ("virtual_reality", "standard"): {
            "loop": "vr_teleport_and_grab", "objective_seconds": 90,
            "steps": ["teleport_to_table", "grab_cube", "place_cube_at_goal"],
            "success": "GrabCube.placed_at_goal", "failure": "tracked_pose_unavailable",
            "restart": "reset_xr_origin", "audio_events": ["teleport", "grab", "place"],
            "effect_events": ["teleport_arc", "grab_highlight", "placement_pulse"],
        },
        ("handheld_ar", "standard"): {
            "loop": "ar_scan_and_place", "objective_seconds": 90,
            "steps": ["detect_surface", "place_object", "reset_session"],
            "success": "PlaceableObject.placed", "failure": "surface_tracking_lost",
            "restart": "reset_ar_session", "audio_events": ["surface_found", "place", "reset"],
            "effect_events": ["surface_grid", "placement_pulse", "reset_flash"],
        },
    })
    profile = profiles.get(key)
    if profile is None:
        raise KeyError(f"Missing authored minimum-viable loop for {recipe.qualified_id}")
    showcase = key in {
        ("third_person", "none"), ("first_person", "arena_shooter"),
        ("fighting", "versus"), ("side_scroller", "platformer"),
        ("vehicle", "time_trial"),
    }
    return {
        "enabled": True,
        "status": "five_minute_slice" if showcase else "minimum_viable_template",
        "scope": "showcase_vertical_slice" if showcase else "minimum_viable_product",
        "authored_profile": True,
        **profile,
    }


def _representative_level_map(world: Mapping[str, Any], recipe: GameTemplateVariant) -> dict[str, Any]:
    """Return an authored or entity-derived objective map for every catalog template."""

    profiles: dict[tuple[str, str], dict[str, Any]] = {
        ("third_person", "none"): {
            "map_id": "adventure_ridge", "display_name": "Adventure Ridge",
            "bounds": [-16.0, -12.0, 16.0, 18.0], "spawn": [0.0, 1.0, -6.0],
            "landmarks": [
                {"id": "spawn", "label": "Trailhead", "kind": "spawn", "position": [0.0, 0.0, -6.0]},
                {"id": "ramp", "label": "Training Ramp", "kind": "traversal", "position": [0.0, 0.0, 3.0]},
                {"id": "beacons", "label": "Beacon Trail", "kind": "objective", "position": [4.0, 0.0, 7.0]},
                {"id": "summit", "label": "Ridge Summit", "kind": "goal", "position": [11.0, 0.0, 8.0]},
            ],
            "objective_route": ["spawn", "ramp", "beacons", "summit"],
            "recovery_zones": [{"id": "ridge_fall_reset", "bounds": [-18.0, -14.0, 18.0, 20.0], "reset_height": -8.0}],
        },
        ("first_person", "arena_shooter"): {
            "map_id": "reactor_arena", "display_name": "Reactor Arena",
            "bounds": [-24.0, -24.0, 24.0, 24.0], "spawn": [0.0, 1.0, -8.0],
            "landmarks": [
                {"id": "south_spawn", "label": "South Spawn", "kind": "spawn", "position": [0.0, 0.0, -8.0]},
                {"id": "launcher", "label": "Heavy Launcher", "kind": "weapon", "position": [-5.0, 0.0, 4.0]},
                {"id": "cover", "label": "Central Cover", "kind": "combat", "position": [3.5, 0.0, 3.0]},
                {"id": "jump_pad", "label": "North Jump Pad", "kind": "traversal", "position": [0.0, 0.0, 8.0]},
            ],
            "objective_route": ["south_spawn", "launcher", "cover", "jump_pad"],
            "recovery_zones": [{"id": "arena_respawn", "bounds": [-26.0, -26.0, 26.0, 26.0], "reset_height": -5.0}],
        },
        ("fighting", "versus"): {
            "map_id": "versus_stage", "display_name": "Versus Stage",
            "bounds": [-7.0, -3.0, 7.0, 3.0], "spawn": [-3.0, 0.04, 0.0],
            "landmarks": [
                {"id": "p1", "label": "Player 1", "kind": "spawn", "position": [-3.0, 0.0, 0.0]},
                {"id": "center", "label": "Center Ring", "kind": "combat", "position": [0.0, 0.0, 0.0]},
                {"id": "p2", "label": "Player 2", "kind": "spawn", "position": [3.0, 0.0, 0.0]},
                {"id": "boundary", "label": "Stage Boundary", "kind": "hazard", "position": [6.5, 0.0, 0.0]},
            ],
            "objective_route": ["p1", "center", "p2", "boundary"],
            "recovery_zones": [{"id": "round_reset", "bounds": [-8.0, -4.0, 8.0, 4.0], "reset_height": -4.0}],
        },
        ("side_scroller", "platformer"): {
            "map_id": "canopy_run", "display_name": "Canopy Run",
            "bounds": [-4.0, -2.0, 16.0, 2.0], "spawn": [0.0, 1.0, 0.0],
            "landmarks": [
                {"id": "start", "label": "Start", "kind": "spawn", "position": [0.0, 0.0, 0.0]},
                {"id": "low_platforms", "label": "Lower Platforms", "kind": "traversal", "position": [3.0, 0.0, 0.0]},
                {"id": "drop_platform", "label": "Drop Platform", "kind": "traversal", "position": [7.0, 0.0, 0.0]},
                {"id": "finish", "label": "Route Finish", "kind": "goal", "position": [12.0, 0.0, 0.0]},
            ],
            "objective_route": ["start", "low_platforms", "drop_platform", "finish"],
            "recovery_zones": [{"id": "platform_fall_reset", "bounds": [-5.0, -3.0, 17.0, 3.0], "reset_height": -6.0}],
        },
        ("vehicle", "time_trial"): {
            "map_id": "switchback_circuit", "display_name": "Switchback Circuit",
            "bounds": [-14.0, -8.0, 14.0, 64.0], "spawn": [0.0, 1.0, 0.0],
            "landmarks": [
                {"id": "start", "label": "Start Line", "kind": "spawn", "position": [0.0, 0.0, 0.0]},
                {"id": "turn_one", "label": "Checkpoint 2", "kind": "checkpoint", "position": [4.0, 0.0, 16.0]},
                {"id": "switchback", "label": "Checkpoint 3", "kind": "checkpoint", "position": [-4.0, 0.0, 24.0]},
                {"id": "finish", "label": "Finish Gate", "kind": "goal", "position": [0.0, 0.0, 56.0]},
            ],
            "objective_route": ["start", "turn_one", "switchback", "finish"],
            "recovery_zones": [{"id": "track_reset", "bounds": [-16.0, -10.0, 16.0, 66.0], "reset_height": -5.0}],
        },
        ("first_person", "survival_horror"): {
            "map_id": "maintenance_corridor", "display_name": "Maintenance Corridor",
            "bounds": [-5.0, -3.0, 5.0, 18.0], "spawn": [0.0, 1.0, -1.0],
            "landmarks": [
                {"id": "intake", "label": "Intake Room", "kind": "spawn", "position": [0.0, 0.0, -1.0]},
                {"id": "maintenance_hall", "label": "Maintenance Hall", "kind": "traversal", "position": [0.0, 0.0, 5.0]},
                {"id": "stalker_zone", "label": "Stalker Zone", "kind": "hazard", "position": [-1.5, 0.0, 9.0]},
                {"id": "exit_door", "label": "Emergency Exit", "kind": "goal", "position": [0.0, 0.0, 15.5]},
            ],
            "objective_route": ["intake", "maintenance_hall", "stalker_zone", "exit_door"],
            "recovery_zones": [{"id": "corridor_checkpoint", "bounds": [-5.5, -3.5, 5.5, 18.5], "reset_height": -5.0}],
            "minimap_enabled": False,
        },
    }
    profile = profiles.get((recipe.template_id, recipe.variant_id))
    if profile is None:
        positioned = []
        for entity in world.get("entities") or ():
            if not isinstance(entity, Mapping):
                continue
            transform = entity.get("transform")
            position = list(dict(transform or {}).get("position") or ())
            if len(position) != 3:
                continue
            role = str(entity.get("role") or "landmark")
            if role in {"player_camera", "directional_light"}:
                continue
            positioned.append((str(entity.get("name") or f"Landmark{len(positioned) + 1}"), role, position))
        spawn_entity = next((row for row in positioned if row[1] in {
            "player", "player_vehicle", "xr_origin", "ar_session",
        }), positioned[0] if positioned else ("Spawn", "spawn", [0.0, 1.0, 0.0]))
        xs = [float(row[2][0]) for row in positioned] or [0.0]
        zs = [float(row[2][2]) for row in positioned] or [0.0]
        bounds = [min(xs) - 8.0, min(zs) - 8.0, max(xs) + 8.0, max(zs) + 8.0]
        landmarks = [
            {
                "id": re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_") or f"landmark_{index}",
                "label": name, "kind": role,
                "position": [float(position[0]), 0.0, float(position[2])],
            }
            for index, (name, role, position) in enumerate(positioned[:6], start=1)
        ]
        while len(landmarks) < 4:
            index = len(landmarks)
            anchor_positions = (
                [bounds[0] + 2.0, 0.0, bounds[1] + 2.0],
                [bounds[2] - 2.0, 0.0, bounds[1] + 2.0],
                [bounds[2] - 2.0, 0.0, bounds[3] - 2.0],
                [bounds[0] + 2.0, 0.0, bounds[3] - 2.0],
            )
            landmarks.append({
                "id": f"route_anchor_{index + 1}", "label": f"Route Anchor {index + 1}",
                "kind": "navigation", "position": anchor_positions[index],
            })
        map_id = re.sub(r"[^a-z0-9]+", "_", recipe.qualified_id.casefold()).strip("_")
        profile = {
            "map_id": map_id, "display_name": f"{recipe.display_name} Map",
            "bounds": bounds, "spawn": [float(value) for value in spawn_entity[2]],
            "landmarks": landmarks,
            "objective_route": [row["id"] for row in landmarks[:4]],
            "recovery_zones": [{
                "id": f"{map_id}_recovery", "bounds": [
                    bounds[0] - 2.0, bounds[1] - 2.0, bounds[2] + 2.0, bounds[3] + 2.0,
                ], "reset_height": min(float(spawn_entity[2][1]) - 10.0, -5.0),
            }],
        }
    if recipe.camera_mode == "side":
        from .template_gameplay import attach_pickup_route
        attach_pickup_route(profile, world["entities"])
    if (recipe.template_id, recipe.variant_id) == ("third_person", "none"):
        by_name = {row["name"]: row for row in world["entities"]}
        roles = {"spawn": "Player", "ramp": "Ramp", "beacons": "TrailBeacon3", "summit": "TrailBeacon5"}
        for marker in profile["landmarks"]:
            actor = by_name[roles[marker["id"]]]
            marker.update(actor=actor["name"], position=list(actor["transform"]["position"]))
        profile["spawn"] = list(by_name["Player"]["transform"]["position"])
    return {"enabled": True, "minimap_enabled": True, "coordinate_system": "world_xz", **profile}


def _fit_course_floor(world: dict[str, Any]) -> None:
    """Keep the complete course and its braking zone on one continuous collider."""
    floor = next(row["transform"] for row in world["entities"]
                 if row.get("render", {}).get("surface_role") == "paving")
    bounds = [world["level_map"]["bounds"]] + [zone["bounds"] for zone in world["level_map"]["recovery_zones"]]
    for axis, offset in ((0, 0), (2, 1)):
        lower = min(area[offset] for area in bounds)
        upper = max(area[offset + 2] for area in bounds)
        # Reuse the existing mesh dimensions when the route fits, moving only
        # as far as necessary to put the final gate and run-off on solid ground.
        size = max(floor["scale"][axis], upper - lower)
        center = floor["position"][axis]
        floor["position"][axis] = min(lower + size / 2, max(upper - size / 2, center))
        floor["scale"][axis] = size


def _apply_representative_presentation(world: dict[str, Any], recipe: GameTemplateVariant) -> None:
    """Package real audio/effect sources and bind them to the slice's runtime events."""

    key = (recipe.template_id, recipe.variant_id)
    sources = _TEMPLATE_PRESENTATION_ASSETS.get(key)
    if sources is None:
        family_key = (
            ("vehicle", "time_trial") if recipe.template_id == "vehicle" else
            ("fighting", "versus") if recipe.template_id == "fighting" else
            ("first_person", "arena_shooter") if recipe.template_id in {
                "first_person", "top_down", "virtual_reality", "handheld_ar",
            } else
            ("side_scroller", "platformer") if recipe.template_id in {
                "side_scroller", "pixel_platformer",
            } else ("third_person", "none")
        )
        sources = _TEMPLATE_PRESENTATION_ASSETS[family_key]
    audio_path, effect_path = sources
    world.setdefault("assets", []).extend([
        {"type": "audio", "source": str(audio_path)},
        {"type": "effect", "source": str(effect_path)},
    ])
    vertical_slice = dict(world.get("vertical_slice") or {})
    feedback = _TEMPLATE_RUNTIME_FEEDBACK.get(key, {})
    world["presentation_event_bindings"] = [
        {"event": str(event), "runtime_event_prefix": feedback.get(str(event), "TemplateStarted:"),
         "asset_type": "audio", "source": str(audio_path)}
        for event in vertical_slice.get("audio_events") or ()
    ] + [
        {"event": str(event), "runtime_event_prefix": feedback.get(str(event), "TemplateStarted:"),
         "asset_type": "effect", "source": str(effect_path)}
        for event in vertical_slice.get("effect_events") or ()
    ]
    world.setdefault("begin_play", []).extend([{
        "node_id": "template_started_event", "operation": "event.emit",
        "arguments": [f"TemplateStarted:{recipe.qualified_id}"],
    }, {
        "node_id": "template_intro_audio", "operation": "audio.play", "arguments": [str(audio_path)],
    }])
    entity_names = {
        str(entity.get("name") or "") for entity in world.get("entities") or ()
        if isinstance(entity, Mapping)
    }
    preferred = (
        "PlayerVehicle" if recipe.template_id == "vehicle" else
        "Opponent" if recipe.template_id == "fighting" else
        "XROrigin" if recipe.template_id == "virtual_reality" else
        "ARSession" if recipe.template_id == "handheld_ar" else "Player"
    )
    target = preferred if preferred in entity_names else next(iter(entity_names), "RuntimeCamera")
    colors = {
        ("third_person", "none"): (0.08, 0.82, 1.0),
        ("first_person", "arena_shooter"): (1.0, 0.38, 0.06),
        ("fighting", "versus"): (1.0, 0.82, 0.16),
        ("side_scroller", "platformer"): (0.52, 0.92, 0.22),
        ("vehicle", "time_trial"): (0.95, 0.6, 0.08),
    }
    red, green, blue = colors.get(key, (
        (0.95, 0.6, 0.08) if recipe.template_id == "vehicle" else
        (1.0, 0.38, 0.06) if recipe.template_id in {"first_person", "top_down"} else
        (0.52, 0.92, 0.22) if recipe.template_id in {"side_scroller", "pixel_platformer"} else
        (0.08, 0.82, 1.0)
    ))
    effect_prefixes = sorted({
        row["runtime_event_prefix"] for row in world["presentation_event_bindings"]
        if row["asset_type"] == "effect"
    })
    for index, event_prefix in enumerate(effect_prefixes, start=1):
        phase = "begin_play" if event_prefix == "TemplateStarted:" else "tick"
        world.setdefault(phase, []).append({
            "node_id": f"template_event_fx_{index}", "operation": "presentation.event_fx",
            "arguments": [event_prefix, str(audio_path), str(effect_path), target,
                          red, green, blue, 0.42, 0.18],
        })


from tech_connector.game_engine.authoring.template_hud import (
    _template_ui_document as _template_ui_document,
)


def _quality_for_style(visual_style: str) -> str:
    style = normalize_visual_style(visual_style)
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


def _project_token(value: str) -> str:
    cleaned = "".join(character if character.isalnum() else "_" for character in str(value).strip())
    return "_".join(part for part in cleaned.split("_") if part)


def _safe_prefix(value: str) -> str:
    cleaned = _project_token(value)
    if not cleaned:
        raise ValueError("Project name must contain a letter or number.")
    return cleaned[:80]


def _issue(severity: str, code: str, message: str) -> dict[str, str]:
    return {"severity": severity, "code": code, "message": message}


__all__ = [
    "GAME_TEMPLATE_SCHEMA", "GAME_TEMPLATE_RECEIPT_SCHEMA", "PLAY_READINESS_SCHEMA",
    "GameTemplateReceipt", "GameTemplateService", "GameTemplateVariant",
    "audit_game_template_parity", "available_game_templates", "resolve_game_template", "preview_template_world",
]
