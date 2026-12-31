"""Build input actions, physics defaults and player settings for new games."""

from __future__ import annotations

from typing import Any
from tech_connector.game_engine.authoring.game_template_catalog import GameTemplateVariant
from tech_connector.game_engine.assets.starter_character_service import (
    STARTER_SKIN_RUNTIME_ID,
    StarterCharacterReceipt,
)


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
        ("virtual_reality", "standard"): {
            "Teleport": ("button", "RightTrigger", "GamepadSouth"),
            "ResetXROrigin": ("button", "R", "GamepadWest"),
            "GrabLeft": ("axis1d", "LeftGrip", "LeftTrigger"), "GrabRight": ("axis1d", "RightGrip", "RightTrigger"),
        },
        ("handheld_ar", "standard"): {
            "PlaceObject": ("button", "Touch1", "GamepadSouth"), "ResetARSession": ("button", "R", "GamepadWest"),
        },
    }
    action_key = ("vehicle", "none") if recipe.template_id == "vehicle" else (recipe.template_id, recipe.variant_id)
    selected_variant_actions = dict(variant_actions.get(action_key, {}))
    if (recipe.template_id, recipe.variant_id) in {
        ("playable_sandbox", "standard"),
        ("first_person", "none"),
        ("third_person", "none"),
        ("third_person", "platforming"),
        ("third_person", "side_scroller"),
        ("side_scroller", "platformer"),
        ("pixel_platformer", "8bit"),
    }:
        selected_variant_actions.setdefault("Attack", ("button", "MouseLeft", "RightTrigger"))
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
            "rotation": (
                [-90.0, 90.0, 0.0] if recipe.movement_mode == "plane_2d"
                else [-90.0, 0.0, 0.0]
            ) if character is not None else [0.0, 0.0, 0.0],
        },
        "render": {
            "mesh": mesh_source, "skin_binding": STARTER_SKIN_RUNTIME_ID if character is not None else "",
            "material": character.material_asset_id if character is not None else "builtin:default_pbr",
            "material_asset_id": character.material_asset_id if character is not None else "",
            "base_color_texture": character.texture_source_path if character is not None else "",
            "base_color": [0.12, 0.48, 0.82], "roughness": 0.42, "metallic": 0.05,
            "shading_model": (
                "unlit" if character is not None and character.presentation_variant == "pixel_8bit"
                else "subsurface_profile" if character is not None else "pbr"
            ),
            "subsurface_weight": 0.32 if character is not None and character.presentation_variant != "pixel_8bit" else 0.0,
            "subsurface_color": [1.0, 0.61, 0.53],
            "clear_coat": 0.12 if character is not None and character.presentation_variant != "pixel_8bit" else 0.0,
            "clear_coat_roughness": 0.24, "sheen": 0.08, "anisotropy": 0.0,
            "micro_normal_strength": 0.22 if character is not None else 0.0,
            "detail_normal_strength": 0.35 if character is not None else 0.0,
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
