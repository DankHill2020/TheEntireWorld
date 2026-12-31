"""Normalize the reverse-foot hierarchy and wire pivot controls, driven keys and IK."""

import maya.cmds as cmds

from maya_tools.Rigging.rig_connections import _clear_sdk_anim_curves, _connect_attr_once, set_sdk


# Resolve core callbacks inside the builders because Maya binds them after core import.


def normalize_rfl_joint_suffixes(side=None, namespace=None):
    """Normalize existing reverse-foot joint suffixes to uppercase ``_RFL``.

    This is a rename-only migration: authored pivots, hierarchy, orientation,
    and node identity are retained. Ambiguous or occupied destinations are
    refused rather than guessed.
    """
    requested_side = str(side or "").lower()
    requested_namespace = None if namespace is None else str(namespace).rstrip(":")
    candidates = []
    for joint in cmds.ls(type="joint", long=True) or []:
        short_name = joint.rsplit("|", 1)[-1]
        leaf_name = short_name.rsplit(":", 1)[-1]
        joint_namespace = short_name.rsplit(":", 1)[0] if ":" in short_name else ""
        if requested_namespace is not None and joint_namespace != requested_namespace:
            continue
        if requested_side and not leaf_name.lower().startswith(requested_side + "_"):
            continue
        if not leaf_name.lower().endswith("_rfl"):
            continue

        stem = leaf_name[:-4]
        stem_parts = stem.split("_", 1)
        canonical_roles = {
            "heel": "heel",
            "outerbank": "outerBank",
            "innerbank": "innerBank",
            "toetip": "toeTip",
            "toe": "toe",
            "ball": "ball",
            "ankle": "ankle",
        }
        if len(stem_parts) == 2 and stem_parts[0].lower() in ("l", "r"):
            role_key = stem_parts[1].replace("_", "").lower()
            canonical_role = canonical_roles.get(role_key)
            desired_leaf = (
                stem_parts[0].lower() + "_" + canonical_role + "_RFL"
                if canonical_role else stem + "_RFL"
            )
        else:
            desired_leaf = stem + "_RFL"
        if leaf_name == desired_leaf:
            continue

        current_uuid = (cmds.ls(joint, uuid=True) or [""])[0]
        if current_uuid:
            candidates.append({
                "uuid": current_uuid,
                "original_name": short_name,
                "desired_name": (
                    joint_namespace + ":" + desired_leaf
                    if joint_namespace else desired_leaf
                ),
            })

    renamed = {}
    for record in candidates:
        # Renaming a parent changes every descendant's long DAG path. Resolve
        # each candidate again by UUID instead of reusing the initial path.
        current = cmds.ls(record["uuid"], long=True) or []
        if not current:
            cmds.warning(
                "Skipped RFL capitalization for '{}': joint no longer exists.".format(
                    record["original_name"]
                )
            )
            continue
        joint = current[0]
        desired_name = record["desired_name"]
        occupied = []
        for match in cmds.ls(desired_name, long=True, type="joint") or []:
            match_uuid = (cmds.ls(match, uuid=True) or [""])[0]
            if match_uuid != record["uuid"]:
                occupied.append(match)
        if occupied:
            cmds.warning(
                "Skipped RFL capitalization for '{}': '{}' is already occupied.".format(
                    record["original_name"], desired_name
                )
            )
            continue

        # Always use an intermediate spelling. This avoids Maya/Windows
        # treating a suffix-only case change as a no-op while still preserving
        # the original node UUID and every connection.
        temporary = cmds.rename(joint, desired_name + "_caseRename#")
        renamed_joint = cmds.rename(temporary, desired_name)
        renamed[record["original_name"]] = renamed_joint.rsplit("|", 1)[-1]
    return renamed


def ensure_rfl_attrs(ik_leg_ctrl):
    """
        Ensures the reverse foot setup attributes exist on the IK leg control.
    :param ik_leg_ctrl: name of the IK leg control node
    :return: None
    """
    # float driver attrs
    float_attrs = {
        "footRoll": (-1, 1, 0),
        "footBank": (-1, 1, 0),
        "toeSwivel": (-1, 1, 0),
    }

    for attr, (mn, mx, dv) in float_attrs.items():
        if not cmds.attributeQuery(attr, node=ik_leg_ctrl, exists=True):
            cmds.addAttr(
                ik_leg_ctrl,
                ln=attr,
                at="double",
                min=mn,
                max=mx,
                dv=dv,
                k=True
            )

    # bool attr
    if not cmds.attributeQuery("showRFLCtrls", node=ik_leg_ctrl, exists=True):
        cmds.addAttr(
            ik_leg_ctrl,
            ln="showRFLCtrls",
            at="bool",
            dv=False,
            k=True
        )


def ensure_world_aligned_bank_sdk(joint):
    """Insert a world-aligned rotation group below an RFL bank joint.

    RFL joints can carry arbitrary joint orientation from skeleton placement.
    Driving their ordinary control SDK's local Z therefore banks around a
    diagonal axis. This group parents the downstream RFL control pad, so its
    clean Z axis moves the constrained foot hierarchy as one rigid branch.
    """
    from maya_tools.Rigging.create_rig_core import _short_node_name

    short_name = _short_node_name(joint)
    align_pad = f"{short_name}_bank_align_pad"
    bank_sdk = f"{short_name}_bank_sdk_pad"
    outer_control = f"{short_name.replace('innerBank', 'outerBank')}_ctrl"
    expected_downstream_pad = f"{short_name.replace('innerBank', 'toeTip')}_ctrl_pad"
    alignment_parent = outer_control if cmds.objExists(outer_control) else joint
    downstream_control_pad = None
    if cmds.objExists(joint):
        downstream_joints = cmds.listRelatives(
            joint, children=True, type="joint", fullPath=True
        ) or []
        if downstream_joints:
            candidate = f"{_short_node_name(downstream_joints[0])}_ctrl_pad"
            if cmds.objExists(candidate):
                downstream_control_pad = candidate
    if downstream_control_pad:
        downstream_pad_parent = cmds.listRelatives(
            downstream_control_pad, parent=True, fullPath=True
        ) or []
        if downstream_pad_parent:
            alignment_parent = downstream_pad_parent[0]
    if cmds.objExists(bank_sdk):
        bank_parent = cmds.listRelatives(bank_sdk, parent=True, fullPath=True) or []
        if bank_parent and _short_node_name(bank_parent[0]) == align_pad:
            align_parent = cmds.listRelatives(
                bank_parent[0], parent=True, fullPath=True
            ) or []
            downstream_parent = (
                cmds.listRelatives(expected_downstream_pad, parent=True, fullPath=True) or []
                if cmds.objExists(expected_downstream_pad)
                else []
            )
            bank_matches = cmds.ls(bank_sdk, long=True) or [bank_sdk]
            if (
                align_parent
                and downstream_parent
                and downstream_parent[0] == bank_matches[0]
            ):
                return bank_sdk

        # Migrate the short-lived control-hierarchy implementation without
        # disturbing the current rig pose. First rescue the downstream pad if
        # it is still below the SDK being removed; deleting that SDK otherwise
        # deletes the entire toe control branch as well.
        bank_matches = cmds.ls(bank_sdk, long=True) or []
        if downstream_control_pad and bank_matches:
            downstream_parent = cmds.listRelatives(
                downstream_control_pad, parent=True, fullPath=True
            ) or []
            bank_parent = cmds.listRelatives(
                bank_matches[0], parent=True, fullPath=True
            ) or []
            fallback_parent = (
                cmds.listRelatives(
                    bank_parent[0], parent=True, fullPath=True
                ) or []
                if bank_parent else []
            )
            if (
                downstream_parent
                and downstream_parent[0] == bank_matches[0]
                and fallback_parent
            ):
                cmds.parent(
                    downstream_control_pad,
                    fallback_parent[0],
                    absolute=True,
                )
        control_pad = f"{short_name}_ctrl_pad"
        helper_parent = cmds.listRelatives(bank_sdk, parent=True, fullPath=True) or []
        if helper_parent and cmds.objExists(control_pad):
            control_parent = cmds.listRelatives(
                control_pad, parent=True, fullPath=True
            ) or []
            if control_parent and control_parent[0] == (cmds.ls(bank_sdk, long=True) or [bank_sdk])[0]:
                cmds.parent(control_pad, helper_parent[0], absolute=True)
        for child_joint in cmds.listRelatives(
            bank_sdk, children=True, type="joint", fullPath=True
        ) or []:
            cmds.parent(child_joint, joint, absolute=True)
        cmds.delete(bank_sdk)
    if cmds.objExists(align_pad):
        cmds.delete(align_pad)

    if not cmds.objExists(joint):
        return f"{short_name}_ctrl_sdk_pad"

    world_position = cmds.xform(
        joint, query=True, worldSpace=True, translation=True
    )
    # The bank SDK must be a sibling of the downstream control pad before it
    # reparents that pad. Parenting the alignment group below the downstream
    # control itself makes the pad an ancestor of the SDK, so the final parent
    # operation attempts a DAG cycle (inner-bank -> outer-bank -> inner-bank).
    # Use the downstream pad's current parent as the insertion point instead.
    if alignment_parent and downstream_control_pad:
        alignment_path = (cmds.ls(alignment_parent, long=True) or [alignment_parent])[0]
        downstream_path = (cmds.ls(downstream_control_pad, long=True) or [downstream_control_pad])[0]
        if alignment_path == downstream_path or alignment_path.startswith(downstream_path + "|"):
            raise RuntimeError(
                "Reverse-foot bank alignment parent is inside the downstream "
                "control pad: {} -> {}".format(
                    alignment_path, downstream_path
                )
            )

    align_pad = cmds.createNode("transform", name=align_pad)
    alignment_rotation = cmds.xform(
        alignment_parent, query=True, worldSpace=True, rotation=True
    )
    cmds.xform(
        align_pad,
        worldSpace=True,
        translation=world_position,
        rotation=alignment_rotation,
    )
    align_pad = cmds.parent(align_pad, alignment_parent, absolute=True)[0]
    bank_sdk = cmds.createNode("transform", name=bank_sdk, parent=align_pad)
    if downstream_control_pad:
        cmds.parent(downstream_control_pad, bank_sdk, absolute=True)
    return bank_sdk


def setup_rfl_sdks(ik_leg_ctrl, rfl_joints, rfl_control_map=None):
    """
    Connect the reverse-foot attributes to the RFL control SDK groups.

    RFL joints may be resolved as long DAG paths, but generated controls use
    short names. Always strip the joint path before constructing control names.
    :param ik_leg_ctrl: ik leg ctrl
    :param rfl_joints: list of rfl joints
    """

    from maya_tools.Rigging.create_rig_core import _short_node_name

    def sdk_from_joint(joint):
        """
            Sdk from joint.
        :param joint: joint
        :return: result
        """
        short_name = _short_node_name(joint)
        control_data = (rfl_control_map or {}).get(short_name, {})
        return control_data.get(
            "sdk", f"{short_name}_ctrl_sdk_pad"
        )

    def pad_from_joint(joint):
        """
            Pad from joint.
        :param joint: joint
        :return: result
        """
        short_name = _short_node_name(joint)
        control_data = (rfl_control_map or {}).get(short_name, {})
        return control_data.get(
            "pad", f"{short_name}_ctrl_pad"
        )

    heel_sdk = sdk_from_joint(rfl_joints["heel"])
    toe_sdk = sdk_from_joint(rfl_joints["toe"])
    toe_tip_sdk = sdk_from_joint(rfl_joints["toeTip"])
    inner_bank_sdk = ensure_world_aligned_bank_sdk(rfl_joints["innerBank"])
    outer_bank_sdk = sdk_from_joint(rfl_joints["outerBank"])

    foot_roll = f"{ik_leg_ctrl}.footRoll"
    _clear_sdk_anim_curves([
        f"{heel_sdk}.rotateX",
        f"{toe_sdk}.rotateZ",
        f"{toe_tip_sdk}.rotateZ",
        f"{inner_bank_sdk}.rotateZ",
        f"{outer_bank_sdk}.rotateZ",
        f"{toe_tip_sdk}.rotateY",
    ])

    set_sdk(foot_roll, f"{heel_sdk}.rotateX", [(0, 0)])
    set_sdk(foot_roll, f"{toe_sdk}.rotateZ", [(0, 0)])
    set_sdk(foot_roll, f"{toe_tip_sdk}.rotateZ", [(0, 0)])

    set_sdk(foot_roll, f"{heel_sdk}.rotateX", [(-1, -45)])
    set_sdk(foot_roll, f"{toe_sdk}.rotateZ", [(0.3, 20)])
    set_sdk(foot_roll, f"{toe_tip_sdk}.rotateZ", [(1, 45)])
    set_sdk(foot_roll, f"{toe_sdk}.rotateZ", [(1, 0)])

    foot_bank = f"{ik_leg_ctrl}.footBank"
    set_sdk(foot_bank, f"{inner_bank_sdk}.rotateZ", [(0, 0)])
    set_sdk(foot_bank, f"{outer_bank_sdk}.rotateZ", [(0, 0)])
    set_sdk(foot_bank, f"{outer_bank_sdk}.rotateZ", [(-1, -45)])
    set_sdk(foot_bank, f"{inner_bank_sdk}.rotateZ", [(1, 45)])

    toe_swivel = f"{ik_leg_ctrl}.toeSwivel"
    set_sdk(toe_swivel, f"{toe_tip_sdk}.rotateY", [(0, 0)])
    set_sdk(toe_swivel, f"{toe_tip_sdk}.rotateY", [(-1, -45)])
    set_sdk(toe_swivel, f"{toe_tip_sdk}.rotateY", [(1, 45)])

    cmds.setAttr(foot_roll, 0)
    cmds.setAttr(foot_bank, 0)
    cmds.setAttr(toe_swivel, 0)

    show_rfl_ctrls = f"{ik_leg_ctrl}.showRFLCtrls"
    heel_pad = pad_from_joint(rfl_joints["heel"])
    _connect_attr_once(show_rfl_ctrls, f"{heel_pad}.visibility", force=True)


def build_rfl_ik_and_constraints(
        side,
        ik_leg_ctrl,
        ik_leg_joints,
        rfl_joints
):
    """
        creates full reverse foot setup from existing joints
    :param side: l or r
    :param ik_leg_ctrl: actual leg ik ctrl
    :param ik_leg_joints: list of ['ankle', 'toe', 'toeTip'] joints
    :param rfl_joints: list of ['heel', 'outerBank', 'innerBank', 'toe', 'toeTip', 'ankle'] joints
    :return:
    """

    from maya_tools.Rigging.create_rig_core import _short_node_name, create_joint_controls

    dnt = "Do_Not_Touch"
    if not cmds.objExists(dnt):
        dnt = cmds.group(em=True, name=dnt)
    cmds.setAttr(dnt + ".visibility", 0)

    rfl_control_rows = create_joint_controls(
        joint_list=rfl_joints,
        control_shape="sphere",
        root_parent=ik_leg_ctrl,
        sub_ctrls=False
    )
    rfl_control_map = {
        _short_node_name(row["joint"]): row
        for row in rfl_control_rows
        if row.get("joint")
    }
    ensure_world_aligned_bank_sdk(rfl_joints[2])

    ankle_ik, _ = cmds.ikHandle(
        sj=ik_leg_joints[0],
        ee=ik_leg_joints[1],
        sol="ikSCsolver",
        name=f"{side}_ankle_toe_ik"
    )
    print(ik_leg_joints)
    toe_ik, _ = cmds.ikHandle(
        sj=ik_leg_joints[1],
        ee=ik_leg_joints[2],
        sol="ikSCsolver",
        name=f"{side}_toe_toeTip_ik"
    )

    for ikh in (ankle_ik, toe_ik):
        cmds.setAttr(f"{ikh}.visibility", 0)
        cmds.parent(ikh, dnt)

    main_leg_ik = None

    children = cmds.listRelatives(ik_leg_ctrl, children=True, type="ikHandle") or []
    if children:
        main_leg_ik = children[0]

    pcs = cmds.listConnections(main_leg_ik, type="parentConstraint") or []
    for pc in pcs:
        cmds.delete(pc)

    if not main_leg_ik:
        cmds.warning(f"[RFL] Could not find main leg IK handle under {ik_leg_ctrl}")

    cmds.parentConstraint(rfl_joints[-1], main_leg_ik, mo=True)
    cmds.parentConstraint(rfl_joints[4], ankle_ik, mo=True)
    cmds.parentConstraint(rfl_joints[3], toe_ik, mo=True)

    cmds.parent(rfl_joints[0], ik_leg_ctrl)

    ensure_rfl_attrs(ik_leg_ctrl)

    rfl_joints_dict = {
        "heel": rfl_joints[0],
        "outerBank": rfl_joints[1],
        "innerBank": rfl_joints[2],
        "toeTip": rfl_joints[3],
        "toe": rfl_joints[4],  # Supports either *_toe_RFL or legacy *_ball_RFL.
        "ankle": rfl_joints[5],
    }

    setup_rfl_sdks(
        ik_leg_ctrl,
        rfl_joints_dict,
        rfl_control_map=rfl_control_map,
    )
