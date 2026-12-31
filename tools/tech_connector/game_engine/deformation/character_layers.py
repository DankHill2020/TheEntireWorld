"""Bind a stack of registered garment surfaces without changing the body or source files."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .character_motion import inspect_transition
from .character_binding import _Surface, _evaluate, _length, _matrix_table, _pack
from .blend_shape import BlendShapeFrame, BlendShapeTarget, blend_shape_target_to_dict
from .character_correctives import (
    _driver, _restore_thin_faces, _rotations, corrected_positions, deform_character,
)


def _dot(a, b):
    return np.einsum("ij,ij->i", a, b)


def _nearest_on_faces(points, triangles):
    """Return squared distance and barycentric weights, including edge and vertex cases."""
    a, b, c = triangles.transpose(1, 0, 2)
    u, v, q = b-a, c-a, points-a
    uu, vv, uv = _dot(u, u), _dot(v, v), _dot(u, v)
    uq, vq = _dot(u, q), _dot(v, q)
    determinant = uu*vv - uv*uv
    valid = determinant > np.finfo(float).eps*uu*vv
    denominator = np.where(valid, determinant, 1.)
    s = (uq*vv-vq*uv) / denominator
    t = (vq*uu-uq*uv) / denominator
    bary = np.column_stack((1-s-t, s, t))
    residual = q - s[:, None]*u - t[:, None]*v
    best = _dot(residual, residual)
    outer = np.flatnonzero(~valid | (bary.min(axis=1) < 0))
    best[outer] = np.inf
    for i, j in ((0, 1), (1, 2), (2, 0)):
        start = triangles[outer, i]
        edge, offset = triangles[outer, j]-start, points[outer]-start
        ratio = np.clip(_dot(offset, edge) / _dot(edge, edge), 0., 1.)
        delta = offset - ratio[:, None]*edge
        dist = _dot(delta, delta)
        closer = dist < best[outer]
        ids = outer[closer]
        best[ids] = dist[closer]
        bary[ids] = 0.
        bary[ids, i], bary[ids, j] = 1-ratio[closer], ratio[closer]
    return best, bary


def _bounds_tree(surface):
    """Partition face centroids. Bounds cover entire triangles, including thin protrusions."""
    tri = surface.points[surface.triangles]
    centers = tri.mean(axis=1)
    low, high = tri.min(axis=1), tri.max(axis=1)
    depth = max(0, (len(tri)-1).bit_length()-4)
    leaves = 2**depth
    count = ((len(tri) + leaves - 1)//leaves)*leaves
    ids = np.arange(count)*len(tri)//count
    for level in range(depth):
        ids = ids.reshape(2**level, -1)
        xyz = centers[ids]
        axis = np.ptp(xyz, axis=1).argmax(axis=1)
        values = xyz[np.arange(len(ids)), :, axis]
        ids = np.take_along_axis(ids, np.argsort(values, axis=1, kind="stable"), axis=1)
    ids = ids.reshape(leaves, -1)
    bounds = [(low[ids].min(axis=1), high[ids].max(axis=1))]
    while len(bounds[-1][0]) > 1:
        lo, hi = bounds[-1]
        bounds.append((lo.reshape(-1, 2, 3).min(axis=1), hi.reshape(-1, 2, 3).max(axis=1)))
    return ids, bounds[-2::-1]


def _query(surface, leaves, bounds, points):
    # Find a feasible upper bound first, then visit every cell that can improve it.
    def distances(ids, nodes, low, high):
        p = points[ids]
        delta = np.maximum(np.maximum(low[nodes]-p, p-high[nodes]), 0.)
        return _dot(delta, delta)

    def candidates(ids, nodes):
        faces = leaves[nodes]
        owner = np.repeat(ids, faces.shape[1])
        which = faces.ravel()
        distances, bary = _nearest_on_faces(points[owner], surface.points[surface.triangles[which]])
        return owner, which, distances, bary

    ids = np.arange(len(points))
    nodes = np.zeros_like(ids)
    for low, high in bounds:
        nodes *= 2
        nodes += distances(ids, nodes+1, low, high) < distances(ids, nodes, low, high)
    limit = candidates(ids, nodes)[2].reshape(len(points), -1).min(axis=1)
    nodes.fill(0)
    for low, high in bounds:
        ids = np.repeat(ids, 2)
        nodes = (nodes[:, None]*2 + [0, 1]).ravel()
        mask = distances(ids, nodes, low, high) <= limit[ids]*(1.+1.e-12) + 1.e-20
        ids, nodes = ids[mask], nodes[mask]
    owner, faces, distance, weights = candidates(ids, nodes)
    order = np.lexsort((faces, distance, owner))
    take = order[np.r_[True, np.diff(owner[order]) != 0]]
    return surface.triangles[faces[take]], weights[take], np.sqrt(distance[take])


@dataclass
class _Attachment:
    indices: np.ndarray
    weights: np.ndarray
    distance: np.ndarray

    def sample(self, values):
        return np.einsum("ni,nij->nj", self.weights, values[self.indices])

    def normal(self, values):
        a, b, c = values[self.indices].transpose(1, 0, 2)
        cross = np.cross(b-a, c-a)
        return cross / np.maximum(_length(cross)[:, None], 1.e-16)


def _project(surface, points, tree):
    blocks = [_query(surface, *tree, points[i:i+256]) for i in range(0, len(points), 256)]
    return _Attachment(*(np.concatenate(items, axis=0) for items in zip(*blocks)))


def _transfer(attachment, weights):
    """Accumulate all three source palettes before pruning to the strongest four."""
    rows = []
    for triangle, bary in zip(attachment.indices, attachment.weights):
        votes = {}
        for i, mix in zip(triangle, bary):
            for key, value in weights[i].items():
                votes[key] = votes.get(key, 0.) + float(mix) * value
        selected = sorted(votes, key=lambda k: (-votes[k], k))[:4]
        total = sum(votes[key] for key in selected)
        rows.append({key: votes[key] / total for key in selected if votes[key] > 0.})
    return rows


def _weighted_rotation(packed, table):
    indices, weights = packed
    rotation = np.zeros((len(indices), 3, 3))
    for ids, blend in zip(indices.T, weights.T):
        rotation += table[ids, :3, :3] * blend[:, None, None]
    return rotation


def _relax(surface, posed, rotation, contacts, steps):
    """Reconcile adjacent frames without shrinking fine seams or smoothing across layers."""
    a, b = surface.edges.T
    n = len(posed)
    rest = surface.points[b]-surface.points[a]
    predicted = np.einsum("ni,nij->nj", rest, .5*(rotation[a]+rotation[b]))
    predicted *= (surface.lengths/np.maximum(_length(predicted), 1.e-12))[:, None]
    priority = 1. / np.square(surface.lengths)

    def gather(index, values):
        return np.bincount(index, weights=values, minlength=n)

    degree = gather(a, priority) + gather(b, priority)
    # A weak positional tether prevents drift but allows the shortest edges
    # to recover their relative offsets even at tightly rolled cuffs.
    tether = .08*np.minimum(degree, np.median(degree))
    points = posed.copy()
    for _ in range(steps):
        diff = points[b]-points[a]-predicted
        delta = np.column_stack([gather(a, priority*x)-gather(b, priority*x) for x in diff.T])
        points += .72*(delta + (posed-points)*tether[:, None])/(degree+tether)[:, None]
        for anchors, normal, minimum in contacts:
            gap = _dot(normal, points-anchors)
            points += .65*np.maximum(0., minimum-gap)[:, None]*normal
    return points


def _measure(surface, points, contacts, tolerance):
    report = surface.measure(points)
    lost = np.maximum.reduce([minimum-_dot(normal, points-anchors)
                              for anchors, normal, minimum in contacts])
    report["lost_clearance"] = int((lost > tolerance).sum())
    report["max_clearance_loss"] = float(np.maximum(0., lost.max()))
    report["loss"] += float(np.square(np.maximum(lost/tolerance-1., 0.)).sum())
    # A sleeve can stay still while the opposite ankle bends. Its motion
    # relative to the support surface is inspected independently.
    report.pop("affected_vertices")
    report.pop("issues")
    report["ok"] = not report["distortion_count"] and not report["lost_clearance"]
    return report


def _respect_limits(surface, points, contacts, steps, tolerance):
    a, b = surface.edges.T
    movable = np.ones(len(points), dtype=bool)
    for step in range(steps):
        diff = points[b]-points[a]
        sizes = _length(diff)
        desired = np.clip(sizes, .38*surface.lengths, 1.65*surface.lengths)
        active = np.flatnonzero(sizes != desired)
        if len(active):
            i, j = a[active], b[active]
            change = diff[active]*(1. - desired[active]/np.maximum(sizes[active], 1.e-14))[:, None]
            delta = np.zeros_like(points)
            np.add.at(delta, i, change)
            np.add.at(delta, j, -change)
            degree = np.bincount(np.r_[i, j], minlength=len(points))
            points += .68*delta/(degree+.6)[:, None]
        if step % 8 == 0:
            _restore_thin_faces(points, surface.triangles, .28*surface.areas, movable)
        for anchors, normal, minimum in contacts:
            loss = minimum-_dot(normal, points-anchors)
            points += .6*np.maximum(loss, 0.)[:, None]*normal
        if step % 12 == 0 and _measure(surface, points, contacts, tolerance)["ok"]:
            break
    return points


def _contact(surface, posed, attachment, points, clearance, *, inner):
    """Track signed clearance at the same surface sites in bind and pose."""
    normal = attachment.normal(surface.points)
    gap = _dot(normal, points-attachment.sample(surface.points))
    # Preserve existing overlap at seams and allow the source designer's ease.
    # Avoid applying an infinite half-space past the edge of a shorter garment.
    active = np.ones(len(points), dtype=bool)
    if inner:
        active &= (attachment.distance < 12*clearance) & (gap >= 0.)
        active &= gap >= .6*attachment.distance
    minimum = np.where(active, np.minimum(gap, clearance), -np.inf)
    return attachment.sample(posed), attachment.normal(posed), minimum


def posed_layers(fit, layers, document, matrices):
    """Evaluate each saved layer with the same joint solution used for the body."""
    records = document["deformers"][1:]
    if len(records) != len(layers):
        raise ValueError("Restore the character's original clothing layers.")
    return [deform_character(fit, layer["vertices"], dict(record, deformers=[record]), matrices)[0]
            for layer, record in zip(layers, records)]


def _make_shape(label, offset):
    selected = np.flatnonzero(_length(offset) > 1.e-8)
    delta = {int(i): tuple(offset[i]) for i in selected}
    return blend_shape_target_to_dict(BlendShapeTarget(label, label, (BlendShapeFrame(1., delta),)))


def _fold_candidates(surface, posed, packed, table, contacts, tolerance):
    rotation = _weighted_rotation(packed, table)
    invertible = np.linalg.det(rotation) > .05
    for steps in (8, 48, 160, 320):
        trial = _relax(surface, posed, rotation, contacts, steps)
        _respect_limits(surface, trial, contacts, steps*10, tolerance)
        if not _measure(surface, trial, contacts, tolerance)["ok"]:
            continue
        offset = np.zeros_like(posed)
        offset[invertible] = np.linalg.solve(rotation[invertible].transpose(0, 2, 1),
                                             (trial-posed)[invertible, :, None])[:, :, 0]
        yield offset


def _evaluate_layer(surface, packed, table, fit, record, matrices):
    base, _ = corrected_positions(fit, surface.points, record, matrices)
    return _evaluate(base, packed, table)


def _unfold_motion(surface, fit, packed, record, matrices, offset, frames):
    """Unfold a pinched seam where it pinches and map the change back into the same shape."""
    from ..authoring.character_limbs import iter_pose_samples
    from .character_correctives import corrective_weights

    keys = {joint: i for i, joint in enumerate(fit["positions"])}
    label = record["blend_shapes"][-1]["target_id"]
    for frame, sample in enumerate(iter_pose_samples(fit, matrices), start=1):
        if frame not in frames:
            continue
        gain = corrective_weights(fit, sample, record["pose_space_deformers"])[label]
        if gain < .1:
            continue
        table = _matrix_table(keys, sample)
        posed = _evaluate_layer(surface, packed, table, fit, record, sample)
        rotation = _weighted_rotation(packed, table)
        movable = np.linalg.det(rotation) > .05
        trial = posed.copy()
        for _ in range(5):
            _restore_thin_faces(trial, surface.triangles, .35*surface.areas, movable)
        active = movable & np.any(trial != posed, axis=1)
        if active.any():
            offset[active] += np.linalg.solve(rotation[active].transpose(0, 2, 1),
                                              (trial-posed)[active, :, None])[:, :, 0] / gain
            record["blend_shapes"][-1] = _make_shape(label, offset)


def _fit_layer(fit, surface, record, poses, contacts, tolerance, repair, anchors):
    keys = {joint: i for i, joint in enumerate(fit["positions"])}
    packed = _pack(record["weights"], keys, len(surface.points))
    trials, previous = [], [{}]
    before, after = {}, {}
    def measure(matrices, name, points):
        report = _measure(surface, points, contacts[name], tolerance)
        # A stationary surface on a moving limb can pass the shape and
        # signed clearance checks. Compare with independently posed anchors.
        travel = contacts[name][0][0] - anchors
        moving = _length(travel) > 8*tolerance
        if moving.any():
            expected = travel[moving]
            actual = points[moving] - surface.points[moving]
            progress = float(_dot(actual, expected).sum() / _dot(expected, expected).sum())
            report["follow_fraction"] = progress
            if progress < .4:
                report["ok"] = False
        if report["ok"]:
            motion = inspect_transition(fit, surface, packed, record, matrices)
            report["transition"] = motion
            report["ok"] = motion["ok"]
        return report

    for name, matrices in poses.items() if repair else ():
        table = _matrix_table(keys, matrices)
        goal = _rotations(fit, matrices)
        label = record["name"] + "_" + name
        driver = _driver(label, goal, previous)
        previous.append(goal)
        posed = _evaluate_layer(surface, packed, table, fit, record, matrices)
        report = before[name] = measure(matrices, name, posed)
        if not report["ok"] and repair and driver:
            accepted = False
            adjusted = set()
            for offset in _fold_candidates(surface, posed, packed, table, contacts[name], tolerance):
                # Start restoring clearance as soon as the bend starts.
                driver["kernel"] = "linear"
                record["pose_space_deformers"].append(driver)
                record["blend_shapes"].append(_make_shape(label, offset))
                result = _evaluate_layer(surface, packed, table, fit, record, matrices)
                trial = measure(matrices, name, result)
                frames = trial.get("transition", {}).get("failed_frames", ())
                if frames:
                    adjusted.update(frames)
                    _unfold_motion(surface, fit, packed, record, matrices, offset, frames)
                    result = _evaluate_layer(surface, packed, table, fit, record, matrices)
                    trial = measure(matrices, name, result)
                if trial["ok"]:
                    report, accepted = trial, True
                    break
                record["pose_space_deformers"].pop()
                record["blend_shapes"].pop()
            trials.append(dict(method="garment_corrective", layer=record["name"], pose=name,
                               accepted=accepted, transition_frames=sorted(adjusted),
                               prior_count=before[name]["distortion_count"],
                               proposed_count=report["distortion_count"],
                               prior_clearance=before[name]["lost_clearance"],
                               proposed_clearance=report["lost_clearance"]))
    # Re-evaluate the full stack of drivers rather than trusting any one proposed pose.
    output = {}
    for name, matrices in poses.items():
        result = _evaluate_layer(surface, packed, _matrix_table(keys, matrices), fit, record, matrices)
        after[name] = measure(matrices, name, result)
        output[name] = result
    issues = [key for key, result in after.items() if not result["ok"]]
    return dict(name=record["name"], before=before or after, after=after, issues=issues, ok=not issues), trials, output


def check_layers(fit, body, layers, document, solved, *, bind=False, repair=True):
    """Bind from the body only. Inspect each layer against the body and all layers below it."""
    base = _Surface.from_mesh(body["vertices"], body["faces"])
    names = {k: i for i, k in enumerate(fit["positions"])}
    skin = document["deformers"][0]["weights"]
    packed = _pack(skin, names, len(base.points))
    poses = {k: v["matrices"] for k, v in solved.items()}
    body_poses = {k: _evaluate_layer(base, packed, _matrix_table(names, m), fit, document, m)
                  for k, m in poses.items()}
    surfaces = [(base, _bounds_tree(base), body_poses)]
    height = np.ptp(base.points[:, 1])
    clearance = float(.001*height)
    checks, trials = [], []
    for index, mesh in enumerate(layers, start=1):
        surface = _Surface.from_mesh(mesh["vertices"], mesh["faces"])
        contacts = {k: [] for k in poses}
        for depth, (inner, tree, results) in enumerate(surfaces):
            attach = _project(inner, surface.points, tree)
            if not depth:
                anchors = attach.sample(inner.points)
                if attach.distance.max() > height*.16:
                    raise ValueError("Check clothing alignment, scale and distance from the body.")
                if bind:
                    weights = _transfer(attach, skin)
                    record = dict(name=f"Layer_{index}_{mesh['name']}", type="skin",
                                  layer_asset_id=mesh["asset_id"], source_hash=mesh["source_hash"],
                                  geometry_hash=mesh["geometry_hash"], vertex_count=len(surface.points),
                                  weights=weights, blend_shapes=[], pose_space_deformers=[])
                    document["deformers"].append(record)
                    document["deformer_evaluation_order"].append(record["name"])
                else:
                    record = document["deformers"][index]
            for key, points in results.items():
                contacts[key].append(_contact(inner, points, attach, surface.points, clearance, inner=bool(depth)))
        report, changes, output = _fit_layer(fit, surface, record, poses, contacts, clearance, repair and bind, anchors)
        trials.extend(changes)
        checks.append(report)
        if index < len(layers):
            surfaces.append((surface, _bounds_tree(surface), output))
    return checks, trials
