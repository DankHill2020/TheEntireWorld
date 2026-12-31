"""Adjust an existing mapped skeleton while preserving manual assignments."""

from __future__ import annotations
import json
import math
import re
from typing import Dict, List, Optional, Tuple
import maya.cmds as cmds
import maya.api.OpenMaya as om

from .bend_axes import (
    enforce_studio_joint_dof_policy,
    configure_mapped_bend_axes,
)
from .face_fit import (
    fit_studio_brow_arcs_to_surface,
)
from .finger_axes import (
    orient_studio_digit_chains,
)
from .finger_bend import (
    _studio_fingertip_center_offsets,
)
from .joint_axes import (
    _joint_translation_is_editable,
    _set_joint_world_translation,
)
from .joint_mapping import (
    _short_name,
    _mapped_joint,
    placement_frame_from_mapping,
    mapped_anatomical_joints,
    mapped_hierarchy_missing_slots,
    _common_mapped_root,
    _multiply_joint_local_translations,
)
from .joint_roll import (
    capture_current_pose_as_preferred_angles,
)
from .limb_orientation import (
    orient_studio_arm_chains,
    orient_studio_leg_reference_frames,
    orient_studio_twist_joints_like_parents,
)
from .mesh_sections import (
    get_mesh_bounds,
    _cached_mesh_interior_query,
)
from .skeleton_creation import (
    _set_string_attr,
    _approved_placement_matches_mesh,
    _legacy_studio_pose_matches_mesh,
)
from .skeleton_layout import (
    Vector3,
    TEMPLATE_SOURCE_ATTR,
    PLACEMENT_MESH_SIGNATURE_ATTR,
    DETAIL_REPORT_ATTR,
)
from .spine_and_face_orientation import (
    orient_studio_eyelid_chains_to_tips,
    zero_studio_eyelid_tip_rotates,
    orient_studio_brow_joints,
    orient_studio_face_local_y_up,
)


def _capture_mapped_twist_fractions(joint_map: dict) -> Dict[str, Tuple[str, str, float]]:
    """Remember authored twist spacing before the core hierarchy is resized."""
    result = {}
    segment_slots = (
        ("LeftArm", "LeftForeArm"), ("LeftForeArm", "LeftHand"),
        ("RightArm", "RightForeArm"), ("RightForeArm", "RightHand"),
        ("LeftUpLeg", "LeftLeg"), ("LeftLeg", "LeftFoot"),
        ("RightUpLeg", "RightLeg"), ("RightLeg", "RightFoot"),
    )
    for start_slot, end_slot in segment_slots:
        start = _mapped_joint(joint_map, start_slot)
        end = _mapped_joint(joint_map, end_slot)
        if not start or not end:
            continue
        start_position = om.MVector(*cmds.xform(start, query=True, worldSpace=True, translation=True))
        end_position = om.MVector(*cmds.xform(end, query=True, worldSpace=True, translation=True))
        segment = end_position - start_position
        denominator = segment * segment
        if denominator <= 1.0e-8:
            continue
        candidates = cmds.listRelatives(start, ad=True, type="joint", fullPath=True) or []
        for joint in candidates:
            short_name = _short_name(joint).lower()
            if (
                "twist" not in short_name
                or "twistcor" in short_name
                or short_name.endswith("_drv")
            ):
                continue
            # Only branches owned by this segment; stop before the mapped end.
            if joint == end or joint.startswith(end + "|"):
                continue
            position = om.MVector(*cmds.xform(joint, query=True, worldSpace=True, translation=True))
            fraction = ((position - start_position) * segment) / denominator
            if -0.05 <= fraction <= 1.05:
                result[joint] = (start, end, max(0.0, min(float(fraction), 1.0)))
    return result


def mapped_detail_editability_issues(root: str) -> List[str]:
    """Return driven/locked body detail joints that make a fit unsafe.

    MetaHuman body helpers must be editable in neutral-pose editing mode before
    their core skeleton is repositioned.  Detect this before any scale or joint
    move so a live RigLogic/RBF graph cannot leave a partially fitted skeleton.
    """
    all_joints = [root] + (
        cmds.listRelatives(root, ad=True, type="joint", fullPath=True) or []
    )
    corrective_roots = [
        joint for joint in all_joints
        if "correctiveroot" in _short_name(joint).lower()
        and not _short_name(joint).lower().endswith("_drv")
    ]
    corrective_descendants = set()
    for joint in corrective_roots:
        corrective_descendants.update(
            cmds.listRelatives(joint, ad=True, type="joint", fullPath=True) or []
        )
    surface_pattern = re.compile(
        r"(?:_out_|_in_|_fwd_|_bck_|_out$|_in$|_fwd$|_bck$|kneeBack|_knee_|"
        r"_knee$|_scap_|_scap$|_pec_|_pec$|latissimus|side_out|side_in)",
        re.IGNORECASE,
    )
    candidates = set(corrective_roots) | corrective_descendants
    for joint in all_joints:
        short_name = _short_name(joint).split(":")[-1]
        lowered = short_name.lower()
        if short_name.startswith("FACIAL_") or lowered.endswith("_drv"):
            continue
        if "twist" in lowered or "corrective" in lowered or surface_pattern.search(short_name):
            candidates.add(joint)
    return sorted(
        _short_name(joint).split(":")[-1]
        for joint in candidates
        if not _joint_translation_is_editable(joint)
    )


def place_mapped_detail_joints(
    mesh: str,
    root: str,
    joint_map: dict,
    twist_fractions: Optional[Dict[str, Tuple[str, str, float]]] = None,
) -> Dict[str, object]:
    """Place and verify MetaHuman-style twist and corrective joints.

    Facial DNA joints and driver duplicates are deliberately untouched. Their
    neutral transforms belong to RigLogic/DNA and require the face mesh/DNA
    update workflow rather than a body-volume projection.
    """
    all_joints = [root] + (cmds.listRelatives(root, ad=True, type="joint", fullPath=True) or [])
    short_names = {_short_name(joint).split(":")[-1]: joint for joint in all_joints}
    metahuman_style = any(
        "corrective" in name.lower() or "twistcor" in name.lower()
        for name in short_names
    ) or any(
        name.startswith("FACIAL_C_FacialRoot") for name in short_names
    )
    report = {
        "metahuman_style": bool(metahuman_style),
        "detected_twist_joint_count": len(twist_fractions or {}),
        "verified_twist_joint_count": 0,
        "twist_joints_placed": 0,
        "corrective_roots_placed": 0,
        "twist_correctives_placed": 0,
        "surface_correctives_placed": 0,
        "detected_corrective_joint_count": 0,
        "verified_corrective_joint_count": 0,
        "max_surface_projection_error": 0.0,
        "max_surface_distance": 0.0,
        "skipped_driven_or_locked": [],
        "skipped_twist_joints": [],
        "skipped_unverified": [],
        "unclassified_corrective_joints": [],
        "corrective_validation_errors": [],
        "twist_validation_errors": [],
        "all_correctives_verified": True,
        "all_detail_joints_verified": True,
        "protected_facial_joints": 0,
    }
    if not metahuman_style:
        return report

    protected = [
        joint for joint in (cmds.ls(type="joint", long=True) or [])
        if _short_name(joint).split(":")[-1].startswith("FACIAL_")
    ]
    report["protected_facial_joints"] = len(protected)

    for joint, (start, end, fraction) in (twist_fractions or {}).items():
        if not cmds.objExists(joint):
            continue
        if not _joint_translation_is_editable(joint):
            report["skipped_twist_joints"].append(
                _short_name(joint).split(":")[-1]
            )
            continue
        start_position = cmds.xform(start, query=True, worldSpace=True, translation=True)
        end_position = cmds.xform(end, query=True, worldSpace=True, translation=True)
        target = [
            start_position[index] + ((end_position[index] - start_position[index]) * fraction)
            for index in range(3)
        ]
        _set_joint_world_translation(joint, target)
        report["twist_joints_placed"] += 1

    corrective_root_pattern = re.compile(r"correctiveRoot", re.IGNORECASE)
    twist_corrective_pattern = re.compile(r"twistCor", re.IGNORECASE)
    surface_pattern = re.compile(
        r"(?:_out_|_in_|_fwd_|_bck_|_out$|_in$|_fwd$|_bck$|kneeBack|_knee_|"
        r"_knee$|_scap_|_scap$|_pec_|_pec$|latissimus|side_out|side_in)",
        re.IGNORECASE,
    )
    query = _cached_mesh_interior_query(mesh)
    corrective_roots = []
    twist_correctives = []
    surface_correctives = []
    unclassified = []
    root_descendants = set()

    for joint in all_joints:
        short_name = _short_name(joint).split(":")[-1]
        if short_name.startswith("FACIAL_") or short_name.endswith("_drv"):
            continue
        if corrective_root_pattern.search(short_name):
            corrective_roots.append(joint)
            root_descendants.update(
                cmds.listRelatives(joint, ad=True, type="joint", fullPath=True) or []
            )
            continue
        if twist_corrective_pattern.search(short_name):
            twist_correctives.append(joint)
            continue
        if surface_pattern.search(short_name):
            surface_correctives.append(joint)

    # Any non-driver joint below a corrective root is corrective data even if
    # a studio uses custom names.  Classify leaf/offset joints as surface
    # correctives and make genuinely ambiguous nested structures reviewable.
    classified = set(corrective_roots + twist_correctives + surface_correctives)
    for joint in sorted(root_descendants, key=lambda value: value.count("|")):
        short_name = _short_name(joint).split(":")[-1]
        if short_name.startswith("FACIAL_") or short_name.endswith("_drv") or joint in classified:
            continue
        children = cmds.listRelatives(joint, children=True, type="joint", fullPath=True) or []
        if not children:
            surface_correctives.append(joint)
            classified.add(joint)
        else:
            unclassified.append(joint)

    # A joint explicitly named as corrective must never disappear silently
    # just because it does not match one of the known MetaHuman categories.
    for joint in all_joints:
        short_name = _short_name(joint).split(":")[-1]
        lowered = short_name.lower()
        if (
            "corrective" in lowered
            and not short_name.startswith("FACIAL_")
            and not short_name.endswith("_drv")
            and joint not in classified
            and joint not in unclassified
        ):
            unclassified.append(joint)

    report["detected_corrective_joint_count"] = len(
        corrective_roots + twist_correctives + surface_correctives + unclassified
    )
    report["unclassified_corrective_joints"] = [
        _short_name(joint) for joint in unclassified
    ]

    def _place_or_record(joint, target, counter):
        short_name = _short_name(joint).split(":")[-1]
        if _joint_translation_is_editable(joint):
            _set_joint_world_translation(joint, target)
            report[counter] += 1
            return True
        report["skipped_driven_or_locked"].append(short_name)
        return False

    for joint in corrective_roots:
        parent = cmds.listRelatives(joint, parent=True, type="joint", fullPath=True) or []
        if parent:
            target = cmds.xform(parent[0], query=True, worldSpace=True, translation=True)
            _place_or_record(joint, target, "corrective_roots_placed")

    for joint in twist_correctives:
        parent = cmds.listRelatives(joint, parent=True, type="joint", fullPath=True) or []
        if parent:
            target = cmds.xform(parent[0], query=True, worldSpace=True, translation=True)
            _place_or_record(joint, target, "twist_correctives_placed")

    for joint in surface_correctives:
        position = cmds.xform(joint, query=True, worldSpace=True, translation=True)
        closest, _normal = query.mesh_fn.getClosestPoint(
            om.MPoint(*position), om.MSpace.kWorld
        )
        was_placed = _place_or_record(
            joint,
            (closest.x, closest.y, closest.z),
            "surface_correctives_placed",
        )
        actual = cmds.xform(joint, query=True, worldSpace=True, translation=True)
        projection_error = om.MVector(
            actual[0] - closest.x,
            actual[1] - closest.y,
            actual[2] - closest.z,
        ).length()
        if was_placed:
            report["max_surface_projection_error"] = max(
                report["max_surface_projection_error"],
                float(projection_error),
            )
    # Audit final evaluated transforms.  Driven correctives are acceptable only
    # when their driver has already produced the required neutral relationship.
    positional_tolerance = max(query.diagonal * 1.0e-5, 1.0e-5)
    # Editable correctives are projected exactly. Existing RigLogic/RBF-driven
    # neutral positions are accepted within a small character-scale envelope:
    # stock MetaHuman body correctives intentionally sit close to, rather than
    # numerically on, the polygon shell used for this check.
    surface_tolerance = max(query.diagonal * 0.015, 1.0e-4)
    verified = set()
    validation_errors = []

    for joint in corrective_roots + twist_correctives:
        parent = cmds.listRelatives(joint, parent=True, type="joint", fullPath=True) or []
        short_name = _short_name(joint).split(":")[-1]
        if not parent:
            validation_errors.append("{0}: missing joint parent".format(short_name))
            continue
        position = om.MVector(*cmds.xform(joint, query=True, worldSpace=True, translation=True))
        target = om.MVector(*cmds.xform(parent[0], query=True, worldSpace=True, translation=True))
        error = (position - target).length()
        if error <= positional_tolerance:
            verified.add(joint)
        else:
            validation_errors.append(
                "{0}: {1:.6f} from parent".format(short_name, error)
            )

    for joint in surface_correctives:
        short_name = _short_name(joint).split(":")[-1]
        position = cmds.xform(joint, query=True, worldSpace=True, translation=True)
        closest, _normal = query.mesh_fn.getClosestPoint(
            om.MPoint(*position), om.MSpace.kWorld
        )
        error = om.MVector(
            position[0] - closest.x,
            position[1] - closest.y,
            position[2] - closest.z,
        ).length()
        report["max_surface_distance"] = max(
            report["max_surface_distance"], float(error)
        )
        if error <= surface_tolerance:
            verified.add(joint)
        else:
            validation_errors.append(
                "{0}: {1:.6f} from body surface".format(short_name, error)
            )

    report["verified_corrective_joint_count"] = len(verified)
    report["corrective_validation_errors"] = validation_errors
    report["skipped_unverified"] = sorted(
        short_name
        for short_name in report["skipped_driven_or_locked"]
        if short_name not in {
            _short_name(joint).split(":")[-1] for joint in verified
        }
    )
    report["all_correctives_verified"] = bool(
        report["detected_corrective_joint_count"]
        and not unclassified
        and not validation_errors
        and report["verified_corrective_joint_count"]
        == report["detected_corrective_joint_count"]
    )
    twist_validation_errors = []
    verified_twists = 0
    for joint, (start, end, fraction) in (twist_fractions or {}).items():
        if not cmds.objExists(joint) or not cmds.objExists(start) or not cmds.objExists(end):
            twist_validation_errors.append(
                "{0}: missing twist or segment joint".format(_short_name(joint))
            )
            continue
        start_position = om.MVector(
            *cmds.xform(start, query=True, worldSpace=True, translation=True)
        )
        end_position = om.MVector(
            *cmds.xform(end, query=True, worldSpace=True, translation=True)
        )
        expected = start_position + ((end_position - start_position) * fraction)
        actual = om.MVector(
            *cmds.xform(joint, query=True, worldSpace=True, translation=True)
        )
        error = (actual - expected).length()
        if error <= positional_tolerance:
            verified_twists += 1
        else:
            twist_validation_errors.append(
                "{0}: {1:.6f} from authored segment fraction".format(
                    _short_name(joint).split(":")[-1], error
                )
            )
    report["verified_twist_joint_count"] = verified_twists
    report["twist_validation_errors"] = twist_validation_errors
    report["all_detail_joints_verified"] = bool(
        report["all_correctives_verified"]
        and not twist_validation_errors
        and verified_twists == report["detected_twist_joint_count"]
    )
    return report


def fit_mapped_skeleton(
    mesh: str,
    points: Dict[str, Vector3],
    joint_map: dict,
    *,
    progress=None,
) -> Tuple[str, int, int, Dict[str, object]]:
    """Fit solved anatomical roles onto an existing user-defined hierarchy."""
    missing = mapped_hierarchy_missing_slots(joint_map)
    if missing:
        cmds.error(
            "Mapped hierarchy placement requires these HIK slots: {0}".format(
                ", ".join(missing)
            )
        )
    canonical_joints = mapped_anatomical_joints(joint_map)
    unique_joints = list(dict.fromkeys(canonical_joints.values()))
    root = _mapped_joint(joint_map, "Reference") or _common_mapped_root(unique_joints)
    if not root:
        cmds.error("Could not resolve a joint root for the active rig mapping.")
    root = (cmds.ls(root, long=True) or [root])[0]
    all_joints = [root] + (cmds.listRelatives(root, ad=True, type="joint", fullPath=True) or [])
    if progress:
        progress(30, "Checking mapped hierarchy and approved mesh")
    stages = {}
    source_positions = {}
    for name, joint in canonical_joints.items():
        matrix = cmds.xform(joint, query=True, worldSpace=True, matrix=True)
        stages[name] = {
            "initial_world": matrix,
            "initial_local": cmds.xform(joint, query=True, objectSpace=True, matrix=True),
            "changes": [],
        }
        if name in points:
            source_positions[name] = tuple(matrix[12:15])

    def record_stage(stage, *, accept=False):
        for role, joint in canonical_joints.items():
            trace = stages[role]
            current = cmds.xform(joint, query=True, worldSpace=True, matrix=True)
            previous = trace["changes"][-1]["world"] if trace["changes"] else trace["initial_world"]
            if math.dist(previous, current) > 1.0e-8:
                trace["changes"].append({"stage": stage, "world": current,
                                         "displacement": math.dist(previous[12:15], current[12:15])})
            if accept:
                trace["accepted"] = current[12:15]
    # Legacy studio rigs predate the mesh-signature attribute. If their
    # mapped anchors already span and sit within the selected body mesh, treat
    # those scene-authored positions as the approved mesh-dependent baseline
    # instead of replacing them with a coarse generic solve. Once this fit is
    # accepted, _connect_placement_mesh records a signature so later runs can
    # distinguish the same mesh from a different target.
    has_mesh_signature = cmds.attributeQuery(
        PLACEMENT_MESH_SIGNATURE_ATTR, node=root, exists=True
    )
    preserve_existing_positions = _approved_placement_matches_mesh(root, mesh)
    if (
        not preserve_existing_positions
        and not has_mesh_signature
    ):
        preserve_existing_positions = _legacy_studio_pose_matches_mesh(
            root,
            mesh,
            anchor_names=source_positions.keys(),
            allow_mapped_hierarchy=True,
        )
    detail_editability_issues = mapped_detail_editability_issues(root)
    if detail_editability_issues and preserve_existing_positions:
        # A locked production rig can still be used safely as its own
        # same-mesh placement baseline. Do not try to edit RigLogic/twist
        # branches merely to re-apply a pose that already matches this mesh;
        # the caller records the mesh signature after this no-op result.
        detail_report = {
            "mapped_existing_positions_preserved": True,
            "mapped_pose_preserved_due_locked_details": True,
            "anchor_stages": stages,
            "mapped_detail_placement_skipped": True,
            "locked_detail_joint_count": len(detail_editability_issues),
            "locked_detail_joints": detail_editability_issues,
            "skip_reason": "approved same-mesh placement contains driven or locked detail joints",
        }
        _set_string_attr(
            root, DETAIL_REPORT_ATTR, json.dumps(detail_report, sort_keys=True)
        )
        return root, len(all_joints), 0, detail_report
    if detail_editability_issues:
        preview = ", ".join(detail_editability_issues[:8])
        if len(detail_editability_issues) > 8:
            preview += ", ..."
        cmds.error(
            "Mapped skeleton fit was not started: {0} body twist/corrective joints "
            "are locked or driven ({1}). Enter neutral-pose editing mode and remove "
            "or disable RigLogic/RBF/SwingTwist drivers, then run the fit again. "
            "No skeleton joints were changed.".format(
                len(detail_editability_issues), preview
            )
        )
    if progress:
        progress(40, "Scaling mapped limbs and placing body anchors")
    twist_fractions = _capture_mapped_twist_fractions(joint_map)
    placement_frame = placement_frame_from_mapping(joint_map)
    if not preserve_existing_positions and len(source_positions) >= 2:
        logical_source_positions = [
            placement_frame.world_to_logical(point) for point in source_positions.values()
        ]
        source_height = max(point[1] for point in logical_source_positions) - min(
            point[1] for point in logical_source_positions
        )
        target_positions = [
            placement_frame.world_to_logical(points[name]) for name in source_positions
        ]
        target_height = max(point[1] for point in target_positions) - min(
            point[1] for point in target_positions
        )
        scale_multiplier = target_height / max(source_height, 1.0e-6)
        # HIK head pivots stop below the crown. Scaling a hand from that
        # shortened vertical span overextends the phalanges past their caps.
        # Use the adjacent fitted forearm for unmapped hand descendants.
        hand_descendants = set()
        for side in ("l", "r"):
            wrist, elbow = side + "_hand", side + "_lowerarm"
            hand = canonical_joints.get(wrist)
            if not hand or elbow not in source_positions or wrist not in source_positions:
                continue
            before = om.MVector(*source_positions[wrist]) - om.MVector(*source_positions[elbow])
            after = om.MVector(*points[wrist]) - om.MVector(*points[elbow])
            if min(before.length(), after.length()) <= 1e-8:
                continue
            digits = [node for node in all_joints if node.startswith(hand + "|")]
            _multiply_joint_local_translations(digits, after.length() / before.length())
            hand_descendants.update(digits)
        _multiply_joint_local_translations(
            (node for node in all_joints[1:] if node not in hand_descendants), scale_multiplier
        )

    # Parents first. Each mapped descendant is subsequently restored to its own
    # solved anatomical target, while unmapped twist/facial/detail branches keep
    # the hierarchy and relative transforms authored by the user.
    ordered = sorted(
        canonical_joints.items(),
        key=lambda item: item[1].count("|"),
    )
    for canonical_name, joint in ordered:
        target = (0.0, 0.0, 0.0) if canonical_name == "origin" else points.get(canonical_name)
        if target and not preserve_existing_positions:
            _set_joint_world_translation(joint, target)

    record_stage("preserved_pose" if preserve_existing_positions else "body_fit", accept=True)
    if progress:
        progress(52, "Placing mapped twists and correctives")
    detail_report = place_mapped_detail_joints(
        mesh,
        root,
        joint_map,
        twist_fractions=twist_fractions,
    )
    root_short_name = _short_name(root)
    namespace = (
        root_short_name.rsplit(":", 1)[0]
        if ":" in root_short_name else ""
    )
    # Preferred bend axes are authored only after every mapped primary and
    # detail joint has reached its final placement/orientation. Set T-Pose does
    # not own or overwrite these values.
    record_stage("detail_fit")
    if progress:
        progress(63, "Orienting mapped arms and legs")
    orient_studio_twist_joints_like_parents(root)
    arm_frame_report = orient_studio_arm_chains(
        mesh, namespace=namespace
    )
    leg_frame_report = orient_studio_leg_reference_frames(
        mesh, namespace=namespace
    )
    configure_mapped_bend_axes(root, joint_map, preserve_positions=preserve_existing_positions)
    record_stage("limb_frames")
    if progress:
        progress(72, "Checking fingers and fingertip sections")
    # Re-solving accepted terminal sections on every same-mesh rerun
    # shortens the digit. Audit first and only refit measured violations.
    digit_report = {}
    if not preserve_existing_positions:
        digit_report = orient_studio_digit_chains(
            mesh, namespace=namespace, preserve_knuckle_positions=True
        )
    # Approved legacy mappings retain their authored knuckles, but the mesh
    # still owns the final fingertip cross-section. A single centering pass is
    # not sufficient on asymmetric caps (notably the ring and pinky on
    # Coolaid); recenter iteratively until the independent section audit
    # converges, just as the generated-template path does below.
    mapped_tip_iterations = []
    if mesh:
        mesh_height = max(float(get_mesh_bounds(mesh)["height"]), 1.0e-8)
        tip_tolerance = max(mesh_height * 1.0e-4, 1.0e-5)
        offsets = _studio_fingertip_center_offsets(mesh, namespace=namespace)
        for iteration in range(6):
            maximum_offset = max(
                (max(value) for value in offsets.values()), default=0.0
            )
            if maximum_offset <= tip_tolerance:
                break
            if progress:
                progress(73 + iteration, f"Centering fingertips, pass {iteration + 1} of 6")
            digit_report = orient_studio_digit_chains(
                mesh,
                namespace=namespace,
                preserve_positions=False,
                preserve_knuckle_positions=True,
            )
            offsets = _studio_fingertip_center_offsets(mesh, namespace=namespace)
            mapped_tip_iterations.append({
                "iteration": iteration + 1,
                "max_offset_before": float(maximum_offset),
                "max_offset_after": float(max((max(v) for v in offsets.values()), default=0.0)),
            })
        final_offsets = offsets
        final_maximum_offset = max(
            (max(value) for value in final_offsets.values()), default=0.0
        )
        digit_report["mesh_tip_centering_iterations"] = mapped_tip_iterations
        digit_report["mesh_tip_centering_tolerance"] = float(tip_tolerance)
        digit_report["mesh_tip_centering_final_offsets"] = final_offsets
        digit_report["mesh_tip_centering_converged"] = bool(
            final_maximum_offset <= tip_tolerance
        )
        if final_maximum_offset > tip_tolerance:
            cmds.error(
                "Mapped skeleton fit failed fingertip centering: maximum "
                "cross-section offset {0:.6f} exceeds {1:.6f}.".format(
                    final_maximum_offset, tip_tolerance
                )
            )
    record_stage("digit_fit")
    if progress:
        progress(82, "Fitting brows and orienting mapped facial joints")
    mapped_face_frame_report = orient_studio_face_local_y_up(root)
    mapped_brow_fit_report = (
        fit_studio_brow_arcs_to_surface(mesh, root, namespace=namespace)
        if mesh else {"skipped": True, "reason": "no_mesh"}
    )
    mapped_brow_orientation_report = orient_studio_brow_joints(
        mesh=mesh or "", namespace=namespace
    )
    animator_dof_report = enforce_studio_joint_dof_policy(
        namespace=namespace
    )
    mapped_eyelid_frame_report = orient_studio_eyelid_chains_to_tips(root)
    zero_studio_eyelid_tip_rotates(root)
    # An existing user hierarchy does not inherit the generated template's
    # blanket channel-unlock policy. Preserve unrelated branches and controls.
    record_stage("face_and_dof")
    if progress:
        progress(91, "Checking the mapped pose and preferred angles")
    detail_report["anchor_stages"] = stages
    detail_report["mapped_digit_orientation"] = digit_report
    detail_report["mapped_face_local_y_up"] = mapped_face_frame_report
    detail_report["mapped_brow_surface_fit"] = mapped_brow_fit_report
    detail_report["mapped_brow_orientation"] = mapped_brow_orientation_report
    detail_report["mapped_eyelid_x_to_tip"] = mapped_eyelid_frame_report
    detail_report["mapped_arm_reference_orientation"] = arm_frame_report
    detail_report["mapped_leg_reference_orientation"] = leg_frame_report
    detail_report["mapped_animator_dof_policy"] = animator_dof_report
    detail_report["mapped_existing_positions_preserved"] = bool(
        preserve_existing_positions
    )
    capture_current_pose_as_preferred_angles(root)
    _set_string_attr(root, TEMPLATE_SOURCE_ATTR, "active_hik_rig_mapping")
    _set_string_attr(root, DETAIL_REPORT_ATTR, json.dumps(detail_report, sort_keys=True))
    return root, len(all_joints), 0, detail_report
