"""Keyboard actions understood by the native player manifest and editor."""

KEY_CODES = {
    "BACKSPACE": 8, "SPACE": 32,
    "SHIFT": 16, "LEFT_SHIFT": 16, "RIGHT_SHIFT": 16,
    "CTRL": 17, "CONTROL": 17, "LEFT_CTRL": 17, "RIGHT_CTRL": 17,
    "ALT": 18, "LEFT_ALT": 18, "RIGHT_ALT": 18,
}

KEYBOARD_ACTIONS = (
    "move_right", "move_left", "move_forward", "move_backward", "jump", "crouch", "crawl",
    "walk", "sprint", "melee", "reload", "flashlight", "interact", "dodge", "dash", "drop_through",
    "attack", "fire", "guard", "throw", "handbrake", "headlights", "reset_vehicle", "reverse", "control_group_assign",
    "teleport", "grab", "place_object", "reset_ar_session",
    "player2_move_left", "player2_move_right", "player2_jump",
    "player2_attack", "player2_guard", "player2_throw",
    "control_group_1", "control_group_2", "control_group_3", "control_group_4",
    "control_group_5", "control_group_6", "control_group_7", "control_group_8",
    "control_group_9",
)

# Pointer controls are sampled separately by the window. These exact defaults
# require no keyboard record. Unknown actions must not silently disappear.
_POINTER_BINDINGS = {
    "attack": {"MOUSE_LEFT"}, "fire": {"MOUSE_LEFT"}, "click_move": {"MOUSE_LEFT"},
    "aim": {"MOUSE_POSITION", "MOUSE_RIGHT"}, "target_lock": {"MOUSE_MIDDLE"},
    "select": {"MOUSE_LEFT"}, "command_move": {"MOUSE_RIGHT"}, "camera_zoom": {"MOUSE_WHEEL"},
}


def keyboard_bindings(bindings):
    """Resolve shared movement aliases and emit only native keyboard actions."""
    keys = {action: str(key).upper() for action, key in bindings.items()}
    if "steer" in keys:
        pair = keys.pop("steer").split("/")
        if len(pair) != 2:
            raise ValueError("Steer needs two keys separated by a slash.")
        keys["move_left"], keys["move_right"] = pair
    for alias, target in (("throttle", "move_forward"), ("brake", "move_backward"), ("wall_jump", "jump")):
        if alias in keys:
            keys[target] = keys.pop(alias)
    for action, key in list(keys.items()):
        if key in _POINTER_BINDINGS.get(action, ()):
            del keys[action]
        elif action not in KEYBOARD_ACTIONS:
            raise ValueError(f"Unsupported runtime input binding for {action}: {key!r}")
    for action in KEYBOARD_ACTIONS:
        if action in keys:
            yield action, keyboard_code(action, keys[action])


def keyboard_key_schema():
    """Expose the runtime vocabulary, including mixed-case input, to every planner."""
    names = ["".join(f"[{c}{c.lower()}]" if c.isalpha() else c for c in name)
             for name in KEY_CODES]
    return {"type": "string", "pattern": "^([A-Za-z0-9]|" + "|".join(names) + ")$",
            "description": "One ASCII letter, digit or named key. Supported names are " + ", ".join(KEY_CODES)}


def keyboard_code(action, key):
    key = str(key).upper()
    if key in KEY_CODES:
        return KEY_CODES[key]
    if len(key) != 1 or not key.isascii() or not key.isalnum():
        raise ValueError(f"Unsupported keyboard binding for {action}: {key!r}")
    return ord(key)
