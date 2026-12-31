"""Fit brows, eyelids and lips to the face surface."""

from __future__ import annotations
import heapq
import math
from statistics import median
from typing import Dict, List, Tuple
import maya.cmds as cmds
import maya.api.OpenMaya as om
from maya_tools.Rigging import joint_placement_ml

from .joint_axes import (
    _set_joint_world_translation_preserving_children,
)
from .joint_mapping import (
    _eye_chains,
    _mapped_eye_nodes,
    _find_template_joint,
)
from .mesh_sections import (
    _as_mesh_transform,
    _mesh_dag_path,
    _cached_mesh_interior_query,
    _bounded_move_inside,
)
from .reference_landmarks import (
    _reference_entries_matching_mesh_topology,
    solve_reference_eyelid_tip_points,
    solve_reference_eye_centers,
    smooth_reference_eyelid_tip_points,
    solve_reference_detail_points,
)
from .reference_meshes import (
    _matching_brow_patch,
    _ordered_brows,
    _rank_reference_entries,
    solve_studio_reference_points,
)
from .scene_face_landmarks import (
    _scene_brow_points,
    solve_scene_brow_mesh_points,
)


def fit_studio_brow_end_joints_to_surface(
    mesh: str,
    root: str,
    namespace: str = "",
) -> Dict[str, object]:
    """Continue each outer brow arc using the approved rig proportions.

    Brow landmarks are independent children of the head, so a generic local
    surface transfer can accidentally fold ``brow_end`` back toward the eye.
    Approved rigs consistently continue outward from brow4 through brow5.
    Preserve that component-wise continuation, then solve only its depth from
    the target face surface.
    """
    del namespace
    mesh = _as_mesh_transform(mesh)
    query = _cached_mesh_interior_query(mesh)
    by_name = _mapped_eye_nodes(root)
    ranked_entries = _rank_reference_entries(mesh, require_detail=True)
    matching_entries = _reference_entries_matching_mesh_topology(
        mesh, [entry for _distance, entry in ranked_entries]
    )
    selected = [
        (distance, entry)
        for distance, entry in ranked_entries
        if entry in matching_entries
    ][:5]

    report = {"placed": {}, "reference_cases": []}
    inset = max(query.diagonal * 0.0002, query.tolerance * 8.0)
    for side in ("l", "r"):
        names = [side + "_brow4", side + "_brow5", side + "_brow_end"]
        if not all(name in by_name for name in names):
            continue
        ratio_samples = [[], [], []]
        used_cases = []
        for _distance, entry in selected:
            detail = entry.get("detail_points") or {}
            if not all(name in detail for name in names):
                continue
            p4 = om.MVector(*detail[names[0]])
            p5 = om.MVector(*detail[names[1]])
            end = om.MVector(*detail[names[2]])
            incoming = p5 - p4
            outgoing = end - p5
            if any(abs(incoming[axis]) <= 1.0e-8 for axis in range(3)):
                continue
            for axis in range(3):
                ratio_samples[axis].append(outgoing[axis] / incoming[axis])
            used_cases.append(str(entry.get("case_id") or ""))
        if not used_cases or not all(ratio_samples):
            continue
        ratios = [median(samples) for samples in ratio_samples]
        # Ignore isolated stylized outliers while retaining the direction and
        # relative taper shared by the reference brows.
        ratios[0] = max(0.25, min(ratios[0], 1.0))
        ratios[1] = max(0.5, min(ratios[1], 2.0))
        ratios[2] = max(0.5, min(ratios[2], 2.0))
        p4 = om.MVector(*cmds.xform(by_name[names[0]], query=True, worldSpace=True, translation=True))
        p5 = om.MVector(*cmds.xform(by_name[names[1]], query=True, worldSpace=True, translation=True))
        incoming = p5 - p4
        proposal = om.MVector(*(
            p5[axis] + (incoming[axis] * ratios[axis])
            for axis in range(3)
        ))
        target = (proposal.x, proposal.y, proposal.z)
        intervals = query.axis_intervals(target, "z")
        if intervals:
            front = max(intervals, key=lambda interval: interval[1])[1]
            candidate = (proposal.x, proposal.y, front - inset)
            if query.point_inside(candidate):
                target = candidate
        if not query.point_inside(target):
            target, success = _bounded_move_inside(
                query,
                target,
                query.diagonal * 0.02,
            )
            if not success:
                continue
        old = tuple(cmds.xform(by_name[names[2]], query=True, worldSpace=True, translation=True))
        _set_joint_world_translation_preserving_children(by_name[names[2]], target)
        report["placed"][names[2]] = {
            "before": old,
            "after": target,
            "continuation_ratios": ratios,
        }
        report["reference_cases"].extend(used_cases)
    report["reference_cases"] = list(dict.fromkeys(report["reference_cases"]))
    return report


def fit_studio_brows_from_left_profile(
    mesh: str,
    namespace: str = "",
) -> Dict[str, object]:
    """Transfer the approved left-brow spacing and surface proximity."""
    query = _cached_mesh_interior_query(mesh)
    left_eye = _find_template_joint("l_eye", namespace)
    right_eye = _find_template_joint("r_eye", namespace)
    if not left_eye or not right_eye:
        return {"placed": {}, "placed_count": 0}
    eyes = {
        "l": om.MVector(*cmds.xform(left_eye, query=True, worldSpace=True, translation=True)),
        "r": om.MVector(*cmds.xform(right_eye, query=True, worldSpace=True, translation=True)),
    }
    eye_span = (eyes["l"] - eyes["r"]).length()
    if eye_span <= 1.0e-8:
        return {"placed": {}, "placed_count": 0}
    profile = (
        ("brow1", -0.304294744834, 0.276867506805, -0.000453623706),
        ("brow2", -0.097424419455, 0.308744368946, 0.004099913373),
        ("brow3", 0.079938038254, 0.328820046340, 0.0),
        ("brow4", 0.241085466832, 0.325855463827, 0.0),
        ("brow5", 0.377534105021, 0.274415058573, 0.015164163791),
        ("brow_end", 0.460920972200, 0.126093263325, 0.0),
    )
    placed = {}
    for side, mirror_sign in (("l", 1.0), ("r", -1.0)):
        eye = eyes[side]
        for suffix, lateral, vertical, surface_offset in profile:
            name = "{0}_{1}".format(side, suffix)
            joint = _find_template_joint(name, namespace)
            if not joint:
                continue
            x_value = eye.x + (mirror_sign * lateral * eye_span)
            y_value = eye.y + (vertical * eye_span)
            intervals = query.axis_intervals((x_value, y_value, eye.z), "z")
            if not intervals:
                continue
            front = max(intervals, key=lambda interval: interval[1])[1]
            target = (
                x_value,
                y_value,
                front + (surface_offset * eye_span),
            )
            _set_joint_world_translation_preserving_children(joint, target)
            placed[name] = target
    return {
        "source": "approved_left_brow_profile",
        "placed": placed,
        "placed_count": len(placed),
    }


def _brows_on_skin(mesh, targets, names, *, preserve=False):
    """Keep a complete arc on the outer forehead, away from the inner socket."""
    if not names.issubset(targets):
        return {}
    query = _cached_mesh_interior_query(mesh)
    inset = max(query.diagonal * .0002, query.tolerance * 8.)
    placed = {}
    for name in sorted(names):
        point = targets[name]
        if not joint_placement_ml.finite_point(point):
            return {}
        intervals = query.axis_intervals(point, "z")
        if not intervals:
            return {}
        front = max(b for _, b in intervals)
        if abs(front - point[2]) > query.bounds["height"] * .01:
            return {}
        if not preserve or not query.point_inside(point):
            point = (point[0], point[1], front - inset)
            if not query.point_inside(point):
                return {}
        placed[name] = point
    return placed


def _brow_targets(mesh, mapped_brows):
    """Resolve a whole arc before writing any selected or mapped joint."""
    if not mapped_brows:
        return {}
    counts = {side: 5 if all(f"{side}_brow{i}" in mapped_brows for i in range(1, 6))
              and side + "_brow_end" not in mapped_brows else 6 for side in ("l", "r")}
    evidence = {}
    topology, cases = solve_studio_reference_points(mesh, diagnostics=evidence)
    support = evidence.get("surface_support") or evidence
    approved = dict(support.get("approved_brows", {})) if support.get("exact_samples") else {}
    refs = support.get("cases", cases)
    source = "approved_surface_brows"
    if not approved and evidence.get("method") in {"indexed", "reindexed"}:
        match = _matching_brow_patch(mesh)
        if match:
            case, approved = match
            refs, source = [case], "approved_brow_patch"
    if approved:
        # The last pivot in a five-point rig already lies at the tail.
        # Split the last segment for a six-point destination. Retain the
        # endpoint and the first four positions from the same capture.
        split = []
        for side in ("l", "r"):
            p4, p5, end = (side + "_brow" + n for n in ("4", "5", "_end"))
            if end in mapped_brows and end not in approved and p5 in approved:
                approved[end] = approved[p5]
                approved[p5] = tuple((a + b) * .5 for a, b in zip(approved[p4], approved[end]))
                split.append(p5)
        placed = _brows_on_skin(mesh, approved, mapped_brows, preserve=True)
        if placed:
            return {"source": source, "references": refs, "placed": placed,
                    "interpolated": split,
                    "depth_adjusted": [n for n in placed if placed[n] != approved[n]]}

    targets = _scene_brow_points(mesh, counts)
    placed = _brows_on_skin(mesh, targets, mapped_brows)
    if placed:
        return {"source": "scene_brows_on_skin", "placed": placed}
    placed = _brows_on_skin(mesh, _ordered_brows(topology), mapped_brows, preserve=True)
    if placed:
        return {"source": "topology", "references": cases, "placed": placed}
    return {}


def fit_studio_brow_arcs_to_surface(
    mesh: str,
    root: str,
    namespace: str = "",
    iterations: int = 4,
    strength: float = 0.35,
) -> Dict[str, object]:
    """Fair each complete brow row into one smooth surface-following arc."""
    mesh = _as_mesh_transform(mesh)
    query = _cached_mesh_interior_query(mesh)
    by_name = _mapped_eye_nodes(root)
    mapped_brows = {name for _, chain, _ in _eye_chains() for name in chain if name in by_name}
    if not mapped_brows:
        return {"placed": {}, "placed_count": 0, "sides": {}}
    report = _brow_targets(mesh, mapped_brows)
    if report:
        for name, point in report["placed"].items():
            _set_joint_world_translation_preserving_children(by_name[name], point)
        return dict(report, placed_count=len(report["placed"]))
    reference_seed_points, reference_cases = solve_reference_detail_points(mesh)
    for side in ("l", "r"):
        seed_names = [
            "{0}_brow{1}".format(side, index) for index in range(1, 6)
        ] + [side + "_brow_end"]
        for name in seed_names:
            if name in by_name and name in reference_seed_points:
                _set_joint_world_translation_preserving_children(by_name[name], reference_seed_points[name])
    endpoint_report = fit_studio_brow_end_joints_to_surface(
        mesh,
        root,
        namespace=namespace,
    )
    iterations = max(0, int(iterations))
    strength = max(0.0, min(float(strength), 1.0))
    inset = max(query.diagonal * 0.0002, query.tolerance * 8.0)

    mesh_points = [
        om.MVector(point)
        for point in query.mesh_fn.getPoints(om.MSpace.kWorld)
    ]
    edge_pairs = {}
    edge_iterator = om.MItMeshEdge(_mesh_dag_path(mesh))
    while not edge_iterator.isDone():
        edge_pairs[edge_iterator.index()] = (
            edge_iterator.vertexId(0),
            edge_iterator.vertexId(1),
        )
        edge_iterator.next()

    # Keep mesh iteration order for tied scores. The midpoint's vertical
    # distance bounds the full distance plus the nonnegative alignment cost.
    edge_heights = [
        (edge_id, (mesh_points[a].y + mesh_points[b].y) * 0.5)
        for edge_id, (a, b) in edge_pairs.items()
    ]
    search_radius = query.diagonal * 0.01

    def _rank_brow_edges(point: om.MVector, tangent: om.MVector) -> List[int]:
        def score(edge_id):
            a, b = edge_pairs[edge_id]
            start, end = mesh_points[a], mesh_points[b]
            distance = ((start + end) * 0.5 - point).length()
            alignment = abs((end - start).normal() * tangent)
            return distance + (1.0 - alignment) * query.diagonal * 0.01

        y = point.y
        nearby = (edge_id for edge_id, height in edge_heights if abs(height - y) <= search_radius)
        ranked = heapq.nsmallest(8, nearby, key=score)
        # Fall back for sparse regions, ties and floating-point uncertainty.
        if len(ranked) == 8 and score(ranked[-1]) < search_radius - query.tolerance:
            return ranked
        return heapq.nsmallest(8, edge_pairs, key=score)

    def _nearest_vertex(point: om.MVector) -> int:
        return min(
            range(len(mesh_points)),
            key=lambda index: (mesh_points[index] - point).length(),
        )

    def _shortest_edge_path(
        start: int,
        end: int,
        graph: Dict[int, set],
    ) -> List[int]:
        if start == end:
            return [start]
        queue = [(0.0, start)]
        distances = {start: 0.0}
        previous = {}
        while queue:
            distance, vertex = heapq.heappop(queue)
            if distance != distances.get(vertex):
                continue
            if vertex == end:
                break
            for neighbor in graph[vertex]:
                candidate = distance + (
                    mesh_points[neighbor] - mesh_points[vertex]
                ).length()
                if candidate >= distances.get(neighbor, float("inf")):
                    continue
                distances[neighbor] = candidate
                previous[neighbor] = vertex
                heapq.heappush(queue, (candidate, neighbor))
        if end not in previous:
            return [start, end]
        path = [end]
        while path[-1] != start:
            path.append(previous[path[-1]])
        path.reverse()
        return path

    def _closest_polyline_point(
        point: om.MVector,
        polyline: List[om.MVector],
    ) -> Tuple[om.MVector, float]:
        best_point = polyline[0]
        best_distance = (point - best_point).length()
        for start, end in zip(polyline, polyline[1:]):
            segment = end - start
            denominator = segment * segment
            fraction = 0.0 if denominator <= 1.0e-12 else (
                ((point - start) * segment) / denominator
            )
            fraction = max(0.0, min(1.0, fraction))
            candidate = start + (segment * fraction)
            distance = (point - candidate).length()
            if distance < best_distance:
                best_point = candidate
                best_distance = distance
        return best_point, float(best_distance)

    def _roughness(points: List[om.MVector]) -> float:
        length = sum(
            (points[index] - points[index - 1]).length()
            for index in range(1, len(points))
        )
        if length <= 1.0e-8:
            return 0.0
        return float(sum(
            (points[index - 1] - (points[index] * 2.0) + points[index + 1]).length()
            for index in range(1, len(points) - 1)
        ) / length)

    report = {
        "endpoint_fit": endpoint_report,
        "seed_reference_cases": reference_cases,
        "iterations": iterations,
        "strength": strength,
        "sides": {},
    }
    for side in ("l", "r"):
        names = ["{0}_brow{1}".format(side, index) for index in range(1, 6)]
        names.append(side + "_brow_end")
        if not all(name in by_name for name in names):
            continue
        before = [
            om.MVector(*cmds.xform(by_name[name], query=True, worldSpace=True, translation=True))
            for name in names
        ]
        working = list(before)
        for _iteration in range(iterations):
            updated = list(working)
            for index in range(1, len(working) - 1):
                midpoint = (working[index - 1] + working[index + 1]) * 0.5
                updated[index] = (working[index] * (1.0 - strength)) + (midpoint * strength)
            working = updated

        local_tangents = []
        for index, point in enumerate(working):
            if index == 0:
                tangent = working[1] - point
            elif index == len(working) - 1:
                tangent = point - working[index - 1]
            else:
                tangent = working[index + 1] - working[index - 1]
            tangent.normalize()
            local_tangents.append(tangent)

        # A single midpoint seed is ambiguous on the dense facial topology:
        # the immediately lower forehead row can be closer at that one sample.
        # Gather aligned seeds around every brow landmark, expand each into a
        # Maya edge loop, then choose the loop which fits the *whole* arc.
        candidate_seeds = set()
        for point, tangent in zip(working, local_tangents):
            candidate_seeds.update(_rank_brow_edges(point, tangent))

        loop_candidates = {}
        for candidate_seed in candidate_seeds:
            candidate_edges = cmds.polySelect(
                mesh,
                edgeLoop=int(candidate_seed),
                noSelection=True,
            ) or [candidate_seed]
            key = tuple(sorted(int(edge_id) for edge_id in candidate_edges))
            if key in loop_candidates:
                continue
            candidate_vertices = set()
            for edge_id in key:
                pair = edge_pairs.get(edge_id)
                if pair:
                    candidate_vertices.update(pair)
            candidate_points = [mesh_points[index] for index in candidate_vertices]
            if len(candidate_points) < 2:
                continue
            distances = [
                min((point - candidate).length() for candidate in candidate_points)
                for point in working
            ]
            # Worst-landmark error dominates so a loop that is excellent only
            # at the outer brow cannot pull brow1/brow2 onto a lower row.
            score = (max(distances) * 3.0) + sum(distances) / len(distances)
            loop_candidates[key] = (score, int(candidate_seed))

        if loop_candidates:
            loop_key, (_loop_score, seed_edge) = min(
                loop_candidates.items(),
                key=lambda item: (item[1][0], item[1][1]),
            )
            loop_edges = list(loop_key)
        else:
            seed_edge = min(candidate_seeds)
            loop_edges = [seed_edge]
        loop_graph = {}
        loop_vertices = set()
        for edge_id in loop_edges:
            pair = edge_pairs.get(int(edge_id))
            if not pair:
                continue
            first, second = pair
            loop_graph.setdefault(first, set()).add(second)
            loop_graph.setdefault(second, set()).add(first)
            loop_vertices.update(pair)
        if len(loop_vertices) >= 2:
            start_vertex = min(
                loop_vertices,
                key=lambda index: (mesh_points[index] - working[0]).length(),
            )
            end_vertex = min(
                loop_vertices,
                key=lambda index: (mesh_points[index] - working[-1]).length(),
            )
            edge_vertices = _shortest_edge_path(
                start_vertex,
                end_vertex,
                graph=loop_graph,
            )
        else:
            edge_vertices = [_nearest_vertex(point) for point in working]
        edge_polyline = [mesh_points[index] for index in edge_vertices]
        if len(edge_polyline) < 2:
            edge_polyline = list(working)
        edge_targets = []
        edge_distances_before = []
        for point in working:
            edge_point, edge_distance = _closest_polyline_point(point, edge_polyline)
            edge_targets.append(edge_point)
            edge_distances_before.append(edge_distance)

        targets = []
        failed = []
        for name, proposal in zip(names, edge_targets):
            closest, normal = query.mesh_fn.getClosestPointAndNormal(
                om.MPoint(proposal), om.MSpace.kWorld
            )[:2]
            surface = om.MVector(closest.x, closest.y, closest.z)
            normal = om.MVector(normal)
            target = (surface.x, surface.y, surface.z)
            for direction in (-normal, normal):
                candidate = surface + (direction * inset)
                candidate_tuple = (candidate.x, candidate.y, candidate.z)
                if query.point_inside(candidate_tuple):
                    target = candidate_tuple
                    break
            if not query.point_inside(target):
                target, success = _bounded_move_inside(
                    query,
                    target,
                    query.diagonal * 0.02,
                )
                if not success:
                    failed.append(name)
                    target = tuple(cmds.xform(
                        by_name[name], query=True, worldSpace=True, translation=True
                    ))
            targets.append(target)
        for name, target in zip(names, targets):
            _set_joint_world_translation_preserving_children(by_name[name], target)
        after = [om.MVector(*target) for target in targets]
        report["sides"][side] = {
            "joint_count": len(names),
            "roughness_before": _roughness(before),
            "roughness_after": _roughness(after),
            "edge_path_vertex_count": len(edge_vertices),
            "edge_loop_seed": int(seed_edge),
            "edge_loop_edge_count": len(loop_edges),
            "edge_loop_candidate_count": len(loop_candidates),
            "max_edge_distance_before": max(edge_distances_before or [0.0]),
            "max_edge_distance_after": max(
                _closest_polyline_point(point, edge_polyline)[1]
                for point in after
            ),
            "failed_projection": failed,
            "positions": {
                name: target for name, target in zip(names, targets)
            },
        }
    return report

def fit_studio_lip_joints_to_surface(
    mesh: str,
    namespace: str = "",
    iterations: int = 8,
    strength: float = 1.0,
) -> Dict[str, object]:
    """Author two clean, symmetric lip arcs from mesh-fitted face anchors.

    The approved center and commissure pivots are anchors. Only the four
    intermediate pivots on each half are faired; this prevents the upper and
    lower passes from fighting over their shared corners. The front-view curve
    is an elliptical half-arc. Depth comes from the frontmost facial-shell
    intersection at each clean X/Y sample, rather than a nearest hit that can
    jump to the oral cavity. This keeps the arc smooth in front view and
    registered to the actual lip surface in profile.
    """
    del iterations
    query = _cached_mesh_interior_query(mesh)
    inset = max(query.diagonal * 0.00015, query.tolerance * 6.0)
    strength = max(0.0, min(float(strength), 1.0))
    placed = {}
    roughness = {}
    row_joint_names = {}
    projected = []
    failed_projection = []
    missing_required = []
    max_surface_distance = 0.0

    def _position(name):
        joint = _find_template_joint(name, namespace)
        if not joint:
            return None
        return tuple(cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))

    for row in ("upper", "lower"):
        center_name = "c_{0}_lip".format(row)
        center = _position(center_name)
        left_corner = _position("l_lip_corner1")
        right_corner = _position("r_lip_corner1")
        if center is None or left_corner is None or right_corner is None:
            missing_required.extend([
                name for name, point in (
                    (center_name, center),
                    ("l_lip_corner1", left_corner),
                    ("r_lip_corner1", right_corner),
                ) if point is None
            ])
            continue
        final_names = (
            ["r_lip_corner1"]
            + ["r_{0}_lip{1}".format(row, index) for index in (1, 2, 3, 4)]
            + [center_name]
            + ["l_{0}_lip{1}".format(row, index) for index in (4, 3, 2, 1)]
            + ["l_lip_corner1"]
        )
        before = []
        for name in final_names:
            point = _position(name)
            if point is None:
                missing_required.append(name)
                before = []
                break
            before.append(om.MVector(*point))
        if not before:
            continue

        # Author one elliptical half-arc from the center to each approved
        # corner. Equal angular steps give stable spacing and let asymmetric
        # characters retain their own left/right commissure anchors.
        # This is flat at the center and steepens naturally into the commissure,
        # matching the visible vermilion border without dropping the upper row
        # through the mouth opening. Apply the same curve to depth: independent
        # per-joint surface rays reproduce polygon noise in side view, while
        # interpolation between two approved inset anchors stays within the
        # facial volume and produces one coherent three-dimensional arc.
        def _normalized_roughness(points):
            length = sum(
                (points[index] - points[index - 1]).length()
                for index in range(1, len(points))
            )
            if length <= 1.0e-8:
                return 0.0
            return float(sum(
                (points[index - 1] - (points[index] * 2.0) + points[index + 1]).length()
                for index in range(1, len(points) - 1)
            ) / length)

        def _front_roughness(points):
            return _normalized_roughness([
                om.MVector(point.x, point.y, 0.0) for point in points
            ])

        row_joint_names[row] = []
        # Center and corner positions are intentionally not written. They are
        # stable anatomical anchors and the corner is shared by both rows.
        center_value = om.MVector(*center)
        for side, corner in (("l", left_corner), ("r", right_corner)):
            corner_value = om.MVector(*corner)
            for step, index in enumerate((4, 3, 2, 1), 1):
                joint_name = "{0}_{1}_lip{2}".format(side, row, index)
                joint = _find_template_joint(joint_name, namespace)
                if not joint:
                    missing_required.append(joint_name)
                    continue
                current = om.MVector(*_position(joint_name))
                angle = (float(step) / 5.0) * (math.pi * 0.5)
                lateral_fraction = math.sin(angle)
                center_weight = math.cos(angle)
                proposal = om.MVector(
                    center_value.x + (
                        (corner_value.x - center_value.x) * lateral_fraction
                    ),
                    corner_value.y + (
                        (center_value.y - corner_value.y) * center_weight
                    ),
                    corner_value.z + (
                        (center_value.z - corner_value.z) * center_weight
                    ),
                )
                target_vector = (
                    current * (1.0 - strength)
                ) + (proposal * strength)
                # Always use the outermost +Z shell. Around an open mouth,
                # choosing the interval nearest the proposal can select teeth,
                # tongue, or the inner oral wall and pull the joint off the lip.
                intervals = query.axis_intervals(
                    (target_vector.x, target_vector.y, target_vector.z),
                    "z",
                )
                front = max(intervals, key=lambda span: span[1], default=None)
                if not front or front[1] - front[0] <= inset:
                    failed_projection.append(joint_name)
                    continue
                target_vector.z = front[1] - inset
                projected.append(joint_name)
                target = (target_vector.x, target_vector.y, target_vector.z)
                placed[joint_name] = target
                row_joint_names[row].append(joint_name)
                closest = query.mesh_fn.getClosestPoint(
                    om.MPoint(target_vector), om.MSpace.kWorld
                )[0]
                max_surface_distance = max(
                    max_surface_distance,
                    float((
                        om.MVector(closest.x, closest.y, closest.z)
                        - target_vector
                    ).length()),
                )

        final_points = []
        for final_name in final_names:
            point = placed.get(final_name) or _position(final_name)
            if point is not None:
                final_points.append(om.MVector(*point))
        roughness[row] = {
            "before": _normalized_roughness(before),
            "after": _normalized_roughness(final_points),
            "front_before": _front_roughness(before),
            "front_after": _front_roughness(final_points),
        }
    missing_required = sorted(set(missing_required))
    surface_tolerance = max(inset * 1.5, query.tolerance * 20.0)
    if missing_required:
        cmds.error(
            "Studio lip arc fit is missing required joints: {0}".format(
                ", ".join(missing_required)
            )
        )
    if failed_projection:
        cmds.error(
            "Studio lip arc could not reach the outer facial shell for: {0}".format(
                ", ".join(sorted(set(failed_projection)))
            )
        )
    if len(placed) != 16:
        cmds.error(
            "Studio lip arc placed {0} intermediate joints; expected 16.".format(
                len(placed)
            )
        )
    if max_surface_distance > surface_tolerance:
        cmds.error(
            "Studio lip arc surface distance {0:.6f} exceeded {1:.6f}.".format(
                max_surface_distance, surface_tolerance
            )
        )
    # The rows share corners. Never partially change one row if the other
    # cannot be validated against its anatomical anchors and skin.
    for name, target in placed.items():
        _set_joint_world_translation_preserving_children(_find_template_joint(name, namespace), target)
    return {
        "placed": placed,
        "placed_count": len(placed),
        "anchors_preserved": [
            "c_upper_lip", "c_lower_lip", "l_lip_corner1", "r_lip_corner1",
        ],
        "row_joint_names": row_joint_names,
        "projected": projected,
        "failed_projection": failed_projection,
        "max_surface_distance": max_surface_distance,
        "surface_tolerance": surface_tolerance,
        "roughness": roughness,
    }


def fit_studio_eyelid_joints_to_surface(
    mesh: str,
    root: str,
    namespace: str = "",
) -> Dict[str, object]:
    """Collapse eyelid roots to each eye and ray their tips onto the lid skin."""
    del namespace
    query = _cached_mesh_interior_query(mesh)
    by_name = _mapped_eye_nodes(root)
    mapped_tips = solve_reference_eyelid_tip_points(mesh)
    mapped_eye_centers = solve_reference_eye_centers(mesh, mapped_tips)
    mapped_tips, smoothing_report = smooth_reference_eyelid_tip_points(mapped_tips)
    inset = max(query.diagonal * 0.0002, query.tolerance * 8.0)
    collapsed = []
    projected = []
    failed = []
    max_surface_distance = 0.0
    projection_sources = {}
    for eye_name, _, tips in _eye_chains():
        eye = by_name.get(eye_name)
        if not eye:
            continue
        if eye_name in mapped_eye_centers:
            _set_joint_world_translation_preserving_children(eye, mapped_eye_centers[eye_name])
        center = om.MVector(
            *cmds.xform(eye, query=True, worldSpace=True, translation=True)
        )
        for tip in tips:
            name = tip.replace("eyelidTip", "eyelid")
            if name in by_name:
                _set_joint_world_translation_preserving_children(
                    by_name[name], (center.x, center.y, center.z)
                )
                collapsed.append(name)

        for name in tips:
            joint = by_name.get(name)
            if not joint:
                continue
            proposal = om.MVector(*mapped_tips[name]) if name in mapped_tips else om.MVector(
                *cmds.xform(joint, query=True, worldSpace=True, translation=True)
            )
            direction = proposal - center
            reach = direction.length()
            if not math.isfinite(reach) or reach <= inset:
                failed.append(name)
                continue
            direction.normalize()
            # A ray from the eye can meet the socket, inner lid and outer
            # skin. Restrict the search to the local portion of the ray near
            # the mapped skin landmark, never the opposite side of the head.
            search_radius = reach * .5
            hits = query._ray_hits(
                (center.x, center.y, center.z),
                om.MFloatVector(direction.x, direction.y, direction.z),
                reach + search_radius,
            )
            candidates = [om.MVector(hit.x, hit.y, hit.z) for hit in hits]
            surface = min(candidates, key=lambda p: (p - proposal).length(), default=None)
            if surface is not None and (surface - proposal).length() <= search_radius:
                projection_sources[name] = "local_ray"
            else:
                # Extreme infant/elder proportions can make an approved tip
                # direction graze the eyelid mesh.  The transferred proposal
                # is still local, so its closest surface point is a stable
                # fallback and avoids leaving a lid segment unplaced.
                closest = query.mesh_fn.getClosestPoint(
                    om.MPoint(proposal), om.MSpace.kWorld
                )[0]
                surface = om.MVector(closest.x, closest.y, closest.z)
                inward = center - surface
                if inward.length() <= inset or (surface - proposal).length() > search_radius:
                    failed.append(name)
                    continue
                inward.normalize()
                direction = -inward
                projection_sources[name] = "local_closest_point"
            target = surface - (direction * inset)
            _set_joint_world_translation_preserving_children(joint, (target.x, target.y, target.z))
            closest = query.mesh_fn.getClosestPoint(
                om.MPoint(target), om.MSpace.kWorld
            )[0]
            distance = (
                om.MVector(closest.x, closest.y, closest.z) - target
            ).length()
            max_surface_distance = max(max_surface_distance, float(distance))
            projected.append(name)
    return {
        "eye_center_source": (
            "scene_eye_mesh_center"
            if mapped_eye_centers
            else "existing_eye_pivot"
        ),
        "eye_centers": mapped_eye_centers,
        "unverified_pivots": [name for name in ("l_eye", "r_eye")
                              if name in by_name and name not in mapped_eye_centers],
        "projection_sources": projection_sources,
        "smoothing": smoothing_report,
        "collapsed_root_count": len(collapsed),
        "projected_tip_count": len(projected),
        "failed_projection": failed,
        "max_surface_distance": max_surface_distance,
    }
