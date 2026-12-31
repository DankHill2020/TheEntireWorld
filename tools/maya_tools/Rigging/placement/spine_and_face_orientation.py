"""Orient the spine, head, eyelids and other facial joints."""

from __future__ import annotations
import re
from typing import Dict, Iterable, Optional, Tuple
import maya.cmds as cmds
import maya.api.OpenMaya as om

from .joint_axes import (
    _edit_joint_frame,
    _joint_world_axes,
    _set_joint_world_matrix,
    _set_joint_world_translation_preserving_children,
    _set_joint_world_basis_preserving_children,
    _orient_joint_x_to_child,
    _move_joint_orientation_to_rotate,
)
from .joint_mapping import (
    _short_name,
    _find_template_joint,
    _brow_nodes,
    _eye_chains,
    _mapped_eye_nodes,
    _lip_arcs,
    _mapped_lip_nodes,
)
from .mesh_sections import (
    get_mesh_bounds,
    _choose_interval,
    _cached_mesh_interior_query,
)
from .reference_landmarks import (
    solve_reference_internal_head_points,
)


def orient_studio_single_child_chains(
    root: str,
    namespace: str = "",
) -> Dict[str, float]:
    """Aim local X down every unambiguous one-child studio bone.

    Branch joints retain their authored basis because no single child defines
    a unique aim direction. The origin is also preserved as a world-space
    reference. Every oriented joint is measured after freezing so callers can
    audit the actual evaluated result rather than trusting the command.
    """
    del namespace
    joints = cmds.listRelatives(root, allDescendents=True, type="joint", fullPath=True) or []
    joints.sort(key=lambda node: node.count("|"))
    result = {}
    for joint in joints:
        name = _short_name(joint).split(":")[-1]
        if re.search(r"(?:eyelid|lid)", name, re.IGNORECASE):
            # Their tip positions are mesh-fitted later, so defer their X aim
            # until that final eyelid arc has been placed.
            continue
        children = cmds.listRelatives(
            joint, children=True, type="joint", fullPath=True
        ) or []
        if len(children) != 1:
            continue
        child = children[0]
        origin = om.MVector(
            *cmds.xform(joint, query=True, worldSpace=True, translation=True)
        )
        target = om.MVector(
            *cmds.xform(child, query=True, worldSpace=True, translation=True)
        )
        direction = target - origin
        if direction.length() <= 1.0e-8:
            continue
        _orient_joint_x_to_child(joint, child)
        matrix = cmds.xform(joint, query=True, worldSpace=True, matrix=True)
        x_axis = om.MVector(matrix[0], matrix[1], matrix[2]).normal()
        result[_short_name(joint)] = abs(x_axis * direction.normal())
    return result


def orient_studio_eyelid_chains_to_tips(
    root: str,
) -> Dict[str, Dict[str, float]]:
    """Aim each eyelid segment's local +X toward its mesh-fitted tip child.

    Both sides use positive local X. Resolve the pivot through its mapped
    tip so a renamed chain cannot aim an unrelated joint or shared parent.
    """
    if not root or not cmds.objExists(root):
        return {}
    nodes = _mapped_eye_nodes(root)
    result = {}
    for role, tip in nodes.items():
        if "eyelidTip" not in role:
            continue
        name = role.replace("eyelidTip", "eyelid")
        joint = nodes.get(name)
        if not joint:
            result[name] = {"skipped": 1.0, "reason_missing_unique_tip": 1.0}
            continue
        _orient_joint_x_to_child(joint, tip, aim_sign=1.0)
        # Keep the aimed frame animator-facing and compatible with the studio
        # validator; moving JO to rotate preserves the evaluated world frame.
        _move_joint_orientation_to_rotate(joint)
        _move_joint_orientation_to_rotate(tip)
        origin = om.MVector(*cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        target = om.MVector(*cmds.xform(
            tip, query=True, worldSpace=True, translation=True
        ))
        direction = target - origin
        matrix = cmds.xform(joint, query=True, worldSpace=True, matrix=True)
        x_axis = om.MVector(matrix[0], matrix[1], matrix[2]).normal()
        alignment = (
            float(x_axis * direction.normal())
            if direction.length() > 1.0e-8 else 0.0
        )
        result[name] = {
            "x_toward_tip_alignment": alignment,
            "tip_distance": float(direction.length()),
        }
    return result


def _apply_rotate_frame(joint, basis, origin, *, compact=False):
    """Write a world frame on Rotate while retaining every child branch."""
    with _edit_joint_frame(joint):
        _set_joint_world_matrix(joint, [*basis, *origin, 1.0])
        # Keep the established compact representation for mirrored face axes.
        if compact and cmds.getAttr(joint + ".rotateOrder") == 0:
            _move_joint_orientation_to_rotate(joint)


def orient_studio_spine_vertical(namespace: str = "") -> Dict[str, float]:
    """Give every spine pivot one identical scene-vertical world basis."""
    result = {}
    vertical_matrix = [
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        1.0, 0.0, 0.0, 0.0,
    ]
    for name in ("spine1", "spine3", "spine5", "spine5_Tip"):
        joint = _find_template_joint(name, namespace)
        if not joint or not cmds.objExists(joint):
            continue
        joint = (cmds.ls(joint, long=True) or [joint])[0]
        origin = tuple(cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        _apply_rotate_frame(joint, vertical_matrix, origin)
        axes = _joint_world_axes(joint)
        result[name] = axes["x"] * om.MVector(0.0, 1.0, 0.0)
    return result


def orient_studio_root_pelvis_hipswing_y_up(
    namespace: str = "",
) -> Dict[str, float]:
    """Give origin, pelvis, and hipswing a shared world-Y-up basis."""
    result = {}
    pelvis_joint = _find_template_joint("pelvis", namespace)
    pelvis_position = (
        tuple(cmds.xform(
            pelvis_joint, query=True, worldSpace=True, translation=True
        ))
        if pelvis_joint and cmds.objExists(pelvis_joint) else None
    )
    identity_basis = [
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
    ]
    for name in ("origin", "pelvis", "hipswing"):
        joint = _find_template_joint(name, namespace)
        if not joint or not cmds.objExists(joint):
            continue
        joint = (cmds.ls(joint, long=True) or [joint])[0]
        origin = tuple(cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        if name == "hipswing" and pelvis_position is not None:
            origin = pelvis_position
        _apply_rotate_frame(joint, identity_basis, origin)
        result[name] = (
            _joint_world_axes(joint)["y"] * om.MVector(0.0, 1.0, 0.0)
        )
    return result


def orient_studio_head_chains(
    namespace: str = "",
    include_oral: bool = True,
) -> Dict[str, float]:
    """Aim the central neck, skull, jaw, and tongue joints down-bone.

    These joints own facial and oral branches, so the generic one-child pass
    deliberately skips several of them.  Explicit primary-child pairs keep
    local X anatomical while preserving every secondary branch in world space.
    """
    spine_tip = _find_template_joint("spine5_Tip", namespace)
    spine_forward = (0.0, 0.0, 1.0)
    if spine_tip and cmds.objExists(spine_tip):
        forward_axis = _joint_world_axes(spine_tip)["y"]
        if forward_axis.length() > 1.0e-8:
            forward_axis.normalize()
            spine_forward = (
                float(forward_axis.x),
                float(forward_axis.y),
                float(forward_axis.z),
            )

    pairs = [
        ("neck1", "neck2"),
        ("neck2", "head1"),
        ("head1", "head1_Tip"),
    ]
    if include_oral:
        pairs.extend((
            ("jaw", "jaw_Tip"),
            ("tongue1", "tongue2"),
            ("tongue2", "tongue3"),
            ("tongue3", "tongue4"),
        ))
    result = {}
    for parent_name, child_name in pairs:
        parent = _find_template_joint(parent_name, namespace)
        child = _find_template_joint(child_name, namespace)
        if not parent or not child:
            continue
        world_up = (
            spine_forward
            if parent_name in {"neck1", "neck2", "head1"}
            else (0.0, 0.0, 1.0)
        )
        _orient_joint_x_to_child(parent, child, world_up=world_up)
        parent_position = om.MVector(
            *cmds.xform(parent, query=True, worldSpace=True, translation=True)
        )
        child_position = om.MVector(
            *cmds.xform(child, query=True, worldSpace=True, translation=True)
        )
        direction = child_position - parent_position
        if direction.length() <= 1.0e-8:
            continue
        result[parent_name] = abs(
            _joint_world_axes(parent)["x"] * direction.normal()
        )
    head = _find_template_joint("head1", namespace)
    tip = _find_template_joint("head1_Tip", namespace)
    if head and tip:
        tip_position = cmds.xform(
            tip, query=True, worldSpace=True, translation=True
        )
        matrix = cmds.xform(
            head, query=True, worldSpace=True, matrix=True
        )
        matrix[12:15] = tip_position
        cmds.setAttr(tip + ".jointOrient", 0.0, 0.0, 0.0)
        if cmds.objExists(tip + ".rotateAxis"):
            cmds.setAttr(tip + ".rotateAxis", 0.0, 0.0, 0.0)
        _set_joint_world_matrix(tip, matrix)
        cmds.setAttr(tip + ".rotate", 0.0, 0.0, 0.0)
    return result


def orient_studio_neck1_grid_standard(
    namespace: str = "",
) -> Dict[str, Tuple[float, float, float]]:
    """Keep neck1 aimed at neck2 with the same forward-Y axis as the spine."""
    neck1 = _find_template_joint("neck1", namespace)
    neck2 = _find_template_joint("neck2", namespace)
    spine_tip = _find_template_joint("spine5_Tip", namespace)
    if not all((neck1, neck2, spine_tip)):
        return {}
    if not all(cmds.objExists(joint) for joint in (neck1, neck2, spine_tip)):
        return {}
    forward_axis = _joint_world_axes(spine_tip)["y"]
    if forward_axis.length() <= 1.0e-8:
        forward_axis = om.MVector(0.0, 0.0, 1.0)
    forward_axis.normalize()
    _orient_joint_x_to_child(
        neck1,
        neck2,
        world_up=(forward_axis.x, forward_axis.y, forward_axis.z),
    )
    neck_axes = _joint_world_axes(neck1)
    return {
        "neck1_rotate": tuple(float(value) for value in cmds.getAttr(
            neck1 + ".rotate"
        )[0]),
        "neck1_joint_orient": tuple(float(value) for value in cmds.getAttr(
            neck1 + ".jointOrient"
        )[0]),
        "neck1_forward_y": (
            float(neck_axes["y"].x),
            float(neck_axes["y"].y),
            float(neck_axes["y"].z),
        ),
        "spine_forward_y": (
            float(forward_axis.x),
            float(forward_axis.y),
            float(forward_axis.z),
        ),
    }


def orient_studio_center_face_grid_axes(
    namespace: str = "",
) -> Dict[str, Dict[str, float]]:
    """World-align center facial anchors to the scene grid axes exactly."""
    identity_basis = (
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
    )
    names = (
        "nose_root", "nose_upper", "nose_tip", "nose_base",
        "c_upper_lip", "c_lower_lip",
    )
    result = {}
    for name in names:
        joint = _find_template_joint(name, namespace)
        if not joint or not cmds.objExists(joint):
            continue
        _set_joint_world_basis_preserving_children(joint, identity_basis)
        axes = _joint_world_axes(joint)
        result[name] = {
            "world_x_dot": float(axes["x"] * om.MVector(1.0, 0.0, 0.0)),
            "world_y_dot": float(axes["y"] * om.MVector(0.0, 1.0, 0.0)),
            "world_z_dot": float(axes["z"] * om.MVector(0.0, 0.0, 1.0)),
        }
    return result


def fit_studio_neck_head_jaw_relative(
    mesh: str,
    namespace: str = "",
    placement_names: Optional[Iterable[str]] = None,
) -> Dict[str, object]:
    """Transfer approved neck/head/jaw pivots by mesh-relative proportions."""
    query = _cached_mesh_interior_query(mesh)
    bounds = get_mesh_bounds(mesh)
    root = _find_template_joint("origin", namespace)
    spine_tip = _find_template_joint("spine5_Tip", namespace)
    neck1 = _find_template_joint("neck1", namespace)
    neck2 = _find_template_joint("neck2", namespace)
    head = _find_template_joint("head1", namespace)
    head_tip = _find_template_joint("head1_Tip", namespace)
    jaw = _find_template_joint("jaw", namespace)
    jaw_tip = _find_template_joint("jaw_Tip", namespace)
    if not all((root, spine_tip, neck1, neck2, head, head_tip, jaw, jaw_tip)):
        return {}

    minimum_y = float(bounds["min"].y)
    height = float(bounds["height"])
    center_x = float(cmds.xform(
        spine_tip, query=True, worldSpace=True, translation=True
    )[0])
    allowed_names = set(placement_names or ("neck1", "neck2", "head1", "jaw"))
    reference_points, reference_cases = solve_reference_internal_head_points(mesh)

    def section_target(joint, y_value, depth_fraction, x_value):
        current = tuple(cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        interval = _choose_interval(
            query.axis_intervals((x_value, y_value, current[2]), "z"),
            current[2],
        )
        if interval is None:
            return (x_value, y_value, current[2])
        return (
            x_value,
            y_value,
            interval[0] + ((interval[1] - interval[0]) * depth_fraction),
        )

    neck1_target = tuple(cmds.xform(
        spine_tip, query=True, worldSpace=True, translation=True
    ))
    if "neck1" not in allowed_names:
        neck1_target = tuple(cmds.xform(
            neck1, query=True, worldSpace=True, translation=True
        ))
    # Start with corpus proportions, then prefer the fitted face itself. Whole
    # character height is a poor skull locator on stylized meshes with large
    # hair, hats, skirts, or unusual body proportions; the eye-to-mouth span is
    # local, anatomical, and already mesh fitted by this point in the pipeline.
    neck2_height_fraction = 0.8541008853526776
    head_height_fraction = 0.897362394215262
    neck2_target = section_target(
        neck2,
        minimum_y + (height * neck2_height_fraction),
        0.23675388116928572,
        center_x,
    )
    head_target = section_target(
        head,
        minimum_y + (height * head_height_fraction),
        0.3060402865195354,
        center_x,
    )
    # Neck2 and head1 are internal anatomical pivots. Use the corpus only when
    # fitted face landmarks are unavailable.
    if "neck2" in reference_points:
        neck2_target = (
            center_x,
            float(reference_points["neck2"][1]),
            float(reference_points["neck2"][2]),
        )
    if "head1" in reference_points:
        head_target = (
            center_x,
            float(reference_points["head1"][1]),
            float(reference_points["head1"][2]),
        )

    eye_joints = [
        _find_template_joint(name, namespace) for name in ("l_eye", "r_eye")
    ]
    mouth_joints = [
        _find_template_joint(name, namespace)
        for name in ("c_upper_lip", "c_lower_lip")
    ]
    if all(eye_joints) and all(mouth_joints):
        eye_y = sum(float(cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        )[1]) for joint in eye_joints) / float(len(eye_joints))
        mouth_y = sum(float(cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        )[1]) for joint in mouth_joints) / float(len(mouth_joints))
        face_span = eye_y - mouth_y
        if (
            face_span > max(height * 0.01, 1.0e-5)
            and "head1" not in reference_points
        ):
            # Keep the topology-transferred head pivot when this mesh has a
            # matched anatomical landmark. The generic eye/mouth fraction is
            # only a fallback; on this mesh it lifts head1 above the actual
            # neck/head transition and pulls neck2 away from the neck center.
            head_target = section_target(
                head,
                mouth_y + (face_span * 0.418),
                0.25,
                center_x,
            )
    # The neck is a two-segment continuation of one anatomical line.  Place
    # neck2 at the exact midpoint so neck1->neck2 and neck2->head1 have the
    # same direction and therefore resolve to the same orientation frame.
    neck2_target = tuple(
        (float(neck1_target[index]) + float(head_target[index])) * 0.5
        for index in range(3)
    )
    jaw_height_fraction = 0.8971603250724067
    jaw_y = minimum_y + (height * jaw_height_fraction)
    if all(eye_joints) and all(mouth_joints):
        eye_y = sum(float(cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        )[1]) for joint in eye_joints) / float(len(eye_joints))
        mouth_y = sum(float(cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        )[1]) for joint in mouth_joints) / float(len(mouth_joints))
        face_span = eye_y - mouth_y
        if face_span > max(height * 0.01, 1.0e-5):
            jaw_y = mouth_y + (face_span * 0.398)
    nose_tip = _find_template_joint("nose_tip", namespace)
    nose_tip_point = tuple(cmds.xform(
        nose_tip, query=True, worldSpace=True, translation=True
    )) if nose_tip and cmds.objExists(nose_tip) else None
    desired_jaw_z = (
        float(head_target[2])
        + ((float(nose_tip_point[2]) - float(head_target[2])) * 0.359)
        if nose_tip_point else None
    )
    jaw_intervals = query.axis_intervals(
        (center_x, jaw_y, desired_jaw_z if desired_jaw_z is not None else 0.0),
        "z",
    )
    jaw_interval = _choose_interval(jaw_intervals, desired_jaw_z or 0.0)
    if jaw_interval and desired_jaw_z is not None:
        inset = max(query.tolerance * 2.0, bounds["depth"] * 1.0e-5)
        jaw_z = min(
            max(desired_jaw_z, jaw_interval[0] + inset),
            jaw_interval[1] - inset,
        )
        jaw_target = (center_x, jaw_y, jaw_z)
        if not query.point_inside(jaw_target):
            jaw_target = section_target(jaw, jaw_y, 0.4, center_x)
    else:
        jaw_target = section_target(jaw, jaw_y, 0.4, center_x)

    for name, joint, target in (
        ("neck1", neck1, neck1_target),
        ("neck2", neck2, neck2_target),
        ("head1", head, head_target),
        ("jaw", jaw, jaw_target),
    ):
        if name in allowed_names:
            _set_joint_world_translation_preserving_children(joint, target)
    # Head placement is authoritative. Recompute neck2 from the actual final
    # endpoints afterward so no earlier proposal or hierarchy compensation can
    # leave it anywhere except halfway between neck1 and head1.
    if "neck2" in allowed_names:
        neck1_position = cmds.xform(
            neck1, query=True, worldSpace=True, translation=True
        )
        head_position = cmds.xform(
            head, query=True, worldSpace=True, translation=True
        )
        neck2_target = tuple(
            (float(neck1_position[index]) + float(head_position[index])) * 0.5
            for index in range(3)
        )
        _set_joint_world_translation_preserving_children(neck2, neck2_target)
    _orient_joint_x_to_child(neck1, neck2, world_up=(0.0, 0.0, 1.0))
    _orient_joint_x_to_child(neck2, head, world_up=(0.0, 0.0, 1.0))
    _orient_joint_x_to_child(head, head_tip, world_up=(0.0, 0.0, 1.0))
    if "jaw" in allowed_names:
        _orient_joint_x_to_child(jaw, jaw_tip, world_up=(0.0, 0.0, 1.0))

    return {
        "neck1": neck1_target,
        "neck2": neck2_target,
        "head1": head_target,
        "jaw": jaw_target,
        "placed": sorted(allowed_names),
        "reference_cases": reference_cases,
        "height_fractions": {
            "neck2": neck2_height_fraction,
            "head1": head_height_fraction,
            "jaw": jaw_height_fraction,
        },
        "depth_fractions": {
            "neck2": 0.23675388116928572,
            "head1": 0.25,
            "jaw": 0.28,
        },
        "face_relative_height_fractions": {"head1": 0.418, "jaw": 0.398},
        "jaw_depth_fraction_head_to_nose_tip": 0.359,
    }

def orient_studio_teeth_scene_y_up(
    namespace: str = "",
) -> Dict[str, float]:
    """World-align teeth joints with scene Y up and zero jointOrient.

    Teeth are rigid oral anchors rather than down-bone chain joints. Keeping
    their basis scene-aligned makes dental controls predictable even when the
    head and jaw parents carry character-specific roll.
    """
    result = {}
    for name in ("upper_teeth", "lower_teeth"):
        joint = _find_template_joint(name, namespace)
        if not joint or not cmds.objExists(joint):
            continue
        joint = (cmds.ls(joint, long=True) or [joint])[0]
        origin = tuple(cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        _apply_rotate_frame(joint, (
            1.0, 0.0, 0.0, 0.0,
            0.0, 1.0, 0.0, 0.0,
            0.0, 0.0, 1.0, 0.0,
        ), origin)
        result[name] = (
            _joint_world_axes(joint)["y"] * om.MVector(0.0, 1.0, 0.0)
        )
    return result


def _brow_basis(origin, tangent, up, surface):
    """Project head-up onto a patch scaled to the local brow spacing."""
    if surface is not None:
        _closest, normal, _face_id = surface.getClosestPointAndNormal(
            om.MPoint(origin), om.MSpace.kWorld
        )
        base = om.MVector(normal).normal()
        if base.length() <= 1.0e-8:
            return None
        lateral = tangent - base * (tangent * base)
        vertical = up - base * (up * base)
        radius = tangent.length() * 0.25
        normals = om.MVector(base)
        for direction in (lateral, vertical):
            if direction.length() <= 1.0e-8:
                continue
            direction = direction.normal()
            for sign in (-1.0, 1.0):
                sample = om.MPoint(_closest) + direction * (radius * sign)
                _, n, _ = surface.getClosestPointAndNormal(
                    sample, om.MSpace.kWorld
                )
                n = om.MVector(n).normal()
                if n * base > 0.5:
                    normals += n
        z_axis = normals.normal()
    else:
        z_axis = om.MVector(0.0, 0.0, 1.0)
    y_axis = up - z_axis * (up * z_axis)
    if y_axis.length() <= 1.0e-8:
        return None
    y_axis.normalize()
    x_axis = (y_axis ^ z_axis).normal()
    # Keep the established medial-to-lateral X convention on both sides.
    if x_axis * tangent < 0.0:
        x_axis *= -1.0
        z_axis *= -1.0
    z_axis = (x_axis ^ y_axis).normal()
    return x_axis, y_axis, z_axis


def orient_studio_brow_joints(
    mesh: str = "",
    namespace: str = "",
) -> Dict[str, Dict[str, float]]:
    """Prioritize upward forehead tangent Y while retaining mirrored X signs."""
    result = {}
    head_up = om.MVector(0.0, 1.0, 0.0)
    mapped = _brow_nodes(namespace)
    base_joint = mapped.get("head1")
    crown_joint = mapped.get("head1_Tip")
    if base_joint and crown_joint:
        direction = (om.MVector(*cmds.xform(crown_joint, q=True, ws=True, t=True))
                     - om.MVector(*cmds.xform(base_joint, q=True, ws=True, t=True)))
        if direction.length() > 1.0e-8 and direction.normal() * head_up > 0.5:
            head_up = direction.normal()
    surface = _cached_mesh_interior_query(mesh).mesh_fn if mesh else None
    for _, chain, _ in _eye_chains():
        names = [key for key in chain if mapped.get(key)]
        if len(names) < 2:
            continue
        joints = [mapped[key] for key in names]
        positions = [
            om.MVector(*cmds.xform(joint, query=True, worldSpace=True, translation=True))
            for joint in joints
        ]
        previous_y = None
        for index, (name, joint, origin) in enumerate(zip(names, joints, positions)):
            # The adjacent segment sets the sign and sampling radius.
            tangent = (
                positions[index + 1] - origin
                if index < len(positions) - 1
                else origin - positions[index - 1]
            )
            basis = _brow_basis(origin, tangent, head_up, surface)
            if basis is None:
                continue
            x_axis, y_axis, z_axis = basis
            _apply_rotate_frame(joint, [v for axis in basis for v in (*axis, 0.0)], origin, compact=True)

            axes = _joint_world_axes(joint)
            adjacent_y_alignment = (
                axes["y"] * previous_y if previous_y is not None else 1.0
            )
            result[name] = {
                "x_next_brow_alignment": axes["x"] * tangent.normal(),
                "z_surface_normal_alignment": axes["z"] * z_axis,
                "y_surface_tangent_alignment": axes["y"] * y_axis,
                "y_world_up_alignment": axes["y"] * om.MVector(0.0, 1.0, 0.0),
                "adjacent_y_alignment": adjacent_y_alignment,
            }
            previous_y = axes["y"]
    return result


def zero_studio_eyelid_tip_rotates(
    root: str,
) -> Dict[str, Tuple[float, float, float]]:
    """Zero terminal eyelid rotate channels after all orientation passes."""
    nodes = _mapped_eye_nodes(root)
    result = {}
    for name, joint in nodes.items():
        if "eyelidTip" not in name or name.replace("eyelidTip", "eyelid") not in nodes:
            continue
        cmds.joint(joint, edit=True, degreeOfFreedom="xyz")
        for axis in "XYZ":
            plug = "{0}.rotate{1}".format(joint, axis)
            try:
                cmds.setAttr(plug, lock=False)
            except (RuntimeError, ValueError):
                pass
        cmds.setAttr(joint + ".rotate", 0.0, 0.0, 0.0)
        result[name] = tuple(
            float(cmds.getAttr("{0}.rotate{1}".format(joint, axis)))
            for axis in "XYZ"
        )
    return result


def orient_studio_surface_face_joints(
    mesh: str,
    root: str,
) -> Dict[str, Dict[str, float]]:
    """Keep cheek and under-eye X axes tangent to the facial surface."""
    if not mesh or not cmds.objExists(mesh):
        return {}
    query = _cached_mesh_interior_query(mesh)
    joints = [root] + (
        cmds.listRelatives(root, allDescendents=True, type="joint", fullPath=True)
        or []
    )
    by_name = {
        _short_name(joint).split(":")[-1]: joint for joint in joints
    }
    result = {}

    def apply(joint: str, _tangent_reference: om.MVector) -> None:
        name = _short_name(joint).split(":")[-1]
        origin = om.MVector(*cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        _closest, normal, _face_id = query.mesh_fn.getClosestPointAndNormal(
            om.MPoint(origin), om.MSpace.kWorld
        )
        z_axis = om.MVector(normal).normal()
        tangent_up = om.MVector(0.0, 1.0, 0.0)
        tangent_up -= z_axis * (tangent_up * z_axis)
        if tangent_up.length() <= 1.0e-8:
            current_y = _joint_world_axes(joint)["y"]
            tangent_up = current_y - z_axis * (current_y * z_axis)
        if tangent_up.length() <= 1.0e-8:
            return
        y_axis = tangent_up.normal()
        x_axis = (y_axis ^ z_axis).normal()
        z_axis = (x_axis ^ y_axis).normal()
        basis = [v for axis in (x_axis, y_axis, z_axis) for v in (*axis, 0.0)]
        _apply_rotate_frame(joint, basis, origin, compact=True)
        axes = _joint_world_axes(joint)
        result[name] = {
            "x_surface_tangent_alignment": abs(float(axes["x"] * x_axis)),
            "y_outward_view_up_alignment": float(axes["y"] * y_axis),
            "z_surface_normal_alignment": abs(float(axes["z"] * z_axis)),
        }

    for side in ("l", "r"):
        under_rows = []
        for name, joint in by_name.items():
            match = re.match(
                r"^{0}_under_?eye_?(\d+)$".format(side),
                name,
                re.IGNORECASE,
            )
            if match:
                under_rows.append((int(match.group(1)), joint))
        under_rows.sort(key=lambda row: row[0])
        under_joints = [joint for _index, joint in under_rows]
        for index, joint in enumerate(under_joints):
            if not joint:
                continue
            origin = om.MVector(*cmds.xform(
                joint, query=True, worldSpace=True, translation=True
            ))
            neighbor = (
                under_joints[index + 1]
                if index < len(under_joints) - 1 and under_joints[index + 1]
                else under_joints[index - 1] if index > 0 else None
            )
            tangent = (
                om.MVector(*cmds.xform(
                    neighbor, query=True, worldSpace=True, translation=True
                )) - origin
                if neighbor else _joint_world_axes(joint)["x"]
            )
            apply(joint, tangent)
        for name, joint in by_name.items():
            if re.match(
                r"^{0}_.+cheek.*$".format(side), name, re.IGNORECASE
            ):
                apply(joint, _joint_world_axes(joint)["x"])
    return result


def _lip_curve_bases(points):
    """Fit outward X to the mapped mouth arcs, keeping projected Y upright.

    Blend the immediate secant with the wider neighborhood. The corner has a
    single frame shared by the upper and lower lip, so average their incoming
    directions. The center anchors keep their existing grid convention.
    """
    directions = {}
    up = om.MVector(0, 1, 0)
    for arc in _lip_arcs():
        if arc[0] not in points or arc[-1] not in points:
            continue
        roles = [role for role in arc if role in points]
        path = [om.MVector(*points[role]) for role in roles]
        last = len(path) - 1
        outward = path[-1] - path[0]
        if outward.length() < 1e-8:
            continue
        for i, role in enumerate(roles[1:], 1):
            near = path[min(i + 1, last)] - path[i - 1]
            wide = path[min(i + 2, last)] - path[max(i - 2, 0)]
            tangent = near * 2.0 + wide
            if tangent.length() < 1e-8 or tangent * outward <= 0:
                # Never reverse the frame across a coincident or folded span.
                tangent = outward
            directions[role] = directions.get(role, om.MVector()) + tangent.normal()

    result = {}
    for role, direction in directions.items():
        x = direction.normal()
        normal = x ^ up
        if normal.length() > 1e-8:
            z = normal.normal()
            result[role] = (x, z ^ x, z)
    return result


def orient_studio_face_local_y_up(root: str) -> Dict[str, Dict[str, float]]:
    """Orient side facial joints to the studio's mirrored X/Y/Z convention.

    The lateral axis is derived from the eye landmarks so this remains aligned
    to the character when the mesh is rotated in the scene. Left-side joints
    use outward lateral X, world-up Y, and forward Z; right-side joints use
    the mirrored X and Z directions with Y still up. Centerline face joints
    retain their X aim and roll Y toward projected world-up. The lips follow
    the mapped mouth curves. Joint positions and child world matrices are preserved.
    """
    if not root or not cmds.objExists(root):
        return {}
    face_pattern = re.compile(
        r"(?:eye|brow|lid|eyelid|cheek|nose|lip|mouth|jaw|chin|ear|temple|face)",
        re.IGNORECASE,
    )
    joints = [root] + (
        cmds.listRelatives(root, allDescendents=True, type="joint", fullPath=True)
        or []
    )
    world_up = om.MVector(0.0, 1.0, 0.0)
    eye_nodes = _mapped_eye_nodes(root)
    left_eye, right_eye = (eye_nodes.get(eye) for eye, _, _ in _eye_chains())
    lateral_axis = None
    if left_eye and right_eye:
        left_pos = om.MVector(*cmds.xform(
            left_eye, query=True, worldSpace=True, translation=True
        ))
        right_pos = om.MVector(*cmds.xform(
            right_eye, query=True, worldSpace=True, translation=True
        ))
        lateral_axis = left_pos - right_pos
        lateral_axis -= world_up * (lateral_axis * world_up)
        if lateral_axis.length() > 1.0e-6:
            lateral_axis.normalize()
        else:
            lateral_axis = None
    if lateral_axis is None:
        # The normal production scenes are world-aligned; keep a deterministic
        # fallback for partial rigs that do not contain both eye anchors.
        lateral_axis = om.MVector(1.0, 0.0, 0.0)
    lip_nodes = _mapped_lip_nodes(root)
    facial_nodes = dict(lip_nodes)
    facial_nodes.update({k: v for k, v in eye_nodes.items() if k not in ("head1", "head1_Tip")})
    facial_roles = {node: role for role, node in facial_nodes.items()}
    lip_bases = _lip_curve_bases({
        role: cmds.xform(node, query=True, worldSpace=True, translation=True)
        for role, node in lip_nodes.items()
    })
    result = {}
    for joint in joints:
        name = facial_roles.get(joint, _short_name(joint).split(":")[-1])
        if name in facial_nodes and joint != facial_nodes[name]:
            continue  # A different DAG path owns this mapped role.
        if not face_pattern.search(name):
            continue
        if re.search(r"(?:eyelid|lid)", name, re.IGNORECASE):
            # The eyelid chains use the template's local frames to follow the
            # eyelid arcs; do not force them into the mirrored facial side frame.
            result[name] = {"skipped": 1.0, "reason_template_eyelid_frame": 1.0}
            continue
        axes = _joint_world_axes(joint)
        side_match = re.match(r"^([lr])_", name, re.IGNORECASE)
        side = side_match.group(1).lower() if side_match else None
        if name in lip_bases:
            x_axis = lip_bases[name][0]
        elif side in ("l", "r"):
            x_axis = om.MVector(lateral_axis)
            if side == "r":
                x_axis *= -1.0
        else:
            x_axis = om.MVector(axes["x"]).normal()
        y_axis = world_up - x_axis * (world_up * x_axis)
        if y_axis.length() <= 1.0e-6:
            # For a bone nearly parallel to world-up, keep its existing roll;
            # there is no well-defined projected-up direction in that case.
            result[name] = {"skipped": 1.0, "reason_parallel_to_world_up": 1.0}
            continue
        y_axis.normalize()
        z_axis = (x_axis ^ y_axis).normal()
        # Re-orthogonalize to remove numerical drift and retain a right-handed
        # frame. This changes roll only: local X remains the original vector.
        y_axis = (z_axis ^ x_axis).normal()
        origin = cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        )
        basis = [
            x_axis.x, x_axis.y, x_axis.z, 0.0,
            y_axis.x, y_axis.y, y_axis.z, 0.0,
            z_axis.x, z_axis.y, z_axis.z, 0.0,
        ]
        _apply_rotate_frame(joint, basis, origin, compact=True)
        axes_after = _joint_world_axes(joint)
        result[name] = {
            "local_x_target_alignment": float(axes_after["x"] * x_axis),
            "local_y_projected_up_alignment": float(axes_after["y"] * y_axis),
            "local_y_world_up_component": float(axes_after["y"] * world_up),
            "local_z_target_alignment": float(axes_after["z"] * z_axis),
            "world_position_preserved": float((
                om.MVector(*cmds.xform(
                    joint, query=True, worldSpace=True, translation=True
                )) - om.MVector(*origin)
            ).length()),
        }
    return result
