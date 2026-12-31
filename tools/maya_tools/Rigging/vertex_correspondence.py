"""Recover verified studio vertex indices from polygon adjacency, without editing Maya.

A reference stores a permutation of indices only. A graph traversal proposes a
bijection. The original indexed digest must then agree on every polygon loop.
"""
from __future__ import annotations

from collections import Counter, deque
import json
import math
from pathlib import Path

from .joint_placement_topology import connectivity_fingerprint


ORDER_DIRECTORY = Path(__file__).resolve().parent / "joint_placement_reference_atlas" / "vertex_orders"


def _unique_edge(neighbors):
    """Refine local neighborhoods until a directed edge is distinguishable."""
    colors = list(map(len, neighbors))
    for _ in range(8):
        signatures = [(colors[i], *sorted(colors[j] for j in row))
                      for i, row in enumerate(neighbors)]
        labels = {s: i for i, s in enumerate(sorted(set(signatures)))}
        refined = [labels[s] for s in signatures]
        counts = Counter((refined[i], refined[j]) for i, row in enumerate(neighbors)
                         for j in row if refined[i] < refined[j])
        seed = min((pair for pair, count in counts.items() if count == 1), default=None)
        if seed is not None:
            return next((i, j) for i, row in enumerate(neighbors) if refined[i] == seed[0]
                        for j in row if refined[j] == seed[1])
        if len(labels) == len(set(colors)):
            break
        colors = refined
    return None


def _walk(counts, indices, positions):
    """Enumerate a closed, consistently wound component from a unique edge."""
    neighbors = [set() for _ in positions]
    faces = {}
    cursor = 0
    volume = 0.0
    for count in counts:
        face = tuple(indices[cursor:cursor + count])
        cursor += count
        if (count < 3 or len(set(face)) != count
                or min(face) < 0 or max(face) >= len(positions)):
            return None
        for i, b in enumerate(face):
            a = face[i - 1]
            if (a, b) in faces:
                return None
            faces[a, b] = face
            neighbors[a].add(b)
        # Winding determines which side of a midline edge to visit first.
        # Signed volume restores that choice after global winding reversal.
        x, y, z = positions[face[0]]
        for k in range(2, count):
            u, v, w = positions[face[k - 1]]
            s, t, r = positions[face[k]]
            volume += x * (v*r - w*t) + y * (w*s - u*r) + z * (u*t - v*s)
    if (cursor != len(indices) or not math.isfinite(volume) or volume == 0
            or any((b, a) not in faces for a, b in faces)):
        return None
    edge = _unique_edge(neighbors)
    if edge is None:
        return None
    if volume < 0:
        faces = {(b, a): face[::-1] for (a, b), face in faces.items()}
    queue = deque([edge])
    visited = set()
    order = {}
    while queue:
        a, b = queue.popleft()
        face = faces[a, b]
        if face in visited:
            continue
        visited.add(face)
        start = face.index(a)
        loop = face[start:] + face[:start]
        for i, vertex in enumerate(loop):
            order[vertex] = None
            queue.append((vertex, loop[i - 1]))
    if len(visited) != len(counts) or len(order) != len(positions):
        return None
    return list(order)


def capture_vertex_order(counts, indices, positions, approved_signature):
    """Build an index-only atlas record from a verified reference mesh."""
    if connectivity_fingerprint(len(positions), counts, indices) != approved_signature:
        raise ValueError("Reference connectivity is different from the approved mesh.")
    order = _walk(counts, indices, positions)
    if order is None:
        raise ValueError("No unambiguous traversal for this surface.")
    return {"schema_version": 1, "signature": approved_signature, "order": order}


def recover_vertex_order(counts, indices, positions, record):
    """Return atlas-to-live indices only after validating the entire graph."""
    n = len(positions)
    signature = record.get("signature") or {}
    order = record.get("order")
    if (record.get("schema_version") != 1 or not isinstance(order, list)
            or signature.get("vertex_count") != n or signature.get("face_count") != len(counts)
            or len(order) != n or any(type(i) is not int for i in order)
            or sorted(order) != list(range(n))):
        return None
    live = _walk(counts, indices, positions)
    if live is None:
        return None
    atlas_to_live, live_to_atlas = [0] * n, [0] * n
    for original, current in zip(order, live):
        atlas_to_live[original] = current
        live_to_atlas[current] = original
    mapped = [live_to_atlas[i] for i in indices]
    if connectivity_fingerprint(n, counts, mapped) != signature:
        return None
    return atlas_to_live


def mesh_vertex_order(mesh, actual, approved):
    """Try only records belonging to approved signatures with the same counts."""
    import maya.api.OpenMaya as om

    matches = []
    for digest in sorted(set(approved)):
        if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            continue
        path = ORDER_DIRECTORY / (digest + ".json")
        if path.is_file():
            matches.append((digest, path))
    if not matches:
        return actual, None
    selection = om.MSelectionList()
    selection.add(mesh)
    dag = selection.getDagPath(0)
    if not dag.hasFn(om.MFn.kMesh):
        import maya.cmds as cmds
        shapes = cmds.listRelatives(mesh, shapes=True, noIntermediate=True, type="mesh", fullPath=True) or []
        if len(shapes) != 1:
            return actual, None
        selection.add(shapes[0])
        dag = selection.getDagPath(1)
    fn = om.MFnMesh(dag)
    counts, indices = map(list, fn.getVertices())
    points = fn.getPoints(om.MSpace.kObject)
    positions = [(p.x, p.y, p.z) for p in points]
    verified = []
    for digest, path in matches:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        if not isinstance(record, dict) or record.get("signature") != dict(actual, connectivity_sha256=digest):
            continue
        order = recover_vertex_order(counts, indices, positions, record)
        if order is not None:
            verified.append((record["signature"], order))
    # A bilateral swap can preserve every undirected polygon cycle, even
    # with the original indexed digest. Check the oriented traversal for
    # registered surfaces in both paths and elide only the identity map.
    if len(verified) == 1:
        signature, order = verified[0]
        return signature, None if all(i == j for i, j in enumerate(order)) else order
    if any(digest == actual["connectivity_sha256"] for digest, _ in matches):
        # A known order record failed verification. Suppress the indexed path
        # without changing the raw mesh/skin signature.
        return dict(actual, connectivity_sha256=None), None
    return actual, None
