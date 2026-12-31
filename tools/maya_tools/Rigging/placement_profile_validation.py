"""Offline profile transfer measurements. No vertex landmarks or model activation."""

from __future__ import annotations

import math
from pathlib import Path

if __package__:
    from . import joint_placement_ml as ml
else:  # Maya standalone scripts can run from the Rigging directory.
    import joint_placement_ml as ml


def _fit_region(rows, region, names):
    model = ml._fit_profile_region(rows, region, names)
    frame = ml._fit(rows, output_names=names) if model["feature_start"] else model
    return model, frame


def _errors(model, training, target, names, features, sign):
    prediction = ml._predict_in_input_frame(model, features, sign)
    baseline = ml._shape_neighbor_prediction(training, {"mesh": target["mesh"]}, names)
    baseline = ml._in_input_frame(baseline, sign)
    return (ml._region_error(prediction, target["points"], names),
            ml._region_error(baseline, target["points"], names))


def _comparison(pairs):
    # Pair the learner and neighbor errors on exactly the same cases. In
    # particular, an empty supported subset does not mean zero error.
    mean = sum(error for error, _ in pairs) / len(pairs) if pairs else None
    baseline = sum(error for _, error in pairs) / len(pairs) if pairs else None
    return {
        "mean_error_over_height": mean,
        "max_case_error_over_height": max((error for error, _ in pairs), default=None),
        "baseline_mean_error_over_height": baseline,
        "improved_over_baseline": (
            mean <= baseline * (1.0 - ml.MINIMUM_BASELINE_IMPROVEMENT) if pairs else None
        ),
    }


def _training_gate(training, families, region, names):
    """Recalibrate coverage and regional quality *inside* an outer split."""
    distances, errors = [], []
    for family in families:
        inner = [row for row in training if row["family"] != family]
        model, frame = _fit_region(inner, region, names)
        for row in training:
            if row["family"] == family:
                features, sign = ml._profile_depth_frame(frame, row["features"])
                distances.append(ml._profile_support_distance(model, features))
                errors.append(_errors(model, inner, row, names, features, sign))
    limit = ml._quantile(distances, 0.80) * ml.PROFILE_SUPPORT_MARGIN
    coverage = sum(d <= limit for d in distances) / len(distances)
    metrics = _comparison(errors)
    return {
        **metrics,
        "profile_support_limit": limit,
        "profile_support_coverage": coverage,
        "passed": (
            coverage >= ml.MIN_PROFILE_SUPPORT_COVERAGE
            and metrics["mean_error_over_height"] <= ml.MAX_LOCO_MEAN_ERROR
            and metrics["max_case_error_over_height"] <= ml.MAX_LOCO_CASE_ERROR
            and metrics["improved_over_baseline"]
        ),
    }


def _metrics(cases):
    supported = [case for case in cases if case["supported"]]
    return {
        "held_out_count": len(cases),
        "supported_count": len(supported),
        "abstained_count": len(cases) - len(supported),
        "supported_fraction": len(supported) / len(cases) if cases else None,
        **_comparison([(case["error_over_height"], case["baseline_error_over_height"])
                       for case in supported]),
    }


def _evaluate_fold(training, targets, regions):
    excluded = {row["family"] for row in targets}
    families = sorted({row["family"] for row in training})
    fold = {
        "held_out_cases": [row["case_id"] for row in targets],
        "held_out_families": sorted(excluded),
        "training_case_count": len(training),
        "training_family_count": len(families),
        "status": "insufficient_evidence",
        "region_metrics": {},
    }
    if not regions or len(training) < ml.MIN_CASES or len(families) < ml.MIN_FAMILIES:
        return fold
    fold["status"] = "evaluated"
    for region, names in regions.items():
        gate = _training_gate(training, families, region, names)
        model, frame = _fit_region(training, region, names)
        cases = []
        for row in targets:
            features, sign = ml._profile_depth_frame(frame, row["features"])
            distance = ml._profile_support_distance(model, features)
            supported = gate["passed"] and distance <= gate["profile_support_limit"]
            case = {"case_id": row["case_id"], "supported": supported,
                    "depth_sign": sign, "profile_support_distance": distance}
            if supported:
                error, baseline = _errors(model, training, row, names, features, sign)
                case.update(error_over_height=error, baseline_error_over_height=baseline)
            cases.append(case)
        fold["region_metrics"][region] = {
            **_metrics(cases), "training_gate": gate, "cases": cases,
        }
    return fold


def evaluate_approved_profile(mesh, atlas, case_id, family):
    """Evaluate an approved atlas body missing from the profile registry.

    Verify the entire stored surface sample before pairing the evaluated shape
    with its labels. IDs are used only for this check. Inference and fitting
    only see features, and no target can enter a training fold.
    """
    if __package__:
        from . import train_existing_references as staging
    else:
        import train_existing_references as staging

    atlas = Path(atlas)
    manifest = {r["case_id"]: r for r in staging.read(atlas / "manifest.json")["captured"]}
    if case_id not in manifest or not ml.approved_reference(manifest[case_id]):
        raise ValueError("Expected an approved atlas case.")
    approved = staging._preferred_labels(atlas, case_id, manifest)
    topology = approved["topology"]
    signature = ml.mesh_topology_signature(mesh)
    if (not signature or not signature.get("connectivity_sha256")
            or any(topology.get(k) != v for k, v in signature.items())):
        raise ValueError("The evaluation mesh has different connectivity.")
    vertices = topology["vertices"]
    ids = list(vertices)
    samples = ml.mesh_landmark_features(mesh, ids)
    if len(ids) < 100 or not samples or len(samples) != len(ids) * 3:
        raise ValueError("Missing surface evidence for evaluation.")
    errors = [math.dist(vertices[key], samples[i*3:i*3+3]) for i, key in enumerate(ids)]
    if any(not math.isfinite(error) or error > 1e-5 for error in errors):
        raise ValueError("The evaluation mesh differs from the approved shape.")
    rows, aliases, _, _ = ml._read_training_rows(
        atlas / "training_examples", atlas / "training_registry.json"
    )
    key = signature["connectivity_sha256"]
    family = family.strip().casefold()
    if not family or family in aliases or any(
        r["case_id"] in {case_id, approved["case_id"]} for r in rows
    ):
        raise ValueError("External evaluation requires a separate character family.")
    target = dict(case_id=approved["case_id"], family=family, topology_signature=signature,
                  features=ml.mesh_profile_features(mesh), points=approved["skeleton"]["points"],
                  mesh=approved["mesh"])
    # Evaluate only the external fold. Never relabel this observation as a
    # training example when the registry eventually includes more topologies.
    training = [r for r in rows
                if r["topology_signature"].get("connectivity_sha256") not in (None, "", key)]
    if any(r["features"] == target["features"] for r in training):
        raise ValueError("External evaluation duplicates a training profile.")
    regions = {region: names for region, names in ml.REGION_JOINTS.items()
               if all(all(name in r["points"] for name in names) for r in training + [target])}
    fold = _evaluate_fold(training, [target], regions)
    diagnostics = {}
    runtime = ml.predict_mesh(mesh, model_path=atlas / "trained_profile_model.json",
                              allow_indexed=False, diagnostics=diagnostics)
    return {"evaluation_only": True, "sample_count": len(ids), "max_sample_error": max(errors),
            "signature": signature, "profile_only_fold": fold,
            "installed_profile_regions": diagnostics, "installed_prediction_count": len(runtime)}


def evaluate_profile_transfer(rows, regions):
    """Leave one connectivity hash out of approved, family-merged training rows.

    Each fold also excludes every variant of its test families, even on other
    meshes. Folds too small for independent training are untested, distinct
    from eligible folds where the calibrated learner deliberately abstained.
    """
    groups, owners = {}, {}
    missing = 0
    for row in rows:
        key = (row.get("topology_signature") or {}).get("connectivity_sha256")
        if not key:
            missing += 1
            continue
        owner = owners.setdefault(tuple(row["features"]), row["family"])
        if owner != row["family"]:
            raise ValueError("Merge identical profile families before topology validation.")
        groups.setdefault(key, []).append(row)

    folds = {}
    results = {region: [] for region in regions}
    evaluated = 0
    for key, targets in sorted(groups.items()):
        excluded = {row["family"] for row in targets}
        training = [row for other, group in groups.items() if other != key
                    for row in group if row["family"] not in excluded]
        fold = folds[key] = _evaluate_fold(training, targets, regions)
        if fold["status"] == "evaluated":
            evaluated += 1
            for region, measurements in fold["region_metrics"].items():
                results[region].extend(measurements["cases"])

    status = "insufficient_evidence"
    if evaluated:
        status = "evaluated" if evaluated == len(groups) else "partial"
    return {
        "evaluation_only": True,
        "status": status,
        "topology_count": len(groups),
        "excluded_missing_hash_count": missing,
        "evaluated_fold_count": evaluated,
        "untested_case_count": sum(len(groups[key]) for key, fold in folds.items()
                                   if fold["status"] != "evaluated"),
        "folds": folds,
        "region_metrics": {region: _metrics(cases) for region, cases in results.items()},
    }
