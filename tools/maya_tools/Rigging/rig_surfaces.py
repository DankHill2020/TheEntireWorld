"""Create lofted joint surfaces and bind their skin and reference weights."""

import re
import os
import json
import maya.cmds as cmds
import maya.api.OpenMaya as om
import math

from .rig_stretch import _stretch_node_name as _node_token


def normalize(v):
    """
        Normalises a 3D vector.
    :param v: input 3D vector
    :return: list[float]
    """
    mag = math.sqrt(sum(x * x for x in v))
    return [x / mag for x in v] if mag else [0, 0, 0]


def cross(a, b):
    """
        Computes the cross product of two 3D vectors.
    :param a: first 3D vector
    :param b: second 3D vector
    :return: list[float]
    """
    return [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0]
    ]


def create_surface_from_joints_original(
        joint_chain,
        name="surface",
):
    """
        Stable surface builder using nurbsPlane + CV positioning.
    - Offsets using joint local Z axis
    - Supports closed loops
    - Creates follicles + follicle joints
    :param joint_chain: list of joints
    :param name: surface name
    :return: surface, follicle_joints
    """

    if len(joint_chain) < 2:
        raise ValueError("Need at least 2 joints to create a surface.")

    # Collect joint positions
    joint_positions = [cmds.xform(jnt, q=True, ws=True, t=True) for jnt in joint_chain]

    # Create a curve through the joint positions
    deg = 3 if len(joint_positions) >= 4 else 1
    curve = cmds.curve(p=joint_positions, degree=deg, name=name + "_crv")

    offset = 0.1
    # Preserve the established world-Y ribbon width for horizontal chains
    # (notably the working upper/lower arms), but remove the component that
    # runs along the chain. A thigh is nearly vertical, so an unprojected
    # world-Y offset lies along its length and produces a collapsed loft with
    # an unstable tangent frame. Fall back to world Z when that projection is
    # too small, yielding a real perpendicular ribbon width for the legs.
    chain_direction = om.MVector(
        joint_positions[-1][0] - joint_positions[0][0],
        joint_positions[-1][1] - joint_positions[0][1],
        joint_positions[-1][2] - joint_positions[0][2],
    )
    width_direction = om.MVector(0.0, 1.0, 0.0)
    if chain_direction.length() > 1.0e-8:
        chain_direction.normalize()
        width_direction -= chain_direction * (width_direction * chain_direction)
        if width_direction.length() <= 1.0e-6:
            width_direction = om.MVector(0.0, 0.0, 1.0)
            width_direction -= chain_direction * (width_direction * chain_direction)
        if width_direction.length() <= 1.0e-6:
            width_direction = om.MVector(1.0, 0.0, 0.0)
            width_direction -= chain_direction * (width_direction * chain_direction)
    if width_direction.length() <= 1.0e-8:
        width_direction = om.MVector(0.0, 1.0, 0.0)
    width_direction.normalize()
    width_offset = width_direction * offset

    curves_to_loft = [curve]
    for i in range(1, 2):
        dup_curve = cmds.duplicate(curve, name=f"{name}_crv_dup{i}")[0]
        cmds.move(
            width_offset.x * i,
            width_offset.y * i,
            width_offset.z * i,
            dup_curve,
            relative=True,
            worldSpace=True,
        )
        curves_to_loft.append(dup_curve)

    # Loft the curves to create a surface
    # The input curves are temporary, so bake the loft result instead of
    # leaving construction-history dependencies that are removed below.
    loft_surf = cmds.loft(curves_to_loft, ch=False, u=True, c=False, ar=True, d=deg, ss=1, rn=False, po=0, name=name)[0]

    # Delete the curves if you want to clean up
    cmds.delete(curves_to_loft)

    # ``cmds.loft`` returns the surface transform.  Surface attributes such as
    # ``local`` and ``minValueU`` live on its nurbsSurface shape; addressing
    # them through the transform is not reliable and raises errors such as
    # ``No object matches name: mouth.local`` in Maya.
    loft_shapes = cmds.listRelatives(
        loft_surf,
        shapes=True,
        noIntermediate=True,
        fullPath=True,
    ) or []
    if not loft_shapes:
        raise RuntimeError("Loft surface {!r} has no nurbsSurface shape.".format(loft_surf))
    loft_shape = loft_shapes[0]

    min_u = cmds.getAttr(loft_shape + ".minValueU")
    max_u = cmds.getAttr(loft_shape + ".maxValueU")
    min_v = cmds.getAttr(loft_shape + ".minValueV")
    max_v = cmds.getAttr(loft_shape + ".maxValueV")

    follicle_joints = []

    for jnt in joint_chain:
        pos = cmds.xform(jnt, q=True, ws=True, t=True)

        cps = cmds.createNode("closestPointOnSurface")
        cmds.connectAttr(loft_shape + ".local", cps + ".inputSurface", f=True)
        cmds.setAttr(cps + ".inPosition", *pos)

        u_real = cmds.getAttr(cps + ".parameterU")
        v_real = cmds.getAttr(cps + ".parameterV")

        cmds.delete(cps)

        u_norm = (u_real - min_u) / (max_u - min_u)
        v_norm = (v_real - min_v) / (max_v - min_v)

        prefix = f"{name}_{_node_token(jnt)}"
        fol_shape = cmds.createNode("follicle", name=f"{prefix}_folShape")
        fol_tr = cmds.listRelatives(fol_shape, parent=True)[0]

        cmds.connectAttr(loft_shape + ".local", fol_shape + ".inputSurface", f=True)
        cmds.connectAttr(loft_shape + ".worldMatrix[0]", fol_shape + ".inputWorldMatrix", f=True)

        cmds.setAttr(fol_shape + ".parameterU", u_norm)
        cmds.setAttr(fol_shape + ".parameterV", v_norm)

        cmds.connectAttr(fol_shape + ".outTranslate", fol_tr + ".translate", f=True)
        cmds.connectAttr(fol_shape + ".outRotate", fol_tr + ".rotate", f=True)

        cmds.select(clear=True)
        fol_joint = cmds.joint(name=f"{prefix}_folJoint")
        cmds.delete(cmds.parentConstraint(fol_tr, fol_joint, mo=False))
        cmds.parent(fol_joint, fol_tr, absolute=True)

        follicle_joints.append(fol_joint)

    return loft_surf, follicle_joints


def create_loft_surface_with_follicle_joints(joint_chain, name="surface", offset=0.5):
    """
        Create a lofted surface along a joint chain.
    Creates:
      - Lofted NURBS surface
      - Follicles attached to the surface
      - Follicle joints parented to the follicles (to drive controls)
    :param joint_chain: list of joints
    :param name: surface name
    :param offset: offset of curves
    :return:       loft_surf: name of the lofted NURBS surface
      follicle_joints: list of joints aligned to the follicles
    """
    forward_points = []
    backward_points = []

    # Build offset points
    for jnt in joint_chain:
        pos = cmds.xform(jnt, q=True, ws=True, t=True)
        forward_points.append([pos[0], pos[1], pos[2] + offset])
        backward_points.append([pos[0], pos[1], pos[2] - offset])

    # Create forward/backward curves
    fwd_crv = cmds.curve(p=forward_points, degree=1, name=f"{name}_fwd_crv")
    bwd_crv = cmds.curve(p=backward_points, degree=1, name=f"{name}_bwd_crv")

    # Loft surface
    deg = 3 if len(joint_chain) >= 4 else 1
    loft_surf = cmds.loft(fwd_crv, bwd_crv, ch=False, u=True, c=False, ar=True, d=deg, ss=1, name=f"{name}_surf")[0]

    # Optional: delete curves
    cmds.delete(fwd_crv, bwd_crv)

    loft_shapes = cmds.listRelatives(
        loft_surf,
        shapes=True,
        noIntermediate=True,
        fullPath=True,
    ) or []
    if not loft_shapes:
        raise RuntimeError("Loft surface {!r} has no nurbsSurface shape.".format(loft_surf))
    loft_shape = loft_shapes[0]

    # Surface param ranges
    min_u = cmds.getAttr(loft_shape + ".minValueU")
    max_u = cmds.getAttr(loft_shape + ".maxValueU")
    min_v = cmds.getAttr(loft_shape + ".minValueV")
    max_v = cmds.getAttr(loft_shape + ".maxValueV")

    follicle_joints = []

    for jnt in joint_chain:
        pos = cmds.xform(jnt, q=True, ws=True, t=True)

        cps = cmds.createNode("closestPointOnSurface")
        cmds.connectAttr(loft_shape + ".local", cps + ".inputSurface")
        cmds.setAttr(cps + ".inPosition", pos[0], pos[1], pos[2])
        u_real = cmds.getAttr(cps + ".parameterU")
        v_real = cmds.getAttr(cps + ".parameterV")
        cmds.delete(cps)

        # Normalize UV
        u_norm = (u_real - min_u) / (max_u - min_u)
        v_norm = (v_real - min_v) / (max_v - min_v)

        # Create follicle shape & transform
        prefix = f"{name}_{_node_token(jnt)}"
        fol_shape = cmds.createNode("follicle", name=f"{prefix}_folShape")
        fol_tr = cmds.listRelatives(fol_shape, parent=True)[0]

        # Connect inputs & outputs
        cmds.connectAttr(loft_shape + ".local", fol_shape + ".inputSurface", f=True)
        cmds.connectAttr(loft_shape + ".worldMatrix[0]", fol_shape + ".inputWorldMatrix", f=True)
        cmds.setAttr(fol_shape + ".parameterU", u_norm)
        cmds.setAttr(fol_shape + ".parameterV", v_norm)
        cmds.connectAttr(fol_shape + ".outTranslate", fol_tr + ".translate", f=True)
        cmds.connectAttr(fol_shape + ".outRotate", fol_tr + ".rotate", f=True)

        # Create a follicle joint at the follicle transform
        cmds.select(clear=True)
        fol_joint = cmds.joint(name=f"{prefix}_folJoint")
        cmds.delete(cmds.parentConstraint(fol_tr, fol_joint, mo=False))
        cmds.parent(fol_joint, fol_tr, absolute=True)

        follicle_joints.append(fol_joint)

    return loft_surf, follicle_joints


def _compensate_twist_control_pad_volume_scale(ctrl_pad, parent_driver):
    """Keep twist control pads at a stable world size under limb volume scale."""
    if not ctrl_pad or not parent_driver or not cmds.objExists(ctrl_pad) or not cmds.objExists(parent_driver):
        return None
    pad_parent = cmds.listRelatives(ctrl_pad, parent=True, fullPath=True) or []
    driver_matches = cmds.ls(parent_driver, long=True) or []
    if not pad_parent or len(driver_matches) != 1 or pad_parent[0] != driver_matches[0]:
        return None

    scale_node = cmds.createNode(
        "multiplyDivide",
        name=ctrl_pad.split("|")[-1] + "_volumeScaleComp_md",
    )
    cmds.setAttr(scale_node + ".operation", 3)
    for index, axis in enumerate(("Y", "Z")):
        component = "X" if index == 0 else "Y"
        destination = ctrl_pad + ".scale" + axis
        existing_source = cmds.listConnections(destination, source=True, destination=False, plugs=True) or []
        if existing_source:
            cmds.delete(scale_node)
            raise RuntimeError(
                "Cannot volume-compensate twist control pad {!r}; {} already has input {}".format(
                    ctrl_pad, destination, existing_source[0],
                )
            )
        cmds.connectAttr(parent_driver + ".scale" + axis, scale_node + ".input1" + component, force=True)
        cmds.setAttr(scale_node + ".input2" + component, -1.0)
        cmds.connectAttr(scale_node + ".output" + component, destination, force=True)
    return scale_node

def _bind_surface_to_joints(surface, influences, **skin_options):
    """Bind a NURBS surface in place using an explicit transform DAG path."""
    surface_matches = cmds.ls(surface, long=True) or []
    if not surface_matches:
        raise RuntimeError(f"Surface does not exist: {surface}")
    surface = surface_matches[0]

    # Always parent the owning transform.  Passing a mesh/NURBS shape to
    # ``parent -world`` raises a generic Maya command error, which is easy to
    # hit when callers supply the result of a shape query.
    if cmds.nodeType(surface) in ("mesh", "nurbsSurface", "subdiv"):
        owners = cmds.listRelatives(surface, parent=True, fullPath=True) or []
        if not owners:
            raise RuntimeError(f"Surface shape has no transform: {surface}")
        surface = owners[0]

    bind_surface = (cmds.ls(surface, long=True) or [surface])[0]
    try:
        skin = cmds.skinCluster(*(list(influences) + [bind_surface]), **skin_options)[0]
    except RuntimeError as exc:
        raise RuntimeError(
            "Could not bind surface {!r} to drivers {}: {}".format(
                bind_surface,
                ", ".join(str(node) for node in influences),
                exc,
            )
        ) from exc
    return skin, (cmds.ls(bind_surface, long=True) or [bind_surface])[0]


def refresh_skin_bind_matrices_for_current_pose(influences):
    """Make the current rigged pose the skin rest pose for selected influences.

    Rig construction reparents and constrains the bind joints to their driver
    chains. Some production scenes also arrive with joints that have already
    been repositioned relative to their stored skin bind matrices. Refreshing
    only the selected influences at the completed setup pose prevents the
    newly built rig from changing the mesh in its default pose.
    """
    requested = set()
    for influence in influences or []:
        matches = cmds.ls(influence, long=True, type="joint") or []
        for match in matches:
            uuids = cmds.ls(match, uuid=True) or []
            if uuids:
                requested.add(uuids[0])
    if not requested:
        return []

    refreshed = []
    for skin in cmds.ls(type="skinCluster") or []:
        for index in cmds.getAttr(skin + ".matrix", multiIndices=True) or []:
            source_nodes = cmds.listConnections(
                "{}.matrix[{}]".format(skin, index),
                source=True,
                destination=False,
                type="joint",
            ) or []
            if not source_nodes:
                continue
            source = source_nodes[0]
            source_uuids = cmds.ls(source, uuid=True) or []
            if not source_uuids or source_uuids[0] not in requested:
                continue
            world_matrix = cmds.xform(
                source, query=True, worldSpace=True, matrix=True,
            )
            bind_pre_matrix = om.MMatrix(tuple(world_matrix)).inverse()
            cmds.setAttr(
                "{}.bindPreMatrix[{}]".format(skin, index),
                *tuple(bind_pre_matrix),
                type="matrix",
            )
            refreshed.append((skin, source))
    return refreshed


def _face_surface_weight_role(influence, region):
    """Normalize a surface driver name to the anatomical role in the template."""
    leaf = influence.rsplit("|", 1)[-1].rsplit(":", 1)[-1].lower()
    leaf = re.sub(r"_main$", "", leaf)
    if region == "mouth":
        if leaf in ("c_upper_lip", "c_lower_lip"):
            return leaf
        match = re.match(r"^([lr])_(upper|lower)_lip\d+$", leaf)
        if match:
            return "{}_{}_lip".format(match.group(1), match.group(2))
        match = re.match(r"^([lr])_lip_corner\d+$", leaf)
        if match:
            return "{}_lip_corner".format(match.group(1))
        return None

    leaf = re.sub(r"^[lr]_", "", leaf)
    return re.sub(r"\d+$", "", leaf)


def _apply_reference_face_surface_weights(skin, surface, region, side=None):
    """Apply the studio Lost Soul Kid mouth/eyelid CV weight profile by role."""
    if region not in ("mouth", "eyelid"):
        return {"applied": False, "reason": "unsupported_region"}
    template_path = os.path.join(
        os.path.dirname(__file__), "face_surface_weight_templates.json"
    )
    if not os.path.isfile(template_path):
        cmds.warning("Studio face-surface weight template is missing: " + template_path)
        return {"applied": False, "reason": "template_missing"}

    with open(template_path, "r", encoding="utf-8") as template_file:
        payload = json.load(template_file)
    profiles = payload.get("regions", {}).get(region, {})
    profile_name = "mouth" if region == "mouth" else "{}_eyelid".format(side or "l")
    profile = profiles.get(profile_name)
    if not profile:
        cmds.warning("No studio face-surface weight profile for {}".format(profile_name))
        return {"applied": False, "reason": "profile_missing"}

    shape = (cmds.listRelatives(
        surface, shapes=True, type="nurbsSurface", noIntermediate=True, fullPath=True
    ) or [None])[0]
    if not shape:
        return {"applied": False, "reason": "surface_shape_missing"}

    target_influences = cmds.skinCluster(skin, query=True, influence=True) or []
    target_by_role = {}
    for influence in target_influences:
        role = _face_surface_weight_role(influence, region)
        if role:
            if role in target_by_role:
                cmds.warning("Duplicate {} surface influence role {!r}; template skipped.".format(region, role))
                return {"applied": False, "reason": "duplicate_target_role"}
            target_by_role[role] = influence

    source_influences = profile.get("influences", [])
    source_by_role = {}
    for index, influence in enumerate(source_influences):
        role = _face_surface_weight_role(influence, region)
        if role:
            source_by_role[role] = index
    missing = sorted(set(source_by_role) - set(target_by_role))
    if missing:
        cmds.warning(
            "Face surface template does not match {} drivers; missing roles: {}".format(
                region, ", ".join(missing)
            )
        )
        return {"applied": False, "reason": "influence_roles_mismatch", "missing": missing}

    source_grid = profile.get("weights_v_u", [])
    source_v = len(source_grid)
    source_u = len(source_grid[0]) if source_v else 0
    target_u = int(cmds.getAttr(shape + ".spansU") + cmds.getAttr(shape + ".degreeU"))
    target_v = int(cmds.getAttr(shape + ".spansV") + cmds.getAttr(shape + ".degreeV"))
    if min(source_u, source_v, target_u, target_v) <= 0:
        return {"applied": False, "reason": "empty_cv_grid"}

    def _axis_sample(value, target_count, source_count):
        sample = (float(value) / max(target_count - 1, 1)) * (source_count - 1)
        low = int(math.floor(sample))
        high = min(low + 1, source_count - 1)
        return low, high, sample - low

    role_by_target_index = {
        index: _face_surface_weight_role(influence, region)
        for index, influence in enumerate(target_influences)
    }
    applied = 0
    for v in range(target_v):
        v0, v1, tv = _axis_sample(v, target_v, source_v)
        for u in range(target_u):
            u0, u1, tu = _axis_sample(u, target_u, source_u)
            weights_by_role = {}
            for role, source_index in source_by_role.items():
                a = source_grid[v0][u0][source_index]
                b = source_grid[v0][u1][source_index]
                c = source_grid[v1][u0][source_index]
                d = source_grid[v1][u1][source_index]
                value = (
                    a * (1.0 - tu) * (1.0 - tv)
                    + b * tu * (1.0 - tv)
                    + c * (1.0 - tu) * tv
                    + d * tu * tv
                )
                weights_by_role[role] = max(0.0, float(value))
            total = sum(weights_by_role.values())
            if total <= 1.0e-12:
                continue
            component = "{}.cv[{}][{}]".format(shape, u, v)
            transform_values = [
                (influence, weights_by_role[role_by_target_index[index]] / total)
                for index, influence in enumerate(target_influences)
                if role_by_target_index[index] in weights_by_role
            ]
            cmds.skinPercent(
                skin, component, transformValue=transform_values, normalize=True
            )
            applied += 1

    return {
        "applied": applied > 0,
        "components": applied,
        "profile": profile_name,
        "source_scene": payload.get("source_scene", ""),
        "source_cv_count": [source_u, source_v],
        "target_cv_count": [target_u, target_v],
    }
