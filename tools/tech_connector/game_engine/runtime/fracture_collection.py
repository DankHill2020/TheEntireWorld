"""Portable, deterministic fracture decisions in collection-local coordinates.

Each impact samples authored piece centers. A piece can fail directly or lose
its last path to an anchor. Detached islands keep their internal connections.
The receipt describes topology changes, not a native physics or render step.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import hashlib
import json
import math
from typing import Any, Mapping


def _number(value, label, *, positive=False):
    if (type(value) not in (float, int) or not math.isfinite(value)
            or (positive and value <= 0)):
        raise ValueError(f"{label} must be a finite {'positive ' if positive else ''}number.")
    return float(value)


def _point(value, label):
    if not isinstance(value, (tuple, list)) or len(value) != 3:
        raise ValueError(f"{label} must contain three coordinates.")
    return tuple(_number(x, label) for x in value)


def _mapping(value, label):
    if not isinstance(value, Mapping):
        raise ValueError(f"{label} must be an object.")
    return value


def _segment_distance(point, start, end):
    delta = [b - a for a, b in zip(start, end)]
    squared = sum(x*x for x in delta)
    if squared == 0:
        raise ValueError("Field segment endpoints must be distinct.")
    t = sum((p-a)*d for p, a, d in zip(point, start, delta)) / squared
    return math.dist(point, [a + min(1., max(0., t))*d for a, d in zip(start, delta)])


_SHAPE_FIELDS = {
    "sphere": {"type", "origin", "radius"},
    "box": {"type", "origin", "half_extents"},
    "plane": {"type", "origin", "normal", "half_thickness"},
    "capsule": {"type", "origin", "start", "end", "radius"},
    "spline": {"type", "origin", "points", "radius"},
}


def _field_distance(shape, point):
    kind = shape.get("type", "sphere")
    if not isinstance(kind, str) or kind not in _SHAPE_FIELDS:
        raise ValueError(f"Unsupported field shape {kind!r}. Use sphere, box, capsule, plane or spline.")
    if shape.keys() - _SHAPE_FIELDS[kind]:
        raise ValueError(f"Unexpected {kind} field properties. Use {sorted(_SHAPE_FIELDS[kind])}.")
    origin = _point(shape.get("origin", [0, 0, 0]), "Field origin")
    offset = [p - a for p, a in zip(point, origin)]
    if kind == "sphere":
        return math.hypot(*offset) / _number(shape.get("radius"), "Radius", positive=True)
    if kind == "box":
        half = _point(shape.get("half_extents"), "Box half_extents")
        if min(half) <= 0:
            raise ValueError("Box half_extents must be positive.")
        return max(abs(d)/h for d, h in zip(offset, half))
    if kind == "plane":
        normal = _point(shape.get("normal"), "Plane normal")
        length = math.hypot(*normal)
        if not length:
            raise ValueError("Plane normal cannot be zero.")
        thickness = _number(shape.get("half_thickness"), "Plane half_thickness", positive=True)
        return abs(sum(d*n for d, n in zip(offset, normal))) / (length * thickness)
    path = shape.get("points") if kind == "spline" else (shape.get("start"), shape.get("end"))
    if not isinstance(path, (list, tuple)) or len(path) < 2:
        raise ValueError("A spline field needs at least two points.")
    points = [_point(p, "Field path point") for p in path]
    radius = _number(shape.get("radius"), "Radius", positive=True)
    return min(_segment_distance(offset, a, b) for a, b in zip(points, points[1:])) / radius


def sample_field(values: Mapping[str, Any], runtime: Mapping[str, Any]) -> dict:
    """Evaluate a scalar strain or vector field. Splines use linear segments."""
    kind = values.get("field_type", "force")
    if kind not in ("force", "velocity", "strain"):
        raise ValueError(f"Unsupported physics field {kind!r}. Supported samples are force, velocity and strain.")
    shape = _mapping(values.get("shape"), "Field shape")
    parameters = _mapping(values.get("parameters", {}), "Field parameters")
    if set(parameters) - {"magnitude", "direction", "falloff"}:
        raise ValueError("Supported field parameters are magnitude, direction and falloff.")
    distance = _field_distance(shape, _point(runtime.get("point", [0, 0, 0]), "Sample point"))
    falloff = parameters.get("falloff", "linear")
    weight = max(0., 1. - distance)
    if falloff == "constant":
        weight = float(distance <= 1.)
    elif falloff == "smooth":
        weight = weight*weight*(3. - 2.*weight)
    elif falloff != "linear":
        raise ValueError("Falloff must be linear, smooth or constant.")
    magnitude = _number(parameters.get("magnitude", 1.), "Magnitude")
    strength = magnitude * weight
    if kind == "strain":
        if magnitude < 0 or "direction" in parameters:
            raise ValueError("Strain requires a nonnegative scalar magnitude without a direction.")
        value = strength
    else:
        direction = _point(parameters.get("direction", [0, 1, 0]), "Field direction")
        value = [component * strength for component in direction]
    return {"field_type": kind, "inside": distance <= 1., "value": value, "weight": weight,
            "execution_scope": "field_sample", "scene_modified": False}


def _id(value):
    if type(value) not in (str, int) or not str(value).strip():
        raise ValueError("A fracture ID must be a nonempty string or integer.")
    return str(value)


def _ids(values, label):
    if not isinstance(values, (list, tuple)):
        raise ValueError(f"{label} must be a list of IDs.")
    result = [_id(value) for value in values]
    if len(set(result)) != len(result):
        raise ValueError(f"{label} contains duplicate IDs.")
    return result


def damage_threshold(values):
    damage = _mapping(values.get("damage", {}), "Damage settings")
    if set(damage) - {"threshold"}:
        raise ValueError("Only cumulative per-piece damage with a threshold is supported.")
    return _number(damage.get("threshold", 1.), "Damage threshold", positive=True)


def _threshold(item, default):
    value = item.get("strain_threshold", item.get("damage_threshold", default))
    return _number(value, "Break threshold", positive=True)


@dataclass
class _Graph:
    centers: dict
    thresholds: dict
    anchors: set
    links: dict
    cluster_count: int
    signature: str

    def reachable(self, starts, blocked):
        found = set(starts) - blocked
        queue = deque(found)
        while queue:
            for child in self.links[queue.popleft()]:
                if child not in found and child not in blocked:
                    queue.append(child)
                    found.add(child)
        return found


def _build_graph(values):
    pieces, clusters = values.get("pieces"), values.get("clusters", [])
    if not isinstance(pieces, list) or not pieces or not isinstance(clusters, list):
        raise ValueError("Fracture requires a nonempty pieces list and an optional clusters list.")
    centers, thresholds, anchors, links = {}, {}, set(), {}
    for index, piece in enumerate(pieces):
        row = _mapping(piece, "Piece")
        key = _id(row.get("id", index))
        if key in centers:
            raise ValueError(f"Duplicate piece ID {key}.")
        transform = _mapping(row.get("transform", {}), "Piece transform")
        point = row.get("position", transform.get("position"))
        centers[key] = None if point is None else _point(point, f"Piece position {key}")
        thresholds[key] = _threshold(row, 1.)
        if type(row.get("anchored", False)) is not bool:
            raise ValueError(f"Piece {key} requires a boolean anchored flag.")
        if row.get("anchored"):
            anchors.add(key)
        links[key] = set(_ids(row.get("neighbors", row.get("adjacency", [])), "Neighbors"))
    for key, neighbors in links.items():
        if key in neighbors or not neighbors.issubset(centers):
            raise ValueError(f"Neighbors on {key} must refer to other pieces.")
        for neighbor in neighbors:
            links[neighbor].add(key)

    # A group threshold is the minimum load required to open any child.
    # Traverse parents first so an input's list order never changes the result.
    groups, parents = {}, {}
    for cluster in clusters:
        row = _mapping(cluster, "Cluster")
        key = _id(row.get("id"))
        if key in groups or key in centers:
            raise ValueError(f"Ambiguous cluster ID {key}.")
        children = _ids(row.get("children"), "Cluster children")
        if not children or any(k in parents for k in children):
            raise ValueError("Cluster children must be nonempty and have one parent each.")
        groups[key] = children
        parents.update(dict.fromkeys(children, key))
        thresholds[key] = _threshold(row, 1.) if "strain_threshold" in row or "damage_threshold" in row else 0.
    if not set(parents).issubset(thresholds):
        raise ValueError("Cluster contains an unknown child.")
    pending = deque(set(groups) - set(parents))
    visited = 0
    while pending:
        key = pending.popleft()
        visited += 1
        for child in groups[key]:
            thresholds[child] = max(thresholds[child], thresholds[key])
            if child in groups:
                pending.append(child)
    if visited != len(groups):
        raise ValueError("Fracture clusters contain a cycle.")
    signature = hashlib.sha256(json.dumps(
        [values.get("source_mesh_asset_id"), centers, thresholds, sorted(anchors),
         {k: sorted(v) for k, v in links.items()}, parents], sort_keys=True,
    ).encode("utf-8")).hexdigest()
    return _Graph(centers, thresholds, anchors, links, len(groups), signature)


def validate_collection(values: Mapping[str, Any]) -> None:
    """Reject ambiguous or dangling topology before executing or cooking."""
    _build_graph(values)


def evaluate_fracture(values: Mapping[str, Any], runtime: Mapping[str, Any], *,
                      threshold_floor: float = 0.) -> dict:
    """Apply one impact, preserving cumulative damage and released pieces across calls.

    Pass back only fracture_state with the next impact. Damage accumulates per
    piece. Strain is instantaneous. A field supplies local strain or an impact
    mask, never a global load on pieces outside its shape.
    """
    extra = runtime.keys() - {"piece_id", "point", "radius", "falloff", "field", "damage", "strain",
                              "accumulated_damage", "fracture_state"}
    if extra:
        raise ValueError(f"Unsupported fracture input {sorted(map(str, extra))}. Resolve field assets before execution.")
    if ("falloff" in runtime and "radius" not in runtime) or ("field" in runtime and runtime["field"] is None):
        raise ValueError("Use a point and radius for radial falloff, or supply a strain field.")
    graph = _build_graph(values)
    previous = _mapping(runtime.get("fracture_state", {}), "Fracture state")
    if previous and previous.get("signature") != graph.signature:
        raise ValueError("Fracture state does not match the current collection.")
    released = set(_ids(previous.get("released_piece_ids", []), "Released pieces"))
    if released - graph.centers.keys() or released & graph.anchors:
        raise ValueError("Prior release contains missing or anchored pieces.")
    damage = _number(runtime.get("damage", 0.), "Damage")
    strain = _number(runtime.get("strain", 0.), "Strain")
    initial = _number(runtime.get("accumulated_damage", 0.), "Accumulated damage")
    prior_damage = _mapping(previous.get("damage_by_piece", {}), "Damage history")
    if previous and (previous.keys() != {"signature", "released_piece_ids", "damage_by_piece"}
                     or prior_damage.keys() != graph.centers.keys()):
        raise ValueError("Fracture state needs a complete history for every piece.")
    if released and graph.anchors:
        missing = graph.reachable(graph.anchors, set()) - graph.reachable(graph.anchors, released) - released
        if missing:
            raise ValueError("Fracture state is missing pieces that lost their last path to support.")
    if (min(damage, strain, initial) < 0
            or (previous and initial)):
        raise ValueError("Use nonnegative loads and valid prior piece damage or an initial uniform damage.")
    field = runtime.get("field")
    if "point" in runtime or "radius" in runtime:
        if field is not None or "point" not in runtime or "radius" not in runtime:
            raise ValueError("Supply both a point and radius, or one strain field.")
        field = {"field_type": "strain", "shape": {"origin": runtime["point"], "radius": runtime["radius"]},
                 "parameters": {"magnitude": 0., "falloff": runtime.get("falloff", "linear")}}
    if field is not None:
        if _mapping(field, "Fracture field").get("field_type") != "strain":
            raise ValueError("Fracture needs a scalar strain field.")
        if None in graph.centers.values():
            raise ValueError("Every piece needs a position to sample a local field.")
    target = _id(runtime["piece_id"]) if "piece_id" in runtime else None
    if target is not None and target not in graph.centers:
        raise ValueError(f"Unknown impact piece {target}.")

    failures, history, samples = set(), {}, {}
    for key, center in graph.centers.items():
        local = sample_field(field, {"point": center}) if field is not None else None
        weight, direct = (local["weight"], local["value"]) if local else (1., 0.)
        if target is not None and key != target:
            weight, direct = 0., 0.
        amount = _number(prior_damage.get(key, 0. if key in graph.anchors else initial), "Piece damage")
        if amount < 0 or (key in graph.anchors and amount):
            raise ValueError("Damage history must be nonnegative and anchors cannot accumulate damage.")
        if key not in released and key not in graph.anchors:
            amount += damage * weight
            peak = _number(max(amount, strain * weight + direct), "Resulting load")
            samples[key] = peak
            if peak >= max(threshold_floor, graph.thresholds[key]):
                failures.add(key)
        history[key] = amount

    # Only release unsupported islands that had an anchor before this hit.
    # A freely moving unanchored object must not collapse on the first impact.
    unsupported = set()
    if graph.anchors and failures:
        supported = graph.reachable(graph.anchors, released)
        remaining = graph.reachable(graph.anchors, released | failures)
        unsupported = supported - remaining - failures
    newly_released = failures | unsupported
    released.update(newly_released)
    released_ids = sorted(released)
    events = [{"piece_id": key, "reason": "threshold" if key in failures else "lost_support",
               "position": graph.centers[key], "load": samples[key]}
              for key in sorted(newly_released)]
    state = {"signature": graph.signature, "released_piece_ids": released_ids, "damage_by_piece": history}
    return {"piece_count": len(graph.centers), "cluster_count": graph.cluster_count,
            "released_piece_ids": released_ids, "broken_piece_ids": released_ids, "broken": bool(released_ids),
            "newly_released_piece_ids": sorted(newly_released), "break_events": events,
            "fracture_state": state, "applied_loads": samples, "execution_scope": "collection_topology",
            "scene_modified": False}

