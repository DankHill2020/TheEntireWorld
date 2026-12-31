"""Approval-gated, region-specific mesh-profile learner for joint placement.

This uses supervised ridge regression over human-authored, approved rig labels.
Predictions are normalized to body height and should remain proposals for the
existing Maya mesh-fit and anatomy validation stages.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1  # Captured profile layout remains unchanged.
MODEL_SCHEMA_VERSION = 2  # Older predictors must reject residual outputs.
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
    "legs": 30.0,
    "feet": 30.0,
    "digits": 300.0,
    "brows": 10.0,
    "eyelids": 10.0,
}
REGION_FEATURE_START_BINS = {"face_core": 26, "brows": 26, "eyelids": 26}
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
    "legs": ("l_thigh", "r_thigh", "l_knee", "r_knee"),
    "feet": ("l_ankle", "r_ankle", "l_toe", "r_toe", "l_toeTip", "r_toeTip"),
    "digits": tuple(f"{side}_{digit}_{i:02d}" for side in ("l", "r")
                    for digit in ("thumb", "index", "middle", "ring", "pinky")
                    for i in range(1, 5 if digit == "thumb" else 6)),
    "brows": tuple(f"{side}_brow{i}" for side in ("l", "r") for i in range(1, 6)),
    "eyelids": tuple(f"{side}_{arc}_eyelidTip{i}" for side in ("l", "r")
                     for arc, count in (("upper", 11), ("lower", 9)) for i in range(1, count + 1)),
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
    # Maya API 2.0 MPointArray elements borrow their owner's storage. Extending
    # a Python list from a temporary array leaves dangling MPoints as soon as
    # the array is released. Keep every owner alive until the slices are read.
    arrays = []
    for shape in shapes:
        selection = om.MSelectionList()
        selection.add(shape)
        arrays.append(om.MFnMesh(selection.getDagPath(0)).getPoints(om.MSpace.kWorld))
    points = (point for array in arrays for point in array)
    # Match the capture path. A transform can also contain child transforms
    # whose geometry is not included in the evaluated mesh points.
    bounds = cmds.exactWorldBoundingBox(shapes)
    height = max(float(bounds[4] - bounds[1]), 1.0e-8)
    return _mesh_profile_features(points, bounds, height)


def _mesh_profile_features(mesh_points, bounds, height):
    """Use exactly the same normalized slices for capture and inference."""
    center_x = (float(bounds[0]) + float(bounds[3])) * 0.5
    center_z = (float(bounds[2]) + float(bounds[5])) * 0.5
    sections = [[] for _ in range(PROFILE_BINS)]
    for point in mesh_points:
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
    indices = [int(value) if isinstance(value, str) and value.isdecimal() else value
               for value in vertex_ids or []]
    return _mesh_landmark_features(mesh, indices, mesh_topology_signature(mesh))


def _mesh_landmark_features(mesh, vertex_ids, signature):
    if not signature or not vertex_ids or any(
        type(index) is not int or not 0 <= index < signature["vertex_count"]
        for index in vertex_ids
    ) or len(set(vertex_ids)) != len(vertex_ids):
        return None
    import maya.cmds as cmds
    import maya.api.OpenMaya as om

    shapes = cmds.listRelatives(
        mesh, shapes=True, noIntermediate=True, type="mesh", fullPath=True
    ) or []
    if len(shapes) != 1:
        raise RuntimeError("Expected exactly one visible mesh shape: {}".format(mesh))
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


# For extended arms, wrist height is reflected by the broadest slice. A
# lowered arm spreads that signal across many torso slices. Regress offsets
# from the outline so a change of pose moves the prediction with the arm.
# Each pair is a fraction of half-width and a fraction of the rise from
# the widest slice toward the upper arm. No labels or vertex IDs at runtime.
_ARM_OUTLINE = {"forearms": (.5, .60), "hands": (.8, .25), "digits": (.9, .10)}


def _arm_outline_offset(features, region):
    if region not in _ARM_OUTLINE or len(features) != PROFILE_BINS * FEATURES_PER_BIN:
        raise ValueError("Invalid arm profile layout.")
    widths = [(features[i + 2] - features[i]) * .5
              for i in range(0, len(features), FEATURES_PER_BIN)]
    reach = max(widths)
    if reach <= 1.0e-8:
        return 0.0, 0.0
    tip = (widths.index(reach) + .5) / PROFILE_BINS
    top = max(i for i, width in enumerate(widths) if width >= .4 * reach) / PROFILE_BINS
    lateral, rise = _ARM_OUTLINE[region]
    return reach * lateral, tip + rise * max(0.0, top - tip)


def _shift_arm_points(points, features, region, direction):
    x, y = _arm_outline_offset(features, region)
    return {name: [p[0] + direction * (x if name.startswith("l_") else -x),
                   p[1] + direction * y, p[2]] for name, p in points.items()}


def _fit_profile_region(rows, region, names):
    """Fit a silhouette region. Indexed landmark inputs always use _fit directly."""
    if region in _ARM_OUTLINE:
        rows = [dict(row, points=_shift_arm_points(
            {key: row["points"][key] for key in names}, row["features"], region, -1
        )) for row in rows]
    model = _fit(rows, alpha=REGION_RIDGE_ALPHA[region], output_names=names,
                 feature_start=REGION_FEATURE_START_BINS.get(region, 0) * FEATURES_PER_BIN)
    if region in _ARM_OUTLINE:
        model["outline_residual"] = region
    return model


def _normalized_features(model, features):
    feature_start = max(0, int(model.get("feature_start", 0)))
    features = features[feature_start:]
    size = len(features)
    if (not size or len(model["feature_means"]) != size
            or len(model["feature_scales"]) != size
            or any(len(row) != size for row in model["training_features"])):
        raise ValueError("Incompatible joint placement feature dimensions.")
    return [
        (float(value) - model["feature_means"][index])
        / model["feature_scales"][index]
        for index, value in enumerate(features)
    ]


def _predict(model, features):
    normalized = _normalized_features(model, features)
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
    if cursor != len(flat) or not all(finite_point(point) for point in result.values()):
        raise ValueError("Invalid joint placement prediction.")
    if "outline_residual" in model:
        return _shift_arm_points(result, features, model["outline_residual"], 1)
    return result


def _profile_support_distance(model, features):
    """Nearest approved profile distance in standardized feature space."""
    normalized = _normalized_features(model, features)
    references = model.get("training_features") or []
    if not references:
        return float("inf")
    return min(
        math.sqrt(sum((a - b) ** 2 for a, b in zip(normalized, reference))
                   / float(max(1, len(normalized))))
        for reference in references
    )


def _profile_depth_frame(model, features):
    """Align a reversed silhouette to the trained depth direction, if proven.

    Compare the distal foot slice to the lower shin, not the asymmetric
    whole-body bounding box. A rotated boot, sparse scan or ambiguous result
    stays in the input frame. No vertex correspondence or labels are used.
    """
    if (model.get("feature_start", 0) or len(features) != PROFILE_BINS * FEATURES_PER_BIN
            or len(model.get("feature_means", ())) != len(features)):
        return features, 1

    def facing(values):
        foot, shin = values[3:5], values[13:15]
        if foot[1] - foot[0] <= shin[1] - shin[0] or shin[1] <= shin[0]:
            return 0
        delta = (sum(foot) - sum(shin)) * 0.5
        return (1 if delta > 0 else -1) if abs(delta) >= 0.01 else 0

    if facing(features) * facing(model["feature_means"]) != -1:
        return features, 1
    reflected = list(features)
    for start in range(3, len(features), FEATURES_PER_BIN):
        reflected[start:start + 2] = [-features[start + 1], -features[start]]
    # Require an unambiguous improvement and still enforce normal region gates.
    if _profile_support_distance(model, reflected) < 0.8 * _profile_support_distance(model, features):
        return reflected, -1
    return features, 1


def _predict_in_input_frame(model, aligned_features, depth_sign):
    return _in_input_frame(_predict(model, aligned_features), depth_sign)


def _in_input_frame(prediction, depth_sign):
    """Convert a fresh normalized prediction or comparison into input coordinates."""
    if depth_sign < 0:
        for point in prediction.values():
            point[2] *= -1
    return prediction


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
        ((
            abs(float(row["mesh"]["width_over_height"])
                - float(target_mesh["width_over_height"]))
            + 1.5 * abs(float(row["mesh"]["depth_over_height"])
                        - float(target_mesh["depth_over_height"])),
            row,
        )
        for row in rows), key=lambda pair: (pair[0], pair[1]["case_id"])
    )[:3]
    weights = [1.0 / max(distance, 0.002) ** 2 for distance, _row in ranked]
    total = sum(weights)
    result = {}
    for name in names:
        if not all(name in row["points"] for _, row in ranked):
            continue
        result[name] = [
            sum(weights[index] * float(row["points"][name][axis])
                for index, (_distance, row) in enumerate(ranked)) / total
            for axis in range(3)
        ]
    return result


def approved_reference(data, record=None, *, legacy_capture=False):
    """Require independent approval evidence. Negative provenance always wins."""
    if not isinstance(data, dict) or (record is not None and not isinstance(record, dict)):
        return False
    record = record or {}
    case_id = data.get("case_id")
    if not isinstance(case_id, str) or record.get("case_id", case_id) != case_id:
        return False
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", str(case_id)):
        return False
    excluded = {"preplacer", "experimental", "generated", "rejected", "unapproved",
                "draft", "pending", "unreviewed", "preliminary", "raw"}
    provenance = data.get("capture_provenance", {})
    if not isinstance(provenance, dict):
        return False
    if provenance.get("autoJointPlacerGenerated"):
        # Review of a generated rig covers only the saved pivots. A later
        # export must not inherit approval from a matching case name.
        review = provenance.get("review")
        skeleton = data.get("skeleton")
        source = data.get("source_sha256")
        if (data.get("status") != "approved" or data.get("source_type") != "artist_review"
                or not isinstance(review, dict) or not isinstance(skeleton, dict)
                or not isinstance(source, str) or not re.fullmatch(r"[0-9a-f]{64}", source)
                or review.get("source_sha256") != source
                or record.get("source_sha256", source) != source):
            return False
        points = skeleton.get("points")
        if not isinstance(points, dict) or not points or not all(finite_point(p) for p in points.values()):
            return False
        digest = hashlib.sha256(json.dumps(points, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if digest != review.get("snapshot_joint_digest") or digest != provenance.get("snapshot_joint_digest"):
            return False
    sources = [case_id]
    for item in (data, record):
        if "status" in item and item["status"] != "approved":
            return False
        if ("approved" in item and item["approved"] is not True) or any(item.get(flag) for flag in excluded):
            return False
        sources.extend(item.get(key, "") for key in ("source_type", "kind", "approved_target_id"))
    for source in sources:
        if not isinstance(source, str):
            return False
        normalized = re.sub(r"(?<![a-z0-9])pre[\W_]+placer(?![a-z0-9])", "preplacer", source.casefold())
        if excluded.intersection(re.split(r"[^a-z0-9]+", normalized)):
            return False
    return (data.get("status") == "approved" or record.get("status") == "approved"
            or data.get("approved") is True or legacy_capture)


def finite_point(value):
    return (isinstance(value, (tuple, list)) and len(value) == 3
            and all(type(v) in (int, float) and math.isfinite(v) for v in value))


def adjustment_summary(adjustment: dict) -> dict:
    """Validate one reviewed pose and retain distinct sources across gestures."""
    if not isinstance(adjustment, dict) or not all(
        isinstance(adjustment.get(key), str) and adjustment[key].strip()
        for key in ("root", "mesh")
    ):
        raise ValueError("Manual adjustment requires an explicit skeleton root and body mesh.")
    nodes = adjustment.get("nodes")
    if not isinstance(nodes, dict) or not nodes or not all(
        isinstance(role, str) and role and isinstance(node, str) and node.startswith("|")
        for role, node in nodes.items()
    ) or len(set(nodes.values())) != len(nodes):
        raise ValueError("Adjustment roles must resolve to unique full DAG paths.")
    for stage in ("before", "after"):
        matrices = adjustment.get(stage)
        if not isinstance(matrices, dict) or matrices.keys() != nodes.keys():
            raise ValueError(f"Missing or unexpected {stage} adjustment matrices.")
        for role, matrix in matrices.items():
            if (not isinstance(matrix, (list, tuple)) or len(matrix) != 16
                    or not all(type(v) in (int, float) and math.isfinite(v) for v in matrix)):
                raise ValueError(f"Invalid {stage} world matrix for {role}.")
    references = adjustment.get("reference_cases")
    if not isinstance(references, list) or not all(isinstance(case, str) for case in references):
        raise ValueError("Expected a list of adjustment reference cases.")
    events = adjustment.get("events")
    if not isinstance(events, list) or not events:
        raise ValueError("Missing adjustment events.")

    roles = {kind: set() for kind in ("direct", "mirrored", "frames", "dependent")}
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            raise ValueError(f"Invalid adjustment event {index}.")
        for kind, seen in roles.items():
            values = event.get(kind)
            if not isinstance(values, list) or not all(
                isinstance(role, str) and role in nodes for role in values
            ):
                raise ValueError(f"Invalid {kind} roles in adjustment event {index}.")
            seen.update(values)
        # A later gesture can legitimately edit a previously mirrored role.
        if set(event["direct"]).intersection(event["mirrored"]):
            raise ValueError(f"Ambiguous direct and mirrored roles in adjustment event {index}.")
    if not any(roles.values()):
        raise ValueError("No changed roles in adjustment events.")
    return {"event_count": len(events), **{kind: sorted(values) for kind, values in roles.items()}}


def _read_training_rows(example_directory, registry_path):
    """Read approved, validated examples with duplicate families grouped."""
    example_directory = Path(example_directory)
    registry = json.loads(Path(registry_path).read_text(encoding="utf-8"))
    rows = []
    skipped = {}
    adjustment_sources = {}
    seen = set()
    for item in registry.get("cases", []):
        case_id = item.get("case_id")
        if item.get("status") != "approved" or not approved_reference(item):
            skipped[str(case_id)] = "not approved"
            continue
        if (case_id.casefold() in seen or not isinstance(item.get("family"), str)
                or not item["family"].strip()):
            raise ValueError(f"Duplicate case or missing holdout family: {case_id}")
        seen.add(case_id.casefold())
        source = example_directory / (str(item["case_id"]) + ".json")
        try:
            data = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"Cannot load approved training case {case_id}: {exc}") from exc
        if not approved_reference(data, item):
            raise ValueError(f"Unapproved or mismatched training target: {case_id}")
        # Fit one approved pose per case. Gestures and their derived changes are
        # provenance, never additional observations or separate holdout families.
        if "adjustment" in data or "adjustment_summary" in item:
            summary = adjustment_summary(data.get("adjustment"))
            if item.get("adjustment_summary", summary) != summary:
                raise ValueError(f"Inconsistent adjustment provenance for {case_id}.")
            adjustment_sources[case_id] = summary
        mesh = data.get("mesh") or {}
        skeleton = data.get("skeleton") or {}
        features = mesh.get("profile_features") or []
        points = skeleton.get("points") or {}
        topology = data.get("topology") or {}
        mesh_landmarks = mesh.get("landmark_vertices") or {}
        if (not isinstance(features, list) or not isinstance(mesh_landmarks, dict)
                or mesh.get("profile_schema", SCHEMA_VERSION) != SCHEMA_VERSION
                or mesh.get("profile_bins", PROFILE_BINS) != PROFILE_BINS
                or len(features) != PROFILE_BINS * FEATURES_PER_BIN
                or not all(type(v) in (float, int) and math.isfinite(v) for v in features)
                or not all(finite_point(v) for v in mesh_landmarks.values())):
            raise ValueError(f"Invalid mesh features for {case_id}")
        vertex_count = int(topology.get("vertex_count") or mesh.get("vertex_count") or 0)
        face_count = int(topology.get("face_count") or 0)
        fingerprint = topology.get("connectivity_sha256") or ""
        if fingerprint and (not isinstance(fingerprint, str)
                            or not re.fullmatch(r"[0-9a-f]{64}", fingerprint)
                            or vertex_count <= 0 or face_count <= 0):
            raise ValueError(f"Invalid topology signature for {case_id}")
        if (mesh.get("vertex_count", vertex_count) != vertex_count or any(
            not key.isdecimal() or str(int(key)) != key or int(key) >= vertex_count
            for key in mesh_landmarks
        )):
            raise ValueError(f"Invalid landmark indices or conflicting mesh counts for {case_id}")
        family = item["family"].strip().casefold()
        required = {"l_thigh", "r_thigh", "l_upperarm", "r_upperarm"}
        if not required.issubset(points) or not all(finite_point(v) for v in points.values()):
            raise ValueError(f"Incomplete or non-finite joint labels for {case_id}")
        rows.append({
            "case_id": str(item["case_id"]),
            "family": family,
            "features": [float(value) for value in features],
            "landmarks": {str(key): [float(value) for value in point]
                          for key, point in mesh_landmarks.items()},
            "topology_signature": {
                "vertex_count": vertex_count,
                "face_count": face_count,
                "connectivity_sha256": fingerprint,
            },
            "mesh": mesh,
            "points": points,
        })
    # A profile may have several approved revisions. Hold out both families
    # together, including any related variants that have different features.
    family_aliases = {row["family"]: row["family"] for row in rows}
    feature_families = {}
    for row in rows:
        family = row["family"]
        previous = feature_families.setdefault(tuple(row["features"]), family)
        if family_aliases[previous] != family_aliases[family]:
            first, second = sorted((family_aliases[previous], family_aliases[family]))
            for name, group in family_aliases.items():
                if group == second:
                    family_aliases[name] = first
    for row in rows:
        row["family"] = family_aliases[row["family"]]
    return rows, family_aliases, skipped, adjustment_sources


def train_model(example_directory, registry_path, output_path):
    """Train and save a model; activate it only when grouped holdout passes."""
    rows, family_aliases, skipped, adjustment_sources = _read_training_rows(
        example_directory, registry_path
    )
    families = sorted(set(family_aliases.values()))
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
    coverage = {region: sum(all(name in row["points"] for name in names) for row in rows)
                for region, names in REGION_JOINTS.items()}
    regions = {region: names for region, names in REGION_JOINTS.items()
               if coverage[region] == len(rows)}
    if not regions:
        raise ValueError("No anatomical region has complete labels across approved families.")
    baseline_names = sorted(set(output_names).union(*regions.values()))
    holdout_errors = []
    baseline_errors = []
    region_holdout_errors = {name: [] for name in regions}
    region_baseline_errors = {name: [] for name in regions}
    profile_support_errors = []
    region_profile_support_errors = {name: [] for name in regions}
    for family in families:
        train_rows = [row for row in rows if row["family"] != family]
        fold_models = {
            region: _fit_profile_region(train_rows, region, names)
            for region, names in regions.items()
            if all(all(name in row["points"] for name in names) for row in train_rows)
        }
        # Use one training-only full silhouette for every region, just as
        # predict_mesh does. A cropped brow model cannot infer foot direction.
        frame_model = next((m for m in fold_models.values() if not m["feature_start"]), None)
        if frame_model is None:
            frame_model = _fit(train_rows, output_names=output_names)
        for row in rows:
            if row["family"] != family:
                continue
            features, sign = _profile_depth_frame(frame_model, row["features"])
            predicted = {}
            for region, fold_model in fold_models.items():
                predicted.update(_predict_in_input_frame(fold_model, features, sign))
                distance = _profile_support_distance(fold_model, features)
                region_profile_support_errors[region].append(distance)
            profile_support_errors.append(_profile_support_distance(frame_model, features))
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
            }, baseline_names)
            baseline = _in_input_frame(baseline, sign)
            baseline_record = {
                "case_id": row["case_id"],
                "family": family,
                "mean_joint_error_over_height": _point_error(
                    baseline, row["points"], output_names
                ),
            }
            baseline_errors.append(baseline_record)
            for region, names in regions.items():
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
    for region in regions:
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
    profile_limit = (
        _quantile(profile_support_errors, 0.80) * PROFILE_SUPPORT_MARGIN
        if profile_support_errors else 0.0
    )
    profile_coverage = (
        sum(value <= profile_limit for value in profile_support_errors)
        / float(len(profile_support_errors))
        if profile_support_errors else 0.0
    )
    # The stored model supports one landmark topology. Choose the largest
    # eligible group with proven connectivity and indexed features.
    topology_groups = {}
    for row in rows:
        key = row["topology_signature"].get("connectivity_sha256") or ""
        if key and row["landmarks"]:
            group = topology_groups.setdefault(
                key, {"signature": row["topology_signature"], "rows": []}
            )
            if group["signature"] != row["topology_signature"]:
                raise ValueError(f"Conflicting counts for the same connectivity in {row['case_id']}")
            group["rows"].append(row)
    eligible_groups = (
        group for group in topology_groups.values()
        if len(group["rows"]) >= MIN_CASES
        and len({row["family"] for row in group["rows"]}) >= MIN_FAMILIES
    )
    topology_group = max(eligible_groups, key=lambda group: len(group["rows"]), default=None)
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
    landmark_support_errors = {name: [] for name in regions}
    landmark_rows = [dict(row, features=[
        component
        for vertex_id in landmark_ids
        for component in row["landmarks"][str(vertex_id)]
    ]) for row in landmark_rows_source]
    if topology_signature and landmark_ids:
        landmark_families = {}
        for row in landmark_rows:
            family, case = landmark_families.setdefault(
                tuple(row["features"]), (row["family"], row["case_id"])
            )
            if family != row["family"]:
                raise ValueError(f"Identical landmarks cross holdout families: {case} and {row['case_id']}")
        for region, names in regions.items():
            predictions = []
            baselines = []
            region_support = landmark_support_errors[region]
            for family in sorted({row["family"] for row in landmark_rows}):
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
        for region, names in regions.items()
        if landmark_ids
        and all(all(name in row["points"] for name in names) for row in landmark_rows)
    }
    region_models = {
        region: _fit_profile_region(rows, region, names)
        for region, names in regions.items()
        if all(all(name in row["points"] for name in names) for row in rows)
    }
    if __package__:
        from .placement_profile_validation import evaluate_profile_transfer
    else:
        from placement_profile_validation import evaluate_profile_transfer

    model = _fit(rows)
    model.update({
        "profile_transfer_validation": evaluate_profile_transfer(rows, regions),
        "schema_version": MODEL_SCHEMA_VERSION,
        "profile_bins": PROFILE_BINS,
        "features_per_bin": FEATURES_PER_BIN,
        "region_example_counts": coverage,
        "skipped_examples": skipped,
        "approved_examples": [row["case_id"] for row in rows],
        "adjustment_sources": adjustment_sources,
        "approved_families": families,
        "merged_holdout_families": {name: group for name, group in family_aliases.items() if name != group},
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
        "max_profile_support_distance": profile_limit,
        "profile_support_validation": {
            "leave_one_family_out_distances": profile_support_errors,
            "supported_holdout_fraction": profile_coverage,
            "minimum_supported_holdout_fraction": MIN_PROFILE_SUPPORT_COVERAGE,
        },
        "active": (
            mean_error <= MAX_LOCO_MEAN_ERROR
            and max_error <= MAX_LOCO_CASE_ERROR
            and mean_error <= baseline_mean_error * (1.0 - MINIMUM_BASELINE_IMPROVEMENT)
            and profile_coverage >= MIN_PROFILE_SUPPORT_COVERAGE
            and any(active_regions.values())
        ),
    })
    Path(output_path).write_text(
        json.dumps(model, indent=2, sort_keys=True, allow_nan=False), encoding="utf-8"
    )
    return model


def predict_mesh(mesh, model_path="", *, allow_indexed=True, diagnostics=None):
    """Return supported normalized landmarks and optionally audit proposal sources."""
    if diagnostics is not None:
        diagnostics.update(indexed=[], profile=[], abstained={}, active=False, reindexed=False)
    path = Path(model_path) if model_path else (
        Path(__file__).resolve().parent
        / "joint_placement_reference_atlas"
        / "trained_profile_model.json"
    )
    model = json.loads(path.read_text(encoding="utf-8"))
    if not model.get("active"):
        return {}
    version = model.get("schema_version", SCHEMA_VERSION)
    if (version not in (SCHEMA_VERSION, MODEL_SCHEMA_VERSION)
            or model.get("profile_bins", PROFILE_BINS) != PROFILE_BINS
            or model.get("features_per_bin", FEATURES_PER_BIN) != FEATURES_PER_BIN):
        raise ValueError("Incompatible joint placement model schema or profile layout.")
    for region, fitted in (model.get("region_models") or {}).items():
        expected = region if version == MODEL_SCHEMA_VERSION and region in _ARM_OUTLINE else None
        if fitted.get("outline_residual") != expected:
            raise ValueError("Incompatible arm profile model encoding.")
    features = mesh_profile_features(mesh)
    if diagnostics is not None:
        diagnostics["active"] = True
    active_regions = model.get("active_regions")
    region_models = model.get("region_models") or {}
    region_support_limits = model.get("region_profile_support_limits") or {}
    prediction = {}
    landmark_models = model.get("landmark_region_models") or {}
    landmark_signature = model.get("landmark_topology_signature") or {}
    target_signature = mesh_topology_signature(mesh) if allow_indexed and landmark_models else None
    digest = landmark_signature.get("connectivity_sha256")
    order = None
    if (target_signature and isinstance(digest, str) and digest
            and all(landmark_signature.get(key) == target_signature.get(key)
                    for key in ("vertex_count", "face_count"))):
        from maya_tools.Rigging.vertex_correspondence import mesh_vertex_order
        target_signature, order = mesh_vertex_order(mesh, target_signature, [digest])
    topology_matches = bool(digest and landmark_signature == target_signature)
    if landmark_models and topology_matches:
        ids = model.get("landmark_vertex_ids") or []
        if order is not None:
            ids = ([order[i] for i in ids] if all(type(i) is int and 0 <= i < len(order)
                                                  for i in ids) else [])
            if diagnostics is not None:
                diagnostics["reindexed"] = True
        landmark_features = _mesh_landmark_features(mesh, ids, target_signature)
        if landmark_features is not None:
            for region, landmark_model in landmark_models.items():
                if not (model.get("landmark_active_regions") or {}).get(region):
                    continue
                support_limit = float((model.get("landmark_region_support_limits") or {}).get(region) or 0.0)
                if (not math.isfinite(support_limit)
                        or not _profile_support_distance(landmark_model, landmark_features) <= support_limit):
                    continue
                prediction.update(_predict(landmark_model, landmark_features))
                if diagnostics is not None:
                    diagnostics["indexed"].append(region)
    features, depth_sign = _profile_depth_frame(model, features)
    if diagnostics is not None:
        diagnostics["depth_sign"] = depth_sign
    if region_models and active_regions is not None:
        for region, region_model in region_models.items():
            if not active_regions.get(region):
                if diagnostics is not None and region not in diagnostics["indexed"]:
                    diagnostics["abstained"][region] = "inactive"
                continue
            # Fine facial structure cannot be recovered from a coarse outline.
            if region in {"face_core", "brows", "eyelids"} and not topology_matches:
                if diagnostics is not None:
                    diagnostics["abstained"][region] = "needs_correspondence"
                continue
            support_limit = float(region_support_limits.get(region) or 0.0)
            distance = _profile_support_distance(region_model, features)
            if not math.isfinite(support_limit) or not distance <= support_limit:
                if diagnostics is not None and region not in diagnostics["indexed"]:
                    diagnostics["abstained"][region] = "unsupported_profile"
                continue
            profile_prediction = _predict_in_input_frame(region_model, features, depth_sign)
            if diagnostics is not None and profile_prediction.keys() - prediction.keys():
                diagnostics["profile"].append(region)
            for name, point in profile_prediction.items():
                prediction.setdefault(name, point)
        return prediction
    support_limit = float(model.get("max_profile_support_distance") or 0.0)
    if not math.isfinite(support_limit) or ("max_profile_support_distance" in model
            and not _profile_support_distance(model, features) <= support_limit):
        return {}
    prediction = _predict_in_input_frame(model, features, depth_sign)
    if active_regions is None:
        # Backward compatibility for already-approved models; the next training
        # run writes per-region holdout evidence and replaces this legacy gate.
        return prediction
    enabled = set()
    for region, names in REGION_JOINTS.items():
        if active_regions.get(region):
            enabled.update(names)
    return {name: point for name, point in prediction.items() if name in enabled}


def model_regressions(previous, candidate):
    """Conservative metric gate; not a substitute for Maya regression tests."""
    regressions = {}
    metric = "grouped_holdout_mean_error_over_height"
    def valid_error(row):
        value = row.get(metric)
        return type(value) in (int, float) and math.isfinite(value) and value >= 0

    if not candidate.get("active"):
        regressions["active"] = "Candidate inactive"
    if not valid_error(candidate):
        regressions["overall"] = "Missing or invalid candidate holdout error"
    for group in ("region_metrics", "landmark_region_metrics"):
        for region, row in candidate.get(group, {}).items():
            if row.get("active") and not valid_error(row):
                regressions[group + ":" + region] = "Missing or invalid regional holdout error"
    if previous.get("active"):
        for group in ("region_metrics", "landmark_region_metrics"):
            for region, old in previous.get(group, {}).items():
                if not old.get("active"):
                    continue
                new = candidate.get(group, {}).get(region, {})
                if (not new.get("active") or not valid_error(new) or not valid_error(old)
                        or new[metric] > old[metric] * 1.02):
                    regressions[group + ":" + region] = "Previously active region regressed"
        if not valid_error(previous) or not valid_error(candidate) or candidate[metric] > previous[metric] * 1.02:
            regressions["overall"] = "Overall holdout error increased"
        if any(previous.get("landmark_active_regions", {}).values()) and previous.get("landmark_topology_signature") != candidate.get("landmark_topology_signature"):
            regressions["topology"] = "Previously active landmark topology changed"
    return regressions


def _publish_atlas_files(atlas, stage, destinations):
    """Roll back previously replaced files if a later atlas write fails."""
    recovery = Path(tempfile.mkdtemp(dir=str(atlas), prefix="atlas_recovery_"))
    installed = []
    keep_recovery = False
    try:
        for path in destinations:
            relative = path.relative_to(atlas)
            if not (stage / relative).is_file():
                raise FileNotFoundError(f"Missing staged atlas file: {relative}")
            if path.exists():
                if not os.access(path, os.W_OK):
                    raise PermissionError(f"Atlas file is read-only: {path}")
                backup = recovery / relative
                backup.parent.mkdir(exist_ok=True, parents=True)
                shutil.copy2(path, backup)
        try:
            for path in destinations:
                os.replace(stage / path.relative_to(atlas), path)
                installed.append(path)
        except BaseException as exc:
            failed = []
            for path in reversed(installed):
                backup = recovery / path.relative_to(atlas)
                try:
                    if backup.exists():
                        os.replace(backup, path)
                    else:
                        path.unlink(missing_ok=True)
                except OSError as error:
                    failed.append(f"{path}: {error}")
            if failed:
                keep_recovery = True
                raise RuntimeError(
                    f"Atlas rollback incomplete. Recovery files in {recovery}. " + "; ".join(failed)
                ) from exc
            raise
    finally:
        if not keep_recovery:
            shutil.rmtree(recovery)


def record_approved_scene(case_id, family, atlas_directory="", *, adjustment=None):
    """Add an artist-approved live Maya placement and train with regional gates.

    The active model is replaced only if grouped holdout improves over the
    shape-neighbor baseline and no previously active region regresses. Every
    completed evaluation is recorded in training_history.json. Call only after
    explicit artist approval. Normal Apply and live drags never imply approval.
    """
    provenance = {}
    capture_options = {}
    if adjustment is not None:
        provenance["adjustment_summary"] = adjustment_summary(adjustment)
        capture_options = {
            "mesh": adjustment["mesh"], "root": adjustment["root"], "adjustment": adjustment,
        }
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

    if safe_case_id.casefold() in {"manifest", "training_registry", "training_history"} or safe_case_id.casefold().startswith("trained_profile_model"):
        raise ValueError("The example ID conflicts with atlas metadata.")
    if not approved_reference({"case_id": safe_case_id, "status": "approved"}):
        raise ValueError("Non-production captures cannot be approved training labels.")
    manifest_path = atlas / "manifest.json"
    manifest = (json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists()
                else {"schema_version": 1, "captured": [], "failures": []})
    history = (json.loads(history_path.read_text(encoding="utf-8")) if history_path.exists()
               else {"schema_version": 1, "runs": []})
    example_directory.mkdir(parents=True, exist_ok=True)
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
        **provenance,
    }
    cases[:] = [item for item in cases if item.get("case_id") != safe_case_id]
    cases.append(record)
    registry["cases"] = sorted(cases, key=lambda item: item.get("case_id", ""))
    previous = json.loads(model_path.read_text(encoding="utf-8")) if model_path.exists() else {}
    candidate_path = model_path.with_name("trained_profile_model.candidate.json")
    # Keep the old labels and registry intact if capture or training fails.
    with tempfile.TemporaryDirectory(dir=str(atlas), prefix="capture_") as staging:
        stage = Path(staging)
        staged_examples = stage / "training_examples"
        staged_examples.mkdir()
        for row in cases:
            if row["case_id"] != safe_case_id and approved_reference(row):
                source = example_directory / (row["case_id"] + ".json")
                shutil.copyfile(source, staged_examples / source.name)
        captured = builder.capture_scene("", safe_case_id, str(staged_examples), **capture_options)
        points = (captured.get("skeleton") or {}).get("points") or {}
        missing = sorted(set().union(*REGION_JOINTS.values()).difference(points))
        if missing:
            raise RuntimeError("Approved example is missing trained joints: {}".format(", ".join(missing)))
        staged_registry = stage / "training_registry.json"
        staged_registry.write_text(json.dumps(registry, indent=2, sort_keys=True), encoding="utf-8")
        staged_candidate = stage / candidate_path.name
        candidate = train_model(staged_examples, staged_registry, staged_candidate)
        filename = safe_case_id + ".json"
        regressions = model_regressions(previous, candidate)
        accepted = bool(candidate.get("active")) and not regressions
        # An approved placement also feeds topology transfer if the learned
        # candidate is held. Publish the full set only after every file is ready.
        shutil.copyfile(staged_examples / filename, stage / filename)
        destinations = [example_directory / filename, registry_path, candidate_path,
                        atlas / filename, manifest_path, history_path]
        if accepted:
            if model_path.exists():
                backup = model_path.with_name("trained_profile_model.previous.json")
                shutil.copyfile(model_path, stage / backup.name)
                destinations.append(backup)
            shutil.copyfile(staged_candidate, stage / model_path.name)
            destinations.append(model_path)
        captured_items = manifest.setdefault("captured", [])
        captured_items[:] = [
            item for item in captured_items if item.get("case_id") != safe_case_id
        ]
        captured_items.append({
            "case_id": safe_case_id,
            "status": "approved",
            **provenance,
            "joint_count": int((captured.get("skeleton") or {}).get("joint_count") or 0),
            "source_scene": source_scene,
            "selection_priority": 120,
        })
        history.setdefault("runs", []).append({
            "captured_utc": datetime.now(timezone.utc).isoformat(),
            "case_id": safe_case_id,
            **provenance,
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
        for path, data in ((manifest_path, manifest), (history_path, history)):
            (stage / path.name).write_text(
                json.dumps(data, indent=2, sort_keys=True, allow_nan=False), encoding="utf-8"
            )
        _publish_atlas_files(atlas, stage, destinations)
    return {
        "case_id": safe_case_id,
        **provenance,
        "accepted": accepted,
        "active_regions": candidate.get("active_regions", {}),
        "region_metrics": candidate.get("region_metrics", {}),
        "rejected_regressions": regressions,
        "history_path": str(history_path),
    }
