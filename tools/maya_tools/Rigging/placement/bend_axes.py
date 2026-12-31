"""Set joint rotation limits, bend axes and preferred hinge directions."""

from __future__ import annotations
import re
from typing import Dict, Tuple
import maya.cmds as cmds
import maya.api.OpenMaya as om

from .finger_bend import (
    _project_joint_chain_to_plane,
    _studio_finger_chains,
)
from .joint_axes import (
    _move_joint_orientation_to_rotate,
    _set_joint_world_basis_preserving_children,
)
from .joint_mapping import (
    _short_name,
    _find_template_joint,
    _mapped_joint,
    placement_frame_from_mapping,
    _mapped_finger_chains,
)
from .joint_roll import (
    _configure_preferred_bend_axis,
)
from .skeleton_creation import (
    _set_string_attr,
)
from .skeleton_layout import (
    BEND_AXIS_ATTR,
    BEND_PLANE_ATTR,
    TEMPLATE_KNEE_BEND_AXIS_ATTR,
    STUDIO_TEMPLATE_KNEE_BEND_AXIS,
    BEND_POLICY_ATTR,
)


def configure_studio_bend_axes(root: str, namespace: str = "") -> Dict[str, str]:
    """Author one preferred bend axis while leaving all channels editable."""
    configured = {}
    joint_specs = (
        ("spine1", (1.0, 0.0, 0.0), "spine_yz"),
        ("spine3", (1.0, 0.0, 0.0), "spine_yz"),
        ("spine5", (1.0, 0.0, 0.0), "spine_yz"),
    )
    for name, normal, plane_label in joint_specs:
        joint = _find_template_joint(name, namespace)
        axis = _configure_preferred_bend_axis(
            joint,
            normal,
            plane_label,
        ) if joint else None
        if axis:
            configured[name] = axis

    for side in ("l", "r"):
        name = "{0}_knee".format(side)
        joint = _find_template_joint(name, namespace)
        if joint and cmds.objExists(joint):
            _set_string_attr(joint, BEND_AXIS_ATTR, "y")
            _set_string_attr(joint, BEND_PLANE_ATTR, "leg_local_y_hinge")
            configured[name] = "y"

    all_joints = [root] + (cmds.listRelatives(root, ad=True, type="joint", fullPath=True) or [])
    finger_pattern = re.compile(r"^(?:l|r)_(?:thumb|index|middle|ring|pinky)_\d+$", re.IGNORECASE)
    for joint in all_joints:
        short_name = _short_name(joint).split(":")[-1]
        if not finger_pattern.match(short_name):
            continue
        index = int(short_name.rsplit("_", 1)[-1])
        digit = short_name.split("_")[1].lower()
        minimum_hinge_index = 2 if digit == "thumb" else 3
        if index < minimum_hinge_index:
            continue
        # Thumb 02-terminal and finger 03-terminal expose the common local-Z
        # curl axis. The final DoF pass authors that hinge while separately
        # unlocking transform channels for direct animation/editing.
        _set_string_attr(joint, BEND_AXIS_ATTR, "z")
        _set_string_attr(joint, BEND_PLANE_ATTR, "finger_local_z_curl")
        configured[short_name] = "z"

    _set_string_attr(
        root,
        BEND_POLICY_ATTR,
        "elbow_reference_axis_knee_y_digit02_terminal_z",
    )
    return configured


def configure_studio_elbow_bend_axes_from_channels(
    namespace: str = "",
) -> Dict[str, str]:
    """Bias elbow IK to local Z while keeping every rotate channel editable."""
    configured = {}
    for side in ("l", "r"):
        name = "{0}_lowerarm".format(side)
        joint = _find_template_joint(name, namespace)
        if not joint or not cmds.objExists(joint):
            continue
        axis = "z"
        _set_string_attr(joint, BEND_AXIS_ATTR, axis)
        _set_string_attr(
            joint, BEND_PLANE_ATTR,
            "arm_reference_frame_local_{0}_hinge".format(axis),
        )
        # The lowerarm rest frame is aligned to the arm bend plane so its
        # neutral pose is on rotateZ. Keep XYZ editable; the bend-axis
        # metadata defines the intended hinge without locking channels.
        for component in "XYZ":
            plug = "{0}.preferredAngle{1}".format(joint, component)
            if cmds.objExists(plug):
                cmds.setAttr(plug, 0.0)
        for component in "XYZ":
            plug = "{0}.rotate{1}".format(joint, component)
            if cmds.objExists(plug) and cmds.getAttr(plug, lock=True):
                cmds.setAttr(plug, lock=False)
        configured[name] = axis
    return configured


def zero_studio_elbow_bind_rotations(
    namespace: str = "",
) -> Dict[str, Tuple[float, float, float]]:
    """Keep fitted lowerarm bind orientation on rotate, never jointOrient.

    The fitted world frame is preserved exactly while its Euler values are
    stored in the animator-facing rotate channels. Joint Orient and Rotate
    Axis remain zero, and every channel stays editable.
    """
    result = {}
    for side in ("l", "r"):
        joint = _find_template_joint("{0}_lowerarm".format(side), namespace)
        if not joint or not cmds.objExists(joint):
            continue
        joint = (cmds.ls(joint, long=True) or [joint])[0]
        solved_orientation = _move_joint_orientation_to_rotate(joint)
        for axis in "XYZ":
            plug = "{0}.preferredAngle{1}".format(joint, axis)
            if cmds.objExists(plug):
                cmds.setAttr(plug, 0.0)
        result[_short_name(joint).split(":")[-1]] = solved_orientation
    return result


def enforce_studio_joint_dof_policy(
    namespace: str = "",
) -> Dict[str, str]:
    """Set animator-facing hinge axes without locking transform channels."""
    configured = {}
    for chain_name, chain in _studio_finger_chains(namespace).items():
        start = 1  # Finger joint 02 onward; thumb joint 02 onward.
        for joint in chain[start:]:
            if not joint or not cmds.objExists(joint):
                continue
            # Record the intended curl axis without leaving transform channels
            # locked; the placer must remain fully editable after every fit.
            _set_string_attr(joint, BEND_AXIS_ATTR, "z")
            _set_string_attr(joint, BEND_PLANE_ATTR, "finger_local_z_curl")
            for channel in ("translate", "rotate"):
                for axis in "XYZ":
                    plug = "{0}.{1}{2}".format(joint, channel, axis)
                    if cmds.objExists(plug) and cmds.getAttr(plug, lock=True):
                        cmds.setAttr(plug, lock=False)
            configured[_short_name(joint)] = "z"
    for side in ("l", "r"):
        knee = _find_template_joint("{0}_knee".format(side), namespace)
        if knee and cmds.objExists(knee):
            _set_string_attr(knee, BEND_AXIS_ATTR, "y")
            _set_string_attr(knee, BEND_PLANE_ATTR, "leg_local_y_hinge")
            for channel in ("translate", "rotate"):
                for axis in "XYZ":
                    plug = "{0}.{1}{2}".format(knee, channel, axis)
                    if cmds.objExists(plug) and cmds.getAttr(plug, lock=True):
                        cmds.setAttr(plug, lock=False)
            configured[_short_name(knee)] = "y"
    return configured


def zero_studio_digit_non_curl_rotations(
    namespace: str = "",
) -> Dict[str, int]:
    """Bake digit rest frames into jointOrient so only curl is in rotateZ."""
    result = {}
    for chain_name, chain in _studio_finger_chains(namespace).items():
        for joint in chain[1:]:
            if not joint or not cmds.objExists(joint):
                continue
            basis = cmds.xform(joint, query=True, worldSpace=True, matrix=True)[:12]
            _set_joint_world_basis_preserving_children(joint, basis)
            rotate = tuple(float(value) for value in cmds.getAttr(
                joint + ".rotate"
            )[0])
            result[_short_name(joint)] = int(
                max(abs(value) for value in rotate) <= 1.0e-5
            )
    return result


def enforce_studio_thumb_z_only_rotates(
    namespace: str = "",
) -> Dict[str, Tuple[float, float, float]]:
    """Keep thumb 02-terminal animator rotations on the curl channel only.

    Approved thumb pivots can require a multi-axis rest frame under a lowered,
    scaled hand. Store that fitted rest frame in jointOrient, leaving rotate
    channels neutral and local Z available as the sole authored curl channel.
    Preserve descendant pivots in place without changing DAG paths.
    """
    result = {}
    for side in ("l", "r"):
        chain = _studio_finger_chains(namespace).get(
            "{0}_thumb".format(side), []
        )
        for joint in chain[1:]:
            basis = cmds.xform(joint, query=True, worldSpace=True, matrix=True)[:12]
            _set_joint_world_basis_preserving_children(joint, basis)
            result[_short_name(joint)] = tuple(float(value) for value in cmds.getAttr(
                joint + ".rotate"
            )[0])
    return result


def capture_studio_template_knee_bend_axes(
    namespace: str = "",
) -> Dict[str, str]:
    """Tag knees with the studio template's authored local-Y hinge."""
    result = {}
    for side in ("l", "r"):
        joint = _find_template_joint("{0}_knee".format(side), namespace)
        if not joint:
            continue
        axis = STUDIO_TEMPLATE_KNEE_BEND_AXIS
        _set_string_attr(joint, TEMPLATE_KNEE_BEND_AXIS_ATTR, axis)
        result[side] = axis
    return result


def _studio_knee_hinge_direction(
    side: str,
    namespace: str = "",
) -> om.MVector:
    """Return the normal of one fitted hip-knee-ankle plane."""
    thigh = _find_template_joint("{0}_thigh".format(side), namespace)
    knee = _find_template_joint("{0}_knee".format(side), namespace)
    ankle = _find_template_joint("{0}_ankle".format(side), namespace)
    if thigh and knee and ankle:
        hip_position = om.MVector(*cmds.xform(
            thigh, query=True, worldSpace=True, translation=True
        ))
        knee_position = om.MVector(*cmds.xform(
            knee, query=True, worldSpace=True, translation=True
        ))
        ankle_position = om.MVector(*cmds.xform(
            ankle, query=True, worldSpace=True, translation=True
        ))
        direction = (
            knee_position - hip_position
        ) ^ (
            ankle_position - knee_position
        )
        if direction.length() > 1.0e-8:
            direction.normalize()
            left = _find_template_joint("l_knee", namespace)
            right = _find_template_joint("r_knee", namespace)
            if left and right:
                lateral = om.MVector(*cmds.xform(
                    left, query=True, worldSpace=True, translation=True
                )) - om.MVector(*cmds.xform(
                    right, query=True, worldSpace=True, translation=True
                ))
                if lateral.length() > 1.0e-8 and direction * lateral < 0.0:
                    direction *= -1.0
            return direction
    left = _find_template_joint("l_knee", namespace)
    right = _find_template_joint("r_knee", namespace)
    if left and right:
        direction = om.MVector(*cmds.xform(
            left, query=True, worldSpace=True, translation=True
        )) - om.MVector(*cmds.xform(
            right, query=True, worldSpace=True, translation=True
        ))
        if direction.length() > 1.0e-8:
            direction.normalize()
            return direction
    return om.MVector(1.0, 0.0, 0.0)


def configure_mapped_bend_axes(root: str, joint_map: dict, *, preserve_positions=False) -> Dict[str, str]:
    """Apply the same hinge policy through user-defined HIK joint mappings."""
    configured = {}
    frame = placement_frame_from_mapping(joint_map)
    hinge_specs = (
        ("LeftForeArm", "LeftHand", "y", (0.0, 0.0, -1.0), "arm_final_pose_plane"),
        ("RightForeArm", "RightHand", "y", (0.0, 0.0, -1.0), "arm_final_pose_plane"),
        ("LeftLeg", "LeftFoot", "x", (0.0, 0.0, 1.0), "leg_final_pose_plane"),
        ("RightLeg", "RightFoot", "x", (0.0, 0.0, 1.0), "leg_final_pose_plane"),
    )
    for slot, child_slot, logical_normal, bend_direction, plane_label in hinge_specs:
        joint = _mapped_joint(joint_map, slot)
        child = _mapped_joint(joint_map, child_slot)
        normal = frame.world_normal(logical_normal)
        if joint and child and cmds.objExists(joint) and cmds.objExists(child):
            joint_position = om.MVector(*cmds.xform(
                joint, query=True, worldSpace=True, translation=True
            ))
            child_position = om.MVector(*cmds.xform(
                child, query=True, worldSpace=True, translation=True
            ))
            desired_direction = om.MVector(*frame.logical_to_world(bend_direction))
            hinge_direction = (child_position - joint_position) ^ desired_direction
            if hinge_direction.length() > 1.0e-8:
                hinge_direction.normalize()
                normal = (
                    hinge_direction.x,
                    hinge_direction.y,
                    hinge_direction.z,
                )
        axis = _configure_preferred_bend_axis(
            joint,
            normal,
            plane_label,
        ) if joint else None
        if axis:
            configured[slot] = axis

    for slot in ("Spine", "Spine1", "Spine2", "Spine3"):
        joint = _mapped_joint(joint_map, slot)
        axis = _configure_preferred_bend_axis(
            joint, frame.world_normal("x"), "spine_up_depth"
        ) if joint else None
        if axis:
            configured[slot] = axis

    for chain in _mapped_finger_chains(joint_map):
        if not preserve_positions:
            _project_joint_chain_to_plane(chain)
        for joint in chain[:-1]:
            if not joint or not cmds.objExists(joint):
                continue
            # The official template defines curl as local Z; the mapped
            # hand's current plane normal must not be reinterpreted as Y.
            _set_string_attr(joint, BEND_AXIS_ATTR, "z")
            _set_string_attr(joint, BEND_PLANE_ATTR, "finger_local_z_curl")
            configured[_short_name(joint)] = "z"
    _set_string_attr(root, BEND_POLICY_ATTR, "mapped_planar_prebend_preferred_axis_unlocked")
    return configured
