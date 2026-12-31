"""Keep finger joints in their bend planes and fit fingertips."""

from __future__ import annotations
import math
from typing import Dict, List, Optional, Tuple
import maya.cmds as cmds
import maya.api.OpenMaya as om
from maya_tools.Rigging.mocap import setup_hik

from .joint_axes import (
    _joint_world_axes,
    _set_joint_world_translation,
    _set_joint_world_translation_preserving_children,
)
from .joint_mapping import (
    _short_name,
    _find_template_joint,
)
from .mesh_sections import (
    _recenter_along_direction,
    MeshInteriorQuery,
    _cached_mesh_interior_query,
)
from .skeleton_layout import (
    Vector3,
)


def _finger_plane_normal(joint: str, fallback: Vector3) -> Vector3:
    child_joints = cmds.listRelatives(joint, children=True, type="joint", fullPath=True) or []
    if not child_joints:
        return fallback
    child = child_joints[0]
    grandchild_joints = cmds.listRelatives(child, children=True, type="joint", fullPath=True) or []
    if not grandchild_joints:
        return fallback
    parent_position = om.MVector(*cmds.xform(joint, query=True, worldSpace=True, translation=True))
    child_position = om.MVector(*cmds.xform(child, query=True, worldSpace=True, translation=True))
    end_position = om.MVector(*cmds.xform(grandchild_joints[0], query=True, worldSpace=True, translation=True))
    normal = (child_position - parent_position) ^ (end_position - child_position)
    if normal.length() <= 1.0e-8:
        return fallback
    normal.normalize()
    return (normal.x, normal.y, normal.z)


def _finger_chain(root_joint: str) -> List[str]:
    chain = [root_joint]
    prefix = _short_name(root_joint).split(":")[-1].rsplit("_", 1)[0] + "_"
    current = root_joint
    while True:
        children = cmds.listRelatives(current, children=True, type="joint", fullPath=True) or []
        matching = [
            child for child in children
            if _short_name(child).split(":")[-1].startswith(prefix)
        ]
        if not matching:
            return chain
        current = matching[0]
        chain.append(current)


def _project_joint_chain_to_plane(chain: List[str]) -> float:
    """Project a chain onto its strongest authored plane and return prior deviation."""
    if len(chain) < 3:
        return 0.0
    positions = [
        om.MVector(*cmds.xform(joint, query=True, worldSpace=True, translation=True))
        for joint in chain
    ]
    chord = positions[-1] - positions[0]
    if chord.length() <= 1.0e-8:
        return 0.0
    normal_candidates = [chord ^ (point - positions[0]) for point in positions[1:-1]]
    normal = max(normal_candidates, key=lambda vector: vector.length(), default=om.MVector())
    if normal.length() <= 1.0e-8:
        return 0.0
    normal.normalize()
    offsets = [(point - positions[0]) * normal for point in positions]
    maximum_deviation = max(abs(offset) for offset in offsets)
    targets = [point - (normal * offset) for point, offset in zip(positions, offsets)]
    # Work from root to tip: moving a parent changes descendants, and each
    # descendant is then restored to its independently computed planar target.
    for joint, target in zip(chain[1:], targets[1:]):
        _set_joint_world_translation(joint, (target.x, target.y, target.z))
    return maximum_deviation


def _projected_chain_plane_deviation(chain: List[str]) -> float:
    """Return maximum deviation from a chain's strongest plane, without edits."""
    if len(chain) < 3:
        return 0.0
    positions = [
        om.MVector(*cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        for joint in chain
    ]
    chord = positions[-1] - positions[0]
    if chord.length() <= 1.0e-8:
        return 0.0
    normal_candidates = [
        chord ^ (point - positions[0]) for point in positions[1:-1]
    ]
    normal = max(
        normal_candidates, key=lambda vector: vector.length(), default=om.MVector()
    )
    if normal.length() <= 1.0e-8:
        return 0.0
    normal.normalize()
    return max(abs((point - positions[0]) * normal) for point in positions)


def _project_finger_chain_to_tip_plane(
    chain: List[str],
    query: Optional["MeshInteriorQuery"] = None,
) -> Dict[str, float]:
    """Keep a centered terminal fixed while flattening its 02-to-tip chain.

    A generic best-fit plane can pull a fingertip away from the actual mesh
    cap. Instead, the plane is constrained to pass through joints 02 and the
    already-centered terminal; only intermediate pivots are projected.
    """
    if len(chain) < 4:
        return {"before": 0.0, "after": 0.0, "max_intermediate_move": 0.0}
    points = [
        om.MVector(*cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        for joint in chain
    ]
    start = points[1]
    terminal = points[-1]
    chord = terminal - start
    if chord.length() <= 1.0e-8:
        return {"before": 0.0, "after": 0.0, "max_intermediate_move": 0.0}
    normal_candidates = [
        chord ^ (point - start) for point in points[2:-1]
    ]
    normal = max(
        normal_candidates,
        key=lambda vector: vector.length(),
        default=om.MVector(),
    )
    if normal.length() <= 1.0e-8:
        return {"before": 0.0, "after": 0.0, "max_intermediate_move": 0.0}
    normal.normalize()
    before = max(
        abs((point - start) * normal) for point in points[1:]
    )
    maximum_move = 0.0
    for joint, point in zip(chain[2:-1], points[2:-1]):
        target = point - (normal * ((point - start) * normal))
        target_tuple = (target.x, target.y, target.z)
        if query is not None and not query.point_inside(target_tuple):
            continue
        maximum_move = max(maximum_move, (point - target).length())
        _set_joint_world_translation_preserving_children(joint, target_tuple)
    final_points = [
        om.MVector(*cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        for joint in chain[1:]
    ]
    after = max(abs((point - start) * normal) for point in final_points)
    return {
        "before": float(before),
        "after": float(after),
        "max_intermediate_move": float(maximum_move),
    }


def _studio_fingertip_center_offsets(
    mesh: str,
    namespace: str = "",
) -> Dict[str, Tuple[float, float]]:
    """Measure terminal offsets from their local mesh-section centers."""
    query = _cached_mesh_interior_query(mesh)
    result = {}
    for name, chain in _studio_finger_chains(namespace).items():
        if len(chain) < 2:
            continue
        tip = om.MVector(*cmds.xform(
            chain[-1], query=True, worldSpace=True, translation=True
        ))
        parent = om.MVector(*cmds.xform(
            chain[-2], query=True, worldSpace=True, translation=True
        ))
        direction = tip - parent
        hand = _find_template_joint(
            "{0}_hand".format(name.split("_", 1)[0]), namespace
        )
        if direction.length() <= 1.0e-8 or not hand:
            continue
        local_limit = max(
            direction.length() * 0.75,
            query.tolerance * 20.0,
        )
        direction.normalize()
        up_axis = om.MVector(_joint_world_axes(hand)["y"])
        up_axis -= direction * (up_axis * direction)
        if up_axis.length() <= 1.0e-8:
            continue
        up_axis.normalize()
        side_axis = direction ^ up_axis
        if side_axis.length() <= 1.0e-8:
            continue
        side_axis.normalize()
        expected = om.MVector(tip)
        for _pass in range(2):
            value, _clearance, up_ok = _recenter_along_direction(
                query, (expected.x, expected.y, expected.z), up_axis,
                max_offset=local_limit,
            )
            expected = om.MVector(*value)
            value, _clearance, side_ok = _recenter_along_direction(
                query, (expected.x, expected.y, expected.z), side_axis,
                max_offset=local_limit,
            )
            expected = om.MVector(*value)
            if not (up_ok and side_ok):
                break
        if not (up_ok and side_ok):
            # No local section was found; do not report a distant body
            # intersection as the fingertip center.
            continue
        offset = tip - expected
        result[name] = (
            float(abs(offset * up_axis)),
            float(abs(offset * side_axis)),
        )
    return result


def fit_studio_fingertips_to_mesh_sections(
    mesh: str,
    namespace: str = "",
    *,
    only_chains=None,
) -> Dict[str, Vector3]:
    """Move fingertip pivots to their local mesh-section centers.

    This is the final geometry-only correction for arbitrary topology. The
    authored chain direction defines the longitudinal axis; the hand's local
    Y axis and its perpendicular define the two cross-section directions.
    """
    query = _cached_mesh_interior_query(mesh)
    result = {}
    for name, chain in _studio_finger_chains(namespace).items():
        if len(chain) < 2 or (only_chains is not None and name not in only_chains):
            continue
        tip_joint = chain[-1]
        tip = om.MVector(*cmds.xform(
            tip_joint, query=True, worldSpace=True, translation=True
        ))
        parent = om.MVector(*cmds.xform(
            chain[-2], query=True, worldSpace=True, translation=True
        ))
        direction = tip - parent
        hand = _find_template_joint(
            "{0}_hand".format(name.split("_", 1)[0]), namespace
        )
        if direction.length() <= 1.0e-8 or not hand:
            continue
        direction.normalize()
        up_axis = om.MVector(_joint_world_axes(hand)["y"])
        up_axis -= direction * (up_axis * direction)
        if up_axis.length() <= 1.0e-8:
            continue
        up_axis.normalize()
        side_axis = direction ^ up_axis
        if side_axis.length() <= 1.0e-8:
            continue
        side_axis.normalize()
        expected = om.MVector(tip)
        local_limit = max(
            (tip - parent).length() * 0.75,
            query.tolerance * 20.0,
        )
        success = True
        for _pass in range(3):
            value, _clearance, up_ok = _recenter_along_direction(
                query, (expected.x, expected.y, expected.z), up_axis,
                max_offset=local_limit,
            )
            if not up_ok:
                success = False
                break
            expected = om.MVector(*value)
            value, _clearance, side_ok = _recenter_along_direction(
                query, (expected.x, expected.y, expected.z), side_axis,
                max_offset=local_limit,
            )
            if not side_ok:
                success = False
                break
            expected = om.MVector(*value)
        if success and query.point_inside((expected.x, expected.y, expected.z)):
            target = (expected.x, expected.y, expected.z)
            _set_joint_world_translation_preserving_children(tip_joint, target)
            result[name] = target
    return result


def _enforce_no_reverse_finger_bend(
    chain: List[str],
    query: Optional["MeshInteriorQuery"] = None,
    dorsal_hint: Vector3 = (0.0, 1.0, 0.0),
) -> float:
    """Remove distal hyperextension without erasing a mesh-authored curl.

    ``chain`` is the articulated 02-terminal chain.  Heights along the dorsal
    axis are expressed as slopes along the finger, then projected onto a
    monotonically decreasing sequence with weighted isotonic regression.  A
    straight mesh therefore stays straight; a relaxed palmar curl survives;
    only a slope reversal at joints 03/04 is corrected.
    """
    if len(chain) < 4:
        return 0.0
    positions = [
        om.MVector(*cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        for joint in chain
    ]
    dorsal = om.MVector(*dorsal_hint)
    travel = positions[-1] - positions[0]
    if dorsal.length() <= 1.0e-8 or travel.length() <= 1.0e-8:
        return 0.0
    dorsal.normalize()
    plane_candidates = [
        travel ^ (point - positions[0]) for point in positions[1:-1]
    ]
    plane_normal = max(
        plane_candidates,
        key=lambda vector: vector.length(),
        default=om.MVector(),
    )
    if plane_normal.length() > 1.0e-8:
        plane_normal.normalize()
        dorsal -= plane_normal * (dorsal * plane_normal)
        if dorsal.length() <= 1.0e-8:
            return 0.0
        dorsal.normalize()
    forward = travel - (dorsal * (travel * dorsal))
    if forward.length() <= 1.0e-8:
        return 0.0
    forward.normalize()
    parameters = [(point - positions[0]) * forward for point in positions]
    if any(
        upper - lower <= 1.0e-8
        for lower, upper in zip(parameters, parameters[1:])
    ):
        return 0.0
    heights = [(point - positions[0]) * dorsal for point in positions]
    spans = [
        upper - lower for lower, upper in zip(parameters, parameters[1:])
    ]
    slopes = [
        (upper - lower) / span
        for lower, upper, span in zip(heights, heights[1:], spans)
    ]

    # Pool adjacent violators for a non-increasing slope sequence.  Weighting
    # by longitudinal span preserves the fixed 02 and terminal endpoints.
    blocks = []
    for index, (slope, weight) in enumerate(zip(slopes, spans)):
        blocks.append([index, index, float(weight), float(slope * weight)])
        while len(blocks) >= 2:
            previous = blocks[-2][3] / blocks[-2][2]
            current = blocks[-1][3] / blocks[-1][2]
            if previous >= current - 1.0e-10:
                break
            right = blocks.pop()
            left = blocks.pop()
            blocks.append([
                left[0], right[1], left[2] + right[2], left[3] + right[3]
            ])
    fitted_slopes = [0.0] * len(slopes)
    for start, end, weight, weighted_sum in blocks:
        fitted_slopes[start:end + 1] = [weighted_sum / weight] * (
            end - start + 1
        )
    fitted_heights = [heights[0]]
    for slope, span in zip(fitted_slopes, spans):
        fitted_heights.append(fitted_heights[-1] + (slope * span))

    maximum_correction = 0.0
    for joint, point, height, fitted_height in zip(
        chain[1:-1], positions[1:-1], heights[1:-1], fitted_heights[1:-1]
    ):
        correction = fitted_height - height
        maximum_correction = max(maximum_correction, abs(correction))
        if abs(correction) <= 1.0e-8:
            continue
        target = point + (dorsal * correction)
        target_tuple = (target.x, target.y, target.z)
        if query is not None and not query.point_inside(target_tuple):
            # The current joint is already valid.  Retain as much correction
            # as the actual finger volume permits rather than leaving the mesh.
            low, high = 0.0, 1.0
            for _iteration in range(12):
                blend = (low + high) * 0.5
                candidate = point + (dorsal * correction * blend)
                if query.point_inside((candidate.x, candidate.y, candidate.z)):
                    low = blend
                else:
                    high = blend
            target = point + (dorsal * correction * low)
            target_tuple = (target.x, target.y, target.z)
        _set_joint_world_translation_preserving_children(joint, target_tuple)
    return maximum_correction


def enforce_studio_finger_planarity(
    root: str,
    namespace: str = "",
    mesh: str = "",
) -> Dict[str, float]:
    """Make joints 02 through the terminal of each digit one bend plane.

    Joint 01 is the metacarpal fan/root and may approach joint 02 from outside
    that plane. The articulated finger starts at 02; projecting only that
    subchain preserves the approved palm spread while guaranteeing that
    joints 03-05 can use one local curl axis.
    """
    deviations = {}
    query = _cached_mesh_interior_query(mesh) if mesh else None
    for side in ("l", "r"):
        for digit in ("thumb", "index", "middle", "ring", "pinky"):
            name = "{0}_{1}_01".format(side, digit)
            finger_root = _find_template_joint(name, namespace)
            if not finger_root:
                continue
            chain = _finger_chain(finger_root)
            articulated_chain = chain[1:]
            deviations[name] = _project_joint_chain_to_plane(articulated_chain)
            deviations[name + "_reverse_bend_correction"] = (
                _enforce_no_reverse_finger_bend(
                    articulated_chain,
                    query=query,
                )
            )
            if digit != "thumb" or len(chain) < 4:
                continue

            ratio = _limit_thumb_plane_offset(chain, query)
            if ratio is not None:
                deviations[name + "_01_plane_offset_ratio"] = ratio
    return deviations


def _limit_thumb_plane_offset(chain, query):
    # Thumb 02-04 is the strict one-axis curl chain. Thumb 01 is the
    # opposable base and may sit slightly outside that plane, but a
    # large inherited atlas offset makes the whole thumb look broken.
    # Clamp only the excess, preserve the distal chain in world space,
    # and reject a proposal that leaves the target mesh volume.
    positions = [
        om.MVector(*cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        for joint in chain[:4]
    ]
    plane_normal = (
        positions[2] - positions[1]
    ) ^ (
        positions[3] - positions[1]
    )
    first_length = (positions[1] - positions[0]).length()
    if plane_normal.length() <= 1.0e-8 or first_length <= 1.0e-8:
        return None
    plane_normal.normalize()
    signed_offset = (positions[0] - positions[1]) * plane_normal
    maximum_offset = first_length * 0.15
    if abs(signed_offset) > maximum_offset:
        retained_offset = math.copysign(maximum_offset, signed_offset)
        target = positions[0] - (
            plane_normal * (signed_offset - retained_offset)
        )
        target_tuple = (target.x, target.y, target.z)
        if query is None or query.point_inside(target_tuple):
            _set_joint_world_translation_preserving_children(
                chain[0], target_tuple
            )
            signed_offset = retained_offset
    return abs(float(signed_offset)) / first_length


def _align_mild_studio_digit_bend(
    chain: List[str],
    query: Optional["MeshInteriorQuery"] = None,
    obvious_bend_ratio: float = 0.08,
) -> Dict[str, object]:
    """Put 03/04 on the 02-to-tip line unless the mesh shows a clear bend."""
    articulated = chain[1:]
    if len(articulated) < 3:
        return {"aligned": False, "reason": "short_chain"}
    positions = [
        om.MVector(*cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        for joint in articulated
    ]
    chord = positions[-1] - positions[0]
    chord_length = chord.length()
    if chord_length <= 1.0e-8:
        return {"aligned": False, "reason": "zero_length"}
    direction = chord.normal()
    deviations = []
    for point in positions[1:-1]:
        projected = positions[0] + (
            direction * ((point - positions[0]) * direction)
        )
        deviations.append((point - projected).length())
    maximum_ratio = max(deviations, default=0.0) / chord_length
    if maximum_ratio > float(obvious_bend_ratio):
        return {
            "aligned": False,
            "reason": "obvious_mesh_bend",
            "maximum_deviation_ratio": float(maximum_ratio),
        }

    cumulative = [0.0]
    for start, end in zip(positions, positions[1:]):
        cumulative.append(cumulative[-1] + (end - start).length())
    total = max(cumulative[-1], 1.0e-8)
    targets = [
        positions[0] + (chord * (distance / total))
        for distance in cumulative
    ]
    for joint, target in zip(articulated[1:-1], targets[1:-1]):
        target_tuple = (target.x, target.y, target.z)
        if query is not None and not query.point_inside(target_tuple):
            return {
                "aligned": False,
                "reason": "line_exits_mesh",
                "maximum_deviation_ratio": float(maximum_ratio),
            }
        _set_joint_world_translation_preserving_children(joint, target_tuple)
    return {
        "aligned": True,
        "reason": "minor_bend_projected_to_02_tip_line",
        "maximum_deviation_ratio": float(maximum_ratio),
    }


def _studio_finger_chains(namespace: str = "") -> Dict[str, List[str]]:
    """Return the authored high-resolution digit chains by stable template name."""
    result = {}
    for role, slots in setup_hik.digit_slots():
        chain = [_find_template_joint(f"{role}_{i:02d}", namespace)
                 for i in range(1, len(slots) + 1)]
        # Metacarpals are optional HIK assignments. Keep the complete
        # phalange chain, but never bridge an absent middle segment.
        if slots[0].startswith(("LeftInHand", "RightInHand")) and not chain[0]:
            chain = chain[1:]
        if None in chain:
            chain = chain[:chain.index(None)]
        if len(chain) >= 2:
            result[role] = chain
    return result
