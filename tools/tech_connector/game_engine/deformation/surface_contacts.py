"""Topology-aware triangle crossings on native and imported character meshes.

Pairs use stable triangle IDs. Contact along a boundary alone is allowed.
The broad phase only rejects disjoint boxes. The narrow phase tests both
face normals, all edge cross products and in-plane axes for coplanar faces.
"""
from __future__ import annotations

import numpy as np


def _boxes(triangles):
    """Build a balanced hierarchy of bounding boxes around spatially sorted faces."""
    lo, hi = triangles.min(axis=1), triangles.max(axis=1)
    middle = (lo + hi) * .5
    # Interleave centroid coordinates into a spatial ordering. Long thin
    # triangles still have their full bounds in every level of the tree.
    ranges = np.ptp(middle, axis=0)
    scale = np.divide(1023., ranges, out=np.zeros(3), where=ranges > 0.)
    xyz = ((middle - middle.min(axis=0)) * scale).astype(np.uint32)
    code = np.zeros(len(lo), dtype=np.uint32)
    for i in range(10):
        for axis in range(3):
            code |= ((xyz[:, axis] >> i) & 1) << (3*i + axis)
    order = np.argsort(code, kind="stable")
    lo, hi = lo[order], hi[order]
    levels = [(lo, hi)]
    while len(lo) > 1:
        lo = np.minimum.reduceat(lo, np.arange(0, len(lo), 2))
        hi = np.maximum.reduceat(hi, np.arange(0, len(hi), 2))
        levels.append((lo, hi))
    return order, levels


def _candidates(first, second, same):
    left, a = first
    right, b = second
    i = j = np.zeros(1, dtype=np.intp)
    for depth in reversed(range(max(len(a), len(b))-1)):
        if depth < len(a)-1:
            i, j = (i[:, None]*2 + [0, 1]).ravel(), np.repeat(j, 2)
        if depth < len(b)-1:
            i, j = np.repeat(i, 2), (j[:, None]*2 + [0, 1]).ravel()
        lo, hi = a[min(depth, len(a)-1)]
        other_lo, other_hi = b[min(depth, len(b)-1)]
        keep = (i < len(lo)) & (j < len(other_lo))
        if same:
            keep &= i <= j if depth else i < j
        i, j = i[keep], j[keep]
        for axis in range(3):
            keep = (lo[i, axis] <= other_hi[j, axis]) & (other_lo[j, axis] <= hi[i, axis])
            i, j = i[keep], j[keep]
    return left[i], right[j]


def _dot(a, b):
    return np.einsum("ij,ij->i", a, b)


def _crossing(a, b):
    """Return positive-area coplanar overlaps or a proper transverse intersection."""
    ae = np.roll(a, -1, axis=1)-a
    be = np.roll(b, -1, axis=1)-b
    an = np.cross(ae[:, 0], ae[:, 1])
    bn = np.cross(be[:, 0], be[:, 1])
    length = np.maximum(np.abs(ae).max(axis=(1, 2)), np.abs(be).max(axis=(1, 2)))
    epsilon = 1.e-10*length
    valid = (_dot(an, an) > 0) & (_dot(bn, bn) > 0)
    # Center on the first corner for meshes far from the origin.
    origin = a[:, :1]
    a, b = a-origin, b-origin
    plane = np.einsum("nij,nj->ni", b, an)
    coplanar = np.abs(plane).max(axis=1) <= epsilon*np.sqrt(_dot(an, an))

    def overlap(axis):
        p = np.einsum("nij,nj->ni", a, axis)
        q = np.einsum("nij,nj->ni", b, axis)
        mag = np.sqrt(_dot(axis, axis))
        tolerance = epsilon*mag
        return ((mag == 0) | ((p.max(1)-q.min(1) > tolerance) &
                               (q.max(1)-p.min(1) > tolerance)))

    valid &= coplanar | (overlap(an) & overlap(bn))
    for x in ae.transpose(1, 0, 2):
        for y in be.transpose(1, 0, 2):
            valid &= coplanar | overlap(np.cross(x, y))
    if coplanar.any():
        for edge in np.concatenate((ae, be), axis=1).transpose(1, 0, 2):
            valid &= ~coplanar | overlap(np.cross(an, edge))
    return valid


def _geometry(points, faces):
    xyz, ids = np.asarray(points, dtype=float), np.asarray(faces)
    if (xyz.ndim != 2 or xyz.shape[1] != 3 or not np.isfinite(xyz).all()
            or ids.ndim != 2 or ids.shape[1] != 3 or not len(ids)
            or ids.dtype.kind not in "iu" or ids.min() < 0 or ids.max() >= len(xyz)):
        raise ValueError("Use finite positions and valid triangle vertex IDs.")
    return xyz[ids], ids


def crossing_pairs(points, faces, *, other=None):
    """Find non-neighbor self crossings or intersections with another (points, faces) mesh."""
    a, ids = _geometry(points, faces)
    if other is None and len(ids) < 2:
        return set()
    b = a if other is None else _geometry(*other)[0]
    tree = _boxes(a)
    i, j = _candidates(tree, tree if other is None else _boxes(b), other is None)
    if other is None:
        for x in range(3):
            for y in range(3):
                distinct = ids[i, x] != ids[j, y]
                i, j = i[distinct], j[distinct]
        i, j = np.minimum(i, j), np.maximum(i, j)
    hits = set()
    for start in range(0, len(i), 8192):
        first, second = i[start:start+8192], j[start:start+8192]
        hit = _crossing(a[first], b[second])
        hits.update(zip(first[hit].tolist(), second[hit].tolist()))
    return hits


def crossing_report(points, faces, baseline):
    current = crossing_pairs(points, faces)
    new = sorted(current - baseline)
    affected = np.unique(np.asarray(faces)[np.asarray(new, dtype=np.intp)]).tolist() if new else []
    return dict(existing_pairs=len(baseline), current_pairs=len(current), new_pairs=len(new),
                affected_vertices=affected, triangle_pairs=[list(pair) for pair in new])
