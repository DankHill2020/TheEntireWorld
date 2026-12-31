"""Check the fitted skeleton for drift, joint alignment and mesh clearance."""

from __future__ import annotations
import re
from typing import Dict, Optional
import maya.cmds as cmds
import maya.api.OpenMaya as om
from maya_tools.Rigging import joint_placement_ml

from .finger_bend import (
    _projected_chain_plane_deviation,
    _studio_finger_chains,
)
from .joint_axes import (
    _joint_world_axes,
    _rotate_vector_between_directions,
    _capture_studio_joint_positions,
)
from .joint_mapping import (
    _short_name,
    _find_template_joint,
)
from .joint_roll import (
    solve_template_joint_roll_vectors,
    _reference_roll_basis,
    _reference_z_basis,
)
from .mesh_sections import (
    get_mesh_bounds,
    _recenter_along_direction,
    _cached_mesh_interior_query,
)
from .reference_landmarks import (
    solve_reference_thumb_knuckle_z_vectors,
)
from .skeleton_layout import (
    Vector3,
    BEND_AXIS_ATTR,
)
from .template_points import (
    extract_studio_template_joint_axes,
)


def validate_studio_final_joint_placement(
    mesh: str,
    root: str,
    fitted_positions: Optional[Dict[str, Vector3]] = None,
    stage: str = "final",
    validate_orientations: bool = False,
    validate_center_face_alignment: bool = True,
    validate_fingertip_centering: bool = True,
    validate_neck2_midpoint: bool = True,
    validate_nose_root_local_zero: bool = True,
) -> Dict[str, object]:
    """Reject post-fit hierarchy drift and grossly displaced joint pivots."""
    bounds = get_mesh_bounds(mesh)
    height = max(float(bounds["height"]), 1.0e-8)
    position_tolerance = max(height * 1.0e-5, 1.0e-5)
    # Rotation values are degrees, not scene units.  Keeping their tolerance
    # tied to the much smaller mesh-position epsilon rejects harmless Euler
    # decomposition residue (for example 0.009 degrees on an otherwise
    # planar elbow) even when the actual frame matches the production atlas.
    rotation_tolerance = 0.02
    fingertip_tolerance = max(
        position_tolerance,
        height * (1.0e-4 if stage == "final" else 1.0e-3),
    )
    bounds_tolerance = max(height * 0.0025, 1.0e-4)
    mesh_query = _cached_mesh_interior_query(mesh)
    current = _capture_studio_joint_positions(root)
    if stage == "final" and "origin" in current:
        origin = current["origin"]
        if not joint_placement_ml.finite_point(origin) or max(map(abs, origin)) > 1.0e-6:
            raise RuntimeError(f"Rig origin must remain at world zero, found {origin}.")
    movable_terminals = re.compile(
        r"^(?:l|r)_(?:(?:index|middle|ring|pinky)_05|thumb_04)$",
        re.IGNORECASE,
    )
    drift = {}
    for name, before in (fitted_positions or {}).items():
        after = current.get(name)
        if after is None or movable_terminals.match(name):
            continue
        delta = (om.MVector(*after) - om.MVector(*before)).length()
        if delta > position_tolerance:
            drift[name] = float(delta)

    outside_bounds = {}
    for name, point in current.items():
        # Toe tips are deliberate terminal extensions beyond the toe mesh.
        # They define the end of the foot chain and are expected to sit outside
        # the body surface, so mesh bounds are not a valid placement test.
        if name == "origin" or name.lower().endswith("_toetip"):
            continue
        joint_bounds_tolerance = max(
            bounds_tolerance,
            height * 0.01 if name == "head1_Tip" else 0.0,
        )
        if not (
            bounds["min"].x - joint_bounds_tolerance <= point[0]
            <= bounds["max"].x + joint_bounds_tolerance
            and bounds["min"].y - joint_bounds_tolerance <= point[1]
            <= bounds["max"].y + joint_bounds_tolerance
            and bounds["min"].z - joint_bounds_tolerance <= point[2]
            <= bounds["max"].z + joint_bounds_tolerance
        ):
            outside_bounds[name] = point

    orientation_issues = {}
    if validate_orientations:
        root_leaf = root.split("|")[-1]
        root_namespace = root_leaf.rsplit(":", 1)[0] if ":" in root_leaf else ""
        locked_channels = {}
        validation_joints = [root] + (
            cmds.listRelatives(root, ad=True, type="joint", fullPath=True) or []
        )
        for joint in validation_joints:
            locked = []
            for attribute in (
                "translateX", "translateY", "translateZ",
                "rotateX", "rotateY", "rotateZ",
                "scaleX", "scaleY", "scaleZ",
            ):
                plug = "{0}.{1}".format(joint, attribute)
                if cmds.objExists(plug) and cmds.getAttr(plug, lock=True):
                    locked.append(attribute)
            if locked:
                locked_channels[_short_name(joint)] = locked
        if locked_channels:
            orientation_issues["locked_transform_channels"] = locked_channels
        nonzero_orientation_channels = {}
        for joint in validation_joints:
            short_name = _short_name(joint).split(":")[-1]
            joint_orient = tuple(float(value) for value in cmds.getAttr(
                joint + ".jointOrient"
            )[0])
            rotate_axis = tuple(float(value) for value in cmds.getAttr(
                joint + ".rotateAxis"
            )[0])
            if (
                max(abs(value) for value in joint_orient) > position_tolerance
                or max(abs(value) for value in rotate_axis) > position_tolerance
            ):
                nonzero_orientation_channels[_short_name(joint)] = {
                    "jointOrient": joint_orient,
                    "rotateAxis": rotate_axis,
                }
        if nonzero_orientation_channels:
            orientation_issues["nonzero_joint_orientation_channels"] = (
                nonzero_orientation_channels
            )
        # Twist joints are positional samples along a parent segment. Their
        # rest frame follows the parent, so they must never carry a default
        # Euler rotation of their own. Keep this explicit even though the
        # final placement pass also zeroes the channels.
        twist_rotations = {}
        for joint in validation_joints:
            short_name = _short_name(joint).split(":")[-1].lower()
            if "twist" not in short_name or "corrective" in short_name or "twistcor" in short_name:
                continue
            rotate = tuple(float(value) for value in cmds.getAttr(
                joint + ".rotate"
            )[0])
            if max(abs(value) for value in rotate) > rotation_tolerance:
                twist_rotations[_short_name(joint)] = rotate
        if twist_rotations:
            orientation_issues["nonzero_twist_rotations"] = twist_rotations
        # The center chain uses X down-bone and one continuous Y-forward
        # convention.  Neck/head roll must match spine5_Tip rather than an
        # unrelated local Euler value, otherwise pose matching twists at the
        # neck boundary.
        spine_tip = _find_template_joint("spine5_Tip", root_namespace)
        spine_forward = (
            _joint_world_axes(spine_tip)["y"]
            if spine_tip else om.MVector(0.0, 0.0, 1.0)
        )
        if spine_forward.length() > 1.0e-8:
            spine_forward.normalize()
        for name in ("neck1", "neck2", "head1", "head1_Tip"):
            joint = _find_template_joint(name, root_namespace)
            if not joint:
                continue
            axes = _joint_world_axes(joint)
            expected_forward = spine_forward - (
                axes["x"] * (spine_forward * axes["x"])
            )
            if expected_forward.length() <= 1.0e-8:
                continue
            expected_forward.normalize()
            forward_dot = float(axes["y"] * expected_forward)
            if forward_dot < 0.999:
                orientation_issues[name + "_forward_y"] = {
                    "spine_forward_y_dot": forward_dot,
                }
        for parent_name, child_name in (
            ("neck1", "neck2"),
            ("neck2", "head1"),
            ("head1", "head1_Tip"),
        ):
            parent = _find_template_joint(parent_name, root_namespace)
            child = _find_template_joint(child_name, root_namespace)
            if not parent or not child:
                continue
            parent_point = om.MVector(*cmds.xform(
                parent, query=True, worldSpace=True, translation=True
            ))
            child_point = om.MVector(*cmds.xform(
                child, query=True, worldSpace=True, translation=True
            ))
            direction = child_point - parent_point
            local_translate = tuple(float(value) for value in cmds.getAttr(
                child + ".translate"
            )[0])
            local_tolerance = max(abs(local_translate[0]), 1.0) * 1.0e-6
            aim_dot = (
                float(_joint_world_axes(parent)["x"] * direction.normal())
                if direction.length() > 1.0e-8 else 0.0
            )
            if (
                aim_dot < 0.999
                or local_translate[0] <= 0.0
                or abs(local_translate[1]) > local_tolerance
                or abs(local_translate[2]) > local_tolerance
            ):
                orientation_issues[parent_name] = {
                    "x_aim_dot": aim_dot,
                    "child_translate": local_translate,
                }
        neck1 = _find_template_joint("neck1", root_namespace)
        neck2 = _find_template_joint("neck2", root_namespace)
        head1 = _find_template_joint("head1", root_namespace)
        if validate_neck2_midpoint and neck1 and neck2 and head1:
            neck1_point = om.MVector(*cmds.xform(
                neck1, query=True, worldSpace=True, translation=True
            ))
            neck2_point = om.MVector(*cmds.xform(
                neck2, query=True, worldSpace=True, translation=True
            ))
            head1_point = om.MVector(*cmds.xform(
                head1, query=True, worldSpace=True, translation=True
            ))
            midpoint_error = (
                neck2_point - ((neck1_point + head1_point) * 0.5)
            ).length()
            neck1_axes = _joint_world_axes(neck1)
            neck2_axes = _joint_world_axes(neck2)
            frame_dots = {
                axis: float(neck1_axes[axis] * neck2_axes[axis])
                for axis in ("x", "y", "z")
            }
            if (
                midpoint_error > position_tolerance
                or min(frame_dots.values()) < 0.999999
            ):
                orientation_issues["neck2_midpoint_frame"] = {
                    "midpoint_error": float(midpoint_error),
                    "neck1_axis_dots": frame_dots,
                }
        center_joint = _find_template_joint("spine5_Tip", root_namespace)
        center_x = (
            float(cmds.xform(
                center_joint, query=True, worldSpace=True, translation=True
            )[0])
            if center_joint else float(bounds["center"].x)
        )
        center_body_names = (
            "spine1", "spine3", "spine5", "spine5_Tip",
            "neck1", "neck2", "head1", "head1_Tip",
        )
        for name in center_body_names:
            joint = _find_template_joint(name, root_namespace)
            if not joint:
                continue
            point_x = float(cmds.xform(
                joint, query=True, worldSpace=True, translation=True
            )[0])
            world_x_lean = abs(float(
                _joint_world_axes(joint)["x"] * om.MVector(1.0, 0.0, 0.0)
            ))
            if validate_center_face_alignment and (
                abs(point_x - center_x) > position_tolerance
                or world_x_lean > 1.0e-5
            ):
                orientation_issues[name + "_center_plane"] = {
                    "world_x": point_x,
                    "center_x": center_x,
                    "x_axis_world_x_component": world_x_lean,
                }
        grid_names = (
            "nose_root", "nose_upper", "nose_tip", "nose_base",
            "c_upper_lip", "c_lower_lip", "upper_teeth", "lower_teeth",
        )
        for name in grid_names:
            joint = _find_template_joint(name, root_namespace)
            if not joint:
                continue
            axes = _joint_world_axes(joint)
            dots = (
                float(axes["x"] * om.MVector(1.0, 0.0, 0.0)),
                float(axes["y"] * om.MVector(0.0, 1.0, 0.0)),
                float(axes["z"] * om.MVector(0.0, 0.0, 1.0)),
            )
            point_x = float(cmds.xform(
                joint, query=True, worldSpace=True, translation=True
            )[0])
            if validate_center_face_alignment and (
                min(dots) < 0.999999
                or abs(point_x - center_x) > position_tolerance
            ):
                orientation_issues[name + "_grid_alignment"] = {
                    "axis_dots": dots,
                    "world_x": point_x,
                    "center_x": center_x,
                }
        for name, axis in (
            ("nose_root", "Z"),
            ("nose_upper", "X"),
            ("nose_tip", "X"),
            ("nose_base", "X"),
        ):
            if name == "nose_root" and not validate_nose_root_local_zero:
                continue
            joint = _find_template_joint(name, root_namespace)
            if not joint:
                continue
            value = float(cmds.getAttr(
                "{0}.translate{1}".format(joint, axis)
            ))
            if abs(value) > position_tolerance:
                orientation_issues[name + "_local_translate"] = {
                    "axis": axis.lower(),
                    "value": value,
                }
        for side in ("l", "r"):
            aim_sign = 1.0 if side == "l" else -1.0
            names = [
                "{0}_clavicle".format(side),
                "{0}_upperarm".format(side),
                "{0}_lowerarm".format(side),
                "{0}_hand".format(side),
                "{0}_handTip".format(side),
            ]
            chain = [_find_template_joint(name, root_namespace) for name in names]
            desired_x = {}
            for name, parent, child in zip(names[:-1], chain[:-1], chain[1:]):
                if not parent or not child:
                    continue
                segment = om.MVector(*cmds.xform(
                    child, query=True, worldSpace=True, translation=True
                )) - om.MVector(*cmds.xform(
                    parent, query=True, worldSpace=True, translation=True
                ))
                if segment.length() > 1.0e-8:
                    desired_x[name] = segment.normal() * aim_sign
            reference_roll = solve_template_joint_roll_vectors(desired_x)
            segment_dots = {}
            for name, joint in zip(names[:-1], chain[:-1]):
                if not joint or name not in desired_x:
                    continue
                axes = _joint_world_axes(joint)
                dots = {"x": float(axes["x"] * desired_x[name])}
                if name in reference_roll and name not in (
                    "{0}_upperarm".format(side),
                    "{0}_lowerarm".format(side),
                ) and not name.endswith(("_thigh", "_knee")):
                    expected = _reference_roll_basis(
                        desired_x[name], reference_roll[name]
                    )
                    dots.update({
                        "y": float(axes["y"] * expected[1]),
                        "z": float(axes["z"] * expected[2]),
                    })
                segment_dots[name] = dots
            signed_x = [
                float(cmds.getAttr(joint + ".translateX"))
                for joint in chain[1:4] if joint
            ]
            expected_sign = 1.0 if side == "l" else -1.0
            elbow_contract = {}
            lowerarm = chain[2]
            hand = chain[3]
            if lowerarm and hand:
                rotate = tuple(float(value) for value in cmds.getAttr(
                    lowerarm + ".rotate"
                )[0])
                joint_orient = tuple(float(value) for value in cmds.getAttr(
                    lowerarm + ".jointOrient"
                )[0])
                rotate_axis = tuple(float(value) for value in cmds.getAttr(
                    lowerarm + ".rotateAxis"
                )[0])
                preferred = tuple(float(value) for value in cmds.getAttr(
                    lowerarm + ".preferredAngle"
                )[0])
                elbow_translate = tuple(float(value) for value in cmds.getAttr(
                    lowerarm + ".translate"
                )[0])
                hand_translate = tuple(float(value) for value in cmds.getAttr(
                    hand + ".translate"
                )[0])
                dof = cmds.joint(
                    lowerarm, query=True, degreeOfFreedom=True
                ) or []
                dof = "".join(dof) if isinstance(dof, (list, tuple)) else str(dof)
                bend_axis = (
                    str(cmds.getAttr(lowerarm + "." + BEND_AXIS_ATTR) or "")
                    if cmds.attributeQuery(BEND_AXIS_ATTR, node=lowerarm, exists=True)
                    else ""
                )
                if (
                    bend_axis.lower() != "z"
                    or abs(elbow_translate[1]) > position_tolerance
                    or abs(elbow_translate[2]) > position_tolerance
                    or abs(hand_translate[1]) > position_tolerance
                    or abs(hand_translate[2]) > position_tolerance
                    or dof.lower() != "xyz"
                    or abs(rotate[0]) > rotation_tolerance
                    or abs(rotate[1]) > rotation_tolerance
                    or max(abs(value) for value in joint_orient) > rotation_tolerance
                    or max(abs(value) for value in rotate_axis) > rotation_tolerance
                    or max(abs(value) for value in preferred) > position_tolerance
                ):
                    elbow_contract = {
                        "rotate": rotate,
                        "jointOrient": joint_orient,
                        "rotateAxis": rotate_axis,
                        "preferredAngle": preferred,
                        "elbowTranslate": elbow_translate,
                        "handTranslate": hand_translate,
                        "degreesOfFreedom": dof,
                        "bendAxis": bend_axis,
                    }
                upperarm = chain[1]
                if upperarm and names[1] in desired_x and names[2] in desired_x:
                    plane_z = desired_x[names[1]] ^ desired_x[names[2]]
                    if plane_z.length() > 1.0e-8:
                        plane_z.normalize()
                        upper_z = _joint_world_axes(upperarm)["z"]
                        lower_z = _joint_world_axes(lowerarm)["z"]
                        plane_dots = (
                            float(upper_z * plane_z),
                            float(lower_z * plane_z),
                        )
                        if min(plane_dots) < 0.999:
                            elbow_contract["planeZDots"] = plane_dots
            if any(
                min(dots.values()) < 0.98
                for dots in segment_dots.values()
            ) or any(
                value * expected_sign <= 0.0 for value in signed_x
            ) or elbow_contract:
                orientation_issues["{0}_arm_reference_frame".format(side)] = {
                    "axis_dots": segment_dots,
                    "signed_translate_x": signed_x,
                    "elbow_reference_contract": elbow_contract,
                }
        finger_chains = _studio_finger_chains(root_namespace)
        finger_desired_x = {}
        template_axes = extract_studio_template_joint_axes()
        for chain_name, chain in finger_chains.items():
            side = chain_name.split("_", 1)[0]
            previous = None
            for parent, child in zip(chain[:-1], chain[1:]):
                segment = om.MVector(*cmds.xform(
                    child, query=True, worldSpace=True, translation=True
                )) - om.MVector(*cmds.xform(
                    parent, query=True, worldSpace=True, translation=True
                ))
                # A tip can be centered and its axes perfectly aligned while
                # the final bone points back into the hand in the bind pose.
                if (child == chain[-1] and previous is not None
                        and previous * segment <= 0.0):
                    orientation_issues[chain_name + "_terminal_direction"] = {
                        "joint": _short_name(child), "dot": float(previous * segment),
                    }
                previous = segment
                if segment.length() > 1.0e-8:
                    authored_offset = template_axes.get(
                        _short_name(child), {}
                    ).get("translate")
                    aim_sign = 1.0 if side == "l" else -1.0
                    if (
                        authored_offset
                        and abs(float(authored_offset[0])) > 1.0e-8
                    ):
                        aim_sign = (
                            1.0 if float(authored_offset[0]) > 0.0 else -1.0
                        )
                    finger_desired_x[_short_name(parent)] = (
                        segment.normal() * aim_sign
                    )
            if len(chain) >= 2:
                terminal_name = _short_name(chain[-1])
                parent_name = _short_name(chain[-2])
                if parent_name in finger_desired_x:
                    finger_desired_x[terminal_name] = om.MVector(
                        finger_desired_x[parent_name]
                    )
        thumb_knuckle_z = solve_reference_thumb_knuckle_z_vectors(mesh)
        for chain_name, chain in finger_chains.items():
            side = chain_name.split("_", 1)[0]
            digit = chain_name.split("_", 1)[1]
            thumb_shared_z = None
            if digit == "thumb" and len(chain) > 1:
                thumb_base_name = _short_name(chain[1])
                authored = template_axes.get(thumb_base_name, {})
                authored_x = authored.get("x")
                authored_z = authored.get("z")
                target_x = finger_desired_x.get(thumb_base_name)
                if authored_x and authored_z and target_x is not None:
                    transported = _rotate_vector_between_directions(
                        om.MVector(*authored_z),
                        om.MVector(*authored_x),
                        om.MVector(target_x).normal(),
                    )
                    target_x = om.MVector(target_x).normal()
                    transported -= target_x * (transported * target_x)
                    if transported.length() > 1.0e-8:
                        transported.normalize()
                        thumb_shared_z = (
                            transported.x, transported.y, transported.z
                        )
            if thumb_shared_z is None and digit == "thumb" and len(chain) > 1:
                thumb_shared_z = thumb_knuckle_z.get(_short_name(chain[1]))
            chain_dots = {}
            local_offset_issues = {}
            hinge_issues = {}
            tip_center_issue = {}
            for index, joint in enumerate(chain[1:], start=1):
                name = _short_name(joint)
                if name not in finger_desired_x:
                    continue
                axes = _joint_world_axes(joint)
                dots = {"x": float(axes["x"] * finger_desired_x[name])}
                authored_axes = template_axes.get(name, {})
                authored_x = authored_axes.get("x")
                authored_y = authored_axes.get("y")
                authored_z = authored_axes.get("z")
                reference_axis = (
                    thumb_shared_z if digit == "thumb"
                    else (authored_z or authored_y)
                )
                if reference_axis and (digit == "thumb" or authored_x):
                    target_x = om.MVector(finger_desired_x[name]).normal()
                    transported = (
                        om.MVector(*reference_axis)
                        if digit == "thumb"
                        else _rotate_vector_between_directions(
                            om.MVector(*reference_axis),
                            om.MVector(*authored_x),
                            target_x,
                        )
                    )
                    transported -= target_x * (transported * target_x)
                    if transported.length() > 1.0e-8:
                        transported.normalize()
                        expected = (
                            _reference_z_basis(target_x, transported)
                            if authored_z
                            else _reference_roll_basis(target_x, transported)
                        )
                        dots.update({
                            "y": float(axes["y"] * expected[1]),
                            "z": float(axes["z"] * expected[2]),
                        })
                chain_dots[name] = dots
                if index > 0:
                    translate_y = float(cmds.getAttr(joint + ".translateY"))
                    translate_z = float(cmds.getAttr(joint + ".translateZ"))
                    if (
                        abs(translate_y) > position_tolerance
                        or abs(translate_z) > position_tolerance
                    ):
                        local_offset_issues[name] = (translate_y, translate_z)
            # Every articulated pivot, including the terminal, stays in the
            # shared 02-to-05 curl plane. The terminal is centered first, then
            # its small residual is judged against the mesh-section check.
            planar_chain = chain[1:]
            plane_deviation = _projected_chain_plane_deviation(planar_chain)
            plane_tolerance = max(position_tolerance, height * 0.005)
            hinge_joints = chain[1:]
            for joint in hinge_joints:
                dof = cmds.joint(
                    joint, query=True, degreeOfFreedom=True
                ) or []
                dof = "".join(dof) if isinstance(dof, (list, tuple)) else str(dof)
                bend_axis = (
                    str(cmds.getAttr(joint + "." + BEND_AXIS_ATTR) or "")
                    if cmds.attributeQuery(BEND_AXIS_ATTR, node=joint, exists=True)
                    else ""
                )
                rotate = tuple(float(value) for value in cmds.getAttr(
                    joint + ".rotate"
                )[0])
                axes = _joint_world_axes(joint)
                shared_plane_dot = 1.0
                standard_frame_dots = None
                joint_name = _short_name(joint)
                desired_x = finger_desired_x.get(joint_name)
                authored_axes = template_axes.get(joint_name, {})
                authored_x = authored_axes.get("x")
                authored_y = authored_axes.get("y")
                authored_z = authored_axes.get("z")
                reference_axis = (
                    thumb_shared_z if digit == "thumb"
                    else (authored_z or authored_y)
                )
                if (
                    desired_x is not None and reference_axis
                    and (digit == "thumb" or authored_x)
                ):
                    target_x = om.MVector(desired_x).normal()
                    transported = (
                        om.MVector(*reference_axis)
                        if digit == "thumb"
                        else _rotate_vector_between_directions(
                            om.MVector(*reference_axis),
                            om.MVector(*authored_x),
                            target_x,
                        )
                    )
                    transported -= target_x * (transported * target_x)
                    if transported.length() > 1.0e-8:
                        transported.normalize()
                        expected = (
                            _reference_z_basis(target_x, transported)
                            if authored_z
                            else _reference_roll_basis(target_x, transported)
                        )
                        if digit == "thumb":
                            shared_plane_dot = float(
                                axes["z"] * expected[2]
                            )
                        standard_frame_dots = {
                            "x": float(axes["x"] * expected[0]),
                            "y": float(axes["y"] * expected[1]),
                            "z": float(axes["z"] * expected[2]),
                        }
                # Do not lock animator channels to enforce curl-axis policy.
                # Maya therefore reports XYZ DOFs while the intended axis is
                # carried by BEND_AXIS_ATTR and the neutral rest frame.
                expected_dof = "xyz"
                if (
                    dof.lower() != expected_dof
                    or bend_axis.lower() != "z"
                    or shared_plane_dot < 0.999
                    or (
                        standard_frame_dots is not None
                        and min(standard_frame_dots.values()) < 0.98
                    )
                ):
                    hinge_issues[_short_name(joint)] = {
                        "degreesOfFreedom": dof,
                        "bendAxis": bend_axis,
                        "rotate": rotate,
                        "sharedPlaneZDot": shared_plane_dot,
                        "standardFrameDots": standard_frame_dots,
                    }
            if chain and validate_fingertip_centering:
                tip = chain[-1]
                tip_position = tuple(cmds.xform(
                    tip, query=True, worldSpace=True, translation=True
                ))
                parent_position = tuple(cmds.xform(
                    chain[-2], query=True, worldSpace=True, translation=True
                )) if len(chain) > 1 else tip_position
                direction = om.MVector(*tip_position) - om.MVector(*parent_position)
                hand = _find_template_joint(
                    "{0}_hand".format(chain_name.split("_", 1)[0]),
                    root_namespace,
                )
                if direction.length() > 1.0e-8 and hand:
                    segment_length = direction.length()
                    direction.normalize()
                    hand_axes = _joint_world_axes(hand)
                    up_axis = om.MVector(hand_axes["y"])
                    up_axis -= direction * (up_axis * direction)
                    if up_axis.length() > 1.0e-8:
                        up_axis.normalize()
                        side_axis = direction ^ up_axis
                        side_axis.normalize()
                        local_limit = max(
                            segment_length * 0.75,
                            mesh_query.tolerance * 20.0,
                        )
                        expected = tip_position
                        success = True
                        for _pass in range(2):
                            expected, _clearance, up_ok = _recenter_along_direction(
                                mesh_query, expected, up_axis,
                                max_offset=local_limit,
                            )
                            if not up_ok:
                                success = False
                                break
                            expected, _clearance, side_ok = _recenter_along_direction(
                                mesh_query, expected, side_axis,
                                max_offset=local_limit,
                            )
                            if not side_ok:
                                success = False
                                break
                        offset = om.MVector(*tip_position) - om.MVector(*expected)
                        if success and (
                            abs(offset * up_axis) > fingertip_tolerance
                            or abs(offset * side_axis) > fingertip_tolerance
                        ):
                            tip_center_issue = {
                                "joint": _short_name(tip),
                                "crossSectionOffset": (
                                    float(offset * up_axis),
                                    float(offset * side_axis),
                                ),
                                "expected": tuple(float(value) for value in expected),
                            }
            if any(
                min(dots.values()) < 0.98 for dots in chain_dots.values()
            ) or local_offset_issues or hinge_issues or tip_center_issue or plane_deviation > plane_tolerance:
                orientation_issues[chain_name + "_reference_frame"] = {
                    "axis_dots": chain_dots,
                    "off_axis_local_offsets": local_offset_issues,
                    "hinge_dofs": hinge_issues,
                    "fingertip_center": tip_center_issue,
                    "plane_deviation_02_05": plane_deviation,
                    "plane_tolerance_02_05": plane_tolerance,
                }
        for side in ("l", "r"):
            aim_sign = 1.0 if side == "l" else -1.0
            names = [
                "{0}_thigh".format(side),
                "{0}_knee".format(side),
                "{0}_ankle".format(side),
                "{0}_toe".format(side),
                "{0}_toeTip".format(side),
            ]
            chain = [_find_template_joint(name, root_namespace) for name in names]
            desired_x = {}
            for name, parent, child in zip(names[:-1], chain[:-1], chain[1:]):
                if not parent or not child:
                    continue
                segment = om.MVector(*cmds.xform(
                    child, query=True, worldSpace=True, translation=True
                )) - om.MVector(*cmds.xform(
                    parent, query=True, worldSpace=True, translation=True
                ))
                if segment.length() > 1.0e-8:
                    desired_x[name] = segment.normal() * aim_sign
            reference_roll = solve_template_joint_roll_vectors(desired_x)
            segment_dots = {}
            for name, joint in zip(names[:-1], chain[:-1]):
                if not joint or name not in desired_x:
                    continue
                axes = _joint_world_axes(joint)
                dots = {"x": float(axes["x"] * desired_x[name])}
                if name in reference_roll and not name.endswith(
                    ("_thigh", "_knee", "_toe")
                ):
                    expected = _reference_roll_basis(
                        desired_x[name], reference_roll[name]
                    )
                    dots.update({
                        "y": float(axes["y"] * expected[1]),
                        "z": float(axes["z"] * expected[2]),
                    })
                segment_dots[name] = dots
            signed_x = [
                float(cmds.getAttr(joint + ".translateX"))
                for joint in chain[1:] if joint
            ]
            off_axis_translates = {
                _short_name(joint): tuple(float(value) for value in cmds.getAttr(
                    joint + ".translate"
                )[0])[1:]
                for joint in chain[1:] if joint
                if max(abs(float(value)) for value in cmds.getAttr(
                    joint + ".translate"
                )[0][1:]) > position_tolerance
            }
            knee_contract = {}
            knee = chain[1]
            if knee:
                rotate = tuple(float(value) for value in cmds.getAttr(
                    knee + ".rotate"
                )[0])
                joint_orient = tuple(float(value) for value in cmds.getAttr(
                    knee + ".jointOrient"
                )[0])
                rotate_axis = tuple(float(value) for value in cmds.getAttr(
                    knee + ".rotateAxis"
                )[0])
                preferred = tuple(float(value) for value in cmds.getAttr(
                    knee + ".preferredAngle"
                )[0])
                dof = cmds.joint(knee, query=True, degreeOfFreedom=True) or []
                dof = "".join(dof) if isinstance(dof, (list, tuple)) else str(dof)
                bend_axis = (
                    str(cmds.getAttr(knee + "." + BEND_AXIS_ATTR) or "")
                    if cmds.attributeQuery(BEND_AXIS_ATTR, node=knee, exists=True)
                    else ""
                )
                ankle = chain[2] if len(chain) > 2 else None
                posterior_preference_ok = False
                posterior_preference_delta = 0.0
                if ankle and cmds.objExists(ankle):
                    knee_position = om.MVector(*cmds.xform(
                        knee, query=True, worldSpace=True, translation=True
                    ))
                    ankle_position = om.MVector(*cmds.xform(
                        ankle, query=True, worldSpace=True, translation=True
                    ))
                    shin_vector = ankle_position - knee_position
                    positive_y_delta = _joint_world_axes(knee)["y"] ^ shin_vector
                    posterior_sign = -1.0 if positive_y_delta.z > 0.0 else 1.0
                    posterior_preference_delta = preferred[1] - rotate[1]
                    posterior_preference_ok = (
                        posterior_preference_delta * posterior_sign > 1.0e-3
                    )
                # Keep transform channels editable; BEND_AXIS_ATTR carries
                # the authored knee-hinge policy without Maya DOF locks.
                expected_dof = "xyz"
                if (
                    abs(rotate[0]) > position_tolerance
                    or abs(rotate[2]) > position_tolerance
                    or max(abs(value) for value in joint_orient) > position_tolerance
                    or max(abs(value) for value in rotate_axis) > position_tolerance
                    or abs(preferred[0]) > position_tolerance
                    or abs(preferred[2]) > position_tolerance
                    or not posterior_preference_ok
                    or dof.lower() != expected_dof
                    or bend_axis.lower() != "y"
                ):
                    knee_contract = {
                        "rotate": rotate,
                        "jointOrient": joint_orient,
                        "rotateAxis": rotate_axis,
                        "preferredAngle": preferred,
                        "degreesOfFreedom": dof,
                        "bendAxis": bend_axis,
                        "posteriorPreferenceDelta": posterior_preference_delta,
                        "posteriorPreferenceOk": posterior_preference_ok,
                    }
            expected_sign = 1.0 if side == "l" else -1.0
            if any(
                min(dots.values()) < 0.98
                for dots in segment_dots.values()
            ) or any(
                value * expected_sign <= 0.0 for value in signed_x
            ) or off_axis_translates or knee_contract:
                orientation_issues["{0}_leg_reference_frame".format(side)] = {
                    "axis_dots": segment_dots,
                    "signed_translate_x": signed_x,
                    "off_axis_local_offsets": off_axis_translates,
                    "knee_y_contract": knee_contract,
                }

    if drift or outside_bounds or orientation_issues:
        issues = []
        if drift:
            worst = sorted(
                drift.items(), key=lambda item: item[1], reverse=True
            )[:12]
            issues.append("post-fit drift: {}".format(worst))
        if outside_bounds:
            issues.append("outside mesh bounds: {}".format(
                sorted(outside_bounds)[:24]
            ))
        if orientation_issues:
            issues.append(
                "limb axes or signed local-X offsets differ from template standard: {}".format(
                    sorted(orientation_issues.items())
                )
            )
        raise RuntimeError(
            "Studio joint placement validation failed after {}; ".format(stage)
            + "; ".join(issues)
        )
    return {
        "joint_count": len(current),
        "max_allowed_position_drift": position_tolerance,
        "bounds_tolerance": bounds_tolerance,
        "post_fit_drift_count": 0,
        "outside_bounds_count": 0,
        "limb_orientation_issues": 0,
    }
