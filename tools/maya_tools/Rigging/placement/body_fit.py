"""Fit a biped to a mesh and check the position of each proposed joint."""

from __future__ import annotations
import math
from typing import Dict, List, Optional, Tuple
import maya.cmds as cmds
import maya.api.OpenMaya as om

from .body_landmarks import (
    enforce_limb_planarity,
    refine_shoulder_landmarks,
    refine_leg_landmarks,
    refine_foot_landmarks,
)
from .joint_mapping import (
    placement_frame_from_mapping,
    mapped_anatomical_joints,
    mapped_hierarchy_missing_slots,
    mapped_hierarchy_requested,
    _mapped_finger_chains,
)
from .mesh_sections import (
    _as_mesh_transform,
    get_mesh_bounds,
    analyze_mesh_for_joint_placement,
    MeshInteriorQuery,
    _cached_mesh_interior_query,
    point_from_normalized_bounds,
    _logical_mesh_bounds,
    _bounded_move_inside,
)
from .reference_landmarks import (
    solve_reference_corpus_points,
)
from .reference_meshes import (
    _supported_studio_spine,
    solve_studio_reference_points,
)
from .skeleton_layout import (
    Vector3,
    DEFAULT_PLACEMENT_TEMPLATE,
    PlacementFrame,
    MeshPlacementReport,
    BIPED_PROPORTIONS,
    PARENT_MAP,
    BUILD_ORDER,
    TEMPLATE_CORE_JOINTS,
    NON_DEFORM_PLACEMENT_ROLES,
    PLACEMENT_SECTION_AXES,
)
from .template_points import (
    solve_studio_template_points,
)


def solve_mapped_hierarchy_points(
    mesh: str,
    joint_map: dict,
    template_path: str = DEFAULT_PLACEMENT_TEMPLATE,
) -> Tuple[Dict[str, Vector3], Dict[str, float]]:
    """Use the active rig mapping as the proportion and hierarchy proposal."""
    missing = mapped_hierarchy_missing_slots(joint_map)
    if missing:
        raise RuntimeError(
            "Mapped placement is incomplete: {0}".format(", ".join(missing))
        )
    canonical_joints = mapped_anatomical_joints(joint_map)
    source_points = {
        name: tuple(cmds.xform(joint, query=True, worldSpace=True, translation=True))
        for name, joint in canonical_joints.items()
    }
    frame = placement_frame_from_mapping(joint_map)
    logical_source_points = {
        name: frame.world_to_logical(point) for name, point in source_points.items()
    }
    # Complete HIK assignments provide their own scale and landmarks. A
    # detached studio template is needed only for missing optional anatomy.
    if template_path:
        fallback, confidence = solve_studio_template_points(mesh, template_path=template_path)
    else:
        fallback, confidence = solve_basic_biped_points(mesh)
    # The default-template fallback is Y-up. Convert it through normalized mesh
    # coordinates when the mapped character uses another physical axis.
    if frame != PlacementFrame():
        default_bounds = get_mesh_bounds(mesh)
        logical_bounds = _logical_mesh_bounds(mesh, frame)
        converted_fallback = {}
        for name, point in fallback.items():
            normalized = (
                (point[0] - default_bounds["center"].x) / max(default_bounds["width"], 1.0e-6),
                (point[1] - default_bounds["min"].y) / max(default_bounds["height"], 1.0e-6),
                (point[2] - default_bounds["center"].z) / max(default_bounds["depth"], 1.0e-6),
            )
            logical_point = (
                logical_bounds["center"].x + normalized[0] * logical_bounds["width"],
                logical_bounds["min"].y + normalized[1] * logical_bounds["height"],
                logical_bounds["center"].z + normalized[2] * logical_bounds["depth"],
            )
            converted_fallback[name] = frame.logical_to_world(logical_point)
        fallback = converted_fallback
    bounds = _logical_mesh_bounds(mesh, frame)
    values = list(logical_source_points.values())
    source_min_y = min(point[1] for point in values)
    source_max_y = max(point[1] for point in values)
    if "head" in logical_source_points and "neck" in logical_source_points:
        head_y = logical_source_points["head"][1]
        neck_y = logical_source_points["neck"][1]
        source_max_y = max(source_max_y, head_y + max(head_y - neck_y, 0.0) * 0.35)
    source_height = max(source_max_y - source_min_y, 1.0e-6)
    # A hand slot denotes the wrist. Using wrists as silhouette extrema
    # drives them onto the fingertips and collapses the terminal links.
    lateral_extent = [point[0] for point in values]
    for chain in _mapped_finger_chains(joint_map):
        if chain:
            tip = cmds.xform(chain[-1], query=True, worldSpace=True, translation=True)
            lateral_extent.append(frame.world_to_logical(tip)[0])
    source_min_x = min(lateral_extent)
    source_max_x = max(lateral_extent)
    source_width = max(source_max_x - source_min_x, 1.0e-6)
    center_names = (
        "origin", "pelvis", "spine_01", "spine_02", "spine_03",
        "spine_04", "neck", "head",
    )
    center_points = [logical_source_points[name] for name in center_names if name in logical_source_points]
    source_center_x = sum(point[0] for point in center_points) / float(len(center_points))
    source_center_z = sum(point[2] for point in center_points) / float(len(center_points))
    target_center = bounds["center"]
    target_min = bounds["min"]
    mapped_points = {}
    for name, point in logical_source_points.items():
        logical_point = (
            target_center.x + ((point[0] - source_center_x) / source_width) * bounds["width"],
            target_min.y + ((point[1] - source_min_y) / source_height) * bounds["height"],
            target_center.z + ((point[2] - source_center_z) / source_height) * bounds["height"],
        )
        mapped_points[name] = frame.logical_to_world(logical_point)
        confidence[name] = 0.82
    fallback.update(mapped_points)

    # Fill anatomical roles that HIK does not expose from neighboring mapped
    # joints, not from an unrelated hierarchy. This keeps variable spine counts
    # ordered and makes terminal helpers inherit the user's proportions.
    spine_chain = ("pelvis", "spine_01", "spine_02", "spine_03", "spine_04", "neck")
    known_indices = [index for index, name in enumerate(spine_chain) if name in mapped_points]
    for index, name in enumerate(spine_chain):
        if name in mapped_points:
            continue
        lower = max((item for item in known_indices if item < index), default=None)
        upper = min((item for item in known_indices if item > index), default=None)
        if lower is None or upper is None:
            continue
        amount = (index - lower) / float(upper - lower)
        lower_point = fallback[spine_chain[lower]]
        upper_point = fallback[spine_chain[upper]]
        fallback[name] = tuple(
            lower_point[axis] + ((upper_point[axis] - lower_point[axis]) * amount)
            for axis in range(3)
        )
        confidence[name] = 0.76

    for tip_name, end_name, parent_name, extension in (
        ("head_tip", "head", "neck", 0.35),
        ("l_hand_tip", "l_hand", "l_lowerarm", 0.25),
        ("r_hand_tip", "r_hand", "r_lowerarm", 0.25),
        ("l_toeTip", "l_toe", "l_ankle", 0.45),
        ("r_toeTip", "r_toe", "r_ankle", 0.45),
    ):
        if end_name not in fallback or parent_name not in fallback:
            continue
        end_point = fallback[end_name]
        parent_point = fallback[parent_name]
        fallback[tip_name] = tuple(
            end_point[axis] + ((end_point[axis] - parent_point[axis]) * extension)
            for axis in range(3)
        )
        confidence[tip_name] = 0.70
    return fallback, confidence


def solve_basic_biped_points(mesh: str) -> Tuple[Dict[str, Vector3], Dict[str, float]]:
    """
    Return first-pass biped joint positions.

    The current implementation is proportional, with confidence set low/medium.
    This gives a stable baseline that can later be refined by landmark or mesh
    cross-section solvers without changing the downstream rigging code.
    """
    bounds = get_mesh_bounds(mesh)
    points = {
        name: point_from_normalized_bounds(bounds, normalized)
        for name, normalized in BIPED_PROPORTIONS.items()
    }
    diagonal = om.MVector(bounds["width"], bounds["height"], bounds["depth"]).length()
    points = enforce_limb_planarity(points, minimum_bend=diagonal * 0.005)
    confidence = {name: 0.50 for name in points}

    # Spine/head centerline tends to be more reliable from bbox proportions.
    for name in ["origin", "pelvis", "spine_01", "spine_02", "spine_03", "spine_04", "neck", "head"]:
        confidence[name] = 0.65

    return points, confidence


def validate_points_inside_mesh(
    mesh: str,
    points: Dict[str, Vector3],
    query: Optional[MeshInteriorQuery] = None,
) -> List[str]:
    """Return deform landmarks whose positions cannot be verified in the mesh."""
    query = query or _cached_mesh_interior_query(mesh)
    terminal_roles = {
        "head_tip",
        "l_hand_tip", "r_hand_tip",
        "l_toeTip", "r_toeTip",
    }
    surface_tolerance = max(query.diagonal * 0.005, query.tolerance * 20.0)
    outside = []
    for name, point in points.items():
        if name in NON_DEFORM_PLACEMENT_ROLES or query.point_inside(point):
            continue
        if name in terminal_roles:
            closest = query.mesh_fn.getClosestPoint(
                om.MPoint(*point), om.MSpace.kWorld
            )[0]
            distance = om.MVector(
                closest.x - point[0],
                closest.y - point[1],
                closest.z - point[2],
            ).length()
            if distance <= surface_tolerance:
                continue
        outside.append(name)
    return outside


def straighten_core_spine_points(
    points: Dict[str, Vector3],
    query: Optional["MeshInteriorQuery"] = None,
) -> Dict[str, Vector3]:
    """Keep the fitted spine on one straight pelvis-to-neck centerline.

    Preserve the target mesh's fitted vertebral heights and end pivots; remove
    independent depth/lateral recentering from intermediate vertebrae, which
    otherwise produces a visibly kinked chain.
    """
    result = dict(points)
    if "pelvis" not in result or "neck" not in result:
        return result
    start = om.MVector(*result["pelvis"])
    end = om.MVector(*result["neck"])
    y_span = end.y - start.y
    if abs(y_span) <= 1.0e-8:
        return result

    chain = ["pelvis", "spine_01", "spine_02", "spine_03", "spine_04", "neck"]
    if any(name not in result for name in chain):
        return result
    old_heights = [float(result[name][1]) for name in chain]
    direction = 1.0 if y_span > 0.0 else -1.0
    ordered_heights = [value * direction for value in old_heights]
    ordered_span = ordered_heights[-1] - ordered_heights[0]
    if ordered_span <= 1.0e-8:
        return result
    minimum_gap = max(
        (query.diagonal * 0.003) if query is not None else ordered_span * 0.005,
        1.0e-6,
    )
    gap_count = len(chain) - 1
    if minimum_gap * gap_count >= ordered_span:
        minimum_gap = ordered_span / float(gap_count + 1)

    gaps = [
        max(0.0, upper - lower)
        for lower, upper in zip(ordered_heights, ordered_heights[1:])
    ]
    if any(gap < minimum_gap for gap in gaps):
        # Redistribute only when a segment is effectively collapsed. Keep both
        # endpoints fixed and preserve the original relative spacing wherever
        # there is room, while enforcing a small anatomical minimum per link.
        excess = [max(0.0, gap - minimum_gap) for gap in gaps]
        remaining = ordered_span - (minimum_gap * gap_count)
        excess_total = sum(excess)
        if excess_total <= 1.0e-8:
            repaired_gaps = [ordered_span / float(gap_count)] * gap_count
        else:
            repaired_gaps = [
                minimum_gap + (value / excess_total) * remaining
                for value in excess
            ]
        repaired_heights = [ordered_heights[0]]
        for gap in repaired_gaps:
            repaired_heights.append(repaired_heights[-1] + gap)
        repaired_heights[-1] = ordered_heights[-1]
    else:
        repaired_heights = ordered_heights

    for index, name in enumerate(chain[1:-1], start=1):
        fraction = (repaired_heights[index] - repaired_heights[0]) / ordered_span
        target = tuple(
            start[axis] + ((end[axis] - start[axis]) * fraction)
            for axis in range(3)
        )
        if query is None or query.point_inside(target):
            result[name] = target
    return result


def validate_anatomical_layout(
    points: Dict[str, Vector3],
    bounds: Dict[str, object],
    frame: Optional[PlacementFrame] = None,
) -> List[str]:
    """Return actionable hierarchy/order problems in an otherwise valid volume solution."""
    frame = frame or PlacementFrame()
    if frame != PlacementFrame():
        logical_points = {name: frame.world_to_logical(point) for name, point in points.items()}
        logical_bounds = _logical_mesh_bounds(bounds["mesh"], frame)
        logical_bounds["mesh"] = bounds["mesh"]
        return validate_anatomical_layout(logical_points, logical_bounds)
    issues = []
    diagonal = max(
        om.MVector(bounds["width"], bounds["height"], bounds["depth"]).length(),
        0.001,
    )
    minimum_bone_length = diagonal * 0.003

    if "origin" in points and "pelvis" in points:
        origin = points["origin"]
        pelvis = points["pelvis"]
        if abs(origin[0] - pelvis[0]) > max(bounds["width"] * 0.02, 1.0e-5):
            issues.append("origin must be centered beneath the pelvis")
        origin_depth_tolerance = max(
            bounds["depth"] * 0.08,
            bounds["height"] * 0.04,
            1.0e-5,
        )
        if abs(origin[2] - pelvis[2]) > origin_depth_tolerance:
            issues.append("origin depth must align beneath the pelvis")
        if abs(origin[1] - bounds["min"].y) > max(bounds["height"] * 0.015, 1.0e-5):
            issues.append("origin must remain on the character ground plane")

    # In the authored studio hierarchy, spine5_Tip is a short connector at
    # the base of the neck. Approved rigs intentionally place neck1 at or
    # very near that pivot (0.0-0.14 cm across the reference corpus), so a
    # generic minimum-bone-length check incorrectly rejects known-good fits.
    short_template_links = {("spine_04", "neck")}
    for child, parent in PARENT_MAP.items():
        if child not in points or parent not in points:
            continue
        child_v = om.MVector(*points[child])
        parent_v = om.MVector(*points[parent])
        if (
            (parent, child) not in short_template_links
            and (child_v - parent_v).length() < minimum_bone_length
        ):
            issues.append("{0}->{1} has near-zero length".format(parent, child))

    ascending_chains = (
        ("pelvis", "spine_01", "spine_02", "spine_03", "spine_04", "neck", "head", "head_tip"),
    )
    descending_chains = (
        ("l_thigh", "l_knee", "l_ankle"),
        ("r_thigh", "r_knee", "r_ankle"),
    )
    for chain in ascending_chains:
        for lower, upper in zip(chain, chain[1:]):
            if lower not in points or upper not in points:
                continue
            if (lower, upper) in short_template_links:
                # Permit the intentional coincident/near-coincident helper
                # pivot, but still reject a clearly inverted neck joint.
                if points[upper][1] < points[lower][1] - minimum_bone_length:
                    issues.append("{0} must be above {1}".format(upper, lower))
            elif points[upper][1] <= points[lower][1]:
                issues.append("{0} must be above {1}".format(upper, lower))
    for chain in descending_chains:
        for upper, lower in zip(chain, chain[1:]):
            if upper in points and lower in points and points[lower][1] >= points[upper][1]:
                issues.append("{0} must be below {1}".format(lower, upper))

    centerline_values = [
        points[name][0]
        for name in ("pelvis", "spine_01", "spine_02", "spine_03", "spine_04", "neck", "head")
        if name in points
    ]
    center_x = sum(centerline_values) / float(len(centerline_values)) if centerline_values else bounds["center"].x
    side_tolerance = max(bounds["width"] * 0.002, 1.0e-5)
    for name, point in points.items():
        if name.startswith("l_") and point[0] <= center_x + side_tolerance:
            issues.append("{0} crossed the character centerline".format(name))
        elif name.startswith("r_") and point[0] >= center_x - side_tolerance:
            issues.append("{0} crossed the character centerline".format(name))

    lateral_chains = (
        ("l_clavicle", "l_upperarm", "l_lowerarm", "l_hand", "l_hand_tip", 1.0),
        ("r_clavicle", "r_upperarm", "r_lowerarm", "r_hand", "r_hand_tip", -1.0),
    )
    for *chain, direction in lateral_chains:
        for inner, outer in zip(chain, chain[1:]):
            if inner in points and outer in points:
                if (points[outer][0] - points[inner][0]) * direction <= 0.0:
                    issues.append("{0} must remain lateral to {1}".format(outer, inner))

    # Plane membership alone does not prevent a chain from folding back across
    # itself. Require successive core segments to continue generally forward
    # through elbows, knees, and the spine.
    continuity_chains = (
        ("l_clavicle", "l_upperarm", "l_lowerarm", "l_hand"),
        ("r_clavicle", "r_upperarm", "r_lowerarm", "r_hand"),
        ("l_thigh", "l_knee", "l_ankle"),
        ("r_thigh", "r_knee", "r_ankle"),
        ("pelvis", "spine_01", "spine_02", "spine_03", "spine_04", "neck", "head"),
    )
    for chain in continuity_chains:
        for start_name, bend_name, end_name in zip(chain, chain[1:], chain[2:]):
            if not all(name in points for name in (start_name, bend_name, end_name)):
                continue
            incoming = om.MVector(*points[bend_name]) - om.MVector(*points[start_name])
            outgoing = om.MVector(*points[end_name]) - om.MVector(*points[bend_name])
            if incoming.length() <= minimum_bone_length or outgoing.length() <= minimum_bone_length:
                continue
            # Allow ordinary anatomical curvature (especially at the base of the
            # neck), but reject a substantial reversal such as an arm segment
            # snapping back across the torso to find an unrelated volume.
            if (incoming.normal() * outgoing.normal()) <= -0.25:
                issues.append(
                    "{0}->{1}->{2} folds back on itself".format(
                        start_name, bend_name, end_name
                    )
                )

    for side in ("l", "r"):
        ankle_name = "{0}_ankle".format(side)
        toe_name = "{0}_toe".format(side)
        tip_name = "{0}_toeTip".format(side)
        if all(name in points for name in (ankle_name, toe_name, tip_name)):
            ankle_to_toe = om.MVector(*points[toe_name]) - om.MVector(*points[ankle_name])
            toe_to_tip = om.MVector(*points[tip_name]) - om.MVector(*points[toe_name])
            if (
                ankle_to_toe.length() > minimum_bone_length
                and toe_to_tip.length() > minimum_bone_length
                and (ankle_to_toe.normal() * toe_to_tip.normal()) <= 0.0
            ):
                issues.append("{0}->{1}->{2} reverses through the forefoot".format(
                    ankle_name, toe_name, tip_name
                ))

    foot_height_tolerance = bounds["height"] * 0.04
    for side in ("l", "r"):
        ankle_name = "{0}_ankle".format(side)
        for toe_name in ("{0}_toe".format(side), "{0}_toeTip".format(side)):
            if ankle_name in points and toe_name in points:
                if points[toe_name][1] > points[ankle_name][1] + foot_height_tolerance:
                    issues.append(
                        "{0} is implausibly above {1}".format(toe_name, ankle_name)
                    )
    return issues


def _supported_terminal(query, parent, tip):
    """Shorten an overextended endpoint along its own bone to the first exit.

    Using the parent's interval keeps the tip on the same part of the mesh.
    A nearby disconnected surface is never a replacement for a missing digit.
    """
    if not query.point_inside(parent):
        return tip
    axis = om.MVector(*tip) - om.MVector(*parent)
    length = axis.length()
    if length <= query.tolerance:
        return tip
    axis.normalize()
    hits = query._ray_hits(parent, om.MFloatVector(axis.x, axis.y, axis.z), length)
    inset = max(query.tolerance * 20.0, query.bounds["height"] * 0.001)
    for hit in hits:
        distance = (om.MVector(hit.x, hit.y, hit.z) - om.MVector(*parent)) * axis
        if distance <= query.tolerance:
            continue
        if distance < max(2.0 * inset, length * 0.25):
            return tip
        target = tuple(om.MVector(*parent) + axis * (distance - inset))
        return target if query.point_inside(target) else tip
    return tip


def _supported_toe_terminal(query, ankle, ball, tip):
    """Use the ball's own forefoot section when a sloping ray exits between toes."""
    if not query.point_inside(ball):
        return tip
    sign = 1 if ball[2] > ankle[2] else -1
    reach = (tip[2] - ball[2]) * sign
    if reach <= query.tolerance:
        return tip
    inset = max(query.tolerance * 20, query.bounds["height"] * 0.001)
    for low, high in query.axis_intervals(ball, "z"):
        if low <= ball[2] <= high:
            edge = high if sign > 0 else low
            distance = (edge - ball[2]) * sign - inset
            if max(inset, reach * 0.25) <= distance < reach:
                target = (ball[0], ball[1], ball[2] + sign * distance)
                if query.point_inside(target):
                    return target
    return tip


def solve_production_biped_points(
    mesh: str,
    landmark_points: Optional[Dict[str, Vector3]] = None,
    template_path: str = DEFAULT_PLACEMENT_TEMPLATE,
    joint_map: Optional[dict] = None,
    use_topology_reference: bool = False,
) -> Tuple[
    Dict[str, Vector3],
    Dict[str, float],
    MeshPlacementReport,
    List[str],
    Dict[str, float],
]:
    """
    Place a biped template using proposals plus mesh-volume verification.

    ``landmark_points`` is the integration seam for an ML or vision provider.
    Known joint names override the proportional proposal, but every override is
    still recentered and validated against the Maya mesh. Unknown landmarks are
    ignored so a provider cannot accidentally alter the output contract.
    """
    mesh = _as_mesh_transform(mesh)
    using_mapped_hierarchy = mapped_hierarchy_requested(joint_map)
    if not using_mapped_hierarchy:
        bounds = get_mesh_bounds(mesh)
        # The unmapped studio solver fits slices along world Y. A long,
        # shallow Z-up body would otherwise be sliced from back to chest.
        if bounds["depth"] > 1.5 * max(bounds["height"], 1.0e-8):
            raise ValueError("Studio placement requires a Y-up character mesh. "
                             "Orient the upright body or supply an existing skeleton mapping.")
    report = analyze_mesh_for_joint_placement(mesh)
    query = _cached_mesh_interior_query(mesh)
    placement_frame = placement_frame_from_mapping(joint_map) if using_mapped_hierarchy else PlacementFrame()

    # When the target has a matching approved topology reference with the full
    # core hierarchy, transfer those authored core landmarks directly. The
    # generic volume refinements below are valuable for new topology, but can
    # move known-good anchors (especially shoulders and toes) away from the
    # approved fit on a topology-matched character.
    if not using_mapped_hierarchy and use_topology_reference:
        evidence = {}
        topology_points, _ = solve_studio_reference_points(mesh, diagnostics=evidence)
        topology_core = {}
        for canonical_name, template_name in TEMPLATE_CORE_JOINTS.items():
            candidates = [template_name]
            if canonical_name == "neck":
                # Older approved scenes use ``neck`` where the current studio
                # template calls the same anatomical pivot ``neck1``.
                candidates.append("neck")
            source_name = next(
                (candidate for candidate in candidates if candidate in topology_points),
                None,
            )
            if source_name:
                topology_core[canonical_name] = topology_points[source_name]
        if len(topology_core) == len(TEMPLATE_CORE_JOINTS):
            confidence = {name: 0.99 for name in topology_core}
            for name, point in (landmark_points or {}).items():
                if name in topology_core and len(point) == 3:
                    topology_core[name] = tuple(float(value) for value in point)
                    confidence[name] = 0.72
            # Keep a verified interior pivot. The narrowest cross-section can
            # be on the shin or above the ankle, far from the joint center.
            for side in ("l", "r"):
                for role in ("knee", "ankle", "toe", "toeTip"):
                    name = side + "_" + role
                    if name not in (landmark_points or {}) and not query.point_inside(topology_core[name]):
                        topology_core[name], _ = _bounded_move_inside(
                            query, topology_core[name], query.bounds["height"] * 0.025
                        )
            if "head_tip" not in (landmark_points or {}) and not query.point_inside(topology_core["head_tip"]):
                topology_core["head_tip"], _ = _bounded_move_inside(
                    query, topology_core["head_tip"], query.bounds["height"] * 0.015
                )
            # A shorter crown or forefoot can extend beyond the radius of a
            # closest-point repair. Only shorten a verified outward segment.
            for parent, end in (("head", "head_tip"), ("l_toe", "l_toeTip"), ("r_toe", "r_toeTip")):
                if end in (landmark_points or {}) or query.point_inside(topology_core[end]):
                    continue
                tip = _supported_terminal(query, topology_core[parent], topology_core[end])
                if end.endswith("_toeTip") and not query.point_inside(tip):
                    tip = _supported_toe_terminal(
                        query, topology_core[end[:2] + "ankle"], topology_core[parent], tip
                    )
                topology_core[end] = tip
            spine = _supported_studio_spine(topology_points, query, evidence)
            chain = {name: spine[role] for name, role in TEMPLATE_CORE_JOINTS.items() if role in spine}
            if chain and not (set(chain) | {"pelvis"}).intersection(landmark_points or {}):
                topology_core.update(chain)
            else:
                topology_core = straighten_core_spine_points(topology_core, query)
            outside = validate_points_inside_mesh(mesh, topology_core, query=query)
            return (
                topology_core,
                confidence,
                report,
                outside,
                {name: 0.0 for name in topology_core},
            )

    reference_seeded = set()
    topology_seeded = set()
    try:
        if using_mapped_hierarchy:
            proposals, confidence = solve_mapped_hierarchy_points(
                mesh,
                joint_map,
                template_path=template_path,
            )
        else:
            proposals, confidence, seeded_names, _reference_case = solve_reference_corpus_points(
                mesh,
                template_path=template_path,
                use_topology_reference=use_topology_reference,
            )
            reference_seeded.update(seeded_names)
            topology_seeded.update(
                name for name in seeded_names if confidence.get(name, 0.0) >= 0.98
            )
    except Exception as exc:
        if using_mapped_hierarchy:
            raise
        cmds.warning(
            "[joint_placer] Studio template proposal failed; using proportional fallback: {0}".format(exc)
        )
        proposals, confidence = solve_basic_biped_points(mesh)
    supplied_landmarks = {
        name: tuple(float(value) for value in point)
        for name, point in (landmark_points or {}).items()
        if name in proposals and len(point) == 3
    }
    proposals.update(supplied_landmarks)
    topology_seeded.difference_update(supplied_landmarks)

    # The rig reference belongs on the ground directly below the pelvis. It is
    # intentionally between the feet, not embedded in whichever foot happens
    # to be closest to the character centerline.
    if "pelvis" in proposals:
        logical_bounds = _logical_mesh_bounds(mesh, placement_frame)
        logical_pelvis = placement_frame.world_to_logical(proposals["pelvis"])
        proposals["origin"] = placement_frame.logical_to_world(
            (logical_pelvis[0], logical_bounds["min"].y, logical_pelvis[2])
        )

    resolved = {}
    clearance = {}
    for name in BUILD_ORDER:
        if name not in proposals:
            continue
        candidate = proposals[name]
        if name in NON_DEFORM_PLACEMENT_ROLES:
            resolved[name] = candidate
            clearance[name] = 0.0
            confidence[name] = max(confidence.get(name, 0.0), 0.95)
            continue
        if name in topology_seeded:
            is_inside = query.point_inside(candidate)
            if not is_inside:
                candidate, is_inside = _bounded_move_inside(
                    query, candidate, query.diagonal * 0.025
                )
            resolved[name] = candidate
            clearance[name] = 0.0
            confidence[name] = 0.99 if is_inside else 0.82
            continue
        successful_sections = 0
        section_clearances = []
        logical_axes = PLACEMENT_SECTION_AXES.get(name, ("x", "z"))
        axes = tuple(placement_frame.world_axis(axis) for axis in logical_axes)
        if name in reference_seeded and not query.point_inside(candidate):
            # Corpus anchors already encode anatomical proportions. If one is
            # just outside a new character, first inset it through the nearest
            # local surface. Running a full-axis recenter first can jump from a
            # shoulder/ankle to an unrelated torso or leg interval on complex
            # watertight characters.
            candidate, _locally_inset = query.move_inside(candidate)
        # Once an exterior proposal has been locally inset, axis intervals are
        # safe to resolve around that limb. Recenter every proposal—including
        # corpus seeds already inside the body—so depth comes from the actual
        # mesh volume instead of retaining the source character's front-view
        # projection.
        for _pass in range(2):
            for axis in axes:
                candidate, axis_clearance, success = query.recenter_axis(candidate, axis)
                successful_sections += int(success)
                if success:
                    section_clearances.append(axis_clearance)

        candidate, is_inside = query.move_inside(candidate)
        resolved[name] = candidate
        clearance[name] = min(section_clearances) if section_clearances else 0.0

        score = 0.72 if name in supplied_landmarks else confidence.get(name, 0.5)
        score += min(successful_sections, 4) * 0.04
        if is_inside:
            score += 0.12
        if not report.is_closed_manifold:
            score -= 0.15
        confidence[name] = max(0.05, min(score, 0.99))

    # Cross-section refinement operates per joint and can introduce tiny
    # out-of-plane offsets. Make the IK planes exact as the final deterministic
    # placement step, then re-run containment so a projection can never pass
    # silently when the source mesh cannot accommodate it.
    if len(topology_seeded) < 15:
        resolved = refine_leg_landmarks(
            resolved,
            query,
            frame=placement_frame,
        )
        resolved = refine_foot_landmarks(
            resolved,
            query,
            frame=placement_frame,
        )
    # Shoulder topology varies too much for an atlas seed to be authoritative.
    # Always search the target deltoid/humeral section, including dense studio
    # templates whose other body landmarks remain topology-seeded.
    resolved = refine_shoulder_landmarks(
        resolved,
        query,
        frame=placement_frame,
    )
    resolved = enforce_limb_planarity(
        resolved,
        minimum_bend=query.diagonal * 0.005,
        inside_query=query,
        frame=placement_frame,
    )
    planar_targets = dict(resolved)
    lateral_epsilon = query.diagonal * 0.0005
    for chain_names, direction in (
        (("l_upperarm", "l_lowerarm", "l_hand", "l_hand_tip"), 1.0),
        (("r_upperarm", "r_lowerarm", "r_hand", "r_hand_tip"), -1.0),
    ):
        logical_plane_start = placement_frame.world_to_logical(resolved[chain_names[0]])
        logical_plane_end = placement_frame.world_to_logical(resolved[chain_names[2]])
        plane_side_delta = logical_plane_end[0] - logical_plane_start[0]
        for parent_name, child_name in zip(chain_names, chain_names[1:]):
            if parent_name not in resolved or child_name not in resolved:
                continue
            parent_point = resolved[parent_name]
            target_point = planar_targets[child_name]
            logical_parent = placement_frame.world_to_logical(parent_point)
            logical_target = placement_frame.world_to_logical(target_point)
            is_lateral = (
                (logical_target[0] - logical_parent[0]) * direction
            ) > lateral_epsilon
            if query.point_inside(target_point) and is_lateral:
                continue
            # Search a narrow fan on the exact oblique arm plane, longest candidates
            # first. This handles wrists/fingers whose local volume curves away
            # from the straight authored segment without allowing an interval
            # query to jump across to the torso.
            delta_x = logical_target[0] - logical_parent[0]
            delta_up = logical_target[1] - logical_parent[1]
            planar_length = math.sqrt((delta_x * delta_x) + (delta_up * delta_up))
            base_angle = math.atan2(delta_up, delta_x)
            angle_offsets = [0.0]
            for degrees in range(5, 91, 5):
                angle_offsets.extend((math.radians(degrees), math.radians(-degrees)))
            repaired = None
            for step in range(100, 0, -1):
                amount = step / 100.0
                for angle_offset in angle_offsets:
                    angle = base_angle + angle_offset
                    candidate_side = (
                        logical_parent[0] + math.cos(angle) * planar_length * amount
                    )
                    plane_ratio = (
                        (candidate_side - logical_plane_start[0]) / plane_side_delta
                        if abs(plane_side_delta) > 1.0e-8 else 0.0
                    )
                    logical_candidate = (
                        candidate_side,
                        logical_parent[1] + math.sin(angle) * planar_length * amount,
                        logical_plane_start[2] + (
                            (logical_plane_end[2] - logical_plane_start[2]) * plane_ratio
                        ),
                    )
                    candidate = placement_frame.logical_to_world(logical_candidate)
                    if (
                        (logical_candidate[0] - logical_parent[0]) * direction > lateral_epsilon
                        and query.point_inside(candidate)
                    ):
                        repaired = candidate
                        break
                if repaired:
                    break
            if repaired:
                resolved[child_name] = repaired
    repair_axes = {}
    for chain_names, repair_axis in (
        (("l_thigh", "l_knee", "l_ankle"), placement_frame.world_axis("z")),
        (("r_thigh", "r_knee", "r_ankle"), placement_frame.world_axis("z")),
        (("l_toe", "l_toeTip", "r_toe", "r_toeTip"), placement_frame.world_axis("y")),
        (("pelvis", "spine_01", "spine_02", "spine_03", "spine_04", "neck", "head"), placement_frame.world_axis("z")),
    ):
        repair_axes.update({name: repair_axis for name in chain_names})
    for name, repair_axis in repair_axes.items():
        if name in resolved and not query.point_inside(resolved[name]):
            repaired, _clearance, success = query.recenter_axis(
                resolved[name], repair_axis
            )
            if success and query.point_inside(repaired):
                resolved[name] = repaired

    # Pelvis depth can change during its final cross-section/plane solve. Align
    # the non-deforming root only after those refinements so it remains exactly
    # below the finished pelvis instead of below the initial template seed.
    if "origin" in resolved and "pelvis" in resolved:
        logical_bounds = _logical_mesh_bounds(mesh, placement_frame)
        logical_pelvis = placement_frame.world_to_logical(resolved["pelvis"])
        resolved["origin"] = placement_frame.logical_to_world(
            (logical_pelvis[0], logical_bounds["min"].y, logical_pelvis[2])
        )
    resolved = straighten_core_spine_points(resolved, query)
    outside = validate_points_inside_mesh(mesh, resolved, query=query)
    for name in outside:
        confidence[name] = min(confidence.get(name, 0.0), 0.25)
    return resolved, confidence, report, outside, clearance
