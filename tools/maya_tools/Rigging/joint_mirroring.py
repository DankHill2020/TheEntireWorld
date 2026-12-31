"""Mirror joint hierarchies and update side labels."""

import maya.cmds as cmds


def mirror_face_joints(
        joints,
        search_replace=("l_", "r_"),
        mirror_axis="YZ",
        rotate_z_180=True
):
    """
    Mirrors face joints and optionally rotates them 180 degrees in Z (object space).

    :param joints: list of joint names to mirror
    :param search_replace: tuple (search, replace) for naming
    :param mirror_axis: 'YZ', 'XZ', or 'XY'
    :param rotate_z_180: bool, apply local Z 180 rotation after mirror
    :return: list of mirrored joints
    """

    if not joints:
        return []

    axis_map = {
        "YZ": (1, 0, 0),
        "XZ": (0, 1, 0),
        "XY": (0, 0, 1),
    }

    if mirror_axis not in axis_map:
        raise ValueError("mirror_axis must be 'YZ', 'XZ', or 'XY'")

    mirror_vector = axis_map[mirror_axis]

    mirrored_joints = []

    for jnt in joints:
        if not cmds.objExists(jnt):
            continue

        mirrored = cmds.mirrorJoint(
            jnt,
            mirrorBehavior=True,
            mirrorYZ=(mirror_axis == "YZ"),
            mirrorXZ=(mirror_axis == "XZ"),
            mirrorXY=(mirror_axis == "XY"),
            searchReplace=search_replace
        )

        mirrored_joints.extend(mirrored)

    if rotate_z_180:
        for jnt in mirrored_joints:
            # Apply object-space rotation
            cmds.rotate(
                0, 0, 180,
                jnt,
                objectSpace=True,
                relative=True
            )

    return mirrored_joints


def _swap_left_right_prefix(name):
    """
        Swaps the first character of the name if it is l, r, L, or R.
    :param name: joint or node name
    :return: str
    """
    if not name:
        return name

    first = name[0]
    if first == "l":
        return "r" + name[1:]
    elif first == "r":
        return "l" + name[1:]
    elif first == "L":
        return "R" + name[1:]
    elif first == "R":
        return "L" + name[1:]

    return name


def _get_side_enum_map(joint):
    """
        Gets a name-to-index mapping dictionary for the 'side' attribute enum.
    :param joint: joint name to query
    :return: dict
    """
    enum_data = cmds.attributeQuery("side", node=joint, listEnum=True)
    if not enum_data:
        return {}

    enum_names = enum_data[0].split(":")
    return {name: i for i, name in enumerate(enum_names)}


def _flip_joint_label_side(joint):
    """
        Flips the joint label side attribute value from Left to Right or vice versa.
    :param joint: joint name to flip
    :return: None
    """
    if not cmds.attributeQuery("side", node=joint, exists=True):
        return

    enum_map = _get_side_enum_map(joint)
    if not enum_map:
        return

    current_value = cmds.getAttr(joint + ".side")
    left_value = enum_map.get("Left")
    right_value = enum_map.get("Right")

    if left_value is None or right_value is None:
        return

    if current_value == left_value:
        cmds.setAttr(joint + ".side", right_value)
    elif current_value == right_value:
        cmds.setAttr(joint + ".side", left_value)


def _get_joint_hierarchy(root_joint):
    """
        Returns all child joints under root_joint in hierarchical order.
    :param root_joint: root joint name
    :return: list[str]
    """
    joints = cmds.listRelatives(root_joint, ad=True, type="joint", fullPath=True) or []
    joints.append(cmds.ls(root_joint, long=True)[0])
    joints.reverse()
    return joints


def mirror_joint_yz_behavior_with_label_flip(root_joint=None, rename_first_char=True):
    """
        Mirror a joint chain across YZ using behavior mirroring.
        Then flip joint label Side from Left<->Right on the mirrored chain.
        Optionally swaps first character of the mirrored names: l/r/L/R.
    :param root_joint: root joint name to mirror; sl=True if None
    :param rename_first_char: whether to swap first character l/r
    :return: list[str]
    """

    if not root_joint:
        sel = cmds.ls(sl=True, type="joint", long=True)
        if not sel:
            cmds.error("Select a root joint or pass one in.")
        root_joint = sel[0]
    else:
        found = cmds.ls(root_joint, long=True, type="joint")
        if not found:
            cmds.error("Joint does not exist: {0}".format(root_joint))
        root_joint = found[0]

    original_chain = _get_joint_hierarchy(root_joint)

    mirrored_roots = cmds.mirrorJoint(
        root_joint,
        mirrorYZ=True,
        mirrorBehavior=True
    )

    if not mirrored_roots:
        return []

    mirrored_root = cmds.ls(mirrored_roots[0], long=True)[0]
    mirrored_chain = _get_joint_hierarchy(mirrored_root)

    if rename_first_char:
        # Rename bottom-up so parent path changes do not invalidate child paths
        for orig_joint, mirrored_joint in zip(reversed(original_chain), reversed(mirrored_chain)):
            if not cmds.objExists(mirrored_joint):
                continue

            orig_name = orig_joint.split("|")[-1]
            new_name = _swap_left_right_prefix(orig_name)

            if new_name != mirrored_joint.split("|")[-1]:
                cmds.rename(mirrored_joint, new_name)

        # Rebuild hierarchy after renaming
        mirrored_chain = _get_joint_hierarchy(mirrored_root.split("|")[-1])

    for joint in mirrored_chain:
        _flip_joint_label_side(joint)

    return mirrored_chain
