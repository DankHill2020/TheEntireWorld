"""Recover local surface shape at bends using sparse bind-space offsets."""
from __future__ import annotations

import numpy as np

from .blend_shape import BlendShapeFrame, BlendShapeTarget, blend_shape_target_to_dict, evaluate_blend_shape
from .character_binding import _Surface, _evaluate, _length, _matrix_table, _pack, evaluate_skin
from .character_junctions import check_junction_motion, junction_probes


def _rotations(fit, matrices):
    # Measure relative rotations. Root motion and parent motion should not
    # turn on a corrective for a stationary elbow or stifle.
    world = {key: np.asarray(m).reshape(4, 4)[:3, :3] for key, m in matrices.items()}
    identity = np.eye(3)
    channels = {}
    for key, parent in fit["parents"].items():
        delta = world[key] @ world.get(parent, identity).T - identity
        if np.max(np.abs(delta)) > 1.e-7:
            channels.update({f"{key}.{i}": float(x) for i, x in enumerate(delta.flat)})
    return channels


def corrective_weights(fit, matrices, drivers):
    """Evaluate the same pose-space channels for preview, live posing and export."""
    if not drivers:
        return {}
    from ..authoring.pose_space_deformer_service import evaluate_pose_space_correctives

    return evaluate_pose_space_correctives(drivers, _rotations(fit, matrices))


def corrected_positions(fit, vertices, document, matrices):
    weights = corrective_weights(fit, matrices, document.get("pose_space_deformers", []))
    targets = [row for row in document.get("blend_shapes", []) if weights.get(row["target_id"])]
    points = evaluate_blend_shape(vertices, targets, weights=weights) if targets else vertices
    return np.asarray(points), weights


def deform_character(fit, vertices, document, matrices):
    points, weights = corrected_positions(fit, vertices, document, matrices)
    return evaluate_skin(points, document["deformers"][0]["weights"], matrices), weights


def _driver(name, center, others):
    if not center:
        return None
    # Do not activate on rest or on a second, distinct measured example.
    distance = min(sum((other.get(k, 0.) - v)**2 for k, v in center.items())**.5 for other in others)
    if distance < 1.e-6:
        return None
    return dict(name=name, corrective_id=name, target_id=name, center=center,
                radius=.98*distance, kernel="wendland")


def _edge_strain(surface, points):
    a, b = surface.edges.T
    return float(np.square(_length(points[a] - points[b]) / surface.lengths - 1.).sum())


def _restore_thin_faces(current, triangles, minimum, movable):
    """Use the area gradient to unfold compressed faces, keeping pinned vertices still."""
    a, b, c = current[triangles].transpose(1, 0, 2)
    normals = np.cross(b - a, c - a)
    area = _length(normals)
    small = (area < minimum) & (area > 1.e-16)
    if not small.any():
        return
    faces = triangles[small]
    normal = normals[small] / area[small, None]
    opposite_edges = np.stack((b[small] - c[small], c[small] - a[small], a[small] - b[small]), axis=1)
    gradient = np.cross(opposite_edges, normal[:, None]) * movable[faces, None]
    magnitude = np.einsum("ijk,ijk->i", gradient, gradient)
    multiplier = .6 * (minimum[small] - area[small]) / np.maximum(magnitude, 1.e-16)
    count = np.bincount(faces.ravel(), minlength=len(current))
    np.add.at(current, faces, gradient * multiplier[:, None, None] / count[faces, None])


def _offsets(surface, posed, packed, table, frozen):
    """Relax stretched and compressed edges, then invert the blended rotation per vertex."""
    count = len(posed)
    a, b = surface.edges.T
    degree = np.bincount(surface.edges.ravel(), minlength=count)

    def accumulate(endpoint, values):
        return np.bincount(endpoint, weights=values, minlength=count)

    # Local caps protect thin areas, fingers and material borders.
    radii = .32*(accumulate(a, surface.lengths) + accumulate(b, surface.lengths)) / degree
    radii = np.minimum(radii, .012*np.ptp(surface.points, axis=0).max())
    ratios = _length(posed[a] - posed[b]) / surface.lengths
    affected = np.zeros(count, dtype=bool)
    affected[surface.edges[np.abs(ratios-1.) > .08]] = True
    indices, values = packed
    rotation = np.zeros((count, 3, 3))
    for ids, blend in zip(indices.T, values.T):
        rotation += table[ids, :3, :3] * blend[:, None, None]
    movable = affected & ~frozen & (np.linalg.det(rotation) > .1)
    if not movable.any():
        return {}
    current = posed.copy()
    region = movable[surface.triangles].any(axis=1)
    faces, minimum = surface.triangles[region], .4 * surface.areas[region]
    for _ in range(6):
        edges = current[a] - current[b]
        ratio = surface.lengths / np.maximum(_length(edges), surface.lengths * 1.e-6)
        votes = edges * (.45 * (ratio - 1.))[:, None]
        shift = np.column_stack([accumulate(a, v) - accumulate(b, v) for v in votes.T])
        current[movable] += (shift / degree[:, None])[movable]
        _restore_thin_faces(current, faces, minimum, movable)
    ids = np.flatnonzero(movable)
    offsets = np.linalg.solve(rotation[ids].transpose(0, 2, 1), (current - posed)[ids, :, None])[:, :, 0]
    size = _length(offsets)
    offsets *= np.minimum(1., radii[ids] / np.maximum(size, 1.e-16))[:, None]
    return {int(i): tuple(delta) for i, delta, length in zip(ids, offsets, size) if length > 1.e-6}


def _better(prior, trial):
    if not trial["moved_vertices"] or trial["loss"] > prior["loss"] + 1.e-12:
        return False
    return (trial["strain"] < prior["strain"] * .999
            and set(trial["issues"]) <= set(prior["issues"])
            and all(trial[k] <= prior[k] for k in ("collapsed_edges", "collapsed_triangles", "stretched_edges"))
            and set(trial["affected_vertices"]) <= set(prior["affected_vertices"]))


def fit_correctives(fit, vertices, faces, weights, poses, locked_joints=()):
    """Keep only corrections that improve measured strain without introducing new faults."""
    from .character_motion import inspect_transition

    surface = _Surface.from_mesh(vertices, faces)
    names = {joint: i for i, joint in enumerate(fit["positions"])}
    packed = _pack(weights, names, len(vertices))
    locks = set(locked_joints)
    frozen = np.asarray([any(w and k in locks for k, w in row.items()) for row in weights])
    probes = junction_probes(fit, surface.points)
    channels = {name: _rotations(fit, matrices) for name, matrices in poses.items()}
    targets, drivers, trials = [], [], []

    def measure(points, matrices):
        report = surface.measure(points)
        check_junction_motion(probes, surface.points, points, matrices, report)
        report["strain"] = _edge_strain(surface, points)
        return report

    # Add one example at a time. A new example cannot shrink the original
    # support or activate at a previous sample. Fit only the residual deformation.
    previous = [{}]
    for name, matrices in poses.items():
        key = "Correct_" + name
        driver = _driver(key, channels[name], previous)
        previous.append(channels[name])
        if driver is None:
            continue
        table = _matrix_table(names, matrices)
        active = dict(blend_shapes=targets, pose_space_deformers=drivers)
        base, _ = corrected_positions(fit, surface.points, active, matrices)
        initial = _evaluate(base, packed, table)
        prior = measure(initial, matrices)
        pinned = frozen
        if "junctions" in prior:
            # When just one limb moves, relax its deformed tissue while
            # anchoring stationary vertices on the entire connected surface.
            pinned = frozen | (_length(initial - surface.points) < probes.span * 1.e-7)
        offsets = _offsets(surface, initial, packed, table, pinned)
        if not offsets:
            continue
        for amount in (1., .5, .25):
            deltas = {i: tuple(x*amount for x in delta) for i, delta in offsets.items()}
            target = blend_shape_target_to_dict(BlendShapeTarget(key, key, (BlendShapeFrame(1., deltas),)))
            points = evaluate_blend_shape(base, [target], weights=corrective_weights(fit, matrices, [driver]))
            trial = measure(_evaluate(np.asarray(points), packed, table), matrices)
            accepted = _better(prior, trial)
            intermediate = []
            if accepted and matrices.keys() == names.keys():
                draft = dict(blend_shapes=targets + [target], pose_space_deformers=drivers + [driver])
                motion = inspect_transition(fit, surface, packed, draft, matrices)
                intermediate = motion["failed_frames"]
                accepted = motion["ok"]
            trials.append(dict(method="pose_space_corrective", pose=name, accepted=accepted, scale=amount,
                               failed_frames=intermediate,
                               vertices=len(offsets), prior_count=prior["distortion_count"],
                               proposed_count=trial["distortion_count"],
                               prior_strain=prior["strain"], proposed_strain=trial["strain"]))
            if accepted:
                targets.append(target)
                drivers.append(driver)
                break
    return targets, drivers, trials
