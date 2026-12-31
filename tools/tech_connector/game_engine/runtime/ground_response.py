"""Editable surface settings shared by level actors, the inspector and player cooking.

Values are artistic starting points for Garden in SI units. They do not
represent laboratory measurements of friction, sinkage or discoloration.
"""
from __future__ import annotations

from math import isfinite
from typing import Any, Iterable, Mapping


# Grip multiplier, print depth in m, opacity, lifetime in s, carry distance
# in m, then linear RGB. Keep the dry path free of track records.
_PRESETS = {
    "dry":       (1.00, .000, .00,   1., 0.0, (.00, .00, .00)),
    "mud":       ( .55, .032, .87, 135., 3.0, (.085, .038, .013)),
    "dirt":      ( .85, .006, .48,  40., 0.5, (.155, .084, .035)),
    "snow":      ( .48, .045, .79, 180., 1.8, (.390, .530, .660)),
    "ice":       ( .14, .001, .49,   7., 0.0, (.760, .890, .980)),
    "wet_paint": ( .70, .001, .96, 240., 6.0, (.940, .125, .030)),
    "sand":      ( .66, .023, .65,  80., 0.8, (.370, .216, .087)),
}
LIMITS = {
    "grip": (.01, 2.),
    "depth_m": (0., .15),
    "opacity": (0., 1.),
    "lifetime": (.1, 600.),
    "transfer_m": (0., 50.),
}


def _number(value: Any, key: str, low: float, high: float) -> float:
    if type(value) not in (float, int) or not low <= value <= high or not isfinite(value):
        raise ValueError(f"Ground {key} must be a finite number from {low:g} to {high:g}.")
    return float(value)


def normalize_ground_response(value: Mapping[str, Any] | str | None) -> dict[str, Any]:
    """Resolve a surface name or a sparse preset into a complete, independent profile."""
    if value is None:
        value = "dry"
    if isinstance(value, str):
        value = {"kind": value}
    if not isinstance(value, Mapping):
        raise ValueError("Use a ground response preset name or an object with a kind.")
    kind = value.get("kind")
    if not isinstance(kind, str) or kind not in _PRESETS:
        raise ValueError("Choose a ground response from " + ", ".join(_PRESETS) + ".")
    for key in value:
        if key not in LIMITS and key not in ("kind", "color"):
            raise ValueError(f"Unknown ground response field {key!r}.")
    defaults = _PRESETS[kind]
    result = {"kind": kind}
    for (key, bounds), default in zip(LIMITS.items(), defaults):
        result[key] = _number(value.get(key, default), key, *bounds)
    color = value.get("color", defaults[-1])
    if not isinstance(color, (tuple, list)) or len(color) != 3:
        raise ValueError("Ground color needs three linear RGB values.")
    result["color"] = [_number(channel, "color", 0., 1.) for channel in color]
    if kind == "dry" and (*[result[k] for k in LIMITS], tuple(result["color"])) != defaults:
        raise ValueError("Dry removes the ground response. Choose a material before changing its values.")
    return result


def ground_response_presets() -> dict[str, dict[str, Any]]:
    return {kind: normalize_ground_response(kind) for kind in _PRESETS}


def ground_response_schema() -> dict[str, Any]:
    """The same names and ranges used by the level editor and native player."""
    kind = {"type": "string", "enum": list(_PRESETS)}
    properties = {k: {"type": "number", "minimum": low, "maximum": high}
                  for k, (low, high) in LIMITS.items()}
    properties["color"] = {"type": "array", "minItems": 3, "maxItems": 3,
                           "items": {"type": "number", "minimum": 0., "maximum": 1.}}
    return {"oneOf": [kind, {"type": "object", "properties": {"kind": kind, **properties},
                              "required": ["kind"], "additionalProperties": False}]}


def require_ground_collider(actor: Mapping[str, Any]) -> dict[str, Any]:
    collider = actor.get("collider")
    if (not isinstance(collider, dict) or not collider or collider.get("trigger")
            or collider.get("is_trigger") or not collider.get("enabled", True)):
        raise ValueError(f"{actor.get('name') or 'This actor'} requires a solid collider for footprints and tire tracks.")
    return collider


def ground_actors(entities: Iterable[dict], actor_ids: Iterable[str]) -> list[dict]:
    """Older levels have only actor names. Never choose silently between two matches."""
    if isinstance(actor_ids, str):
        raise ValueError("Supply a list of actor IDs or unique names.")
    index = {}
    for actor in entities:
        for key in {actor.get("name"), actor.get("entity_id")}:
            if key:
                index.setdefault(key, []).append(actor)
    rows = []
    seen = set()
    for key in actor_ids:
        if not isinstance(key, str) or not key.strip() or len(index.get(key, ())) != 1:
            raise ValueError(f"Missing or ambiguous ground actor {key!r}.")
        actor = index[key][0]
        if id(actor) in seen:
            raise ValueError("Supply each ground actor only once.")
        seen.add(id(actor))
        rows.append(actor)
    if not rows:
        raise ValueError("Select at least one ground actor.")
    return rows


def assign_ground_response(actors: list[dict], response: Mapping[str, Any] | str) -> None:
    """Validate the whole selection before modifying any of its colliders."""
    if not isinstance(response, (Mapping, str)):
        raise ValueError("Supply a preset name or a ground response object with a kind.")
    normalized = normalize_ground_response(response)
    if not actors:
        raise ValueError("Select at least one ground actor.")
    for actor in actors:
        if actor.get("editor_locked"):
            raise ValueError(f"Unlock {actor.get('name') or 'the actor'} before changing its ground response.")
        require_ground_collider(actor)
    for actor in actors:
        collider = actor["collider"]
        if isinstance(response, str):
            collider["ground_response"] = response
        elif normalized["kind"] == "dry" and len(response) == 1:
            collider.pop("ground_response", None)
        else:
            collider["ground_response"] = {key: list(normalized[key]) if key == "color" else normalized[key]
                                            for key in response}
