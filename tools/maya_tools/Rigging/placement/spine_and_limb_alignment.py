"""Align the spine and refine the final knee, wrist, neck and face positions."""

from __future__ import annotations
from typing import Dict, Optional, Tuple
import maya.cmds as cmds
import maya.api.OpenMaya as om

from .body_fit import (
    straighten_core_spine_points,
)
from .joint_axes import (
    _set_joint_world_matrix,
    _joint_world_axes,
    _set_joint_world_translation_preserving_children,
    _orient_joint_x_to_child,
    _move_joint_orientation_to_rotate,
)
from .joint_mapping import (
    _short_name,
    _find_template_joint,
)
from .leg_and_pelvis_fit import (
    _fit_studio_twist_segments,
    _same_side_interval,
)
from .mesh_sections import (
    get_mesh_bounds,
    _choose_interval,
    _cached_mesh_interior_query,
)
from .skeleton_layout import (
    Vector3,
    STUDIO_WRIST_DORSAL_FRACTION,
)


def align_studio_palm_to_elbow_plane(mesh, side, namespace=""):
    """Project a short palm helper onto the fitted elbow plane, preserving digits."""
    joints = [_find_template_joint(side + "_" + name, namespace)
              for name in ("upperarm", "lowerarm", "hand", "handTip")]
    if not all(joints):
        return None
    shoulder, elbow, wrist, tip = [
        om.MVector(*cmds.xform(node, q=True, ws=True, t=True)) for node in joints
    ]
    upper, lower, palm = elbow - shoulder, wrist - elbow, tip - wrist
    normal = upper.normal() ^ lower.normal()
    if normal.length() < 0.03 or palm.length() <= 1e-8:
        return None
    normal.normalize()
    offset = palm * normal
    # Preserve a deliberate wrist bend. Only repair a small out-of-plane
    # residual left after the final upper arm and wrist section fits.
    if abs(offset) > 0.10 * palm.length():
        return None
    target = tuple(wrist + (palm - offset * normal).normal() * palm.length())
    if not _cached_mesh_interior_query(mesh).point_inside(target):
        return None
    _set_joint_world_translation_preserving_children(joints[-1], target)
    return target


def align_studio_leg_front_projection(
    mesh: str = "",
    namespace: str = "",
) -> Dict[str, Tuple[float, float, float]]:
    """Place each knee on its hip-to-ankle line in front view only.

    Knee Y (height) and Z (sagittal depth) remain mesh-fitted. Only lateral X
    is corrected. Front-plane continuity is authoritative even when imperfect
    or asymmetric geometry means the pivot is not the exact kneecap center.
    """
    del mesh
    placed = {}
    for side in ("l", "r"):
        thigh = _find_template_joint("{0}_thigh".format(side), namespace)
        knee = _find_template_joint("{0}_knee".format(side), namespace)
        ankle = _find_template_joint("{0}_ankle".format(side), namespace)
        if not thigh or not knee or not ankle:
            continue
        hip_position = om.MVector(*cmds.xform(
            thigh, query=True, worldSpace=True, translation=True
        ))
        knee_position = om.MVector(*cmds.xform(
            knee, query=True, worldSpace=True, translation=True
        ))
        ankle_position = om.MVector(*cmds.xform(
            ankle, query=True, worldSpace=True, translation=True
        ))
        denominator = ankle_position.y - hip_position.y
        if abs(denominator) <= 1.0e-8:
            continue
        fraction = (knee_position.y - hip_position.y) / denominator
        ideal_x = hip_position.x + (
            (ankle_position.x - hip_position.x) * fraction
        )
        target = (ideal_x, knee_position.y, knee_position.z)
        _set_joint_world_translation_preserving_children(knee, target)
        placed[side] = target
    return placed


def align_studio_knees_to_final_mesh_line(
    mesh: str,
    namespace: str = "",
) -> Dict[str, Tuple[float, float, float]]:
    """Align knees in front view without erasing the sagittal bend.

    Reprojecting depth onto the hip-to-ankle chord made the knee singular.
    Preserve a verified interior bend or use the center of its own section.
    """
    if not mesh or not cmds.objExists(mesh):
        return {}
    query = _cached_mesh_interior_query(mesh)
    center_x = float(get_mesh_bounds(mesh)["center"].x)
    aligned = {}
    for side in ("l", "r"):
        thigh = _find_template_joint("{0}_thigh".format(side), namespace)
        knee = _find_template_joint("{0}_knee".format(side), namespace)
        ankle = _find_template_joint("{0}_ankle".format(side), namespace)
        if not all((thigh, knee, ankle)):
            continue
        hip_point = tuple(cmds.xform(
            thigh, query=True, worldSpace=True, translation=True
        ))
        knee_point = tuple(cmds.xform(
            knee, query=True, worldSpace=True, translation=True
        ))
        ankle_point = tuple(cmds.xform(
            ankle, query=True, worldSpace=True, translation=True
        ))
        denominator = ankle_point[1] - hip_point[1]
        if abs(denominator) <= 1.0e-8:
            continue
        fraction = (knee_point[1] - hip_point[1]) / denominator
        target_x = hip_point[0] + (
            (ankle_point[0] - hip_point[0]) * fraction
        )
        target_z = hip_point[2] + (
            (ankle_point[2] - hip_point[2]) * fraction
        )
        section = _same_side_interval(
            query.axis_intervals(
                (center_x, knee_point[1], target_z), "x"
            ),
            side,
            center_x,
            target_x,
        )
        if section is not None:
            target_x = min(max(target_x, section[0]), section[1])
        depth = query.axis_intervals(
            (target_x, knee_point[1], target_z), "z"
        )
        depth_interval = _choose_interval(depth, target_z)
        if depth_interval:
            low, high = depth_interval
            desired = knee_point[2] if low < knee_point[2] < high else (low + high) * 0.5
            toe = _find_template_joint(side + "_toe", namespace)
            if toe:
                front = cmds.xform(toe, query=True, worldSpace=True, translation=True)[2]
                direction = 1.0 if front >= ankle_point[2] else -1.0
                # Stay inside the section even when the neutral chord grazes
                # a surface. A bent reference keeps its own depth.
                margin = min(abs(denominator) * 0.01, (high - low) * 0.10)
                if (desired - target_z) * direction < margin:
                    desired = target_z + direction * margin
                desired = max(low + margin, min(high - margin, desired))
            target_z = desired
        else:
            target_z = knee_point[2]
        target = (target_x, knee_point[1], target_z)
        if not query.point_inside(target):
            found = None
            for amount in (0.75, 0.5, 0.25):
                candidate = tuple(
                    knee_point[index]
                    + ((target[index] - knee_point[index]) * amount)
                    for index in range(3)
                )
                if query.point_inside(candidate):
                    found = candidate
                    break
            if found is None:
                continue
            target = found
        _set_joint_world_translation_preserving_children(knee, target)
        aligned[_short_name(knee).split(":")[-1]] = tuple(
            float(value) for value in target
        )
    return aligned


def finalize_studio_core_positions_from_mesh(
    mesh: str,
    namespace: str = "",
) -> Dict[str, object]:
    """Re-fit the central spine and leg pivots after orientation restores.

    Preserve the fitted spine heights from the selected mesh/reference solve,
    recenter each vertebra in its own torso section, and center each ankle in
    its own side's mesh section. The knee stays on the hip-to-ankle front-view
    line, clamped to the knee's mesh section.
    """
    if not mesh or not cmds.objExists(mesh):
        return {}
    query = _cached_mesh_interior_query(mesh)
    bounds = get_mesh_bounds(mesh)
    center_x = float(bounds["center"].x)
    result = {"spine": {}, "legs": {}, "twists": []}

    # Center the end pivots on their own mesh sections, then put every
    # intermediate vertebra on the straight line between them. Re-centering
    # each vertebra independently in depth creates the kinked spine reported
    # on this mesh.
    spine_names = {
        "pelvis": "pelvis",
        "spine_01": "spine1",
        "spine_02": "spine3",
        "spine_03": "spine5",
        "spine_04": "spine5_Tip",
        "neck": "neck1",
    }
    spine_joints = {}
    spine_points = {}
    for canonical, name in spine_names.items():
        joint = _find_template_joint(name, namespace)
        if not joint:
            continue
        current = tuple(cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        probe = (center_x, float(current[1]), float(current[2]))
        x_interval = _choose_interval(query.axis_intervals(probe, "x"), center_x)
        spine_x = (
            min(max(center_x, float(x_interval[0])), float(x_interval[1]))
            if x_interval else center_x
        )
        depth = _choose_interval(
            query.axis_intervals((spine_x, float(current[1]), float(current[2])), "z"),
            current[2],
        )
        spine_z = (float(depth[0]) + float(depth[1])) * 0.5 if depth else float(current[2])
        point = (spine_x, float(current[1]), spine_z)
        if query.point_inside(point):
            spine_joints[canonical] = joint
            spine_points[canonical] = point
    spine_points = straighten_core_spine_points(spine_points, query)
    for canonical, point in spine_points.items():
        joint = spine_joints[canonical]
        _set_joint_world_translation_preserving_children(joint, point)
        result["spine"][_short_name(joint).split(":")[-1]] = point

    for side in ("l", "r"):
        thigh = _find_template_joint("{0}_thigh".format(side), namespace)
        knee = _find_template_joint("{0}_knee".format(side), namespace)
        ankle = _find_template_joint("{0}_ankle".format(side), namespace)
        if not all((thigh, knee, ankle)):
            continue
        thigh_point = tuple(cmds.xform(
            thigh, query=True, worldSpace=True, translation=True
        ))
        knee_point = tuple(cmds.xform(
            knee, query=True, worldSpace=True, translation=True
        ))
        ankle_point = tuple(cmds.xform(
            ankle, query=True, worldSpace=True, translation=True
        ))

        # The hip-to-femur pivot can otherwise remain too medial when the
        # pelvis and thighs are one connected mesh section.  Sample just
        # below the crotch, where the two upper-leg volumes are separate, and
        # use that side's section center to place the femoral root.  Keep its
        # fitted height/depth so the character's hip height and sagittal pose
        # remain authored by the approved landmarks.
        thigh_sample_y = max(
            knee_point[1] + (bounds["height"] * 0.16),
            thigh_point[1] - (bounds["height"] * 0.04),
        )
        thigh_sections = _same_side_interval(
            query.axis_intervals(
                (center_x, thigh_sample_y, thigh_point[2]), "x"
            ),
            side,
            center_x,
            thigh_point[0],
        )
        if thigh_sections is not None:
            thigh_center_x = (thigh_sections[0] + thigh_sections[1]) * 0.5
            thigh_depth_sections = query.axis_intervals(
                (thigh_center_x, thigh_sample_y, thigh_point[2]), "z"
            )
            thigh_depth_section = _choose_interval(
                thigh_depth_sections, thigh_point[2]
            )
            thigh_center_z = (
                (thigh_depth_section[0] + thigh_depth_section[1]) * 0.5
                if thigh_depth_section else thigh_point[2]
            )
            fitted_thigh = (
                thigh_center_x,
                thigh_point[1],
                thigh_center_z,
            )
            if query.point_inside(fitted_thigh):
                if fitted_thigh != thigh_point:
                    _set_joint_world_translation_preserving_children(
                        thigh, fitted_thigh
                    )
                    thigh_point = fitted_thigh
                result["legs"][_short_name(thigh).split(":")[-1]] = fitted_thigh

        ankle_intervals = _same_side_interval(
            query.axis_intervals(
                (center_x, ankle_point[1], ankle_point[2]), "x"
            ),
            side,
            center_x,
            ankle_point[0],
        )
        if ankle_intervals is not None:
            ankle_x = (ankle_intervals[0] + ankle_intervals[1]) * 0.5
            depth_intervals = query.axis_intervals(
                (ankle_x, ankle_point[1], ankle_point[2]), "z"
            )
            depth_interval = _choose_interval(
                depth_intervals, ankle_point[2]
            )
            ankle_z = ankle_point[2]
            if depth_interval is not None:
                ankle_z = (depth_interval[0] + depth_interval[1]) * 0.5
            fitted_ankle = (ankle_x, ankle_point[1], ankle_z)
            if query.point_inside(fitted_ankle):
                delta = tuple(
                    fitted_ankle[index] - ankle_point[index]
                    for index in range(3)
                )
                _set_joint_world_translation_preserving_children(
                    ankle, fitted_ankle
                )
                result["legs"][_short_name(ankle).split(":")[-1]] = fitted_ankle
                # The foot is one rigid placement chain from the ankle. Carry
                # its pivots by the same mesh-fit delta so the toe does not
                # remain stranded at the old, over-wide ankle location.
                for child_name in ("{0}_toe".format(side), "{0}_toeTip".format(side)):
                    child = _find_template_joint(child_name, namespace)
                    if not child:
                        continue
                    point = tuple(cmds.xform(
                        child, query=True, worldSpace=True, translation=True
                    ))
                    target = tuple(
                        point[index] + delta[index] for index in range(3)
                    )
                    _set_joint_world_translation_preserving_children(
                        child, target
                    )
                    result["legs"][child_name] = target
                ankle_point = fitted_ankle

        denominator = ankle_point[1] - thigh_point[1]
        if abs(denominator) <= 1.0e-8:
            continue
        fraction = (knee_point[1] - thigh_point[1]) / denominator
        knee_x = thigh_point[0] + (
            (ankle_point[0] - thigh_point[0]) * fraction
        )
        knee_intervals = _same_side_interval(
            query.axis_intervals(
                (center_x, knee_point[1], knee_point[2]), "x"
            ),
            side,
            center_x,
            knee_x,
        )
        if knee_intervals is not None:
            knee_x = min(max(knee_x, knee_intervals[0]), knee_intervals[1])
        knee_depth = query.axis_intervals(
            (knee_x, knee_point[1], knee_point[2]), "z"
        )
        knee_depth_interval = _choose_interval(knee_depth, knee_point[2])
        knee_z = (
            (knee_depth_interval[0] + knee_depth_interval[1]) * 0.5
            if knee_depth_interval else knee_point[2]
        )
        fitted_knee = (knee_x, knee_point[1], knee_z)
        if query.point_inside(fitted_knee):
            _set_joint_world_translation_preserving_children(knee, fitted_knee)
            result["legs"][_short_name(knee).split(":")[-1]] = fitted_knee

    if result["legs"]:
        result["twists"] = _fit_studio_twist_segments(namespace)
    return result


def fit_studio_wrist_pivots_to_mesh(
    mesh: str,
    namespace: str = "",
) -> Dict[str, object]:
    """Re-seat wrist pivots in the hand volume after all reference restores.

    Later approved-frame restores can put the wrist back on the dorsal edge
    after the earlier arm fit.  Reapply the established 60-percent section
    placement as the last positional pass, preserving every child in world
    space so the finger roots/tips do not move with the wrist correction.
    """
    if not mesh or not cmds.objExists(mesh):
        return {}
    query = _cached_mesh_interior_query(mesh)
    result = {}
    for side in ("l", "r"):
        joint = _find_template_joint("{0}_hand".format(side), namespace)
        if not joint:
            continue
        point = tuple(float(value) for value in cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        interval = _choose_interval(
            query.axis_intervals(point, "y"), point[1]
        )
        if interval is None:
            continue
        current_fraction = (point[1] - interval[0]) / max(
            interval[1] - interval[0], 1.0e-8
        )
        # The approved right-side wrist already sits inside the intended
        # section. Preserve hand-authored placements in that band; this final
        # correction exists to pull back wrists that were restored above the
        # palm volume by the template-frame pass.
        if 0.45 <= current_fraction <= 0.65:
            result[_short_name(joint).split(":")[-1]] = {
                "position": point,
                "section_y": interval,
                "section_fraction": current_fraction,
                "inside": bool(query.point_inside(point)),
                "preserved_in_mesh_band": True,
            }
            continue
        target_y = interval[0] + (
            (interval[1] - interval[0]) * STUDIO_WRIST_DORSAL_FRACTION
        )
        target = (point[0], target_y, point[2])
        if not query.point_inside(target):
            # The wrist may sit on a narrow palm transition. Move only the
            # through-volume coordinate onto the mesh before choosing height.
            centered = point
            for _pass in range(3):
                centered, _clearance, found = query.recenter_axis(
                    centered, "z"
                )
                if not found:
                    break
            interval = _choose_interval(
                query.axis_intervals(centered, "y"), centered[1]
            )
            if interval is None:
                continue
            target_y = interval[0] + (
                (interval[1] - interval[0]) * STUDIO_WRIST_DORSAL_FRACTION
            )
            target = (centered[0], target_y, centered[2])
        if not query.point_inside(target):
            continue
        _set_joint_world_translation_preserving_children(joint, target)
        result[_short_name(joint).split(":")[-1]] = {
            "position": target,
            "previous_position": point,
            "section_y": interval,
            "previous_section_fraction": current_fraction,
            "inside": True,
        }
    return result


def finalize_studio_spine_neck_head(
    mesh: str,
    namespace: str = "",
) -> Dict[str, Tuple[float, float, float]]:
    """Reassert the central torso/head line after all detail volume fitting."""
    query = _cached_mesh_interior_query(mesh)
    neck1 = _find_template_joint("neck1", namespace)
    spine_tip = _find_template_joint("spine5_Tip", namespace)
    if not neck1 or not spine_tip:
        return {}
    base = tuple(cmds.xform(
        spine_tip, query=True, worldSpace=True, translation=True
    ))
    placed = {}
    _set_joint_world_translation_preserving_children(neck1, base)
    placed["neck1"] = base
    center_x = base[0]
    for name in ("neck2", "head1", "head1_Tip"):
        joint = _find_template_joint(name, namespace)
        if not joint:
            continue
        point = tuple(cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        target = (center_x, point[1], point[2])
        if name.startswith("head1"):
            interval = _choose_interval(
                query.axis_intervals(target, "z"), target[2]
            )
            if interval is not None:
                target = (
                    center_x,
                    point[1],
                    (interval[0] + interval[1]) * 0.5,
                )
        _set_joint_world_translation_preserving_children(joint, target)
        placed[name] = target
    return placed


def enforce_studio_neck2_midpoint(
    namespace: str = "",
) -> Optional[Vector3]:
    """Keep neck2 exactly halfway between the final neck1 and head1 pivots."""
    neck1 = _find_template_joint("neck1", namespace)
    neck2 = _find_template_joint("neck2", namespace)
    head1 = _find_template_joint("head1", namespace)
    if not all((neck1, neck2, head1)):
        return None
    neck1_position = cmds.xform(
        neck1, query=True, worldSpace=True, translation=True
    )
    head1_position = cmds.xform(
        head1, query=True, worldSpace=True, translation=True
    )
    target = tuple(
        (float(neck1_position[index]) + float(head1_position[index])) * 0.5
        for index in range(3)
    )
    _set_joint_world_translation_preserving_children(neck2, target)
    return target


def enforce_studio_neck2_head1_local_x_plane(
    namespace: str = "",
) -> Dict[str, object]:
    """Aim neck2 at the accepted skull base without translating the head subtree."""
    neck2 = _find_template_joint("neck2", namespace)
    head1 = _find_template_joint("head1", namespace)
    if not neck2 or not head1:
        return {}
    spine_tip = _find_template_joint("spine5_Tip", namespace)
    world_up = (0.0, 0.0, 1.0)
    if spine_tip and cmds.objExists(spine_tip):
        forward = _joint_world_axes(spine_tip)["y"]
        if forward.length() > 1.0e-8:
            forward.normalize()
            world_up = (float(forward.x), float(forward.y), float(forward.z))
    before = tuple(cmds.getAttr(head1 + ".translate")[0])
    _orient_joint_x_to_child(neck2, head1, world_up=world_up)
    _move_joint_orientation_to_rotate(neck2)
    after = tuple(cmds.getAttr(head1 + ".translate")[0])
    if max(abs(after[1]), abs(after[2])) > max(1.0, abs(after[0])) * 1.0e-6:
        raise RuntimeError(f"Cannot align {neck2} to {head1} without moving the skull base.")
    segment = om.MVector(*cmds.xform(
        head1, query=True, worldSpace=True, translation=True
    )) - om.MVector(*cmds.xform(
        neck2, query=True, worldSpace=True, translation=True
    ))
    axis_x = _joint_world_axes(neck2)["x"]
    return {
        "head1_translate_before": before,
        "head1_translate_after": after,
        "head1_local_yz_zero": float(abs(after[1]) <= 1.0e-8 and abs(after[2]) <= 1.0e-8),
        "neck2_x_to_head1_alignment": float(axis_x * segment.normal()) if segment.length() > 1.0e-8 else 0.0,
    }


def align_studio_center_face_positions(
    mesh: str,
    namespace: str = "",
) -> Dict[str, object]:
    """Place central body and face anchors on the mesh front-view midline.

    Capture targets before moving parents and preserve child world matrices.
    """
    bounds = get_mesh_bounds(mesh)
    center_x = float(bounds["center"].x)
    names = (
        "pelvis", "hipswing", "spine1", "spine3", "spine5", "spine5_Tip",
        "neck1", "neck2", "head1", "head1_Tip", "jaw", "jaw_Tip",
        "chin", "mandible", "adams_apple",
        "nose_root", "nose_upper", "nose_tip", "nose_base",
        "c_upper_lip", "c_lower_lip", "upper_teeth", "lower_teeth",
        "tongue1", "tongue2", "tongue3", "tongue4",
    )
    targets = {}
    joints = {}
    for name in names:
        joint = _find_template_joint(name, namespace)
        if not joint or not cmds.objExists(joint):
            continue
        point = tuple(cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        joints[name] = joint
        targets[name] = (center_x, point[1], point[2])
    for name in names:
        joint = joints.get(name)
        if joint:
            _set_joint_world_translation_preserving_children(joint, targets[name])
    return {
        "center_x": center_x,
        "positions": targets,
        "local_translate_x": {
            name: float(cmds.getAttr(joint + ".translateX"))
            for name, joint in joints.items()
        },
    }


def enforce_studio_center_face_local_zeroes(
    namespace: str = "",
    preserve_nose_root_depth: bool = False,
) -> Dict[str, object]:
    """Enforce studio nose local-channel zeroes without moving child branches."""
    result = {}
    for name, axis in (
        ("nose_root", "Z"),
        ("nose_upper", "X"),
        ("nose_tip", "X"),
        ("nose_base", "X"),
    ):
        # Nose-root depth is anatomical: forcing local Z to zero puts it on
        # head1 for characters whose nasal bridge projects forward.
        if name == "nose_root":
            continue
        joint = _find_template_joint(name, namespace)
        if not joint or not cmds.objExists(joint):
            continue
        joint = (cmds.ls(joint, long=True) or [joint])[0]
        child_matrices = [
            (child, cmds.xform(child, query=True, worldSpace=True, matrix=True))
            for child in (
                cmds.listRelatives(
                    joint, children=True, type="joint", fullPath=True
                ) or []
            )
        ]
        plug = "{0}.translate{1}".format(joint, axis)
        before = float(cmds.getAttr(plug))
        cmds.setAttr(plug, 0.0)
        for child, world_matrix in child_matrices:
            if cmds.objExists(child):
                _set_joint_world_matrix(child, world_matrix)
        result[name] = {
            "axis": axis.lower(),
            "before": before,
            "after": float(cmds.getAttr(plug)),
            "preserved_child_count": len(child_matrices),
        }
    return result
