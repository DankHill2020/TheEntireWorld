"""
joint_placer.py

Production-oriented automatic biped joint placement for Maya.

Design goal:
    mesh -> generated skeleton -> setup_hik-owned body/face maps

This module intentionally does NOT define its own HIK map. It creates joints with
names that setup_hik.guess_joint_map_from_root() already understands, then asks
setup_hik to build the mapping used by create_rig.py.

The placement pipeline is deliberately hybrid. A proportional template or an
optional learned-landmark provider proposes anatomical locations; mesh
cross-sections then recenter those proposals, and an independent inside-volume
query validates every result. This follows the production pattern of treating
ML as a proposal source rather than allowing an unverified prediction to become
a rig joint.
"""

from __future__ import annotations

import json
import hashlib
import heapq
import math
from pathlib import Path
import re
import struct
from statistics import median
from contextvars import ContextVar
from functools import wraps
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import maya.cmds as cmds
import maya.api.OpenMaya as om

from maya_tools.Rigging.mocap import setup_hik
from maya_tools.Rigging import rig_template
from maya_tools.Rigging import joint_placement_ml
from maya_tools.Rigging.joint_placement_topology import mesh_topology_fingerprint
from maya_tools.Rigging.create_rig_core import normalize_rfl_joint_suffixes
from maya_tools.Rigging.undo_utils import undoable
from maya_tools.Rigging.temp_cleanup import cleanup_temp_bones


from maya_tools.Rigging.placement import (
    skeleton_layout as _skeleton_layout,
    mesh_sections as _mesh_sections,
    body_landmarks as _body_landmarks,
    joint_mapping as _joint_mapping,
    template_points as _template_points,
    reference_meshes as _reference_meshes,
    joint_axes as _joint_axes,
    reference_landmarks as _reference_landmarks,
    scene_face_landmarks as _scene_face_landmarks,
    skeleton_creation as _skeleton_creation,
    finger_bend as _finger_bend,
    arm_fit as _arm_fit,
    body_fit as _body_fit,
    spine_and_face_orientation as _spine_and_face_orientation,
    face_fit as _face_fit,
    reverse_foot as _reverse_foot,
    joint_roll as _joint_roll,
    hand_fit as _hand_fit,
    leg_and_pelvis_fit as _leg_and_pelvis_fit,
    finger_axes as _finger_axes,
    bend_axes as _bend_axes,
    placement_checks as _placement_checks,
    spine_and_limb_alignment as _spine_and_limb_alignment,
    limb_orientation as _limb_orientation,
    mapped_skeleton_fit as _mapped_skeleton_fit,
)

# Maya reloads these in dependency order before refreshing this module.
_PLACEMENT_MODULES = (
    _skeleton_layout,
    _mesh_sections,
    _body_landmarks,
    _joint_mapping,
    _template_points,
    _reference_meshes,
    _joint_axes,
    _reference_landmarks,
    _scene_face_landmarks,
    _skeleton_creation,
    _finger_bend,
    _arm_fit,
    _body_fit,
    _spine_and_face_orientation,
    _face_fit,
    _reverse_foot,
    _joint_roll,
    _hand_fit,
    _leg_and_pelvis_fit,
    _finger_axes,
    _bend_axes,
    _placement_checks,
    _spine_and_limb_alignment,
    _limb_orientation,
    _mapped_skeleton_fit,
)

from maya_tools.Rigging.placement.skeleton_layout import (
    Vector3 as Vector3,
    GENERATED_ATTR as GENERATED_ATTR,
    POSE_ATTR as POSE_ATTR,
    POSE_ANGLE_ATTR as POSE_ANGLE_ATTR,
    TEMPLATE_SCALE_ATTR as TEMPLATE_SCALE_ATTR,
    RFL_SCALE_ATTR as RFL_SCALE_ATTR,
    RFL_SNAP_STAGE_ATTR as RFL_SNAP_STAGE_ATTR,
    PELVIS_RIDGE_STAGE_ATTR as PELVIS_RIDGE_STAGE_ATTR,
    PELVIS_RIDGE_LIFT_ATTR as PELVIS_RIDGE_LIFT_ATTR,
    PELVIS_RIDGE_THIGH_INSET_ATTR as PELVIS_RIDGE_THIGH_INSET_ATTR,
    TEMPLATE_SOURCE_ATTR as TEMPLATE_SOURCE_ATTR,
    PLACEMENT_MESH_ATTR as PLACEMENT_MESH_ATTR,
    PLACEMENT_MESH_MESSAGE_ATTR as PLACEMENT_MESH_MESSAGE_ATTR,
    PLACEMENT_MESH_SIGNATURE_ATTR as PLACEMENT_MESH_SIGNATURE_ATTR,
    BEND_AXIS_ATTR as BEND_AXIS_ATTR,
    BEND_PLANE_ATTR as BEND_PLANE_ATTR,
    TEMPLATE_KNEE_BEND_AXIS_ATTR as TEMPLATE_KNEE_BEND_AXIS_ATTR,
    STUDIO_TEMPLATE_KNEE_BEND_AXIS as STUDIO_TEMPLATE_KNEE_BEND_AXIS,
    BEND_POLICY_ATTR as BEND_POLICY_ATTR,
    DETAIL_REPORT_ATTR as DETAIL_REPORT_ATTR,
    HAND_FIT_REPORT_ATTR as HAND_FIT_REPORT_ATTR,
    STUDIO_VOLUME_REPORT_ATTR as STUDIO_VOLUME_REPORT_ATTR,
    REFERENCE_ATLAS_ATTR as REFERENCE_ATLAS_ATTR,
    PLANAR_TOLERANCE as PLANAR_TOLERANCE,
    STUDIO_CLAVICLE_LIFT_HEIGHT_RATIO as STUDIO_CLAVICLE_LIFT_HEIGHT_RATIO,
    STUDIO_KNEE_DROP_HEIGHT_RATIO as STUDIO_KNEE_DROP_HEIGHT_RATIO,
    STUDIO_FOOT_OUTWARD_HEIGHT_RATIO as STUDIO_FOOT_OUTWARD_HEIGHT_RATIO,
    STUDIO_PELVIS_RIDGE_LIFT_HEIGHT_RATIO as STUDIO_PELVIS_RIDGE_LIFT_HEIGHT_RATIO,
    STUDIO_WRIST_DORSAL_FRACTION as STUDIO_WRIST_DORSAL_FRACTION,
    STUDIO_KNEE_PREFERRED_FLEXION_DEGREES as STUDIO_KNEE_PREFERRED_FLEXION_DEGREES,
    STUDIO_THIGH_INSET_HEIGHT_RATIO as STUDIO_THIGH_INSET_HEIGHT_RATIO,
    DEFAULT_PLACEMENT_TEMPLATE as DEFAULT_PLACEMENT_TEMPLATE,
    DEFAULT_SKIN_WEIGHT_DIR as DEFAULT_SKIN_WEIGHT_DIR,
    PlacementFrame as PlacementFrame,
    PlacementResult as PlacementResult,
    PlacementPreview as PlacementPreview,
    MeshPlacementReport as MeshPlacementReport,
    BIPED_PROPORTIONS as BIPED_PROPORTIONS,
    PARENT_MAP as PARENT_MAP,
    BUILD_ORDER as BUILD_ORDER,
    TEMPLATE_CORE_JOINTS as TEMPLATE_CORE_JOINTS,
    HIGH_RES_TEMPLATE_SIGNATURE as HIGH_RES_TEMPLATE_SIGNATURE,
    INTERNAL_HEAD_REFERENCE_JOINTS as INTERNAL_HEAD_REFERENCE_JOINTS,
    REFERENCE_TOE_JOINTS as REFERENCE_TOE_JOINTS,
    STUDIO_LEG_MIRROR_SUFFIXES as STUDIO_LEG_MIRROR_SUFFIXES,
    NON_DEFORM_PLACEMENT_ROLES as NON_DEFORM_PLACEMENT_ROLES,
    HIK_CORE_PLACEMENT_SLOTS as HIK_CORE_PLACEMENT_SLOTS,
    REQUIRED_MAPPED_PLACEMENT_SLOTS as REQUIRED_MAPPED_PLACEMENT_SLOTS,
    PLACEMENT_SECTION_AXES as PLACEMENT_SECTION_AXES,
)
from maya_tools.Rigging.placement.mesh_sections import (
    _as_mesh_transform as _as_mesh_transform,
    get_mesh_bounds as get_mesh_bounds,
    _mesh_dag_path as _mesh_dag_path,
    analyze_mesh_for_joint_placement as analyze_mesh_for_joint_placement,
    _deduplicate_sorted as _deduplicate_sorted,
    _pair_intersection_intervals as _pair_intersection_intervals,
    _choose_interval as _choose_interval,
    _recenter_along_direction as _recenter_along_direction,
    _place_along_direction_fraction as _place_along_direction_fraction,
    MeshInteriorQuery as MeshInteriorQuery,
    _MESH_INTERIOR_QUERY_CACHE as _MESH_INTERIOR_QUERY_CACHE,
    _cached_mesh_interior_query as _cached_mesh_interior_query,
    clear_mesh_query_cache as clear_mesh_query_cache,
    point_from_normalized_bounds as point_from_normalized_bounds,
    _logical_mesh_bounds as _logical_mesh_bounds,
    _depth_centered_inside_point as _depth_centered_inside_point,
    _bounded_move_inside as _bounded_move_inside,
)
from maya_tools.Rigging.placement.body_landmarks import (
    _joint_position_as_vector as _point_vector,
    classify_arm_pose as classify_arm_pose,
    _interpolate_axis_value as _line_value_at,
    enforce_limb_planarity as enforce_limb_planarity,
    refine_shoulder_landmarks as refine_shoulder_landmarks,
    refine_leg_landmarks as refine_leg_landmarks,
    refine_foot_landmarks as refine_foot_landmarks,
    _sanitize_studio_template_core_points as _sanitize_studio_template_core_points,
    measure_planar_deviation as measure_planar_deviation,
)
from maya_tools.Rigging.placement.joint_mapping import (
    _FIT_CACHE as _FIT_CACHE,
    _placement_operation as _placement_operation,
    _short_name as _short_name,
    _template_namespace_prefix as _template_namespace_prefix,
    _find_template_joint as _find_template_joint,
    is_studio_template_skeleton as is_studio_template_skeleton,
    _ResolvedBodyMap as _ResolvedBodyMap,
    _joint_name_from_slot as _slot_value,
    resolve_placement_mapping as resolve_placement_mapping,
    _mapped_joint as _mapped_joint,
    placement_frame_from_mapping as placement_frame_from_mapping,
    mapped_anatomical_joints as mapped_anatomical_joints,
    mapped_hierarchy_missing_slots as mapped_hierarchy_missing_slots,
    mapped_hierarchy_requested as mapped_hierarchy_requested,
    _common_mapped_root as _common_mapped_root,
    mapped_studio_template_namespace as mapped_studio_template_namespace,
    _bind_studio_roles as _bind_studio_roles,
    _mapped_eye_nodes,
    _mapped_finger_chains as _mapped_finger_chains,
    _multiply_joint_local_translations as _multiply_joint_local_translations,
)
from maya_tools.Rigging.placement.template_points import (
    _TEMPLATE_POINT_CACHE as _TEMPLATE_POINT_CACHE,
    _TEMPLATE_AXIS_CACHE as _TEMPLATE_AXIS_CACHE,
    extract_studio_template_core_points as extract_studio_template_core_points,
    extract_studio_template_joint_axes as extract_studio_template_joint_axes,
    solve_studio_template_points as solve_studio_template_points,
)
from maya_tools.Rigging.placement.reference_meshes import (
    _mesh_topology_for_current_fit as _fit_fingerprint,
    _load_reference_placement_corpus as _load_reference_placement_corpus,
    _reference_shape_distance as _reference_shape_distance,
    _rank_reference_entries as _rank_reference_entries,
    _solve_linear_system_4x4 as _solve_linear_system_4x4,
    _affine_transfer_point as _affine_transfer_point,
    _topology_reference_matches_mesh as _topology_reference_matches_mesh,
    PELVIC_TOPOLOGY_JOINTS as PELVIC_TOPOLOGY_JOINTS,
    _transfer_pelvic_reference as _transfer_pelvic_reference,
    _transfer_digit_reference as _transfer_digit_reference,
    solve_topology_reference_points as solve_topology_reference_points,
    solve_studio_reference_points as solve_studio_reference_points,
    _supported_studio_spine,
)
from maya_tools.Rigging.placement.joint_axes import (
    _joint_world_axes as _joint_world_axes,
    _set_joint_world_matrix,
    _rotate_vector_between_directions as _rotate_vector_between_directions,
    _joint_translation_is_editable as _joint_translation_is_editable,
    _set_joint_world_translation as _set_joint_world_translation,
    _set_joint_world_translation_preserving_children as _set_joint_world_translation_preserving_children,
    _set_joint_world_basis_preserving_children as _set_joint_world_basis_preserving_children,
    _set_joint_local_rotation_preserving_children as _set_joint_local_rotation_preserving_children,
    _studio_joint_keys,
    _orient_joint_x_to_child as _orient_joint_x_to_child,
    _orient_joint_x_to_world_direction as _orient_joint_x_to_world_direction,
    _orient_joint_with_world_z_hinge as _orient_joint_with_world_z_hinge,
    _wrap_angle_to_half_turn as _bounded_degrees,
    _move_joint_orientation_to_rotate as _move_joint_orientation_to_rotate,
    move_all_studio_joint_orientation_to_rotate as move_all_studio_joint_orientation_to_rotate,
    _capture_studio_joint_positions as _capture_studio_joint_positions,
    _capture_studio_joint_world_matrices as _capture_studio_joint_world_matrices,
    _restore_studio_joint_world_matrices as _restore_studio_joint_world_matrices,
    _restore_studio_joint_world_positions as _restore_studio_joint_world_positions,
    unlock_studio_joint_channels as unlock_studio_joint_channels,
)
from maya_tools.Rigging.placement.reference_landmarks import (
    _align_displaced_digits,
    _reference_entries_matching_mesh_topology as _reference_entries_matching_mesh_topology,
    solve_reference_thumb_dorsal_vectors as solve_reference_thumb_dorsal_vectors,
    solve_reference_thumb_knuckle_z_vectors as solve_reference_thumb_knuckle_z_vectors,
    solve_reference_eyelid_tip_points as solve_reference_eyelid_tip_points,
    solve_reference_eye_centers as solve_reference_eye_centers,
    smooth_reference_eyelid_tip_points as smooth_reference_eyelid_tip_points,
    solve_reference_detail_points as solve_reference_detail_points,
    _solve_reference_proportional_joint_points as _solve_reference_proportional_joint_points,
    solve_reference_internal_head_points as solve_reference_internal_head_points,
    solve_reference_toe_points as solve_reference_toe_points,
    solve_reference_corpus_points as solve_reference_corpus_points,
)
from maya_tools.Rigging.placement.scene_face_landmarks import (
    _scene_mesh_vertices as _scene_mesh_vertices,
    _scene_feature_meshes as _scene_feature_meshes,
    _point_cloud_bounds_center as _point_cloud_bounds_center,
    solve_scene_eye_mesh_centers as solve_scene_eye_mesh_centers,
    solve_scene_oral_mesh_points as solve_scene_oral_mesh_points,
    solve_scene_brow_mesh_points as solve_scene_brow_mesh_points,
    fit_studio_scene_feature_joints as fit_studio_scene_feature_joints,
    fit_studio_face_pivots_to_mesh as fit_studio_face_pivots_to_mesh,
)
from maya_tools.Rigging.placement.skeleton_creation import (
    _is_generated_joint as _is_generated_joint,
    _tag_generated_joint as _tag_generated_joint,
    _set_string_attr as _set_string_attr,
    _set_float_attr as _set_float_attr,
    _connect_placement_mesh as _connect_placement_mesh,
    _placement_mesh_signature as _placement_mesh_signature,
    _approved_placement_matches_mesh as _approved_placement_matches_mesh,
    _legacy_studio_pose_matches_mesh as _legacy_studio_pose_matches_mesh,
    tag_pose_metadata as tag_pose_metadata,
    delete_existing_generated_skeleton as delete_existing_generated_skeleton,
    create_joint as create_joint,
    orient_skeleton as orient_skeleton,
    _world_align_joint_preserving_children as _world_align_joint_preserving_children,
    world_align_origin_and_pelvis as world_align_origin_and_pelvis,
    zero_origin_translation_preserving_children as zero_origin_translation_preserving_children,
    build_skeleton_from_points as build_skeleton_from_points,
    make_hik_maps_from_root as make_hik_maps_from_root,
    CORE_HIK_SLOTS as CORE_HIK_SLOTS,
    validate_body_joint_map as validate_body_joint_map,
    _artist_guide as _artist_guide,
    create_guides_from_points as create_guides_from_points,
    delete_auto_joint_guides as delete_auto_joint_guides,
)
from maya_tools.Rigging.placement.finger_bend import (
    _finger_plane_normal as _finger_plane_normal,
    _finger_chain as _finger_chain,
    _project_joint_chain_to_plane as _project_joint_chain_to_plane,
    _projected_chain_plane_deviation as _projected_chain_plane_deviation,
    _project_finger_chain_to_tip_plane as _project_finger_chain_to_tip_plane,
    _studio_fingertip_center_offsets as _studio_fingertip_center_offsets,
    fit_studio_fingertips_to_mesh_sections as fit_studio_fingertips_to_mesh_sections,
    _enforce_no_reverse_finger_bend as _enforce_no_reverse_finger_bend,
    enforce_studio_finger_planarity as enforce_studio_finger_planarity,
    _align_mild_studio_digit_bend as _align_mild_studio_digit_bend,
    _studio_finger_chains as _studio_finger_chains,
)
from maya_tools.Rigging.placement.arm_fit import (
    fit_studio_arm_red_dot_refinement as fit_studio_arm_red_dot_refinement,
    fit_studio_arm_hand_from_reference as fit_studio_arm_hand_from_reference,
    _find_studio_elbow_section as _find_studio_elbow_section,
    fit_studio_elbow_pivots_to_mesh as fit_studio_elbow_pivots_to_mesh,
    fit_studio_arm_hinge_plane_to_mesh as fit_studio_arm_hinge_plane_to_mesh,
)
from maya_tools.Rigging.placement.body_fit import (
    solve_mapped_hierarchy_points as solve_mapped_hierarchy_points,
    solve_basic_biped_points as solve_basic_biped_points,
    validate_points_inside_mesh as validate_points_inside_mesh,
    straighten_core_spine_points as straighten_core_spine_points,
    validate_anatomical_layout as validate_anatomical_layout,
    solve_production_biped_points as solve_production_biped_points,
)
from maya_tools.Rigging.placement.spine_and_face_orientation import (
    orient_studio_single_child_chains as orient_studio_single_child_chains,
    orient_studio_eyelid_chains_to_tips as orient_studio_eyelid_chains_to_tips,
    orient_studio_spine_vertical as orient_studio_spine_vertical,
    orient_studio_root_pelvis_hipswing_y_up as orient_studio_root_pelvis_hipswing_y_up,
    orient_studio_head_chains as orient_studio_head_chains,
    orient_studio_neck1_grid_standard as orient_studio_neck1_grid_standard,
    orient_studio_center_face_grid_axes as orient_studio_center_face_grid_axes,
    fit_studio_neck_head_jaw_relative as fit_studio_neck_head_jaw_relative,
    orient_studio_teeth_scene_y_up as orient_studio_teeth_scene_y_up,
    orient_studio_brow_joints as orient_studio_brow_joints,
    zero_studio_eyelid_tip_rotates as zero_studio_eyelid_tip_rotates,
    orient_studio_surface_face_joints as orient_studio_surface_face_joints,
    orient_studio_face_local_y_up as orient_studio_face_local_y_up,
)
from maya_tools.Rigging.placement.face_fit import (
    fit_studio_brow_end_joints_to_surface as fit_studio_brow_end_joints_to_surface,
    fit_studio_brows_from_left_profile as fit_studio_brows_from_left_profile,
    fit_studio_brow_arcs_to_surface as fit_studio_brow_arcs_to_surface,
    fit_studio_lip_joints_to_surface as fit_studio_lip_joints_to_surface,
    fit_studio_eyelid_joints_to_surface as fit_studio_eyelid_joints_to_surface,
)
from maya_tools.Rigging.placement.reverse_foot import (
    _orient_reverse_foot_ik_chain as _orient_reverse_foot_ik_chain,
    _fit_reverse_foot_chain as _fit_reverse_foot_chain,
    _reverse_foot_source_mesh as _reverse_foot_source_mesh,
    _mesh_candidate_for_foot as _mesh_candidate_for_foot,
    _solve_reverse_foot_ground_pivots as _solve_reverse_foot_ground_pivots,
    _mirror_reverse_foot_ground_pivots_if_symmetric as _mirror_reverse_foot_ground_pivots_if_symmetric,
    snap_reverse_foot_helpers_to_deformation_skeleton as snap_reverse_foot_helpers_to_deformation_skeleton,
    snap_all_reverse_foot_helpers_after_t_pose as snap_all_reverse_foot_helpers_after_t_pose,
)
from maya_tools.Rigging.placement.joint_roll import (
    solve_reference_joint_roll_vectors as solve_reference_joint_roll_vectors,
    solve_template_joint_roll_vectors as solve_template_joint_roll_vectors,
    _reference_roll_basis as _reference_roll_basis,
    _reference_z_basis as _reference_z_basis,
    _configure_preferred_bend_axis as _configure_preferred_bend_axis,
    capture_current_pose_as_preferred_angles as capture_current_pose_as_preferred_angles,
)
from maya_tools.Rigging.placement.hand_fit import (
    _fit_studio_wrist as _fit_studio_wrist,
    _studio_digit_surface_rows as _studio_digit_surface_rows,
    _studio_thumb_tip_from_sections as _studio_thumb_tip_from_sections,
    _studio_digit_tip_from_row as _studio_digit_tip_from_row,
    _fit_studio_hand_from_reference as _fit_studio_hand_from_reference,
    fit_studio_hand_joints as fit_studio_hand_joints,
    fit_studio_distal_thumb_joints as fit_studio_distal_thumb_joints,
    fit_studio_thumb_root_depth as fit_studio_thumb_root_depth,
    fit_studio_finger_knuckle_height as fit_studio_finger_knuckle_height,
)
from maya_tools.Rigging.placement.leg_and_pelvis_fit import (
    _fit_studio_twist_segments as _fit_studio_twist_segments,
    mirror_studio_right_leg_from_left as mirror_studio_right_leg_from_left,
    _same_side_interval as _same_side_interval,
    refine_studio_core_targets_for_mesh as refine_studio_core_targets_for_mesh,
    _fit_studio_feet_to_volume as _fit_studio_feet_to_volume,
    fit_studio_foot_front_flare as fit_studio_foot_front_flare,
    fit_studio_toe_pivots_to_volume as fit_studio_toe_pivots_to_volume,
    align_studio_thigh_roots_to_pelvis_depth as align_studio_thigh_roots_to_pelvis_depth,
    fit_studio_toe_tips_to_ground as fit_studio_toe_tips_to_ground,
    ground_studio_toe_tips_by_rotation as ground_studio_toe_tips_by_rotation,
    refine_studio_pelvic_region as refine_studio_pelvic_region,
    refine_studio_digit_local_sections as refine_studio_digit_local_sections,
    fit_studio_pelvis_ridge as fit_studio_pelvis_ridge,
    fit_studio_detail_joints_to_volume as fit_studio_detail_joints_to_volume,
)
from maya_tools.Rigging.placement.finger_axes import (
    orient_studio_digit_chains as orient_studio_digit_chains,
)
from maya_tools.Rigging.placement.bend_axes import (
    configure_studio_bend_axes as configure_studio_bend_axes,
    configure_studio_elbow_bend_axes_from_channels as configure_studio_elbow_bend_axes_from_channels,
    zero_studio_elbow_bind_rotations as zero_studio_elbow_bind_rotations,
    enforce_studio_joint_dof_policy as enforce_studio_joint_dof_policy,
    zero_studio_digit_non_curl_rotations as zero_studio_digit_non_curl_rotations,
    enforce_studio_thumb_z_only_rotates as enforce_studio_thumb_z_only_rotates,
    capture_studio_template_knee_bend_axes as capture_studio_template_knee_bend_axes,
    _studio_knee_hinge_direction as _studio_knee_hinge_direction,
    configure_mapped_bend_axes as configure_mapped_bend_axes,
)
from maya_tools.Rigging.placement.placement_checks import (
    validate_studio_final_joint_placement as validate_studio_final_joint_placement,
)
from maya_tools.Rigging.placement.spine_and_limb_alignment import (
    align_studio_leg_front_projection as align_studio_leg_front_projection,
    align_studio_palm_to_elbow_plane as align_studio_palm_to_elbow_plane,
    align_studio_knees_to_final_mesh_line as align_studio_knees_to_final_mesh_line,
    finalize_studio_core_positions_from_mesh as finalize_studio_core_positions_from_mesh,
    fit_studio_wrist_pivots_to_mesh as fit_studio_wrist_pivots_to_mesh,
    finalize_studio_spine_neck_head as finalize_studio_spine_neck_head,
    enforce_studio_neck2_midpoint as enforce_studio_neck2_midpoint,
    enforce_studio_neck2_head1_local_x_plane as enforce_studio_neck2_head1_local_x_plane,
    align_studio_center_face_positions as align_studio_center_face_positions,
    enforce_studio_center_face_local_zeroes as enforce_studio_center_face_local_zeroes,
)
from maya_tools.Rigging.placement.limb_orientation import (
    orient_studio_arm_chains as orient_studio_arm_chains,
    orient_studio_leg_reference_frames as orient_studio_leg_reference_frames,
    enforce_studio_elbow_z_hinges as enforce_studio_elbow_z_hinges,
    orient_studio_elbow_z_hinge_frames as orient_studio_elbow_z_hinge_frames,
    enforce_studio_knee_y_hinges as enforce_studio_knee_y_hinges,
    orient_studio_leg_chains as orient_studio_leg_chains,
    orient_studio_twist_joints_like_parents as orient_studio_twist_joints_like_parents,
    enforce_studio_twist_translate_x as enforce_studio_twist_translate_x,
)
from maya_tools.Rigging.placement.mapped_skeleton_fit import (
    _capture_mapped_twist_fractions as _capture_mapped_twist_fractions,
    mapped_detail_editability_issues as mapped_detail_editability_issues,
    place_mapped_detail_joints as place_mapped_detail_joints,
    fit_mapped_skeleton as fit_mapped_skeleton,
)


# Optional UI observer. Scene operations remain on Maya's main thread.
FIT_PROGRESS_CALLBACK = None


def _fit_progress(percent, label):
    callback = FIT_PROGRESS_CALLBACK
    if callback is not None:
        callback(percent, label)


def import_matching_skin_weights(
    mesh: str,
    export_dir: str = DEFAULT_SKIN_WEIGHT_DIR,
) -> Dict[str, object]:
    """Import exported weights when both files exactly match the mesh name."""
    mesh_name = _short_name(mesh)
    weight_dir = Path(export_dir).expanduser()
    xml_path = weight_dir / "{0}_weights.xml".format(mesh_name)
    json_path = weight_dir / "{0}_weights_influences.json".format(mesh_name)
    report = {
        "mesh": mesh_name,
        "directory": str(weight_dir).replace("\\", "/"),
        "matched": bool(xml_path.is_file() and json_path.is_file()),
        "imported": False,
    }
    if not report["matched"]:
        return report

    matches = cmds.ls(mesh_name, long=True, type="transform") or []
    if len(matches) != 1:
        report["error"] = "mesh name is not unique in the scene"
        cmds.warning(
            "[joint_placer] Matching skin weights were not imported for {0}: {1}.".format(
                mesh_name, report["error"]
            )
        )
        return report

    try:
        # Lazy import avoids loading the skinning UI stack when no matching
        # exported map exists, which keeps ordinary placement startup snappy.
        from maya_tools.Rigging import skinning_utils

        result = skinning_utils.import_skin_weights([mesh_name], str(weight_dir))
        report["result"] = result
        report["imported"] = mesh_name in (result.get("imported_meshes") or [])
        if not report["imported"]:
            report["error"] = "matching files were found but the importer skipped the mesh"
            cmds.warning(
                "[joint_placer] Matching skin weights were found for {0}, but import did not complete.".format(
                    mesh_name
                )
            )
    except Exception as exc:
        report["error"] = str(exc)
        cmds.warning(
            "[joint_placer] Could not import matching skin weights for {0}: {1}".format(
                mesh_name, exc
            )
        )
    return report


def _untargeted_spine_leaves(joints, targets):
    """Preserve accessory pivots with no donor when re-fitting the same body."""
    spine = {path for name, path in joints if name in {"spine1", "spine3", "spine5"}}
    retained = {}
    for name, node in joints:
        if name in targets or node.rpartition("|")[0] not in spine:
            continue
        if cmds.listRelatives(node, children=True, type="joint"):
            continue
        retained[name] = tuple(cmds.xform(node, query=True, worldSpace=True, translation=True))
    return retained


def _require_unbound_studio_joints(joints):
    # A bound mesh changes during the solve as its own influences move.
    # A duplicate skeleton can still use that same mesh as its input.
    if joints and cmds.listConnections(joints, type="skinCluster", source=False, destination=True):
        raise RuntimeError("Fit the unskinned studio skeleton before binding skin. "
                           "For a bound character, fit a separate unbound skeleton.")


@_placement_operation
@undoable("Place Selected Mapped Joints")
def fit_selected_mapped_joints(
    mesh: str,
    joint_map: dict,
    selected_joints: Sequence[str],
    *, face_joint_map: Optional[dict] = None,
) -> Dict[str, object]:
    """Fit only the requested mapped joints; mesh-detail fitters are scoped on return.

    The face fitters operate on complete arcs for consistency. Snapshotting and
    restoring unselected transforms lets the UI expose those proven fitters for
    a selected subset without moving the rest of the character. A dedicated
    eyelid pivot and its tip share one orientation, even if only one was
    selected. Only selected joints receive new positions.
    """
    mesh = _as_mesh_transform(mesh)
    _fit_progress(5, "Resolving selected joint assignments")
    joint_map, face_joint_map, source = resolve_placement_mapping(joint_map, face_joint_map)
    canonical = mapped_anatomical_joints(joint_map)
    root = _mapped_joint(joint_map, "Reference") or _common_mapped_root(
        list(canonical.values())
    )
    if not root or not cmds.objExists(root):
        raise RuntimeError("Selected-joint placement could not resolve the mapped skeleton root.")
    root = (cmds.ls(root, long=True) or [root])[0]
    paths = joint_map.paths
    hierarchy = sorted({node for node in paths.values() if node}, key=lambda n: n.count("|"))
    namespace = _short_name(root).rpartition(":")[0]
    studio = mapped_studio_template_namespace(joint_map) is not None
    role_by_node = _bind_studio_roles(joint_map, namespace, face_joint_map)
    eye_nodes = _mapped_eye_nodes(root)
    role_by_node.update({node: role for role, node in eye_nodes.items()})
    aliases = {role: node for node, role in role_by_node.items()}
    aliases.update(canonical)
    aliases.update({slot: _mapped_joint(joint_map, slot) for slot in joint_map})
    aliases.update({slot: row["joint"] for slot, row in (face_joint_map or {}).items()
                    if isinstance(row, dict) and row.get("joint")})
    selected = {}
    for value in selected_joints:
        node = aliases.get(value) or paths.get(value)
        if not node or paths.get(node) != node:
            raise RuntimeError(f"Ambiguous or out-of-skeleton selection: {value}")
        name = role_by_node.get(node, _short_name(node).rsplit(":", 1)[-1])
        if aliases.get(name, node) != node or selected.get(name, node) != node:
            raise RuntimeError(f"Conflicting selected joint role: {name}")
        if not _joint_translation_is_editable(node):
            raise RuntimeError(f"Locked or connected translation on selected joint: {node}")
        selected[name] = node
    if not selected:
        raise RuntimeError("Select one or more joints in the mapped skeleton to place.")

    # Capture all scene joint transforms before any whole-arc helper runs.
    before = {
        node: cmds.xform(node, query=True, worldSpace=True, matrix=True)
        for node in hierarchy
    }
    center_x = float(get_mesh_bounds(mesh)["center"].x)
    selected_targets = {}
    report = {"selected": sorted(selected), "placed": {}, "fitters": {},
              "mapping_source": source, "warnings": _FIT_CACHE.get()["mapping_issues"],
              "diagnostics": {}}
    _fit_progress(20, "Solving selected mesh landmarks")

    def run_scoped(key: str, callback) -> None:
        callback()
        report["fitters"][key] = "mesh fit applied; nonselected joint transforms restored"

    names = set(selected)
    has_brow = any(re.match(r"^(?:l|r)_brow(?:[1-5]|_end)$", name, re.I) for name in names)
    has_lip = any(re.match(r"^(?:c_(?:upper|lower)_lip|[lr]_(?:upper|lower)_lip\d*|[lr]_lip_corner\d*)$", name, re.I) for name in names)
    has_eyelid = any(re.match(r"^[lr]_(?:inner|outer|upper|lower)_eyelid(?:Tip)?\d*$", name, re.I) for name in names)
    if has_eyelid:
        # Restoring matrices does not restore DOF or channel locks. Limit
        # the position, aim and zeroing passes to the selected lid pairs.
        lid_nodes = set(selected.values())
        for role, tip in eye_nodes.items():
            if "eyelidTip" not in role:
                continue
            pivot = eye_nodes.get(role.replace("eyelidTip", "eyelid"))
            if pivot and (pivot in lid_nodes or tip in lid_nodes):
                lid_nodes.update((pivot, tip))
        _FIT_CACHE.get()["selected_lids"] = lid_nodes
    if studio:
        # The selected fit compensates descendants in world space. Unrelated
        # weighted joints do not prevent editing an unbound accessory.
        _require_unbound_studio_joints(sorted(lid_nodes if has_eyelid else selected.values()))
    center_face = {
        "head1", "head1_Tip", "neck1", "neck2", "jaw", "jaw_Tip", "chin",
        "mandible", "nose_root", "nose_upper", "nose_tip", "nose_base",
        "upper_teeth", "lower_teeth", "tongue1", "tongue2", "tongue3",
        "tongue4", "adams_apple1", "l_eye", "r_eye",
    }
    facial = bool(names & center_face or has_brow or has_lip or has_eyelid)
    if facial:
        from maya_tools.Rigging import joint_adjustment
        original_channels = joint_adjustment._channels(hierarchy)
    if names & center_face:
        # Use the same mesh-derived landmark solvers as the production full fit
        # for selected facial anchors. The older proportional pivot pass could
        # drag head/jaw/tongue away from the detected landmarks on varied meshes.
        topology, _ = solve_studio_reference_points(mesh)
        detail, _ = solve_reference_detail_points(mesh)
        internal, _ = solve_reference_internal_head_points(mesh)
        face_targets = dict(detail)
        face_targets.update(internal)
        face_targets.update(topology)
        face_targets.update(solve_scene_eye_mesh_centers(mesh))
        centered_face = {
            "head1", "neck1", "neck2", "jaw", "jaw_Tip", "chin", "mandible",
            "nose_root", "nose_upper", "nose_tip", "nose_base", "upper_teeth",
            "lower_teeth", "tongue1", "tongue2", "tongue3", "tongue4",
            "adams_apple1", "c_upper_lip", "c_lower_lip",
        }
        for name in names & center_face:
            joint = selected[name]
            target = face_targets.get(name)
            if target is None:
                continue
            point = tuple(float(value) for value in target)
            if name in centered_face:
                point = (center_x, point[1], point[2])
            selected_targets[joint] = point
        report["fitters"]["face_landmarks"] = (
            "mesh-derived topology/detail/internal targets; centerline joints recentered"
        )
    if has_brow:
        brows = {name for name in names if re.fullmatch(r"[lr]_brow(?:[1-5]|_end)", name)}
        mapped = {name for name in eye_nodes if re.fullmatch(r"[lr]_brow(?:[1-5]|_end)", name)}
        brow_fit = _face_fit._brow_targets(mesh, mapped)
        if brow_fit and brows.issubset(brow_fit["placed"]):
            selected_targets.update({selected[name]: brow_fit["placed"][name] for name in brows})
            report["fitters"]["brows"] = {k: v for k, v in brow_fit.items() if k != "placed"}
        else:
            run_scoped(
                "brows",
                lambda: fit_studio_brow_arcs_to_surface(mesh, root, namespace=namespace),
            )
    if has_lip:
        run_scoped(
            "lips",
            lambda: fit_studio_lip_joints_to_surface(mesh, namespace=namespace),
        )
    if has_eyelid:
        run_scoped(
            "eyelids",
            lambda: fit_studio_eyelid_joints_to_surface(
                mesh, root, namespace=namespace
            ),
        )

    face_name_pattern = re.compile(
        r"^(?:head1(?:_Tip)?|neck[12]|jaw(?:_Tip)?|chin|mandible|nose_(?:root|upper|tip|base)|"
        r"(?:upper|lower)_teeth|tongue[1-4]|adams_apple1|[lr]_eye|"
        r"[lr]_brow(?:[1-5]|_end)|[lr]_(?:inner|outer|upper|lower)_eyelid(?:Tip)?\d*|"
        r"c_(?:upper|lower)_lip|[lr]_(?:upper|lower)_lip\d*|[lr]_lip_corner\d*)$",
        re.IGNORECASE,
    )
    generic_names = {name for name in names if not face_name_pattern.match(name)}
    for name in tuple(generic_names):
        if selected[name] == canonical.get("origin"):
            selected_targets[selected[name]] = (0.0, 0.0, 0.0)
            generic_names.remove(name)
    roles = {node: role for role, node in canonical.items()}
    reverse_core = {value: key for key, value in TEMPLATE_CORE_JOINTS.items()}
    core_names = generic_names.intersection(reverse_core)
    # Match the full studio fit for the shoulder and pelvic pivots only.
    # Keep the mapped frame on other roles and meshes without a reference.
    pivot_names = generic_names.intersection({
        "l_upperarm", "r_upperarm", "pelvis", "hipswing", "l_thigh", "r_thigh",
    })
    if studio and pivot_names:
        reference, _ = solve_studio_reference_points(mesh)
        for name in pivot_names:
            target = reference.get("pelvis" if name == "hipswing" else name)
            if target is not None:
                selected_targets[selected[name]] = target
                core_names.discard(name)
    if core_names:
        preview = preview_biped_joint_placement(
            mesh, solver="production", create_guides=False, joint_map=joint_map
        )
        for name in core_names:
            joint = selected[name]
            target = preview.points.get(roles.get(joint, reverse_core[name]))
            if target is not None:
                selected_targets[joint] = tuple(float(value) for value in target)

    if any(selected[name] not in selected_targets for name in generic_names):
        topology, _ = solve_studio_reference_points(mesh)
        detail, _ = solve_reference_detail_points(mesh)
        internal, _ = solve_reference_internal_head_points(mesh)
        targets = dict(detail)
        targets.update(internal)
        targets.update(topology)
        for name in generic_names:
            joint = selected[name]
            if name in targets and joint not in selected_targets:
                selected_targets[joint] = tuple(float(v) for v in targets[name])

    for name, joint in selected.items():
        if name not in generic_names and name not in center_face and joint not in selected_targets:
            point = tuple(cmds.xform(joint, query=True, worldSpace=True, translation=True))
            if point != tuple(before[joint][12:15]):
                selected_targets[joint] = point

    if facial:
        joint_adjustment._restore(original_channels)
    for joint, target in selected_targets.items():
        if len(target) != 3 or not all(math.isfinite(x) for x in target):
            raise RuntimeError(f"Invalid mesh target for {joint}")
    _fit_progress(65, "Applying selected joint positions")
    for joint in sorted(selected_targets, key=lambda n: n.count("|")):
        _set_joint_world_translation_preserving_children(joint, selected_targets[joint])
    frame_nodes = set(selected_targets)

    # A selected-joint fit must author the same face frames as the production
    # full fit. The position fitters above intentionally preserve rotations,
    # which left a face-only rerun with stale or template-axis orientations.
    # Run the established mesh-aware face orientation passes, then restore the
    # world matrices outside the selected frames and their lid partners.
    if facial and selected_targets:
        _fit_progress(80, "Orienting selected facial joints")
        orientation_before = {
            node: cmds.xform(node, query=True, worldSpace=True, matrix=True)
            for node in hierarchy
        }
        orientation_report = {}
        if names & {
            "neck1", "neck2", "head1", "head1_Tip", "jaw", "jaw_Tip",
            "tongue1", "tongue2", "tongue3", "tongue4",
        }:
            orientation_report["head_chains"] = orient_studio_head_chains(
                namespace=namespace, include_oral=True
            )
        if names & center_face or has_lip or has_brow:
            orientation_report["face_local_y_up"] = orient_studio_face_local_y_up(root)
        if has_brow:
            orientation_report["brows"] = orient_studio_brow_joints(
                mesh=mesh, namespace=namespace
            )
        if has_eyelid:
            orientation_report["eyelids"] = orient_studio_eyelid_chains_to_tips(root)
            zero_studio_eyelid_tip_rotates(root)
            for key, tip in eye_nodes.items():
                if "eyelidTip" not in key:
                    continue
                pivot = eye_nodes.get(key.replace("eyelidTip", "eyelid"))
                if pivot and (tip in frame_nodes or pivot in frame_nodes):
                    frame_nodes.update((pivot, tip))
            orientation_report["dependent_frames"] = sorted(
                role_by_node[node] for node in frame_nodes.difference(selected.values())
            )
        if names & {
            "chin", "mandible", "nose_root", "nose_upper", "nose_tip",
            "nose_base", "c_upper_lip", "c_lower_lip", "upper_teeth",
            "lower_teeth",
        }:
            orientation_report["surface_face"] = orient_studio_surface_face_joints(
                mesh, root
            )
        # A parent restore can move a selected descendant. Snapshot only the
        # new frames and apply the combined result once in parent-first order.
        for joint in sorted(frame_nodes, key=lambda node: node.count("|")):
            matrix = cmds.xform(joint, query=True, worldSpace=True, matrix=True)
            matrix[12:15] = orientation_before[joint][12:15]
            orientation_before[joint] = matrix
        joint_adjustment._restore({plug: value for plug, value in original_channels.items()
                                   if plug.rsplit(".", 1)[0] not in frame_nodes})
        for node in hierarchy:
            current = cmds.xform(node, query=True, worldSpace=True, matrix=True)
            if math.dist(current, orientation_before[node]) > 1e-9:
                _set_joint_world_matrix(node, orientation_before[node])
        for joint in sorted(frame_nodes, key=lambda node: node.count("|")):
            if cmds.objExists(joint):
                _move_joint_orientation_to_rotate(joint)
        report["orientations"] = orientation_report

    _fit_progress(95, "Verifying pivots and protected joints")
    for node, matrix in before.items():
        actual = cmds.xform(node, query=True, worldSpace=True, matrix=True)
        if not all(math.isfinite(x) for x in actual):
            raise RuntimeError(f"Invalid final matrix for {node}")
        if node not in frame_nodes and math.dist(actual, matrix) > 1e-6:
            raise RuntimeError(f"Selected fit displaced protected joint: {node}")
        if node not in selected_targets and math.dist(actual[12:15], matrix[12:15]) > 1e-6:
            raise RuntimeError(f"Selected fit displaced protected pivot: {node}")
    for name, node in selected.items():
        if node not in selected_targets:
            continue
        target = tuple(selected_targets[node])
        final = tuple(cmds.xform(node, query=True, worldSpace=True, translation=True))
        drift = math.dist(final, target)
        if drift > 1e-6:
            raise RuntimeError(f"Selected fit drifted {drift:g} at {node}")
        report["placed"][name] = target
        report["diagnostics"][name] = dict(node=node, original=before[node][12:15],
                                            target=target, final=final, drift=drift)
    report["placed_count"] = len(report["placed"])
    report["unmatched"] = sorted(names - set(report["placed"]))
    return report


# New staged path for fresh studio fits. Keep the legacy approved-rerun path.
STUDIO_HIERARCHICAL_FIT = False


def _fit_studio_hierarchy_stages(mesh, root, namespace, topology_targets,
                                 core_refinement_report):
    """Resolve positions by dependency, then author frames and audit drift.

    Each region owns its final positions; no global atlas restore follows it.
    Existing studio helpers retain their production-specific channel policies.
    """
    report = {"pipeline": "hierarchical_v1", "core_refinement": core_refinement_report,
              "stages": {}, "orientation_drift": {}}
    stages = report["stages"]
    query = _cached_mesh_interior_query(mesh)
    tolerance = max(query.bounds["height"] * 1e-5, 1e-5)

    def snapshot():
        return _capture_studio_joint_positions(root)

    def run(label, function, *args, **kwargs):
        before = snapshot()
        result = function(*args, **kwargs)
        after = snapshot()
        changes = {name: {"before": before[name], "after": point,
                          "distance": math.dist(before[name], point)}
                   for name, point in after.items() if name in before
                   and math.dist(before[name], point) > tolerance}
        stages[label] = {"result": result, "changes": changes}
        return result

    ns = {"namespace": namespace}
    unlock_studio_joint_channels(root, **ns)
    # Generic containment is a proposal repair, never a final override.
    run("initial_volume", fit_studio_detail_joints_to_volume, mesh, root,
        preserve_reference_layout=bool(topology_targets), **ns)
    run("pelvis_ridge", fit_studio_pelvis_ridge, mesh, **ns)
    run("core_sections", finalize_studio_core_positions_from_mesh, mesh, **ns)
    run("pelvic_region", refine_studio_pelvic_region, mesh, **ns)
    run("pelvis_frame", orient_studio_root_pelvis_hipswing_y_up, **ns)
    run("knees", align_studio_knees_to_final_mesh_line, mesh, **ns)
    run("feet", fit_studio_toe_pivots_to_volume, mesh, **ns)
    run("spine_head", finalize_studio_spine_neck_head, mesh, **ns)
    run("arms", fit_studio_arm_hinge_plane_to_mesh, mesh, **ns)
    run("hands", fit_studio_hand_joints, mesh, root,
        preserve_reference_layout=bool(topology_targets), **ns)
    run("thumbs", fit_studio_distal_thumb_joints, mesh, **ns)
    run("thumb_roots", fit_studio_thumb_root_depth, mesh, **ns)
    run("knuckles", fit_studio_finger_knuckle_height, mesh, **ns)
    run("digit_sections", refine_studio_digit_local_sections, mesh, **ns)
    run("digit_planarity", enforce_studio_finger_planarity, root, mesh=mesh, **ns)
    run("scene_features", fit_studio_scene_feature_joints, mesh, **ns)
    run("brows", fit_studio_brow_arcs_to_surface, mesh, root, **ns)
    run("lips", fit_studio_lip_joints_to_surface, mesh, **ns)
    run("eyelids", fit_studio_eyelid_joints_to_surface, mesh, root, **ns)
    run("face_pivots", fit_studio_face_pivots_to_mesh, mesh, **ns)
    run("center_face", align_studio_center_face_positions, mesh, **ns)
    run("neck_midpoint", enforce_studio_neck2_midpoint, **ns)
    run("twist_positions", _fit_studio_twist_segments, namespace)
    zero_origin_translation_preserving_children(root)

    # Frame dependencies: torso, limbs, digits, facial branches, twists.
    # Capture independent geometry targets before frame operations.
    targets = snapshot()
    def frame(label, function, *args, **kwargs):
        result = run(label, function, *args, **kwargs)
        after = snapshot()
        drift = {name: math.dist(point, after[name]) for name, point in targets.items()
                 if name in after and math.dist(point, after[name]) > tolerance}
        if drift:
            report["orientation_drift"][label] = drift
            _restore_studio_joint_world_positions(root, targets)
        return result

    frame("generic_frames", orient_studio_single_child_chains, root, **ns)
    frame("root_frames", orient_studio_root_pelvis_hipswing_y_up, **ns)
    frame("spine_frames", orient_studio_spine_vertical, **ns)
    frame("leg_frames", orient_studio_leg_chains, **ns)
    frame("leg_roll", orient_studio_leg_reference_frames, mesh=mesh, **ns)
    frame("knee_hinges", enforce_studio_knee_y_hinges, **ns)
    frame("arm_frames", orient_studio_arm_chains, mesh=mesh, **ns)
    frame("elbow_frames", orient_studio_elbow_z_hinge_frames, **ns)
    frame("head_frames", orient_studio_head_chains, **ns)
    frame("neck_grid", orient_studio_neck1_grid_standard, **ns)
    frame("teeth_frames", orient_studio_teeth_scene_y_up, **ns)
    frame("face_frames", orient_studio_face_local_y_up, root)
    frame("brow_frames", orient_studio_brow_joints, mesh=mesh, **ns)
    frame("surface_frames", orient_studio_surface_face_joints, mesh, root)
    frame("eyelid_frames", orient_studio_eyelid_chains_to_tips, root)
    # Final digit sections use the settled wrist frame. Update only digit targets.
    run("terminal_sections", fit_studio_fingertips_to_mesh_sections, mesh, **ns)
    run("terminal_planes", lambda: {name: _project_finger_chain_to_tip_plane(chain, query)
                                     for name, chain in _studio_finger_chains(namespace).items()})
    current = snapshot()
    for name in targets:
        if re.match(r"^[lr]_(?:thumb|index|middle|ring|pinky)_\d+$", name):
            targets[name] = current[name]
    frame("digit_frames", orient_studio_digit_chains, mesh=mesh,
          preserve_positions=True, preserve_knuckle_positions=True, **ns)
    frame("channel_conversion", move_all_studio_joint_orientation_to_rotate, root, **ns)
    frame("elbow_bind", zero_studio_elbow_bind_rotations, **ns)
    frame("eyelid_channels", zero_studio_eyelid_tip_rotates, root)
    frame("digit_channels", zero_studio_digit_non_curl_rotations, **ns)
    # Twist local-X policy is an intentional positional constraint, not drift.
    run("twist_frames", orient_studio_twist_joints_like_parents, root, **ns)
    run("twist_local_x", enforce_studio_twist_translate_x, root)
    current = snapshot()
    for name in targets:
        if "twist" in name.lower():
            targets[name] = current[name]
    run("bend_axes", configure_studio_bend_axes, root, **ns)
    run("elbow_preferred", configure_studio_elbow_bend_axes_from_channels, **ns)
    run("dof", enforce_studio_joint_dof_policy, **ns)
    unlock_studio_joint_channels(root, **ns)
    capture_current_pose_as_preferred_angles(root)
    # Save diagnostics even if strict validation raises.
    _set_string_attr(root, STUDIO_VOLUME_REPORT_ATTR, json.dumps(report, sort_keys=True))
    report["final_joint_placement"] = validate_studio_final_joint_placement(
        mesh, root, fitted_positions=targets, validate_orientations=True,
        validate_center_face_alignment=not bool(topology_targets),
        validate_neck2_midpoint=True, validate_nose_root_local_zero=False)
    _set_string_attr(root, STUDIO_VOLUME_REPORT_ATTR, json.dumps(report, sort_keys=True))
    return report


@undoable("Fit Studio Skeleton")
def _studio_reverse_foot_joints(root, imported):
    """Count detached helpers without editing them during anatomical fitting."""
    if imported is not None:
        return set(imported.get("rfl_joints") or [])
    # Existing studio templates group detached helpers alongside the origin.
    # An identically named heel under another rig cannot be a sibling.
    parent, _, leaf = root.rpartition("|")
    namespace = _template_namespace_prefix(leaf.rpartition(":")[0])
    helpers = set()
    for side in ("l", "r"):
        heel = f"{parent}|{namespace}{side}_heel_RFL"
        if not cmds.objExists(heel) or cmds.nodeType(heel) != "joint":
            continue
        helpers.add(heel)
        helpers.update(node for node in cmds.listRelatives(
            heel, ad=True, type="joint", fullPath=True
        ) or [] if _short_name(node).endswith("_RFL"))
    return helpers


@cleanup_temp_bones
@_placement_operation
def fit_studio_template_skeleton(
    points: Dict[str, Vector3],
    mesh: str = "",
    template_path: str = DEFAULT_PLACEMENT_TEMPLATE,
    namespace: str = "",
    replace_existing: bool = True,
    approved_world_matrices: Optional[Dict[str, Sequence[float]]] = None,
    use_topology_reference: bool = False,
    *, hand_observations: Optional[dict] = None,
) -> Tuple[str, int, int]:
    """Load or reuse the complete studio skeleton and fit it to solved anchors."""
    _fit_progress(27, 'Loading or reusing template')
    root = _find_template_joint("origin", namespace=namespace)
    if root:
        _require_unbound_studio_joints(
            [root] + (cmds.listRelatives(root, ad=True, type="joint", fullPath=True) or [])
        )
        if not is_studio_template_skeleton(root, namespace=namespace):
            if _is_generated_joint(root) and replace_existing:
                cmds.delete(root)
                root = None
            else:
                cmds.error(
                    "Existing origin joint is not the studio template skeleton; refusing to replace it."
                )
        elif not replace_existing:
            cmds.error("The studio template skeleton already exists in this namespace.")
        else:
            # Update an existing approved hierarchy in place. Re-importing the
            # template leaves its supporting namespaces behind and Maya then
            # silently suffixes the requested namespace (for example,
            # jpLive -> jpLive1), so the placer no longer updates the same
            # skeleton on the next run. Approved world matrices below provide
            # the stable baseline for iterative corrections without replacing
            # the hierarchy or accumulating detailed-fit drift.
            root = (cmds.ls(root, long=True) or [root])[0]

    imported = None
    if not root:
        imported = rig_template.load_biped_rig_template(
            template_path=template_path,
            namespace=namespace,
            reference=False,
            merge_namespaces_on_clash=False,
        )
        root = _find_template_joint("origin", namespace=namespace)
        if not root or not is_studio_template_skeleton(root, namespace=namespace):
            cmds.error("Loaded rig template did not produce the expected studio skeleton hierarchy.")

    root = (cmds.ls(root, long=True) or [root])[0]
    all_joints = [root] + (cmds.listRelatives(root, ad=True, type="joint", fullPath=True) or [])
    # A newly imported template has no pre-existing HIK assignments. Scope
    # every secondary lookup to its own DAG before any frame or scaling edit.
    cache = _FIT_CACHE.get()
    if cache.get("role_root") != root:
        cache.update(role_root=root, role_paths=setup_hik.hierarchy_joint_paths(root),
                     role_nodes={}, reserved_nodes=set(), studio_namespace=namespace)
    capture_studio_template_knee_bend_axes(namespace=namespace)
    current_scale = 1.0
    if cmds.attributeQuery(TEMPLATE_SCALE_ATTR, node=root, exists=True):
        current_scale = float(cmds.getAttr("{0}.{1}".format(root, TEMPLATE_SCALE_ATTR)) or 1.0)

    authored = extract_studio_template_core_points(template_path)
    authored_height = max(point[1] for point in authored.values()) - min(
        point[1] for point in authored.values()
    )
    target_height = max(point[1] for point in points.values()) - min(
        point[1] for point in points.values()
    )
    desired_scale = target_height / max(authored_height, 1.0e-6)
    scale_multiplier = desired_scale / max(current_scale, 1.0e-6)
    _multiply_joint_local_translations(all_joints[1:], scale_multiplier)

    _fit_progress(31, 'Transferring reference landmarks')
    detail_targets = {}
    topology_targets = {}
    reference_evidence = {}
    reference_cases = []
    if mesh:
        # When the target has an approved exact-topology placement, keep its
        # transferred joints as the final authority.  The generic proportional
        # anchors below are useful for unseen topology, but can pull an
        # already-good shoulder, elbow, neck, head, or brow away from its
        # mesh-corresponded production position.
        topology_targets, reference_cases = (
            solve_studio_reference_points(mesh, diagnostics=reference_evidence)
            if use_topology_reference else ({}, [])
        )
        if topology_targets:
            detail_targets = dict(topology_targets)
        else:
            detail_targets, reference_cases = solve_reference_detail_points(
                mesh, use_topology_reference=use_topology_reference
            )
            detail_targets = _align_displaced_digits(detail_targets, points, get_mesh_bounds(mesh))
    # Keep exact-topology landmarks authoritative through the final frame
    # solvers.  Center-face X is re-centered below while retaining its
    # topology-matched Y/Z; neck2 remains the artist-approved mesh pivot even
    # when it is not the generic neck1/head1 midpoint.  Only distal digits are
    # delegated to the dedicated terminal-centering solvers.
    topology_restore_targets = {
        name: target
        for name, target in topology_targets.items()
        if name not in {
            "l_thumb_04", "r_thumb_04",
            "l_index_05", "l_middle_05", "l_ring_05", "l_pinky_05",
            "r_index_05", "r_middle_05", "r_ring_05", "r_pinky_05",
            # Toe pivots have a later same-mesh volume fit. Do not let a
            # transferred template endpoint beyond this mesh's sole/toe bounds
            # overwrite that corrected target before generic orientation.
            "l_toe", "r_toe", "l_toeTip", "r_toeTip",
        }
    }
    if mesh and topology_targets:
        # Carry the distal reach along with its two knuckles. Restoring only
        # 02/03 leaves the old tip behind the IP joint on a raised arm. The
        # section solver still owns the final centering and cap clearance.
        query = _cached_mesh_interior_query(mesh)
        for side in ("l", "r"):
            names = [f"{side}_thumb_{i:02}" for i in (2, 3, 4)]
            if all(name in topology_targets and query.point_inside(topology_targets[name])
                   for name in names):
                start, pivot, tip = [om.MVector(*topology_targets[name]) for name in names]
                if (pivot - start) * (tip - pivot) > 0:
                    topology_restore_targets[names[-1]] = topology_targets[names[-1]]
    # Origin belongs to rig space. A normalized mesh origin would reintroduce
    # the mesh bounding-box offset after zero_origin_translation_preserving_children.
    topology_restore_targets.pop("origin", None)
    if topology_restore_targets:
        spine_tip = _find_template_joint("spine5_Tip", namespace)
        if spine_tip and cmds.objExists(spine_tip):
            center_x = float(cmds.xform(
                spine_tip, query=True, worldSpace=True, translation=True
            )[0])
            for name in ("nose_root", "nose_upper", "nose_tip", "nose_base"):
                target = topology_restore_targets.get(name)
                if target is not None:
                    topology_restore_targets[name] = (
                        center_x, float(target[1]), float(target[2])
                    )
    if mesh and topology_restore_targets:
        bounds = get_mesh_bounds(mesh)
        bounds_tolerance = max(float(bounds["height"]) * 0.005, 1.0e-4)
        minimum = (bounds["min"].x, bounds["min"].y, bounds["min"].z)
        maximum = (bounds["max"].x, bounds["max"].y, bounds["max"].z)
        head_tip_tolerance = max(float(bounds["height"]) * 0.01, 1.0e-4)
        validated_bounds_tolerance = max(
            float(bounds["height"]) * 0.0025, 1.0e-4
        )
        bounded_targets = {}
        for name, target in topology_restore_targets.items():
            allowed_tolerance = (
                head_tip_tolerance if name == "head1_Tip" else bounds_tolerance
            )
            if not all(
                minimum[axis] - allowed_tolerance
                <= float(target[axis])
                <= maximum[axis] + allowed_tolerance
                for axis in range(3)
            ):
                continue
            if name == "head1_Tip":
                # Keep the approved crown-tip depth, but clamp its small
                # vertical overrun to the final validator's tighter margin.
                target = tuple(
                    min(
                        maximum[axis] + validated_bounds_tolerance - 1.0e-3,
                        max(
                            minimum[axis] - validated_bounds_tolerance + 1.0e-3,
                            float(target[axis]),
                        ),
                    )
                    for axis in range(3)
                )
            bounded_targets[name] = target
        topology_restore_targets = bounded_targets
    complete_topology_brows = bool(topology_targets) and all(
        "{0}_{1}".format(side, suffix) in topology_targets
        for side in ("l", "r")
        for suffix in (
            "brow1", "brow2", "brow3", "brow4", "brow5", "brow_end"
        )
    )
    if not complete_topology_brows:
        topology_restore_targets = {
            name: target
            for name, target in topology_restore_targets.items()
            if not re.match(r"^(?:l|r)_brow(?:[1-5]|_end)$", name, re.I)
        }
    targets_by_name = dict(detail_targets)
    for canonical_name in BUILD_ORDER:
        template_name = TEMPLATE_CORE_JOINTS.get(canonical_name)
        target = points.get(canonical_name)
        if template_name and target:
            targets_by_name[template_name] = target
    if topology_targets:
        targets_by_name.update(topology_targets)
    targets_by_name["origin"] = (0.0, 0.0, 0.0)

    internal_head_targets = {}
    if mesh:
        internal_head_targets, internal_head_references = (
            solve_reference_internal_head_points(mesh)
        )
        if topology_targets and not approved_world_matrices:
            internal_head_targets = {name: point for name, point in internal_head_targets.items()
                                     if name not in {"pelvis", "spine1", "spine3", "spine5", "spine5_Tip"}}
        targets_by_name.update(internal_head_targets)
        targets_by_name.update(solve_scene_eye_mesh_centers(mesh))
        targets_by_name.update(solve_scene_oral_mesh_points(mesh))
        toe_targets, toe_references = solve_reference_toe_points(mesh)
        targets_by_name.update(toe_targets)
        reference_cases = list(dict.fromkeys(
            list(reference_cases)
            + list(internal_head_references)
            + list(toe_references)
        ))

        if not topology_targets and "spine5_Tip" not in targets_by_name and all(
            name in targets_by_name
            for name in ("spine5", "l_clavicle", "r_clavicle")
        ):
            # Use the clavicle-derived estimate only when no approved spine
            # pivot exists. It must never override a mesh-relative reference.
            bounds = get_mesh_bounds(mesh)
            query = _cached_mesh_interior_query(mesh)
            spine5_point = targets_by_name["spine5"]
            clavicle_y = (
                targets_by_name["l_clavicle"][1]
                + targets_by_name["r_clavicle"][1]
            ) * 0.5
            preferred_y = clavicle_y + (bounds["height"] * 0.0244)
            y_candidates = [preferred_y]
            for step in range(1, 7):
                offset = bounds["height"] * 0.0025 * step
                y_candidates.extend((preferred_y - offset, preferred_y + offset))
            tip_target = next(
                (
                    (spine5_point[0], y_value, spine5_point[2])
                    for y_value in y_candidates
                    if query.point_inside((spine5_point[0], y_value, spine5_point[2]))
                ),
                (spine5_point[0], preferred_y, spine5_point[2]),
            )
            targets_by_name["spine5_Tip"] = tip_target
            neck_offset = max(bounds["height"] * 0.001, query.tolerance * 20.0)
            neck_target = (
                tip_target[0],
                tip_target[1] + neck_offset,
                tip_target[2],
            )
            if query.point_inside(neck_target):
                targets_by_name["neck1"] = neck_target

    if mesh:
        # The reference transfer tends to settle the medial clavicle pivots on
        # the upper-chest row. Raise them slightly toward the palpable
        # clavicular ridge while leaving spine5_Tip and the shoulders fixed.
        bounds = get_mesh_bounds(mesh)
        query = _cached_mesh_interior_query(mesh)
        clavicle_lift = bounds["height"] * STUDIO_CLAVICLE_LIFT_HEIGHT_RATIO
        for clavicle_name in ("l_clavicle", "r_clavicle"):
            clavicle_target = targets_by_name.get(clavicle_name)
            if not clavicle_target:
                continue
            for multiplier in (1.0, 0.75, 0.5, 0.25):
                candidate = (
                    clavicle_target[0],
                    clavicle_target[1] + clavicle_lift * multiplier,
                    clavicle_target[2],
                )
                if query.point_inside(candidate):
                    targets_by_name[clavicle_name] = candidate
                    break

        # The compact-section solver finds the top of the knee transition on
        # this topology. The actual flexion axis sits slightly lower, through
        # the center of the knee bend. Preserve X/Z (and therefore the leg IK
        # plane) while applying a character-scale vertical correction.
        knee_drop = bounds["height"] * STUDIO_KNEE_DROP_HEIGHT_RATIO
        for knee_name in ("l_knee", "r_knee"):
            knee_target = targets_by_name.get(knee_name)
            if not knee_target:
                continue
            for multiplier in (1.0, 0.75, 0.5, 0.25):
                candidate = (
                    knee_target[0],
                    knee_target[1] - knee_drop * multiplier,
                    knee_target[2],
                )
                if query.point_inside(candidate):
                    targets_by_name[knee_name] = candidate
                    break

    core_refinement_report = {}
    if mesh:
        core_refinement_report = refine_studio_core_targets_for_mesh(
            targets_by_name, mesh
        )

    studio_joints = _studio_joint_keys(root)
    if (imported is None and topology_targets and not approved_world_matrices
            and _approved_placement_matches_mesh(root, mesh)):
        # Without their own targets, leaf helpers inherit each temporary
        # spine displacement, even when the final spine fit reverses it.
        retained = _untargeted_spine_leaves(studio_joints, targets_by_name)
        targets_by_name.update(retained)
        topology_restore_targets.update(retained)
    initial_predictions = dict(targets_by_name)
    # Apply every target exactly once, parents first. Repositioning core joints
    # in a second pass would otherwise drag the atlas-seeded fingers, face, and
    # corrective branches away from their approved world-space locations.
    for name, joint in studio_joints:
        target = targets_by_name.get(name)
        if target:
            _set_joint_world_translation(joint, target)

    template_joint_nodes = set(all_joints)
    # Reverse-foot helpers remain in their imported template pose here. They
    # are snapped only after skin weights have been imported, when the final
    # deformation ankle/toe chain is authoritative.
    template_joint_nodes.update(_studio_reverse_foot_joints(root, imported))

    _tag_generated_joint(root)
    _set_float_attr(root, TEMPLATE_SCALE_ATTR, desired_scale)
    _set_string_attr(
        root,
        TEMPLATE_SOURCE_ATTR,
        str(Path(template_path).expanduser().resolve()).replace("\\", "/"),
    )
    _set_string_attr(root, REFERENCE_ATLAS_ATTR, json.dumps(reference_cases))
    if STUDIO_HIERARCHICAL_FIT and mesh and not approved_world_matrices:
        _fit_studio_hierarchy_stages(mesh, root, namespace, topology_targets,
                                     core_refinement_report)
        return root, len(all_joints), len(template_joint_nodes) - len(all_joints)

    if not topology_targets:
        enforce_studio_finger_planarity(root, namespace=namespace)
    _fit_progress(40, 'Fitting hands and facial details')
    brow_reference_positions = {}
    if mesh:
        fit_studio_hand_joints(
            mesh,
            root,
            namespace=namespace,
            preserve_reference_layout=bool(topology_targets),
        )
        volume_report = fit_studio_detail_joints_to_volume(
            mesh,
            root,
            namespace=namespace,
            preserve_reference_layout=bool(topology_targets),
        )
        volume_report["distal_thumbs"] = fit_studio_distal_thumb_joints(
            mesh,
            namespace=namespace,
        )
        volume_report["finger_knuckle_height"] = fit_studio_finger_knuckle_height(
            mesh,
            namespace=namespace,
        )
        volume_report["arm_red_dot_refinement"] = fit_studio_arm_red_dot_refinement(
            mesh,
            namespace=namespace,
        )
        volume_report["scene_feature_meshes"] = fit_studio_scene_feature_joints(
            mesh,
            namespace=namespace,
        )
        volume_report["core_refinement"] = core_refinement_report
        volume_report["foot_front_flare"] = fit_studio_foot_front_flare(
            mesh,
            namespace=namespace,
        )
        volume_report["toe_volume_centers"] = fit_studio_toe_pivots_to_volume(
            mesh,
            namespace=namespace,
        )
        volume_report["pelvis_ridge"] = fit_studio_pelvis_ridge(
            mesh,
            namespace=namespace,
        )
    mirror_studio_right_leg_from_left(namespace=namespace)
    volume_report["thigh_pelvis_depth"] = align_studio_thigh_roots_to_pelvis_depth(
        namespace=namespace
    )
    if mesh:
        volume_report["leg_front_projection"] = align_studio_leg_front_projection(
            mesh,
            namespace=namespace,
        )
        volume_report["spine_neck_head_final"] = finalize_studio_spine_neck_head(
            mesh,
            namespace=namespace,
        )
        validate_studio_final_joint_placement(
            mesh, root, stage="spine/neck/head final placement"
        )
        volume_report["neck_head_jaw_relative"] = fit_studio_neck_head_jaw_relative(
            mesh,
            namespace=namespace,
        )
        volume_report["center_face_positions"] = align_studio_center_face_positions(
            mesh,
            namespace=namespace,
        )
        validate_studio_final_joint_placement(
            mesh, root, stage="neck/head/jaw relative placement"
        )
        # Resolve facial children after the last parent position changes.
        volume_report["brows"] = fit_studio_brow_arcs_to_surface(
            mesh,
            root,
            namespace=namespace,
        )
        brow_fit = volume_report["brows"]
        if brow_fit.get("source") in {
            "approved_surface_brows", "approved_brow_patch", "scene_brows_on_skin", "topology",
        }:
            # Keep the chosen row through both subsequent topology restores.
            # An approved rerun restores its own world matrices below.
            brow_reference_positions = dict(brow_fit["placed"])
            if not approved_world_matrices:
                topology_restore_targets.update(brow_reference_positions)
        else:
            brow_fit = fit_studio_brows_from_left_profile(mesh, namespace=namespace)
            brow_reference_positions = dict(brow_fit.get("placed") or {})
        volume_report["brow_profile"] = brow_fit
        volume_report["lips"] = fit_studio_lip_joints_to_surface(
            mesh,
            namespace=namespace,
        )
        volume_report["eyelids"] = fit_studio_eyelid_joints_to_surface(
            mesh,
            root,
            namespace=namespace,
        )
        validate_studio_final_joint_placement(
            mesh, root, stage="facial feature placement"
        )
        volume_report["leg_twists"] = _fit_studio_twist_segments(namespace)
        _set_string_attr(
            root,
            STUDIO_VOLUME_REPORT_ATTR,
            json.dumps(volume_report, sort_keys=True),
        )

    # Geometry owns eye pivots; later hierarchy/orientation passes must not
    # replace these with transferred reference positions.
    eye_targets = {}
    if mesh and not approved_world_matrices:
        eye_targets = {name: point for name, point in _capture_studio_joint_positions(root).items()
                       if name in ("l_eye", "r_eye") or "eyelid" in name.lower()}
        topology_restore_targets.update(eye_targets)

    def regional_snapshot():
        return {name: point for name, point in _capture_studio_joint_positions(root).items()
                if name in ("pelvis", "hipswing", "spine1", "l_thigh", "r_thigh")
                or re.match(r"^[lr]_(?:thumb|index|middle|ring|pinky)_\d+$", name)}

    _fit_progress(50, 'Initial anatomy fitted; refining reference frames')
    if "height_adjustments" in reference_evidence and not approved_world_matrices:
        volume_report["reference_height_adjustments"] = reference_evidence["height_adjustments"]
    volume_report["regional_checkpoints"] = {"initial_fit": regional_snapshot()}
    approved_rerun = bool(approved_world_matrices)
    approved_positions = None
    if approved_world_matrices:
        volume_report["approved_frames_restored"] = (
            _restore_studio_joint_world_matrices(
                root, approved_world_matrices
            )
        )
        volume_report["approved_positions_locked"] = len(approved_world_matrices)

    # Fresh builds apply topology-relative arm, hand, and digit landmarks.
    # Reruns retain approved pivots except for narrowly specified anatomical
    # corrections, currently the deterministic distal-thumb rest bend below.
    if mesh and not approved_rerun:
        volume_report["arm_hand_reference_landmarks"] = (
            fit_studio_arm_hand_from_reference(
                mesh,
                namespace=namespace,
                reference_targets=detail_targets,
            )
        )
        volume_report["arm_mesh_hinge_plane"] = (
            fit_studio_arm_hinge_plane_to_mesh(
                mesh,
                namespace=namespace,
            )
        )
        volume_report["arm_hand_reference_volume_conform"] = (
            fit_studio_hand_joints(
                mesh,
                root,
                namespace=namespace,
                preserve_reference_layout=bool(topology_targets),
            )
        )
        if imported is not None and not topology_targets:
            reference = cache.get(("studio_reference", _as_mesh_transform(mesh)))
            if not reference or reference[2].get("method") not in ("indexed", "reindexed"):
                volume_report["custom_wrist_sections"] = _hand_fit.fit_custom_wrist_sections(mesh, namespace)
        # The final hand conform pass deliberately centers each digit through
        # its local mesh section. Restore the studio dorsal pivot convention
        # afterward. The coherent axis targets 62.5% of the section depth,
        # joints 03-04 follow the mesh pose, and joint 05 remains centered in
        # the fingertip.
        volume_report["finger_knuckle_height_after_arm_refit"] = (
            fit_studio_finger_knuckle_height(
                mesh,
                namespace=namespace,
                upper_fraction=0.625,
            )
        )
        # Elbow and wrist are the endpoints for both forearm twist chains.
        # Rebuild their fractions immediately so validation compares one
        # coherent corrected arm rather than the former atlas-height twists.
        volume_report["arm_twists_after_reference_restore"] = (
            _fit_studio_twist_segments(namespace)
        )
        # Atlas placement owns digit proportions and palm spread. Flatten only
        # joints 02-terminal afterward so the articulated phalanges share one
        # bend plane without changing the metacarpal fan.
        volume_report["finger_02_terminal_planarity"] = (
            enforce_studio_finger_planarity(
                root,
                namespace=namespace,
                mesh=mesh,
            )
        )

    # Commit the accepted depth fit (including the subsequent plane solve)
    # to the same targets used by both topology restoration passes.
    if mesh and not approved_rerun and topology_targets:
        depth_fit = volume_report.get("finger_knuckle_height_after_arm_refit", {})
        depth_targets = {}
        for name in depth_fit.get("placed", {}):
            if not re.match(r"^[lr]_(?:index|middle|ring|pinky)_0[2-5]$", name):
                continue
            joint = _find_template_joint(name, namespace)
            if joint:
                depth_targets[name] = tuple(cmds.xform(joint, q=True, ws=True, t=True))
        topology_restore_targets.update(depth_targets)
        volume_report["finger_depth_committed_targets"] = depth_targets

    # Thumb 02-04 must remain in one curl plane, while topology-transferred
    # thumb02/thumb03 landmarks remain authoritative for the visible knuckles.
    # A saved custom hand already has its own thumb. Reapplying a generic
    # atlas bend or depth fraction moves it before the approved snapshot.
    if mesh and (not approved_rerun or topology_targets):
        volume_report["distal_thumb_rest_bend"] = (
            fit_studio_distal_thumb_joints(
                mesh,
                namespace=namespace,
                smoothing=1.0,
            )
        )
        volume_report["thumb_root_depth"] = fit_studio_thumb_root_depth(
            mesh,
            namespace=namespace,
            dorsal_fraction=0.45,
        )

    # ``origin`` is the rig-space/world reference, not an anatomical
    # landmark. Its translate channels must remain exactly zero; compensate
    # the child matrix so this does not disturb any fitted joint positions.
    zero_origin_translation_preserving_children(root)
    if approved_rerun:
        approved_positions = _capture_studio_joint_positions(root)
    if topology_targets and not approved_rerun:
        # Restore mesh-corresponded targets after all positional refinement but
        # before any frame solver runs.  This lets the head, neck, arm, and
        # digit orientations use their final approved pivot locations.
        volume_report["topology_reference_positions_before_orientation"] = (
            _restore_studio_joint_world_positions(root, topology_restore_targets)
        )
    # Refit shoulder roots after topology restoration too: the common topology
    # transfer can put them low on the deltoid, while clavicle-relative height
    # and the target mesh volume give a better superior landmark.
    if mesh:
        query = _cached_mesh_interior_query(mesh)
        shoulder_points = {}
        for side in ("l", "r"):
            for role in ("clavicle", "upperarm", "lowerarm"):
                name = "{0}_{1}".format(side, role)
                joint = _find_template_joint(name, namespace)
                if joint:
                    shoulder_points[name] = tuple(cmds.xform(
                        joint, query=True, worldSpace=True, translation=True
                    ))
        refined_shoulders = refine_shoulder_landmarks(shoulder_points, query)
        final_shoulders = {}
        for side in ("l", "r"):
            name = "{0}_upperarm".format(side)
            joint = _find_template_joint(name, namespace)
            target = refined_shoulders.get(name)
            if joint and target:
                _set_joint_world_translation_preserving_children(joint, target)
                final_shoulders[name] = tuple(cmds.xform(
                    joint, query=True, worldSpace=True, translation=True
                ))
        volume_report["final_mesh_superior_shoulders"] = final_shoulders
    fitted_positions = _capture_studio_joint_positions(root)
    _fit_progress(60, 'Orienting skeleton and limb frames')
    volume_report["regional_checkpoints"]["before_orientation"] = regional_snapshot()
    if not brow_reference_positions:
        brow_reference_positions = {
            name: point
            for name, point in fitted_positions.items()
            if re.match(r"^(?:l|r)_brow(?:[1-5]|_end)$", name, re.I)
        }
    if not approved_rerun:
        orient_studio_single_child_chains(root, namespace=namespace)
    if mesh and not approved_rerun:
        validate_studio_final_joint_placement(
            mesh,
            root,
            fitted_positions=fitted_positions,
            stage="generic single-child orientation",
        )
    if not approved_rerun:
        orient_studio_root_pelvis_hipswing_y_up(namespace=namespace)
    # The generic pass cannot know which child is the primary arm chain and can
    # roll a joint toward a twist branch. Re-author the complete clavicle-to-
    # hand chain afterward so its X/Y/Z frame is authoritative.
    orient_studio_spine_vertical(namespace=namespace)
    # The generic single-child pass also sees ankle/toe chains and freezes
    # their bend into jointOrient. Re-author the leg chain afterward so toe
    # bend remains on animator-facing rotateZ, jointOrient stays zero, and
    # toe/toeTip offsets remain signed local-X only.
    orient_studio_leg_chains(namespace=namespace)
    # Head fitting and approved-matrix restoration are both complete now.
    # Reassert the anatomical midpoint immediately before orienting the neck so
    # every later frame is solved from the final neck1/head1 endpoints.
    if not approved_rerun:
        volume_report["neck2_final_midpoint"] = enforce_studio_neck2_midpoint(
            namespace=namespace
        )
    fitted_positions = _capture_studio_joint_positions(root)
    orient_studio_head_chains(
        namespace=namespace,
        include_oral=not approved_rerun,
    )
    if not approved_rerun:
        orient_studio_teeth_scene_y_up(namespace=namespace)
    volume_report["neck1_grid_standard"] = orient_studio_neck1_grid_standard(
        namespace=namespace
    )
    if not approved_rerun:
        volume_report["center_face_grid_axes"] = orient_studio_center_face_grid_axes(
            namespace=namespace
        )
    volume_report["center_face_local_zeroes"] = (
        enforce_studio_center_face_local_zeroes(
            namespace=namespace,
            preserve_nose_root_depth=bool(topology_targets),
        )
    )
    # Local-zero enforcement can move the joint itself while preserving its
    # children. Refresh every affected nose target so final drift validation
    # compares against the actual authored standard, including nose_base X=0.
    for name in ("nose_root", "nose_upper", "nose_tip", "nose_base"):
        joint = _find_template_joint(name, namespace)
        if joint:
            fitted_positions[name] = tuple(cmds.xform(
                joint, query=True, worldSpace=True, translation=True
            ))
    # Run arms first and preserve the transferred production frame exactly.
    # The elbow policy pass tags local Z without rerolling the arm. Digits
    # follow afterward so hand orientation cannot alter finished finger frames.
    volume_report["arm_reference_orientation"] = orient_studio_arm_chains(
        mesh=mesh or "",
        namespace=namespace,
    )
    volume_report["elbow_z_hinges"] = enforce_studio_elbow_z_hinges(
        namespace=namespace,
    )
    volume_report["leg_reference_orientation"] = orient_studio_leg_reference_frames(
        mesh=mesh or "",
        namespace=namespace,
    )
    volume_report["knee_y_hinges"] = enforce_studio_knee_y_hinges(
        namespace=namespace,
    )
    volume_report["digit_reference_orientation"] = orient_studio_digit_chains(
        mesh=mesh or "",
        namespace=namespace,
        preserve_positions=approved_rerun,
        preserve_knuckle_positions=bool(detail_targets),
    )
    # Twist joints inherit their parent's exact world orientation. They must
    # not duplicate the parent's Euler values locally or the rotation is
    # applied twice. Re-align after the parent orientation cleanup so every
    # twist ends with jointOrient/rotateAxis/rotate all at zero.
    orient_studio_twist_joints_like_parents(root, namespace=namespace)
    enforce_studio_twist_translate_x(root)
    configure_studio_bend_axes(root, namespace=namespace)
    volume_report["orientation_channels"] = (
        move_all_studio_joint_orientation_to_rotate(
            root,
            namespace=namespace,
        )
    )
    volume_report["elbow_reference_bend_axes"] = (
        configure_studio_elbow_bend_axes_from_channels(namespace=namespace)
    )
    volume_report["thumb_z_only_rotates"] = (
        enforce_studio_thumb_z_only_rotates(namespace=namespace)
    )
    # Author brows last: reorienting the scaled head parent while converting
    # channels can slightly shear sibling world matrices. The final mesh-aware
    # pass guarantees exact X-to-next aim on both fresh and approved reruns.
    volume_report["brow_orientation"] = orient_studio_brow_joints(
        mesh=mesh or "", namespace=namespace
    )
    volume_report["surface_face_orientation"] = (
        orient_studio_surface_face_joints(mesh or "", root)
    )
    volume_report["eyelid_tip_zero_rotates"] = (
        zero_studio_eyelid_tip_rotates(root)
    )
    if brow_reference_positions:
        volume_report["brow_positions_final_restore"] = (
            _restore_studio_joint_world_positions(
                root, brow_reference_positions
            )
        )
    if approved_positions:
        volume_report["approved_positions_final_restore"] = (
            _restore_studio_joint_world_positions(root, approved_positions)
        )
        fitted_positions = dict(approved_positions)
        volume_report["approved_center_face_local_zeroes_final_restore"] = (
            enforce_studio_center_face_local_zeroes(
                namespace=namespace,
                preserve_nose_root_depth=bool(topology_targets),
            )
        )
        for name in ("nose_root", "nose_upper", "nose_tip", "nose_base"):
            joint = _find_template_joint(name, namespace)
            if joint:
                fitted_positions[name] = tuple(cmds.xform(
                    joint, query=True, worldSpace=True, translation=True
                ))
    elif topology_restore_targets:
        volume_report["topology_reference_positions_final_restore"] = (
            _restore_studio_joint_world_positions(root, topology_restore_targets)
        )
        if "neck2" in topology_restore_targets:
            neck1 = _find_template_joint("neck1", namespace)
            neck2 = _find_template_joint("neck2", namespace)
            head1 = _find_template_joint("head1", namespace)
            if neck1 and neck2:
                _orient_joint_x_to_child(
                    neck1, neck2, world_up=(0.0, 0.0, 1.0)
                )
            if neck2 and head1:
                _orient_joint_x_to_child(
                    neck2, head1, world_up=(0.0, 0.0, 1.0)
                )
            # The topology restore changes the neck2 aim direction. Re-author
            # the neck frames from those final pivots, then return orientation
            # from jointOrient to animator-facing rotate channels.
            volume_report["neck_reference_orientation_after_restore"] = (
                move_all_studio_joint_orientation_to_rotate(
                    root, namespace=namespace
                )
            )
        fitted_positions = _capture_studio_joint_positions(root)
    volume_report["face_local_y_up_relative_to_x"] = (
        orient_studio_face_local_y_up(root)
    )
    capture_current_pose_as_preferred_angles(root)
    # Parent-frame conversion above can change the hand's world dorsal normal.
    # Refit the digit curl frames against that final hand frame, after all
    # orientation cleanup, and recenter terminal tips in their final sections.
    _fit_progress(69, 'Refining finger frames')
    volume_report["final_digit_dorsal_frame"] = orient_studio_digit_chains(
        mesh=mesh or "",
        namespace=namespace,
        preserve_positions=False,
        preserve_knuckle_positions=True,
    )
    # The terminal recentering above may move joint 05 slightly off the
    # articulated curl plane. Re-project the complete 02-05 chain, then update
    # its local frames without moving the now-centered pivots. This guarantees
    # X-only offsets and a shared Z curl plane all the way through the tip.
    if mesh and not approved_rerun:
        volume_report["regional_digit_sections"] = refine_studio_digit_local_sections(
            mesh, namespace, protected=topology_restore_targets)
    final_digit_planes = {}
    final_digit_query = _cached_mesh_interior_query(mesh) if mesh else None
    for name, chain in _studio_finger_chains(namespace).items():
        final_digit_planes[name] = _project_finger_chain_to_tip_plane(
            chain, query=final_digit_query
        )
    volume_report["final_finger_02_05_planarity"] = final_digit_planes
    volume_report["final_finger_02_05_frames"] = orient_studio_digit_chains(
        mesh=mesh or "",
        namespace=namespace,
        preserve_positions=True,
        preserve_knuckle_positions=True,
    )
    final_fingertip_tolerance = max(
        float(get_mesh_bounds(mesh)["height"]) * 1.0e-4,
        1.0e-5,
    ) if mesh else 1.0e-5
    fingertip_iterations = []
    for iteration in range(5):
        offsets_before = _studio_fingertip_center_offsets(
            mesh, namespace=namespace
        ) if mesh else {}
        maximum_before = max(
            (max(value) for value in offsets_before.values()),
            default=0.0,
        )
        if maximum_before <= final_fingertip_tolerance:
            break
        # Recenter against the current terminal segment, then refit the plane
        # through the recentered tip. Iterate because moving joint 04 changes
        # the final segment's local cross-section direction.
        volume_report["final_digit_dorsal_frame"] = orient_studio_digit_chains(
            mesh=mesh or "",
            namespace=namespace,
            preserve_positions=False,
            preserve_knuckle_positions=True,
        )
        iteration_planes = {}
        final_digit_query = _cached_mesh_interior_query(mesh) if mesh else None
        for name, chain in _studio_finger_chains(namespace).items():
            iteration_planes[name] = _project_finger_chain_to_tip_plane(
                chain, query=final_digit_query
            )
        volume_report["final_finger_02_05_planarity"] = iteration_planes
        volume_report["final_finger_02_05_frames"] = orient_studio_digit_chains(
            mesh=mesh or "",
            namespace=namespace,
            preserve_positions=True,
            preserve_knuckle_positions=True,
        )
        offsets_after = _studio_fingertip_center_offsets(
            mesh, namespace=namespace
        ) if mesh else {}
        fingertip_iterations.append({
            "iteration": iteration + 1,
            "max_offset_before": float(maximum_before),
            "max_offset_after": float(max(
                (max(value) for value in offsets_after.values()),
                default=0.0,
            )),
        })
    volume_report["geometry_fitted_fingertips"] = (
        fit_studio_fingertips_to_mesh_sections(
            mesh, namespace=namespace
        ) if mesh else {}
    )
    volume_report["geometry_fitted_fingertip_frames"] = orient_studio_digit_chains(
        mesh=mesh or "",
        namespace=namespace,
        preserve_positions=True,
        preserve_knuckle_positions=True,
    )
    volume_report["fingertip_centering_iterations"] = {
        "iterations": fingertip_iterations,
        "tolerance": float(final_fingertip_tolerance),
        "final_offsets": _studio_fingertip_center_offsets(
            mesh, namespace=namespace
        ) if mesh else {},
    }
    # These terminal corrections are intentional, topology-aware digit
    # placement. Refresh only the digit baseline after them; the final audit
    # still checks their X-only offsets, shared bend plane, Z curl axis, and
    # actual mesh-section tip centering.
    for chain in _studio_finger_chains(namespace).values():
        for joint in chain:
            name = _short_name(joint).split(":")[-1]
            fitted_positions[name] = tuple(cmds.xform(
                joint, query=True, worldSpace=True, translation=True
            ))
    volume_report["animator_dof_policy"] = enforce_studio_joint_dof_policy(
        namespace=namespace
    )
    # Maya's joint DoF flags may relock their corresponding rotate plugs.
    # Keep the intended bend axes in the joint metadata while leaving every
    # transform channel directly editable for the rigging workflow.
    if eye_targets:
        # Restore parent-first, then orient lid chains without changing targets.
        _restore_studio_joint_world_positions(root, eye_targets)
        orient_studio_eyelid_chains_to_tips(root)
        _restore_studio_joint_world_positions(root, eye_targets)
        fitted_positions.update(eye_targets)
    unlock_studio_joint_channels(root, namespace=namespace)
    # Approved and topology position restores above can replace the neck/head
    # frames authored earlier. Rebuild the central head and face frames last.
    if mesh:
        volume_report["final_mesh_dependent_face_pivots"] = (
            fit_studio_face_pivots_to_mesh(
                mesh, namespace=namespace, skull_base=topology_restore_targets.get("head1")
            )
        )
    _fit_progress(75, 'Finalizing spine and facial frames')
    volume_report["final_centerline_mesh_alignment"] = (
        align_studio_center_face_positions(mesh, namespace=namespace)
        if mesh else {}
    )
    centerline_names = volume_report["final_centerline_mesh_alignment"].get("positions", {})
    for name, point in centerline_names.items():
        fitted_positions[name] = tuple(point)
    # The final anatomical face fit is authoritative for internal throat
    # pivots such as adams_apple1. Refresh their drift baseline here; keeping
    # the earlier provisional position falsely rejects a valid mesh-specific
    # adjustment during final validation.
    for name in volume_report.get("final_mesh_dependent_face_pivots", {}):
        joint = _find_template_joint(name, namespace)
        if joint:
            fitted_positions[name] = tuple(cmds.xform(
                joint, query=True, worldSpace=True, translation=True
            ))
    volume_report["final_centerline_root_frame"] = (
        orient_studio_root_pelvis_hipswing_y_up(namespace=namespace)
    )
    volume_report["final_centerline_spine_frame"] = orient_studio_spine_vertical(
        namespace=namespace
    )
    volume_report["final_neck1_grid_standard"] = orient_studio_neck1_grid_standard(
        namespace=namespace
    )
    volume_report["final_head_jaw_tongue_orientation"] = orient_studio_head_chains(
        namespace=namespace, include_oral=True
    )
    volume_report["final_neck2_head1_local_x_plane"] = (
        enforce_studio_neck2_head1_local_x_plane(namespace=namespace)
    )
    volume_report["final_face_local_y_up_relative_to_x"] = (
        orient_studio_face_local_y_up(root)
    )
    volume_report["final_brow_orientation"] = orient_studio_brow_joints(
        mesh=mesh or "", namespace=namespace
    )
    brow_frames = {
        name: _joint_world_axes(_find_template_joint(name, namespace))
        for name in volume_report["final_brow_orientation"]
    }
    volume_report["final_surface_face_orientation"] = (
        orient_studio_surface_face_joints(mesh or "", root)
    )
    volume_report["final_eyelid_x_to_tip"] = orient_studio_eyelid_chains_to_tips(root)
    volume_report["final_eyelid_tip_zero_rotates"] = zero_studio_eyelid_tip_rotates(root)
    # The final neck and face passes above create the intended world frames.
    # Store them on animator-facing rotate channels and leave every channel free.
    volume_report["final_face_orientation_channels"] = (
        move_all_studio_joint_orientation_to_rotate(root, namespace=namespace)
    )
    # Finish thigh-to-knee and knee-to-ankle X aims after pose restores while
    # preserving the ankle, foot, and toe world frames.
    volume_report["final_leg_x_targets"] = orient_studio_leg_chains(
        namespace=namespace,
        only_joints=("l_thigh", "r_thigh", "l_knee", "r_knee"),
    )
    # Refit the central spine and leg pivots from this mesh after all approved
    # position/frame restores. Spine fractions follow the proven Lost Souls Kid
    # proportions; knees/ankles are recentered in their own mesh sections, and
    # the foot chain follows the ankle correction as a unit.
    mesh_core_fit = (
        finalize_studio_core_positions_from_mesh(mesh, namespace=namespace)
        if mesh else {}
    )
    reference = cache.get(("studio_reference", _as_mesh_transform(mesh))) if mesh else None
    surface_points = {}
    if reference and not approved_rerun:
        query = _cached_mesh_interior_query(mesh)
        support = reference[2].get("surface_support") or reference[2]
        spine = _supported_studio_spine(topology_restore_targets, query, reference[2])
        if spine:
            nodes = {name: _find_template_joint(name, namespace) for name in spine}
            if all(nodes.values()):
                for name, target in spine.items():
                    _set_joint_world_translation_preserving_children(nodes[name], target)
                    mesh_core_fit["spine"][name] = target
                raised_neck = "neck1" in reference[2].get("raised_arm_adjustments", ())
                mesh_core_fit["raised_neck_preserved" if raised_neck else "surface_spine_preserved"] = True
        if support.get("method") == "surface":
            # A near-identical surface already supplies the sagittal bend and
            # ankle pivot. Only restore pairs verified inside the live leg.
            for side in ("l", "r"):
                names = (side + "_knee", side + "_ankle")
                if all(name in topology_targets and query.point_inside(topology_targets[name])
                       for name in names):
                    for name in names:
                        node = _find_template_joint(name, namespace)
                        _set_joint_world_translation_preserving_children(node, topology_targets[name])
                        surface_points[name] = topology_targets[name]
                    surface_points[side + "_toe"] = topology_targets[side + "_toe"]
            mesh_core_fit["surface_leg_targets"] = surface_points
    volume_report["final_mesh_dependent_spine_leg_fit"] = mesh_core_fit
    volume_report["final_neck1_after_mesh_spine_fit"] = (
        orient_studio_neck1_grid_standard(namespace=namespace)
    )
    volume_report["final_leg_x_targets_after_mesh_fit"] = orient_studio_leg_chains(
        namespace=namespace,
        only_joints=("l_thigh", "r_thigh", "l_knee", "r_knee"),
    )
    if mesh:
        volume_report["final_leg_twists_after_mesh_fit"] = _fit_studio_twist_segments(
            namespace
        )
        changed_core_names = (
            "spine1", "spine3", "spine5", "spine5_Tip", "neck1",
            "l_thigh", "r_thigh",
            "l_knee", "r_knee", "l_ankle", "r_ankle",
            "l_toe", "r_toe", "l_toeTip", "r_toeTip",
            *(mesh_core_fit.get("twists") or ()),
        )
        for name in changed_core_names:
            joint = _find_template_joint(name, namespace)
            if joint:
                fitted_positions[name] = tuple(cmds.xform(
                    joint, query=True, worldSpace=True, translation=True
                ))
        # The core mesh fit above can move spine5_Tip/neck1 after the earlier
        # face pass. Refit the skull and cervical chain against the final mesh
        # anchors now, so head1 and neck2 cannot retain stale pre-spine-fit
        # positions in the official build.
        volume_report["final_face_pivots_after_spine_fit"] = (
            fit_studio_face_pivots_to_mesh(
                mesh, namespace=namespace, skull_base=topology_restore_targets.get("head1")
            )
        )
        volume_report["final_face_centerline_after_spine_fit"] = (
            align_studio_center_face_positions(mesh, namespace=namespace)
        )
        volume_report["final_neck1_frame_after_face_refit"] = (
            orient_studio_neck1_grid_standard(namespace=namespace)
        )
        volume_report["final_neck2_midpoint_after_face_refit"] = (
            enforce_studio_neck2_midpoint(namespace=namespace)
        )
        volume_report["final_head_chain_frames_after_face_refit"] = (
            orient_studio_head_chains(namespace=namespace, include_oral=True)
        )
        volume_report["final_neck2_head1_plane_after_face_refit"] = (
            enforce_studio_neck2_head1_local_x_plane(namespace=namespace)
        )
        volume_report["final_face_orientation_channels_after_refit"] = (
            move_all_studio_joint_orientation_to_rotate(root, namespace=namespace)
        )
        face_names = set(volume_report["final_face_pivots_after_spine_fit"])
        face_names.update((
            "neck1", "neck2", "head1", "head1_Tip", "jaw", "jaw_Tip",
            "tongue1", "tongue2", "tongue3", "tongue4",
            "nose_root", "nose_upper", "nose_tip", "nose_base",
            "adams_apple1",
        ))
        for name in face_names:
            joint = _find_template_joint(name, namespace)
            if joint:
                fitted_positions[name] = tuple(cmds.xform(
                    joint, query=True, worldSpace=True, translation=True
                ))
    # Finish after every frame/pose restore so every non-corrective twist joint
    # lies on its parent's local X axis. Channels remain unlocked for editing.
    _fit_progress(81, 'Finalizing limb and twist frames')
    volume_report["final_twist_translate_x"] = enforce_studio_twist_translate_x(
        root
    )
    if mesh:
        for name in volume_report["final_twist_translate_x"]:
            joint = _find_template_joint(name, namespace)
            if joint:
                fitted_positions[name] = tuple(cmds.xform(
                    joint, query=True, worldSpace=True, translation=True
                ))
    # Final mesh fitting and frame cleanup above can author jointOrient again.
    # Convert the completed frames to animator-facing rotate channels only
    # after those passes, then reassert the dedicated knee, twist, and finger
    # channel rules. This keeps one consistent result from the UI build path.
    volume_report["final_orientation_channels"] = (
        move_all_studio_joint_orientation_to_rotate(root, namespace=namespace)
    )
    volume_report["final_knee_y_hinges"] = enforce_studio_knee_y_hinges(
        namespace=namespace
    )
    # The knee solver re-authors the thigh basis, so absorb that basis into
    # rotate channels as well before validating zeroed jointOrient values.
    volume_report["final_post_knee_orientation_channels"] = (
        move_all_studio_joint_orientation_to_rotate(root, namespace=namespace)
    )
    volume_report["final_twist_parent_frames"] = (
        orient_studio_twist_joints_like_parents(root, namespace=namespace)
    )
    # Final world-frame conversion can leave a few intermediate phalanges a
    # fraction off the shared plane. Project those pivots after all parent
    # frames are stable, then rebuild their X-to-child frames and zero the
    # non-curl channels once more. Tips stay fixed at their mesh-section center.
    final_digit_plane_projection = {}
    for name, chain in _studio_finger_chains(namespace).items():
        final_digit_plane_projection[name] = _project_finger_chain_to_tip_plane(
            chain, query=None
        )
    volume_report["final_finger_02_05_planarity"] = final_digit_plane_projection
    volume_report["final_finger_02_05_frames"] = orient_studio_digit_chains(
        mesh=mesh or "",
        namespace=namespace,
        preserve_positions=True,
        preserve_knuckle_positions=True,
    )
    # The digit frame pass also adjusts the hand and hand-tip bases. Convert
    # those final frames to rotate channels after it, then zero the phalange
    # rest rotations without disturbing the established world frames.
    volume_report["final_post_digit_orientation_channels"] = (
        move_all_studio_joint_orientation_to_rotate(root, namespace=namespace)
    )
    for chain in _studio_finger_chains(namespace).values():
        for joint in chain:
            name = _short_name(joint).split(":")[-1]
            fitted_positions[name] = tuple(cmds.xform(
                joint, query=True, worldSpace=True, translation=True
            ))
    if mesh:
        volume_report["final_toe_pivots_inside_mesh_bounds"] = (
            fit_studio_toe_pivots_to_volume(mesh, namespace=namespace, reference_points=surface_points)
        )
        volume_report["final_foot_local_x_frames"] = orient_studio_leg_chains(
            namespace=namespace,
            only_joints=("l_ankle", "r_ankle", "l_toe", "r_toe"),
        )
        for side in ("l", "r"):
            for name in ("{0}_ankle".format(side), "{0}_toe".format(side), "{0}_toeTip".format(side)):
                joint = _find_template_joint(name, namespace)
                if joint:
                    fitted_positions[name] = tuple(cmds.xform(
                        joint, query=True, worldSpace=True, translation=True
                    ))
    # The visible *_guide locators are the artist-approved mesh-dependent
    # landmarks. Read their live positions before falling back to the freshly
    # solved points; later detailed-fit passes can otherwise pull the final
    # joints away from the guides the artist actually reviewed.
    guide_landmark_targets = (
        ("l_upperarm", "l_upperarm"),
        ("r_upperarm", "r_upperarm"),
        ("l_lowerarm", "l_lowerarm"),
        ("r_lowerarm", "r_lowerarm"),
        ("l_thigh", "l_thigh"),
        ("r_thigh", "r_thigh"),
    )
    guide_landmark_report = {}
    guide_groups = cmds.ls(
        "auto_joint_guides_grp", long=True, type="transform"
    ) or []
    if not guide_groups:
        guide_groups = cmds.ls(
            "*auto_joint_guides_grp*", long=True, type="transform"
        ) or []
    mesh_bounds = get_mesh_bounds(mesh) if mesh and cmds.objExists(mesh) else None
    mesh_height = float(mesh_bounds["height"]) if mesh_bounds else 0.0
    guide_bounds_tolerance = max(mesh_height * 0.005, 1.0e-4)
    mesh_minimum = (
        (float(mesh_bounds["min"].x), float(mesh_bounds["min"].y), float(mesh_bounds["min"].z))
        if mesh_bounds else None
    )
    mesh_maximum = (
        (float(mesh_bounds["max"].x), float(mesh_bounds["max"].y), float(mesh_bounds["max"].z))
        if mesh_bounds else None
    )
    fallback_query = _cached_mesh_interior_query(mesh) if mesh else None
    for point_name, joint_name in guide_landmark_targets:
        guide_name = point_name + "_guide"
        guide_node = None
        for group in guide_groups:
            for child in cmds.listRelatives(
                group, children=True, type="transform", fullPath=True
            ) or []:
                if _short_name(child).split(":")[-1] == guide_name and _artist_guide(child):
                    guide_node = child
                    break
            if guide_node:
                break
        source = "scene_guide" if guide_node else "solver_point"
        target = (
            tuple(cmds.xform(
                guide_node, query=True, worldSpace=True, translation=True
            ))
            if guide_node else points.get(point_name)
        )
        joint = _find_template_joint(joint_name, namespace)
        if target is None or not joint:
            guide_landmark_report[joint_name] = {
                "applied": False,
                "reason": "missing landmark or joint",
                "source": source,
            }
            continue
        target = tuple(float(value) for value in target)
        if source == "scene_guide" and mesh_bounds:
            inside_bounds = all(
                mesh_minimum[index] - guide_bounds_tolerance
                <= target[index]
                <= mesh_maximum[index] + guide_bounds_tolerance
                for index in range(3)
            )
        else:
            inside_bounds = bool(
                fallback_query is None or fallback_query.point_inside(target)
            )
        if not inside_bounds:
            guide_landmark_report[joint_name] = {
                "applied": False,
                "reason": "landmark is outside mesh bounds",
                "source": source,
                "target": target,
            }
            continue
        _set_joint_world_translation_preserving_children(joint, target)
        fitted_positions[joint_name] = tuple(cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        ))
        guide_landmark_report[joint_name] = {
            "applied": True,
            "position": target,
            "source": source,
            "guide": guide_node,
        }
    _fit_progress(85, 'Applying guide and regional corrections')
    volume_report["final_mesh_guide_landmarks"] = guide_landmark_report
    # Guides can restore a thigh root after the earlier mesh-core pass has
    # already positioned its knee. Refit both knee pivots against the final
    # guided hip and ankle positions so the leg line remains mesh-centered.
    volume_report["final_mesh_knee_alignment"] = (
        align_studio_knees_to_final_mesh_line(mesh, namespace=namespace)
        if mesh else {}
    )
    for name, position in volume_report["final_mesh_knee_alignment"].items():
        fitted_positions[name] = position
    changed_arm_joints = tuple(
        name for name in ("l_upperarm", "r_upperarm", "l_lowerarm", "r_lowerarm")
        if guide_landmark_report.get(name, {}).get("applied")
    )
    if changed_arm_joints:
        changed_arm_sides = {
            name.split("_", 1)[0] for name in changed_arm_joints
        }
        changed_arm_frames = tuple(
            "{0}_{1}".format(side, role)
            for side in sorted(changed_arm_sides)
            for role in ("clavicle", "upperarm", "lowerarm", "hand")
        )
        volume_report["final_guide_arm_frames"] = orient_studio_arm_chains(
            mesh=mesh or "",
            namespace=namespace,
            only_joints=changed_arm_frames,
        )
    changed_thigh_joints = tuple(
        name for name in ("l_thigh", "r_thigh")
        if guide_landmark_report.get(name, {}).get("applied")
    )
    if changed_thigh_joints:
        volume_report["final_guide_thigh_frames"] = orient_studio_leg_chains(
            namespace=namespace,
            only_joints=changed_thigh_joints,
        )
        volume_report["final_guide_knee_hinges"] = enforce_studio_knee_y_hinges(
            namespace=namespace
        )
        move_all_studio_joint_orientation_to_rotate(root, namespace=namespace)
    if changed_arm_joints or changed_thigh_joints:
        volume_report["final_guide_twists"] = _fit_studio_twist_segments(namespace)
        volume_report["final_guide_twist_local_x"] = enforce_studio_twist_translate_x(root)
        move_all_studio_joint_orientation_to_rotate(root, namespace=namespace)
        for name in changed_arm_joints + changed_thigh_joints:
            joint = _find_template_joint(name, namespace)
            if joint:
                fitted_positions[name] = tuple(cmds.xform(
                    joint, query=True, worldSpace=True, translation=True
                ))
        for name in volume_report["final_guide_twists"]:
            joint = _find_template_joint(name, namespace)
            if joint:
                fitted_positions[_short_name(joint).split(":")[-1]] = tuple(
                    cmds.xform(joint, query=True, worldSpace=True, translation=True)
                )

    # The guide pass can restore the original solver point after the earlier
    # superior-shoulder fit. Reapply the mesh-relative landmark after guides so
    # it is the actual final upperarm pivot used by the official placer.
    if mesh:
        query = _cached_mesh_interior_query(mesh)
        shoulder_points = {}
        for side in ("l", "r"):
            for role in ("clavicle", "upperarm", "lowerarm"):
                name = "{0}_{1}".format(side, role)
                joint = _find_template_joint(name, namespace)
                if joint:
                    shoulder_points[name] = tuple(cmds.xform(
                        joint, query=True, worldSpace=True, translation=True
                    ))
        refined_shoulders = refine_shoulder_landmarks(shoulder_points, query)
        final_shoulders = {}
        shoulder_report = {}
        for side in ("l", "r"):
            names = (side + "_clavicle", side + "_upperarm")
            targets = {n: topology_restore_targets[n] for n in names
                       if n in topology_restore_targets}
            use_reference = (not approved_rerun and len(targets) == 2
                             and all(n in shoulder_points for n in names)
                             and all(query.point_inside(p) for p in targets.values())
                             and (1 if side == "l" else -1) *
                             (targets[names[1]][0] - targets[names[0]][0]) > 0)
            if approved_rerun:
                shoulder_report[side] = {"status": "approved_pose_preserved"}
                continue
            guide = guide_landmark_report.get(names[1], {})
            if guide.get("applied") and guide["source"] == "scene_guide":
                shoulder_report[side] = {"status": "artist_guide_preserved"}
                continue
            if not use_reference:
                targets = {names[1]: refined_shoulders.get(names[1])}
            applied = {}
            name = names[1]
            joint = _find_template_joint(name, namespace)
            target = targets.get(name)
            if joint and target is not None:
                _set_joint_world_translation_preserving_children(joint, target)
                applied[name] = fitted_positions[name] = final_shoulders[name] = target
            shoulder_report[side] = {"status": "topology" if use_reference else "geometry",
                "before": {n: shoulder_points.get(n) for n in names}, "applied": applied}
        volume_report["regional_shoulder_fit"] = shoulder_report
        volume_report["final_mesh_superior_shoulders"] = final_shoulders
        if final_shoulders:
            shoulder_sides = {
                name.split("_", 1)[0] for name in final_shoulders
            }
            shoulder_arm_frames = tuple(
                "{0}_{1}".format(side, role)
                for side in sorted(shoulder_sides)
                for role in ("clavicle", "upperarm", "lowerarm", "hand")
            )
            if not topology_targets:
                for side in sorted(shoulder_sides):
                    target = align_studio_palm_to_elbow_plane(mesh, side, namespace)
                    if target is not None:
                        fitted_positions[side + "_handTip"] = target
            volume_report["final_superior_shoulder_arm_frames"] = (
                orient_studio_arm_chains(
                    mesh=mesh,
                    namespace=namespace,
                    only_joints=shoulder_arm_frames,
                )
            )
            volume_report["final_shoulder_twists"] = _fit_studio_twist_segments(namespace)
    pelvis_joint = _find_template_joint("pelvis", namespace)
    hipswing_joint = _find_template_joint("hipswing", namespace)
    pelvic_names = PELVIC_TOPOLOGY_JOINTS
    pelvic_nodes = {name: _find_template_joint(name, namespace) for name in pelvic_names}
    pelvic_targets = {name: topology_restore_targets[name] for name in pelvic_names
                      if name in topology_restore_targets}
    use_pelvic_topology = bool(mesh and not approved_rerun and all(pelvic_nodes.values())
                               and len(pelvic_targets) == len(pelvic_names))
    if use_pelvic_topology:
        query = _cached_mesh_interior_query(mesh)
        # Control pivots coincide. Femoral heads retain their own transfer heights.
        pivot = pelvic_targets["pelvis"]
        pelvic_targets["hipswing"] = pivot
        for name in ("l_thigh", "r_thigh"):
            guide = guide_landmark_report.get(name, {})
            if guide.get("applied") and guide["source"] == "scene_guide":
                pelvic_targets[name] = guide["position"]
        use_pelvic_topology = (pelvic_targets["spine1"][1] > pivot[1]
                               and all(query.point_inside(p) for p in pelvic_targets.values()))
    if use_pelvic_topology:
        before = regional_snapshot()
        for name in sorted(pelvic_names, key=lambda n: pelvic_nodes[n].count("|")):
            _set_joint_world_translation_preserving_children(pelvic_nodes[name], pelvic_targets[name])
        orient_studio_root_pelvis_hipswing_y_up(namespace=namespace)
        orient_studio_spine_vertical(namespace=namespace)
        orient_studio_leg_chains(namespace=namespace)
        _fit_studio_twist_segments(namespace)
        current = _capture_studio_joint_positions(root)
        for name in pelvic_names:
            fitted_positions[name] = pelvic_targets[name]
        volume_report["regional_pelvis_fit"] = {"status": "topology_applied", "targets": pelvic_targets,
                                                  "before": {n: before.get(n) for n in pelvic_names},
                                                  "after": {n: current[n] for n in pelvic_names}}
    else:
        # Retain the volume fit unless an independent crotch transition supports a correction.
        if mesh and not approved_rerun:
            protected = [name for name, entry in guide_landmark_report.items()
                         if entry.get("applied") and entry["source"] == "scene_guide"]
            regional = refine_studio_pelvic_region(mesh, namespace, protected)
            volume_report["regional_pelvis_fit"] = regional
            if regional.get("status") == "applied":
                volume_report["regional_knee_alignment"] = align_studio_knees_to_final_mesh_line(mesh, namespace=namespace)
                orient_studio_leg_chains(namespace=namespace)
                _fit_studio_twist_segments(namespace)
                current = _capture_studio_joint_positions(root)
                for name in ("pelvis", "hipswing", "l_thigh", "r_thigh", "l_knee", "r_knee"):
                    if name in current:
                        fitted_positions[name] = current[name]
    # The final spine/leg mesh fit can move pelvis after its earlier frame
    # alignment. Reassert the shared pelvis/hipswing pivot at the end of the
    # official build so the two controls remain exactly coincident.
    hipswing_joint = _find_template_joint("hipswing", namespace)
    if pelvis_joint and hipswing_joint:
        pelvis_position = tuple(cmds.xform(
            pelvis_joint, query=True, worldSpace=True, translation=True
        ))
        _set_joint_world_translation_preserving_children(
            hipswing_joint, pelvis_position
        )
        volume_report["final_hipswing_pelvis_pivot"] = {
            "position": pelvis_position,
            "coincident": True,
        }
        for joint in (pelvis_joint, hipswing_joint):
            fitted_positions[_short_name(joint).split(":")[-1]] = tuple(
                cmds.xform(joint, query=True, worldSpace=True, translation=True)
            )
    # Reapply the production joint policies after every fitting/frame pass:
    # twist bones carry no rest rotation, and remain positioned on local X.
    _fit_progress(89, 'Enforcing final hinge constraints')
    volume_report["final_knee_y_hinges"] = enforce_studio_knee_y_hinges(
        namespace=namespace
    )
    volume_report["final_post_knee_orientation_channels"] = (
        move_all_studio_joint_orientation_to_rotate(root, namespace=namespace)
    )
    volume_report["final_elbow_z_preferred_angles"] = (
        configure_studio_elbow_bend_axes_from_channels(namespace=namespace)
    )
    volume_report["final_elbow_z_hinge_frames"] = (
        orient_studio_elbow_z_hinge_frames(namespace=namespace)
    )
    volume_report["final_elbow_orientation_channels"] = (
        move_all_studio_joint_orientation_to_rotate(root, namespace=namespace)
    )
    volume_report["final_elbow_zero_bind_rotations"] = (
        zero_studio_elbow_bind_rotations(namespace=namespace)
    )
    volume_report["final_twist_zero_rotations"] = (
        orient_studio_twist_joints_like_parents(root, namespace=namespace)
    )
    volume_report["final_twist_local_x"] = enforce_studio_twist_translate_x(root)
    # Final arm-frame fitting can change the hand's dorsal/side axes after the
    # earlier fingertip pass. Recenter against the actual mesh using those
    # final axes, then rebuild only the articulated finger planes and frames.
    if mesh:
        # The final centering pass must start on the correct branch. A
        # plausible palm section alone cannot identify an extended tip.
        has_correspondence = reference and reference[2].get("method") in ("indexed", "reindexed")
        if imported is not None and not approved_rerun and not has_correspondence:
            volume_report["custom_digits"] = _hand_fit.fit_custom_digit_branches(
                mesh, namespace, _cached_mesh_interior_query(mesh),
                hand_observations=hand_observations,
            )
            roles = set(volume_report["custom_digits"]["tips"])
            cache["measured_fingertips"] = roles
            if roles:
                volume_report["custom_digit_rules"] = _hand_fit.conform_measured_fingers(
                    mesh, namespace, _studio_finger_chains(namespace), roles,
                    _cached_mesh_interior_query(mesh),
                )
        volume_report["final_hand_frame_digit_fit"] = orient_studio_digit_chains(
            mesh=mesh,
            namespace=namespace,
            preserve_positions=True,
            preserve_knuckle_positions=True,
        )
        final_digit_query = _cached_mesh_interior_query(mesh)
        chains = _studio_finger_chains(namespace)
        pending = set(chains)
        history = []
        tolerance = max(final_digit_query.bounds["height"] * 1e-4, 1e-5)
        for attempt in range(3):
            # Projecting the intermediate phalanges changes the terminal
            # section normal. Re-sample only unresolved fingers after that
            # change and stop if the residual no longer improves.
            fit = fit_studio_fingertips_to_mesh_sections(mesh, namespace, only_chains=pending)
            volume_report.setdefault("final_mesh_section_fingertip_fit", {}).update(fit)
            planes = {name: _project_finger_chain_to_tip_plane(chains[name], query=final_digit_query)
                      for name in sorted(pending)}
            volume_report.setdefault("final_mesh_section_finger_planes", {}).update(planes)
            adjusted = _hand_fit.settle_measured_thumbs(
                chains, namespace, final_digit_query, pending.intersection(cache.get("measured_fingertips", ()))
            )
            volume_report["final_mesh_section_digit_frames"] = orient_studio_digit_chains(
                mesh=mesh, namespace=namespace, preserve_positions=True,
                preserve_knuckle_positions=True,
            )
            offsets = _studio_fingertip_center_offsets(mesh, namespace=namespace)
            pending = {key for key, values in offsets.items() if max(values) > tolerance}
            pending.update(adjusted)
            worst = max((max(values) for values in offsets.values()), default=0.0)
            history.append({"max_offset": worst, "unresolved": sorted(pending)})
            if not pending or (attempt and not adjusted and worst >= history[-2]["max_offset"]):
                break
        volume_report["fingertip_convergence"] = history
        volume_report["final_mesh_section_fingertip_offsets"] = offsets
        if volume_report.get("custom_digits", {}).get("tips"):
            _hand_fit.check_custom_digit_tips(volume_report["custom_digits"], chains)
        move_all_studio_joint_orientation_to_rotate(root, namespace=namespace)
        for chain in chains.values():
            for joint in chain:
                name = _short_name(joint).split(":")[-1]
                fitted_positions[name] = tuple(cmds.xform(
                    joint, query=True, worldSpace=True, translation=True
                ))
    # Refresh twist anchors after the final segment rebuild,
    # while leaving unrelated fitted positions available to drift validation.
    for joint in cmds.listRelatives(
        root, allDescendents=True, type="joint", fullPath=True
    ) or []:
        short = _short_name(joint).split(":")[-1]
        if "twist" in short.lower():
            fitted_positions[short] = tuple(float(value) for value in cmds.xform(
                joint, query=True, worldSpace=True, translation=True
            ))
    _fit_progress(92, 'Grounding toes and validating skeleton')
    volume_report["regional_checkpoints"]["final"] = regional_snapshot()
    unlock_studio_joint_channels(root, namespace=namespace)
    if mesh:
        ground_y = float(get_mesh_bounds(mesh)["min"].y)
        volume_report["ground_y"] = ground_y
        volume_report["final_toe_ground_rotation"] = ground_studio_toe_tips_by_rotation(
            namespace, ground_y=ground_y
        )
        for side, result in volume_report["final_toe_ground_rotation"].items():
            if result["status"] != "grounded":
                raise RuntimeError(f"Toe grounding failed for {side}: {result['reason']}")
            fitted_positions[side + "_toeTip"] = result["after"]
        volume_report["final_joint_placement"] = validate_studio_final_joint_placement(
            mesh,
            root,
            fitted_positions=fitted_positions,
            validate_orientations=True,
            validate_center_face_alignment=not (approved_rerun or topology_targets),
            validate_fingertip_centering=True,
            validate_neck2_midpoint="neck2" not in topology_restore_targets,
            validate_nose_root_local_zero=False,
        )
        diagnostics = {}
        for node in all_joints:
            role = _short_name(node).rsplit(":", 1)[-1]
            accepted = fitted_positions.get(role)
            if accepted is None or not cmds.objExists(node):
                continue
            final = tuple(cmds.xform(node, query=True, worldSpace=True, translation=True))
            row = {
                "node": node, "prediction": initial_predictions.get(role),
                "topology": topology_targets.get(role), "accepted": accepted,
                "final": final, "drift": math.dist(accepted, final),
            }
            if role in brow_frames:
                axes = _joint_world_axes(node)
                cosine = (sum(axes[k] * brow_frames[role][k] for k in "xyz") - 1.0) / 2.0
                row["orientation_drift_degrees"] = math.degrees(math.acos(max(-1.0, min(1.0, cosine))))
                row["orientation_stage"] = "final_brow_orientation"
            diagnostics[role] = row
        volume_report["joint_diagnostics"] = diagnostics
        volume_report["reference_cases"] = reference_cases
        volume_report["profile_proposal"] = cache.get("profile_proposal", {"evaluated": False})
        if reference:
            volume_report["reference_match"] = dict(reference[2], cases=reference[1])
        _set_string_attr(
            root,
            STUDIO_VOLUME_REPORT_ATTR,
            json.dumps(volume_report, sort_keys=True),
        )
    return root, len(all_joints), len(template_joint_nodes) - len(all_joints)


@undoable("Preview Joint Placement")
@_placement_operation
def preview_biped_joint_placement(
    mesh: str,
    solver: str = "production",
    landmark_points: Optional[Dict[str, Vector3]] = None,
    template_path: str = DEFAULT_PLACEMENT_TEMPLATE,
    create_guides: bool = True,
    joint_map: Optional[dict] = None,
    use_topology_reference: bool = False,
) -> PlacementPreview:
    """Solve and validate placement without creating or replacing a skeleton."""
    clear_mesh_query_cache()
    mesh = _as_mesh_transform(mesh)
    solver_name = str(solver or "production").strip().lower()
    placement_frame = (
        placement_frame_from_mapping(joint_map)
        if mapped_hierarchy_requested(joint_map)
        else PlacementFrame()
    )
    if solver_name in {"production", "hybrid", "volume", "ml_hybrid"}:
        points, confidence, mesh_report, outside_joints, clearance = solve_production_biped_points(
            mesh,
            landmark_points=landmark_points,
            template_path=template_path,
            joint_map=joint_map,
            use_topology_reference=use_topology_reference,
        )
        method = "production_hybrid"
        resolved_template_path = Path(template_path).expanduser().resolve().as_posix() if template_path else ""
    elif solver_name in {"basic", "proportional", "legacy"}:
        points, confidence = solve_basic_biped_points(mesh)
        mesh_report = analyze_mesh_for_joint_placement(mesh)
        outside_joints = validate_points_inside_mesh(mesh, points)
        clearance = {}
        method = "legacy_proportional"
        resolved_template_path = ""
    else:
        cmds.error("Unknown joint placement solver: {0}".format(solver))

    anatomical_issues = validate_anatomical_layout(
        points,
        get_mesh_bounds(mesh),
        frame=placement_frame,
    )
    requires_review = bool(
        outside_joints or anatomical_issues or not mesh_report.is_closed_manifold
    )
    pose_type, pose_angle_degrees = classify_arm_pose(points, frame=placement_frame)
    planar_deviation = measure_planar_deviation(points, frame=placement_frame)
    guides = []
    if create_guides:
        guides = create_guides_from_points(
            points,
            confidence=confidence,
            outside_joints=outside_joints,
        )

    return PlacementPreview(
        mesh=mesh,
        points=points,
        confidence=confidence,
        clearance=clearance,
        geometry_report=mesh_report.as_dict(),
        outside_joints=outside_joints,
        anatomical_issues=anatomical_issues,
        pose_type=pose_type,
        pose_angle_degrees=pose_angle_degrees,
        planar_deviation=planar_deviation,
        method=method,
        template_path=resolved_template_path,
        requires_review=requires_review,
        guides=guides,
    )


@undoable("Place Biped Joints")
@cleanup_temp_bones
@_placement_operation
def build_basic_biped_skeleton(
    mesh: str,
    orient: bool = True,
    replace_existing: bool = True,
    create_guides: bool = False,
    solver: str = "production",
    landmark_points: Optional[Dict[str, Vector3]] = None,
    template_path: str = DEFAULT_PLACEMENT_TEMPLATE,
    template_namespace: str = "",
    require_interior: bool = False,
    joint_map: Optional[dict] = None,
    import_skin_weights: bool = False,
    use_topology_reference: bool = False,
    face_joint_map: Optional[dict] = None,
    require_review_free: bool = False,
    *, hand_observations: Optional[dict] = None,
) -> PlacementResult:
    """Build a skeleton, optionally reviewing calibrated hand observations on new custom fits.

    Pass preview_hand_landmarks(...)["observations"] in metres. Measurements
    are rechecked against the live hand and cannot replace existing rigs,
    approved placements, or verified topology. Build runs no external model.
    """
    # Existing artist-adjusted guide locators are authoritative inputs to the
    # official fit.  Preview normally refreshes the guide group from the raw
    # solver output, so snapshot the arm/thigh guides before preview and keep
    # them intact through the final guide-driven joint pass below.
    _FIT_CACHE.get()["template_path"] = template_path
    supplied_body_map, supplied_face_map, mapping_source = resolve_placement_mapping(
        joint_map, face_joint_map,
        root_joint=(_find_template_joint("origin", namespace=template_namespace)
                    if joint_map is None else None),
    )
    studio_namespace = mapped_studio_template_namespace(supplied_body_map)
    if studio_namespace is None and any(_slot_value(row) for row in supplied_body_map.values()):
        missing = mapped_hierarchy_missing_slots(supplied_body_map)
        if missing:
            raise RuntimeError("Required HIK assignments missing: " + ", ".join(missing))
    if studio_namespace is not None:
        # Reject feedback from bound joints before even creating preview guides.
        _require_unbound_studio_joints(sorted({n for n in supplied_body_map.paths.values() if n}))
        template_namespace = studio_namespace
        _bind_studio_roles(supplied_body_map, studio_namespace, supplied_face_map)
        # Keep the production studio solver, rather than routing to the generic solver.
        joint_map = None
    else:
        joint_map = supplied_body_map
    print("[joint_placer] Mapping source: {}; strategy: {}".format(
        mapping_source, "mapped" if mapped_hierarchy_requested(joint_map) else "studio"))
    guide_landmark_names = (
        "l_upperarm", "r_upperarm", "l_lowerarm", "r_lowerarm",
        "l_thigh", "r_thigh",
    )
    _fit_progress(2, 'Inspecting guides and existing skeleton')
    existing_guide_points = {}
    existing_guide_nodes = {}
    if create_guides:
        guide_groups = cmds.ls(
            "auto_joint_guides_grp", long=True, type="transform"
        ) or cmds.ls(
            "*auto_joint_guides_grp*", long=True, type="transform"
        ) or []
        for group in guide_groups:
            for child in cmds.listRelatives(
                group, children=True, type="transform", fullPath=True
            ) or []:
                short_name = _short_name(child).split(":")[-1]
                if short_name not in {
                    name + "_guide" for name in guide_landmark_names
                }:
                    continue
                if not _artist_guide(child):
                    continue
                landmark = short_name[:-6]
                existing_guide_nodes[landmark] = child
                existing_guide_points[landmark] = tuple(
                    float(value) for value in cmds.xform(
                        child, query=True, worldSpace=True, translation=True
                    )
                )
        if existing_guide_points:
            landmark_points = dict(landmark_points or {})
            landmark_points.update(existing_guide_points)

    approved_world_matrices = None
    existing_root = _find_template_joint("origin", namespace=template_namespace)
    reference_available = False
    if use_topology_reference and not mapped_hierarchy_requested(joint_map):
        reference_available = bool(solve_studio_reference_points(mesh)[0])
    if (
        replace_existing
        and not mapped_hierarchy_requested(joint_map)
        and existing_root
        and cmds.objExists(existing_root)
        and is_studio_template_skeleton(
            existing_root, namespace=template_namespace
        )
    ):
        if reference_available:
            # Use the same confirmed reference on the first and subsequent
            # solves. Switching to the generic rerun refits already fitted legs.
            cmds.warning(
                "[joint_placer] Re-fitting the existing hierarchy from "
                "mesh-corresponded project-rig landmarks."
            )
        elif _approved_placement_matches_mesh(existing_root, mesh):
            approved_world_matrices = _capture_studio_joint_world_matrices(
                existing_root
            )
        else:
            has_signature = cmds.attributeQuery(
                PLACEMENT_MESH_SIGNATURE_ATTR,
                node=existing_root,
                exists=True,
            )
            if not has_signature and _legacy_studio_pose_matches_mesh(
                existing_root,
                mesh,
                anchor_names=extract_studio_template_core_points(
                    template_path
                ).keys(),
            ):
                approved_world_matrices = _capture_studio_joint_world_matrices(
                    existing_root
                )
                cmds.warning(
                    "[joint_placer] Preserving the existing legacy studio pose "
                    "because its core anchors already fit the selected mesh."
                )
            else:
                cmds.warning(
                    "[joint_placer] Existing approved positions belong to a different "
                    "mesh; refitting the hierarchy from the selected mesh."
                )

    _fit_progress(10, 'Solving mesh and reference landmarks')
    preview = preview_biped_joint_placement(
        mesh,
        solver=solver,
        landmark_points=landmark_points,
        template_path=template_path,
        # Keep a previously reviewed guide group stable. A fresh guide group
        # is still created on first placement when no artist guides exist.
        create_guides=False,
        joint_map=joint_map,
        use_topology_reference=use_topology_reference,
    )
    if require_review_free and preview.requires_review:
        reasons = list(preview.anatomical_issues)
        if preview.outside_joints:
            reasons.append("Unverified joints " + ", ".join(preview.outside_joints))
        if not preview.geometry_report["is_closed_manifold"]:
            reasons.append("Mesh must be one closed manifold shell")
        raise RuntimeError("Placement requires review before writing joints. " + ". ".join(reasons))
    if create_guides and not existing_guide_points:
        create_guides_from_points(
            preview.points, confidence=preview.confidence, outside_joints=preview.outside_joints
        )
    for landmark, position in existing_guide_points.items():
        guide = existing_guide_nodes.get(landmark)
        if guide and cmds.objExists(guide):
            cmds.xform(guide, worldSpace=True, translation=position)
    if require_interior and preview.outside_joints:
        cmds.error(
            "Joint placement could not prove these joints are inside the mesh: {0}".format(
                ", ".join(preview.outside_joints)
            )
        )
    if preview.requires_review:
        reasons = []
        if not preview.geometry_report["is_closed_manifold"]:
            reasons.append("mesh is not one closed manifold shell")
        if preview.outside_joints:
            reasons.append("unverified joints: {0}".format(", ".join(preview.outside_joints)))
        if preview.anatomical_issues:
            reasons.append("anatomy checks: {0}".format("; ".join(preview.anatomical_issues)))
        cmds.warning("[joint_placer] Review required: {0}.".format("; ".join(reasons)))

    _fit_progress(25, 'Preparing skeleton fit')
    template_joint_count = 0
    reverse_foot_joint_count = 0
    detail_placement_report = {}
    use_mapped_hierarchy = (
        preview.method == "production_hybrid"
        and mapped_hierarchy_requested(joint_map)
    )
    if preview.method == "production_hybrid":
        if use_mapped_hierarchy:
            # Use the same face assignments without enabling studio namespace
            # lookups for unrelated body joints on this non-template rig.
            _bind_studio_roles(supplied_body_map, None, supplied_face_map)
            root_joint, template_joint_count, reverse_foot_joint_count, detail_placement_report = fit_mapped_skeleton(
                mesh,
                preview.points,
                joint_map,
                progress=_fit_progress,
            )
        else:
            root_joint, template_joint_count, reverse_foot_joint_count = fit_studio_template_skeleton(
                preview.points,
                mesh=mesh,
                template_path=template_path,
                namespace=template_namespace,
                replace_existing=replace_existing,
                approved_world_matrices=approved_world_matrices,
                use_topology_reference=use_topology_reference,
                hand_observations=hand_observations,
            )
        tag_pose_metadata(root_joint, preview.pose_type, preview.pose_angle_degrees)
    else:
        # The proportional hierarchy remains an internal fallback for the
        # explicitly requested legacy solver; it is not a selectable layout.
        root_joint = build_skeleton_from_points(
            preview.points,
            root_name="origin",
            orient=orient,
            replace_existing=replace_existing,
            pose_type=preview.pose_type,
            pose_angle_degrees=preview.pose_angle_degrees,
        )

    _fit_progress(94, 'Collecting placement diagnostics')
    result_outside_joints = list(preview.outside_joints)
    if (
        not use_mapped_hierarchy
        and root_joint
        and cmds.attributeQuery(HAND_FIT_REPORT_ATTR, node=root_joint, exists=True)
    ):
        try:
            hand_report = json.loads(
                cmds.getAttr("{0}.{1}".format(root_joint, HAND_FIT_REPORT_ATTR)) or "{}"
            )
        except (TypeError, ValueError):
            hand_report = {}
        detail_placement_report["studio_hand_fit"] = hand_report
        result_outside_joints.extend(hand_report.get("outside_joints") or [])
        if cmds.attributeQuery(STUDIO_VOLUME_REPORT_ATTR, node=root_joint, exists=True):
            try:
                volume_report = json.loads(
                    cmds.getAttr(
                        "{0}.{1}".format(root_joint, STUDIO_VOLUME_REPORT_ATTR)
                    ) or "{}"
                )
            except (TypeError, ValueError):
                volume_report = {}
            detail_placement_report["studio_volume_fit"] = volume_report
            result_outside_joints.extend(volume_report.get("outside_joints") or [])
    result_outside_joints = list(dict.fromkeys(result_outside_joints))
    if require_interior and result_outside_joints:
        cmds.error(
            "Joint placement could not prove these joints are inside the mesh: {0}".format(
                ", ".join(result_outside_joints)
            )
        )

    _fit_progress(96, 'Building HIK mappings')
    if mapped_hierarchy_requested(supplied_body_map) and (use_mapped_hierarchy or studio_namespace is not None):
        body_joint_map = dict(supplied_body_map)
        face_joint_map = supplied_face_map
        if face_joint_map is None:
            face_joint_map = setup_hik.resolve_face_mapping(
                setup_hik.populate_default_face_map_from_scene(),
                lambda name: _find_template_joint(name, template_namespace) or "",
            )
        missing_slots = mapped_hierarchy_missing_slots(body_joint_map)
    else:
        body_joint_map, face_joint_map = make_hik_maps_from_root(root_joint)
        missing_slots = validate_body_joint_map(body_joint_map)
    if missing_slots:
        cmds.warning(
            "[joint_placer] Generated skeleton did not fill HIK slots: {0}".format(
                ", ".join(missing_slots)
            )
        )

    if import_skin_weights:
        detail_placement_report["skin_weight_import"] = import_matching_skin_weights(
            preview.mesh
        )
    else:
        detail_placement_report["skin_weight_import"] = {
            "mesh": _short_name(preview.mesh),
            "imported": False,
            "skipped": True,
            "reason": "disabled_for_joint_placement_performance",
        }

    preserved_approved_mapped_pose = bool(
        use_mapped_hierarchy
        and detail_placement_report.get(
            "mapped_pose_preserved_due_locked_details"
        )
    )
    detail_placement_report["removed_auto_joint_guides"] = (
        [] if preserved_approved_mapped_pose or existing_guide_points else delete_auto_joint_guides()
    )
    if preserved_approved_mapped_pose:
        detail_placement_report["auto_joint_guides_cleanup_skipped"] = (
            "approved same-mesh pose preserved without scene cleanup"
        )
    result_points = dict(preview.points)
    result_anatomical_issues = list(preview.anatomical_issues)
    volume = detail_placement_report.get("studio_volume_fit", {})
    digit_report = volume.get("custom_digits", {})
    unverified_eyes = volume.get("eyelids", {}).get("unverified_pivots", [])
    if unverified_eyes and not volume.get("approved_positions_locked"):
        result_anatomical_issues.append(
            "Check eye pivots without a verified globe and lid match (" + ", ".join(unverified_eyes) + ")."
        )
    for side in digit_report.get("unresolved", []):
        result_anatomical_issues.append(side + " finger branches need manual review")
    result_planar_deviation = preview.planar_deviation
    if preserved_approved_mapped_pose:
        # This was a deliberate no-op on a same-mesh approved pose. Generic
        # solver diagnostics describe hypothetical target points, not the
        # unchanged rig, so report the actual mapped pivots and keep those
        # preview-only warnings from mislabeling the preserved production rig.
        result_outside_joints = []
        result_anatomical_issues = []
        detail_placement_report["hypothetical_preview_diagnostics"] = {
            "outside_joints": list(preview.outside_joints),
            "anatomical_issues": list(preview.anatomical_issues),
            "suppressed_for_preserved_pose": True,
        }
        _set_string_attr(
            root_joint,
            DETAIL_REPORT_ATTR,
            json.dumps(detail_placement_report, sort_keys=True),
        )

    if preview.method == "production_hybrid":
        # Final transforms, not the proposals, describe what a downstream
        # rig will consume. Keep both so an override can be traced per joint.
        actual = {}
        diagnostics = {}
        readback_nodes = mapped_anatomical_joints(body_joint_map)
        if not use_mapped_hierarchy:
            # HIK omits crown and distal helpers. Their final contact points
            # often differ from preview, and the result must describe the rig.
            for role, name in TEMPLATE_CORE_JOINTS.items():
                if role not in readback_nodes:
                    node = _find_template_joint(name, template_namespace)
                    if node:
                        readback_nodes[role] = node
        for role, node in readback_nodes.items():
            matrix = cmds.xform(node, query=True, worldSpace=True, matrix=True)
            if not all(math.isfinite(value) for value in matrix):
                raise RuntimeError(f"Non-finite final matrix on {node}")
            point = tuple(matrix[12:15])
            target = preview.points.get(role)
            actual[role] = point
            trace = detail_placement_report.get("anchor_stages", {}).get(role, {})
            accepted = trace.get("accepted")
            if accepted is None and trace.get("initial_world"):
                accepted = trace["initial_world"][12:15]
            diagnostics[role] = {
                "node": node, "proposal": target, "final": point, "final_world": matrix,
                "confidence": preview.confidence.get(role),
                "delta": math.dist(point, target) if target is not None else None,
                "accepted_delta": math.dist(point, accepted) if accepted is not None else None,
            }
        if actual:
            result_points.update(actual)
            frame = placement_frame_from_mapping(body_joint_map)
            if not use_mapped_hierarchy:
                result_planar_deviation = measure_planar_deviation(result_points, frame=frame)
            final_outside = validate_points_inside_mesh(preview.mesh, actual)
            final_issues = validate_anatomical_layout(actual, get_mesh_bounds(preview.mesh), frame=frame)
            result_outside_joints = list(dict.fromkeys(result_outside_joints + final_outside))
            result_anatomical_issues = list(dict.fromkeys(result_anatomical_issues + final_issues))
            for role, row in diagnostics.items():
                row["outside"] = role in final_outside
            detail_placement_report["final_readback"] = {
                "mapping_source": mapping_source, "joints": diagnostics,
                "max_accepted_delta": max((row["accepted_delta"] for row in diagnostics.values()
                                           if row["accepted_delta"] is not None), default=None),
                "outside": final_outside, "anatomical_issues": final_issues,
            }
            if require_interior and final_outside:
                raise RuntimeError("Final pivots outside mesh: " + ", ".join(final_outside))
            _set_string_attr(root_joint, DETAIL_REPORT_ATTR, json.dumps(detail_placement_report, sort_keys=True))
        _connect_placement_mesh(root_joint, preview.mesh)

    _fit_progress(98, 'Finishing skeleton placement')
    return PlacementResult(
        root_joint=root_joint,
        body_joint_map=body_joint_map,
        face_joint_map=face_joint_map,
        points=result_points,
        confidence=preview.confidence,
        pose_type=preview.pose_type,
        pose_angle_degrees=preview.pose_angle_degrees,
        planar_deviation=result_planar_deviation,
        method=(preview.method + "_mapped") if use_mapped_hierarchy else preview.method,
        template_path=preview.template_path,
        geometry_report=preview.geometry_report,
        outside_joints=result_outside_joints,
        anatomical_issues=result_anatomical_issues,
        clearance=preview.clearance,
        template_joint_count=template_joint_count,
        reverse_foot_joint_count=reverse_foot_joint_count,
        requires_review=(
            (preview.requires_review and not preserved_approved_mapped_pose)
            or bool(result_outside_joints)
            or bool(result_anatomical_issues)
            or bool(detail_placement_report.get("skipped_unverified"))
            or bool(detail_placement_report.get("unclassified_corrective_joints"))
            or bool(detail_placement_report.get("corrective_validation_errors"))
            or bool(detail_placement_report.get("twist_validation_errors"))
        ),
        detail_placement_report=detail_placement_report,
    )


def create_auto_joints_for_mesh(
    mesh: str,
    orient: bool = True,
    replace_existing: bool = True,
    create_guides: bool = False,
    solver: str = "production",
    landmark_points: Optional[Dict[str, Vector3]] = None,
    template_path: str = DEFAULT_PLACEMENT_TEMPLATE,
    template_namespace: str = "",
    require_interior: bool = False,
    joint_map: Optional[dict] = None,
    import_skin_weights: bool = False,
) -> Tuple[dict, dict]:
    result = build_basic_biped_skeleton(
        mesh=mesh,
        orient=orient,
        replace_existing=replace_existing,
        create_guides=create_guides,
        solver=solver,
        landmark_points=landmark_points,
        template_path=template_path,
        template_namespace=template_namespace,
        require_interior=require_interior,
        joint_map=joint_map,
        import_skin_weights=import_skin_weights,
    )
    return result.body_joint_map, result.face_joint_map


def preview_selected_mesh_joint_placement(
    solver: str = "production",
    landmark_points: Optional[Dict[str, Vector3]] = None,
    template_path: str = DEFAULT_PLACEMENT_TEMPLATE,
    create_guides: bool = True,
    joint_map: Optional[dict] = None,
    use_topology_reference: bool = False,
) -> PlacementPreview:
    """Preview the selected mesh without creating or replacing rig joints."""
    selection = cmds.ls(selection=True, long=False) or []
    if not selection:
        cmds.error("Select a mesh transform first.")
    return preview_biped_joint_placement(
        _as_mesh_transform(selection[0]),
        solver=solver,
        landmark_points=landmark_points,
        template_path=template_path,
        create_guides=create_guides,
        joint_map=joint_map,
            use_topology_reference=use_topology_reference,
    )


def create_auto_joints_for_selected_mesh(
    orient: bool = True,
    replace_existing: bool = True,
    create_guides: bool = False,
    solver: str = "production",
    landmark_points: Optional[Dict[str, Vector3]] = None,
    template_path: str = DEFAULT_PLACEMENT_TEMPLATE,
    template_namespace: str = "",
    require_interior: bool = False,
    joint_map: Optional[dict] = None,
) -> Tuple[dict, dict]:
    selection = cmds.ls(selection=True, long=False) or []
    if not selection:
        cmds.error("Select a mesh transform first.")

    mesh = _as_mesh_transform(selection[0])
    return create_auto_joints_for_mesh(
        mesh=mesh,
        orient=orient,
        replace_existing=replace_existing,
        create_guides=create_guides,
        solver=solver,
        landmark_points=landmark_points,
        template_path=template_path,
        template_namespace=template_namespace,
        require_interior=require_interior,
        joint_map=joint_map,
    )
