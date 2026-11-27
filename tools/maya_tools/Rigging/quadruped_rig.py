"""Build the generated module plan for a detected Maya quadruped skeleton."""

from __future__ import annotations


def _existing(nodes):
    import maya.cmds as cmds
    resolved = []
    for node in nodes:
        if not node or not cmds.objExists(node):
            continue
        short_name = str(node).rsplit("|", 1)[-1]
        # The role-tagged template names are unique. Passing their short names
        # prevents the generic IK/FK builder from sanitizing full DAG paths into
        # unwieldy control names. Preserve a full path only when it is needed to
        # disambiguate duplicate joints.
        matches = cmds.ls(short_name, long=True, type="joint") or []
        resolved.append(short_name if len(matches) == 1 else node)
    return resolved


def _control_name(joint):
    return str(joint).rsplit("|", 1)[-1].rsplit(":", 1)[-1].replace("_jnt", "") + "_ctrl"


def _reference_exists(reference):
    """Resolve a joint after a build may have changed its long DAG path."""
    import maya.cmds as cmds
    if reference and cmds.objExists(reference):
        return True
    leaf = str(reference or "").rsplit("|", 1)[-1]
    return bool(leaf and (cmds.ls(leaf, long=True, type="joint") or []))


_MODULE_ATTR = "tcQuadrupedModuleId"


def _tag_module_nodes(module_id, nodes):
    """Persist module ownership so granular UI removal survives reloads."""
    import maya.cmds as cmds

    tagged = []
    for node in nodes:
        if not node or not cmds.objExists(node):
            continue
        try:
            if not cmds.attributeQuery(_MODULE_ATTR, node=node, exists=True):
                cmds.addAttr(node, longName=_MODULE_ATTR, dataType="string")
            cmds.setAttr(
                "{}.{}".format(node, _MODULE_ATTR), str(module_id), type="string"
            )
            tagged.append(node)
        except Exception:
            # Some host-managed dependency nodes cannot accept dynamic attrs.
            # Their tagged constraints/parents still make teardown deterministic.
            continue
    return tagged


def module_nodes(module_id):
    """Return nodes owned by one generated quadruped module."""
    import maya.cmds as cmds

    matches = []
    for plug in cmds.ls("*.{}".format(_MODULE_ATTR), long=True) or []:
        try:
            if cmds.getAttr(plug) == module_id:
                matches.append(plug.rsplit(".", 1)[0])
        except Exception:
            continue
    return list(dict.fromkeys(matches))


def module_is_built(module_id):
    return bool(module_nodes(module_id))


def build_quadruped_rig(plan=None, module_ids=None):
    """Build all detected quadruped modules and return a validation report."""
    import maya.cmds as cmds
    from maya_tools.Rigging import create_rig
    from maya_tools.Rigging import skeleton_detection

    plan = plan or skeleton_detection.quadruped_module_plan()
    if plan.get("detection", {}).get("skeleton_type") != "quadruped":
        raise RuntimeError("The current scene was not detected as a quadruped.")

    requested = {str(value) for value in (module_ids or []) if value}
    before = set(cmds.ls(long=True) or [])
    built = []
    skipped = []
    module_results = {}
    controls_by_role = {}

    def parent_for(role):
        candidates = {
            "root": controls_by_role.get("root") or "origin_ctrl",
            "spine": controls_by_role.get("spine") or controls_by_role.get("root") or "origin_ctrl",
            "head": controls_by_role.get("head") or controls_by_role.get("spine") or "origin_ctrl",
        }
        candidate = candidates.get(role) or controls_by_role.get("root") or "origin_ctrl"
        return candidate if candidate and cmds.objExists(candidate) else None

    cmds.undoInfo(openChunk=True, chunkName="Build Detected Quadruped Rig")
    try:
        for module in plan.get("modules") or []:
            module_id = module["id"]
            if requested and module_id not in requested:
                continue
            module_before = set(cmds.ls(long=True) or [])
            joints = _existing(module.get("joints") or [])
            if not joints:
                skipped.append({"module": module_id, "reason": "no existing joints"})
                continue
            kind = module.get("kind")
            if kind == "root":
                result = []
                previous = None
                for joint in joints:
                    rows = create_rig.create_joint_controls(
                        [joint], control_shape="circle", root_parent=previous,
                    )
                    result.extend(rows or [])
                    previous = rows[-1]["ctrl"] if rows else previous
                controls_by_role["root"] = previous
            elif kind == "ik_fk_limb":
                if len(joints) < 3:
                    skipped.append({"module": module_id, "reason": "limb has fewer than three joints"})
                    continue
                result = create_rig.create_ik_fk_limb(
                    joints, parent_for(module.get("parent_role") or "root")
                )
                # The generic limb builder defaults to IK. Digitigrade hind
                # legs can solve to a different valid plane at initialization,
                # moving the hock/paw even though the controls are valid. Keep
                # generated quadruped limbs in their exact authored pose by
                # defaulting their switch to the duplicate FK chain. Animators
                # can still switch each limb to IK after matching as usual.
                switch_ctrl = (result or {}).get("switch_ctrl")
                if switch_ctrl and cmds.objExists(switch_ctrl + ".ikFkBlend"):
                    cmds.setAttr(switch_ctrl + ".ikFkBlend", 0.0)
                # Reverse-foot helpers belong to the leg module. Build and tag
                # them in the same transaction so the UI exposes one coherent
                # front/hind limb rather than a misleading standalone module.
                rfl_joints = _existing(module.get("rfl_joints") or [])
                ik_chain = list((result or {}).get("ik_chain") or [])
                ik_ctrl = (result or {}).get("ik_ctrl")
                if rfl_joints:
                    if not ik_ctrl or len(ik_chain) < 5 or len(rfl_joints) != 6:
                        raise RuntimeError(
                            "{} reverse foot requires a five-joint limb and six RFL joints".format(
                                module_id
                            )
                        )
                    create_rig.build_rfl_ik_and_constraints(
                        str(module.get("rfl_side") or module_id),
                        ik_ctrl,
                        ik_chain[2:5],
                        rfl_joints,
                    )
                    result["reverse_foot"] = {
                        "ik_ctrl": ik_ctrl,
                        "ik_foot_chain": ik_chain[2:5],
                        "rfl_joints": rfl_joints,
                        "attributes": [
                            "footRoll", "footBank", "toeSwivel", "showRFLCtrls"
                        ],
                    }
                toe_chains = [
                    _existing(chain) for chain in module.get("toe_chains") or []
                ]
                toe_chains = [chain for chain in toe_chains if chain]
                if toe_chains:
                    # Follow the deforming paw, which already contains the
                    # FK/IK blend and the reverse-foot result.  Keeping this
                    # follower outside the bind hierarchy avoids a cycle while
                    # making every digit inherit foot roll/bank/swivel.
                    paw_joint = joints[-2] if len(joints) >= 2 else joints[-1]
                    follow_name = "{}_toe_follow_grp".format(module_id)
                    if cmds.objExists(follow_name):
                        cmds.delete(follow_name)
                    follow_group = cmds.createNode("transform", name=follow_name)
                    follow_parent = parent_for(module.get("parent_role") or "root")
                    if follow_parent:
                        follow_group = cmds.parent(
                            follow_group, follow_parent, absolute=True
                        )[0]
                    cmds.delete(cmds.parentConstraint(paw_joint, follow_group, mo=False))
                    follow_constraint = cmds.parentConstraint(
                        paw_joint, follow_group, mo=False
                    )[0]
                    toe_controls = []
                    for toe_chain in toe_chains:
                        rows = create_rig.create_joint_controls(
                            toe_chain,
                            control_shape="circle",
                            root_parent=follow_group,
                            sub_ctrls=False,
                        ) or []
                        for row in rows:
                            create_rig.scale_ctrl_cvs_local(
                                row["ctrl"], [0.35, 0.35, 0.35]
                            )
                        toe_controls.extend(rows)
                    result["toe_controls"] = toe_controls
                    result["toe_follow"] = {
                        "group": follow_group,
                        "constraint": follow_constraint,
                        "paw_joint": paw_joint,
                        "driven_by_reverse_foot": bool(rfl_joints),
                    }
            elif module_id == "quadruped_head_features":
                result = []
                eye_joints = _existing(module.get("eye_joints") or [])
                feature_joints = _existing(module.get("feature_joints") or [])
                tongue_joints = _existing(module.get("tongue_joints") or [])
                if not feature_joints:
                    eye_names = {
                        str(joint).rsplit("|", 1)[-1] for joint in eye_joints
                    }
                    tongue_names = {
                        str(joint).rsplit("|", 1)[-1] for joint in tongue_joints
                    }
                    feature_joints = [
                        joint for joint in joints
                        if str(joint).rsplit("|", 1)[-1] not in eye_names | tongue_names
                    ]
                for joint in feature_joints:
                    result.extend(create_rig.create_joint_controls(
                        [joint], control_shape="sphere",
                        root_parent=parent_for("head"),
                    ) or [])
                if tongue_joints:
                    jaw_joint = next((
                        joint for joint in feature_joints
                        if "jaw" in str(joint).rsplit("|", 1)[-1].casefold()
                    ), "")
                    jaw_ctrl = _control_name(jaw_joint) if jaw_joint else ""
                    tongue_parent = (
                        jaw_ctrl if jaw_ctrl and cmds.objExists(jaw_ctrl)
                        else parent_for("head")
                    )
                    try:
                        from maya_tools.Rigging import quadruped_joint_placer
                        tongue_placement = quadruped_joint_placer.place_quadruped_tongue_joints()
                    except RuntimeError as exc:
                        tongue_placement = {"warning": str(exc)}
                    tongue_controls = create_rig.create_joint_controls(
                        tongue_joints,
                        control_shape="circle",
                        root_parent=tongue_parent,
                        keep_constraint=False,
                    ) or []
                    for row in tongue_controls:
                        cmds.orientConstraint(
                            row["ctrl"], row["joint"], maintainOffset=False
                        )
                    result.extend(tongue_controls)
                    result.append({"tongue_placement": tongue_placement})
                if len(eye_joints) == 2:
                    # Use the exact biped eye system: individual eye driver
                    # transforms, left/right aim controls, and one shared
                    # center aim control parented beneath the head control.
                    # The biped module wrapper also registers an independent
                    # ``Eyes Aim`` owner, so use its shared low-level builder
                    # directly and keep lifecycle ownership in this module.
                    for eye_joint in eye_joints:
                        eye_base = str(eye_joint).rsplit("|", 1)[-1]
                        legacy_pad = "{}_ctrl_pad".format(eye_base)
                        if cmds.objExists(legacy_pad):
                            cmds.delete(legacy_pad)
                    eye_system = create_rig.create_eye_aim_setup(
                        eye_joints[0],
                        eye_joints[1],
                        head_ctrl=parent_for("head"),
                    )
                    result.append({
                        "system": "biped_eye_aim",
                        "joints": list(eye_joints),
                        "nodes": eye_system,
                        "controls": [
                            "eye_aim_ctrl",
                            "l_eye_aim_ctrl",
                            "r_eye_aim_ctrl",
                        ],
                    })
                elif eye_joints:
                    raise RuntimeError(
                        "Quadruped eye setup requires both left and right eye joints."
                    )
            else:
                result = create_rig.create_joint_controls(
                    joints,
                    control_shape="circle" if "head" in module_id or "spine" in module_id else "sphere",
                    root_parent=parent_for(module.get("parent_role") or "root"),
                )
                if result:
                    last_control = result[-1].get("ctrl")
                    if module_id == "quadruped_spine":
                        controls_by_role["spine"] = last_control
                    elif module_id == "quadruped_neck_head":
                        controls_by_role["head"] = last_control
            module_results[module_id] = result
            module_after = set(cmds.ls(long=True) or [])
            _tag_module_nodes(module_id, sorted(module_after - module_before))
            built.append(module_id)

        create_rig.delete_unused_scaffold_nodes()
        create_rig.record_rig_owned_nodes()
    except Exception:
        cmds.undoInfo(closeChunk=True)
        cmds.undo()
        raise
    cmds.undoInfo(closeChunk=True)

    after = set(cmds.ls(long=True) or [])
    controls = cmds.ls("*_ctrl", type="transform") or []
    missing_source_joints = [
        joint for module in plan.get("modules") or []
        for joint in module.get("joints") or [] if not _reference_exists(joint)
    ]
    return {
        "ok": bool(built) and not missing_source_joints,
        "skeleton_type": "quadruped",
        "detection": plan.get("detection") or {},
        "built_modules": built,
        "skipped_modules": skipped,
        "created_nodes": sorted(after - before),
        "control_count": len(controls),
        "controls": controls,
        "missing_source_joints": missing_source_joints,
        "module_results": module_results,
    }


def remove_quadruped_modules(module_ids=None):
    """Remove one or more tagged quadruped modules without touching source joints."""
    import maya.cmds as cmds

    requested = {str(value) for value in (module_ids or []) if value}
    if not requested:
        requested = {
            cmds.getAttr(plug)
            for plug in (cmds.ls("*.{}".format(_MODULE_ATTR), long=True) or [])
            if cmds.getAttr(plug)
        }
    nodes_by_module = {
        module_id: module_nodes(module_id) for module_id in sorted(requested)
    }
    # Delete the deepest DAG paths first. Maya safely ignores dependency nodes
    # already removed with a parent hierarchy.
    candidates = sorted(
        {node for nodes in nodes_by_module.values() for node in nodes},
        key=lambda node: node.count("|"),
        reverse=True,
    )
    existing = [node for node in candidates if cmds.objExists(node)]
    if existing:
        cmds.delete(existing)
    return {
        "removed_modules": [
            module_id for module_id, nodes in nodes_by_module.items() if nodes
        ],
        "deleted_count": len(existing),
        "missing_modules": [
            module_id for module_id, nodes in nodes_by_module.items() if not nodes
        ],
    }
