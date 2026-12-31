"""Create twist drivers and distribute twist rotation across the limb."""

import maya.cmds as cmds
import maya.api.OpenMaya as om
import math
from tech_connector.services.dcc.rigging_workspace_service import twist_driver_contract

from .rig_surfaces import (
    _bind_surface_to_joints,
)


def setup_show_twist_ctrls(side, limb, twist_joints=None, attr_nice_name="Show Twist Ctrls"):
    """
        Setup show twist ctrls.
    :param side: side
    :param limb: limb
    :param twist_joints: list of twist joints
    :param attr_nice_name: attr nice name
    :return: result
    """
    side = side.lower()
    limb = limb.lower()

    if limb == "leg":
        switch_ctrl = f"{side}_ankle_switch_ctrl"
        fallback_terms = ["knee", "thigh"]
    else:
        switch_ctrl = f"{side}_hand_switch_ctrl"
        fallback_terms = ["upperarm", "lowerarm"]

    if not cmds.objExists(switch_ctrl):
        cmds.error(f"Switch control does not exist: {switch_ctrl}")

    attr_name = "showTwistCtrls"
    full_attr = f"{switch_ctrl}.{attr_name}"

    if not cmds.attributeQuery(attr_name, node=switch_ctrl, exists=True):
        cmds.addAttr(switch_ctrl, ln=attr_name, nn=attr_nice_name, at="bool", dv=0, k=True)
    else:
        cmds.setAttr(full_attr, e=True, keyable=True)

    twist_pads = []

    if twist_joints:
        for jnt in twist_joints:
            base = jnt.split("|")[-1].split(":")[-1]
            for suffix in ["_ctrl_pad", "_main_ctrl_pad"]:
                pad = f"{base}{suffix}"
                if cmds.objExists(pad):
                    twist_pads.append(pad)

    if not twist_pads:
        for term in fallback_terms:
            twist_pads.extend(cmds.ls(f"{side}_{term}*_twist*_ctrl_pad") or [])
            twist_pads.extend(cmds.ls(f"{side}_{term}*_twist*_main_ctrl_pad") or [])

    twist_pads = list(dict.fromkeys(twist_pads))

    for pad in twist_pads:
        vis_attr = f"{pad}.visibility"
        incoming = cmds.listConnections(vis_attr, s=True, d=False, plugs=True) or []

        for src in incoming:
            if src != full_attr:
                try:
                    cmds.disconnectAttr(src, vis_attr)
                except Exception:
                    pass

        if not cmds.isConnected(full_attr, vis_attr):
            cmds.connectAttr(full_attr, vis_attr, force=True)

    return {
        "switch_ctrl": switch_ctrl,
        "attr": full_attr,
        "twist_pads": twist_pads
    }


def _configure_twist_control_orientation_distribution(
        joint_chain,
        follicle_joints,
        joint_to_ctrl,
        neutral_frame,
        full_twist_frame,
):
    """Blend twist controls from a neutral proximal frame to full distal roll."""
    count = min(len(joint_chain), len(follicle_joints))
    if count < 2 or not neutral_frame or not full_twist_frame:
        return []
    rest_world_matrices = {
        joint: cmds.xform(joint, query=True, worldSpace=True, matrix=True)
        for joint in joint_chain[:count]
        if cmds.objExists(joint)
    }

    def orientation_error_degrees(rest_matrix, current_matrix):
        # Compare only the 3x3 orientation bases, ignoring translation.
        matrix_dot = sum(
            rest_matrix[row * 4 + axis] * current_matrix[row * 4 + axis]
            for row in range(3)
            for axis in range(3)
        )
        cosine = max(-1.0, min(1.0, (matrix_dot - 1.0) * 0.5))
        return math.degrees(math.acos(cosine))

    configured = []
    for index, joint in enumerate(joint_chain[:count]):
        ctrl = joint_to_ctrl.get(joint)
        if not ctrl or not cmds.objExists(ctrl):
            continue
        ctrl_parent = cmds.listRelatives(ctrl, parent=True, fullPath=True) or []
        pad_parent = cmds.listRelatives(ctrl_parent[0], parent=True, fullPath=True) if ctrl_parent else []
        if not pad_parent:
            raise RuntimeError("Could not find twist control pad for {!r}.".format(ctrl))
        pad = pad_parent[0]
        follicle_joint = follicle_joints[index]

        for axis in ("translateX", "rotateX"):
            sources = cmds.listConnections(pad + "." + axis, source=True, destination=False, plugs=True) or []
            for source in sources:
                constraint = source.split(".", 1)[0]
                if cmds.objExists(constraint) and cmds.nodeType(constraint) == "parentConstraint":
                    cmds.delete(constraint)

        point_sources = cmds.listConnections(pad + ".translateX", source=True, destination=False, plugs=True) or []
        point_constraints = list(dict.fromkeys(
            source.split(".", 1)[0] for source in point_sources
            if cmds.objExists(source.split(".", 1)[0])
            and cmds.nodeType(source.split(".", 1)[0]) == "pointConstraint"
        ))
        if not any(
            follicle_joint in (cmds.pointConstraint(node, query=True, targetList=True) or [])
            for node in point_constraints
        ):
            cmds.pointConstraint(follicle_joint, pad, maintainOffset=True)

        orient_sources = cmds.listConnections(pad + ".rotateX", source=True, destination=False, plugs=True) or []
        orient_constraints = list(dict.fromkeys(
            source.split(".", 1)[0] for source in orient_sources
            if cmds.objExists(source.split(".", 1)[0])
            and cmds.nodeType(source.split(".", 1)[0]) == "orientConstraint"
        ))
        orientation = next((
            node for node in orient_constraints
            if set(cmds.orientConstraint(node, query=True, targetList=True) or [])
            == {neutral_frame, full_twist_frame}
        ), None)
        if not orientation:
            for node in orient_constraints:
                cmds.delete(node)
            orientation = cmds.orientConstraint(
                neutral_frame, full_twist_frame, pad, maintainOffset=True,
            )[0]
        # Use Maya's Shortest quaternion path. Longest (interpType=2) flips
        # mirrored thigh frames and changes the right-side bind pose by 180 deg.
        cmds.setAttr(orientation + ".interpType", 1)
        aliases = cmds.orientConstraint(orientation, query=True, weightAliasList=True) or []
        if len(aliases) != 2:
            raise RuntimeError("Could not set twist orientation weights on {!r}.".format(orientation))
        full_weight = index / float(count - 1)
        cmds.setAttr(orientation + "." + aliases[0], 1.0 - full_weight)
        cmds.setAttr(orientation + "." + aliases[1], full_weight)

        # Maya's weighted orientConstraint can choose the opposite quaternion
        # branch at mirrored endpoints when weights are changed after creation.
        # That flips skinned twist joints at bind time. Keep the authored joint
        # frame if that happens by correcting the local-X constraint offset.
        rest_matrix = rest_world_matrices.get(joint)
        if rest_matrix:
            cmds.refresh(force=True)
            current_matrix = cmds.xform(
                joint, query=True, worldSpace=True, matrix=True,
            )
            rest_error = orientation_error_degrees(
                rest_matrix, current_matrix,
            )
            if rest_error > 90.0:
                offset_x = cmds.getAttr(orientation + ".offsetX")
                cmds.setAttr(orientation + ".offsetX", offset_x + 180.0)
                cmds.refresh(force=True)
                corrected_matrix = cmds.xform(
                    joint, query=True, worldSpace=True, matrix=True,
                )
                corrected_error = orientation_error_degrees(
                    rest_matrix, corrected_matrix,
                )
                if corrected_error >= rest_error:
                    cmds.setAttr(orientation + ".offsetX", offset_x)
                    cmds.refresh(force=True)
        configured.append((pad, orientation, full_weight))
    return configured

def create_twist_driver(driver_bone="l_thigh_driver",
                        child_bone="l_knee_driver",
                        parent="hipswing_ctrl",
                        surface="l_thigh_surface",
                        constraint_settings=None):
    """
    Creates a twist driver setup for a limb segment.

    Args:
        driver_bone (str): Name of the driver bone.
        child_bone (str): Name of the child bone.
        parent (str): Parent control or group name.
        surface (str): Name of the lofted surface.

    Returns:
        str: Name of the created twist driver joint.
    :param driver_bone: driver bone
    :param child_bone: child bone
    :param parent: parent
    :param surface: surface
    :return: result
    """
    twist_bone = cmds.duplicate(driver_bone, name=driver_bone.replace("driver", "twist_driver"))[0]
    children = cmds.listRelatives(twist_bone, c=True, f=True) or []
    if children:
        cmds.delete(children)

    # duplicate() normally leaves the joint beside the source hierarchy. Honor
    # the requested rig parent explicitly (notably knee_twist_driver beneath
    # knee_driver) while preserving the duplicate's world-space pose.
    if parent and cmds.objExists(parent):
        desired_matches = cmds.ls(parent, long=True) or []
        twist_matches = cmds.ls(twist_bone, long=True) or []
        if len(desired_matches) != 1 or len(twist_matches) != 1:
            raise RuntimeError(
                "Could not uniquely resolve twist parenting: twist={!r}, parent={!r}".format(
                    twist_matches, desired_matches,
                )
            )
        desired_parent = desired_matches[0]
        twist_bone = twist_matches[0]
        current_parent = cmds.listRelatives(twist_bone, parent=True, fullPath=True) or []
        if not current_parent or current_parent[0] != desired_parent:
            twist_bone = cmds.parent(twist_bone, desired_parent, absolute=True)[0]

    cmds.pointConstraint(child_bone, twist_bone, mo=False)

    # The endpoint twist joint sits on the child and aims back toward the
    # segment root. Derive the signed aim axis from the actual mirrored child
    # offset instead of hard-coding side/name combinations.
    child_tx = cmds.getAttr(child_bone + ".translateX")
    x_val = -1.0 if child_tx >= 0.0 else 1.0

    # The endpoint must measure axial roll against a stable neighboring frame.
    # Using ``driver_bone`` as its own world-up object makes the endpoint inherit
    # the same roll it is meant to oppose, so the first upper-arm twist can turn
    # with the arm instead of countering/distributing that rotation.  Proximal
    # segments use their upstream parent; distal segments retain the authored
    # child reference used by the original rig design.
    driver_token = driver_bone.split("|")[-1].split(":")[-1].lower()
    is_proximal_twist = (
        "upperarm" in driver_token or "thigh" in driver_token
    )
    if "lowerarm" in driver_token or "knee" in driver_token:
        world_up_object = child_bone
    else:
        world_up_object = parent
    settings = twist_driver_contract(
        driver_bone,
        parent=world_up_object or "",
        overrides=constraint_settings,
    )
    world_up_object = settings["world_up_object"]
    if not world_up_object or not cmds.objExists(world_up_object):
        raise RuntimeError(
            "Twist driver {!r} has no valid stable world-up object: {!r}".format(
                driver_bone, world_up_object,
            )
        )

    aim_constraint = cmds.aimConstraint(
        driver_bone,
        twist_bone,
        weight=settings["weight"],
        aimVector=(x_val, 0, 0),
        upVector=tuple(settings["up_vector"]),
        worldUpType=settings["world_up_type"],
        worldUpObject=world_up_object,
        worldUpVector=tuple(settings["world_up_vector"]),
        # Preserve the duplicated endpoint joint's authored frame. With
        # mo=False Maya solves a new roll at build time; the endpoint can stay
        # in place while its skin rotation moves the ribbon CVs and follicles.
        mo=settings["maintain_offset"],
    )[0]

    if settings["aim_offset"] is not None:
        # The portable thigh profile deliberately clears Maya's computed
        # maintained offset. Other segments leave their authored offset intact.
        cmds.setAttr(aim_constraint + ".offset", *settings["aim_offset"])

    if is_proximal_twist:
        # The proximal ribbon spans this segment from its root driver to the
        # endpoint twist frame. Match the root segment's volume scale at both
        # ends. Following child_bone compounds the next segment's volume
        # compensation into this ribbon (and can over-squash its distal half).
        # A full build can reach a twist endpoint through more than one rig
        # module. Unlock free axes first, then reuse an existing scale drive
        # instead of trying to connect a second constraint to the same plugs.
        scale_inputs = {}
        for axis in "XYZ":
            scale_plug = "{0}.scale{1}".format(twist_bone, axis)
            if cmds.objExists(scale_plug):
                cmds.setAttr(scale_plug, lock=False, keyable=True)
                incoming = cmds.listConnections(
                    scale_plug,
                    source=True,
                    destination=False,
                    plugs=True,
                ) or []
                if incoming:
                    scale_inputs[axis] = incoming
        if scale_inputs:
            cmds.warning(
                "Skipping duplicate proximal twist scale constraint on {0}; "
                "existing scale connections are preserved: {1}".format(
                    twist_bone, scale_inputs
                )
            )
        else:
            cmds.scaleConstraint(
                driver_bone,
                twist_bone,
                maintainOffset=False,
                name=twist_bone.split("|")[-1] + "_scaleConstraint",
            )

    if surface and cmds.objExists(surface):
        skin, surface = _bind_surface_to_joints(
            surface,
            [twist_bone, driver_bone],
            tsb=True,
            bindMethod=0,
            skinMethod=0,
            normalizeWeights=1,
        )

        num_cvs = 4
        driver_position = om.MVector(*cmds.xform(driver_bone, q=True, ws=True, rp=True))
        twist_position = om.MVector(*cmds.xform(twist_bone, q=True, ws=True, rp=True))
        segment = twist_position - driver_position
        segment_length_squared = segment * segment

        for i in range(num_cvs):
            cvs = cmds.ls(f"{surface}.cv[0:3][{i}]", flatten=True)
            if not cvs:
                continue

            if is_proximal_twist:
                # The proximal ribbon CV rows are ordered from the segment
                # root (row 0) to the child/endpoint (row 3). Match that order:
                # the segment driver anchors the root and the endpoint twist
                # driver follows the child so the ribbon length follows the limb.
                weight_twist = i / float(num_cvs - 1)
            else:
                # Lower-arm and knee ribbons can have different parameter
                # directions, so retain their position-based weighting.
                row_position = om.MVector()
                for cv in cvs:
                    row_position += om.MVector(*cmds.pointPosition(cv, world=True))
                row_position /= float(len(cvs))
                if segment_length_squared > 1e-12:
                    weight_twist = ((row_position - driver_position) * segment) / segment_length_squared
                    weight_twist = max(0.0, min(1.0, weight_twist))
                else:
                    weight_twist = i / float(num_cvs - 1)
            weight_driver = 1.0 - weight_twist

            for cv in cvs:
                cmds.skinPercent(
                    skin,
                    cv,
                    transformValue=[
                        (twist_bone, weight_twist),
                        (driver_bone, weight_driver)
                    ]
                )

    return twist_bone
