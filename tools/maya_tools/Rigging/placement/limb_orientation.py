"""Set the joint rotation frames for arms, legs and twist joints."""

from __future__ import annotations
import math
from typing import Dict, Optional, Sequence, Tuple
import maya.cmds as cmds
import maya.api.OpenMaya as om

from .bend_axes import (
    _studio_knee_hinge_direction,
)
from .joint_axes import (
    _set_joint_world_matrix,
    _joint_world_axes,
    _preserve_child_world_matrices,
    _upright_aim_basis,
    _set_joint_world_translation,
    _set_joint_world_basis_preserving_children,
    _orient_joint_x_to_child,
    _orient_joint_with_world_z_hinge,
    _move_joint_orientation_to_rotate,
)
from .joint_mapping import (
    _short_name,
    _find_template_joint,
)
from .joint_roll import (
    solve_template_joint_roll_vectors,
    _reference_roll_basis,
)
from .skeleton_creation import (
    _set_string_attr,
)
from .skeleton_layout import (
    BEND_AXIS_ATTR,
    BEND_PLANE_ATTR,
    TEMPLATE_KNEE_BEND_AXIS_ATTR,
    STUDIO_KNEE_PREFERRED_FLEXION_DEGREES,
)


def orient_studio_arm_chains(
    mesh: str = "",
    namespace: str = "",
    only_joints: Optional[Sequence[str]] = None,
) -> Dict[str, Tuple[float, float, float]]:
    """Aim arm X axes at placed children and transfer approved template roll.

    Joint placement owns every pivot.  The atlas owns only the relative frame:
    left +X runs down the arm and right -X runs down it, while Y/Z retain the
    same roll used by approved production rigs.  This avoids deriving roll from
    an almost-flat arm triangle, which was unstable and broke pose matching.
    """
    offsets = {}
    for side in ("l", "r"):
        aim_sign = 1.0 if side == "l" else -1.0
        names = [
            "{0}_clavicle".format(side),
            "{0}_upperarm".format(side),
            "{0}_lowerarm".format(side),
            "{0}_hand".format(side),
            "{0}_handTip".format(side),
        ]
        chain = [
            _find_template_joint(name, namespace) for name in names
        ]
        chain = [
            (cmds.ls(joint, long=True) or [joint])[0]
            if joint and cmds.objExists(joint) else None
            for joint in chain
        ]
        desired_x = {}
        for name, parent, child in zip(names[:-1], chain[:-1], chain[1:]):
            if not parent or not child:
                continue
            origin = om.MVector(*cmds.xform(
                parent, query=True, worldSpace=True, translation=True
            ))
            target = om.MVector(*cmds.xform(
                child, query=True, worldSpace=True, translation=True
            ))
            direction = (target - origin) * aim_sign
            if direction.length() > 1.0e-8:
                desired_x[name] = direction.normal()
        if names[-2] in desired_x:
            desired_x[names[-1]] = om.MVector(desired_x[names[-2]])
        reference_roll = solve_template_joint_roll_vectors(desired_x)

        fallback_y = om.MVector(0.0, 1.0, 0.0)
        selected_joints = set(only_joints) if only_joints is not None else None
        for name, joint in zip(names, chain):
            x_axis = desired_x.get(name)
            if (
                not joint
                or x_axis is None
                or (selected_joints is not None and name not in selected_joints)
            ):
                continue
            y_axis = reference_roll.get(name)
            if y_axis is None:
                y_axis = om.MVector(fallback_y)
                y_axis -= x_axis * (y_axis * x_axis)
                if y_axis.length() <= 1.0e-8:
                    y_axis = om.MVector(0.0, 0.0, 1.0)
            basis = _reference_roll_basis(x_axis, y_axis)
            _set_joint_world_basis_preserving_children(
                joint,
                [
                    basis[0].x, basis[0].y, basis[0].z, 0.0,
                    basis[1].x, basis[1].y, basis[1].z, 0.0,
                    basis[2].x, basis[2].y, basis[2].z, 0.0,
                ],
            )

        # Every child in the primary arm chain must sit solely on its parent's
        # local X axis. Re-aiming above makes Y/Z numerical noise only.
        for index, joint in enumerate(chain[1:], start=1):
            parent_name = names[index - 1]
            if (
                not joint
                or not cmds.objExists(joint)
                or (selected_joints is not None and parent_name not in selected_joints)
            ):
                continue
            # The handTip is the parent of the digit chains in production
            # templates. Keep its fitted off-axis palm offset so reorienting
            # the hand never drags the fingers into the hand's local-X plane.
            if (parent_name not in {"l_hand", "r_hand"} and parent_name in desired_x
                    and joint.rpartition("|")[0] == chain[index - 1]):
                for axis in "YZ":
                    plug = joint + ".translate" + axis
                    if abs(cmds.getAttr(plug)) < 1e-8:
                        cmds.setAttr(plug, 0.0)
            offsets[_short_name(joint)] = (
                float(cmds.getAttr(joint + ".translateX")),
                float(cmds.getAttr(joint + ".translateY")),
                float(cmds.getAttr(joint + ".translateZ")),
            )
    return offsets


def orient_studio_leg_reference_frames(
    mesh: str = "",
    namespace: str = "",
) -> Dict[str, Tuple[float, float, float]]:
    """Transfer approved leg roll without changing fitted leg/foot pivots."""
    offsets = {}
    for side in ("l", "r"):
        aim_sign = 1.0 if side == "l" else -1.0
        names = [
            "{0}_thigh".format(side),
            "{0}_knee".format(side),
            "{0}_ankle".format(side),
            "{0}_toe".format(side),
            "{0}_toeTip".format(side),
        ]
        chain = [
            _find_template_joint(name, namespace) for name in names
        ]
        chain = [
            (cmds.ls(joint, long=True) or [joint])[0]
            if joint and cmds.objExists(joint) else None
            for joint in chain
        ]
        desired_x = {}
        for name, parent, child in zip(names[:-1], chain[:-1], chain[1:]):
            if not parent or not child:
                continue
            origin = om.MVector(*cmds.xform(
                parent, query=True, worldSpace=True, translation=True
            ))
            target = om.MVector(*cmds.xform(
                child, query=True, worldSpace=True, translation=True
            ))
            direction = (target - origin) * aim_sign
            if direction.length() > 1.0e-8:
                desired_x[name] = direction.normal()
        if names[-2] in desired_x:
            desired_x[names[-1]] = om.MVector(desired_x[names[-2]])
        reference_roll = solve_template_joint_roll_vectors(desired_x)
        for name, joint in zip(names, chain):
            x_axis = desired_x.get(name)
            y_axis = reference_roll.get(name)
            if not joint or x_axis is None:
                continue
            # Without a template, use the incoming roll projected onto the
            # bone plane. Never erase offsets on an unaimed parent.
            if y_axis is None:
                basis = _upright_aim_basis(x_axis, tuple(_joint_world_axes(joint)["y"]))
            else:
                basis = _reference_roll_basis(x_axis, y_axis)
            _set_joint_world_basis_preserving_children(
                joint,
                [
                    basis[0].x, basis[0].y, basis[0].z, 0.0,
                    basis[1].x, basis[1].y, basis[1].z, 0.0,
                    basis[2].x, basis[2].y, basis[2].z, 0.0,
                ],
            )
        for parent_name, parent, joint in zip(names, chain, chain[1:]):
            if not joint or not parent or parent_name not in desired_x:
                continue
            if joint.rpartition("|")[0] != parent:
                continue
            offsets[_short_name(joint)] = (
                float(cmds.getAttr(joint + ".translateX")),
                float(cmds.getAttr(joint + ".translateY")),
                float(cmds.getAttr(joint + ".translateZ")),
            )
    return offsets


def enforce_studio_elbow_z_hinges(
    namespace: str = "",
) -> Dict[str, Tuple[float, float, float]]:
    """Preserve the authored arm frame and identify its local bend axis.

    Arm roll is already transferred from approved production rigs by
    :func:`orient_studio_arm_chains`.  Do not rebuild that frame from the
    shoulder/elbow/wrist triangle here: on relaxed arms the triangle can be
    nearly degenerate and its normal can rotate local Y/Z by 90 degrees,
    separating the shoulder and elbow frames from the project standard.
    Preserve the transferred frame and record the dominant local hinge axis.
    """
    result = {}
    for side in ("l", "r"):
        joint = _find_template_joint("{0}_lowerarm".format(side), namespace)
        hand = _find_template_joint("{0}_hand".format(side), namespace)
        if not joint or not hand:
            continue
        joint = (cmds.ls(joint, long=True) or [joint])[0]
        hand = (cmds.ls(hand, long=True) or [hand])[0]
        cmds.setAttr(hand + ".translateY", 0.0)
        cmds.setAttr(hand + ".translateZ", 0.0)

        cmds.joint(joint, edit=True, degreeOfFreedom="xyz")
        cmds.joint(joint, edit=True, degreeOfFreedom="xyz")
        _set_string_attr(joint, BEND_AXIS_ATTR, "z")
        _set_string_attr(joint, BEND_PLANE_ATTR, "arm_reference_frame_pending")
        result[side] = tuple(float(value) for value in cmds.getAttr(
            joint + ".rotate"
        )[0])
    return result


def orient_studio_elbow_z_hinge_frames(
    namespace: str = "",
) -> Dict[str, float]:
    """Align upperarm/lowerarm frames to their bend plane for rotateZ curl.

    The two segment X axes are aimed at their placed children. Their shared Z
    axis is the shoulder-elbow-wrist plane normal, so the lowerarm's fitted
    rest bend is representable by rotateZ alone with jointOrient and
    rotateAxis both zero. Joint positions and child world matrices are kept.
    """
    result = {}
    for side in ("l", "r"):
        aim_sign = 1.0 if side == "l" else -1.0
        upperarm = _find_template_joint("{0}_upperarm".format(side), namespace)
        lowerarm = _find_template_joint("{0}_lowerarm".format(side), namespace)
        hand = _find_template_joint("{0}_hand".format(side), namespace)
        if not all((upperarm, lowerarm, hand)):
            continue
        upperarm = (cmds.ls(upperarm, long=True) or [upperarm])[0]
        lowerarm = (cmds.ls(lowerarm, long=True) or [lowerarm])[0]
        hand = (cmds.ls(hand, long=True) or [hand])[0]
        shoulder_position = om.MVector(*cmds.xform(
            upperarm, query=True, worldSpace=True, translation=True
        ))
        elbow_position = om.MVector(*cmds.xform(
            lowerarm, query=True, worldSpace=True, translation=True
        ))
        wrist_position = om.MVector(*cmds.xform(
            hand, query=True, worldSpace=True, translation=True
        ))
        upper_x = (elbow_position - shoulder_position) * aim_sign
        lower_x = (wrist_position - elbow_position) * aim_sign
        if upper_x.length() <= 1.0e-8 or lower_x.length() <= 1.0e-8:
            continue
        upper_x.normalize()
        lower_x.normalize()
        plane_z = upper_x ^ lower_x
        if plane_z.length() <= 1.0e-8:
            continue
        plane_z.normalize()
        def _world_basis(x_axis):
            y_axis = plane_z ^ x_axis
            y_axis.normalize()
            z_axis = x_axis ^ y_axis
            z_axis.normalize()
            return [
                x_axis.x, x_axis.y, x_axis.z, 0.0,
                y_axis.x, y_axis.y, y_axis.z, 0.0,
                z_axis.x, z_axis.y, z_axis.z, 0.0,
            ]

        _set_joint_world_basis_preserving_children(
            upperarm, _world_basis(upper_x)
        )
        _set_joint_world_basis_preserving_children(
            lowerarm, _world_basis(lower_x)
        )
        for axis in "XYZ":
            plug = "{0}.preferredAngle{1}".format(lowerarm, axis)
            if cmds.objExists(plug):
                cmds.setAttr(plug, 0.0)
        _set_string_attr(lowerarm, BEND_AXIS_ATTR, "z")
        _set_string_attr(lowerarm, BEND_PLANE_ATTR, "arm_local_z_hinge")
        result[_short_name(lowerarm).split(":")[-1]] = float(
            _joint_world_axes(upperarm)["z"]
            * _joint_world_axes(lowerarm)["z"]
        )
    return result

def enforce_studio_knee_y_hinges(
    namespace: str = "",
) -> Dict[str, Tuple[float, float, float]]:
    """Express each fitted knee pose exclusively on local rotateY.

    The thigh frame comes from the hip-knee-ankle plane, with local Y normal
    to that plane. Mesh-relative pivots stay fixed while the knee and every
    child through toeTip use signed local Translate X only.
    """
    result = {}
    for side in ("l", "r"):
        thigh = _find_template_joint("{0}_thigh".format(side), namespace)
        knee = _find_template_joint("{0}_knee".format(side), namespace)
        ankle = _find_template_joint("{0}_ankle".format(side), namespace)
        if not thigh or not knee or not ankle:
            continue
        thigh = (cmds.ls(thigh, long=True) or [thigh])[0]
        knee = (cmds.ls(knee, long=True) or [knee])[0]
        ankle = (cmds.ls(ankle, long=True) or [ankle])[0]
        hip_position = om.MVector(*cmds.xform(
            thigh, query=True, worldSpace=True, translation=True
        ))
        knee_position = om.MVector(*cmds.xform(
            knee, query=True, worldSpace=True, translation=True
        ))
        ankle_position = om.MVector(*cmds.xform(
            ankle, query=True, worldSpace=True, translation=True
        ))
        upper_segment = knee_position - hip_position
        lower_segment = ankle_position - knee_position
        if upper_segment.length() <= 1.0e-8 or lower_segment.length() <= 1.0e-8:
            continue

        aim_sign = 1.0 if side == "l" else -1.0
        thigh_axes_before = _joint_world_axes(thigh)
        thigh_x = upper_segment.normal() * aim_sign
        plane_normal = upper_segment ^ lower_segment
        if plane_normal.length() <= 1.0e-8:
            thigh_y = om.MVector(thigh_axes_before["y"])
            thigh_y -= thigh_x * (thigh_y * thigh_x)
        else:
            thigh_y = plane_normal.normal()
        if thigh_y.length() <= 1.0e-8:
            continue
        thigh_y.normalize()
        thigh_z = thigh_x ^ thigh_y
        thigh_z.normalize()
        thigh_y = thigh_z ^ thigh_x
        thigh_y.normalize()
        if thigh_y * thigh_axes_before["y"] < 0.0:
            thigh_y *= -1.0
            thigh_z *= -1.0
        _set_joint_world_basis_preserving_children(
            thigh,
            [
                thigh_x.x, thigh_x.y, thigh_x.z, 0.0,
                thigh_y.x, thigh_y.y, thigh_y.z, 0.0,
                thigh_z.x, thigh_z.y, thigh_z.z, 0.0,
            ],
        )
        cmds.setAttr(knee + ".translateY", 0.0)
        cmds.setAttr(knee + ".translateZ", 0.0)

        with _preserve_child_world_matrices(knee):
            for attribute in ("rotate", "jointOrient", "rotateAxis"):
                if cmds.objExists("{0}.{1}".format(knee, attribute)):
                    cmds.setAttr(
                        "{0}.{1}".format(knee, attribute), 0.0, 0.0, 0.0
                    )
            desired_x = lower_segment.normal() * aim_sign
            thigh_axes = _joint_world_axes(thigh)
            local_x = desired_x * thigh_axes["x"]
            local_z = desired_x * thigh_axes["z"]
            base_angle = math.degrees(math.atan2(local_z, local_x))
            candidates = (
                base_angle, -base_angle,
                base_angle + 180.0, base_angle - 180.0,
                -base_angle + 180.0, -base_angle - 180.0,
            )
            best_angle = 0.0
            best_alignment = -2.0
            for candidate in candidates:
                cmds.setAttr(knee + ".rotate", 0.0, candidate, 0.0)
                alignment = _joint_world_axes(knee)["x"] * desired_x
                if alignment > best_alignment:
                    best_alignment = alignment
                    best_angle = candidate
            cmds.setAttr(knee + ".rotate", 0.0, best_angle, 0.0)
            # Bend policy is metadata/orientation, never a channel lock.
            cmds.joint(knee, edit=True, degreeOfFreedom="xyz")
            # Prefer posterior knee flexion. Determine the sign from the live
            # local-Y axis and the shin direction so mirrored sides bend the same
            # anatomical way even though their local frames are mirrored.
            knee_y_axis = _joint_world_axes(knee)["y"]
            positive_rotation_delta = knee_y_axis ^ lower_segment
            posterior_sign = -1.0 if positive_rotation_delta.z > 0.0 else 1.0
            preferred_y = (
                best_angle
                + posterior_sign * STUDIO_KNEE_PREFERRED_FLEXION_DEGREES
            )
            cmds.setAttr(knee + ".preferredAngleX", 0.0)
            cmds.setAttr(knee + ".preferredAngleY", preferred_y)
            cmds.setAttr(knee + ".preferredAngleZ", 0.0)

        for name in ("ankle", "toe", "toeTip"):
            joint = _find_template_joint("{0}_{1}".format(side, name), namespace)
            if joint and cmds.objExists(joint):
                cmds.setAttr(joint + ".translateY", 0.0)
                cmds.setAttr(joint + ".translateZ", 0.0)
        result[side] = (0.0, preferred_y, 0.0)
    return result


def orient_studio_leg_chains(
    namespace: str = "",
    only_joints: Optional[Sequence[str]] = None,
) -> Dict[str, Tuple[float, float, float]]:
    """Author studio-mirrored signed-X frames for both leg chains."""
    offsets = {}
    for side in ("l", "r"):
        aim_sign = 1.0 if side == "l" else -1.0
        chain = [
            _find_template_joint("{0}_thigh".format(side), namespace),
            _find_template_joint("{0}_knee".format(side), namespace),
            _find_template_joint("{0}_ankle".format(side), namespace),
            _find_template_joint("{0}_toe".format(side), namespace),
            _find_template_joint("{0}_toeTip".format(side), namespace),
        ]
        world_positions = {
            joint: tuple(cmds.xform(
                joint, query=True, worldSpace=True, translation=True
            ))
            for joint in chain if joint and cmds.objExists(joint)
        }
        chain_names = (
            "{0}_thigh".format(side),
            "{0}_knee".format(side),
            "{0}_ankle".format(side),
            "{0}_toe".format(side),
            "{0}_toeTip".format(side),
        )
        desired_x = {}
        for name, parent, child in zip(
            chain_names[:-1], chain[:-1], chain[1:]
        ):
            if not parent or not child:
                continue
            segment = om.MVector(*world_positions[child]) - om.MVector(
                *world_positions[parent]
            )
            if segment.length() > 1.0e-8:
                desired_x[name] = segment.normal() * aim_sign
        reference_roll = solve_template_joint_roll_vectors(desired_x)
        thigh_joint, knee_joint, ankle_joint = chain[:3]
        bend_axis = "y"
        if knee_joint and cmds.attributeQuery(
            TEMPLATE_KNEE_BEND_AXIS_ATTR, node=knee_joint, exists=True
        ):
            bend_axis = str(cmds.getAttr(
                "{0}.{1}".format(knee_joint, TEMPLATE_KNEE_BEND_AXIS_ATTR)
            ) or "y").lower()
        hinge_direction = _studio_knee_hinge_direction(side, namespace)
        previous_y = None
        previous_z = None
        selected_joints = set(only_joints) if only_joints is not None else None
        for parent, child in (
            (thigh_joint, knee_joint),
            (knee_joint, ankle_joint),
        ):
            parent_name = _short_name(parent).split(":")[-1] if parent else ""
            if (
                not parent
                or not child
                or (selected_joints is not None and parent_name not in selected_joints)
            ):
                continue
            segment = om.MVector(*world_positions[child]) - om.MVector(
                *world_positions[parent]
            )
            segment.normalize()
            if bend_axis == "z":
                _orient_joint_with_world_z_hinge(
                    parent,
                    (
                        segment.x * aim_sign,
                        segment.y * aim_sign,
                        segment.z * aim_sign,
                    ),
                    (
                        hinge_direction.x,
                        hinge_direction.y,
                        hinge_direction.z,
                    ),
                )
                axes = _joint_world_axes(parent)
                if previous_y is not None and axes["y"] * previous_y < 0.0:
                    raise RuntimeError(
                        "Leg Y axis flipped between joints on the {} side.".format(side)
                    )
                if previous_z is not None and axes["z"] * previous_z < 0.0:
                    raise RuntimeError(
                        "Leg Z axis flipped between joints on the {} side.".format(side)
                    )
                previous_y = axes["y"]
                previous_z = axes["z"]
                continue
            elif bend_axis == "y":
                roll_reference = hinge_direction
            else:
                # A down-bone X axis cannot also be the hinge normal. Keep the
                # imported roll for malformed/custom templates rather than
                # introducing an arbitrary ninety-degree twist.
                roll_reference = _joint_world_axes(parent)["y"]
            _orient_joint_x_to_child(
                parent,
                child,
                world_up=(
                    roll_reference.x,
                    roll_reference.y,
                    roll_reference.z,
                ),
                aim_sign=aim_sign,
            )
            axes = _joint_world_axes(parent)
            if previous_y is not None and axes["y"] * previous_y < 0.0:
                raise RuntimeError(
                    "Leg Y axis flipped between joints on the {} side.".format(side)
                )
            if previous_z is not None and axes["z"] * previous_z < 0.0:
                raise RuntimeError(
                    "Leg Z axis flipped between joints on the {} side.".format(side)
                )
            previous_y = axes["y"]
            previous_z = axes["z"]
        for joint in chain[:3]:
            if joint in world_positions and cmds.objExists(joint):
                _set_joint_world_translation(joint, world_positions[joint])

        # Parent-to-child conversion preserves both fitted world bases and
        # keeps all orientation on animator-visible rotate channels.
        for joint in (thigh_joint, knee_joint, ankle_joint):
            if joint and cmds.objExists(joint):
                _move_joint_orientation_to_rotate(joint)
        if knee_joint and bend_axis in "yz":
            for axis in "xyz":
                if axis == bend_axis:
                    continue
                plug = "{0}.rotate{1}".format(knee_joint, axis.upper())
                if abs(float(cmds.getAttr(plug))) <= 1.0e-5:
                    cmds.setAttr(plug, 0.0)

        # Build the ankle plane from the approved ankle -> toe -> toeTip chain.
        # This preserves the authored foot roll while local X aims at the toe
        # and toeTip remains a pure local-X child of the toe.
        ankle_joint, toe_joint, tip_joint = chain[2], chain[3], chain[4]
        if ankle_joint and toe_joint and tip_joint and (selected_joints is None or _short_name(ankle_joint).split(":")[-1] in selected_joints):
            ankle_position = om.MVector(*world_positions[ankle_joint])
            toe_position = om.MVector(*world_positions[toe_joint])
            tip_position = om.MVector(*world_positions[tip_joint])
            foot_vector = toe_position - ankle_position
            toe_vector = tip_position - toe_position
            foot_length = foot_vector.length()
            toe_length = toe_vector.length()
            foot_x = (foot_vector * aim_sign).normal()
            toe_x = (toe_vector * aim_sign).normal()
            ankle_name = _short_name(ankle_joint).split(":")[-1]
            ankle_roll = reference_roll.get(ankle_name)
            if ankle_roll is None:
                ankle_roll = _joint_world_axes(ankle_joint)["y"]
            _orient_joint_x_to_child(
                ankle_joint,
                toe_joint,
                world_up=(ankle_roll.x, ankle_roll.y, ankle_roll.z),
                aim_sign=aim_sign,
            )
            _move_joint_orientation_to_rotate(ankle_joint)
            _set_joint_world_translation(ankle_joint, world_positions[ankle_joint])
            axes = _joint_world_axes(ankle_joint)
            hinge = min(("y", "z"), key=lambda axis: abs(axes[axis].y))
            signed_angle = math.degrees(math.atan2(
                axes[hinge] * (foot_x ^ toe_x),
                max(-1.0, min(1.0, foot_x * toe_x)),
            ))
            cmds.joint(toe_joint, edit=True, degreeOfFreedom="xyz")
            cmds.setAttr(
                toe_joint + ".translate", foot_length * aim_sign, 0.0, 0.0
            )
            cmds.setAttr(toe_joint + ".jointOrient", 0.0, 0.0, 0.0)
            rotation = (0.0, signed_angle, 0.0) if hinge == "y" else (0.0, 0.0, signed_angle)
            cmds.setAttr(toe_joint + ".rotate", *rotation)
            cmds.setAttr(
                tip_joint + ".translate", toe_length * aim_sign, 0.0, 0.0
            )
            cmds.setAttr(tip_joint + ".jointOrient", 0.0, 0.0, 0.0)
            cmds.setAttr(tip_joint + ".rotate", 0.0, 0.0, 0.0)
        for index, joint in enumerate(chain[1:], start=1):
            parent_name = _short_name(chain[index - 1]).split(":")[-1]
            if (
                not joint
                or not cmds.objExists(joint)
                or (selected_joints is not None and parent_name not in selected_joints)
            ):
                continue
            values = tuple(
                float(cmds.getAttr("{0}.translate{1}".format(joint, axis)))
                for axis in "XYZ"
            )
            tolerance = max(abs(values[0]), 1.0) * 1.0e-6
            if abs(values[1]) <= tolerance:
                cmds.setAttr(joint + ".translateY", 0.0)
            if abs(values[2]) <= tolerance:
                cmds.setAttr(joint + ".translateZ", 0.0)
            offsets[_short_name(joint)] = (
                float(cmds.getAttr(joint + ".translateX")),
                float(cmds.getAttr(joint + ".translateY")),
                float(cmds.getAttr(joint + ".translateZ")),
            )
        if toe_joint and cmds.objExists(toe_joint):
            cmds.joint(toe_joint, edit=True, degreeOfFreedom="xyz")
            for axis in "XY":
                cmds.setAttr("{0}.preferredAngle{1}".format(toe_joint, axis), 0.0)
        if tip_joint and cmds.objExists(tip_joint):
            for axis in "XYZ":
                cmds.setAttr("{0}.rotate{1}".format(tip_joint, axis), 0.0)

    return offsets

def orient_studio_twist_joints_like_parents(
    root: str,
    namespace: str = "",
) -> Dict[str, str]:
    """Match every studio twist joint's world basis exactly to its parent bone."""
    joints = [root] + (
        cmds.listRelatives(
            root, allDescendents=True, type="joint", fullPath=True
        ) or []
    )
    result = {}
    for joint in sorted(joints, key=lambda node: node.count("|")):
        short_name = _short_name(joint).split(":")[-1]
        lowered = short_name.lower()
        if "twist" not in lowered or "corrective" in lowered or "twistcor" in lowered:
            continue
        parent = (cmds.listRelatives(
            joint, parent=True, type="joint", fullPath=True
        ) or [None])[0]
        if not parent:
            continue
        position = cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        )
        matrix = cmds.xform(
            parent, query=True, worldSpace=True, matrix=True
        )
        matrix[12:15] = position
        child_matrices = {
            child: cmds.xform(
                child, query=True, worldSpace=True, matrix=True
            )
            for child in (
                cmds.listRelatives(
                    joint, children=True, type="joint", fullPath=True
                ) or []
            )
        }
        cmds.joint(joint, edit=True, degreeOfFreedom="xyz")
        cmds.setAttr(joint + ".jointOrient", 0.0, 0.0, 0.0)
        if cmds.objExists(joint + ".rotateAxis"):
            cmds.setAttr(joint + ".rotateAxis", 0.0, 0.0, 0.0)
        _set_joint_world_matrix(joint, matrix)
        cmds.setAttr(joint + ".rotate", 0.0, 0.0, 0.0)
        for child, child_matrix in child_matrices.items():
            if cmds.objExists(child):
                _set_joint_world_matrix(child, child_matrix)
        result[short_name] = _short_name(parent).split(":")[-1]
    return result


def enforce_studio_twist_translate_x(
    root: str,
) -> Dict[str, Tuple[float, float, float]]:
    """Put every deformation twist joint solely on its parent's local X axis.

    Twist pivots are fitted along their parent segment and inherit that
    segment's basis. Final elbow/leg orientation cleanup can nevertheless
    leave stale local Y/Z offsets. Zero those offsets while preserving any
    children in world space so this channel cleanup cannot disturb auxiliary
    branches below a twist joint.
    """
    joints = [root] + (
        cmds.listRelatives(
            root, allDescendents=True, type="joint", fullPath=True
        ) or []
    )
    result = {}
    for joint in sorted(joints, key=lambda node: node.count("|")):
        short_name = _short_name(joint).split(":")[-1]
        lowered = short_name.lower()
        if "twist" not in lowered or "corrective" in lowered or "twistcor" in lowered:
            continue

        with _preserve_child_world_matrices(joint):
            translate_x = float(cmds.getAttr(joint + ".translateX"))
            for axis in "XYZ":
                try:
                    cmds.setAttr(
                        "{0}.translate{1}".format(joint, axis),
                        lock=False,
                    )
                except (RuntimeError, ValueError):
                    pass
            cmds.setAttr(joint + ".translate", translate_x, 0.0, 0.0)
        result[short_name] = (translate_x, 0.0, 0.0)
    return result
