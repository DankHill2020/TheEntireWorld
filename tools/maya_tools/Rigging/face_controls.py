"""Build eyebrow controls, rename their pads and constrain secondary face controls."""

from __future__ import annotations
from maya_tools.Rigging.create_rig_core import (
    cmds,
    _joint_control_base,
    constrain_controls_to_two_parents,
    create_joint_controls,
    rotate_ctrl_cvs_object_y,
    scale_ctrl_cvs_local,
)


def create_brow_main_setup(side, root_parent='head1_ctrl'):
    """
        Creates the main eyebrows setup, snapping it to the middle brow control.
    :param side: Left or right side (l/r)
    :param root_parent: Parent control node name
    :return: dict
    """

    return _create_brow_main(side, root_parent, _standard_brow_bases(side))


def _standard_brow_bases(side):
    return [f"{side}_brow{i}" for i in range(1, 6)]


def _create_brow_main(side, root_parent, bases):
    if not side:
        cmds.error("A side value is required.")

    snap_target = bases[len(bases) // 2] + "_ctrl"
    brow_main = side + "_brow_main"

    if not cmds.objExists(snap_target):
        cmds.error("Snap target does not exist: {0}".format(snap_target))

    if not cmds.objExists(root_parent):
        cmds.error("Root parent does not exist: {0}".format(root_parent))

    # Create transform if it does not already exist
    if cmds.objExists(brow_main):
        brow_main_transform = brow_main
    else:
        brow_main_transform = cmds.createNode("transform", name=brow_main)

    # Snap to the middle control of the ordered HIK chain.
    tmp_constraint = cmds.parentConstraint(snap_target, brow_main_transform, mo=False)
    if tmp_constraint:
        cmds.delete(tmp_constraint)

    # Create control setup
    ctrl_data = create_joint_controls(
        [brow_main_transform],
        control_shape="circle_z",
        root_parent=root_parent,
        sub_ctrls=False,
        keep_constraint=False
    )

    if not ctrl_data or "ctrl" not in ctrl_data[0]:
        cmds.error("create_joint_controls did not return expected ctrl_data.")

    main_ctrl = ctrl_data[0]["ctrl"]

    # Scale cvs
    scale_ctrl_cvs_local(main_ctrl, [3, 3, 3])
    rotate_ctrl_cvs_object_y(main_ctrl, 90.0)

    driver_pads = [base + "_driver_pad" for base in bases]
    child_nodes = driver_pads + [base + "_ctrl_pad" for base in bases]
    existing_children = [node for node in child_nodes if cmds.objExists(node)]
    missing_children = [node for node in child_nodes if node not in existing_children]
    if missing_children:
        cmds.warning(
            "Some brow nodes were not found and were skipped: {0}".format(", ".join(missing_children))
        )
    if existing_children:
        cmds.parent(existing_children, main_ctrl)
        for driver_pad in driver_pads:
            if driver_pad in existing_children:
                cmds.setAttr(driver_pad + ".visibility", 0)

    # brow_main is only a snap target used to place the real control hierarchy.
    # Leaving it in world creates an inert top-level scaffold node.
    if cmds.objExists(brow_main_transform):
        cmds.delete(brow_main_transform)

    return {
        "group": "",
        "ctrl_data": ctrl_data,
        "parent_target": main_ctrl
    }


def _safe_rename_hierarchy_tokens(root_node, replacements, delete_shapes_on_driver=True):
    """
        Rename an entire hierarchy by applying ordered token replacements to every node name, leaf-to-root.
    :param root_node: Root transform of hierarchy
    :param replacements: Ordered string replacements list of tuples
    :param delete_shapes_on_driver: Delete shapes under transforms containing 'driver'
    :return: dict
    """
    if not cmds.objExists(root_node):
        cmds.warning("Node does not exist, skipping: {0}".format(root_node))
        return {}

    # Gather all descendants + root as long names
    hierarchy = cmds.listRelatives(root_node, ad=True, fullPath=True) or []
    hierarchy.append(cmds.ls(root_node, long=True)[0])

    # Deepest first so parent renames do not invalidate child paths
    hierarchy.sort(key=lambda x: x.count("|"), reverse=True)

    rename_map = {}

    for old_long in hierarchy:
        if not cmds.objExists(old_long):
            continue

        short_name = old_long.split("|")[-1]
        new_name = short_name

        for old, new in replacements:
            new_name = new_name.replace(old, new)

        current_long = cmds.ls(old_long, long=True)
        if not current_long:
            continue
        current_long = current_long[0]

        final_name = current_long.split("|")[-1]

        if new_name != final_name:
            renamed = cmds.rename(current_long, new_name)
            rename_map[old_long] = renamed
            final_name = renamed
        else:
            rename_map[old_long] = final_name

        # Delete shapes for transforms renamed to driver
        if delete_shapes_on_driver and "driver" in final_name:
            current_long_after = cmds.ls(final_name, long=True) or cmds.ls(rename_map[old_long], long=True)
            if current_long_after:
                current_long_after = current_long_after[0]
                if cmds.nodeType(current_long_after) == "transform":
                    shapes = cmds.listRelatives(current_long_after, shapes=True, fullPath=True) or []
                    if shapes:
                        cmds.delete(shapes)

    return rename_map


def rename_brow_pad_hierarchies(side):
    """
    Rename these hierarchies for the given side:

    1. side_browX_ctrl_pad      -> side_browX_driver_pad
       and rename entire hierarchy ctrl -> driver

    2. side_browX_main_ctrl_pad -> side_browX_ctrl_pad
       and rename entire hierarchy main_ctrl -> ctrl

    Also deletes shapes on nodes renamed to 'driver'.

    Args:
        side (str): 'l' or 'r'

    Returns:
        dict: {
            "ctrl_to_driver": {pad_name: rename_map, ...},
            "main_ctrl_to_ctrl": {pad_name: rename_map, ...}
        }
    :param side: side
    :return: result
    """
    return _rename_brow_pads(_standard_brow_bases(side))


def _rename_brow_pads(bases):
    results = {
        "ctrl_to_driver": {},
        "main_ctrl_to_ctrl": {}
    }

    # Pass 1:
    # side_brow1_ctrl_pad -> side_brow1_driver_pad
    # hierarchy token rename: ctrl -> driver
    for base in bases:
        pad = base + "_ctrl_pad"
        if cmds.objExists(pad):
            results["ctrl_to_driver"][pad] = _safe_rename_hierarchy_tokens(
                pad,
                replacements=[(base + "_ctrl", base + "_driver")],
                delete_shapes_on_driver=True
            )

    for base in bases:
        pad = base + "_main_ctrl_pad"
        if cmds.objExists(pad):
            results["main_ctrl_to_ctrl"][pad] = _safe_rename_hierarchy_tokens(
                pad,
                replacements=[(base + "_main_ctrl", base + "_ctrl")],
                delete_shapes_on_driver=False
            )

    return results


def setup_secondary_face_constraints(face_joint_map=None, head_ctrl=None):
    """
        Setup secondary face constraints.
    :param face_joint_map: mapping for face joint map
    :param head_ctrl: head ctrl
    :return:
    """
    head_ctrl = head_ctrl or "head1_ctrl"

    l_co = "l_lip_corner1"
    r_co = "r_lip_corner1"

    if face_joint_map:
        l_co = face_joint_map.get("LeftLipCorner", {}).get("joint") or l_co
        r_co = face_joint_map.get("RightLipCorner", {}).get("joint") or r_co

    for side in ["l", "r"]:
        corner_base = l_co if side == "l" else r_co
        corner_ctrl = _joint_control_base(corner_base) + "_main_ctrl"

        cheek_pad = f"{side}_inner_cheek_smile_ctrl_pad"
        if cmds.objExists(head_ctrl) and cmds.objExists(corner_ctrl) and cmds.objExists(cheek_pad):
            safe_constrain_two_parents(
                [cheek_pad],
                head_ctrl,
                corner_ctrl,
                parent1_value=0.5,
                parent2_value=3.0,
                maintain_offset=True
            )

        brow_main = f"{side}_brow_main_ctrl"
        if not cmds.objExists(head_ctrl) or not cmds.objExists(brow_main):
            continue
        # Follow only pads owned by this brow, even on a partially mapped face.
        pads = cmds.listRelatives(brow_main, children=True, type="transform") or []
        for index, head_weight, brow_weight in ((5, 0.6666, 0.3333), (4, 0.3333, 0.6666)):
            pad = f"{side}_brow{index}_ctrl_pad"
            if pad in pads:
                safe_constrain_two_parents(
                    [pad], head_ctrl, brow_main,
                    parent1_value=head_weight,
                    parent2_value=brow_weight,
                    maintain_offset=True
                )


def safe_constrain_two_parents(controls, parent1, parent2, **kwargs):
    """
        Safe constrain two parents.
    :param controls: list of controls
    :param parent1: parent1
    :param parent2: parent2
    :param kwargs: list of kwargs
    :return:
    """
    existing_ctrls = [c for c in controls if cmds.objExists(c)]
    if existing_ctrls and cmds.objExists(parent1) and cmds.objExists(parent2):
        try:
            constrain_controls_to_two_parents(existing_ctrls, parent1, parent2, **kwargs)
        except Exception as e:
            print(f"[Warning] Failed to constrain {existing_ctrls} to {parent1} and {parent2}: {e}")
