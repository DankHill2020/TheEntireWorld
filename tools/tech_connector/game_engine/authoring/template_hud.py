"""Build the template HUD with the requested widgets."""

from __future__ import annotations

from typing import Any


def _play_guide(world: dict[str, Any]) -> str:
    """Show only controls used by the active mechanics, including remapped keys."""
    keys = world.get("input_bindings") or {}
    objective = (world.get("player_experience") or {}).get("objective", "")
    names = {
        "MOUSE_LEFT": "LMB", "MOUSE_MIDDLE": "MMB", "MOUSE_RIGHT": "RMB",
        "MOUSE_POSITION": "Mouse", "LEFT_SHIFT": "Shift", "LEFT_ALT": "Alt",
    }

    def key(action: str) -> str:
        raw = str(keys.get(action) or "")
        return names.get(raw, raw.title() if len(raw) > 1 and "/" not in raw else raw)

    def controls(*pairs: tuple[str, str]) -> str:
        return "    ".join(f"{key(action)} {label}" for action, label in pairs if keys.get(action))

    def movement(prefix: str = "", *, side: bool = False) -> str:
        directions = ("left", "right") if side else ("forward", "left", "backward", "right")
        values = [key(prefix + "move_" + direction) for direction in directions]
        return "/".join(values) if all(values) else ""

    if "teleport" in keys:
        hints = controls(("teleport", "teleport"), ("grab", "hold to carry"), ("reload", "reset"))
    elif "place_object" in keys:
        objective = "Desktop preview    Place the object on the surface."
        hints = controls(("place_object", "place"), ("reset_ar_session", "reset"))
    elif "throttle" in keys:
        hints = controls(("throttle", "drive"), ("brake", "brake"), ("steer", "steer"),
                         ("handbrake", "handbrake"), ("reset_vehicle", "reset"))
    elif "player2_attack" in keys:
        def fighter(prefix: str) -> str:
            actions = controls((prefix + "jump", "jump"), (prefix + "attack", "attack"),
                               (prefix + "guard", "guard"), (prefix + "throw", "throw"))
            return f"{movement(prefix, side=True)} move    {actions}"
        return f"First to two rounds\nP1    {fighter('')}\nP2    {fighter('player2_')}"
    elif "command_move" in keys:
        hints = controls(("select", "drag to select"), ("command_move", "move squad"))
        if all(keys.get(action) for action in ("control_group_assign", "control_group_1", "control_group_9")):
            groups = f"{key('control_group_1')}-{key('control_group_9')}"
            hints += f"    {key('control_group_assign')}+{groups} assign    {groups} recall"
    elif "click_move" in keys:
        hints = controls(("click_move", "move here"))
    elif "flashlight" in keys:
        objective = "Avoid the stalker. Approach the exit to open it automatically."
        hints = controls(("sprint", "sprint"), ("flashlight", "flashlight"))
    elif "fire" in keys:
        hints = controls(("aim", "aim"), ("fire", "fire"), ("reload", "reload"))
    elif "target_lock" in keys:
        objective = "Lock on, dodge the attack and defeat your opponent."
        hints = controls(("interact", "pick up"), ("attack", "attack"), ("target_lock", "lock"),
                         ("dodge", "dodge"), ("guard", "guard"))
    elif "drop_through" in keys:
        objective = "" if "dash" in keys else "Use the switch and cross the one-way platform."
        hints = controls(("jump", "jump"), ("dash", "dash"), ("drop_through", "drop"), ("interact", "use"))
    elif "dash" in keys:
        hints = controls(("jump", "jump"), ("dash", "dash"), ("attack", "attack"))
    else:
        if (world.get("gameplay_state") or {}).get("pickup_goal"):
            objective = "Follow the trail up the ramp to the summit."
        hints = controls(("jump", "jump"), ("interact", "pick up"), ("attack", "attack"))
    if not any(action in keys for action in ("teleport", "place_object", "throttle", "command_move")):
        move = movement(side="drop_through" in keys)
        if move:
            hints = f"{move} move    {hints}".rstrip()
    # Keep the final binding with its action on dense control strips.
    if len(hints) > 70:
        hints = hints.replace("    ", "  ")
    return "\n".join(part for part in (objective, hints) if part)


def _template_ui_document(widget_ids: list[str], *, world: dict[str, Any] | None = None) -> dict[str, Any]:
    """Lower starter HUD declarations into the runtime's real UI document contract."""

    labels = {
        "crosshair": "+", "match_timer": "05:00", "ammo_counter": "Ammo 30", "weapon_slot": "Weapon 1 / 1", "score_counter": "Score 0",
        "stamina_meter": "Stamina 100", "interaction_prompt": "Interact",
        "health_bar": "Health 100", "target_reticle": "+", "combo_counter": "Combo 0",
        "inventory_bar": "Items 0",
        "selection_marquee": "Selection", "command_panel": "Commands", "control_group_status": "Group 0",
        "minimap": "Explore the level.",
        "aim_reticle": "+", "speedometer": "0 km/h", "lap_timer": "Lap 00:00.000",
        "lap_count": "Laps completed 0", "course_progress": "Finish gates 0 / 1",
        "crate_progress": "Crates on goal 0 / 1", "ar_progress": "Objects placed 0 / 1",
        "best_time": "Best --:--.---", "player_health_bar": "P1  100",
        "opponent_health_bar": "P2  100", "round_timer": "90", "round_score": "0  -  0",
        "objective_tracker": "Collect the pickups", "pickup_counter": "Collected 0 / 5",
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
        "pickup_counter": {
            "binding": "Player.pickups_collected", "prefix": "Collected ", "suffix": " / 5",
        },
        "combo_counter": {"binding": "Player.combo_count", "prefix": "Combo "},
        "inventory_bar": {"binding": "Player.inventory_count", "prefix": "Items "},
        "command_panel": {"binding": "Player.selected_unit_count", "prefix": "Selected ", "suffix": " units"},
        "control_group_status": {"binding": "Player.active_control_group", "prefix": "Group "},
        "speedometer": {"binding": "PlayerVehicle.speed_kph", "suffix": " km/h"},
        "lap_timer": {"binding": "PlayerVehicle.time_trial.lap_time", "prefix": "Lap ", "precision": 3, "value_format": "clock"},
        "best_time": {"binding": "PlayerVehicle.time_trial.best_time", "prefix": "Best ", "precision": 3, "value_format": "clock"},
        "lap_count": {"binding": "PlayerVehicle.lap_count", "prefix": "Laps completed "},
        "course_progress": {"binding": "PlayerVehicle.reached_course_end", "prefix": "Finish gates ", "suffix": " / 1"},
        "crate_progress": {"binding": "GrabCube.placed_at_goal", "prefix": "Crates on goal ", "suffix": " / 1"},
        "ar_progress": {"binding": "PlaceableObject.placed", "prefix": "Objects placed ", "suffix": " / 1"},
        "player_health_bar": {"binding": "Player.health", "prefix": "P1  "},
        "opponent_health_bar": {"binding": "Opponent.health", "prefix": "P2  "},
        "round_timer": {"binding": "Fighting.round_time", "precision": 1},
        "round_score": {
            "binding": "Player.rounds", "prefix": "P1  ",
            "secondary_binding": "Opponent.rounds", "separator": "  -  ", "suffix": "  P2",
        },
    }
    world = world or {}
    actions = world.get("input_bindings") or {}
    # Preserve authored widget IDs and layout overrides. The native HUD has no
    # spatial map renderer, so this slot gives actionable directions instead.
    guide = _play_guide(world)
    guide_id = "interaction_prompt" if "flashlight" in actions else "minimap"
    accessible_names = {}
    if guide:
        labels[guide_id] = guide
        accessible_names[guide_id] = "Objective and controls"
    if "flashlight" in actions:
        bindings["stamina_meter"].update(secondary_binding="Player.health", separator="    Health ")
        accessible_names["stamina_meter"] = "Stamina and health"
    if "selection_marquee" in widget_ids:
        labels["selection_marquee"] = "Squad"
    # A sweep records hits and enemy health. Only a combo graph generates a combo count.
    if "combo_counter" in widget_ids and any(
        row.get("operation") == "combat.melee_sweep" for row in world.get("tick", ())
    ):
        enemy = next((row for row in world.get("entities", ()) if row.get("role") == "enemy"), None)
        if enemy and enemy.get("name"):
            labels["combo_counter"] = f"Rival health {enemy.get('health', 100)}"
            bindings["combo_counter"] = {"binding": f"{enemy['name']}.health", "prefix": "Rival health "}
            accessible_names["combo_counter"] = "Rival health"
    if "score_counter" in widget_ids and any(
        row.get("operation") == "variable.set" and (row.get("arguments") or [None])[0] == "Player.reached_route_goal"
        for row in world.get("tick", ())
    ):
        labels["score_counter"] = "Summit 0 / 1"
        bindings["score_counter"] = {"binding": "Player.reached_route_goal", "prefix": "Summit ", "suffix": " / 1"}
        accessible_names["score_counter"] = "Summit reached"
    widgets: list[dict[str, Any]] = []
    status_panels = {"health_bar", "inventory_bar", "score_counter", "objective_tracker", "pickup_counter",
                     "match_timer", "ammo_counter", "weapon_slot", "stamina_meter", "interaction_prompt",
                     "combo_counter", "speedometer", "lap_timer", "best_time", "lap_count",
                     "course_progress", "crate_progress", "ar_progress", "minimap",
                     "selection_marquee", "command_panel", "control_group_status",
                     "player_health_bar", "opponent_health_bar", "round_timer", "round_score"}
    right_edge_y = 24
    for identifier in widget_ids:
        width = 280 if identifier == "stamina_meter" else 220
        anchor, pivot, offset, size = [1, 0], [1, 0], [-28, right_edge_y], [width, 38]
        if identifier in {"crosshair", "aim_reticle", "target_reticle"}:
            anchor, pivot, offset, size = [0.5, 0.5], [0.5, 0.5], [0, 0], [18, 28]
        elif identifier == "player_health_bar":
            anchor, pivot, offset, size = [0, 0], [0, 0], [32, 24], [300, 40]
        elif identifier == "opponent_health_bar":
            anchor, pivot, offset, size = [1, 0], [1, 0], [-32, 24], [300, 40]
        elif identifier == "round_timer":
            anchor, pivot, offset, size = [0.5, 0], [0.5, 0], [0, 24], [100, 40]
        elif identifier == "round_score":
            anchor, pivot, offset, size = [0.5, 0], [0.5, 0], [0, 68], [160, 34]
        elif identifier == "objective_tracker":
            anchor, pivot, offset, size = [0, 0], [0, 0], [28, 24], [360, 38]
        elif identifier == "pickup_counter":
            anchor, pivot, offset, size = [0, 0], [0, 0], [28, 68], [240, 38]
        elif identifier == guide_id:
            lines = labels[identifier].splitlines()
            width = min(720, max(340, 36 + 10 * max(map(len, lines))))
            height = 16 + 28 * (len(lines) + int(any(len(line) > 66 for line in lines)))
            anchor, pivot, offset, size = [0, 1], [0, 1], [16, -16], [width, height]
        if anchor == [1, 0]:
            right_edge_y = offset[1] + size[1] + 6
        widgets.append({
            "id": identifier, "type": "panel" if identifier in status_panels else "text",
            "parent_id": "", "anchor": anchor,
            "pivot": pivot, "offset": offset, "size": size,
            "text": labels.get(identifier, identifier.replace("_", " ").title()),
            "accessible_name": accessible_names.get(identifier, identifier.replace("_", " ").title()),
            **bindings.get(identifier, {}),
        })
    return {"canvas": {"size": [1280, 720], "safe_area": [24, 24, 24, 24]}, "widgets": widgets}
