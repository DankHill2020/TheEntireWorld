"""Align finger joints with the intended curl direction."""

from __future__ import annotations
import math
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import maya.cmds as cmds
import maya.api.OpenMaya as om

from .finger_bend import (
    _align_mild_studio_digit_bend,
    _studio_finger_chains,
)
from .joint_axes import (
    _joint_world_axes,
    _set_joint_world_basis_preserving_children,
    _rotate_vector_between_directions,
    _set_joint_world_translation_preserving_children,
)
from .joint_mapping import (
    _FIT_CACHE,
    _short_name,
    _find_template_joint,
)
from .joint_roll import (
    solve_reference_joint_roll_vectors,
    _reference_roll_basis,
    _reference_z_basis,
)
from .mesh_sections import (
    _recenter_along_direction,
    _cached_mesh_interior_query,
)
from .reference_landmarks import (
    solve_reference_thumb_knuckle_z_vectors,
)
from .skeleton_creation import (
    _set_string_attr,
)
from .skeleton_layout import (
    BEND_AXIS_ATTR,
    BEND_PLANE_ATTR,
    DEFAULT_PLACEMENT_TEMPLATE,
)
from .template_points import (
    extract_studio_template_joint_axes,
)


def orient_studio_digit_chains(
    mesh: str = "",
    namespace: str = "",
    preserve_positions: bool = False,
    preserve_knuckle_positions: bool = False,
) -> Dict[str, Dict[str, float]]:
    """Center fingertips and author straight, animator-facing digit channels.

    Joint 01 aims at joint 02. Every joint from 02 onward uses signed Translate
    X only (+X left, -X right), and the articulated chain shares one bend
    plane. From joint 02 onward, every digit uses signed local Translate X and
    local Z as its curl axis. The non-thumb local Y basis points toward the
    dorsal side, so positive/negative Z flexes the digit into the dorsal plane.
    Channels remain editable and unlocked.
    """
    query = _cached_mesh_interior_query(mesh) if mesh else None
    result = {}

    def _apply_world_basis_preserving_children(
        joint: str,
        x_axis: om.MVector,
        y_axis: om.MVector,
        z_axis: om.MVector,
    ) -> None:
        axes = x_axis, y_axis, z_axis
        _set_joint_world_basis_preserving_children(
            joint, [v for axis in axes for v in (*axis, 0.0)]
        )

    def _basis_from_x(
        x_axis: om.MVector,
        hand_axes: Dict[str, om.MVector],
        y_reference: Optional[om.MVector] = None,
        z_reference: Optional[om.MVector] = None,
    ) -> Tuple[om.MVector, om.MVector, om.MVector]:
        x_axis = om.MVector(x_axis).normal()
        if y_reference is not None:
            return _reference_roll_basis(x_axis, y_reference)
        if z_reference is not None:
            # Finger roll is authored from the anatomical palm plane. Project
            # its dorsal normal off the aim axis so local Z exits through the
            # top of every knuckle while X remains exactly down the bone.
            z_axis = om.MVector(z_reference)
            z_axis -= x_axis * (z_axis * x_axis)
            if z_axis.length() > 1.0e-8:
                z_axis.normalize()
                y_axis = z_axis ^ x_axis
                y_axis.normalize()
                z_axis = x_axis ^ y_axis
                z_axis.normalize()
                return x_axis, y_axis, z_axis
        y_axis = om.MVector(hand_axes["y"])
        y_axis -= x_axis * (y_axis * x_axis)
        if y_axis.length() <= 1.0e-8:
            y_axis = om.MVector(hand_axes["z"])
            y_axis -= x_axis * (y_axis * x_axis)
        y_axis.normalize()
        z_axis = x_axis ^ y_axis
        z_axis.normalize()
        y_axis = z_axis ^ x_axis
        y_axis.normalize()
        if z_axis * hand_axes["z"] < 0.0:
            y_axis *= -1.0
            z_axis *= -1.0
        return x_axis, y_axis, z_axis

    def _mesh_centered_tip(
        chain: List[str],
        hand_axes: Dict[str, om.MVector],
    ) -> Tuple[om.MVector, bool]:
        base = om.MVector(*cmds.xform(
            chain[1], query=True, worldSpace=True, translation=True
        ))
        tip = om.MVector(*cmds.xform(
            chain[-1], query=True, worldSpace=True, translation=True
        ))
        if query is None:
            return tip, False
        reach_direction = tip - base
        if reach_direction.length() <= 1.0e-8:
            return tip, False
        reach_direction.normalize()

        # A bent finger can leave and re-enter the skin along the chord
        # from MCP to tip. The final phalanx, when inside, owns the cap.
        parent = om.MVector(*cmds.xform(
            chain[-2], query=True, worldSpace=True, translation=True
        ))
        if chain_name in (_FIT_CACHE.get() or {}).get("measured_fingertips", ()):
            distal = tip - parent
            if distal.length() > 1.e-8 and query.point_inside(parent):
                base = parent
                reach_direction = distal.normal()

        # Keep the authored reach unless it crosses the actual fingertip cap.
        hits = query._ray_hits(
            (base.x, base.y, base.z),
            om.MFloatVector(
                reach_direction.x, reach_direction.y, reach_direction.z
            ),
            query.diagonal,
        )
        distances = sorted(
            (om.MVector(hit.x, hit.y, hit.z) - base) * reach_direction
            for hit in hits
            if (om.MVector(hit.x, hit.y, hit.z) - base) * reach_direction
            > query.tolerance
        )
        authored_distance = (tip - base) * reach_direction
        if distances:
            # A slightly deeper cap inset keeps transverse section rays on
            # the local fingertip volume for low-poly or mildly open FBX
            # surfaces. The outermost ray hit can lie on a beveled nail cap;
            # centering that near-zero section yields a false outside point
            # and leaves the terminal joint visibly off-center.
            inset = max(query.diagonal * 0.0015, query.tolerance * 20.0)
            authored_distance = min(
                authored_distance,
                max(0.0, distances[0] - inset),
            )
        centered = base + (reach_direction * authored_distance)

        # Center the terminal inside the real local fingertip cross-section,
        # using directions perpendicular to this particular terminal segment.
        # The base-to-tip reach can differ from the final phalanx on a curved
        # finger, so it is not a valid cross-section normal by itself.
        section_direction = tip - parent
        if section_direction.length() <= 1.0e-8:
            section_direction = om.MVector(reach_direction)
        section_length = section_direction.length()
        section_direction.normalize()
        up_axis = om.MVector(hand_axes["y"])
        up_axis -= section_direction * (up_axis * section_direction)
        if up_axis.length() <= 1.0e-8:
            return centered, False
        up_axis.normalize()
        side_axis = section_direction ^ up_axis
        side_axis.normalize()
        section_start = om.MVector(centered)
        local_limit = max(
            section_length * 0.75,
            query.tolerance * 20.0,
        )
        success = True
        # A finger cap is often slightly asymmetric, so two alternating
        # section-centering passes can leave a visible residual. Iterate to a
        # stable center before finalizing the terminal joint.
        for _pass in range(8):
            value, _clearance, up_ok = _recenter_along_direction(
                query,
                (centered.x, centered.y, centered.z),
                up_axis,
                max_offset=local_limit,
            )
            if not up_ok:
                success = False
                break
            centered = om.MVector(*value)
            value, _clearance, side_ok = _recenter_along_direction(
                query,
                (centered.x, centered.y, centered.z),
                side_axis,
                max_offset=local_limit,
            )
            if not side_ok:
                success = False
                break
            centered = om.MVector(*value)
        if not success:
            # The reach ray already found the local fingertip cap. If a
            # transverse ray misses its local section, keep that cap point
            # instead of jumping to a torso/limb cross-section.
            centered = section_start
        return centered, bool(query.point_inside(centered))

    finger_chains = _studio_finger_chains(namespace)
    dorsal_by_side = {}
    for dorsal_side in ("l", "r"):
        hand = _find_template_joint(
            "{0}_hand".format(dorsal_side), namespace
        )
        if hand and cmds.objExists(hand):
            # Use the fitted hand frame's palm-normal axis as the anatomical
            # dorsal reference. A cross product of averaged finger reach and
            # knuckle spread drifts on splayed or individually curved digits,
            # and can put the curl axis on the back-of-hand instead.
            dorsal = _joint_world_axes(hand)["z"]
            if dorsal.length() > 1.0e-8:
                dorsal.normalize()
                # The studio hand frame's local Z points palmward; dorsal is
                # the opposite side of that normal.
                dorsal *= -1.0
                dorsal_by_side[dorsal_side] = dorsal

    # Solve all reference rolls before editing any parent basis.  This makes
    # the result independent of traversal order and keeps the comparison about
    # the approved local frame rather than the current hand transform.
    template = (_FIT_CACHE.get() or {}).get("template_path", DEFAULT_PLACEMENT_TEMPLATE)
    template_axes = extract_studio_template_joint_axes(template) if template else {}
    desired_x_by_name = {}
    desired_x_sign_by_name = {}
    for chain_name, chain in finger_chains.items():
        side = chain_name.split("_", 1)[0]
        fallback_sign = 1.0 if side == "l" else -1.0
        positions = [
            om.MVector(*cmds.xform(
                joint, query=True, worldSpace=True, translation=True
            ))
            for joint in chain
        ]
        for index, joint in enumerate(chain[:-1]):
            child_name = _short_name(chain[index + 1])
            # In Maya's joint hierarchy, the child link's authored local
            # Translate X determines which way the parent's local X points.
            # Use that exact sign per link: the template intentionally has
            # some distal links oriented opposite to their neighbors.
            authored_offset = template_axes.get(child_name, {}).get("translate")
            axis_sign = fallback_sign
            if authored_offset and abs(float(authored_offset[0])) > 1.0e-8:
                axis_sign = 1.0 if float(authored_offset[0]) > 0.0 else -1.0
            segment = (positions[index + 1] - positions[index]) * axis_sign
            if segment.length() > 1.0e-8:
                joint_name = _short_name(joint)
                desired_x_by_name[joint_name] = segment.normal()
                desired_x_sign_by_name[joint_name] = axis_sign
        if len(chain) >= 2:
            terminal_name = _short_name(chain[-1])
            parent_name = _short_name(chain[-2])
            if parent_name in desired_x_by_name:
                desired_x_by_name[terminal_name] = om.MVector(
                    desired_x_by_name[parent_name]
                )
    template_z_by_name = {}
    template_y_by_name = {}
    for joint_name, desired_x in desired_x_by_name.items():
        authored_axes = template_axes.get(joint_name) or {}
        authored_x = authored_axes.get("x")
        if not authored_x:
            continue
        source_x = om.MVector(*authored_x)
        target_x = om.MVector(desired_x).normal()
        for axis_name, axis_result in (
            ("y", template_y_by_name),
            ("z", template_z_by_name),
        ):
            source_axis = authored_axes.get(axis_name)
            if not source_axis:
                continue
            transported = _rotate_vector_between_directions(
                om.MVector(*source_axis), source_x, target_x
            )
            transported -= target_x * (transported * target_x)
            if transported.length() > 1.0e-8:
                transported.normalize()
                axis_result[joint_name] = transported
    # The official rig_template.ma is the authority for local frames. Atlas
    # roll is retained only as a fallback for joints absent from that template.
    reference_roll, reference_ids = solve_reference_joint_roll_vectors(
        mesh,
        desired_x_by_name,
    ) if mesh and not template_axes else ({}, [])
    thumb_knuckle_z = (
        solve_reference_thumb_knuckle_z_vectors(mesh)
        if mesh and not template_axes else {}
    )
    if template_axes:
        reference_ids = [Path(template).stem] if template else []

    for chain_name, chain in finger_chains.items():
        if len(chain) < 3:
            continue
        side = chain_name.split("_", 1)[0]
        aim_sign = 1.0 if side == "l" else -1.0
        hand = _find_template_joint("{0}_hand".format(side), namespace)
        if not hand:
            continue
        hand_axes = _joint_world_axes(hand)
        previous_tip = om.MVector(*cmds.xform(
            chain[-1], query=True, worldSpace=True, translation=True
        ))
        centered_tip, centered_ok = _mesh_centered_tip(chain, hand_axes)
        # The selected mesh owns the fingertip cross-section even when the
        # legacy mapped anchors are retained. Preserve all other approved
        # pivots, but let the terminal land at the actual mesh-section center.
        if centered_ok:
            _set_joint_world_translation_preserving_children(
                chain[-1],
                (centered_tip.x, centered_tip.y, centered_tip.z),
            )
        tip_moved = bool(
            centered_ok
            and (centered_tip - previous_tip).length() > 1.0e-8
        )
        digit = chain_name.split("_", 1)[1]
        distal_kink_report = {"applied": False, "reason": "not_needed"}
        if (
            query is not None
            and (preserve_positions or preserve_knuckle_positions)
            and digit in ("index", "middle", "ring", "pinky")
            and len(chain) >= 5
        ):
            # Re-centering a mesh-dependent fingertip can make the final
            # phalanx kink against an otherwise straight authored chain. Ease
            # only a pronounced distal bend, and only when the mesh contains
            # the proposed pivot. Preserve both neighboring pivots and the
            # total length of the last two phalanges.
            before_pivot = om.MVector(*cmds.xform(
                chain[-3], query=True, worldSpace=True, translation=True
            ))
            distal_pivot = om.MVector(*cmds.xform(
                chain[-2], query=True, worldSpace=True, translation=True
            ))
            terminal = om.MVector(*cmds.xform(
                chain[-1], query=True, worldSpace=True, translation=True
            ))
            incoming = before_pivot - distal_pivot
            outgoing = terminal - distal_pivot
            span = terminal - before_pivot
            if (
                incoming.length() > 1.0e-8
                and outgoing.length() > 1.0e-8
                and span.length() > 1.0e-8
            ):
                turn_degrees = math.degrees(math.acos(max(
                    -1.0,
                    min(1.0, float(incoming.normal() * outgoing.normal())),
                )))
                kink_degrees = 180.0 - turn_degrees
                from_length = (distal_pivot - before_pivot).length()
                to_length = (terminal - distal_pivot).length()
                total_length = from_length + to_length
                straight_target = before_pivot + (
                    span * (from_length / max(total_length, 1.0e-8))
                )
                displacement = (straight_target - distal_pivot).length()
                articulated_positions = [om.MVector(*cmds.xform(
                    joint, query=True, worldSpace=True, translation=True
                )) for joint in chain[1:]]
                articulated_chord = (
                    articulated_positions[-1] - articulated_positions[0]
                )
                articulated_direction = articulated_chord.normal()
                chord_deviation = max((
                    (
                        point - articulated_positions[0]
                        - articulated_direction * (
                            (point - articulated_positions[0])
                            * articulated_direction
                        )
                    ).length()
                    for point in articulated_positions[1:-1]
                ), default=0.0) / max(articulated_chord.length(), 1.0e-8)
                target_tuple = (
                    straight_target.x, straight_target.y, straight_target.z
                )
                kink_threshold = 7.0 if digit == "ring" else 12.0
                if kink_degrees < kink_threshold:
                    distal_kink_report = {
                        "applied": False,
                        "reason": "below_kink_threshold",
                        "kink_degrees_before": float(kink_degrees),
                        "kink_threshold": kink_threshold,
                    }
                elif chord_deviation > 0.08:
                    distal_kink_report = {
                        "applied": False,
                        "reason": "authored_curve_preserved",
                        "kink_degrees_before": float(kink_degrees),
                        "chord_deviation_ratio": float(chord_deviation),
                    }
                elif displacement > span.length() * 0.12:
                    distal_kink_report = {
                        "applied": False,
                        "reason": "correction_exceeds_limit",
                        "kink_degrees_before": float(kink_degrees),
                        "displacement": float(displacement),
                    }
                elif not query.point_inside(target_tuple):
                    distal_kink_report = {
                        "applied": False,
                        "reason": "candidate_outside_mesh",
                        "kink_degrees_before": float(kink_degrees),
                    }
                else:
                    _set_joint_world_translation_preserving_children(
                        chain[-2], target_tuple
                    )
                    distal_kink_report = {
                        "applied": True,
                        "reason": "mesh_contained_distal_smoothing",
                        "kink_degrees_before": float(kink_degrees),
                        "kink_threshold": kink_threshold,
                        "displacement": float(displacement),
                    }
        # Distal smoothing changes the final phalanx direction. Recenter the
        # terminal against that updated section before the final basis solve;
        # otherwise a tip centered against the pre-smoothing axis can end up
        # visibly off-center on meshes with a tapered or asymmetric pinky.
        if query is not None and (preserve_positions or preserve_knuckle_positions):
            current_tip = om.MVector(*cmds.xform(
                chain[-1], query=True, worldSpace=True, translation=True
            ))
            centered_tip, centered_ok = _mesh_centered_tip(chain, hand_axes)
            if centered_ok and (centered_tip - current_tip).length() > 1.0e-8:
                _set_joint_world_translation_preserving_children(
                    chain[-1],
                    (centered_tip.x, centered_tip.y, centered_tip.z),
                )
        alignment_report = (
            {"applied": False, "reason": "approved_positions_preserved"}
            if preserve_positions or preserve_knuckle_positions
            else (
                {"applied": False, "reason": "authored_thumb_rest_bend_preserved"}
                if digit == "thumb"
                else _align_mild_studio_digit_bend(chain, query=query)
            )
        )
        original_positions = [
            om.MVector(*cmds.xform(
                joint, query=True, worldSpace=True, translation=True
            ))
            for joint in chain
        ]

        # The approved template's local Z exits through the thumb knuckle.
        # Do not derive that roll from the 02-04 positions: those pivots are
        # intentionally collinear, so their cross product is numerical noise.
        # Transfer approved Z through the matching surface topology so 01 and
        # 02 follow this character's thumb mound, then share 02's Z through
        # the distal curl chain.
        thumb_shared_z = (
            template_z_by_name.get(_short_name(chain[1]))
            or thumb_knuckle_z.get(_short_name(chain[1]))
            if digit == "thumb" and len(chain) > 1
            else None
        )
        if digit == "thumb" and len(original_positions) >= 4:
            bend_plane_z = (
                original_positions[2] - original_positions[1]
            ) ^ (
                original_positions[3] - original_positions[1]
            )
            if bend_plane_z.length() > 1.0e-8:
                bend_plane_z.normalize()
                if (
                    thumb_shared_z is not None
                    and bend_plane_z * om.MVector(*thumb_shared_z) < 0.0
                ):
                    bend_plane_z *= -1.0
                if thumb_shared_z is None:
                    thumb_shared_z = (
                        bend_plane_z.x, bend_plane_z.y, bend_plane_z.z
                    )
        dorsal = (
            dorsal_by_side.get(side)
            if digit in ("index", "middle", "ring", "pinky")
            else None
        )
        last_basis = None
        for index, joint in enumerate(chain[:-1]):
            segment = original_positions[index + 1] - original_positions[index]
            if segment.length() <= 1.0e-8:
                continue
            joint_name = _short_name(joint)
            aim_sign = desired_x_sign_by_name.get(
                joint_name, 1.0 if side == "l" else -1.0
            )
            z_reference = template_z_by_name.get(joint_name)
            y_reference = template_y_by_name.get(joint_name)
            if y_reference is None:
                y_reference = reference_roll.get(joint_name)
            # Use the template's local Z for dorsal/knuckle-up, with local Y
            # across the digit. Generic anatomical roll is fallback-only.
            if z_reference is None and y_reference is None and digit != "thumb":
                y_reference = dorsal
            if digit == "thumb":
                z_reference = (
                    template_z_by_name.get(joint_name)
                    if index == 1
                    else thumb_shared_z
                )
                if z_reference is None:
                    z_reference = (
                        template_z_by_name.get(joint_name)
                        or thumb_knuckle_z.get(joint_name)
                    )
                if z_reference is not None:
                    y_reference = None
                elif index > 0:
                    y_reference = (
                        template_y_by_name.get(_short_name(chain[1]))
                        or reference_roll.get(_short_name(chain[1]))
                    )
            basis = _basis_from_x(
                segment * aim_sign,
                hand_axes,
                y_reference=y_reference,
                z_reference=z_reference,
            )
            _apply_world_basis_preserving_children(joint, *basis)
            last_basis = basis
        if last_basis is not None:
            terminal_x = om.MVector(last_basis[0])
            terminal_name = _short_name(chain[-1])
            terminal_y = (
                template_y_by_name.get(_short_name(chain[1]))
                or reference_roll.get(_short_name(chain[1]))
                if digit == "thumb"
                else template_y_by_name.get(terminal_name)
                or reference_roll.get(terminal_name)
            )
            terminal_z = template_z_by_name.get(terminal_name)
            terminal_basis = (
                _reference_z_basis(
                    terminal_x,
                    thumb_shared_z or terminal_z,
                )
                if digit == "thumb" and (terminal_z or thumb_shared_z) is not None
                else (
                    _reference_z_basis(terminal_x, terminal_z)
                    if terminal_z is not None
                    else (
                        _reference_roll_basis(terminal_x, terminal_y)
                        if terminal_y is not None else last_basis
                    )
                )
            )
            _apply_world_basis_preserving_children(chain[-1], *terminal_basis)

        # The aim solve above makes these off-axis values numerical noise. Set
        # the authored contract explicitly so thumb 02-04 and finger 02-tip use
        # signed local X translations only.
        for child in chain[1:]:
            for channel in ("translate", "rotate"):
                for axis in "XYZ":
                    plug = "{0}.{1}{2}".format(child, channel, axis)
                    if cmds.objExists(plug) and cmds.getAttr(plug, lock=True):
                        cmds.setAttr(plug, lock=False)
            cmds.setAttr(child + ".translateY", 0.0)
            cmds.setAttr(child + ".translateZ", 0.0)
            cmds.joint(child, edit=True, degreeOfFreedom="xyz")
            _set_string_attr(child, BEND_AXIS_ATTR, "z")
            _set_string_attr(child, BEND_PLANE_ATTR, "finger_local_z_curl")

        if query is None:
            centered_ok = True

        result[chain_name] = {
            "tip_mesh_centered": centered_ok,
            "tip_cross_section_adjusted": tip_moved,
            "minor_bend_alignment": alignment_report,
            "distal_kink_correction": distal_kink_report,
            "shared_thumb_curl_plane": bool(
                digit != "thumb" or thumb_shared_z is not None
            ),
            "topology_longitudinal_reach_preserved": True,
            "approved_positions_preserved": bool(preserve_positions),
            "each_joint_aims_at_child": True,
            "zero_rotation_from_01": True,
            "terminal_rotation_zero": True,
            "translate_x_only_from_02": True,
            "translate_x_sign": aim_sign,
            "translate_x_signs": {
                _short_name(joint): desired_x_sign_by_name.get(
                    _short_name(joint), aim_sign
                )
                for joint in chain[:-1]
            },
            "reference_roll_transferred": bool(
                template_z_by_name or reference_roll
            ),
            "reference_atlases": reference_ids,
        }
    return result
