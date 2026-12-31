"""Set preferred finger bends and connect IK rotation channels."""

import re
import maya.cmds as cmds
import maya.api.OpenMaya as om

from .rig_connections import (
    _connect_attr_once,
)


# Preferred curl angles captured from the studio rig_template.ma. These are
# absolute local values, not deltas; the first knuckle intentionally differs
# by finger while the distal knuckles share a light curl.
_TEMPLATE_FINGER_CURL_Y = {
    "l_index_02": -14.9711110193,
    "l_index_03": 8.50807661724,
    "l_index_04": 9.00039188612,
    "l_index_05": 9.00039188612,
    "l_middle_02": 9.00039188612,
    "l_middle_03": 9.00039188612,
    "l_middle_04": 9.00039188612,
    "l_middle_05": 9.00039188612,
    "l_ring_02": 12.4593173084,
    "l_ring_03": 11.2914178497,
    "l_ring_04": 9.00039188612,
    "l_ring_05": 9.00039188612,
    "l_pinky_02": 7.64487270066,
    "l_pinky_03": 9.00039188612,
    "l_pinky_04": 9.00039188612,
    "l_pinky_05": 9.00039188612,
    "l_thumb_02": 5.33312095707,
    "l_thumb_03": 18.4534052057,
    "l_thumb_04": 9.00039188612,
    "r_index_02": -13.3933181032,
    "r_index_03": 10.0862803551,
    "r_index_04": 10.578595624,
    "r_index_05": 10.578595624,
    "r_middle_02": 10.578595624,
    "r_middle_03": 10.578595624,
    "r_middle_04": 10.578595624,
    "r_middle_05": 10.578595624,
    "r_ring_02": 14.0364578918,
    "r_ring_03": 12.8696215876,
    "r_ring_04": 10.578595624,
    "r_ring_05": 10.578595624,
    "r_pinky_02": 9.22261837497,
    "r_pinky_03": 10.578595624,
    "r_pinky_04": 10.578595624,
    "r_pinky_05": 10.578595624,
    "r_thumb_02": 6.91129574414,
    "r_thumb_03": 20.0316089436,
    "r_thumb_04": 10.578595624,
}


def _back_of_hand_direction(side, hand_driver=None):
    """Return the hand's dorsal normal from its four knuckle rows.

    Thumb joint frames are intentionally opposed and mirrored, so a local
    thumb axis is not a reliable hand-dorsal direction.  Derive the plane from
    index-through-pinky knuckles instead and orient its normal toward the
    character's spine/up direction.  This produces the same anatomical side
    on both hands without relying on world axes.
    """
    knuckle_pairs = []
    for finger in ("index", "middle", "ring", "pinky"):
        knuckle = "{}_{}_{:02d}".format(side, finger, 2)
        child = "{}_{}_{:02d}".format(side, finger, 3)
        if cmds.objExists(knuckle) and cmds.objExists(child):
            knuckle_pairs.append((knuckle, child))

    up_direction = None
    for lower, upper in (
        ("pelvis", "spine5_Tip"),
        ("pelvis", "head1"),
        ("origin", "spine5_Tip"),
    ):
        if not cmds.objExists(lower) or not cmds.objExists(upper):
            continue
        candidate = (
            om.MVector(*cmds.xform(
                upper, query=True, worldSpace=True, translation=True
            ))
            - om.MVector(*cmds.xform(
                lower, query=True, worldSpace=True, translation=True
            ))
        )
        if candidate.length() > 1.0e-8:
            up_direction = candidate.normal()
            break
    if up_direction is None:
        up_direction = om.MVector(0.0, 1.0, 0.0)

    if len(knuckle_pairs) >= 3:
        across = (
            om.MVector(*cmds.xform(
                knuckle_pairs[-1][0], query=True,
                worldSpace=True, translation=True,
            ))
            - om.MVector(*cmds.xform(
                knuckle_pairs[0][0], query=True,
                worldSpace=True, translation=True,
            ))
        )
        forward = om.MVector()
        for knuckle, child in knuckle_pairs:
            segment = (
                om.MVector(*cmds.xform(
                    child, query=True, worldSpace=True, translation=True
                ))
                - om.MVector(*cmds.xform(
                    knuckle, query=True, worldSpace=True, translation=True
                ))
            )
            if segment.length() > 1.0e-8:
                forward += segment.normal()
        dorsal = forward ^ across
        if dorsal.length() > 1.0e-8:
            dorsal.normalize()
            if dorsal * up_direction < 0.0:
                dorsal *= -1.0
            return dorsal

    if hand_driver and cmds.objExists(hand_driver):
        matrix = cmds.xform(
            hand_driver, query=True, worldSpace=True, matrix=True
        )
        axes = (
            om.MVector(*matrix[0:3]).normal(),
            om.MVector(*matrix[4:7]).normal(),
            om.MVector(*matrix[8:11]).normal(),
        )
        dorsal = max(axes, key=lambda axis: abs(axis * up_direction))
        if dorsal * up_direction < 0.0:
            dorsal *= -1.0
        return dorsal

    return up_direction


def _seed_finger_ik_preferred_angles(
        ik_chain, curl_degrees=9.0, pole_world_position=None,
        target_joints=None, capture_from_pose=False,
        base_rotate_values=None, preferred_angle_values=None):
    """Choose a local curl axis from the finger plane and prefer curling away from PV.

    For each bend joint, test all three local axes against the world-space
    direction a positive rotation would move the next joint. The axis whose
    bend direction best aligns with the pole-vector plane is the curl axis;
    its sign is chosen to curl away from the pole. When called before an IK
    handle exists, the angle is briefly posed and captured as Maya's preferred
    angle, then the original rotate channels are restored.
    """
    chain = [
        joint for joint in (ik_chain or [])
        if joint and cmds.objExists(joint)
        and cmds.nodeType(joint) == "joint"
    ]
    for joint in chain:
        for axis in "XYZ":
            cmds.setAttr(joint + ".rotate" + axis, lock=False)
    bend_joints = [
        joint for joint in (target_joints or (chain[:-1] if len(chain) > 1 else chain))
        if joint in chain
    ]
    if not bend_joints:
        return {}

    pole_direction = None
    if pole_world_position is not None and len(chain) > 1:
        start = om.MVector(*cmds.xform(
            chain[0], query=True, worldSpace=True, translation=True
        ))
        end = om.MVector(*cmds.xform(
            chain[-1], query=True, worldSpace=True, translation=True
        ))
        chain_vector = end - start
        pole_vector = om.MVector(*pole_world_position) - start
        if chain_vector.length() > 1.0e-8:
            chain_axis = chain_vector.normal()
            pole_vector -= chain_axis * (pole_vector * chain_axis)
        if pole_vector.length() > 1.0e-8:
            pole_direction = pole_vector.normal()

    result = {}
    for joint in bend_joints:
        base_rotate = tuple(
            float(value) for value in cmds.getAttr(joint + ".rotate")[0]
        )
        if base_rotate_values and joint in base_rotate_values:
            base_rotate = tuple(
                float(value) for value in base_rotate_values[joint]
            )
        chain_index = chain.index(joint)
        next_joint = chain[chain_index + 1] if chain_index + 1 < len(chain) else None
        if not next_joint or not cmds.objExists(next_joint):
            continue
        segment = om.MVector(*cmds.xform(
            next_joint, query=True, worldSpace=True, translation=True
        )) - om.MVector(*cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        if segment.length() <= 1.0e-8:
            continue
        segment_direction = segment.normal()
        matrix = cmds.xform(joint, query=True, worldSpace=True, matrix=True)
        world_axes = (
            om.MVector(*matrix[0:3]).normal(),
            om.MVector(*matrix[4:7]).normal(),
            om.MVector(*matrix[8:11]).normal(),
        )

        candidates = []
        for axis_index, axis_world in enumerate(world_axes):
            # A curl axis must be perpendicular to the finger bone; this
            # rejects longitudinal twist and picks the local hinge axis from
            # the authored joint frame (Y for the current Coolaid fingers).
            if abs(axis_world * segment_direction) > 0.35:
                continue
            bend_direction = axis_world ^ segment_direction
            if bend_direction.length() <= 1.0e-8:
                continue
            bend_direction.normalize()
            alignment = (
                abs(float(bend_direction * pole_direction))
                if pole_direction is not None else 0.0
            )
            candidates.append((alignment, axis_index, bend_direction))
        if not candidates:
            continue
        _alignment, axis_index, positive_curl_direction = max(
            candidates, key=lambda item: (item[0], item[1] == 1)
        )
        signed_curl = abs(float(curl_degrees))
        if (
            pole_direction is not None
            and positive_curl_direction * pole_direction > 0.0
        ):
            signed_curl *= -1.0
        curl_axis = "XYZ"[axis_index]

        # The curl axis determines the preferred-angle direction, but an RP
        # solver needs full rotational freedom to move a target in 3D. A
        # single-axis DOF on each joint leaves the finger effector effectively
        # frozen when the IK control moves. Keep the authored curl preference
        # on its detected local axis and let the pole-vector plane guide the
        # solver's remaining rotations.
        current_dof = cmds.joint(joint, query=True, degreeOfFreedom=True)
        current_dof = "".join(current_dof) if isinstance(
            current_dof, (list, tuple)
        ) else str(current_dof or "")
        if current_dof.lower() != "xyz":
            original_rotate = {
                axis: float(cmds.getAttr(joint + ".rotate" + axis))
                for axis in "XYZ"
            }
            try:
                cmds.joint(
                    joint,
                    edit=True,
                    degreeOfFreedom="xyz",
                )
            finally:
                for axis, value in original_rotate.items():
                    plug = joint + ".rotate" + axis
                    # DOF editing may lock the non-curl channels. The rig
                    # policy keeps animator channels writable, so unlock all
                    # axes and restore the pre-edit values where unconnected.
                    cmds.setAttr(plug, lock=False)
                    if not cmds.connectionInfo(
                            plug, sourceFromDestination=True):
                        cmds.setAttr(plug, value)
        for axis in "XYZ":
            cmds.setAttr(joint + ".rotate" + axis, lock=False)

        if capture_from_pose:
            posed_rotate = list(base_rotate)
            posed_rotate[axis_index] += signed_curl
            try:
                cmds.setAttr(
                    joint + ".rotate",
                    posed_rotate[0], posed_rotate[1], posed_rotate[2],
                    type="double3",
                )
                cmds.joint(joint, edit=True, setPreferredAngles=True)
            finally:
                cmds.setAttr(
                    joint + ".rotate",
                    base_rotate[0], base_rotate[1], base_rotate[2],
                    type="double3",
                )

        if preferred_angle_values and joint in preferred_angle_values:
            preferred_values = tuple(
                float(value) for value in preferred_angle_values[joint]
            )
        else:
            # Maya stores preferred angles as absolute local rotate values.
            # When this joint maps to the studio template, copy that exact
            # per-knuckle curl value. The template has intentional variation
            # (including a negative index base curl); a generic signed curl
            # gives visibly wrong bends even when the chosen axis is correct.
            short_joint = joint.rsplit("|", 1)[-1]
            template_joint = re.sub(r"_ik$", "", short_joint)
            template_curl = _TEMPLATE_FINGER_CURL_Y.get(template_joint)
            if curl_axis == "Y" and template_curl is not None:
                preferred_values = (0.0, float(template_curl), 0.0)
            else:
                # Joint orientations are baked into rotate before this solve.
                # Adding the curl to that authored Euler value can cancel to
                # nearly zero on angled thumbs (for example 9.7 + -9.0),
                # leaving the RP solver without a usable hinge preference.
                # Store a clean single-axis preference in the detected local
                # hinge direction instead.
                preferred_values = tuple(
                    signed_curl
                    if axis == curl_axis else 0.0
                    for axis in "XYZ"
                )
        desired_preferred = dict(zip("XYZ", preferred_values))
        for axis, desired_value in desired_preferred.items():
            plug = joint + ".preferredAngle" + axis
            current_value = float(cmds.getAttr(plug))
            if abs(current_value - desired_value) > 1.0e-6:
                cmds.setAttr(plug, desired_value)
        result[joint] = tuple(
            float(cmds.getAttr(joint + ".preferredAngle" + axis))
            for axis in "XYZ"
        )
    return result


def _connect_ik_finger_channels_to_ctrl_pad(ik_joint, ctrl_pad):
    """Replace finger-pad constraints with direct IK translate/rotate channels."""
    if not cmds.objExists(ik_joint) or not cmds.objExists(ctrl_pad):
        return False

    # Older builds inserted an offset transform above the pad to compensate
    # for mismatched IK/FK parent spaces. The finger pad belongs directly
    # beneath the preceding finger control; matching the IK chain's parent
    # space makes the direct channel connection sufficient and keeps the
    # pivot at the parent joint.
    pad_parents = cmds.listRelatives(
        ctrl_pad, parent=True, fullPath=True
    ) or []
    if pad_parents and pad_parents[0].split("|")[-1].endswith(
            "_ikRestOffset"):
        offset_parent = cmds.listRelatives(
            pad_parents[0], parent=True, fullPath=True
        ) or []
        if offset_parent:
            cmds.parent(ctrl_pad, offset_parent[0], relative=True)
            cmds.delete(pad_parents[0])

    constraints = cmds.listConnections(
        ctrl_pad, source=True, destination=False, type="constraint"
    ) or []
    if constraints:
        cmds.delete(list(dict.fromkeys(constraints)))
    for compound in ("translate", "rotate"):
        for axis in "XYZ":
            cmds.setAttr("{}.{}{}".format(ctrl_pad, compound, axis), lock=False)
        _connect_attr_once(
            "{}.{}".format(ik_joint, compound),
            "{}.{}".format(ctrl_pad, compound),
            force=True,
        )
    return True
