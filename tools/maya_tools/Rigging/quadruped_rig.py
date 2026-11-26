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


def build_quadruped_rig(plan=None):
    """Build all detected quadruped modules and return a validation report."""
    import maya.cmds as cmds
    from maya_tools.Rigging import create_rig
    from maya_tools.Rigging import skeleton_detection

    plan = plan or skeleton_detection.quadruped_module_plan()
    if plan.get("detection", {}).get("skeleton_type") != "quadruped":
        raise RuntimeError("The current scene was not detected as a quadruped.")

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
            elif kind == "reverse_foot":
                limb_id = module.get("parent_module")
                limb_result = module_results.get(limb_id) or {}
                ik_chain = list(limb_result.get("ik_chain") or [])
                ik_ctrl = limb_result.get("ik_ctrl")
                if not ik_ctrl or len(ik_chain) < 5 or len(joints) != 6:
                    skipped.append({
                        "module": module_id,
                        "reason": "reverse foot requires a built five-joint limb and six RFL joints",
                    })
                    continue
                create_rig.build_rfl_ik_and_constraints(
                    str(module.get("side") or module_id),
                    ik_ctrl,
                    ik_chain[2:5],
                    joints,
                )
                result = {
                    "ik_ctrl": ik_ctrl,
                    "ik_foot_chain": ik_chain[2:5],
                    "rfl_joints": joints,
                    "attributes": [
                        "footRoll", "footBank", "toeSwivel", "showRFLCtrls"
                    ],
                }
            elif module_id == "quadruped_head_features":
                result = []
                for joint in joints:
                    result.extend(create_rig.create_joint_controls(
                        [joint], control_shape="sphere",
                        root_parent=parent_for("head"),
                    ) or [])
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
