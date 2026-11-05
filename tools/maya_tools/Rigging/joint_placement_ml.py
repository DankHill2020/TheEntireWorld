"""Approval-gated, region-specific mesh-profile learner for joint placement.

This uses supervised ridge regression over human-authored, approved rig labels.
Predictions are normalized to body height and should remain proposals for the
existing Maya mesh-fit and anatomy validation stages.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1
PROFILE_BINS = 32
FEATURES_PER_BIN = 5
RIDGE_ALPHA = 30.0
# Regional regularization is tuned independently because torso, shoulders,
# upper limbs and hands have different label variance and sample support.
REGION_RIDGE_ALPHA = {
    "spine": 30.0,
    "shoulders": 30.0,
    "upper_arms": 30.0,
    "forearms": 100.0,
    "hands": 300.0,
    "face_core": 10.0,
}
REGION_FEATURE_START_BINS = {"face_core": 26}
MIN_CASES = 10
MIN_FAMILIES = 8
MAX_LOCO_MEAN_ERROR = 0.025
MAX_LOCO_CASE_ERROR = 0.050
MINIMUM_BASELINE_IMPROVEMENT = 0.10
PROFILE_SUPPORT_MARGIN = 1.25
MIN_PROFILE_SUPPORT_COVERAGE = 0.80
LANDMARK_ID_SUBSAMPLE = 3
CORE_JOINTS = (
    "pelvis", "spine1", "spine3", "spine5", "spine5_Tip", "neck1", "head1",
    "l_clavicle", "l_upperarm", "l_lowerarm", "l_hand", "l_handTip",
    "r_clavicle", "r_upperarm", "r_lowerarm", "r_hand", "r_handTip",
    "l_thigh", "l_knee", "l_ankle", "l_toe", "l_toeTip",
    "r_thigh", "r_knee", "r_ankle", "r_toe", "r_toeTip",
)
REGION_JOINTS = {
    "spine": (
        "pelvis", "spine1", "spine3", "spine5", "spine5_Tip", "neck1",
    ),
    "shoulders": ("l_clavicle", "r_clavicle"),
    "upper_arms": ("l_upperarm", "r_upperarm"),
    "forearms": ("l_lowerarm", "r_lowerarm"),
    "hands": ("l_hand", "l_handTip", "r_hand", "r_handTip"),
    # Head-and-face anchors learned from the upper head mesh profile. Dense
    # surface arcs remain on their existing local mesh fitters.
    "face_core": (
        "head1", "head1_Tip", "neck1", "neck2", "jaw", "jaw_Tip",
        "nose_root", "nose_upper", "nose_tip", "nose_base",
        "upper_teeth", "lower_teeth", "tongue1", "tongue2",
        "tongue3", "tongue4", "adams_apple1", "l_eye", "r_eye",
    ),
}


def _quantile(values, q):
    values = sorted(float(value) for value in values)
    if not values:
        return 0.0
    index = (len(values) - 1) * float(q)
    low = int(index)
    high = min(low + 1, len(values) - 1)
    blend = index - low
    return values[low] * (1.0 - blend) + values[high] * blend


def mesh_profile_features(mesh):
    """Return a normalized 32-slice silhouette for one or more mesh shapes."""
    import maya.cmds as cmds
    import maya.api.OpenMaya as om

    shapes = cmds.listRelatives(
        mesh, shapes=True, noIntermediate=True, type="mesh", fullPath=True
    ) or []
    if not shapes:
        raise RuntimeError("No visible mesh shapes found: {}".format(mesh))
    # Profile features use positions only, so combining a body transform's
    # visible shapes is safe even when their topology differs. This also keeps
    # the learned proposal available for segmented meshes and clothing shells.
    points = []
    for shape in shapes:
        selection = om.MSelectionList()
        selection.add(shape)
        points.extend(
            om.MFnMesh(selection.getDagPath(0)).getPoints(om.MSpace.kWorld)
        )
    bounds = cmds.exactWorldBoundingBox(mesh)
    height = max(float(bounds[4] - bounds[1]), 1.0e-8)
    center_x = (float(bounds[0]) + float(bounds[3])) * 0.5
    center_z = (float(bounds[2]) + float(bounds[5])) * 0.5
    sections = [[] for _ in range(PROFILE_BINS)]
    for point in points:
        normalized_y = (float(point.y) - float(bounds[1])) / height
        index = min(PROFILE_BINS - 1, max(0, int(normalized_y * PROFILE_BINS)))
        sections[index].append(
            ((float(point.x) - center_x) / height,
             (float(point.z) - center_z) / height)
        )
    features = []
    for section in sections:
        if not section:
            features.extend([0.0] * FEATURES_PER_BIN)
            continue
        xs = [point[0] for point in section]
        zs = [point[1] for point in section]
        features.extend((
            _quantile(xs, 0.05), _quantile(xs, 0.50), _quantile(xs, 0.95),
            _quantile(zs, 0.05), _quantile(zs, 0.95),
        ))
    return features


def mesh_topology_signature(mesh):
    """Return exact connectivity identity for vertex-index landmark transfer."""
    from maya_tools.Rigging.joint_placement_topology import mesh_topology_fingerprint

    try:
        return mesh_topology_fingerprint(mesh)
    except (RuntimeError, ValueError, TypeError):
        # Vertex-index labels are only meaningful for one proven connectivity
        # graph. A multi-shape or unsupported mesh remains profile-only.
        return None


def mesh_landmark_features(mesh, vertex_ids):
    """Read normalized positions of corresponding mesh vertex landmarks."""
    import maya.cmds as cmds
    import maya.api.OpenMaya as om

    shapes = cmds.listRelatives(
        mesh, shapes=True, noIntermediate=True, type="mesh", fullPath=True
    ) or []
    if len(shapes) != 1:
        raise RuntimeError("Expected exactly one visible mesh shape: {}".format(mesh))
    signature = mesh_topology_signature(mesh)
    if signature is None:
        return None
    if not vertex_ids or max(int(value) for value in vertex_ids) >= signature["vertex_count"]:
        return None
    selection = om.MSelectionList()
    selection.add(shapes[0])
    points = om.MFnMesh(selection.getDagPath(0)).getPoints(om.MSpace.kWorld)
    bounds = cmds.exactWorldBoundingBox(shapes[0])
    height = max(float(bounds[4] - bounds[1]), 1.0e-8)
    origin = ((float(bounds[0]) + float(bounds[3])) * 0.5,
              float(bounds[1]),
              (float(bounds[2]) + float(bounds[5])) * 0.5)
    features = []
    for raw_index in vertex_ids:
        point = points[int(raw_index)]
        features.extend((
            (float(point.x) - origin[0]) / height,
            (float(point.y) - origin[1]) / height,
            (float(point.z) - origin[2]) / height,
        ))
    return features


def _solve_multi_rhs(matrix, values):
    """Solve a small dense system by pivoted Gauss-Jordan elimination."""
    size = len(matrix)
    outputs = len(values[0]) if values else 0
    augmented = [
        [float(value) for value in matrix[row]]
        + [float(value) for value in values[row]]
        for row in range(size)
    ]
    for column in range(size):
        pivot = max(range(column, size), key=lambda row: abs(augmented[row][column]))
        if abs(augmented[pivot][column]) < 1.0e-12:
            raise ValueError("Singular training matrix")
        augmented[column], augmented[pivot] = augmented[pivot], augmented[column]
        scale = augmented[column][column]
        augmented[column] = [value / scale for value in augmented[column]]
        for row in range(size):
            if row == column:
                continue
            factor = augmented[row][column]
            if factor:
                augmented[row] = [
                    augmented[row][index] - factor * augmented[column][index]
                    for index in range(size + outputs)
                ]
    return [row[size:] for row in augmented]


def _fit(rows, alpha=RIDGE_ALPHA, output_names=None, feature_start=0):
    feature_start = max(0, int(feature_start))
    feature_count = len(rows[0]["features"]) - feature_start
    output_names = list(output_names) if output_names is not None else [
        name for name in CORE_JOINTS
        if all(name in row["points"] for row in rows)
    ]
    if not output_names:
        raise ValueError("No shared core joint labels in training examples")
    means = [
        sum(row["features"][feature_start + index] for row in rows) / float(len(rows))
        for index in range(feature_count)
    ]
    scales = []
    for index in range(feature_count):
        variance = sum(
            (row["features"][feature_start + index] - means[index]) ** 2 for row in rows
        ) / float(len(rows))
        scales.append(max(math.sqrt(variance), 1.0e-5))
    x_rows = [
        [(row["features"][feature_start + i] - means[i]) / scales[i] for i in range(feature_count)]
        for row in rows
    ]
    y_rows = [
        [float(value) for name in output_names for value in row["points"][name]]
        for row in rows
    ]
    output_count = len(y_rows[0])
    y_means = [
        sum(row[index] for row in y_rows) / float(len(y_rows))
        for index in range(output_count)
    ]
    centered_y = [
        [row[index] - y_means[index] for index in range(output_count)]
        for row in y_rows
    ]
    gram = [
        [sum(a * b for a, b in zip(x_rows[i], x_rows[j]))
         for j in range(len(rows))]
        for i in range(len(rows))
    ]
    for index in range(len(rows)):
        gram[index][index] += float(alpha)
    coefficients = _solve_multi_rhs(gram, centered_y)
    return {
        "output_names": output_names,
        "feature_means": means,
        "feature_scales": scales,
        "training_features": x_rows,
        "coefficients": coefficients,
        "output_means": y_means,
        "ridge_alpha": float(alpha),
        "feature_start": feature_start,
    }


def _predict(model, features):
    feature_start = max(0, int(model.get("feature_start", 0)))
    features = features[feature_start:]
    normalized = [
        (float(value) - model["feature_means"][index])
        / model["feature_scales"][index]
        for index, value in enumerate(features)
    ]
    kernel = [
        sum(a * b for a, b in zip(normalized, training))
        for training in model["training_features"]
    ]
    flat = [
        model["output_means"][output]
        + sum(kernel[row] * model["coefficients"][row][output]
              for row in range(len(kernel)))
        for output in range(len(model["output_means"]))
    ]
    result = {}
    cursor = 0
    for name in model["output_names"]:
        result[name] = flat[cursor:cursor + 3]
        cursor += 3
    return result


def _profile_support_distance(model, features):
    """Nearest approved profile distance in standardized feature space."""
    features = features[max(0, int(model.get("feature_start", 0))):]
    normalized = [
        (float(value) - model["feature_means"][index])
        / model["feature_scales"][index]
        for index, value in enumerate(features)
    ]
    references = model.get("training_features") or []
    if not references:
        return float("inf")
    return min(
        math.sqrt(sum((a - b) ** 2 for a, b in zip(normalized, reference))
                   / float(max(1, len(normalized))))
        for reference in references
    )


def _point_error(prediction, truth, names):
    errors = []
    for name in names:
        if name not in prediction or name not in truth:
            continue
        errors.append(math.sqrt(sum(
            (float(prediction[name][axis]) - float(truth[name][axis])) ** 2
            for axis in range(3)
        )))
    return sum(errors) / float(len(errors)) if errors else float("inf")


def _region_error(prediction, truth, names):
    """Return the mean normalized point error for one independently gated region."""
    available = [name for name in names if name in prediction and name in truth]
    return _point_error(prediction, truth, available)


def _shape_neighbor_prediction(rows, target, names):
    target_mesh = target["mesh"]
    ranked = sorted(
        (
            abs(float(row["mesh"]["width_over_height"])
                - float(target_mesh["width_over_height"]))
            + 1.5 * abs(float(row["mesh"]["depth_over_height"])
                        - float(target_mesh["depth_over_height"])),
            row,
        )
        for row in rows
    )[:3]
    weights = [1.0 / max(distance, 0.002) ** 2 for distance, _row in ranked]
    total = sum(weights)
    result = {}
    for name in names:
        result[name] = [
            sum(weights[index] * float(row["points"][name][axis])
                for index, (_distance, row) in enumerate(ranked)) / total
            for axis in range(3)
        ]
    return result


def train_model(example_directory, registry_path, output_path):
    """Train and save a model; activate it only when grouped holdout passes."""
    example_directory = Path(example_directory)
    registry = json.loads(Path(registry_path).read_text(encoding="utf-8"))
    rows = []
    for item in registry.get("cases", []):
        if item.get("status") != "approved":
            continue
        source = example_directory / (str(item["case_id"]) + ".json")
        data = json.loads(source.read_text(encoding="utf-8"))
        mesh = data.get("mesh") or {}
        skeleton = data.get("skeleton") or {}
        features = mesh.get("profile_features") or []
        points = skeleton.get("points") or {}
        topology = data.get("topology") or {}
        mesh_landmarks = mesh.get("landmark_vertices") or {}
        if len(features) != PROFILE_BINS * FEATURES_PER_BIN:
            continue
        if not all(name in points for name in ("l_thigh", "r_thigh", "l_upperarm", "r_upperarm")):
            continue
        rows.append({
            "case_id": str(item["case_id"]),
            "family": str(item.get("family") or item["case_id"]),
            "features": [float(value) for value in features],
            "landmarks": {str(key): [float(value) for value in point]
                          for key, point in mesh_landmarks.items()},
            "topology_signature": {
                "vertex_count": int(topology.get("vertex_count") or mesh.get("vertex_count") or 0),
                "face_count": int(topology.get("face_count") or 0),
                "connectivity_sha256": str(topology.get("connectivity_sha256") or ""),
            },
            "mesh": mesh,
            "points": points,
        })
    families = sorted({row["family"] for row in rows})
    if len(rows) < MIN_CASES or len(families) < MIN_FAMILIES:
        raise RuntimeError(
            "Need at least {} approved examples from {} distinct rig families; found {} from {}.".format(
                MIN_CASES, MIN_FAMILIES, len(rows), len(families)
            )
        )
    output_names = [
        name for name in CORE_JOINTS
        if all(name in row["points"] for row in rows)
    ]
    holdout_errors = []
    baseline_errors = []
    region_holdout_errors = {name: [] for name in REGION_JOINTS}
    region_baseline_errors = {name: [] for name in REGION_JOINTS}
    profile_support_errors = []
    region_profile_support_errors = {name: [] for name in REGION_JOINTS}
    for family in families:
        train_rows = [row for row in rows if row["family"] != family]
        fold_models = {
            region: _fit(
                train_rows,
                alpha=REGION_RIDGE_ALPHA[region],
                output_names=names,
                feature_start=(REGION_FEATURE_START_BINS.get(region, 0)
                               * FEATURES_PER_BIN),
            )
            for region, names in REGION_JOINTS.items()
            if all(all(name in row["points"] for name in names) for row in train_rows)
        }
        for row in rows:
            if row["family"] != family:
                continue
            predicted = {}
            for region, fold_model in fold_models.items():
                predicted.update(_predict(fold_model, row["features"]))
            profile_support_errors.append(
                _profile_support_distance(next(iter(fold_models.values())), row["features"])
            )
            for region, fold_model in fold_models.items():
                region_profile_support_errors[region].append(
                    _profile_support_distance(fold_model, row["features"])
                )
            holdout_record = {
                "case_id": row["case_id"],
                "family": family,
                "mean_joint_error_over_height": _point_error(
                    predicted, row["points"], output_names
                ),
            }
            holdout_errors.append(holdout_record)
            baseline = _shape_neighbor_prediction(train_rows, {
                "mesh": row["mesh"],
            }, output_names)
            baseline_record = {
                "case_id": row["case_id"],
                "family": family,
                "mean_joint_error_over_height": _point_error(
                    baseline, row["points"], output_names
                ),
            }
            baseline_errors.append(baseline_record)
            for region, names in REGION_JOINTS.items():
                region_holdout_errors[region].append({
                    "case_id": row["case_id"],
                    "family": family,
                    "mean_joint_error_over_height": _region_error(
                        predicted, row["points"], names
                    ),
                })
                region_baseline_errors[region].append({
                    "case_id": row["case_id"],
                    "family": family,
                    "mean_joint_error_over_height": _region_error(
                        baseline, row["points"], names
                    ),
                })
    mean_error = sum(item["mean_joint_error_over_height"] for item in holdout_errors) / len(holdout_errors)
    max_error = max(item["mean_joint_error_over_height"] for item in holdout_errors)
    baseline_mean_error = sum(
        item["mean_joint_error_over_height"] for item in baseline_errors
    ) / len(baseline_errors)
    region_metrics = {}
    active_regions = {}
    region_support_limits = {}
    for region in REGION_JOINTS:
        predictions = region_holdout_errors[region]
        baselines = region_baseline_errors[region]
        region_mean = sum(item["mean_joint_error_over_height"] for item in predictions) / len(predictions)
        region_max = max(item["mean_joint_error_over_height"] for item in predictions)
        baseline_region_mean = sum(item["mean_joint_error_over_height"] for item in baselines) / len(baselines)
        improved = region_mean <= baseline_region_mean * (1.0 - MINIMUM_BASELINE_IMPROVEMENT)
        region_support = region_profile_support_errors[region]
        region_support_limit = (
            _quantile(region_support, 0.80) * PROFILE_SUPPORT_MARGIN
            if region_support else 0.0
        )
        region_support_coverage = (
            sum(value <= region_support_limit for value in region_support)
            / float(len(region_support)) if region_support else 0.0
        )
        region_support_limits[region] = region_support_limit
        # Keep a good region usable when another region is still learning, but
        # never let an aggregate score mask a regional regression.
        region_active = (
            region_mean <= MAX_LOCO_MEAN_ERROR
            and region_max <= MAX_LOCO_CASE_ERROR
            and improved
            and region_support_coverage >= MIN_PROFILE_SUPPORT_COVERAGE
        )
        active_regions[region] = region_active
        region_metrics[region] = {
            "grouped_holdout_mean_error_over_height": region_mean,
            "grouped_holdout_max_case_error_over_height": region_max,
            "baseline_grouped_holdout_mean_error_over_height": baseline_region_mean,
            "improved_over_baseline": improved,
            "profile_support_limit": region_support_limit,
            "profile_support_coverage": region_support_coverage,
            "active": region_active,
            "holdout_errors": predictions,
            "baseline_holdout_errors": baselines,
        }
    support_limit = (
        _quantile(profile_support_errors, 0.80) * PROFILE_SUPPORT_MARGIN
        if profile_support_errors else 0.0
    )
    support_coverage = (
        sum(value <= support_limit for value in profile_support_errors)
        / float(len(profile_support_errors))
        if profile_support_errors else 0.0
    )
    # Train vertex-index models separately for each exact connectivity group.
    # The profile learner above remains topology-independent.
    topology_groups = {}
    for row in rows:
        key = row["topology_signature"].get("connectivity_sha256") or ""
        if key:
            topology_groups.setdefault(
                key, {"signature": row["topology_signature"], "rows": []}
            )["rows"].append(row)
    topology_group = (
        max(topology_groups.values(), key=lambda group: len(group["rows"]))
        if topology_groups else None
    )
    if topology_group and (
        len(topology_group["rows"]) < MIN_CASES
        or len({row["family"] for row in topology_group["rows"]}) < MIN_FAMILIES
    ):
        topology_group = None
    topology_signature = dict(topology_group["signature"]) if topology_group else {}
    landmark_rows_source = topology_group["rows"] if topology_group else []
    common_landmark_ids = (
        set(landmark_rows_source[0]["landmarks"])
        if landmark_rows_source else set()
    )
    for row in landmark_rows_source[1:]:
        common_landmark_ids.intersection_update(row["landmarks"])
    landmark_ids = sorted(int(value) for value in common_landmark_ids)[::LANDMARK_ID_SUBSAMPLE]
    landmark_region_metrics = {}
    landmark_active_regions = {}
    landmark_region_support_limits = {}
    landmark_support_errors = {name: [] for name in REGION_JOINTS}
    landmark_rows = [dict(row, features=[
        component
        for vertex_id in landmark_ids
        for component in row["landmarks"][str(vertex_id)]
    ]) for row in landmark_rows_source]
    if topology_signature and landmark_ids:
        for region, names in REGION_JOINTS.items():
            predictions = []
            baselines = []
            region_support = []
            for family in families:
                train_rows = [row for row in landmark_rows if row["family"] != family]
                fold_model = _fit(
                    train_rows,
                    alpha=REGION_RIDGE_ALPHA[region],
                    output_names=names,
                )
                for row in landmark_rows:
                    if row["family"] != family:
                        continue
                    predicted = _predict(fold_model, row["features"])
                    predictions.append({
                        "case_id": row["case_id"],
                        "family": family,
                        "mean_joint_error_over_height": _region_error(
                            predicted, row["points"], names
                        ),
                    })
                    baseline = _shape_neighbor_prediction(train_rows, {"mesh": row["mesh"]}, names)
                    baselines.append({
                        "case_id": row["case_id"],
                        "family": family,
                        "mean_joint_error_over_height": _region_error(
                            baseline, row["points"], names
                        ),
                    })
                    region_support.append(
                        _profile_support_distance(fold_model, row["features"])
                    )
            region_mean = sum(item["mean_joint_error_over_height"] for item in predictions) / max(1, len(predictions))
            region_max = max((item["mean_joint_error_over_height"] for item in predictions), default=float("inf"))
            baseline_mean = sum(item["mean_joint_error_over_height"] for item in baselines) / max(1, len(baselines))
            support_limit = _quantile(region_support, 0.80) * PROFILE_SUPPORT_MARGIN if region_support else 0.0
            support_coverage = (
                sum(value <= support_limit for value in region_support) / float(len(region_support))
                if region_support else 0.0
            )
            improved = region_mean <= baseline_mean * (1.0 - MINIMUM_BASELINE_IMPROVEMENT)
            active = (
                region_mean <= MAX_LOCO_MEAN_ERROR
                and region_max <= MAX_LOCO_CASE_ERROR
                and improved
                and support_coverage >= MIN_PROFILE_SUPPORT_COVERAGE
            )
            landmark_active_regions[region] = active
            landmark_region_support_limits[region] = support_limit
            landmark_region_metrics[region] = {
                "grouped_holdout_mean_error_over_height": region_mean,
                "grouped_holdout_max_case_error_over_height": region_max,
                "baseline_grouped_holdout_mean_error_over_height": baseline_mean,
                "improved_over_baseline": improved,
                "profile_support_limit": support_limit,
                "profile_support_coverage": support_coverage,
                "active": active,
                "holdout_errors": predictions,
                "baseline_holdout_errors": baselines,
            }
    landmark_models = {
        region: _fit(
            landmark_rows,
            alpha=REGION_RIDGE_ALPHA[region],
            output_names=names,
        )
        for region, names in REGION_JOINTS.items()
        if landmark_ids
        and all(all(name in row["points"] for name in names) for row in landmark_rows)
    }
    region_models = {
        region: _fit(
            rows,
            alpha=REGION_RIDGE_ALPHA[region],
            output_names=names,
            feature_start=(REGION_FEATURE_START_BINS.get(region, 0)
                           * FEATURES_PER_BIN),
        )
        for region, names in REGION_JOINTS.items()
        if all(all(name in row["points"] for name in names) for row in rows)
    }
    model = _fit(rows)
    model.update({
        "schema_version": SCHEMA_VERSION,
        "profile_bins": PROFILE_BINS,
        "features_per_bin": FEATURES_PER_BIN,
        "approved_examples": [row["case_id"] for row in rows],
        "approved_families": families,
        "grouped_holdout_mean_error_over_height": mean_error,
        "grouped_holdout_max_case_error_over_height": max_error,
        "baseline_grouped_holdout_mean_error_over_height": baseline_mean_error,
        "holdout_errors": holdout_errors,
        "baseline_holdout_errors": baseline_errors,
        "active_regions": active_regions,
        "region_models": region_models,
        "landmark_vertex_ids": landmark_ids,
        "landmark_id_subsample": LANDMARK_ID_SUBSAMPLE,
        "landmark_topology_signature": topology_signature,
        "landmark_region_models": landmark_models,
        "landmark_active_regions": landmark_active_regions,
        "landmark_region_metrics": landmark_region_metrics,
        "landmark_region_support_limits": landmark_region_support_limits,
        "landmark_region_support_validation": landmark_support_errors,
        "region_ridge_alpha": REGION_RIDGE_ALPHA,
        "region_feature_start_bins": REGION_FEATURE_START_BINS,
        "region_profile_support_limits": region_support_limits,
        "region_profile_support_validation": region_profile_support_errors,
        "region_metrics": region_metrics,
        # This is calibrated from leave-one-family-out examples. A profile
        # outside the range of approved rigs falls back to mesh/topology
        # fitting instead of trusting an unsupported ML extrapolation.
        "max_profile_support_distance": (
            support_limit
        ),
        "profile_support_validation": {
            "leave_one_family_out_distances": profile_support_errors,
            "supported_holdout_fraction": support_coverage,
            "minimum_supported_holdout_fraction": MIN_PROFILE_SUPPORT_COVERAGE,
        },
        "active": (
            mean_error <= MAX_LOCO_MEAN_ERROR
            and max_error <= MAX_LOCO_CASE_ERROR
            and mean_error <= baseline_mean_error * (1.0 - MINIMUM_BASELINE_IMPROVEMENT)
            and support_coverage >= MIN_PROFILE_SUPPORT_COVERAGE
            and any(active_regions.values())
        ),
    })
    Path(output_path).write_text(
        json.dumps(model, indent=2, sort_keys=True), encoding="utf-8"
    )
    return model


def predict_mesh(mesh, model_path=""):
    """Return supported normalized landmarks for independently active regions."""
    path = Path(model_path) if model_path else (
        Path(__file__).resolve().parent
        / "joint_placement_reference_atlas"
        / "trained_profile_model.json"
    )
    model = json.loads(path.read_text(encoding="utf-8"))
    if not model.get("active"):
        return {}
    features = mesh_profile_features(mesh)
    active_regions = model.get("active_regions")
    region_models = model.get("region_models") or {}
    region_support_limits = model.get("region_profile_support_limits") or {}
    prediction = {}
    landmark_models = model.get("landmark_region_models") or {}
    landmark_signature = model.get("landmark_topology_signature") or {}
    target_signature = mesh_topology_signature(mesh)
    if landmark_models and target_signature is not None and landmark_signature == target_signature:
        landmark_features = mesh_landmark_features(mesh, model.get("landmark_vertex_ids") or [])
        if landmark_features is not None:
            for region, landmark_model in landmark_models.items():
                if not (model.get("landmark_active_regions") or {}).get(region):
                    continue
                support_limit = float((model.get("landmark_region_support_limits") or {}).get(region) or 0.0)
                if (support_limit > 0.0
                        and _profile_support_distance(landmark_model, landmark_features) > support_limit):
                    continue
                prediction.update(_predict(landmark_model, landmark_features))
    if region_models and active_regions is not None:
        topology_matches = bool(landmark_signature) and target_signature is not None and landmark_signature == target_signature
        for region, region_model in region_models.items():
            if not active_regions.get(region):
                continue
            # Face anchors learned from vertex-corresponding landmarks are only
            # portable across the approved shared topology. Coarse silhouette
            # face guesses are withheld for different topology meshes; their
            # local anatomical mesh fitters remain authoritative.
            if region == "face_core" and landmark_models and not topology_matches:
                continue
            support_limit = float(region_support_limits.get(region) or 0.0)
            if (support_limit > 0.0
                    and _profile_support_distance(region_model, features) > support_limit):
                continue
            profile_prediction = _predict(region_model, features)
            for name, point in profile_prediction.items():
                prediction.setdefault(name, point)
        return prediction
    support_limit = float(model.get("max_profile_support_distance") or 0.0)
    if support_limit > 0.0 and _profile_support_distance(model, features) > support_limit:
        return {}
    prediction = _predict(model, features)
    if active_regions is None:
        # Backward compatibility for already-approved models; the next training
        # run writes per-region holdout evidence and replaces this legacy gate.
        return prediction
    enabled = set()
    for region, names in REGION_JOINTS.items():
        if active_regions.get(region):
            enabled.update(names)
    return {name: point for name, point in prediction.items() if name in enabled}


def record_approved_scene(case_id, family, atlas_directory=""):
    """Add an artist-approved live Maya placement and train with regional gates.

    The active model is replaced only if grouped holdout improves over the
    shape-neighbor baseline and no previously active region regresses. Every
    attempt is recorded in training_history.json so improvement is auditable.
    """
    from maya_tools.Rigging import joint_placement_reference_builder as builder
    import maya.cmds as cmds

    atlas = Path(atlas_directory) if atlas_directory else (
        Path(__file__).resolve().parent / "joint_placement_reference_atlas"
    )
    example_directory = atlas / "training_examples"
    registry_path = atlas / "training_registry.json"
    model_path = atlas / "trained_profile_model.json"
    history_path = atlas / "training_history.json"
    safe_case_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(case_id)).strip("._-")
    safe_family = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(family)).strip("._-")
    if not safe_case_id or not safe_family:
        raise ValueError("An example ID and rig family are required for training.")

    example_directory.mkdir(parents=True, exist_ok=True)
    captured = builder.capture_scene("", safe_case_id, str(example_directory))
    points = (captured.get("skeleton") or {}).get("points") or {}
    required = set().union(*REGION_JOINTS.values())
    missing = sorted(required.difference(points))
    if missing:
        raise RuntimeError("Approved example is missing trained joints: {}".format(", ".join(missing)))

    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    cases = registry.setdefault("cases", [])
    source_scene = str(cmds.file(query=True, sceneName=True) or "<unsaved>").replace("\\", "/")
    source_parts = [part for part in source_scene.split("/") if part]
    source_character = ""
    for index, part in enumerate(source_parts[:-1]):
        if part.casefold() == "chars" and index + 1 < len(source_parts) - 1:
            source_character = re.sub(r"[^a-z0-9]+", "", source_parts[index + 1].casefold())
            break
    if source_character:
        for existing in cases:
            old_parts = [part for part in str(existing.get("source_scene", "")).split("/") if part]
            for index, part in enumerate(old_parts[:-1]):
                if part.casefold() == "chars" and index + 1 < len(old_parts) - 1:
                    old_character = re.sub(r"[^a-z0-9]+", "", old_parts[index + 1].casefold())
                    if old_character == source_character:
                        safe_family = re.sub(
                            r"[^A-Za-z0-9_.-]+", "_", str(existing.get("family") or safe_family)
                        ).strip("._-")
                    break
    record = {
        "case_id": safe_case_id,
        "family": safe_family,
        "status": "approved",
        "source_scene": source_scene,
    }
    cases[:] = [item for item in cases if item.get("case_id") != safe_case_id]
    cases.append(record)
    registry["cases"] = sorted(cases, key=lambda item: item.get("case_id", ""))
    registry_temp = registry_path.with_suffix(".json.tmp")
    registry_temp.write_text(json.dumps(registry, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(str(registry_temp), str(registry_path))

    previous = json.loads(model_path.read_text(encoding="utf-8")) if model_path.exists() else {}
    candidate_path = model_path.with_name("trained_profile_model.candidate.json")
    candidate = train_model(example_directory, registry_path, candidate_path)
    previous_regions = previous.get("region_metrics") or {}
    regressions = {}
    for region, old_metrics in previous_regions.items():
        if not old_metrics.get("active"):
            continue
        new_metrics = candidate.get("region_metrics", {}).get(region, {})
        old_error = float(old_metrics.get("grouped_holdout_mean_error_over_height", float("inf")))
        new_error = float(new_metrics.get("grouped_holdout_mean_error_over_height", float("inf")))
        if not new_metrics.get("active") or new_error > old_error * 1.02:
            regressions[region] = {"previous": old_error, "candidate": new_error}
    accepted = bool(candidate.get("active")) and not regressions
    if accepted:
        model_temp = model_path.with_suffix(".json.tmp")
        shutil.copyfile(str(candidate_path), str(model_temp))
        os.replace(str(model_temp), str(model_path))

    # Approved placements must also feed the exact-topology solver, which is
    # the highest-confidence path for the production rigs and intentionally
    # bypasses profile regression. Keep one new artist-approved capture in the
    # atlas so the next fit can learn from it even if this ML candidate is
    # conservatively held.
    atlas_capture = atlas / (safe_case_id + ".json")
    source_capture = example_directory / (safe_case_id + ".json")
    if source_capture.resolve() != atlas_capture.resolve():
        shutil.copyfile(str(source_capture), str(atlas_capture))
    manifest_path = atlas / "manifest.json"
    manifest = {"schema_version": 1, "captured": [], "failures": []}
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    captured_items = manifest.setdefault("captured", [])
    captured_items[:] = [
        item for item in captured_items if item.get("case_id") != safe_case_id
    ]
    captured_items.append({
        "case_id": safe_case_id,
        "joint_count": int((captured.get("skeleton") or {}).get("joint_count") or 0),
        "source_scene": source_scene,
        "selection_priority": 120,
    })
    manifest_temp = manifest_path.with_suffix(".json.tmp")
    manifest_temp.write_text(
        json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
    )
    os.replace(str(manifest_temp), str(manifest_path))
    try:
        from maya_tools.Rigging import joint_placer

        joint_placer._REFERENCE_CORPUS_CACHE.clear()
    except Exception:
        pass

    history = {"schema_version": 1, "runs": []}
    if history_path.exists():
        try:
            history = json.loads(history_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    history.setdefault("runs", []).append({
        "captured_utc": datetime.now(timezone.utc).isoformat(),
        "case_id": safe_case_id,
        "family": safe_family,
        "source_scene": source_scene,
        "accepted": accepted,
        "active_regions": candidate.get("active_regions", {}),
        "region_metrics": {
            name: {
                key: value.get(key)
                for key in (
                    "grouped_holdout_mean_error_over_height",
                    "grouped_holdout_max_case_error_over_height",
                    "baseline_grouped_holdout_mean_error_over_height",
                    "active",
                )
            }
            for name, value in candidate.get("region_metrics", {}).items()
        },
        "rejected_regressions": regressions,
        "profile_support_limit": candidate.get("max_profile_support_distance"),
    })
    history_temp = history_path.with_suffix(".json.tmp")
    history_temp.write_text(json.dumps(history, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(str(history_temp), str(history_path))
    return {
        "case_id": safe_case_id,
        "accepted": accepted,
        "active_regions": candidate.get("active_regions", {}),
        "region_metrics": candidate.get("region_metrics", {}),
        "rejected_regressions": regressions,
        "history_path": str(history_path),
    }
