"""Find mesh boundaries, interior points and clearances for a placement run."""

from __future__ import annotations
from typing import Dict, List, Optional, Tuple
import maya.cmds as cmds
import maya.api.OpenMaya as om

from tech_connector.game_engine.authoring.joint_placement import (
    _choose_interval as _choose_interval,
    _deduplicate_sorted as _deduplicate_sorted,
    _pair_intersection_intervals as _pair_intersection_intervals,
)

from .skeleton_layout import (
    Vector3,
    PlacementFrame,
    MeshPlacementReport,
)


def _as_mesh_transform(node: str) -> str:
    """Return a mesh transform from a selected transform or mesh shape."""
    if not node or not cmds.objExists(node):
        cmds.error("Mesh does not exist: {0}".format(node))

    if cmds.nodeType(node) == "mesh":
        parent = cmds.listRelatives(node, parent=True, fullPath=False) or []
        if not parent:
            cmds.error("Mesh shape has no transform parent: {0}".format(node))
        return parent[0]

    shapes = cmds.listRelatives(node, shapes=True, noIntermediate=True, fullPath=False) or []
    mesh_shapes = [s for s in shapes if cmds.nodeType(s) == "mesh"]
    if not mesh_shapes:
        cmds.error("Selected object is not a mesh transform: {0}".format(node))
    return node


def get_mesh_bounds(mesh: str) -> Dict[str, object]:
    mesh = _as_mesh_transform(mesh)
    bbox = cmds.exactWorldBoundingBox(mesh)
    min_v = om.MVector(bbox[0], bbox[1], bbox[2])
    max_v = om.MVector(bbox[3], bbox[4], bbox[5])
    center = (min_v + max_v) * 0.5

    return {
        "mesh": mesh,
        "min": min_v,
        "max": max_v,
        "center": center,
        "width": max_v.x - min_v.x,
        "height": max_v.y - min_v.y,
        "depth": max_v.z - min_v.z,
    }


def _mesh_dag_path(mesh: str) -> om.MDagPath:
    mesh = _as_mesh_transform(mesh)
    # A skinned transform can list an intermediate bind mesh first. Read
    # the same evaluated shape as the fingerprint and profile samplers.
    shapes = cmds.listRelatives(mesh, shapes=True, type="mesh", noIntermediate=True, fullPath=True)
    selection = om.MSelectionList()
    selection.add(shapes[0])
    return selection.getDagPath(0)


def analyze_mesh_for_joint_placement(mesh: str) -> MeshPlacementReport:
    """Return topology facts that determine how trustworthy volume tests are."""
    mesh = _as_mesh_transform(mesh)
    dag_path = _mesh_dag_path(mesh)
    mesh_fn = om.MFnMesh(dag_path)
    boundary_edges = 0
    edge_it = om.MItMeshEdge(dag_path)
    while not edge_it.isDone():
        if edge_it.onBoundary():
            boundary_edges += 1
        edge_it.next()

    non_manifold = cmds.polyInfo(mesh, nonManifoldEdges=True) or []
    lamina = cmds.polyInfo(mesh, laminaFaces=True) or []
    try:
        shell_count = int(cmds.polyEvaluate(mesh, shell=True) or 0)
    except Exception:
        shell_count = 0

    return MeshPlacementReport(
        mesh=mesh,
        vertex_count=int(mesh_fn.numVertices),
        face_count=int(mesh_fn.numPolygons),
        shell_count=shell_count,
        boundary_edge_count=boundary_edges,
        non_manifold_edge_count=len(non_manifold),
        lamina_face_count=len(lamina),
    )


def _recenter_along_direction(
    query: "MeshInteriorQuery",
    point: Vector3,
    direction: om.MVector,
    max_offset: Optional[float] = None,
) -> Tuple[Vector3, float, bool]:
    """Center a point through the mesh along an arbitrary world direction.

    ``max_offset`` keeps local features (notably fingertips) from snapping to a
    different intersection interval elsewhere on a connected character mesh.
    When supplied, only a section whose midpoint is within that distance of
    the input point can be used.
    """
    axis = om.MVector(direction)
    if axis.length() <= 1.0e-8:
        return point, 0.0, False
    axis.normalize()
    center = om.MVector(*point)
    source = center - (axis * query.diagonal)
    hits = query._ray_hits(
        (source.x, source.y, source.z),
        om.MFloatVector(axis.x, axis.y, axis.z),
        query.diagonal * 2.0,
    )
    distances = [
        (om.MVector(hit.x, hit.y, hit.z) - source) * axis
        for hit in hits
    ]
    intervals = _pair_intersection_intervals(distances, query.tolerance)
    if max_offset is not None:
        max_offset = max(float(max_offset), query.tolerance)
        intervals = [
            interval for interval in intervals
            if abs(((interval[0] + interval[1]) * 0.5) - query.diagonal)
            <= max_offset
        ]
    interval = _choose_interval(intervals, query.diagonal)
    if interval is None:
        return point, 0.0, False
    midpoint = (interval[0] + interval[1]) * 0.5
    target = source + (axis * midpoint)
    return (
        (target.x, target.y, target.z),
        (interval[1] - interval[0]) * 0.5,
        True,
    )


def _place_along_direction_fraction(
    query: "MeshInteriorQuery",
    point: Vector3,
    direction: om.MVector,
    fraction: float,
) -> Tuple[Vector3, float, bool]:
    """Place a point at a chosen fraction through an arbitrary mesh section."""
    axis = om.MVector(direction)
    if axis.length() <= 1.0e-8:
        return point, 0.0, False
    axis.normalize()
    center = om.MVector(*point)
    source = center - (axis * query.diagonal)
    hits = query._ray_hits(
        (source.x, source.y, source.z),
        om.MFloatVector(axis.x, axis.y, axis.z),
        query.diagonal * 2.0,
    )
    distances = [
        (om.MVector(hit.x, hit.y, hit.z) - source) * axis
        for hit in hits
    ]
    interval = _choose_interval(
        _pair_intersection_intervals(distances, query.tolerance),
        query.diagonal,
    )
    if interval is None:
        return point, 0.0, False
    fraction = max(0.0, min(float(fraction), 1.0))
    distance = interval[0] + ((interval[1] - interval[0]) * fraction)
    target = source + (axis * distance)
    clearance = min(distance - interval[0], interval[1] - distance)
    return (target.x, target.y, target.z), clearance, True


class MeshInteriorQuery:
    """Accelerated world-space cross-section and inside-volume queries."""

    _AXES = {
        "x": (om.MFloatVector(1.0, 0.0, 0.0), 0),
        "y": (om.MFloatVector(0.0, 1.0, 0.0), 1),
        "z": (om.MFloatVector(0.0, 0.0, 1.0), 2),
    }

    def __init__(self, mesh: str):
        self.mesh = _as_mesh_transform(mesh)
        self.bounds = get_mesh_bounds(self.mesh)
        self.dag_path = _mesh_dag_path(self.mesh)
        self.mesh_fn = om.MFnMesh(self.dag_path)
        self.acceleration = self.mesh_fn.autoUniformGridParams()
        self.diagonal = max(
            om.MVector(
                self.bounds["width"], self.bounds["height"], self.bounds["depth"]
            ).length(),
            0.001,
        )
        self.tolerance = max(self.diagonal * 1.0e-5, 1.0e-6)

    @staticmethod
    def _components(point: Vector3) -> List[float]:
        return [float(point[0]), float(point[1]), float(point[2])]

    def _ray_hits(
        self,
        source: Vector3,
        direction: om.MFloatVector,
        max_distance: float,
    ) -> om.MFloatPointArray:
        try:
            result = self.mesh_fn.allIntersections(
                om.MFloatPoint(*source),
                direction,
                om.MSpace.kWorld,
                float(max_distance),
                False,
                accelParams=self.acceleration,
                tolerance=1.0e-6,
                sortHits=True,
            )
            # Individual MFloatPoint references borrow the hit array storage.
            # Keep the array itself alive until the caller has read its hits.
            return result[0] if result else om.MFloatPointArray()
        except RuntimeError:
            return om.MFloatPointArray()

    def axis_intervals(self, point: Vector3, axis: str) -> List[Tuple[float, float]]:
        direction, component = self._AXES[axis]
        minimum = self.bounds["min"][component]
        maximum = self.bounds["max"][component]
        margin = max((maximum - minimum) * 0.05, self.tolerance * 10.0)
        source = self._components(point)
        source[component] = minimum - margin
        hits = self._ray_hits(tuple(source), direction, (maximum - minimum) + (margin * 2.0))
        values = [float(hit[component]) for hit in hits]
        return _pair_intersection_intervals(values, self.tolerance)

    def point_inside(self, point: Vector3) -> bool:
        # Voting across three axes avoids a single ray grazing a vertex or edge.
        inside_votes = 0
        components = self._components(point)
        for axis, (direction, component) in self._AXES.items():
            maximum = self.bounds["max"][component]
            max_distance = max((maximum - components[component]) + self.diagonal * 0.05, self.tolerance)
            hits = self._ray_hits(point, direction, max_distance)
            distances = []
            for hit in hits:
                delta = om.MVector(
                    float(hit.x) - point[0],
                    float(hit.y) - point[1],
                    float(hit.z) - point[2],
                )
                distances.append(delta * om.MVector(direction))
            crossings = _deduplicate_sorted(
                [distance for distance in distances if distance > self.tolerance],
                self.tolerance,
            )
            if len(crossings) % 2 == 1:
                inside_votes += 1
        return inside_votes >= 2

    def recenter_axis(self, point: Vector3, axis: str) -> Tuple[Vector3, float, bool]:
        _direction, component = self._AXES[axis]
        values = self._components(point)
        interval = _choose_interval(self.axis_intervals(point, axis), values[component])
        if interval is None:
            return point, 0.0, False
        values[component] = (interval[0] + interval[1]) * 0.5
        clearance = (interval[1] - interval[0]) * 0.5
        return tuple(values), clearance, True

    def move_inside(self, point: Vector3) -> Tuple[Vector3, bool]:
        """Move an outside proposal just inside its closest local surface."""
        if self.point_inside(point):
            return point, True
        closest_result = self.mesh_fn.getClosestPointAndNormal(
            om.MPoint(*point), om.MSpace.kWorld
        )
        closest, normal = closest_result[0], closest_result[1]
        epsilon = max(self.diagonal * 0.002, self.tolerance * 20.0)
        closest_vector = om.MVector(closest.x, closest.y, closest.z)
        center = self.bounds["center"]
        directions = [
            -om.MVector(normal),
            om.MVector(normal),
            (center - closest_vector).normal(),
        ]
        for direction in directions:
            for multiplier in (1.0, 2.0, 4.0, 8.0):
                candidate = closest_vector + direction * epsilon * multiplier
                result = (candidate.x, candidate.y, candidate.z)
                if self.point_inside(result):
                    return result, True
        return point, False

    def move_inside_preserving_plane(
        self,
        point: Vector3,
        fixed_axis: str,
    ) -> Tuple[Vector3, bool]:
        """Move a point into the mesh without leaving its solved IK plane."""
        if self.point_inside(point):
            return point, True
        mutable_axes = [axis for axis in ("x", "y", "z") if axis != fixed_axis]
        inset = max(self.diagonal * 0.0005, self.tolerance * 10.0)
        for axis_order in (mutable_axes, list(reversed(mutable_axes))):
            candidate = tuple(point)
            for axis in axis_order:
                _direction, component = self._AXES[axis]
                values = self._components(candidate)
                interval = _choose_interval(
                    self.axis_intervals(candidate, axis),
                    values[component],
                )
                if interval is None:
                    continue
                lower = interval[0] + inset
                upper = interval[1] - inset
                if lower > upper:
                    lower, upper = interval
                values[component] = min(max(values[component], lower), upper)
                candidate = tuple(values)
                if self.point_inside(candidate):
                    return candidate, True
        return point, False


_MESH_INTERIOR_QUERY_CACHE: Dict[str, MeshInteriorQuery] = {}


def _cached_mesh_interior_query(mesh: str) -> MeshInteriorQuery:
    """Reuse acceleration structures throughout one placement run."""
    resolved = _as_mesh_transform(mesh)
    key = (cmds.ls(resolved, long=True) or [resolved])[0]
    query = _MESH_INTERIOR_QUERY_CACHE.get(key)
    if query is None:
        query = MeshInteriorQuery(resolved)
        _MESH_INTERIOR_QUERY_CACHE[key] = query
    return query


def clear_mesh_query_cache() -> None:
    """Release placement acceleration structures before a new mesh solve."""
    _MESH_INTERIOR_QUERY_CACHE.clear()

def point_from_normalized_bounds(bounds: Dict[str, object], xyz: Vector3) -> Vector3:
    x_norm, y_norm, z_norm = xyz
    min_v = bounds["min"]
    center = bounds["center"]

    x = center.x + (bounds["width"] * x_norm)
    y = min_v.y + (bounds["height"] * y_norm)
    z = center.z + (bounds["depth"] * z_norm)
    return (x, y, z)


def _logical_mesh_bounds(mesh: str, frame: PlacementFrame) -> Dict[str, object]:
    bbox = cmds.exactWorldBoundingBox(_as_mesh_transform(mesh))
    world_min = (bbox[0], bbox[1], bbox[2])
    world_max = (bbox[3], bbox[4], bbox[5])
    logical_corners = [
        frame.world_to_logical((x, y, z))
        for x in (world_min[0], world_max[0])
        for y in (world_min[1], world_max[1])
        for z in (world_min[2], world_max[2])
    ]
    minimum = om.MVector(*(min(point[index] for point in logical_corners) for index in range(3)))
    maximum = om.MVector(*(max(point[index] for point in logical_corners) for index in range(3)))
    center = (minimum + maximum) * 0.5
    return {
        "min": minimum,
        "max": maximum,
        "center": center,
        "width": maximum.x - minimum.x,
        "height": maximum.y - minimum.y,
        "depth": maximum.z - minimum.z,
    }


def _depth_centered_inside_point(
    query: MeshInteriorQuery,
    point: Vector3,
) -> Tuple[Vector3, bool]:
    """Center a hand proposal through palm/finger thickness.

    In the studio T/A pose the hand spreads across XZ and its thickness is Y.
    Recentring Z can silently jump between adjacent fingers, producing crossed
    chains that are technically inside the mesh but anatomically invalid.
    """
    centered, _clearance, section_found = query.recenter_axis(point, "y")
    if section_found and query.point_inside(centered):
        return centered, True
    if query.point_inside(point):
        return point, True
    return point, False


def _bounded_move_inside(
    query: MeshInteriorQuery,
    point: Vector3,
    maximum_distance: float,
) -> Tuple[Vector3, bool]:
    """Accept a closest-surface repair only when it remains anatomically local.

    Hands and facial features contain several nearby disconnected volumes. An
    unconstrained closest-point repair can therefore move a thumb tip into the
    index finger, or an eyelid into the nose, while still passing an inside-
    mesh test. Distance gating turns that case into an explicit fit failure.
    """
    target, success = query.move_inside(point)
    if not success:
        return point, False
    distance = (om.MVector(*target) - om.MVector(*point)).length()
    if distance > max(float(maximum_distance), query.tolerance * 20.0):
        return point, False
    return target, True
