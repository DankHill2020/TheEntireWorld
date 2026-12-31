"""Position the wrist, knuckles, fingers and thumb in the hand mesh."""

from __future__ import annotations
import json
import math
from typing import Dict, List, Optional
import maya.cmds as cmds
import maya.api.OpenMaya as om

from .finger_bend import (
    _studio_finger_chains,
)
from .joint_axes import (
    _joint_world_axes,
    _set_joint_world_translation,
    _set_joint_world_translation_preserving_children,
    _orient_joint_x_to_child,
)
from .joint_mapping import (
    _short_name,
    _find_template_joint,
)
from .mesh_sections import (
    _pair_intersection_intervals,
    _choose_interval,
    _place_along_direction_fraction,
    MeshInteriorQuery,
    _cached_mesh_interior_query,
    _depth_centered_inside_point,
    _bounded_move_inside,
)
from .reference_landmarks import (
    solve_reference_thumb_dorsal_vectors,
    solve_reference_detail_points,
)
from .skeleton_creation import (
    _set_string_attr,
)
from .skeleton_layout import (
    Vector3,
    HAND_FIT_REPORT_ATTR,
)


def fit_custom_wrist_sections(mesh, namespace):
    """Refine unskinned custom arms before rebuilding the twist chains."""
    from ..skin_quality import mesh_context

    if cmds.currentUnit(q=True, linear=True) != "cm":
        return {}
    _, _, fn, skin, _ = mesh_context(mesh, require_skin=False)
    if skin:
        return {}
    try:
        from ..hand_landmark_preview import _analysis_mesh
        from tech_connector.game_engine.authoring.character_digits import wrist_section

        vertices, triangles = _analysis_mesh(fn)
    except (ImportError, ValueError) as exc:
        return {"reason": str(exc)}
    query = _cached_mesh_interior_query(mesh)
    placed = {}
    for side in ("l", "r"):
        hand = _find_template_joint(side+"_hand", namespace)
        elbow = _find_template_joint(side+"_lowerarm", namespace)
        if not hand or not elbow:
            continue
        points = [[x*.01 for x in cmds.xform(j, q=True, ws=True, t=True)] for j in (hand, elbow)]
        position = wrist_section(vertices, triangles, *points)
        if position is None:
            continue
        target = tuple(float(x)*100. for x in position)
        if query.point_inside(target):
            _set_joint_world_translation_preserving_children(hand, target)
            placed[side+"_hand"] = target
    return placed


def _review_hand_observations(probe, vertices, triangles, observations):
    """Admit measured hinge shifts only. Never copy a provider skeleton."""
    from tech_connector.services.hand_landmark_service import propose_hinges, review_hinge_motion

    if not isinstance(observations, dict) or observations.get("units") != "metres":
        return {"applied": [], "reason": "Expected calibrated observations in metres."}
    try:
        rows = observations["hands"]
        if not isinstance(rows, dict) or not set(rows).issubset({"Left", "Right"}):
            raise ValueError("Expected left or right hand observations.")
        proposals = propose_hinges(probe, vertices, triangles, observations)
        checked = review_hinge_motion(probe, vertices, triangles, proposals)
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        return {"applied": [], "reason": str(exc)}
    # Keep the surface-owned wrist, metacarpal fan, thumb base and caps.
    # A provider can adjust an internal hinge only along the measured ray.
    shifts = checked["landmarks"]
    probe["positions"].update(shifts)
    return {"screened": sorted(_short_name(k) for k in shifts), "applied": [],
            "skipped": checked["skipped"], "motion_review": checked["motion_review"]}


def fit_custom_digit_branches(mesh, namespace, query, *, hand_observations=None):
    """Seed a new studio template from connected fingers before final framing.

    The wrist and arm frame belong to the body solve. A cross-section can
    appear well centered on the wrong finger, so only use a complete hand
    with interior, ordered branches and check its tips after final centering.
    """
    from ..mocap.setup_hik import digit_slots
    from ..skin_quality import mesh_context

    report = {"fitted": [], "unresolved": ["Left", "Right"], "tips": {}}
    if cmds.currentUnit(q=True, linear=True) != "cm":
        report["reason"] = "Custom fingers require a centimetre scene."
        return report
    chains = _studio_finger_chains(namespace)
    # Use the live arm as the frame just as the subsequent skinner does.
    # Running another whole-body solve here can shift the wrist and webs.
    slots, parents, positions = {}, {}, {}
    for side, prefix in (("Left", "l"), ("Right", "r")):
        for slot, role in (("Hand", "hand"), ("ForeArm", "lowerarm")):
            node = _find_template_joint(prefix+"_"+role, namespace)
            if not node:
                return report
            slots[side+slot] = node
    for role, roles in digit_slots():
        chain = chains.get(role, [])
        if len(chain) != len(roles):
            continue
        parent = slots[("Left" if role.startswith("l_") else "Right")+"Hand"]
        for key, node in zip(roles, chain):
            slots[key] = node
            parents[node] = parent
            parent = node
    for node in slots.values():
        positions[node] = [x*.01 for x in cmds.xform(node, q=True, ws=True, t=True)]
    try:
        from ..hand_landmark_preview import _analysis_mesh
        from tech_connector.game_engine.authoring.character_digits import fit_character_digits

        _, _, fn, skin, _ = mesh_context(mesh, require_skin=False)
        if skin:
            report["reason"] = "Check an unskinned copy before fitting custom fingers."
            return report
        vertices, triangles = _analysis_mesh(fn)
        probe = dict(family="biped", slots=slots, parents=parents, positions=positions, joints=[])
        digits = fit_character_digits(probe, vertices, triangles)
        if hand_observations is not None:
            for side in ("Left", "Right"):
                parents[slots[side+"Hand"]] = slots[side+"ForeArm"]
                parents[slots[side+"ForeArm"]] = ""
            report["observations"] = _review_hand_observations(
                probe, vertices, triangles, hand_observations
            )
    except (ImportError, ValueError) as exc:
        report["reason"] = str(exc)
        return report
    for side in ("Left", "Right"):
        if side in digits["unresolved"]:
            continue
        targets = {}
        tips = {}
        for role, roles in digit_slots():
            if not roles[-1].startswith(side):
                continue
            chain = chains.get(role, [])
            if len(chain) != len(roles):
                break
            values = [tuple(100.*x for x in positions[key]) for key in chain]
            if not all(query.point_inside(p) for p in values):
                break
            targets.update(zip(chain, values))
            tips[role] = values[-1]
        if len(tips) != 5:
            continue
        for node, position in targets.items():
            _set_joint_world_translation_preserving_children(node, position)
        if "observations" in report:
            review = report["observations"]
            review["applied"].extend(sorted(
                _short_name(node) for node in targets if _short_name(node) in review.get("screened", ())
            ))
        report["tips"].update(tips)
        report["fitted"].append(side)
        report["unresolved"].remove(side)
    return report


def settle_measured_thumbs(chains, namespace, query, roles):
    """Centering the cap changes the IP bend. Refit only affected thumbs."""
    changed = set()
    for name in roles:
        if not name.endswith("_thumb"):
            continue
        side = name.split("_", 1)[0]
        hand = _find_template_joint(side + "_hand", namespace)
        chain = chains[name]
        before = cmds.xform(chain[2], q=True, ws=True, t=True)
        _conform_thumb(chain, _hand_dorsal(hand, side), query)
        if math.dist(before, cmds.xform(chain[2], q=True, ws=True, t=True)) > 1.e-7:
            changed.add(name)
    return changed


def _measured_digit_issues(name, chain):
    """Read back final pivots after the last cap and frame adjustment."""
    points = [om.MVector(*cmds.xform(j, q=True, ws=True, t=True)) for j in chain]
    reach = points[-1] - points[0]
    steps = [b-a for a, b in zip(points, points[1:])]
    if (any(step * reach <= 0. for step in steps)
            or any(a * b <= 0. for a, b in zip(steps, steps[1:]))):
        return ["reversed segment"]
    if name.endswith("_thumb"):
        first, second, last = steps
        bend = math.degrees(second.angle(last))
        if bend < 4.0 - 1.e-4:
            return ["insufficient thumb rest bend"]
        offset = abs(first.normal() * (second ^ last).normal())
        if offset > .15 + 1.e-4:
            return ["thumb base outside curl plane tolerance"]
    return []


def check_custom_digit_tips(report, chains):
    """Check final world positions against the original branch identities."""
    tips = report["tips"]
    drift = {}
    for name, target in tips.items():
        side = "Left" if name.startswith("l_") else "Right"
        chain = chains[name]
        actual = cmds.xform(chain[-1], query=True, worldSpace=True, translation=True)
        gap = min(math.dist(target, other) for key, other in tips.items()
                  if key != name and key[:2] == name[:2])
        drift[name] = math.dist(actual, target)
        # Keep the terminal in its own half of the gap to any adjacent
        # cap. An interior point on another branch is still a failed fit.
        issues = _measured_digit_issues(name, chain) if len(chain) >= 4 else []
        if drift[name] >= .5*gap:
            issues.append("terminal outside measured branch")
        if issues:
            report.setdefault("issues", {})[name] = issues
            if side not in report["unresolved"]:
                report["unresolved"].append(side)
    report["tip_drift_cm"] = drift


def _fit_studio_wrist(
    query: MeshInteriorQuery,
    side: str,
    namespace: str,
) -> Optional[Vector3]:
    """Place a wrist at the narrow arm-to-palm section and center it in 3D."""
    lowerarm = _find_template_joint("{0}_lowerarm".format(side), namespace)
    hand = _find_template_joint("{0}_hand".format(side), namespace)
    if not lowerarm or not hand:
        return None
    elbow = om.MVector(*cmds.xform(lowerarm, query=True, worldSpace=True, translation=True))
    direction = 1.0 if side == "l" else -1.0
    tips = []
    for digit in ("index", "middle", "ring", "pinky"):
        tip = _find_template_joint("{0}_{1}_05".format(side, digit), namespace)
        if tip:
            tips.append(
                om.MVector(*cmds.xform(tip, query=True, worldSpace=True, translation=True))
            )
    if len(tips) != 4:
        return None
    shortest = min(tips, key=lambda point: (point.x - elbow.x) * direction)
    segment = shortest - elbow
    if segment.length() <= 1.0e-8:
        return None

    best = None
    best_score = float("inf")
    # Search an absolute elbow-to-shortest-fingertip band. Unlike searching
    # around the current hand joint, this cannot drift inward on repeated runs.
    for step in range(28):
        ratio = 0.45 + (step * 0.01)
        sample_vector = elbow + (segment * ratio)
        candidate = (sample_vector.x, sample_vector.y, sample_vector.z)
        for _pass in range(2):
            candidate, _y_clearance, y_ok = query.recenter_axis(candidate, "y")
            candidate, _z_clearance, z_ok = query.recenter_axis(candidate, "z")
        if not (y_ok and z_ok and query.point_inside(candidate)):
            continue
        y_interval = _choose_interval(query.axis_intervals(candidate, "y"), candidate[1])
        z_interval = _choose_interval(query.axis_intervals(candidate, "z"), candidate[2])
        if not y_interval or not z_interval:
            continue
        area = (y_interval[1] - y_interval[0]) * (z_interval[1] - z_interval[0])
        # A weak center prior prevents noisy topology from moving the wrist to
        # the edge of the search band when section areas are nearly identical.
        score = area * (1.0 + abs(ratio - 0.58) * 0.20)
        if score < best_score:
            best_score = score
            best = candidate
    if best is not None:
        _set_joint_world_translation(hand, best)
    return best


def _studio_digit_surface_rows(
    query: MeshInteriorQuery,
    side: str,
    chains: Dict[str, List[str]],
    namespace: str,
) -> Dict[str, object]:
    """Detect finger rows from mesh sections without assuming palm-plane axis.

    Studio references usually spread digits along world Z, but imported humanoid
    meshes commonly spread them along world Y. Test both candidates and retain
    the cross-section that actually separates four narrow digit volumes.
    """
    wrist_joint = _find_template_joint("{0}_hand".format(side), namespace)
    thumb_chain = chains.get("{0}_thumb".format(side)) or []
    digit_names = ("index", "middle", "ring", "pinky")
    digit_chains = [chains.get("{0}_{1}".format(side, digit)) or [] for digit in digit_names]
    if not wrist_joint or not thumb_chain or any(not chain for chain in digit_chains):
        return {}

    wrist = cmds.xform(wrist_joint, query=True, worldSpace=True, translation=True)
    tips = [cmds.xform(chain[-1], query=True, worldSpace=True, translation=True) for chain in digit_chains]
    direction = 1.0 if side == "l" else -1.0
    shortest = min(tips, key=lambda point: (point[0] - wrist[0]) * direction)
    # Sample distally enough that palm webbing no longer merges neighboring
    # fingers into one interval.
    sample_step = query.diagonal * 0.003
    best_intervals = []
    best_row_axis = None
    best_thickness_axis = None
    best_score = -1.0
    # The authored template can sit several finger-thicknesses above or below
    # the target mesh before fitting. Search a small distal X/Y grid instead of
    # assuming that one template-derived horizontal slice crosses all digits.
    for row_axis, thickness_axis in (("z", "y"), ("y", "z")):
        row_component = 2 if row_axis == "z" else 1
        thickness_component = 1 if thickness_axis == "y" else 2
        preferred_thickness = sum(
            point[thickness_component] for point in tips
        ) / float(len(tips))
        for x_ratio in (0.70, 0.75, 0.80, 0.85, 0.90):
            common_x = wrist[0] + ((shortest[0] - wrist[0]) * x_ratio)
            for offset in (
                0.0, -1.0, 1.0, -2.0, 2.0, -3.0, 3.0, -4.0, 4.0,
                -5.0, 5.0, -6.0, 6.0, -7.0, 7.0, -8.0, 8.0,
            ):
                sample = [common_x, wrist[1], wrist[2]]
                sample[thickness_component] = preferred_thickness + offset * sample_step
                intervals = [
                    interval for interval in query.axis_intervals(tuple(sample), row_axis)
                    if (interval[1] - interval[0]) <= query.diagonal * 0.03
                    and abs(
                        ((interval[0] + interval[1]) * 0.5)
                        - (sum(point[row_component] for point in tips) / float(len(tips)))
                    ) <= query.diagonal * 0.07
                ]
                if len(intervals) != 4:
                    continue
                score = min(interval[1] - interval[0] for interval in intervals)
                if score > best_score:
                    best_score = score
                    best_intervals = intervals
                    best_row_axis = row_axis
                    best_thickness_axis = thickness_axis
    if len(best_intervals) != 4:
        return {}

    centers = [(interval[0] + interval[1]) * 0.5 for interval in best_intervals]
    row_component = 2 if best_row_axis == "z" else 1
    thumb_row = cmds.xform(
        thumb_chain[-1], query=True, worldSpace=True, translation=True
    )[row_component]
    centers.sort(reverse=thumb_row > (sum(centers) / float(len(centers))))
    return {
        "row_axis": best_row_axis,
        "thickness_axis": best_thickness_axis,
        "centers": dict(zip(digit_names, centers)),
    }


def _studio_thumb_tip_from_sections(
    query: MeshInteriorQuery,
    side: str,
    wrist: om.MVector,
    source: List[om.MVector],
) -> Optional[Vector3]:
    """Find the distal thumb volume independently of the neighboring fingers."""
    if len(source) < 2:
        return None
    lateral_sign = 1.0 if side == "l" else -1.0
    authored_delta = source[-1].z - wrist.z
    thumb_side_sign = 1.0 if authored_delta >= 0.0 else -1.0
    minimum_thumb_offset = max(
        abs(authored_delta) * 0.55,
        query.diagonal * 0.02,
    )
    authored_reach = abs(source[-1].x - wrist.x)
    maximum_reach = max(authored_reach * 1.35, query.diagonal * 0.065)
    base_y = sum(point.y for point in source) / float(len(source))
    y_step = query.diagonal * 0.004
    best = None
    best_lateral = -1.0
    for step in range(16, 101):
        ratio = step / 100.0
        x_value = wrist.x + (lateral_sign * maximum_reach * ratio)
        section_candidates = []
        for y_offset in (0.0, -1.0, 1.0, -2.0, 2.0, -3.0, 3.0):
            y_value = base_y + (y_offset * y_step)
            for interval in query.axis_intervals((x_value, y_value, wrist.z), "z"):
                width = interval[1] - interval[0]
                z_value = (interval[0] + interval[1]) * 0.5
                signed_offset = (z_value - wrist.z) * thumb_side_sign
                if signed_offset <= minimum_thumb_offset:
                    continue
                if width > query.diagonal * 0.035:
                    continue
                proposal = (x_value, y_value, z_value)
                centered, inside = _depth_centered_inside_point(query, proposal)
                if inside:
                    section_candidates.append((signed_offset, centered))
        if not section_candidates:
            continue
        # The thumb is the component furthest from the four main digit rows.
        _offset, candidate = max(section_candidates, key=lambda item: item[0])
        lateral = (candidate[0] - wrist.x) * lateral_sign
        if lateral > best_lateral:
            best_lateral = lateral
            best = candidate
    return best


def _studio_digit_tip_from_row(
    query: MeshInteriorQuery,
    side: str,
    wrist: om.MVector,
    row_value: float,
    preferred_thickness: float,
    row_axis: str = "z",
    thickness_axis: str = "y",
) -> Optional[Vector3]:
    """Resolve one fingertip from its isolated top-view digit row."""
    lateral_sign = 1.0 if side == "l" else -1.0
    thickness_step = query.diagonal * 0.0025
    inset = max(query.diagonal * 0.0015, query.tolerance * 20.0)
    best = None
    best_lateral = -1.0
    row_component = 1 if row_axis == "y" else 2
    thickness_component = 1 if thickness_axis == "y" else 2
    for offset in (
        0.0, -1.0, 1.0, -2.0, 2.0, -3.0, 3.0, -4.0, 4.0,
        -5.0, 5.0, -6.0, 6.0, -7.0, 7.0, -8.0, 8.0,
    ):
        sample = [wrist.x, wrist.y, wrist.z]
        sample[row_component] = row_value
        sample[thickness_component] = preferred_thickness + (offset * thickness_step)
        intervals = query.axis_intervals(tuple(sample), "x")
        for interval in intervals:
            distal_x = interval[1] - inset if lateral_sign > 0.0 else interval[0] + inset
            lateral = (distal_x - wrist.x) * lateral_sign
            if lateral <= query.diagonal * 0.02 or lateral > query.diagonal * 0.20:
                continue
            proposal = [distal_x, sample[1], sample[2]]
            centered, _clearance, centered_ok = query.recenter_axis(
                tuple(proposal), thickness_axis
            )
            inside = centered_ok and query.point_inside(centered)
            if inside and lateral > best_lateral:
                best_lateral = lateral
                best = centered
    return best


def _fit_studio_hand_from_reference(
    query: MeshInteriorQuery,
    root: str,
    chains: Dict[str, List[str]],
    namespace: str = "",
) -> Dict[str, object]:
    """Locally conform an atlas-seeded hand without rebuilding its anatomy."""
    targets = {}
    locally_centered = []
    moved_inside = []
    for chain in chains.values():
        for joint in chain:
            if joint in targets:
                continue
            source = tuple(
                cmds.xform(joint, query=True, worldSpace=True, translation=True)
            )
            target = source
            success = query.point_inside(source)
            if not success:
                centered, centered_ok = _depth_centered_inside_point(query, source)
                if centered_ok:
                    move_distance = (
                        om.MVector(*centered) - om.MVector(*source)
                    ).length()
                    if move_distance <= query.diagonal * 0.018:
                        target = centered
                        success = True
                        locally_centered.append(_short_name(joint))
            if not success:
                repaired, repaired_ok = _bounded_move_inside(
                    query, source, query.diagonal * 0.025
                )
                if repaired_ok:
                    target = repaired
                    success = True
                    moved_inside.append(_short_name(joint))
            targets[joint] = target

    # Preserve transferred non-thumb joint depths. The old world-Y pass
    # overwrote the local reference, even on a rolled hand. The dedicated
    # knuckle pass below applies the studio dorsal convention in hand space.
    mesh_centerline_fitted = []
    for chain_name, chain in chains.items():
        for joint in chain:
            source = targets.get(joint)
            if source is None:
                continue
            if not chain_name.endswith("_thumb"):
                continue
            # Retain the existing independent thumb behavior.
            interval = _choose_interval(query.axis_intervals(source, "y"), source[1])
            if interval:
                candidate = (source[0], (interval[0] + interval[1]) * 0.5, source[2])
                if query.point_inside(candidate):
                    targets[joint] = candidate
                    if not _short_name(joint).endswith("_01"):
                        mesh_centerline_fitted.append(_short_name(joint))

    hand_tips = []
    for side in ("l", "r"):
        hand_tip = _find_template_joint("{0}_handTip".format(side), namespace)
        if hand_tip:
            hand_tips.append(hand_tip)
            source = tuple(
                cmds.xform(hand_tip, query=True, worldSpace=True, translation=True)
            )
            centered, success = _depth_centered_inside_point(query, source)
            if success:
                targets[hand_tip] = centered
            else:
                targets[hand_tip] = source

    for joint in sorted(targets, key=lambda node: node.count("|")):
        _set_joint_world_translation(joint, targets[joint])
    for chain in chains.values():
        for parent, child in zip(chain, chain[1:]):
            _orient_joint_x_to_child(parent, child)

    checked = list(dict.fromkeys(list(targets) + hand_tips))
    outside = [
        _short_name(joint)
        for joint in checked
        if not query.point_inside(
            tuple(cmds.xform(joint, query=True, worldSpace=True, translation=True))
        )
    ]
    report = {
        "method": "approved_reference_atlas_local_volume_conform",
        "joint_count": len(checked),
        "inside_count": len(checked) - len(outside),
        "outside_joints": outside,
        "locally_centered": locally_centered,
        "moved_inside": moved_inside,
        "reference_layout_preserved": True,
        "mesh_centerline_fitted": mesh_centerline_fitted,
    }
    _set_string_attr(root, HAND_FIT_REPORT_ATTR, json.dumps(report, sort_keys=True))
    return report


def fit_studio_hand_joints(
    mesh: str,
    root: str,
    namespace: str = "",
    preserve_reference_layout: bool = False,
) -> Dict[str, object]:
    """Fit detailed studio fingers to the actual hand volume.

    The template supplies digit spread, proportions, and bend planes.  Each
    chain is kept as long as the mesh allows and is centered through the local
    mesh thickness, so placement is not merely a front-view projection.
    """
    query = _cached_mesh_interior_query(mesh)
    chains = _studio_finger_chains(namespace)
    if preserve_reference_layout:
        return _fit_studio_hand_from_reference(
            query, root, chains, namespace=namespace
        )
    report = {
        "method": "anatomical_palm_fan_volume_centered",
        "chain_scales": {},
        "fallback_joints": [],
        "outside_joints": [],
        "hand_tips": {},
        "joint_count": 0,
        "inside_count": 0,
        "wrists": {},
    }

    # Capture independent anatomical targets before moving the wrist. Moving a
    # parent carries all descendants in Maya; using those carried positions as
    # the next pass's source caused the entire hand to drift on every rebuild.
    source_positions = {
        joint: om.MVector(
            *cmds.xform(joint, query=True, worldSpace=True, translation=True)
        )
        for chain in chains.values()
        for joint in chain
    }
    report["source_thumb_positions"] = {
        chain_name: [
            [round(float(value), 6) for value in source_positions[joint]]
            for joint in chain
        ]
        for chain_name, chain in chains.items()
        if chain_name.endswith("_thumb")
    }
    surface_rows = {}
    for side in ("l", "r"):
        rows = _studio_digit_surface_rows(query, side, chains, namespace)
        if rows:
            for digit, row_value in rows["centers"].items():
                surface_rows["{0}_{1}".format(side, digit)] = {
                    "value": row_value,
                    "row_axis": rows["row_axis"],
                    "thickness_axis": rows["thickness_axis"],
                }
    report["surface_rows"] = {
        name: {
            "value": round(float(value["value"]), 6),
            "row_axis": value["row_axis"],
            "thickness_axis": value["thickness_axis"],
        }
        for name, value in surface_rows.items()
    }

    for side in ("l", "r"):
        wrist = _fit_studio_wrist(query, side, namespace)
        if wrist is not None:
            report["wrists"][side] = [round(float(value), 6) for value in wrist]

    for chain_name, chain in chains.items():
        source = [source_positions[joint] for joint in chain]
        side, digit = chain_name.split("_", 1)
        wrist_joint = _find_template_joint("{0}_hand".format(side), namespace)
        wrist = (
            om.MVector(*cmds.xform(wrist_joint, query=True, worldSpace=True, translation=True))
            if wrist_joint else source[0]
        )
        anchor = source[0]
        if digit == "thumb":
            local_anchor, local_anchor_ok = _bounded_move_inside(
                query,
                (anchor.x, anchor.y, anchor.z),
                query.diagonal * 0.025,
            )
            if local_anchor_ok:
                local_anchor, centered_ok = _depth_centered_inside_point(
                    query, local_anchor
                )
                if centered_ok:
                    anchor = om.MVector(*local_anchor)
        chosen_scale = None
        chosen_targets = None
        thumb_surface_factor = 1.0
        thumb_tip = None
        digit_tip = None
        if digit == "thumb":
            thumb_tip = _studio_thumb_tip_from_sections(
                query, side, wrist, source
            )
            if thumb_tip:
                report.setdefault("thumb_section_tips", {})[chain_name] = [
                    round(float(value), 6) for value in thumb_tip
                ]
            chord = source[-1] - anchor
            if chord.length() > 1.0e-8:
                ray_direction = chord.normal()
                hits = query._ray_hits(
                    (anchor.x, anchor.y, anchor.z),
                    om.MFloatVector(ray_direction.x, ray_direction.y, ray_direction.z),
                    query.diagonal,
                )
                distances = [
                    (om.MVector(hit.x, hit.y, hit.z) - anchor) * ray_direction
                    for hit in hits
                ]
                # A thumb root often sits close to the webbing surface. Ignore
                # that immediate exit and take the first genuinely distal hit.
                minimum_distal_hit = chord.length() * 0.75
                distances = [
                    distance for distance in distances
                    if distance > max(query.tolerance, minimum_distal_hit)
                ]
                if distances:
                    inset = max(query.diagonal * 0.002, query.tolerance * 20.0)
                    thumb_surface_factor = min(
                        2.5,
                        max(0.75, (min(distances) - inset) / chord.length()),
                    )
            report.setdefault("thumb_surface_factors", {})[chain_name] = round(
                float(thumb_surface_factor), 4
            )
        elif chain_name in surface_rows:
            row = surface_rows[chain_name]
            thickness_component = 1 if row["thickness_axis"] == "y" else 2
            digit_tip = _studio_digit_tip_from_row(
                query,
                side,
                wrist,
                row["value"],
                source[-1][thickness_component],
                row_axis=row["row_axis"],
                thickness_axis=row["thickness_axis"],
            )
            if digit_tip:
                report.setdefault("digit_section_tips", {})[chain_name] = [
                    round(float(value), 6) for value in digit_tip
                ]
        for step in range(101):
            scale = 1.0 - (step * 0.01)
            if scale < 0.20:
                break
            targets = []
            valid = True
            if digit == "thumb":
                if thumb_tip:
                    distal = om.MVector(*thumb_tip)
                    authored_lengths = [0.0]
                    for start, end in zip(source, source[1:]):
                        authored_lengths.append(authored_lengths[-1] + (end - start).length())
                    total_length = max(authored_lengths[-1], 1.0e-8)
                    proposals = [
                        anchor + ((distal - anchor) * (distance / total_length) * scale)
                        for distance in authored_lengths
                    ]
                else:
                    proposals = [
                        anchor + ((position - anchor) * thumb_surface_factor * scale)
                        for position in source
                    ]
            else:
                # Build a clean, non-crossing palm fan from this digit's own
                # fingertip direction.  Five-joint chains represent MCP,
                # proximal, middle, distal, and tip landmarks.
                surface_tip = om.MVector(*(digit_tip or source[-1]))
                if chain_name in surface_rows:
                    row_axis = surface_rows[chain_name]["row_axis"]
                    if row_axis == "y":
                        surface_tip.y = surface_rows[chain_name]["value"]
                    else:
                        surface_tip.z = surface_rows[chain_name]["value"]
                distal = wrist + ((surface_tip - wrist) * scale)
                root_fraction = {
                    "index": 0.40,
                    "middle": 0.38,
                    "ring": 0.40,
                    "pinky": 0.44,
                }.get(digit, 0.40)
                digit_root = wrist + ((distal - wrist) * root_fraction)
                fractions = (0.0, 0.32, 0.61, 0.83, 1.0)
                proposals = [
                    digit_root + ((distal - digit_root) * fraction)
                    for fraction in fractions[:len(chain)]
                ]
            for proposal_vector in proposals:
                proposal = (proposal_vector.x, proposal_vector.y, proposal_vector.z)
                centered, inside = _depth_centered_inside_point(query, proposal)
                if not inside and digit == "thumb":
                    centered, inside = _bounded_move_inside(
                        query,
                        proposal,
                        query.diagonal * 0.0125,
                    )
                    if inside:
                        centered_candidate, centered_ok = _depth_centered_inside_point(
                            query, centered
                        )
                        if centered_ok:
                            centered = centered_candidate
                if not inside:
                    valid = False
                    break
                targets.append(centered)
            if valid:
                chosen_scale = scale
                chosen_targets = targets
                break

        if chosen_targets is None:
            chosen_scale = 1.0
            chosen_targets = []
            for joint, position in zip(chain, source):
                proposal = (position.x, position.y, position.z)
                centered, inside = _depth_centered_inside_point(query, proposal)
                if not inside:
                    centered, inside = _bounded_move_inside(
                        query,
                        proposal,
                        query.diagonal * 0.0125,
                    )
                    if inside:
                        report["fallback_joints"].append(_short_name(joint))
                chosen_targets.append(centered)

        for joint, target in zip(chain, chosen_targets):
            _set_joint_world_translation(joint, target)
        report["chain_scales"][chain_name] = round(float(chosen_scale), 4)

    # The palm endpoint belongs at the knuckle row, not at a template-space
    # offset.  Rebuilding it also prevents the prior left/right asymmetry.
    for side in ("l", "r"):
        knuckles = []
        for digit in ("index", "middle", "ring", "pinky"):
            chain = chains.get("{0}_{1}".format(side, digit)) or []
            if chain:
                knuckles.append(
                    cmds.xform(chain[0], query=True, worldSpace=True, translation=True)
                )
        hand_tip = _find_template_joint("{0}_handTip".format(side), namespace)
        if hand_tip and knuckles:
            centroid = tuple(
                sum(point[axis] for point in knuckles) / float(len(knuckles))
                for axis in range(3)
            )
            target, inside = _depth_centered_inside_point(query, centroid)
            if not inside:
                target, inside = query.move_inside(centroid)
            if inside:
                _set_joint_world_translation(hand_tip, target)
            report["hand_tips"][side] = [round(float(value), 6) for value in target]

    for chain in chains.values():
        for parent, child in zip(chain, chain[1:]):
            _orient_joint_x_to_child(parent, child)

    checked = []
    for chain in chains.values():
        checked.extend(chain)
    checked.extend(
        joint
        for joint in (
            _find_template_joint("l_hand", namespace),
            _find_template_joint("l_handTip", namespace),
            _find_template_joint("r_hand", namespace),
            _find_template_joint("r_handTip", namespace),
        )
        if joint
    )
    checked = list(dict.fromkeys(checked))
    outside = []
    for joint in checked:
        position = tuple(cmds.xform(joint, query=True, worldSpace=True, translation=True))
        if not query.point_inside(position):
            outside.append(_short_name(joint))
    report["joint_count"] = len(checked)
    report["outside_joints"] = outside
    report["inside_count"] = len(checked) - len(outside)
    _set_string_attr(root, HAND_FIT_REPORT_ATTR, json.dumps(report, sort_keys=True))
    return report


def _thumb_rest_bend(previous, chord, target, dorsal, query, minimum_bend_degrees=4.0):
    """Retain the measured IP position unless a contained rest bend is needed."""
    tip = previous + chord
    target_vector = om.MVector(*target)
    chord_direction = chord.normal()
    line_point = previous + chord_direction * (
        (target_vector - previous) * chord_direction
    )
    bend_offset = target_vector - line_point
    if bend_offset.length() <= 1.0e-8:
        bend_offset = om.MVector(dorsal)
    bend_offset.normalize()

    def _joint_angle(offset_distance: float) -> float:
        candidate = line_point + bend_offset * offset_distance
        first = candidate - previous
        second = tip - candidate
        if first.length() <= 1.0e-8 or second.length() <= 1.0e-8:
            return 0.0
        cosine = max(-1.0, min(1.0, float(
            first.normal() * second.normal()
        )))
        return math.degrees(math.acos(cosine))

    target_offset = (target_vector - line_point).length()
    target_angle = _joint_angle(target_offset)
    required_angle = max(0.0, float(minimum_bend_degrees))
    if target_angle < required_angle:
        low = target_offset
        high = max(low, chord.length() * 0.01)
        maximum_offset = chord.length() * 0.15
        while high < maximum_offset and _joint_angle(high) < required_angle:
            high = min(maximum_offset, high * 1.75)
        if _joint_angle(high) >= required_angle:
            for _iteration in range(24):
                midpoint = (low + high) * 0.5
                if _joint_angle(midpoint) < required_angle:
                    low = midpoint
                else:
                    high = midpoint
            candidate = line_point + bend_offset * high
            candidate_tuple = (candidate.x, candidate.y, candidate.z)
            if query.point_inside(candidate_tuple):
                target = candidate_tuple
                target_angle = _joint_angle(high)
    return target, target_angle


def fit_studio_distal_thumb_joints(
    mesh: str,
    namespace: str = "",
    smoothing: float = 0.0,
    minimum_bend_degrees: float = 4.0,
) -> Dict[str, object]:
    """Restore the topology-authored distal thumb pivots and rest bend.

    The topology/reference solve already owns the longitudinal knuckle
    and fingertip locations. ``smoothing`` is retained as an explicit opt-in
    for legacy data, but defaults to zero so a generic chord fraction cannot
    replace those anatomical landmarks.
    """
    query = _cached_mesh_interior_query(mesh)
    smoothing = max(0.0, min(float(smoothing), 1.0))
    dorsal_vectors = solve_reference_thumb_dorsal_vectors(mesh)
    reference_points, reference_cases = solve_reference_detail_points(mesh)
    placed = {}
    bend_degrees = {}
    for side in ("l", "r"):
        previous_joint = _find_template_joint(
            "{0}_thumb_02".format(side), namespace
        )
        knuckle_joint = _find_template_joint(
            "{0}_thumb_03".format(side), namespace
        )
        tip_joint = _find_template_joint(
            "{0}_thumb_04".format(side), namespace
        )
        if not previous_joint or not knuckle_joint or not tip_joint:
            continue
        previous_name = "{0}_thumb_02".format(side)
        approved_previous = reference_points.get(previous_name)
        if approved_previous is not None and query.point_inside(approved_previous):
            _set_joint_world_translation_preserving_children(
                previous_joint, approved_previous
            )
            placed[previous_name] = approved_previous
        tip_name = "{0}_thumb_04".format(side)
        approved_tip = reference_points.get(tip_name)
        if approved_tip is not None and query.point_inside(approved_tip):
            # The approved topology point is already centered just inside the
            # actual fingertip cap. Keeping the inherited template tip left it
            # near the distal pad on non-reference proportions.
            _set_joint_world_translation_preserving_children(
                tip_joint, approved_tip
            )
            placed[tip_name] = approved_tip
        previous = om.MVector(*cmds.xform(
            previous_joint, query=True, worldSpace=True, translation=True
        ))
        knuckle = om.MVector(*cmds.xform(
            knuckle_joint, query=True, worldSpace=True, translation=True
        ))
        tip = om.MVector(*cmds.xform(
            tip_joint, query=True, worldSpace=True, translation=True
        ))
        chord = tip - previous
        if chord.length() <= 1.0e-8:
            continue
        # Keep the topology-transferred IP hinge on the visible crease. The
        # chord target exists only for an explicit legacy smoothing request;
        # using it by default moved thumb03 along the digit and off its knuckle.
        knuckle_name = "{0}_thumb_03".format(side)
        approved_knuckle = reference_points.get(knuckle_name)
        chord_target = (
            om.MVector(*approved_knuckle)
            if approved_knuckle is not None
            else previous + (chord * 0.52)
        )
        proposal = (
            (knuckle * (1.0 - smoothing))
            + (chord_target * smoothing)
        )
        dorsal = om.MVector(*dorsal_vectors.get(
            "{0}_thumb_03".format(side),
            (0.0, 1.0, 0.0),
        ))
        dorsal -= chord.normal() * (dorsal * chord.normal())
        if dorsal.length() <= 1.0e-8:
            dorsal = om.MVector(0.0, 1.0, 0.0)
            dorsal -= chord.normal() * (dorsal * chord.normal())
        if dorsal.length() <= 1.0e-8:
            continue
        dorsal.normalize()
        target = (proposal.x, proposal.y, proposal.z)
        inside = bool(
            approved_knuckle is not None and query.point_inside(target)
        )
        if not inside:
            target, _clearance, section_found = _place_along_direction_fraction(
                query,
                target,
                dorsal,
                0.5,
            )
            inside = bool(section_found and query.point_inside(target))
        if not inside:
            target, inside = _bounded_move_inside(
                query,
                (proposal.x, proposal.y, proposal.z),
                query.diagonal * 0.008,
            )
        if not inside:
            continue
        target, target_angle = _thumb_rest_bend(
            previous, chord, target, dorsal, query, minimum_bend_degrees
        )
        _set_joint_world_translation_preserving_children(
            knuckle_joint, target
        )
        placed[knuckle_name] = target
        bend_degrees[knuckle_name] = float(target_angle)
    return {
        "placed": placed,
        "placed_count": len(placed),
        "bend_degrees": bend_degrees,
        "minimum_bend_degrees": float(minimum_bend_degrees),
        "reference_cases": reference_cases,
    }


def fit_studio_thumb_root_depth(
    mesh: str,
    namespace: str = "",
    dorsal_fraction: float = 0.45,
) -> Dict[str, object]:
    """Seat thumb_01 slightly palmar of center without moving its children.

    A world-axis hand-depth solve is unreliable where the thumb mound turns
    away from the palm. Use the topology-transferred thumb dorsal vector (or
    the joint's local Y fallback), then place the CMC pivot at a modest 45%
    through that local section. The distal knuckle chain stays fixed in world
    space while only thumb_01 moves inward from the dorsal shell.
    """
    query = _cached_mesh_interior_query(mesh)
    dorsal_vectors = solve_reference_thumb_dorsal_vectors(mesh)
    fraction = max(0.0, min(float(dorsal_fraction), 1.0))
    placed = {}
    for side in ("l", "r"):
        name = "{0}_thumb_01".format(side)
        joint = _find_template_joint(name, namespace)
        if not joint:
            continue
        original = tuple(cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        dorsal_value = dorsal_vectors.get(name)
        if dorsal_value is not None:
            dorsal = om.MVector(*dorsal_value)
        else:
            dorsal = om.MVector(_joint_world_axes(joint)["y"])
        target, clearance, found = _place_along_direction_fraction(
            query, original, dorsal, fraction
        )
        if not found or not query.point_inside(target):
            continue
        _set_joint_world_translation_preserving_children(joint, target)
        placed[name] = {
            "position": target,
            "offset": tuple(
                float(target[index]) - float(original[index])
                for index in range(3)
            ),
            "clearance": float(clearance),
        }
    return {
        "placed": placed,
        "placed_count": len(placed),
        "dorsal_fraction": fraction,
        "distal_children_preserved": True,
    }


def conform_measured_fingers(mesh, namespace, chains, roles, query):
    """Apply the studio rules to measured proposals in the settled hand frame.

    Only complete measured hands participate. Keep 01 independent and the
    terminal fixed. Do not restore any atlas coordinates over the proposal.
    """
    from .finger_bend import (
        _enforce_no_reverse_finger_bend,
        _project_finger_chain_to_tip_plane,
    )

    report = {"knuckles": fit_studio_finger_knuckle_height(
        mesh, namespace, only_chains=roles), "reverse_bend_cm": {}, "thumbs": {}}
    for name in sorted(roles):
        chain = chains[name]
        side = name.split("_", 1)[0]
        hand = _find_template_joint(side + "_hand", namespace)
        dorsal = _hand_dorsal(hand, side)
        if not name.endswith("_thumb"):
            _project_finger_chain_to_tip_plane(chain, query=query)
            report["reverse_bend_cm"][name] = _enforce_no_reverse_finger_bend(
                chain[1:], query=query, dorsal_hint=tuple(dorsal))
            continue

        report["thumbs"][name] = _conform_thumb(chain, dorsal, query)
    return report


def _conform_thumb(chain, dorsal, query):
    from .finger_bend import _limit_thumb_plane_offset

    start, hinge, tip = [om.MVector(*cmds.xform(j, q=True, ws=True, t=True))
                         for j in chain[1:]]
    chord = tip - start
    if chord.length() <= 1.e-8:
        return {}
    dorsal -= chord.normal() * (dorsal * chord.normal())
    if dorsal.length() <= 1.e-8:
        return {}
    target, angle = _thumb_rest_bend(start, chord, tuple(hinge), dorsal.normal(), query)
    if (om.MVector(*target)-hinge).length() > 1.e-8:
        _set_joint_world_translation_preserving_children(chain[2], target)
    return {
        "bend_degrees": angle,
        "base_plane_offset_ratio": _limit_thumb_plane_offset(chain, query),
    }


def _hand_dorsal(hand, side):
    z = om.MVector(_joint_world_axes(hand)["z"])
    return -z if side == "l" else z


def fit_studio_finger_knuckle_height(
    mesh: str,
    namespace: str = "",
    upper_fraction: float = 0.625,
    *, only_chains=None,
) -> Dict[str, object]:
    """Fit a coherent dorsal-biased 02-05 axis, keeping the tip anchored."""
    query = _cached_mesh_interior_query(mesh)
    fraction = max(0.5, min(float(upper_fraction), 0.75))
    placed, skipped = {}, {}
    def xyz(v):
        return (v.x, v.y, v.z)
    def section(point, dorsal):
        source = point - dorsal * query.diagonal
        hits = query._ray_hits(xyz(source), om.MFloatVector(*xyz(dorsal)),
                               query.diagonal * 2.0)
        intervals = _pair_intersection_intervals(
            [(om.MVector(h.x, h.y, h.z)-source)*dorsal for h in hits], query.tolerance)
        interval = next((v for v in intervals if v[0] <= query.diagonal <= v[1]), None)
        if interval is None or interval[1]-interval[0] <= 1e-8:
            return None
        return tuple(v-query.diagonal for v in interval)
    for chain_name, chain in _studio_finger_chains(namespace).items():
        if only_chains is not None and chain_name not in only_chains:
            continue
        if chain_name.endswith("_thumb") or len(chain) != 5:
            continue
        hand = _find_template_joint(chain_name.split("_", 1)[0]+"_hand", namespace)
        if not hand:
            continue
        points = [om.MVector(*cmds.xform(j,q=True,ws=True,t=True)) for j in chain]
        chord = points[4]-points[1]
        length = chord.length()
        if length <= 1e-8:
            continue
        axis = chord.normal()
        dorsal = _hand_dorsal(hand, chain_name.split("_", 1)[0])
        dorsal -= axis*(dorsal*axis)
        if dorsal.length() <= 1e-8:
            continue
        dorsal.normalize()
        ts = [((p-points[1])*axis)/length for p in points[1:]]
        if not 0 < ts[1] < ts[2] < 1:
            skipped[chain_name] = "invalid_order"
            continue
        bases = [points[1]+chord*t for t in ts]
        if max((p-b).length() for p,b in zip(points[1:],bases)) > length*0.08:
            skipped[chain_name] = "curved_reference_chain"
            continue
        sections = [section(b,dorsal) for b in bases[:3]]
        if any(v is None for v in sections):
            skipped[chain_name] = "missing_axis_section"
            continue
        # Fit one offset at 02, tapering linearly to the existing tip.
        weights = [1-t for t in ts[:3]]
        desired = [lo+(hi-lo)*fraction for lo,hi in sections]
        offset = sum(w*d for w,d in zip(weights,desired))/sum(w*w for w in weights)
        low = max((lo+0.1*(hi-lo))/w for w,(lo,hi) in zip(weights,sections))
        high = min((hi-0.1*(hi-lo))/w for w,(lo,hi) in zip(weights,sections))
        if low > high:
            skipped[chain_name] = "no_feasible_straight_axis"
            continue
        offset = max(low,min(high,offset))
        targets = [b+dorsal*(offset*(1-t)) for b,t in zip(bases,ts)]
        samples = [targets[0]+(targets[-1]-targets[0])*(i/16.0) for i in range(16)]
        if not all(query.point_inside(xyz(p)) for p in samples):
            skipped[chain_name] = "axis_exits_mesh"
            continue
        # Metacarpal remains independent and retains its approved reference depth.
        for i,target in enumerate(targets,1):
            _set_joint_world_translation_preserving_children(chain[i],xyz(target))
            placed[_short_name(chain[i])] = {"previous_position":xyz(points[i]),
                "position":xyz(target), "dorsal_direction":xyz(dorsal),
                "axis_offset":offset, "axis_fraction":ts[i-1]}
    return {"placed":placed,"placed_count":len(placed),"skipped":skipped,
            "method":"coherent_dorsal_axis","desired_section_fraction":fraction}
