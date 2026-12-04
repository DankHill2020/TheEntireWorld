"""Safe, model-independent assisted posing for native animation takes.

The assistant separates proposal from application.  A learned model, prompt
router, or direct manipulator may provide sparse targets; deterministic IK,
contact, and balance constraints produce the preview that is reviewed before
an additive animation layer is written.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
import math
from typing import Any, Mapping, Sequence
import uuid

from tech_connector.game_engine.authoring.tc_animation_take_service import (
    add_animation_layer,
    set_keyframe,
)
from tech_connector.game_engine.runtime.tc_procedural_animation_service import solve_two_bone_ik


ANIMATION_ASSISTANT_SCHEMA = "tech_connector.animation_assistant.v1"
Vector3 = tuple[float, float, float]


@dataclass(frozen=True)
class PinnedControl:
    control_id: str
    target: Vector3
    weight: float = 1.0
    contact: bool = False
    ground_height: float = 0.0


@dataclass(frozen=True)
class LimbChain:
    chain_id: str
    root: str
    joint: str
    end: str
    pole: Vector3 = (0.0, 0.0, 1.0)
    maximum_stretch: float = 1.02


def preview_assisted_pose(
    pose: Mapping[str, Sequence[float]],
    *,
    pins: Sequence[PinnedControl | Mapping[str, Any]] = (),
    chains: Sequence[LimbChain | Mapping[str, Any]] = (),
    masses: Mapping[str, float] | None = None,
    pelvis_control: str = "",
    balance: float = 1.0,
    ground_tolerance: float = 0.02,
) -> dict[str, Any]:
    """Build an inspectable pose proposal without changing the rig or take."""
    original = {str(control): _vec3(value) for control, value in pose.items()}
    if not original:
        raise ValueError("Assisted posing requires at least one control position.")
    solved = dict(original)
    normalized_pins = tuple(_pin(value) for value in pins)
    normalized_chains = tuple(_chain(value) for value in chains)
    diagnostics: list[dict[str, str]] = []
    chain_by_end = {chain.end: chain for chain in normalized_chains}

    for pin in normalized_pins:
        if pin.control_id not in solved:
            diagnostics.append({
                "severity": "warning", "code": "missing_pinned_control",
                "message": f"Pinned control is not in the pose: {pin.control_id}",
            })
            continue
        target = pin.target
        if pin.contact:
            target = (target[0], float(pin.ground_height), target[2])
        chain = chain_by_end.get(pin.control_id)
        if chain is not None:
            missing = [name for name in (chain.root, chain.joint, chain.end) if name not in solved]
            if missing:
                diagnostics.append({
                    "severity": "warning", "code": "incomplete_limb_chain",
                    "message": f"{chain.chain_id} is missing: {', '.join(missing)}",
                })
            else:
                solved_joint, solved_end, _stretch = solve_two_bone_ik(
                    solved[chain.root], solved[chain.joint], solved[chain.end], target,
                    chain.pole, maximum_stretch=chain.maximum_stretch,
                )
                solved[chain.joint] = _lerp(solved[chain.joint], solved_joint, pin.weight)
                solved[chain.end] = _lerp(solved[chain.end], solved_end, pin.weight)
                continue
        solved[pin.control_id] = _lerp(solved[pin.control_id], target, pin.weight)

    contact_ids = [
        pin.control_id for pin in normalized_pins
        if pin.contact and pin.control_id in solved
    ]
    before_com = _center_of_mass(original, masses)
    balance_shift = (0.0, 0.0, 0.0)
    if contact_ids and pelvis_control and pelvis_control in solved and float(balance) > 0.0:
        support = [solved[control] for control in contact_ids]
        minimum_x, maximum_x = min(row[0] for row in support), max(row[0] for row in support)
        minimum_z, maximum_z = min(row[2] for row in support), max(row[2] for row in support)
        com = _center_of_mass(solved, masses)
        target_x = min(maximum_x, max(minimum_x, com[0]))
        target_z = min(maximum_z, max(minimum_z, com[2]))
        strength = max(0.0, min(1.0, float(balance)))
        balance_shift = ((target_x - com[0]) * strength, 0.0, (target_z - com[2]) * strength)
        solved[pelvis_control] = _add(solved[pelvis_control], balance_shift)

    after_com = _center_of_mass(solved, masses)
    changes = []
    for control_id in sorted(solved):
        if _distance(original[control_id], solved[control_id]) <= 1.0e-7:
            continue
        changes.append({
            "control_id": control_id,
            "before": list(original[control_id]), "after": list(solved[control_id]),
            "delta": list(_subtract(solved[control_id], original[control_id])),
        })
    contact_error = max((abs(solved[name][1] - _pin_ground(normalized_pins, name))
                         for name in contact_ids), default=0.0)
    status = "ready" if changes and contact_error <= max(0.0, float(ground_tolerance)) else (
        "unchanged" if not changes else "needs_review"
    )
    return {
        "schema": ANIMATION_ASSISTANT_SCHEMA,
        "preview_id": f"assist_{uuid.uuid4().hex[:12]}",
        "status": status,
        "source_pose_hash": pose_fingerprint(original),
        "candidate_pose": {key: list(value) for key, value in solved.items()},
        "changes": changes, "diagnostics": diagnostics,
        "metrics": {
            "changed_controls": len(changes),
            "pinned_controls": len(normalized_pins),
            "contact_controls": len(contact_ids),
            "maximum_contact_error": contact_error,
            "center_of_mass_before": list(before_com),
            "center_of_mass_after": list(after_com),
            "balance_shift": list(balance_shift),
        },
        "safe_to_apply": status == "ready" and not any(
            row["severity"] == "error" for row in diagnostics
        ),
    }


def apply_assisted_pose(
    graph: Any,
    take_id: str,
    preview: Mapping[str, Any],
    *,
    frame: int,
    current_pose: Mapping[str, Sequence[float]],
    layer_name: str = "Animation Assistant",
) -> dict[str, Any]:
    """Atomically write an approved preview to a dedicated additive layer."""
    if str(preview.get("schema") or "") != ANIMATION_ASSISTANT_SCHEMA:
        raise ValueError("Unsupported animation-assistant preview.")
    if not bool(preview.get("safe_to_apply")):
        raise ValueError("Animation-assistant preview is not safe to apply.")
    current_hash = pose_fingerprint(current_pose)
    if current_hash != str(preview.get("source_pose_hash") or ""):
        raise RuntimeError("The pose changed after preview; generate a new animation-assistant preview.")
    before_animation = deepcopy(graph.animation)
    take = graph.animation.get(str(take_id))
    if not isinstance(take, dict):
        raise KeyError(f"Unknown animation take: {take_id}")
    resolved_layer = _unique_layer_name(take, layer_name)
    try:
        add_animation_layer(graph, take_id, resolved_layer, weight=1.0, additive=True)
        key_count = 0
        for change in preview.get("changes") or ():
            control_id = str(change.get("control_id") or "")
            if control_id not in graph.nodes:
                raise KeyError(f"Animation control no longer exists: {control_id}")
            after = _vec3(change.get("after") or ())
            before = _vec3(change.get("before") or ())
            delta = _subtract(after, before)
            for axis, value in zip("XYZ", delta):
                set_keyframe(
                    graph, take_id, control_id, f"translate{axis}", int(frame), value,
                    layer=resolved_layer, interpolation="auto",
                )
                key_count += 1
    except Exception:
        graph.animation = before_animation
        raise
    return {
        "schema": ANIMATION_ASSISTANT_SCHEMA,
        "status": "applied", "preview_id": str(preview.get("preview_id") or ""),
        "take_id": str(take_id), "layer": resolved_layer, "frame": int(frame),
        "key_count": key_count, "undo_snapshot": before_animation,
    }


def undo_assisted_pose(graph: Any, receipt: Mapping[str, Any]) -> dict[str, Any]:
    snapshot = receipt.get("undo_snapshot")
    if not isinstance(snapshot, dict):
        raise ValueError("Animation-assistant receipt has no undo snapshot.")
    graph.animation = deepcopy(snapshot)
    return {"schema": ANIMATION_ASSISTANT_SCHEMA, "status": "undone",
            "preview_id": str(receipt.get("preview_id") or "")}


def pose_fingerprint(pose: Mapping[str, Sequence[float]]) -> str:
    normalized = {str(key): list(_vec3(value)) for key, value in sorted(pose.items())}
    return hashlib.sha256(json.dumps(normalized, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _pin(value: PinnedControl | Mapping[str, Any]) -> PinnedControl:
    if isinstance(value, PinnedControl):
        return value
    return PinnedControl(
        str(value.get("control_id") or ""), _vec3(value.get("target") or ()),
        max(0.0, min(1.0, float(value.get("weight", 1.0)))),
        bool(value.get("contact", False)), float(value.get("ground_height", 0.0)),
    )


def _chain(value: LimbChain | Mapping[str, Any]) -> LimbChain:
    if isinstance(value, LimbChain):
        return value
    return LimbChain(
        str(value.get("chain_id") or value.get("end") or "limb"),
        str(value.get("root") or ""), str(value.get("joint") or ""), str(value.get("end") or ""),
        _vec3(value.get("pole") or (0.0, 0.0, 1.0)),
        max(1.0, float(value.get("maximum_stretch", 1.02))),
    )


def _pin_ground(pins: Sequence[PinnedControl], control_id: str) -> float:
    return next((pin.ground_height for pin in pins if pin.control_id == control_id), 0.0)


def _center_of_mass(pose: Mapping[str, Vector3], masses: Mapping[str, float] | None) -> Vector3:
    weights = {key: max(0.0, float((masses or {}).get(key, 1.0))) for key in pose}
    total = sum(weights.values()) or 1.0
    return tuple(sum(pose[key][axis] * weights[key] for key in pose) / total for axis in range(3))  # type: ignore[return-value]


def _unique_layer_name(take: Mapping[str, Any], requested: str) -> str:
    base = str(requested or "Animation Assistant").strip() or "Animation Assistant"
    layers = take.get("layers") if isinstance(take.get("layers"), Mapping) else {}
    if base not in layers:
        return base
    index = 2
    while f"{base} {index}" in layers:
        index += 1
    return f"{base} {index}"


def _vec3(value: Sequence[float]) -> Vector3:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("Animation-assistant positions must contain three finite values.")
    result = tuple(float(component) for component in value)
    if not all(math.isfinite(component) for component in result):
        raise ValueError("Animation-assistant positions must contain three finite values.")
    return result  # type: ignore[return-value]


def _lerp(first: Vector3, second: Vector3, weight: float) -> Vector3:
    alpha = max(0.0, min(1.0, float(weight)))
    return tuple(first[index] + (second[index] - first[index]) * alpha for index in range(3))  # type: ignore[return-value]


def _add(first: Vector3, second: Vector3) -> Vector3:
    return tuple(first[index] + second[index] for index in range(3))  # type: ignore[return-value]


def _subtract(first: Vector3, second: Vector3) -> Vector3:
    return tuple(first[index] - second[index] for index in range(3))  # type: ignore[return-value]


def _distance(first: Vector3, second: Vector3) -> float:
    return math.sqrt(sum(value * value for value in _subtract(first, second)))


__all__ = [
    "ANIMATION_ASSISTANT_SCHEMA", "LimbChain", "PinnedControl",
    "apply_assisted_pose", "pose_fingerprint", "preview_assisted_pose", "undo_assisted_pose",
]
