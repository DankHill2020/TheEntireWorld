"""Host-independent Joint Placer cross sections in a common Cartesian frame.

Triangle queries are batched NumPy operations. Importing this module to use the
Maya ray-hit helpers needs neither NumPy nor an application runtime.
"""
from __future__ import annotations

import math
from statistics import median
from typing import Dict, Iterable, List, Optional, Tuple


def _solve_linear_system_4x4(matrix, vector) -> Optional[List[float]]:
    augmented = [
        [float(value) for value in row] + [float(vector[index])]
        for index, row in enumerate(matrix)
    ]
    for column in range(4):
        pivot = max(range(column, 4), key=lambda row: abs(augmented[row][column]))
        if abs(augmented[pivot][column]) <= 1.0e-12:
            return None
        augmented[column], augmented[pivot] = augmented[pivot], augmented[column]
        divisor = augmented[column][column]
        augmented[column] = [value / divisor for value in augmented[column]]
        for row in range(4):
            if row == column:
                continue
            factor = augmented[row][column]
            augmented[row] = [
                augmented[row][index] - factor * augmented[column][index]
                for index in range(5)
            ]
    return [augmented[index][4] for index in range(4)]


def fit_eye_sphere(points):
    """Estimate center, radius and relative radial error for one globe shell.

    Center and scale before fitting |p|² = 2 c·p + r² - |c|². Refit without
    isolated radial outliers (e.g. corneal tips) only when the retained shell
    still encloses the center. No host or NumPy dependency is required.
    """
    points = [tuple(map(float, p)) for p in points]
    if len(points) < 4 or any(len(p) != 3 or not all(map(math.isfinite, p)) for p in points):
        return None
    bounds = [(min(col), max(col)) for col in zip(*points)]
    origin = tuple((low + high) * .5 for low, high in bounds)
    scale = max(high - low for low, high in bounds)
    if not scale or min(high - low for low, high in bounds) < .6 * scale:
        return None
    samples = [tuple((x - offset) / scale for x, offset in zip(p, origin)) for p in points]

    def solve(rows):
        normal = [[0.0] * 4 for _ in range(4)]
        rhs = [0.0] * 4
        for x, y, z in rows:
            row = (2 * x, 2 * y, 2 * z, 1.0)
            squared = x*x + y*y + z*z
            for i, a in enumerate(row):
                rhs[i] += a * squared
                for j, b in enumerate(row):
                    normal[i][j] += a * b
        solution = _solve_linear_system_4x4(normal, rhs)
        if solution is None:
            return None
        center = tuple(solution[:3])
        if any(not min(col) < value < max(col) for col, value in zip(zip(*rows), center)):
            return None
        return center

    center = solve(samples)
    if center is None:
        return None
    distances = [math.dist(p, center) for p in samples]
    radius = median(distances)
    errors = [abs(d - radius) for d in distances]
    # Three robust standard deviations, with a floor for float32 mesh noise.
    cutoff = max(3 * 1.4826 * median(errors), 1e-6)
    inliers = [p for p, error in zip(samples, errors) if error <= cutoff]
    if len(samples) > len(inliers) >= max(4, len(samples) * .75):
        center = solve(inliers) or center
        distances = [math.dist(p, center) for p in samples]
        radius = median(distances)
    if not radius:
        return None
    error = median(abs(d - radius) for d in distances) / radius
    return tuple(offset + x * scale for offset, x in zip(origin, center)), radius * scale, error


def transfer_surface_landmark(point, source, target, triangles):
    """Transfer a signed normal depth on an indexed local surface patch.

    The orthogonal footprint must lie *inside* a corresponding triangle.
    Clamping to an edge would erase a tangential offset. A folded patch
    cannot use a remote face when a nearer vertex already bounds the error.
    Scale depth by the geometric mean of the two tangential stretch factors.
    """
    from .surface_attachment_service import _cross, _subtract

    def dot(a, b):
        return sum(x * y for x, y in zip(a, b))

    best = None
    if not source:
        return None
    closest = min(source.values(), key=lambda p: math.dist(point, p))
    # A marker farther from the surface than the captured neighbourhood
    # extends has no evidence for a local depth transfer.
    extent = max(math.dist(closest, p) for p in source.values())
    limit = min(math.dist(point, closest), extent)
    for a, b, c in triangles:
        u, v = _subtract(source[b], source[a]), _subtract(source[c], source[a])
        normal = _cross(u, v)
        area = math.hypot(*normal)
        if area <= 1e-10 * max(dot(u, u), dot(v, v)):
            continue
        delta = _subtract(point, source[a])
        depth = dot(delta, normal) / area
        if abs(depth) > limit + math.sqrt(area) * 1e-10:
            continue
        s = dot(_cross(delta, v), normal) / (area * area)
        t = dot(_cross(u, delta), normal) / (area * area)
        if min(1.0 - s - t, s, t) < -1e-9:
            continue
        x, y = _subtract(target[b], target[a]), _subtract(target[c], target[a])
        mapped_normal = _cross(x, y)
        mapped_area = math.hypot(*mapped_normal)
        if mapped_area <= 1e-10 * max(dot(x, x), dot(y, y)):
            continue
        # Both normals use the *same ordered IDs* even if face winding differs.
        offset = depth * math.sqrt(mapped_area / area) / mapped_area
        candidate = tuple(target[a][i] + s*x[i] + t*y[i] + mapped_normal[i]*offset
                          for i in range(3))
        if all(map(math.isfinite, candidate)):
            best = candidate
            limit = abs(depth)
    return best


def _deduplicate_sorted(values: Iterable[float], tolerance: float) -> List[float]:
    result = []
    for value in sorted(float(item) for item in values):
        if not result or abs(value - result[-1]) > tolerance:
            result.append(value)
    return result


def _pair_intersection_intervals(values: Iterable[float], tolerance: float) -> List[Tuple[float, float]]:
    """Pair ordered surface crossings into solid intervals for a closed mesh."""
    crossings = _deduplicate_sorted(values, tolerance)
    return [
        (crossings[index], crossings[index + 1])
        for index in range(0, len(crossings) - 1, 2)
        if crossings[index + 1] - crossings[index] > tolerance
    ]


def _choose_interval(
    intervals: Iterable[Tuple[float, float]],
    preferred_value: float,
) -> Optional[Tuple[float, float]]:
    intervals = list(intervals)
    if not intervals:
        return None
    containing = [item for item in intervals if item[0] <= preferred_value <= item[1]]
    choices = containing or intervals
    return min(choices, key=lambda item: abs(((item[0] + item[1]) * 0.5) - preferred_value))


def _closed_surface(vertices, faces):
    """Accept triangle lists, flat index buffers and convex polygon faces."""
    import numpy as np

    points = np.asarray(vertices, dtype=float)
    if (points.ndim != 2 or points.shape[1] != 3 or len(points) < 4
            or not np.all(np.isfinite(points))):
        raise ValueError("Supply finite XYZ vertices for a closed surface.")
    if faces is None or not len(faces):
        raise ValueError("Surface fitting needs closed mesh faces.")
    if np.isscalar(faces[0]):
        if len(faces) % 3:
            raise ValueError("The triangle index buffer is incomplete.")
        faces = np.asarray(faces).reshape(-1, 3)
    if all(len(row) == 3 for row in faces):
        indices = np.asarray(faces)
    else:
        if any(len(row) < 3 for row in faces):
            raise ValueError("Each face must have at least three vertices.")
        indices = np.asarray([(row[0], row[i], row[i+1])
                              for row in faces for i in range(1, len(row)-1)])
    if (indices.ndim != 2 or indices.dtype.kind not in "iu"
            or indices.min() < 0 or indices.max() >= len(points)):
        raise ValueError("Faces must use valid zero-based vertex indices.")
    edges = np.sort(indices[:, ((0, 1), (1, 2), (2, 0))].reshape(-1, 2), axis=1)
    # Packing avoids sorting an object-like pair per directed triangle edge.
    edge_ids = edges[:, 0].astype(np.uint64) * len(points) + edges[:, 1].astype(np.uint64)
    if not np.all(np.unique(edge_ids, return_counts=True)[1] == 2):
        raise ValueError("Fit requires closed manifold components. Repair open edges or select bounds mode.")
    triangles = points[indices]
    lower = triangles.min(axis=(0, 1))
    extent = triangles.max(axis=(0, 1)) - lower
    tolerance = float(np.linalg.norm(extent)) * 1e-8
    normal = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    if np.any(extent <= tolerance) or np.any(np.linalg.norm(normal, axis=1) <= tolerance**2):
        raise ValueError("Remove degenerate faces before fitting.")
    return triangles, lower, extent, tolerance


def _section_query(triangles, tolerance):
    """Prune projected bounds before barycentric interpolation of crossings."""
    import numpy as np

    minimum, maximum = triangles.min(axis=1), triangles.max(axis=1)

    def sections(point, axis):
        u, v = (axis + 1) % 3, (axis + 2) % 3
        candidate = triangles[
            (minimum[:, u] <= point[u]) & (maximum[:, u] >= point[u]) &
            (minimum[:, v] <= point[v]) & (maximum[:, v] >= point[v])
        ]
        base = candidate[:, 0]
        a, b = candidate[:, 1] - base, candidate[:, 2] - base
        det = a[:, u] * b[:, v] - b[:, u] * a[:, v]
        valid = np.abs(det) > tolerance**2
        base, a, b, det = base[valid], a[valid], b[valid], det[valid]
        du, dv = point[u] - base[:, u], point[v] - base[:, v]
        x = (du * b[:, v] - dv * b[:, u]) / det
        y = (dv * a[:, u] - du * a[:, v]) / det
        hit = (x >= -1e-9) & (y >= -1e-9) & (x+y <= 1+1e-9)
        values = (base[:, axis] + x * a[:, axis] + y * b[:, axis])[hit]
        crossings = _deduplicate_sorted(values, tolerance)
        if len(crossings) % 2:
            return []
        return _pair_intersection_intervals(crossings, tolerance)
    return sections


def _validated_points(points):
    import numpy as np

    result = {}
    for key, value in points.items():
        point = np.asarray(value, dtype=float)
        if point.shape != (3,) or not np.all(np.isfinite(point)):
            raise ValueError(f"{key} requires three finite coordinates.")
        result[key] = point
    return result


def slots_to_fit(source, selected_slots=None, locked_slots=()):
    if isinstance(selected_slots, str) or isinstance(locked_slots, str):
        raise ValueError("Supply slot lists, not individual strings.")
    selected = set(source if selected_slots is None else selected_slots)
    locked = set(locked_slots)
    if (selected | locked) - source.keys():
        raise ValueError("Selected or locked slots are missing from the character definition.")
    if not selected - locked:
        raise ValueError("No unlocked joints were selected.")
    return selected - locked


def fit_joint_positions(source, vertices, triangles, *, parents=None,
                        selected_slots=None, locked_slots=(), landmark_points=None):
    """Fit an existing skeleton to closed geometry, keeping its longitudinal landmarks.

    Inputs share a world frame. Off-axis sections use the closest occupied
    interval, so the empty space between limbs is not a joint center. Exact
    landmark overrides must be interior. Preserved slots stay in world space.
    """
    import numpy as np

    if not source:
        raise ValueError("Supply a mapped reference skeleton.")
    points = _validated_points(source)
    active = slots_to_fit(points, selected_slots, locked_slots)
    landmarks = _validated_points(landmark_points or {})
    if landmarks.keys() - active:
        raise ValueError("Landmarks must refer to selected, unlocked joints.")
    parents = parents or {}
    children = {}
    for child, parent in parents.items():
        if not parent:
            continue
        if parent not in points or child not in points or parent == child:
            raise ValueError("Invalid parent in reference skeleton.")
        children.setdefault(parent, []).append(child)
    checked = set()
    for start in parents:
        cursor = start
        path = set()
        while cursor and cursor not in checked:
            if cursor in path:
                raise ValueError("The reference skeleton contains a parent cycle.")
            path.add(cursor)
            cursor = parents.get(cursor)
        checked.update(path)
    surface, minimum, extent, tolerance = _closed_surface(vertices, triangles)
    query = _section_query(surface, tolerance)
    original = np.asarray(list(points.values()))
    span = np.ptp(original, axis=0)
    center = (original.max(axis=0) + original.min(axis=0)) * 0.5
    positions = {slot: value.tolist() for slot, value in points.items()}
    evidence = {}
    for slot, reference in points.items():
        if slot not in active:
            continue
        # Inset the ends from the silhouette, then use transverse sections
        # rather than snapping the entire limb to its longitudinal midpoint.
        offset = np.divide(reference - center, span, out=np.zeros(3), where=span > 0)
        point = minimum + extent * (0.5 + 0.9 * offset)
        parent = parents.get(slot)
        child = children.get(slot, [])
        neighbor = parent or (child[0] if len(child) == 1 else None)
        along = int(np.argmax(np.abs(reference - points[neighbor]))) if neighbor else 1
        if slot in landmarks:
            point = landmarks[slot]
        else:
            for axis in range(3):
                if axis != along:
                    interval = _choose_interval(query(point, axis), point[axis])
                    if interval:
                        point[axis] = sum(interval) * 0.5
        clearance = []
        for axis in range(3):
            region = _choose_interval(query(point, axis), point[axis])
            if region:
                clearance.append(min(point[axis] - region[0], region[1] - point[axis]))
        if len(clearance) < 2 or min(clearance) <= tolerance:
            raise ValueError(f"{slot} is outside the mesh or on an ambiguous section. Supply a corrected landmark.")
        evidence[slot] = {"minimum_axis_clearance": float(min(clearance)),
                          "verified_axes": len(clearance), "landmark": slot in landmarks}
        positions[slot] = point.tolist()
    for child, parent in parents.items():
        if parent and (child in active or parent in active):
            if np.linalg.norm(np.subtract(positions[child], positions[parent])) <= tolerance:
                raise ValueError(f"Fitting would collapse {parent} to {child}. Supply distinct landmarks.")
    return {"positions": positions, "sections": evidence, "solver": "surface"}
