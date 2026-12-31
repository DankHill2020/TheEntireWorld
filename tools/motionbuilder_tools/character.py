"""Concrete MotionBuilder characterization and plotting operations."""

from __future__ import annotations

import hashlib
import json
import math
import struct
from pathlib import Path
from threading import Lock
from typing import Any, NamedTuple


_SLOT_ALIASES = {
    "Hips": ("hips", "pelvis", "root"),
    "LeftUpLeg": ("leftupleg", "leftthigh", "l_thigh", "thigh_l"),
    "LeftLeg": ("leftleg", "leftcalf", "l_calf", "calf_l"),
    "LeftFoot": ("leftfoot", "l_foot", "foot_l"),
    "RightUpLeg": ("rightupleg", "rightthigh", "r_thigh", "thigh_r"),
    "RightLeg": ("rightleg", "rightcalf", "r_calf", "calf_r"),
    "RightFoot": ("rightfoot", "r_foot", "foot_r"),
    "Spine": ("spine", "spine1", "spine_01"),
    "Head": ("head",),
    "LeftArm": ("leftarm", "leftupperarm", "l_upperarm", "upperarm_l"),
    "LeftForeArm": ("leftforearm", "l_forearm", "lowerarm_l"),
    "LeftHand": ("lefthand", "l_hand", "hand_l"),
    "RightArm": ("rightarm", "rightupperarm", "r_upperarm", "upperarm_r"),
    "RightForeArm": ("rightforearm", "r_forearm", "lowerarm_r"),
    "RightHand": ("righthand", "r_hand", "hand_r"),
}


def _sdk():
    import pyfbsdk

    return pyfbsdk


def _normalized(name: str) -> str:
    return "".join(character for character in str(name or "").lower().split(":")[-1] if character.isalnum() or character == "_")


def _characters(sdk: Any) -> list[Any]:
    scene = sdk.FBSystem().Scene
    direct = getattr(scene, "Characters", None)
    if direct is not None:
        return list(direct)
    return [item for item in scene.Components if isinstance(item, sdk.FBCharacter)]


def _character(sdk: Any, name: str) -> Any | None:
    return next((item for item in _characters(sdk) if str(getattr(item, "Name", "")) == str(name)), None)


def _mapping_from_file(path: str) -> dict[str, str]:
    if not path:
        return {}
    source = Path(path).expanduser()
    if not source.is_file():
        raise FileNotFoundError(f"Character definition does not exist: {source}")
    data = json.loads(source.read_text(encoding="utf-8"))
    values = data.get("slots") or data.get("mapping") or data
    if not isinstance(values, dict):
        raise ValueError("Character definition must contain a slot-to-model mapping.")
    return {str(slot): str(model) for slot, model in values.items() if model}


def _auto_mapping(sdk: Any) -> dict[str, str]:
    models = []
    skeleton_type = getattr(sdk, "FBModelSkeleton", ())
    for component in sdk.FBSystem().Scene.Components:
        if skeleton_type and not isinstance(component, skeleton_type):
            continue
        name = str(getattr(component, "LongName", "") or getattr(component, "Name", ""))
        if name:
            models.append((name, _normalized(name)))
    mapping: dict[str, str] = {}
    for slot, aliases in _SLOT_ALIASES.items():
        match = next((name for name, normalized in models if normalized in aliases), "")
        if not match:
            match = next((name for name, normalized in models if any(normalized.endswith(alias) for alias in aliases)), "")
        if match:
            mapping[slot] = match
    return mapping


def _assign_slot(character: Any, slot: str, model: Any) -> bool:
    property_value = character.PropertyList.Find(str(slot) + "Link")
    if property_value is None:
        return False
    try:
        property_value.removeAll()
    except Exception:
        try:
            property_value.RemoveAll()
        except Exception:
            pass
    for method_name in ("append", "Add"):
        method = getattr(property_value, method_name, None)
        if callable(method):
            method(model)
            return True
    return False


def create_character(character_name: str, definition_file: str = "") -> dict[str, Any]:
    sdk = _sdk()
    name = str(character_name or "").strip()
    if not name:
        raise ValueError("character_name is required")
    character = _character(sdk, name) or sdk.FBCharacter(name)
    mapping = _mapping_from_file(definition_file) or _auto_mapping(sdk)
    assigned: dict[str, str] = {}
    missing_models: list[str] = []
    for slot, model_name in mapping.items():
        model = sdk.FBFindModelByLabelName(model_name)
        if model is None:
            missing_models.append(model_name)
            continue
        if _assign_slot(character, slot, model):
            assigned[slot] = model_name
    if not assigned and not bool(character.GetCharacterize()):
        raise RuntimeError("No character slots could be mapped; provide a definition file or standard joint names.")
    if not bool(character.GetCharacterize()):
        result = character.SetCharacterizeOn(True)
        if result is False or not bool(character.GetCharacterize()):
            raise RuntimeError("MotionBuilder rejected the character mapping.")
    return {
        "ok": True,
        "character": name,
        "characterized": bool(character.GetCharacterize()),
        "assigned_slots": assigned,
        "missing_models": missing_models,
    }


# These are the principal body destinations shared by MotionBuilder's FK control
# rig and skeleton. Never use keys on an unrelated scene model as plot evidence.
_PLOT_JOINTS = ("Hips", "Chest", "Head") + tuple(
    side + joint for side in ("Left", "Right")
    for joint in ("Hip", "Knee", "Ankle", "Shoulder", "Elbow", "Wrist")
)
# MotionBuilder has one current take. Guard it across native callbacks even
# when a callback renames the character or targets another linked character.
_PLOT_LOCK = Lock()
_PLOT_OPTIONS = {
    "PlotAllTakes": False,
    "PlotLockedProperties": False,
    "PlotOnFrame": True,
    "PlotTranslationOnRootOnly": False,
    "PreciseTimeDiscontinuities": False,
    "UseConstantKeyReducer": False,
}


class _PlotScope(NamedTuple):
    scene: Any
    character: Any
    take: Any
    layer: Any
    take_name: str
    layer_index: int
    start: float
    end: float
    labels: tuple[tuple[str, str], ...]
    models: dict[str, Any]


def _plot_scope(sdk, name, to_rig) -> _PlotScope:
    """Pin native instances as well as labels so same-name swaps cannot pass."""
    system = sdk.FBSystem()
    scene, take = system.Scene, system.CurrentTake
    matches = [item for item in _characters(sdk) if str(item.Name) == name]
    if len(matches) != 1 or take is None:
        raise ValueError("Plotting requires one unambiguous character and an active take.")
    character = matches[0]
    if not character.GetCharacterize():
        raise RuntimeError("Character must be characterized before plotting.")
    layer_index = take.GetCurrentLayer()
    layer = take.GetLayer(layer_index)
    if layer is None:
        raise RuntimeError("Cannot identify the current animation layer.")
    span = take.LocalTimeSpan
    start, end = span.GetStart().GetSecondDouble(), span.GetStop().GetSecondDouble()
    if not (math.isfinite(start) and math.isfinite(end) and start <= end):
        raise ValueError("Cannot plot an invalid take range.")
    body = getattr(sdk, "FBBodyNodeId", None)
    lookup = getattr(character, "GetCtrlRigModel" if to_rig else "GetModel", None)
    if body is None or not callable(lookup):
        raise RuntimeError("MotionBuilder destination-model readback is unavailable.")
    models = {}
    for joint in _PLOT_JOINTS:
        node = getattr(body, "kFB" + joint + "NodeId", None)
        if node is not None:
            model = lookup(node)
            if model is not None:
                models[joint] = model
    if "Hips" not in models:
        raise RuntimeError("Bind the destination hips before plotting so the target can be verified.")
    if len({id(model) for model in models.values()}) != len(models):
        raise RuntimeError("Several plot joints resolve to the same destination model.")
    labels = tuple((joint, str(model.LongName)) for joint, model in models.items())
    return _PlotScope(scene, character, take, layer, str(take.Name), layer_index, start, end, labels, models)


def _check_plot_scope(sdk, name, to_rig, baseline):
    current = _plot_scope(sdk, name, to_rig)
    if (current.scene is not baseline.scene or current.character is not baseline.character
            or current.take is not baseline.take or current.layer is not baseline.layer
            or current.take_name != baseline.take_name or current.layer_index != baseline.layer_index
            or current.start != baseline.start or current.end != baseline.end or current.labels != baseline.labels
            or any(model is not baseline.models[joint] for joint, model in current.models.items())):
        raise RuntimeError("Plot character, destination, take, time range or active layer changed.")


def _curve_samples(curve, start, end, period):
    """Measure actual keys in seconds. Keep memory independent of take length."""
    inside = hashlib.sha256()
    outside = hashlib.sha256()
    tolerance = min(period * 1e-4, 1e-6)
    expected = 1 + math.floor((end - start + tolerance) / period)
    end_key_allowed = end - (start + (expected - 1) * period) > tolerance
    previous = -math.inf
    count = 0
    aligned = True
    if curve is not None:
        for key in curve.Keys:
            time = key.Time.GetSecondDouble()
            value = float(key.Value)
            if not math.isfinite(time) or not math.isfinite(value) or time <= previous:
                raise RuntimeError("Destination keys must have finite values and increasing times.")
            previous = time
            row = struct.pack("<dd", time, value)
            if time < start - tolerance or time > end + tolerance:
                outside.update(row)
                continue
            inside.update(row)
            # A take ending between requested samples may include a final end key.
            if end_key_allowed and count == expected and abs(time - end) <= tolerance:
                end_key_allowed = False
                continue
            aligned = aligned and abs(time - (start + count * period)) <= tolerance
            count += 1
    return inside.digest(), outside.digest(), aligned and count == expected


def _plot_curves(scope: _PlotScope, period: float):
    result = {}
    for joint, model in scope.models.items():
        for channel in ("Translation", "Rotation", "Scaling"):
            node = getattr(model, channel).GetAnimationNode()
            axes = list(node.Nodes) if node is not None else []
            if not axes and (node is None or node.FCurve is None):
                axes = [None] * 3
            if len(axes) != 3:
                raise RuntimeError("Cannot read three destination animation channels for " + joint + "." + channel)
            for axis, child in enumerate(axes):
                curve = child.FCurve if child is not None else None
                result[joint, channel, axis] = _curve_samples(curve, scope.start, scope.end, period)
    return result


def _stable_curves(sdk, name, to_rig, scope, period):
    _check_plot_scope(sdk, name, to_rig, scope)
    first = _plot_curves(scope, period)
    _check_plot_scope(sdk, name, to_rig, scope)
    second = _plot_curves(scope, period)
    _check_plot_scope(sdk, name, to_rig, scope)
    if first != second:
        raise RuntimeError("Destination curves changed during MotionBuilder readback.")
    return second


def _verify_plot(before, after):
    changed_motion = False
    for (joint, channel, axis), (samples, outside, complete) in after.items():
        previous, protected, _ = before[joint, channel, axis]
        label = f"{joint}.{channel}[{axis}]"
        if outside != protected:
            raise RuntimeError("Keys outside the take changed on " + label)
        # Root motion, mapped FK rotations, and any other changed channel
        # must cover the requested range at the requested sample interval.
        required = channel == "Rotation" or (joint == "Hips" and channel == "Translation")
        if required and samples != previous:
            changed_motion = True
        if (required or samples != previous) and not complete:
            raise RuntimeError("Missing samples or incorrect plot cadence on " + label)
    if not changed_motion:
        raise RuntimeError("Destination motion is unchanged. Plotting was not independently verified.")


def plot_animation(character_name: str, plot_to_rig: bool = True, fps: int = 30) -> dict[str, Any]:
    """Check plotted FK samples, not retarget quality or visual pose fidelity."""
    sdk = _sdk()
    if type(plot_to_rig) is not bool or type(fps) not in (float, int) or not math.isfinite(fps) or fps <= 0:
        raise ValueError("plot_to_rig must be Boolean and fps must be a positive finite number.")
    name = str(character_name)
    if not name.strip():
        raise ValueError("character_name is required")
    if not _PLOT_LOCK.acquire(blocking=False):
        raise RuntimeError("A MotionBuilder plot is already in progress on the current take.")
    try:
        return _plot_character(sdk, name, plot_to_rig, float(fps))
    finally:
        _PLOT_LOCK.release()


def _check_plot_options(options, period):
    for setting, expected in _PLOT_OPTIONS.items():
        if getattr(options, setting) != expected:
            raise RuntimeError("Unexpected MotionBuilder plot setting " + setting)
    if options.PlotPeriod.GetSecondDouble() != period:
        raise RuntimeError("MotionBuilder changed the requested PlotPeriod")


def _plot_character(sdk, name, plot_to_rig, frame_rate):
    options = sdk.FBPlotOptions()
    for setting, expected in _PLOT_OPTIONS.items():
        setattr(options, setting, expected)
    plot_period = sdk.FBTime()
    plot_period.SetSecondDouble(1.0 / frame_rate)
    period = plot_period.GetSecondDouble()
    if not math.isfinite(period) or period <= 0 or not math.isclose(period, 1.0 / frame_rate, rel_tol=1e-7):
        raise ValueError("MotionBuilder cannot represent the requested sample interval.")
    options.PlotPeriod = plot_period
    destination = (
        sdk.FBCharacterPlotWhere.kFBCharacterPlotOnControlRig
        if plot_to_rig else sdk.FBCharacterPlotWhere.kFBCharacterPlotOnSkeleton
    )
    scope = _plot_scope(sdk, name, plot_to_rig)
    before = _stable_curves(sdk, name, plot_to_rig, scope, period)
    _check_plot_options(options, period)
    after = None
    try:
        if not scope.character.PlotAnimation(destination, options):
            raise RuntimeError("MotionBuilder rejected the plot.")
        _check_plot_options(options, period)
        after = _stable_curves(sdk, name, plot_to_rig, scope, period)
        _verify_plot(before, after)
    except BaseException as exc:
        # PlotAnimation can leave a partial bake. There is no safe per-key
        # ownership signal to undo callbacks or replay the native operator.
        try:
            if after is None:
                after = _stable_curves(sdk, name, plot_to_rig, scope, period)
            state = "changed" if after != before else "unchanged"
        except Exception:
            state = "unverified"
        detail = f"MotionBuilder plot incomplete. Destination curves {state}. Inspect before retrying."
        if not isinstance(exc, Exception):
            if hasattr(exc, "add_note"):
                exc.add_note(detail)
            raise
        raise RuntimeError(f"{detail} {exc}") from exc
    return {
        "ok": True,
        "character": name,
        "plot_destination": "control_rig" if plot_to_rig else "skeleton",
        "fps": frame_rate,
        "take": scope.take_name,
    }


def inspect_character_slots(character_name: str, definition_file: str = "") -> dict[str, Any]:
    """Compare each live character link to the source definition, including the actual model identity."""
    sdk = _sdk()
    characters = [c for c in _characters(sdk) if str(c.Name) == character_name]
    if len(characters) != 1:
        raise ValueError("Expected one unambiguous MotionBuilder character")
    character = characters[0]
    mapping = _mapping_from_file(definition_file) if definition_file else _auto_mapping(sdk)
    if not mapping:
        raise ValueError("Could not resolve an independent character mapping")
    problems = []
    for slot, name in mapping.items():
        links = character.PropertyList.Find(slot + "Link")
        requested = sdk.FBFindModelByLabelName(name)
        if requested is None or links is None or len(links) != 1 or links[0] != requested:
            problems.append(slot)
    return {"characterized": bool(character.GetCharacterize()), "incorrect_slots": problems}


__all__ = ["create_character", "plot_animation"]
