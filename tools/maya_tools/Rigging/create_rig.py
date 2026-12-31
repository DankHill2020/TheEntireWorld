"""Composable Maya rig construction and module lifecycle operations."""

from __future__ import annotations

import math

from maya_tools.Rigging import create_rig_core as _core
from maya_tools.Rigging.undo_utils import undoable
from maya_tools.Rigging.temp_cleanup import cleanup_temp_bones, delete_temp_bones
from maya_tools.Rigging.hierarchy_utils import parent_if_needed
from maya_tools.Rigging.create_rig_core import (
    GLOBAL_RIG_STORE,
    MODULE_STORE_NODE,
    _connect_attr_once,
    _clear_sdk_anim_curves,
    _flip_joint_label_side,
    _get_joint,
    _get_joint_hierarchy,
    _get_side_enum_map,
    _swap_first_lr_character,
    apply_side_color_override,
    bake_joint_orient_to_rotate,
    build_enum_names_for_space_targets,
    build_rfl_ik_and_constraints,
    cmds,
    constrain_controls_to_two_parents,
    create_bi_arrow_ctrl,
    create_composite_space,
    create_cube_ctrl,
    create_diamond_ctrl,
    create_arm_space_switches,
    create_eye_aim_setup,
    create_finger_rigs,
    create_ik_fk_limb,
    create_joints_along_curve,
    create_joint_controls,
    create_leg_space_switches,
    create_loft_surface_with_follicle_joints,
    create_prism_ctrl,
    create_rig_space_switches,
    create_sphere_ctrl,
    create_space_switch,
    create_surface_from_joints_original,
    create_twist_driver,
    cross,
    custom_widgets,
    enum_attrs,
    ensure_rfl_attrs,
    find_ik_handle_constrained_by_ctrl,
    get_ctrl_shape_cvs,
    get_nose_joints,
    get_region_size_from_joints,
    get_side_prefix,
    json,
    mirror_face_joints,
    mirror_joint_yz_behavior_with_label_flip,
    normalize,
    normalize_rfl_joint_suffixes,
    offset_pv_pad,
    orient_control_pad_to_world_safely,
    os,
    re,
    restore_all_control_cv_positions,
    rotate_ctrl_cvs_object_x,
    rotate_ctrl_cvs_object_y,
    scale_ctrl_to_region,
    scale_ctrl_cvs_local,
    set_sdk,
    setup_hik,
    setup_jaw_lip_driver,
    setup_rfl_sdks,
    setup_show_twist_ctrls,
    setup_spine_segment_stretch,
    setup_surface_rig,
    setup_surface_rig_with_drivers,
    snap_to_joint_matrix,
    snap_ctrl_cvs_to_child,
    store_all_control_cv_positions,
    strip_ctrl_shape_and_rename,
)
from maya_tools.Rigging import (
    rig_joint_mapping as _rig_joint_mapping,
    face_controls as _face_controls,
    rig_node_records as _rig_node_records,
    limb_cleanup as _limb_cleanup,
    rig_module_metadata as _rig_module_metadata,
    rig_dynamic_modules as _rig_dynamic_modules,
    rig_extension_systems as _rig_extension_systems,
    rig_rebuild as _rig_rebuild,
)

# Maya reloads these in dependency order before refreshing this module.
_RIG_BUILD_MODULES = (
    _rig_joint_mapping,
    _face_controls,
    _rig_node_records,
    _limb_cleanup,
    _rig_module_metadata,
    _rig_dynamic_modules,
    _rig_extension_systems,
    _rig_rebuild,
)

from maya_tools.Rigging.rig_joint_mapping import (
    _find_mapped_joint as _mapped_existing_joint,
    _find_mapped_joints as _mapped_existing_joints,
    _remove_missing_face_joints as _filter_existing_face_joint_map,
    hik_map_to_rig_args as hik_map_to_rig_args,
)
from maya_tools.Rigging.face_controls import (
    create_brow_main_setup as create_brow_main_setup,
    _safe_rename_hierarchy_tokens as _safe_rename_hierarchy_tokens,
    rename_brow_pad_hierarchies as rename_brow_pad_hierarchies,
    setup_secondary_face_constraints as setup_secondary_face_constraints,
    safe_constrain_two_parents as safe_constrain_two_parents,
)
from maya_tools.Rigging.rig_node_records import (
    _node_name_without_parents as _short_scene_name,
    _extension_base_name as _extension_base_name,
    _BUILDER_CONTROL_ROOT_SUFFIXES as _BUILDER_CONTROL_ROOT_SUFFIXES,
    USER_AUTHORED_EXTENSION_STEMS as USER_AUTHORED_EXTENSION_STEMS,
    _is_builder_owned_extension_root as _is_builder_owned_extension_root,
    _save_rig_record as _set_store_json,
    _read_rig_record as _get_store_json,
    _node_reference as _node_reference,
    _find_saved_node as _resolve_node_reference,
)
from maya_tools.Rigging.limb_cleanup import (
    _short_node_name as _short_node_name,
    _base_from_joint as _base_from_joint,
    _unique_existing_nodes as _unique_existing_nodes,
    _has_limb_build_artifacts as _has_limb_build_artifacts,
    _pad_for_ctrl as _pad_for_ctrl,
    _safe_delete_nodes as _safe_delete_nodes,
    _LIMB_TEARDOWN_CHANNELS as _LIMB_TEARDOWN_CHANNELS,
    _save_limb_pose as _capture_limb_joint_state,
    _restore_limb_pose as _restore_limb_joint_state,
)
from maya_tools.Rigging.rig_dynamic_modules import (
    DYNAMIC_MODULES_ATTR as DYNAMIC_MODULES_ATTR,
    RIG_MODULE_IDS as RIG_MODULE_IDS,
)
from maya_tools.Rigging.rig_extension_systems import (
    POST_BUILD_EXTENSION_ATTR as POST_BUILD_EXTENSION_ATTR,
    RIG_OWNERSHIP_ATTR as RIG_OWNERSHIP_ATTR,
    POST_BUILD_EXTENSION_GROUP as POST_BUILD_EXTENSION_GROUP,
    BUILDER_OWNED_CONTROL_ROOTS as BUILDER_OWNED_CONTROL_ROOTS,
)
from maya_tools.Rigging.rig_rebuild import (
    REBUILD_SHAPE_STORE_GROUP as REBUILD_SHAPE_STORE_GROUP,
)


# Keep the historical import surface stable while the larger modular builders live
# in a focused implementation module.  The binding supplies the low-level helpers
# above to that module without duplicating their definitions.
from maya_tools.Rigging import create_rig_modules as _create_rig_modules

_create_rig_modules.bind_runtime(globals())
__all__ = list(_create_rig_modules.__all__)
from maya_tools.Rigging.create_rig_modules import *  # noqa: F401,F403,E402
from maya_tools.Rigging.rig_module_metadata import (
    _controls_from_joint_controls as _controls_from_joint_controls,
    _is_rfl_pivot_joint as _is_rfl_pivot_joint,
    _rfl_pivot_joints as _rfl_pivot_joints,
    preserve_rfl_pivot_joints as preserve_rfl_pivot_joints,
    _metadata_joint_nodes as _metadata_joint_nodes,
    _MODULE_CLEANUP_SUFFIXES as _MODULE_CLEANUP_SUFFIXES,
    _MODULE_CLEANUP_NODE_TYPES as _MODULE_CLEANUP_NODE_TYPES,
    _safe_scene_nodes_by_prefix as _safe_scene_nodes_by_prefix,
    _module_prefixes as _module_prefixes,
    _connected_module_nodes as _connected_module_nodes,
    _discover_module_controls as _discover_module_controls,
    _discover_module_cleanup_nodes as _discover_module_cleanup_nodes,
    _prepare_module_metadata_for_save as _prepare_module_metadata_for_save,
    _get_module_controls_for_removal as _get_module_controls_for_removal,
    get_module_controls as get_module_controls,
    _module_attr_name as _module_attr_name,
    save_module_metadata as save_module_metadata,
    load_module_metadata as load_module_metadata,
    get_all_module_metadata as get_all_module_metadata,
    clear_module_metadata as clear_module_metadata,
)
from maya_tools.Rigging.rig_dynamic_modules import (
    get_dynamic_rig_modules as get_dynamic_rig_modules,
    _save_dynamic_rig_modules as _save_dynamic_rig_modules,
    _capture_new_nodes as _capture_new_nodes,
    _scene_node_uuids as _scene_node_uuids,
    _dynamic_build_inputs as _dynamic_build_inputs,
    _build_dynamic_module_record as _build_dynamic_module_record,
    register_dynamic_rig_module as register_dynamic_rig_module,
    remove_dynamic_rig_modules_for_rebuild as remove_dynamic_rig_modules_for_rebuild,
    rebuild_dynamic_rig_modules as rebuild_dynamic_rig_modules,
    set_dynamic_rig_module_active as set_dynamic_rig_module_active,
    dynamic_module_spec as dynamic_module_spec,
)
from maya_tools.Rigging.rig_extension_systems import (
    repair_preserved_extension_body_mapping as repair_preserved_extension_body_mapping,
    _metadata_rig_ownership as _metadata_rig_ownership,
    record_rig_owned_nodes as record_rig_owned_nodes,
    _current_rig_ownership as _current_rig_ownership,
    _extension_boundary_roots as _extension_boundary_roots,
    _constraint_record as _constraint_record,
    _node_from_plug as _node_from_plug,
    _cross_boundary_connections as _cross_boundary_connections,
    preserve_post_build_extensions as preserve_post_build_extensions,
    _resolve_unique_node as _resolve_unique_node,
    _additional_system_display_name as _additional_system_display_name,
    _normalize_extension_manifest_state as _normalize_extension_manifest_state,
    get_external_rig_systems as get_external_rig_systems,
    get_embedded_secondary_arm_systems as get_embedded_secondary_arm_systems,
    _short_plug as _short_plug,
    _system_hierarchy_nodes as _system_hierarchy_nodes,
    _boundary_constraint_records as _boundary_constraint_records,
    _all_boundary_connections as _all_boundary_connections,
    inspect_external_rig_system as inspect_external_rig_system,
    inspect_dynamic_rig_module as inspect_dynamic_rig_module,
    set_external_rig_system_active as set_external_rig_system_active,
    _restore_constraint as _restore_constraint,
    restore_post_build_extensions as restore_post_build_extensions,
)
from maya_tools.Rigging.rig_rebuild import (
    query_space_switches as query_space_switches,
    _capture_orphaned_space_switch_roles as _capture_orphaned_space_switch_roles,
    _restore_orphaned_space_switch_roles as _restore_orphaned_space_switch_roles,
    _delete_space_switch_for_ctrl as _delete_space_switch_for_ctrl,
    _rebuild_identity_key as _rebuild_identity_key,
    _capture_control_shape_snapshot as _capture_control_shape_snapshot,
    _capture_control_shape_holder as _capture_control_shape_holder,
    _restore_control_shape_holder as _restore_control_shape_holder,
    _control_pad_hierarchy as _control_pad_hierarchy,
    _restore_control_shape_snapshot as _restore_control_shape_snapshot,
    capture_module_rebuild_identity as capture_module_rebuild_identity,
    _unique_rebuild_role_map as _unique_rebuild_role_map,
    _rename_rebuilt_node as _rename_rebuilt_node,
    restore_module_rebuild_identity as restore_module_rebuild_identity,
    store_rig_connections as store_rig_connections,
    rebuild_all_space_switches as rebuild_all_space_switches,
    _space_switch_targets_from_record as _space_switch_targets_from_record,
    _space_switch_exists_in_scene as _space_switch_exists_in_scene,
    _constraint_exists as _constraint_exists,
    restore_rig_connections as restore_rig_connections,
)


POST_BUILD_HIDDEN_FACE_NODES = (
    "l_brow5_main",
    "l_upper_lip3_main",
    "r_lower_inner_eyelid",
    "l_brow2_main",
    "c_upper_lip_main",
    "l_upper_outer_eyelid",
    "r_brow4_main",
    "c_lower_lip_main",
    "r_lower_outer_eyelid",
    "r_brow1_main",
    "r_upper_lip3_main",
    "l_lip_corner1_main",
    "l_lower_lip3_main",
    "r_brow3_main",
    "r_lip_corner1_main",
    "l_lower_eyelid",
    "r_upper_eyelid",
    "r_inner_eyelid1",
    "r_upper_outer_eyelid",
    "r_brow5_main",
    "r_lower_eyelid",
    "r_upper_inner_eyelid",
    "l_lower_outer_eyelid",
    "l_lower_inner_eyelid",
    "l_brow4_main",
    "l_upper_inner_eyelid",
    "r_brow2_main",
    "r_lower_lip3_main",
    "l_outer_eyelid1",
    "l_brow1_main",
    "l_brow3_main",
    "r_outer_eyelid1",
    "l_upper_eyelid",
    "l_inner_eyelid1",
)


def hide_post_build_face_nodes(node_names=POST_BUILD_HIDDEN_FACE_NODES):
    """Hide the internal face joints that should not remain visible to animators."""
    hidden = []
    missing = []
    failed = []

    for base_name in node_names:
        matches = cmds.ls(base_name, "*:" + base_name, long=True) or []
        matches = sorted({
            node for node in matches
            if node.rsplit("|", 1)[-1].rsplit(":", 1)[-1] == base_name
        })
        if not matches:
            missing.append(base_name)
            continue

        for node in matches:
            visibility_attr = node + ".visibility"
            if not cmds.objExists(visibility_attr):
                failed.append(node)
                continue

            was_locked = False
            try:
                was_locked = bool(cmds.getAttr(visibility_attr, lock=True))
                if was_locked:
                    cmds.setAttr(visibility_attr, lock=False)
                cmds.setAttr(visibility_attr, 0)
                # Joint drawStyle is an additional Maya-native guarantee that
                # the bone is not drawn even if a display layer or inherited
                # visibility later overrides the transform visibility.
                draw_style_attr = node + ".drawStyle"
                if cmds.nodeType(node) == "joint" and cmds.objExists(draw_style_attr):
                    draw_style_locked = bool(cmds.getAttr(draw_style_attr, lock=True))
                    if draw_style_locked:
                        cmds.setAttr(draw_style_attr, lock=False)
                    cmds.setAttr(draw_style_attr, 2)
                    if draw_style_locked:
                        cmds.setAttr(draw_style_attr, lock=True)
                hidden.append(node)
            except Exception as exc:
                failed.append(node)
                print("[Warning] Failed to hide {0}: {1}".format(node, exc))
            finally:
                if was_locked:
                    try:
                        cmds.setAttr(visibility_attr, lock=True)
                    except Exception:
                        pass

    print("[Rig Build] Hid {0} internal face node(s).".format(len(hidden)))
    return {"hidden": hidden, "missing": missing, "failed": failed}


def create_full_rig(arm_joints=None, leg_joints=None, spine_joints=None, neck_joints=None, root_joints=None,
                    hip_swing="hipswing", face_joint_map=None, face_joints=None,
                    snap_rfl=True, shoe_meshes=None):
    """
        Builds the entire character rig by coordinating modular setup builders.
    :param arm_joints: list of mapped arm joints
    :param leg_joints: list or dict of mapped leg joints
    :param spine_joints: list of mapped spine joints
    :param neck_joints: list of mapped neck/head joints
    :param root_joints: list of mapped root/pelvis joints
    :param hip_swing: hipswing name or prefix
    :param face_joint_map: mapping dictionary for face joints
    :param face_joints: list of face joints
    :param snap_rfl: whether to snap reverse-foot pivots during T-pose and leg setup
    :param shoe_meshes: optional footwear meshes for reverse-foot pivot placement
    :return: dict
    """
    face_joint_map = _filter_existing_face_joint_map(face_joint_map)

    # Normalize arm inputs before applying the build's required T-pose pass.
    if not arm_joints and isinstance(leg_joints, dict):
        b_map = leg_joints
        def _get_j(slot):
            v = b_map.get(slot)
            if isinstance(v, dict):
                return v.get("joint")
            return v
        extracted_arm = [
            _get_j("LeftArm"), _get_j("RightArm"),
            _get_j("LeftShoulder"), _get_j("RightShoulder"),
            _get_j("LeftForeArm"), _get_j("RightForeArm"),
            _get_j("LeftHand"), _get_j("RightHand")
        ]
        if any(extracted_arm):
            arm_joints = extracted_arm

    if not arm_joints:
        arm_joints = ['l_upperarm', 'r_upperarm',
                      'l_clavicle', 'r_clavicle',
                      'l_lowerarm', 'r_lowerarm',
                      'l_hand', 'r_hand']

    # Convert the inputs into unified joint maps for modules to read
    body_joint_map = {}
    if isinstance(leg_joints, dict):
        body_joint_map = leg_joints
    else:
        # Re-construct body_joint_map from arguments for backwards compatibility
        body_joint_map = {}
        if root_joints and len(root_joints) >= 2:
            body_joint_map["Root"] = {"joint": root_joints[0]}
            body_joint_map["Hips"] = {"joint": root_joints[1]}
        if spine_joints:
            for i, sj in enumerate(spine_joints):
                key = "Spine" if i == 0 else f"Spine{i}"
                body_joint_map[key] = {"joint": sj}
        if neck_joints:
            for i, nj in enumerate(neck_joints):
                if "neck" in nj.lower():
                    key = "Neck" if i == 0 else f"Neck{i}"
                    body_joint_map[key] = {"joint": nj}
                elif "head" in nj.lower():
                    body_joint_map["Head"] = {"joint": nj}
                elif "jaw" in nj.lower():
                    body_joint_map["Jaw"] = {"joint": nj}
        if arm_joints and len(arm_joints) >= 8:
            body_joint_map["LeftShoulder"] = {"joint": arm_joints[2]}
            body_joint_map["RightShoulder"] = {"joint": arm_joints[3]}
            body_joint_map["LeftArm"] = {"joint": arm_joints[0]}
            body_joint_map["RightArm"] = {"joint": arm_joints[1]}
            body_joint_map["LeftForeArm"] = {"joint": arm_joints[4]}
            body_joint_map["RightForeArm"] = {"joint": arm_joints[5]}
            body_joint_map["LeftHand"] = {"joint": arm_joints[6]}
            body_joint_map["RightHand"] = {"joint": arm_joints[7]}

    # Full-rig construction always prepares the deformation skeleton.  The
    # T-pose operation records its completed matrices, making repeated calls a
    # no-op while the skeleton remains in that exact pose.  Passing the unified
    # map also includes the pelvis and legs in legacy argument-based builds.
    padded_arms = (list(arm_joints or []) + [None] * 8)[:8]
    setup_hik.set_t_pose(
        l_upperarm=padded_arms[0],
        r_upperarm=padded_arms[1],
        l_clav=padded_arms[2],
        r_clav=padded_arms[3],
        l_elbow=padded_arms[4],
        r_elbow=padded_arms[5],
        l_hand=padded_arms[6],
        r_hand=padded_arms[7],
        joint_map=body_joint_map,
        snap_rfl=snap_rfl,
        shoe_meshes=shoe_meshes,
    )

    # Ensure face_joint_map is populated
    if not face_joint_map:
        face_joint_map = setup_hik.DEFAULT_FACE_JOINT_MAP
        if face_joints:
            face_joint_map["OtherFaceJoints"] = {"joints": face_joints}

    # 2. Build Root / Origin Module
    rig_root_module(body_joint_map)

    # 3. Build Pelvis / Hips Module
    rig_pelvis_module(body_joint_map)

    # 4. Build Spine Module
    rig_spine_module(body_joint_map)

    # 5. Build Neck Module
    rig_neck_module(body_joint_map)

    # 6. Build Head Module
    rig_head_module(body_joint_map, face_joint_map)

    # Build Clavicles
    rig_clavicle_module("l", body_joint_map)
    rig_clavicle_module("r", body_joint_map)

    # 7. Build Arms
    rig_arm_module("l", body_joint_map)
    rig_arm_module("r", body_joint_map)

    # 8. Build Legs
    rig_leg_module("l", body_joint_map, snap_rfl=snap_rfl, shoe_meshes=shoe_meshes)
    rig_leg_module("r", body_joint_map, snap_rfl=snap_rfl, shoe_meshes=shoe_meshes)
    # 9. Build Face modules
    head_joint = (body_joint_map.get("Head") or {}).get("joint") if body_joint_map else None
    if not head_joint or not cmds.objExists(head_joint):
        head_joint = "head1"
    head_ctrl = head_joint + "_ctrl" if cmds.objExists(head_joint) else "head1_ctrl"

    jaw_jnt = (face_joint_map.get("Jaw") or {}).get("joint") if face_joint_map else None
    if not jaw_jnt or not cmds.objExists(jaw_jnt):
        jaw_jnt = "jaw"
    jaw_ctrl = jaw_jnt + "_ctrl" if cmds.objExists(jaw_jnt) else "jaw_ctrl"

    rig_brows_module("l", face_joint_map, head_ctrl)
    rig_brows_module("r", face_joint_map, head_ctrl)

    # Mouth and lips
    rig_mouth_module(face_joint_map, head_ctrl, jaw_ctrl)

    # Eyes aim setup
    rig_eyes_module(face_joint_map, head_ctrl)

    # Eyelids parent to eye_ctrl
    rig_eyelids_module("l", face_joint_map, "l_eye1" if cmds.objExists("l_eye1") else head_ctrl)
    rig_eyelids_module("r", face_joint_map, "r_eye1" if cmds.objExists("r_eye1") else head_ctrl)
    # Tongue
    rig_tongue_module(face_joint_map, jaw_ctrl if cmds.objExists(jaw_ctrl) else head_ctrl)

    # Teeth
    rig_teeth_module(face_joint_map, head_ctrl, jaw_ctrl)

    # Other Face Joints
    rig_other_face_module(face_joint_map, head_ctrl, jaw_ctrl, jaw_jnt)

    if cmds.objExists(head_ctrl) and cmds.objExists(jaw_ctrl):
        safe_constrain_two_parents(
            ['r_lower_cheek_ctrl_pad', 'l_lower_cheek_ctrl_pad'],
            head_ctrl,
            jaw_ctrl,
            parent1_value=1.0,
            parent2_value=1.0,
            maintain_offset=True)
    if cmds.objExists(head_ctrl) and cmds.objExists('nose_upper_ctrl'):
        safe_constrain_two_parents(
            ['r_upper_nose_ctrl_pad', 'l_upper_nose_ctrl_pad'],
            head_ctrl,
            'nose_upper_ctrl',
            parent1_value=1.0,
            parent2_value=1.0,
            maintain_offset=True)

    l_co = face_joint_map.get("LeftLipCorner", {}).get("joint") or "l_lip_corner1"
    r_co = face_joint_map.get("RightLipCorner", {}).get("joint") or "r_lip_corner1"

    for side in "l", "r":
        corner_ctrl = (l_co if side == "l" else r_co) + "_main_ctrl"
        if cmds.objExists(head_ctrl) and cmds.objExists(corner_ctrl):
            safe_constrain_two_parents(
                [side + '_inner_cheek_smile_ctrl_pad'],
                head_ctrl,
                corner_ctrl,
                parent1_value=.5,
                parent2_value=3.0,
                maintain_offset=True)

        if cmds.objExists(head_ctrl) and cmds.objExists(side + '_brow_main_ctrl'):
            safe_constrain_two_parents(
                [side + '_brow5_ctrl_pad'],
                head_ctrl,
                side + '_brow_main_ctrl',
                parent1_value=.6666,
                parent2_value=.3333,
                maintain_offset=True)
            safe_constrain_two_parents(
                [side + '_brow4_ctrl_pad'],
                head_ctrl,
                side + '_brow_main_ctrl',
                parent1_value=.3333,
                parent2_value=.6666,
                maintain_offset=True)

    # 11. Restoring custom connections/space switches
    for module in [
        "Root / Origin", "Pelvis & Hips", "Spine", "Neck", "Head",
        "Left Arm", "Right Arm", "Left Leg", "Right Leg",
        "Brows (Left)", "Brows (Right)", "Eyes Aim", "Eyelids (Left)", "Eyelids (Right)",
        "Mouth & Lips", "Tongue", "Teeth", "Other Face Joints"
    ]:
        restore_rig_connections(module)

    # 12. Cleanup unused scaffold and temporary nodes
    delete_unused_scaffold_nodes()

    # 12. Import enum orders

    json_path = r"C:/temp/enum_orders.json"
    if os.path.exists(json_path):
        try:
            enum_attrs.import_enum_orders(json_path)
        except Exception as e:
            print(f"[Warning] Failed to import enum orders: {e}")

    # Tool-authored additions are official modules and rebuild before genuinely
    # external Maya systems are reattached.
    rebuild_dynamic_rig_modules()

    # Capture builder ownership before user-authored extensions are reattached,
    # then restore those preserved systems against the newly created controls.
    record_rig_owned_nodes()
    restore_post_build_extensions()

    # Final animator-facing defaults run after connection restoration so a
    # rebuild cannot reapply stale FK values from saved module metadata.
    set_all_limb_ik_fk_switches(1.0)
    hide_post_build_face_nodes()


def set_all_limb_ik_fk_switches(value=1.0):
    """Set every constructed arm/leg IK/FK switch to the build default."""
    target = max(0.0, min(1.0, float(value)))
    updated = []
    for node in cmds.ls(type="transform", long=True) or []:
        if not cmds.attributeQuery("ikFkBlend", node=node, exists=True):
            continue
        plug = node + ".ikFkBlend"
        if cmds.getAttr(plug, lock=True):
            raise RuntimeError("Cannot set locked limb switch: {}".format(plug))
        cmds.setAttr(plug, target)
        if abs(float(cmds.getAttr(plug)) - target) > 1.0e-8:
            raise RuntimeError("Failed to set limb switch: {}".format(plug))
        updated.append(plug)
    return updated


def remove_full_rig(body_joint_map, face_joint_map=None):
    """
        Removes all controls, rig nodes, and clears the Do_Not_Touch group.
    :param body_joint_map: body joint mapping dictionary
    :param face_joint_map: face joint mapping dictionary
    :return: None
    """

    preserve_post_build_extensions()

    # Registered additions are owned by the builder. Remove their generated
    # nodes first, but retain their recipes so the next full build restores
    # them after the fixed studio modules are available.
    remove_dynamic_rig_modules_for_rebuild()

    def safe_run(func, *args, **kwargs):
        """
            Safe run.
        :param func: func
        :param args: list of args
        :param kwargs: list of kwargs
        :return:
        """
        try:
            func(*args, **kwargs)
        except Exception as e:
            print(f"[Warning] Teardown step {func.__name__} failed: {e}")

    # 1. Body modules
    safe_run(remove_arm_module, "l", body_joint_map)
    safe_run(remove_arm_module, "r", body_joint_map)
    safe_run(remove_clavicle_module, "l", body_joint_map)
    safe_run(remove_clavicle_module, "r", body_joint_map)
    safe_run(remove_leg_module, "l", body_joint_map)
    safe_run(remove_leg_module, "r", body_joint_map)
    safe_run(remove_head_module, body_joint_map)
    safe_run(remove_neck_module, body_joint_map)
    safe_run(remove_spine_module, body_joint_map)
    safe_run(remove_pelvis_module, body_joint_map)
    safe_run(remove_root_module, body_joint_map)

    # 2. Face modules
    safe_run(remove_brows_module, "l", face_joint_map)
    safe_run(remove_brows_module, "r", face_joint_map)
    safe_run(remove_eyelids_module, "l", face_joint_map)
    safe_run(remove_eyelids_module, "r", face_joint_map)
    safe_run(remove_mouth_module, face_joint_map)
    safe_run(remove_eyes_module, face_joint_map)
    safe_run(remove_teeth_module, face_joint_map)
    safe_run(remove_tongue_module, face_joint_map)
    safe_run(remove_other_face_module, face_joint_map)

    preserve_rfl_pivot_joints()

    # 3. Clean up generated DoNotTouch containers. Older scene files use the
    # compact spelling while current tools create Do_Not_Touch.
    touch_groups = []
    for node in cmds.ls(type="transform", long=True) or []:
        leaf = _short_scene_name(node).rsplit("|", 1)[-1].split(":")[-1]
        if leaf.lower().replace("_", "") == "donottouch":
            touch_groups.append(node)
    for group in sorted(touch_groups, key=lambda item: item.count("|"), reverse=True):
        if not cmds.objExists(group):
            continue
        try:
            # RFL pivots are the only joints intentionally retained from this
            # generated container; detach them before deleting the container.
            for child in cmds.listRelatives(group, children=True, fullPath=True) or []:
                if _is_rfl_pivot_joint(child):
                    cmds.parent(child, world=True)
            if cmds.objExists(group):
                cmds.delete(group)
        except Exception as e:
            print("[Warning] Failed to delete {} group: {}".format(group, e))


@undoable("Build Full Rig")
@cleanup_temp_bones
def create_rig_from_mapping(body_joint_map, face_joint_map, mapping_only=False):
    """
        Runs create_full_rig using the mapped joints from HIK/Face mappings.
    :param body_joint_map: body joint mapping dictionary
    :param face_joint_map: face joint mapping dictionary
    :param mapping_only: Prepare and return normalized maps without building.
        The HIK UI uses this mode before its detailed transactional module
        builder, making the public mapping workflow a real indexed call path.
    :return: Prepared maps when ``mapping_only`` is true; otherwise None.
    """
    repair_preserved_extension_body_mapping(body_joint_map)
    face_joint_map = _filter_existing_face_joint_map(face_joint_map)

    if mapping_only:
        return body_joint_map, face_joint_map

    def j(slot):
        """
            J.
        :param slot: slot
        :return: result
        """
        joint = body_joint_map.get(slot, {}).get("joint")
        return joint if joint and cmds.objExists(joint) else None

    # Arm joints
    arm_joints = [
        j("LeftArm"), j("RightArm"),
        j("LeftShoulder"), j("RightShoulder"),
        j("LeftForeArm"), j("RightForeArm"),
        j("LeftHand"), j("RightHand")
    ]
    # Filter to only existing or non-empty strings
    arm_joints = [a for a in arm_joints if a and cmds.objExists(a)]

    # Spine joints
    spine_joints = [j("Spine"), j("Spine1"), j("Spine2"), j("Spine3")]
    spine_joints = [s for s in spine_joints if s and cmds.objExists(s)]

    # Root joints
    root_joints = [j("Reference"), j("Hips")]
    root_joints = [r for r in root_joints if r and cmds.objExists(r)]

    # Neck, Head, Jaw, Tongue joints for neck_joints
    neck_joints = []
    for key in sorted(body_joint_map.keys()):
        if key.startswith("Neck"):
            jnt = body_joint_map[key].get("joint")
            if jnt and cmds.objExists(jnt):
                neck_joints.append(jnt)

    if j("Head") and cmds.objExists(j("Head")):
        neck_joints.append(j("Head"))
    if j("Jaw") and cmds.objExists(j("Jaw")):
        neck_joints.append(j("Jaw"))

    tongue_chain = face_joint_map.get("TongueChain", {}).get("joints", [])
    for tj in tongue_chain:
        if tj and cmds.objExists(tj):
            neck_joints.append(tj)

    # Other face joints
    face_joints = face_joint_map.get("OtherFaceJoints", {}).get("joints", [])
    face_joints = [fj for fj in face_joints if fj and cmds.objExists(fj)]

    # Let's run create_full_rig with these arguments
    create_full_rig(
        arm_joints=arm_joints if arm_joints else None,
        leg_joints=body_joint_map,
        spine_joints=spine_joints if spine_joints else None,
        neck_joints=neck_joints if neck_joints else None,
        root_joints=root_joints if root_joints else None,
        face_joints=face_joints if face_joints else None,
        face_joint_map=face_joint_map
    )


def delete_unused_scaffold_nodes():
    """
    Delete unused scaffold and temporary nodes without removing rig drivers.

    A ``*_main`` joint with a matching control (or parented beneath a control)
    is a persistent surface driver used by the lips, brows, and eyelids.  It
    must survive even if Maya does not report its skinCluster through a direct
    ``listConnections`` query.
    """
    # Temporary joints are construction artifacts even when a stale
    # constraint makes them appear "used". Remove them unconditionally before
    # the conservative scaffold pass below.
    delete_temp_bones()
    to_delete = []
    legacy_snap_nodes = {"l_brow_main", "r_brow_main", "lip_main"}

    def is_unused_scaffold(node):
        nt = cmds.nodeType(node)
        short_name = node.rsplit("|", 1)[-1].split(":")[-1]
        if short_name in legacy_snap_nodes and nt in ("transform", "joint"):
            return True
        if nt == "transform":
            shapes = cmds.listRelatives(node, shapes=True) or []
            if not shapes:
                return True

        if nt not in ("transform", "joint"):
            return False

        is_skinned = bool(cmds.listConnections(node, type="skinCluster"))
        is_constrained = bool(cmds.listConnections(node, type="constraint"))
        all_descendants = cmds.listRelatives(node, ad=True, fullPath=True) or []
        has_ctrl_descendants = any("_ctrl" in desc.lower() for desc in all_descendants)
        has_matching_ctrl = cmds.objExists(node + "_ctrl")
        parents = cmds.listRelatives(node, parent=True, fullPath=True) or []
        is_parented_to_ctrl = any("_ctrl" in parent.lower() for parent in parents)

        return not any((
            is_skinned,
            is_constrained,
            has_ctrl_descendants,
            has_matching_ctrl,
            is_parented_to_ctrl,
        ))

    # 1. Gather nodes ending in '_main'
    for node in cmds.ls("*_main") or []:
        if cmds.objExists(node) and not cmds.objExists(node + "_ctrl") and is_unused_scaffold(node):
            to_delete.append(node)

    # 2. Gather nodes containing '_temp'
    for node in cmds.ls("*_temp*") or []:
        if cmds.objExists(node) and is_unused_scaffold(node):
            to_delete.append(node)

    # Delete them
    if to_delete:
        cmds.delete(list(set(to_delete)))
        print(f"[cleanup] Deleted unused scaffold/temp nodes: {to_delete}")


def rig_brows_module(side, face_joint_map, parent_ctrl=None):
    """
        Builds the eyebrows setup with lofted surfaces and driver controls.
    :param side: left or right side (l/r)
    :param face_joint_map: face joint mapping dictionary
    :param parent_ctrl: parent control node name
    :return: None
    """
    parent_ctrl = parent_ctrl or "head1_ctrl"
    brow_joints = []
    if face_joint_map:
        side_prefix_title = "Left" if side == "l" else "Right"
        brow_joints = face_joint_map.get(f"{side_prefix_title}Brow", {}).get("joints", [])
    if not brow_joints:
        brow_joints = [f"{side}_brow{i}" for i in range(1, 6)]
    brow_joints = [bj for bj in brow_joints if cmds.objExists(bj)]

    if len(brow_joints) < 2 or not cmds.objExists(parent_ctrl):
        raise ValueError(f"Building {side} brows requires at least two mapped joints and a parent control.")

    # Keep the full paths for snapping and constraints. Only the generated
    # control hierarchies use the mapped leaves, in the artist's chain order.
    bases = [_core._joint_control_base(joint) for joint in brow_joints]
    if len(set(bases)) != len(bases):
        raise ValueError(f"Mapped {side} brow joints produce duplicate control names.")
    reserved = [f"{side}_brow_main", f"{side}_brow_main_ctrl", f"{side}_brow_main_ctrl_pad"]
    reserved.extend(base + suffix for base in bases for suffix in (
        "_ctrl", "_ctrl_pad", "_ctrl_sdk_pad", "_driver", "_driver_pad", "_driver_sdk_pad",
        "_main_ctrl", "_main_ctrl_pad", "_main_ctrl_sdk_pad",
    ))
    conflicts = cmds.ls(*reserved, long=True) or []
    if conflicts:
        raise ValueError("Brow control name already in use: " + ", ".join(conflicts))

    _, _, controls, drivers = setup_surface_rig_with_drivers(
        brow_joints,
        loft_name=f"{side}_brow",
        offset=0.5,
        side=side,
        region="brow",
        driver_follicle_indices=list(range(len(brow_joints))),
        root_parent=parent_ctrl
    )
    for joint, base in zip(brow_joints, bases):
        driver = drivers.get(joint + "_main", {})
        if controls.get(joint) != base + "_ctrl" or driver.get("pad") != base + "_main_ctrl_pad":
            raise RuntimeError(f"Could not resolve the generated brow controls for {joint}.")
    _face_controls._rename_brow_pads(bases)
    _face_controls._create_brow_main(side, parent_ctrl, bases)
    save_module_metadata(f"Brows ({'Left' if side == 'l' else 'Right'})", {
        "joints": brow_joints,
        "parent": parent_ctrl or "",
        "built": True
    })


def remove_brows_module(side, face_joint_map):
    """
        Removes all controls and constraints built for eyebrows.
    :param side: left or right side (l/r)
    :param face_joint_map: face joint mapping dictionary
    :return: int
    """
    brow_joints = []
    if face_joint_map:
        side_prefix_title = "Left" if side == "l" else "Right"
        brow_joints = face_joint_map.get(f"{side_prefix_title}Brow", {}).get("joints", [])
    if not brow_joints:
        brow_joints = [f"{side}_brow{i}" for i in range(1, 6)]

    nodes_to_delete = [
        f"{side}_brow_surface",
        f"{side}_brow_follicles",
        f"{side}_brow_driver_pad",
        f"{side}_brow_main_ctrl_pad"
    ]
    for bj in brow_joints:
        nodes_to_delete.append(_core._joint_control_base(bj) + "_ctrl_pad")

    module_id = f"Brows ({'Left' if side == 'l' else 'Right'})"
    return _delete_module_from_metadata(module_id, nodes_to_delete)


def rig_eyelids_module(side, face_joint_map, parent_ctrl=None):
    """
        Builds the eyelids setup with lofted surfaces and driver controls.
    :param side: left or right side (l/r)
    :param face_joint_map: face joint mapping dictionary
    :param parent_ctrl: parent control node name
    :return: None
    """
    before_uuids = _scene_node_uuids()
    parent_ctrl = parent_ctrl or (f"{side}_eye_ctrl" if cmds.objExists(f"{side}_eye_ctrl") else "head1_ctrl")
    eyelid_joints = []
    if face_joint_map:
        side_prefix_title = "Left" if side == "l" else "Right"
        eyelid_joints = face_joint_map.get(f"{side_prefix_title}Eyelid", {}).get("joints", [])
    if not eyelid_joints:
        eyelid_joints = [
            f"{side}_inner_eyelidTip",
            f"{side}_upper_eyelidTip11", f"{side}_upper_eyelidTip10", f"{side}_upper_eyelidTip9",
            f"{side}_upper_eyelidTip8", f"{side}_upper_eyelidTip7", f"{side}_upper_eyelidTip6",
            f"{side}_upper_eyelidTip5", f"{side}_upper_eyelidTip4", f"{side}_upper_eyelidTip3",
            f"{side}_upper_eyelidTip2", f"{side}_upper_eyelidTip1",
            f"{side}_outer_eyelidTip",
            f"{side}_lower_eyelidTip1", f"{side}_lower_eyelidTip2", f"{side}_lower_eyelidTip3",
            f"{side}_lower_eyelidTip4", f"{side}_lower_eyelidTip5", f"{side}_lower_eyelidTip6",
            f"{side}_lower_eyelidTip7", f"{side}_lower_eyelidTip8", f"{side}_lower_eyelidTip9"
        ]
    eyelid_joints = [ej for ej in eyelid_joints if cmds.objExists(ej)]

    eye_slot = "LeftEye" if side == "l" else "RightEye"
    eye_joint = _mapped_existing_joint(face_joint_map, eye_slot) or f"{side}_eye"
    top_pad = _core._joint_control_base(eye_joint) + "_ctrl_pad"
    static_root, static_nodes = duplicate_static_hierarchy(top_pad)

    eye_static = f"{side}_eye1_static"
    if cmds.objExists(eye_static):
        parent_ctrl = eye_static
    elif static_root and cmds.objExists(static_root):
        parent_ctrl = static_root
    else:
        parent_ctrl = "head1_ctrl"
        cmds.error(f"Static eye parent was not created for {side}. top_pad={top_pad}")
    if len(eyelid_joints) >= 8 and cmds.objExists(parent_ctrl):
        driver_indices = [0, 9, 6, 3, 12, 15, 18, 20]
        setup_surface_rig_with_drivers(
            eyelid_joints,
            loft_name=f"{side}_eyelid",
            region="eyelid",
            side=side,
            offset=0.5,
            driver_follicle_indices=driver_indices,
            root_parent=parent_ctrl
        )
    generated = _capture_new_nodes(before_uuids)
    generated_names = [item.get("name", "") for item in generated]
    generated_controls = []
    for item in generated:
        node = _resolve_node_reference(item)
        if not node or cmds.nodeType(node) != "transform":
            continue
        if cmds.listRelatives(node, shapes=True, type="nurbsCurve") or []:
            generated_controls.append(item.get("name", ""))
    save_module_metadata(f"Eyelids ({'Left' if side == 'l' else 'Right'})", {
        "joints": eyelid_joints,
        "parent": parent_ctrl or "",
        "controls": generated_controls,
        "cleanup_nodes": generated_names,
        "exact_ownership": True,
        "built": True
    })


def get_ordered_hierarchy(root):
    """
        Gets ordered hierarchy.
    :param root: root
    :return: result
    """
    ordered = [root]

    def walk(node):
        """
            Walk.
        :param node: node
        :return:
        """
        children = cmds.listRelatives(node, c=True, type="transform", fullPath=True) or []
        for child in children:
            ordered.append(child)
            walk(child)

    walk(root)
    return ordered


def duplicate_static_hierarchy(root, suffix="static"):
    """
        Duplicate static hierarchy.
    :param root: root
    :param suffix: suffix
    :return: result
    """
    if isinstance(root, (list, tuple)):
        root = root[0]

    source_nodes = get_ordered_hierarchy(root)

    dup_root = cmds.duplicate(root, rc=True)[0]
    dup_root = cmds.ls(dup_root, long=True)[0]
    dup_nodes = get_ordered_hierarchy(dup_root)

    pairs = list(zip(source_nodes, dup_nodes))

    renamed_by_source = {}

    # Rename deepest first so DAG paths do not break
    for source_node, dup_node in sorted(pairs, key=lambda p: p[1].count("|"), reverse=True):
        if not cmds.objExists(dup_node):
            continue

        source_short = source_node.split("|")[-1]
        source_short = re.sub(r"_(static|ik|fk|driver)$", "", source_short)

        new_short = f"{source_short}_{suffix}"

        for existing in cmds.ls(new_short, long=True) or []:
            cmds.delete(existing)

        renamed = cmds.rename(dup_node, new_short)
        renamed_by_source[source_node] = renamed

    # Return in source order: root -> child -> child
    renamed_nodes = [renamed_by_source[s] for s in source_nodes if s in renamed_by_source]
    renamed_root = renamed_nodes[0] if renamed_nodes else None

    return renamed_root, renamed_nodes


def remove_eyelids_module(side, face_joint_map):
    """
        Removes all controls and constraints built for eyelids.
    :param side: left or right side (l/r)
    :param face_joint_map: face joint mapping dictionary
    :return: int
    """
    eyelid_joints = []
    if face_joint_map:
        side_prefix_title = "Left" if side == "l" else "Right"
        eyelid_joints = face_joint_map.get(f"{side_prefix_title}Eyelid", {}).get("joints", [])
    if not eyelid_joints:
        eyelid_joints = [
            f"{side}_inner_eyelidTip",
            f"{side}_upper_eyelidTip11", f"{side}_upper_eyelidTip10", f"{side}_upper_eyelidTip9",
            f"{side}_upper_eyelidTip8", f"{side}_upper_eyelidTip7", f"{side}_upper_eyelidTip6",
            f"{side}_upper_eyelidTip5", f"{side}_upper_eyelidTip4", f"{side}_upper_eyelidTip3",
            f"{side}_upper_eyelidTip2", f"{side}_upper_eyelidTip1",
            f"{side}_outer_eyelidTip",
            f"{side}_lower_eyelidTip1", f"{side}_lower_eyelidTip2", f"{side}_lower_eyelidTip3",
            f"{side}_lower_eyelidTip4", f"{side}_lower_eyelidTip5", f"{side}_lower_eyelidTip6",
            f"{side}_lower_eyelidTip7", f"{side}_lower_eyelidTip8", f"{side}_lower_eyelidTip9"
        ]
    nodes_to_delete = [
        f"{side}_eyelid_surface_grp",
        f"{side}_eye_ctrl_pad_static",
    ]

    driver_semantics = [
        side + "_inner_eyelid",
        side + "_upper_inner_eyelid",
        side + "_upper_eyelid",
        side + "_upper_outer_eyelid",
        side + "_outer_eyelid",
        side + "_lower_outer_eyelid",
        side + "_lower_eyelid",
        side + "_lower_inner_eyelid",
    ]
    safe_controls = [f"{sem}_ctrl" for sem in driver_semantics]
    for sem in driver_semantics:
        nodes_to_delete.append(f"{sem}_ctrl_pad")
    for ej in eyelid_joints:
        base = ej.replace("_jnt", "").split("|")[-1].split(":")[-1]
        parent_base = base.replace("Tip", "")
        if cmds.objExists(ej):
            parent = cmds.listRelatives(ej, p=True)
            if parent:
                parent_base = parent[0].replace("_jnt", "").split("|")[-1].split(":")[-1]
        nodes_to_delete.append(f"{parent_base}_ctrl_pad")
        safe_controls.append(f"{parent_base}_ctrl")

    module_id = f"Eyelids ({'Left' if side == 'l' else 'Right'})"
    shared_eye_nodes = {
        f"{side}_eye_ctrl_pad", f"{side}_eye_ctrl",
        f"{side}_eye_aim_ctrl_pad", f"{side}_eye_aim_ctrl",
        "eye_aim_ctrl_pad", "eye_aim_ctrl",
    }
    eyes_metadata = load_module_metadata("Eyes Aim") or {}
    shared_eye_nodes.update(eyes_metadata.get("controls", []))
    shared_eye_nodes.update(eyes_metadata.get("cleanup_nodes", []))
    return _delete_module_from_metadata(
        module_id,
        nodes_to_delete,
        fallback_controls=safe_controls,
        protected_nodes=shared_eye_nodes,
        prefer_fallback=not bool(
            (load_module_metadata(module_id) or {}).get("exact_ownership")
        ),
    )


def rig_mouth_module(face_joint_map, parent_ctrl=None, jaw_ctrl=None):
    """
        Builds the mouth setup with lofted surfaces, follicle controls, and jaw drivers.
    :param face_joint_map: face joint mapping dictionary
    :param parent_ctrl: parent control node name
    :param jaw_ctrl: jaw control node name
    :return: None
    """
    parent_ctrl = parent_ctrl or "head1_ctrl"
    jaw_ctrl = jaw_ctrl or "jaw_ctrl"
    mouth_joints = []
    if face_joint_map:
        mouth_joints = face_joint_map.get("LipChain", {}).get("joints", [])
    if not mouth_joints:
        mouth_joints = [
            'c_upper_lip', 'r_upper_lip4', 'r_upper_lip3', 'r_upper_lip2', 'r_upper_lip1',
            'r_lip_corner1', 'r_lower_lip1', 'r_lower_lip2', 'r_lower_lip3', 'r_lower_lip4',
            'c_lower_lip', 'l_lower_lip4', 'l_lower_lip3', 'l_lower_lip2', 'l_lower_lip1',
            'l_lip_corner1', 'l_upper_lip1', 'l_upper_lip2', 'l_upper_lip3', 'l_upper_lip4'
        ]
    mouth_joints = [mj for mj in mouth_joints if cmds.objExists(mj)]

    if len(mouth_joints) >= 8 and cmds.objExists(parent_ctrl):
        loft_surf, follicle_joints, lip_ctrls, driver_data = setup_surface_rig_with_drivers(
            mouth_joints,
            loft_name="mouth",
            offset=0.5,
            driver_follicle_indices=[0, 2, 5, 8, 10, 12, 15, 18],
            region="mouth",
            root_parent=parent_ctrl,
            face_joint_map=face_joint_map
        )

        c_up = "c_upper_lip"
        c_lo = "c_lower_lip"
        l_co = "l_lip_corner1"
        r_co = "r_lip_corner1"
        if face_joint_map:
            c_up = face_joint_map.get("UpperLipCenter", {}).get("joint") or c_up
            c_lo = face_joint_map.get("LowerLipCenter", {}).get("joint") or c_lo
            l_co = face_joint_map.get("LeftLipCorner", {}).get("joint") or l_co
            r_co = face_joint_map.get("RightLipCorner", {}).get("joint") or r_co

        driver_keys = [f"{joint}_main" for joint in (c_up, c_lo, r_co, l_co)]
        drivers = [driver_data.get(key, {}).get("ctrl") for key in driver_keys]
        missing_drivers = [
            key for key, ctrl in zip(driver_keys, drivers) if not ctrl or not cmds.objExists(ctrl)
        ]
        if missing_drivers:
            raise RuntimeError(
                "Mouth surface was created without required main lip controls: {}".format(
                    ", ".join(missing_drivers)
                )
            )
        if not cmds.objExists(jaw_ctrl):
            raise RuntimeError("Mouth setup requires jaw control: {}".format(jaw_ctrl))
        if not lip_ctrls:
            raise RuntimeError("Mouth setup did not create any lip sub-controls.")

        jaw_lip_data = setup_jaw_lip_driver(
            jaw_ctrl,
            drivers,
            lip_ctrls,
            head_ctrl=parent_ctrl,
        )
        main_ctrl = (jaw_lip_data or {}).get("main_ctrl", "lip_main_ctrl")
        if not cmds.objExists(main_ctrl):
            raise RuntimeError("Mouth setup did not create the main lip control: {}".format(main_ctrl))
    save_module_metadata("Mouth & Lips", {
        "joints": mouth_joints,
        "parent": parent_ctrl or "",
        "jaw_ctrl": jaw_ctrl or "",
        "built": True
    })


def remove_mouth_module(face_joint_map):
    """
        Removes all controls and constraints built for the mouth.
    :param face_joint_map: face joint mapping dictionary
    :return: int
    """
    mouth_joints = []
    if face_joint_map:
        mouth_joints = face_joint_map.get("LipChain", {}).get("joints", [])
    if not mouth_joints:
        mouth_joints = [
            'c_upper_lip', 'r_upper_lip4', 'r_upper_lip3', 'r_upper_lip2', 'r_upper_lip1',
            'r_lip_corner1', 'r_lower_lip1', 'r_lower_lip2', 'r_lower_lip3', 'r_lower_lip4',
            'c_lower_lip', 'l_lower_lip4', 'l_lower_lip3', 'l_lower_lip2', 'l_lower_lip1',
            'l_lip_corner1', 'l_upper_lip1', 'l_upper_lip2', 'l_upper_lip3', 'l_upper_lip4'
        ]

    c_up = "c_upper_lip"
    c_lo = "c_lower_lip"
    l_co = "l_lip_corner1"
    r_co = "r_lip_corner1"
    if face_joint_map:
        c_up = face_joint_map.get("UpperLipCenter", {}).get("joint") or c_up
        c_lo = face_joint_map.get("LowerLipCenter", {}).get("joint") or c_lo
        l_co = face_joint_map.get("LeftLipCorner", {}).get("joint") or l_co
        r_co = face_joint_map.get("RightLipCorner", {}).get("joint") or r_co

    nodes_to_delete = [
        "mouth_surface_grp"
    ]
    for mj in mouth_joints:
        nodes_to_delete.append(f"{mj}_ctrl_pad")

    def lip_name(idx, default_base):
        """
            Lip name.
        :param idx: idx
        :param default_base: default base
        :return: result
        """
        if idx < len(mouth_joints) and mouth_joints[idx]:
            return mouth_joints[idx] + "_main"
        return default_base

    driver_semantics = [
        f"{c_up}_main",
        lip_name(2, "r_upper_lip_main"),
        f"{r_co}_main",
        lip_name(8, "r_lower_lip_main"),
        f"{c_lo}_main",
        lip_name(12, "l_lower_lip_main"),
        f"{l_co}_main",
        lip_name(18, "l_upper_lip_main")
    ]
    for sem in driver_semantics:
        nodes_to_delete.append(f"{sem}_ctrl_pad")

    nodes_to_delete.append("lip_main_ctrl_pad")
    for mj in mouth_joints:
        base = mj.replace("_jnt", "").split("|")[-1].split(":")[-1]
        nodes_to_delete.append(f"{base}_ctrl_pad")

    for d in [f"{c_up}_main_ctrl", f"{c_lo}_main_ctrl", f"{r_co}_main_ctrl", f"{l_co}_main_ctrl"]:
        if cmds.objExists(d):
            con = cmds.listConnections(d, type="constraint") or []
            nodes_to_delete.extend(con)

    return _delete_module_from_metadata("Mouth & Lips", nodes_to_delete)


def rig_eyes_module(face_joint_map, parent_ctrl=None):
    """
        Builds the eye aim control setup.
    :param face_joint_map: face joint mapping dictionary
    :param parent_ctrl: parent control node name
    :return: None
    """
    before_uuids = _scene_node_uuids()
    parent_ctrl = parent_ctrl or "head1_ctrl"
    l_eye = "l_eye"
    r_eye = "r_eye"
    if face_joint_map:
        l_eye = face_joint_map.get("LeftEye", {}).get("joint") or l_eye
        r_eye = face_joint_map.get("RightEye", {}).get("joint") or r_eye

    if cmds.objExists(l_eye) and cmds.objExists(r_eye) and cmds.objExists(parent_ctrl):
        create_eye_aim_setup(l_eye, r_eye, head_ctrl=parent_ctrl)
    generated = _capture_new_nodes(before_uuids)
    generated_names = [item.get("name", "") for item in generated]
    generated_controls = []
    for item in generated:
        node = _resolve_node_reference(item)
        if not node or cmds.nodeType(node) != "transform":
            continue
        if cmds.listRelatives(node, shapes=True, type="nurbsCurve") or []:
            generated_controls.append(item.get("name", ""))
    save_module_metadata("Eyes Aim", {
        "joints": [
            joint for joint in (l_eye, r_eye)
            if joint and cmds.objExists(joint)
        ],
        "parent": parent_ctrl or "",
        "controls": generated_controls,
        "cleanup_nodes": generated_names,
        "exact_ownership": True,
        "built": True
    })


def remove_eyes_module(face_joint_map):
    """
        Removes all controls built for the eyes.
    :param face_joint_map: face joint mapping dictionary
    :return: int
    """
    l_eye = "l_eye"
    r_eye = "r_eye"
    if face_joint_map:
        l_eye = face_joint_map.get("LeftEye", {}).get("joint") or l_eye
        r_eye = face_joint_map.get("RightEye", {}).get("joint") or r_eye

    nodes_to_delete = [
        "eye_aim_ctrl_pad",
        "l_eye_aim_ctrl_pad",
        "r_eye_aim_ctrl_pad"
    ]
    for prefix in [l_eye, r_eye]:
        base = prefix.replace("_jnt", "").split("|")[-1].split(":")[-1]
        nodes_to_delete.append(f"{base}1")
        pads = cmds.ls(f"{base}_ctrl_pad*", type="transform") or []
        nodes_to_delete.extend(pads)
    metadata = load_module_metadata("Eyes Aim") or {}
    return _delete_module_from_metadata(
        "Eyes Aim",
        nodes_to_delete,
        fallback_controls=[
            "eye_aim_ctrl", "l_eye_aim_ctrl", "r_eye_aim_ctrl",
            f"{_base_from_joint(l_eye)}_ctrl",
            f"{_base_from_joint(r_eye)}_ctrl",
        ],
        prefer_fallback=not bool(metadata.get("exact_ownership")),
    )


def rig_tongue_module(face_joint_map, parent_ctrl=None):
    """
        Builds the tongue controls setup.
    :param face_joint_map: face joint mapping dictionary
    :param parent_ctrl: parent control node name
    :return: None
    """
    parent_ctrl = parent_ctrl or "jaw_ctrl"
    tongue_chain = []
    if face_joint_map:
        tongue_chain = face_joint_map.get("TongueChain", {}).get("joints", [])
    if not tongue_chain:
        tongue_chain = ["tongue1", "tongue2", "tongue3", "tongue4"]
    tongue_chain = [tj for tj in tongue_chain if cmds.objExists(tj)]

    if tongue_chain and cmds.objExists(parent_ctrl):
        create_joint_controls(
            joint_list=tongue_chain,
            control_shape="circle",
            root_parent=parent_ctrl
        )
    save_module_metadata("Tongue", {
        "joints": tongue_chain,
        "parent": parent_ctrl or "",
        "jaw_ctrl": parent_ctrl or "",
        "built": True
    })


def remove_tongue_module(face_joint_map):
    """
        Removes all controls built for the tongue.
    :param face_joint_map: face joint mapping dictionary
    :return: int
    """
    tongue_chain = []
    if face_joint_map:
        tongue_chain = face_joint_map.get("TongueChain", {}).get("joints", [])
    if not tongue_chain:
        tongue_chain = ["tongue1", "tongue2", "tongue3", "tongue4"]

    nodes_to_delete = []
    for tj in tongue_chain:
        nodes_to_delete.append(f"{tj}_ctrl_pad")

    return _delete_module_from_metadata("Tongue", nodes_to_delete)


def rig_teeth_module(face_joint_map, parent_ctrl=None, jaw_ctrl=None):
    """
        Builds the upper and lower teeth controls setup.
    :param face_joint_map: face joint mapping dictionary
    :param parent_ctrl: parent control node name
    :param jaw_ctrl: jaw control node name
    :return: None
    """
    parent_ctrl = parent_ctrl or "head1_ctrl"
    jaw_ctrl = jaw_ctrl or "jaw_ctrl"
    upper_teeth = None
    lower_teeth = None
    if face_joint_map:
        upper_teeth = face_joint_map.get("UpperTeeth", {}).get("joint")
        lower_teeth = face_joint_map.get("LowerTeeth", {}).get("joint")
    if not upper_teeth:
        upper_teeth = "upper_teeth"
    if not lower_teeth:
        lower_teeth = "lower_teeth"

    if upper_teeth and cmds.objExists(upper_teeth) and cmds.objExists(parent_ctrl):
        create_joint_controls([upper_teeth], control_shape="sphere", root_parent=parent_ctrl)
    if lower_teeth and cmds.objExists(lower_teeth) and cmds.objExists(jaw_ctrl):
        create_joint_controls([lower_teeth], control_shape="sphere", root_parent=jaw_ctrl)
    save_module_metadata("Teeth", {
        "joints": [
            joint for joint in (upper_teeth, lower_teeth)
            if joint and cmds.objExists(joint)
        ],
        "parent": parent_ctrl or "",
        "jaw_ctrl": jaw_ctrl or "",
        "built": True
    })


def remove_teeth_module(face_joint_map):
    """
        Removes all controls built for the teeth.
    :param face_joint_map: face joint mapping dictionary
    :return: int
    """
    upper_teeth = None
    lower_teeth = None
    if face_joint_map:
        upper_teeth = face_joint_map.get("UpperTeeth", {}).get("joint")
        lower_teeth = face_joint_map.get("LowerTeeth", {}).get("joint")
    if not upper_teeth:
        upper_teeth = "upper_teeth"
    if not lower_teeth:
        lower_teeth = "lower_teeth"

    nodes_to_delete = [f"{upper_teeth}_ctrl_pad", f"{lower_teeth}_ctrl_pad"]
    return _delete_module_from_metadata("Teeth", nodes_to_delete)


def rig_other_face_module(face_joint_map, parent_ctrl=None, jaw_ctrl=None, jaw_joint=None):
    """
        Rig other face module.
    :param face_joint_map: mapping for face joint map
    :param parent_ctrl: parent ctrl
    :param jaw_ctrl: jaw ctrl
    :param jaw_joint: jaw joint
    :return:
    """
    parent_ctrl = parent_ctrl or "head1_ctrl"
    jaw_ctrl = jaw_ctrl or "jaw_ctrl"

    face_joints = []

    if face_joint_map:
        face_joints = face_joint_map.get("OtherFaceJoints", {}).get("joints", []) or []

    face_joints = [fj for fj in face_joints if fj and cmds.objExists(fj)]

    # Add full nose hierarchy from NoseRoot
    nose_joints = get_nose_joints(face_joint_map)
    for nj in nose_joints:
        if nj not in face_joints:
            face_joints.append(nj)

    # Force chin / mandible into this module if they exist
    jaw_driven_joints = [
        "l_chin",
        "r_chin",
        "l_mandible",
        "r_mandible",
    ]

    for jj in jaw_driven_joints:
        if cmds.objExists(jj) and jj not in face_joints:
            face_joints.append(jj)

    already_rigged = []

    if face_joint_map:
        for slot in [
            "LeftBrow",
            "RightBrow",
            "LeftEyelid",
            "RightEyelid",
            "LipChain",
            "Jaw",
            "TongueChain",
            "UpperTeeth",
            "LowerTeeth",
            # intentionally NOT NoseRoot
        ]:
            data = face_joint_map.get(slot, {})

            if isinstance(data, dict):
                already_rigged.extend(data.get("joints", []) or [])
                if data.get("joint"):
                    already_rigged.append(data["joint"])
            elif isinstance(data, list):
                already_rigged.extend(data)
            elif isinstance(data, str):
                already_rigged.append(data)

    already_rigged.extend(["lower_teeth"])

    # Compare identities consistently when auto-detected paths and the
    # supplemental short nose/chin names point at the same joint.
    excluded = set(cmds.ls(already_rigged, long=True) or [])
    paths = cmds.ls(face_joints, long=True) if face_joints else []
    face_joints = [path for path in dict.fromkeys(paths or []) if path not in excluded]

    for fj in face_joints:
        target_p = parent_ctrl

        if fj.rsplit("|", 1)[-1] in jaw_driven_joints:
            target_p = jaw_ctrl
        elif jaw_joint and cmds.objExists(jaw_joint) and cmds.objExists(jaw_ctrl):
            jaw_long = cmds.ls(jaw_joint, long=True)[0]
            if fj.startswith(jaw_long + "|"):
                target_p = jaw_ctrl

        if not target_p or not cmds.objExists(target_p):
            continue

        existing_pad = _core._joint_control_base(fj) + "_ctrl_pad"
        if cmds.objExists(existing_pad):
            pad_long = (cmds.ls(existing_pad, long=True) or [existing_pad])[0]
            target_long = (cmds.ls(target_p, long=True) or [target_p])[0]
            current_parent = cmds.listRelatives(
                pad_long, parent=True, fullPath=True
            ) or []
            if not current_parent or current_parent[0] != target_long:
                cmds.parent(pad_long, target_long, absolute=True)
            continue

        ctrl_data = create_joint_controls(
            [fj],
            control_shape="sphere",
            root_parent=target_p,
            sub_ctrls=False,
            keep_constraint=True
        )

        scale_ctrl_cvs_local(ctrl_data[0]["ctrl"], [0.2, 0.2, 0.2])

    # Keep the principal nose controls together beneath the root control. The
    # pads preserve their world transforms and remain the animation offsets.
    nose_root_ctrl = "nose_root_ctrl"
    nose_control_pads = (
        "nose_upper_ctrl_pad",
        "nose_base_ctrl_pad",
        "nose_tip_ctrl_pad",
        "l_nostril_ctrl_pad",
        "r_nostril_ctrl_pad",
    )
    if cmds.objExists(nose_root_ctrl):
        root_long = (cmds.ls(nose_root_ctrl, long=True) or [nose_root_ctrl])[0]
        for pad in nose_control_pads:
            if not cmds.objExists(pad):
                continue
            pad_long = (cmds.ls(pad, long=True) or [pad])[0]
            current_parent = cmds.listRelatives(pad_long, parent=True, fullPath=True) or []
            if not current_parent or current_parent[0] != root_long:
                cmds.parent(pad_long, root_long, absolute=True)

    setup_secondary_face_constraints(face_joint_map, parent_ctrl)
    save_module_metadata("Other Face Joints", {
        "joints": face_joints,
        "parent": parent_ctrl or "",
        "jaw_ctrl": jaw_ctrl or "",
        "jaw_jnt": jaw_joint or "",
        "built": True
    })


def remove_other_face_module(face_joint_map):
    """
        Removes all secondary controls built for other face joints.
    :param face_joint_map: face joint mapping dictionary
    :return: int
    """
    face_joints = []
    if face_joint_map:
        face_joints = face_joint_map.get("OtherFaceJoints", {}).get("joints", [])
    nodes_to_delete = []
    for fj in face_joints:
        base = fj.replace("_jnt", "").split("|")[-1].split(":")[-1]
        nodes_to_delete.append(f"{base}_ctrl_pad")
    return _delete_module_from_metadata("Other Face Joints", nodes_to_delete)


def rig_arm_module(side, body_joint_map, parent_ctrl=None):
    """
        Rigs the Arm (IK/FK limb, Fingers, and Twist surface rigs).
    :param side: left or right side (l/r)
    :param body_joint_map: body joint mapping dictionary
    :param parent_ctrl: parent control node name
    :return: None
    """

    def j(slot):
        """
            J.
        :param slot: slot
        :return: result
        """
        return body_joint_map.get(slot, {}).get("joint") if body_joint_map else None

    arm_chain = []
    if side == "l":
        arm_chain = [j("LeftArm"), j("LeftForeArm"), j("LeftHand")]
    else:
        arm_chain = [j("RightArm"), j("RightForeArm"), j("RightHand")]

    def is_contiguous_joint_chain(chain):
        """Return True when every item exists and each item is the direct joint parent of the next."""
        if len(chain) < 3:
            return False
        if not all(joint and cmds.objExists(joint) and cmds.nodeType(joint) == "joint" for joint in chain):
            return False

        for parent_joint, child_joint in zip(chain[:-1], chain[1:]):
            actual_parent = cmds.listRelatives(child_joint, parent=True, type="joint") or []
            if not actual_parent:
                return False

            parent_long = (cmds.ls(parent_joint, long=True) or [parent_joint])[0]
            actual_long = (cmds.ls(actual_parent[0], long=True) or [actual_parent[0]])[0]
            if actual_long != parent_long:
                return False
        return True

    mapped_arm_chain = [a for a in arm_chain if a and cmds.objExists(a)]

    # Existing mappings can contain three valid scene joints that are not an arm
    # hierarchy (for example face joints). Do not treat "three existing nodes" as
    # proof that the mapping is usable.
    if is_contiguous_joint_chain(mapped_arm_chain):
        arm_chain = mapped_arm_chain
    else:
        fallback_arm_chain = [
            f"{side}_upperarm",
            f"{side}_lowerarm",
            f"{side}_hand"
        ]

        if is_contiguous_joint_chain(fallback_arm_chain):
            print(
                f"[Arm Mapping] Ignoring invalid {side} arm mapping {mapped_arm_chain}; "
                f"using scene hierarchy {fallback_arm_chain}."
            )
            arm_chain = fallback_arm_chain
        else:
            raise RuntimeError(
                "\n".join([
                    f"Could not resolve a valid {'left' if side == 'l' else 'right'} arm chain.",
                    f"Mapped joints: {mapped_arm_chain}",
                    f"Fallback joints: {fallback_arm_chain}",
                    "The arm mapping must resolve to a direct joint hierarchy:",
                    "UpperArm -> LowerArm -> Hand",
                    "Please correct the HumanIK arm slots or use the expected scene joint names."
                ])
            )

    side_prefix_title = "Left" if side == "l" else "Right"
    clav_ctrl = parent_ctrl or f"{side}_clavicle_ctrl"

    # A cancelled or older teardown can leave controls after the duplicate
    # chains are gone. Building over that partial module creates duplicate DAG
    # leaf names and can also feed stale constraints into the new solve.
    if _has_limb_build_artifacts((
        f"{side}_upperarm_fk", f"{side}_upperarm_fk_ctrl",
        f"{side}_hand_ik_ctrl", f"{side}_lowerarm_pv_ctrl",
        f"{side}_hand_switch_ctrl",
    )):
        remove_arm_module(side, body_joint_map)

    # Clavicle Setup
    clav_jnt = body_joint_map.get(f"{side_prefix_title}Shoulder", {}).get("joint") if body_joint_map else None
    if not clav_jnt or not cmds.objExists(clav_jnt):
        clav_jnt = f"{side}_clavicle"

    if clav_jnt and cmds.objExists(clav_jnt) and not cmds.objExists(clav_ctrl):
        # Determine spine tip to parent clavicle to
        spine_tip = body_joint_map.get("Spine2", {}).get("joint") if body_joint_map else "spine5_Tip"
        if not spine_tip or not cmds.objExists(spine_tip):
            spine_tip = "spine5_Tip"
        spine_tip_ctrl = _existing_joint_control(spine_tip)

        created = create_joint_controls(
            [clav_jnt],
            control_shape="cube",
            root_parent=spine_tip_ctrl
        )
        if created:
            clav_ctrl = created[0]["ctrl"]
            upperarm = arm_chain[0] if arm_chain else None
            if upperarm and cmds.objExists(upperarm):
                snap_ctrl_cvs_to_child(clav_ctrl, upperarm)

    limb_data = {}
    if len(arm_chain) >= 3 and cmds.objExists(clav_ctrl):
        limb_data = create_ik_fk_limb(arm_chain, clav_ctrl)

    finger_slots = []
    if body_joint_map:
        for finger in ["Thumb", "Index", "Middle", "Ring", "Pinky"]:
            temp_finger_joints = []
            metacarpal_slot = None
            if finger != "Thumb":
                in_hand_slot = f"{side_prefix_title}InHand{finger}"
                metacarpal_slot = j(in_hand_slot)
                if metacarpal_slot and not cmds.objExists(metacarpal_slot):
                    metacarpal_slot = None

            for i in range(1, 5):
                slot_name = f"{side_prefix_title}Hand{finger}{i}"
                jnt = j(slot_name)
                if jnt and cmds.objExists(jnt):
                    temp_finger_joints.append(jnt)
            temp_finger_joints.reverse()
            if metacarpal_slot:
                temp_finger_joints.append(metacarpal_slot)
            finger_slots.extend(temp_finger_joints)

    if not finger_slots:
        finger_joints = [
            f"{side}_thumb_04", f"{side}_thumb_03", f"{side}_thumb_02", f"{side}_thumb_01",
            f"{side}_index_05", f"{side}_index_04", f"{side}_index_03", f"{side}_index_02", f"{side}_index_01",
            f"{side}_middle_05", f"{side}_middle_04", f"{side}_middle_03", f"{side}_middle_02", f"{side}_middle_01",
            f"{side}_ring_05", f"{side}_ring_04", f"{side}_ring_03", f"{side}_ring_02", f"{side}_ring_01",
            f"{side}_pinky_05", f"{side}_pinky_04", f"{side}_pinky_03", f"{side}_pinky_02", f"{side}_pinky_01"
        ]
    else:
        finger_joints = finger_slots
    finger_joints = [fj for fj in finger_joints if cmds.objExists(fj)]
    if finger_joints:
        bake_joint_orient_to_rotate(joints=finger_joints)
        drivers = limb_data.get("driver_chain", [])
        hand_driver = drivers[2] if len(drivers) >= 3 else f"{side}_hand_driver"
        create_finger_rigs(finger_joints, hand_driver=hand_driver)

    def get_twists(base_slot, count):
        """
            Gets twists.
        :param base_slot: base slot
        :param count: count
        :return: result
        """
        base_slot_fixed = base_slot.replace('ForeArmRoll', 'ForearmRoll')
        slots = [base_slot] + [f"Leaf{base_slot_fixed}{i}" for i in range(1, count)]
        if body_joint_map:
            twist_list = [body_joint_map.get(sl, {}).get("joint") for sl in slots]
        else:
            twist_list = []
        twist_list = [t for t in twist_list if t and cmds.objExists(t)]
        if not twist_list:
            name_base = base_slot.replace("Roll", "").lower()
            twist_list = [f"{side}_{name_base}_twist"] + [f"{side}_{name_base}_twist{i}" for i in range(1, count)]
            twist_list = [t for t in twist_list if cmds.objExists(t)]
        return twist_list

    upperarm_joints = get_twists("LeftArmRoll" if side == "l" else "RightArmRoll", 4)
    if len(upperarm_joints) >= 2 and cmds.objExists(f"{side}_upperarm_driver"):
        setup_surface_rig_with_drivers(
            upperarm_joints,
            loft_name=f"{side}_upperarm_twist",
            offset=0.5,
            side=side,
            region="upperarm",
            driver_follicle_indices=None,
            root_parent=f"{side}_upperarm_driver"
        )

    lowerarm_joints = get_twists("LeftForeArmRoll" if side == "l" else "RightForeArmRoll", 4)
    if len(lowerarm_joints) >= 2 and cmds.objExists(f"{side}_lowerarm_driver"):
        setup_surface_rig_with_drivers(
            lowerarm_joints,
            loft_name=f"{side}_lowerarm_twist",
            offset=0.5,
            side=side,
            region="lowerarm",
            driver_follicle_indices=None,
            root_parent=f"{side}_lowerarm_driver"
        )

    create_arm_space_switches(side, body_joint_map)

    arm_twist_joints = upperarm_joints + lowerarm_joints

    if cmds.objExists(f"{side}_hand_switch_ctrl"):
        setup_show_twist_ctrls(side, "arm", twist_joints=arm_twist_joints)

    side_label = "Left Arm" if side == "l" else "Right Arm"
    save_module_metadata(side_label, {
        "joints": arm_chain,
        "fingers": finger_joints,
        "twist_upper": upperarm_joints,
        "twist_lower": lowerarm_joints,
        "parent": clav_ctrl,
        "cleanup_nodes": (
            (limb_data.get("stretch") or {}).get("nodes", [])
            + limb_data.get("ik_pose_targets", [])
        ),
        "built": True
    })


def _find_parent_joint_control(joint):
    """
        Walk up the joint hierarchy from joint and return the first ancestor control.
    :param joint: joint name to search from
    :return: str or None
    """
    if not joint or not cmds.objExists(joint):
        return None
    curr = joint
    while True:
        parents = cmds.listRelatives(curr, parent=True, type="joint") or []
        if not parents:
            # Fallback to check any transform parent
            parents = cmds.listRelatives(curr, parent=True) or []
            if not parents:
                break
        curr = parents[0]
        # Check standard and FK control suffixes
        for suffix in ["_ctrl", "_fk_ctrl"]:
            ctrl_candidate = curr.split("|")[-1] + suffix
            if cmds.objExists(ctrl_candidate):
                return ctrl_candidate
    return None


def _delete_module_from_metadata(
        module_id, fallback_nodes=None, fallback_controls=None,
        protected_nodes=None, prefer_fallback=False):
    """
        Deletes module from metadata.
    :param module_id: module id
    :param fallback_nodes: list of fallback nodes
    :param fallback_controls: list of fallback controls
    :return: result
    """
    controls = (
        list(fallback_controls or [])
        if prefer_fallback
        else _get_module_controls_for_removal(module_id, fallback_controls)
    )
    # Old scenes frequently have an empty/stale module store. Merge the live
    # heuristic discovery before taking the snapshot so twist, finger, switch,
    # and alternate IK-handle controls are not silently omitted.
    controls = _unique_existing_nodes(
        list(controls) + get_module_controls(module_id), include_missing=True
    )
    rebuild_snapshot = capture_module_rebuild_identity(module_id, controls)
    _capture_orphaned_space_switch_roles(controls, module_id)
    for ctrl in controls:
        _delete_space_switch_for_ctrl(ctrl)

    meta = load_module_metadata(module_id)
    if prefer_fallback:
        nodes = list(fallback_nodes or [])
    else:
        nodes = meta.get("cleanup_nodes") or meta.get("nodes") or []
        if not nodes and meta:
            nodes = _discover_module_cleanup_nodes(module_id, meta)
        if not nodes:
            nodes = fallback_nodes or []
    protected = {
        _short_node_name(node) for node in (protected_nodes or []) if node
    }
    protected.update(
        _short_node_name(record.get("name"))
        for record in rebuild_snapshot.get("spaces", [])
        if record.get("name")
    )
    nodes = [
        node for node in nodes
        if not _is_rfl_pivot_joint(node)
        and _short_node_name(node) not in protected
    ]
    deleted = _safe_delete_nodes(nodes)
    clear_module_metadata(module_id)
    return deleted


def remove_arm_module(side, body_joint_map):
    """
        Remove rig nodes and space switches for the given arm side.
    :param side: left or right side (l/r)
    :param body_joint_map: body joint mapping dictionary
    :return: int
    """

    arm_ctrls = [
        f"{side}_lowerarm_pv_ctrl",
        f"{side}_hand_ik_ctrl",
        f"{side}_hand_ikHandle_ctrl",
        f"{side}_upperarm_fk_ctrl",
    ]
    nodes_to_delete = [
        f"{side}_upperarm_fk_ctrl_pad", f"{side}_lowerarm_fk_ctrl_pad", f"{side}_hand_fk_ctrl_pad",
        f"{side}_hand_ik_ctrl_pad", f"{side}_lowerarm_pv_ctrl_pad", f"{side}_hand_switch_ctrl_pad",
        f"{side}_upperarm_driver_pad", f"{side}_lowerarm_driver_pad", f"{side}_hand_driver_pad",
        f"{side}_upperarm_twist_surface_grp", f"{side}_upperarm_twist_surface", f"{side}_upperarm_twist_follicles",
        f"{side}_upperarm_twist_driver_pad",
        f"{side}_lowerarm_twist_surface_grp", f"{side}_lowerarm_twist_surface", f"{side}_lowerarm_twist_follicles",
        f"{side}_lowerarm_twist_driver_pad",
        f"{side}_arm_pv_handClav_space"
    ]
    fingers = ["thumb", "index", "middle", "ring", "pinky"]
    for f in fingers:
        for i in range(1, 6):
            nodes_to_delete.append(f"{side}_{f}_0{i}_ctrl_pad")
            nodes_to_delete.append(f"{side}_{f}_0{i}_driver_pad")

    side_label = "Left Arm" if side == "l" else "Right Arm"
    metadata = load_module_metadata(side_label)
    affected_joints = _metadata_joint_nodes(metadata)
    if not affected_joints:
        prefix = "Left" if side == "l" else "Right"
        affected_joints = [
            body_joint_map.get(slot, {}).get("joint")
            for slot in (f"{prefix}Arm", f"{prefix}ForeArm", f"{prefix}Hand")
        ] if body_joint_map else []
    joint_state = _capture_limb_joint_state(affected_joints)
    deleted = _delete_module_from_metadata(side_label, nodes_to_delete, arm_ctrls)
    _restore_limb_joint_state(joint_state)
    return deleted


def resolve_rfl_joints(side):
    """
    Resolve an existing reverse-foot hierarchy.

    Supports both the newer toe pivot name and older/manual ball pivot name:
        <side>_toe_RFL
        <side>_ball_RFL

    Returns joints in the order expected by build_rfl_ik_and_constraints:
        heel, outerBank, innerBank, toeTip, toe/ball, ankle

    Returns [] when a complete setup cannot be found.
    :param side: side
    :return: result
    """
    normalize_rfl_joint_suffixes(side=side)
    role_candidates = {
        "heel": [f"{side}_heel_RFL"],
        "outerBank": [
            f"{side}_outerBank_RFL",
            f"{side}_outer_bank_RFL",
        ],
        "innerBank": [
            f"{side}_innerBank_RFL",
            f"{side}_inner_bank_RFL",
        ],
        "toeTip": [
            f"{side}_toeTip_RFL",
            f"{side}_toe_tip_RFL",
        ],
        "toe": [
            f"{side}_toe_RFL",
            f"{side}_ball_RFL",
        ],
        "ankle": [f"{side}_ankle_RFL"],
    }

    resolved = {}

    for role, candidates in role_candidates.items():
        for candidate in candidates:
            matches = cmds.ls(candidate, long=True, type="joint") or []
            if len(matches) == 1:
                resolved[role] = matches[0]
                break
            if len(matches) > 1:
                raise RuntimeError(
                    f"Multiple joints match RFL role '{role}' for side '{side}': "
                    + ", ".join(matches)
                )

    required_roles = ("heel", "outerBank", "innerBank", "toeTip", "toe", "ankle")
    if any(role not in resolved for role in required_roles):
        return []

    return [
        resolved["heel"],
        resolved["outerBank"],
        resolved["innerBank"],
        resolved["toeTip"],
        resolved["toe"],
        resolved["ankle"],
    ]


def create_rfl_joints_template(side, ankle_jnt, toe_jnt, toe_tip_jnt):
    """
    Creates RFL template joints heel > outerBank > innerBank > toeTip > toe > ankle.
    :param side: side
    :param ankle_jnt: ankle jnt
    :param toe_jnt: toe jnt
    :param toe_tip_jnt: toe tip jnt
    :return: result
    """
    # 1. Gather positions
    ank_pos = cmds.xform(ankle_jnt, q=True, ws=True, t=True) if ankle_jnt and cmds.objExists(ankle_jnt) else [0, 1, 0]
    toe_pos = cmds.xform(toe_jnt, q=True, ws=True, t=True) if toe_jnt and cmds.objExists(toe_jnt) else [0, 0.2, 1]
    tip_pos = cmds.xform(toe_tip_jnt, q=True, ws=True, t=True) if toe_tip_jnt and cmds.objExists(toe_tip_jnt) else [0,
                                                                                                                    0.1,
                                                                                                                    1.5]

    # Side sign multiplier
    x_mult = 1.0 if side == "l" else -1.0

    # Positions for banks and heel (on floor Y=0 or same Y as toe)
    floor_y = 0.0
    heel_pos = [ank_pos[0], floor_y, ank_pos[2] - 1.5]
    outer_pos = [toe_pos[0] - (2.5 * x_mult), floor_y, toe_pos[2]]
    inner_pos = [toe_pos[0] + (2.5 * x_mult), floor_y, toe_pos[2]]

    # 2. Create the joint hierarchy
    cmds.select(cl=True)
    heel = cmds.joint(name=f"{side}_heel_RFL", p=heel_pos)
    outer = cmds.joint(name=f"{side}_outerBank_RFL", p=outer_pos)
    inner = cmds.joint(name=f"{side}_innerBank_RFL", p=inner_pos)
    tip = cmds.joint(name=f"{side}_toeTip_RFL", p=tip_pos)
    toe = cmds.joint(name=f"{side}_toe_RFL", p=toe_pos)
    ankle = cmds.joint(name=f"{side}_ankle_RFL", p=ank_pos)

    # Orient them to world (or clean rotation)
    for jnt in [heel, outer, inner, tip, toe, ankle]:
        cmds.setAttr(jnt + ".jointOrientX", 0)
        cmds.setAttr(jnt + ".jointOrientY", 0)
        cmds.setAttr(jnt + ".jointOrientZ", 0)

    return [heel, outer, inner, tip, toe, ankle]


def rig_leg_module(
        side, body_joint_map, parent_ctrl=None, snap_rfl=True, shoe_meshes=None
):
    """
        Rigs the Leg (IK/FK limb, Twist surface rigs, foot roll RFL, and switches).
    :param side: left or right side (l/r)
    :param body_joint_map: body joint mapping dictionary
    :param parent_ctrl: parent control node name
    :return: None
    """

    def j(slot):
        """
            J.
        :param slot: slot
        :return: result
        """
        return body_joint_map.get(slot, {}).get("joint") if body_joint_map else None

    leg_chain = []
    if body_joint_map and side in body_joint_map:
        leg_chain = body_joint_map[side]
    else:
        prefix = "Left" if side == "l" else "Right"
        up_leg = j(f"{prefix}UpLeg")
        leg = j(f"{prefix}Leg")
        foot = j(f"{prefix}Foot")
        toe = j(f"{prefix}ToeBase")
        toe_tip = None
        if toe and cmds.objExists(toe):
            kids = cmds.listRelatives(toe, c=True, type="joint") or []
            if kids:
                toe_tip = kids[0]
        leg_chain = [up_leg, leg, foot, toe, toe_tip]

    valid_leg = [l for l in leg_chain if l and cmds.objExists(l)]
    if len(valid_leg) < 3:
        leg_chain = [
            f"{side}_thigh",
            f"{side}_knee",
            f"{side}_ankle",
            f"{side}_toe",
            f"{side}_toeTip"
        ]
    else:
        while len(leg_chain) < 5:
            leg_chain.append(None)
        if not leg_chain[3] or not cmds.objExists(leg_chain[3]):
            leg_chain[3] = f"{side}_toe"
        if not leg_chain[4] or not cmds.objExists(leg_chain[4]):
            leg_chain[4] = f"{side}_toeTip"
    leg_chain = [l for l in leg_chain if l and cmds.objExists(l)]

    # Make Create/Rebuild idempotent. In particular, clean partial modules
    # where controls survived but an earlier build removed or failed before
    # recreating the FK/IK/driver chains. Otherwise Maya permits duplicate DAG
    # leaf names and the next color/constraint query becomes ambiguous.
    if _has_limb_build_artifacts((
        f"{side}_thigh_fk", f"{side}_thigh_fk_ctrl",
        f"{side}_ankle_ik_ctrl", f"{side}_knee_pv_ctrl",
        f"{side}_ankle_switch_ctrl",
    )):
        remove_leg_module(side, body_joint_map)

    hip_ctrl = parent_ctrl
    if not hip_ctrl:
        if cmds.objExists("hipswing_ctrl"):
            hip_ctrl = "hipswing_ctrl"
        elif cmds.objExists("pelvis_ctrl"):
            hip_ctrl = "pelvis_ctrl"
        else:
            hip_ctrl = "origin_ctrl"

    limb_data = {}
    if len(leg_chain) >= 3:
        limb_data = create_ik_fk_limb(leg_chain, hip_ctrl)

    side_prefix_title = "Left" if side == "l" else "Right"

    def get_twists(base_slot, count):
        """
            Gets twists.
        :param base_slot: base slot
        :param count: count
        :return: result
        """
        slots = [base_slot] + [f"Leaf{base_slot}{i}" for i in range(1, count)]
        if body_joint_map:
            twist_list = [body_joint_map.get(sl, {}).get("joint") for sl in slots]
        else:
            twist_list = []
        twist_list = [t for t in twist_list if t and cmds.objExists(t)]
        if not twist_list:
            name_base = base_slot.replace("Roll", "").lower()
            twist_list = [f"{side}_{name_base}_twist"] + [f"{side}_{name_base}_twist{i}" for i in range(1, count)]
            twist_list = [t for t in twist_list if cmds.objExists(t)]
        return twist_list

    thigh_joints = get_twists("LeftUpLegRoll" if side == "l" else "RightUpLegRoll", 4)
    if len(thigh_joints) >= 2 and cmds.objExists(f"{side}_thigh_driver"):
        setup_surface_rig_with_drivers(
            thigh_joints,
            loft_name=f"{side}_thigh_twist",
            offset=0.5,
            side=side,
            region="thigh",
            driver_follicle_indices=None,
            root_parent=f"{side}_thigh_driver"
        )

    knee_joints = get_twists("LeftLegRoll" if side == "l" else "RightLegRoll", 3)
    if len(knee_joints) >= 3 and cmds.objExists(f"{side}_knee_driver") and cmds.objExists(f"{side}_ankle_driver"):
        knee_ctrl_data = create_joint_controls(
            knee_joints,
            control_shape="arrow",
            root_parent=f"{side}_knee_driver",
            sub_ctrls=False,
            keep_constraint=True
        )
        # Knee-roll controls are authored at fixed positions along the lower
        # leg. Keep those positions proportional to the live knee-to-ankle
        # segment length so they follow stretch/compression, and clamp any
        # authored roll joint that starts beyond the ankle back to the end.
        lower_rest_distance = None
        lower_dimensions = (limb_data.get("stretch") or {}).get("dimensions") or []
        if len(lower_dimensions) > 1:
            lower_rest_shape = lower_dimensions[1].get("shape")
            if lower_rest_shape and cmds.objExists(lower_rest_shape + ".distance"):
                lower_rest_distance = cmds.getAttr(lower_rest_shape + ".distance")
        ankle_rest_joint = leg_chain[2] if len(leg_chain) > 2 else f"{side}_ankle"
        ankle_offset = cmds.getAttr(ankle_rest_joint + ".translateX")
        if lower_rest_distance is not None:
            ankle_offset = math.copysign(lower_rest_distance, ankle_offset or 1.0)
        ankle_driver_rest_x = cmds.getAttr(f"{side}_ankle_driver.translateX")

        # Knee roll controls are generated as a nested chain. Flatten each pad
        # beneath the knee driver using the control's actual pivot in the
        # driver's local frame; otherwise nested SDK/control offsets are
        # omitted from the stretch fraction and the twists collapse together.
        driver_world = _core.om.MMatrix(
            cmds.xform(f"{side}_knee_driver", query=True, worldSpace=True, matrix=True)
        )
        driver_inverse = driver_world.inverse()
        twist_count = min(len(knee_ctrl_data), len(knee_joints))
        knee_twist_rest_x = []
        for control_data in knee_ctrl_data[:twist_count]:
            ctrl = control_data.get("ctrl") if isinstance(control_data, dict) else None
            if not ctrl or not cmds.objExists(ctrl):
                knee_twist_rest_x.append(0.0)
                continue
            world_pos = cmds.xform(ctrl, query=True, worldSpace=True, translation=True)
            local_pos = _core.om.MPoint(*world_pos) * driver_inverse
            knee_twist_rest_x.append(float(local_pos.x))

        segment_length = abs(float(ankle_driver_rest_x or 0.0))
        if (twist_count >= 2 and segment_length > 1.0e-8
                and max(knee_twist_rest_x) - min(knee_twist_rest_x) < segment_length * 0.12):
            # If the authored/previously built pivots have collapsed together,
            # restore a planar, evenly distributed lower-leg twist chain.
            knee_twist_rest_x = [
                float(ankle_driver_rest_x) * (index + 1) / (twist_count + 1)
                for index in range(twist_count)
            ]

        for index, control_data in enumerate(knee_ctrl_data[:twist_count]):
            knee_pad = control_data.get("pad")
            if not knee_pad or not cmds.objExists(knee_pad):
                continue
            parent_if_needed(
                cmds, knee_pad, f"{side}_knee_driver", absolute=True
            )
            # Twists translate only along local X. Put each pivot on its own
            # pad and clear nested child offsets so stretch moves it correctly.
            for axis, value in zip("XYZ", (knee_twist_rest_x[index], 0.0, 0.0)):
                cmds.setAttr(f"{knee_pad}.translate{axis}", value)
            for child in (control_data.get("sdk"), control_data.get("ctrl")):
                if child and cmds.objExists(child):
                    for axis in "XYZ":
                        plug = f"{child}.translate{axis}"
                        if cmds.objExists(plug):
                            cmds.setAttr(plug, 0.0)

            if abs(ankle_offset) > 1.0e-8:
                pad_rest_x = knee_twist_rest_x[index]
                fraction = max(
                    0.0,
                    min(1.0, pad_rest_x / float(ankle_driver_rest_x or ankle_offset)),
                )
                stem = f"{side}_knee_roll{index + 1}_length"
                delta_node = cmds.createNode(
                    "plusMinusAverage", name=stem + "_delta_pma"
                )
                cmds.setAttr(delta_node + ".operation", 2)
                cmds.connectAttr(
                    f"{side}_ankle_driver.translateX",
                    delta_node + ".input1D[0]",
                    force=True,
                )
                cmds.setAttr(delta_node + ".input1D[1]", ankle_driver_rest_x)
                follow_node = cmds.createNode(
                    "multDoubleLinear", name=stem + "_fraction_mdl"
                )
                cmds.connectAttr(
                    delta_node + ".output1D",
                    follow_node + ".input1",
                    force=True,
                )
                cmds.setAttr(follow_node + ".input2", fraction)
                rest_node = cmds.createNode(
                    "addDoubleLinear", name=stem + "_rest_add"
                )
                cmds.setAttr(rest_node + ".input1", pad_rest_x)
                cmds.connectAttr(
                    follow_node + ".output", rest_node + ".input2", force=True
                )
                cmds.connectAttr(
                    rest_node + ".output", knee_pad + ".translateX", force=True
                )
        knee_twist = create_twist_driver(
            driver_bone=f"{side}_knee_driver",
            child_bone=f"{side}_ankle_driver",
            parent=f"{side}_knee_driver",
            surface=None
        )
        md_node = cmds.createNode("multiplyDivide", name=f"{side}_knee_twist_md")
        cmds.setAttr(f"{md_node}.operation", 1)

        cmds.setAttr(f"{md_node}.input2X", 0.333)
        cmds.setAttr(f"{md_node}.input2Y", 0.667)
        cmds.setAttr(f"{md_node}.input2Z", 1)

        # The aim-constrained helper has a non-zero rotateX in the authored
        # default pose (often several degrees). Distribute only the change
        # from that rest angle so knee twist influences remain unrotated at
        # rest and respond only to animator-driven twist.
        rest_angle = cmds.getAttr(f"{knee_twist}.rotateX")
        rest_delta = cmds.createNode(
            "plusMinusAverage",
            name=f"{side}_knee_twist_rest_delta_pma",
        )
        cmds.setAttr(f"{rest_delta}.operation", 2)
        cmds.connectAttr(
            f"{knee_twist}.rotateX",
            f"{rest_delta}.input1D[0]",
            force=True,
        )
        cmds.setAttr(f"{rest_delta}.input1D[1]", rest_angle)
        for idx, channel in enumerate(["X", "Y", "Z"]):
            cmds.connectAttr(
                f"{rest_delta}.output1D",
                f"{md_node}.input1{channel}",
                force=True,
            )

        for i, kj in enumerate(knee_joints):
            knee_sdk = knee_ctrl_data[i]["sdk"]
            output_attr = f"output{['X', 'Y', 'Z'][i]}"
            cmds.connectAttr(f"{md_node}.{output_attr}", f"{knee_sdk}.rotateX")

    rfl_joints = resolve_rfl_joints(side)
    # Use the exact duplicates returned by the limb builder. Reconstructing
    # names used to strip numeric suffixes (toe1 -> toe_ik), which could bind
    # the reverse-foot handles to a different or stale toe chain.
    built_ik_chain = list(limb_data.get("ik_chain") or [])
    ik_leg_joints = built_ik_chain[2:5] if len(built_ik_chain) >= 5 else []

    if ik_leg_joints and cmds.objExists(f"{side}_ankle_ik_ctrl"):
        if not rfl_joints:
            create_rfl_joints_template(
                side,
                leg_chain[2],
                leg_chain[3],
                leg_chain[4]
            )

            msg = (
                f"RFL (Reverse Foot Lock) joints were not found in the scene for the {side_prefix_title} Leg.\n\n"
                "A template joint hierarchy was created in the viewport.\n\n"
                "Position/orient the heel, outer bank, inner bank, toe tip, toe/ball, "
                "and ankle pivots, then click Continue Build."
            )

            dialog = custom_widgets.ModelessContinueDialog(
                "RFL Template Created",
                msg
            )

            if hasattr(dialog, "exec_non_modal"):
                result = dialog.exec_non_modal()
            elif hasattr(dialog, "exec_"):
                result = dialog.exec_()
            else:
                result = dialog.exec()

            if result not in ("Continue Build", True, 1):
                return

            rfl_joints = resolve_rfl_joints(side)

        if not rfl_joints:
            raise RuntimeError(
                f"Could not resolve a complete {side_prefix_title} Leg RFL hierarchy "
                "after template creation."
            )

        # Respect the UI snap option. Unconditional snapping overwrote
        # authored and footwear-aware RFL pivots during the full build.
        if snap_rfl:
            from maya_tools.Rigging import joint_placer
            rfl_snap = joint_placer.snap_reverse_foot_helpers_to_deformation_skeleton(
                sides=(side,), shoe_meshes=shoe_meshes
            )
            if side not in (rfl_snap.get("snapped_sides") or []):
                raise RuntimeError(
                    f"Could not snap the {side_prefix_title} Leg RFL pivots to "
                    "the finalized deformation foot before rebuilding the module."
                )
            rfl_joints = resolve_rfl_joints(side)

        if all(cmds.objExists(joint) for joint in ik_leg_joints):
            build_rfl_ik_and_constraints(
                side=side,
                ik_leg_ctrl=f"{side}_ankle_ik_ctrl",
                ik_leg_joints=ik_leg_joints,
                rfl_joints=rfl_joints
            )

    create_leg_space_switches(side, body_joint_map)

    leg_twist_joints = thigh_joints + knee_joints

    if cmds.objExists(f"{side}_ankle_switch_ctrl"):
        setup_show_twist_ctrls(
            side,
            "leg",
            twist_joints=leg_twist_joints
        )

    side_label = "Left Leg" if side == "l" else "Right Leg"
    save_module_metadata(side_label, {
        "joints": leg_chain,
        "twist_thigh": thigh_joints,
        "twist_knee": knee_joints,
        "parent": hip_ctrl,
        "cleanup_nodes": (limb_data.get("stretch") or {}).get("nodes", []),
        "built": True
    })
    # Do not rewrite skinCluster bindPreMatrix values during rig construction.
    # Those matrices are part of the authored bind pose; resetting only the
    # leg influences to their current world pose detaches the skinned leg from
    # the rest of the mesh. Keep the existing skin bind matrices unchanged.


def remove_leg_module(side, body_joint_map):
    """
        Remove rig nodes and RFL setups for the given leg side.
    :param side: left or right side (l/r)
    :param body_joint_map: body joint mapping dictionary
    :return: int
    """

    leg_label = "Left Leg" if side == "l" else "Right Leg"
    metadata = load_module_metadata(leg_label)
    affected_joints = _metadata_joint_nodes(metadata)
    if not affected_joints:
        prefix = "Left" if side == "l" else "Right"
        affected_joints = [
            body_joint_map.get(slot, {}).get("joint")
            for slot in (
                f"{prefix}UpLeg", f"{prefix}Leg",
                f"{prefix}Foot", f"{prefix}ToeBase",
            )
        ] if body_joint_map else []
    joint_state = _capture_limb_joint_state(affected_joints)

    preserve_rfl_pivot_joints(side)

    leg_ctrls = [
        f"{side}_thigh_fk_ctrl", f"{side}_knee_pv_ctrl",
        f"{side}_ankle_ik_ctrl", f"{side}_ankle_switch_ctrl",
    ]
    nodes_to_delete = [
        f"{side}_thigh_fk_ctrl_pad", f"{side}_knee_fk_ctrl_pad", f"{side}_ankle_fk_ctrl_pad",
        f"{side}_ankle_ik_ctrl_pad", f"{side}_knee_pv_ctrl_pad", f"{side}_ankle_switch_ctrl_pad",
        f"{side}_thigh_driver_pad", f"{side}_knee_driver_pad", f"{side}_ankle_driver_pad",
        f"{side}_thigh_twist_surface_grp", f"{side}_thigh_twist_surface", f"{side}_thigh_twist_follicles",
        f"{side}_thigh_twist_driver_pad",
        f"{side}_knee_twist_md", f"{side}_knee_twist_loc",
        f"{side}_knee_twist_rest_delta_pma",
        f"{side}_ankle_toe_ik", f"{side}_toe_toeTip_ik",
    ] + [
        f"{side}_knee_roll{i}_length_delta_pma"
        for i in range(1, 4)
    ] + [
        f"{side}_knee_roll{i}_length_fraction_mdl"
        for i in range(1, 4)
    ] + [
        f"{side}_knee_roll{i}_length_rest_add"
        for i in range(1, 4)
    ] + [
        f"{side}_leg_pv_footHip_space"
    ]
    side_prefix_title = "Left" if side == "l" else "Right"
    slots = ["LeftLegRoll"] + [f"Leaf{side_prefix_title}LegRoll{i}" for i in range(1, 3)]
    for sl in slots:
        jnt = body_joint_map.get(sl, {}).get("joint") if body_joint_map else None
        if jnt:
            nodes_to_delete.append(f"{jnt}_ctrl_pad")

    deleted = _delete_module_from_metadata(leg_label, nodes_to_delete, leg_ctrls)
    _restore_limb_joint_state(joint_state)
    return deleted


def _existing_joint_control(joint):
    """Resolve the control built for a mapped joint without changing its DAG path."""
    if joint:
        ctrl = _core._joint_control_base(joint) + "_ctrl"
        if cmds.objExists(ctrl):
            return ctrl
    return None


def rig_root_module(body_joint_map):
    """
        Builds the root origin control setup.
    :param body_joint_map: body joint mapping dictionary
    :return: None
    """
    root_jnt = (body_joint_map.get("Root") or {}).get("joint") if body_joint_map else None
    if not root_jnt or not cmds.objExists(root_jnt):
        root_jnt = "origin"
    if cmds.objExists(root_jnt):
        ctrl_name = create_joint_controls([root_jnt], control_shape="circle")[0]["ctrl"]
        if cmds.objExists(ctrl_name):
            scale_ctrl_cvs_local(ctrl_name, [25, 25, 25])
            orient_control_pad_to_world_safely(ctrl_name, root_jnt)
    save_module_metadata("Root / Origin", {
        "joints": [root_jnt],
        "parent": "",
        "built": True
    })


def remove_root_module(body_joint_map):
    """
        Removes the root origin control setup.
    :param body_joint_map: body joint mapping dictionary
    :return: int
    """
    root_jnt = (body_joint_map.get("Root") or {}).get("joint") if body_joint_map else None
    if not root_jnt:
        root_jnt = "origin"
    return _delete_module_from_metadata("Root / Origin", [root_jnt + "_ctrl_pad"], [root_jnt + "_ctrl"])


def rig_pelvis_module(body_joint_map, parent_ctrl=None):
    """
        Builds the pelvis and hipswing control setup.
    :param body_joint_map: body joint mapping dictionary
    :param parent_ctrl: parent control node name
    :return: None
    """
    pelvis_jnt = (body_joint_map.get("Hips") or {}).get("joint") if body_joint_map else None
    if not pelvis_jnt or not cmds.objExists(pelvis_jnt):
        pelvis_jnt = "pelvis"

    root_jnt = (body_joint_map.get("Root") or {}).get("joint") if body_joint_map else None
    if not root_jnt:
        root_jnt = "origin"
    root_p = parent_ctrl or _existing_joint_control(root_jnt)

    joints_used = []
    if cmds.objExists(pelvis_jnt):
        ctrl_name = create_joint_controls([pelvis_jnt], control_shape="circle", root_parent=root_p)[0]["ctrl"]
        if cmds.objExists(ctrl_name):
            scale_ctrl_cvs_local(ctrl_name, [25, 25, 25])
            orient_control_pad_to_world_safely(ctrl_name, pelvis_jnt)
        joints_used.append(pelvis_jnt)

    hip_swing = (body_joint_map.get("HipSwing") or {}).get("joint") if body_joint_map else None
    if not hip_swing or not cmds.objExists(hip_swing):
        hip_swing = "hipswing"

    if cmds.objExists(hip_swing):
        root_p_swing = _existing_joint_control(pelvis_jnt)
        swing_ctrl = create_joint_controls([hip_swing], control_shape="sphere", root_parent=root_p_swing)[0]["ctrl"]
        orient_control_pad_to_world_safely(swing_ctrl, hip_swing)
        joints_used.append(hip_swing)

    save_module_metadata("Pelvis & Hips", {
        "joints": joints_used,
        "parent": root_p or "",
        "built": True
    })


def remove_pelvis_module(body_joint_map):
    """
        Removes the pelvis and hipswing control setup.
    :param body_joint_map: body joint mapping dictionary
    :return: int
    """
    pelvis_jnt = (body_joint_map.get("Hips") or {}).get("joint") if body_joint_map else None
    if not pelvis_jnt:
        pelvis_jnt = "pelvis"

    hip_swing = (body_joint_map.get("HipSwing") or {}).get("joint") if body_joint_map else None
    if not hip_swing:
        hip_swing = "hipswing"

    nodes = [pelvis_jnt + "_ctrl_pad", hip_swing + "_ctrl_pad"]
    controls = [pelvis_jnt + "_ctrl", hip_swing + "_ctrl"]
    return _delete_module_from_metadata("Pelvis & Hips", nodes, controls)


def rig_spine_module(body_joint_map, parent_ctrl=None):
    """
        Builds the spine control setup.
    :param body_joint_map: body joint mapping dictionary
    :param parent_ctrl: parent control node name
    :return: None
    """
    def spine_slot_key(slot):
        match = re.fullmatch(r"Spine(\d*)", slot)
        return int(match.group(1) or 0) if match else 9999

    spine_joints = []
    if body_joint_map:
        for key in sorted(body_joint_map.keys(), key=spine_slot_key):
            if key.startswith("Spine") and not key.endswith("Tip"):
                jnt = body_joint_map[key].get("joint")
                if jnt and cmds.objExists(jnt):
                    spine_joints.append(jnt)
    if not spine_joints:
        spine_joints = ["spine1", "spine3", "spine5"]
    spine_joints = [s for s in spine_joints if cmds.objExists(s)]

    pelvis_jnt = body_joint_map.get("Hips", {}).get("joint") if body_joint_map else "pelvis"
    root_p = parent_ctrl or _existing_joint_control(pelvis_jnt)

    stretch_data = {"enabled": False, "nodes": []}
    eligible_for_spline = len(spine_joints) >= 3
    if eligible_for_spline:
        for parent_joint, child_joint in zip(spine_joints[:-1], spine_joints[1:]):
            actual_parent = cmds.listRelatives(child_joint, parent=True, type="joint", fullPath=True) or []
            expected_parent = cmds.ls(parent_joint, long=True) or [parent_joint]
            if not actual_parent or actual_parent[0] != expected_parent[0]:
                eligible_for_spline = False
                break

    pelvis_ctrl = _existing_joint_control(pelvis_jnt)
    eligible_for_spline = eligible_for_spline and bool(pelvis_ctrl)

    if spine_joints and eligible_for_spline:
        spine_tip = spine_joints[-1]
        spine_base = spine_joints[:-1]
        control_data = create_joint_controls(
            spine_base,
            control_shape="sphere",
            root_parent=root_p,
            sub_ctrls=True,
            # The spine joint basis maps local Z to world-side X. Align the
            # arrow CVs to local Z so their visible direction is sideways in
            # world space; rotating around local Z leaves them pointing up.
            sub_ctrl_shape_rotation_x=90.0,
            sub_ctrl_shape_rotation_z=0.0,
        )
        tip_root = control_data[-1]["ctrl"] if spine_base else root_p
        control_data.extend(create_joint_controls(
            [spine_tip],
            control_shape="sphere",
            root_parent=tip_root,
        ))
        stretch_data = setup_spine_segment_stretch(
            spine_joints,
            control_data,
            pelvis_ctrl,
            scale_reference=root_p or pelvis_ctrl,
        )
    elif spine_joints:
        spine_tip = spine_joints[-1]
        spine_base = spine_joints[:-1]
        if spine_base:
            control_data = create_joint_controls(
                spine_base,
                control_shape="sphere",
                root_parent=root_p,
                sub_ctrls=True,
                sub_ctrl_shape_rotation_x=90.0,
                sub_ctrl_shape_rotation_z=0.0,
            )
        tip_root = control_data[-1]["ctrl"] if spine_base else root_p
        if cmds.objExists(spine_tip):
            create_joint_controls([spine_tip], control_shape="sphere", root_parent=tip_root)

    save_module_metadata("Spine", {
        "joints": spine_joints,
        "parent": root_p or "",
        "stretch_enabled": bool(stretch_data.get("enabled")),
        "cleanup_nodes": stretch_data.get("nodes", []),
        "built": True
    })


def remove_spine_module(body_joint_map):
    """
        Removes the spine control setup.
    :param body_joint_map: body joint mapping dictionary
    :return: int
    """
    spine_joints = []
    if body_joint_map:
        for key in sorted(body_joint_map.keys()):
            if key.startswith("Spine"):
                jnt = body_joint_map[key].get("joint")
                if jnt:
                    spine_joints.append(jnt)
    if not spine_joints:
        spine_joints = ["spine1", "spine3", "spine5", "spine5_Tip"]
    nodes = [s + "_ctrl_pad" for s in spine_joints]
    controls = [s + "_ctrl" for s in spine_joints]
    return _delete_module_from_metadata("Spine", nodes, controls)


def rig_neck_module(body_joint_map, parent_ctrl=None):
    """
        Builds the neck control setup and space switches.
    :param body_joint_map: body joint mapping dictionary
    :param parent_ctrl: parent control node name
    :return: None
    """
    neck_joints = []
    if body_joint_map:
        for key in sorted(body_joint_map.keys()):
            if key.startswith("Neck"):
                jnt = body_joint_map[key].get("joint")
                if jnt and cmds.objExists(jnt):
                    neck_joints.append(jnt)

    # Auto-discover neck joints from head joint if mapping is empty
    if not neck_joints and body_joint_map:
        head_joint = body_joint_map.get("Head", {}).get("joint")
        if head_joint and cmds.objExists(head_joint):
            curr = head_joint
            discovered_neck = []
            stop_joint = body_joint_map.get("Spine2", {}).get("joint")
            if not stop_joint or not cmds.objExists(stop_joint):
                stop_joint = "spine5_Tip"
            while True:
                parents = cmds.listRelatives(curr, parent=True, type="joint") or []
                if not parents:
                    parents = cmds.listRelatives(curr, parent=True) or []
                    if not parents:
                        break
                curr = parents[0]
                if curr == stop_joint or "spine" in curr.lower():
                    break
                discovered_neck.append(curr)
            if discovered_neck:
                neck_joints = list(reversed(discovered_neck))

    if not neck_joints:
        neck_joints = ["neck1", "neck2"]
    neck_joints = [n for n in neck_joints if cmds.objExists(n)]

    spine_tip = body_joint_map.get("Spine2", {}).get("joint") if body_joint_map else "spine5_Tip"
    if not spine_tip or not cmds.objExists(spine_tip):
        spine_tip = "spine5_Tip"
    root_p = parent_ctrl or _existing_joint_control(spine_tip)
    if neck_joints:
        controls = create_joint_controls(joint_list=neck_joints, control_shape="circle", root_parent=root_p)
        neck_ctrl = controls[0]["ctrl"]
        if cmds.objExists(neck_ctrl):
            targets = [t for t in ["pelvis_ctrl", "origin_ctrl", root_p] if t and cmds.objExists(t)]
            if targets:
                enum_names = build_enum_names_for_space_targets(targets, side=None)
                create_space_switch(driven=neck_ctrl, targets=targets, attr_name="space", constraint_type="orient",
                                    enum_names=enum_names)

    save_module_metadata("Neck", {
        "joints": neck_joints,
        "parent": root_p or "",
        "built": True
    })


def remove_neck_module(body_joint_map):
    """
        Removes the neck control setup.
    :param body_joint_map: body joint mapping dictionary
    :return: int
    """
    neck_joints = []
    if body_joint_map:
        for key in sorted(body_joint_map.keys()):
            if key.startswith("Neck"):
                jnt = body_joint_map[key].get("joint")
                if jnt:
                    neck_joints.append(jnt)
    if not neck_joints:
        neck_joints = ["neck1", "neck2"]
    nodes = [n + "_ctrl_pad" for n in neck_joints]
    controls = [n + "_ctrl" for n in neck_joints]
    return _delete_module_from_metadata("Neck", nodes, controls)


def rig_head_module(body_joint_map, face_joint_map=None, parent_ctrl=None):
    """
        Builds the head control setup and space switches.
    :param body_joint_map: body joint mapping dictionary
    :param face_joint_map: face joint mapping dictionary
    :param parent_ctrl: parent control node name
    :return: None
    """
    head_joint = body_joint_map.get("Head", {}).get("joint") if body_joint_map else None
    if not head_joint or not cmds.objExists(head_joint):
        head_joint = "head1"

    neck_tip = body_joint_map.get("Neck1", {}).get("joint") if body_joint_map else "neck2"
    if not neck_tip or not cmds.objExists(neck_tip):
        neck_tip = "neck2"
    root_p = parent_ctrl or _existing_joint_control(neck_tip)

    head_ctrl = None
    if cmds.objExists(head_joint):
        controls = create_joint_controls(joint_list=[head_joint], control_shape="circle", root_parent=root_p)
        head_ctrl = controls[0]["ctrl"]
        if cmds.objExists(head_ctrl):
            targets = [t for t in ["pelvis_ctrl", "origin_ctrl", root_p] if t and cmds.objExists(t)]
            if targets:
                enum_names = build_enum_names_for_space_targets(targets, side=None)
                create_space_switch(driven=head_ctrl, targets=targets, attr_name="space", constraint_type="orient",
                                    enum_names=enum_names)
    jaw_joint = _mapped_existing_joint(face_joint_map, "Jaw")
    if jaw_joint and head_ctrl and cmds.objExists(head_ctrl):
        create_joint_controls(
            joint_list=[jaw_joint],
            control_shape="circle",
            root_parent=head_ctrl
        )
    save_module_metadata("Head", {
        "joints": [head_joint],
        "parent": root_p or "",
        "built": True
    })


def remove_head_module(body_joint_map):
    """
        Removes the head control setup.
    :param body_joint_map: body joint mapping dictionary
    :return: int
    """
    head_joint = body_joint_map.get("Head", {}).get("joint") if body_joint_map else "head1"
    return _delete_module_from_metadata("Head", [head_joint + "_ctrl_pad"], [head_joint + "_ctrl"])


def rig_clavicle_module(side, body_joint_map, parent_ctrl=None):
    """
        Builds the Clavicle control setup.
    :param side: left or right side (l/r)
    :param body_joint_map: body joint mapping dictionary
    :param parent_ctrl: parent control node name
    :return: None
    """
    side_prefix_title = "Left" if side == "l" else "Right"
    clav_jnt = body_joint_map.get(f"{side_prefix_title}Shoulder", {}).get("joint") if body_joint_map else None
    if not clav_jnt or not cmds.objExists(clav_jnt):
        clav_jnt = f"{side}_clavicle"

    if not clav_jnt or not cmds.objExists(clav_jnt):
        return

    spine_tip = body_joint_map.get("Spine2", {}).get("joint") if body_joint_map else "spine5_Tip"
    if not spine_tip or not cmds.objExists(spine_tip):
        spine_tip = "spine5_Tip"
    spine_tip_ctrl = parent_ctrl or _existing_joint_control(spine_tip)

    clav_ctrl = f"{side}_clavicle_ctrl"
    if not cmds.objExists(clav_ctrl):
        created = create_joint_controls(
            [clav_jnt],
            control_shape="cube",
            root_parent=spine_tip_ctrl
        )
        if created:
            clav_ctrl = created[0]["ctrl"]
            # If arm exists, snap clavicle control to upper arm position
            upperarm_slot = f"{side_prefix_title}Arm"
            upperarm = body_joint_map.get(upperarm_slot, {}).get("joint") if body_joint_map else None
            if upperarm and cmds.objExists(upperarm):
                snap_ctrl_cvs_to_child(clav_ctrl, upperarm)

    save_module_metadata(f"{side_prefix_title} Clavicle", {
        "joints": [clav_jnt],
        "parent": spine_tip_ctrl or "",
        "built": True
    })


def remove_clavicle_module(side, body_joint_map):
    """
        Removes the Clavicle control setup.
    :param side: left or right side (l/r)
    :param body_joint_map: body joint mapping dictionary
    :return: int
    """
    side_prefix_title = "Left" if side == "l" else "Right"
    clav_jnt = body_joint_map.get(f"{side_prefix_title}Shoulder", {}).get("joint") if body_joint_map else None
    if not clav_jnt:
        clav_jnt = f"{side}_clavicle"

    return _delete_module_from_metadata(
        f"{side_prefix_title} Clavicle",
        [f"{side}_clavicle_ctrl_pad"],
        [f"{side}_clavicle_ctrl"]
    )



# Core functions resolve these later lifecycle helpers at call time.
_core._delete_space_switch_for_ctrl = _delete_space_switch_for_ctrl
_core._safe_delete_nodes = _safe_delete_nodes
_core._short_node_name = _short_node_name
_core.duplicate_static_hierarchy = duplicate_static_hierarchy
_core.load_module_metadata = load_module_metadata
