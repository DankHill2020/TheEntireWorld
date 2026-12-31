"""Create composite spaces, target menus and arm and leg space switches."""

import maya.cmds as cmds

from maya_tools.Rigging.control_shapes import get_side_prefix


# Resolve core callbacks inside the builders because Maya binds them after core import.


def create_composite_space(name, parents, match_to, parent_node=None):
    """
        Creates a transform constrained to multiple parents, matched to the driven group.
    :param name: name of the composite space node to create
    :param parents: list of parent control nodes
    :param match_to: node to match position/orientation to
    :param parent_node: optional node to parent the created space transform under before constraining
    :return: str or None
    """
    if not match_to or not cmds.objExists(match_to):
        return None
    valid_parents = [p for p in parents if p and cmds.objExists(p)]
    if not valid_parents:
        return None

    short_name = name.split("|")[-1]

    # Delete existing node if any to avoid name collisions (e.g. grp1, grp2)
    if cmds.objExists(short_name):
        try:
            existing_nodes = cmds.ls(short_name, long=True) or []
            for n in existing_nodes:
                if cmds.objExists(n):
                    cmds.delete(n)
        except Exception:
            pass

    grp = cmds.createNode("transform", name=short_name)

    cmds.delete(cmds.parentConstraint(match_to, grp))

    if parent_node and cmds.objExists(parent_node):
        grp = cmds.parent(grp, parent_node)[0]

    # Get absolute long path of the group to avoid any name resolution ambiguity in Maya
    grp_long = cmds.ls(grp, long=True)[0]

    cmds.parentConstraint(valid_parents, grp_long, mo=True)

    return grp_long


def create_space_switch(
        driven,
        targets,
        attr_name="space",
        dup_suffix="_spaceTarget",
        constraint_type="parent",
        enum_names=None
):
    """
        Builds a space switch where each target gets a matched child transform,
        and those children are the actual constraint drivers.
        Constraint is applied to the driven control's parent group.
    :param driven: control name that drives space switching (e.g. "r_lowerarm_low_pv_ctrl")
    :param targets: list of target control names (e.g. ["r_clavicle1_ctrl", "pelvis_ctrl", "origin_ctrl"])
    :param attr_name: name of the enum attribute created on the driven control
    :param dup_suffix: suffix appended to duplicated space target transforms
    :param constraint_type: type of constraint to use ("parent" or "orient")
    :param enum_names: optional list of custom enum display names for options
    :return: dict
    """

    from maya_tools.Rigging.create_rig_core import _delete_space_switch_for_ctrl

    if constraint_type not in ("parent", "orient"):
        cmds.error("constraint_type must be 'parent' or 'orient'")

    if not cmds.objExists(driven):
        cmds.error(f"Driven object does not exist: {driven}")

    driven_parent = cmds.listRelatives(driven, p=True)
    if not driven_parent:
        cmds.error(f"Driven object '{driven}' has no parent group to constrain.")

    driven_grp = driven_parent[0]

    # Creating the driven keys below temporarily visits every enum value. Keep
    # the animator's existing choice (or the first/default space on a new
    # control) so building a switch cannot leave the limb in the final space
    # and move its PV/IK controls as a side effect.
    initial_space_index = 0
    if cmds.attributeQuery(attr_name, node=driven, exists=True):
        try:
            initial_space_index = int(cmds.getAttr(f"{driven}.{attr_name}"))
        except (RuntimeError, TypeError, ValueError):
            initial_space_index = 0

    valid_targets = []
    valid_enum_names = []

    for i, t in enumerate(targets):
        if not t or not cmds.objExists(t):
            continue

        if t in valid_targets:
            continue

        valid_targets.append(t)

        if enum_names and i < len(enum_names):
            valid_enum_names.append(enum_names[i])

    # Clean up any existing space switch setup on this control first (breaks connections so attribute can be deleted safely)
    _delete_space_switch_for_ctrl(driven, attr_name)

    # Create enum attribute (recreate if exists to match current targets)
    if cmds.attributeQuery(attr_name, node=driven, exists=True):
        try:
            cmds.deleteAttr(f"{driven}.{attr_name}")
        except Exception:
            pass
    if enum_names and len(enum_names) == len(valid_targets):
        enum_string = ":".join(enum_names)
    else:
        enum_string = ":".join(build_enum_names_for_space_targets(valid_targets, side=get_side_prefix(driven)))
    cmds.addAttr(driven, ln=attr_name, at="enum", enumName=enum_string, k=True)

    driver_children = []

    # Pick constraint commands dynamically
    constraint_cmd = cmds.parentConstraint if constraint_type == "parent" else cmds.orientConstraint

    driven_short = driven.split("|")[-1]
    for t in valid_targets:
        t_short = t.split("|")[-1]
        dup_name = f"{driven_short}_{t_short}{dup_suffix}"
        # Delete existing space target transform to avoid naming collisions
        if cmds.objExists(dup_name):
            try:
                cmds.delete(dup_name)
            except Exception:
                pass

        dup = cmds.createNode(
            "transform",
            name=dup_name
        )
        dup = cmds.parent(dup, t)[0]

        # Match driven group
        cmds.delete(constraint_cmd(driven_grp, dup))

        driver_children.append(dup)

    # Create final constraint
    constraint = constraint_cmd(driver_children, driven_grp, mo=True)[0]

    # Query weights
    weights = (
        cmds.parentConstraint(constraint, q=True, wal=True)
        if constraint_type == "parent"
        else cmds.orientConstraint(constraint, q=True, wal=True)
    )

    driver_attr = f"{driven}.{attr_name}"

    # Driven keys
    for i, w in enumerate(weights):
        cmds.setDrivenKeyframe(
            f"{constraint}.{w}",
            cd=driver_attr,
            dv=i,
            v=1
        )

        cmds.setDrivenKeyframe(
            f"{constraint}.{w}",
            cd=driver_attr,
            dv=i - 1,
            v=0
        )
        cmds.setDrivenKeyframe(
            f"{constraint}.{w}",
            cd=driver_attr,
            dv=i + 1,
            v=0
        )
        cmds.setAttr(driver_attr, i)

    if weights:
        cmds.setAttr(
            driver_attr,
            max(0, min(initial_space_index, len(weights) - 1)),
        )

    return {
        "drivers": driver_children,
        "constraint": constraint,
        "driven_grp": driven_grp,
        "attribute": driver_attr,
        "type": constraint_type
    }


def build_enum_names_for_space_targets(targets, side=None):
    """
    Build enum display names in the SAME ORDER as the incoming targets.
    Do not reorder here. Target order must drive enum order.
    :param targets: list of targets
    :param side: side
    :return: result
    """

    def short_name(node):
        """
            Short name.
        :param node: node
        :return: result
        """
        return node.split("|")[-1].split(":")[-1]

    def label_for_target(target):
        """
            Label for target.
        :param target: target
        :return: result
        """
        short = short_name(target).lower()

        if short in ("origin_ctrl", "origin"):
            return "World"

        if short in ("pelvis_ctrl", "pelvis"):
            return "Pelvis"

        if short in ("neck2_ctrl", "neck_ctrl"):
            return "Neck"

        if short in ("spine5_tip_ctrl", "spine5_tip"):
            return "Spine5"

        if side:
            if short == f"{side}_clavicle_ctrl":
                return "Clav"

            if short == f"{side}_hand_ik_ctrl":
                return "Hand"

            if short == f"{side}_arm_pv_handclav_space".lower():
                return "Hand and Clav"

            if short == f"{side}_ankle_ik_ctrl":
                return "Foot"

            if short == f"{side}_leg_pv_foothip_space".lower():
                return "Foot And Hip"

        if short.endswith("_clavicle_ctrl"):
            return "Clav"

        if short.endswith("_hand_ik_ctrl"):
            return "Hand"

        if "_arm_pv_handclav_space" in short:
            return "Hand and Clav"

        if short.endswith("_ankle_ik_ctrl"):
            return "Foot"

        if "_leg_pv_foothip_space" in short:
            return "Foot And Hip"

        pretty = short_name(target)
        if pretty.endswith("_ctrl"):
            pretty = pretty[:-5]
        return pretty.replace("_", " ").strip()

    return [label_for_target(t) for t in targets]


def create_leg_space_switches(side, body_joint_map=None):
    """
        Builds space switches (including composite spaces) for the Leg module.
    :param side: left or right side (l/r)
    :param body_joint_map: optional body joint mapping dictionary
    :return: None
    """
    from maya_tools.Rigging.create_rig_core import load_module_metadata

    pv_ctrl = side + "_knee_pv_ctrl"
    pv_grp = pv_ctrl + "_pad"
    hip_ctrl = "pelvis_ctrl"
    origin_ctrl = "origin_ctrl"

    # Resolve hip_ctrl dynamically
    hip_jnt = None
    if body_joint_map:
        hip_jnt = (body_joint_map.get("Hips") or {}).get("joint")
    if hip_jnt:
        base_name = hip_jnt.replace('_jnt', '').split(':')[-1]
        candidates_hip = [
            f"{hip_jnt.replace('_jnt', '')}_ctrl",
            f"{base_name}_ctrl",
            "pelvis_ctrl"
        ]
        for c in candidates_hip:
            if cmds.objExists(c):
                hip_ctrl = c
                break

    # Resolve origin_ctrl dynamically
    root_jnt = None
    if body_joint_map:
        root_jnt = (body_joint_map.get("Root") or {}).get("joint")
    if root_jnt:
        base_name = root_jnt.replace('_jnt', '').split(':')[-1]
        candidates_root = [
            f"{root_jnt.replace('_jnt', '')}_ctrl",
            f"{base_name}_ctrl",
            "origin_ctrl"
        ]
        for c in candidates_root:
            if cmds.objExists(c):
                origin_ctrl = c
                break

    module_label = "Left Leg" if side == "l" else "Right Leg"
    meta = load_module_metadata(module_label)
    custom_sw = meta.get("custom_space_switches", {}) if meta else {}

    foot_ctrl = side + "_ankle_ik_ctrl"
    foot_jnt = None
    if body_joint_map:
        foot_jnt = (body_joint_map.get("LeftFoot" if side == "l" else "RightFoot") or {}).get("joint")
    elif meta and "joints" in meta and len(meta["joints"]) >= 3:
        foot_jnt = meta["joints"][2]

    if foot_jnt:
        base_name = foot_jnt.replace('_jnt', '').split(':')[-1]
        candidates = [
            f"{foot_jnt.replace('_jnt', '')}_ik_ctrl",
            f"{base_name}_ik_ctrl",
            side + "_ankle_ik_ctrl"
        ]
        for c in candidates:
            if cmds.objExists(c):
                foot_ctrl = c
                break

    # Knee PV space switch & composite space
    if cmds.objExists(pv_ctrl) and cmds.objExists(pv_grp) and cmds.objExists(foot_ctrl):
        dnt = "Do_Not_Touch"
        if not cmds.objExists(dnt):
            dnt = cmds.group(em=True, name=dnt)
            cmds.setAttr(dnt + ".visibility", 0)

        foot_hip_space = create_composite_space(
            name=side + "_leg_pv_footHip_space",
            parents=[foot_ctrl, hip_ctrl],
            match_to=pv_grp,
            parent_node=dnt
        )

        pv_targets = custom_sw.get(pv_ctrl)
        if pv_targets is None:
            pv_targets = [hip_ctrl, origin_ctrl, foot_ctrl, foot_hip_space]
        else:
            pv_targets = [foot_hip_space if "footHip" in t or t == "COMPOSITE" else t for t in pv_targets]

        pv_targets = [t for t in pv_targets if cmds.objExists(t)]
        if pv_targets:
            enum_names = build_enum_names_for_space_targets(pv_targets, side=side)
            create_space_switch(
                driven=pv_ctrl,
                targets=pv_targets,
                attr_name="space",
                enum_names=enum_names
            )

    # FK Thigh space switch
    fk_thigh = side + '_thigh_fk_ctrl'
    if cmds.objExists(fk_thigh):
        fk_targets = custom_sw.get(fk_thigh)
        if fk_targets is None:
            fk_targets = ['pelvis_ctrl', 'origin_ctrl']
        fk_targets = [t for t in fk_targets if cmds.objExists(t)]
        if fk_targets:
            enum_names = build_enum_names_for_space_targets(fk_targets, side=side)
            create_space_switch(
                fk_thigh,
                fk_targets,
                attr_name="space",
                dup_suffix="_spaceTarget",
                constraint_type="orient",
                enum_names=enum_names
            )

    # Ankle IK space switches
    for each in [side + '_ankle_ik_ctrl', side + '_ankle_ikHandle_ctrl']:
        if cmds.objExists(each):
            ik_targets = custom_sw.get(side + '_ankle_ik_ctrl') or custom_sw.get(each)
            if ik_targets is None:
                ik_targets = ['pelvis_ctrl', 'origin_ctrl']
            ik_targets = [t for t in ik_targets if cmds.objExists(t)]
            if ik_targets:
                enum_names = build_enum_names_for_space_targets(ik_targets, side=side)
                create_space_switch(
                    each,
                    ik_targets,
                    attr_name="space",
                    dup_suffix="_spaceTarget",
                    constraint_type="parent",
                    enum_names=enum_names
                )
                # Hand/foot IK controls are world-space animation targets.
                # Keeping World last in the enum preserves the established UI
                # order, but a newly built switch must select it explicitly;
                # create_space_switch otherwise leaves new controls at index 0
                # (Pelvis for feet), so translating the pelvis drags the IKs.
                if "World" in enum_names:
                    cmds.setAttr(f"{each}.space", enum_names.index("World"))


def create_arm_space_switches(side, body_joint_map=None):
    """
        Builds space switches (including composite spaces) for the Arm module.
    :param side: left or right side (l/r)
    :param body_joint_map: optional body joint mapping dictionary
    :return: None
    """
    from maya_tools.Rigging.create_rig_core import load_module_metadata

    arm_pv_ctrl = side + "_lowerarm_pv_ctrl"
    arm_pv_grp = arm_pv_ctrl + "_pad"
    clav_ctrl = side + "_clavicle_ctrl"

    # Resolve clav_ctrl dynamically
    clav_jnt = None
    if body_joint_map:
        clav_jnt = (body_joint_map.get("LeftShoulder" if side == "l" else "RightShoulder") or {}).get("joint")
    if clav_jnt:
        base_name = clav_jnt.replace('_jnt', '').split(':')[-1]
        candidates_clav = [
            f"{clav_jnt.replace('_jnt', '')}_ctrl",
            f"{base_name}_ctrl",
            f"{side}_clavicle_ctrl"
        ]
        for c in candidates_clav:
            if cmds.objExists(c):
                clav_ctrl = c
                break

    module_label = "Left Arm" if side == "l" else "Right Arm"
    meta = load_module_metadata(module_label)
    custom_sw = meta.get("custom_space_switches", {}) if meta else {}

    hand_ctrl = side + "_hand_ik_ctrl"
    hand_jnt = None
    if body_joint_map:
        hand_jnt = (body_joint_map.get("LeftHand" if side == "l" else "RightHand") or {}).get("joint")
    elif meta and "joints" in meta and len(meta["joints"]) >= 3:
        hand_jnt = meta["joints"][2]

    if hand_jnt:
        base_name = hand_jnt.replace('_jnt', '').split(':')[-1]
        candidates = [
            f"{hand_jnt.replace('_jnt', '')}_ik_ctrl",
            f"{base_name}_ik_ctrl",
            f"{side}_arm_ik_ctrl",
            side + "_hand_ik_ctrl"
        ]
        for c in candidates:
            if cmds.objExists(c):
                hand_ctrl = c
                break

    # Lowerarm PV space switch & composite space
    if cmds.objExists(arm_pv_ctrl) and cmds.objExists(arm_pv_grp) and cmds.objExists(clav_ctrl) and cmds.objExists(
            hand_ctrl):
        dnt = "Do_Not_Touch"
        if not cmds.objExists(dnt):
            dnt = cmds.group(em=True, name=dnt)
            cmds.setAttr(dnt + ".visibility", 0)

        hand_clav_space = create_composite_space(
            name=side + "_arm_pv_handClav_space",
            parents=[hand_ctrl, clav_ctrl],
            match_to=arm_pv_grp,
            parent_node=dnt
        )

        pv_targets = custom_sw.get(arm_pv_ctrl)
        if pv_targets is None:
            pv_targets = [clav_ctrl, hand_clav_space, "pelvis_ctrl", "origin_ctrl"]
        else:
            pv_targets = [hand_clav_space if "handClav" in t or t == "COMPOSITE" else t for t in pv_targets]
        pv_targets = [t for t in pv_targets if cmds.objExists(t)]

        if pv_targets:
            enum_names = build_enum_names_for_space_targets(pv_targets, side=side)
            create_space_switch(
                driven=arm_pv_ctrl,
                targets=pv_targets,
                attr_name="space",
                enum_names=enum_names
            )
            # A pole vector left in World space gains a vertical bias as soon
            # as the hand target changes height. Default arms to the existing
            # hand/clavicle composite so the PV follows the limb midpoint and
            # preserves a clean front/back elbow plane.
            if hand_clav_space in pv_targets:
                cmds.setAttr(f"{arm_pv_ctrl}.space", pv_targets.index(hand_clav_space))

    # FK Upperarm space switch
    fk_upper = side + '_upperarm_fk_ctrl'
    if cmds.objExists(fk_upper) and cmds.objExists(side + '_clavicle_ctrl'):
        fk_targets = custom_sw.get(fk_upper)
        if fk_targets is None:
            fk_targets = [side + '_clavicle_ctrl', 'pelvis_ctrl', 'origin_ctrl']
        fk_targets = [t for t in fk_targets if cmds.objExists(t)]
        if fk_targets:
            enum_names = build_enum_names_for_space_targets(fk_targets, side=side)
            create_space_switch(
                fk_upper,
                fk_targets,
                attr_name="space",
                dup_suffix="_spaceTarget",
                constraint_type="orient",
                enum_names=enum_names
            )

    # Hand IK space switches
    for each in [side + '_hand_ik_ctrl', side + '_hand_ikHandle_ctrl']:
        if cmds.objExists(each) and cmds.objExists(side + '_clavicle_ctrl'):
            ik_targets = custom_sw.get(side + '_hand_ik_ctrl') or custom_sw.get(each)
            if ik_targets is None:
                ik_targets = [side + '_clavicle_ctrl', 'spine5_Tip_ctrl', 'pelvis_ctrl', 'origin_ctrl']
            ik_targets = [t for t in ik_targets if cmds.objExists(t)]
            if ik_targets:
                enum_names = build_enum_names_for_space_targets(ik_targets, side=side)
                create_space_switch(
                    each,
                    ik_targets,
                    attr_name="space",
                    dup_suffix="_spaceTarget",
                    constraint_type="parent",
                    enum_names=enum_names
                )
                # The hand target should remain planted while the body moves.
                # Preserve the familiar enum ordering and explicitly choose
                # World as the construction default instead of index 0 (Clav).
                if "World" in enum_names:
                    cmds.setAttr(f"{each}.space", enum_names.index("World"))
    # Ensure the hand IK joint is orient-constrained to the hand IK control
    hand_ik_jnt = f"{side}_hand_ik"
    if meta and "joints" in meta and len(meta["joints"]) >= 3:
        hand_jnt = meta["joints"][2]
        if hand_jnt:
            base_name = hand_jnt.replace('_jnt', '').split(':')[-1]
            candidates_ik = [
                f"{hand_jnt.replace('_jnt', '')}_ik",
                f"{base_name}_ik",
                f"{side}_hand_ik"
            ]
            for c in candidates_ik:
                if cmds.objExists(c):
                    hand_ik_jnt = c
                    break

    if cmds.objExists(hand_ctrl) and cmds.objExists(hand_ik_jnt):
        has_con = False
        con_nodes = cmds.listConnections(hand_ik_jnt, type="orientConstraint") or []
        for con in con_nodes:
            targets = cmds.orientConstraint(con, q=True, targetList=True) or []
            if hand_ctrl in targets:
                has_con = True
                break
        if not has_con:
            oc = cmds.orientConstraint(hand_ctrl, hand_ik_jnt, mo=True)[0]
            cmds.setAttr(f"{oc}.interpType", 2)


def create_rig_space_switches(side):
    """
        Builds the base space switches for both Leg and Arm modules on this side.
    :param side: left or right side (l/r)
    :return: None
    """
    create_leg_space_switches(side)
    create_arm_space_switches(side)
