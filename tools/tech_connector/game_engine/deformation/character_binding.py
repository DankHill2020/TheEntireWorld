"""Fit continuous character skins and keep only improvements measured against every pose.

The skeleton and mesh share one bind frame. Pose transforms are final affine
deltas acting on row vectors. Distortion limits follow inspect_skin_poses.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite
from numbers import Real
import re

import numpy as np

from .character_junctions import check_junction_motion, junction_probes
from .skinning_tool_service import SkinInfluence, auto_skin_cluster, normalize_skin_weights


# Body surfaces should not be seeded by eyelid tips, control pivots, twist
# helpers or reverse-foot joints. Artists can still paint those explicitly.
_DRIVERS = {
    "biped": re.compile(r"Hips|Spine\d*|Neck\d*|Head|(?:Left|Right)(?:Shoulder|Arm|ForeArm|Hand|UpLeg|Leg|Foot|ToeBase)"),
    "quadruped": re.compile(r"root|spine_\d+|neck_\d+|head|tail_(?:tip_)?\d+|[LR]_(?:"
                             r"front_(?:shoulder|elbow|carpus|paw)|hind_(?:hip|stifle|hock|paw))"),
}


def _points(values):
    xyz = np.asarray(values, dtype=np.float64)
    if xyz.ndim != 2 or xyz.shape[1] != 3 or not len(xyz) or not np.isfinite(xyz).all():
        raise ValueError("Supply a nonempty array of finite three-dimensional positions.")
    return xyz


def _matrix_table(names, matrices):
    if not isinstance(matrices, Mapping) or not matrices or not names.keys() >= matrices.keys():
        raise ValueError("A pose needs at least one transform and only known joint IDs.")
    table = np.tile(np.eye(4), (len(names), 1, 1))
    for key, values in matrices.items():
        m = np.asarray(values, dtype=np.float64)
        if m.shape != (16,) or not np.isfinite(m).all() or not np.array_equal(m[3::4], [0, 0, 0, 1]):
            raise ValueError(f"Use a finite 16-value affine row-vector matrix for {key}.")
        table[names[key]] = m.reshape(4, 4)
    return table


def _pack(rows, names, count):
    if len(rows) != count:
        raise ValueError("Supply one skin weight row per vertex.")
    indices = np.zeros((count, 4), dtype=np.intp)
    values = np.zeros((count, 4))
    for i, row in enumerate(rows):
        if not isinstance(row, Mapping) or not 1 <= len(row) <= 4 or not names.keys() >= row.keys():
            raise ValueError(f"Vertex {i} needs one to four known influences.")
        for k, (key, w) in enumerate(sorted(row.items())):
            if isinstance(w, bool) or not isinstance(w, Real) or not isfinite(w) or w < 0:
                raise ValueError(f"Invalid weight on vertex {i}.")
            indices[i, k] = names[key]
            values[i, k] = w
    if np.any(np.abs(values.sum(1) - 1) > 1e-6):
        raise ValueError("Normalize the input weights before testing poses.")
    return indices, values


def _evaluate(points, packed, table):
    indices, weights = packed
    result = np.zeros_like(points)
    # Do not construct a vertex-by-joint tensor for dense facial templates.
    for ids, blend in zip(indices.T, weights.T):
        if not blend.any():
            continue
        transform = table[ids, :, :3]
        posed = np.einsum("ni,nij->nj", points, transform[:, :3]) + transform[:, 3]
        result += posed * blend[:, None]
    if not np.isfinite(result).all():
        raise ValueError("Skinning produced nonfinite coordinates.")
    return result


def evaluate_skin(vertices, weights, matrices):
    """Return the deformed positions as a double-precision array. Missing deltas are identity."""
    points = _points(vertices)
    names = dict.fromkeys(key for row in weights for key in row)
    names.update(dict.fromkeys(matrices))
    ids = {name: i for i, name in enumerate(names)}
    return _evaluate(points, _pack(weights, ids, len(points)), _matrix_table(ids, matrices))


def _length(vec):
    return np.sqrt(np.einsum("ij,ij->i", vec, vec))


def _areas(xyz, triangles):
    a, b, c = triangles.T
    return _length(np.cross(xyz[b] - xyz[a], xyz[c] - xyz[a]))


@dataclass
class _Surface:
    points: np.ndarray
    triangles: np.ndarray
    edges: np.ndarray
    lengths: np.ndarray
    areas: np.ndarray

    @classmethod
    def from_mesh(cls, vertices, faces):
        points = _points(vertices)
        f = np.asarray(faces)
        if (f.ndim != 2 or f.shape[1] != 3 or not len(f) or f.dtype.kind not in "iu"
                or f.min() < 0 or f.max() >= len(points)):
            raise ValueError("Supply indexed triangles on the bind mesh.")
        f = f.astype(np.intp, copy=False)
        if not np.bincount(f.ravel(), minlength=len(points)).all():
            raise ValueError("Remove isolated vertices before skinning.")
        a, b = f.ravel(), np.roll(f, 1, axis=1).ravel()
        codes = np.unique(np.minimum(a, b) * len(points) + np.maximum(a, b))
        edges = np.column_stack(np.divmod(codes, len(points)))
        lengths = _length(points[edges[:, 1]] - points[edges[:, 0]])
        areas = _areas(points, f)
        if (not lengths.all() or not areas.all() or not np.isfinite(lengths).all()
                or not np.isfinite(areas).all()):
            raise ValueError("Repair degenerate bind triangles and zero-length edges first.")
        return cls(points, f, edges, lengths, areas)

    def measure(self, posed):
        if posed.shape != self.points.shape:
            raise ValueError("Compare poses with the same bind vertex order and count.")
        displacement = _length(posed - self.points)
        edge = _length(posed[self.edges[:, 1]] - posed[self.edges[:, 0]]) / self.lengths
        area = _areas(posed, self.triangles) / self.areas
        if not np.isfinite(edge).all() or not np.isfinite(area).all() or not np.isfinite(displacement).all():
            raise ValueError("Pose measurements must be finite.")
        stretch, collapse, flat = edge > 2., edge < .15, area < .15
        # The excess over the native thresholds distinguishes two unsuccessful
        # fits without rewarding changes to already healthy regions.
        edge_error = np.maximum.reduce([edge / 2 - 1, 1 - edge / .15, np.zeros_like(edge)])
        area_error = np.maximum(1 - area / .15, 0)
        loss = float(np.square(edge_error).sum() + np.square(area_error).sum())
        affected = np.unique(np.concatenate((self.edges[stretch | collapse].ravel(),
                                              self.triangles[flat].ravel())))
        count = int(stretch.sum() + collapse.sum() + flat.sum())
        moved = int((displacement > self.lengths.max()*1.e-7).sum())
        issues = []
        if not moved:
            issues.append("no_movement")
        if count:
            issues.append("distorted")
        return dict(ok=not issues, issues=issues, affected_vertices=affected.tolist(),
                    moved_vertices=moved, max_displacement=float(displacement.max()),
                    max_stretch=float(edge.max()), min_edge_ratio=float(edge.min()), min_area_ratio=float(area.min()),
                    stretched_edges=int(stretch.sum()), collapsed_edges=int(collapse.sum()),
                    collapsed_triangles=int(flat.sum()), distortion_count=count, loss=loss)


def inspect_deformation(vertices, faces, posed_points):
    """Compare one LBS or corrective pose with the undeformed mesh."""
    return _Surface.from_mesh(vertices, faces).measure(_points(posed_points))


def _test(surface, names, tables, weights, support, probes=None):
    packed = _pack(weights, names, len(surface.points))
    locality = _leakage(weights, support)
    issues = list(locality["issues"])
    affected, poses = set(locality["affected_vertices"]), {}
    for label, table in tables.items():
        posed = _evaluate(surface.points, packed, table)
        report = surface.measure(posed)
        if probes is not None:
            matrices = {k: table[i] for k, i in names.items()}
            check_junction_motion(probes, surface.points, posed, matrices, report)
        affected.update(report.pop("affected_vertices"))
        issues.extend(f"{issue}:{label}" for issue in report.pop("issues"))
        poses[label] = report
    return dict(ok=not issues, issues=issues, poses=poses, affected_vertices=sorted(affected), locality=locality,
                distortion_count=sum(p["distortion_count"] for p in poses.values()),
                loss=locality["loss"] + sum(p["loss"] for p in poses.values()))


def _body_influences(fit, locked):
    family = fit.get("family")
    if family not in _DRIVERS:
        raise ValueError("Choose a biped or quadruped template.")
    positions, parents, slots = fit["positions"], fit["parents"], fit["slots"]
    drivers = {key for slot, key in slots.items() if _DRIVERS[family].fullmatch(slot)}
    drivers.update(key for module in fit.get("modules", ()) for key in module["chain"])
    if not drivers or drivers - positions.keys():
        raise ValueError("Resolve the character's mapped body joints before skinning.")
    influences = []
    for key in sorted(drivers):
        # Follow the full path to detect cycles while skipping helper joints.
        parent, link, visited = "", key, set()
        while link:
            if link in visited or link not in parents:
                raise ValueError(f"Invalid parent chain for {key}.")
            visited.add(link)
            link = parents[link]
            if not parent and link in drivers:
                parent = link
        influences.append(SkinInfluence(key, tuple(positions[key]), key in locked, {"parent_id": parent}))
    return influences


def _locality(fit, points, influences):
    """Compute sparse-joint support by distances to fitted bones and sidedness."""
    slots, parents = fit["slots"], fit["parents"]
    groups = {item.name: i for i, item in enumerate(influences)}
    ids = {}
    for key in fit["positions"]:
        parent = key
        seen = set()
        while parent and parent not in groups:
            if parent in seen or parent not in parents:
                raise ValueError("Invalid joint hierarchy.")
            seen.add(parent)
            parent = parents[parent]
        ids[key] = groups.get(parent, len(groups))
    # Partial rigs such as one arm have no independent regions for comparison.
    if not ({"LeftArm", "LeftUpLeg"} <= slots.keys() or {"L_front_shoulder", "L_hind_hip"} <= slots.keys()):
        return ids, None, set()
    costs = np.empty((len(points), len(groups) + 1))
    costs[:, -1] = 1.
    for joint in influences:
        costs[:, groups[joint.name]] = _length(points - joint.position)
    for joint in influences:
        parent = groups.get(joint.metadata["parent_id"])
        if parent is None:
            continue
        base = np.array(influences[parent].position)
        direction = joint.position - base
        length2 = direction @ direction
        if not length2:
            continue
        projection = np.einsum("ij,j->i", points - base, direction) / length2
        delta = points - base - projection.clip(0., .8)[:, None] * direction
        costs[:, parent] = np.minimum(costs[:, parent], _length(delta))
    # Measure distance from the nearest segment so a thick region can still
    # support muscle attachments below the skin.
    height = np.ptp(points[:, 1])
    if not height:
        return ids, None, set()
    if fit.get("modules"):
        # An authored region may cross the body's midline. Restrict it to
        # its chain and attachment joint before calculating support.
        from ..authoring.character_modules import module_influences

        body = np.ones(len(points), dtype=bool)
        for module in fit["modules"]:
            region = module["vertices"]
            body[region] = False
            inactive = groups.keys() - module_influences(fit, module)
            costs[np.ix_(region, [groups[k] for k in inactive])] = np.inf
        extra = [groups[k] for m in fit["modules"] for k in m["chain"]]
        costs[np.ix_(body, extra)] = np.inf
    distance = costs[:, :-1]
    near = distance.min(axis=1)
    distance -= near[:, None]
    distance /= .105 * height
    # Opposite-side limb segments are spatially near each other in a standing
    # pose even when they must not co-drive the lower parts of the legs.
    extra_drivers = {k for m in fit.get("modules", ()) for k in m["chain"]}
    for source, opposite in (("LeftUpLeg", "RightUpLeg"), ("L_hind_hip", "R_hind_hip"),
                             ("L_front_shoulder", "R_front_shoulder")):
        if source not in slots or opposite not in slots:
            continue
        left, right = (np.asarray(fit["positions"][slots[k]]) for k in (source, opposite))
        center = (left[0] + right[0]) / 2
        for name, position in ((source, left), (opposite, right)):
            other = (points[:, 0] - center) * np.sign(center-position[0])
            depth = (position[1] - points[:, 1]) / height
            width = abs(center - position[0]) * np.clip(1 - depth / .1, 0., 1.)
            if fit["family"] == "quadruped":
                width = abs(center - position[0])
            penalty = np.minimum(other / (width + .006 * height), depth / .08)
            penalty = np.maximum(penalty, -depth / .085)
            root = slots[name]
            for i, joint in enumerate(influences):
                parent = joint.name
                while parent and parent != root:
                    parent = parents[parent]
                if parent == root and joint.name not in extra_drivers:
                    distance[:, i] = np.maximum(distance[:, i], penalty)
    trunk = set()
    # The abdominal wall may be closer to the upper legs than to the spine.
    # Keep its existing torso anchors available when cutting remote influences.
    if fit["family"] == "quadruped":
        front, hind = (fit["positions"][slots[k]] for k in ("L_front_shoulder", "L_hind_hip"))
        core = ((points[:, 2] > hind[2]) & (points[:, 2] < front[2]) &
                (points[:, 1] > min(hind[1], front[1]) - .12 * height))
        for role, key in slots.items():
            if role.startswith("spine_") and key in groups:
                distance[core, groups[key]] *= .50
                trunk.add(key)
    return ids, costs, trunk


def _leakage(rows, support):
    ids, costs, _ = support
    offending, worst, loss = [], 0., 0.
    if costs is not None:
        for i, row in enumerate(rows):
            far = sum(v for key, v in row.items() if costs[i, ids[key]] >= 1.)
            if far > .001:
                offending.append(i)
                loss += far * far
                worst = max(worst, far)
    return dict(ok=not offending, issues=["remote_influences"] if offending else [],
                affected_vertices=offending, count=len(offending), max_leakage=worst, loss=loss)


def inspect_skin_locality(fit, vertices, weights):
    """Measure unsupported weights independently of edge stretch and test pose angles."""
    points = _points(vertices)
    names = {joint: i for i, joint in enumerate(fit["positions"])}
    _pack(weights, names, len(points))
    return _leakage(weights, _locality(fit, points, _body_influences(fit, set())))


def _trim_envelopes(rows, support):
    ids, costs, trunk = support
    if costs is None:
        return rows
    # Fade towards the support boundary. A hard cut causes discontinuities
    # where the inner thighs or adjacent paws almost touch.
    result = []
    for i, row in enumerate(rows):
        votes = {key: v * max(0., min(1., 2 * (1. - costs[i, ids[key]]))) for key, v in row.items()}
        anchors = [key for key in row if key in trunk and costs[i, ids[key]] < 1.]
        if anchors:
            votes[max(anchors, key=row.get)] += max(0., 1. - sum(votes.values()))
        result.append(_combine(row, votes, set()))
    return result


def _bind(surface, influences, support, regions=None):
    result = auto_skin_cluster(mesh_id="character", vertices=surface.points.tolist(),
                               faces=surface.triangles.tolist(), influences=influences,
                               smooth_iterations=2, max_influences=4, region_influences=regions)
    rows = [dict(sorted(v.weights.items())) for v in result.cluster.vertex_weights]
    return _trim_envelopes(rows, support)


def _neighbors(surface):
    adjacent = [[] for _ in surface.points]
    for (a, b), length in zip(surface.edges.tolist(), surface.lengths.tolist()):
        adjacent[a].append((b, length))
        adjacent[b].append((a, length))
    return adjacent


def _combine(original, votes, locked):
    fixed = {k: w for k, w in original.items() if k in locked}
    residual = 1 - sum(fixed.values())
    if len(fixed) == 4 or residual <= 0:
        return original
    free = {k: v for k, v in votes.items() if k not in locked}
    free = normalize_skin_weights(free, max_influences=4 - len(fixed))
    if not free:
        return original
    fixed.update((k, v * residual) for k, v in free.items())
    return dict(sorted(fixed.items()))


def _anchor_torso(rows, probes, support, locked):
    """Blend the torso into adjacent spine anchors, tapering at each limb root."""
    ids, costs, _ = support
    result = list(rows)
    for i in np.flatnonzero(probes.strength > .001):
        t = probes.spine_index[i]
        # Adjacent anchors preserve gradients and leave palette space at junctions.
        lo = min(int(t), len(probes.spine) - 2)
        anchors = {probes.spine[lo]: 1. - (t - lo), probes.spine[lo + 1]: t - lo}
        allowed = {k: v for k, v in anchors.items() if k not in locked and costs[i, ids[k]] < 1.}
        total = sum(allowed.values())
        if total:
            alpha = float(probes.strength[i])
            votes = {key: (1. - alpha) * v for key, v in rows[i].items()}
            for key, amount in allowed.items():
                votes[key] = votes.get(key, 0.) + alpha * amount / total
            result[i] = _combine(rows[i], votes, locked)
    return result


def _leaking_patch(rows, adjacent, selected, probes, tables, names, reports):
    """Follow only the affected limb paint through connected torso vertices."""
    for label, report in reports.items():
        if not report.get("junctions", {}).get("torso", {}).get("violations"):
            continue
        moving = {joint for joint, i in names.items() if not np.allclose(tables[label][i], np.eye(4))}
        pending = [i for i in selected if probes.strength[i] > .001 and moving.intersection(rows[i])]
        for i in pending:
            for j, _ in adjacent[i]:
                if j not in selected and probes.strength[j] > .001 and moving.intersection(rows[j]):
                    pending.append(j)
                    selected.add(j)


def _outliers(rows, adjacent, affected):
    from .spatial_skin_smoothing_service import detect_weight_outlier_indices

    # Restrict the existing detector's all-joint comparison to the damaged patch.
    candidates = sorted(affected)
    support = {j for i in affected for j, _ in adjacent[i]} - affected
    indices = candidates + sorted(support)
    ids = {i: k for k, i in enumerate(indices)}
    local = [[ids[j] for j, _ in adjacent[i]] for i in candidates] + [[]] * len(support)
    return [indices[i] for i in detect_weight_outlier_indices([rows[i] for i in indices], local)]


def _smooth(rows, adjacent, indices, locked, support, *, hammer=False, patch_only=False):
    proposed = list(rows)
    selected = set(indices) if patch_only else None
    for i in indices:
        votes = {}
        for j, distance in adjacent[i]:
            if selected is not None and j not in selected:
                continue
            factor = 1. if hammer else 1. / distance
            for key, amount in rows[j].items():
                votes[key] = votes.get(key, 0.) + amount * factor
        if not hammer:
            # Retain some of the current gradient and avoid alternate-step oscillation.
            total = sum(votes.values()) * (2. if patch_only else 1.)
            for key, amount in rows[i].items():
                votes[key] = votes.get(key, 0.) + amount * total * .5
        if support is None:
            # On a measured bend, only relax weights already in this palette.
            votes = {k: v for k, v in votes.items() if k in rows[i]}
        else:
            ids, costs, _ = support
            if costs is not None:
                votes = {k: v for k, v in votes.items() if costs[i, ids[k]] < 1.}
        proposed[i] = _combine(rows[i], votes, locked)
    return proposed


def _improves(previous, trial):
    if trial["ok"]:
        return True
    if (trial["locality"]["count"] > previous["locality"]["count"]
            or trial["locality"]["loss"] > previous["locality"]["loss"] + 1.e-12):
        return False
    if not set(trial["issues"]) <= set(previous["issues"]):
        return False
    for key, updated in trial["poses"].items():
        prior = previous["poses"][key]
        if (updated["distortion_count"] > prior["distortion_count"]
                or updated["loss"] > prior["loss"] + 1.e-12):
            return False
    return (len(trial["issues"]) < len(previous["issues"])
            or trial["distortion_count"] < previous["distortion_count"]
            or trial["loss"] < previous["loss"] * .995)


def _retune_patch(fit, surface, rows, matrices, affected, locked, *, trajectory=None):
    """Repair short-lived folds by varying two existing influences on the affected patch.

    Each trial preserves the original weight sum. Evaluate every face incident
    on the edited vertex at all playback samples, including the peak.
    """
    from ..authoring.character_limbs import iter_pose_samples

    # Gather the affected one-ring once. A local palette adjustment cannot
    # change any other triangle. Keep the original vertex order for readback.
    selected = np.isin(surface.triangles, affected).any(axis=1)
    ids, patch = np.unique(surface.triangles[selected], return_inverse=True)
    patch = patch.reshape(-1, 3)
    bind = surface.points[ids]
    names = {k: i for i, k in enumerate(fit["positions"])}
    packed = _pack([rows[i] for i in ids], names, len(ids))
    tables = trajectory
    if tables is None:
        tables = [_matrix_table(names, sample) for sample in iter_pose_samples(fit, matrices)]
        tables.append(_matrix_table(names, matrices))
    frames = np.stack([_evaluate(bind, packed, table) for table in tables])
    transforms = np.asarray(tables)
    proposal = list(rows)
    areas = surface.areas[selected]
    edges = np.linalg.norm(bind[patch] - np.roll(bind[patch], 1, axis=1), axis=2)
    lookup = {}
    for face, indices in enumerate(patch):
        for i in indices:
            lookup.setdefault(i, []).append(face)

    # Prefer the smallest equally effective change. Margins inside the hard
    # thresholds absorb export precision and prevent chasing boundary cases.
    steps = np.geomspace(.001, .125, num=15 if trajectory is not None else 8)
    steps = np.r_[0., np.column_stack((steps, -steps)).ravel()]

    def order(index):
        # Match the order of operations on mirrored and renumbered patches.
        anchor = fit["positions"][max(rows[index], key=rows[index].get)]
        return tuple(np.abs(surface.points[index] - anchor))

    for original in sorted(affected, key=order if trajectory is not None else None):
        i = np.searchsorted(ids, original)
        row = rows[original]
        free = sorted((k for k in row if k not in locked), key=row.get, reverse=True)
        if len(free) < 2:
            continue
        a, b = free[:2]
        if trajectory is not None:
            # A stationary pair cannot alter a fold even with ample free weight.
            b = next((k for k in free[1:] if not np.array_equal(
                transforms[:, names[k]], transforms[:, names[a]])), b)
        delta = transforms[:, names[a], :, :3] - transforms[:, names[b], :, :3]
        gradient = np.einsum("i,nij->nj", np.r_[bind[i], 1.], delta)
        if not gradient.any():
            continue
        local = lookup[i]
        triangles = patch[local]
        changes = steps.clip(-row[a], row[b])
        shifts = changes[:, None, None] * gradient[None, :, :]
        samples = frames[None, :, triangles, :] + shifts[:, :, None, None, :] * (triangles == i)[None, None, :, :, None]
        x, y, z = samples.transpose(3, 0, 1, 2, 4)
        area = np.linalg.norm(np.cross(y - x, z - x), axis=-1) / areas[local]
        ratio = np.linalg.norm(samples - np.roll(samples, 1, axis=3), axis=-1) / edges[local]
        strain = np.maximum(0., ratio / 1.96 - 1.) + np.maximum(0., 1. - ratio / .18)
        penalty = np.square(np.maximum(0., 1. - area / .23)).sum(axis=(1, 2))
        penalty += np.square(strain).sum(axis=(1, 2, 3))
        if trajectory is not None:
            if penalty[0] == 0:
                continue
            # Prefer removing actual faults to improving a soft margin.
            penalty += (area < .15).sum(axis=(1, 2))
            penalty += ((ratio > 2.) | (ratio < .15)).sum(axis=(1, 2, 3))
        best = int(np.argmin(penalty))
        if best:
            step = float(changes[best])
            frames[:, i] += shifts[best]
            new = dict(row)
            new[a] += step
            new[b] -= step
            proposal[original] = {k: v for k, v in new.items() if v}
    return proposal


def _bend_ranges(fit, tables, names):
    """Extend isolated rigid bends in their measured direction, independent of pose names."""
    from ..authoring.rig_evaluation_service import _column_matrix_from_quaternion

    # Probe a right angle of shoulder/hip travel and a deeper elbow/knee
    # bend. These are skin quality probes, not controls or animation limits.
    if fit["family"] != "biped" or set(fit.get("parents", ())) != names.keys():
        return
    ranges = {fit["slots"][side + role]: angle for side in ("Left", "Right")
              for role, angle in (("Arm", 90), ("UpLeg", 90), ("ForeArm", 120), ("Leg", 120))
              if side + role in fit["slots"]}
    for label, table in tables.items():
        moved = np.max(np.abs(table - np.eye(4)), axis=(1, 2)) > 1.e-7
        if not moved.any() or any(moved[names[parent]] and not moved[names[joint]]
                                  for joint, parent in fit["parents"].items() if parent):
            continue
        roots = [joint for joint, index in names.items() if moved[index] and
                 (not fit["parents"][joint] or not moved[names[fit["parents"][joint]]])]
        if len(roots) != 1 or roots[0] not in ranges:
            continue
        root = roots[0]
        transform = table[names[root]]
        pivot = np.asarray(fit["positions"][root])
        rotation = transform[:3, :3]
        if (not np.allclose(table[moved], transform, atol=1.e-7, rtol=0.)
                or not np.allclose(rotation @ rotation.T, np.eye(3), atol=1.e-7, rtol=0.)
                or np.linalg.det(rotation) < 0.
                or not np.allclose(pivot @ rotation + transform[3, :3], pivot, atol=1.e-7, rtol=0.)):
            continue
        radians = np.deg2rad(ranges[root])
        if np.trace(rotation) <= 1 + 2 * np.cos(radians):
            continue
        axis = np.array([rotation[1, 2] - rotation[2, 1], rotation[2, 0] - rotation[0, 2],
                         rotation[0, 1] - rotation[1, 0]])
        length = np.linalg.norm(axis)
        if length < 1.e-6:
            continue
        turn = _column_matrix_from_quaternion([*(axis * np.sin(radians / 2) / length),
                                               np.cos(radians / 2)]).T
        extreme = table.copy()
        extreme[moved, :3, :3] = turn
        extreme[moved, 3, :3] = pivot - pivot @ turn
        yield label, ranges[root], moved, {k: extreme[i].ravel() for k, i in names.items()}


def _condition_bends(fit, surface, names, rows, tables, locked):
    """Test the transition zone at a wider range before generating corrective shapes."""
    from .character_motion import _samples

    candidate = rows
    neighbors = None
    measured = {}
    # A rigid patch entirely on either side of the bend preserves all edge
    # lengths and areas. Reuse this palette for disjoint limbs.
    indices, weights = _pack(rows, names, len(rows))
    for label, angle, moving, matrices in _bend_ranges(fit, tables, names):
        active = moving[indices]
        mobile = (active & (weights > 0.)).any(axis=1)
        fixed = (~active & (weights > 0.)).any(axis=1)
        seam = mobile[surface.triangles].any(axis=1) & fixed[surface.triangles].any(axis=1)
        if not seam.any():
            continue
        vertices, triangles = np.unique(surface.triangles[seam], return_inverse=True)
        patch = _Surface.from_mesh(surface.points[vertices], triangles.reshape(-1, 3))
        tests = [m for m, _ in _samples(fit, matrices)]
        tests.append(_matrix_table(names, matrices))
        nominal = {k: tables[label][i].ravel() for k, i in names.items()}
        boundary = len(tests)
        tests.extend(m for m, _ in _samples(fit, nominal))
        tests.append(tables[label])

        def faults(values):
            packed = _pack([values[i] for i in vertices], names, len(vertices))
            reports = [patch.measure(_evaluate(patch.points, packed, t)) for t in tests]
            selected = sorted({i for d in reports for i in d["affected_vertices"]})
            nominal_ok = all(not d["distortion_count"] for d in reports[boundary:])
            return sum(d["distortion_count"] for d in reports), vertices[selected].tolist(), nominal_ok

        count, ids, _ = faults(candidate)
        if not count:
            continue
        measured[label] = dict(degrees=angle, before=count, after=count)
        draft = candidate
        for iteration in range(4):
            if iteration == 1:
                # One vertex at a time can get stuck between two folded
                # triangles. Relax the shared gradient, retaining each
                # vertex's own palette, then retry from this draft.
                if neighbors is None:
                    neighbors = _neighbors(surface)
                ring = set(ids) | {j for i in ids for j, _ in neighbors[i]}
                for _ in range(2):
                    draft = _smooth(draft, neighbors, ring, locked, support=None)
                count, ids, _ = faults(draft)
            trial = (_retune_patch(fit, surface, draft, matrices, ids, locked, trajectory=tests)
                     if count else draft)
            improved, affected, nominal_ok = faults(trial)
            if improved >= count and count:
                if iteration == 0:
                    continue
                break
            draft, count, ids = trial, improved, affected
            if nominal_ok and count < measured[label]["after"]:
                candidate = trial
                measured[label]["after"] = count
            if not count:
                break
    return candidate, measured


def _check_transitions(fit, surface, names, rows, poses, measured, *, recheck=None):
    from .character_motion import inspect_transition

    if recheck:
        # Only faces incident to an edited vertex can change on a second pass.
        incident = np.isin(surface.triangles, recheck).any(axis=1)
        original, faces = np.unique(surface.triangles[incident], return_inverse=True)
        surface = _Surface.from_mesh(surface.points[original], faces.reshape(-1, 3))
        rows = [rows[i] for i in original]
    packed = _pack(rows, names, len(rows))
    failed = {}
    for label, matrices in poses.items():
        if matrices.keys() != names.keys():
            continue  # A partial delta set cannot define parent-space interpolation.
        motion = inspect_transition(fit, surface, packed, {}, matrices)
        if not motion["ok"]:
            if recheck:
                motion["affected_vertices"] = original[motion["affected_vertices"]].tolist()
            failed[label] = motion
    if not failed:
        return measured, failed
    result = dict(measured, ok=False, poses=dict(measured["poses"]), issues=list(measured["issues"]))
    affected = set(measured["affected_vertices"])
    for label, motion in failed.items():
        result["poses"][label] = dict(measured["poses"][label], ok=False, transition=motion)
        result["issues"].append("distorted_between_poses:" + label)
        affected.update(motion["affected_vertices"])
    result["affected_vertices"] = sorted(affected)
    result["transition_distortions"] = sum(test["distortion_count"] for test in failed.values())
    return result, failed


def bind_character(fit, vertices, faces, poses, *, weights=None, locked_joints=(), repair=True):
    """Bind or inspect an existing four-influence skin. Never mutate source rows.

    A proposal must improve measured damage without adding failures in another
    test. An unresolved result is a review draft, never an approved binding.
    """
    surface = _Surface.from_mesh(vertices, faces)
    names = {joint: i for i, joint in enumerate(fit["positions"])}
    locked = set(locked_joints)
    if locked - names.keys():
        raise ValueError("Choose known template joints to lock.")
    if not isinstance(poses, Mapping) or not poses or any(not isinstance(k, str) or not k for k in poses):
        raise ValueError("Supply at least one named test pose.")
    tables = {label: _matrix_table(names, m) for label, m in poses.items()}
    influences = _body_influences(fit, locked)
    support = _locality(fit, surface.points, influences)
    probes = junction_probes(fit, surface.points)

    def generated_weights():
        regions = None
        if fit.get("modules"):
            from ..authoring.character_modules import influence_regions
            regions = influence_regions(fit, influences, len(surface.points))
        rows = _bind(surface, influences, support, regions)
        if fit.get("digits", {}).get("hands"):
            from ..authoring.character_digits import refine_digit_weights
            rows = refine_digit_weights(fit, surface.points, surface.triangles, rows, locked)
        return [dict(sorted(row.items())) for row in rows]

    supplied = weights is not None
    if supplied:
        _pack(weights, names, len(surface.points))
        rows = [{key: float(w) for key, w in sorted(row.items())} for row in weights]
    else:
        rows = generated_weights()
    before = after = _test(surface, names, tables, rows, support, probes)
    repairs, warnings = [], []

    def consider(method, proposal, *, relax=False):
        nonlocal rows, after
        if proposal == rows:
            return
        trial = _test(surface, names, tables, proposal, support, probes)
        # Replacing an envelope can stretch its seam. Allow intermediate
        # drafts to regress, but only commit a measured improvement.
        best = None
        for step in range(12 if relax else 1):
            if step:
                # A four-slot palette can keep dropping the same influence
                # on one edge. Alternate local smoothing with a shared vote
                # across only the still-damaged edges.
                updated = _smooth(proposal, adjacent, trial["affected_vertices"], locked, support,
                                  patch_only=step % 2 == 0)
                if updated == proposal:
                    break
                proposal = updated
                trial = _test(surface, names, tables, proposal, support, probes)
            if _improves(after if best is None else best[1], trial):
                best = proposal, trial
            if not trial["distortion_count"]:
                break
        accepted = best is not None
        if accepted:
            proposal, trial = best
        changed = sum(row != old for row, old in zip(proposal, rows))
        repairs.append(dict(method=method, accepted=accepted, vertices=changed,
                            prior_count=after["distortion_count"], proposed_count=trial["distortion_count"],
                            prior_remote=after["locality"]["count"], proposed_remote=trial["locality"]["count"],
                            prior_loss=after["loss"], proposed_loss=trial["loss"]))
        if accepted:
            rows, after = proposal, trial

    if repair and not after["ok"]:
        adjacent = _neighbors(surface)
        if not supplied and probes is not None and any(key.startswith("torso_motion:") for key in after["issues"]):
            consider("isolate_torso", _anchor_torso(rows, probes, support, locked), relax=True)
        spikes = _outliers(rows, adjacent, set(after["affected_vertices"]))
        if spikes:
            consider("remove_weight_spikes", _smooth(rows, adjacent, spikes, locked, support, hammer=True))
        if supplied and not after["ok"]:
            generated = generated_weights()
            selected = set(after["affected_vertices"])
            if probes is not None and any(key.startswith("torso_motion:") for key in after["issues"]):
                generated = _anchor_torso(generated, probes, support, locked)
                _leaking_patch(rows, adjacent, selected, probes, tables, names, after["poses"])
            # No stretch appears if an entire limb was never painted.
            for label, metrics in after["poses"].items():
                if not metrics["moved_vertices"]:
                    active = {j for j, k in names.items() if not np.allclose(tables[label][k], np.eye(4))}
                    selected.update(i for i, row in enumerate(generated) if active.intersection(row))
            proposal = list(rows)
            for i in selected:
                proposal[i] = _combine(rows[i], generated[i], locked)
            consider("restore_bone_envelope", proposal, relax=True)
        if after["distortion_count"]:
            proposal = _smooth(rows, adjacent, after["affected_vertices"], locked, support)
            consider("relax_affected_weights", proposal, relax=True)

    if after["ok"] and any(m.keys() == names.keys() for m in poses.values()):
        after, failed = _check_transitions(fit, surface, names, rows, poses, after)
        if failed and not repairs:
            before = after
        if failed and repair:
            proposal = rows
            for label, trial in failed.items():
                proposal = _retune_patch(fit, surface, proposal, poses[label], trial["affected_vertices"], locked)
            if proposal != rows:
                endpoint = _test(surface, names, tables, proposal, support, probes)
                # Include unresolved faults even if no row in their region could be edited.
                affected = sorted({i for motion in failed.values() for i in motion["affected_vertices"]})
                verified, _ = _check_transitions(fit, surface, names, proposal, poses, endpoint, recheck=affected)
                repairs.append(dict(method="repair_between_poses", accepted=verified["ok"],
                                    vertices=sum(a != b for a, b in zip(proposal, rows)),
                                    prior_count=after["transition_distortions"],
                                    proposed_count=verified.get("transition_distortions", 0)
                                    + verified["distortion_count"]))
                if verified["ok"]:
                    rows, after = proposal, verified
    if after["ok"] and repair and not supplied and fit["family"] == "biped" and probes is not None:
        complete = {k: table for k, table in tables.items() if poses[k].keys() == names.keys()}
        proposal, stress = _condition_bends(fit, surface, names, rows, complete, locked)
        if stress:
            changed = [i for i, (a, b) in enumerate(zip(rows, proposal)) if a != b]
            accepted = False
            if changed:
                endpoint = _test(surface, names, tables, proposal, support, probes)
                verified, _ = _check_transitions(fit, surface, names, proposal, poses, endpoint, recheck=changed)
                accepted = verified["ok"]
                if accepted:
                    rows, after = proposal, verified
            repairs.append(dict(method="condition_limb_bends", accepted=accepted, vertices=len(changed),
                                prior_count=sum(s["before"] for s in stress.values()),
                                proposed_count=sum(s["after"] for s in stress.values()), probes=stress))
    if not after["ok"]:
        warnings.append("Inspect the failed poses and fitted landmarks before publishing this skin.")
        if locked:
            warnings.append("Locked weights were preserved.")
    return dict(ok=after["ok"], weights=rows, before=before, after=after,
                repairs=repairs, warnings=warnings)
