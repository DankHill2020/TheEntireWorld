"""Preserve control identities, shape data, space switches and connections across rig rebuilds."""

from __future__ import annotations

import re

import maya.cmds as cmds

from maya_tools.Rigging.create_rig_core import (
    GLOBAL_RIG_STORE,
    _connect_attr_once,
    apply_side_color_override,
    create_space_switch,
)
from maya_tools.Rigging.limb_cleanup import _short_node_name
from maya_tools.Rigging.rig_module_metadata import (
    _discover_module_cleanup_nodes,
    get_module_controls,
    load_module_metadata,
    save_module_metadata,
)


REBUILD_SHAPE_STORE_GROUP = "rig_rebuild_control_shapes_store_grp"


def query_space_switches(driven):
    """
        Queries and returns any space switches driving 'driven' checking control and pad levels.
    :param driven: control node to query
    :return: list[dict]
    """
    if not cmds.objExists(driven):
        return []

    nodes_to_check = [driven]
    parents = cmds.listRelatives(driven, p=True)
    if parents:
        nodes_to_check.append(parents[0])
        grandparents = cmds.listRelatives(parents[0], p=True)
        if grandparents:
            nodes_to_check.append(grandparents[0])

    for suffix in ["_sdk_pad", "_pad"]:
        pattern = driven + suffix
        if cmds.objExists(pattern) and pattern not in nodes_to_check:
            nodes_to_check.append(pattern)

    switches = []
    seen_constraints = set()

    for node in nodes_to_check:
        constraints = cmds.listConnections(node, type="constraint") or []
        for con in list(set(constraints)):
            if con in seen_constraints:
                continue
            seen_constraints.add(con)

            con_type = cmds.objectType(con)
            if con_type not in ("parentConstraint", "orientConstraint"):
                continue
            ctype = "parent" if con_type == "parentConstraint" else "orient"

            targets = []
            try:
                con_targets = []
                if con_type == "parentConstraint":
                    con_targets = cmds.parentConstraint(con, q=True, targetList=True) or []
                elif con_type == "orientConstraint":
                    con_targets = cmds.orientConstraint(con, q=True, targetList=True) or []

                for ct in con_targets:
                    if ct.startswith(driven + "_") and "_spaceTarget" in ct:
                        p = cmds.listRelatives(ct, p=True)
                        if p and p[0] not in targets:
                            targets.append(p[0])
                    else:
                        # Direct transform targets (like composite spaces or plain target transforms)
                        shapes = cmds.listRelatives(ct, shapes=True, fullPath=True) or []
                        if not shapes:
                            if ct not in targets:
                                targets.append(ct)
            except Exception as e:
                print(f"[Warning] Failed to query constraint targetList: {e}")

            attr_name = "space"
            # Maya creates animCurveUU nodes for the enum-driven constraint
            # weights in current and legacy rigs. Query the animCurve base type
            # so both UU and older UA variants are captured before rebuild.
            weight_conn = cmds.listConnections(con, type="animCurve") or []
            attr_from_driven = False
            for curve in weight_conn:
                plugs = cmds.listConnections(curve + ".input", plugs=True) or []
                for plug in plugs:
                    if plug.startswith(driven + "."):
                        attr_name = plug.split(".")[-1]
                        attr_from_driven = True
                        break

            if not attr_from_driven or not cmds.attributeQuery(attr_name, node=driven, exists=True):
                continue

            # Query custom enum display names
            enum_names = []
            try:
                enum_str = cmds.attributeQuery(attr_name, node=driven, listEnum=True)
                if enum_str:
                    enum_names = [e.strip() for e in enum_str[0].split(":") if e.strip()]
            except Exception:
                pass

            target_enum_pairs = []
            for i, t in enumerate(targets):
                disp_name = enum_names[i] if i < len(enum_names) else t
                target_enum_pairs.append([t, disp_name])

            if targets:
                switches.append({
                    "driven": driven,
                    "target_enum_pairs": target_enum_pairs,
                    "attr_name": attr_name,
                    "constraint_type": ctype
                })

    return switches


def _capture_orphaned_space_switch_roles(module_controls, module_name):
    """
    Before removing a module, scan every OTHER control in the scene for space
    switches that list any of module_controls as a target.

    The original ordered (target, display_name) pairs are stored inside
    GLOBAL_RIG_STORE[module_name]["orphaned_roles"], then each affected switch
    is rebuilt without the about-to-be-removed targets so remaining entries keep
    their original index positions.

    :param module_controls: list of control nodes belonging to the module being removed
    :param module_name:     name of the module
    :return: list[dict]
    """
    if not module_controls:
        return []

    module_ctrl_set = set(module_controls)
    all_scene_ctrls = [n for n in (cmds.ls(type="transform") or [])
                       if n.endswith("_ctrl") and n not in module_ctrl_set]

    orphan_records = []
    for driven in all_scene_ctrls:
        switches = query_space_switches(driven)
        for sw in switches:
            pairs = sw.get("target_enum_pairs", [])
            orphan_hit = [(i, t, d) for i, (t, d) in enumerate(pairs) if t in module_ctrl_set]
            if not orphan_hit:
                continue

            orphan_records.append({
                "driven": driven,
                "attr_name": sw["attr_name"],
                "constraint_type": sw["constraint_type"],
                "full_ordered_pairs": list(pairs),
                "orphaned_indices": [(i, t, d) for i, t, d in orphan_hit],
            })

            remaining_targets = [t for t, d in pairs if t not in module_ctrl_set]
            remaining_names = [d for t, d in pairs if t not in module_ctrl_set]

            if remaining_targets:
                try:
                    create_space_switch(
                        driven=driven,
                        targets=remaining_targets,
                        attr_name=sw["attr_name"],
                        constraint_type=sw["constraint_type"],
                        enum_names=remaining_names
                    )
                    an = sw["attr_name"]
                except Exception as e:
                    print("[Warning] Could not rebuild space switch on " + driven + ": " + str(e))
            else:
                an = sw["attr_name"]
                _delete_space_switch_for_ctrl(driven, an)

    if module_name not in GLOBAL_RIG_STORE:
        GLOBAL_RIG_STORE[module_name] = {"switches": [], "constraints": [], "connections": []}
    GLOBAL_RIG_STORE[module_name]["orphaned_roles"] = orphan_records

    return orphan_records


def _restore_orphaned_space_switch_roles(module_name, rebuilt_ctrl_map=None):
    """
    After a module is rebuilt, re-insert its controls into every space switch
    that previously referenced them, restoring the original enum index order.

    :param module_name:      name of the module being restored
    :param rebuilt_ctrl_map: optional dict mapping old_target_name -> new_target_name
    :return: int  number of restored switches
    """
    if rebuilt_ctrl_map is None:
        rebuilt_ctrl_map = {}

    data = GLOBAL_RIG_STORE.get(module_name, {})
    orphan_records = data.get("orphaned_roles", [])
    if not orphan_records:
        return 0

    restored = 0
    for record in orphan_records:
        driven = record["driven"]
        attr_name = record["attr_name"]
        ctype = record["constraint_type"]
        full_pairs = record["full_ordered_pairs"]

        if not cmds.objExists(driven):
            continue

        remapped_pairs = [[rebuilt_ctrl_map.get(t, t), d] for t, d in full_pairs]
        valid_targets = [t for t, d in remapped_pairs if t and cmds.objExists(t)]
        valid_names = [d for t, d in remapped_pairs if t and cmds.objExists(t)]

        if not valid_targets:
            continue

        try:
            create_space_switch(
                driven=driven,
                targets=valid_targets,
                attr_name=attr_name,
                constraint_type=ctype,
                enum_names=valid_names
            )
            restored += 1
        except Exception as e:
            print("[Warning] Could not restore orphaned space switch on " + driven + ": " + str(e))

    return restored


def _delete_space_switch_for_ctrl(ctrl, attr_name="space"):
    """
        Remove all space-switch scaffolding for ctrl by traversing the scene graph.
    :param ctrl: control node name
    :param attr_name: name of the enum attribute to delete
    :return: None
    """
    if not cmds.objExists(ctrl):
        return

    # Collect all groups in the pad hierarchy of this control (control, sdk_pad, pad)
    nodes_to_check = [ctrl]
    p1 = (cmds.listRelatives(ctrl, parent=True, fullPath=False) or [None])[0]
    if p1 and cmds.objExists(p1):
        nodes_to_check.append(p1)
        p2 = (cmds.listRelatives(p1, parent=True, fullPath=False) or [None])[0]
        if p2 and cmds.objExists(p2):
            nodes_to_check.append(p2)

    # Collect all constraint nodes that live on (or are connected to) these groups
    constraint_types = ["parentConstraint", "orientConstraint", "pointConstraint"]
    constraints = []
    for node in nodes_to_check:
        for ct in constraint_types:
            constraints += cmds.listRelatives(node, type=ct) or []
        for con in (cmds.listConnections(node, source=True, destination=False, type="constraint") or []):
            if con not in constraints:
                constraints.append(con)

    deleted_targets = []
    for con in constraints:
        if not cmds.objExists(con):
            continue
        con_type = cmds.nodeType(con)
        # Query the real target objects the constraint is driven by
        try:
            if con_type == "parentConstraint":
                targets = cmds.parentConstraint(con, q=True, targetList=True) or []
            elif con_type == "orientConstraint":
                targets = cmds.orientConstraint(con, q=True, targetList=True) or []
            elif con_type == "pointConstraint":
                targets = cmds.pointConstraint(con, q=True, targetList=True) or []
            else:
                targets = []
        except Exception:
            targets = []

        for t in targets:
            if not cmds.objExists(t):
                continue
            # Only delete scaffold transforms — real controls have shape nodes.
            # Scaffold nodes (spaceTarget dups, composite spaces) are bare transforms.
            shapes = cmds.listRelatives(t, shapes=True, fullPath=True) or []
            if not shapes:
                cmds.delete(t)
                deleted_targets.append(t)

        if cmds.objExists(con):
            cmds.delete(con)

    # Strip the space enum attr so it can be re-created on rebuild
    if cmds.objExists(ctrl) and cmds.attributeQuery(attr_name, node=ctrl, exists=True):
        cmds.deleteAttr(f"{ctrl}.{attr_name}")

    return deleted_targets


def _rebuild_identity_key(node_name):
    """Return a conservative role key for matching controls across rebuilds."""
    short_name = _short_node_name(node_name).split(":")[-1].lower()
    if short_name.endswith("_ctrl"):
        short_name = short_name[:-5]
    # Older limb builders named the end control from the IK handle while the
    # current builder names it from the end joint. Treat only that known legacy
    # spelling as equivalent; the final alphanumeric fold also covers harmless
    # separator differences such as ``thightwist3`` / ``thigh_twist3``.
    short_name = short_name.replace("ikhandle", "ik")
    return re.sub(r"[^a-z0-9]+", "", short_name)


def _capture_control_shape_snapshot(ctrl):
    """Capture editable NURBS control CVs without depending on shape names."""
    result = []
    shapes = cmds.listRelatives(ctrl, shapes=True, noIntermediate=True, fullPath=True) or []
    for shape in shapes:
        if cmds.nodeType(shape) != "nurbsCurve":
            continue
        cvs = cmds.ls(f"{shape}.cv[*]", flatten=True) or []
        result.append({
            "name": _short_node_name(shape),
            "positions": [cmds.xform(cv, query=True, objectSpace=True, translation=True) for cv in cvs],
        })
    return result


def _capture_control_shape_holder(ctrl):
    """Instance a control's exact curve shapes into a hidden rebuild holder."""
    shapes = [
        shape for shape in (
            cmds.listRelatives(ctrl, shapes=True, noIntermediate=True, fullPath=True) or []
        ) if cmds.nodeType(shape) == "nurbsCurve"
    ]
    if not shapes:
        return ""
    if not cmds.objExists(REBUILD_SHAPE_STORE_GROUP):
        store_group = cmds.createNode("transform", name=REBUILD_SHAPE_STORE_GROUP)
        cmds.setAttr(f"{store_group}.visibility", 0)
    holder = cmds.createNode("transform", name="rigRebuildControlShape#")
    holder = cmds.parent(holder, REBUILD_SHAPE_STORE_GROUP)[0]
    for shape in shapes:
        cmds.parent(shape, holder, addObject=True, shape=True, relative=True)
        # The stored instance is still the same shape node. Give it a neutral
        # temporary name so the module builder can create its standard shape
        # names without Maya resolving an ambiguous short name.
        cmds.rename(shape, "rigRebuildStoredShape#")
    return _short_node_name(holder)


def _restore_control_shape_holder(ctrl, holder, shape_snapshot=None):
    """Replace rebuilt curves with the exact instanced shapes saved pre-removal."""
    if not holder or not cmds.objExists(holder) or not cmds.objExists(ctrl):
        return False
    saved_shapes = [
        shape for shape in (
            cmds.listRelatives(holder, shapes=True, noIntermediate=True, fullPath=True) or []
        ) if cmds.nodeType(shape) == "nurbsCurve"
    ]
    if not saved_shapes:
        return False
    rebuilt_shapes = [
        shape for shape in (
            cmds.listRelatives(ctrl, shapes=True, noIntermediate=True, fullPath=True) or []
        ) if cmds.nodeType(shape) == "nurbsCurve"
    ]
    if rebuilt_shapes:
        cmds.delete(rebuilt_shapes)
    for shape in saved_shapes:
        cmds.parent(shape, ctrl, addObject=True, shape=True, relative=True)
    # Removing the holder removes only its shape instances; the instances just
    # added beneath the rebuilt control remain intact with original topology,
    # color, and draw settings.
    cmds.delete(holder)
    remaining = cmds.listRelatives(ctrl, shapes=True, noIntermediate=True, fullPath=True) or []
    desired_names = [
        record.get("name") for record in (shape_snapshot or []) if record.get("name")
    ]
    for shape, desired_name in zip(remaining, desired_names):
        if _short_node_name(shape) != desired_name:
            try:
                cmds.rename(shape, desired_name)
            except RuntimeError:
                pass
    return bool(remaining)


def _control_pad_hierarchy(ctrl):
    """Return only the conventional SDK/pad parents for a control."""
    parents = cmds.listRelatives(ctrl, parent=True, fullPath=False) or []
    if not parents:
        return "", ""
    immediate = parents[0]
    immediate_short = _short_node_name(immediate)
    if immediate_short.endswith("_sdk_pad"):
        pad_parents = cmds.listRelatives(immediate, parent=True, fullPath=False) or []
        pad = pad_parents[0] if (
            pad_parents and _short_node_name(pad_parents[0]).endswith("_ctrl_pad")
        ) else ""
        return immediate, pad
    if immediate_short.endswith("_ctrl_pad"):
        return "", immediate
    return "", ""


def _restore_control_shape_snapshot(ctrl, shape_snapshot):
    """Restore captured CVs when the rebuilt curve topology is unambiguous."""
    rebuilt_shapes = [
        shape for shape in (
            cmds.listRelatives(ctrl, shapes=True, noIntermediate=True, fullPath=True) or []
        ) if cmds.nodeType(shape) == "nurbsCurve"
    ]
    if len(rebuilt_shapes) != len(shape_snapshot):
        cmds.warning(
            "Skipped saved control shape for '{}': expected {} curve shape(s), found {}.".format(
                ctrl, len(shape_snapshot), len(rebuilt_shapes)
            )
        )
        return False

    # Shape node suffixes are not stable after rebuild. Match by name where
    # possible and otherwise by the unique shape order under the transform.
    by_name = {_short_node_name(shape): shape for shape in rebuilt_shapes}
    used = set()
    pairs = []
    for index, record in enumerate(shape_snapshot):
        shape = by_name.get(record.get("name"))
        if not shape and index < len(rebuilt_shapes):
            shape = rebuilt_shapes[index]
        if not shape or shape in used:
            return False
        used.add(shape)
        cvs = cmds.ls(f"{shape}.cv[*]", flatten=True) or []
        positions = record.get("positions") or []
        if len(cvs) != len(positions):
            cmds.warning(
                "Skipped saved control shape for '{}': CV topology changed ({} vs {}).".format(
                    ctrl, len(positions), len(cvs)
                )
            )
            return False
        pairs.append((cvs, positions))

    for cvs, positions in pairs:
        for cv, position in zip(cvs, positions):
            cmds.xform(cv, objectSpace=True, translation=position)
    return True


def capture_module_rebuild_identity(module_id, controls=None):
    """Persist live control/space names and control shapes before module removal."""
    controls = controls or get_module_controls(module_id)
    controls = [ctrl for ctrl in controls if ctrl and cmds.objExists(ctrl)]
    connection_data = store_rig_connections(controls, module_id)

    previous_snapshot = (load_module_metadata(module_id) or {}).get("rebuild_identity") or {}
    for old_record in previous_snapshot.get("controls", []):
        old_holder = old_record.get("shape_holder")
        if old_holder and cmds.objExists(old_holder):
            cmds.delete(old_holder)

    control_records = []
    owned_spaces = set()
    for ctrl in controls:
        sdk, pad = _control_pad_hierarchy(ctrl)
        switches = query_space_switches(ctrl)
        for switch in switches:
            for target, _display in switch.get("target_enum_pairs", []):
                short_target = _short_node_name(target)
                if short_target.endswith("_space"):
                    owned_spaces.add(short_target)
        control_records.append({
            "name": _short_node_name(ctrl),
            "role_key": _rebuild_identity_key(ctrl),
            "sdk_name": _short_node_name(sdk) if sdk else "",
            "pad_name": _short_node_name(pad) if pad else "",
            "shapes": _capture_control_shape_snapshot(ctrl),
            "shape_holder": _capture_control_shape_holder(ctrl),
        })

    # Module composite spaces can be absent from a queried switch on legacy
    # scenes, so include owned cleanup spaces as well.
    metadata = load_module_metadata(module_id) or {}
    for node in _discover_module_cleanup_nodes(module_id, metadata):
        short_node = _short_node_name(node)
        if short_node.endswith("_space") and cmds.objExists(node):
            owned_spaces.add(short_node)

    snapshot = {
        "schema": 1,
        "controls": control_records,
        "spaces": [
            {"name": name, "role_key": _rebuild_identity_key(name)}
            for name in sorted(owned_spaces)
        ],
        "rig_connections": connection_data,
    }
    save_module_metadata(module_id, {"rebuild_identity": snapshot})
    return snapshot


def _unique_rebuild_role_map(records):
    """Return role -> record only for roles that occur exactly once."""
    grouped = {}
    for record in records:
        key = record.get("role_key") or ""
        if key:
            grouped.setdefault(key, []).append(record)
    return {key: rows[0] for key, rows in grouped.items() if len(rows) == 1}


def _rename_rebuilt_node(node, desired_name):
    """Rename one rebuilt node without overwriting a live scene node."""
    if not node or not desired_name or not cmds.objExists(node):
        return node
    if _short_node_name(node) == desired_name:
        return node
    if cmds.objExists(desired_name):
        cmds.warning(
            "Refusing rebuild rename '{} -> {}': the destination already exists.".format(
                node, desired_name
            )
        )
        return node
    return cmds.rename(node, desired_name)


def restore_module_rebuild_identity(module_id):
    """Restore uniquely matched legacy names, spaces, and control CV shapes."""
    metadata = load_module_metadata(module_id) or {}
    snapshot = metadata.get("rebuild_identity") or {}
    old_records = snapshot.get("controls") or []
    if not old_records or snapshot.get("applied"):
        return {"renamed": {}, "shapes": 0, "spaces": {}}

    stored_connections = snapshot.get("rig_connections")
    if stored_connections:
        # The UI's global-store refresh may already have observed the freshly
        # built standard controls. The persisted pre-removal record is the
        # authoritative source for this one identity restore.
        GLOBAL_RIG_STORE[module_id] = stored_connections

    rebuilt_controls = get_module_controls(module_id)
    new_records = [
        {
            "name": _short_node_name(ctrl),
            "node": ctrl,
            "role_key": _rebuild_identity_key(ctrl),
        }
        for ctrl in rebuilt_controls if ctrl and cmds.objExists(ctrl)
    ]
    old_by_role = _unique_rebuild_role_map(old_records)
    new_by_role = _unique_rebuild_role_map(new_records)
    renamed = {}
    rebuilt_to_final = {}
    restored_shapes = 0

    for role_key, old_record in old_by_role.items():
        new_record = new_by_role.get(role_key)
        if not new_record:
            continue
        ctrl = new_record["node"]
        desired_ctrl = old_record.get("name") or ""

        # Restore curve edits before renaming so either the new or old shape
        # node spelling can be used as a deterministic match.
        holder_restored = _restore_control_shape_holder(
            ctrl,
            old_record.get("shape_holder") or "",
            old_record.get("shapes") or [],
        )
        if holder_restored or _restore_control_shape_snapshot(
                ctrl, old_record.get("shapes") or []):
            restored_shapes += 1

        original_rebuilt_name = _short_node_name(ctrl)
        sdk, pad = _control_pad_hierarchy(ctrl)
        _rename_rebuilt_node(pad, old_record.get("pad_name") or "")
        _rename_rebuilt_node(sdk, old_record.get("sdk_name") or "")
        final_ctrl = _rename_rebuilt_node(ctrl, desired_ctrl)
        # Preserve the authored curve geometry, then enforce the current rig's
        # side-color standard on that restored shape.
        apply_side_color_override(final_ctrl)
        renamed[old_record["name"]] = _short_node_name(final_ctrl)
        rebuilt_to_final[original_rebuilt_name] = _short_node_name(final_ctrl)

    # Restore module-owned composite space names using the same conservative,
    # unique-role rule. External target spaces are deliberately not renamed.
    old_spaces = snapshot.get("spaces") or []
    old_space_by_role = _unique_rebuild_role_map(old_spaces)
    scene_spaces = [
        {"name": _short_node_name(node), "node": node,
         "role_key": _rebuild_identity_key(node)}
        for node in (cmds.ls("*_space", type="transform") or [])
    ]
    new_space_by_role = _unique_rebuild_role_map(scene_spaces)
    renamed_spaces = {}
    for role_key, old_record in old_space_by_role.items():
        new_record = new_space_by_role.get(role_key)
        if not new_record:
            continue
        final_space = _rename_rebuilt_node(new_record["node"], old_record["name"])
        renamed_spaces[old_record["name"]] = _short_node_name(final_space)

    # Recreate captured switches after aliases are restored. This also fixes
    # the generated *_spaceTarget node prefixes, which Maya does not rename
    # automatically when their driven control is renamed.
    data = stored_connections or GLOBAL_RIG_STORE.get(module_id) or {}
    for switch in data.get("switches", []):
        driven = renamed.get(switch.get("driven"), switch.get("driven"))
        if not driven or not cmds.objExists(driven):
            continue
        pairs = switch.get("target_enum_pairs") or []
        targets = []
        enum_names = []
        for target, display in pairs:
            resolved = renamed.get(target, renamed_spaces.get(target, target))
            if resolved and cmds.objExists(resolved):
                targets.append(resolved)
                enum_names.append(display)
        if not targets:
            continue
        _delete_space_switch_for_ctrl(
            driven, switch.get("attr_name", "space")
        )
        create_space_switch(
            driven=driven,
            targets=targets,
            attr_name=switch.get("attr_name", "space"),
            constraint_type=switch.get("constraint_type", "parent"),
            enum_names=enum_names,
        )
        switch["driven"] = driven
        switch["target_enum_pairs"] = [list(pair) for pair in zip(targets, enum_names)]

    updated_controls = []
    for record in new_records:
        final_name = rebuilt_to_final.get(record["name"], record["name"])
        if cmds.objExists(final_name):
            updated_controls.append(final_name)
    if updated_controls:
        save_module_metadata(module_id, {"controls": updated_controls})

    if cmds.objExists(REBUILD_SHAPE_STORE_GROUP):
        remaining = cmds.listRelatives(REBUILD_SHAPE_STORE_GROUP, children=True) or []
        if not remaining:
            cmds.delete(REBUILD_SHAPE_STORE_GROUP)

    _restore_orphaned_space_switch_roles(module_id, renamed)
    snapshot["applied"] = True
    save_module_metadata(module_id, {"rebuild_identity": snapshot})
    return {"renamed": renamed, "shapes": restored_shapes, "spaces": renamed_spaces}


def store_rig_connections(controls_list, module_name):
    """
        Queries space switches, external constraints, and output connections for controls_list and stores them in GLOBAL_RIG_STORE[module_name].
    :param controls_list: list of control nodes to query
    :param module_name: name of the module
    :return: None
    """
    if module_name not in GLOBAL_RIG_STORE:
        GLOBAL_RIG_STORE[module_name] = {
            "switches": [],
            "constraints": [],
            "connections": []
        }

    internal_nodes = set(controls_list)
    for ctrl in controls_list:
        internal_nodes.add(ctrl + "_sdk_pad")
        internal_nodes.add(ctrl + "_pad")

    data = GLOBAL_RIG_STORE[module_name]
    # Clear existing stored data for this module to avoid duplicates
    data["switches"] = []
    data["constraints"] = []
    data["connections"] = []

    for ctrl in controls_list:
        if not cmds.objExists(ctrl):
            continue
        if ctrl.endswith("_switch_ctrl"):
            continue

        sw = query_space_switches(ctrl)
        if sw:
            data["switches"].extend(sw)

        conns = cmds.listConnections(ctrl, type="constraint") or []
        for con in list(set(conns)):
            if not cmds.objExists(con):
                continue
            con_type = cmds.objectType(con)
            targets = []
            if con_type == "parentConstraint":
                targets = cmds.parentConstraint(con, q=True, tl=True) or []
            elif con_type == "orientConstraint":
                targets = cmds.orientConstraint(con, q=True, tl=True) or []
            elif con_type == "pointConstraint":
                targets = cmds.pointConstraint(con, q=True, tl=True) or []
            elif con_type == "scaleConstraint":
                targets = cmds.scaleConstraint(con, q=True, tl=True) or []

            if ctrl in targets:
                driven = cmds.listRelatives(con, parent=True)
                if driven and driven[0] not in internal_nodes:
                    data["constraints"].append({
                        "constraint_type": con_type,
                        "driver": ctrl,
                        "driven": driven[0],
                        "con_name": con
                    })

        plugs = cmds.listConnections(ctrl, source=True, destination=True, connections=True, plugs=True) or []
        for i in range(0, len(plugs), 2):
            src = plugs[i]
            dst = plugs[i + 1]
            if src.startswith(ctrl + "."):
                dst_node = dst.split(".")[0]
                if dst_node not in internal_nodes and "Constraint" not in cmds.objectType(dst_node):
                    data["connections"].append({
                        "src": src,
                        "dst": dst
                    })

    return GLOBAL_RIG_STORE[module_name]


def rebuild_all_space_switches():
    """
    Rebuilds all space switches in the scene using stored connections to ensure
    they are perfectly aligned with newly oriented controls.
    """
    for module in list(GLOBAL_RIG_STORE.keys()):
        restore_rig_connections(module)


def _space_switch_targets_from_record(sw):
    """
        Space switch targets from record.
    :param sw: sw
    :return: result
    """
    target_enum_pairs = sw.get("target_enum_pairs", [])
    if not target_enum_pairs and "targets" in sw:
        target_enum_pairs = [[t, t] for t in sw["targets"]]
    return [
        [_short_node_name(target), display]
        for target, display in target_enum_pairs
        if target
    ]


def _space_switch_exists_in_scene(sw):
    """
        Space switch exists in scene.
    :param sw: sw
    :return: result
    """
    driven = sw.get("driven")
    if not driven or not cmds.objExists(driven):
        return False

    expected = _space_switch_targets_from_record(sw)
    for existing in query_space_switches(driven):
        if existing.get("attr_name") != sw.get("attr_name"):
            continue
        if existing.get("constraint_type") != sw.get("constraint_type"):
            continue
        if _space_switch_targets_from_record(existing) == expected:
            return True
    return False


def _constraint_exists(driver, driven, constraint_type):
    """
        Constraint exists.
    :param driver: driver
    :param driven: driven
    :param constraint_type: constraint type
    :return: result
    """
    if not cmds.objExists(driver) or not cmds.objExists(driven):
        return False

    constraints = cmds.listRelatives(driven, children=True, type=constraint_type) or []
    for con in constraints:
        try:
            if constraint_type == "parentConstraint":
                targets = cmds.parentConstraint(con, q=True, targetList=True) or []
            elif constraint_type == "orientConstraint":
                targets = cmds.orientConstraint(con, q=True, targetList=True) or []
            elif constraint_type == "pointConstraint":
                targets = cmds.pointConstraint(con, q=True, targetList=True) or []
            elif constraint_type == "scaleConstraint":
                targets = cmds.scaleConstraint(con, q=True, targetList=True) or []
            else:
                targets = []
        except Exception:
            targets = []

        if _short_node_name(driver) in {_short_node_name(target) for target in targets}:
            return True
    return False


def restore_rig_connections(module_name):
    """
        Restores space switches, constraints, and output connections stored for module_name.
    :param module_name: name of the module
    :return: int
    """
    # Keep legacy/open UI instances safe: they already call this function after
    # a module build, even if their Python class predates the explicit identity
    # hook in hik_ui.py. Because create_rig is reloaded by the UI, restoring
    # here guarantees names/shapes/spaces are applied in that same session.
    metadata = load_module_metadata(module_name) or {}
    identity = metadata.get("rebuild_identity") or {}
    if identity.get("controls") and not identity.get("applied"):
        restore_module_rebuild_identity(module_name)

    data = GLOBAL_RIG_STORE.get(module_name)
    if not data:
        return 0

    restored_count = 0

    for sw in data["switches"]:
        driven = sw["driven"]
        attr_name = sw["attr_name"]
        ctype = sw["constraint_type"]

        target_enum_pairs = sw.get("target_enum_pairs", [])
        if not target_enum_pairs and "targets" in sw:
            target_enum_pairs = [[t, t] for t in sw["targets"]]

        if cmds.objExists(driven):
            if _space_switch_exists_in_scene(sw):
                continue

            valid_targets = []
            valid_enum_names = []
            for t, disp in target_enum_pairs:
                if t and cmds.objExists(t):
                    valid_targets.append(t)
                    valid_enum_names.append(disp)

            if valid_targets:
                try:
                    create_space_switch(
                        driven=driven,
                        targets=valid_targets,
                        attr_name=attr_name,
                        constraint_type=ctype,
                        enum_names=valid_enum_names
                    )
                    restored_count += 1
                except Exception as e:
                    print(f"[Warning] Failed to restore space switch on {driven}: {e}")

    for con_data in data["constraints"]:
        driver = con_data["driver"]
        driven = con_data["driven"]
        ctype = con_data["constraint_type"]
        if cmds.objExists(driver) and cmds.objExists(driven):
            try:
                if _constraint_exists(driver, driven, ctype):
                    continue
                if ctype == "parentConstraint":
                    cmds.parentConstraint(driver, driven, mo=True)
                elif ctype == "orientConstraint":
                    cmds.orientConstraint(driver, driven, mo=True)
                elif ctype == "pointConstraint":
                    cmds.pointConstraint(driver, driven, mo=True)
                elif ctype == "scaleConstraint":
                    cmds.scaleConstraint(driver, driven, mo=True)
                restored_count += 1
            except Exception as e:
                print(f"[Warning] Failed to restore external constraint {ctype} from {driver} to {driven}: {e}")

    for conn in data["connections"]:
        src = conn["src"]
        dst = conn["dst"]
        src_node = src.split(".")[0]
        dst_node = dst.split(".")[0]
        if cmds.objExists(src_node) and cmds.objExists(dst_node):
            try:
                if cmds.isConnected(src, dst):
                    continue
                attr = src.split(".")[-1]
                if not cmds.attributeQuery(attr, node=src_node, exists=True):
                    cmds.addAttr(src_node, ln=attr, at="double", k=True)
                _connect_attr_once(src, dst, force=True)
                restored_count += 1
            except Exception as e:
                print(f"[Warning] Failed to restore connection from {src} to {dst}: {e}")

    # Re-insert this module's controls into space switches on other modules
    _restore_orphaned_space_switch_roles(module_name)

    return restored_count
