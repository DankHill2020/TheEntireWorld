"""Create, resize and align the control curves used in a rig."""

import re
import maya.cmds as cmds
import maya.api.OpenMaya as om
import math


def create_diamond_ctrl(name, size=1.0, normal=(0, 1, 0)):
    """
        Creates a diamond-shaped nurbsCurve control.
    :param name: ctrl_name
    :param size: local size mult
    :param normal: relative direction
    :return:
    """

    points = [
        (0, 0, size),
        (size, 0, 0),
        (0, 0, -size),
        (-size, 0, 0),
        (0, 0, size)
    ]

    ctrl = cmds.curve(
        d=1,
        p=points,
        k=list(range(len(points))),
        n=name
    )

    # Rotate if needed
    if normal != (0, 1, 0):
        cmds.xform(ctrl, ro=normal)

    return ctrl


def create_prism_ctrl(name, size=1.0, depth=0.5, normal=(0, 1, 0)):
    """
        Creates a prism-shaped nurbsCurve control.

    :param name: control name
    :param size: horizontal/vertical scale of diamond
    :param depth: prism depth along Y-axis
    :param normal: vector to orient the prism along (default Y-up)
    :return:
    """

    # Top face points (XZ plane at Y = +depth/2)
    top_y = depth / 2
    top_points = [
        (0, top_y, size),
        (size, top_y, 0),
        (0, top_y, -size),
        (-size, top_y, 0),
        (0, top_y, size)
    ]

    # Bottom face points (XZ plane at Y = -depth/2)
    bottom_y = -depth / 2
    bottom_points = [
        (0, bottom_y, size),
        (size, bottom_y, 0),
        (0, bottom_y, -size),
        (-size, bottom_y, 0),
        (0, bottom_y, size)
    ]

    # Side edges connecting top and bottom faces
    side_edges = []
    for i in range(4):  # connect corners
        side_edges.append(top_points[i])
        side_edges.append(bottom_points[i])

    points = top_points + bottom_points + side_edges

    ctrl = cmds.curve(d=1, p=points, n=name)

    # Rotate to align with normal if needed
    if normal != (0, 1, 0):
        cmds.xform(ctrl, ro=normal)

    return ctrl


def create_cube_ctrl(name, size=1.5):
    """
        Wireframe cube control
    :param name: control name
    :param size:  local size mult
    :return:
    """
    s = size * 0.5
    points = [
        [-s, -s, -s], [-s, -s, s], [-s, s, s], [-s, s, -s], [-s, -s, -s],
        [s, -s, -s], [s, -s, s], [s, s, s], [s, s, -s], [s, -s, -s],
        [-s, -s, -s], [-s, s, -s], [s, s, -s], [s, s, s],
        [-s, s, s], [-s, -s, s], [s, -s, s]
    ]
    ctrl = cmds.curve(d=1, p=points, n=name)
    cmds.makeIdentity(ctrl, a=True)

    return ctrl


def snap_ctrl_cvs_to_child(ctrl, child_joint, axis="x", flip_direction=False):
    """
    Snaps control CVs toward the child joint along a local axis.

    :param ctrl: control transform
    :param child_joint: child joint or pad
    :param axis: 'x', 'y', or 'z' (local axis to operate on)
    :param flip_direction: reverse child-facing side
    """

    axis_index = {"x": 0, "y": 1, "z": 2}[axis]

    # Get matrices
    ctrl_mtx = om.MMatrix(cmds.xform(ctrl, q=True, ws=True, m=True))
    ctrl_mtx_inv = ctrl_mtx.inverse()

    child_pos_ws = om.MPoint(*cmds.xform(child_joint, q=True, ws=True, t=True))
    child_pos_ls = child_pos_ws * ctrl_mtx_inv

    target = child_pos_ls[axis_index]

    if abs(target) < 1e-5:
        return

    direction = 1 if target > 0 else -1
    if flip_direction:
        direction *= -1

    # Gather CVs
    shapes = cmds.listRelatives(ctrl, s=True, ni=True) or []
    cvs = []
    for shape in shapes:
        if cmds.nodeType(shape) == "nurbsCurve":
            cvs.extend(cmds.ls(f"{shape}.cv[*]", fl=True))

    if not cvs:
        cmds.warning(f"No CVs found under {ctrl}")
        return

    # Snap CVs
    for cv in cvs:
        pos = cmds.pointPosition(cv, local=True)
        axis_val = pos[axis_index]

        if axis_val * direction > 0:
            delta = target - axis_val
        else:
            delta = -axis_val

        move = [0, 0, 0]
        move[axis_index] = delta

        cmds.xform(cv, relative=True, translation=move)


def create_sphere_ctrl(name, radius=1.5):
    """
    Creates a sphere-like control made of 3 rotated circles with proper shape parenting
    :param name: ctrl name
    :param radius: relative radius of sphere
    :return:
    """
    circle_transforms = []
    circle_shapes = []

    axes = [(1, 0, 0), (0, 1, 0), (0, 0, 1)]

    for i, axis in enumerate(axes):
        c = cmds.circle(
            n=f"{name}_shape{i}_grp",
            ch=True,
            normal=axis,
            radius=radius
        )[0]

        shapes = cmds.listRelatives(c, s=True, f=True)
        circle_shapes.extend(shapes)

        circle_transforms.append(c)

    # create a main parent for the control
    ctrl = cmds.group(em=True, n=name)

    # reparent shapes under main ctrl, delete old transforms
    for shape, old_tr in zip(circle_shapes, circle_transforms):
        cmds.parent(shape, ctrl, r=True, s=True)
        cmds.delete(old_tr)

    cmds.makeIdentity(ctrl, a=True)
    return ctrl


def create_bi_arrow_ctrl(name, size=1.2):
    """
    Two arrows pointing in opposite directions, rotated 90° around X-axis
    :param name: ctrl name
    :param size: relative size mult
    :return:
    """
    # Original arrow points along Z
    arrow = [
        [0, 0, size],
        [size * 0.5, 0, size * 0.5],
        [size * 0.25, 0, size * 0.5],
        [size * 0.25, 0, -size * 0.5],
        [size * 0.5, 0, -size * 0.5],
        [0, 0, -size],
        [-size * 0.5, 0, -size * 0.5],
        [-size * 0.25, 0, -size * 0.5],
        [-size * 0.25, 0, size * 0.5],
        [-size * 0.5, 0, size * 0.5],
        [0, 0, size]
    ]

    rotated_arrow = [[x, z, -y] for x, y, z in arrow]

    # Create the curve
    ctrl = cmds.curve(d=1, p=rotated_arrow, n=name)
    cmds.makeIdentity(ctrl, a=True)
    return ctrl


def snap_to_joint_matrix(jnt, node):
    """
        snaps node to the joint using world matrix
    :param jnt: joint to snap to
    :param node: node to snap
    :return:
    """
    m = cmds.xform(jnt, q=True, ws=True, m=True)
    cmds.xform(node, ws=True, m=m)


def orient_control_pad_to_world_safely(ctrl, jnt):
    """
    Safely orients the control's pad to world coordinate space without moving the joint,
    unparenting children first, resetting world rotation on the pad, recreating parent/scale
    constraints, and then reparenting the children back under the control.
    :param ctrl: ctrl
    :param jnt: jnt
    """
    if not cmds.objExists(ctrl) or not cmds.objExists(jnt):
        return

    pad = ctrl + "_pad"
    if not cmds.objExists(pad):
        parents = cmds.listRelatives(ctrl, p=True)
        pad = parents[0] if parents else None

    if not pad or not cmds.objExists(pad):
        return

    # 1. Store and unparent any children of the control to avoid moving them
    children = cmds.listRelatives(ctrl, children=True, type="transform") or []
    # Only keep DAG nodes that are not shapes
    children = [c for c in children if not cmds.objectType(c, isType="shape")]
    for c in children:
        cmds.parent(c, w=True)

    # 2. Store and delete any existing parent/scale constraints driving the joint from the control
    constraints = []
    con_nodes = cmds.listConnections(jnt, type="constraint") or []
    for con in con_nodes:
        targets = []
        if cmds.nodeType(con) == "parentConstraint":
            targets = cmds.parentConstraint(con, q=True, targetList=True) or []
        elif cmds.nodeType(con) == "scaleConstraint":
            targets = cmds.scaleConstraint(con, q=True, targetList=True) or []
        if ctrl in targets:
            constraints.append((cmds.nodeType(con), con))

    for c_type, con in constraints:
        if cmds.objExists(con):
            cmds.delete(con)

    # 3. Keep joint position but reset world rotation of the pad to world aligned
    pos = cmds.xform(jnt, q=True, ws=True, t=True)
    cmds.xform(pad, ws=True, ro=[0, 0, 0])
    cmds.xform(pad, ws=True, t=pos)

    # 4. Recreate parent and scale constraints from control to joint with maintainOffset=True
    cmds.parentConstraint(ctrl, jnt, mo=True)
    cmds.scaleConstraint(ctrl, jnt, mo=True)

    # 5. Reparent children back under the control
    for c in children:
        cmds.parent(c, ctrl)

    # 6. Rotate the control transform and freeze rotation to bake it into the shape CVs
    try:
        cmds.xform(ctrl, r=True, ro=[0, 0, 90])
        cmds.makeIdentity(ctrl, apply=True, t=False, r=True, s=False)
    except Exception as e:
        print(f"[Warning] Failed to freeze rotation on {ctrl}: {e}")


def apply_side_color_override(node):
    """
    Auto-detect side from name and apply viewport override color to the SHAPE.
    l_ -> blue (6)
    r_ -> red (13)
    center -> yellow (17)
    :param node: ctrl to edit
    :return:
    """

    # Long DAG paths and namespace prefixes must not make a side control look
    # like a center control.
    name = node.rsplit("|", 1)[-1].rsplit(":", 1)[-1].lower()

    if name.startswith("l_") or re.match(r"^(?:front|hind)_l_", name):
        color = 6
    elif name.startswith("r_") or re.match(r"^(?:front|hind)_r_", name):
        color = 13
    else:
        color = 17

    # Get shapes (works for transforms, joints, surfaces, controls)
    shapes = cmds.listRelatives(node, s=True, ni=True, f=True) or []
    for shape in shapes:
        cmds.setAttr(shape + ".overrideEnabled", 1)
        # Restored shapes can carry RGB mode from their original scene. Indexed
        # side colors are ignored until RGB mode is explicitly disabled.
        cmds.setAttr(shape + ".overrideRGBColors", 0)
        cmds.setAttr(shape + ".overrideColor", color)
        cmds.setAttr(shape + ".alwaysDrawOnTop", 1)


def get_side_prefix(name):
    """
        gets side if it exists for node
    :param name: node to check
    :return: Returns 'l', 'r', or None based on joint naming.
    """

    short = name.split("|")[-1]
    if short.startswith("l_"):
        return "l"
    if short.startswith("r_"):
        return "r"
    return None


def scale_ctrl_cvs_local(ctrl, scale=(1.0, 1.0, 1.0)):
    """
        Scales CVs of a NURBS curve or surface relative to the control's local space.

    :param ctrl: transform of the control
    :param scale: (sx, sy, sz) local scale multiplier
    :return:
    """

    shapes = cmds.listRelatives(ctrl, s=True, ni=True) or []
    if not shapes:
        cmds.warning(f"No shapes found under {ctrl}")
        return

    for shape in shapes:
        if cmds.nodeType(shape) not in ("nurbsCurve", "nurbsSurface"):
            continue

        cvs = cmds.ls(f"{shape}.cv[*]", fl=True)

        for cv in cvs:
            pos = cmds.xform(cv, q=True, os=True, t=True)

            new_pos = [pos[i] * scale[i] for i in range(3)]

            cmds.xform(cv, os=True, t=new_pos)


def rotate_ctrl_cvs_object_x(ctrl, degrees=90.0):
    """Rotate a control's shape CVs around its local X axis.

    The transform itself is not rotated, so its zero channels, constraints,
    and animation behavior remain unchanged.
    """
    marker = "tcShapeRotationX"
    schema_marker = "tcShapeRotationSchema"
    schema_is_current = (
        cmds.attributeQuery(schema_marker, node=ctrl, exists=True)
        and int(cmds.getAttr(f"{ctrl}.{schema_marker}")) >= 1
    )
    current = (
        float(cmds.getAttr(f"{ctrl}.{marker}"))
        if schema_is_current and cmds.attributeQuery(marker, node=ctrl, exists=True)
        else 0.0
    )
    delta_degrees = float(degrees) - current
    if abs(delta_degrees) <= 1.0e-8:
        if not cmds.attributeQuery(schema_marker, node=ctrl, exists=True):
            cmds.addAttr(ctrl, longName=schema_marker, attributeType="long")
        cmds.setAttr(f"{ctrl}.{schema_marker}", max(1, int(cmds.getAttr(f"{ctrl}.{schema_marker}"))))
        return
    shapes = cmds.listRelatives(ctrl, shapes=True, noIntermediate=True) or []
    radians = math.radians(delta_degrees)
    cosine = math.cos(radians)
    sine = math.sin(radians)

    for shape in shapes:
        if cmds.nodeType(shape) not in ("nurbsCurve", "nurbsSurface"):
            continue
        for cv in cmds.ls(f"{shape}.cv[*]", flatten=True) or []:
            x_value, y_value, z_value = cmds.xform(
                cv, query=True, objectSpace=True, translation=True
            )
            cmds.xform(
                cv,
                objectSpace=True,
                translation=(
                    x_value,
                    (y_value * cosine) - (z_value * sine),
                    (y_value * sine) + (z_value * cosine),
                ),
            )
    if not cmds.attributeQuery(marker, node=ctrl, exists=True):
        cmds.addAttr(ctrl, longName=marker, attributeType="double")
    cmds.setAttr(f"{ctrl}.{marker}", float(degrees))
    if not cmds.attributeQuery(schema_marker, node=ctrl, exists=True):
        cmds.addAttr(ctrl, longName=schema_marker, attributeType="long")
    cmds.setAttr(f"{ctrl}.{schema_marker}", max(1, int(cmds.getAttr(f"{ctrl}.{schema_marker}"))))


def rotate_ctrl_cvs_object_z(ctrl, degrees=90.0):
    """Rotate a control's shape CVs around local Z without rotating its transform."""
    marker = "tcShapeRotationZ"
    schema_marker = "tcShapeRotationSchema"
    schema_is_current = (
        cmds.attributeQuery(schema_marker, node=ctrl, exists=True)
        and int(cmds.getAttr(f"{ctrl}.{schema_marker}")) >= 1
    )
    current = (
        float(cmds.getAttr(f"{ctrl}.{marker}"))
        if schema_is_current and cmds.attributeQuery(marker, node=ctrl, exists=True)
        else 0.0
    )
    delta_degrees = float(degrees) - current
    if abs(delta_degrees) <= 1.0e-8:
        if not cmds.attributeQuery(schema_marker, node=ctrl, exists=True):
            cmds.addAttr(ctrl, longName=schema_marker, attributeType="long")
        cmds.setAttr(f"{ctrl}.{schema_marker}", max(2, int(cmds.getAttr(f"{ctrl}.{schema_marker}"))))
        return
    shapes = cmds.listRelatives(ctrl, shapes=True, noIntermediate=True) or []
    radians = math.radians(delta_degrees)
    cosine = math.cos(radians)
    sine = math.sin(radians)
    for shape in shapes:
        if cmds.nodeType(shape) not in ("nurbsCurve", "nurbsSurface"):
            continue
        for cv in cmds.ls(f"{shape}.cv[*]", flatten=True) or []:
            x_value, y_value, z_value = cmds.xform(
                cv, query=True, objectSpace=True, translation=True
            )
            cmds.xform(
                cv, objectSpace=True,
                translation=(
                    (x_value * cosine) - (y_value * sine),
                    (x_value * sine) + (y_value * cosine),
                    z_value,
                ),
            )
    if not cmds.attributeQuery(marker, node=ctrl, exists=True):
        cmds.addAttr(ctrl, longName=marker, attributeType="double")
    cmds.setAttr(f"{ctrl}.{marker}", float(degrees))
    if not cmds.attributeQuery(schema_marker, node=ctrl, exists=True):
        cmds.addAttr(ctrl, longName=schema_marker, attributeType="long")
    # Schema 2 adds the local-Z CV orientation field used by spine arrows.
    cmds.setAttr(f"{ctrl}.{schema_marker}", 2)


def rotate_ctrl_cvs_object_y(ctrl, degrees=90.0):
    """Rotate a control's shape CVs around local Y without rotating its transform."""
    marker = "tcShapeRotationY"
    schema_marker = "tcShapeRotationSchema"
    schema_is_current = (
        cmds.attributeQuery(schema_marker, node=ctrl, exists=True)
        and int(cmds.getAttr(f"{ctrl}.{schema_marker}")) >= 1
    )
    current = (
        float(cmds.getAttr(f"{ctrl}.{marker}"))
        if schema_is_current and cmds.attributeQuery(marker, node=ctrl, exists=True)
        else 0.0
    )
    delta_degrees = float(degrees) - current
    if abs(delta_degrees) <= 1.0e-8:
        if not cmds.attributeQuery(schema_marker, node=ctrl, exists=True):
            cmds.addAttr(ctrl, longName=schema_marker, attributeType="long")
        cmds.setAttr(f"{ctrl}.{schema_marker}", max(1, int(cmds.getAttr(f"{ctrl}.{schema_marker}"))))
        return
    shapes = cmds.listRelatives(ctrl, shapes=True, noIntermediate=True) or []
    radians = math.radians(delta_degrees)
    cosine = math.cos(radians)
    sine = math.sin(radians)

    for shape in shapes:
        if cmds.nodeType(shape) not in ("nurbsCurve", "nurbsSurface"):
            continue
        for cv in cmds.ls(f"{shape}.cv[*]", flatten=True) or []:
            x_value, y_value, z_value = cmds.xform(
                cv, query=True, objectSpace=True, translation=True
            )
            cmds.xform(
                cv,
                objectSpace=True,
                translation=(
                    (x_value * cosine) + (z_value * sine),
                    y_value,
                    (-x_value * sine) + (z_value * cosine),
                ),
            )
    if not cmds.attributeQuery(marker, node=ctrl, exists=True):
        cmds.addAttr(ctrl, longName=marker, attributeType="double")
    cmds.setAttr(f"{ctrl}.{marker}", float(degrees))
    if not cmds.attributeQuery(schema_marker, node=ctrl, exists=True):
        cmds.addAttr(ctrl, longName=schema_marker, attributeType="long")
    cmds.setAttr(f"{ctrl}.{schema_marker}", max(1, int(cmds.getAttr(f"{ctrl}.{schema_marker}"))))


def get_region_size_from_joints(joints):
    """
        Returns average spatial size of a joint region.
        Useful for auto-scaling controls (mouth, eyelids, brows).
    :param joints: list of joints
    :return: Average of results
    """

    if not joints:
        return 1.0

    positions = [
        cmds.xform(j, q=True, ws=True, t=True)
        for j in joints
    ]

    min_x = min(p[0] for p in positions)
    max_x = max(p[0] for p in positions)
    min_y = min(p[1] for p in positions)
    max_y = max(p[1] for p in positions)
    min_z = min(p[2] for p in positions)
    max_z = max(p[2] for p in positions)

    size_x = max_x - min_x
    size_y = max_y - min_y
    size_z = max_z - min_z

    return (size_x + size_y + size_z) / 30


def scale_ctrl_to_region(
        ctrl,
        region_joints,
        base_size=1.0,
        multiplier=1.0
):
    """
        Scales control CVs based on the size of a joint region.

    :param ctrl: ctrl to scale
    :param region_joints: list of joints
    :param base_size: reference size (tweak once per rig)
    :param multiplier: artistic tuning knob
    :return:
    """

    region_size = get_region_size_from_joints(region_joints)

    if base_size <= 0:
        base_size = 1.0

    scale_factor = (region_size * base_size) / multiplier

    scale_ctrl_cvs_local(
        ctrl,
        (scale_factor, scale_factor, scale_factor)
    )


def offset_pv_pad(pad, side, amount=5.0):
    """

    :param pad: pad to offset
    :param side: side of ctrl
    :param amount: offset amount
    :return:
    """
    if not pad or not side:
        return

    z_offset = amount if side == "r" else -amount
    cmds.move(0, 0, z_offset, pad, r=True, os=True)


def position_finger_pv_above_knuckle(pad, knuckle_joint, distance=5.0):
    """Place a finger PV above the knuckle on its signed local-Z axis.

    The project finger frame has local Y pointing sideways. Local Z is the
    knuckle-up axis; choose its sign against scene up so mirrored hands both
    place the PV above rather than below the digit.
    """
    knuckle_position = om.MVector(*cmds.xform(
        knuckle_joint, query=True, worldSpace=True, translation=True
    ))
    knuckle_matrix = cmds.xform(
        knuckle_joint, query=True, worldSpace=True, matrix=True
    )
    knuckle_up_axis = om.MVector(*knuckle_matrix[8:11])
    if knuckle_up_axis.length() <= 1.0e-8:
        knuckle_up_axis = om.MVector(0.0, 1.0, 0.0)
    knuckle_up_axis.normalize()
    if knuckle_up_axis * om.MVector(0.0, 1.0, 0.0) < 0.0:
        knuckle_up_axis *= -1.0
    position = knuckle_position + knuckle_up_axis * float(distance)
    cmds.xform(
        pad,
        worldSpace=True,
        translation=(position.x, position.y, position.z),
        rotation=(0.0, 0.0, 0.0),
    )
    return (position.x, position.y, position.z)
