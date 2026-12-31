"""Translate HIK body and face slots into rig inputs using joints in the current scene."""

from __future__ import annotations
import maya.cmds as cmds


def _find_mapped_joint(mapping, slot):
    """
        Return a mapped joint only when it exists in the Maya scene.
    :param mapping: mapping for mapping
    :param slot: slot
    :return: result
    """
    if not mapping:
        return None

    data = mapping.get(slot, {})
    if isinstance(data, dict):
        joint = data.get("joint")
    elif isinstance(data, str):
        joint = data
    else:
        joint = None

    return joint if joint and cmds.objExists(joint) else None


def _find_mapped_joints(mapping, slot):
    """
        Return only existing joints from a mapped multi-joint slot.
    :param mapping: mapping for mapping
    :param slot: slot
    :return: result
    """
    if not mapping:
        return []

    data = mapping.get(slot, {})
    if isinstance(data, dict):
        joints = data.get("joints", []) or []
    elif isinstance(data, (list, tuple)):
        joints = data
    else:
        joints = []

    return [joint for joint in joints if joint and cmds.objExists(joint)]


def _remove_missing_face_joints(face_joint_map):
    """
    Copy a face mapping while removing joints that do not exist.

    Missing single-joint slots become None. Missing joints are removed from
    multi-joint slots so modules never receive invalid scene nodes.
    :param face_joint_map: mapping for face joint map
    :return: result
    """
    filtered = {}

    for slot, data in (face_joint_map or {}).items():
        if isinstance(data, dict):
            clean = dict(data)

            if "joint" in clean:
                joint = clean.get("joint")
                clean["joint"] = joint if joint and cmds.objExists(joint) else None

            if "joints" in clean:
                clean["joints"] = [
                    joint for joint in (clean.get("joints") or [])
                    if joint and cmds.objExists(joint)
                ]

            filtered[slot] = clean
        elif isinstance(data, (list, tuple)):
            filtered[slot] = [
                joint for joint in data
                if joint and cmds.objExists(joint)
            ]
        elif isinstance(data, str):
            filtered[slot] = data if cmds.objExists(data) else None
        else:
            filtered[slot] = data

    return filtered


def hik_map_to_rig_args(body_joint_map, face_joint_map):
    """
    Translate body and face mappings into rig arguments.

    Only joints that exist in the scene are included. Face slots are read from
    face_joint_map rather than body_joint_map.
    :param body_joint_map: mapping for body joint map
    :param face_joint_map: mapping for face joint map
    :return: result
    """
    face_joint_map = _remove_missing_face_joints(face_joint_map)

    def body_j(slot):
        """
            Body j.
        :param slot: slot
        :return: result
        """
        return _find_mapped_joint(body_joint_map, slot)

    def face_j(slot):
        """
            Face j.
        :param slot: slot
        :return: result
        """
        return _find_mapped_joint(face_joint_map, slot)

    def toe_tip(toe_joint):
        """
            Toe tip.
        :param toe_joint: toe joint
        :return: result
        """
        if not toe_joint or not cmds.objExists(toe_joint):
            return None
        children = cmds.listRelatives(toe_joint, c=True, type="joint") or []
        return children[0] if children else None

    left_toe = body_j("LeftToeBase")
    right_toe = body_j("RightToeBase")

    arm_joints = [
        body_j("LeftArm"), body_j("RightArm"),
        body_j("LeftShoulder"), body_j("RightShoulder"),
        body_j("LeftForeArm"), body_j("RightForeArm"),
        body_j("LeftHand"), body_j("RightHand")
    ]

    leg_joints = {
        "l": [
            body_j("LeftUpLeg"),
            body_j("LeftLeg"),
            body_j("LeftFoot"),
            left_toe,
            toe_tip(left_toe),
        ],
        "r": [
            body_j("RightUpLeg"),
            body_j("RightLeg"),
            body_j("RightFoot"),
            right_toe,
            toe_tip(right_toe),
        ]
    }

    spine_joints = [
        joint for joint in (
            body_j("Spine"),
            body_j("Spine1"),
            body_j("Spine2"),
            body_j("Spine3"),
        )
        if joint
    ]

    root_joints = [
        joint for joint in (body_j("Reference"), body_j("Hips"))
        if joint
    ]

    body_dict = {
        "arm_joints": [joint for joint in arm_joints if joint],
        "leg_joints": leg_joints,
        "spine_joints": spine_joints,
        "root_joints": root_joints,
    }

    face_dict = {
        "brows": {
            "left": face_j("LeftBrow"),
            "right": face_j("RightBrow"),
        },
        "eyelids": {
            "left": {
                "outer": face_j("LeftEyeLidOuter"),
                "upper": face_j("LeftEyeLidUpper"),
                "inner": face_j("LeftEyeLidInner"),
                "lower": face_j("LeftEyeLidLower"),
            },
            "right": {
                "outer": face_j("RightEyeLidOuter"),
                "upper": face_j("RightEyeLidUpper"),
                "inner": face_j("RightEyeLidInner"),
                "lower": face_j("RightEyeLidLower"),
            },
        },
        "lips": {
            "chain": _find_mapped_joints(face_joint_map, "LipChain"),
            "upper_center": face_j("UpperLipCenter"),
            "lower_center": face_j("LowerLipCenter"),
            "left_corner": face_j("LeftLipCorner"),
            "right_corner": face_j("RightLipCorner"),
        },
        "jaw": face_j("Jaw"),
        "tongue": {
            "chain": _find_mapped_joints(face_joint_map, "TongueChain"),
        },
        "teeth": {
            "upper": face_j("UpperTeeth"),
            "lower": face_j("LowerTeeth"),
        },
        "other_face_joints": _find_mapped_joints(
            face_joint_map,
            "OtherFaceJoints"
        ),
    }

    return [body_dict, face_dict]
