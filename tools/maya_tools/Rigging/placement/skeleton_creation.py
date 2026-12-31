"""Build and tag skeletons and artist guides, and recognize approved fits."""

from __future__ import annotations
import json
import hashlib
import math
import struct
from typing import Dict, Iterable, List, Optional, Tuple
import maya.cmds as cmds
import maya.api.OpenMaya as om
from maya_tools.Rigging.mocap import setup_hik

from .joint_axes import (
    _set_joint_world_matrix,
    _capture_studio_joint_positions,
    _set_joint_local_rotation_preserving_children,
)
from .joint_mapping import (
    _short_name,
    is_studio_template_skeleton,
)
from .mesh_sections import (
    _as_mesh_transform,
    get_mesh_bounds,
    _cached_mesh_interior_query,
)
from .skeleton_layout import (
    Vector3,
    GENERATED_ATTR,
    POSE_ATTR,
    POSE_ANGLE_ATTR,
    PLACEMENT_MESH_ATTR,
    PLACEMENT_MESH_MESSAGE_ATTR,
    PLACEMENT_MESH_SIGNATURE_ATTR,
    PARENT_MAP,
    BUILD_ORDER,
)


def _is_generated_joint(joint: str) -> bool:
    if not joint or not cmds.objExists(joint):
        return False
    if not cmds.attributeQuery(GENERATED_ATTR, node=joint, exists=True):
        return False
    try:
        return bool(cmds.getAttr("{0}.{1}".format(joint, GENERATED_ATTR)))
    except Exception:
        return False


def _tag_generated_joint(joint: str) -> None:
    if not joint or not cmds.objExists(joint):
        return
    if not cmds.attributeQuery(GENERATED_ATTR, node=joint, exists=True):
        cmds.addAttr(joint, longName=GENERATED_ATTR, attributeType="bool")
    cmds.setAttr("{0}.{1}".format(joint, GENERATED_ATTR), True)


def _set_string_attr(node: str, attr: str, value: str) -> None:
    if not node or not cmds.objExists(node):
        return
    if not cmds.attributeQuery(attr, node=node, exists=True):
        cmds.addAttr(node, longName=attr, dataType="string")
    cmds.setAttr("{0}.{1}".format(node, attr), value, type="string")


def _set_float_attr(node: str, attr: str, value: float) -> None:
    if not node or not cmds.objExists(node):
        return
    if not cmds.attributeQuery(attr, node=node, exists=True):
        cmds.addAttr(node, longName=attr, attributeType="double")
    cmds.setAttr("{0}.{1}".format(node, attr), float(value))


def _connect_placement_mesh(root: str, mesh: str) -> None:
    """Keep a rename-safe mesh link, readable path, and geometry signature."""
    if not root or not mesh or not cmds.objExists(root) or not cmds.objExists(mesh):
        return
    mesh = _as_mesh_transform(mesh)
    _set_string_attr(
        root,
        PLACEMENT_MESH_ATTR,
        (cmds.ls(mesh, long=True) or [mesh])[0],
    )
    if not cmds.attributeQuery(PLACEMENT_MESH_MESSAGE_ATTR, node=root, exists=True):
        cmds.addAttr(root, longName=PLACEMENT_MESH_MESSAGE_ATTR, attributeType="message")
    destination = "{0}.{1}".format(root, PLACEMENT_MESH_MESSAGE_ATTR)
    if not cmds.isConnected(mesh + ".message", destination):
        cmds.connectAttr(mesh + ".message", destination, force=True)
    _set_string_attr(
        root,
        PLACEMENT_MESH_SIGNATURE_ATTR,
        _placement_mesh_signature(mesh),
    )


def _placement_mesh_signature(mesh: str) -> str:
    """Hash a mesh's world-space topology and points for safe approved reruns."""
    mesh = _as_mesh_transform(mesh)
    from .reference_meshes import _mesh_topology_for_current_fit

    shapes = cmds.listRelatives(mesh, shapes=True, type="mesh", noIntermediate=True,
                                fullPath=True) or []
    if not shapes:
        raise RuntimeError("Cannot signature a mesh without a renderable shape: " + mesh)
    digests = []
    for shape in shapes:
        selection = om.MSelectionList()
        selection.add(shape)
        points = om.MFnMesh(selection.getDagPath(0)).getPoints(om.MSpace.kWorld)
        connectivity = _mesh_topology_for_current_fit(mesh if len(shapes) == 1 else shape)
        digest = hashlib.sha256(bytes.fromhex(connectivity["connectivity_sha256"]))
        for point in points:
            digest.update(struct.pack("!3d", point.x, point.y, point.z))
        digests.append(digest.digest())
    return "v2:" + hashlib.sha256(b"".join(sorted(digests))).hexdigest()


def _approved_placement_matches_mesh(root: str, mesh: str) -> bool:
    """Return whether the existing approved pose belongs to this mesh."""
    if not root or not cmds.objExists(root) or not mesh or not cmds.objExists(mesh):
        return False
    mesh = _as_mesh_transform(mesh)
    if cmds.attributeQuery(PLACEMENT_MESH_SIGNATURE_ATTR, node=root, exists=True):
        stored_signature = cmds.getAttr(
            "{0}.{1}".format(root, PLACEMENT_MESH_SIGNATURE_ATTR)
        ) or ""
        if stored_signature.startswith("v2:"):
            return stored_signature == _placement_mesh_signature(mesh)
        if stored_signature:
            # Legacy signatures did not record connectivity. Never grant
            # approval to a different mesh solely from equal positions.
            shapes = cmds.listRelatives(mesh, shapes=True, type="mesh", noIntermediate=True,
                                        fullPath=True) or []
            if len(shapes) != 1:
                raise RuntimeError("Review the legacy multi-shape placement before refitting.")
            selection = om.MSelectionList()
            selection.add(shapes[0])
            mesh_fn = om.MFnMesh(selection.getDagPath(0))
            digest = hashlib.sha256(struct.pack("!II", mesh_fn.numVertices, mesh_fn.numPolygons))
            for point in mesh_fn.getPoints(om.MSpace.kWorld):
                digest.update(struct.pack("!3d", point.x, point.y, point.z))
            if stored_signature != digest.hexdigest():
                return False
            cmds.warning("Legacy placement has no connectivity hash. Checking its original mesh link.")

    # Legacy skeletons predate signatures. Preserve their approved positions
    # only when their recorded source path (or live message connection) is the
    # same mesh; a different selected mesh must be solved from its own shape.
    current_path = (cmds.ls(mesh, long=True) or [mesh])[0]
    connected = []
    if cmds.attributeQuery(PLACEMENT_MESH_MESSAGE_ATTR, node=root, exists=True):
        connected = cmds.listConnections(
            "{0}.{1}".format(root, PLACEMENT_MESH_MESSAGE_ATTR),
            source=True,
            destination=False,
            shapes=False,
        ) or []
    if connected:
        try:
            connected_path = (cmds.ls(_as_mesh_transform(connected[0]), long=True) or [])[0]
            if connected_path:
                return connected_path == current_path
        except RuntimeError:
            pass
    stored_path = ""
    if cmds.attributeQuery(PLACEMENT_MESH_ATTR, node=root, exists=True):
        stored_path = cmds.getAttr(
            "{0}.{1}".format(root, PLACEMENT_MESH_ATTR)
        ) or ""
    if stored_path and cmds.objExists(stored_path):
        try:
            stored_path = (cmds.ls(_as_mesh_transform(stored_path), long=True) or [stored_path])[0]
        except RuntimeError:
            pass
    return stored_path == current_path


def _legacy_studio_pose_matches_mesh(
    root: str,
    mesh: str,
    anchor_names: Optional[Iterable[str]] = None,
    allow_mapped_hierarchy: bool = False,
) -> bool:
    """Recognize an untagged, already-fitted studio pose on its body mesh.

    Older joint-placer scenes have no geometry signature. Preserve their
    scene-authored placement on first use only when the mapped/core anchors
    already occupy the selected mesh bounds and span nearly its full height.
    The fit then stamps a content signature so future runs can distinguish a
    different target mesh without repeating this heuristic.
    """
    is_supported_root = is_studio_template_skeleton(root)
    if allow_mapped_hierarchy and root and cmds.objExists(root):
        is_supported_root = is_supported_root or cmds.nodeType(root) == "joint"
    if (
        not root or not mesh or not cmds.objExists(root)
        or not cmds.objExists(mesh)
        or not is_supported_root
        or cmds.attributeQuery(PLACEMENT_MESH_SIGNATURE_ATTR, node=root, exists=True)
    ):
        return False
    bounds = get_mesh_bounds(mesh)
    height = max(float(bounds["height"]), 1.0e-8)
    tolerance = height * 0.01
    current = _capture_studio_joint_positions(root)
    names = list(anchor_names or current.keys())
    positions = [
        current[name] for name in names
        if name in current and name != "origin"
    ]
    if len(positions) < 16:
        return False
    inside = 0
    ys = []
    for position in positions:
        point = om.MVector(*position)
        ys.append(float(point.y))
        if (
            bounds["min"].x - tolerance <= point.x <= bounds["max"].x + tolerance
            and bounds["min"].y - tolerance <= point.y <= bounds["max"].y + tolerance
            and bounds["min"].z - tolerance <= point.z <= bounds["max"].z + tolerance
        ):
            inside += 1
    pose_height = max(ys) - min(ys) if ys else 0.0
    bounds_match = (
        inside / float(len(positions)) >= 0.95
        # Mapped HIK rigs often omit the auxiliary head-tip/root anchors used
        # by the full studio skeleton, so their verified body anchors can span
        # slightly less than 80% of the mesh while still covering pelvis-to-ankle.
        and 0.75 <= pose_height / height <= 1.15
    )
    if not bounds_match:
        return False

    # An AABB match alone is not enough to identify an approved legacy pose.
    # A template can have the right overall height while its arms sit in the
    # empty head-level portion of that box (and its fingers extend beyond the
    # hands).  That false positive makes the rerun path restore the bad world
    # matrices after the production solver has found the correct T-pose arm
    # band.  Require the deformation arm anchors to occupy, or lie very close
    # to, the selected body volume before treating an untagged skeleton as an
    # artist-approved placement.  Mapped hierarchies without studio joint
    # names retain the older bounds/span fallback.
    query = _cached_mesh_interior_query(mesh)
    surface_tolerance = max(height * 0.01, query.tolerance * 20.0)

    def _inside_or_near_surface(position: Vector3) -> bool:
        if query.point_inside(position):
            return True
        try:
            closest_result = query.mesh_fn.getClosestPoint(
                om.MPoint(*position), om.MSpace.kWorld
            )
            closest = closest_result[0]
        except RuntimeError:
            return False
        return (
            om.MVector(
                float(closest.x) - float(position[0]),
                float(closest.y) - float(position[1]),
                float(closest.z) - float(position[2]),
            ).length()
            <= surface_tolerance
        )

    checked_arm_chains = 0
    for side in ("l", "r"):
        arm_positions = [
            current[name]
            for name in (
                "{0}_upperarm".format(side),
                "{0}_lowerarm".format(side),
                "{0}_hand".format(side),
            )
            if name in current
        ]
        if len(arm_positions) < 2:
            continue
        checked_arm_chains += 1
        required = max(2, int(math.ceil(len(arm_positions) * 0.75)))
        if sum(_inside_or_near_surface(point) for point in arm_positions) < required:
            return False
    return checked_arm_chains == 0 or checked_arm_chains == 2


def tag_pose_metadata(root_joint: str, pose_type: str, pose_angle_degrees: float) -> None:
    _set_string_attr(root_joint, POSE_ATTR, pose_type)
    _set_float_attr(root_joint, POSE_ANGLE_ATTR, pose_angle_degrees)


def delete_existing_generated_skeleton(root_name: str = "origin") -> None:
    if not cmds.objExists(root_name):
        return
    if not _is_generated_joint(root_name):
        cmds.error(
            "Refusing to delete existing joint '{0}' because it was not created by joint_placer.".format(root_name)
        )
    cmds.delete(root_name)


def create_joint(name: str, position: Vector3, parent: Optional[str] = None, radius: float = 1.0) -> str:
    if cmds.objExists(name):
        if _is_generated_joint(name):
            cmds.delete(name)
        else:
            cmds.error(
                "Refusing to replace existing node '{0}' because it was not created by joint_placer.".format(name)
            )

    cmds.select(clear=True)
    joint = cmds.joint(name=name, position=position, radius=radius)
    _tag_generated_joint(joint)

    if parent and cmds.objExists(parent):
        cmds.parent(joint, parent)

    return joint


def orient_skeleton(root_joint: str) -> None:
    if not root_joint or not cmds.objExists(root_joint):
        return

    cmds.select(root_joint, hierarchy=True)
    try:
        cmds.joint(
            edit=True,
            orientJoint="xyz",
            secondaryAxisOrient="yup",
            children=True,
            zeroScaleOrient=True,
        )
    except Exception as exc:
        cmds.warning("[joint_placer] Joint orient failed: {0}".format(exc))


def _world_align_joint_preserving_children(joint: str) -> None:
    if not joint or not cmds.objExists(joint):
        return

    _set_joint_local_rotation_preserving_children(joint, (0.0, 0.0, 0.0))


def world_align_origin_and_pelvis(root_joint: str) -> None:
    _world_align_joint_preserving_children(root_joint)
    pelvis_children = cmds.listRelatives(root_joint, children=True, type="joint", fullPath=True) or []
    for child in pelvis_children:
        if _short_name(child).rsplit(":", 1)[-1] == "pelvis":
            _world_align_joint_preserving_children(child)
            return


def zero_origin_translation_preserving_children(root_joint: str) -> None:
    """Put the rig-space origin at world zero without moving the skeleton."""
    root_joint = (cmds.ls(root_joint, long=True) or [root_joint])[0]
    children = cmds.listRelatives(root_joint, children=True, fullPath=True) or []
    child_world_matrices = [
        (child, cmds.xform(child, query=True, worldSpace=True, matrix=True))
        for child in children
    ]
    cmds.xform(root_joint, worldSpace=True, translation=(0.0, 0.0, 0.0))
    for child, world_matrix in child_world_matrices:
        if cmds.objExists(child):
            _set_joint_world_matrix(child, world_matrix)


def build_skeleton_from_points(
    points: Dict[str, Vector3],
    root_name: str = "origin",
    orient: bool = True,
    replace_existing: bool = True,
    pose_type: str = "unknown",
    pose_angle_degrees: float = 0.0,
) -> str:
    if replace_existing:
        delete_existing_generated_skeleton(root_name)

    created = {}

    for name in BUILD_ORDER:
        if name not in points:
            continue
        parent = PARENT_MAP.get(name)
        created_parent = created.get(parent) if parent else None
        created[name] = create_joint(name, points[name], parent=created_parent)

    root_joint = created.get(root_name, root_name)

    if orient:
        orient_skeleton(root_joint)

    world_align_origin_and_pelvis(root_joint)
    zero_origin_translation_preserving_children(root_joint)
    tag_pose_metadata(root_joint, pose_type, pose_angle_degrees)

    return root_joint


def make_hik_maps_from_root(root_joint: str) -> Tuple[dict, dict]:
    return setup_hik.create_rig_mapping(root_joint=root_joint)


CORE_HIK_SLOTS = (
    "Reference",
    "Hips",
    "Spine",
    "Spine1",
    "Spine2",
    "Spine3",
    "Neck",
    "Head",
    "LeftShoulder",
    "LeftArm",
    "LeftForeArm",
    "LeftHand",
    "RightShoulder",
    "RightArm",
    "RightForeArm",
    "RightHand",
    "LeftUpLeg",
    "LeftLeg",
    "LeftFoot",
    "LeftToeBase",
    "RightUpLeg",
    "RightLeg",
    "RightFoot",
    "RightToeBase",
)


def validate_body_joint_map(body_joint_map: dict, required_slots: Iterable[str] = CORE_HIK_SLOTS) -> List[str]:
    missing = []
    for slot in required_slots:
        joint = (body_joint_map.get(slot) or {}).get("joint")
        if not joint or not cmds.objExists(joint):
            missing.append(slot)
    return missing


def _artist_guide(node):
    if not cmds.attributeQuery("placementSeed", node=node, exists=True):
        return True
    seed = json.loads(cmds.getAttr(node + ".placementSeed"))
    return math.dist(seed, cmds.xform(node, query=True, worldSpace=True, translation=True)) > 1.0e-6


def create_guides_from_points(
    points: Dict[str, Vector3],
    group_name: str = "auto_joint_guides_grp",
    confidence: Optional[Dict[str, float]] = None,
    outside_joints: Optional[Iterable[str]] = None,
) -> List[str]:
    """Create or update color-coded guides without rebuilding the DAG."""
    group_matches = cmds.ls(group_name, long=True, type="transform") or []
    group = group_matches[0] if group_matches else cmds.group(
        empty=True, name=group_name
    )
    confidence = confidence or {}
    outside = set(outside_joints or [])

    existing = {}
    for child in cmds.listRelatives(
        group, children=True, type="transform", fullPath=True
    ) or []:
        shapes = cmds.listRelatives(child, shapes=True, type="locator") or []
        if shapes:
            existing[_short_name(child)] = child

    locators = []
    desired_names = {
        "{0}_guide".format(name) for name in BUILD_ORDER if name in points
    }
    try:
        viewport_was_suspended = bool(cmds.refresh(query=True, suspend=True))
    except Exception:
        viewport_was_suspended = False
    if not viewport_was_suspended:
        try:
            cmds.refresh(suspend=True)
        except Exception:
            pass
    try:
        for name in BUILD_ORDER:
            if name not in points:
                continue
            guide_name = "{0}_guide".format(name)
            loc = existing.get(guide_name)
            if not loc:
                loc = cmds.spaceLocator(name=guide_name)[0]
                loc = cmds.parent(loc, group)[0]
            cmds.xform(loc, worldSpace=True, translation=points[name])
            if not cmds.attributeQuery("placementSeed", node=loc, exists=True):
                cmds.addAttr(loc, longName="placementSeed", dataType="string")
            cmds.setAttr(loc + ".placementSeed", json.dumps(list(points[name])), type="string")
            score = float(confidence.get(name, 0.0))
            verified = name not in outside
            if not cmds.objExists(loc + ".placementConfidence"):
                cmds.addAttr(
                    loc,
                    longName="placementConfidence",
                    attributeType="double",
                    minValue=0.0,
                    maxValue=1.0,
                )
            if not cmds.objExists(loc + ".placementVerifiedInside"):
                cmds.addAttr(
                    loc,
                    longName="placementVerifiedInside",
                    attributeType="bool",
                )
            cmds.setAttr("{0}.placementConfidence".format(loc), score)
            cmds.setAttr("{0}.placementVerifiedInside".format(loc), verified)
            shapes = cmds.listRelatives(loc, shapes=True, fullPath=True) or []
            color = 13 if not verified else (17 if score < 0.65 else 14)
            for shape in shapes:
                cmds.setAttr("{0}.overrideEnabled".format(shape), True)
                cmds.setAttr("{0}.overrideColor".format(shape), color)
            locators.append(loc)

        stale = [
            child for short_name, child in existing.items()
            if short_name not in desired_names
        ]
        if stale:
            cmds.delete(stale)
    finally:
        if not viewport_was_suspended:
            try:
                cmds.refresh(suspend=False)
            except Exception:
                pass

    return locators


def delete_auto_joint_guides() -> List[str]:
    """Delete only the temporary guide hierarchy owned by joint placement."""
    groups = cmds.ls("auto_joint_guides_grp", long=True, type="transform") or []
    removed = list(groups)
    if groups:
        cmds.delete(groups)
    return removed
