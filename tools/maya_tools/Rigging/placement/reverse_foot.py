"""Place heel, toe and bank pivots against the ground and footwear."""

from __future__ import annotations
from typing import Dict, Iterable, Optional, Sequence
import maya.cmds as cmds
import maya.api.OpenMaya as om
from maya_tools.Rigging.create_rig_core import normalize_rfl_joint_suffixes

from .joint_axes import (
    _orient_joint_x_to_child,
)
from .joint_mapping import (
    _short_name,
    _find_template_joint,
    is_studio_template_skeleton,
    _multiply_joint_local_translations,
)
from .mesh_sections import (
    _as_mesh_transform,
    MeshInteriorQuery,
    _cached_mesh_interior_query,
    clear_mesh_query_cache,
)
from .skeleton_creation import (
    _set_string_attr,
    _set_float_attr,
)
from .skeleton_layout import (
    Vector3,
    TEMPLATE_SCALE_ATTR,
    RFL_SCALE_ATTR,
    RFL_SNAP_STAGE_ATTR,
    PLACEMENT_MESH_ATTR,
    PLACEMENT_MESH_MESSAGE_ATTR,
)


def _orient_reverse_foot_ik_chain(side: str, namespace: str) -> Dict[str, Vector3]:
    """Make the distal RFL IK offsets signed local-X only and coplanar."""
    toe_tip = _find_template_joint("{0}_toeTip_RFL".format(side), namespace)
    toe = _find_template_joint("{0}_toe_RFL".format(side), namespace)
    if not toe:
        # Older studio templates use ``ball`` for the same reverse-foot role.
        # The rig builder deliberately supports both names, so the post-pose
        # snap must do the same or those pivots are positioned but never aimed.
        toe = _find_template_joint("{0}_ball_RFL".format(side), namespace)
    ankle = _find_template_joint("{0}_ankle_RFL".format(side), namespace)
    chain = (toe_tip, toe, ankle)
    if not all(chain):
        return {}
    aim_sign = 1.0 if side == "l" else -1.0
    offsets = {}
    for parent, child in zip(chain[:-1], chain[1:]):
        parent_position = om.MVector(*cmds.xform(
            parent, query=True, worldSpace=True, translation=True
        ))
        child_position = om.MVector(*cmds.xform(
            child, query=True, worldSpace=True, translation=True
        ))
        length = (child_position - parent_position).length()
        _orient_joint_x_to_child(
            parent,
            child,
            world_up=(0.0, aim_sign, 0.0),
            aim_sign=aim_sign,
        )
        cmds.setAttr(child + ".translate", length * aim_sign, 0.0, 0.0)
        offsets[_short_name(child)] = tuple(
            float(cmds.getAttr("{0}.translate{1}".format(child, axis)))
            for axis in "XYZ"
        )
    return offsets


def _fit_reverse_foot_chain(
    side: str,
    namespace: str,
    points: Dict[str, Vector3],
    desired_scale: float,
    ground_pivots: Optional[Dict[str, Vector3]] = None,
) -> bool:
    """Snap one reverse-foot helper chain after the deformation T-pose is final."""
    heel = _find_template_joint("{0}_heel_RFL".format(side), namespace)
    ankle_rfl = _find_template_joint("{0}_ankle_RFL".format(side), namespace)
    if not heel or not ankle_rfl:
        return False
    required = ("ankle", "toe", "toeTip")
    if not all(points.get("{0}_{1}".format(side, name)) for name in required):
        return False
    current_scale = 1.0
    if cmds.attributeQuery(RFL_SCALE_ATTR, node=heel, exists=True):
        current_scale = float(
            cmds.getAttr("{0}.{1}".format(heel, RFL_SCALE_ATTR)) or 1.0
        )
    chain = [heel] + (
        cmds.listRelatives(heel, ad=True, type="joint", fullPath=True) or []
    )
    _multiply_joint_local_translations(
        chain[1:], float(desired_scale) / max(current_scale, 1.0e-6)
    )
    _set_float_attr(heel, RFL_SCALE_ATTR, float(desired_scale))
    target_ankle = points["{0}_ankle".format(side)]
    current_ankle = cmds.xform(
        ankle_rfl, query=True, worldSpace=True, translation=True
    )
    heel_position = cmds.xform(
        heel, query=True, worldSpace=True, translation=True
    )
    delta = [target_ankle[index] - current_ankle[index] for index in range(3)]
    cmds.xform(
        heel,
        worldSpace=True,
        translation=[heel_position[index] + delta[index] for index in range(3)],
    )
    ground_y = float(points["{0}_toeTip".format(side)][1])
    for ground_suffix in ("heel_RFL", "outerBank_RFL", "innerBank_RFL"):
        ground_joint = _find_template_joint(
            "{0}_{1}".format(side, ground_suffix), namespace
        )
        if not ground_joint:
            continue
        ground_position = cmds.xform(
            ground_joint, query=True, worldSpace=True, translation=True
        )
        pivot_name = ground_suffix.rsplit("_RFL", 1)[0]
        fitted_position = (ground_pivots or {}).get(pivot_name)
        if fitted_position:
            ground_position = list(fitted_position)
        else:
            ground_position[1] = ground_y
        cmds.xform(
            ground_joint, worldSpace=True, translation=ground_position
        )
    for suffixes, point_name in (
        (("toeTip_RFL",), "toeTip"),
        (("toe_RFL", "ball_RFL"), "toe"),
        (("ankle_RFL",), "ankle"),
    ):
        joint = None
        for suffix in suffixes:
            joint = _find_template_joint(
                "{0}_{1}".format(side, suffix), namespace
            )
            if joint:
                break
        target = points["{0}_{1}".format(side, point_name)]
        if joint:
            cmds.xform(joint, worldSpace=True, translation=target)
    _orient_reverse_foot_ik_chain(side, namespace)
    return True


def _reverse_foot_source_mesh(
    root: str,
    points: Dict[str, Vector3],
    preferred_mesh: Optional[str] = None,
) -> str:
    """Resolve an optional footwear mesh or Joint Placer's body-mesh fallback."""
    if preferred_mesh:
        return _as_mesh_transform(preferred_mesh)
    if cmds.attributeQuery(PLACEMENT_MESH_MESSAGE_ATTR, node=root, exists=True):
        connected = cmds.listConnections(
            "{0}.{1}".format(root, PLACEMENT_MESH_MESSAGE_ATTR),
            source=True,
            destination=False,
            shapes=False,
        ) or []
        if connected:
            return _as_mesh_transform(connected[0])
    if cmds.attributeQuery(PLACEMENT_MESH_ATTR, node=root, exists=True):
        stored_mesh = cmds.getAttr("{0}.{1}".format(root, PLACEMENT_MESH_ATTR)) or ""
        if stored_mesh and cmds.objExists(stored_mesh):
            try:
                return _as_mesh_transform(stored_mesh)
            except RuntimeError:
                pass

    # Skeletons made before the source-mesh attribute was introduced still need
    # a useful T-pose. Prefer the densest mesh whose current bounds contain the
    # deformation foot points; this normally selects the placed body over props.
    foot_points = list(points.values())
    candidates = []
    for shape in cmds.ls(type="mesh", long=True, noIntermediate=True) or []:
        parents = cmds.listRelatives(shape, parent=True, fullPath=True) or []
        if not parents:
            continue
        mesh = parents[0]
        try:
            bbox = cmds.exactWorldBoundingBox(mesh)
            diagonal = om.MVector(
                bbox[3] - bbox[0], bbox[4] - bbox[1], bbox[5] - bbox[2]
            ).length()
            margin = max(diagonal * 0.01, 1.0e-4)
            if not all(
                bbox[0] - margin <= point[0] <= bbox[3] + margin
                and bbox[1] - margin <= point[1] <= bbox[4] + margin
                and bbox[2] - margin <= point[2] <= bbox[5] + margin
                for point in foot_points
            ):
                continue
            vertex_count = int(cmds.polyEvaluate(mesh, vertex=True) or 0)
            candidates.append((vertex_count, diagonal, mesh))
        except (RuntimeError, TypeError, ValueError):
            continue
    return max(candidates, default=(0, 0.0, ""))[2]


def _mesh_candidate_for_foot(
    meshes: Sequence[str],
    points: Dict[str, Vector3],
    side: str,
    fallback: str,
) -> str:
    """Choose selected footwear nearest this side's ankle-to-toe footprint."""
    if not meshes:
        return fallback
    foot_points = [
        points.get("{0}_{1}".format(side, label))
        for label in ("ankle", "toe", "toeTip")
    ]
    foot_points = [point for point in foot_points if point]
    if not foot_points:
        return fallback

    candidates = []
    for mesh in meshes:
        try:
            bounds = cmds.exactWorldBoundingBox(mesh)
            distances = []
            for point in foot_points:
                delta = [
                    max(bounds[axis] - point[axis], 0.0, point[axis] - bounds[axis + 3])
                    for axis in range(3)
                ]
                distances.append(om.MVector(*delta).length())
            candidates.append((sum(distances) / len(distances), mesh))
        except (RuntimeError, TypeError, ValueError):
            continue
    if not candidates:
        return fallback
    distance, mesh = min(candidates)
    ankle = points.get("{0}_ankle".format(side))
    toe_tip = points.get("{0}_toeTip".format(side))
    foot_length = (
        (om.MVector(*toe_tip) - om.MVector(*ankle)).length()
        if ankle and toe_tip else 0.0
    )
    if distance > max(foot_length * 0.75, 1.0):
        return fallback
    return mesh


def _solve_reverse_foot_ground_pivots(
    query: "MeshInteriorQuery",
    side: str,
    ankle: Vector3,
    toe: Vector3,
    toe_tip: Vector3,
    ground_y: Optional[float] = 0.0,
) -> Dict[str, Vector3]:
    """Fit heel and bank pivots to the actual local sole footprint.

    The solve uses a horizontal foot basis rather than template offsets or
    channel values. It therefore remains stable after T-pose rotations and on
    characters with different foot sizes. Use the sampled sole height when
    the caller supplies footwear and leaves ground_y unset (None).
    """
    ankle_vector = om.MVector(*ankle)
    toe_vector = om.MVector(*toe)
    tip_vector = om.MVector(*toe_tip)
    forward = tip_vector - ankle_vector
    forward.y = 0.0
    if forward.length() <= 1.0e-8:
        forward = toe_vector - ankle_vector
        forward.y = 0.0
    if forward.length() <= 1.0e-8:
        return {}
    forward.normalize()

    lateral = om.MVector(0.0, 1.0, 0.0) ^ forward
    # In the studio frame +Y cross foot-forward points to anatomical left.
    # A shoe's center can be on either side of its own ankle.
    if side == "r":
        lateral *= -1.0
    lateral.normalize()

    foot_length = max(
        abs((tip_vector - ankle_vector) * forward),
        abs((toe_vector - ankle_vector) * forward),
        query.diagonal * 0.025,
    )
    points = query.mesh_fn.getPoints(om.MSpace.kWorld)
    samples = []
    for point in points:
        delta = om.MVector(point) - ankle_vector
        longitudinal = delta * forward
        sideways = delta * lateral
        if (
            -foot_length * 0.65 <= longitudinal <= foot_length * 1.18
            and abs(sideways) <= foot_length * 0.55
            and point.y <= ankle[1] + foot_length * 0.20
        ):
            samples.append((float(point.y), longitudinal, sideways))
    if len(samples) < 8:
        return {}

    sole_y = min(sample[0] for sample in samples)
    if ground_y is None:
        ground_y = sole_y
    contact_height = max(foot_length * 0.025, query.diagonal * 0.001)
    contacts = [sample for sample in samples if sample[0] <= sole_y + contact_height]
    if len(contacts) < 4:
        contacts = sorted(samples, key=lambda sample: sample[0])[:max(4, len(samples) // 20)]

    rear = min(sample[1] for sample in contacts)
    heel_band = [
        sample for sample in contacts
        if sample[1] <= rear + foot_length * 0.055
    ] or contacts
    heel_forward = sum(sample[1] for sample in heel_band) / len(heel_band)
    # Reverse-foot roll needs a little clearance behind the visible heel rather
    # than sitting directly under its curved underside.
    heel_forward -= max(foot_length * 0.025, query.diagonal * 0.0005)
    heel_side = sum(sample[2] for sample in heel_band) / len(heel_band)

    toe_forward = (toe_vector - ankle_vector) * forward
    # Bank at the ball of the foot, where the low-foot silhouette is widest,
    # rather than blindly using the toe-joint depth.  The latter sits too far
    # forward on broad stylized feet and puts both pivots inside the sidewalls.
    low_foot_samples = [
        sample for sample in samples
        if sample[0] <= sole_y + foot_length * 0.16
    ]
    search_start = foot_length * 0.35
    search_end = min(toe_forward, foot_length * 0.78)
    width_candidates = []
    if search_end > search_start:
        for index in range(21):
            amount = index / 20.0
            candidate_forward = search_start + (
                (search_end - search_start) * amount
            )
            candidate_band = [
                sample for sample in low_foot_samples
                if abs(sample[1] - candidate_forward) <= foot_length * 0.045
            ]
            if len(candidate_band) < 4:
                continue
            candidate_width = (
                max(sample[2] for sample in candidate_band)
                - min(sample[2] for sample in candidate_band)
            )
            width_candidates.append((candidate_width, candidate_forward))
    bank_forward = toe_forward
    if width_candidates:
        widest = max(item[0] for item in width_candidates)
        widest_plateau = [
            item[1] for item in width_candidates
            if item[0] >= widest * 0.99
        ]
        bank_forward = sum(widest_plateau) / len(widest_plateau)
    bank_band = [
        sample for sample in low_foot_samples
        if abs(sample[1] - bank_forward) <= foot_length * 0.045
    ]
    if len(bank_band) < 4:
        bank_band = [
            sample for sample in samples
            if abs(sample[1] - toe_forward) <= foot_length * 0.16
            and sample[0] <= sole_y + foot_length * 0.22
        ]
    if len(bank_band) < 2:
        return {}

    inner_edge = min(sample[2] for sample in bank_band)
    outer_edge = max(sample[2] for sample in bank_band)
    bank_width = max(outer_edge - inner_edge, query.tolerance * 20.0)
    # The two banks serve different practical roles. The inner pivot can sit
    # slightly under the sole, avoiding an over-wide hierarchy near the arch.
    # The outer roll fulcrum must clear the lateral silhouette or the foot will
    # visibly collapse into itself when banking outward.
    edge_inset = max(bank_width * 0.10, query.diagonal * 0.0002)
    edge_clearance = max(bank_width * 0.0125, query.diagonal * 0.0002)
    inner_side = inner_edge + edge_inset
    outer_side = outer_edge + edge_clearance

    def _world_position(longitudinal: float, sideways: float) -> Vector3:
        position = ankle_vector + (forward * longitudinal) + (lateral * sideways)
        return (float(position.x), float(ground_y), float(position.z))

    return {
        "heel": _world_position(heel_forward, heel_side),
        "innerBank": _world_position(bank_forward, inner_side),
        "outerBank": _world_position(bank_forward, outer_side),
    }


def _mirror_reverse_foot_ground_pivots_if_symmetric(
    ground_pivots: Dict[str, Dict[str, Vector3]],
    center_x: float,
) -> bool:
    """Mirror the left footprint unless the measured right mesh differs materially."""
    left = ground_pivots.get("l") or {}
    right = ground_pivots.get("r") or {}
    labels = ("heel", "innerBank", "outerBank")
    if not all(label in left and label in right for label in labels):
        return False
    mirrored = {
        label: (
            (2.0 * float(center_x)) - left[label][0],
            left[label][1],
            left[label][2],
        )
        for label in labels
    }
    deviations = [
        (om.MVector(*right[label]) - om.MVector(*mirrored[label])).length()
        for label in labels
    ]
    # Judge symmetry against the local bank span, not total foot length. A
    # modest-looking whole-foot error can be a clearly visible lateral offset
    # at the contact pivots. Preserve independent mesh fits once that local
    # footprint differs materially.
    reference_width = max(
        (
            om.MVector(*left["innerBank"])
            - om.MVector(*left["outerBank"])
        ).length(),
        1.0e-6,
    )
    if max(deviations) > reference_width * 0.05:
        return False
    ground_pivots["r"] = mirrored
    return True


def snap_reverse_foot_helpers_to_deformation_skeleton(
    namespace: str = "",
    sides: Optional[Iterable[str]] = None,
    shoe_meshes: Optional[Iterable[str]] = None,
) -> Dict[str, object]:
    """Snap RFL helpers to the finalized deformation-leg T-pose.

    Initial anatomical placement and skin import deliberately leave the detached
    reverse-foot helpers untouched. The T-pose pass first straightens the legs in
    front view and grounds the toe tips, then calls this function.
    """
    normalize_rfl_joint_suffixes(namespace=namespace)
    root = _find_template_joint("origin", namespace)
    if not root:
        return {"namespace": namespace, "snapped_sides": [], "missing": ["origin"]}
    studio_template = is_studio_template_skeleton(root, namespace=namespace)
    desired_scale = 1.0
    if cmds.attributeQuery(TEMPLATE_SCALE_ATTR, node=root, exists=True):
        desired_scale = float(
            cmds.getAttr("{0}.{1}".format(root, TEMPLATE_SCALE_ATTR)) or 1.0
        )
    requested_sides = tuple(dict.fromkeys(
        str(side).lower() for side in (sides or ("l", "r"))
        if str(side).lower() in ("l", "r")
    ))
    if not requested_sides:
        return {"namespace": namespace, "snapped_sides": [], "missing": []}
    # Mapped/non-studio skeletons can use the same complete RFL hierarchy. The
    # old studio-only guard caused helpers on rigs such as Coolaid to remain at
    # their template positions even after the deformation foot was corrected.
    available_sides = tuple(
        side for side in requested_sides
        if _find_template_joint("{0}_heel_RFL".format(side), namespace)
        and _find_template_joint("{0}_toeTip_RFL".format(side), namespace)
        and (
            _find_template_joint("{0}_toe_RFL".format(side), namespace)
            or _find_template_joint("{0}_ball_RFL".format(side), namespace)
        )
        and _find_template_joint("{0}_ankle_RFL".format(side), namespace)
    )
    if not available_sides:
        return {
            "namespace": namespace,
            "snapped_sides": [],
            "missing": ["complete_reverse_foot_hierarchy"],
            "skeleton_type": "studio" if studio_template else "mapped",
        }
    requested_sides = available_sides
    points = {}
    missing = []
    for side in requested_sides:
        for name in ("ankle", "toe", "toeTip"):
            joint = _find_template_joint("{0}_{1}".format(side, name), namespace)
            if not joint:
                missing.append("{0}_{1}".format(side, name))
                continue
            points["{0}_{1}".format(side, name)] = tuple(
                cmds.xform(joint, query=True, worldSpace=True, translation=True)
            )
    preferred_meshes = []
    if isinstance(shoe_meshes, str):
        shoe_meshes = (shoe_meshes,)
    for mesh in shoe_meshes or ():
        try:
            resolved = _as_mesh_transform(mesh)
        except RuntimeError:
            continue
        if resolved not in preferred_meshes:
            preferred_meshes.append(resolved)
    fallback_mesh = _reverse_foot_source_mesh(root, points)
    source_mesh_by_side = {
        side: _mesh_candidate_for_foot(
            preferred_meshes, points, side, fallback_mesh
        )
        for side in requested_sides
    }
    clear_mesh_query_cache()
    ground_pivots = {}
    for side in requested_sides:
        source_mesh = source_mesh_by_side.get(side)
        query = _cached_mesh_interior_query(source_mesh) if source_mesh else None
        if query and all(
            points.get("{0}_{1}".format(side, name))
            for name in ("ankle", "toe", "toeTip")
        ):
            ground_pivots[side] = _solve_reverse_foot_ground_pivots(
                query,
                side,
                points["{0}_ankle".format(side)],
                points["{0}_toe".format(side)],
                points["{0}_toeTip".format(side)],
                ground_y=(
                    None if source_mesh in preferred_meshes
                    else float(points["{0}_toeTip".format(side)][1])
                ),
            )
    mirrored_ground_pivots = bool(
        query
        and set(requested_sides) == {"l", "r"}
        and _mirror_reverse_foot_ground_pivots_if_symmetric(
            ground_pivots,
            cmds.xform(root, query=True, worldSpace=True, translation=True)[0],
        )
    )
    snapped = [
        side for side in requested_sides
        if _fit_reverse_foot_chain(
            side,
            namespace,
            points,
            desired_scale,
            ground_pivots=ground_pivots.get(side),
        )
    ]
    if snapped:
        _set_string_attr(root, RFL_SNAP_STAGE_ATTR, "post_t_pose")
    return {
        "namespace": namespace,
        "skeleton_type": "studio" if studio_template else "mapped",
        "snapped_sides": snapped,
        "missing": missing,
        "desired_scale": desired_scale,
        "source_mesh": fallback_mesh,
        "source_mesh_by_side": source_mesh_by_side,
        "shoe_meshes": preferred_meshes,
        "ground_pivots": ground_pivots,
        "mirrored_ground_pivots": mirrored_ground_pivots,
    }


def snap_all_reverse_foot_helpers_after_t_pose(
    shoe_meshes: Optional[Iterable[str]] = None,
) -> Dict[str, object]:
    """Run post-T-pose RFL fitting, optionally using selected footwear meshes."""
    reports = []
    seen_namespaces = set()
    for joint in cmds.ls(type="joint", long=True) or []:
        short_name = _short_name(joint)
        if short_name.split(":")[-1] != "origin":
            continue
        namespace = short_name.rsplit(":", 1)[0] if ":" in short_name else ""
        if namespace in seen_namespaces:
            continue
        seen_namespaces.add(namespace)
        report = snap_reverse_foot_helpers_to_deformation_skeleton(
            namespace, shoe_meshes=shoe_meshes
        )
        if report.get("snapped_sides"):
            reports.append(report)
    return {
        "stage": "post_t_pose",
        "skeleton_count": len(reports),
        "reports": reports,
    }
