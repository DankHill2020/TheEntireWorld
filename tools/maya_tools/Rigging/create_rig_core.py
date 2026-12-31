import re
import os
import json
import maya.cmds as cmds
import maya.api.OpenMaya as om
import math
from custom_qt import custom_widgets
from maya_tools.Rigging.mocap import setup_hik
from maya_tools.Rigging import enum_attrs
from tech_connector.services.dcc.rigging_workspace_service import twist_driver_contract
from maya_tools.Rigging import (
    control_shapes as _control_shapes,
    rig_connections as _rig_connections,
    rig_surfaces as _rig_surfaces,
    joint_mirroring as _joint_mirroring,
    rig_stretch as _rig_stretch,
    finger_curl as _finger_curl,
    twist_controls as _twist_controls,
    rig_reverse_foot as _rig_reverse_foot,
    rig_control_storage as _rig_control_storage,
    rig_space_switches as _rig_space_switches,
)

# Maya reloads these in dependency order before refreshing this module.
_RIG_MODULES = (
    _control_shapes,
    _rig_connections,
    _rig_stretch,
    _rig_surfaces,
    _joint_mirroring,
    _finger_curl,
    _twist_controls,
    _rig_reverse_foot,
    _rig_control_storage,
    _rig_space_switches,
)

from maya_tools.Rigging.control_shapes import (
    create_diamond_ctrl as create_diamond_ctrl,
    create_prism_ctrl as create_prism_ctrl,
    create_cube_ctrl as create_cube_ctrl,
    snap_ctrl_cvs_to_child as snap_ctrl_cvs_to_child,
    create_sphere_ctrl as create_sphere_ctrl,
    create_bi_arrow_ctrl as create_bi_arrow_ctrl,
    snap_to_joint_matrix as snap_to_joint_matrix,
    orient_control_pad_to_world_safely as orient_control_pad_to_world_safely,
    apply_side_color_override as apply_side_color_override,
    get_side_prefix as get_side_prefix,
    scale_ctrl_cvs_local as scale_ctrl_cvs_local,
    rotate_ctrl_cvs_object_x as rotate_ctrl_cvs_object_x,
    rotate_ctrl_cvs_object_z as rotate_ctrl_cvs_object_z,
    rotate_ctrl_cvs_object_y as rotate_ctrl_cvs_object_y,
    get_region_size_from_joints as get_region_size_from_joints,
    scale_ctrl_to_region as scale_ctrl_to_region,
    offset_pv_pad as offset_pv_pad,
    position_finger_pv_above_knuckle as position_finger_pv_above_knuckle,
)
from maya_tools.Rigging.rig_connections import (
    set_sdk as set_sdk,
    _connect_attr_once as _connect_attr_once,
    _clear_sdk_anim_curves as _clear_sdk_anim_curves,
)
from maya_tools.Rigging.rig_surfaces import (
    normalize as normalize,
    cross as cross,
    create_surface_from_joints_original as create_surface_from_joints_original,
    create_loft_surface_with_follicle_joints as create_loft_surface_with_follicle_joints,
    _compensate_twist_control_pad_volume_scale as _compensate_twist_control_pad_volume_scale,
    _bind_surface_to_joints as _bind_surface_to_joints,
    refresh_skin_bind_matrices_for_current_pose as refresh_skin_bind_matrices_for_current_pose,
    _face_surface_weight_role as _face_surface_weight_role,
    _apply_reference_face_surface_weights as _apply_reference_face_surface_weights,
)
from maya_tools.Rigging.joint_mirroring import (
    mirror_face_joints as mirror_face_joints,
    _swap_left_right_prefix as _swap_first_lr_character,
    _get_side_enum_map as _get_side_enum_map,
    _flip_joint_label_side as _flip_joint_label_side,
    _get_joint_hierarchy as _get_joint_hierarchy,
    mirror_joint_yz_behavior_with_label_flip as mirror_joint_yz_behavior_with_label_flip,
)
from maya_tools.Rigging.rig_stretch import (
    _stretch_node_name as _stretch_node_token,
    _ensure_stretch_attr as _ensure_stretch_attr,
    _create_volume_stretch_network as _create_volume_stretch_network,
    _joint_segment_axis as _joint_segment_axis,
    _isolate_joint_from_parent_volume_scale as _isolate_joint_from_parent_volume_scale,
    _drive_fleshy_twist_joints_volume_scale as _drive_fleshy_twist_joints_volume_scale,
    _create_stretch_ratio_network as _create_stretch_ratio_network,
    _create_distance_dimension as _create_distance_dimension,
    _ensure_distance_nodes_group as _ensure_distance_nodes_group,
    _curve_world_up_vector as _curve_world_up_vector,
    create_joints_along_curve as create_joints_along_curve,
    setup_spine_segment_stretch as setup_spine_segment_stretch,
    _drive_stretch_segments as _drive_stretch_segments,
    setup_ik_limb_stretch as setup_ik_limb_stretch,
)
from maya_tools.Rigging.finger_curl import (
    _TEMPLATE_FINGER_CURL_Y as _TEMPLATE_FINGER_CURL_Y,
    _back_of_hand_direction as _hand_knuckle_dorsal_direction,
    _seed_finger_ik_preferred_angles as _seed_finger_ik_preferred_angles,
    _connect_ik_finger_channels_to_ctrl_pad as _connect_ik_finger_channels_to_ctrl_pad,
)
from maya_tools.Rigging.twist_controls import (
    setup_show_twist_ctrls as setup_show_twist_ctrls,
    _configure_twist_control_orientation_distribution as _configure_twist_control_orientation_distribution,
    create_twist_driver as create_twist_driver,
)
from maya_tools.Rigging.rig_reverse_foot import (
    normalize_rfl_joint_suffixes as normalize_rfl_joint_suffixes,
    ensure_rfl_attrs as ensure_rfl_attrs,
    ensure_world_aligned_bank_sdk as ensure_world_aligned_bank_sdk,
    setup_rfl_sdks as setup_rfl_sdks,
    build_rfl_ik_and_constraints as build_rfl_ik_and_constraints,
)
from maya_tools.Rigging.rig_control_storage import (
    MODULE_STORE_NODE as MODULE_STORE_NODE,
    get_ctrl_shape_cvs as get_ctrl_shape_cvs,
    store_all_control_cv_positions as store_all_control_cv_positions,
    restore_all_control_cv_positions as restore_all_control_cv_positions,
)
from maya_tools.Rigging.rig_space_switches import (
    create_composite_space as create_composite_space,
    create_space_switch as create_space_switch,
    build_enum_names_for_space_targets as build_enum_names_for_space_targets,
    create_leg_space_switches as create_leg_space_switches,
    create_arm_space_switches as create_arm_space_switches,
    create_rig_space_switches as create_rig_space_switches,
)


GLOBAL_RIG_STORE = {}
RIG_BUILD_REVISION = "rig-arm-pose-targets-v79"


def _ensure_do_not_touch_group():
    """Resolve the rig's shared helper group without claiming it for a limb."""
    groups = cmds.ls("Do_Not_Touch", long=True, type="transform") or []
    if len(groups) > 1:
        raise ValueError("Ambiguous Do_Not_Touch groups: {}".format(groups))
    if groups:
        return groups[0]
    group = cmds.group(empty=True, name="Do_Not_Touch")
    cmds.setAttr(group + ".visibility", 0)
    return group


def _get_joint(body_joint_map, slot, default=None):

    """
        Gets joint.
    :param body_joint_map: mapping for body joint map
    :param slot: slot
    :param default: default
    :return: result
    """
    if not body_joint_map:
        return default
    val = body_joint_map.get(slot)
    if val is None:
        return default
    if isinstance(val, dict):
        jnt = val.get("joint")
        return jnt if jnt else default
    return val if val else default


def create_ik_fk_limb(sel, root_parent, *, module_prefix=None):
    """
        Creates an IK/FK limb from either:
      - 3 joints (arm)
      - 4+ joints (leg with extra joints)

    Behavior is determined by joint count. An optional module prefix
    isolates generated names and stretch dimensions from the main rig.
    :param sel: list of joints in the limb chain (top -> mid -> end -> optional extras)
    :param root_parent: transform to parent FK controls / IK controls under
    :return: {
        "fk_chain": fk_joints,
        "ik_chain": ik_joints,
        "driver_chain": driver_joints,
        "fk_controls": fk_ctrls,
        "ik_ctrl": ik_ctrl,
        "pv_ctrl": pv_ctrl,
        "ik_handle": ik_handle,
        "blend_constraints": blend_constraints
    }
    """

    joint_count = len(sel)
    ik_end_index = 2

    # Snapshot before constraints/IK solving touch the generated chains. The
    # stretch network must preserve this setup-pose chord (and therefore its
    # authored bend), not whatever pose the solver happens to report later.
    setup_positions = [
        cmds.xform(joint, query=True, worldSpace=True, translation=True)
        for joint in sel[:3]
    ]

    mid_joint = sel[1]
    end_joint = sel[ik_end_index]

    def limb_base(source):
        leaf = source.rsplit("|", 1)[-1].rsplit(":", 1)[-1].replace("_jnt", "")
        return re.sub(r"_(fk|ik|driver)$", "", leaf)

    def duplicate_exact_chain(source_chain, suffix):
        """Duplicate only the requested limb path, excluding twist branches."""
        target_names = [f"{module_prefix or ''}{limb_base(source)}_{suffix}" for source in source_chain]
        if len(set(target_names)) != len(target_names):
            raise ValueError(
                f"{suffix.upper()} limb chain produces duplicate joint names: {target_names}. "
                "Check the mapped limb path and twist branches."
            )

        for target_name in target_names:
            existing = cmds.ls(target_name, long=True, type="joint") or []
            if existing:
                if module_prefix:
                    raise ValueError(f"Generated limb name is in use: {target_name}")
                cmds.delete(existing)

        duplicated = []
        previous = None
        for source, target_name in zip(source_chain, target_names):
            duplicate = cmds.duplicate(source, parentOnly=True, name=target_name)[0]
            parent_target = previous or root_parent
            if parent_target and cmds.objExists(parent_target):
                current_parent = cmds.listRelatives(duplicate, parent=True, fullPath=True) or []
                target_matches = cmds.ls(parent_target, long=True) or [parent_target]
                if not current_parent or current_parent[0] != target_matches[0]:
                    duplicate = cmds.parent(duplicate, parent_target, absolute=True)[0]
            duplicate_matches = cmds.ls(duplicate, long=True, type="joint") or []
            if len(duplicate_matches) != 1:
                raise RuntimeError(
                    f"Could not uniquely resolve duplicated {suffix.upper()} joint {target_name}: "
                    f"{duplicate_matches}"
                )
            previous = duplicate_matches[0]
            duplicated.append(previous.rsplit("|", 1)[-1])
        return duplicated

    fk_joints = duplicate_exact_chain(sel, "fk")
    ik_joints = duplicate_exact_chain(sel, "ik")
    driver_joints = duplicate_exact_chain(sel, "driver")

    # duplicate(parentOnly=True) normally copies these values, but enforce the
    # placer-authored final-pose bend preference on every generated chain. This
    # also protects rebuilds from stale duplicate joints left by older rigs.
    for source, fk_joint, ik_joint, driver_joint in zip(
        sel, fk_joints, ik_joints, driver_joints
    ):
        for axis in "XYZ":
            source_plug = "{}.preferredAngle{}".format(source, axis)
            if not cmds.objExists(source_plug):
                continue
            value = cmds.getAttr(source_plug)
            for target in (fk_joint, ik_joint, driver_joint):
                target_plug = "{}.preferredAngle{}".format(target, axis)
                if cmds.objExists(target_plug):
                    cmds.setAttr(target_plug, value)

    # RP handles need an explicit preferred bend before creation.  Without
    # one Maya can solve a posed two-bone chain to full extension while it
    # initializes the handle, losing the setup bend before stretch is wired.
    # Derive the signed hinge angle from the source-pose segment directions
    # and express its axis in the middle joint's local frame.
    upper_vector = om.MVector(*setup_positions[1]) - om.MVector(*setup_positions[0])
    lower_vector = om.MVector(*setup_positions[2]) - om.MVector(*setup_positions[1])
    if upper_vector.length() > 1.0e-8 and lower_vector.length() > 1.0e-8:
        upper_direction = upper_vector.normal()
        lower_direction = lower_vector.normal()
        bend_axis_world = upper_direction ^ lower_direction
        bend_magnitude = bend_axis_world.length()
        if bend_magnitude > 1.0e-4:
            bend_axis_world.normalize()
            bend_angle = math.degrees(math.acos(max(
                -1.0,
                min(1.0, upper_direction * lower_direction),
            )))
            mid_matrix = cmds.xform(
                sel[1], query=True, worldSpace=True, matrix=True
            )
            local_world_axes = (
                om.MVector(*mid_matrix[0:3]),
                om.MVector(*mid_matrix[4:7]),
                om.MVector(*mid_matrix[8:11]),
            )
            bend_axis_index = max(
                range(3),
                key=lambda axis_index: abs(
                    local_world_axes[axis_index].normal() * bend_axis_world
                ),
            )
            bend_axis_name = "XYZ"[bend_axis_index]
            bend_sign = 1.0 if (
                local_world_axes[bend_axis_index].normal() * bend_axis_world
            ) >= 0.0 else -1.0
            for axis_name in "XYZ":
                preferred_plug = (
                    f"{ik_joints[1]}.preferredAngle{axis_name}"
                )
                if cmds.objExists(preferred_plug):
                    cmds.setAttr(
                        preferred_plug,
                        bend_sign * bend_angle if axis_name == bend_axis_name else 0.0,
                    )

    for chain_name, chain in (
        ("FK", fk_joints),
        ("IK", ik_joints),
        ("Driver", driver_joints),
    ):
        if len(chain) != joint_count:
            raise RuntimeError(
                "\n".join([
                    f"{chain_name} chain duplication failed.",
                    f"Expected {joint_count} joints but duplicated {len(chain)}.",
                    f"Input chain: {sel}",
                    f"Duplicated chain: {chain}",
                    "Verify the source limb is a contiguous joint hierarchy "
                    "(UpperArm -> LowerArm -> Hand) with no transform nodes inserted."
                ])
            )
    for jnt in fk_joints + ik_joints + driver_joints:
        if cmds.objExists(jnt) and cmds.nodeType(jnt) == "joint":
            cmds.setAttr(f"{jnt}.drawStyle", 2)

    # Each deforming segment must own its volume scale. Compensate every child
    # from its parent's transverse scale, including the knee; otherwise thigh
    # and knee volume factors multiply at the knee during build. This also
    # keeps the rigid ankle/foot from inheriting either segment's volume change.
    volume_scale_isolated_joints = []
    for chain in (sel, fk_joints, ik_joints, driver_joints):
        for joint in chain[1:]:
            if _isolate_joint_from_parent_volume_scale(joint):
                volume_scale_isolated_joints.append(joint)

    fk_ctrls = create_joint_controls(fk_joints, control_shape="cube", root_parent=root_parent)
    for i, jnt in enumerate(fk_joints):
        if joint_count > 3:
            if jnt != fk_joints[-1]:
                snap_ctrl_cvs_to_child(fk_ctrls[i]["ctrl"], fk_ctrls[i + 1]["pad"], flip_direction=False)
            else:
                cmds.delete(fk_ctrls[i]["pad"])
        else:
            if jnt != fk_joints[-1]:
                snap_ctrl_cvs_to_child(fk_ctrls[i]["ctrl"], fk_ctrls[i + 1]["pad"], flip_direction=True)
            else:
                scale_ctrl_cvs_local(fk_ctrls[i]["ctrl"], [1, 2.5, 2.5])

    ik_name = ik_joints[ik_end_index]
    if module_prefix:
        ik_name = f"{module_prefix}target"
    temp_grp = cmds.group(name=ik_name, em=True)

    # Create the IK control using your joint control system
    ik_ctrl_dict = create_joint_controls(
        [temp_grp],
        control_shape="cube",
        root_parent=root_parent if module_prefix else "origin_ctrl",
        sub_ctrls=False,
        keep_constraint=True
    )[0]

    cmds.delete(temp_grp)

    # IK controls are world-oriented: only their position follows the authored
    # end joint.  The wrist constraint below retains the bind-frame offset so
    # the pad and control can keep clean zero rotation channels.
    ik_end_position = cmds.xform(
        ik_joints[ik_end_index], query=True, worldSpace=True, translation=True
    )
    cmds.xform(
        ik_ctrl_dict["pad"],
        worldSpace=True,
        translation=ik_end_position,
        rotation=(0.0, 0.0, 0.0),
    )

    # Access control and pad if needed
    ik_ctrl = ik_ctrl_dict["ctrl"]
    scale_ctrl_to_region(ik_ctrl, ik_joints)
    is_leg = joint_count >= 4
    if is_leg:
        # The IK control's own scale is an intentional foot-size control,
        # separate from volumeStretch. Drive only the ankle/toe portion of
        # the IK duplicate chain; segmentScaleCompensate on those joints keeps
        # the thigh/knee volume compensation from accumulating into the foot.
        for joint in ik_joints[ik_end_index:]:
            for axis in "XYZ":
                _connect_attr_once(
                    f"{ik_ctrl}.scale{axis}",
                    f"{joint}.scale{axis}",
                    force=True,
                )
    pv_name = f"{module_prefix}pole" if module_prefix else f"{limb_base(mid_joint)}_pv"
    temp_grp = cmds.group(name=pv_name, em=True)

    # Create the control using your joint control system
    pv_ctrl_dict = create_joint_controls(
        [temp_grp],
        control_shape="sphere",
        root_parent=root_parent,
        sub_ctrls=False,
        keep_constraint=True
    )[0]

    # Delete the temporary group
    cmds.delete(temp_grp)

    # Snap the pad to the mid_joint just in case
    cmds.delete(cmds.pointConstraint(mid_joint, pv_ctrl_dict["pad"]))
    apply_side_color_override(pv_ctrl_dict["pad"])

    # Access control and pad if needed
    pv_ctrl = pv_ctrl_dict["ctrl"]
    pv_pad = pv_ctrl_dict["pad"]

    # Position the pole vector in the authored limb's bend plane before
    # creating/constraining the RP handle.  A fixed world-Z offset loses the
    # mirrored/anatomical plane and is the source of the build-time twist.
    start_pos = om.MVector(cmds.xform(sel[0], q=True, ws=True, t=True))
    mid_vector = om.MVector(cmds.xform(sel[1], q=True, ws=True, t=True))
    end_pos = om.MVector(cmds.xform(sel[ik_end_index], q=True, ws=True, t=True))
    # Keep the established 40-unit reach for production-scale characters,
    # but scale smaller rigs from their authored limb length. A fixed 40-unit
    # offset puts bird/prop PV controls far outside the useful viewport and
    # makes them awkward to select without improving the solve plane.
    limb_length = upper_vector.length() + lower_vector.length()
    pv_distance = min(40.0, max(limb_length, 1.0e-3))
    limb_line = end_pos - start_pos
    if limb_line.length() > 1.0e-8:
        projection = start_pos + limb_line * (
            ((mid_vector - start_pos) * limb_line) / (limb_line * limb_line)
        )
        pole_direction = mid_vector - projection
    else:
        pole_direction = om.MVector()
    # A T-pose arm is intentionally straight. Treat residual placement noise
    # relative to the limb length as straight instead of normalizing it into a
    # large, arbitrary PV offset. Both sides must use the same character-front
    # half-plane: mirrored local joint axes otherwise put one arm PV behind the
    # character and the other in front.
    # Sub-centimeter fitting noise on a roughly half-meter arm should not
    # dictate a pole plane. One percent still preserves intentional bends but
    # classifies an authored T-pose as straight.
    # A shallow knee bend still defines the leg's roll. A preferred-angle
    # fallback on that bend can rotate the ankle and toes out of plane.
    straight_tolerance = max(limb_line.length() * (1.0e-5 if is_leg else 1.0e-2), 1.0e-6)
    if pole_direction.length() <= straight_tolerance:
        # Derive a scene-independent bend plane from the authored preferred
        # angle instead of assuming that every character faces world -Z.  For
        # a local bend axis A and limb axis X, the elbow lies on X cross A in
        # the sign of the preferred rotation.
        limb_axis = limb_line.normal() if limb_line.length() > 1.0e-8 else om.MVector(1.0, 0.0, 0.0)
        preferred = []
        for axis in "XYZ":
            plug = f"{sel[1]}.preferredAngle{axis}"
            preferred.append(float(cmds.getAttr(plug)) if cmds.objExists(plug) else 0.0)
        dominant_index = max(range(3), key=lambda index: abs(preferred[index]))
        mid_matrix = cmds.xform(sel[1], query=True, worldSpace=True, matrix=True)
        world_axes = (
            om.MVector(*mid_matrix[0:3]),
            om.MVector(*mid_matrix[4:7]),
            om.MVector(*mid_matrix[8:11]),
        )
        bend_axis = world_axes[dominant_index]
        bend_sign = -1.0 if preferred[dominant_index] < 0.0 else 1.0
        pole_direction = (limb_axis ^ bend_axis) * bend_sign
        if pole_direction.length() <= 1.0e-8:
            # Last-resort perpendicular for skeletons without usable preferred
            # angles. This is deterministic but does not encode a facing axis.
            fallback_axis = om.MVector(0.0, 1.0, 0.0)
            pole_direction = limb_axis ^ fallback_axis
            if pole_direction.length() <= 1.0e-8:
                pole_direction = limb_axis ^ om.MVector(0.0, 0.0, 1.0)
        pole_direction.normalize()
    else:
        pole_direction.normalize()
    if not is_leg:
        # Wrist translations and hand jointOrient can add a vertical component
        # to an otherwise valid arm bend plane.  That places the PV above or
        # below the elbow and makes a neutral IK arm visibly hinge upward. Keep
        # arm PVs on the elbow-height plane while preserving their authored
        # front/back side.
        pole_direction.y = 0.0
        if pole_direction.length() <= 1.0e-8:
            mid_matrix = cmds.xform(sel[1], query=True, worldSpace=True, matrix=True)
            pole_direction = om.MVector(*mid_matrix[8:11])
            pole_direction.y = 0.0
        if pole_direction.length() <= 1.0e-8:
            pole_direction = om.MVector(0.0, 0.0, -1.0)
        pole_direction.normalize()
    # Place the pad from the closest point on the shoulder-to-wrist line, not
    # from the authored elbow itself.  Any small vertical elbow prebend would
    # otherwise become a permanent vertical PV bias.
    pole_origin = projection if limb_line.length() > 1.0e-8 else mid_vector
    pole_position = pole_origin + pole_direction * pv_distance
    cmds.xform(
        pv_pad,
        ws=True,
        t=(pole_position.x, pole_position.y, pole_position.z),
    )

    ik_handle, eff = cmds.ikHandle(
        n=f"{module_prefix}ikh" if module_prefix else f"{limb_base(sel[0])}_ikh",
        sj=ik_joints[0],
        ee=ik_joints[ik_end_index],
        sol="ikRPsolver",
        # The default snap can move a newly-created handle to Maya's transient
        # straightened endpoint.  Keep it at the authored setup-pose endpoint.
        shf=False,
    )
    cmds.parent(ik_handle, ik_ctrl)
    cmds.poleVectorConstraint(pv_ctrl, ik_handle)

    # Maya persists the global IK solver toggle between scenes and sessions.
    # A perfectly connected rig appears inert when that toggle (or the
    # handle-level blend) is off, so a rig build must establish both states.
    try:
        cmds.ikSystem(edit=True, solve=True)
    except Exception:
        pass
    if cmds.attributeQuery("ikBlend", node=ik_handle, exists=True):
        cmds.setAttr(f"{ik_handle}.ikBlend", 1.0)

    handle_parent = (cmds.listRelatives(ik_handle, parent=True, fullPath=False) or [None])[0]
    handle_parent_short = str(handle_parent or "").split("|")[-1].split(":")[-1]
    ik_ctrl_short = str(ik_ctrl or "").split("|")[-1].split(":")[-1]
    if handle_parent_short != ik_ctrl_short:
        ik_handle = cmds.parent(ik_handle, ik_ctrl)[0]

    # Keep the RP bend plane exactly on the pole vector. Solver twist rotates
    # that plane and makes an otherwise horizontal arm hinge upward. Bind/FK
    # frame agreement is handled below by maintained-offset pose targets, so
    # twisting the handle to match joint orientation is both redundant and
    # harmful to the elbow trajectory.
    matched_ik_twist = 0.0
    if cmds.attributeQuery("twist", node=ik_handle, exists=True):
        cmds.setAttr(ik_handle + ".twist", matched_ik_twist)



    if joint_count == 3:
        cmds.delete(cmds.orientConstraint(end_joint, ik_joints[ik_end_index], mo=False))
    wrist_con = cmds.orientConstraint(ik_ctrl, ik_joints[ik_end_index], mo=True)
    if len(ik_joints) > 3:
        cmds.delete(wrist_con)

    blend_constraints = []
    blend_point_constraints = []
    blend_scale_constraints = []
    ik_pose_targets = []
    # Isolated modules track all nodes they create for later removal. Keep
    # their targets with their measurements so they never own the shared group.
    measurements = None
    if module_prefix:
        measurements = cmds.group(empty=True, name=f"{module_prefix}measurements")
        cmds.setAttr(f"{measurements}.visibility", 0)
    if not is_leg:
        pose_parent = measurements or _ensure_do_not_touch_group()

    for i in range(joint_count):
        if is_leg:
            # The generated leg IK chain already agrees with the authored
            # bind matrices. A maintained-offset proxy double-transforms the
            # mirrored right knee/ankle in Maya even though both source
            # targets are correct, so blend legs directly from their IK joints.
            ik_driver_target = ik_joints[i]
        else:
            # Arm RP solving can have a bind-frame roll delta. Retain the
            # established proxy there so IK and FK agree at construction.
            pose_target_name = f"{ik_joints[i]}_poseTarget"
            if cmds.objExists(pose_target_name):
                if module_prefix:
                    raise ValueError(f"Generated pose target is in use: {pose_target_name}")
                cmds.delete(pose_target_name)
            ik_pose_target = cmds.createNode(
                "transform",
                name=pose_target_name,
                parent=pose_parent,
            )
            cmds.xform(
                ik_pose_target,
                worldSpace=True,
                matrix=cmds.xform(
                    driver_joints[i], query=True, worldSpace=True, matrix=True
                ),
            )
            cmds.parentConstraint(ik_joints[i], ik_pose_target, mo=True)
            ik_pose_targets.append(ik_pose_target)
            ik_driver_target = ik_pose_target

        orient_con = cmds.orientConstraint(
            fk_joints[i],
            ik_driver_target,
            driver_joints[i],
            mo=False,
            n=f"{driver_joints[i]}_orientConstraint"
        )[0]

        # Use Maya's shortest quaternion path for the FK/IK blend. The longest
        # path can invert mirrored right-thigh frames and move twist joints by
        # 180 degrees while the switch is still at its neutral IK value.
        cmds.setAttr(f"{orient_con}.interpType", 1)

        # Segment length is stored on the child joint's local translation.
        # Orientation/scale blending alone leaves the driver chain at its rest
        # length even when the IK chain stretches correctly. Blend world
        # positions as well so the translated IK mid/end joints reach the
        # driver and, in turn, the original bind chain.
        point_con = cmds.pointConstraint(
            fk_joints[i],
            ik_driver_target,
            driver_joints[i],
            mo=False,
            n=f"{driver_joints[i]}_pointConstraint",
        )[0]

        blend_constraints.append(orient_con)
        blend_point_constraints.append(point_con)

    for i in range(joint_count):
        cmds.parentConstraint(driver_joints[i], sel[i], mo=False)
        if i < ik_end_index or is_leg:
            for axis in "XYZ":
                _connect_attr_once(
                    f"{driver_joints[i]}.scale{axis}",
                    f"{sel[i]}.scale{axis}",
                    force=True,
                )
    hand_joint = driver_joints[ik_end_index].replace('_driver', '')

    switch_ctrl_name = f"{hand_joint}_switch_ctrl"

    if not cmds.objExists(switch_ctrl_name):
        temp_grp = cmds.group(name=f"{hand_joint}_switch", em=True)

        ikfk_ctrl = create_joint_controls(
            [temp_grp],
            control_shape="prism",
            root_parent=driver_joints[ik_end_index]
        )[0]
        switch_ctrl_name = ikfk_ctrl["ctrl"]
        apply_side_color_override(switch_ctrl_name)

        cmds.delete(temp_grp)

        cmds.delete(cmds.pointConstraint(driver_joints[ik_end_index], ikfk_ctrl["pad"]))
        side = fk_joints[0][0]
        if len(fk_joints) > 3:
            offset = -15 if side == "r" else 15
            cmds.move(offset, 0, 0, ikfk_ctrl["pad"], r=True)
        else:
            cmds.move(0, 0, -15, ikfk_ctrl["pad"], r=True)

    # add float attribute for blending
    if not cmds.attributeQuery("ikFkBlend", node=switch_ctrl_name, exists=True):
        cmds.addAttr(switch_ctrl_name, longName="ikFkBlend", attributeType="float", min=0, max=1, dv=1.0)
        cmds.setAttr(f"{switch_ctrl_name}.ikFkBlend", e=True, keyable=True)
    # IK is the studio default. The maintained-offset pose targets make the IK
    # and FK solutions agree at construction, so selecting IK here must not
    # alter the freshly built bind pose.
    cmds.setAttr(f"{switch_ctrl_name}.ikFkBlend", 1.0)

    scale_blend_nodes = []
    scale_blend_indices = (
        range(joint_count) if is_leg else range(ik_end_index)
    )
    for i in scale_blend_indices:
        for axis in "XYZ":
            blend = cmds.createNode(
                "blendColors",
                name=f"{driver_joints[i]}_scale{axis}_fkIk_blend",
            )
            _connect_attr_once(
                f"{ik_joints[i]}.scale{axis}", f"{blend}.color1R", force=True
            )
            _connect_attr_once(
                f"{fk_joints[i]}.scale{axis}", f"{blend}.color2R", force=True
            )
            _connect_attr_once(
                f"{switch_ctrl_name}.ikFkBlend", f"{blend}.blender", force=True
            )
            _connect_attr_once(
                f"{blend}.outputR", f"{driver_joints[i]}.scale{axis}", force=True
            )
            scale_blend_nodes.append(blend)

    # connect to all orient constraints
    for con in blend_constraints:
        weights = cmds.orientConstraint(con, q=True, weightAliasList=True)
        if weights and len(weights) >= 2:
            rev_node = cmds.createNode("reverse", n=f"{con}_rev")
            cmds.connectAttr(f"{switch_ctrl_name}.ikFkBlend", f"{rev_node}.inputX")
            cmds.connectAttr(f"{rev_node}.outputX", f"{con}.{weights[0]}", force=True)
            cmds.connectAttr(f"{switch_ctrl_name}.ikFkBlend", f"{con}.{weights[1]}", force=True)

    for con in blend_scale_constraints:
        weights = cmds.scaleConstraint(con, q=True, weightAliasList=True)
        if weights and len(weights) >= 2:
            rev_node = cmds.createNode("reverse", n=f"{con}_rev")
            cmds.connectAttr(f"{switch_ctrl_name}.ikFkBlend", f"{rev_node}.inputX")
            cmds.connectAttr(f"{rev_node}.outputX", f"{con}.{weights[0]}", force=True)
            cmds.connectAttr(f"{switch_ctrl_name}.ikFkBlend", f"{con}.{weights[1]}", force=True)

    for con in blend_point_constraints:
        weights = cmds.pointConstraint(con, q=True, weightAliasList=True)
        if weights and len(weights) >= 2:
            rev_node = cmds.createNode("reverse", n=f"{con}_rev")
            cmds.connectAttr(f"{switch_ctrl_name}.ikFkBlend", f"{rev_node}.inputX")
            cmds.connectAttr(f"{rev_node}.outputX", f"{con}.{weights[0]}", force=True)
            cmds.connectAttr(f"{switch_ctrl_name}.ikFkBlend", f"{con}.{weights[1]}", force=True)

    for ctrl_pad in [ik_ctrl_dict["pad"], pv_ctrl_dict["pad"]]:
        cmds.connectAttr(f"{switch_ctrl_name}.ikFkBlend", f"{ctrl_pad}.visibility")

    fk_ctrl_dict = fk_ctrls[0]
    fk_rev = cmds.createNode("reverse", n=f"{fk_ctrl_dict['ctrl']}_vis_rev")
    cmds.connectAttr(f"{switch_ctrl_name}.ikFkBlend", f"{fk_rev}.inputX")
    cmds.connectAttr(f"{fk_rev}.outputX", f"{fk_ctrl_dict['pad']}.visibility")

    stretch_data = setup_ik_limb_stretch(
        ik_joints,
        ik_ctrl,
        switch_ctrl_name,
        scale_reference=root_parent,
        setup_positions=setup_positions,
        distance_group=measurements,
    )
    segment_length_axes = [
        _joint_segment_axis(sel[index + 1])[0]
        for index in range(ik_end_index)
    ]
    stretch_data["twist_volume_scale_joints"] = _drive_fleshy_twist_joints_volume_scale(
        sel[:ik_end_index],
        segment_length_axes,
        stretch_data.get("volume_scale_outputs", []),
    )
    stretch_data["scale_blend_nodes"] = scale_blend_nodes
    stretch_data["scale_isolated_joints"] = list(
        dict.fromkeys(volume_scale_isolated_joints)
    )

    print("IK/FK limb created (joint-count driven).")

    return {
        "fk_chain": fk_joints,
        "ik_chain": ik_joints,
        "driver_chain": driver_joints,
        "fk_controls": fk_ctrls,
        "ik_ctrl": ik_ctrl,
        "pv_ctrl": pv_ctrl,
        "ik_handle": ik_handle,
        "matched_ik_twist": matched_ik_twist,
        "blend_constraints": blend_constraints,
        "blend_point_constraints": blend_point_constraints,
        "ik_pose_targets": ik_pose_targets,
        "switch_ctrl": switch_ctrl_name,
        "stretch": stretch_data,
    }


def get_nose_joints(face_joint_map=None):
    """
        Gets nose joints.
    :param face_joint_map: mapping for face joint map
    :return: result
    """
    nose_root = None

    if face_joint_map:
        nose_root = face_joint_map.get("NoseRoot", {}).get("joint")

    if not nose_root:
        nose_root = "nose_root"

    if not nose_root or not cmds.objExists(nose_root):
        return []

    nose_joints = [nose_root]

    children = cmds.listRelatives(
        nose_root,
        ad=True,
        type="joint",
        fullPath=False
    ) or []

    children.reverse()  # Maya returns deepest-first; restore parent-to-child-ish order

    for child in children:
        if child and cmds.objExists(child):
            nose_joints.append(child)

    return list(dict.fromkeys(nose_joints))


def find_ik_handle_constrained_by_ctrl(ctrl):
    """
        Finds the IK handle currently constrained by the given control.

    :param ctrl: actual ik ctrl
    :return: Returns the ikHandle or None.
    """

    constraints = cmds.listConnections(ctrl, type="parentConstraint") or []
    for c in constraints:
        driven = cmds.listConnections(c, d=True, s=False) or []
        for node in driven:
            if cmds.nodeType(node) == "ikHandle":
                return node
    return None


def _joint_control_base(joint):
    """Keep the namespace for a new control, never the source DAG hierarchy."""
    leaf = (joint or "").rsplit("|", 1)[-1]
    namespace, separator, name = leaf.rpartition(":")
    return namespace + separator + name.replace("_jnt", "")


def create_joint_controls(
        joint_list=None,
        control_shape="sphere",
        root_parent=None,
        sub_ctrls=False,
        keep_constraint=True,
        sub_ctrl_shape_rotation_x=0.0,
        sub_ctrl_shape_rotation_z=0.0,
):
    """
        Creates a control hierarchy for the joints
    :param joint_list: list of joints to create , accepts hierarchy or single item list
    :param control_shape: shape type, can be circle, diamond, prism, arrow, cube or sphere
    :param root_parent: what to parent hierarchy to
    :param sub_ctrls: do you want local sub controls
    :param keep_constraint: do you want to keep connected to the joint or just snapped to
    :param sub_ctrl_shape_rotation_x: local X rotation baked into sub-control CVs
    :param sub_ctrl_shape_rotation_z: local Z rotation baked into sub-control CVs
    :return: each ctrl gets added to a list of results, which then has a dict for each joint in the list
        results.append({
            "joint": jnt,
            "ctrl": ctrl,
            "sdk": sdk,
            "pad": pad,
            "sub_ctrl": sub_ctrl
        })
    """
    if not joint_list:
        joint_list = cmds.ls(sl=True, type="joint")
    if not joint_list:
        cmds.error("No joints provided.")

    results = []
    prev_ctrl = root_parent

    for jnt in joint_list:
        base = _joint_control_base(jnt)

        ctrl_name = f"{base}_ctrl"
        sdk_name = f"{base}_ctrl_sdk_pad"
        pad_name = f"{base}_ctrl_pad"

        if control_shape == "sphere":
            ctrl = create_sphere_ctrl(ctrl_name)
        elif control_shape == "cube":
            ctrl = create_cube_ctrl(ctrl_name, size=1.5)
        elif control_shape == "diamond":
            ctrl = create_diamond_ctrl(ctrl_name, size=1.0)
        elif control_shape == "prism":
            ctrl = create_prism_ctrl(ctrl_name, size=1.0)
        elif control_shape == "circle":
            ctrl = cmds.circle(n=ctrl_name, ch=False, normal=[1, 0, 0], radius=1.5)[0]
        elif control_shape == "circle_z":
            # Facial surface joints author local Z as the outward normal, so
            # this circle lies flat over the skin instead of turning edge-on.
            ctrl = cmds.circle(n=ctrl_name, ch=False, normal=[0, 0, 1], radius=1.5)[0]
        elif control_shape == "arrow":
            ctrl = create_bi_arrow_ctrl(ctrl_name)
        else:
            cmds.error(f"Unsupported shape: {control_shape}")
        # Shape constructors may return a root-level absolute DAG path. The
        # grouping below immediately changes that path, so retain the unique
        # short build name for all subsequent commands and returned metadata.
        ctrl = ctrl.rsplit("|", 1)[-1]
        apply_side_color_override(ctrl)

        sdk = cmds.group(ctrl, n=sdk_name)
        pad = cmds.group(sdk, n=pad_name)
        sdk = sdk.rsplit("|", 1)[-1]
        pad = pad.rsplit("|", 1)[-1]

        snap_to_joint_matrix(jnt, pad)

        if prev_ctrl:
            cmds.parent(pad, prev_ctrl)

        driver = ctrl
        sub_ctrl = None

        if sub_ctrls:
            sub_ctrl = create_bi_arrow_ctrl(f"{base}_sub_ctrl")
            sub_ctrl = sub_ctrl.rsplit("|", 1)[-1]
            scale_ctrl_cvs_local(sub_ctrl, [10, 20, 10])
            if abs(float(sub_ctrl_shape_rotation_x)) > 1.0e-8:
                # Bake the requested display plane into the curve before any
                # grouping, snapping, parenting, or constraints.  Doing this
                # here prevents later build paths from accidentally skipping
                # or undoing the spine sub-control shape orientation.
                rotate_ctrl_cvs_object_x(
                    sub_ctrl, float(sub_ctrl_shape_rotation_x)
                )
            if abs(float(sub_ctrl_shape_rotation_z)) > 1.0e-8:
                rotate_ctrl_cvs_object_z(
                    sub_ctrl, float(sub_ctrl_shape_rotation_z)
                )
            sub_sdk = cmds.group(sub_ctrl, n=f"{base}_sub_ctrl_sdk")
            sub_pad = cmds.group(sub_sdk, n=f"{base}_sub_ctrl_pad")
            sub_sdk = sub_sdk.rsplit("|", 1)[-1]
            sub_pad = sub_pad.rsplit("|", 1)[-1]

            snap_to_joint_matrix(jnt, sub_pad)
            cmds.parent(sub_pad, ctrl)
            apply_side_color_override(sub_ctrl)
            driver = sub_ctrl

            if not cmds.attributeQuery("ShowSubCtrl", node=ctrl, exists=True):
                cmds.addAttr(ctrl, ln="ShowSubCtrl", at="bool", k=True)

            _connect_attr_once(f"{ctrl}.ShowSubCtrl", f"{sub_pad}.visibility", force=True)

            cmds.setAttr(f"{ctrl}.ShowSubCtrl", 1)

        if keep_constraint:
            existing_cons = set()
            for ctype in ("parentConstraint", "scaleConstraint"):
                rel = cmds.listRelatives(jnt, type=ctype) or []
                conn = cmds.listConnections(jnt, type=ctype) or []
                existing_cons.update(rel)
                existing_cons.update(conn)
            if existing_cons:
                _safe_delete_nodes(list(existing_cons))
            cmds.parentConstraint(driver, jnt, mo=False)
            # A full-rig build can visit the same joint through more than one
            # module. Maya rejects a second scaleConstraint when an earlier
            # build step already connected one of the scale axes; preserve it.
            scale_inputs = {}
            for axis in "XYZ":
                scale_plug = "{0}.scale{1}".format(jnt, axis)
                if not cmds.objExists(scale_plug):
                    continue
                cmds.setAttr(scale_plug, lock=False, keyable=True)
                incoming = cmds.listConnections(
                    scale_plug,
                    source=True,
                    destination=False,
                    plugs=True,
                ) or []
                if incoming:
                    scale_inputs[axis] = incoming
            if scale_inputs:
                cmds.warning(
                    "Skipping duplicate scale constraint on {0}; existing scale "
                    "connections are preserved: {1}".format(jnt, scale_inputs)
                )
            else:
                cmds.scaleConstraint(driver, jnt, mo=False)
        results.append({
            "joint": jnt,
            "ctrl": ctrl,
            "sdk": sdk,
            "pad": pad,
            "sub_ctrl": sub_ctrl
        })

        prev_ctrl = ctrl

    return results


def setup_surface_rig(joint_chain, loft_name="eyelid", offset=0.5, region="eyelid", root_parent=None,
                      create_controls=True):
    """
        Sets up the eyelid rig:
      - Duplicates first joint to close the chain
      - Creates loft + follicles + follicle joints
      - Deletes temp joint
      - Creates controls and aims them at follicle joints
    :param joint_chain: list of joints
    :param loft_name: surface name
    :param offset: amount to offset
    :param region: region can be eyelid, mouth, or other(doesn't matter name)
    :param root_parent: what to parent system to
    :param create_controls: whether to create controls for each joint in the chain
    :return: dict mapping eyelid joints to their controls
    """

    closed_loop_region = region in ("eyelid", "mouth", "center_eyelid", "eyelid_center")
    temp_joint = None
    if closed_loop_region:
        temp_joint = cmds.duplicate(
            joint_chain[0], parentOnly=True, name=joint_chain[0].rsplit("|", 1)[-1] + "_temp"
        )[0]
        cmds.delete(cmds.parentConstraint(joint_chain[0], temp_joint))
        joint_chain = joint_chain + [temp_joint]
    loft_surf, follicle_joints = create_surface_from_joints_original(joint_chain, name=loft_name)

    # Maya may return an absolute DAG path (for example ``|mouth``). Grouping
    # reparents the surface and immediately invalidates that path, so reacquire
    # the current path before returning it to the skinning step.
    loft_leaf = loft_surf.rsplit("|", 1)[-1]
    group = cmds.group(loft_surf, n=loft_leaf + "_surface_grp")
    group = cmds.parent(group, _ensure_do_not_touch_group())[0]
    surface_children = cmds.listRelatives(
        group,
        children=True,
        type="transform",
        fullPath=True,
    ) or []
    loft_matches = [
        child for child in surface_children
        if cmds.listRelatives(child, shapes=True, type="nurbsSurface")
    ]
    if not loft_matches:
        raise RuntimeError(
            "Could not resolve loft surface {!r} after grouping it under Do_Not_Touch.".format(loft_leaf)
        )
    loft_surf = loft_matches[0]
    for fj in follicle_joints:
        parent = cmds.listRelatives(fj, p=1, ap=1)[0]
        cmds.parent(parent, group)
    if closed_loop_region:
        follicle_joints = follicle_joints[:-1]

    # Create controls and aim them at follicle joints
    joint_to_ctrl = {}
    if create_controls:
        for idx, joint in enumerate(joint_chain[:-1]):
            if region == "eyelid":
                ctrl_data = create_joint_controls(
                    joint_list=[cmds.listRelatives(joint, p=1)[0]],
                    control_shape="circle",
                    root_parent=root_parent,
                    sub_ctrls=False,
                    keep_constraint=True
                )
                ctrl_name = ctrl_data[0]['ctrl']
                ctrl_pad = ctrl_data[0]['pad']
                cmds.setAttr(ctrl_pad + ".visibility", 0)
                # Aim control pad at follicle joint
                aim = cmds.aimConstraint(
                    follicle_joints[idx],
                    ctrl_pad,
                    aimVector=(1, 0, 0),
                    upVector=(0, 1, 0),
                    worldUpType="objectrotation",
                    worldUpObject=root_parent,
                    worldUpVector=(0, -1, 0),
                    mo=True
                )

                # Delete other constraints on joint not part of this aim
                constraints = cmds.listRelatives(joint, type="constraint", allDescendents=False) or []
                for c in constraints:
                    if c not in aim:
                        cmds.delete(c)
            else:
                control_shape = "circle_z" if region == "brow" else "circle"
                local_root_parent = root_parent
                if region == "mouth":
                    if "upper" in joint.rsplit("|", 1)[-1]:
                        local_root_parent = root_parent or "head1_ctrl"
                    else:
                        local_root_parent = "jaw_ctrl" if cmds.objExists("jaw_ctrl") else (root_parent or "head1_ctrl")
                elif "twist" in region:
                    control_shape = "arrow"
                ctrl_data = create_joint_controls(
                    joint_list=[joint],
                    control_shape=control_shape,
                    root_parent=local_root_parent,
                    sub_ctrls=False,
                    # The follicle drives the control pad; the control must in
                    # turn remain constrained to the original bind joint.
                    keep_constraint=True
                )
                ctrl_name = ctrl_data[0]['ctrl']
                ctrl_pad = ctrl_data[0]['pad']
                if region in ("upperarm", "thigh"):
                    _compensate_twist_control_pad_volume_scale(ctrl_pad, root_parent)

                # The follicle joint carries both translation and the surface
                # tangent orientation. Drive the outer control pad directly;
                # the SDK pad remains a clean animator-offset layer.
                cmds.parentConstraint(follicle_joints[idx], ctrl_pad, mo=True)

            joint_to_ctrl[joint] = ctrl_name

            scale_ctrl_to_region(
                ctrl_name,
                follicle_joints,
                base_size=1.0,
                multiplier=1.0
            )
            if region == "brow":
                rotate_ctrl_cvs_object_y(ctrl_name, 90.0)
        if region not in ("eyelid", "mouth"):
            ctrl_data = create_joint_controls(
                joint_list=[joint_chain[-1]],
                control_shape="circle_z" if region == "brow" else "circle",
                root_parent=root_parent,
                sub_ctrls=False,
                keep_constraint=True
            )
            ctrl_name = ctrl_data[0]['ctrl']
            ctrl_pad = ctrl_data[0]['pad']
            if region in ("upperarm", "thigh"):
                _compensate_twist_control_pad_volume_scale(ctrl_pad, root_parent)
            cmds.parentConstraint(follicle_joints[-1], ctrl_pad, mo=True)
            joint_to_ctrl[joint_chain[-1]] = ctrl_name
            scale_ctrl_to_region(
                ctrl_name,
                follicle_joints,
                base_size=1.0,
                multiplier=1.0
            )
            if region == "brow":
                rotate_ctrl_cvs_object_y(ctrl_name, 90.0)

    # Clean up the temporary joint used for closed loops
    if temp_joint and cmds.objExists(temp_joint):
        try:
            cmds.delete(temp_joint)
        except Exception:
            pass

    return loft_surf, follicle_joints, joint_to_ctrl


def _group_center_surface_controls(loft_name, root_parent, driver_data, joint_to_ctrl):
    """Group centered main controls and share their scale with joint controls."""
    main_pads = []
    for data in driver_data.values():
        pad = data.get("pad") if isinstance(data, dict) else None
        if pad and cmds.objExists(pad) and pad not in main_pads:
            main_pads.append(pad)
    if not main_pads:
        return None

    group_name = f"{_stretch_node_token(loft_name)}_main_ctrls_grp"
    matches = cmds.ls(group_name, type="transform", long=True) or []
    created_group = not bool(matches)
    if matches:
        main_group = matches[0]
    elif root_parent and cmds.objExists(root_parent):
        main_group = cmds.group(empty=True, name=group_name, parent=root_parent)
    else:
        main_group = cmds.group(empty=True, name=group_name)

    main_group = (cmds.ls(main_group, long=True) or [main_group])[0]
    if created_group:
        positions = [cmds.xform(pad, query=True, worldSpace=True, translation=True) for pad in main_pads]
        center = [sum(position[axis] for position in positions) / len(positions) for axis in range(3)]
        cmds.xform(main_group, worldSpace=True, translation=center)
    for pad in main_pads:
        pad_long = (cmds.ls(pad, long=True) or [pad])[0]
        current_parent = cmds.listRelatives(pad_long, parent=True, fullPath=True) or []
        if not current_parent or current_parent[0] != main_group:
            cmds.parent(pad_long, main_group, absolute=True)

    for ctrl in joint_to_ctrl.values():
        if not ctrl or not cmds.objExists(ctrl):
            continue
        sdk = cmds.listRelatives(ctrl, parent=True, fullPath=True) or []
        pads = cmds.listRelatives(sdk[0], parent=True, fullPath=True) if sdk else []
        if not pads:
            continue
        pad = pads[0]
        for axis in "XYZ":
            _connect_attr_once(
                f"{main_group}.scale{axis}",
                f"{pad}.scale{axis}",
                force=True,
            )
    return main_group


def setup_surface_rig_with_drivers(
        joint_list,
        loft_name="eyelid",
        offset=0.5,
        driver_follicle_indices=None,
        side="r",
        region="eyelid",
        root_parent=None,
        face_joint_map=None
):
    """
        Sets up a driver based surface rig (great for Mouth and eyelid setups)
    :param joint_list: list of joints
    :param loft_name: surface name
    :param offset: amount to offset curves to loft from joints
    :param driver_follicle_indices: mapping indices; if None, they are auto-detected
    :param side: right or left
    :param region: mouth, eyelid, or other
    :param root_parent: what to parent system to
    :param face_joint_map: dictionary containing face mapping data
    :return: tuple
    """
    N = len(joint_list)
    region = str(region or "other").lower()
    side = str(side or "c").lower()
    centered_eyelid = region in ("center_eyelid", "eyelid_center") or (
        region == "eyelid" and side in ("c", "center", "centre")
    )
    if centered_eyelid:
        region = "center_eyelid"
        side = "c"
    is_twist_surface = (
            "twist" in loft_name.lower()
            or "twist" in region.lower()
            or region.lower() in ("upperarm", "lowerarm", "thigh", "knee")
            or any("_twist" in str(j).rsplit("|", 1)[-1].lower() for j in joint_list)
    )
    if region == "center_eyelid":
        if driver_follicle_indices is None:
            default_indices = [0, 2, 5, 8, 10, 12, 15, 18]
            driver_follicle_indices = [
                int(round(idx * (N - 1) / 19.0)) for idx in default_indices
            ]
        driver_follicle_indices = list(dict.fromkeys(driver_follicle_indices))
        # A centered eyelid uses the closed-loop, direct-control layout used by
        # the mouth, but derives neutral c_ driver names from the selected
        # joints instead of inventing left/right eyelid semantics.
        driver_index_map = {
            idx: f"{_stretch_node_token(joint_list[idx])}_main"
            for idx in driver_follicle_indices
            if 0 <= idx < N
        }
    elif region == "eyelid":
        if driver_follicle_indices is None:
            default_indices = [0, 3, 6, 9, 12, 15, 18, 20]
            scaled_indices = [int(round(idx * (N - 1) / 20.0)) for idx in default_indices]
            driver_follicle_indices = scaled_indices

            driver_index_map = {
                scaled_indices[0]: side + "_inner_eyelid",
                scaled_indices[1]: side + "_upper_inner_eyelid",
                scaled_indices[2]: side + "_upper_eyelid",
                scaled_indices[3]: side + "_upper_outer_eyelid",
                scaled_indices[4]: side + "_outer_eyelid",
                scaled_indices[5]: side + "_lower_outer_eyelid",
                scaled_indices[6]: side + "_lower_eyelid",
                scaled_indices[7]: side + "_lower_inner_eyelid",
            }
        else:
            driver_index_map = {
                0: side + "_inner_eyelid",
                3: side + "_upper_inner_eyelid",
                6: side + "_upper_eyelid",
                9: side + "_upper_outer_eyelid",
                12: side + "_outer_eyelid",
                15: side + "_lower_outer_eyelid",
                18: side + "_lower_eyelid",
                20: side + "_lower_inner_eyelid",
            }
    elif region == "mouth":
        c_up = "c_upper_lip"
        c_lo = "c_lower_lip"
        l_co = "l_lip_corner1"
        r_co = "r_lip_corner1"

        if face_joint_map:
            c_up = face_joint_map.get("UpperLipCenter", {}).get("joint") or c_up
            c_lo = face_joint_map.get("LowerLipCenter", {}).get("joint") or c_lo
            l_co = face_joint_map.get("LeftLipCorner", {}).get("joint") or l_co
            r_co = face_joint_map.get("RightLipCorner", {}).get("joint") or r_co

        def lip_name(idx, default_base):
            """
                Lip name.
            :param idx: idx
            :param default_base: default base
            :return: result
            """
            if idx < len(joint_list) and joint_list[idx]:
                return joint_list[idx] + "_main"
            return default_base

        if driver_follicle_indices is None:
            default_indices = [0, 2, 5, 8, 10, 12, 15, 18]
            scaled_indices = [int(round(idx * (N - 1) / 19.0)) for idx in default_indices]
            driver_follicle_indices = scaled_indices

            driver_index_map = {
                scaled_indices[0]: f"{c_up}_main",
                scaled_indices[1]: lip_name(scaled_indices[1], "r_upper_lip_main"),
                scaled_indices[2]: f"{r_co}_main",
                scaled_indices[3]: lip_name(scaled_indices[3], "r_lower_lip_main"),
                scaled_indices[4]: f"{c_lo}_main",
                scaled_indices[5]: lip_name(scaled_indices[5], "l_lower_lip_main"),
                scaled_indices[6]: f"{l_co}_main",
                scaled_indices[7]: lip_name(scaled_indices[7], "l_upper_lip_main"),
            }
        else:
            driver_index_map = {
                0: f"{c_up}_main",
                2: lip_name(2, "r_upper_lip_main"),
                5: f"{r_co}_main",
                8: lip_name(8, "r_lower_lip_main"),
                10: f"{c_lo}_main",
                12: lip_name(12, "l_lower_lip_main"),
                15: f"{l_co}_main",
                18: lip_name(18, "l_upper_lip_main"),
            }
    else:
        if driver_follicle_indices is None:
            if is_twist_surface:
                driver_follicle_indices = []
            else:
                driver_follicle_indices = list(range(len(joint_list)))
        driver_index_map = {
            i: f"{joint_list[i]}_driver" if is_twist_surface else joint_list[i] + "_main"
            for i in range(len(joint_list))
        }

    loft_surf, follicle_joints, joint_to_ctrl = setup_surface_rig(
        joint_list,
        loft_name=loft_name,
        offset=offset,
        region=region,
        root_parent=root_parent
    )

    driver_joints = []
    driver_data = {}

    if not driver_follicle_indices:
        driver_name = joint_list[0].rsplit("|", 1)[-1].rsplit(":", 1)[-1]
        if "1_twist" in driver_name:
            driver_bone = driver_name.split("1_twist")[0] + "_driver"
        elif "_twist" in driver_name:
            driver_bone = driver_name.split("_twist")[0] + "_driver"
        else:
            driver_bone = driver_name + "_driver"

        child_bone = cmds.listRelatives(driver_bone, c=1)[0]
        parent_transform = cmds.listRelatives(driver_bone, p=1)[0]
        twist_bone = create_twist_driver(
            driver_bone,
            child_bone,
            parent_transform,
            loft_surf,
        )
        if region in ("upperarm", "thigh"):
            _configure_twist_control_orientation_distribution(
                joint_list,
                follicle_joints,
                joint_to_ctrl,
                neutral_frame=twist_bone,
                full_twist_frame=driver_bone,
            )
        return loft_surf, follicle_joints, joint_to_ctrl, {}

    for idx in driver_follicle_indices:
        if idx not in driver_index_map:
            cmds.warning(f"Index {idx} not defined in driver_index_map — skipping")
            continue

        if idx >= len(follicle_joints):
            cmds.warning(f"Index {idx} is out of range for follicle_joints — skipping")
            continue
        base_joint = joint_list[idx]
        semantic = driver_index_map[idx]
        # Keep the mapped path as the lookup key, but Maya node names cannot
        # contain DAG separators. Duplicate the exact source joint below.
        driver_name = semantic.rsplit("|", 1)[-1]

        # Duplicate follicle joint
        driver_joint = cmds.duplicate(
            base_joint,
            parentOnly=True,
            name=driver_name
        )[0]

        # Duplicate preserves the source joint's parent. Detach only when it
        # actually has one; ``parent -world`` on an existing world child emits
        # the misleading "already a child" warning seen with baked path joints.
        if cmds.listRelatives(driver_joint, parent=True):
            driver_joint = cmds.parent(driver_joint, world=True, absolute=True)[0]

        control_shape = "circle_z" if region == "brow" else "circle"
        if region in ("mouth", "center_eyelid"):
            control_shape = "cube"

        # Create control
        ctrl_data = create_joint_controls(
            joint_list=[driver_joint],
            control_shape=control_shape,
            root_parent=root_parent,
            sub_ctrls=False,
            keep_constraint=False
        )

        ctrl = ctrl_data[0]["ctrl"]
        apply_side_color_override(ctrl)
        pad = ctrl_data[0]["pad"]
        current_parent = (cmds.listRelatives(driver_joint, parent=True, fullPath=True) or [None])[0]
        ctrl_long = (cmds.ls(ctrl, long=True) or [ctrl])[0]
        if current_parent != ctrl_long:
            cmds.parent(driver_joint, ctrl)
        driver_data[semantic] = {
            "joint": driver_joint,
            "ctrl": ctrl,
            "pad": pad
        }
        scale_ctrl_cvs_local(ctrl, [.5, .5, .5])
        driver_joints.append(driver_joint)

    if region == "center_eyelid":
        _group_center_surface_controls(
            loft_name,
            root_parent,
            driver_data,
            joint_to_ctrl,
        )

    if driver_joints:
        _skin, loft_surf = _bind_surface_to_joints(
            loft_surf,
            driver_joints,
            tsb=True,
            bindMethod=0,
            skinMethod=0,
            normalizeWeights=1,
        )
        if region in ("mouth", "eyelid"):
            _apply_reference_face_surface_weights(
                _skin, loft_surf, region, side=side
            )

    def constrain_pad(pad, driver_joints):
        """
            Constrain pad.
        :param pad: pad
        :param driver_joints: list of driver joints
        :return: result
        """
        constraint = cmds.parentConstraint(
            driver_joints,
            pad,
            mo=True
        )[0]

        cmds.setAttr(constraint + ".interpType", 2)
        return constraint

    if region == "eyelid":
        if side + "_upper_inner_eyelid" in driver_data:
            con = constrain_pad(
                driver_data[side + "_upper_inner_eyelid"]["pad"],
                [
                    driver_data[side + "_inner_eyelid"]["ctrl"],
                    driver_data[side + "_upper_eyelid"]["ctrl"],
                ]
            )
            weights = cmds.parentConstraint(con, q=True, wal=True)

            upper_w = [w for w in weights if "upper_eyelid" in w][0]
            inner_w = [w for w in weights if "inner_eyelid" in w][0]

            cmds.setAttr(f"{con}.{upper_w}", 0.55)
            cmds.setAttr(f"{con}.{inner_w}", 0.45)

        if side + "_upper_outer_eyelid" in driver_data:
            con = constrain_pad(
                driver_data[side + "_upper_outer_eyelid"]["pad"],
                [
                    driver_data[side + "_upper_eyelid"]["ctrl"],
                    driver_data[side + "_outer_eyelid"]["ctrl"],
                ]
            )
            weights = cmds.parentConstraint(con, q=True, wal=True)

            upper_w = [w for w in weights if "upper_eyelid" in w][0]
            outer_w = [w for w in weights if "outer_eyelid" in w][0]

            cmds.setAttr(f"{con}.{upper_w}", 0.65)
            cmds.setAttr(f"{con}.{outer_w}", 0.35)

        if side + "_lower_inner_eyelid" in driver_data:
            con = constrain_pad(
                driver_data[side + "_lower_inner_eyelid"]["pad"],
                [
                    driver_data[side + "_lower_eyelid"]["ctrl"],
                    driver_data[side + "_inner_eyelid"]["ctrl"],
                ]
            )

        if side + "_lower_outer_eyelid" in driver_data:
            con = constrain_pad(
                driver_data[side + "_lower_outer_eyelid"]["pad"],
                [
                    driver_data[side + "_lower_eyelid"]["ctrl"],
                    driver_data[side + "_outer_eyelid"]["ctrl"],
                ]
            )

    elif region == "mouth":
        c_up_main = f"{c_up}_main"
        c_lo_main = f"{c_lo}_main"
        l_co_main = f"{l_co}_main"
        r_co_main = f"{r_co}_main"

        r_up_main = lip_name(2, "r_upper_lip_main")
        r_lo_main = lip_name(8, "r_lower_lip_main")
        l_lo_main = lip_name(12, "l_lower_lip_main")
        l_up_main = lip_name(18, "l_upper_lip_main")

        for intermediate, center, corner, center_weight in (
            (r_up_main, c_up_main, r_co_main, 0.9),
            (l_up_main, c_up_main, l_co_main, 0.9),
            (r_lo_main, c_lo_main, r_co_main, 0.7),
            (l_lo_main, c_lo_main, l_co_main, 0.7),
        ):
            if intermediate not in driver_data:
                continue
            con = constrain_pad(
                driver_data[intermediate]["pad"],
                [driver_data[center]["ctrl"], driver_data[corner]["ctrl"]],
            )
            # Maya returns weight aliases in target order, without DAG paths.
            center_w, corner_w = cmds.parentConstraint(con, q=True, wal=True)
            cmds.setAttr(f"{con}.{center_w}", center_weight)
            cmds.setAttr(f"{con}.{corner_w}", 1.0 - center_weight)

        for joint, key in ((c_up, c_up_main), (c_lo, c_lo_main),
                           (l_co, l_co_main), (r_co, r_co_main)):
            ctrl = joint_to_ctrl.get(joint)
            if not ctrl:
                # Manual center/corner slots may use short names while Auto
                # Detect returns full paths for the same lip chain.
                paths = cmds.ls(joint, long=True, type="joint") or []
                if len(paths) == 1:
                    ctrl = next((value for source, value in joint_to_ctrl.items()
                                 if cmds.ls(source, long=True) == paths), None)
            if not ctrl or key not in driver_data:
                continue
            pad = ctrl + "_pad"
            cmds.parent(pad, driver_data[key]["ctrl"])
            # These four pads now inherit directly from their main controls.
            constraints = cmds.listRelatives(pad, type="parentConstraint", fullPath=True) or []
            if constraints:
                cmds.delete(constraints)

    return loft_surf, follicle_joints, joint_to_ctrl, driver_data


def constrain_controls_to_two_parents(
        controls,
        parent1,
        parent2,
        parent1_value=1.0,
        parent2_value=0.0,
        maintain_offset=True
):
    """
        Apply a parentConstraint to each control in the list using parent1 and parent2 as drivers.
    :param controls: Controls to constrain
    :param parent1: First parent/driver
    :param parent2: Second parent/driver
    :param parent1_value: Weight value for parent1
    :param parent2_value: Weight value for parent2
    :param maintain_offset: Whether to maintain offset
    :return: list[str]
    """

    if not controls:
        cmds.error("No controls were provided.")

    for node in [parent1, parent2]:
        if not cmds.objExists(node):
            cmds.error("Driver does not exist: {}".format(node))

    created_constraints = []

    for ctrl in controls:
        if not cmds.objExists(ctrl):
            cmds.warning("Skipping missing control: {}".format(ctrl))
            continue

        # Create parent constraint
        constraint = cmds.parentConstraint(
            parent1,
            parent2,
            ctrl,
            mo=maintain_offset
        )[0]

        if cmds.attributeQuery("interpType", node=constraint, exists=True):
            cmds.setAttr("{}.interpType".format(constraint), 2)

        # Set weight values
        weight_aliases = cmds.parentConstraint(constraint, q=True, weightAliasList=True) or []
        targets = cmds.parentConstraint(constraint, q=True, targetList=True) or []

        target_to_weight_attr = dict(zip(targets, weight_aliases))

        if parent1 in target_to_weight_attr:
            cmds.setAttr(
                "{}.{}".format(constraint, target_to_weight_attr[parent1]),
                parent1_value
            )

        if parent2 in target_to_weight_attr:
            cmds.setAttr(
                "{}.{}".format(constraint, target_to_weight_attr[parent2]),
                parent2_value
            )

        created_constraints.append(constraint)

    return created_constraints


def bake_joint_orient_to_rotate(joints=None):
    """
        Moves jointOrient values into rotate channels while preserving world-space pose.
    :param joints: list of joints to bake; all joints if None
    :return: None
    """

    if joints is None:
        joints = cmds.ls(type="joint")

    # Keep the orient and rotate edits together in Maya's undo queue.
    _zero_joint_orient_preserve_world(joints)

    cmds.select(joints)


def _zero_joint_orient_preserve_world(joints):
    """Bake jointOrient into rotate while keeping each joint's world matrix."""
    for joint in joints or []:
        if not joint or not cmds.objExists(joint) or cmds.nodeType(joint) != "joint":
            continue
        orient = cmds.getAttr(joint + ".jointOrient")[0]
        if max(abs(float(value)) for value in orient) <= 1.0e-8:
            continue
        world_matrix = cmds.xform(joint, query=True, worldSpace=True, matrix=True)
        cmds.setAttr(joint + ".jointOrient", 0.0, 0.0, 0.0)
        cmds.xform(joint, worldSpace=True, matrix=world_matrix)


def _setup_fk_finger_control_visibility(fingers):
    """Hide FK finger curve shapes behind a per-hand switch attribute.

    The IK controls are parented beneath parts of the FK hierarchy, so hiding
    FK transforms or pads would hide the IK controls as well.  Drive only the
    FK curve-shape visibility; descendants remain visible and usable.
    """
    controls_by_side = {}
    for rig_name, rig_data in (fingers or {}).items():
        side = rig_name.split("_", 1)[0]
        if side not in ("l", "r"):
            continue
        controls_by_side.setdefault(side, [])
        controls_by_side[side].extend(
            ctrl_info.get("ctrl")
            for ctrl_info in rig_data.get("fk_ctrls", [])
            if ctrl_info.get("ctrl")
        )

    visibility_attrs = {}
    for side, controls in controls_by_side.items():
        switch_ctrl = "{}_hand_switch_ctrl".format(side)
        if not cmds.objExists(switch_ctrl):
            continue

        attr_name = "showFkControls"
        if not cmds.attributeQuery(attr_name, node=switch_ctrl, exists=True):
            cmds.addAttr(
                switch_ctrl,
                longName=attr_name,
                niceName="Show FK Controls",
                attributeType="bool",
                defaultValue=False,
                keyable=True,
            )
        visibility_attr = "{}.{}".format(switch_ctrl, attr_name)
        cmds.setAttr(visibility_attr, keyable=True)

        for ctrl in dict.fromkeys(controls):
            if not cmds.objExists(ctrl):
                continue
            for shape in cmds.listRelatives(
                ctrl,
                shapes=True,
                noIntermediate=True,
                fullPath=True,
            ) or []:
                _connect_attr_once(
                    visibility_attr,
                    shape + ".visibility",
                    force=True,
                )
        visibility_attrs[side] = visibility_attr
    return visibility_attrs


def _parent_finger_ik_root(root, control):
    """Move the duplicate directly into its final space with replayable local channels."""
    world = om.MMatrix(cmds.xform(root, query=True, worldSpace=True, matrix=True))
    parent_world = om.MMatrix(cmds.xform(control, query=True, worldSpace=True, matrix=True))
    # An absolute joint reparent can recompute offsets against a temporarily
    # unevaluated parent on Redo. Record the intended local matrix explicitly.
    root = cmds.parent(root, control, relative=True)[0]
    cmds.xform(root, objectSpace=True, matrix=list(world * parent_world.inverse()))


def create_finger_rigs(finger_joints, hand_driver=None):
    """
        Creates IK driven FK system for finger joints
    :param finger_joints: finger joints
    :param hand_driver: parent transform/joint name to parent finger rigs under
    :return:
    """
    finger_names = ['thumb', 'index', 'middle', 'ring', 'pinky']
    fingers = {}

    def get_side_prefix(name):
        """
            gets prefix of ctrl
        :param name: ctrl name
        :return: l, r,or None
        """
        short = name.split("|")[-1]
        if short.startswith("l_"):
            return "l"
        if short.startswith("r_"):
            return "r"
        return None

    def rename_finger_chain_from_source(source_chain, dup_chain, suffix, side):
        """
            Rename finger chain from source.
        :param source_chain: source chain
        :param dup_chain: dup chain
        :param suffix: suffix
        :param side: side
        :return: result
        """
        new_chain = []

        dup_chain = dup_chain[:len(source_chain)]

        for i, (src, dup) in enumerate(zip(source_chain, dup_chain), start=1):
            src_short = src.split("|")[-1]

            base = src_short
            if side and src_short.startswith(f"{side}_"):
                base = src_short[len(side) + 1:]

            base = base.replace("_jnt", "")
            base = re.sub(r"_(fk|ik|driver)$", "", base)

            match = re.match(r"(.*?)(?:_(\d+))?$", base)
            if match:
                name_part = match.group(1)
                index_part = match.group(2) or str(i)
            else:
                name_part = base
                index_part = str(i)

            new_name = f"{side}_{name_part}_{index_part}_{suffix}".replace("__", "_")

            for existing in cmds.ls(new_name, long=True) or []:
                cmds.delete(existing)

            new_chain.append(cmds.rename(dup, new_name))

        return new_chain

    for finger in finger_names:
        fk_chain = [j for j in finger_joints if finger in j.lower()]
        fk_chain.reverse()
        if not fk_chain:
            continue

        side = get_side_prefix(fk_chain[0])

        actual_hand_driver = hand_driver if hand_driver else f"{side}_hand_driver"
        if not cmds.objExists(actual_hand_driver):
            if cmds.objExists(f"{side}_hand"):
                actual_hand_driver = f"{side}_hand"
            else:
                actual_hand_driver = None

        # The thumb is an opposable, non-planar chain. An RP solver and pole
        # vector manufacture a plane and can immediately pull it out of its
        # authored bind pose. Give it the expected three FK controls plus a
        # bend-plane-aware RP IK/PV setup, then prove the complete setup did
        # not move any deformation joint.
        if finger == "thumb":
            # HIK exposes only three thumb slots and may map its third slot to
            # the terminal thumb04 joint, skipping the actual thumb03 hinge.
            # Reconstruct the authoritative chain from the DAG, then create FK
            # controls for 01-03 while retaining 04 as the IK endpoint.
            def _thumb_index(joint):
                match = re.search(r"_(\d+)$", joint.split("|")[-1])
                return int(match.group(1)) if match else 999

            thumb_root = min(fk_chain, key=_thumb_index)
            thumb_deform_chain = [thumb_root]
            current_thumb = thumb_root
            while True:
                children = cmds.listRelatives(
                    current_thumb,
                    children=True,
                    type="joint",
                    fullPath=False,
                ) or []
                children = [
                    child for child in children
                    if "thumb" in child.lower()
                ]
                if not children:
                    break
                current_thumb = min(children, key=_thumb_index)
                thumb_deform_chain.append(current_thumb)
            if len(thumb_deform_chain) >= 2:
                fk_chain = thumb_deform_chain[:-1]

            bind_matrices = {
                joint: tuple(cmds.xform(
                    joint, query=True, worldSpace=True, matrix=True
                ))
                for joint in thumb_deform_chain
            }
            bind_pose_stages = {}

            def _record_thumb_bind_pose_stage(stage):
                measured = []
                for bind_joint, original_matrix in bind_matrices.items():
                    if not cmds.objExists(bind_joint):
                        continue
                    current_matrix = cmds.xform(
                        bind_joint,
                        query=True,
                        worldSpace=True,
                        matrix=True,
                    )
                    error = max(
                        abs(before - after)
                        for before, after in zip(original_matrix, current_matrix)
                    )
                    measured.append((error, bind_joint))
                if measured:
                    bind_pose_stages[stage] = max(measured)

            # Thumb01 is the metacarpal and remains FK controlled. The thumb
            # IK chain starts at thumb02, matching the other digits' split
            # between metacarpal FK and knuckle IK. Letting the RP solver own
            # thumb01 makes its root rotate to satisfy the pole vector, which
            # feeds back through the thumb01 control and shifts the bind chain.
            thumb_ik_source = thumb_deform_chain[1:]
            _ik_root, ik_chain = duplicate_static_hierarchy(
                thumb_ik_source, suffix="ik"
            )
            for ik_joint in ik_chain:
                cmds.setAttr(f"{ik_joint}.drawStyle", 2)
            _zero_joint_orient_preserve_world(ik_chain)

            fk_ctrls = create_joint_controls(
                fk_chain,
                control_shape="cube",
                root_parent=actual_hand_driver,
            )
            if ik_chain and fk_ctrls:
                _parent_finger_ik_root(ik_chain[0], fk_ctrls[0]["ctrl"])
            for index, joint in enumerate(fk_chain):
                if joint != fk_chain[-1]:
                    snap_ctrl_cvs_to_child(
                        fk_ctrls[index]["ctrl"], fk_chain[index + 1]
                    )
                else:
                    children = cmds.listRelatives(
                        joint, children=True, type="joint", fullPath=True
                    ) or []
                    if children:
                        snap_ctrl_cvs_to_child(
                            fk_ctrls[index]["ctrl"], children[0]
                        )
            _record_thumb_bind_pose_stage("after_fk_controls")
            # Thumb01 is the stable root of the IK chain; only downstream
            # knuckle controls are driven from the IK solution.

            # Keep the duplicated IK chain at the bind joint positions. Its
            # rotate channels are already world-pose-preserving after the
            # zero-JO pass; copying FK pad channels here mixes coordinate
            # spaces and shifts the thumb, especially on the mirrored side.
            ik_bind_positions = {
                joint: om.MVector(cmds.xform(
                    joint,
                    query=True,
                    worldSpace=True,
                    translation=True,
                ))
                for joint in ik_chain
            }
            ik_bind_rotations = {
                joint: tuple(
                    float(value) for value in cmds.getAttr(
                        joint + ".rotate"
                    )[0]
                )
                for joint in ik_chain
            }

            ik_handle, _effector = cmds.ikHandle(
                n=f"{side}_{finger}_ikh" if side else f"{finger}_ikh",
                sj=ik_chain[0],
                ee=ik_chain[-1],
                sol="ikRPsolver",
            )
            # RP handle creation can reauthor jointOrient; rebake it into rotate.
            _zero_joint_orient_preserve_world(ik_chain)
            # The handle must start on the bind tip. Maya's RP solver can
            # change the duplicate's endpoint as soon as the handle is
            # created, so explicitly target the source thumb tip before
            # building its control.
            bind_tip_position = cmds.xform(
                thumb_deform_chain[-1],
                query=True,
                worldSpace=True,
                translation=True,
            )
            cmds.xform(
                ik_handle,
                worldSpace=True,
                translation=bind_tip_position,
            )
            ik_ctrl_info = create_joint_controls(
                [ik_handle], control_shape="cube", keep_constraint=False
            )[0]
            # Thumb joints intentionally follow the modeled opposition plane,
            # but that makes their terminal orientation a poor animator frame.
            # Keep the IK control axes consistent across hands and independent
            # of the source thumb pose by authoring its pad in world axes.
            # Do this before parenting the handle so the alignment cannot alter
            # the solved IK chain or the deformation bind pose.
            cmds.xform(
                ik_ctrl_info["pad"],
                worldSpace=True,
                translation=bind_tip_position,
                rotation=(0.0, 0.0, 0.0),
            )
            # The control transform itself must sit at the terminal joint
            # pivot. create_joint_controls can leave a local control offset
            # when snapping a newly-created curve hierarchy to an IK handle;
            # zero it before parenting the handle so both the animator control
            # origin and the IK goal share the thumb tip pivot.
            cmds.setAttr(ik_ctrl_info["ctrl"] + ".translate", 0.0, 0.0, 0.0)
            cmds.setAttr(ik_ctrl_info["ctrl"] + ".rotate", 0.0, 0.0, 0.0)
            if fk_ctrls:
                cmds.parent(
                    ik_ctrl_info["pad"], fk_ctrls[0]["ctrl"], absolute=True
                )
            elif actual_hand_driver:
                cmds.parent(
                    ik_ctrl_info["pad"], actual_hand_driver, absolute=True
                )
            cmds.parent(ik_handle, ik_ctrl_info["ctrl"])

            # Drive the pole directly out of the second thumb bone.  Mirroring
            # reverses the authored outward local-Z sign: +Z is outward on the
            # left thumb and -Z is outward on the right.  Treating both hands
            # as -Z makes the left RP chain bend toward the palm.
            thumb_hinge_joint = (
                thumb_ik_source[1]
                if len(thumb_ik_source) > 1
                else thumb_ik_source[0]
            )
            thumb_hinge_position = om.MVector(cmds.xform(
                thumb_hinge_joint,
                query=True,
                worldSpace=True,
                translation=True,
            ))
            hinge_matrix = cmds.xform(
                thumb_hinge_joint, query=True, worldSpace=True, matrix=True
            )
            dorsal_direction = om.MVector(*hinge_matrix[8:11])
            if side == "r":
                dorsal_direction *= -1.0
            if dorsal_direction.length() <= 1.0e-8:
                raise RuntimeError(
                    "Could not resolve the second-bone outward axis for the {} thumb pole vector.".format(side)
                )
            dorsal_direction.normalize()

            # The animator control must come directly out of the knuckle—not
            # from a projection beside it—so the hinge is the explicit origin.
            pole_distance = 5.0
            pole_origin = thumb_hinge_position
            pole_position = pole_origin + dorsal_direction * pole_distance
            pole_offset = pole_position - pole_origin
            pv_dorsal_aligned = (
                pole_offset.length() > 1.0e-8
                and pole_offset.normal() * dorsal_direction >= 0.999
            )
            thumb_preferred_angles = _seed_finger_ik_preferred_angles(
                ik_chain,
                curl_degrees=9.0,
                target_joints=ik_chain[1:-1],
                pole_world_position=(
                    pole_position.x, pole_position.y, pole_position.z
                ),
                base_rotate_values=ik_bind_rotations,
            )

            pv_ctrl_info = create_joint_controls(
                [ik_chain[1] if len(ik_chain) > 1 else ik_chain[0]],
                control_shape="diamond",
                keep_constraint=False,
            )[0]
            cmds.xform(
                pv_ctrl_info["pad"],
                worldSpace=True,
                translation=(
                    pole_position.x, pole_position.y, pole_position.z
                ),
                rotation=(0.0, 0.0, 0.0),
            )
            if actual_hand_driver:
                cmds.parent(pv_ctrl_info["pad"], actual_hand_driver)
            pv_constraint = cmds.poleVectorConstraint(
                pv_ctrl_info["ctrl"], ik_handle
            )[0]
            # Leave RP twist at Maya's default (zero); the PV control and
            # preferred angles determine the bend without a side-specific roll.
            # Reapply after RP handle creation, which can reset preferred angles
            # while it authors the solver chain's joint state.
            preferred_angle_joints = ik_chain[1:-1]
            _seed_finger_ik_preferred_angles(
                ik_chain,
                curl_degrees=9.0,
                target_joints=ik_chain[1:-1],
                pole_world_position=(
                    pole_position.x, pole_position.y, pole_position.z
                ),
                preferred_angle_values=thumb_preferred_angles,
            )
            # The opposed thumb base remains a 3-axis joint, but its middle
            # knuckle is an anatomical hinge. Leaving that hinge at XYZ gives
            # the RP solver enough freedom to roll it off the authored plane
            # as the IK goal moves. Limit only the downstream bend joint to
            # the single local axis selected above.
            for hinge_joint in preferred_angle_joints:
                preferred = thumb_preferred_angles.get(hinge_joint) or ()
                if not preferred:
                    continue
                hinge_axis_index = max(
                    range(3), key=lambda index: abs(preferred[index])
                )
                if abs(preferred[hinge_axis_index]) <= 1.0e-6:
                    continue
                hinge_axis = "xyz"[hinge_axis_index]
                cmds.joint(
                    hinge_joint,
                    edit=True,
                    degreeOfFreedom=hinge_axis,
                )

            # Give the thumb PV the same IK/local/composite space behavior as
            # every other finger PV instead of leaving it directly parented.
            thumb_root_ctrl = (
                fk_ctrls[0]["ctrl"] if fk_ctrls else actual_hand_driver
            )
            finger_pv_space = create_composite_space(
                name=pv_ctrl_info["pad"] + "_space",
                parents=[ik_ctrl_info["ctrl"], thumb_root_ctrl],
                match_to=pv_ctrl_info["ctrl"],
                parent_node=actual_hand_driver,
            )
            create_space_switch(
                driven=pv_ctrl_info["ctrl"],
                targets=[
                    ik_ctrl_info["ctrl"],
                    thumb_root_ctrl,
                    finger_pv_space,
                ],
                attr_name="space",
                constraint_type="parent",
            )
            _record_thumb_bind_pose_stage("before_ik_pad_connections")

            thumb_ik_pad_constraints = []
            thumb_ik_constraints = []
            # Match the proven thumb rig: IK joints drive the FK control pads
            # through maintained-offset constraints. Direct local translate / rotate
            # connections mix the IK chain's hand-driver space with the nested
            # thumb FK spaces, shifting the bind pose and breaking the thumb.
            for ik_joint in ik_chain[:-1]:
                fk_joint = ik_joint.replace("_ik", "")
                pad = f"{fk_joint}_ctrl_pad"
                if not cmds.objExists(pad):
                    continue
                existing_constraints = cmds.listConnections(
                    pad, source=True, destination=False, type="constraint"
                ) or []
                if existing_constraints:
                    cmds.delete(list(dict.fromkeys(existing_constraints)))
                constraint = cmds.parentConstraint(
                    ik_joint, pad, maintainOffset=True
                )[0]
                thumb_ik_constraints.append(constraint)
                thumb_ik_pad_constraints.append((ik_joint, pad, constraint))
            _record_thumb_bind_pose_stage("after_ik_pad_connections")

            maximum_bind_error = max(
                abs(after - before)
                for joint in thumb_deform_chain
                for before, after in zip(
                    bind_matrices[joint],
                    cmds.xform(joint, query=True, worldSpace=True, matrix=True),
                )
            )
            fingers[f"{side}_{finger}" if side else finger] = {
                "fk_chain": fk_chain,
                "ik_chain": ik_chain,
                "ik_handle": ik_handle,
                "ik_ctrl": ik_ctrl_info["ctrl"],
                "pv_ctrl": pv_ctrl_info["ctrl"],
                "pv_constraint": pv_constraint,
                "ik_constraints": thumb_ik_constraints,
                "ik_channel_connections": [],
                "ik_constraint_connections": thumb_ik_pad_constraints,
                "preferred_angle_joints": preferred_angle_joints,
                "fk_ctrls": fk_ctrls,
                "joints": thumb_deform_chain,
                "bind_pose_preserved": maximum_bind_error <= 1.0e-5,
                "maximum_bind_matrix_error": maximum_bind_error,
                "pv_dorsal_aligned": pv_dorsal_aligned,
                "pv_pole_direction_flipped": False,
            }
            continue

        duplicate_source = fk_chain[1:]
        ik_root, ik_chain = duplicate_static_hierarchy(duplicate_source, suffix="ik")

        for jnt in ik_chain:
            if cmds.objExists(jnt):
                cmds.setAttr(f"{jnt}.drawStyle", 2)
        # Zero jointOrient on every IK finger joint while preserving the
        # authored world pose; do not approximate matrix composition by adding
        # Euler angles.
        _zero_joint_orient_preserve_world(ik_chain)

        fk_ctrls = create_joint_controls(fk_chain, control_shape="cube", root_parent=actual_hand_driver)
        # The non-thumb IK chain begins at joint 02. Put that root in the
        # metacarpal control's space before creating the solver so its local
        # channels match the direct-child pad for joint 02.
        if ik_chain and fk_ctrls:
            _parent_finger_ik_root(ik_chain[0], fk_ctrls[0]["ctrl"])
        for i, jnt in enumerate(fk_chain):
            if jnt != fk_chain[-1]:

                snap_ctrl_cvs_to_child(fk_ctrls[i]["ctrl"], fk_chain[i + 1])
            else:
                cmds.delete(fk_ctrls[i]["pad"])

        pv_joint = ik_chain[1] if len(ik_chain) > 1 else ik_chain[0]
        pv_ctrl_info = create_joint_controls(
            [pv_joint],
            control_shape="diamond",
            root_parent=actual_hand_driver,
            keep_constraint=False,
        )[0]
        pv_ctrl = pv_ctrl_info['ctrl']
        pv_pad = pv_ctrl_info['pad']
        pv_joint_position = cmds.xform(
            pv_joint, query=True, worldSpace=True, translation=True
        )

        # Align and position the pad in one operation. Rotating the pad after
        # positioning its child control changes that child's world position,
        # which pushed the non-thumb PVs away from their fingers at build time.
        cmds.xform(
            pv_pad,
            worldSpace=True,
            translation=pv_joint_position,
            rotation=(0.0, 0.0, 0.0),
        )

        position_finger_pv_above_knuckle(pv_pad, pv_joint, distance=5.0)
        finger_preferred_angles = _seed_finger_ik_preferred_angles(
            ik_chain,
            curl_degrees=9.0,
            pole_world_position=cmds.xform(
                pv_pad, query=True, worldSpace=True, translation=True
            ),
            capture_from_pose=True,
        )

        start_joint = ik_chain[0]
        ikh_name = f"{side}_{finger}_ikh" if side else f"{finger}_ikh"

        ik_handle, _ = cmds.ikHandle(
            n=ikh_name,
            sj=start_joint,
            ee=ik_chain[-1],
            sol="ikRPsolver"
        )

        # RP handle creation can reauthor jointOrient; rebake it into rotate.
        _zero_joint_orient_preserve_world(ik_chain)
        # The handle is parented beneath this control below; constraining it to
        # the same control as well double-drives the handle and can make the IK
        # appear inert or jump when the control moves.
        ik_ctrl_info = create_joint_controls(
            [ik_handle], control_shape="cube", keep_constraint=False
        )[0]
        cmds.xform(
            ik_ctrl_info['pad'],
            ws=True,
            t=cmds.xform(ik_handle, q=True, ws=True, t=True)
        )
        if fk_ctrls:
            # The IK goal follows the metacarpal control, matching the
            # authored right-index hierarchy and keeping the digit IK rig
            # in the same local space as its root control.
            cmds.parent(ik_ctrl_info['pad'], fk_ctrls[0]['ctrl'], absolute=True)
        elif actual_hand_driver:
            cmds.parent(ik_ctrl_info['pad'], actual_hand_driver, absolute=True)
        cmds.parent(ik_handle, ik_ctrl_info['ctrl'])
        cmds.poleVectorConstraint(pv_ctrl, ik_handle)
        # RP handle creation can reset preferred-angle state. Reapply using the
        # finished pole control so the preferred bend survives the build.
        _seed_finger_ik_preferred_angles(
            ik_chain,
            curl_degrees=9.0,
            pole_world_position=cmds.xform(
                pv_pad, query=True, worldSpace=True, translation=True
            ),
            preferred_angle_values=finger_preferred_angles,
        )

        finger_ik_connections = []
        for ik_jnt in ik_chain:
            fk_jnt = ik_jnt.replace("_ik", "")
            pad = f"{fk_jnt}_ctrl_pad"
            if _connect_ik_finger_channels_to_ctrl_pad(ik_jnt, pad):
                finger_ik_connections.append((ik_jnt, pad))

        if "thumb" in ik_chain[0]:
            root_ctrl = actual_hand_driver
        else:
            root_ctrl = fk_ctrls[0]["ctrl"]
        finger_pv_space = create_composite_space(
            name=pv_pad + "_space",
            parents=[ik_ctrl_info['ctrl'], root_ctrl],
            match_to=pv_ctrl,
            parent_node=actual_hand_driver
        )
        create_space_switch(
            driven=pv_ctrl,
            targets=[
                ik_ctrl_info['ctrl'],
                root_ctrl,
                finger_pv_space
            ],
            attr_name="space",
            constraint_type="parent"
        )
        fingers[f"{side}_{finger}" if side else finger] = {
            'fk_chain': fk_chain,
            'ik_chain': ik_chain,
            'ik_handle': ik_handle,
            'ik_ctrl': ik_ctrl_info['ctrl'],
            'pv_ctrl': pv_ctrl,
            'ik_constraints': [],
            'ik_channel_connections': finger_ik_connections,
            'preferred_angle_joints': ik_chain[:-1],
            'fk_ctrls': fk_ctrls,
            'joints': fk_chain
        }

    # FK finger curves are opt-in from the hand switch.  IK controls and PVs
    # remain visible by default because only FK curve shapes are hidden.
    fk_visibility_attrs = _setup_fk_finger_control_visibility(fingers)
    for rig_name, rig_data in fingers.items():
        side = rig_name.split("_", 1)[0]
        rig_data["fk_visibility_attr"] = fk_visibility_attrs.get(side)

    # Keep the IK finger skeletons animator-friendly and catch regressions
    # before a full-rig build can leave a malformed finger setup behind.
    for rig_name, rig_data in fingers.items():
        for ik_joint in rig_data.get("ik_chain", []):
            if not cmds.objExists(ik_joint):
                continue
            joint_orient = cmds.getAttr(ik_joint + ".jointOrient")[0]
            if max(abs(float(value)) for value in joint_orient) > 1.0e-6:
                raise RuntimeError(
                    "IK finger jointOrient must be zero on {}: {}".format(
                        ik_joint, joint_orient
                    )
                )
        for ik_joint in rig_data.get("preferred_angle_joints", []):
            if not cmds.objExists(ik_joint):
                continue
            preferred = tuple(
                float(cmds.getAttr(ik_joint + ".preferredAngle" + axis))
                for axis in "XYZ"
            )
            if max(abs(value) for value in preferred) < 1.0:
                raise RuntimeError(
                    "IK finger preferred curl angle missing for {}: {}"
                    .format(ik_joint, preferred)
                )
        for ik_joint, ctrl_pad, constraint in rig_data.get(
                "ik_constraint_connections", []):
            constraint_nodes = cmds.listConnections(
                ctrl_pad, source=True, destination=False, type="parentConstraint"
            ) or []
            targets = (
                cmds.parentConstraint(constraint, query=True, targetList=True) or []
                if cmds.objExists(constraint) else []
            )
            ik_short = ik_joint.rsplit("|", 1)[-1]
            if (
                constraint not in constraint_nodes
                or not any(
                    target == ik_joint or target.rsplit("|", 1)[-1] == ik_short
                    for target in targets
                )
            ):
                raise RuntimeError(
                    "Thumb IK pad constraint missing for {}: {} -> {}"
                    .format(rig_name, ik_joint, ctrl_pad)
                )
        for ik_joint, ctrl_pad in rig_data.get(
                "ik_channel_connections", []):
            for channel in ("translate", "rotate"):
                source_plug = "{}.{}".format(ik_joint, channel)
                destination_plug = "{}.{}".format(ctrl_pad, channel)
                incoming = cmds.listConnections(
                    destination_plug,
                    source=True,
                    destination=False,
                    plugs=True,
                ) or []
                if source_plug not in incoming:
                    raise RuntimeError(
                        "IK finger channel connection missing for {}: {} -> {}"
                        .format(rig_name, source_plug, destination_plug)
                    )

    print("Finger rigs created with side-safe naming.")
    return fingers


def create_eye_aim_setup(
        left_eye_joint="l_eye",
        right_eye_joint="r_eye",
        aim_distance=25,
        head_ctrl="head1_ctrl"
):
    """
        Creates a standard left/right eye aim setup with a shared center aim control.
    :param left_eye_joint: left eye joint name
    :param right_eye_joint: right eye joint name
    :param aim_distance: local aim control distance offset
    :param head_ctrl: head parent control name
    :return: dict
    """

    for jnt in (left_eye_joint, right_eye_joint):
        if not cmds.objExists(jnt):
            raise RuntimeError(f"Eye joint does not exist: {jnt}")

    created = {}

    l_eye_ctrl_dict = create_joint_controls([left_eye_joint], control_shape="circle", root_parent=head_ctrl)
    r_eye_ctrl_dict = create_joint_controls([right_eye_joint], control_shape="circle", root_parent=head_ctrl)

    def create_eye_aim(joint, side):
        # Aim transform
        """
            Creates eye aim.
        :param joint: joint
        :param side: side
        :return: result
        """
        aim_xform = cmds.createNode(
            "transform",
            name=f"{side}_eye_aim"
        )

        # Match joint
        cmds.delete(cmds.pointConstraint(joint, aim_xform, mo=False))

        # Move forward in local Z
        cmds.move(0, 0, aim_distance, aim_xform, r=True, os=True)

        aim_ctrl = create_joint_controls([aim_xform], control_shape="circle", root_parent=head_ctrl)

        return aim_xform, aim_ctrl

    l_aim_xform, l_aim_ctrl = create_eye_aim(left_eye_joint, "l")
    r_aim_xform, r_aim_ctrl = create_eye_aim(right_eye_joint, "r")

    cmds.aimConstraint(
        l_aim_ctrl[0]["ctrl"],
        l_eye_ctrl_dict[0]["pad"],
        aimVector=(0, 0, 1),
        upVector=(0, 1, 0),
        worldUpType="objectrotation",
        worldUpObject=head_ctrl,
        worldUpVector=(0, 1, 0),
        mo=True
    )
    cmds.aimConstraint(
        r_aim_ctrl[0]["ctrl"],
        r_eye_ctrl_dict[0]["pad"],
        aimVector=(0, 0, 1),
        upVector=(0, -1, 0),
        worldUpType="objectrotation",
        worldUpObject=head_ctrl,
        worldUpVector=(0, 1, 0),
        mo=True
    )
    created["l_eye_aim_xform"] = l_aim_xform
    created["r_eye_aim_xform"] = r_aim_xform
    created["l_eye_aim_ctrl"] = l_eye_ctrl_dict[0]["ctrl"]
    created["r_eye_aim_ctrl"] = r_eye_ctrl_dict[0]["ctrl"]

    center_aim = cmds.createNode(
        "transform",
        name="eye_aim"
    )

    cmds.delete(cmds.pointConstraint(
        l_aim_xform,
        r_aim_xform,
        center_aim,
        mo=False
    ))

    created["eye_aim"] = center_aim
    eye_ctrl_dict = create_joint_controls(["eye_aim"], control_shape="circle", root_parent=head_ctrl)
    cmds.parent(l_aim_ctrl[0]["pad"], r_aim_ctrl[0]["pad"], eye_ctrl_dict[0]["ctrl"])

    r_eye_ctrl = r_eye_ctrl_dict[0]["ctrl"]
    l_eye_ctrl = l_eye_ctrl_dict[0]["ctrl"]
    new_name = strip_ctrl_shape_and_rename(r_eye_ctrl)
    new_name1 = strip_ctrl_shape_and_rename(l_eye_ctrl)
    cmds.delete([l_aim_xform, r_aim_xform, center_aim])

    return created


def strip_ctrl_shape_and_rename(ctrl):
    """
    Delete all shapes under the transform and rename it.

    Args:
        ctrl (str): Control node name to process.

    Returns:
        str: The new node name.
    :param ctrl: ctrl
    :return: result
    """
    if not cmds.objExists(ctrl):
        raise RuntimeError(f"Control does not exist: {ctrl}")

    # Delete all shapes under the transform
    shapes = cmds.listRelatives(ctrl, s=True, ni=False, f=True) or []
    if shapes:
        cmds.delete(shapes)

    # Rename transform: replace "_ctrl" with "1"
    if "_ctrl" in ctrl:
        new_name = ctrl.replace("_ctrl", "1")
    else:
        new_name = f"{ctrl}1"

    new_name = cmds.rename(ctrl, new_name)
    return new_name


def setup_jaw_lip_driver(jaw_ctrl, lip_driver_ctrls, lip_ctrl_dict, head_ctrl="head1_ctrl"):
    """
    Initial setup for driving mouth and lips via the jaw control.

    Args:
        jaw_ctrl (str): Name of the jaw control.
        lip_driver_ctrls (list[str]): List of driver controls for the lips.
        lip_ctrl_dict (dict): Dictionary mapping joints to lip controls.
        head_ctrl (str): Name of the head control.

    Returns:
        None
    :param jaw_ctrl: jaw ctrl
    :param lip_driver_ctrls: list of lip driver ctrls
    :param lip_ctrl_dict: mapping for lip ctrl dict
    :param head_ctrl: head ctrl
    :return: result
    """

    if not cmds.objExists(jaw_ctrl):
        raise RuntimeError(f"Jaw control does not exist: {jaw_ctrl}")

    def add_attr(attr, **kwargs):
        """
            Adds attr.
        :param attr: attr
        :param kwargs: list of kwargs
        :return:
        """
        if not cmds.attributeQuery(attr, node=jaw_ctrl, exists=True):
            cmds.addAttr(jaw_ctrl, longName=attr, **kwargs)
            cmds.setAttr(f"{jaw_ctrl}.{attr}", e=True, keyable=True)

    add_attr("jawOpen", at="double", min=0, max=1, dv=0)
    add_attr("lipShut", at="double", min=0, max=1, dv=0)
    add_attr("lipSubControls", at="bool", dv=0)

    for jnt in lip_ctrl_dict.keys():
        lip_pad = lip_ctrl_dict[jnt]
        _connect_attr_once(jaw_ctrl + ".lipSubControls", lip_pad + '.visibility', force=True)
    jaw_pad = jaw_ctrl + "_sdk_pad"
    _clear_sdk_anim_curves([f"{jaw_pad}.rotateZ"])
    cmds.setDrivenKeyframe(
        f"{jaw_pad}.rotateZ",
        cd=f"{jaw_ctrl}.jawOpen",
        dv=0, v=0
    )
    cmds.setDrivenKeyframe(
        f"{jaw_pad}.rotateZ",
        cd=f"{jaw_ctrl}.jawOpen",
        dv=1, v=-31.923
    )
    upper_ctrl = lip_driver_ctrls[0]
    lower_ctrl = lip_driver_ctrls[1]
    l_corner_ctrl = lip_driver_ctrls[2]
    r_corner_ctrl = lip_driver_ctrls[3]

    for i, ctrl in enumerate(lip_driver_ctrls):
        pad = ctrl + "_pad"
        old_constraints = cmds.listRelatives(pad, children=True, type="parentConstraint") or []
        _safe_delete_nodes(old_constraints)
        upper_con = cmds.parentConstraint(
            [head_ctrl, jaw_ctrl],
            pad,
            mo=True
        )[0]
        cmds.setAttr(f"{upper_con}.interpType", 2)
        upper_head_w, upper_jaw_w = cmds.parentConstraint(upper_con, q=True, wal=True)
        jaw_attr = f"{jaw_ctrl}.lipShut"
        _clear_sdk_anim_curves([
            f"{upper_con}.{upper_head_w}",
            f"{upper_con}.{upper_jaw_w}",
        ])

        if i == 0:
            cmds.setAttr(f"{upper_con}.{upper_head_w}", 0)
            cmds.setAttr(f"{upper_con}.{upper_jaw_w}", 1)

            cmds.setDrivenKeyframe(
                f"{upper_con}.{upper_head_w}",
                cd=jaw_attr,
                dv=0, v=1
            )
            cmds.setDrivenKeyframe(
                f"{upper_con}.{upper_head_w}",
                cd=jaw_attr,
                dv=1, v=1
            )

            cmds.setDrivenKeyframe(
                f"{upper_con}.{upper_jaw_w}",
                cd=jaw_attr,
                dv=0, v=0
            )
            cmds.setDrivenKeyframe(
                f"{upper_con}.{upper_jaw_w}",
                cd=jaw_attr,
                dv=1, v=1
            )

        elif i == 1:
            cmds.setAttr(f"{upper_con}.{upper_head_w}", 1)
            cmds.setAttr(f"{upper_con}.{upper_jaw_w}", 1)

            # head comes in with jaw
            cmds.setDrivenKeyframe(
                f"{upper_con}.{upper_head_w}",
                cd=jaw_attr,
                dv=0, v=0
            )
            cmds.setDrivenKeyframe(
                f"{upper_con}.{upper_head_w}",
                cd=jaw_attr,
                dv=1, v=1
            )

            # jaw already on
            cmds.setDrivenKeyframe(
                f"{upper_con}.{upper_jaw_w}",
                cd=jaw_attr,
                dv=0, v=1
            )
            cmds.setDrivenKeyframe(
                f"{upper_con}.{upper_jaw_w}",
                cd=jaw_attr,
                dv=1, v=1
            )

    temp_grp = cmds.group(em=True, name="lip_main")

    # Point constrain between upper & lower lips
    cmds.delete(cmds.pointConstraint(
        upper_ctrl,
        lower_ctrl,
        temp_grp,
        mo=False
    ))

    # Move forward in world Z by 2
    cmds.move(0, 0, 2, temp_grp, r=True, ws=True)

    main_ctrl_dict = create_joint_controls(
        [temp_grp],
        control_shape="circle",
        root_parent=head_ctrl,
        keep_constraint=False,
    )[0]
    main_ctrl = main_ctrl_dict["ctrl"]
    cmds.delete(temp_grp)
    temp_grp = ""
    main_con = cmds.parentConstraint(head_ctrl, jaw_ctrl, main_ctrl_dict["pad"], mo=True)[0]
    cmds.setAttr(f"{main_con}.interpType", 2)
    for each in [upper_ctrl, lower_ctrl]:
        sdk_pad = each + "_sdk_pad"
        _connect_attr_once(f"{main_ctrl}.translate", f"{sdk_pad}.translate", force=True)
        _connect_attr_once(f"{main_ctrl}.rotate", f"{sdk_pad}.rotate", force=True)

    for each in [l_corner_ctrl, r_corner_ctrl]:
        sdk_pad = f"{each}_sdk_pad"

        # Names
        parent_grp = f"{sdk_pad}_world_grp"
        child_grp = f"{sdk_pad}_world_drv"

        # Create groups if needed
        if not cmds.objExists(parent_grp):
            parent_grp = cmds.createNode("transform", name=parent_grp)

        if not cmds.objExists(child_grp):
            child_grp = cmds.createNode("transform", name=child_grp)

        cmds.parent(child_grp, parent_grp)
        cmds.parent(parent_grp, each + "_pad")
        cmds.delete(cmds.pointConstraint(sdk_pad, parent_grp))
        cmds.delete(cmds.pointConstraint(sdk_pad, child_grp))

        cmds.parent(sdk_pad, child_grp)

        cmds.connectAttr(f"{main_ctrl}.translate", f"{child_grp}.translate", f=True)
        cmds.connectAttr(f"{main_ctrl}.rotate", f"{child_grp}.rotate", f=True)

    return {
        "jaw_ctrl": jaw_ctrl,
        "upper_lip_ctrl": upper_ctrl,
        "lower_lip_ctrl": lower_ctrl,
        "main_ctrl": main_ctrl,
        "temp_group": temp_grp
    }
