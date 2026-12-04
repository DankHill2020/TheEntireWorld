"""Quadruped-only joint placement for Maya.

This module intentionally has no dependency on :mod:`joint_placer`: quadruped
roles and fitting rules stay isolated from the studio biped placer.

The default fit maps an imported, role-tagged quadruped template into the
selected body mesh bounds. Artists can supply world-space semantic landmarks
to replace individual role positions. The proportional fit is a starting point
and its report requests review when no landmarks were supplied.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Dict, Optional, Sequence, Tuple

import maya.api.OpenMaya as om
import maya.cmds as cmds


SCHEMA_ATTR = "tcRigTemplateSchema"
ROLE_ATTR = "tcQuadrupedRole"
SIDE_ATTR = "tcQuadrupedSide"
SCHEMA_VALUE = "tech_connector.quadruped_rig.v1"
Vector3 = Tuple[float, float, float]
ORIENTATION_POLICY_ATTR = "tcQuadrupedOrientationPolicy"
BEND_AXIS_ATTR = "tcQuadrupedBendAxis"
BEND_PLANE_ATTR = "tcQuadrupedBendPlane"


def _long_name(node: str) -> str:
    matches = cmds.ls(node, long=True) or []
    return matches[0] if matches else node


def _attr(node: str, name: str) -> str:
    plug = "{0}.{1}".format(node, name)
    if not cmds.objExists(plug):
        return ""
    try:
        return str(cmds.getAttr(plug) or "")
    except (RuntimeError, TypeError, ValueError):
        return ""


def _resolve_mesh(mesh: Optional[str] = None) -> str:
    candidate = mesh
    if not candidate:
        selected = cmds.ls(selection=True, long=True) or []
        if not selected:
            raise RuntimeError("Select the quadruped body mesh first.")
        candidate = selected[0]
    candidate = _long_name(candidate)
    if cmds.nodeType(candidate) == "mesh":
        parents = cmds.listRelatives(candidate, parent=True, fullPath=True) or []
        candidate = parents[0] if parents else candidate
    shapes = cmds.listRelatives(candidate, shapes=True, noIntermediate=True, fullPath=True) or []
    if not any(cmds.nodeType(shape) == "mesh" for shape in shapes):
        raise RuntimeError("Selected object is not a polygon mesh: {0}".format(candidate))
    return candidate


def _template_joints(root: Optional[str] = None) -> Tuple[str, Dict[str, Optional[str]]]:
    if root:
        roots = [_long_name(root)]
    else:
        roots = []
        for joint in cmds.ls(type="joint", long=True) or []:
            if _attr(joint, SCHEMA_ATTR) == SCHEMA_VALUE:
                roots.append(joint)
    if len(roots) != 1:
        raise RuntimeError(
            "Expected one quadruped template root; found {0}. Import or select the "
            "quadruped template before fitting.".format(len(roots))
        )
    root_name = roots[0]
    joints = [root_name] + (cmds.listRelatives(
        root_name, allDescendents=True, type="joint", fullPath=True
    ) or [])
    by_role: Dict[str, Optional[str]] = {}
    duplicates = defaultdict(list)
    for joint in joints:
        role = _attr(joint, ROLE_ATTR)
        if not role:
            continue
        side = _attr(joint, SIDE_ATTR)
        key = "{0}_{1}".format(side, role) if side else role
        duplicates[key].append(joint)
    for key, nodes in duplicates.items():
        if len(nodes) == 1:
            by_role[key] = nodes[0]
        else:
            for index, node in enumerate(sorted(nodes), 1):
                by_role["{0}_{1:02d}".format(key, index)] = node
    required = [
        "L_front_shoulder", "L_front_elbow", "L_front_carpus", "L_front_paw",
        "R_front_shoulder", "R_front_elbow", "R_front_carpus", "R_front_paw",
        "L_hind_hip", "L_hind_stifle", "L_hind_hock", "L_hind_paw",
        "R_hind_hip", "R_hind_stifle", "R_hind_hock", "R_hind_paw",
    ]
    missing = [role for role in required if role not in by_role]
    if missing:
        raise RuntimeError("Quadruped hierarchy is missing roles: {0}".format(", ".join(missing)))
    # Older quadruped templates have no face joints. Keep these roles optional
    # during discovery so the placer can create them on demand.
    for side in ("L", "R"):
        for role in ("eye", "ear"):
            by_role.setdefault("{0}_{1}".format(side, role), None)
    return root_name, by_role


def _world_position(node: str) -> Vector3:
    return tuple(float(v) for v in cmds.xform(node, query=True, worldSpace=True, translation=True))


def _set_string_attr(node: str, name: str, value: str) -> None:
    if not cmds.attributeQuery(name, node=node, exists=True):
        cmds.addAttr(node, longName=name, dataType="string")
    cmds.setAttr("{0}.{1}".format(node, name), str(value), type="string")


def _leaf(node: str) -> str:
    return str(node or "").rsplit("|", 1)[-1].rsplit(":", 1)[-1]


def _named_joint_near(reference: str, leaf_name: str) -> Optional[str]:
    """Resolve a unique namespaced helper such as ``front_L_toeTip``."""
    reference_leaf = str(reference or "").rsplit("|", 1)[-1]
    namespace = reference_leaf.rsplit(":", 1)[0] + ":" if ":" in reference_leaf else ""
    matches = cmds.ls(namespace + leaf_name, long=True, type="joint") or []
    return matches[0] if len(matches) == 1 else None


def _limb_plane_normal(points: Sequence[Vector3], outward: om.MVector) -> om.MVector:
    """Return the strongest shared hinge normal for a fitted limb."""
    vectors = [om.MVector(*point) for point in points]
    normals = []
    for index in range(len(vectors) - 2):
        first = vectors[index + 1] - vectors[index]
        second = vectors[index + 2] - vectors[index + 1]
        normal = first ^ second
        if normal.length() <= 1.0e-8:
            continue
        normal.normalize()
        if normals and normal * normals[0] < 0.0:
            normal *= -1.0
        normals.append(normal)
    if normals:
        normal = om.MVector()
        for candidate in normals:
            normal += candidate
    else:
        normal = om.MVector(outward)
    if normal.length() <= 1.0e-8:
        normal = om.MVector(1.0, 0.0, 0.0)
    normal.normalize()
    if outward.length() > 1.0e-8 and normal * outward < 0.0:
        normal *= -1.0
    return normal


def _orient_joint_to_shared_plane(
    joint: str,
    direction: om.MVector,
    plane_normal: om.MVector,
) -> dict:
    """Aim local X exactly at the landmark and use the plane as reference Z.

    This matches the biped placer convention: bone aim is authoritative. The
    common plane normal is projected perpendicular to that exact aim, avoiding
    the distal carpus/hock miss caused by projecting the bone direction itself.
    """
    joint = (cmds.ls(joint, long=True) or [joint])[0]
    x_axis = om.MVector(direction)
    if x_axis.length() <= 1.0e-8:
        raise RuntimeError("Quadruped limb has a zero-length landmark direction: {0}".format(joint))
    x_axis.normalize()
    z_axis = om.MVector(plane_normal)
    z_axis -= x_axis * (z_axis * x_axis)
    if z_axis.length() <= 1.0e-8:
        raise RuntimeError("Quadruped landmark direction is parallel to its bend-plane normal: {0}".format(joint))
    z_axis.normalize()
    y_axis = z_axis ^ x_axis
    y_axis.normalize()
    z_axis = x_axis ^ y_axis
    z_axis.normalize()
    origin = om.MVector(*_world_position(joint))
    before_position = tuple(origin)
    before_matrix = cmds.xform(joint, query=True, worldSpace=True, matrix=True)
    detached = []
    for child in cmds.listRelatives(joint, children=True, fullPath=True) or []:
        if not cmds.objectType(child, isAType="transform"):
            continue
        child_matrix = cmds.xform(child, query=True, worldSpace=True, matrix=True)
        world_child = cmds.parent(child, world=True, absolute=True)[0]
        detached.append((world_child, child_matrix))
    previous_dof = cmds.joint(joint, query=True, degreeOfFreedom=True) or "xyz"
    cmds.joint(joint, edit=True, degreeOfFreedom="xyz")
    cmds.xform(joint, worldSpace=True, matrix=[
        x_axis.x, x_axis.y, x_axis.z, 0.0,
        y_axis.x, y_axis.y, y_axis.z, 0.0,
        z_axis.x, z_axis.y, z_axis.z, 0.0,
        origin.x, origin.y, origin.z, 1.0,
    ])
    cmds.makeIdentity(joint, apply=True, translate=False, rotate=True, scale=False)
    for world_child, child_matrix in detached:
        if not cmds.objExists(world_child):
            continue
        child = cmds.parent(world_child, joint, absolute=True)[0]
        cmds.xform(child, worldSpace=True, matrix=child_matrix)
    if previous_dof != "xyz":
        cmds.joint(joint, edit=True, degreeOfFreedom=previous_dof)
    after_position = _world_position(joint)
    matrix = cmds.xform(joint, query=True, worldSpace=True, matrix=True)
    return {
        "joint": joint,
        "position_drift": max(abs(a - b) for a, b in zip(before_position, after_position)),
        "matrix_changed": max(abs(float(a) - float(b)) for a, b in zip(before_matrix, matrix)),
        "x_axis": tuple(float(value) for value in matrix[0:3]),
        "z_axis": tuple(float(value) for value in matrix[8:11]),
        "aim_direction": (x_axis.x, x_axis.y, x_axis.z),
    }


def clean_quadruped_limb_orientations(
    root: Optional[str] = None,
    role_joints: Optional[Dict[str, Optional[str]]] = None,
) -> dict:
    """Author four clean, mirrored limb frames without changing placement.

    Every primary limb joint uses local X exactly toward its child landmark.
    The shared hinge normal becomes reference Z and is projected around that
    exact aim, matching the biped placement convention. Left and right Z point
    outward while all fitted world-space pivots and child branches are retained.
    """
    root_name, discovered = _template_joints(root) if role_joints is None else (
        _long_name(root) if root else "", role_joints
    )
    role_joints = discovered
    left_anchor = role_joints.get("L_front_shoulder") or role_joints.get("L_hind_hip")
    right_anchor = role_joints.get("R_front_shoulder") or role_joints.get("R_hind_hip")
    if left_anchor and right_anchor:
        lateral = om.MVector(*_world_position(left_anchor)) - om.MVector(*_world_position(right_anchor))
    else:
        lateral = om.MVector(1.0, 0.0, 0.0)
    if lateral.length() <= 1.0e-8:
        lateral = om.MVector(1.0, 0.0, 0.0)
    lateral.normalize()

    specs = {
        "front": ("front_shoulder", "front_elbow", "front_carpus", "front_paw"),
        "hind": ("hind_hip", "hind_stifle", "hind_hock", "hind_paw"),
    }
    report = {}
    for region, roles in specs.items():
        for side in ("L", "R"):
            label = "{0}_{1}".format(region, side)
            chain = [role_joints.get("{0}_{1}".format(side, role)) for role in roles]
            if not all(chain):
                continue
            positions = [_world_position(joint) for joint in chain]
            outward = om.MVector(lateral if side == "L" else lateral * -1.0)
            normal = _limb_plane_normal(positions[:3], outward)
            terminal = _named_joint_near(chain[-1], "{0}_{1}_toeTip".format(region, side))
            targets = list(chain[1:]) + [terminal]
            rows = []
            for index, joint in enumerate(chain):
                if targets[index] and cmds.objExists(targets[index]):
                    direction = om.MVector(*_world_position(targets[index])) - om.MVector(*_world_position(joint))
                else:
                    direction = om.MVector(*positions[-1]) - om.MVector(*positions[-2])
                row = _orient_joint_to_shared_plane(joint, direction, normal)
                _set_string_attr(joint, BEND_AXIS_ATTR, "z")
                _set_string_attr(joint, BEND_PLANE_ATTR, label + "_shared_local_z")
                rows.append(row)
            z_dots = []
            x_dots = []
            for row in rows:
                z_axis = om.MVector(*row["z_axis"])
                z_dots.append(float(z_axis.normal() * normal))
                x_axis = om.MVector(*row["x_axis"])
                aim = om.MVector(*row["aim_direction"])
                x_dots.append(float(x_axis.normal() * aim.normal()))
            report[label] = {
                "joints": [_leaf(joint) for joint in chain],
                "plane_normal": (normal.x, normal.y, normal.z),
                "minimum_shared_z_dot": min(z_dots) if z_dots else 0.0,
                "minimum_landmark_x_dot": min(x_dots) if x_dots else 0.0,
                "maximum_position_drift": max(row["position_drift"] for row in rows),
                "rows": rows,
            }
    if root_name and cmds.objExists(root_name):
        _set_string_attr(root_name, ORIENTATION_POLICY_ATTR, "four_limb_exact_x_reference_z_plane_v2")
    return report


def _mesh_bounds(mesh: str) -> Tuple[Vector3, Vector3]:
    bounds = cmds.exactWorldBoundingBox(mesh)
    lo = tuple(float(bounds[i]) for i in (0, 1, 2))
    hi = tuple(float(bounds[i]) for i in (3, 4, 5))
    if any(hi[i] - lo[i] <= 1e-6 for i in range(3)):
        raise RuntimeError("Body mesh has degenerate world-space bounds.")
    return lo, hi


def _normalize(vector: Sequence[float]) -> Vector3:
    length = sum(float(value) * float(value) for value in vector) ** 0.5
    if length <= 1e-8:
        return (0.0, 0.0, 0.0)
    return tuple(float(value) / length for value in vector)


def _face_axes(role_joints: Dict[str, Optional[str]], points: Dict[str, Vector3]):
    left_shoulder = role_joints.get("L_front_shoulder")
    right_shoulder = role_joints.get("R_front_shoulder")
    if left_shoulder and right_shoulder:
        lateral = _normalize(tuple(
            points["L_front_shoulder"][i] - points["R_front_shoulder"][i]
            for i in range(3)
        ))
    else:
        lateral = (1.0, 0.0, 0.0)
    first_spine = points.get("spine_01")
    last_spine = points.get("spine_03")
    if first_spine and last_spine:
        forward_raw = tuple(last_spine[i] - first_spine[i] for i in range(3))
    else:
        forward_raw = (0.0, 0.0, 1.0)
    lateral_component = sum(forward_raw[i] * lateral[i] for i in range(3))
    forward = _normalize(tuple(
        forward_raw[i] - lateral_component * lateral[i] for i in range(3)
    ))
    if sum(forward[i] * forward[i] for i in range(3)) <= 1e-8:
        forward = (0.0, 0.0, 1.0)
    return lateral, forward, (0.0, 1.0, 0.0)


def _separate_face_centers(
    token: str,
    lateral: Vector3,
    origin: Vector3,
) -> Dict[str, Vector3]:
    """Use separately modeled eye/ear geometry when it is present in the scene."""
    candidates = []
    for transform in cmds.ls(type="transform", long=True) or []:
        leaf = transform.rsplit("|", 1)[-1].lower()
        if token not in leaf:
            continue
        shapes = cmds.listRelatives(
            transform, allDescendents=True, type="mesh", fullPath=True
        ) or cmds.listRelatives(transform, shapes=True, noIntermediate=True, fullPath=True) or []
        if not any(cmds.nodeType(shape) == "mesh" for shape in shapes):
            continue
        try:
            bounds = cmds.exactWorldBoundingBox(transform)
        except RuntimeError:
            continue
        center = tuple((float(bounds[i]) + float(bounds[i + 3])) * 0.5 for i in range(3))
        side_value = sum((center[i] - origin[i]) * lateral[i] for i in range(3))
        # Ignore the shared eyes/ears group: its bounds straddle both sides and
        # its center would otherwise be misclassified as a left or right joint.
        if abs(side_value) < 1.0:
            continue
        side = "L" if side_value >= 0.0 else "R"
        candidates.append((transform.count("|"), side, center))
    result = {}
    for side in ("L", "R"):
        side_candidates = sorted(row for row in candidates if row[1] == side)
        if side_candidates:
            # Prefer the outer group bound over a nested pupil or membrane.
            result["{0}_{1}".format(side, token)] = side_candidates[0][2]
    return result


def _tongue_mesh_centerline(
    forward: Vector3,
    sample_count: int = 4,
) -> Tuple[Sequence[Vector3], str]:
    """Sample an interior centerline from separately modeled tongue geometry."""
    candidates = []
    for transform in cmds.ls(type="transform", long=True) or []:
        leaf = transform.rsplit("|", 1)[-1].casefold()
        if "tongue" not in leaf:
            continue
        shapes = cmds.listRelatives(
            transform, shapes=True, noIntermediate=True, fullPath=True
        ) or []
        mesh_shapes = [shape for shape in shapes if cmds.nodeType(shape) == "mesh"]
        if not mesh_shapes:
            continue
        candidates.append((0 if leaf == "tongue" else 1, transform.count("|"), transform, mesh_shapes[0]))
    if not candidates:
        return [], ""
    _, _, transform, shape = sorted(candidates)[0]
    vertex_count = int(cmds.polyEvaluate(shape, vertex=True) or 0)
    points = [
        tuple(float(value) for value in cmds.pointPosition(
            "{}.vtx[{}]".format(shape, index), world=True
        ))
        for index in range(vertex_count)
    ]
    direction = _normalize(forward)
    if not points or sum(value * value for value in direction) <= 1.0e-8:
        return [], transform
    projections = [sum(point[axis] * direction[axis] for axis in range(3)) for point in points]
    low, high = min(projections), max(projections)
    span = high - low
    if span <= 1.0e-6:
        return [], transform
    fractions = (0.12, 0.38, 0.64, 0.88)
    if sample_count != 4:
        fractions = tuple((index + 1.0) / (sample_count + 1.0) for index in range(sample_count))
    band = max(span * 0.06, 1.0e-4)
    centerline = []
    for fraction in fractions:
        target = low + span * fraction
        section = [
            point for point, projection in zip(points, projections)
            if abs(projection - target) <= band
        ]
        if not section:
            section = [
                row[1] for row in sorted(
                    (abs(projection - target), point)
                    for point, projection in zip(points, projections)
                )[:20]
            ]
        # The surface can be concave around the tongue's mid bend. A bounding
        # box midpoint may fall into that shallow exterior pocket; the sampled
        # cross-section centroid remains inside the modeled volume.
        centerline.append(tuple(
            sum(point[axis] for point in section) / float(len(section))
            for axis in range(3)
        ))
    return centerline, transform


def _face_targets(
    role_joints: Dict[str, Optional[str]],
    points: Dict[str, Vector3],
    mesh_span: Vector3,
) -> Tuple[Dict[str, Vector3], Dict[str, str]]:
    head = points.get("head")
    if not head:
        return {}, {}
    lateral, forward, up = _face_axes(role_joints, points)
    eye_centers = _separate_face_centers("eye", lateral, head)
    ear_centers = _separate_face_centers("ear", lateral, head)
    targets: Dict[str, Vector3] = {}
    methods: Dict[str, str] = {}
    for side in ("L", "R"):
        sign = 1.0 if side == "L" else -1.0
        eye_role = "{0}_eye".format(side)
        ear_role = "{0}_ear".format(side)
        if eye_role in eye_centers:
            targets[eye_role] = eye_centers[eye_role]
            methods[eye_role] = "separate_eye_mesh_center"
        else:
            targets[eye_role] = tuple(
                head[i]
                + forward[i] * mesh_span[2] * 0.112
                + up[i] * mesh_span[1] * 0.040
                + lateral[i] * sign * mesh_span[0] * 0.135
                for i in range(3)
            )
            methods[eye_role] = "head_relative_estimate"
        if ear_role in ear_centers:
            targets[ear_role] = ear_centers[ear_role]
            methods[ear_role] = "separate_ear_mesh_center"
        else:
            eye_anchor = points.get(eye_role) or targets[eye_role]
            targets[ear_role] = tuple(
                eye_anchor[i]
                - forward[i] * mesh_span[2] * 0.105
                + up[i] * mesh_span[1] * 0.055
                + lateral[i] * sign * mesh_span[0] * 0.075
                for i in range(3)
            )
            methods[ear_role] = "eye_relative_estimate"
    return targets, methods


def preview_quadruped_joint_placement(
    mesh: Optional[str] = None,
    root: Optional[str] = None,
    landmarks: Optional[Dict[str, Sequence[float]]] = None,
) -> dict:
    """Return proposed world positions without changing the Maya scene.

    ``landmarks`` uses quadruped metadata keys such as ``L_hind_stifle`` or
    ``neck`` and world-space XYZ values. Unspecified roles use the independent
    quadruped template-to-bounds fit.
    """
    mesh_name = _resolve_mesh(mesh)
    root_name, role_joints = _template_joints(root)
    mesh_min, mesh_max = _mesh_bounds(mesh_name)
    template_points = {
        key: _world_position(node)
        for key, node in role_joints.items()
        if node is not None
    }
    template_min = tuple(min(point[axis] for point in template_points.values()) for axis in range(3))
    template_max = tuple(max(point[axis] for point in template_points.values()) for axis in range(3))
    template_span = tuple(template_max[i] - template_min[i] for i in range(3))
    mesh_span = tuple(mesh_max[i] - mesh_min[i] for i in range(3))
    if any(value <= 1e-6 for value in template_span):
        raise RuntimeError("Quadruped template has degenerate joint bounds.")

    supplied = landmarks or {}
    proposed: Dict[str, Vector3] = {}
    invalid = []
    for role, point in supplied.items():
        if role not in role_joints:
            invalid.append(role)
            continue
        if len(point) != 3:
            raise ValueError("Landmark {0} must contain world XYZ.".format(role))
        proposed[role] = tuple(float(value) for value in point)
    if invalid:
        raise ValueError("Unknown quadruped landmark role(s): {0}".format(", ".join(invalid)))

    for role, point in template_points.items():
        if role in proposed:
            continue
        normalized = tuple((point[i] - template_min[i]) / template_span[i] for i in range(3))
        proposed[role] = tuple(mesh_min[i] + normalized[i] * mesh_span[i] for i in range(3))

    face_targets, face_methods = _face_targets(
        role_joints,
        proposed,
        mesh_span,
    )
    for role, point in face_targets.items():
        if role not in supplied:
            proposed[role] = point

    tongue_roles = sorted(
        role for role in role_joints
        if role == "tongue" or role.startswith("tongue_")
    )
    _, tongue_forward, _ = _face_axes(role_joints, proposed)
    tongue_centerline, tongue_mesh = _tongue_mesh_centerline(
        tongue_forward, len(tongue_roles)
    )
    if len(tongue_centerline) == len(tongue_roles):
        for role, point in zip(tongue_roles, tongue_centerline):
            if role not in supplied:
                proposed[role] = point

    role_to_joint = {role: node for role, node in role_joints.items()}
    required_landmarks = (
        "L_front_shoulder", "L_front_elbow", "L_front_carpus", "L_front_paw",
        "R_front_shoulder", "R_front_elbow", "R_front_carpus", "R_front_paw",
        "L_hind_hip", "L_hind_stifle", "L_hind_hock", "L_hind_paw",
        "R_hind_hip", "R_hind_stifle", "R_hind_hock", "R_hind_paw",
    )
    required_landmarks = required_landmarks + (
        "L_eye", "R_eye", "L_ear", "R_ear",
    )
    requires_review = not all(role in supplied for role in required_landmarks)
    return {
        "ok": True,
        "schema": SCHEMA_VALUE,
        "mesh": mesh_name,
        "root": root_name,
        "landmark_count": len(supplied),
        "joint_count": len(role_to_joint),
        "requires_review": requires_review,
        "method": "quadruped_landmarks_plus_template_bounds" if supplied else "quadruped_template_bounds",
        "face_placement_methods": face_methods,
        "tongue_placement_method": (
            "separate_tongue_mesh_centerline" if tongue_centerline else "template_bounds"
        ),
        "tongue_mesh": tongue_mesh,
        "message": (
            "Landmark fit prepared; inspect the result before rigging."
            if not requires_review else
            "Proportional quadruped fit prepared; review all four limbs before rigging."
        ),
        "mesh_bounds": {"min": mesh_min, "max": mesh_max},
        "template_bounds": {"min": template_min, "max": template_max},
        "joints": {
            role: {"node": role_to_joint[role], "position": proposed[role]}
            for role in sorted(role_to_joint)
        },
    }


def place_quadruped_tongue_joints(root: Optional[str] = None) -> dict:
    """Move only the detected tongue chain onto separate tongue-mesh centers."""
    from maya_tools.Rigging import skeleton_detection

    rows = skeleton_detection.scene_joint_rows()
    tongue_rows = sorted([
        row for row in rows
        if skeleton_detection._effective_role_side(row)[0] == "tongue"
    ], key=lambda row: (
        str(row.get("path") or row.get("name") or "").count("|"),
        str(row.get("path") or row.get("name") or ""),
    ))
    if not tongue_rows:
        raise RuntimeError("The quadruped skeleton contains no tagged tongue joints.")
    tongue_joints = [
        str(row.get("path") or row.get("name") or "") for row in tongue_rows
    ]
    jaw = next((
        str(row.get("path") or row.get("name") or "")
        for row in rows
        if skeleton_detection._effective_role_side(row)[0] == "jaw"
    ), "")
    if not jaw or not cmds.objExists(jaw):
        raise RuntimeError("The quadruped jaw joint could not be resolved.")
    jaw_matrix = cmds.xform(jaw, query=True, worldSpace=True, matrix=True)
    forward = _normalize(jaw_matrix[0:3])
    centerline, tongue_mesh = _tongue_mesh_centerline(forward, len(tongue_joints))
    if len(centerline) != len(tongue_joints):
        raise RuntimeError("A separate tongue mesh could not be resolved for placement.")
    rows = []
    cmds.undoInfo(openChunk=True, chunkName="Place Quadruped Tongue Joints")
    try:
        for index, (joint, position) in enumerate(zip(tongue_joints, centerline), 1):
            before = _world_position(joint)
            placement_node = joint
            cmds.xform(joint, worldSpace=True, translation=position)
            rows.append({
                "role": "tongue_{:02d}".format(index),
                "joint": joint,
                "placement_node": placement_node,
                "before": before,
                "position": _world_position(joint),
            })
    finally:
        cmds.undoInfo(closeChunk=True)
    return {
        "ok": True,
        "root": str(root or ""),
        "tongue_mesh": tongue_mesh,
        "method": "separate_tongue_mesh_centerline",
        "joint_count": len(rows),
        "joints": rows,
    }


def place_quadruped_joints(
    mesh: Optional[str] = None,
    root: Optional[str] = None,
    landmarks: Optional[Dict[str, Sequence[float]]] = None,
    preview: bool = False,
) -> dict:
    """Fit the role-tagged quadruped template to a body mesh in an undo chunk."""
    report = preview_quadruped_joint_placement(mesh=mesh, root=root, landmarks=landmarks)
    if preview:
        return report
    joints = report["joints"]
    # Transform ancestors first, then descendants, so every desired world point
    # remains exact after parent joints move. Once placement is final, author
    # clean shared limb frames without changing any fitted pivot.
    nodes = [row["node"] for row in joints.values()]
    nodes = [node for node in nodes if node]
    nodes.sort(key=lambda node: len(node.split("|")))
    cmds.undoInfo(openChunk=True, chunkName="Place Quadruped Joints")
    try:
        by_node = {row["node"]: row["position"] for row in joints.values()}
        for node in nodes:
            cmds.xform(node, worldSpace=True, translation=by_node[node])
        for role, row in joints.items():
            if row["node"]:
                continue
            side, joint_role = role.split("_", 1)
            parent = joints.get("head", {}).get("node")
            if not parent:
                raise RuntimeError("Cannot create quadruped face joint without a head joint.")
            parent_name = parent.rsplit("|", 1)[-1]
            namespace = parent_name.rsplit(":", 1)[0] + ":" if ":" in parent_name else ""
            node = cmds.createNode(
                "joint",
                name="{0}{1}_{2}".format(namespace, joint_role, side),
                parent=parent,
            )
            for attr, value in ((ROLE_ATTR, joint_role), (SIDE_ATTR, side)):
                if not cmds.attributeQuery(attr, node=node, exists=True):
                    cmds.addAttr(node, longName=attr, dataType="string")
                cmds.setAttr("{0}.{1}".format(node, attr), value, type="string")
            cmds.xform(node, worldSpace=True, translation=row["position"])
            row["node"] = node
        report["orientation_cleanup"] = clean_quadruped_limb_orientations(
            root=report["root"],
            role_joints={role: row.get("node") for role, row in joints.items()},
        )
    finally:
        cmds.undoInfo(closeChunk=True)
    report["applied"] = True
    return report


def place_quadruped_joints_on_selected_mesh(
    landmarks: Optional[Dict[str, Sequence[float]]] = None,
    preview: bool = False,
) -> dict:
    """Selected-mesh convenience entry point for the quadruped UI action."""
    return place_quadruped_joints(landmarks=landmarks, preview=preview)


def set_quadruped_neutral_pose(mapping=None, preview=False) -> dict:
    """Zero mapped quadruped pose rotations while preserving placed anatomy.

    Quadruped placement bakes the clean limb planes into ``jointOrient`` and
    retains the anatomical bends in joint translations. The neutral/T-pose is
    therefore the role-mapped deformation hierarchy at zero rotate channels,
    not a humanoid arms-horizontal solve. Reverse-foot helpers are mapped with
    the limb but remain placement pivots and are not rotated here.
    """
    if mapping is None:
        from maya_tools.Rigging import skeleton_detection
        mapping = skeleton_detection.quadruped_mapping()
    if str((mapping or {}).get("skeleton_type") or "") != "quadruped":
        raise RuntimeError("A detected quadruped mapping is required.")

    joints = []
    for candidate in (mapping or {}).get("deformation_joints") or []:
        if not candidate or not cmds.objExists(candidate):
            continue
        resolved = (cmds.ls(candidate, long=True, type="joint") or [])
        if resolved and resolved[0] not in joints:
            joints.append(resolved[0])
    if not joints:
        raise RuntimeError("The quadruped mapping contains no existing deformation joints.")

    blockers = []
    pending = []
    before_channels = {}
    for joint in joints:
        before_channels[joint] = {
            "translate": tuple(cmds.getAttr(joint + ".translate")[0]),
            "jointOrient": tuple(cmds.getAttr(joint + ".jointOrient")[0]),
            "rotateAxis": tuple(cmds.getAttr(joint + ".rotateAxis")[0]),
            "rotate": tuple(cmds.getAttr(joint + ".rotate")[0]),
        }
        for axis in "XYZ":
            plug = "{}.rotate{}".format(joint, axis)
            source = cmds.connectionInfo(plug, sourceFromDestination=True) or ""
            if source:
                blockers.append({"plug": plug, "reason": "connected", "source": source})
            elif cmds.getAttr(plug, lock=True):
                blockers.append({"plug": plug, "reason": "locked", "source": ""})
        if any(abs(value) > 1.0e-8 for value in before_channels[joint]["rotate"]):
            pending.append(joint)

    report = {
        "skeleton_type": "quadruped",
        "mapped_joint_count": len(joints),
        "pending_joint_count": len(pending),
        "pending_joints": [_leaf(joint) for joint in pending],
        "rfl_helper_count": len((mapping or {}).get("rfl_helpers") or []),
        "blockers": blockers,
        "preview": bool(preview),
    }
    if blockers:
        details = [
            "{} <- {}".format(row["plug"], row["source"])
            if row["source"] else "{} ({})".format(row["plug"], row["reason"])
            for row in blockers
        ]
        raise RuntimeError(
            "Set Quadruped T-Pose requires undriven, unlocked rotation channels. "
            "Remove generated rig modules first.\n\nBlocked channels:\n  - {}".format(
                "\n  - ".join(details)
            )
        )
    if preview:
        return report

    for joint in pending:
        cmds.setAttr(joint + ".rotate", 0.0, 0.0, 0.0)

    changed_authored_channels = []
    for joint, channels in before_channels.items():
        for attribute in ("translate", "jointOrient", "rotateAxis"):
            current = tuple(cmds.getAttr("{}.{}".format(joint, attribute))[0])
            if any(abs(current[index] - channels[attribute][index]) > 1.0e-8 for index in range(3)):
                changed_authored_channels.append("{}.{}".format(joint, attribute))
    if changed_authored_channels:
        raise RuntimeError(
            "Quadruped T-pose changed placement-owned channels: {}".format(
                ", ".join(changed_authored_channels)
            )
        )
    report.update({
        "applied": True,
        "rotated_joints": [_leaf(joint) for joint in pending],
        "placement_channels_preserved": True,
        "rfl_helpers_preserved": True,
    })
    return report


def set_quadruped_hik_t_pose(mapping=None, preview=False) -> dict:
    """Explicitly pose a quadruped for HumanIK characterization.

    This is intentionally separate from quadruped rig construction.  The HIK
    characterization pose is an upright, biped-like quadruped pose: the spine
    rises in world Y, the front limbs extend away from the body on opposite
    sides, and the hind feet are placed on the ground plane.  Only rotate
    channels and the hips' grounding translation are authored; joint lengths,
    scale, jointOrient, and rotateAxis remain untouched.
    """
    if mapping is None:
        from maya_tools.Rigging import skeleton_detection
        mapping = skeleton_detection.quadruped_mapping()
    if str((mapping or {}).get("skeleton_type") or "") != "quadruped":
        raise RuntimeError("A detected quadruped mapping is required.")
    hik_slots = dict((mapping or {}).get("hik_slots") or {})
    required = (
        "Hips", "Spine",
        "LeftArm", "LeftForeArm", "LeftHand",
        "RightArm", "RightForeArm", "RightHand",
        "LeftUpLeg", "LeftLeg", "LeftFoot",
        "RightUpLeg", "RightLeg", "RightFoot",
    )
    missing = [slot for slot in required if not hik_slots.get(slot)]
    if missing:
        raise RuntimeError(
            "Quadruped HIK T-pose is missing mapped limb slots: " + ", ".join(missing)
        )
    report = {
        "skeleton_type": "quadruped",
        "purpose": "humanik_characterization",
        "front_limb_mode": "opposed_world_x_length_preserving",
        "hind_limb_mode": "upright_then_grounded",
        "spine_mode": "world_y_upright",
        "head_mode": "level_forward_world_up",
        "rfl_helpers_preserved": True,
        "preview": bool(preview),
        "mapped_slot_count": len(hik_slots),
    }
    if preview:
        report.update({
            "spine_joints": [
                _leaf(hik_slots[slot])
                for slot in ("Hips", "Spine", "Spine1", "Spine2", "Spine3")
                if hik_slots.get(slot)
            ],
            "neck_joints": [
                _leaf(hik_slots[slot])
                for slot in ("Neck", "Neck1", "Head")
                if hik_slots.get(slot)
            ],
            "ground_height": 0.0,
            "preserves_segment_lengths": True,
            "preserves_scale": True,
        })
        return report
    from maya_tools.Rigging.mocap import setup_hik

    def _existing_slots(names):
        return [hik_slots[name] for name in names
                if hik_slots.get(name) and cmds.objExists(hik_slots[name])]

    def _segment_lengths(chains):
        values = {}
        for chain in chains:
            for start, end in zip(chain, chain[1:]):
                if not (start and end and cmds.objExists(start) and cmds.objExists(end)):
                    continue
                delta = om.MVector(*_world_position(end)) - om.MVector(*_world_position(start))
                values[(start, end)] = float(delta.length())
        return values

    def _rotate_vector_to(joint, current_direction, target_direction):
        """Rotate a joint in world space without changing its authored frame."""
        current = om.MVector(*current_direction)
        target = om.MVector(*target_direction)
        if current.length() <= 1.0e-8 or target.length() <= 1.0e-8:
            raise RuntimeError("Cannot pose zero-length joint segment: {}".format(joint))
        current.normalize()
        target.normalize()
        rotation = current.rotateTo(target)
        matrix = cmds.xform(joint, query=True, worldSpace=True, matrix=True)
        axes = [
            om.MVector(*matrix[0:3]).rotateBy(rotation),
            om.MVector(*matrix[4:7]).rotateBy(rotation),
            om.MVector(*matrix[8:11]).rotateBy(rotation),
        ]
        position = _world_position(joint)
        target_node = cmds.createNode(
            "transform", name=_leaf(joint) + "_quadrupedHikPoseTemp"
        )
        try:
            cmds.xform(target_node, worldSpace=True, matrix=[
                axes[0].x, axes[0].y, axes[0].z, 0.0,
                axes[1].x, axes[1].y, axes[1].z, 0.0,
                axes[2].x, axes[2].y, axes[2].z, 0.0,
                position[0], position[1], position[2], 1.0,
            ])
            constraint = cmds.orientConstraint(
                target_node, joint, maintainOffset=False
            )[0]
            cmds.delete(constraint)
        finally:
            if cmds.objExists(target_node):
                cmds.delete(target_node)

    def _level_head_at_current_position(joint, world_matrix):
        """Give the upright neck a level, roll-free forward-facing head."""
        position = _world_position(joint)
        forward = om.MVector(*world_matrix[0:3])
        forward.y = 0.0
        if forward.length() <= 1.0e-8:
            forward = om.MVector(*world_matrix[8:11])
            forward.y = 0.0
        if forward.length() <= 1.0e-8:
            forward = om.MVector(0.0, 0.0, 1.0)
        forward.normalize()
        world_up = om.MVector(0.0, 1.0, 0.0)
        side_axis = forward ^ world_up
        side_axis.normalize()
        world_up = side_axis ^ forward
        world_up.normalize()
        target_node = cmds.createNode(
            "transform", name=_leaf(joint) + "_quadrupedHeadFacingTemp"
        )
        try:
            cmds.xform(target_node, worldSpace=True, matrix=[
                forward.x, forward.y, forward.z, 0.0,
                world_up.x, world_up.y, world_up.z, 0.0,
                side_axis.x, side_axis.y, side_axis.z, 0.0,
                position[0], position[1], position[2], 1.0,
            ])
            constraint = cmds.orientConstraint(
                target_node, joint, maintainOffset=False
            )[0]
            cmds.delete(constraint)
        finally:
            if cmds.objExists(target_node):
                cmds.delete(target_node)

    def _straighten_chain(chain, direction, allow_zero_length=False):
        rotated = []
        skipped = []
        for start, end in zip(chain, chain[1:]):
            before = om.MVector(*_world_position(end)) - om.MVector(*_world_position(start))
            if before.length() <= 1.0e-8:
                if allow_zero_length:
                    skipped.append(start)
                    continue
                raise RuntimeError(
                    "Cannot pose zero-length joint segment: {}".format(start)
                )
            _rotate_vector_to(start, (before.x, before.y, before.z), direction)
            rotated.append(start)
        return rotated, skipped

    spine_chain = _existing_slots(("Hips", "Spine", "Spine1", "Spine2", "Spine3"))
    neck_chain = _existing_slots(("Neck", "Neck1", "Head"))
    front_chains = [
        _existing_slots(("LeftArm", "LeftForeArm", "LeftHand")),
        _existing_slots(("RightArm", "RightForeArm", "RightHand")),
    ]
    hind_chains = {
        "l": _existing_slots(("LeftUpLeg", "LeftLeg", "LeftFoot", "LeftToeBase")),
        "r": _existing_slots(("RightUpLeg", "RightLeg", "RightFoot", "RightToeBase")),
    }
    modules_by_id = {
        str(module.get("id") or ""): module
        for module in (mapping or {}).get("modules") or []
    }
    hind_toe_chains = {}
    hind_contact_terminals = {}
    for side in ("l", "r"):
        toe_chains = list(
            (modules_by_id.get("hind_{}_limb".format(side)) or {}).get(
                "toe_chains"
            ) or []
        )
        hind_toe_chains[side] = [
            [joint for joint in chain if joint and cmds.objExists(joint)]
            for chain in toe_chains
        ]
        hind_toe_chains[side] = [
            chain for chain in hind_toe_chains[side] if chain
        ]
        hind_contact_terminals[side] = [
            chain[-1] for chain in hind_toe_chains[side]
        ]
    hind_tips = {
        side: (
            hind_contact_terminals[side][len(hind_contact_terminals[side]) // 2]
            if hind_contact_terminals[side]
            else setup_hik._toe_tip_from_chain(chain[-1], side) if chain else None
        )
        for side, chain in hind_chains.items()
    }
    complete_hind_chains = []
    for side, chain in hind_chains.items():
        central_toe_chain = (
            hind_toe_chains[side][len(hind_toe_chains[side]) // 2]
            if hind_toe_chains[side] else []
        )
        complete_hind_chains.append(chain + central_toe_chain)
    all_chains = [spine_chain, neck_chain] + front_chains + complete_hind_chains
    lengths_before = _segment_lengths(all_chains)
    pose_joints = list(dict.fromkeys(
        joint for chain in all_chains for joint in chain if joint
    ))
    channel_snapshot = setup_hik._capture_t_pose_authored_channels(pose_joints)
    scale_snapshot = {
        joint: tuple(cmds.getAttr(joint + ".scale")[0]) for joint in pose_joints
    }
    rotation_snapshot = {
        joint: tuple(cmds.getAttr(joint + ".rotate")[0]) for joint in pose_joints
    }
    hips = hik_slots.get("Hips")
    hips_translate_before = (
        tuple(cmds.getAttr(hips + ".translate")[0])
        if hips and cmds.objExists(hips) else None
    )
    editable = [(joint, "XYZ") for joint in pose_joints]
    setup_hik._require_editable_t_pose_channels(editable)

    rotated = []
    skipped_zero_length_spine_joints = []
    skipped_zero_length_neck_joints = []
    grounding = {}
    try:
        head_joint = neck_chain[-1] if len(neck_chain) >= 2 else None
        head_world_matrix = (
            cmds.xform(head_joint, query=True, worldSpace=True, matrix=True)
            if head_joint else None
        )
        if len(spine_chain) >= 2:
            spine_rotated, skipped_zero_length_spine_joints = _straighten_chain(
                spine_chain, (0.0, 1.0, 0.0), allow_zero_length=True
            )
            rotated.extend(spine_rotated)
        if len(neck_chain) >= 2:
            neck_rotated, skipped_zero_length_neck_joints = _straighten_chain(
                neck_chain, (0.0, 1.0, 0.0), allow_zero_length=True
            )
            rotated.extend(neck_rotated)
            if head_joint and head_world_matrix:
                _level_head_at_current_position(
                    head_joint, head_world_matrix
                )
                rotated.append(head_joint)

        left_arm = hik_slots["LeftArm"]
        right_arm = hik_slots["RightArm"]
        left_is_positive_x = _world_position(left_arm)[0] >= _world_position(right_arm)[0]
        left_direction = (1.0 if left_is_positive_x else -1.0, 0.0, 0.0)
        right_direction = (-left_direction[0], 0.0, 0.0)
        for chain, direction in zip(front_chains, (left_direction, right_direction)):
            if len(chain) >= 2:
                chain_rotated, _skipped = _straighten_chain(chain, direction)
                rotated.extend(chain_rotated)

        padded_hind_chains = {
            side: (chain + [None] * 5)[:5]
            for side, chain in hind_chains.items()
        }
        leg_report = setup_hik._prepare_legs_for_t_pose(
            padded_hind_chains, pelvis=hips
        )

        contact_slots = {
                "left": ("LeftFoot", "LeftToeBase"),
                "right": ("RightFoot", "RightToeBase"),
        }

        def _contact_heights():
            return {
                side: [
                    _world_position(hik_slots[slot])[1]
                    for slot in slots
                    if hik_slots.get(slot) and cmds.objExists(hik_slots[slot])
                ]
                for side, slots in contact_slots.items()
            }

        contacts_by_side = _contact_heights()
        if not all(contacts_by_side.values()):
            raise RuntimeError("No mapped hind-foot contact joints were available for grounding.")
        initial_side_contacts = {
            side: min(values) for side, values in contacts_by_side.items()
        }
        common_contact_target = min(initial_side_contacts.values())
        leveling = {}
        for side, chain_key in (("left", "l"), ("right", "r")):
            if initial_side_contacts[side] <= common_contact_target + 1.0e-8:
                continue
            thigh = hind_chains[chain_key][0]
            before_rotate = tuple(cmds.getAttr(thigh + ".rotate")[0])
            solved = setup_hik._sample_rotation_axis(
                thigh,
                "Z",
                lambda side=side: abs(
                    min(_contact_heights()[side]) - common_contact_target
                ),
                sample_range=20.0,
            )
            leveling[side] = {
                "thigh": _leaf(thigh),
                "rotate_z_before": before_rotate[2],
                "rotate_z_after": solved,
            }

        foot_flattening = {}
        for side, chain_key in (("left", "l"), ("right", "r")):
            chain = hind_chains[chain_key]
            paw = chain[3] if len(chain) > 3 else None
            tip = hind_tips[chain_key]
            central_toe_chain = (
                hind_toe_chains[chain_key][len(hind_toe_chains[chain_key]) // 2]
                if hind_toe_chains[chain_key] else []
            )
            toe_base = central_toe_chain[0] if central_toe_chain else None
            if not paw or not toe_base or not tip:
                foot_flattening[side] = {
                    "available": False,
                    "reason": "missing_paw_toe_base_or_toe_tip",
                }
                continue
            foot_report = setup_hik._flatten_foot_mesh_with_rotation(
                paw, toe_base, tip
            )
            if foot_report.get("available"):
                ankle_position = om.MVector(*_world_position(paw))
                tip_position = om.MVector(*_world_position(tip))
                foot_length = max((tip_position - ankle_position).length(), 1.0e-8)
                flat_tolerance = max(foot_length * 0.015, 0.1)
                contact_spread = float(foot_report.get("contact_spread", float("inf")))
                support_spread = float(foot_report.get("support_spread", float("inf")))
                foot_report.update({
                    "flat_tolerance": flat_tolerance,
                    "flat": (
                        contact_spread <= flat_tolerance
                        and support_spread <= flat_tolerance
                    ),
                })
                if not foot_report["flat"]:
                    raise RuntimeError(
                        "The {} hind paw could not establish a flat mesh contact "
                        "plane (contact spread {:.4f}, support spread {:.4f}). "
                        "Check the paw/toe mapping and skin influences.".format(
                            side, contact_spread, support_spread
                        )
                    )
            else:
                paw_position = om.MVector(*_world_position(paw))
                tip_position = om.MVector(*_world_position(tip))
                paw_to_tip = tip_position - paw_position
                segment_length = max(paw_to_tip.length(), 1.0e-8)
                horizontal = om.MVector(paw_to_tip.x, 0.0, paw_to_tip.z)
                if horizontal.length() <= 1.0e-8:
                    hock_position = om.MVector(*_world_position(chain[2]))
                    ankle_to_paw = paw_position - hock_position
                    horizontal = om.MVector(
                        ankle_to_paw.x, 0.0, ankle_to_paw.z
                    )
                if horizontal.length() <= 1.0e-8:
                    horizontal = om.MVector(0.0, 0.0, 1.0)
                _rotate_vector_to(
                    paw,
                    (paw_to_tip.x, paw_to_tip.y, paw_to_tip.z),
                    (horizontal.x, horizontal.y, horizontal.z),
                )
                terminal_contacts = list(hind_contact_terminals[chain_key])
                if not terminal_contacts:
                    descendants = cmds.listRelatives(
                        paw, allDescendents=True, type="joint", fullPath=True
                    ) or []
                    terminal_contacts = [
                        joint for joint in descendants
                        if (
                            "toe" in _leaf(joint).casefold()
                            and (
                                "tip" in _leaf(joint).casefold()
                                or "end" in _leaf(joint).casefold()
                            )
                            and "rfl" not in _leaf(joint).casefold()
                            and not (cmds.listRelatives(
                                joint,
                                children=True,
                                type="joint",
                                fullPath=True,
                            ) or [])
                        )
                    ]
                if tip not in terminal_contacts:
                    terminal_contacts.append(tip)

                def _terminal_contact_heights():
                    return {
                        _leaf(joint): _world_position(joint)[1]
                        for joint in terminal_contacts
                        if joint and cmds.objExists(joint)
                    }

                # The paw pivot is normally above the sole. Flatness is the
                # agreement between terminal toe contacts, not equality
                # between the paw pivot and a toe-tip pivot.
                for _iteration in range(2):
                    for axis in ("X", "Y", "Z"):
                        setup_hik._sample_rotation_axis(
                            paw,
                            axis,
                            lambda: (
                                max(_terminal_contact_heights().values())
                                - min(_terminal_contact_heights().values())
                            ),
                            sample_range=35.0,
                        )
                initial_terminal_heights = _terminal_contact_heights()
                target_contact_height = min(initial_terminal_heights.values())
                paw_path = (cmds.ls(paw, long=True) or [paw])[0]
                solved_branch_roots = []
                for terminal in terminal_contacts:
                    terminal_path = (cmds.ls(terminal, long=True) or [terminal])[0]
                    branch_root = terminal_path
                    parent = cmds.listRelatives(
                        branch_root, parent=True, type="joint", fullPath=True
                    ) or []
                    while parent and parent[0] != paw_path:
                        branch_root = parent[0]
                        parent = cmds.listRelatives(
                            branch_root,
                            parent=True,
                            type="joint",
                            fullPath=True,
                        ) or []
                    if not parent or branch_root == terminal_path:
                        continue
                    if branch_root not in rotation_snapshot:
                        setup_hik._require_editable_t_pose_channels([
                            (branch_root, "XYZ")
                        ])
                        rotation_snapshot[branch_root] = tuple(
                            cmds.getAttr(branch_root + ".rotate")[0]
                        )
                        scale_snapshot[branch_root] = tuple(
                            cmds.getAttr(branch_root + ".scale")[0]
                        )
                        channel_snapshot.update(
                            setup_hik._capture_t_pose_authored_channels([
                                branch_root
                            ])
                        )
                    root_position = om.MVector(*_world_position(branch_root))
                    terminal_position = om.MVector(*_world_position(terminal_path))
                    current_vector = terminal_position - root_position
                    branch_length = current_vector.length()
                    if branch_length <= 1.0e-8:
                        continue
                    desired_y = max(
                        -branch_length,
                        min(branch_length, target_contact_height - root_position.y),
                    )
                    horizontal_direction = om.MVector(
                        current_vector.x, 0.0, current_vector.z
                    )
                    if horizontal_direction.length() <= 1.0e-8:
                        horizontal_direction = om.MVector(horizontal)
                    horizontal_direction.normalize()
                    horizontal_length = max(
                        (branch_length * branch_length) - (desired_y * desired_y),
                        0.0,
                    ) ** 0.5
                    desired_vector = (
                        horizontal_direction * horizontal_length
                        + om.MVector(0.0, desired_y, 0.0)
                    )
                    _rotate_vector_to(
                        branch_root,
                        (current_vector.x, current_vector.y, current_vector.z),
                        (desired_vector.x, desired_vector.y, desired_vector.z),
                    )
                    solved_branch_roots.append(_leaf(branch_root))
                terminal_heights = _terminal_contact_heights()
                flat_error = (
                    max(terminal_heights.values()) - min(terminal_heights.values())
                    if terminal_heights else 0.0
                )
                foot_report.update({
                    "fallback": "world_space_paw_to_tip_plane",
                    "flat_error": flat_error,
                    "flat_tolerance": max(segment_length * 0.02, 1.0e-4),
                    "contact_heights": terminal_heights,
                    "terminal_contacts": sorted(terminal_heights),
                    "solved_toe_branch_roots": sorted(set(solved_branch_roots)),
                })
                if flat_error > foot_report["flat_tolerance"]:
                    raise RuntimeError(
                        "The {} hind paw could not be flattened to the ground "
                        "plane after solving its toe branches (contact spread "
                        "{:.4f}, tolerance {:.4f}). Check its ToeBase/toe-tip "
                        "mapping.".format(
                            side, flat_error, foot_report["flat_tolerance"]
                        )
                    )
            foot_flattening[side] = {
                key: value for key, value in foot_report.items()
                if key != "_contact_regions"
            }
        contacts_by_side = _contact_heights()
        for side in ("left", "right"):
            contact_heights = foot_flattening[side].get("contact_heights") or {}
            finite_heights = [
                float(value) for value in contact_heights.values()
                if float(value) != float("inf")
            ]
            if finite_heights:
                contacts_by_side[side] = finite_heights
        contacts = [
            height for values in contacts_by_side.values() for height in values
        ]
        ground_before = min(contacts)
        hips_position = list(_world_position(hips))
        hips_position[1] -= ground_before
        cmds.xform(hips, worldSpace=True, translation=hips_position)
        side_contacts_after = {
            side: min(values) - ground_before
            for side, values in contacts_by_side.items()
        }
        contact_delta = abs(
            side_contacts_after["left"] - side_contacts_after["right"]
        )
        longest_hind_segment = max(
            (
                length for (start, _end), length in lengths_before.items()
                if start in hind_chains["l"] or start in hind_chains["r"]
            ),
            default=1.0,
        )
        contact_tolerance = max(longest_hind_segment * 0.02, 1.0e-4)
        if contact_delta > contact_tolerance:
            raise RuntimeError(
                "The mapped hind feet do not reach a shared ground plane "
                "(difference {:.4f}, tolerance {:.4f}). Check the HIK leg "
                "mapping or neutral leg pose and try again.".format(
                    contact_delta, contact_tolerance
                )
            )
        grounding = {
            "applied": True,
            "world_y_shift": -ground_before,
            "ground_height_before": ground_before,
            "ground_height_after": min(side_contacts_after.values()),
            "side_contact_heights": side_contacts_after,
            "left_right_contact_delta": contact_delta,
            "contact_tolerance": contact_tolerance,
            "both_feet_grounded": True,
            "leg_leveling": leveling,
            "foot_flattening": foot_flattening,
        }

        setup_hik._validate_t_pose_authored_channels(channel_snapshot, pelvis=hips)
        scale_changes = [
            joint for joint, expected in scale_snapshot.items()
            if any(abs(actual - wanted) > 1.0e-8 for actual, wanted in zip(
                tuple(cmds.getAttr(joint + ".scale")[0]), expected
            ))
        ]
        if scale_changes:
            raise RuntimeError(
                "Quadruped HIK pose changed joint scale: " + ", ".join(scale_changes)
            )
        lengths_after = _segment_lengths(all_chains)
        length_error = max(
            (abs(lengths_after[key] - value) for key, value in lengths_before.items()),
            default=0.0,
        )
        if length_error > 1.0e-5:
            raise RuntimeError(
                "Quadruped HIK pose changed a bone length by {:.6f}.".format(length_error)
            )
        upright_center_chains = (spine_chain, neck_chain)
        spine_vertical_error = max(
            (
                1.0 - abs(
                    segment.normal()
                    * om.MVector(0.0, 1.0, 0.0)
                )
                for center_chain in upright_center_chains
                for start, end in zip(center_chain, center_chain[1:])
                for segment in [
                    om.MVector(*_world_position(end)) - om.MVector(*_world_position(start))
                ]
                if segment.length() > 1.0e-8
            ),
            default=0.0,
        )
        front_horizontal_error = max(
            (
                abs(
                    (om.MVector(*_world_position(end)) - om.MVector(*_world_position(start))).normal().y
                )
                for chain in front_chains
                for start, end in zip(chain, chain[1:])
            ),
            default=0.0,
        )
        head_matrix_after = (
            cmds.xform(head_joint, query=True, worldSpace=True, matrix=True)
            if head_joint else None
        )
        head_level_error = (
            abs(float(head_matrix_after[1])) if head_matrix_after else 0.0
        )
        head_up_error = (
            1.0 - max(-1.0, min(1.0, float(head_matrix_after[5])))
            if head_matrix_after else 0.0
        )
        if (
            spine_vertical_error > 1.0e-4
            or front_horizontal_error > 1.0e-4
            or head_level_error > 1.0e-4
            or head_up_error > 1.0e-4
        ):
            raise RuntimeError(
                "Quadruped HIK pose did not meet its upright T-pose constraints "
                "(spine error {:.6f}, arm error {:.6f}, head level error "
                "{:.6f}, head up error {:.6f}).".format(
                    spine_vertical_error,
                    front_horizontal_error,
                    head_level_error,
                    head_up_error,
                )
            )
    except Exception:
        for joint, rotation in rotation_snapshot.items():
            if cmds.objExists(joint):
                cmds.setAttr(joint + ".rotate", *rotation)
        if hips_translate_before is not None and cmds.objExists(hips):
            cmds.setAttr(hips + ".translate", *hips_translate_before)
        raise

    report.update({
        "applied": True,
        "rotated_joints": [_leaf(joint) for joint in dict.fromkeys(rotated)],
        "spine_joints": [_leaf(joint) for joint in spine_chain],
        "neck_joints": [_leaf(joint) for joint in neck_chain],
        "skipped_zero_length_spine_joints": [
            _leaf(joint) for joint in skipped_zero_length_spine_joints
        ],
        "skipped_zero_length_neck_joints": [
            _leaf(joint) for joint in skipped_zero_length_neck_joints
        ],
        "front_directions": {
            "left": left_direction,
            "right": right_direction,
        },
        "legs": leg_report,
        "grounding": grounding,
        "maximum_segment_length_error": length_error,
        "maximum_spine_vertical_error": spine_vertical_error,
        "maximum_front_limb_horizontal_error": front_horizontal_error,
        "head_level_error": head_level_error,
        "head_up_error": head_up_error,
        "segment_lengths_preserved": True,
        "scale_preserved": True,
        "placement_channels_preserved": True,
    })
    return report
