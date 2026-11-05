"""Cached deterministic 2D blend-space topology and barycentric sampling.

No optional scientific dependency is required by editor or scripting hosts.
Outside the convex hull, sampling projects onto its nearest edge.
"""
from __future__ import annotations
from collections import Counter
from functools import lru_cache
import math
from typing import Any, Mapping, Sequence

Point = tuple[float, float]
Triangle = tuple[int, int, int]
_EPS = 1e-10


def _area(a: Point, b: Point, c: Point) -> float:
    return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])


def _circle_contains(a: Point, b: Point, c: Point, p: Point) -> bool:
    ax, ay = a[0]-p[0], a[1]-p[1]
    bx, by = b[0]-p[0], b[1]-p[1]
    cx, cy = c[0]-p[0], c[1]-p[1]
    determinant = ((ax*ax+ay*ay)*(bx*cy-by*cx)
                   -(bx*bx+by*by)*(ax*cy-ay*cx)
                   +(cx*cx+cy*cy)*(ax*by-ay*bx))
    return determinant > _EPS if _area(a,b,c) > 0 else determinant < -_EPS


@lru_cache(maxsize=128)
def _topology(points: tuple[Point, ...]) -> tuple[tuple[Triangle, ...], tuple[tuple[int, int], ...]]:
    # Coordinates are uniformly scaled by the caller, keeping predicates stable.
    count = len(points)
    vertices = points + ((-32., -16.), (32., -16.), (0., 32.))
    triangles = [(count, count+1, count+2)]
    for index, point in enumerate(points):
        bad = [t for t in triangles if _circle_contains(*(vertices[i] for i in t), point)]
        edges = Counter(tuple(sorted(edge)) for t in bad for edge in ((t[0],t[1]),(t[1],t[2]),(t[2],t[0])))
        triangles = [t for t in triangles if t not in bad]
        for edge, uses in sorted(edges.items()):
            if uses == 1 and abs(_area(vertices[edge[0]], vertices[edge[1]], point)) > _EPS:
                triangles.append((edge[0], edge[1], index))
    triangles = sorted(t for t in triangles if all(i < count for i in t))
    edges = Counter(tuple(sorted(edge)) for t in triangles for edge in ((t[0],t[1]),(t[1],t[2]),(t[2],t[0])))
    if triangles:
        boundary = tuple(sorted(edge for edge, uses in edges.items() if uses == 1))
    else:
        # Two samples or a collinear layout: interpolate along the authored line.
        axis = 0 if max(p[0] for p in points)-min(p[0] for p in points) >= max(p[1] for p in points)-min(p[1] for p in points) else 1
        order = sorted(range(count), key=lambda i: (points[i][axis], points[i]))
        boundary = tuple(zip(order, order[1:]))
    return tuple(triangles), boundary


def _weights(points: tuple[Point, ...], query: Point) -> dict[int, float]:
    for index, point in enumerate(points):
        if math.hypot(point[0]-query[0], point[1]-query[1]) <= _EPS:
            return {index: 1.0}
    triangles, boundary = _topology(points)
    for a,b,c in triangles:
        area = _area(points[a],points[b],points[c])
        wa = _area(query,points[b],points[c])/area
        wb = _area(points[a],query,points[c])/area
        wc = 1-wa-wb
        if min(wa,wb,wc) >= -_EPS:
            return {i:max(0.,w) for i,w in ((a,wa),(b,wb),(c,wc))}
    best = None
    for a,b in boundary:
        dx,dy = points[b][0]-points[a][0],points[b][1]-points[a][1]
        alpha = max(0.,min(1.,((query[0]-points[a][0])*dx+(query[1]-points[a][1])*dy)/(dx*dx+dy*dy)))
        distance = (query[0]-points[a][0]-alpha*dx)**2+(query[1]-points[a][1]-alpha*dy)**2
        candidate = (distance,a,b,alpha)
        if best is None or candidate < best:
            best = candidate
    if best is None:
        return {0:1.0}
    _,a,b,alpha = best
    return {a:1-alpha,b:alpha}


def evaluate_2d_samples(samples: Sequence[Mapping[str, Any]], *, x: float, y: float) -> dict[str, float]:
    """Sample a deterministic triangulation; duplicate positions share weight."""
    query = (float(x),float(y))
    if not all(math.isfinite(v) for v in query):
        raise ValueError("Blend-space query must be finite")
    grouped: dict[Point, list[str]] = {}
    for index, sample in enumerate(samples):
        position = sample.get("position") or ()
        if len(position) != 2:
            continue
        point = (float(position[0]),float(position[1]))
        if not all(math.isfinite(v) for v in point):
            raise ValueError("Blend-space samples must be finite")
        key = str(sample.get("id") or sample.get("clip_asset_id") or f"sample_{index}")
        grouped.setdefault(point,[]).append(key)
    if not grouped:
        return {}
    authored = tuple(sorted(grouped))
    origin = authored[0]
    scale = max(max(p[0] for p in authored)-min(p[0] for p in authored),
                max(p[1] for p in authored)-min(p[1] for p in authored),1e-12)
    points = tuple(((p[0]-origin[0])/scale,(p[1]-origin[1])/scale) for p in authored)
    weights = _weights(points,((query[0]-origin[0])/scale,(query[1]-origin[1])/scale))
    result: dict[str,float] = {}
    for index, weight in weights.items():
        keys = grouped[authored[index]]
        for key in keys:
            if weight > _EPS:
                result[key] = result.get(key,0.)+weight/len(keys)
    total = sum(result.values())
    return {key:weight/total for key,weight in result.items()} if total else {}
