"""Store and restore control curve CVs on the rig module store."""

import json

import maya.cmds as cmds

from maya_tools.Rigging.control_shapes import (
    rotate_ctrl_cvs_object_x,
    rotate_ctrl_cvs_object_y,
    rotate_ctrl_cvs_object_z,
)


MODULE_STORE_NODE = "rig_module_store"


def get_ctrl_shape_cvs(ctrl):
    """
        Gets ctrl shape cvs.
    :param ctrl: ctrl
    :return: result
    """
    data = {}

    shapes = cmds.listRelatives(ctrl, s=True, ni=True, fullPath=True) or []
    for shape in shapes:
        if cmds.nodeType(shape) != "nurbsCurve":
            continue

        short_shape = shape.split("|")[-1]
        cvs = cmds.ls(f"{shape}.cv[*]", fl=True) or []

        data[short_shape] = [
            cmds.xform(cv, q=True, os=True, t=True)
            for cv in cvs
        ]

    return data


def store_all_control_cv_positions(store_node=MODULE_STORE_NODE):
    """
        Store all control cv positions.
    :param store_node: store node
    :return: result
    """
    if not cmds.objExists(store_node):
        store_node = cmds.createNode("network", name=store_node)

    attr = "controlCvPositions"
    if not cmds.attributeQuery(attr, node=store_node, exists=True):
        cmds.addAttr(store_node, ln=attr, dt="string")
    rotation_attr = "controlCvShapeRotations"
    if not cmds.attributeQuery(rotation_attr, node=store_node, exists=True):
        cmds.addAttr(store_node, ln=rotation_attr, dt="string")

    ctrls = cmds.ls("*_ctrl", type="transform") or []
    data = {}
    rotations = {}

    for ctrl in ctrls:
        cv_data = get_ctrl_shape_cvs(ctrl)
        if cv_data:
            data[ctrl] = cv_data
            schema = (
                int(cmds.getAttr(f"{ctrl}.tcShapeRotationSchema"))
                if cmds.attributeQuery(
                    "tcShapeRotationSchema", node=ctrl, exists=True
                )
                else 0
            )
            # Markers from older builds could survive even after the UI's CV
            # restore replaced their geometry. Only schema-validated markers
            # describe the actual stored CV orientation.
            rotations[ctrl] = {
                "schema": schema,
                "x": (
                    float(cmds.getAttr(f"{ctrl}.tcShapeRotationX"))
                    if schema >= 1 and cmds.attributeQuery(
                        "tcShapeRotationX", node=ctrl, exists=True
                    )
                    else 0.0
                ),
                "y": (
                    float(cmds.getAttr(f"{ctrl}.tcShapeRotationY"))
                    if schema >= 1 and cmds.attributeQuery(
                        "tcShapeRotationY", node=ctrl, exists=True
                    )
                    else 0.0
                ),
                "z": (
                    float(cmds.getAttr(f"{ctrl}.tcShapeRotationZ"))
                    if schema >= 2 and cmds.attributeQuery(
                        "tcShapeRotationZ", node=ctrl, exists=True
                    )
                    else 0.0
                ),
            }

    cmds.setAttr(f"{store_node}.{attr}", json.dumps(data), type="string")
    cmds.setAttr(
        f"{store_node}.{rotation_attr}", json.dumps(rotations), type="string"
    )
    print(f"[CV Store] Stored CVs for {len(data)} controls.")
    return data


def restore_all_control_cv_positions(store_node=MODULE_STORE_NODE):
    """
        Restore all control cv positions.
    :param store_node: store node
    :return: result
    """
    attr = f"{store_node}.controlCvPositions"

    if not cmds.objExists(attr):
        print("[CV Restore] No stored control CV data found.")
        return {}

    raw = cmds.getAttr(attr)
    if not raw:
        return {}

    data = json.loads(raw)
    rotation_attr = f"{store_node}.controlCvShapeRotations"
    rotation_data = {}
    if cmds.objExists(rotation_attr):
        rotation_raw = cmds.getAttr(rotation_attr)
        if rotation_raw:
            rotation_data = json.loads(rotation_raw)
    restored = {}

    for ctrl, shape_map in data.items():
        if not cmds.objExists(ctrl):
            continue

        desired_schema = (
            int(cmds.getAttr(f"{ctrl}.tcShapeRotationSchema"))
            if cmds.attributeQuery("tcShapeRotationSchema", node=ctrl, exists=True)
            else 0
        )
        desired_x = (
            float(cmds.getAttr(f"{ctrl}.tcShapeRotationX"))
            if desired_schema >= 1
            and cmds.attributeQuery("tcShapeRotationX", node=ctrl, exists=True)
            else 0.0
        )
        desired_y = (
            float(cmds.getAttr(f"{ctrl}.tcShapeRotationY"))
            if desired_schema >= 1
            and cmds.attributeQuery("tcShapeRotationY", node=ctrl, exists=True)
            else 0.0
        )
        desired_z = (
            float(cmds.getAttr(f"{ctrl}.tcShapeRotationZ"))
            if desired_schema >= 2
            and cmds.attributeQuery("tcShapeRotationZ", node=ctrl, exists=True)
            else 0.0
        )

        shapes = cmds.listRelatives(ctrl, s=True, ni=True, fullPath=True) or []
        current_shapes = {
            s.split("|")[-1]: s
            for s in shapes
            if cmds.nodeType(s) == "nurbsCurve"
        }

        for shape_name, positions in shape_map.items():
            shape = current_shapes.get(shape_name)

            # fallback if rebuilt shape has different numbered suffix
            if not shape and len(current_shapes) == 1:
                shape = list(current_shapes.values())[0]

            if not shape:
                continue

            cvs = cmds.ls(f"{shape}.cv[*]", fl=True) or []
            if len(cvs) != len(positions):
                continue

            for cv, pos in zip(cvs, positions):
                cmds.xform(cv, os=True, t=pos)

            restored.setdefault(ctrl, []).append(shape_name)

        if ctrl not in restored:
            continue

        stored_rotation = rotation_data.get(ctrl) or {}
        stored_schema = int(stored_rotation.get("schema", 0))
        stored_x = float(stored_rotation.get("x", 0.0)) if stored_schema >= 1 else 0.0
        stored_y = float(stored_rotation.get("y", 0.0)) if stored_schema >= 1 else 0.0
        stored_z = float(stored_rotation.get("z", 0.0)) if stored_schema >= 2 else 0.0
        for marker, value in (
            ("tcShapeRotationX", stored_x),
            ("tcShapeRotationY", stored_y),
            ("tcShapeRotationZ", stored_z),
        ):
            if not cmds.attributeQuery(marker, node=ctrl, exists=True):
                cmds.addAttr(ctrl, longName=marker, attributeType="double")
            cmds.setAttr(f"{ctrl}.{marker}", value)
        if not cmds.attributeQuery(
            "tcShapeRotationSchema", node=ctrl, exists=True
        ):
            cmds.addAttr(
                ctrl, longName="tcShapeRotationSchema", attributeType="long"
            )
        cmds.setAttr(f"{ctrl}.tcShapeRotationSchema", stored_schema)

        # Reapply any newer build-standard orientation after restoring the
        # artist's saved CV shape, so rebuilds preserve animator-facing axes.
        if abs(desired_x - stored_x) > 1.0e-8:
            rotate_ctrl_cvs_object_x(ctrl, desired_x)
        if abs(desired_y - stored_y) > 1.0e-8:
            rotate_ctrl_cvs_object_y(ctrl, desired_y)
        if abs(desired_z - stored_z) > 1.0e-8:
            rotate_ctrl_cvs_object_z(ctrl, desired_z)

    return restored
