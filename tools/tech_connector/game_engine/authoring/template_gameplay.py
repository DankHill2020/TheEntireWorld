"""Describe the required gameplay and check the initial state of each template."""

from __future__ import annotations

from typing import Any, Mapping
from tech_connector.game_engine.authoring.game_template_catalog import GameTemplateVariant


def wait_for_player_movement(world: dict[str, Any], actions: list[dict[str, Any]]) -> None:
    """Arm a training encounter on deliberate movement, independent of spawn/settling physics."""
    from .playable_level_service import gameplay_gate

    world.setdefault("begin_play", []).append({"operation": "variable.set", "arguments": ["EncounterStarted", 0]})
    world["tick"].append({"node_id": "move_input", "operation": "input.read_axis", "arguments": ["move"]})
    tests = {axis + direction: {"variable": "@graph:move_input:value." + axis,
                               "comparison": op, "value": limit}
             for axis in ("x", "y")
             for direction, op, limit in (("Positive", "gt", 0.12), ("Negative", "lt", -0.12))}
    world["tick"].extend(gameplay_gate("EncounterStarted", " or ".join(tests), tests, latch=True))
    for action in actions:
        action.setdefault("guards", []).append({"variable": "EncounterStarted", "comparison": "eq", "value": 1})
        world["tick"].append(action)


def attach_pickup_route(level_map: dict[str, Any], actors: list[dict[str, Any]]) -> None:
    """Mark the start and scoring pickups, never props or optional inventory."""
    player = next((actor for actor in actors if actor.get("role") == "player"), None)
    targets = [actor for actor in actors if actor.get("role") == "pickup" and actor.get("pickup_value")]
    if not player or not targets:
        return
    landmarks = []
    for index, actor in enumerate([player, *targets]):
        final = index == len(targets)
        landmarks.append({
            "id": "start" if not index else "finish" if final else f"pickup_{index}",
            "kind": "spawn" if not index else "goal" if final else "objective",
            "label": "Start" if not index else "Route Finish" if final else f"Coin {index}",
            "actor": actor["name"], "position": list(actor["transform"]["position"]),
        })
    level_map.update(spawn=list(landmarks[0]["position"]), landmarks=landmarks,
                     objective_route=[marker["id"] for marker in landmarks])


def build_trail_environment() -> list[dict[str, Any]]:
    """Frame the running course with terraced walls and a recognizable summit."""
    rows = []
    slate, stone, jade, amber = [0.09, 0.17, 0.23], [0.36, 0.52, 0.58], [0.03, 0.55, 0.48], [0.99, 0.60, 0.16]

    def block(name, position, scale, color, yaw=0.0, *, finish="trim"):
        rows.append({
            "name": name, "role": "environment_architecture",
            "transform": {"position": list(position), "scale": list(scale), "rotation": [0.0, yaw, 0.0]},
            "render": {"mesh": "builtin:cube", "base_color": color, "roughness": 0.7,
                       "surface_role": finish},
            "collider": {"shape": "box", "half_extents": [0.5, 0.5, 0.5], "layer": 1},
        })

    for side, x in (("West", -13.5), ("East", 18.5)):
        block(side + "Wall", (x, 1.1, 2), (1, 2.2, 19), slate)
        block(side + "Cap", (x, 2.3, 2), (1.08, 0.2, 19), jade)
    for index, (x, height) in enumerate(((-10, 3.4), (-5, 2.2), (0, 1.7), (5, 2.8), (10, 3.6), (15, 4.6))):
        block("Terrace" + str(index), (x, height / 2, 13), (5, height, 2), stone, finish="metric_grid")
        block("Coping" + str(index), (x, height + 0.1, 13), (5, 0.2, 2.1), jade, finish="garden" if index % 2 else "trim")
    for side, x in (("Left", 9.7), ("Right", 12.3)):
        block("Summit" + side, (x, 2.85, 10.4), (0.46, 5.7, 0.6), slate, finish="pier")
    block("SummitLintel", (11, 5.95, 10.4), (3.7, 0.5, 0.72), amber, finish="brass")
    block("SummitSignal", (11, 6.48, 10.4), (0.82, 0.56, 0.52), jade)
    block("PracticeDeck", (1.55, 0.455, 3.85), (0.92, 0.91, 2.3), stone, finish="landing")
    return rows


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
        ("playable_sandbox", "standard"): (
            ("Attack",), ("enemy",), ("ai.chase", "ai.melee_attack", "ai.respawn_enemy"),
        ),
        ("first_person", "none"): (
            ("Attack",), ("enemy",), ("ai.chase", "ai.melee_attack", "ai.respawn_enemy"),
        ),
        ("first_person", "arena_shooter"): (
            ("Fire", "Aim", "Reload"), ("enemy", "weapon_pickup", "jump_pad", "player_spawn"),
            ("combat.weapon_state", "combat.weapon_inventory", "combat.weapon_pickup",
            "combat.fire_penetrating_hitscan", "ai.react_to_damage",
            "gameplay.proximity_interactions", "gameplay.arena_match", "gameplay.player_respawn",
            "ai.chase", "ai.navigate_to", "ai.melee_attack", "ai.perception",
            "ai.evaluate_environment_query", "ai.move_to_environment_query",
            "ai.ranged_attack", "ai.respawn_enemy"),
        ),
        ("first_person", "survival_horror"): (
            ("Flashlight", "Interact", "Sprint"),
            ("flashlight", "automatic_door", "enemy", "navigation_obstacle", "first_person_viewmodel"),
            ("survival.stamina", "light.toggle", "interaction.automatic_doors",
             "ai.perception", "ai.evaluate_behavior", "ai.guard_behavior"),
        ),
        ("third_person", "combat"): (
            ("Attack", "TargetLock", "Dodge"), ("enemy",),
            ("combat.target_lock", "combat.melee_sweep", "combat.dodge", "ai.chase",
             "ai.melee_attack", "ai.react_to_damage", "ai.respawn_enemy", "gameplay.player_respawn"),
        ),
        ("third_person", "none"): (
            ("Attack",), ("enemy", "pickup"),
            ("ai.chase", "ai.melee_attack", "ai.respawn_enemy", "gameplay.collect_pickups",
             "gameplay.player_respawn"),
        ),
        ("third_person", "platforming"): (
            ("Dash", "WallJump", "Attack"), ("platforming_obstacle", "enemy"),
            ("character.dash", "character.wall_jump", "ai.chase", "ai.melee_attack", "ai.respawn_enemy"),
        ),
        ("third_person", "side_scroller"): (
            ("DropThrough", "Interact", "Attack"),
            ("pickup", "drop_through_platform", "interactable", "enemy"),
            ("gameplay.collect_pickups", "platform.drop_through", "gameplay.interact_nearby",
             "ai.chase", "ai.melee_attack", "ai.respawn_enemy"),
        ),
        ("side_scroller", "platformer"): (
            ("Dash", "WallJump", "DropThrough", "Attack"),
            ("pickup", "drop_through_platform", "platforming_obstacle", "enemy"),
            ("gameplay.collect_pickups", "platform.drop_through", "character.dash", "character.wall_jump",
             "ai.chase", "ai.melee_attack", "ai.respawn_enemy"),
        ),
        ("pixel_platformer", "8bit"): (
            ("Dash", "WallJump", "DropThrough", "Attack"),
            ("pickup", "drop_through_platform", "platforming_obstacle", "enemy"),
            ("gameplay.collect_pickups", "platform.drop_through", "character.dash", "character.wall_jump",
             "ai.chase", "ai.melee_attack", "ai.respawn_enemy"),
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
    elif key == ("playable_sandbox", "standard"):
        runtime_status = "playable_core"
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
    elif recipe.camera_mode == "side":
        spawn = {
            "name": "Player", "role": "player", "position": [0.0, 0.04, 0.0],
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
    # The editable view and follow graph share one starting pose. Using a
    # separate overview position makes the camera rush forward on the first tick.
    camera_position = {
        "first_person": [0.0, 1.65, 0.05], "side": [0.0, 1.6, -8.5],
        "fighting": [0.0, 2.0, -7.525], "third_person": [0.0, 1.8, -4.2],
        "top_down": [0.0, 12.0, -6.0],
    }[recipe.camera_mode]
    if recipe.template_id == "blank":
        camera_position = [0.0, 4.2, -9.5]
    elif recipe.template_id == "vehicle":
        camera_position = [0.0, 3.0, -8.0]
    elif recipe.template_id in {"handheld_ar", "virtual_reality"}:
        camera_position = [0.0, 2.8, -5.5]
    elif "targeting" in recipe.features and recipe.camera_mode == "third_person":
        # Separate both silhouettes even when the rival is directly ahead.
        camera_position = [2.35, 2.85, -3.8]
    starter_entities = ["Ground", "RuntimeCamera", "Sun"]
    if recipe.camera_mode == "fighting":
        starter_entities = [
            "FightingStage", "StageBackdrop", "StageLeftPillar", "StageRightPillar",
            "RuntimeCamera", "Sun",
        ]
    elif recipe.movement_mode == "plane_2d":
        starter_entities = ["Ground", "KillVolume", "RuntimeCamera", "Sun"]
    elif recipe.template_id != "blank":
        starter_entities.extend(["Ramp", "PhysicsCube", "KillVolume"])
    return {
        "spawn": spawn,
        "camera": {
            "name": "RuntimeCamera", "role": "player_camera", "mode": recipe.camera_mode,
            "field_of_view": 50.0 if recipe.camera_mode == "side" else 58.0,
            "position": camera_position,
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


def _template_operation_entity_arguments(operation: str, count: int = 0) -> tuple[int, ...]:
    """Entity-name argument positions used by generated starter graph operations."""

    if operation == "ai.navigate_to" and count > 9:
        return (0, 1, 9)
    if operation == "vehicle.drive" and count > 7:
        return (0, 7)
    if operation == "xr.grab" and count > 2:
        return (0, 2, 3) if count > 3 else (0, 2)
    if operation == "ar.reset_session" and count > 1:
        return (0, 1)
    return {
        "character.move": (0,), "character.jump": (0,), "animation.locomotion": (0,),
        "camera.follow": (0, 1), "character.aim": (0,), "character.dash": (0,),
        "character.wall_jump": (0,), "combat.weapon_state": (0,), "combat.weapon_inventory": (0,),
        "combat.weapon_pickup": (0, 1),
        "combat.melee_sweep": (0,), "combat.fire_penetrating_hitscan": (0,),
        "combat.restore_body_zones": (0,), "combat.directional_hit_reaction": (0,),
        "ai.react_to_damage": (0,),
        "gameplay.item_pickup": (0, 1), "combat.equipped_item": (0,),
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
        "presentation.event_fx": (3,),
        "xr.teleport": (0,), "xr.grab": (0,), "ar.place": (0, 1), "ar.reset_session": (0,),
    }.get(str(operation), ())
