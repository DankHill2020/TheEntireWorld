"""Estimate limb positions and measure how closely joints share a bend plane."""

from __future__ import annotations
import math
from typing import Dict, Optional, Sequence, Tuple
import maya.api.OpenMaya as om

from .mesh_sections import (
    _choose_interval,
    MeshInteriorQuery,
    _logical_mesh_bounds,
)
from .skeleton_layout import (
    Vector3,
    PlacementFrame,
)


def _joint_position_as_vector(points: Dict[str, Vector3], name: str) -> Optional[om.MVector]:
    value = points.get(name)
    if not value:
        return None
    return om.MVector(value[0], value[1], value[2])


def classify_arm_pose(
    points: Dict[str, Vector3],
    frame: Optional[PlacementFrame] = None,
) -> Tuple[str, float]:
    """
    Classify generated arm placement as T-pose or A-pose from shoulder-to-hand slope.

    Returns:
        tuple[str, float]: pose label and absolute arm-down angle from horizontal.
    """
    frame = frame or PlacementFrame()
    if frame != PlacementFrame():
        logical_points = {name: frame.world_to_logical(point) for name, point in points.items()}
        return classify_arm_pose(logical_points)
    samples = []
    for side in ("l", "r"):
        shoulder = _joint_position_as_vector(points, "{0}_upperarm".format(side))
        hand = _joint_position_as_vector(points, "{0}_hand".format(side))
        if not shoulder or not hand:
            continue
        delta = hand - shoulder
        horizontal = abs(delta.x)
        vertical_drop = max(0.0, shoulder.y - hand.y)
        if horizontal <= 0.0001:
            continue
        samples.append(math.degrees(math.atan2(vertical_drop, horizontal)))

    if not samples:
        return "unknown", 0.0

    angle = sum(samples) / float(len(samples))
    if angle <= 12.0:
        return "t_pose", angle
    if angle >= 22.0:
        return "a_pose", angle
    return "relaxed_t_pose", angle


def _interpolate_axis_value(
    start: Vector3,
    end: Vector3,
    sample: Vector3,
    parameter_axis: int,
    value_axis: int,
) -> float:
    denominator = end[parameter_axis] - start[parameter_axis]
    if abs(denominator) <= 1.0e-8:
        return (start[value_axis] + end[value_axis]) * 0.5
    ratio = (sample[parameter_axis] - start[parameter_axis]) / denominator
    return start[value_axis] + ((end[value_axis] - start[value_axis]) * ratio)


def enforce_limb_planarity(
    points: Dict[str, Vector3],
    minimum_bend: float = 0.0,
    inside_query: Optional["MeshInteriorQuery"] = None,
    frame: Optional[PlacementFrame] = None,
) -> Dict[str, Vector3]:
    """
    Put the primary IK chains on explicit anatomical planes.

    Arms use the template's side/up bend plane: depth is the outward hinge
    axis (local Y), so the elbow prebend must be vertical rather than drifting
    toward character-front/back. Legs and the spine use YZ planes (constant
    X). A small elbow/knee prebend is retained or introduced inside the
    corresponding plane so a rotate-plane IK solver never receives a singular
    straight chain.
    """
    result = dict(points)
    frame = frame or PlacementFrame()
    chains = [
        (["l_thigh", "l_knee", "l_ankle"], frame.side_axis),
        (["r_thigh", "r_knee", "r_ankle"], frame.side_axis),
        (["pelvis", "spine_01", "spine_02", "spine_03", "spine_04", "neck", "head"], frame.side_axis),
    ]

    for chain, fixed_axis in chains:
        values = [result[name][fixed_axis] for name in chain if name in result]
        if not values:
            continue
        plane_value = sum(values) / float(len(values))
        if inside_query is not None:
            # A numerical mean can put a perfectly planar chain just outside a
            # curved or asymmetrical limb. Evaluate the authored section values
            # as candidate planes and retain the plane containing the greatest
            # number of joints. Distance from the mean is the deterministic
            # tie-breaker, preserving the least possible shape change.
            candidates = sorted(set(values + [plane_value]))

            axis_name = next(
                axis_name
                for axis_name, (_direction, component) in inside_query._AXES.items()
                if component == fixed_axis
            )
            local_intervals = []
            expected_count = 0
            for joint_name in chain:
                if joint_name not in result:
                    continue
                expected_count += 1
                point = result[joint_name]
                interval = _choose_interval(
                    inside_query.axis_intervals(point, axis_name),
                    point[fixed_axis],
                )
                if interval is not None:
                    local_intervals.append(interval)

            # Prefer the center of the volume shared by every joint section.
            # This guarantees that an exact IK plane is genuinely supported by
            # the mesh instead of merely winning a vote from wider sections.
            shared_low = max((interval[0] for interval in local_intervals), default=0.0)
            shared_high = min((interval[1] for interval in local_intervals), default=-1.0)
            has_shared_volume = (
                len(local_intervals) == expected_count
                and shared_high - shared_low > inside_query.tolerance * 2.0
            )

            def _plane_score(candidate_value):
                inside_count = 0
                normalized_clearances = []
                for joint_name in chain:
                    if joint_name not in result:
                        continue
                    candidate_point = list(result[joint_name])
                    candidate_point[fixed_axis] = candidate_value
                    candidate_point = tuple(candidate_point)
                    is_inside = inside_query.point_inside(candidate_point)
                    inside_count += int(is_inside)
                    if not is_inside:
                        normalized_clearances.append(-1.0)
                        continue
                    interval = _choose_interval(
                        inside_query.axis_intervals(candidate_point, axis_name),
                        candidate_value,
                    )
                    if interval is None:
                        normalized_clearances.append(0.0)
                        continue
                    half_width = max((interval[1] - interval[0]) * 0.5, 1.0e-8)
                    interval_center = (interval[0] + interval[1]) * 0.5
                    normalized_clearances.append(
                        1.0 - min(abs(candidate_value - interval_center) / half_width, 1.0)
                    )
                minimum_clearance = min(normalized_clearances) if normalized_clearances else -1.0
                mean_clearance = (
                    sum(normalized_clearances) / float(len(normalized_clearances))
                    if normalized_clearances else -1.0
                )
                return (
                    inside_count,
                    minimum_clearance,
                    mean_clearance,
                    -abs(candidate_value - plane_value),
                )

            if has_shared_volume:
                if chain and chain[0].endswith("upperarm"):
                    # Shoulder height is an anatomical landmark, whereas the
                    # shared vertical-volume midpoint trends toward the lower
                    # forearm/hand mass. Preserve that landmark and clamp only
                    # if a narrower downstream section cannot contain it.
                    plane_value = max(shared_low, min(values[0], shared_high))
                else:
                    plane_value = (shared_low + shared_high) * 0.5
            else:
                plane_value = max(candidates, key=_plane_score)
        for name in chain:
            if name in result:
                point = list(result[name])
                point[fixed_axis] = plane_value
                result[name] = tuple(point)

    # Feet follow the solved hip-knee-ankle plane but must not participate in
    # choosing it. On characters with tapered or offset feet, including toe
    # samples in the vote can select a lateral foot plane that misses the thigh
    # entirely. If a toe is not contained at the ankle plane, repair it within
    # that exact plane by changing only its height/depth coordinates.
    if inside_query is not None:
        side_axis_name = next(
            axis_name
            for axis_name, (_direction, component) in inside_query._AXES.items()
            if component == frame.side_axis
        )
        for side in ("l", "r"):
            ankle_name = "{0}_ankle".format(side)
            if ankle_name not in result:
                continue
            plane_value = result[ankle_name][frame.side_axis]
            for foot_name in ("{0}_toe".format(side), "{0}_toeTip".format(side)):
                if foot_name not in result:
                    continue
                candidate = list(result[foot_name])
                candidate[frame.side_axis] = plane_value
                candidate = tuple(candidate)
                if inside_query.point_inside(candidate):
                    result[foot_name] = candidate
                    continue
                repaired, success = inside_query.move_inside_preserving_plane(
                    candidate,
                    fixed_axis=side_axis_name,
                )
                move_distance = (
                    om.MVector(*repaired) - om.MVector(*candidate)
                ).length() if success else float("inf")
                if success and move_distance <= inside_query.diagonal * 0.08:
                    result[foot_name] = repaired

    # The shoulder and hand can sit at slightly different depths. Keep those
    # anatomical anchors and interpolate elbow/hand-tip depth between them.
    # Height remains free for the rotate-Y elbow prebend required by the
    # template basis (X along the arm, Y outward, Z vertical).
    for side in ("l", "r"):
        upper_name = "{0}_upperarm".format(side)
        lower_name = "{0}_lowerarm".format(side)
        hand_name = "{0}_hand".format(side)
        tip_name = "{0}_hand_tip".format(side)
        if not all(name in result for name in (upper_name, lower_name, hand_name)):
            continue
        logical_upper = frame.world_to_logical(result[upper_name])
        logical_hand = frame.world_to_logical(result[hand_name])
        side_delta = logical_hand[0] - logical_upper[0]
        if abs(side_delta) <= 1.0e-8:
            continue

        for name in (lower_name, tip_name):
            if name not in result:
                continue
            logical_point = list(frame.world_to_logical(result[name]))
            ratio = (logical_point[0] - logical_upper[0]) / side_delta
            logical_point[2] = logical_upper[2] + (
                (logical_hand[2] - logical_upper[2]) * ratio
            )
            candidate = frame.logical_to_world(tuple(logical_point))
            if inside_query is None or inside_query.point_inside(candidate):
                result[name] = candidate
                continue
            depth_axis_name = frame.world_axis("y")
            repaired, _clearance, success = inside_query.recenter_axis(
                candidate,
                depth_axis_name,
            )
            if success and inside_query.point_inside(repaired):
                result[name] = repaired

    for start_name, bend_name, end_name, parameter_axis, bend_axis, default_direction in (
        # Template arms use local Y as the outward hinge axis, so their
        # prebend belongs on logical up/down (local Z), never depth.
        ("l_upperarm", "l_lowerarm", "l_hand", frame.side_axis, frame.up_axis, -frame.up_sign),
        ("r_upperarm", "r_lowerarm", "r_hand", frame.side_axis, frame.up_axis, -frame.up_sign),
        ("l_thigh", "l_knee", "l_ankle", frame.up_axis, frame.depth_axis, frame.depth_sign),
        ("r_thigh", "r_knee", "r_ankle", frame.up_axis, frame.depth_axis, frame.depth_sign),
    ):
        if not all(name in result for name in (start_name, bend_name, end_name)):
            continue
        start = result[start_name]
        bend = list(result[bend_name])
        end = result[end_name]
        straight_value = _interpolate_axis_value(start, end, tuple(bend), parameter_axis, bend_axis)
        residual = bend[bend_axis] - straight_value
        if abs(residual) < minimum_bend:
            # A near-straight reference often carries floating-point residuals
            # whose sign is not an authored bend direction. Once the residual
            # is below the usable IK threshold, apply the anatomical policy
            # rather than amplifying that numerical noise into a full prebend.
            bend[bend_axis] = straight_value + (default_direction * minimum_bend)
            result[bend_name] = tuple(bend)

    return result


def refine_shoulder_landmarks(
    points: Dict[str, Vector3],
    query: "MeshInteriorQuery",
    frame: Optional[PlacementFrame] = None,
) -> Dict[str, Vector3]:
    """Move each arm root from the torso seed to the humeral-head section.

    A globally scaled template commonly leaves the upper-arm pivot inside the
    chest.  In a T/A pose, the torso-to-arm transition is measurable: the very
    tall torso section collapses into a compact, nearly round deltoid/humeral
    section.  Search only the proximal third of the upper arm and take the
    first local section matching that morphology.  This is a 3D volume test,
    not a front-view silhouette estimate.
    """
    result = dict(points)
    frame = frame or PlacementFrame()
    up_axis = frame.world_axis("y")
    depth_axis = frame.world_axis("z")
    up_component = query._AXES[up_axis][1]
    maximum_span = query.diagonal * 0.085

    for side in ("l", "r"):
        upper_name = "{0}_upperarm".format(side)
        elbow_name = "{0}_lowerarm".format(side)
        if upper_name not in result or elbow_name not in result:
            continue
        start = om.MVector(*result[upper_name])
        end = om.MVector(*result[elbow_name])
        segment = end - start
        if segment.length() <= 1.0e-8:
            continue

        chosen = None
        fallback_sections = []
        for step in range(36):
            amount = step * 0.01
            sample = start + (segment * amount)
            candidate = (sample.x, sample.y, sample.z)
            for _pass in range(2):
                candidate, _clearance, up_ok = query.recenter_axis(candidate, up_axis)
                candidate, _clearance, depth_ok = query.recenter_axis(candidate, depth_axis)
            if not (up_ok and depth_ok and query.point_inside(candidate)):
                continue
            up_interval = _choose_interval(
                query.axis_intervals(candidate, up_axis),
                candidate[query._AXES[up_axis][1]],
            )
            depth_interval = _choose_interval(
                query.axis_intervals(candidate, depth_axis),
                candidate[query._AXES[depth_axis][1]],
            )
            if not up_interval or not depth_interval:
                continue
            up_span = up_interval[1] - up_interval[0]
            depth_span = depth_interval[1] - depth_interval[0]
            largest = max(up_span, depth_span)
            smallest = min(up_span, depth_span)
            roundness = smallest / max(largest, 1.0e-8)
            # The local section center owns all three coordinates. Replacing
            # its height with a clavicle-relative target put the humeral pivot
            # on the superior skin edge on broad-shouldered characters.
            chosen_candidate = candidate
            if amount >= 0.06 and query.point_inside(chosen_candidate):
                compactness = largest / max(roundness, 0.20)
                fallback_sections.append((compactness, amount, chosen_candidate))
            if largest <= maximum_span and roundness >= 0.82:
                # This is the first compact, round section outside the joined
                # torso/deltoid volume, so its centroid is the humeral pivot.
                if query.point_inside(chosen_candidate):
                    chosen = chosen_candidate
                break
        if chosen is None and fallback_sections:
            # Some stylized deltoids never satisfy the strict absolute-size
            # gate. Still move out of the torso: choose the most compact,
            # round proximal section rather than retaining the armpit seed.
            chosen = min(
                fallback_sections,
                key=lambda item: (item[0] * (1.0 + item[1]), item[1]),
            )[2]
        if chosen is not None:
            result[upper_name] = chosen
    return result


def refine_leg_landmarks(
    points: Dict[str, Vector3],
    query: "MeshInteriorQuery",
    frame: Optional[PlacementFrame] = None,
    preserve_thigh_roots: bool = False,
) -> Dict[str, Vector3]:
    """Solve hip height, knee line, and ankle line from limb morphology.

    Template ratios put the sample character's knees too high and its ankles
    down in the foot.  The knee is the compact section between the thigh and
    calf, while the ankle is the narrow section above the foot flare.  Search
    bounded height bands so a ray cannot jump into the pelvis or foot.
    """
    result = dict(points)
    frame = frame or PlacementFrame()
    logical_bounds = _logical_mesh_bounds(query.mesh, frame)
    minimum_y = logical_bounds["min"].y
    height = logical_bounds["height"]
    side_axis = frame.world_axis("x")
    depth_axis = frame.world_axis("z")

    def _smallest_section(seed: Vector3, low_ratio: float, high_ratio: float):
        logical_seed = frame.world_to_logical(seed)
        best = None
        for step in range(33):
            ratio = low_ratio + ((high_ratio - low_ratio) * (step / 32.0))
            logical_sample = (logical_seed[0], minimum_y + (height * ratio), logical_seed[2])
            candidate = frame.logical_to_world(logical_sample)
            for _pass in range(2):
                candidate, _clearance, side_ok = query.recenter_axis(candidate, side_axis)
                candidate, _clearance, depth_ok = query.recenter_axis(candidate, depth_axis)
            if not (side_ok and depth_ok and query.point_inside(candidate)):
                continue
            side_component = query._AXES[side_axis][1]
            depth_component = query._AXES[depth_axis][1]
            side_interval = _choose_interval(
                query.axis_intervals(candidate, side_axis), candidate[side_component]
            )
            depth_interval = _choose_interval(
                query.axis_intervals(candidate, depth_axis), candidate[depth_component]
            )
            if not side_interval or not depth_interval:
                continue
            area = (
                (side_interval[1] - side_interval[0])
                * (depth_interval[1] - depth_interval[0])
            )
            if best is None or area < best[0]:
                best = (area, candidate)
        return best[1] if best else None

    for side in ("l", "r"):
        thigh_name = "{0}_thigh".format(side)
        knee_name = "{0}_knee".format(side)
        ankle_name = "{0}_ankle".format(side)
        if not all(name in result for name in (thigh_name, knee_name, ankle_name)):
            continue

        # The studio template expects both femoral roots to branch from the
        # pelvis line. Keep their anatomical height identical even for an
        # A-stance. Determine lateral/depth placement from a lower section,
        # where the left and right thigh volumes are distinct from the pelvis.
        if "pelvis" in result:
            logical_thigh = frame.world_to_logical(result[thigh_name])
            logical_pelvis = frame.world_to_logical(result["pelvis"])
            authored_root = frame.logical_to_world((
                logical_thigh[0], logical_pelvis[1], logical_thigh[2]
            ))
            if preserve_thigh_roots and query.point_inside(authored_root):
                # Exact-topology references already encode the hip sockets.
                # A lateral ray below the pelvis can still cross a connected
                # pants/crotch shell as one interval and recenter both sides
                # to X=0. Preserve the authored side/depth and only equalize
                # the shared pelvic height.
                result[thigh_name] = authored_root
                logical_thigh = frame.world_to_logical(authored_root)
                preserve_root = True
            else:
                preserve_root = False
            probe_y = logical_pelvis[1] - (height * 0.075)
            probe = frame.logical_to_world(
                (logical_thigh[0], probe_y, logical_thigh[2])
            )
            for _pass in range(2):
                probe, _clearance, _side_ok = query.recenter_axis(probe, side_axis)
                probe, _clearance, _depth_ok = query.recenter_axis(probe, depth_axis)
            centered = frame.world_to_logical(probe)
            if not preserve_root:
                # Transfer only the sampled cross-section center to the hip
                # root; its authored pelvic height remains intact. Blend only
                # for non-topology proposals whose socket is not authoritative.
                for amount in (1.0, 0.75, 0.5, 0.25):
                    candidate_logical = (
                        logical_thigh[0] + ((centered[0] - logical_thigh[0]) * amount),
                        logical_pelvis[1],
                        logical_thigh[2] + ((centered[2] - logical_thigh[2]) * amount),
                    )
                    thigh_candidate = frame.logical_to_world(candidate_logical)
                    if query.point_inside(thigh_candidate):
                        result[thigh_name] = thigh_candidate
                        break
                else:
                    result[thigh_name] = authored_root

        knee = _smallest_section(result[knee_name], 0.24, 0.36)
        ankle = _smallest_section(result[ankle_name], 0.055, 0.13)
        if knee is not None:
            result[knee_name] = knee
        if ankle is not None:
            result[ankle_name] = ankle
    return result


def refine_foot_landmarks(
    points: Dict[str, Vector3],
    query: "MeshInteriorQuery",
    frame: Optional[PlacementFrame] = None,
) -> Dict[str, Vector3]:
    """Place toe base and tip in the local foot volume after ankle solving."""
    result = dict(points)
    frame = frame or PlacementFrame()
    logical_bounds = _logical_mesh_bounds(query.mesh, frame)
    height = logical_bounds["height"]
    up_axis = frame.world_axis("y")
    depth_axis = frame.world_axis("z")
    up_component = query._AXES[up_axis][1]
    depth_component = query._AXES[depth_axis][1]
    inset = max(query.diagonal * 0.0015, query.tolerance * 20.0)

    for side in ("l", "r"):
        ankle_name = "{0}_ankle".format(side)
        toe_name = "{0}_toe".format(side)
        tip_name = "{0}_toeTip".format(side)
        if not all(name in result for name in (ankle_name, toe_name, tip_name)):
            continue
        logical_ankle = frame.world_to_logical(result[ankle_name])
        logical_toe = frame.world_to_logical(result[toe_name])
        probe_y = logical_bounds["min"].y + (
            (logical_ankle[1] - logical_bounds["min"].y) * 0.18
        )
        probe = frame.logical_to_world(
            (logical_ankle[0], probe_y, logical_ankle[2])
        )
        intervals = query.axis_intervals(probe, depth_axis)
        ankle_world_depth = result[ankle_name][depth_component]
        interval = _choose_interval(intervals, ankle_world_depth)
        if not interval:
            continue
        # The authored corpus may use the opposite forward axis. The toe side
        # is the end of the local foot interval extending furthest from the
        # ankle, independent of source convention.
        low_distance = abs(interval[0] - ankle_world_depth)
        high_distance = abs(interval[1] - ankle_world_depth)
        forward_sign = 1.0 if high_distance >= low_distance else -1.0
        back = interval[0] if forward_sign > 0.0 else interval[1]
        front = interval[1] if forward_sign > 0.0 else interval[0]
        toe_depth = back + ((front - back) * 0.72)
        tip_depth = front - (forward_sign * inset)

        for name, depth_value in ((toe_name, toe_depth), (tip_name, tip_depth)):
            proposal = list(probe)
            proposal[depth_component] = depth_value
            up_intervals = query.axis_intervals(tuple(proposal), up_axis)
            local_intervals = [
                interval for interval in up_intervals
                if interval[0] - query.tolerance <= proposal[up_component] <= interval[1] + query.tolerance
                and (interval[1] - interval[0]) <= height * 0.14
            ]
            if not local_intervals:
                continue
            local_interval = min(
                local_intervals, key=lambda value: value[1] - value[0]
            )
            target_values = list(proposal)
            target_values[up_component] = (local_interval[0] + local_interval[1]) * 0.5
            target = tuple(target_values)
            if query.point_inside(target):
                result[name] = target
    return result


def _sanitize_studio_template_core_points(
    points: Dict[str, Vector3],
) -> Dict[str, Vector3]:
    """Repair known-invalid bind-pose landmarks without editing the source rig.

    The current studio template contains a right-hand-tip bind matrix copied
    from the left side and an effectively coincident chest-tip/neck pair. These
    values corrupt the normalization frame and create a singular spine segment.
    Use bilateral symmetry only when a point is demonstrably on the wrong side,
    then enforce a small scale-relative neck gap.
    """
    result = dict(points)
    center_names = (
        "origin", "pelvis", "spine_01", "spine_02", "spine_03",
        "spine_04", "neck", "head", "head_tip",
    )
    center_values = [result[name][0] for name in center_names if name in result]
    center_x = sum(center_values) / float(len(center_values) or 1)
    bilateral_suffixes = ("clavicle", "upperarm", "lowerarm", "hand", "hand_tip")
    for suffix in bilateral_suffixes:
        left_name = "l_{0}".format(suffix)
        right_name = "r_{0}".format(suffix)
        left = result.get(left_name)
        right = result.get(right_name)
        if left and left[0] <= center_x and right and right[0] < center_x:
            result[left_name] = (center_x + abs(right[0] - center_x), right[1], right[2])
        if right and right[0] >= center_x and left and left[0] > center_x:
            result[right_name] = (center_x - abs(left[0] - center_x), left[1], left[2])

    if "spine_04" in result and "neck" in result:
        y_values = [point[1] for point in result.values()]
        authored_height = max(y_values) - min(y_values)
        minimum_gap = max(authored_height * 0.01, 1.0e-4)
        spine = list(result["spine_04"])
        neck = result["neck"]
        if neck[1] - spine[1] < minimum_gap:
            spine[1] = neck[1] - minimum_gap
            result["spine_04"] = tuple(spine)
    return result


def measure_planar_deviation(
    points: Dict[str, Vector3],
    frame: Optional[PlacementFrame] = None,
) -> Dict[str, float]:
    frame = frame or PlacementFrame()
    if frame != PlacementFrame():
        logical_points = {name: frame.world_to_logical(point) for name, point in points.items()}
        return measure_planar_deviation(logical_points)
    deviations = {}

    def maximum_plane_distance(chain_points: Sequence[Vector3]) -> float:
        """Measure distance from the best-supported plane through a chain.

        A limb may bend in its anatomical plane, so comparing each joint to
        the straight endpoint chord incorrectly reports ordinary elbow/knee
        bends as plane errors.  Use the largest-area joint triplet to define
        the plane, then measure all remaining joints against it.  Collinear
        chains are already planar and have zero deviation.
        """
        if len(chain_points) < 4:
            return 0.0
        vectors = [om.MVector(*point) for point in chain_points]
        best_normal = om.MVector()
        best_area = 0.0
        best_origin = vectors[0]
        for first in range(len(vectors) - 2):
            for second in range(first + 1, len(vectors) - 1):
                for third in range(second + 1, len(vectors)):
                    normal = (vectors[second] - vectors[first]) ^ (
                        vectors[third] - vectors[first]
                    )
                    area = normal.length()
                    if area > best_area:
                        best_area = area
                        best_normal = normal
                        best_origin = vectors[first]
        if best_area <= 1.0e-10:
            return 0.0
        best_normal.normalize()
        return max(
            abs((point - best_origin) * best_normal)
            for point in vectors
        )
    chains = {
        "l_arm": ["l_upperarm", "l_lowerarm", "l_hand", "l_hand_tip"],
        "r_arm": ["r_upperarm", "r_lowerarm", "r_hand", "r_hand_tip"],
        "l_leg": ["l_thigh", "l_knee", "l_ankle", "l_toe", "l_toeTip"],
        "r_leg": ["r_thigh", "r_knee", "r_ankle", "r_toe", "r_toeTip"],
        "spine": ["pelvis", "spine_01", "spine_02", "spine_03", "spine_04", "neck", "head"],
    }
    for label, chain in chains.items():
        if label.endswith("arm"):
            chain_points = [points[name] for name in chain if name in points]
            deviations[label] = maximum_plane_distance(chain_points)
            continue
        fixed_axis = 0
        values = [points[name][fixed_axis] for name in chain if name in points]
        if not values:
            deviations[label] = 0.0
            continue
        plane_value = sum(values) / float(len(values))
        deviations[label] = max(abs(value - plane_value) for value in values)
    return deviations
