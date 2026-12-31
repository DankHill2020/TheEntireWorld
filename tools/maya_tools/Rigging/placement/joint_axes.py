"""Read joint axes, preserve child transforms and restore joint poses."""

from __future__ import annotations
from collections import Counter
from contextlib import contextmanager
import math
from typing import Dict, Sequence, Tuple
import maya.cmds as cmds
import maya.api.OpenMaya as om

from .joint_mapping import _FIT_CACHE, _short_name
from .skeleton_layout import (
    Vector3,
)


def _joint_world_axes(joint: str) -> Dict[str, om.MVector]:
    matrix = cmds.xform(joint, query=True, worldSpace=True, matrix=True)
    return {
        "x": om.MVector(matrix[0], matrix[1], matrix[2]).normal(),
        "y": om.MVector(matrix[4], matrix[5], matrix[6]).normal(),
        "z": om.MVector(matrix[8], matrix[9], matrix[10]).normal(),
    }


def _rotate_vector_between_directions(
    vector: om.MVector,
    source_direction: om.MVector,
    target_direction: om.MVector,
) -> om.MVector:
    """Shortest-arc transport of a vector from one aim direction to another."""
    source = om.MVector(source_direction)
    target = om.MVector(target_direction)
    if source.length() <= 1.0e-8 or target.length() <= 1.0e-8:
        return om.MVector(vector)
    source.normalize()
    target.normalize()
    cosine = max(-1.0, min(1.0, float(source * target)))
    if cosine > 1.0 - 1.0e-10:
        return om.MVector(vector)
    axis = source ^ target
    if axis.length() <= 1.0e-8:
        axis = source ^ om.MVector(0.0, 1.0, 0.0)
        if axis.length() <= 1.0e-8:
            axis = source ^ om.MVector(0.0, 0.0, 1.0)
    axis.normalize()
    sine = math.sqrt(max(0.0, 1.0 - (cosine * cosine)))
    value = om.MVector(vector)
    return (
        value * cosine
        + (axis ^ value) * sine
        + axis * ((axis * value) * (1.0 - cosine))
    )


def _joint_translation_is_editable(joint: str) -> bool:
    for axis in "XYZ":
        plug = "{0}.translate{1}".format(joint, axis)
        if cmds.getAttr(plug, lock=True):
            return False
        if cmds.listConnections(plug, source=True, destination=False):
            return False
    return True


def _set_joint_world_matrix(node: str, matrix: Sequence[float]) -> None:
    """Record local components so Maya can replay a world frame on Redo.

    In Maya 2023, xform -ws -matrix converts the argument to local space
    in place. Redo treats that converted argument as world space a second
    time. Resolve the parent frame once, including the offsetParentMatrix.
    """
    path = om.MSelectionList().add(node).getDagPath(0)
    parent_inverse = cmds.getAttr(f"{node}.parentInverseMatrix[{path.instanceNumber()}]")
    local = om.MMatrix(matrix) * om.MMatrix(parent_inverse)
    cmds.xform(node, objectSpace=True, matrix=list(local))


def _set_joint_world_translation(joint: str, position: Vector3) -> None:
    """Set a joint pivot in world space without changing its world orientation."""
    # MFnTransform.setTranslation bypasses Maya's command undo queue.
    cmds.xform(joint, worldSpace=True, translation=position)


def _set_joint_world_translation_preserving_children(
    joint: str,
    position: Vector3,
) -> None:
    """Move one joint pivot while leaving every child subtree in world space."""
    children = cmds.listRelatives(joint, children=True, type="transform", fullPath=True) or []
    positions = {node: cmds.xform(node, query=True, worldSpace=True, translation=True)
                 for node in children}
    _set_joint_world_translation(joint, position)
    for node, point in positions.items():
        cmds.xform(node, worldSpace=True, translation=point)


@contextmanager
def _preserve_child_world_matrices(joint):
    """Keep DAG paths stable, including duplicate leaves and non-joint branches."""
    children = cmds.listRelatives(joint, children=True, type="transform", fullPath=True) or []
    matrices = {node: cmds.xform(node, query=True, worldSpace=True, matrix=True)
                for node in children}
    try:
        yield
    finally:
        for node, matrix in matrices.items():
            _set_joint_world_matrix(node, matrix)


@contextmanager
def _edit_joint_frame(joint):
    """Temporarily allow rotation on all axes, then restore the artist's policy."""
    dof = cmds.joint(joint, query=True, degreeOfFreedom=True)
    locks = [cmds.getAttr(joint + ".rotate" + axis, lock=True) for axis in "XYZ"]
    try:
        with _preserve_child_world_matrices(joint):
            if dof != "xyz":
                cmds.joint(joint, edit=True, degreeOfFreedom="xyz")
            for attr in (".rotateAxis", ".jointOrient", ".rotate"):
                cmds.setAttr(joint + attr, 0.0, 0.0, 0.0)
            yield
    finally:
        if dof and dof != "xyz":
            cmds.joint(joint, edit=True, degreeOfFreedom=dof)
        for axis, locked in zip("XYZ", locks):
            plug = joint + ".rotate" + axis
            if cmds.getAttr(plug, lock=True) != locked:
                cmds.setAttr(plug, lock=locked)


def _set_joint_world_basis_preserving_children(
    joint: str,
    basis: Sequence[float],
) -> None:
    """Freeze a single parent frame without recursively freezing its children."""
    if not joint or not cmds.objExists(joint):
        return
    origin = cmds.xform(joint, query=True, worldSpace=True, translation=True)
    with _edit_joint_frame(joint):
        _set_joint_world_matrix(joint, [*basis, *origin, 1.0])
        # Maya rotate channels follow rotateOrder. jointOrient is always XYZ.
        unit = om.MAngle.uiUnit()
        rotation = om.MEulerRotation(
            *(om.MAngle(v, unit).asRadians() for v in cmds.getAttr(joint + ".rotate")[0]),
            cmds.getAttr(joint + ".rotateOrder")
        ).reorder(om.MEulerRotation.kXYZ)
        cmds.setAttr(joint + ".rotate", 0.0, 0.0, 0.0)
        cmds.setAttr(joint + ".jointOrient", *(om.MAngle(v).asUnits(unit) for v in rotation))


def _set_joint_local_rotation_preserving_children(
    joint: str,
    rotation: Vector3,
) -> None:
    """Set exact rotate channels without moving any child branches."""
    if joint and cmds.objExists(joint):
        with _edit_joint_frame(joint):
            cmds.setAttr(joint + ".rotate", *rotation)


def _upright_aim_basis(x_axis, world_up=(0.0, 1.0, 0.0)):
    """Project up perpendicular to a unit X aim for placement and live edits."""
    up = om.MVector(*world_up)
    up -= x_axis * (up * x_axis)
    if up.length() <= 1.0e-6:
        up = om.MVector(0.0, 0.0, 1.0)
        up -= x_axis * (up * x_axis)
    if up.length() <= 1.0e-6:
        up = om.MVector(1.0, 0.0, 0.0)
        up -= x_axis * (up * x_axis)
    up.normalize()
    z_axis = x_axis ^ up
    z_axis.normalize()
    y_axis = z_axis ^ x_axis
    y_axis.normalize()
    return x_axis, y_axis, z_axis


def _orient_joint_x_to_child(
    joint: str,
    child: str,
    world_up: Vector3 = (0.0, 1.0, 0.0),
    aim_sign: float = 1.0,
) -> None:
    """Aim signed local X at the requested branch, ignoring twist siblings."""
    if not joint or not child or not cmds.objExists(joint) or not cmds.objExists(child):
        return

    joint = (cmds.ls(joint, long=True) or [joint])[0]
    child = (cmds.ls(child, long=True) or [child])[0]
    direct_children = cmds.listRelatives(
        joint, children=True, type="joint", fullPath=True
    ) or []
    if child not in direct_children:
        return

    origin = om.MVector(*cmds.xform(joint, query=True, worldSpace=True, translation=True))
    target = om.MVector(*cmds.xform(child, query=True, worldSpace=True, translation=True))
    direction = (target - origin) * (1.0 if aim_sign >= 0.0 else -1.0)
    _orient_joint_x_to_world_direction(joint, tuple(direction), world_up)


def _orient_joint_x_to_world_direction(
    joint: str,
    direction: Vector3,
    world_up: Vector3 = (0.0, 1.0, 0.0),
) -> None:
    """Aim local X at an explicit world vector while preserving child poses."""
    if not joint or not cmds.objExists(joint):
        return
    joint = (cmds.ls(joint, long=True) or [joint])[0]
    x_axis = om.MVector(*direction)
    if x_axis.length() <= 1.0e-8:
        return
    x_axis.normalize()

    axes = _upright_aim_basis(x_axis, world_up)
    _set_joint_world_basis_preserving_children(joint, [v for axis in axes for v in (*axis, 0.0)])


def _orient_joint_with_world_z_hinge(
    joint: str,
    direction: Vector3,
    world_z: Vector3,
) -> None:
    """Aim X as closely as possible down-bone while keeping an exact Z hinge."""
    if not joint or not cmds.objExists(joint):
        return
    joint = (cmds.ls(joint, long=True) or [joint])[0]
    z_axis = om.MVector(*world_z)
    if z_axis.length() <= 1.0e-8:
        return
    z_axis.normalize()
    x_axis = om.MVector(*direction)
    x_axis -= z_axis * (x_axis * z_axis)
    if x_axis.length() <= 1.0e-8:
        return
    x_axis.normalize()
    y_axis = z_axis ^ x_axis
    y_axis.normalize()
    axes = x_axis, y_axis, z_axis
    _set_joint_world_basis_preserving_children(joint, [v for axis in axes for v in (*axis, 0.0)])


def _wrap_angle_to_half_turn(value: float) -> float:
    """Give roundoff on either side of a half turn the same Euler representation."""
    angle = (float(value) + 180.0) % 360.0 - 180.0
    return -180.0 if 180.0 - abs(angle) <= 1.0e-9 else angle


def _decompose_joint_rotation(matrix: om.MMatrix, order: int) -> Vector3:
    """Recover a row-vector Euler frame without Maya's near-gimbal truncation."""
    first, middle, last = ((0, 1, 2), (1, 2, 0), (2, 0, 1),
                           (0, 2, 1), (1, 0, 2), (2, 1, 0))[order]
    sign = 1 if order < 3 else -1  # Odd permutations reverse handedness.
    # Row 'first' contains cos(middle) * (cos(last), sin(last)).
    x = matrix[4 * first + first]
    y = sign * matrix[4 * first + middle]
    length = math.hypot(x, y)
    angles = [0.0] * 3
    angles[middle] = math.atan2(-sign * matrix[4 * first + last], length)
    if length > 1.0e-12:
        angles[last] = math.atan2(y, x)

    # Undo the last rotation before reading the first. This column remains
    # unit length even at gimbal lock, where the last angle can be zero.
    reverse_last = [0.0] * 3
    reverse_last[last] = -angles[last]
    residual = matrix * om.MEulerRotation(*reverse_last).asMatrix()
    angles[first] = math.atan2(-sign * residual[4 * last + middle],
                               residual[4 * middle + middle])
    return tuple(angles)


def _move_joint_orientation_to_rotate(
    joint: str, *, prepare_channels: bool = True,
) -> Tuple[float, float, float]:
    """Preserve a joint's world basis while moving jointOrient onto rotate."""
    if not joint or not cmds.objExists(joint):
        return (0.0, 0.0, 0.0)

    joint = (cmds.ls(joint, long=True) or [joint])[0]
    world_matrix = cmds.xform(
        joint, query=True, worldSpace=True, matrix=True
    )
    # Maya's world-matrix setter drops the last Euler angle several microradians
    # before gimbal lock. Compose only the joint's local rotations, leaving
    # scale, parent compensation, translation and descendant channels intact.
    order = int(cmds.getAttr(joint + ".rotateOrder"))
    unit = om.MAngle.uiUnit()

    def channel_matrix(attribute, rotation_order=om.MEulerRotation.kXYZ):
        angles = cmds.getAttr(joint + attribute)[0]
        return om.MEulerRotation(
            *(om.MAngle(value, unit).asRadians() for value in angles), rotation_order
        ).asMatrix()

    local = (channel_matrix(".rotateAxis") * channel_matrix(".rotate", order)
             * channel_matrix(".jointOrient"))
    angles = _decompose_joint_rotation(local, order)
    original_rotate = tuple(om.MAngle(angle).asUnits(unit) for angle in angles)

    # Placement owns the new skeleton. Manual adjustment has already
    # checked editability and must preserve the artist's channel policy.
    if prepare_channels:
        cmds.joint(joint, edit=True, degreeOfFreedom="xyz")
        for attribute in ("rotate", "jointOrient", "rotateAxis"):
            for axis in "XYZ":
                plug = "{0}.{1}{2}".format(joint, attribute, axis)
                try:
                    cmds.setAttr(plug, lock=False)
                except (RuntimeError, ValueError):
                    pass
    for attribute in ("jointOrient", "rotateAxis"):
        cmds.setAttr(joint + "." + attribute, 0.0, 0.0, 0.0)
    cmds.setAttr(joint + ".rotate", *original_rotate)

    # Maya can decompose one XYZ matrix to either a compact solution or a
    # three-axis flip such as (-150, 78, 153). The latter appears frequently
    # on lowered/A-pose upper arms. Choose the equivalent solution closest to
    # zero, but retain it only after verifying the world matrix is unchanged.
    if order == om.MEulerRotation.kXYZ:
        primary = tuple(_wrap_angle_to_half_turn(math.degrees(value)) for value in angles)
        alternate = (
            _wrap_angle_to_half_turn(primary[0] + 180.0),
            _wrap_angle_to_half_turn(180.0 - primary[1]),
            _wrap_angle_to_half_turn(primary[2] + 180.0),
        )
        compact = min(
            (primary, alternate),
            key=lambda values: sum(value * value for value in values),
        )
        cmds.setAttr(joint + ".rotate", *(om.MAngle(v, om.MAngle.kDegrees).asUnits(unit)
                                            for v in compact))
        compact_world_matrix = cmds.xform(
            joint, query=True, worldSpace=True, matrix=True
        )
        if max(
            abs(float(before) - float(after))
            for before, after in zip(world_matrix, compact_world_matrix)
        ) > 1.0e-6:
            cmds.setAttr(joint + ".rotate", *original_rotate)

    final_matrix = cmds.xform(joint, query=True, worldSpace=True, matrix=True)
    if max(abs(a - b) for a, b in zip(world_matrix, final_matrix)) > 1.0e-6:
        raise RuntimeError(f"Orientation channel conversion changed the world matrix of {joint}")
    return tuple(
        float(cmds.getAttr("{0}.rotate{1}".format(joint, axis)))
        for axis in "XYZ"
    )


def _studio_joint_keys(root):
    """Return parent-first pairs of pose keys and full paths for one skeleton.

    Unique labels stay compatible with the atlas and approved snapshots.
    A duplicate leaf has no safe short key, even across nested namespaces.
    """
    paths = cmds.ls(root, type="joint", long=True) or []
    if len(paths) != 1:
        raise RuntimeError(f"Missing or ambiguous skeleton root: {root}")
    joints = paths + (cmds.listRelatives(paths[0], ad=True, type="joint", fullPath=True) or [])
    joints.sort(key=lambda node: node.count("|"))
    labels = [_short_name(node).rsplit(":", 1)[-1] for node in joints]
    counts = Counter(labels)
    return [(label if counts[label] == 1 else node, node) for label, node in zip(labels, joints)]


def _orientation_is_current(joint, rotation):
    """Reuse a solved local rotation only while every channel is unchanged and free."""
    node = om.MFnDependencyNode(om.MSelectionList().add(joint).getDependNode(0))
    if node.isLocked or node.isFromReferencedFile or cmds.joint(
        joint, query=True, degreeOfFreedom=True
    ) != "xyz":
        return False
    zero = (0.0, 0.0, 0.0)
    for attribute, expected in (("jointOrient", zero), ("rotateAxis", zero), ("rotate", rotation)):
        plug = node.findPlug(attribute, False)
        # A keyframed child can report free to change despite an incoming connection.
        if (plug.isFreeToChange() != om.MPlug.kFreeToChange or plug.isDestination
                or any(plug.child(i).isDestination for i in range(3))):
            return False
        if cmds.getAttr(joint + "." + attribute)[0] != expected:
            return False
    return True


def move_all_studio_joint_orientation_to_rotate(
    root: str,
    namespace: str = "",
) -> Dict[str, Tuple[float, float, float]]:
    """Zero jointOrient/rotateAxis everywhere without changing world poses."""
    # Detached reverse-foot helpers belong to the explicit T-pose operation.
    del namespace
    # Successive fit passes reframe only a few branches. Remember the verified
    # Euler choice for this fit alone, including its order and angular units.
    operation = _FIT_CACHE.get()
    solved = operation.setdefault("solved_rotations", {}) if operation is not None else None
    result = {}
    for name, joint in _studio_joint_keys(root):
        key = joint if name == joint else _short_name(joint)
        if solved is not None:
            frame = (joint, cmds.getAttr(joint + ".rotateOrder"), om.MAngle.uiUnit())
            previous = solved.get(frame)
            if previous is not None and _orientation_is_current(joint, previous):
                result[key] = previous
                continue
        result[key] = _move_joint_orientation_to_rotate(joint)
        if solved is not None:
            solved[frame] = result[key]
    return result


def _capture_studio_joint_positions(root: str) -> Dict[str, Vector3]:
    """Capture one stable world-space position per studio joint."""
    return {
        name: tuple(cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        for name, joint in _studio_joint_keys(root)
    }


def _capture_studio_joint_world_matrices(
    root: str,
) -> Dict[str, Sequence[float]]:
    """Capture complete approved joint frames for a deterministic rerun."""
    return {
        name: tuple(float(value) for value in cmds.xform(
            joint, query=True, worldSpace=True, matrix=True
        ))
        for name, joint in _studio_joint_keys(root)
    }


def _restore_studio_joint_world_matrices(
    root: str,
    matrices: Dict[str, Sequence[float]],
) -> int:
    """Restore full frames parent-first after a clean template rebuild."""
    restored = 0
    for name, joint in _studio_joint_keys(root):
        matrix = matrices.get(name)
        if matrix is None:
            continue
        _set_joint_world_matrix(joint, matrix)
        restored += 1
    return restored


def _restore_studio_joint_world_positions(
    root: str,
    positions: Dict[str, Vector3],
) -> Dict[str, float]:
    """Restore approved pivots without replacing newly authored orientations.

    Existing studio skeletons are an artist-approved placement source. A
    joint-placer rerun may standardize their axes, but it must not reinterpret
    their anatomy from the mesh. Restore parents first and set every pivot in
    world space so hierarchy compensation cannot accumulate down a chain.
    """
    restored = 0
    maximum_delta = 0.0
    for name, joint in _studio_joint_keys(root):
        target = positions.get(name)
        if target is None:
            continue
        before = om.MVector(*cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        _set_joint_world_translation(joint, target)
        maximum_delta = max(
            maximum_delta,
            (before - om.MVector(*target)).length(),
        )
        restored += 1
    return {
        "restored": restored,
        "maximum_pre_restore_delta": float(maximum_delta),
    }


def unlock_studio_joint_channels(
    root: str,
    namespace: str = "",
) -> int:
    """Leave every studio joint transform channel unlocked and keyable."""
    del namespace
    joints = _studio_joint_keys(root)
    for _name, joint in joints:
        cmds.joint(joint, edit=True, degreeOfFreedom="xyz")
        for attribute in (
            "translateX", "translateY", "translateZ",
            "rotateX", "rotateY", "rotateZ",
            "scaleX", "scaleY", "scaleZ",
            "visibility",
        ):
            plug = "{0}.{1}".format(joint, attribute)
            if not cmds.objExists(plug):
                continue
            cmds.setAttr(plug, lock=False)
            cmds.setAttr(plug, keyable=True)
    return len(joints)
