"""Cook ordered local-space deformations for shared render and collision triangles."""

from __future__ import annotations

import math
from typing import Any, Mapping

from .player_record_values import _encode, _real


_KINDS = ("bend", "twist", "taper", "melt")
_AXES = ("x", "y", "z")


def deformer_schema() -> dict[str, Any]:
    """Expose the same ordered operations to all playable-world authors."""
    return {
        "type": "array", "minItems": 1,
        "description": (
            "Apply stages in order to a centered solid triangle_mesh collider with collision_asset. "
            "Use render.mesh builtin:cube to display its actual triangles. Supply a subdivided mesh. "
            "Cannot combine with skinning or terrain_wave."
        ),
        "items": {
            "type": "object", "additionalProperties": False, "required": ["kind", "amount"],
            "properties": {
                "kind": {"enum": list(_KINDS)},
                "axis": {"enum": list(_AXES), "default": "y",
                         "description": "Local length axis. Melt pools toward its negative end."},
                "amount": {"type": "number", "description": (
                    "Degrees for bend and twist. Taper changes the positive end radius by a fraction "
                    "(greater than -1, and less than 1 when animated). Melt removes a fraction of "
                    "the softened height (0 to less than 1). For example 0.8 leaves 20%."
                )},
                "period": {"type": "number", "minimum": 0, "default": 0,
                           "description": "Sine cycle in seconds. Zero applies a constant amount."},
                "phase": {"type": "number", "default": 0,
                          "description": "Starting angle in degrees for positive periods."},
                "threshold": {"type": "number", "minimum": 0, "exclusiveMaximum": 1, "default": 0,
                              "description": "Melt only. Keep this lower fraction solid. Zero frees the base to spread."},
                "spread": {"type": "number", "minimum": 0, "default": 1,
                           "description": "Melt only. Maximum added radius is spread times the amount, as a fraction."},
                "duration": {"type": "number", "minimum": 0, "default": 0,
                             "description": "Melt only. Seconds to settle under local gravity. Zero starts settled."},
                "hold": {"type": "number", "minimum": 0, "default": 0,
                         "description": "Melt only. Seconds to stay melted before reforming. Requires return_duration."},
                "return_duration": {"type": "number", "minimum": 0, "default": 0,
                                    "description": "Melt only. Seconds to regain the original shape. Zero stays melted."},
            },
            "if": {"properties": {"kind": {"const": "melt"}}},
            "then": {"properties": {"amount": {"minimum": 0, "exclusiveMaximum": 1},
                                    "period": False, "phase": False},
                     "if": {"required": ["hold"], "properties": {"hold": {"exclusiveMinimum": 0}}},
                     "then": {"required": ["return_duration"],
                              "properties": {"return_duration": {"exclusiveMinimum": 0}}}},
            "else": {"properties": {"threshold": False, "spread": False, "duration": False,
                                    "hold": False, "return_duration": False}},
        },
    }


def deformer_record(entity: Mapping[str, Any]) -> str:
    """Serialize ordered stages, including one-shot and static local gravity melt."""
    name = str(entity.get("name") or entity.get("id") or "Entity")
    collider = entity.get("collider") or {}
    render = entity.get("render") or {}
    stages = entity["mesh_deformers"]
    if (collider.get("shape") != "triangle_mesh" or not collider.get("collision_asset")
            or collider.get("trigger") or "terrain_wave" in collider
            or list(collider.get("center_offset", (0, 0, 0))) != [0, 0, 0]):
        raise ValueError(f"{name} requires a centered, solid triangle mesh without a terrain wave.")
    if render.get("skin_binding") or render.get("mesh") == "builtin:sphere":
        raise ValueError(f"{name} requires an unskinned mesh matching the collision triangles.")
    if not isinstance(stages, (list, tuple)) or not stages:
        raise ValueError(f"{name} needs an ordered list of mesh deformers.")
    parts = ["MESHDEFORMERS", _encode(name)]
    for stage in stages:
        if not isinstance(stage, Mapping):
            raise ValueError(f"{name} requires a mesh deformer object.")
        kind, axis = stage.get("kind"), stage.get("axis", "y")
        if kind not in _KINDS or axis not in _AXES:
            raise ValueError(f"{name} requires bend, twist, taper or melt on axis x, y or z.")
        if kind == "melt":
            if set(stage) - {"kind", "axis", "amount", "threshold", "spread", "duration", "hold", "return_duration"}:
                raise ValueError(
                    f"{name} melt accepts axis, amount, threshold, spread, duration, hold and return_duration."
                )
            values = (stage.get("amount"), stage.get("threshold", 0), stage.get("spread", 1), stage.get("duration", 0))
            hold, recovery = stage.get("hold", 0), stage.get("return_duration", 0)
            if any(type(value) not in (int, float) or not math.isfinite(value) for value in (*values, hold, recovery)):
                raise ValueError(f"{name} requires finite melt settings.")
            amount, threshold, spread, duration = values
            if not (0 <= amount < 1 and 0 <= threshold < 1 and spread >= 0 and duration >= 0):
                raise ValueError(f"{name} melt needs 0 ≤ amount and threshold < 1 and nonnegative spread and duration.")
            if hold < 0 or recovery < 0 or (hold and not recovery) or not math.isfinite(duration + hold + recovery):
                raise ValueError(f"{name} needs nonnegative timing and a positive return_duration when hold is set.")
            parts.extend((kind, axis, *map(_real, values)))
            if recovery:
                parts.extend(("reform", _real(hold), _real(recovery)))
            continue
        if set(stage) - {"kind", "axis", "amount", "period", "phase"}:
            raise ValueError(f"{name} {kind} accepts axis, amount, period and phase.")
        values = stage.get("amount"), stage.get("period", 0), stage.get("phase", 0)
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
            raise ValueError(f"{name} requires finite amount, period and phase.")
        amount, period, phase = values
        if period < 0 or (not period and phase):
            raise ValueError(f"{name} needs a positive period in seconds for oscillation.")
        if kind == "taper" and (amount <= -1 or (period and amount >= 1)):
            raise ValueError(f"{name} taper would collapse or invert the cross-section.")
        parts.extend((kind, axis, *map(_real, values)))
    return "\t".join(parts)
