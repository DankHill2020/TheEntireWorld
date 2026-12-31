"""Measure cross-limb motion and protect the torso during independent limb poses."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class _Junctions:
    limbs: dict
    spine: tuple
    span: float
    torso: np.ndarray
    neighbors: dict
    strength: np.ndarray
    spine_index: np.ndarray


def _fade(t):
    t = np.clip(t, 0., 1.)
    return t * t * (3. - 2. * t)


def _distal_patch(points, chain, positions):
    """Sample the narrow interior of a limb between its elbow/knee and wrist/ankle."""
    start, end = (np.asarray(positions[key]) for key in chain[1:3])
    direction = end - start
    length2 = direction @ direction
    if not length2:
        return np.empty(0, dtype=np.intp), np.empty(0)
    offset = points - start
    along = np.einsum("ij,j->i", offset, direction) / length2
    radius = np.linalg.norm(offset - along[:, None] * direction, axis=1)
    indices = np.flatnonzero((along > .1) & (along < .9) & (radius < .35 * np.sqrt(length2)))
    return indices, radius[indices]


def junction_probes(fit, vertices):
    """Determine probe locations from anatomical axes without consulting skin weights.

    Partial rigs can still use the ordinary surface tests. A four-limb body
    supplies two hip anchors, two shoulder anchors and a trunk between them.
    """
    from ..authoring.character_limbs import character_limbs

    quad = fit["family"] == "quadruped"
    slots, positions = fit["slots"], fit["positions"]
    trunk = ("root", "spine_01", "spine_02", "spine_03") if quad else (
        "Hips", "Spine", "Spine1", "Spine2", "Spine3")
    if not {trunk[0], trunk[-1]} <= slots.keys():
        return None
    limbs = character_limbs(fit)
    points = np.asarray(vertices)
    hips, shoulders = (np.array([positions[limbs[side + "_" + part][0]] for side in ("left", "right")])
                       for part in (("hind", "front") if quad else ("leg", "arm")))
    lower, upper = hips.mean(0), shoulders.mean(0)
    axis = 2 if quad else 1
    span = float(upper[axis] - lower[axis])
    if span <= 0.:
        raise ValueError("Check the shoulder and hip landmarks before testing torso motion.")
    along = (points[:, axis] - lower[axis]) / span
    if quad:
        lengths = [np.linalg.norm(np.subtract(positions[c[0]], positions[c[1]])) for c in limbs.values()]
        if not min(lengths):
            raise ValueError("Provide distinct hip, shoulder and bend landmarks.")
        depth = (points[:, 1] - min(lower[1], upper[1])) / np.median(lengths)
        # Finish blending into the trunk before reaching the anatomical
        # core. Leave a free transition below the chest for upper-leg flexion.
        strength = _fade(np.minimum(along, 1 - along) / .16) * _fade((depth + .84) / .29)
        core = (along > .18) & (along < .82) & (depth > -.52)
    else:
        width = abs(shoulders[0, 0] - shoulders[1, 0]) * .5
        if not width:
            raise ValueError("Separate the fitted shoulders before measuring the chest.")
        radius = np.abs(points[:, 0] - upper[0]) / width
        strength = _fade((along + .04) / .29) * _fade((1.14 - along) / .24) * _fade((1.25 - radius) / .50)
        core = (along > .25) & (along < .82) & (radius < .60)
    body = np.ones(len(points), dtype=bool)
    for module in fit.get("modules", ()):
        body[module["vertices"]] = False
    core &= body
    strength[~body] = 0.
    spine = tuple(slots[k] for k in trunk if k in slots)
    centers = np.asarray([positions[name][axis] for name in spine])
    if np.any(np.diff(centers) <= 0):
        raise ValueError("Spine landmarks must progress from pelvis to chest.")
    fraction = np.interp(points[:, axis], centers, np.arange(len(spine)))
    # Neighboring calf or forearm probes can overlap. Keep every sampled
    # vertex, assigning it by distance to the nearest eligible bind segment.
    # A true tie stays in both probes. Ownership must not depend on weights
    # or posing, or moving an unrelated limb could hide bad paint.
    closest = np.full(len(points), np.inf)
    patches = {}
    for name, chain in limbs.items():
        indices, radius = _distal_patch(points, chain, positions)
        if fit.get("modules"):
            owned = next((m["vertices"] for m in fit["modules"] if name == m["name"]), None)
            keep = body[indices] if owned is None else np.isin(indices, owned)
            indices, radius = indices[keep], radius[keep]
        patches[name] = indices, radius
        closest[indices] = np.minimum(closest[indices], radius)
    distal = {name: indices[radius == closest[indices]] for name, (indices, radius) in patches.items()}
    neighbors = {name: np.unique(np.concatenate([v for k, v in distal.items() if k != name])) for name in limbs}
    return _Junctions(limbs, spine, span, np.flatnonzero(core), neighbors, strength, fraction)


def check_junction_motion(probes, bind_points, posed_points, matrices, report):
    """Check measured output in bind-space metres during isolated limb movement.

    Spine motion and multi-limb poses intentionally move other body regions.
    Infer the active chain from the actual transforms, regardless of pose names.
    """
    if probes is None:
        return
    identity = np.eye(4).ravel()

    def moving(joint):
        delta = matrices.get(joint)
        return delta is not None and np.max(np.abs(np.ravel(delta) - identity)) > 1.e-7

    if any(moving(key) for key in probes.spine):
        return
    active = [key for key, chain in probes.limbs.items() if any(moving(j) for j in chain)]
    if len(active) != 1:
        return
    name = active[0]
    # A small amount of movement at the root of a limb is expected. A
    # neighboring forearm/lower leg must stay substantially more isolated.
    metrics = dict(limb=name)
    for region, indices, tolerance in (("torso", probes.torso, .030),
                                       ("adjacent", probes.neighbors[name], .015)):
        if not len(indices):
            continue
        displacement = np.linalg.norm(posed_points[indices] - bind_points[indices], axis=1)
        limit = probes.span * tolerance
        excess = np.maximum(displacement / limit - 1., 0.)
        bad = indices[excess > 0.]
        metrics[region] = dict(samples=len(indices), peak_m=float(displacement.max()),
                               mean_m=float(displacement.mean()), limit_m=limit, violations=len(bad))
        if len(bad):
            report["issues"].append(region + "_motion")
            report["affected_vertices"] = sorted(set(report["affected_vertices"]).union(bad.tolist()))
            report["loss"] += float(np.square(excess).sum())
            report["ok"] = False
    report["junctions"] = metrics
