"""Offline cross-topology checks using synthetic approved profile rows."""

import copy
import json
import unittest
from unittest.mock import patch

from maya_tools.Rigging import joint_placement_ml as ml
from maya_tools.Rigging import train_existing_references as staging
from maya_tools.Rigging.placement_profile_validation import evaluate_approved_profile, evaluate_profile_transfer


A, B = "a" * 64, "b" * 64
REGIONS = {"legs": ("l_thigh",), "brows": ("l_brow1",)}


def _row(case, topology, x, family=None):
    return {
        "case_id": case, "family": family or case,
        "topology_signature": {"connectivity_sha256": topology},
        "features": [x] * (ml.PROFILE_BINS * ml.FEATURES_PER_BIN),
        "points": {"l_thigh": [x / 1000, 0, 0], "l_brow1": [0, x / 1000, 0]},
        "mesh": {"width_over_height": 0.5, "depth_over_height": 0.2},
    }


def _training():
    return [_row(f"ref{i:02d}", A, i) for i in range(ml.MIN_CASES)]


class ProfileTransferTests(unittest.TestCase):
    def test_arm_regression_follows_outline_and_roundtrips_both_hands(self):
        names = ml.REGION_JOINTS["hands"]
        # A symmetric T and a lowered pose with the same fingertip span.
        def pose(peak, top):
            return [value for i in range(32)
                    for half in [0.5 if i == peak else 0.25 if peak < i <= top else 0.1]
                    for value in (-half, 0, half, -.06, .05)]

        flat, low = pose(25, 25), pose(17, 24)
        y = 25.5 / 32
        labels = {k: [.39 if k.startswith("l_") else -.39, y, .03] for k in names}
        rows = [{"features": flat, "points": labels}]
        original = copy.deepcopy(rows)
        model = ml._fit_profile_region(rows, "hands", names)
        self.assertEqual(rows, original)
        decoded = json.loads(json.dumps(model))
        self.assertEqual(ml._predict(decoded, flat), labels)
        predicted = ml._predict_in_input_frame(decoded, low, -1)
        for name in names:
            self.assertAlmostEqual(predicted[name][0], labels[name][0])
            self.assertAlmostEqual(predicted[name][1], (17.5 + .25 * 6.5) / 32)
            self.assertAlmostEqual(predicted[name][2], -.03)
        # Legacy direct coefficients and index-based landmarks never decode
        # an outline offset, even for identically sized input vectors.
        direct = ml._fit(rows, output_names=names)
        self.assertNotIn("outline_residual", direct)
        self.assertEqual(ml._predict(direct, low), labels)
        self.assertEqual(ml._arm_outline_offset([0.] * len(flat), "hands"), (0., 0.))
        with self.assertRaisesRegex(ValueError, "layout"):
            ml._arm_outline_offset(low[:-1], "hands")

    def test_arm_model_encoding_must_match_version_and_region(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as folder, patch.object(ml, "mesh_profile_features") as query:
            path = Path(folder) / "model.json"
            for version, region in ((1, "hands"), (2, None), (2, "forearms")):
                fitted = {"outline_residual": region} if region else {}
                path.write_text(json.dumps({"active": True, "schema_version": version,
                                           "region_models": {"hands": fitted}}))
                with self.assertRaisesRegex(ValueError, "encoding"):
                    ml.predict_mesh("unused", path)
            query.assert_not_called()

    def test_external_approved_profile_checks_all_samples_and_never_trains_on_target(self):
        training = _training()
        row = _row("external", B, 4.5)
        signature = {"connectivity_sha256": B, "vertex_count": 200, "face_count": 180}
        points = {str(i): [i, 0, 0] for i in range(120)}
        approval = {"case_id": "external", "status": "approved"}
        label = dict(approval, topology=dict(signature, vertices=points), mesh=row["mesh"],
                     skeleton={"points": row["points"]})
        samples = [value for v in points.values() for value in v]
        approved = (training + [_row("related_mesh", B, 100)], {"ref00": "ref00"}, {}, {})
        with patch.object(staging, "read", return_value={"captured": [approval]}), \
                patch.object(staging, "_preferred_labels", return_value=label), \
                patch.object(ml, "_read_training_rows", return_value=approved), \
                patch.object(ml, "mesh_topology_signature", return_value=signature), \
                patch.object(ml, "mesh_landmark_features", return_value=samples), \
                patch.object(ml, "mesh_profile_features", return_value=row["features"]), \
                patch.object(ml, "REGION_JOINTS", REGIONS), \
                patch.object(ml, "predict_mesh", return_value={}) as runtime, \
                patch.object(ml, "_fit", wraps=ml._fit) as fit:
            result = evaluate_approved_profile("body", ".", "external", "separate")
            self.assertEqual(result["profile_only_fold"]["training_case_count"], len(training))
            self.assertTrue(fit.called)
            self.assertTrue(all(r in training for call in fit.call_args_list for r in call.args[0]))
            self.assertFalse(runtime.call_args.kwargs["allow_indexed"])
            with self.assertRaisesRegex(ValueError, "separate character"):
                evaluate_approved_profile("body", ".", "external", "REF00")
            samples[-1] += 0.1
            with self.assertRaisesRegex(ValueError, "differs"):
                evaluate_approved_profile("body", ".", "external", "separate")
            with self.assertRaisesRegex(ValueError, "approved atlas"):
                evaluate_approved_profile("body", ".", "unapproved", "separate")
            runtime.assert_called_once()

    def test_one_topology_and_unknown_are_not_evidence(self):
        rows = _training() + [_row("missing", "", 31)]
        with patch.object(ml, "_fit", side_effect=AssertionError("cannot train on target")):
            report = evaluate_profile_transfer(rows, REGIONS)
        self.assertEqual(report["status"], "insufficient_evidence")
        self.assertEqual(report["topology_count"], 1)
        self.assertEqual(report["untested_case_count"], ml.MIN_CASES)
        self.assertEqual(report["excluded_missing_hash_count"], 1)
        self.assertEqual(report["evaluated_fold_count"], 0)
        self.assertIsNone(report["region_metrics"]["legs"]["mean_error_over_height"])
        self.assertEqual(report["region_metrics"]["legs"]["abstained_count"], 0)
        json.dumps(report, allow_nan=False)

    def test_unseen_mesh_uses_training_support_and_matched_baseline(self):
        train = _training()
        target = _row("near", B, 4.5)
        far = _row("far", B, 100)
        # Corrupt landmarks would break a vertex-correspondence evaluation.
        target["landmarks"] = {"8": None}
        rows = train + [target, far]
        original = copy.deepcopy(rows)
        report = evaluate_profile_transfer(rows, REGIONS)
        self.assertEqual(rows, original)
        self.assertEqual(report["status"], "partial")
        self.assertTrue(report["evaluation_only"])
        self.assertEqual(report["evaluated_fold_count"], 1)
        self.assertEqual(report["folds"][B]["training_case_count"], len(train))
        self.assertNotIn("active", report)
        for region, names in REGIONS.items():
            metrics = report["region_metrics"][region]
            self.assertEqual(metrics["held_out_count"], 2)
            self.assertEqual(metrics["supported_count"], 1)
            self.assertEqual(metrics["abstained_count"], 1)
            self.assertAlmostEqual(metrics["supported_fraction"], 0.5)
            cases = report["folds"][B]["region_metrics"][region]["cases"]
            self.assertTrue(cases[0]["supported"])
            self.assertFalse(cases[1]["supported"])
            baseline = ml._shape_neighbor_prediction(train, target, names)
            self.assertAlmostEqual(metrics["baseline_mean_error_over_height"],
                                   ml._region_error(baseline, target["points"], names))
        json.dumps(report, allow_nan=False)

        # Neither held-out labels nor extreme profiles can recalibrate the gate.
        far["features"] = [10000] * len(far["features"])
        target["points"]["l_thigh"][0] += 1
        changed = evaluate_profile_transfer(rows, REGIONS)
        for region in REGIONS:
            self.assertEqual(report["folds"][B]["region_metrics"][region]["training_gate"],
                             changed["folds"][B]["region_metrics"][region]["training_gate"])
        self.assertGreater(changed["region_metrics"]["legs"]["mean_error_over_height"],
                           ml.MAX_LOCO_CASE_ERROR)

    def test_cropped_region_uses_the_training_body_to_align_reversed_depth(self):
        rows = _training()
        target = _row("reversed", B, 4.5)
        for row in rows + [target]:
            values = row["features"]
            values[3:5], values[13:15] = [-0.04, 0.09], [-0.045, -0.005]
        for row in rows:
            row["points"]["l_thigh"][2] = 0.25
        target["points"]["l_thigh"][2] = -0.25
        values = target["features"]
        for index in range(3, len(values), ml.FEATURES_PER_BIN):
            values[index:index+2] = [-values[index+1], -values[index]]
        report = evaluate_profile_transfer(rows + [target], REGIONS)
        for region in REGIONS:
            case = report["folds"][B]["region_metrics"][region]["cases"][0]
            self.assertEqual(case["depth_sign"], -1)
            self.assertTrue(case["supported"])
            self.assertLess(case["baseline_error_over_height"], .01)

    def test_duplicate_family_and_missing_hash_never_enter_any_training_split(self):
        train = _training()
        forbidden = [_row("revision", A, 12, family="related"),
                     _row("held", B, 3.5, family="related"),
                     _row("unknown", "", 13)]
        with patch.object(ml, "_fit", wraps=ml._fit) as fit, patch.object(
                ml, "_shape_neighbor_prediction", wraps=ml._shape_neighbor_prediction) as neighbor:
            report = evaluate_profile_transfer(train + forbidden, REGIONS)
        self.assertEqual(report["folds"][B]["training_family_count"], len(train))
        for operation in (fit, neighbor):
            self.assertTrue(operation.called)
            for call in operation.call_args_list:
                self.assertTrue(all(row in train for row in call.args[0]))

        with self.assertRaisesRegex(ValueError, "identical profile"):
            evaluate_profile_transfer(train + [_row("other_family", B, 0)], REGIONS)

    def test_quality_gate_abstains_even_when_held_out_shapes_are_close(self):
        train = _training()
        others = [_row(f"other{i}", B, i + 0.2) for i in range(ml.MIN_CASES)]
        for i, row in enumerate(train):
            row["points"]["l_thigh"][0] = (-1) ** i * 0.2
        report = evaluate_profile_transfer(train + others, REGIONS)
        self.assertEqual(report["status"], "evaluated")
        self.assertEqual(report["evaluated_fold_count"], 2)
        self.assertEqual(report["untested_case_count"], 0)
        fold = report["folds"][B]["region_metrics"]
        legs = fold["legs"]
        self.assertFalse(legs["training_gate"]["passed"])
        self.assertLess(legs["cases"][0]["profile_support_distance"],
                        legs["training_gate"]["profile_support_limit"])
        self.assertEqual(legs["abstained_count"], len(others))
        self.assertIsNone(legs["mean_error_over_height"])
        self.assertIsNone(legs["baseline_mean_error_over_height"])
        self.assertEqual(fold["brows"]["supported_count"], len(others))
        self.assertEqual(report["region_metrics"]["legs"]["held_out_count"],
                         len(train) + len(others))
        json.dumps(report, allow_nan=False)

    def test_different_meshes_with_insufficient_independent_families_cannot_score(self):
        train = _training()
        for row in train:
            row["family"] = "variants"
        report = evaluate_profile_transfer(train + [_row("novel", B, 3.5)], REGIONS)
        self.assertEqual(report["topology_count"], 2)
        self.assertEqual(report["status"], "insufficient_evidence")
        self.assertEqual(report["folds"][B]["training_family_count"], 1)
        self.assertEqual(report["region_metrics"]["legs"]["held_out_count"], 0)
