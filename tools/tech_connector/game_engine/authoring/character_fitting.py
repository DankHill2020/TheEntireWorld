"""Fit the studio or portable template to an upright, +Z-facing mesh.

Slice connected surface contours instead of classifying vertices by proximity to
a box-scaled skeleton. Units throughout are the caller's world metres. Mesh
welding is confined to measurement and never changes the skin's vertex order.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .figure_template import _fit_chains, fitted_template_joints
from .joint_placement import _section_query, _validated_points
from .tc_rig_template_service import (
    DEFAULT_TC_BIPED_TEMPLATE, character_template_joints, default_character_template,
)


@dataclass
class _Contour:
    center: np.ndarray
    extent: np.ndarray
    area: float


def _contours(points, edges, axis):
    """Group plane segments by shared edge intersections and measure each outline."""
    parent = list(range(len(points)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for first, second in edges.tolist():
        parent[root(first)] = root(second)
    groups = {}
    for i in range(len(points)):
        groups.setdefault(root(i), []).append(i)
    result = []
    for ids in groups.values():
        if len(ids) < 3:
            continue
        region = points[ids]
        lo, hi = region.min(axis=0), region.max(axis=0)
        extent = hi - lo
        area = extent[(axis+1) % 3] * extent[(axis+2) % 3]
        if area > 0:
            result.append(_Contour((hi + lo) * .5, extent, float(area)))
    return sorted(result, key=lambda item: item.area, reverse=True)


class _Surface:
    def __init__(self, vertices, faces):
        xyz = np.asarray(vertices, dtype=float)
        if xyz.ndim != 2 or xyz.shape[1] != 3 or len(xyz) < 4 or not np.isfinite(xyz).all():
            raise ValueError("Use finite, three-dimensional mesh positions.")
        indices = np.asarray(faces)
        if indices.ndim == 1 and not indices.size % 3:
            indices = indices.reshape(-1, 3)
        if (indices.ndim != 2 or indices.shape[1] != 3 or indices.dtype.kind not in "iu"
                or len(indices) < 4 or indices.min() < 0 or indices.max() >= len(xyz)):
            raise ValueError("Supply triangles with valid zero-based vertex indices.")
        # OBJ / glTF split points on UV seams and normal discontinuities.
        unique, weld = np.unique(xyz, axis=0, return_inverse=True)
        self.indices = weld.reshape(-1)[indices]
        self.vertices = unique
        triangles = unique[self.indices]
        self.lower = triangles.min(axis=(0, 1))
        self.upper = triangles.max(axis=(0, 1))
        extent = self.upper-self.lower
        self.height = float(extent[1])
        self.tol = np.linalg.norm(extent) * 1.e-8
        normal = np.cross(triangles[:, 1]-triangles[:, 0], triangles[:, 2]-triangles[:, 0])
        if np.any(extent <= self.tol) or np.any(np.linalg.norm(normal, axis=1) <= self.tol**2):
            raise ValueError("Remove degenerate faces before fitting.")
        edges = np.sort(self.indices[:, ((0, 1), (1, 2), (2, 0))].reshape(-1, 2), axis=1)
        keys = edges[:, 0] * len(unique) + edges[:, 1]
        counts = np.unique(keys, return_counts=True)[1]
        self.boundaries = int(np.count_nonzero(counts == 1))
        self.nonmanifold = int(np.count_nonzero(counts > 2))
        self.ray = _section_query(triangles, self.tol)
        self.cache = {}

    def cuts(self, axis):
        """Intersect triangles with parallel planes, sampled away from exact extrema."""
        if axis in self.cache:
            return self.cache[axis]
        depth = self.vertices[:, axis][self.indices]
        lo, hi = depth.min(axis=1), depth.max(axis=1)
        span = self.upper[axis] - self.lower[axis]
        slices = []
        for t in range(80):
            plane = self.lower[axis] + span*(t+.487)/80
            rows = self.indices[(lo <= plane) & (hi > plane)]
            if not len(rows):
                slices.append([])
                continue
            endpoints = rows[:, ((0, 1), (1, 2), (2, 0))]
            side = self.vertices[rows, axis] > plane
            crossing = endpoints[side != np.roll(side, -1, axis=1)]
            pairs, ids = np.unique(np.sort(crossing, axis=1), axis=0, return_inverse=True)
            a, b = self.vertices[pairs[:, 0]], self.vertices[pairs[:, 1]]
            fraction = (plane-a[:, axis]) / (b[:, axis]-a[:, axis])
            points = a + (b-a)*fraction[:, None]
            slices.append(_contours(points, ids.reshape(-1, 2), axis))
        self.cache[axis] = slices
        return slices

    def clearance(self, point):
        distances = []
        for axis in range(3):
            intervals = self.ray(point, axis)
            for a, b in intervals:
                if a+self.tol < point[axis] < b-self.tol:
                    distances.append(float(min(point[axis]-a, b-point[axis])))
                    break
        return {"verified_axes": len(distances),
                "minimum_axis_clearance": min(distances, default=0.)}


def _legs(surface, quad):
    """Trace separated limbs from ground towards their merge with the trunk."""
    n = 4 if quad else 2
    tracks = [[] for _ in range(n)]
    for i, contours in enumerate(surface.cuts(1)[:64]):
        if tracks[0]:
            # Continue the existing tracks where a tail, skirt or hanging hand
            # joins the same slice. Avoid swapping a foot for a larger region.
            group = []
            for track in tracks:
                last = track[-1]
                if contours:
                    nearest = min(contours, key=lambda c: np.linalg.norm(last.center-c.center))
                    if not any(nearest is other for other in group):
                        group.append(nearest)
            group.sort(key=lambda c: c.area, reverse=True)
        else:
            group = contours[:n]
        if len(group) < n:
            continue
        if group[-1].area < group[0].area*.10:
            continue
        # Positive Z is forward. Sort first by front/hind and then by side.
        group.sort(key=lambda s: s.center[2], reverse=True)
        sorted_legs = []
        for j in range(0, n, 2):
            left, right = sorted(group[j:j+2], key=lambda s: s.center[0], reverse=True)
            if left.center[0]-right.center[0] < .25*(left.extent[0]+right.extent[0]):
                break
            sorted_legs.extend((left, right))
        if len(sorted_legs) != n:
            continue
        if quad and min(s.center[2] for s in sorted_legs[:2]) <= max(s.center[2] for s in sorted_legs[2:]):
            continue
        if tracks[0]:
            if any(np.linalg.norm(t[-1].center-p.center) > .13 * surface.height
                   for t, p in zip(tracks, sorted_legs)):
                if len(tracks[0]) >= 5:
                    break
                tracks = [[] for _ in range(n)]
        if i > 32 and not tracks[0]:
            break
        for track, contour in zip(tracks, sorted_legs):
            track.append(contour)
    if len(tracks[0]) < 5:
        raise ValueError(f"Cannot distinguish {n} separate legs. Check anatomy, orientation and ground contact.")
    # A lifted paw can start considerably higher than its opposite. Extend
    # each established track down independently to recover its own sole.
    first = int(80*(tracks[0][0].center[1] - surface.lower[1])/surface.height)
    below = [[] for _ in tracks]
    active = list(range(n))
    for row in reversed(surface.cuts(1)[:first]):
        if not active or not row:
            break
        # Reserve the nearest region for each continuing track, never
        # assigning one cross section to two feet as the others leave view.
        candidates = []
        for i in active:
            last = below[i][-1] if below[i] else tracks[i][0]
            for j, contour in enumerate(row):
                distance = np.linalg.norm(contour.center-last.center)
                if distance < .08*surface.height:
                    candidates.append((distance, i, j))
        active, used = [], set()
        for _, i, j in sorted(candidates):
            if i not in active and j not in used:
                below[i].append(row[j])
                active.append(i)
                used.add(j)
    for track, extra in zip(tracks, below):
        track[:0] = reversed(extra)
    return tracks


def _guided_legs(surface, quad, hints, reason):
    """Follow interior landmarks through a joined silhouette, e.g. under a skirt."""
    if quad:
        chains = [(s+"_"+limb+"_"+end, s+"_"+limb+"_paw")
                  for limb, end in (("front", "shoulder"), ("hind", "hip")) for s in ("L", "R")]
    else:
        chains = [(s+"UpLeg", s+"Foot") for s in ("Left", "Right")]
    missing = [key for chain in chains for key in chain if key not in hints]
    if missing:
        raise ValueError(f"{reason} To guide the legs, supply interior landmarks for "
                         + ", ".join(missing) + ".") from reason

    def bounds(point, axis, key):
        for a, b in surface.ray(point, axis):
            if a + surface.tol < point[axis] < b - surface.tol:
                return a, b
        raise ValueError(f"Landmark {key} must be inside a measurable foot section.")

    tracks = []
    for upper, foot in chains:
        start, end = hints[foot], hints[upper]
        if end[1] <= start[1] + surface.tol or surface.clearance(end)["verified_axes"] < 2:
            raise ValueError(f"Landmark {upper} must be inside the mesh above {foot}.")
        ground, _ = bounds(start, 1, foot)
        size = np.zeros(3)
        for axis in (0, 2):
            near, far = bounds(start, axis, foot)
            size[axis] = 2*min(start[axis]-near, far-start[axis])
        extent = float(size[0]*size[2])
        sole = start.copy()
        sole[1] = ground + min(surface.height/160, .5*(start[1]-ground))
        tracks.append([_Contour(p, size, extent) for p in (sole, start, end)])
    for left, right in zip(tracks[::2], tracks[1::2]):
        if any(a.center[0] <= b.center[0] + surface.tol for a, b in zip(left, right)):
            raise ValueError("Set distinct leg landmarks with left toward positive X.")
    return tracks


def _sample(track, axis, value):
    centers = np.asarray([c.center for c in track])
    order = centers[:, axis].argsort()
    centers = centers[order]
    point = np.array([np.interp(value, centers[:, axis], col) for col in centers.T])
    point[axis] = value
    return point


def _feet(surface, tracks, quad, anchors):
    contacts = {}
    for i, track in enumerate(tracks):
        side = ("L", "R")[i % 2]
        prefix = ("Left", "Right")[i % 2]
        limb = "front" if i < 2 else "hind"
        slot = side+"_"+limb+"_paw" if quad else prefix+"Foot"
        leg = side+"_"+limb+"_"
        # Sample the distal ankle, above the sole and behind the toe.
        sole = max(surface.lower[1], track[0].center[1] - surface.height/160)
        top = track[-1].center[1]
        paw = max(track[:max(2, len(track)//4)], key=lambda c: c.area)
        ankle_y = sole + (.10 if quad else .14)*(top-sole)
        point = _sample(track, 1, ankle_y)
        point[2] = .5*(point[2]+_sample(track, 1, sole+.23*(top-sole))[2])
        anchors[slot] = point
        contacts[limb+"_"+side if quad else side.lower()] = (slot, paw, sole)
        if quad:
            bend, wrist = (("elbow", "carpus") if limb == "front" else ("stifle", "hock"))
            anchors[leg+bend] = _sample(track, 1, sole+.71*(top-sole))
            anchors[leg+wrist] = _sample(track, 1, sole+.33*(top-sole))
        else:
            anchors[prefix+"Leg"] = _sample(track, 1, sole+.55*(top-sole))
            toe_y = max(paw.center[1], sole+.26*(ankle_y-sole))
            anchors[prefix+"ToeBase"] = np.array([paw.center[0], toe_y, paw.center[2]+.24*paw.extent[2]])
    return contacts


def _wrist(track, axis, start, end, fallback):
    """Choose the constriction before a widening palm, if the contour shows one."""
    if len(track) < 7 or abs(end-start) < 1.e-10:
        return fallback
    progress = np.asarray([(c.center[axis]-start)/(end-start) for c in track])
    areas = np.asarray([c.area for c in track])
    for i in np.flatnonzero((progress > .55) & (progress < .86)):
        if i < 2 or i+2 >= len(track) or areas[i] > min(areas[i-1], areas[i+1]):
            continue
        before = areas[(progress > progress[i]-.19) & (progress < progress[i])]
        after = areas[(progress > progress[i]) & (progress < progress[i]+.19)]
        if len(before) and len(after) and min(before.max(), after.max()) > 1.3*areas[i]:
            # A broad wrist can have two nearly equal minima. Interpolate
            # within 2% of the minimum area to avoid snapping to
            # opposite sides of it after a small change in tessellation.
            window = slice(i-1, i+2)
            weights = np.maximum(0., 1.02 - areas[window]/areas[i])
            location = np.average(progress[window], weights=weights)
            return _sample(track, axis, start+location*(end-start))
    return fallback


def _guided_arm(surface, side, hints, anchors):
    """Use measured arm pivots when an arm points directly towards the viewer."""
    keys = [side+slot for slot in ("Arm", "ForeArm", "Hand")]
    if any(k not in hints for k in keys):
        raise ValueError(f"Cannot separate the {side.lower()} arm. Clear it from the body or supply "
                         "interior landmarks for " + ", ".join(keys) + ".")
    shoulder, elbow, wrist = (hints[k] for k in keys)
    for key in keys:
        if surface.clearance(hints[key])["verified_axes"] < 2:
            raise ValueError(f"Landmark {key} is outside the arm surface.")
    direction = wrist - elbow
    if min(np.linalg.norm(direction), np.linalg.norm(elbow-shoulder)) <= surface.tol:
        raise ValueError(f"Separate the {side.lower()} arm landmarks.")
    # Use the distal surface boundary to limit the inherited hand template.
    near, far = 0., .8
    for _ in range(9):
        distance = .5*(near + far)
        if surface.clearance(wrist + distance*direction)["verified_axes"] >= 2:
            near = distance
        else:
            far = distance
    if near <= 0:
        raise ValueError(f"Move the {side}Hand landmark inside the palm.")
    anchors.update({k: hints[k] for k in keys})
    return wrist + near*direction


def _arm(surface, center_x, chest_width, height, side, anchors, hints):
    """Track a T or A silhouette by width, and a dropped arm by height."""
    if all(side+key in hints for key in ("Arm", "ForeArm", "Hand")):
        return _guided_arm(surface, side, hints, anchors)
    sign = 1 if side == "Left" else -1
    ground = surface.lower[1]
    reach = []
    # Walk in from the fingertips. Near a narrow waist an X slice can
    # contain both arm and thigh and the thigh can be the larger contour.
    rows = surface.cuts(0)
    for row in (reversed(rows) if sign > 0 else rows):
        pool = [c for c in row if sign*(c.center[0]-center_x) >= .9*chest_width
                and ground+.32*height < c.center[1]
                and c.extent[1] < height*.39]
        if pool:
            point = (min(pool, key=lambda c: np.linalg.norm(c.center-reach[-1].center))
                     if reach else pool[0])
            if reach and np.linalg.norm(point.center-reach[-1].center) > .16*height:
                break
            reach.append(point)
    reach.reverse()
    # A lowered arm overlaps itself in X. Track its separated cross sections in Y.
    hanging = []
    for row in surface.cuts(1):
        pool = [c for c in row if sign*(c.center[0]-center_x) > .82*chest_width
                and ground+.32*height < c.center[1] < ground+.87*height
                and c.extent[0] < 1.35*chest_width]
        if pool:
            hanging.append(pool[0])
    if len(hanging) >= 10 and (len(reach) < 6 or
            (hanging[-1].center[1] - hanging[0].center[1]) > abs(reach[-1].center[0]-reach[0].center[0])):
        bottom, top = hanging[0].center[1], hanging[-1].center[1]
        top = min(ground+.86*height, top+.064*height)
        shoulder = _sample(hanging, 1, top)
        shoulder[0] = .5 * (center_x + sign*chest_width + shoulder[0])
        elbow = _sample(hanging, 1, top + .42*(bottom-top))
        wrist = _wrist(hanging[::-1], 1, top, bottom, _sample(hanging, 1, top + .80*(bottom-top)))
        end = hanging[0].center
    elif len(reach) >= 5:
        start = center_x + sign*chest_width
        last = reach[-1].center[0]
        shoulder = _sample(reach, 0, start+.08*(last-start))
        shoulder[0] = start + .035*(last-start)
        elbow = _sample(reach, 0, start + .41*(last-start))
        wrist = _wrist(reach, 0, start, last, _sample(reach, 0, start + .80*(last-start)))
        end = reach[-1].center
    else:
        return _guided_arm(surface, side, hints, anchors)
    anchors[side+"Arm"] = shoulder
    anchors[side+"ForeArm"] = elbow
    anchors[side+"Hand"] = wrist
    return end


def _cervical_chain(surface, core, shoulder_y, crown, anchors, hints):
    """Trace the spine through the neck into the back of the skull.

    The mouth can introduce extra intervals even on a watertight head. Keep
    the interval supporting the spinal column, away from the lips and nose.
    """
    span = crown - shoulder_y
    if span <= surface.tol:
        raise ValueError("No measurable head above the shoulders. Check orientation and body parts.")
    shoulders = [hints.get(side+"Arm", anchors[side+"Arm"]) for side in ("Left", "Right")]
    rises = [hi-p[1] for p in shoulders for lo, hi in surface.ray(p, 1)
             if lo < p[1] < hi and hi-p[1] < span*.5]
    # The neck starts above the upper arm pivots. Measure that rise from
    # deltoid thickness so a broad T pose does not push the root down.
    rise = min(.16*span, .45*float(np.median(rises))) if rises else .08*span
    depth = float(np.mean(shoulders, axis=0)[2])

    def section(y, preferred, fractions):
        point = _sample(core, 1, y)
        intervals = surface.ray(point, 2)
        if intervals:
            # Pick a substantive section near the prior, even with a thin
            # disconnected surface behind the head or a cavity in front.
            back, front = min(intervals, key=lambda ab:
                              max(ab[0]-preferred, preferred-ab[1], 0.) - .5*(ab[1]-ab[0]))
            point[2] = np.clip(preferred, back+fractions[0]*(front-back),
                               back+fractions[1]*(front-back))
        return point

    root = hints.get("Neck", section(shoulder_y+rise, depth, (.28, .5)))
    skull_y = root[1] + .5*(crown-root[1])
    # The eye line and facial projection vary more than the braincase.
    # Estimate its depth from the upper skull and follow the cervical axis
    # partway towards that centre, staying inside the posterior section.
    cranium = _sample(core, 1, shoulder_y+.75*span)
    skull = hints.get("Head", section(skull_y, .5*(root[2]+cranium[2]), (.32, .55)))
    middle = .5*(root+skull)
    upper = hints.get("Neck1", section(middle[1], middle[2], (.2, .65)))
    if not anchors["Spine2"][1] < root[1] < upper[1] < skull[1]:
        raise ValueError("Check Neck, Neck1 and Head landmarks. Place them in order above the chest.")
    anchors.update(Neck=root, Neck1=upper, Head=skull)


def _biped(surface, tracks, anchors, hints):
    rows = surface.cuts(1)
    center = np.mean([t[-1].center for t in tracks], axis=0)
    ground = surface.lower[1]
    # Interpolate one outer contour per height. Nested mouth and eye loops
    # must never supply duplicate interpolation knots for the spine.
    core = []
    for row in rows:
        trunk = next((c for c in row if c.center[1] > center[1]
                      and abs(c.center[0]-center[0]) < c.extent[0]*.46), None)
        if trunk is not None:
            core.append(trunk)
    if not core:
        raise ValueError("No trunk found over the legs. Check mesh orientation and parts.")
    # The highest point may be a raised hand, and the legs may occupy
    # much less of the silhouette in a crouch. Measure the torso separately.
    height = core[-1].center[1] - ground + surface.height/160
    if height >= .98*surface.height:
        height = surface.height
    hip_height = max(core[0].center[1], min(ground+.61*height, center[1]+.047*height))
    low = ground + .62*height
    high = ground + .76*height
    if not .37 < (center[1]-ground)/height < .57:
        low = hip_height + .06*(ground+height-hip_height)
        high = hip_height + .24*(ground+height-hip_height)
    chest = [c for c in core if low < c.center[1] < high]
    if not chest:
        raise ValueError("The biped has no measurable chest.")
    # A horizontal arm can share the torso contour. Ignore the sudden widening
    # at the armpits when estimating the trunk centre and shoulder spacing.
    baseline = np.quantile([c.extent[0] for c in chest], .25)
    chest = [c for c in chest if c.extent[0] < 1.5*baseline]
    x = float(np.median([c.center[0] for c in chest]))
    width = .5*float(np.quantile([c.extent[0] for c in chest], .72))
    hip = _sample(core, 1, hip_height)
    anchors["Hips"] = hip
    anchors["Reference"] = np.array([hip[0], surface.lower[1], hip[2]])
    ends = {}
    for track, side in zip(tracks, ("Left", "Right")):
        anchors[side+"UpLeg"] = _sample(track, 1, hip_height)
        ends[side] = _arm(surface, x, width, height, side, anchors, hints)
    shoulder_y = (anchors["LeftArm"][1]+anchors["RightArm"][1])*.5
    if shoulder_y-hip_height < .1*height:
        raise ValueError("Shoulders overlap the pelvis. Check for missing legs or an incorrect up axis.")
    def spine_section(y):
        point = _sample(core, 1, y)
        if abs(point[0] - x) > .5*width:
            point[0] = x
        # A reaching arm may share this outline. Its most forward point
        # does not represent the torso. Recenter on the occupied Z interval.
        spans = surface.ray(point, 2)
        if spans and not any(a < point[2] < b for a, b in spans):
            a, b = min(spans, key=lambda pair: abs(sum(pair)*.5-hip[2]))
            point[2] = .5*(a+b)
        return point

    spine = spine_section(shoulder_y)
    spine[0] = x
    anchors["Spine2"] = spine_section(hip_height + .78*(shoulder_y-hip_height))
    anchors["Spine3"] = spine
    for side in ends:
        anchors[side+"Shoulder"] = spine + .32*(anchors[side+"Arm"]-spine)
    _cervical_chain(surface, core, shoulder_y, ground+height, anchors, hints)
    return ends


def _quadruped(surface, tracks, anchors, hints):
    front, hind = (np.mean([t[-1].center for t in pair], axis=0)
                   for pair in (tracks[:2], tracks[2:]))
    mid_x = (front[0]+hind[0])*.5
    depth = front[2]-hind[2]
    if depth <= surface.height*.12:
        raise ValueError("Front and hind legs must be separated along Z.")
    core = []
    for row in surface.cuts(2):
        pool = [c for c in row if abs(c.center[0]-mid_x) < c.extent[0]*.5
                and c.center[1] > min(front[1], hind[1])*.9+surface.lower[1]*.1]
        if pool:
            core.append(pool[0])
    mid = [c for c in core if hind[2] <= c.center[2] <= front[2]]
    if len(mid) < 3:
        raise ValueError("No trunk spans the four legs. Check orientation or disconnected geometry.")
    height = np.median([c.center[1] for c in mid])
    chest = _sample(core, 2, front[2])
    rump = _sample(core, 2, hind[2])
    chest[1] = rump[1] = height
    anchors["root"], anchors["spine_03"] = rump, chest
    anchors["origin"] = np.array([mid_x, surface.lower[1], (front[2]+hind[2])*.5])
    for i, track in enumerate(tracks):
        side = "L_" if i % 2 == 0 else "R_"
        slot = side + ("front_shoulder" if i < 2 else "hind_hip")
        limb = track[-1].center
        anchors[slot] = limb + [0., max(.68*(height-limb[1]), surface.height*.035), 0.]
    skull = [c for c in core if c.center[2] >= front[2]+.06*depth]
    if "head" in hints:
        anchors["head"] = hints["head"]
    elif skull:
        nose_z = skull[-1].center[2]
        anchors["head"] = _sample(skull, 2, front[2]+.52*(nose_z-front[2]))
    else:
        raise ValueError("No head found ahead of the shoulders. Check +Z facing or supply a head landmark.")
    tail = []
    for row in surface.cuts(2):
        if (row and row[0].center[2] < hind[2]-.2*depth
                and row[0].extent[1] < surface.height*.57):
            tail.append(row[0])
    if len(tail) > 1:
        for index, slot in enumerate(("tail_01", "tail_02", "tail_tip_01", "tail_tip_02")):
            anchors[slot] = _sample(tail, 2, tail[-1].center[2] + index*(tail[0].center[2]-tail[-1].center[2])/3)
    return {}


def _align_branch(direction, target):
    """Rotation and scale from one reference segment to its measured equivalent."""
    start, end = np.linalg.norm(direction), np.linalg.norm(target)
    if min(start, end) <= 1e-12:
        raise ValueError("A fitted chain collapsed. Choose distinct landmarks.")
    a, b = direction/start, target/end
    x, y, z = np.cross(a, b)
    skew = np.array([[0., -z, y], [z, 0., -x], [-y, x, 0.]])
    if a @ b < -.999999:
        axis = np.cross(a, np.eye(3)[np.argmin(np.abs(a))])
        rotation = 2*np.outer(axis, axis)/(axis @ axis)-np.eye(3)
    else:
        rotation = np.eye(3)+skew+skew@skew/(1+a @ b)
    return (end/start)*rotation


def _fit_details(fitted, reference, slots, parents, contacts, hand_ends, locked):
    """Fit roll bones along their own limb and helper chains to measured soles."""
    branches = {}
    for side, end in hand_ends.items():
        for base, tip in (("Arm", "ForeArm"), ("ForeArm", "Hand"), ("UpLeg", "Leg"), ("Leg", "Foot")):
            first, last = slots[side+base], slots[side+tip]
            branches[first] = _align_branch(reference[last]-reference[first], fitted[last]-fitted[first])
        wrist = slots[side+"Hand"]
        fingers = [value for role, value in slots.items() if role.startswith(side+"Hand") and value != wrist]
        span = max((abs(reference[key][0]-reference[wrist][0]) for key in fingers), default=0.)
        if span > 0:
            branches[wrist] = _align_branch(np.array([span if side=="Left" else -span, 0., 0.]), end-fitted[wrist])
    inherited = {}
    for key, parent in parents.items():
        rotation = branches.get(parent, inherited.get(parent))
        if rotation is not None and key not in locked:
            inherited[key] = rotation
            fitted[key] = fitted[parent] + rotation @ (reference[key]-reference[parent])
    for prefix, (slot, foot, ground) in contacts.items():
        pivot = slots[slot]
        # Template toes can be much wider than a measured paw. Map their
        # authored fan to the pad while keeping the centres inside its outline.
        if slot.endswith("_paw"):
            toes = [key for role, key in slots.items() if role.startswith(slot[:-3]+"toe_")]
            pad = np.asarray([reference[key] for key in toes])
            center = .5 * (pad.min(axis=0) + pad.max(axis=0))
            size = np.maximum(np.ptp(pad, axis=0), 1.e-10)
            for key in toes:
                if key not in locked:
                    x, y, z = (reference[key]-center) / size
                    fitted[key] = np.array([
                        foot.center[0] + .72*foot.extent[0]*x,
                        ground + (.48+.34*y)*(fitted[pivot][1]-ground),
                        foot.center[2] + (.08+.56*z)*foot.extent[2],
                    ])
        else:
            ball = slots[("Left" if prefix == "l" else "Right")+"ToeBase"]
            for key, parent in parents.items():
                if parent == ball and key not in locked:
                    tip = fitted[ball].copy()
                    tip[2] = foot.center[2] + .44*foot.extent[2]
                    fitted[key] = tip
        ankle = prefix + "_ankle_RFL"
        if ankle not in reference:
            continue
        helpers = [k for k in reference if k.startswith(prefix+"_") and k.endswith("_RFL")]
        samples = np.array([reference[k] for k in helpers])
        span = np.ptp(samples, axis=0)
        origin = reference[ankle]
        size = foot.extent.copy()
        size[1] = fitted[pivot][1]-ground
        scale = size / np.where(span > 0, span, 1.)
        for key in helpers:
            if key not in locked:
                pos = fitted[pivot] + scale*(reference[key]-origin)
                if key != ankle:
                    pos[2] = foot.center[2] + scale[2]*(reference[key][2] - .5*(samples[:, 2].min()+samples[:, 2].max()))
                    pos[1] = max(pos[1], ground)
                fitted[key] = pos


def report_topology(fit, surface):
    """Report source boundaries even when fitting has temporarily split a mesh."""
    warning = "Open or non-manifold edges remain after seam welding. Check the measured regions."
    fit["open_edges"], fit["nonmanifold_edges"] = surface.boundaries, surface.nonmanifold
    warnings = fit["warnings"]
    if warning in warnings:
        warnings.remove(warning)
    if surface.boundaries or surface.nonmanifold:
        warnings.insert(0, warning)
    return fit


def fit_character_template(family, vertices, faces, *, landmarks=None, template_id=None):
    """Return a proposed skeleton without changing the mesh or the source template.

    Supply an upright biped or quadruped in world metres, Y up and +Z forward.
    Mark both ends of each leg if the contours merge. For a foreshortened
    arm, mark the upper arm, elbow and wrist. Use template IDs or slots.
    Review auxiliary joints and estimated pivots even on closed meshes.
    """
    if family not in ("biped", "quadruped"):
        raise ValueError("Choose a biped or quadruped template.")
    quad = family == "quadruped"
    path = (DEFAULT_TC_BIPED_TEMPLATE if not quad and template_id == "tc_biped_v1"
            else default_character_template(quad))
    identity, rows = character_template_joints(path)
    if template_id is not None and identity != template_id:
        raise ValueError("The original template is unavailable. Restore it or review a new fit.")
    slots = {r[k]: r["id"] for r in rows for k in ("slot", "face_slot") if r.get(k)}
    parents = {r["id"]: r.get("parent", "") for r in rows}
    reference = {}
    for row in rows:
        key = row["id"]
        reference[key] = (np.asarray(row["world_position"]) if "world_position" in row
                          else reference.get(parents[key], 0) + np.asarray(row["t"]))
    if landmarks is not None and not isinstance(landmarks, dict):
        raise ValueError("Supply a dictionary of joint or slot landmarks.")
    overrides = {}
    for name, value in _validated_points(landmarks or {}).items():
        key = slots.get(name, name)
        if key not in parents or key in overrides:
            raise ValueError(f"Unknown or repeated landmark {name}.")
        overrides[key] = value
    mesh = _Surface(vertices, faces)
    warnings = []
    hints = {role: overrides[key] for role, key in slots.items() if key in overrides}
    try:
        tracks = _legs(mesh, quad)
    except ValueError as reason:
        tracks = _guided_legs(mesh, quad, hints, reason)
    points = {}
    contacts = _feet(mesh, tracks, quad, points)
    hand_ends = (_quadruped if quad else _biped)(mesh, tracks, points, hints)
    missing = points.keys() - slots.keys()
    if missing:
        raise ValueError("The template is missing slots " + ", ".join(sorted(missing)))
    anchors = {slots[role]: value for role, value in points.items()}
    for key, value in overrides.items():
        if np.any(value < mesh.lower-mesh.tol) or np.any(value > mesh.upper+mesh.tol):
            raise ValueError(f"Landmark {key} is outside the figure bounds.")
        if key in anchors and key not in (slots.get("origin"), slots.get("Reference")):
            if mesh.clearance(value)["verified_axes"] < 2:
                raise ValueError(f"Landmark {key} is outside the surface or ambiguous.")
    anchors.update(overrides)
    head = slots["head" if quad else "Head"]
    scale = (anchors[head][1] - mesh.lower[1]) / reference[head][1]
    fitted = _fit_chains(parents, reference, anchors, scale)
    _fit_details(fitted, reference, slots, parents, contacts, hand_ends, anchors)
    if not all(np.isfinite(p).all() for p in fitted.values()):
        raise ValueError("The fitted template contains invalid positions.")
    sections = {key: mesh.clearance(point) for key, point in anchors.items()
                if key not in (slots.get("origin"), slots.get("Reference"))}
    uncertain = [k for k, section in sections.items() if section["verified_axes"] < 2]
    if uncertain:
        warnings.append("Check joint pivots without two interior axis tests: " + ", ".join(uncertain))
    fit = {"template_id": identity, "family": family, "parents": parents, "slots": slots,
           "positions": {key: fitted[key].tolist() for key in parents},
           "joints": fitted_template_joints(rows, fitted),
           "warnings": warnings, "sections": sections, "uncertain_joints": uncertain,
           "landmarks": list(overrides)}
    return report_topology(fit, mesh)
