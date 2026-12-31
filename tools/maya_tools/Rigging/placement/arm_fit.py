"""Fit arm joints to the shoulder, wrist and elbow sections."""

from __future__ import annotations
from typing import Dict, Optional
import maya.cmds as cmds
import maya.api.OpenMaya as om

from .body_landmarks import (
    refine_shoulder_landmarks,
)
from .joint_axes import (
    _set_joint_world_translation,
    _set_joint_world_translation_preserving_children,
)
from .joint_mapping import (
    _short_name,
    _find_template_joint,
)
from .mesh_sections import (
    _choose_interval,
    _recenter_along_direction,
    MeshInteriorQuery,
    _cached_mesh_interior_query,
)
from .skeleton_layout import (
    Vector3,
    STUDIO_WRIST_DORSAL_FRACTION,
)


def fit_studio_arm_red_dot_refinement(
    mesh: str,
    namespace: str = "",
) -> Dict[str, object]:
    """Audit the topology-fitted shoulder, elbow, and wrist landmarks.

    The approved topology transfer already places these pivots from the source
    rigs.  A former post-pass recentered the chain independently and then
    projected the wrist onto a synthetic plane.  That destroyed the fitted
    shoulder/wrist landmarks and translated the complete finger hierarchy.
    Arm orientation is now solved from this immutable triangle instead.
    """
    query = _cached_mesh_interior_query(mesh)
    placed = {}
    for side in ("l", "r"):
        joints = [
            _find_template_joint("{0}_upperarm".format(side), namespace),
            _find_template_joint("{0}_lowerarm".format(side), namespace),
            _find_template_joint("{0}_hand".format(side), namespace),
        ]
        if not all(joints):
            continue
        for joint in joints:
            target = tuple(cmds.xform(
                joint, query=True, worldSpace=True, translation=True
            ))
            placed[_short_name(joint)] = {
                "position": target,
                "inside": bool(query.point_inside(target)),
            }
    return {
        "placed": placed,
        "placed_count": 0,
        "method": "preserve_topology_reference_landmarks",
    }


def fit_studio_arm_hand_from_reference(
    mesh: str,
    namespace: str = "",
    reference_targets: Optional[Dict[str, Vector3]] = None,
) -> Dict[str, object]:
    """Restore approved mesh-relative arm and hand landmarks exactly.

    Topology transfer from the approved rig corpus owns elbow, wrist, and
    digit anatomy. No independent per-joint section-centering is allowed here:
    that post-process bent otherwise correct arms and pushed fingertips onto a
    shell edge. A later hand-volume pass may adjust only the through-volume
    coordinate before digit planarity and orientation are finalized.
    """
    query = _cached_mesh_interior_query(mesh)
    targets = reference_targets or {}
    restored = {}
    ordered_names = []
    for side in ("l", "r"):
        ordered_names.extend((
            "{0}_lowerarm".format(side),
            "{0}_hand".format(side),
            "{0}_handTip".format(side),
        ))
        for digit in ("thumb", "index", "middle", "ring", "pinky"):
            count = 4 if digit == "thumb" else 5
            ordered_names.extend(
                "{0}_{1}_{2:02d}".format(side, digit, index)
                for index in range(1, count + 1)
            )

    for name in ordered_names:
        target = targets.get(name)
        joint = _find_template_joint(name, namespace)
        if target is None or not joint:
            continue
        target = tuple(float(value) for value in target)
        _set_joint_world_translation(joint, target)
        restored[name] = {
            "position": target,
            "inside": bool(query.point_inside(target)),
        }

    return {
        "method": "approved_topology_reference_landmarks",
        "placed": restored,
        "placed_count": len(restored),
        "independent_section_centering": False,
    }


def _find_studio_elbow_section(
    query: "MeshInteriorQuery",
    shoulder: Vector3,
    wrist: Vector3,
) -> Optional[Vector3]:
    """Find the compact elbow section along a posed shoulder-to-wrist span."""
    start = om.MVector(*shoulder)
    end = om.MVector(*wrist)
    aim = end - start
    if aim.length() <= 1.0e-8:
        return None
    aim.normalize()

    # Build the cross-section in the arm's own frame. This remains valid for
    # both T- and A-poses, unlike world-Y/world-Z section measurements.
    depth_axis = om.MVector(0.0, 0.0, 1.0)
    depth_axis -= aim * (depth_axis * aim)
    if depth_axis.length() <= 1.0e-8:
        depth_axis = om.MVector(0.0, 1.0, 0.0)
        depth_axis -= aim * (depth_axis * aim)
    if depth_axis.length() <= 1.0e-8:
        return None
    depth_axis.normalize()
    section_axis = depth_axis ^ aim
    section_axis.normalize()

    candidates = []
    # Search the broad anatomical elbow zone, then prefer the tightest
    # cross-section. A fixed 42% preference masked the mesh evidence and put
    # elbows too far down the forearm on characters with long upper arms.
    for step in range(81):
        fraction = 0.32 + (step * (0.20 / 80.0))
        sample = start + ((end - start) * fraction)
        point = (sample.x, sample.y, sample.z)
        depth_clearance = section_clearance = 0.0
        depth_ok = section_ok = False
        for _pass in range(2):
            point, depth_clearance, depth_ok = _recenter_along_direction(
                query, point, depth_axis
            )
            point, section_clearance, section_ok = _recenter_along_direction(
                query, point, section_axis
            )
        if not (depth_ok and section_ok and query.point_inside(point)):
            continue
        area = max(depth_clearance, query.tolerance) * max(
            section_clearance, query.tolerance
        )
        candidates.append((fraction, area, point))
    if not candidates:
        return None
    # Smooth over adjacent samples so a single noisy mesh slice does not
    # become the hinge. Keep a modest anatomical prior around 42% as a tie
    # breaker, not as the primary selection criterion.
    candidates.sort(key=lambda item: item[0])
    scored = []
    for index, (fraction, area, point) in enumerate(candidates):
        neighborhood = candidates[max(0, index - 1):min(len(candidates), index + 2)]
        smoothed_area = sum(item[1] for item in neighborhood) / len(neighborhood)
        prior = abs(fraction - 0.42) / 0.10
        scored.append((smoothed_area * (1.0 + 0.06 * prior), fraction, point))
    return min(scored, key=lambda item: (item[0], abs(item[1] - 0.42)))[2]


def fit_studio_elbow_pivots_to_mesh(
    mesh: str,
    namespace: str = "",
) -> Dict[str, object]:
    """Fit both elbow pivots consistently at the approved arm-chain fraction."""
    if not mesh or not cmds.objExists(mesh):
        return {}
    query = _cached_mesh_interior_query(mesh)
    result = {}
    for side in ("l", "r"):
        shoulder = _find_template_joint("{0}_upperarm".format(side), namespace)
        elbow = _find_template_joint("{0}_lowerarm".format(side), namespace)
        wrist = _find_template_joint("{0}_hand".format(side), namespace)
        if not all((shoulder, elbow, wrist)):
            continue
        shoulder_position = tuple(cmds.xform(
            shoulder, query=True, worldSpace=True, translation=True
        ))
        elbow_position = tuple(cmds.xform(
            elbow, query=True, worldSpace=True, translation=True
        ))
        wrist_position = tuple(cmds.xform(
            wrist, query=True, worldSpace=True, translation=True
        ))
        target = _find_studio_elbow_section(
            query, shoulder_position, wrist_position
        )
        if target is None:
            continue
        _set_joint_world_translation_preserving_children(elbow, target)
        span = om.MVector(*wrist_position) - om.MVector(*shoulder_position)
        actual_fraction = (
            (om.MVector(*target) - om.MVector(*shoulder_position)) * span.normal()
        ) / max(span.length(), 1.0e-8)
        result[_short_name(elbow).split(":")[-1]] = {
            "position": tuple(float(value) for value in target),
            "previous_position": elbow_position,
            "shoulder_to_wrist_fraction": float(actual_fraction),
            "inside": bool(query.point_inside(target)),
        }
    return result


def fit_studio_arm_hinge_plane_to_mesh(
    mesh: str,
    namespace: str = "",
) -> Dict[str, object]:
    """Conform arm pivots without flattening an authored A-pose into a T-pose.

    Atlas transfer supplies stable longitudinal landmarks, while the target
    mesh owns each pivot's through-volume depth. Shoulder, elbow, and wrist
    must *not* share one world-Y value: doing that drags an A-pose shoulder down
    into the armpit. Preserve the fitted shoulder and the atlas elbow height,
    center their depth independently, and apply the 60-percent dorsal rule only
    inside the wrist's own section. The later hinge-orientation pass derives
    local Z from this final shoulder/elbow/wrist triangle.
    """
    query = _cached_mesh_interior_query(mesh)
    report = {}
    # This function runs after approved matrices may have been restored on an
    # existing skeleton. Refit the shoulder here—not only in the initial point
    # solve—so an obsolete chest/armpit pivot cannot overwrite the deltoid fit.
    arm_points = {}
    for side in ("l", "r"):
        for role in ("clavicle", "upperarm", "lowerarm"):
            name = "{0}_{1}".format(side, role)
            joint = _find_template_joint(name, namespace)
            if joint:
                arm_points[name] = tuple(cmds.xform(
                    joint, query=True, worldSpace=True, translation=True
                ))
    refined_arm_points = refine_shoulder_landmarks(arm_points, query)
    for side in ("l", "r"):
        name = "{0}_upperarm".format(side)
        joint = _find_template_joint(name, namespace)
        target = refined_arm_points.get(name)
        if joint and target and target != arm_points.get(name):
            _set_joint_world_translation_preserving_children(joint, target)

    for side in ("l", "r"):
        names = [
            "{0}_upperarm".format(side),
            "{0}_lowerarm".format(side),
            "{0}_hand".format(side),
        ]
        joints = [_find_template_joint(name, namespace) for name in names]
        if not all(joints):
            continue

        shoulder_position = tuple(cmds.xform(
            joints[0], query=True, worldSpace=True, translation=True
        ))
        wrist_position = tuple(cmds.xform(
            joints[2], query=True, worldSpace=True, translation=True
        ))
        elbow_section = _find_studio_elbow_section(
            query, shoulder_position, wrist_position
        )
        if elbow_section is not None:
            _set_joint_world_translation_preserving_children(
                joints[1], elbow_section
            )

        original = []
        depth_centered = []
        for index, joint in enumerate(joints):
            point = tuple(cmds.xform(
                joint, query=True, worldSpace=True, translation=True
            ))
            original.append(tuple(float(value) for value in point))
            # The shoulder refinement already found the compact humeral section
            # in 3D. A new axis ray here can see the connected torso and pull it
            # back into the chest, so preserve that result exactly.
            if index > 0:
                for _pass in range(3):
                    point, _clearance, _found_z = query.recenter_axis(point, "z")
            depth_centered.append(tuple(float(value) for value in point))

        wrist_y_interval = _choose_interval(
            query.axis_intervals(depth_centered[2], "y"),
            depth_centered[2][1],
        )
        wrist_y = (
            wrist_y_interval[0]
            + (
                (wrist_y_interval[1] - wrist_y_interval[0])
                * STUDIO_WRIST_DORSAL_FRACTION
            )
            if wrist_y_interval else depth_centered[2][1]
        )
        shoulder_to_wrist_x = depth_centered[2][0] - depth_centered[0][0]
        elbow_ratio = (
            (depth_centered[1][0] - depth_centered[0][0]) / shoulder_to_wrist_x
            if abs(shoulder_to_wrist_x) > 1.0e-8 else 0.5
        )
        chord_z = depth_centered[0][2] + (
            (depth_centered[2][2] - depth_centered[0][2]) * elbow_ratio
        )
        # The elbow section's volume centroid is biased toward the outer elbow
        # mass. The anatomical flexion/inner side is across the section from
        # that offset, so the hinge pivot must travel in the opposite direction.
        mesh_bend_sign = -1.0 if depth_centered[1][2] >= chord_z else 1.0
        targets = []
        for index, center in enumerate(depth_centered):
            # Preserve each longitudinal landmark. Only the wrist gets the
            # explicit dorsal-height rule; shoulder and elbow retain their own
            # fitted/atlas Y values so an A-pose remains an A-pose.
            target_y = wrist_y if index == 2 else original[index][1]
            target = (center[0], target_y, center[2])
            if index == 1:
                elbow_interval = _choose_interval(
                    query.axis_intervals(target, "z"),
                    target[2],
                )
                if elbow_interval:
                    # Keep the hinge pivot at the center of the elbow's actual
                    # through-volume section. The former 2/3-depth bias pulled
                    # the hinge toward the outer surface and kinked the arm.
                    target = (
                        target[0],
                        target[1],
                        (elbow_interval[0] + elbow_interval[1]) * 0.5,
                    )
                    found_z = True
                else:
                    found_z = False
            elif index == 2:
                for _pass in range(3):
                    target, _clearance, found_z = query.recenter_axis(target, "z")
            else:
                found_z = True
            if not found_z or not query.point_inside(target):
                target = center
            targets.append(tuple(float(value) for value in target))

        for name, joint, target in zip(names, joints, targets):
            _set_joint_world_translation_preserving_children(joint, target)
            report[name] = {
                "position": target,
                "inside": bool(query.point_inside(target)),
            }
    return {
        "method": "pose_preserving_mesh_depth_local_z_hinge_plane",
        "wrist_section_fraction_from_bottom": STUDIO_WRIST_DORSAL_FRACTION,
        "elbow_section_fraction_from_inner": 2.0 / 3.0,
        "placed": report,
        "placed_count": len(report),
    }
