"""Template-relative FK and pose-matched IK for fitted bipeds and quadrupeds.

Positions, targets, poles and hock hints are in Garden world metres. FK keys
are joint IDs or unambiguous template slots. Euler XYZ degrees rotate about
world-aligned bind axes inherited from the parent, as in the figure editor.
"""
from __future__ import annotations

from copy import deepcopy
import math
from typing import Mapping

import numpy as np

from .animation_learning_service import _slerp
from .rig_evaluation_service import (
    _column_matrix_from_quaternion, _euler_from_quaternion_xyz, _local_matrix,
    _quaternion_from_column_matrix,
)
from ..assets.rig_asset_service import ordered_rig_bones


_SEGMENTS = {
    "biped": {"arm": ("Arm", "ForeArm", "Hand"), "leg": ("UpLeg", "Leg", "Foot")},
    "quadruped": {"front": ("shoulder", "elbow", "carpus", "paw"),
                  "hind": ("hip", "stifle", "hock", "paw")},
}
_IDENTITY = np.eye(3)


def character_limbs(fit):
    """Map each solve control to its proximal-to-distal template chain."""
    names = [f"{side}_{part}" for side in ("left", "right") for part in _SEGMENTS[fit["family"]]]
    names.extend(module["name"] for module in fit.get("modules", ()))
    return {name: _chain(fit, name) for name in names}


def _chain(fit, limb):
    if not isinstance(limb, str):
        raise ValueError("Use the limb name for an IK target.")
    for module in fit.get("modules", ()):
        if limb == module["name"]:
            chain = module["chain"]
            if (len(chain) not in (3, 4) or any(key not in fit["parents"] for key in chain)
                    or any(fit["parents"][b] != a for a, b in zip(chain, chain[1:]))):
                raise ValueError(f"Restore the complete joint chain for {limb}.")
            return chain
    side, _, part = limb.partition("_")
    family = fit["family"]
    if side not in ("left", "right") or part not in _SEGMENTS[family]:
        raise ValueError(f"Unknown {family} limb {limb}.")
    prefix = side.title() if family == "biped" else f"{side[0].upper()}_{part}_"
    roles = [prefix + segment for segment in _SEGMENTS[family][part]]
    try:
        chain = [fit["slots"][slot] for slot in roles]
        if any(fit["parents"][b] != a for a, b in zip(chain, chain[1:])):
            raise ValueError(f"Expected a direct parent chain for {limb}.")
    except KeyError as exc:
        raise ValueError(f"Missing {limb} template joint {exc.args[0]}.") from exc
    return chain


def _vector(value, label):
    raw = np.asarray(value)
    if (raw.shape != (3,) or raw.dtype.kind not in "iuf" or not np.isfinite(raw).all()
            or any(isinstance(item, (bool, np.bool_)) for item in value)):
        raise ValueError(f"Use three finite numbers for {label}.")
    return raw.astype(float)


def _rotation(angles, label):
    return _local_matrix({"rotate": _vector(angles, label).tolist()})[:3, :3]


def _unit(vector, fallback):
    length = np.linalg.norm(vector)
    return vector / length if length > 1e-12 else fallback


def _perpendicular(axis, *hints):
    for hint in hints:
        delta = hint - axis * (hint @ axis)
        if np.linalg.norm(delta) > 1e-10:
            return delta / np.linalg.norm(delta)
    return _perpendicular(axis, _IDENTITY[np.argmin(abs(axis))])


def _swing(source, goal, hint):
    """Shortest swing in row-vector space, retaining FK roll at the join."""
    a, b = source / np.linalg.norm(source), goal / np.linalg.norm(goal)
    cross = np.cross(a, b)
    cosine = np.clip(a @ b, -1., 1.)
    if cosine < 0 and np.linalg.norm(cross) < 1e-12:
        axis = _perpendicular(a, hint)
        return 2 * np.outer(axis, axis) - _IDENTITY
    # atan2 stays well-conditioned for almost opposite directions.
    half = .5 * math.atan2(float(np.linalg.norm(cross)), float(cosine))
    axis = _unit(cross, _IDENTITY[0])
    return _column_matrix_from_quaternion([*(math.sin(half) * axis), math.cos(half)]).T


def _hinge(start, end, a, b, pole, fallback):
    """Intersect the two link spheres, including a fully folded equal pair."""
    delta = end - start
    reach = np.linalg.norm(delta)
    if reach < 1e-12:
        return start + a * _unit(pole - start, fallback)
    axis = delta / reach
    along = float(np.clip((a*a - b*b + reach*reach) / (2*reach), -a, a))
    radius = math.sqrt(max(0., a*a - along*along))
    return start + along * axis + radius * _perpendicular(axis, pole - start, fallback)


def _hock(start, foot, hint, lengths, fallback):
    """Find the nearest hock on the paw sphere reachable by both upper links."""
    a, b, c = lengths
    delta = start - foot
    reach = np.linalg.norm(delta)
    preferred = _unit(hint - foot, fallback)
    if reach < 1e-12:
        return foot + c * preferred
    axis = delta / reach
    # The hip-to-hock distance is bounded by the two-link triangle inequality.
    near = max(abs(a-b), abs(reach-c))
    far = min(a+b, reach+c)
    chosen = np.clip(np.linalg.norm(delta - c*preferred), near, far)
    along = float(np.clip((reach*reach+c*c-chosen*chosen) / (2*reach), -c, c))
    radius = math.sqrt(max(0., c*c-along*along))
    return foot + axis * along + radius * _perpendicular(axis, preferred, fallback)


def _limb_rotations(limb, chain, control, positions, axes, warnings):
    allowed = {"target", "pole", "rotation", "blend"}
    if len(chain) == 4:
        allowed.add("hock")
    if not isinstance(control, Mapping) or "target" not in control or control.keys() - allowed:
        raise ValueError(f"Use a target and only these {limb} controls: {sorted(allowed)}.")
    blend = control.get("blend", 1.)
    if type(blend) not in (int, float) or not 0 <= blend <= 1:
        raise ValueError(f"Use a blend from zero to one for {limb}.")
    target = _vector(control["target"], "target")
    points = np.array([positions[k] for k in chain])
    start, mid, end = points[0], points[1], points[-1]
    lengths = np.linalg.norm(np.diff(points, axis=0), axis=1)
    if min(lengths) <= 1e-9:
        raise ValueError(f"Refit zero-length segments in {limb} before using IK.")
    minimum = max(0., 2*max(lengths) - lengths.sum())
    maximum = lengths.sum()
    distance = np.linalg.norm(target - start)
    reach = float(np.clip(distance, minimum, maximum))
    aim = _unit(target-start, _unit(end-start, _IDENTITY[1]))
    foot = start + reach * aim
    fallback = _IDENTITY[2] if limb.endswith(("_leg", "_hind")) else -_IDENTITY[2]
    if "pole" in control:
        pole = _vector(control["pole"], "pole")
    else:
        axis = _unit(end-start, aim)
        elbow = mid-start
        offset = elbow - axis*(elbow @ axis)
        bend = fallback if np.linalg.norm(offset) < maximum * .001 else offset
        pole = start + maximum * _perpendicular(axis, bend, fallback)
    hint = _vector(control["hock"], "hock") if "hock" in control else foot + points[-2] - end
    solved = points.copy()
    # Preserve a matching FK pose exactly, including roll and straight limbs.
    if not (np.linalg.norm(end-target) < 1e-10 and
            ("pole" not in control or np.linalg.norm(mid-pole) < 1e-10) and
            ("hock" not in control or np.linalg.norm(points[-2]-hint) < 1e-10)):
        solved[-1] = foot
        if len(chain) == 4:
            solved[2] = _hock(start, foot, hint, lengths, -fallback)
        solved[1] = _hinge(start, solved[2], lengths[0], lengths[1], pole, fallback)

    world = {}
    for i, key in enumerate(chain[:-1]):
        swing = _swing(points[i+1]-points[i], solved[i+1]-solved[i], pole-start)
        world[key] = axes[key] @ swing
    tip = chain[-1]
    world[tip] = _rotation(control["rotation"], "rotation") if "rotation" in control else axes[tip]
    clipped = abs(distance-reach) > 1e-8
    if clipped and blend:
        warnings.append(f"{limb} target limited to reachable length ({reach:.6g} m).")
    return world, {"target": target.tolist(), "blend": blend, "clamped": bool(clipped),
                   "pole": pole.tolist(), "joints": chain}


def _evaluate(order, bind, parents, local, translation):
    positions, axes = {}, {}
    for key in order:
        parent = parents[key]
        if parent:
            positions[key] = positions[parent] + (bind[key] - bind[parent]) @ axes[parent]
            axes[key] = local[key] @ axes[parent]
        else:
            positions[key] = bind[key] + translation
            axes[key] = local[key]
    return positions, axes


def _blend_rotation(first, last, blend):
    if blend == 0:
        return first
    if blend == 1:
        return last
    a = _quaternion_from_column_matrix(first.T)
    b = _quaternion_from_column_matrix(last.T)
    return _column_matrix_from_quaternion(_slerp(a, b, blend)).T


POSE_TEST_FPS = 24


def iter_pose_samples(fit, matrices):
    """Interpolate rest to a test pose using the exporter's parent-space rotations.

    The return half of each test retraces the same samples. Endpoints are tested
    separately. Translation is recovered from the rotating bind offsets.
    """
    parents = fit["parents"]
    order = [k for k, _, _ in ordered_rig_bones(
        [{"name": key, "parent": parent} for key, parent in parents.items()])]
    bind = {k: np.asarray(p, dtype=float) for k, p in fit["positions"].items()}
    goal = {k: np.reshape(m, (4, 4)) for k, m in matrices.items()}
    turns, translations = {}, {}
    for k in order:
        parent = parents[k]
        local = goal[k][:3, :3]
        if parent:
            local = local @ goal[parent][:3, :3].T
        else:
            translations[k] = bind[k] @ local + goal[k][3, :3] - bind[k]
        if np.max(np.abs(local - _IDENTITY)) > 1.e-10:
            turns[k] = local
    peak = POSE_TEST_FPS // 2
    for step in range(1, peak):
        fraction = step / peak
        world = {}
        for k in order:
            matrix = np.eye(4)
            parent = parents[k]
            basis = world[parent][:3, :3] if parent else _IDENTITY
            position = (bind[k] @ basis + world[parent][3, :3] if parent
                        else bind[k] + fraction * translations[k])
            if k in turns:
                basis = _blend_rotation(_IDENTITY, turns[k], fraction) @ basis
            matrix[:3, :3] = basis
            matrix[3, :3] = position - bind[k] @ basis
            world[k] = matrix
        yield {k: v.ravel() for k, v in world.items()}


def solve_character_pose(fit: Mapping, pose: Mapping) -> dict:
    """Apply FK, world IK and rotation blending, preserving all link lengths.

    Pose keys are translation, fk (bone/slot to XYZ degrees), and ik (limb to
    target, optional pole, quadruped hock, end rotation and blend). End rotation
    is relative to bind in world axes. Blend zero uses FK, one uses IK.
    """
    if not isinstance(fit, Mapping) or fit.get("family") not in _SEGMENTS:
        raise ValueError("Choose a fitted biped or quadruped.")
    if (not isinstance(pose, Mapping) or pose.keys() - {"fk", "ik", "translation"} or
            any(not isinstance(pose.get(k, {}), Mapping) for k in ("fk", "ik"))):
        raise ValueError("Use fk and ik control dictionaries and an optional translation.")
    if any(not isinstance(fit.get(k), Mapping) for k in ("positions", "parents", "slots")):
        raise ValueError("Fit a complete template with positions, parents and named slots.")
    bind = {k: _vector(v, k) for k, v in fit["positions"].items()}
    parents = fit["parents"]
    if not bind or bind.keys() != parents.keys():
        raise ValueError("Every fitted joint needs its parent and position.")
    order = [k for k, _, _ in ordered_rig_bones(
        [{"name": key, "parent": parent} for key, parent in parents.items()])]
    local = {}
    for key, angles in pose.get("fk", {}).items():
        joint = fit["slots"].get(key, key)
        if joint not in bind or joint in local or (key in bind and key != joint):
            raise ValueError(f"Unknown, repeated or ambiguous FK control {key}.")
        local[joint] = _rotation(angles, key)
    for key in order:
        local.setdefault(key, _IDENTITY)
    translation = _vector(pose.get("translation", [0., 0., 0.]), "translation")
    positions, axes = _evaluate(order, bind, parents, local, translation)
    limbs, warnings = {}, []
    # A module may follow a base limb. Its target must use the solved
    # attachment frame regardless of the IK dictionary's insertion order.
    controls = pose.get("ik", {})
    chains = {key: _chain(fit, key) for key in controls}
    sequence = sorted(controls, key=lambda key: order.index(chains[key][0])) if fit.get("modules") else controls
    for limb in sequence:
        control, chain = controls[limb], chains[limb]
        if limbs and fit.get("modules"):
            positions, axes = _evaluate(order, bind, parents, local, translation)
        world, info = _limb_rotations(limb, chain, control, positions, axes, warnings)
        limbs[limb] = info
        for key in chain:
            parent = parents[key]
            basis = world[parent] if parent in world else axes.get(parent, _IDENTITY)
            local[key] = _blend_rotation(local[key], world[key] @ basis.T, info["blend"])
    if limbs:
        positions, axes = _evaluate(order, bind, parents, local, translation)
    for info in limbs.values():
        tip = positions[info["joints"][-1]]
        info["target_error"] = float(np.linalg.norm(tip - info["target"]))

    matrices = {}
    max_error = 0.
    for key in order:
        matrix = np.eye(4)
        matrix[:3, :3] = axes[key]
        matrix[3, :3] = positions[key] - bind[key] @ axes[key]
        if not np.isfinite(matrix).all():
            raise ValueError(f"Non-finite pose for {key}.")
        matrices[key] = matrix.reshape(-1).tolist()
        parent = parents[key]
        if parent:
            before = np.linalg.norm(bind[key]-bind[parent])
            after = np.linalg.norm(positions[key]-positions[parent])
            max_error = max(max_error, abs(float(after-before)))
    return {"matrices": matrices, "positions": {key: p.tolist() for key, p in positions.items()},
            "limbs": limbs, "max_length_error": max_error, "warnings": warnings}


def match_character_limb(fit: Mapping, pose: Mapping, limb: str, mode: str) -> dict:
    """Switch a limb to FK or IK, first matching the evaluated position and twist."""
    if mode not in ("ik", "fk"):
        raise ValueError("Choose ik or fk.")
    solved = solve_character_pose(fit, pose)
    chain = _chain(fit, limb)
    result = deepcopy(dict(pose))
    result["fk"] = {k: v for k, v in result.get("fk", {}).items() if fit["slots"].get(k, k) not in chain}
    result.setdefault("ik", {}).pop(limb, None)
    axes = {k: np.asarray(m).reshape(4, 4)[:3, :3] for k, m in solved["matrices"].items()}
    for key in chain:
        parent = axes.get(fit["parents"][key], _IDENTITY)
        q = _quaternion_from_column_matrix((axes[key] @ parent.T).T)
        result["fk"][key] = _euler_from_quaternion_xyz(q)
    if mode == "ik":
        points = [solved["positions"][k] for k in chain]
        tip = _quaternion_from_column_matrix(axes[chain[-1]].T)
        control = {"target": points[-1], "pole": points[1], "blend": 1.,
                   "rotation": _euler_from_quaternion_xyz(tip)}
        if len(chain) == 4:
            control["hock"] = points[2]
        result["ik"][limb] = control
    return result


def _bend_towards(points, start, end, direction, degrees):
    """Use a transverse axis even for crouched legs or arms hanging down."""
    segment = np.subtract(points[end], points[start])
    if np.linalg.norm(segment) <= 1e-9:
        raise ValueError(f"Cannot exercise zero-length segment {start} to {end}.")
    along = segment / np.linalg.norm(segment)
    axis = np.cross(along, _perpendicular(along, direction, _IDENTITY[1]))
    half = .5 * math.radians(degrees)
    return _euler_from_quaternion_xyz([*(math.sin(half)*axis), math.cos(half)])


def character_test_poses(fit: Mapping) -> dict:
    """Isolate each limb at two joints and bend the spine without moving the root."""
    family = fit["family"]
    poses = {}
    points = fit["positions"]
    sources = {m["name"]: m["copy_from"] for m in fit.get("modules", ())}
    for limb, chain in character_limbs(fit).items():
        side, part = sources.get(limb, limb).split("_")
        sign = 1 if side == "left" else -1
        if part == "arm":
            bend = {chain[1]: _bend_towards(points, chain[1], chain[2], _IDENTITY[2], 75)}
            lift = {chain[0]: [0, 0, sign*38]}
        else:
            bend_sign = -1 if part == "front" else 1
            bend = {chain[1]: _bend_towards(points, chain[1], chain[2], -bend_sign*_IDENTITY[2], 60)}
            if len(chain) == 4:
                bend[chain[2]] = [-bend_sign*38, 0, 0]
            lift = {chain[0]: [-36, 0, 0]}
        if limb in sources:
            # Extra limbs need not share the template's transverse axes.
            direction = _IDENTITY[1] * sign if part == "arm" else _IDENTITY[2]
            lift = {chain[0]: _bend_towards(points, chain[0], chain[-1], direction, 36)}
        poses[limb+"_bend"] = {"fk": bend}
        poses[limb+"_lift"] = {"fk": lift}
    spine = "Spine1" if family == "biped" else "spine_02"
    poses["spine_bend"] = {"fk": {fit["slots"][spine]: [22, 0, 0]}}
    return poses
