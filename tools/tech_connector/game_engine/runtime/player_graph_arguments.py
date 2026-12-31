"""Read and format arguments for the player graph."""

from __future__ import annotations

from typing import Any

from .player_record_values import (
    stable_runtime_asset_id,
)


def _graph_arguments(operation: str, instruction: dict[str, Any], *, resolve_assets: bool = True) -> list[Any]:
    raw = instruction.get("arguments")
    if isinstance(raw, list):
        values = raw
        if operation == "logic.boolean_gate":
            from tech_connector.services.boolean_expression_service import boolean_program
            if len(values) != 1:
                raise ValueError("Boolean gates require exactly one readable expression")
            return [boolean_program(values[0])]
        if operation == "audio.play" and values:
            return [stable_runtime_asset_id("audio", str(values[0]))]
        return values
    inputs = dict(instruction.get("inputs") or {})
    def binding_value(key: str, default: Any = "") -> Any:
        binding = dict(inputs.get(key) or {})
        if str(binding.get("mode") or "").casefold() == "link" and binding.get("source_node"):
            output = str(binding.get("source_output") or "result")
            return f"@graph:{binding['source_node']}:{output}"
        return binding.get("literal", default)

    if operation == "logic.boolean_gate":
        from tech_connector.services.boolean_expression_service import boolean_program
        return [boolean_program(binding_value("expression"))]

    keys = {
        "variable.set": ("name", "value"), "variable.add": ("name", "amount"),
        "branch.greater": ("name", "threshold", "event"), "event.emit": ("event",),
        "event.impact": ("event", "source", "target", "surface", "material",
                         "x", "y", "z", "normal_x", "normal_y", "normal_z", "impulse"),
        "entity.spawn": ("name", "x", "y", "z"), "component.set_position": ("target", "x", "y", "z"),
        "component.get_position": ("target", "variable"), "input.move": ("target", "speed"),
        "character.move": ("target", "speed", "acceleration", "deceleration", "air_control", "movement_mode"),
        "vehicle.drive": ("target", "maximum_speed", "acceleration", "braking", "steering_rate", "drag", "handbrake_deceleration"),
        "vehicle.suspension": ("target", "wheel_radius", "rest_length", "travel", "spring_stiffness", "spring_damping", "anti_roll_stiffness"),
        "race.time_trial": ("target", "checkpoint_radius"),
        "xr.teleport": ("origin", "distance"),
        "xr.grab": ("origin", "radius"),
        "ar.place": ("session", "placeable", "distance"),
        "ar.reset_session": ("session",),
        "combat.fire_hitscan": ("shooter", "damage", "range", "magazine_capacity", "cooldown"),
        "combat.fire_penetrating_hitscan": (
            "shooter", "damage", "range", "maximum_penetrations", "damage_retention",
            "penetration_power", "magazine_capacity", "cooldown",
        ),
        "combat.fire_projectile": ("shooter", "damage", "speed", "lifetime", "magazine_capacity", "cooldown"),
        "combat.resolve_hit": (
            "attacker", "target", "base_damage", "body_zone", "damage_multiplier", "armor",
            "stagger_multiplier", "stagger_threshold", "knockdown_threshold", "sever_threshold",
            "gore_mode", "trace_id",
        ),
        "combat.detach_body_zone": (
            "target", "source_zone_entity", "body_zone", "detached_mesh_asset",
            "wound_cap_mesh_asset", "skin_binding", "impulse_x", "impulse_y", "impulse_z",
            "lifetime", "maximum_parts",
        ),
        "combat.restore_body_zones": ("target",),
        "combat.directional_hit_reaction": (
            "target", "front_light", "back_light", "left_light", "right_light",
            "front_heavy", "back_heavy", "left_heavy", "right_heavy",
            "front_knockdown", "back_knockdown", "left_knockdown", "right_knockdown",
            "blend_seconds", "cooldown_seconds",
        ),
        "combat.melee_sweep": (
            "attacker", "damage", "range", "radius", "arc_degrees", "maximum_targets", "cooldown",
        ),
        "combat.weapon_state": (
            "shooter", "magazine_capacity", "reserve_capacity", "reload_seconds", "auto_reload",
            "camera", "hip_fov", "aim_fov", "aim_transition_speed", "hip_spread", "aim_spread",
        ),
        "combat.weapon_inventory": (
            "shooter", "primary_id", "primary_capacity", "primary_reserve",
            "secondary_id", "secondary_capacity", "secondary_reserve",
            "secondary_damage", "secondary_speed", "secondary_cooldown",
        ),
        "combat.weapon_pickup": ("shooter", "pickup", "weapon_id", "radius"),
        "gameplay.item_pickup": (
            "player", "pickup", "item_id", "item_kind", "amount", "radius", "auto_equip",
            "starting_ammo",
        ),
        "combat.equipped_item": (
            "player", "sword_damage", "sword_range", "throwable_damage",
            "throwable_speed", "throwable_lifetime", "shield_damage_reduction",
            "gun_damage", "gun_projectile_speed", "gun_magazine_capacity", "gun_cooldown",
        ),
        "gameplay.proximity_interactions": ("player", "pickup_radius", "jump_pad_radius", "jump_impulse", "magazine_capacity"),
        "gameplay.interact_nearby": ("player", "radius"),
        "ai.chase": ("target", "speed", "stop_distance"),
        "ai.navigate_to": ("actor", "target", "speed", "stop_distance", "repath_distance"),
        "ai.patrol": (
            "actor", "speed", "arrival_tolerance", "wait_seconds", "loop", "waypoints_xyz",
        ),
        "ai.guard_behavior": (
            "actor", "target", "speed", "stop_distance", "repath_distance", "patrol_wait_seconds",
            "patrol_waypoints_xyz",
        ),
        "ai.evaluate_behavior": ("tree_id",),
        "ai.evaluate_environment_query": ("query_id",),
        "ai.move_to_environment_query": ("query_id", "speed", "stop_distance", "repath_distance"),
        "ai.respawn_enemy": ("enemy", "x", "y", "z", "health", "respawn_seconds"),
        "gameplay.arena_match": ("player", "duration", "score_limit", "restart_delay"),
        "gameplay.player_respawn": (
            "player", "maximum_health", "respawn_delay", "invulnerability", "x", "y", "z",
        ),
        "character.aim": ("target",),
        "survival.stamina": ("target", "maximum", "drain_per_second", "regeneration_per_second", "resume_threshold"),
        "light.toggle": ("light",),
        "interaction.automatic_doors": ("target", "activation_radius", "open_height", "speed"),
        "combat.target_lock": ("target", "radius"),
        "combat.melee_combo": ("attacker", "damage", "range", "combo_window"),
        "combat.dodge": ("target", "speed", "cooldown"),
        "ai.melee_attack": ("target", "range", "damage", "cooldown"),
        "ai.ranged_attack": ("attacker", "target", "range", "damage", "cooldown", "projectile_speed"),
        "ai.keep_range": (
            "attacker", "target", "minimum_range", "maximum_range", "speed", "avoidance_distance",
        ),
        "ai.perception": (
            "observer", "target", "sight_range", "memory_seconds", "field_of_view_degrees",
            "hearing_range", "hearing_threshold",
        ),
        "ai.react_to_damage": (
            "observer", "flee_health_fraction", "cover_damage_threshold", "memory_seconds", "move_speed",
        ),
        "fighting.versus": (
            "player", "opponent", "round_seconds", "rounds_to_win",
            "attack_damage", "throw_damage", "range", "opponent_attack_cooldown",
        ),
        "camera.frame_pair": (
            "camera", "first", "second", "height", "depth", "minimum_width", "smoothing",
        ),
        "character.dash": ("target", "speed", "cooldown"),
        "character.wall_jump": ("target", "horizontal_impulse", "vertical_impulse", "cooldown"),
        "gameplay.collect_pickups": ("target", "radius"),
        "platform.drop_through": ("target", "duration"),
        "navigation.project_point": ("target", "x", "y", "z", "search_radius", "result"),
        "navigation.click_move": ("target", "speed", "stop_distance", "projection_distance"),
        "strategy.select_units": ("origin", "selection_radius", "projection_distance"),
        "strategy.control_groups": ("origin",),
        "strategy.command_move": ("speed", "stop_distance", "projection_distance"),
        "strategy.camera_zoom": ("camera", "minimum_height", "maximum_height", "step"),
        "character.jump": ("target", "impulse", "coyote_time", "jump_buffer"),
        "character.ragdoll": ("target", "skeleton", "blend_seconds", "muscle_strength"),
        "character.recover": ("target", "skeleton", "recovery_seconds", "get_up_seconds", "face_up_clip", "face_down_clip"),
        "camera.follow": ("camera", "target", "offset_x", "offset_y", "offset_z", "look_height", "look_distance", "smoothing"),
        "input.read_axis": ("axis",),
        "movement.calculate_velocity": ("direction", "speed", "acceleration", "target"),
        "actor.set_velocity": ("target", "velocity"),
        "time.accumulate": ("name",),
        "world.set_data_layer_state": ("layer", "state"),
        "ui.set_text": ("text",), "audio.play": ("asset",),
        "presentation.event_fx": (
            "event_prefix", "audio_asset", "effect_asset", "target",
            "red", "green", "blue", "duration", "size",
        ),
        "save.write": (),
        "animation.play": ("clip", "restart"), "animation.stop": (), "animation.set_speed": ("speed",),
        "facial.set_control": ("rig", "control", "value"),
        "facial.look_at": (
            "rig", "left_x", "left_y", "left_z", "right_x", "right_y", "right_z",
            "target_x", "target_y", "target_z", "maximum_yaw", "maximum_pitch",
        ),
        "animation.locomotion": (
            "target", "idle", "walk_forward", "walk_forward_right", "walk_right", "walk_backward_right",
            "walk_backward", "walk_backward_left", "walk_left", "walk_forward_left", "run", "jump", "land",
            "walk_threshold", "run_threshold", "blend_seconds",
            "crouch_idle", "crouch_move", "crawl_idle", "crawl_move",
        ),
    }[operation]
    if operation == "ai.navigate_to":
        terrain_keys = ("step_height", "maximum_slope", "ground_offset")
        if "agent_height" in inputs or "goal_platform" in inputs:
            terrain_keys += ("agent_height",)
        if "goal_platform" in inputs:
            terrain_keys += ("goal_platform",)
        if any(key in inputs for key in terrain_keys):
            keys += terrain_keys
    if operation == "vehicle.drive" and "finish" in inputs:
        keys += ("finish",)
    if operation == "xr.grab" and "goal" in inputs:
        keys += ("goal",)
        if "target" in inputs:
            keys += ("target",)
    if operation == "ar.place" and "surface_mask" in inputs:
        keys += ("surface_mask",)
    if operation == "ar.reset_session" and "placeable" in inputs:
        keys += ("placeable",)
    if operation == "camera.follow" and "mode" in inputs:
        keys += ("mode",)
    if operation == "character.move" and "step_height" in inputs:
        keys += ("step_height", "ground_snap", "maximum_slope")
    if operation == "gameplay.collect_pickups" and "goal" in inputs:
        keys += ("goal",)
        if "objective_widget" in inputs and "completion_text" in inputs:
            keys += ("objective_widget", "completion_text")
    if operation == "animation.locomotion":
        # Append optional phase clips only when authored; preserve legacy arity.
        if "jump_start" in inputs or "fall" in inputs or any(key.startswith("run_") for key in inputs):
            keys += ("jump_start", "fall")
        if any(key in inputs for key in ("run_forward_right", "run_right", "run_backward_right", "run_backward", "run_backward_left", "run_left", "run_forward_left")):
            keys += ("run_forward_right", "run_right", "run_backward_right", "run_backward", "run_backward_left", "run_left", "run_forward_left")
    if operation in {"animation.play", "animation.stop", "animation.set_speed",
                     "facial.set_control", "facial.look_at"} and "actor" in inputs:
        keys += ("actor",)
    values = [binding_value(key) for key in keys]
    if operation in ("event.impact", "presentation.event_fx"):
        defaults = (("", "", "", "", "", 0., 0., 0., 0., 1., 0., 0.) if operation == "event.impact"
                    else ("", "", "", "Player", 1., 1., 1., .4, .18))
        values = [default if value in (None, "") else value for value, default in zip(values, defaults)]
    if operation == "facial.look_at":
        for i, default in ((10, 38.0), (11, 28.0)):
            if values[i] in ("", None):
                values[i] = default
    if operation == "ai.navigate_to" and len(values) > 5:
        for index, fallback in enumerate((0.75, 0.25, 45.0, 0.0, 1.8), 4):
            if index < len(values) and values[index] in (None, ""):
                values[index] = fallback
    if operation == "character.move" and len(values) > 6:
        for index, fallback in ((6, "0.25"), (7, "0.25"), (8, "45.0")):
            if values[index] is None or values[index] == "":
                values[index] = fallback
    if operation == "animation.locomotion" and len(values) > 20:
        values[20] = values[20] or values[11]
        values[21] = values[21] or values[11]
        if len(values) > 22:
            values[22:] = [value or values[10] for value in values[22:]]
    if operation == "audio.play" and values:
        return [stable_runtime_asset_id("audio", str(values[0]))]
    if resolve_assets and operation == "presentation.event_fx" and len(values) >= 3:
        values[1] = stable_runtime_asset_id("audio", str(values[1]))
        values[2] = stable_runtime_asset_id("effect", str(values[2]))
    return values


def _graph_argument_text(value: Any) -> str:
    """Serialize graph booleans in the native runtime's numeric scalar form."""
    if isinstance(value, bool):
        return "1" if value else "0"
    return str(value)
