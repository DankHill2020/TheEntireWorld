"""Resolve finger chains from connected branches or complete interior hand guides.

The fitted hand is optional. A mitten, a fist, or a mesh with an ambiguous
thumb keeps its authored template and normal wrist skinning. Probe IDs refer
to the welded bind points, independent of skin weights or artist labels.
"""
from __future__ import annotations

import numpy as np

from .character_limbs import _bend_towards
from .joint_placement import _section_query


_FINGERS = ("Thumb", "Index", "Middle", "Ring", "Pinky")


def wrist_section(points, triangles, wrist, elbow):
    """Correct an overextended wrist at a distinct forearm-to-palm constriction.

    Track just the section around the forearm axis in a wrist-local frame.
    Require a wider forearm and palm and a substantial gain over the input.
    """

    axis = np.subtract(wrist, elbow, dtype=float)
    length = np.linalg.norm(axis)
    if length < 1.e-9:
        return None
    axis /= length
    across = np.cross(axis, np.eye(3)[np.argmin(abs(axis))])
    across /= np.linalg.norm(across)
    frame = np.column_stack((axis, across, np.cross(axis, across)))
    local = (points-wrist) @ frame / length
    nearby = np.linalg.norm(local, axis=1) < .6
    band = triangles[nearby[triangles].all(axis=1)]
    height = local[band, 0]
    low, high = height.min(axis=1), height.max(axis=1)
    sections = []
    levels = np.linspace(-.32, .08, 26)
    for level in levels:
        mask = (low < level) & (high >= level)
        selected = band[mask]
        below = height[mask] < level
        following = np.roll(below, -1, axis=1)
        edges = np.stack((selected, np.roll(selected, -1, axis=1)), axis=2)
        pairs = np.stack((edges[below & ~following], edges[following & ~below]), axis=1).reshape(-1, 2)
        keys, index, counts = np.unique(np.sort(pairs, axis=1), axis=0,
                                        return_inverse=True, return_counts=True)
        if not len(keys) or (counts != 2).any():
            return None
        a, b = local[keys[:, 0]], local[keys[:, 1]]
        ring = a + (b-a)*((level-a[:, 0])/(b[:, 0]-a[:, 0]))[:, None]
        # Require one closed, consistently wound section around the arm.
        segments = index.reshape(-1, 2)
        links = dict(segments)
        if len(links) != len(keys):
            return None
        current = 0
        while current in links:
            current = links.pop(current)
        if current or links:
            return None
        diff = ring[segments]
        a, b = diff[:, 0, 1:], diff[:, 1, 1:]
        angle = a[:, 0]*b[:, 1]-a[:, 1]*b[:, 0]
        area = angle.sum()*.5
        if abs(area) < 1.e-9:
            return None
        if not np.isclose(abs(np.arctan2(angle, (a*b).sum(axis=1)).sum()), 2*np.pi, atol=.01):
            return None
        centroid = ((a+b)*angle[:, None]).sum(axis=0)/(6*area)
        sections.append(([level, *centroid], abs(area)))
    areas = np.array([area for _, area in sections])
    best = int(areas.argmin())
    at_wrist = int(abs(levels).argmin())
    if (best < 3 or best >= at_wrist-2 or areas[0] < 1.06*areas[best]
            or areas[at_wrist] < 1.2*areas[best] or areas[-1] < 1.25*areas[best]):
        return None
    # Use the palm end of a broad, nearly constant wrist section.
    while best < at_wrist and areas[best+1] < 1.08*areas.min():
        best += 1
    position = np.array(sections[best][0])
    return wrist + length*position @ frame.T


def _hand_surface(points, faces, wrist, elbow, reference_tip):
    """Build a small neighbourhood beyond the wrist, along the forearm axis."""
    arm = wrist - elbow
    size = np.linalg.norm(arm)
    if size <= 1.e-10:
        return None
    direction = arm / size
    offsets = points - wrist
    reach = np.einsum("ij,j->i", offsets, direction)
    # The template tip may fall inside a curled hand. Truncating its
    # surface here changes the measured chains between placement and bind.
    radius = max(size, 1.35*np.linalg.norm(reference_tip - wrist))
    near = (reach > 0) & (np.einsum("ij,ij->i", offsets, offsets) < radius**2)
    vertices = np.flatnonzero(near)
    if len(vertices) < 50:
        return None
    selected = faces[near[faces].sum(axis=1) >= 2]
    edges = np.column_stack((selected.ravel(), np.roll(selected, -1, axis=1).ravel()))
    graph = {int(key): set() for key in vertices}
    for a, b in edges[near[edges].all(axis=1)].tolist():
        graph[a].add(b)
        graph[b].add(a)
    return direction, reach, graph


def _components(active, graph):
    """Follow only surface edges, never crossing a gap between fingers."""
    while active:
        seen = {active.pop()}
        stack = list(seen)
        while stack:
            more = graph[stack.pop()] & active
            stack.extend(more)
            active.difference_update(more)
            seen.update(more)
        if len(seen) >= 8:
            yield np.asarray(sorted(seen))


def _finger_branches(reach, graph):
    """Trace four long branches and a separate, earlier thumb off the palm."""
    ids = np.fromiter(graph, dtype=int)
    length = reach[ids].max()
    thumb = None
    for ratio in np.arange(.025, .8, .025):
        cut = float(ratio*length)
        branches = list(_components(set(ids[reach[ids] > cut].tolist()), graph))
        if thumb is None and len(branches) == 2:
            short, long = sorted(branches, key=lambda row: reach[row].max())
            if (cut + .1*length < reach[short].max() < .82*length
                    and len(short) < .6*len(long)):
                thumb = short, cut
        if not thumb:
            continue
        fingers = [row for row in branches if reach[row].max() > cut + .10*length and row[0] not in thumb[0]]
        if len(fingers) == 4:
            # A detached shell beside the palm can look like a thumb in
            # silhouette. All five branches need a shared surface at rest.
            roots = {thumb[0][0], *(row[0] for row in fingers)}
            if any(roots.issubset(row) for row in _components(set(graph), graph)):
                return [thumb] + [(row, cut) for row in fingers]
            return None
    return None


def _centerline(points, graph, ids, direction):
    """Measure the knuckles along principal-axis sections of a detached branch."""
    # Equal-area rings can have repeated singular values. Use a spatial
    # order so numerical ties and tip samples do not depend on vertex IDs.
    ids = ids[np.lexsort(points[ids].T)]
    cloud = points[ids]
    _, _, basis = np.linalg.svd(cloud - cloud.mean(axis=0), full_matrices=False)
    axis = basis[0] if basis[0] @ direction > 0 else -basis[0]
    offset = cloud @ axis
    length = np.ptp(offset)
    if length < 1.e-10 or axis @ direction < .2:
        return None
    region = set(ids)
    edges = np.asarray([(a, b) for a in ids for b in graph[a] if b in region and a < b])
    ends = points[edges]
    heights = ends @ axis
    pivots = []
    for fraction in (.14, .45, .73, .93):
        # The oblique cut through the web may leave fewer than three
        # edges at the first measurement. Search a short distance towards
        # the first hinge, keeping every sampled section independent.
        samples = (fraction, .18, .22, .26) if not pivots else (fraction,)
        for sample in samples:
            plane = offset.min() + length*sample
            cross = (heights[:, 0] > plane) != (heights[:, 1] > plane)
            if np.count_nonzero(cross) >= 3:
                break
        else:
            return None
        a, b = ends[cross].transpose(1, 0, 2)
        t = (plane - a @ axis) / ((b-a) @ axis)
        ring = a + t[:, None]*(b-a)
        # Average perimeter extrema in the local section frame so uneven
        # tessellation on one side does not pull pivots out of the surface.
        coords = ring @ basis[1:].T
        pivots.append(axis*plane + .5*(coords.min(axis=0)+coords.max(axis=0)) @ basis[1:])
    tip = ids[np.argsort(-offset, kind="stable")[:min(8, max(1, len(ids)//8))]]
    return np.array(pivots), tip.tolist()


def _guided_field(points, graph, pivots):
    """Blend adjacent phalanges across an intact web without splitting any vertices."""
    nodes = np.fromiter(graph, dtype=int)
    offsets = points[nodes, None, :] - pivots[None, :, 0, :]
    axis = pivots[:, -1] - pivots[:, 0]
    lengths = np.linalg.norm(axis, axis=1)
    if np.any(lengths < 1.e-9):
        raise ValueError("Separate the finger joints from their tips.")
    axis /= lengths[:, None]
    along = np.einsum("ndk,dk->nd", offsets, axis)
    joints = np.einsum("djk,dk->dj", pivots - pivots[:, :1], axis)
    if np.any(np.diff(joints) <= 0):
        raise ValueError("Use ordered finger guides in the neutral pose.")
    # Distances to the actual polylines. Bound support by the measured spacing
    # so a coarse web shares weights while an isolated thumb stays isolated.
    distances = np.full(along.shape, np.inf)
    for i in range(pivots.shape[1]-1):
        start, end = pivots[:, i], pivots[:, i+1]
        vectors = end-start
        rel = points[nodes, None, :] - start
        ratio = np.einsum("ndk,dk->nd", rel, vectors) / np.sum(vectors*vectors, axis=1)
        # The last marker lies inside the cap. Carry its influence to the end
        # of the shared surface by up to one additional distal segment.
        extent = 2. if i == pivots.shape[1]-2 else 1.
        residual = rel - np.clip(ratio, 0., extent)[:, :, None] * vectors
        distances = np.minimum(distances, np.linalg.norm(residual, axis=2))
    delta = pivots[:, None, :, :] - pivots[None, :, :, :]
    spacing = np.linalg.norm(delta, axis=3).mean(axis=2)
    np.fill_diagonal(spacing, np.inf)
    width = spacing.min(axis=1)
    if np.any(width < .05*lengths):
        raise ValueError("Finger guides overlap. Check the named finger slots.")
    radius = np.minimum(1.5*width, .7*lengths)
    spread = np.clip(1.-(distances / radius)**2, 0., 1.)**2
    support = spread.sum(axis=1)
    spread /= np.maximum(support, 1.e-12)[:, None]
    return nodes, along, joints, spread


def _guided_hand(fit, points, surface, chains, query):
    """Look for a complete hand supplied by an artist or existing skeleton."""
    positions = fit["positions"]
    pivots = np.array([[positions[k] for k in chain] for chain in chains])
    for point in pivots.reshape(-1, 3):
        if sum(any(a < point[i] < b for a, b in query(point, i)) for i in range(3)) < 2:
            raise ValueError("Move the supplied finger pivots inside the hand surface.")
    _, reach, graph = surface
    nodes, along, joints, spread = _guided_field(points, graph, pivots)
    owner = spread.argmax(axis=1)
    ids = np.arange(len(nodes))
    progress = along[ids, owner] / joints[owner, -1]
    owners = {k: int(i) for k, i, active in zip(nodes, owner, (progress > .25) & spread.any(axis=1)) if active}
    ends = []
    for i, chain in enumerate(pivots):
        region = np.flatnonzero((owner == i) & (progress > .7) & (spread[:, i] > 0.))
        if not len(region):
            raise ValueError(f"Missing surface near {_FINGERS[i]} fingertip. Check the guide positions.")
        order = np.argsort(np.linalg.norm(points[nodes[region]]-chain[-1], axis=1), kind="stable")
        tips = nodes[region[order[:min(8, max(1, len(order)//3))]]]
        ends.append((chain, tips.tolist(), float(reach[tips].min()), int(len(region))))
    # Detect actual bridges beyond the palm. Adjacent tips on separate
    # surfaces should still be exercised independently.
    group = list(range(len(chains)))
    for k, a in owners.items():
        for neighbour in graph[k]:
            b = owners.get(neighbour)
            if b is not None and group[b] != group[a]:
                group = [group[a] if g == group[b] else g for g in group]
    return ends, group


def _thenar_chain(section, index, ip, tip):
    """Use a distinct thenar mound to locate the first two thumb bones.

    Sample the palmar profile under the index ray. A flat palm, a missing
    web or an ambiguous peak is insufficient evidence to change the fit.
    """
    if index[0] <= 0. or index[1] <= 0.:
        return None
    profile = []
    for t in np.linspace(.05, .95, 31):
        hit = section(np.array([t*index[0], index[1], 0.]), 2)
        if hit:
            profile.append((t, hit[1]))
    if len(profile) < 14:
        return None
    peak = max(range(len(profile)), key=lambda i: profile[i][1])
    t, height = profile[peak]
    if (peak < 3 or peak+3 >= len(profile) or not .25 < t < .8
            or height-profile[0][1] < .05 or height-profile[-1][1] < .1
            or any(b[0]-a[0] > .05 for a, b in zip(profile, profile[1:]))):
        return None
    # The basal joint lies on the proximal slope of the pad. Keep its
    # depth in the middle half of the tissue even on an abducted thumb.
    root = np.array([.5*t*index[0], index[1], 0.])
    # A raised wall under the index indicates a web carried into the
    # heel. Its outer edge is already part of the thenar muscle, so
    # measure the basal pivot further inside and keep a swept first bone.
    broad = profile[0][1] > .7*height
    if broad:
        root[1] *= .7
    span = section(root, 2)
    if not span:
        return None
    lo, hi = span
    distal = tip-ip
    if distal[0] <= .02 or distal[2] < .33*distal[0]:
        return None
    projected = ip[2] + (root[0]-ip[0])*distal[2]/distal[0]
    root[2] = np.clip(projected, lo+(.5 if broad else .6)*(hi-lo), lo+.75*(hi-lo))
    # When the web obscures much of a straight shaft, bisecting the
    # exposed segment makes the distal bone implausibly short. Recover
    # its length along the measured axis, leaving flexed thumbs alone.
    reach = tip-root
    length = np.linalg.norm(reach)
    last = np.linalg.norm(distal)
    if length < 1.e-8 or last < 1.e-8:
        return None
    alignment = (reach @ distal)/(length*last)
    if alignment < (.90 if broad else .96):
        return None
    if last < .29*length:
        ip = tip - distal*(.29*length/last)
    hinge = .5*(root+ip)
    if broad:
        width = section(hinge, 1)
        if not width:
            return None
        hinge[1] = .5*(hinge[1]+width[1])
    if not all(section(p, 1) and section(p, 2) for p in (root, hinge, ip)):
        return None
    return root, hinge, ip


def _thumb_attachment(points, triangles, wrist, fingers, thumb, guided, *, measure_pad=False):
    """Fit the thumb root and first hinge inside the palm in a hand-local frame.

    Only the distal thumb is a separate branch of the surface. Treat its
    middle section as the interphalangeal joint and keep the measured cap.
    """
    row = np.array([line[0] for line in fingers])
    direction = row.mean(axis=0) - wrist
    length = np.linalg.norm(direction)
    if length < 1.e-9:
        return None
    direction /= length
    radial = row[0] - row[-1]
    radial -= (radial @ direction) * direction
    span = np.linalg.norm(radial)
    if span < 1.e-9:
        return None
    radial /= span
    palm = np.cross(direction, radial)
    if (thumb.mean(axis=0)-wrist) @ palm < 0:
        palm *= -1
    frame = np.column_stack((direction, radial, palm))
    local = (points - wrist) @ frame / length
    # Filter before casting rays, retaining all triangles that intersect
    # the longitudinal palm band. Never clip a cross-section in depth.
    along = local[triangles, 0]
    extent = max(1., ((thumb-wrist) @ direction).max() / length)
    faces = triangles[(along.max(axis=1) > 0.) & (along.min(axis=1) < extent)]
    if not len(faces):
        return None
    query = _section_query(local[faces], 1.e-9)

    def section(point, axis):
        def interval(seed):
            return next(((a, b) for a, b in query(seed, axis) if a < seed[axis] < b), None)

        hit = interval(point)
        if hit:
            return hit
        # A ray along an edge can have an odd crossing count. Require
        # containment on BOTH sides before accepting a grazing section.
        step = np.array([1.e-7, 1.e-7, 1.e-7])
        step[axis] = 0.
        a, b = interval(point-step), interval(point+step)
        if a and b:
            return max(a[0], b[0]), min(a[1], b[1])
        return None

    ip, tip = (thumb[[1, 3]] - wrist) @ frame / length
    if measure_pad:
        pad = _thenar_chain(section, (row[0]-wrist) @ frame / length, ip, tip)
        if pad is None:
            return None
        root, hinge, ip = pad
    else:
        # Seat the carpometacarpal joint near the heel on the thumb-facing
        # side. Use the local palm thickness and breadth rather than a world axis.
        root = np.array([1./6., 0., 0.])
        depth = section(root, 2)
        if not depth:
            return None
        root[2] = .5*depth[1]
        breadth = section(root, 1)
        if not breadth:
            return None
        root[1] = .8*breadth[1]
        root, ip, tip = [(guided[i]-wrist) @ frame / length if i in guided else point
                         for i, point in ((0, root), (2, ip), (3, tip))]
        # The first hinge is in the thenar pad near the edge of the thumb web.
        hinge = (root+ip)*.5
        if 1 in guided:
            hinge = (guided[1]-wrist) @ frame / length
        else:
            if not 0 < hinge[0] < 1:
                return None
            interval = section(hinge, 1)
            if not interval:
                # The seed may lie on a flat web boundary. Only accept its own
                # thickness interval, never snap across a gap to another surface.
                depth = next(((a, b) for a, b in query(hinge, 2)
                              if a-1.e-8 <= hinge[2] <= b+1.e-8), None)
                if depth:
                    hinge[2] = sum(depth)*.5
                    interval = section(hinge, 1)
                if not interval:
                    return None
            hinge[1] = (hinge[1] + interval[1])*.5
            depth = section(hinge, 2)
            if not depth:
                return None
            hinge[2] = sum(depth)*.5
    chain = np.array([root, hinge, ip, tip])
    steps = np.diff(chain, axis=0)
    if (np.any(steps @ (tip-root) <= 0) or np.any(np.sum(steps[:-1]*steps[1:], axis=1) <= 0)):
        return None
    for a, b in zip(chain, chain[1:]):
        for t in (.25, .5, .75):
            p = (1-t)*a + t*b
            if not section(p, 1) or not section(p, 2):
                return None
    return wrist + length * (chain @ frame.T)


def _web_landmarks(points, graph, fingers, wrist, forward):
    """Locate each valley where adjacent fingertip surfaces meet on the palm."""
    from heapq import heappop, heappush

    # Descend the connected surface from one tip. The last threshold at
    # which the next finger becomes reachable is the interdigital saddle.
    # Never cross an air gap, even where two fingers touch in projection.
    height = (points - wrist) @ forward
    webs = []
    for first, second in zip(fingers, fingers[1:]):
        start, end = first[1][0], second[1][0]
        frontier = [(-height[start], start)]
        visited = {start}
        level = height[start]
        while frontier:
            negative, key = heappop(frontier)
            if -negative < level:
                level = -negative
            if key == end:
                break
            for neighbor in graph[key] - visited:
                heappush(frontier, (-height[neighbor], neighbor))
                visited.add(neighbor)
        else:
            return None
        if level >= min(height[start], height[end]):
            return None
        webs.append(level)
    return np.array(webs)


def _finger_joints(points, triangles, graph, fingers, wrist, forward, lateral):
    """Measure the knuckle arch from web valleys, digit axes and palm depth."""
    webs = _web_landmarks(points, graph, fingers, wrist, forward)
    if webs is None:
        return None
    frame = np.column_stack((forward, lateral, np.cross(forward, lateral)))
    lines = (np.asarray([row[0] for row in fingers])-wrist) @ frame
    # The MCP sits under the web. Estimate its inset in finger widths,
    # increasing the inset toward the outside of the hand as the row arcs.
    row = lines[:, 0, 1]
    widths = -np.diff(row)
    if widths.min() <= 0.:
        return None
    ulnar = (row[0]-row)/(row[0]-row[-1])
    span = np.interp(np.arange(4), [.5, 1.5, 2.5], widths)
    roots = np.interp(np.arange(4), [.5, 1.5, 2.5], webs) - (.28 + .44*ulnar**2)*span
    if (roots <= 0.).any():
        return None

    local = (points - wrist) @ frame
    along = local[triangles, 0]
    patch = triangles[(along.max(axis=1) > 0.) & (along.min(axis=1) <= lines[:, -1, 0].max())]
    section = _section_query(local[patch], span.mean()*1.e-7)
    fitted = []
    for (_, *details), line, root, width in zip(fingers, lines, roots, span):
        tip = line[-1]
        axis = tip - line[0]
        if axis[0] <= 0. or root >= line[0, 0] or tip[0]-root < width:
            return None
        joints = []
        # Use proportions only where a crease cannot be inferred. Re-center
        # each estimate between the measured dorsal and palmar surfaces.
        for fraction in (0., .40, .71):
            x = root + fraction*(tip[0]-root)
            seed = tip + axis*((x-tip[0])/axis[0])
            if x >= line[0, 0]:
                seed[1:] = [np.interp(x, line[:, 0], coord) for coord in line.T[1:]]
            depth = next(((a, b) for a, b in section(seed, 2) if a < seed[2] < b), None)
            if depth is None and x < line[0, 0]:
                # Before the web the digit can turn into the palm. Trace
                # toward the wrist, never jump to another depth interval.
                anchor = line[0, 2]*x/line[0, 0]
                depth = next(((a, b) for a, b in section(seed, 2)
                              if a < anchor < b and a-width < seed[2] < b+width), None)
            if depth is None:
                return None
            seed[2] = sum(depth)*.5
            joints.append(seed)
        joints.append(tip)
        chain = wrist + np.array(joints) @ frame.T
        fitted.append((chain, *details))
    return fitted


def _measure_hand(fit, side, points, triangles, query):
    slots, positions = fit["slots"], fit["positions"]
    wrist_key = slots[side+"Hand"]
    wrist = np.asarray(positions[wrist_key])
    elbow = np.asarray(positions[slots[side+"ForeArm"]])
    surface = _hand_surface(points, triangles, wrist, elbow, np.asarray(positions[slots[side+"HandMiddle4"]]))
    if surface is None:
        return None
    direction, reach, graph = surface
    chains = [[slots[side+"Hand"+name+str(i)] for i in range(1, 5)] for name in _FINGERS]
    landmarks = set(fit.get("landmarks", ()))
    groups = None
    branches = _finger_branches(reach, graph)
    if not branches:
        if not all(landmarks.issuperset(chain) for chain in chains):
            return None
        proposals, groups = _guided_hand(fit, points, surface, chains, query)
    else:
        proposals = []
        for ids, cut in branches:
            line = _centerline(points, graph, ids, direction)
            if line is None:
                return None
            pivots, tips = line
            proposals.append((pivots, tips, cut, len(ids)))
    thumb, *digits = proposals
    centers = np.asarray([row[0].mean(axis=0) for row in digits])
    origin = centers.mean(axis=0)
    forward = np.mean([p[-1] - p[0] for p, *_ in digits], axis=0)
    if np.linalg.norm(forward) <= 1.e-9:
        return None
    forward /= np.linalg.norm(forward)
    across = centers-origin
    across -= (across @ forward)[:, None]*forward
    _, size, axes = np.linalg.svd(across, full_matrices=False)
    if size[0] <= 1.e-9 or size[1] > .48*size[0]:
        return None
    thumb_offset = thumb[0].mean(axis=0)-origin
    lateral = axes[0] * np.sign(thumb_offset @ axes[0])
    scores = across @ lateral
    if thumb_offset @ lateral < .75*scores.max() or np.min(np.diff(np.sort(scores))) < .08*size[0]:
        return None
    if groups and not np.all(np.diff(scores) < 0.):
        raise ValueError("Order the guides from index to pinky across the palm.")
    palm = np.cross(forward, lateral)
    if thumb_offset @ palm < 0:
        palm *= -1
    updates, entries = {}, {}
    fingers = [digits[i] for i in np.argsort(-scores)]
    if branches:
        guided = {i: np.asarray(positions[k]) for i, k in enumerate(chains[0]) if k in landmarks}
        measured = _finger_joints(points, triangles, surface[2], fingers, wrist, forward, lateral)
        if measured is None:
            # A curled distal phalanx can aim well below the knuckles.
            # Retry from the wrist-to-web frame, preserving branch order.
            along = np.mean([line[0] for line, *_ in fingers], axis=0) - wrist
            along -= (along @ lateral)*lateral
            if along @ forward <= 0.:
                return None
            along /= np.linalg.norm(along)
            measured = _finger_joints(points, triangles, surface[2], fingers, wrist, along, lateral)
            if measured is None:
                return None
        if len(guided) < 4:
            solved = None
            if not guided:
                solved = _thumb_attachment(points, triangles, wrist, [r[0] for r in measured],
                                           thumb[0], guided, measure_pad=True)
            if solved is None:
                solved = _thumb_attachment(points, triangles, wrist, [r[0] for r in fingers],
                                           thumb[0], guided)
            if solved is None:
                return None
            thumb = (solved, *thumb[1:])
        fingers = measured
    for digit, (pivots, tips, cut, count) in zip(_FINGERS, [thumb] + fingers):
        chain = [slots[side+"Hand"+digit+str(i)] for i in range(1, 5)]
        base = fit["parents"][chain[0]]
        if base != wrist_key and fit["parents"][base] == wrist_key and base not in fit.get("landmarks", ()):
            updates[base] = (.55*wrist + .45*pivots[0]).tolist()
        for i, (key, pivot) in enumerate(zip(chain, pivots)):
            # Oblique webs can leave the first section open. Move toward the
            # next measured section only if the centre fails the interior test.
            candidates = [pivot]
            if key in fit.get("landmarks", ()):
                candidates = [positions[key]]
            elif i == 0 and digit != "Thumb":
                candidates.extend(pivot+t*(pivots[1]-pivot) for t in (.2, .4))
            for center in candidates:
                if sum(any(lo < center[a] < hi for lo, hi in query(center, a)) for a in range(3)) >= 2:
                    updates[key] = list(map(float, center))
                    break
            else:
                if key in landmarks:
                    raise ValueError(f"Place the supplied {digit} guide inside the hand.")
                return None
        fitted = np.asarray([updates[k] for k in chain])
        steps = np.diff(fitted, axis=0)
        if np.any(steps @ (fitted[-1]-fitted[0]) <= 0) or np.any(np.sum(steps[:-1]*steps[1:], axis=1) <= 0):
            if landmarks.intersection(chain):
                raise ValueError(f"Use ordered {digit} guides in the neutral pose.")
            return None
        curl = -lateral if digit == "Thumb" else palm
        entries[digit] = dict(chain=chain, tips=tips, cut=cut, count=count, curl=curl.tolist())
    if groups:
        for i, name in enumerate(_FINGERS):
            entries[name]["group"] = groups[i]
    return updates, entries


def fit_character_digits(fit, vertices, faces):
    """Fit measured finger chains in-place and return a compact portable summary."""
    result = {"hands": {}, "unresolved": []}
    fit["digits"] = result
    if fit["family"] != "biped":
        return result
    points = np.asarray(vertices, dtype=float)
    triangles = np.asarray(faces, dtype=int).reshape(-1, 3)
    query = _section_query(points[triangles], np.linalg.norm(np.ptp(points, axis=0))*1.e-9)
    for side in ("Left", "Right"):
        if not all(side+"Hand"+name+str(i) in fit["slots"] for name in _FINGERS for i in range(1, 5)):
            result["unresolved"].append(side)
            continue
        hand = _measure_hand(fit, side, points, triangles, query)
        if hand is None:
            result["unresolved"].append(side)
            continue
        updates, entries = hand
        result["hands"][side] = entries
        if any("group" in f for f in entries.values()):
            groups = {row["group"] for row in entries.values()}
            if len(groups) < len(entries):
                result.setdefault("coupled", {})[side] = [
                    [name for name, row in entries.items() if row["group"] == g]
                    for g in sorted(groups) if sum(row["group"] == g for row in entries.values()) > 1]
        fit["positions"].update(updates)
        for joint in fit["joints"]:
            if joint["name"] in updates:
                joint["position"] = updates[joint["name"]]
    return result


def _curl_groups(side, hand):
    """Exercise connected webs together. Keep separate fingers on alternating poses."""
    indexed = {}
    for i, name in enumerate(_FINGERS):
        indexed.setdefault(hand[name].get("group", i), []).append(name)
    for offset in range(min(2, len(indexed))):
        digits = [d for group in list(indexed.values())[offset::2] for d in group]
        yield "_".join([side.lower(), *(d.lower() for d in digits)]), digits


def finger_test_poses(fit):
    """Curl alternating fingers while adjacent fingers remain at rest."""
    poses = {}
    for side, hand in fit.get("digits", {}).get("hands", {}).items():
        for label, active in _curl_groups(side, hand):
            rotations = {}
            for digit in active:
                chain, curl = hand[digit]["chain"], hand[digit]["curl"]
                for start, end, angle in zip(chain, chain[1:], (16., 26., 16.)):
                    rotations[start] = _bend_towards(fit["positions"], start, end, curl, angle)
            poses[label] = {"fk": rotations}
    return poses


def thumb_test_poses(fit):
    """Exercise each independent thumb alone, curling and reaching across the palm."""
    poses = {}
    points = fit["positions"]
    for side, hand in fit.get("digits", {}).get("hands", {}).items():
        thumb = hand["Thumb"]
        group = thumb.get("group")
        if group is not None and any(f.get("group") == group for d, f in hand.items() if d != "Thumb"):
            continue
        chain = thumb["chain"]
        across = np.subtract(points[hand["Pinky"]["chain"][0]], points[chain[0]])
        for name, direction, angles in (("curl", thumb["curl"], (16., 26., 16.)),
                                        ("opposition", across, (30., 14., 8.))):
            rotations = {a: _bend_towards(points, a, b, direction, angle)
                         for a, b, angle in zip(chain, chain[1:], angles)}
            poses[side.lower()+"_thumb_"+name] = {"fk": rotations}
    return poses


def _branch_ids(reach, graph, finger):
    """Recover the measured region from its stored cut and independent tip probes."""
    cut = finger["cut"]
    active = {key for key in graph if reach[key] > cut}
    region = next((ids for ids in _components(active, graph) if finger["tips"][0] in ids), None)
    if region is None or len(region) != finger["count"]:
        raise ValueError("The hand topology changed. Refit the character before skinning.")
    return region


def _guide_weights(points, graph, hand, positions, wrist, result, locked, *, reach=None):
    """Give a shared skin strip a continuous blend of nearby digit influences."""
    from ..deformation.character_binding import _combine

    fingers = [hand[key] for key in (_FINGERS if reach is None else _FINGERS[1:])]
    chains = [finger["chain"] for finger in fingers]
    pivots = np.asarray([[positions[k] for k in chain] for chain in chains])
    ids, along, joints, spread = _guided_field(points, graph, pivots)
    votes = np.clip((along[:, :, None] - joints[:, :-1]) / (1.05*np.diff(joints)) + .5, 0., 1.)
    votes = votes*votes*(3.-2.*votes)
    if reach is not None:
        # Across the palm share the surrounding knuckles. Past the measured
        # web, smoothly restrict each surface branch to its own hinges.
        labels = {node: i for i, node in enumerate(ids)}
        for i, finger in enumerate(fingers):
            branch = _branch_ids(reach, graph, finger)
            local = [labels[k] for k in branch]
            t = np.clip((reach[branch]-finger["cut"])/(.22*joints[i, -1]), 0., 1.)
            t = t*t*(3.-2.*t)
            spread[local] *= 1.-t[:, None]
            spread[local, i] += t
    bands = -np.diff(votes, axis=2, prepend=1., append=0.) * spread[:, :, None]
    for index, weights in zip(ids, bands):
        # A wrist-only vote is still a measured result. Retaining the old
        # distance weights here leaves finger drivers beneath the thumb web.
        if not weights.sum():
            continue
        proposal = {wrist: float(weights[:, 0].sum())}
        for chain, row in zip(chains, weights):
            proposal.update({k: float(w) for k, w in zip(chain, row[1:]) if w > 0.})
        result[index] = _combine(result[index], proposal, locked)


def _thumb_region(points, graph, ids, length):
    """Fade the thumb into the thenar pad across the measured web."""
    from heapq import heapify, heappop, heappush

    inside = set(ids)
    border = [v for v in ids if graph[v] - inside]
    if not border:
        return ids, np.ones(len(ids))
    # At the web the thumb is already well past its first hinge.
    # Blend on both sides of the web over a scale set by thumb length.
    band = .45*length
    distance = {v: 0. for v in border}
    queue = [(0., v) for v in border]
    heapify(queue)
    # Outside the detached branch, walk the surface so neighboring fingers
    # and a nearby garment never acquire weight across an air gap.
    while queue:
        cost, v = heappop(queue)
        if cost > distance[v]:
            continue
        for k in graph[v] - inside:
            r = cost + np.linalg.norm(points[v]-points[k])
            if r < distance.get(k, 1.05*band):
                distance[k] = r
                heappush(queue, (r, k))
    region = np.asarray(sorted(inside.union(distance)))
    # The surface distance limits support around folds. Use physical
    # distance within the patch so nonuniform triangles and diagonals
    # do not create sharp changes in the middle of the transition.
    chord = np.empty(len(region))
    for start in range(0, len(region), 128):
        group = region[start:start+128]
        offsets = points[group, None]-points[border]
        chord[start:start+128] = np.sqrt(np.einsum("ijk,ijk->ij", offsets, offsets).min(axis=1))
    path = np.array([distance.get(v, 0.) for v in region])
    # Permit at most five percent extra travel for tessellation detours.
    outside = np.maximum(chord, path - .05*band)
    signed = np.where(np.isin(region, ids), chord, -outside)
    t = (.5 + signed/(2*band)).clip(0., 1.)
    return region, t*t*(3.-2.*t)


def refine_digit_weights(fit, vertices, faces, rows, locked):
    """Keep wrist support at the web and blend only adjacent phalanx influences."""
    from ..deformation.character_binding import _combine

    points = np.asarray(vertices, dtype=float)
    triangles = np.asarray(faces, dtype=int).reshape(-1, 3)
    positions, slots = fit["positions"], fit["slots"]
    result = list(rows)
    for side, hand in fit.get("digits", {}).get("hands", {}).items():
        wrist = slots[side+"Hand"]
        surface = _hand_surface(points, triangles, np.asarray(positions[wrist]),
                                np.asarray(positions[slots[side+"ForeArm"]]),
                                np.asarray(positions[slots[side+"HandMiddle4"]]))
        if surface is None:
            raise ValueError("The hand is missing. Refit the character before skinning.")
        _, reach, graph = surface
        if "group" in hand["Thumb"]:
            _guide_weights(points, graph, hand, positions, wrist, result, locked)
            continue
        # Only the connected hand can share metacarpal weights. Exclude
        # adjacent shells or accessories inside the wrist search radius.
        thumb = hand["Thumb"]
        connected = next((row for row in _components(set(graph), graph) if thumb["tips"][0] in row), None)
        if connected is None:
            raise ValueError("The hand topology changed. Refit the character before skinning.")
        graph = {v: graph[v] for v in connected}
        # Fold any residual finger weight above the wrist back into the
        # hand. A curl must not displace the forearm near a bending elbow.
        drivers = {k for entry in hand.values() for k in entry["chain"][:-1]}
        touched = set(graph)
        for index, row in enumerate(result):
            if index in touched or drivers.isdisjoint(row):
                continue
            proposal = {key: w for key, w in row.items() if key not in drivers}
            proposal[wrist] = proposal.get(wrist, 0.) + sum(w for k, w in row.items() if k in drivers)
            result[index] = _combine(row, proposal, locked)
        # The connected hand starts at the wrist. Clear proximity-only
        # digit influences even where the web has no long-finger support.
        for index in graph:
            result[index] = _combine(rows[index], {wrist: 1.}, locked)
        _guide_weights(points, graph, hand, positions, wrist, result, locked, reach=reach)
        chain = thumb["chain"]
        pivots = np.asarray([positions[k] for k in chain])
        direction = pivots[-1] - pivots[0]
        length = np.linalg.norm(direction)
        direction /= length
        ids, coverage = _thumb_region(points, graph, _branch_ids(reach, graph, thumb), length)
        # A short exposed thumb can end inside the web blend. Preserve
        # its smooth profile but finish the fade at the measured cap.
        floor = coverage[np.isin(ids, thumb["tips"])].min()
        if floor > .5:
            coverage = np.minimum(coverage/floor, 1.)
            # Spread proximal rotation into the pad. A linear ramp here
            # leaves a narrow high-strain seam during thumb opposition.
            coverage *= 1.5 - .5*coverage
        along = (points[ids]-pivots[0]) @ direction
        joints = (pivots-pivots[0]) @ direction
        if np.any(np.diff(joints) <= 0):
            raise ValueError("Overlapping thumb joints. Check the fitted landmarks.")
        widths = 1.05*np.diff(joints)
        votes = np.clip((along[:, None] - joints[:-1])/widths + .5, 0., 1.)
        votes = votes*votes*(3-2*votes) * coverage[:, None]
        bands = -np.diff(votes, axis=1, prepend=1., append=0.)
        for index, weights in zip(ids, bands):
            # Retain the index/palm blend where the thenar pad tapers out.
            proposal = {k: w*weights[0] for k, w in result[index].items() if w > 0.}
            for key, weight in zip(chain, weights[1:]):
                if weight > 0.:
                    proposal[key] = proposal.get(key, 0.) + float(weight)
            result[index] = _combine(rows[index], proposal, locked)
    return result


def check_finger_motion(fit, bind, posed, pose_name, solution, report):
    """Check the actual tip samples against rigid distal motion and idle neighbours."""
    for side, hand in fit.get("digits", {}).get("hands", {}).items():
        active = dict(_curl_groups(side, hand)).get(pose_name)
        if pose_name in (side.lower()+"_thumb_curl", side.lower()+"_thumb_opposition"):
            active = ["Thumb"]
        if not active:
            continue
        measurements = {}
        for name, finger in hand.items():
            ids = finger["tips"]
            source = np.asarray(bind)[ids]
            delta = np.asarray(posed)[ids] - source
            chain = finger["chain"]
            transform = np.asarray(solution["matrices"][chain[-2]]).reshape(4, 4)
            expected = source @ transform[:3, :3] + transform[3, :3] - source
            reach = np.linalg.norm(np.subtract(fit["positions"][chain[-1]], fit["positions"][chain[0]]))
            scale = float(reach)*len(ids)**.5
            movement = float(np.linalg.norm(delta)/scale)
            distance = float(np.linalg.norm(expected))
            target = name in active
            deviation = float(np.linalg.norm(delta-expected)/max(distance, .05*scale))
            measurements[name] = dict(active=target, relative_movement=movement, relative_error=deviation)
            if target and (distance < .05*scale or deviation > .35):
                report["issues"].append(name.lower()+"_motion_mismatch")
            elif not target and movement > .05:
                report["issues"].append(name.lower()+"_moved_unexpectedly")
        report["finger_motion"] = measurements

