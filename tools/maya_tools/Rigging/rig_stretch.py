"""Build stretch networks and preserve limb volume as joint distances change."""

import re
import maya.cmds as cmds
import maya.api.OpenMaya as om
import math

from .rig_connections import (
    _connect_attr_once,
)


def _stretch_node_name(node):
    """Return a short Maya-safe token for stretch helper-node names."""
    short_name = node.split("|")[-1].replace(":", "_")
    return re.sub(r"[^A-Za-z0-9_]", "_", short_name)


def _ensure_stretch_attr(control, attr_name="stretch"):
    """Create and return a keyable 0-1 stretch blend on ``control``."""
    if not control or not cmds.objExists(control):
        return None
    plug = f"{control}.{attr_name}"
    if not cmds.attributeQuery(attr_name, node=control, exists=True):
        cmds.addAttr(
            control,
            longName=attr_name,
            niceName="Volume Stretch" if attr_name == "volumeStretch" else "Stretch",
            attributeType="float",
            minValue=0.0,
            maxValue=1.0,
            defaultValue=0.0,
            keyable=True,
        )
    else:
        cmds.setAttr(plug, edit=True, keyable=True)
    return plug


def _create_volume_stretch_network(
        prefix,
        ratio_attr,
        volume_attr,
        driven_node,
        length_axis,
):
    """Preserve approximate volume by scaling axes perpendicular to length.

    Constant volume requires cross-sectional area to change by the inverse of
    the length ratio. Applying ``ratio ** -0.5`` to both perpendicular axes
    produces that area change. ``volume_attr`` blends the compensation from
    one (off) to the constant-volume result (on).
    """
    token = _stretch_node_name(prefix)
    clamp = cmds.createNode("clamp", name=f"{token}_volume_ratio_clamp")
    power = cmds.createNode("multiplyDivide", name=f"{token}_volume_power_md")
    blend = cmds.createNode("blendColors", name=f"{token}_volume_blend")

    cmds.setAttr(f"{clamp}.minR", 0.0001)
    cmds.setAttr(f"{clamp}.maxR", 10000.0)
    _connect_attr_once(ratio_attr, f"{clamp}.inputR", force=True)
    cmds.setAttr(f"{power}.operation", 3)
    _connect_attr_once(f"{clamp}.outputR", f"{power}.input1X", force=True)
    cmds.setAttr(f"{power}.input2X", -0.5)

    _connect_attr_once(f"{power}.outputX", f"{blend}.color1R", force=True)
    cmds.setAttr(f"{blend}.color2R", 1.0)
    _connect_attr_once(volume_attr, f"{blend}.blender", force=True)
    for axis in "XYZ":
        if axis != length_axis.upper():
            _connect_attr_once(
                f"{blend}.outputR", f"{driven_node}.scale{axis}", force=True
            )
    return [clamp, power, blend]


def _joint_segment_axis(joint):
    """Return the dominant local translate axis and its signed rest value."""
    values = cmds.getAttr(f"{joint}.translate")[0]
    axis_index = max(range(3), key=lambda index: abs(values[index]))
    return "XYZ"[axis_index], float(values[axis_index])


def _isolate_joint_from_parent_volume_scale(joint):
    """Prevent a rigid extremity joint from inheriting limb volume scaling."""
    if (
        not joint
        or not cmds.objExists(joint)
        or cmds.nodeType(joint) != "joint"
        or not cmds.attributeQuery(
            "segmentScaleCompensate", node=joint, exists=True
        )
    ):
        return False

    cmds.setAttr(f"{joint}.segmentScaleCompensate", True)
    parents = cmds.listRelatives(
        joint, parent=True, type="joint", fullPath=True
    ) or []
    if parents and cmds.objExists(f"{joint}.inverseScale"):
        _connect_attr_once(
            f"{parents[0]}.scale",
            f"{joint}.inverseScale",
            force=True,
        )
    return True


def _drive_fleshy_twist_joints_volume_scale(
        segment_joints,
        segment_length_axes,
        volume_scale_outputs,
):
    """Drive skinning twist influences with their segment's transverse scale."""
    updated = []
    count = min(len(segment_joints), len(segment_length_axes), len(volume_scale_outputs))
    for index, segment_joint in enumerate(segment_joints[:count]):
        if not segment_joint or not cmds.objExists(segment_joint):
            continue
        segment_name = segment_joint.split("|")[-1].split(":")[-1].lower()
        if not any(token in segment_name for token in ("upperarm", "lowerarm", "thigh", "knee")):
            continue
        scale_output = volume_scale_outputs[index]
        if not cmds.objExists(scale_output):
            continue
        length_axis = segment_length_axes[index].upper()
        children = cmds.listRelatives(
            segment_joint, children=True, type="joint", fullPath=True
        ) or []
        for child in children:
            child_name = child.split("|")[-1].split(":")[-1].lower()
            if "twist" not in child_name or not cmds.attributeQuery(
                "segmentScaleCompensate", node=child, exists=True
            ):
                continue
            _isolate_joint_from_parent_volume_scale(child)
            for axis in "XYZ":
                if axis != length_axis:
                    _connect_attr_once(scale_output, f"{child}.scale{axis}", force=True)
            updated.append(child)
    return updated


def _create_stretch_ratio_network(
        prefix,
        current_distance_attr,
        rest_length,
        stretch_attr,
        scale_reference=None,
        rest_length_attr=None,
        minimum_ratio=None,
):
    """Create a scale-aware stretch/compression ratio and return its output."""
    created_nodes = []
    token = _stretch_node_name(prefix)

    rest_distance_attr = rest_length_attr
    if not rest_distance_attr:
        rest_scaled = cmds.createNode("multiplyDivide", name=f"{token}_stretch_restScale_md")
        created_nodes.append(rest_scaled)
        cmds.setAttr(f"{rest_scaled}.operation", 1)
        cmds.setAttr(f"{rest_scaled}.input1X", max(float(rest_length), 0.0001))

        if scale_reference and cmds.objExists(scale_reference):
            scale_decompose = cmds.createNode("decomposeMatrix", name=f"{token}_stretch_scale_dcm")
            created_nodes.append(scale_decompose)
            _connect_attr_once(
                f"{scale_reference}.worldMatrix[0]",
                f"{scale_decompose}.inputMatrix",
                force=True,
            )
            _connect_attr_once(
                f"{scale_decompose}.outputScaleX",
                f"{rest_scaled}.input2X",
                force=True,
            )
        else:
            cmds.setAttr(f"{rest_scaled}.input2X", 1.0)
        rest_distance_attr = f"{rest_scaled}.outputX"

    ratio = cmds.createNode("multiplyDivide", name=f"{token}_stretch_ratio_md")
    created_nodes.append(ratio)
    cmds.setAttr(f"{ratio}.operation", 2)
    _connect_attr_once(current_distance_attr, f"{ratio}.input1X", force=True)
    _connect_attr_once(rest_distance_attr, f"{ratio}.input2X", force=True)

    ratio_output = f"{ratio}.outputX"
    if minimum_ratio is not None:
        ratio_clamp = cmds.createNode("clamp", name=f"{token}_stretch_ratio_clamp")
        created_nodes.append(ratio_clamp)
        cmds.setAttr(f"{ratio_clamp}.minR", float(minimum_ratio))
        cmds.setAttr(f"{ratio_clamp}.maxR", 10000.0)
        _connect_attr_once(ratio_output, f"{ratio_clamp}.inputR", force=True)
        ratio_output = f"{ratio_clamp}.outputR"

    blend = cmds.createNode("blendColors", name=f"{token}_stretch_blend")
    created_nodes.append(blend)
    # blendColors computes color1 * blender + color2 * (1 - blender).
    cmds.setAttr(f"{blend}.color2R", 1.0)
    # Feed the measured ratio directly into the enabled side of the blend.
    # Ratios above one extend the chain and ratios below one compress it.
    _connect_attr_once(ratio_output, f"{blend}.color1R", force=True)
    _connect_attr_once(stretch_attr, f"{blend}.blender", force=True)

    return f"{blend}.outputR", created_nodes


def _create_distance_dimension(prefix, start_position, end_position, start_parent=None, end_parent=None,
                               distance_group=None):
    """Create a hidden distanceDimension and return all nodes it owns."""
    token = _stretch_node_name(prefix)
    distance_group = distance_group or _ensure_distance_nodes_group()
    transform = cmds.createNode("transform", name=f"{token}_dim", parent=distance_group)
    shape = cmds.createNode("distanceDimShape", name=f"{token}_dimShape", parent=transform)
    locator_nodes = []
    for role, plug, position, parent in (
        ("start", "startPoint", start_position, start_parent),
        ("end", "endPoint", end_position, end_parent),
    ):
        locator = cmds.spaceLocator(name=f"{token}_{role}_loc")[0]
        cmds.xform(locator, worldSpace=True, translation=position)
        if parent and cmds.objExists(parent):
            cmds.parent(locator, parent, absolute=True)
        else:
            cmds.parent(locator, distance_group, absolute=True)
        locator_shape = (cmds.listRelatives(
            locator,
            shapes=True,
            noIntermediate=True,
            fullPath=True,
        ) or [None])[0]
        if not locator_shape:
            raise RuntimeError(f"Could not create the {role} locator for {shape}.")
        _connect_attr_once(f"{locator_shape}.worldPosition[0]", f"{shape}.{plug}", force=True)
        cmds.setAttr(f"{locator}.visibility", 0)
        locator_nodes.append(locator)

    cmds.setAttr(f"{transform}.visibility", 0)
    return {
        "shape": shape,
        "transform": transform,
        "locators": locator_nodes,
        "nodes": [transform] + locator_nodes,
    }


def _ensure_distance_nodes_group():
    """Return the hidden ``Do_Not_Touch|distance_nodes`` DAG group."""
    dnt_matches = cmds.ls("Do_Not_Touch", type="transform", long=True) or []
    if dnt_matches:
        dnt = dnt_matches[0]
    else:
        dnt = cmds.group(empty=True, name="Do_Not_Touch")

    children = cmds.listRelatives(dnt, children=True, type="transform", fullPath=True) or []
    distance_group = next(
        (child for child in children if child.rsplit("|", 1)[-1] == "distance_nodes"),
        None,
    )
    if distance_group is None:
        distance_group = cmds.group(empty=True, name="distance_nodes", parent=dnt)

    distance_group_long = (cmds.ls(distance_group, long=True) or [distance_group])[0]
    for shape in cmds.ls(type="distanceDimShape", long=True) or []:
        transforms = cmds.listRelatives(shape, parent=True, fullPath=True) or []
        if not transforms:
            continue
        transform = transforms[0]
        parents = cmds.listRelatives(transform, parent=True, fullPath=True) or []
        if not parents or parents[0] != distance_group_long:
            cmds.parent(transform, distance_group_long, absolute=True)

    cmds.setAttr(f"{dnt}.visibility", 0)
    cmds.setAttr(f"{distance_group_long}.visibility", 0)
    return distance_group_long


def _curve_world_up_vector(curve_shape):
    """Return a stable world-space normal for motion paths on a curve.

    Closed facial loops are especially prone to a single motionPath roll when
    Maya has to infer an up vector. A Newell-style normal computed from the
    curve CVs gives every sample the same reference frame. The fallback also
    deliberately chooses the world axis least parallel to the first tangent.
    """
    selection = om.MSelectionList()
    selection.add(curve_shape)
    curve_path = selection.getDagPath(0)
    curve_fn = om.MFnNurbsCurve(curve_path)
    points = list(curve_fn.cvPositions(om.MSpace.kWorld))

    normal = om.MVector()
    if len(points) > 2:
        center = om.MPoint()
        for point in points:
            center += om.MVector(point)
        center /= float(len(points))
        offsets = [om.MVector(point - center) for point in points]
        for current, following in zip(offsets, offsets[1:] + offsets[:1]):
            normal += current ^ following

    if normal.length() <= 1.0e-8:
        parameter = curve_fn.knotDomain[0]
        tangent = curve_fn.tangent(parameter, om.MSpace.kWorld)
        tangent.normalize()
        candidates = (
            om.MVector(1.0, 0.0, 0.0),
            om.MVector(0.0, 1.0, 0.0),
            om.MVector(0.0, 0.0, 1.0),
        )
        normal = min(candidates, key=lambda axis: abs(tangent * axis))

    normal.normalize()
    return normal.x, normal.y, normal.z


def create_joints_along_curve(curve, joint_count=5, keep_attached=True, name_prefix=None):
    """Create evenly spaced independent joints along a NURBS curve.

    When ``keep_attached`` is true, each joint is placed below a transform
    driven by its own fraction-mode motionPath node. Otherwise the evaluated
    world transforms are baked onto the joints and all helper nodes are
    removed.
    """
    joint_count = int(joint_count)
    if joint_count < 1:
        raise ValueError("Joint count must be at least 1.")

    matches = cmds.ls(curve, long=True) or []
    if not matches:
        raise ValueError(f"Curve does not exist: {curve}")
    curve_node = matches[0]
    if cmds.nodeType(curve_node) == "nurbsCurve":
        curve_shape = curve_node
        curve_transform = (cmds.listRelatives(curve_shape, parent=True, fullPath=True) or [None])[0]
    else:
        curve_transform = curve_node
        curve_shapes = cmds.listRelatives(
            curve_transform,
            shapes=True,
            noIntermediate=True,
            type="nurbsCurve",
            fullPath=True,
        ) or []
        curve_shape = curve_shapes[0] if curve_shapes else None
    if not curve_shape or not curve_transform:
        raise ValueError(f"Selected object is not a NURBS curve: {curve}")

    leaf = curve_transform.rsplit("|", 1)[-1].split(":")[-1]
    prefix = _stretch_node_name(name_prefix or leaf.removesuffix("_crv") or "curve")
    form = int(cmds.getAttr(f"{curve_shape}.form"))
    closed = form in (1, 2)
    denominator = joint_count if closed else max(1, joint_count - 1)
    fractions = [index / float(denominator) for index in range(joint_count)]
    world_up = _curve_world_up_vector(curve_shape)

    root_group = cmds.group(empty=True, name=f"{prefix}_path_joints_grp")
    joints = []
    pads = []
    motion_paths = []
    for index, fraction in enumerate(fractions, start=1):
        pad = cmds.group(empty=True, name=f"{prefix}_path_{index:02d}_pad", parent=root_group)
        cmds.select(clear=True)
        joint = cmds.joint(name=f"{prefix}_path_{index:02d}_jnt")
        joint = cmds.parent(joint, pad, relative=True)[0]

        motion_path = cmds.createNode("motionPath", name=f"{prefix}_path_{index:02d}_mp")
        cmds.setAttr(f"{motion_path}.fractionMode", True)
        cmds.setAttr(f"{motion_path}.uValue", fraction)
        cmds.setAttr(f"{motion_path}.follow", True)
        # Maya joint controls use local Y as their forward/length axis. Give
        # every path sample one explicit curve-plane up reference so a closed
        # loop cannot roll one control onto local Z at its frame seam.
        cmds.setAttr(f"{motion_path}.frontAxis", 1)
        cmds.setAttr(f"{motion_path}.upAxis", 2)
        cmds.setAttr(f"{motion_path}.worldUpType", 3)
        cmds.setAttr(f"{motion_path}.worldUpVector", *world_up, type="double3")
        _connect_attr_once(f"{curve_shape}.worldSpace[0]", f"{motion_path}.geometryPath", force=True)
        _connect_attr_once(f"{motion_path}.allCoordinates", f"{pad}.translate", force=True)
        _connect_attr_once(f"{motion_path}.rotate", f"{pad}.rotate", force=True)

        joints.append(joint)
        pads.append(pad)
        motion_paths.append(motion_path)

    if not keep_attached:
        matrices = [cmds.xform(joint, query=True, worldSpace=True, matrix=True) for joint in joints]
        baked_joints = []
        for joint, matrix in zip(joints, matrices):
            joint = cmds.parent(joint, world=True, absolute=True)[0]
            cmds.xform(joint, worldSpace=True, matrix=matrix)
            baked_joints.append(joint)
        cmds.delete(motion_paths)
        cmds.delete(root_group)
        joints = baked_joints
        pads = []
        motion_paths = []
        root_group = None

    cmds.select(joints, replace=True)
    return {
        "curve": curve_transform,
        "joints": joints,
        "pads": pads,
        "motion_paths": motion_paths,
        "group": root_group,
        "keep_attached": bool(keep_attached),
        "closed": closed,
        "parameters": fractions,
    }


def setup_spine_segment_stretch(spine_joints, control_data, pelvis_ctrl, scale_reference=None):
    """Add per-bone distance stretch without replacing the existing FK spine."""
    if len(spine_joints) < 3 or len(control_data) != len(spine_joints):
        return {"enabled": False, "reason": "requires at least three spine joints", "nodes": []}
    if not pelvis_ctrl or not cmds.objExists(pelvis_ctrl):
        return {"enabled": False, "reason": "pelvis control is unavailable", "nodes": []}

    for parent_joint, child_joint in zip(spine_joints[:-1], spine_joints[1:]):
        parents = cmds.listRelatives(child_joint, parent=True, type="joint", fullPath=True) or []
        expected = cmds.ls(parent_joint, long=True) or [parent_joint]
        if not parents or parents[0] != expected[0]:
            return {"enabled": False, "reason": "spine joints are not contiguous", "nodes": []}

    stretch_attr = _ensure_stretch_attr(pelvis_ctrl)
    volume_attr = _ensure_stretch_attr(pelvis_ctrl, "volumeStretch")
    controls = [row["ctrl"] for row in control_data]
    constraint_drivers = [row.get("sub_ctrl") or row["ctrl"] for row in control_data]
    created_nodes = []

    for index, (joint, child_joint) in enumerate(zip(spine_joints[:-1], spine_joints[1:]), start=1):
        prefix = f"{_stretch_node_name(joint)}_segment{index}"
        start_position = cmds.xform(joint, query=True, worldSpace=True, translation=True)
        end_position = cmds.xform(child_joint, query=True, worldSpace=True, translation=True)
        rest_dimension = _create_distance_dimension(
            f"{prefix}_rest",
            start_position,
            end_position,
            start_parent=scale_reference,
            end_parent=scale_reference,
        )
        current_dimension = _create_distance_dimension(
            f"{prefix}_current",
            start_position,
            end_position,
            start_parent=controls[index - 1],
            end_parent=controls[index],
        )
        ratio_attr, ratio_nodes = _create_stretch_ratio_network(
            prefix,
            f"{current_dimension['shape']}.distance",
            1.0,
            stretch_attr,
            rest_length_attr=f"{rest_dimension['shape']}.distance",
        )

        driver_parent = constraint_drivers[index - 1]
        scale_driver = cmds.createNode(
            "transform",
            name=f"{prefix}_stretch_scale_driver",
            parent=driver_parent,
        )
        cmds.setAttr(f"{scale_driver}.translate", 0.0, 0.0, 0.0, type="double3")
        cmds.setAttr(f"{scale_driver}.rotate", 0.0, 0.0, 0.0, type="double3")
        cmds.setAttr(f"{scale_driver}.scale", 1.0, 1.0, 1.0, type="double3")
        cmds.setAttr(f"{scale_driver}.visibility", 0)
        axis, _rest_translate = _joint_segment_axis(child_joint)
        _connect_attr_once(ratio_attr, f"{scale_driver}.scale{axis}", force=True)
        volume_nodes = _create_volume_stretch_network(
            prefix,
            ratio_attr,
            volume_attr,
            scale_driver,
            axis,
        )

        constraints = cmds.listConnections(
            joint,
            source=True,
            destination=False,
            type="scaleConstraint",
        ) or []
        constraints = list(dict.fromkeys(constraints))
        if constraints:
            constraint = constraints[0]
            cmds.scaleConstraint(scale_driver, joint, edit=True, weight=0.0)
        else:
            constraint = cmds.scaleConstraint(
                driver_parent,
                scale_driver,
                joint,
                maintainOffset=False,
                name=f"{prefix}_stretch_scaleConstraint",
            )[0]

        weights = cmds.scaleConstraint(constraint, query=True, weightAliasList=True) or []
        targets = cmds.scaleConstraint(constraint, query=True, targetList=True) or []
        fk_weight = cmds.createNode("reverse", name=f"{prefix}_stretch_fkWeight_rev")
        _connect_attr_once(stretch_attr, f"{fk_weight}.inputX", force=True)
        driver_long = (cmds.ls(scale_driver, long=True) or [scale_driver])[0]
        for target, weight in zip(targets, weights):
            target_long = (cmds.ls(target, long=True) or [target])[0]
            weight_source = stretch_attr if target_long == driver_long else f"{fk_weight}.outputX"
            _connect_attr_once(weight_source, f"{constraint}.{weight}", force=True)

        created_nodes.extend(rest_dimension["nodes"])
        created_nodes.extend(current_dimension["nodes"])
        created_nodes.extend(ratio_nodes)
        created_nodes.extend([scale_driver, fk_weight] + volume_nodes)

    return {
        "enabled": True,
        "attr": stretch_attr,
        "volume_attr": volume_attr,
        "nodes": created_nodes,
    }


def _drive_stretch_segments(prefix, segment_joints, ratio_attr):
    """Drive signed local joint translations from a shared stretch ratio."""
    created_nodes = []
    token = _stretch_node_name(prefix)
    for index, joint in enumerate(segment_joints, start=1):
        axis, rest_translate = _joint_segment_axis(joint)
        if abs(rest_translate) < 0.0001:
            continue
        multiplier = cmds.createNode(
            "multDoubleLinear",
            name=f"{token}_stretch_segment{index}_mdl",
        )
        created_nodes.append(multiplier)
        cmds.setAttr(f"{multiplier}.input1", rest_translate)
        _connect_attr_once(ratio_attr, f"{multiplier}.input2", force=True)
        _connect_attr_once(
            f"{multiplier}.output",
            f"{joint}.translate{axis}",
            force=True,
        )
    return created_nodes


def setup_ik_limb_stretch(
        ik_joints,
        ik_ctrl,
        switch_ctrl,
        scale_reference=None,
        setup_positions=None,
        distance_group=None,
):
    """Add bend-preserving stretch to a two-bone IK chain.

    The enabled ratio is measured against the chain's original root-to-end
    chord, not the sum of its two bone lengths. Dividing by the length sum
    makes the scaled bones exactly equal the target distance and therefore
    forces the IK triangle flat. Scaling from the original chord preserves
    the authored elbow/knee angle while the limb extends or compresses. A
    small positive ratio floor avoids zero-length segments at full collapse.
    """
    if len(ik_joints) < 3 or not all(cmds.objExists(node) for node in ik_joints[:3]):
        return {"enabled": False, "nodes": []}

    stretch_attr = _ensure_stretch_attr(switch_ctrl)
    if not stretch_attr:
        return {"enabled": False, "nodes": []}
    volume_attr = _ensure_stretch_attr(switch_ctrl, "volumeStretch")

    prefix = _stretch_node_name(ik_joints[0])
    prefix = prefix.rsplit("_ik", 1)[0] if distance_group else prefix.replace("_ik", "")
    # Use the original bind/setup pose as the stretch reference. Sampling the
    # duplicated IK chain here can silently capture a solver-flattened pose
    # instead of the animator-authored bend when the RP handle is initialized.
    positions = (
        [list(map(float, point)) for point in setup_positions[:3]]
        if setup_positions and len(setup_positions) >= 3
        else [
            cmds.xform(joint, query=True, worldSpace=True, translation=True)
            for joint in ik_joints[:3]
        ]
    )
    upper_dimension = _create_distance_dimension(
        f"{prefix}_upper_rest",
        positions[0],
        positions[1],
        start_parent=scale_reference,
        end_parent=scale_reference,
        distance_group=distance_group,
    )
    lower_dimension = _create_distance_dimension(
        f"{prefix}_lower_rest",
        positions[1],
        positions[2],
        start_parent=scale_reference,
        end_parent=scale_reference,
        distance_group=distance_group,
    )
    rest_reach_dimension = _create_distance_dimension(
        f"{prefix}_restReach",
        positions[0],
        positions[2],
        start_parent=scale_reference,
        end_parent=scale_reference,
        distance_group=distance_group,
    )
    reach_dimension = _create_distance_dimension(
        f"{prefix}_reach",
        positions[0],
        positions[2],
        # Never parent the measurement anchor below the IK chain it drives.
        # Doing so creates feedback through the IK solve:
        # ratio -> segment translate -> IK solve -> root matrix -> distance.
        start_parent=scale_reference,
        end_parent=ik_ctrl,
        distance_group=distance_group,
    )
    rest_length = math.sqrt(sum(
        (positions[2][axis] - positions[0][axis]) ** 2 for axis in range(3)
    ))
    ratio_attr, ratio_nodes = _create_stretch_ratio_network(
        prefix,
        f"{reach_dimension['shape']}.distance",
        rest_length,
        stretch_attr,
        rest_length_attr=f"{rest_reach_dimension['shape']}.distance",
        minimum_ratio=0.05,
    )
    segment_nodes = _drive_stretch_segments(prefix, ik_joints[1:3], ratio_attr)
    volume_nodes = []
    volume_scale_outputs = []
    for index, driven_joint in enumerate(ik_joints[:2]):
        length_axis, _rest_translate = _joint_segment_axis(ik_joints[index + 1])
        volume_prefix = f"{prefix}_segment{index + 1}"
        volume_nodes.extend(_create_volume_stretch_network(
            volume_prefix,
            ratio_attr,
            volume_attr,
            driven_joint,
            length_axis,
        ))
        volume_scale_outputs.append(
            f"{_stretch_node_name(volume_prefix)}_volume_blend.outputR"
        )
    dimension_nodes = (
        upper_dimension["nodes"]
        + lower_dimension["nodes"]
        + rest_reach_dimension["nodes"]
        + reach_dimension["nodes"]
    )
    return {
        "enabled": True,
        "attr": stretch_attr,
        "volume_attr": volume_attr,
        "dimensions": [
            upper_dimension,
            lower_dimension,
            rest_reach_dimension,
            reach_dimension,
        ],
        "stretch_mode": "bend_preserving_compression_and_extension",
        "minimum_ratio": 0.05,
        "volume_scale_outputs": volume_scale_outputs,
        "nodes": dimension_nodes + ratio_nodes + segment_nodes + volume_nodes,
    }
