"""Transfer roll and bend directions from reference joints."""

from __future__ import annotations
from typing import Dict, List, Optional, Tuple
import maya.cmds as cmds
import maya.api.OpenMaya as om

from .joint_axes import (
    _joint_world_axes,
    _rotate_vector_between_directions,
)
from .joint_mapping import (
    _FIT_CACHE,
    _short_name,
)
from .mesh_sections import (
    _as_mesh_transform,
)
from .reference_landmarks import (
    _reference_entries_matching_mesh_topology,
)
from .reference_meshes import (
    _rank_reference_entries,
)
from .skeleton_creation import (
    _set_string_attr,
)
from .skeleton_layout import (
    Vector3,
    BEND_AXIS_ATTR,
    BEND_PLANE_ATTR,
    DEFAULT_PLACEMENT_TEMPLATE,
)
from .template_points import (
    extract_studio_template_joint_axes,
)


def solve_reference_joint_roll_vectors(
    mesh: str,
    desired_x_by_name: Dict[str, om.MVector],
) -> Tuple[Dict[str, om.MVector], List[str]]:
    """Transfer approved local-Y roll while retaining target positions/X aims.

    The production rigs agree on a relative arm and digit frame.  Positions may
    differ substantially between characters, so copying Euler values is not a
    valid comparison.  Instead, rotate each approved reference frame by the
    shortest arc from its signed local X to the target bone's signed local X,
    then average the transported local-Y vectors.  This changes roll only;
    target pivots and the target bone direction remain authoritative.
    """
    if not mesh or not desired_x_by_name:
        return {}, []
    mesh = _as_mesh_transform(mesh)
    vertex_count = int(cmds.polyEvaluate(mesh, vertex=True) or 0)
    face_count = int(cmds.polyEvaluate(mesh, face=True) or 0)
    ranked = [
        (distance, entry)
        for distance, entry in _rank_reference_entries(mesh, require_detail=True)
        if entry.get("joint_axes")
    ]
    matching_entries = _reference_entries_matching_mesh_topology(
        mesh, [entry for _distance, entry in ranked]
    )
    topology_matches = [item for item in ranked if item[1] in matching_entries]
    selected = (topology_matches or ranked)[:5]
    samples_by_name = {name: [] for name in desired_x_by_name}
    for distance, reference in selected:
        joint_axes = reference.get("joint_axes") or {}
        weight = 1.0 / max(0.01 + float(distance), 1.0e-6)
        for name, desired_x in desired_x_by_name.items():
            # Approved character rigs use a signed-X mirror convention: the
            # right frame is the left frame transformed as (x, -y, -z).  Some
            # historical atlas captures contain posed or rolled right fingers,
            # so consuming their right-side axes directly reproduces exactly
            # the mismatch this pass is meant to prevent.  The left side is the
            # canonical authored frame and the right is derived deterministically.
            mirrored_right = name.startswith("r_")
            reference_name = "l_" + name[2:] if mirrored_right else name
            axes = joint_axes.get(reference_name) or {}
            source_x = axes.get("x")
            source_y = axes.get("y")
            if source_x is None or source_y is None:
                continue
            if mirrored_right:
                source_x = (source_x[0], -source_x[1], -source_x[2])
                source_y = (source_y[0], -source_y[1], -source_y[2])
            transported = _rotate_vector_between_directions(
                om.MVector(*source_y),
                om.MVector(*source_x),
                desired_x,
            )
            target_x = om.MVector(desired_x).normal()
            transported -= target_x * (transported * target_x)
            if transported.length() <= 1.0e-8:
                continue
            transported.normalize()
            samples_by_name[name].append((transported, weight))

    result = {}
    for name, samples in samples_by_name.items():
        if not samples:
            continue
        # Roll is a rig standard, not a body-proportion measurement.  Select
        # the spherical medoid and reject distant captures so one malformed or
        # posed atlas (even the closest-shaped character) cannot dominate the
        # result.  Do not sign-flip samples: a 180-degree roll is a real error.
        medoid, _medoid_weight = max(
            samples,
            key=lambda candidate: sum(
                float(candidate[0] * other[0]) for other in samples
            ),
        )
        inliers = [
            (sample, weight) for sample, weight in samples
            if float(sample * medoid) >= 0.75
        ] or [(medoid, 1.0)]
        blended = om.MVector()
        for sample, _weight in inliers:
            blended += sample
        target_x = om.MVector(desired_x_by_name[name]).normal()
        blended -= target_x * (blended * target_x)
        if blended.length() <= 1.0e-8:
            continue
        blended.normalize()
        result[name] = blended
    return result, [str(entry.get("case_id") or "") for _distance, entry in selected]


def solve_template_joint_roll_vectors(
    desired_x_by_name: Dict[str, om.MVector],
    template_path: str = DEFAULT_PLACEMENT_TEMPLATE,
) -> Dict[str, om.MVector]:
    """Transport each named joint's authored rig-template roll to its fitted X."""
    if template_path == DEFAULT_PLACEMENT_TEMPLATE:
        template_path = (_FIT_CACHE.get() or {}).get("template_path", template_path)
    if not template_path:
        return {}
    template_axes = extract_studio_template_joint_axes(template_path)
    result = {}
    for name, desired_x in desired_x_by_name.items():
        authored = template_axes.get(name) or {}
        source_x = authored.get("x")
        source_y = authored.get("y")
        if not source_x or not source_y:
            continue
        target_x = om.MVector(desired_x)
        if target_x.length() <= 1.0e-8:
            continue
        target_x.normalize()
        transported = _rotate_vector_between_directions(
            om.MVector(*source_y), om.MVector(*source_x), target_x
        )
        transported -= target_x * (transported * target_x)
        if transported.length() > 1.0e-8:
            result[name] = transported.normal()
    return result


def _reference_roll_basis(
    x_axis: om.MVector,
    reference_y: om.MVector,
) -> Tuple[om.MVector, om.MVector, om.MVector]:
    """Build a right-handed Maya basis from an exact aim and approved roll."""
    x_axis = om.MVector(x_axis).normal()
    y_axis = om.MVector(reference_y)
    y_axis -= x_axis * (y_axis * x_axis)
    if y_axis.length() <= 1.0e-8:
        raise RuntimeError("Approved joint roll is parallel to its bone aim.")
    y_axis.normalize()
    z_axis = x_axis ^ y_axis
    z_axis.normalize()
    y_axis = z_axis ^ x_axis
    y_axis.normalize()
    return x_axis, y_axis, z_axis


def _reference_z_basis(
    x_axis: om.MVector,
    reference_z: om.MVector,
) -> Tuple[om.MVector, om.MVector, om.MVector]:
    """Build a right-handed Maya basis from an exact aim and approved Z."""
    x_axis = om.MVector(x_axis).normal()
    z_axis = om.MVector(reference_z)
    z_axis -= x_axis * (z_axis * x_axis)
    if z_axis.length() <= 1.0e-8:
        raise RuntimeError("Approved joint Z is parallel to its bone aim.")
    z_axis.normalize()
    y_axis = z_axis ^ x_axis
    y_axis.normalize()
    z_axis = x_axis ^ y_axis
    z_axis.normalize()
    return x_axis, y_axis, z_axis


def _configure_preferred_bend_axis(
    joint: str,
    world_plane_normal: Vector3,
    plane_label: str,
) -> Optional[str]:
    """Record hinge metadata without inventing a preferred-angle pose."""
    if not joint or not cmds.objExists(joint):
        return None
    normal = om.MVector(*world_plane_normal)
    if normal.length() <= 1.0e-8:
        return None
    normal.normalize()
    axes = _joint_world_axes(joint)
    axis, _alignment = max(
        ((name, vector * normal) for name, vector in axes.items()),
        key=lambda item: abs(item[1]),
    )
    _set_string_attr(joint, BEND_AXIS_ATTR, axis)
    _set_string_attr(joint, BEND_PLANE_ATTR, plane_label)
    return axis


def capture_current_pose_as_preferred_angles(root: str) -> Dict[str, Tuple[float, float, float]]:
    """Store the completed placed pose as every joint's preferred angles.

    This must run after all placement and orientation cleanup.  Preferred
    angles are pose data, so deriving them from nominal prebend constants can
    disagree with the skeleton the artist is actually looking at (and can
    make an IK solve jump as soon as it is enabled).
    """
    captured = {}
    if not root or not cmds.objExists(root):
        return captured
    joints = [root] + (
        cmds.listRelatives(root, ad=True, type="joint", fullPath=True) or []
    )
    for joint in joints:
        values = []
        for axis in "XYZ":
            rotate_plug = "{0}.rotate{1}".format(joint, axis)
            preferred_plug = "{0}.preferredAngle{1}".format(joint, axis)
            value = float(cmds.getAttr(rotate_plug))
            values.append(value)
            if not cmds.objExists(preferred_plug):
                continue
            try:
                cmds.setAttr(preferred_plug, value)
            except Exception:
                # A user-mapped skeleton may expose a driven or locked joint;
                # preserve placement rather than failing the whole operation.
                pass
        captured[_short_name(joint)] = tuple(values)
    return captured
