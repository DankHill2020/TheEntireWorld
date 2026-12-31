"""Fit the pelvis and legs, ground toes and keep detail joints inside the body."""

from __future__ import annotations
import json
import math
from typing import Dict, Iterable, List, Optional, Tuple
import maya.cmds as cmds
import maya.api.OpenMaya as om

from .finger_bend import (
    _studio_finger_chains,
)
from .joint_axes import (
    _joint_world_axes,
    _set_joint_world_translation,
    _set_joint_world_translation_preserving_children,
)
from .joint_mapping import (
    _short_name,
    _find_template_joint,
)
from .mesh_sections import (
    get_mesh_bounds,
    _choose_interval,
    _recenter_along_direction,
    _place_along_direction_fraction,
    MeshInteriorQuery,
    _cached_mesh_interior_query,
    _bounded_move_inside,
)
from .skeleton_creation import (
    _set_string_attr,
    _set_float_attr,
)
from .skeleton_layout import (
    Vector3,
    PELVIS_RIDGE_STAGE_ATTR,
    PELVIS_RIDGE_LIFT_ATTR,
    PELVIS_RIDGE_THIGH_INSET_ATTR,
    STUDIO_VOLUME_REPORT_ATTR,
    STUDIO_PELVIS_RIDGE_LIFT_HEIGHT_RATIO,
    STUDIO_WRIST_DORSAL_FRACTION,
    STUDIO_THIGH_INSET_HEIGHT_RATIO,
    STUDIO_LEG_MIRROR_SUFFIXES,
)


def _fit_studio_twist_segments(namespace: str = "") -> List[str]:
    """Place studio twist joints at deterministic fractions of their segment."""
    moved = []
    specs = (
        ("l_upperarm", "l_lowerarm", "l_upperarm{0}_twist", 4),
        ("r_upperarm", "r_lowerarm", "r_upperarm{0}_twist", 4),
        ("l_lowerarm", "l_hand", "l_lowerarm{0}_twist", 4),
        ("r_lowerarm", "r_hand", "r_lowerarm{0}_twist", 4),
        ("l_thigh", "l_knee", "l_thigh_twist{0}", 4),
        ("r_thigh", "r_knee", "r_thigh_twist{0}", 4),
        ("l_knee", "l_ankle", "l_knee_twist{0}", 3),
        ("r_knee", "r_ankle", "r_knee_twist{0}", 3),
    )
    for start_name, end_name, pattern, count in specs:
        start_joint = _find_template_joint(start_name, namespace)
        end_joint = _find_template_joint(end_name, namespace)
        if not start_joint or not end_joint:
            continue
        start = om.MVector(*cmds.xform(start_joint, query=True, worldSpace=True, translation=True))
        end = om.MVector(*cmds.xform(end_joint, query=True, worldSpace=True, translation=True))
        for index in range(1, count + 1):
            joint = _find_template_joint(pattern.format(index), namespace)
            if not joint:
                continue
            fraction = index / float(count + 1)
            target = start + ((end - start) * fraction)
            _set_joint_world_translation(joint, (target.x, target.y, target.z))
            moved.append(_short_name(joint))
    return moved


def mirror_studio_right_leg_from_left(
    namespace: str = "",
) -> Dict[str, Vector3]:
    """Make the right leg an exact world-X reflection of the authored left leg."""
    targets = []
    for suffix in STUDIO_LEG_MIRROR_SUFFIXES:
        left = _find_template_joint("l_{0}".format(suffix), namespace)
        right = _find_template_joint("r_{0}".format(suffix), namespace)
        if not left or not right:
            continue
        left_position = cmds.xform(
            left, query=True, worldSpace=True, translation=True
        )
        targets.append((right, (
            -float(left_position[0]),
            float(left_position[1]),
            float(left_position[2]),
        )))
    targets.sort(key=lambda item: item[0].count("|"))
    result = {}
    for right, target in targets:
        _set_joint_world_translation(right, target)
        result[_short_name(right).split(":")[-1]] = target
    return result


def _same_side_interval(
    intervals: Iterable[Tuple[float, float]],
    side: str,
    center_x: float,
    seed_x: float,
) -> Optional[Tuple[float, float]]:
    """Choose the local shell interval belonging to one anatomical side."""
    direction = 1.0 if side == "l" else -1.0
    intervals = list(intervals)
    containing = [
        interval for interval in intervals
        if interval[0] <= seed_x <= interval[1]
        and ((seed_x - center_x) * direction) > 0.0
    ]
    if containing:
        return min(
            containing,
            key=lambda interval: abs(((interval[0] + interval[1]) * 0.5) - seed_x),
        )
    candidates = [
        interval for interval in intervals
        if ((((interval[0] + interval[1]) * 0.5) - center_x) * direction) > 0.0
    ]
    if not candidates:
        return None
    return min(
        candidates,
        key=lambda interval: abs(((interval[0] + interval[1]) * 0.5) - seed_x),
    )


def refine_studio_core_targets_for_mesh(
    targets: Dict[str, Vector3],
    mesh: str,
) -> Dict[str, object]:
    """Refine torso, A-stance legs, feet, and neck from local mesh sections.

    Unlike a whole-mesh inside test, every leg point must use the interval on
    its own side. This prevents the opposite leg or pelvis shell from falsely
    validating a joint in empty space.
    """
    query = _cached_mesh_interior_query(mesh)
    bounds = get_mesh_bounds(mesh)
    center_x = bounds["center"].x
    result = dict(targets)
    report = {
        "spine": {},
        "neck": {},
        "arms": {},
        "legs": {},
        "feet": {},
        "leg_pose": {},
    }

    # The cervical column is posterior to the geometric neck center, but avoid
    # pinning it against the rear surface. Forty-two percent forward from the
    # back keeps the pivot anatomical while correcting the overly posterior
    # result visible on deep-chested A-pose characters.
    for name in ("neck1", "neck2"):
        point = result.get(name)
        if not point:
            continue
        interval = _choose_interval(query.axis_intervals(point, "z"), point[2])
        if interval is None:
            continue
        back, front = interval
        target = (point[0], point[1], back + ((front - back) / 3.0))
        result[name] = target
        report["neck"][name] = target

    # Build one truly vertical spine column. Choose a single depth that remains
    # inside every sampled torso section and is as close as possible to the
    # neck-base depth, so spine1 aligns directly beneath neck1 in top view.
    spine_names = ("spine1", "spine3", "spine5")
    spine_points = [result.get(name) for name in spine_names]
    neck_base = result.get("neck1")
    if all(spine_points) and neck_base:
        center_line_x = neck_base[0]
        depth_intervals = []
        for point in spine_points + [neck_base]:
            interval = _choose_interval(
                query.axis_intervals(
                    (center_line_x, point[1], neck_base[2]), "z"
                ),
                neck_base[2],
            )
            if interval is not None:
                depth_intervals.append(interval)
        common_z = neck_base[2]
        if depth_intervals:
            common_back = max(interval[0] for interval in depth_intervals)
            common_front = min(interval[1] for interval in depth_intervals)
            if common_back <= common_front:
                clearance = max(
                    query.diagonal * 0.0005,
                    query.tolerance * 8.0,
                )
                common_z = max(
                    common_back + clearance,
                    min(common_front - clearance, common_z),
                )
        neck_base = (center_line_x, neck_base[1], common_z)
        result["neck1"] = neck_base
        report["neck"]["neck1"] = neck_base
        for name, point in zip(spine_names, spine_points):
            target = (center_line_x, point[1], common_z)
            result[name] = target
            report["spine"][name] = target
        if "spine5_Tip" in result:
            # The tip marks the neck base; neck1 owns the different rotational
            # frame, so both pivots intentionally occupy the same location.
            result["spine5_Tip"] = tuple(neck_base)
            report["spine"]["spine5_Tip"] = tuple(neck_base)

        # Keep the entire cervical/skull chain on the same centerline. Recenter
        # head pivots through their local skull sections so facial projection
        # cannot pull the head joint toward the nose or jaw.
        neck2 = result.get("neck2")
        if neck2:
            result["neck2"] = (center_line_x, neck2[1], neck2[2])
            report["neck"]["neck2"] = result["neck2"]
        for name in ("head1", "head1_Tip"):
            point = result.get(name)
            if not point:
                continue
            interval = _choose_interval(
                query.axis_intervals(
                    (center_line_x, point[1], point[2]), "z"
                ),
                point[2],
            )
            if interval is None:
                continue
            target = (
                center_line_x,
                point[1],
                (interval[0] + interval[1]) * 0.5,
            )
            result[name] = target
            report["neck"][name] = target

    # Locate the red-dot anatomical landmarks along the arm itself: shoulder
    # emergence and elbow constriction. The hand root remains at the distal
    # atlas endpoint, recentered through the wrist volume; selecting the
    # narrowest forearm section puts it visibly proximal to the wrist crease.
    for side in ("l", "r"):
        arm_names = [
            "{0}_upperarm".format(side),
            "{0}_lowerarm".format(side),
            "{0}_hand".format(side),
        ]
        upper = result.get(arm_names[0])
        wrist = result.get(arm_names[2])
        if not upper or not wrist:
            continue
        samples = []
        for step in range(49):
            fraction = step / 48.0
            candidate = tuple(
                upper[axis] + ((wrist[axis] - upper[axis]) * fraction)
                for axis in range(3)
            )
            y_ok = z_ok = False
            for _pass in range(3):
                candidate, _clearance, y_ok = query.recenter_axis(
                    candidate, "y"
                )
                candidate, _clearance, z_ok = query.recenter_axis(
                    candidate, "z"
                )
            if not (y_ok and z_ok and query.point_inside(candidate)):
                continue
            y_interval = _choose_interval(
                query.axis_intervals(candidate, "y"), candidate[1]
            )
            z_interval = _choose_interval(
                query.axis_intervals(candidate, "z"), candidate[2]
            )
            if not y_interval or not z_interval:
                continue
            area = (
                (y_interval[1] - y_interval[0])
                * (z_interval[1] - z_interval[0])
            )
            samples.append((fraction, area, candidate))

        shoulder_samples = [
            item for item in samples if 0.025 <= item[0] <= 0.075
        ]
        elbow_samples = [
            item for item in samples if 0.42 <= item[0] <= 0.62
        ]
        selected = {
            arm_names[0]: min(
                shoulder_samples, key=lambda item: abs(item[0] - 0.05)
            ) if shoulder_samples else None,
            arm_names[1]: min(
                elbow_samples, key=lambda item: item[1]
            ) if elbow_samples else None,
            arm_names[2]: min(
                samples, key=lambda item: abs(item[0] - 1.0)
            ) if samples else None,
        }
        arm_direction = om.MVector(
            wrist[0] - upper[0],
            wrist[1] - upper[1],
            0.0,
        )
        arm_normal = om.MVector(
            -arm_direction.y,
            arm_direction.x,
            0.0,
        )
        if arm_normal.y < 0.0:
            arm_normal *= -1.0
        for name, sample in selected.items():
            if sample is not None:
                target = sample[2]
                if name in (arm_names[1], arm_names[2]):
                    for _pass in range(3):
                        if name == arm_names[2]:
                            target, _clearance, normal_ok = (
                                _place_along_direction_fraction(
                                    query,
                                    target,
                                    arm_normal,
                                    STUDIO_WRIST_DORSAL_FRACTION,
                                )
                            )
                        else:
                            target, _clearance, normal_ok = (
                                _recenter_along_direction(
                                    query,
                                    target,
                                    arm_normal,
                                )
                            )
                        target, _clearance, depth_ok = query.recenter_axis(
                            target, "z"
                        )
                        if not (normal_ok and depth_ok):
                            break
                result[name] = target
                report["arms"][name] = target

    inset = max(query.diagonal * 0.0004, query.tolerance * 8.0)
    sole_y = bounds["min"].y
    sole_probe_y = sole_y + (bounds["height"] * 0.0035)
    for side in ("l", "r"):
        thigh = result.get(side + "_thigh")
        ankle = result.get(side + "_ankle")
        if not thigh or not ankle:
            continue
        section_targets = {}
        for suffix in ("thigh", "knee", "ankle"):
            name = side + "_" + suffix
            point = result.get(name)
            if not point:
                continue
            target_x = point[0]
            # At pelvis height both leg roots share the torso interval, so the
            # authored/inset X location is the meaningful hip socket. Below
            # the pelvis, use the isolated same-side limb interval.
            if suffix != "thigh":
                interval = _same_side_interval(
                    query.axis_intervals(point, "x"), side, center_x, point[0]
                )
                if interval is not None:
                    target_x = (interval[0] + interval[1]) * 0.5

            depth_probe = (target_x, point[1], point[2])
            depth_interval = _choose_interval(
                query.axis_intervals(depth_probe, "z"), point[2]
            )
            target_z = (
                (depth_interval[0] + depth_interval[1]) * 0.5
                if depth_interval is not None else point[2]
            )
            target = (target_x, point[1], target_z)
            if query.point_inside(target):
                section_targets[name] = target

        measured_ankle = section_targets.get(side + "_ankle", ankle)
        vertical_span = max(abs(thigh[1] - ankle[1]), 1.0e-8)
        stance_ratio = (
            abs(
                abs(measured_ankle[0] - center_x)
                - abs(thigh[0] - center_x)
            )
            / vertical_span
        )
        pose_type = "a_pose" if stance_ratio >= 0.025 else "t_pose"
        report["leg_pose"][side] = {
            "type": pose_type,
            "stance_ratio": stance_ratio,
            "classification_source": "same_side_mesh_sections",
            "front_projection": "mesh_centered_leg_plane",
        }
        # Section centering is valid for both leg stances. The pose
        # classification remains useful to downstream orientation/reporting,
        # but must not disable depth fitting on a nominal T-pose character.
        for name, target in section_targets.items():
            result[name] = target
            report["legs"][name] = target

        toe_name = side + "_toe"
        tip_name = side + "_toeTip"
        toe = result.get(toe_name)
        tip = result.get(tip_name)
        if not toe or not tip:
            continue
        toe_interval = _same_side_interval(
            query.axis_intervals(toe, "x"), side, center_x, toe[0]
        )
        if toe_interval is None:
            continue
        toe_x = (toe_interval[0] + toe_interval[1]) * 0.5
        depth_intervals = query.axis_intervals((toe_x, toe[1], toe[2]), "z")
        depth_interval = _choose_interval(depth_intervals, toe[2])
        toe_z = toe[2]
        if depth_interval is not None:
            toe_z = depth_interval[0] + (
                (depth_interval[1] - depth_interval[0]) * 0.88
            )
        toe_target = (toe_x, toe[1], toe_z)
        result[toe_name] = toe_target

        tip_depths = query.axis_intervals((toe_x, sole_probe_y, toe_z), "z")
        tip_z = max(
            (interval[1] for interval in tip_depths),
            default=min(bounds["max"].z, tip[2]),
        ) - inset
        tip_intervals = _same_side_interval(
            query.axis_intervals((toe_x, sole_probe_y, tip_z), "x"),
            side,
            center_x,
            toe_x,
        )
        tip_x = (
            (tip_intervals[0] + tip_intervals[1]) * 0.5
            if tip_intervals is not None else toe_x
        )
        tip_target = (tip_x, sole_y, tip_z)
        result[tip_name] = tip_target
        report["feet"][toe_name] = toe_target
        report["feet"][tip_name] = tip_target

    targets.clear()
    targets.update(result)
    return report


def _fit_studio_feet_to_volume(
    query: MeshInteriorQuery,
    namespace: str = "",
) -> Dict[str, Dict[str, Vector3]]:
    """Derive toe base and tip from each foot's longitudinal mesh interval."""
    result = {}
    inset = max(query.diagonal * 0.0015, query.tolerance * 20.0)
    for side in ("l", "r"):
        ankle_joint = _find_template_joint("{0}_ankle".format(side), namespace)
        toe_joint = _find_template_joint("{0}_toe".format(side), namespace)
        tip_joint = _find_template_joint("{0}_toeTip".format(side), namespace)
        if not ankle_joint or not toe_joint or not tip_joint:
            continue
        ankle = cmds.xform(ankle_joint, query=True, worldSpace=True, translation=True)
        old_toe = cmds.xform(toe_joint, query=True, worldSpace=True, translation=True)
        sole_y = query.bounds["min"][1]
        probe_y = sole_y + ((ankle[1] - sole_y) * 0.18)
        intervals = query.axis_intervals((old_toe[0], probe_y, ankle[2]), "z")
        interval = _choose_interval(intervals, ankle[2])
        if not interval:
            continue
        back, front = interval
        toe_z = back + ((front - back) * 0.72)
        tip_z = front - inset
        targets = {}
        for label, joint, z_value in (
            ("toe", toe_joint, toe_z),
            ("toeTip", tip_joint, tip_z),
        ):
            proposal = (old_toe[0], probe_y, z_value)
            target, _clearance, success = query.recenter_axis(proposal, "y")
            if not success or not query.point_inside(target):
                target, success = query.move_inside(proposal)
            if success:
                _set_joint_world_translation(joint, target)
                targets[label] = target
        if targets:
            result[side] = targets
    return result


def fit_studio_foot_front_flare(
    mesh: str,
    namespace: str = "",
) -> Dict[str, Dict[str, Vector3]]:
    """Recenter each foot joint in its own same-side mesh section.

    Reference toe tips can initially sit beyond the mesh end. Applying this
    correction after containment lets the final foot use the actual local
    footprint instead of a fixed character-height flare.
    """
    query = _cached_mesh_interior_query(mesh)
    bounds = get_mesh_bounds(mesh)
    center_x = bounds["center"].x
    sole_probe_y = bounds["min"].y + (bounds["height"] * 0.0035)
    result = {}
    for side in ("l", "r"):
        targets = {}
        for label in ("toe", "toeTip"):
            joint = _find_template_joint("{0}_{1}".format(side, label), namespace)
            if not joint:
                continue
            point = tuple(cmds.xform(
                joint, query=True, worldSpace=True, translation=True
            ))
            probe = point
            if label == "toeTip":
                probe = (point[0], sole_probe_y, point[2])
            interval = _same_side_interval(
                query.axis_intervals(probe, "x"),
                side,
                center_x,
                point[0],
            )
            if interval is None:
                continue
            target = (
                (interval[0] + interval[1]) * 0.5,
                point[1],
                point[2],
            )
            _set_joint_world_translation(joint, target)
            targets[label] = target
        if targets:
            result[side] = targets
    return result


def fit_studio_toe_pivots_to_volume(
    mesh: str,
    namespace: str = "",
    reference_points=None,
) -> Dict[str, Dict[str, Vector3]]:
    """Center toe pivots on the full forefoot and toe-end centerline.

    The toe base uses the center of the complete same-side forefoot width, not
    one digit's interval. The terminal helper sits at the center of the toe-end
    line, just inside the longest toe, and barely above the sole
    contact surface.
    """
    query = _cached_mesh_interior_query(mesh)
    center_x = query.bounds["center"].x
    sole_probe_y = query.bounds["min"].y + (query.bounds["height"] * 0.0035)
    vertices = query.mesh_fn.getPoints(om.MSpace.kWorld)
    result = {}

    def _same_side_span(intervals, side):
        direction = 1.0 if side == "l" else -1.0
        same_side = [
            interval for interval in intervals
            if ((((interval[0] + interval[1]) * 0.5) - center_x) * direction) > 0.0
        ]
        if not same_side:
            return None
        return (
            min(interval[0] for interval in same_side),
            max(interval[1] for interval in same_side),
        )

    def _lowest_local_interval(intervals, reference_y):
        local = [
            interval for interval in intervals
            if (interval[1] - interval[0]) <= query.bounds["height"] * 0.06
        ]
        choices = local or list(intervals)
        if not choices:
            return None
        return min(
            choices,
            key=lambda interval: (
                0.0 if interval[0] <= reference_y <= interval[1]
                else min(abs(reference_y - interval[0]), abs(reference_y - interval[1])),
                interval[0],
            ),
        )

    for side in ("l", "r"):
        ankle_joint = _find_template_joint("{0}_ankle".format(side), namespace)
        toe_joint = _find_template_joint("{0}_toe".format(side), namespace)
        tip_joint = _find_template_joint("{0}_toeTip".format(side), namespace)
        if not ankle_joint or not toe_joint or not tip_joint:
            continue
        ankle = tuple(cmds.xform(
            ankle_joint, query=True, worldSpace=True, translation=True
        ))
        toe = tuple(cmds.xform(
            toe_joint, query=True, worldSpace=True, translation=True
        ))
        forward_sign = 1.0 if toe[2] >= ankle[2] else -1.0
        side_direction = 1.0 if side == "l" else -1.0

        foot_vertices = [
            point for point in vertices
            if point.y <= ankle[1]
            and (point.x - center_x) * side_direction > 0.0
        ]
        if foot_vertices:
            terminal_depth = (
                max(point.z for point in foot_vertices)
                if forward_sign > 0.0
                else min(point.z for point in foot_vertices)
            )
        else:
            terminal_depth = tuple(cmds.xform(
                tip_joint, query=True, worldSpace=True, translation=True
            ))[2]

        # Ratios measured from the approved left foot. They preserve the same
        # anatomical placement across meshes while scaling with foot length.
        toe_depth = ankle[2] + ((terminal_depth - ankle[2]) * 0.6386)
        toe_span = _same_side_span(
            query.axis_intervals((toe[0], sole_probe_y, toe_depth), "x"), side
        )
        if toe_span is not None:
            medial_x = toe_span[0] if side == "l" else toe_span[1]
            outward_x = toe_span[1] if side == "l" else toe_span[0]
            toe_x = medial_x + ((outward_x - medial_x) * 0.4124)
        else:
            toe_x = toe[0]
        toe_y_interval = _lowest_local_interval(
            query.axis_intervals((toe_x, toe[1], toe_depth), "y"), toe[1]
        )
        toe_y = (
            toe_y_interval[0] + (
                (toe_y_interval[1] - toe_y_interval[0]) * 0.5093
            )
            if toe_y_interval is not None else toe[1]
        )
        toe_target = (toe_x, toe_y, toe_depth)
        # A medial bias computed from a single near-ground slice can pull the
        # ball into the big toe. Prefer the supported ankle plane, retaining
        # a verified authored offset where one is available.
        reference_toe = (reference_points or {}).get(side + "_toe")
        aligned = (ankle[0], toe_y, toe_depth)
        if (reference_toe and (reference_toe[2] - ankle[2]) * forward_sign > 0
                and (terminal_depth - reference_toe[2]) * forward_sign > 0
                and query.point_inside(reference_toe)):
            toe_target = reference_toe
        elif (toe_span and toe_span[0] <= ankle[0] <= toe_span[1]
              and query.point_inside(aligned)):
            toe_target = aligned
        toe_depth = toe_target[2]

        # The approved tip sits near, but not on, the distal mesh boundary.
        tip_depth = toe_depth + (
            (terminal_depth - toe_depth) * 0.9423
        )
        # A rounded toe can extend well past the contact patch. Measure
        # the distal edge near the sole on the fitted ball's sagittal line.
        # Do this while sizing the segment, before the rotation-only solve.
        contact_depths = []
        for fraction in (0.0015, 0.0025, 0.0035, 0.0045):
            y = query.bounds["min"].y + query.diagonal * fraction
            for low, high in query.axis_intervals((toe_target[0], y, toe_depth), "z"):
                edge = high if forward_sign > 0 else low
                if (edge - toe_depth) * forward_sign > query.tolerance:
                    contact_depths.append((edge - toe_depth) * forward_sign)
        if contact_depths:
            reach = min(abs(tip_depth - toe_depth), max(contact_depths))
            tip_depth = toe_depth + forward_sign * reach
        tip_span = _same_side_span(
            query.axis_intervals(
                (toe_target[0], sole_probe_y, tip_depth), "x"
            ),
            side,
        )
        tip_x = (
            (tip_span[0] + tip_span[1]) * 0.5
            if tip_span is not None else toe_target[0]
        )
        # Preserve the artist-approved contact height as a scale-relative sole
        # inset, barely inside the mesh rather than at its volume center.
        sole_inset = max(query.diagonal * 0.0006025, query.tolerance * 5.0)
        tip_y = query.bounds["min"].y + sole_inset
        tip_target = (tip_x, tip_y, tip_depth)

        # The joint placer must retain the visible toe targets after the axis
        # pass. Put toeTip on the anatomical knee-ankle-toe plane so ankle X can
        # aim at toe, toe can bend on its authored hinge, and offsets stay local-X
        # without silently moving either pivot later.
        knee_joint = _find_template_joint("{0}_knee".format(side), namespace)
        if knee_joint:
            knee = om.MVector(*cmds.xform(
                knee_joint, query=True, worldSpace=True, translation=True
            ))
            ankle_vector = om.MVector(*ankle)
            toe_vector = om.MVector(*toe_target)
            plane_normal = (ankle_vector - knee) ^ (toe_vector - ankle_vector)
            if plane_normal.length() > 1.0e-8:
                plane_normal.normalize()
                tip_vector = om.MVector(*tip_target) - ankle_vector
                # Preserve the fitted sole height while constraining the
                # target to the leg plane; only a horizontal component changes.
                plane_error = tip_vector * plane_normal
                if (
                    abs(plane_normal.x) >= abs(plane_normal.z)
                    and abs(plane_normal.x) > 1.0e-8
                ):
                    tip_vector.x -= plane_error / plane_normal.x
                elif abs(plane_normal.z) > 1.0e-8:
                    tip_vector.z -= plane_error / plane_normal.z
                planar_tip = ankle_vector + tip_vector
                # Retain the small artist-authored lateral offset from the
                # anatomical plane, scaled by ankle-to-toe segment length.
                planar_tip.x += (
                    side_direction * (toe_vector - ankle_vector).length() * 0.006862
                )
                projected_tip = (planar_tip.x, planar_tip.y, planar_tip.z)
                # The plane projection can push a narrow toe beyond the mesh's
                # side bounds. Keep as much of the correction as possible,
                # while constraining the pivot to the original mesh bounds.
                def _inside_mesh_bounds(point):
                    return all(
                        float(query.bounds['min'][axis]) - query.tolerance
                        <= float(point[axis])
                        <= float(query.bounds['max'][axis]) + query.tolerance
                        for axis in range(3)
                    )
                if _inside_mesh_bounds(projected_tip):
                    tip_target = projected_tip
                else:
                    low, high = 0.0, 1.0
                    base = tuple(float(value) for value in tip_target)
                    for _iteration in range(24):
                        amount = (low + high) * 0.5
                        candidate = tuple(
                            base[axis] + (projected_tip[axis] - base[axis]) * amount
                            for axis in range(3)
                        )
                        if _inside_mesh_bounds(candidate):
                            low = amount
                        else:
                            high = amount
                    tip_target = tuple(
                        base[axis] + (projected_tip[axis] - base[axis]) * low
                        for axis in range(3)
                    )

        _set_joint_world_translation(toe_joint, toe_target)
        _set_joint_world_translation(tip_joint, tip_target)
        result[side] = {"toe": toe_target, "toeTip": tip_target}
    return result


def align_studio_thigh_roots_to_pelvis_depth(
    namespace: str = "",
) -> Dict[str, Vector3]:
    """Align both femoral roots with the pelvis in side view."""
    pelvis = _find_template_joint("pelvis", namespace)
    if not pelvis:
        return {}
    pelvis_position = tuple(cmds.xform(
        pelvis, query=True, worldSpace=True, translation=True
    ))
    result = {}
    for side in ("l", "r"):
        thigh = _find_template_joint("{0}_thigh".format(side), namespace)
        if not thigh:
            continue
        position = tuple(cmds.xform(
            thigh, query=True, worldSpace=True, translation=True
        ))
        target = (position[0], position[1], pelvis_position[2])
        _set_joint_world_translation_preserving_children(thigh, target)
        result[side] = target
    return result


def fit_studio_toe_tips_to_ground(
    namespace: str = "",
    ground_y: float = 0.0,
) -> Dict[str, Vector3]:
    """Put terminal toe pivots on the supplied mesh ground without lateral drift.

    The old extrapolation * (toe_depth / foot_depth) amplified any ankle to toe
    X mismatch and pulled tips across the character centerline. The local foot
    section pass now owns X/Z; this pass changes Y only.
    """
    result = {}
    for side in ("l", "r"):
        ankle = _find_template_joint("{0}_ankle".format(side), namespace)
        toe = _find_template_joint("{0}_toe".format(side), namespace)
        tip = _find_template_joint("{0}_toeTip".format(side), namespace)
        if not ankle or not toe or not tip:
            continue
        ankle_point = tuple(cmds.xform(
            ankle, query=True, worldSpace=True, translation=True
        ))
        toe_point = tuple(cmds.xform(
            toe, query=True, worldSpace=True, translation=True
        ))
        point = tuple(cmds.xform(
            tip, query=True, worldSpace=True, translation=True
        ))
        # Grounding is a vertical-only correction. Extrapolating X from the
        # ankle/toe slopes compounds lateral drift every time this utility is
        # run, and can pull the toeTip outside a narrow foot mesh.
        target = (point[0], float(ground_y), point[2])
        _set_joint_world_translation(tip, target)
        result[side] = target
    return result

def ground_studio_toe_tips_by_rotation(namespace="", ground_y=0.0):
    """Ground the toe around its authored horizontal hinge without translating it."""
    report = {}
    for side in ("l", "r"):
        toe = _find_template_joint(side + "_toe", namespace)
        tip = _find_template_joint(side + "_toeTip", namespace)
        if not toe or not tip:
            continue
        original = tuple(cmds.getAttr(toe + ".rotate")[0])
        pivot = tuple(cmds.xform(toe, q=True, ws=True, t=True))
        ankle = _find_template_joint(side + "_ankle", namespace)
        if not ankle:
            report[side] = {"status": "rejected", "reason": "missing ankle"}
            continue
        axes = _joint_world_axes(ankle)
        hinge = min(("y", "z"), key=lambda axis: abs(axes[axis].y))

        def sample(angle):
            rotation = (0.0, angle, 0.0) if hinge == "y" else (0.0, 0.0, angle)
            cmds.setAttr(toe + ".rotate", *rotation)
            return tuple(cmds.xform(tip, q=True, ws=True, t=True))

        try:
            before = tuple(cmds.xform(tip, q=True, ws=True, t=True))
            y0, y90, y180 = (sample(a)[1] for a in (0.0, 90.0, 180.0))
            center = (y0 + y180) * 0.5
            a, b = y0 - center, y90 - center
            radius = math.hypot(a, b)
            if radius < 1e-8 or abs(ground_y - center) > radius + 1e-7:
                raise ValueError(f"ground unreachable around local {hinge.upper()}")
            phase = math.atan2(b, a)
            delta = math.acos(max(-1.0, min(1.0, (ground_y-center)/radius)))
            angles = [(math.degrees(phase + sign*delta)+180.0)%360.0-180.0 for sign in (-1, 1)]
            candidates = [(angle, sample(angle)) for angle in angles]
            angle, _ = min(candidates, key=lambda item: math.dist(item[1], before))
            after = sample(angle)
            if abs(after[1]-ground_y) > 1e-4 or math.dist(pivot, tuple(cmds.xform(toe, q=True, ws=True, t=True))) > 1e-4:
                raise ValueError("ground or pivot validation failed")
            length = math.dist(pivot, before)
            if length <= 1.0e-8 or not math.isclose(math.dist(pivot, after), length, rel_tol=1e-6):
                raise ValueError("Grounding changed toe segment length or segment is degenerate")
            report[side] = {"status": "grounded", "rotate" + hinge.upper(): angle,
                            "pivot": pivot, "length": length, "before": before, "after": after}
        except Exception as exc:
            cmds.setAttr(toe + ".rotate", *original)
            report[side] = {"status": "rejected", "reason": str(exc)}
            cmds.warning("[joint_placer] Toe grounding {}: {}".format(side, exc))
    return report


def refine_studio_pelvic_region(mesh, namespace="", protected=()):
    """Use the crotch transition and proximal thigh sections, not a global inset."""
    query = _cached_mesh_interior_query(mesh)
    names = ("pelvis", "hipswing", "spine1", "l_thigh", "r_thigh", "l_knee", "r_knee")
    nodes = {name: _find_template_joint(name, namespace) for name in names}
    if not all(nodes.values()) or set(protected).intersection(names[:5]):
        return {"status": "missing_or_protected", "missing": [n for n in names if not nodes[n]], "protected": sorted(set(protected).intersection(names[:5]))}
    before = {name: tuple(cmds.xform(node, q=True, ws=True, t=True))
              for name, node in nodes.items()}
    p, spine = before["pelvis"], before["spine1"]
    height = query.bounds["height"]
    x = (before["l_thigh"][0] + before["r_thigh"][0]) * 0.5
    # Find the lowest continuous central torso section near the existing hips.
    samples = []
    for i in range(41):
        y = p[1] + height * (-0.09 + i * 0.003)
        interval = _choose_interval(query.axis_intervals((x, y, p[2]), "z"), p[2])
        if interval and interval[1] - interval[0] > height * 0.035:
            samples.append((y, interval))
    if not samples or samples[0][0] <= p[1] - height * 0.089:
        return {"status": "no_bounded_crotch_transition", "before": before}
    crotch = samples[0][0]
    # Preserve plausible authored heights; repair only a pivot near the crotch.
    y = max(p[1], crotch + height * 0.035)
    y = min(y, spine[1] - height * 0.012)
    if y < p[1] or y - p[1] > height * 0.05:
        return {"status": "height_rejected", "before": before}
    depth = _choose_interval(query.axis_intervals((x, y, p[2]), "z"), p[2])
    if not depth:
        return {"status": "no_pelvis_section", "before": before}
    target = (x, y, sum(depth) * 0.5)
    targets = {"pelvis": target, "hipswing": target}
    for side in ("l", "r"):
        name = side + "_thigh"
        seed = before[name]
        probe_y = crotch - height * 0.015
        interval = _same_side_interval(query.axis_intervals((seed[0], probe_y, seed[2]), "x"), side, x, seed[0])
        if not interval or interval[0] <= x <= interval[1]:
            return {"status": "no_isolated_thigh", "before": before}
        hip_x = sum(interval) * 0.5
        # The crotch transition is a height cue. A single slice of the
        # adductors cannot overrule an already supported vertical leg plane.
        knee = before[side + "_knee"]
        if (interval[0] < seed[0] < interval[1]
                and abs(seed[0] - knee[0]) <= query.tolerance
                and query.point_inside(seed)):
            hip_x = seed[0]
        hip_y = seed[1]
        section = _choose_interval(query.axis_intervals((hip_x, hip_y, seed[2]), "z"), seed[2])
        if not section:
            return {"status": "no_hip_depth", "before": before}
        targets[name] = (hip_x, hip_y, sum(section) * 0.5)
    if not all(query.point_inside(point) and math.dist(point, before[name]) <= height * 0.06
               for name, point in targets.items()):
        return {"status": "candidate_rejected", "before": before, "candidate": targets}
    for name in sorted(targets, key=lambda name: nodes[name].count("|")):
        _set_joint_world_translation_preserving_children(nodes[name], targets[name])
    return {"status": "applied", "before": before, "after": targets, "crotch_y": crotch}


def refine_studio_digit_local_sections(mesh, namespace="", protected=()):
    """Bounded cross-section centering in each digit's own longitudinal frame."""
    query = _cached_mesh_interior_query(mesh)
    report = {}
    for name, chain in _studio_finger_chains(namespace).items():
        expected = 4 if name.endswith("_thumb") else 5
        if len(chain) != expected:
            continue
        if any(f"{name}_{i:02d}" in protected for i in range(1, expected)):
            report[name] = {"status": "topology_preserved"}
            continue
        before = [tuple(cmds.xform(j, q=True, ws=True, t=True)) for j in chain]
        vectors = [om.MVector(*p) for p in before]
        targets = list(before)
        for i in range(1, len(chain)-1):
            aim = vectors[i+1] - vectors[i-1]
            if aim.length() <= query.tolerance:
                continue
            aim.normalize()
            hand = _find_template_joint(name.split("_")[0] + "_hand", namespace)
            if not hand:
                continue
            up = _joint_world_axes(hand)["y"]
            up -= aim * (up * aim)
            if up.length() <= 1e-8:
                continue
            up.normalize()
            lateral = aim ^ up
            limit = min((vectors[i+1]-vectors[i]).length(), (vectors[i]-vectors[i-1]).length()) * 0.35
            candidate, _, ok = _recenter_along_direction(query, before[i], lateral, max_offset=limit)
            if ok and query.point_inside(candidate) and math.dist(candidate, before[i]) <= limit:
                targets[i] = candidate
        if any((om.MVector(*b)-om.MVector(*a)) * (vectors[-1]-vectors[1]) <= 0
               for a,b in zip(targets[1:], targets[2:])):
            report[name] = {"status": "rejected_order", "before": before}
            continue
        for joint, target in zip(chain, targets):
            _set_joint_world_translation_preserving_children(joint, target)
        report[name] = {"status": "fitted", "before": before, "after": targets}
    return report


def fit_studio_pelvis_ridge(
    mesh: str,
    namespace: str = "",
) -> Dict[str, Vector3]:
    """Raise the pelvis branch toward the visible pelvic ridge.

    Pelvis, hipswing, and both femoral roots move by one shared scale-relative
    amount. Every other joint is restored to its original world position so
    the correction does not translate the spine, knees, or detailed branches.
    """
    root = _find_template_joint("origin", namespace)
    names = ("pelvis", "hipswing", "l_thigh", "r_thigh")
    targets = {
        name: _find_template_joint(name, namespace)
        for name in names
    }
    if not root or not all(targets.values()):
        return {}
    if (
        cmds.attributeQuery(PELVIS_RIDGE_STAGE_ATTR, node=root, exists=True)
        and cmds.getAttr(root + "." + PELVIS_RIDGE_STAGE_ATTR) == "fitted"
    ):
        if not cmds.attributeQuery(PELVIS_RIDGE_LIFT_ATTR, node=root, exists=True):
            _set_float_attr(
                root,
                PELVIS_RIDGE_LIFT_ATTR,
                get_mesh_bounds(mesh)["height"]
                * STUDIO_PELVIS_RIDGE_LIFT_HEIGHT_RATIO,
            )
        return {
            name: tuple(cmds.xform(
                joint, query=True, worldSpace=True, translation=True
            ))
            for name, joint in targets.items()
        }
    query = _cached_mesh_interior_query(mesh)
    bounds = get_mesh_bounds(mesh)
    lift = bounds["height"] * STUDIO_PELVIS_RIDGE_LIFT_HEIGHT_RATIO
    thigh_inset = bounds["height"] * STUDIO_THIGH_INSET_HEIGHT_RATIO
    center_x = bounds["center"].x
    joints = [root] + (
        cmds.listRelatives(
            root, allDescendents=True, type="joint", fullPath=True
        ) or []
    )
    originals = {
        joint: tuple(cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        for joint in joints
    }
    chosen_lift = 0.0
    for multiplier in (1.0, 0.75, 0.5, 0.25):
        candidate_lift = lift * multiplier
        pelvis_y = originals[targets["pelvis"]][1] + candidate_lift
        candidates = {}
        for name, joint in targets.items():
            point = originals[joint]
            target_x = point[0]
            if name in ("l_thigh", "r_thigh"):
                offset = point[0] - center_x
                target_x = center_x + math.copysign(
                    max(0.0, abs(offset) - thigh_inset), offset
                )
            candidates[name] = (
                target_x,
                pelvis_y,
                point[2],
            )
        if all(query.point_inside(point) for point in candidates.values()):
            chosen_lift = candidate_lift
            break
    target_nodes = set(targets.values())
    pelvis_y = originals[targets["pelvis"]][1] + chosen_lift
    for joint in sorted(originals, key=lambda node: node.count("|")):
        point = originals[joint]
        if joint in target_nodes:
            name = next(key for key, value in targets.items() if value == joint)
            target_x = point[0]
            if name in ("l_thigh", "r_thigh"):
                offset = point[0] - center_x
                target_x = center_x + math.copysign(
                    max(0.0, abs(offset) - thigh_inset), offset
                )
            point = (target_x, pelvis_y, point[2])
        _set_joint_world_translation(joint, point)
    _fit_studio_twist_segments(namespace)
    _set_string_attr(root, PELVIS_RIDGE_STAGE_ATTR, "fitted")
    _set_float_attr(root, PELVIS_RIDGE_LIFT_ATTR, chosen_lift)
    _set_float_attr(root, PELVIS_RIDGE_THIGH_INSET_ATTR, thigh_inset)
    return {
        name: tuple(cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        for name, joint in targets.items()
    }


def fit_studio_detail_joints_to_volume(
    mesh: str,
    root: str,
    namespace: str = "",
    preserve_reference_layout: bool = False,
) -> Dict[str, object]:
    """Conform every non-root studio joint to the character volume."""
    query = _cached_mesh_interior_query(mesh)
    twist_joints = _fit_studio_twist_segments(namespace)
    foot_targets = (
        {}
        if preserve_reference_layout
        else _fit_studio_feet_to_volume(query, namespace)
    )
    joints = cmds.listRelatives(root, allDescendents=True, type="joint", fullPath=True) or []
    joints.sort(key=lambda joint: joint.count("|"))
    original_positions = {
        joint: tuple(cmds.xform(joint, query=True, worldSpace=True, translation=True))
        for joint in joints
    }
    targets = {}
    moved_inside = []
    depth_projected = []
    failed = []
    surface_tokens = (
        "eyelidtip", "brow", "lip", "cheek", "nose", "nostril",
        "chin", "mandible", "adams_apple",
    )
    surface_inset = max(query.diagonal * 0.001, query.tolerance * 20.0)
    for joint in joints:
        point = original_positions[joint]
        if query.point_inside(point):
            targets[joint] = point
            continue
        short_name = _short_name(joint).split(":")[-1].lower()
        target = point
        success = False
        if any(token in short_name for token in surface_tokens):
            intervals = query.axis_intervals(point, "z")
            if intervals:
                front_interval = max(intervals, key=lambda interval: interval[1])
                proposal = (point[0], point[1], front_interval[1] - surface_inset)
                if query.point_inside(proposal):
                    target = proposal
                    success = True
                    depth_projected.append(_short_name(joint))
        if not success:
            target, success = _bounded_move_inside(
                query,
                point,
                query.diagonal * 0.035,
            )
        move_distance = (om.MVector(*target) - om.MVector(*point)).length() if success else 0.0
        if success and move_distance <= query.diagonal * 0.12:
            targets[joint] = target
            moved_inside.append(_short_name(joint))
        else:
            targets[joint] = point
            failed.append(_short_name(joint))

    # Parents first, then restore every child to its independent world target.
    # A corrected parent pivot therefore cannot drag an already fitted branch.
    for joint in joints:
        _set_joint_world_translation(joint, targets[joint])

    remaining = []
    for joint in joints:
        point = tuple(cmds.xform(joint, query=True, worldSpace=True, translation=True))
        if not query.point_inside(point):
            remaining.append(_short_name(joint))
    report = {
        "joint_count": len(joints),
        "twist_joints_placed": twist_joints,
        "foot_targets": foot_targets,
        "moved_inside": moved_inside,
        "depth_projected_surface_joints": depth_projected,
        "failed_projection": failed,
        "outside_joints": remaining,
        "inside_count": len(joints) - len(remaining),
    }
    _set_string_attr(root, STUDIO_VOLUME_REPORT_ATTR, json.dumps(report, sort_keys=True))
    return report
