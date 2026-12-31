"""Editable, deterministic surface curves shared by Garden authoring and native exports."""
from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Mapping
from copy import deepcopy

from .surface_authoring import (
    ANIMATED_FAMILIES, ELEMENT_CONTROLS, ELEMENT_FAMILIES, SURFACE_CONTROLS, linear_rgb,
)

_COLOR = (None, None)
_BASE = {
    "base_color": ("Base color", *_COLOR),
    "roughness": ("Roughness", 0., 1.),
    "metalness": ("Metalness", 0., 1.),
    "clear_coat": ("Clear coat", 0., 1.),
    "anisotropy": ("Brushing", -1., 1.),
}
_DETAIL = ("scale", "detail", "variation", "wear", "wetness", "toon", "rim", "ink", "halftone", "highlight")


def animation_channels(properties: Mapping) -> dict:
    """Only expose properties sampled by the active runtime shading path."""
    if isinstance(properties.get("surface"), Mapping):
        return {"weight": ("Layer weight", 0., 1.),
                **{"parameters."+k: (k, -1e8, 1e8) for k in properties.get("parameters", {})}}
    channels = dict(_BASE)
    detail = properties.get("surface_detail")
    if not isinstance(detail, Mapping):
        return channels
    family = detail.get("family", "plain")
    channels["surface_detail.secondary_color"] = ("Secondary color", *_COLOR)
    if family in ("fire", "laser"):
        keys = ("scale", "detail", "variation", "intensity", "width", "phase")
        return {"base_color": _BASE["base_color"],
                "surface_detail.secondary_color": channels["surface_detail.secondary_color"],
                **{"surface_detail." + k: (SURFACE_CONTROLS.get(k) or ELEMENT_CONTROLS[k])[:3] for k in keys}}
    channels["surface_detail.shadow_color"] = ("Shadow color", *_COLOR)
    keys = list(_DETAIL)
    if family in ("velvet", "carpet", "weave", "skin"):
        keys.append("fuzz")
    if family in ("velvet", "carpet"):
        keys.extend(("pile", "compression"))
    if family == "skin":
        keys.extend(("thickness", "scatter", "freckles"))
    if family in ELEMENT_FAMILIES:
        keys.extend(("intensity", "width"))
    if family in ANIMATED_FAMILIES:
        keys.append("phase")
    for key in keys:
        channels["surface_detail." + key] = (SURFACE_CONTROLS.get(key) or ELEMENT_CONTROLS[key])[:3]
    return channels


def _number(value, low, high, label):
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError(f"{label} must be a number between {low:g} and {high:g}.")
    return float(value)


def normalize_animation(payload: Mapping, properties: Mapping) -> dict:
    """Canonical times are seconds. Reordered, duplicate and invalid keys are rejected."""
    if not isinstance(payload, Mapping) or set(payload) - {
        "duration", "loop", "interpolation", "tracks", "playback_rate", "offset", "ping_pong"
    }:
        raise ValueError("Expected material animation duration, loop, interpolation and tracks.")
    if not payload:
        return {}
    duration = _number(payload.get("duration", 2.), .01, 86400., "Duration")
    loop = payload.get("loop", True)
    mode = payload.get("interpolation", "linear")
    if type(loop) is not bool or mode not in ("step", "linear", "smooth"):
        raise ValueError("Choose a Boolean loop and step, linear or smooth interpolation.")
    tracks = payload.get("tracks")
    if not isinstance(tracks, Mapping) or not tracks:
        raise ValueError("Add at least one keyframe or clear the material animation.")
    allowed = animation_channels(properties)
    result = {}
    for name, keys in tracks.items():
        if name not in allowed:
            raise ValueError(f"Cannot animate {name!r} on this material. Change the channel or surface family.")
        if not isinstance(keys, (tuple, list)) or not keys:
            raise ValueError(f"{name} needs at least one keyframe.")
        label, low, high = allowed[name]
        output = []
        for key in keys:
            if not isinstance(key, (tuple, list)) or len(key) != 2:
                raise ValueError(f"{label} needs [seconds, value] pairs.")
            time = _number(key[0], 0., duration, label + " time")
            if output and time <= output[-1][0]:
                raise ValueError(f"{label} key times must be strictly increasing.")
            if low is None:
                if not isinstance(key[1], str):
                    raise ValueError(f"{label} needs an sRGB #RRGGBB color.")
                linear_rgb(key[1])
                value = key[1].lower()
            else:
                value = _number(key[1], low, high, label)
            output.append([time, value])
        result[name] = output
    clip = dict(duration=duration, loop=loop, interpolation=mode, tracks=result)
    for key, low, high in (("playback_rate", -16, 16), ("offset", 0, 86400)):
        if key in payload:
            clip[key] = _number(payload[key], low, high, key)
    if "ping_pong" in payload:
        if type(payload["ping_pong"]) is not bool:
            raise ValueError("Ping-pong must be true or false.")
        clip["ping_pong"] = payload["ping_pong"]
    return clip


def clip_time(animation, seconds):
    duration = animation["duration"]
    rate = animation.get("playback_rate", 1.)
    ping = animation.get("ping_pong", False)
    period = (2 if ping else 1) * duration
    local = animation.get("offset", 0.) + seconds*rate + (duration if rate < 0 else 0.)
    if animation["loop"]:
        local %= period
        if not local and rate < 0 and not ping:
            return duration
    else:
        local = min(period, max(0., local))
    return min(local, period-local) if ping else local


def _sample(keys, time, mode):
    index = bisect_right(keys, time, key=lambda pair: pair[0])
    if not index or index == len(keys) or mode == "step":
        return keys[max(index - 1, 0)][1]
    start, left = keys[index - 1]
    end, right = keys[index]
    t = (time - start) / (end - start)
    if mode == "smooth":
        t = t * t * (3. - 2. * t)
    if isinstance(left, str):
        # Interpolate in linear light, then return the artist's sRGB color format.
        def srgb(v):
            return round(255 * (12.92*v if v <= .0031308 else 1.055*v**(1/2.4) - .055))
        return "#" + "".join(f"{srgb(a+(b-a)*t):02x}" for a, b in zip(linear_rgb(left), linear_rgb(right)))
    return left + (right - left) * t


def sample_material(properties: Mapping, seconds: float) -> dict:
    """Sample without writing to the source or changing a shared instance."""
    if type(seconds) not in (float, int) or not math.isfinite(seconds) or seconds < 0:
        raise ValueError("Choose a finite nonnegative time in seconds.")
    values = deepcopy(dict(properties))
    key = "animation" if isinstance(values.get("surface"), Mapping) else "material_animation"
    animation = normalize_animation(values.pop(key, {}), values)
    if animation:
        time = clip_time(animation, seconds)
        for name, keys in animation["tracks"].items():
            group, dot, field = name.rpartition(".")
            target = values[group] if dot else values
            target[field] = _sample(keys, time, animation["interpolation"])
    return values


def keyframe_records(encoded_actor: str, render: Mapping):
    """One variable-length row per track. RGB keys reach the GPU as linear triples."""
    animation = normalize_animation(render["material_animation"], render)
    if not animation:
        return
    yield from clip_records(encoded_actor, animation, "MATERIAL_KEYS")


def clip_records(encoded_actor, animation, prefix):
    extended = any(key in animation for key in ("playback_rate", "offset", "ping_pong"))
    for name, keys in sorted(animation["tracks"].items()):
        fields = [prefix + ("_V2" if extended else "_V1"), encoded_actor, name, repr(animation["duration"]),
                  "1" if animation["loop"] else "0", animation["interpolation"]]
        if extended:
            fields.extend((repr(animation.get("playback_rate", 1.)), repr(animation.get("offset", 0.)),
                           "1" if animation.get("ping_pong") else "0"))
        for time, value in keys:
            fields.append(repr(time))
            fields.extend(map(repr, linear_rgb(value) if isinstance(value, str) else (value,)))
        yield "\t".join(fields)
