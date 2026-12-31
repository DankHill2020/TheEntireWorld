"""Offline checks for reviewed anatomical corrections and their training labels."""

from collections import namedtuple
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import Mock, patch

from maya_tools import Rigging
from maya_tools.Rigging import joint_placement_ml as ml
from maya_tools.Rigging import train_existing_references as migration


def _matrix(x=0):
    return [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, x, 1, 0, 1]


def _adjustment():
    nodes = {role: f"|rig|root|team:hero:handle{i}" for i, role in enumerate(
        ("l_knee", "r_knee", "l_thigh", "r_thigh_twist1")
    )}
    nodes["origin"] = "|rig|root"
    return {
        "mesh": "|body", "root": "|rig|root", "nodes": nodes, "reference_cases": ["sample"],
        "before": {name: _matrix() for name in nodes},
        "after": {name: _matrix(i + 1) for i, name in enumerate(nodes)},
        "events": [{
            "mode": "delta", "command": "drag", "source": "l_knee", "targets": ["r_knee"],
            "direct": ["l_knee"], "mirrored": ["r_knee"],
            "frames": ["l_thigh"], "dependent": ["r_thigh_twist1"],
        }],
    }


class AdjustmentTests(unittest.TestCase):
    def test_negative_provenance_beats_approval(self):
        record = {"case_id": "review", "status": "approved"}
        for field, value in (("kind", "Generated"), ("source_type", "pre-placer"),
                             ("source_type", "RAW"), ("approved_target_id", "earlier_unreviewed"),
                             ("approved", 0)):
            self.assertFalse(ml.approved_reference(dict(record, **{field: value}), record))
        self.assertTrue(ml.approved_reference(dict(record, source_type="artist_review")))
        self.assertFalse(ml.finite_point([True, 1, 2]))

    def test_invalid_model_layout_abstains_before_geometry(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(ml, "mesh_profile_features") as query:
            path = Path(folder) / "model.json"
            for name in ("schema_version", "profile_bins", "features_per_bin"):
                path.write_text(json.dumps({"active": True, name: -1}))
                with self.assertRaisesRegex(ValueError, "schema or profile"):
                    ml.predict_mesh("unused", path)
            query.assert_not_called()
        for indices in ([-1], [0, 0], [1], [True]):
            self.assertIsNone(ml._mesh_landmark_features("unused", indices, {"vertex_count": 1}))

    def test_nonfinite_candidate_cannot_pass_comparison(self):
        metric = "grouped_holdout_mean_error_over_height"
        previous = {"active": True, metric: 0.02}
        self.assertFalse(ml.model_regressions(previous, dict(previous)))
        for invalid in (float("nan"), float("inf"), None, -1):
            self.assertIn("overall", ml.model_regressions(previous, {"active": True, metric: invalid}))

    def test_independent_profile_and_landmark_validation(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            records = []
            for index in range(ml.MIN_CASES):
                name = f"sample{index}"
                records.append({"case_id": name, "family": name, "status": "approved"})
                data = {
                    "case_id": name,
                    "mesh": {"vertex_count": 4, "width_over_height": 1, "depth_over_height": 1,
                             "profile_features": [index] * (ml.PROFILE_BINS * ml.FEATURES_PER_BIN),
                             "landmark_vertices": {"0": [index ** 2, 0, 0]}},
                    "skeleton": {"points": {role: [index, 0, 0] for role in ml.CORE_JOINTS}},
                    "topology": {"vertex_count": 4, "face_count": 1, "connectivity_sha256": "a" * 64},
                }
                (directory / (name + ".json")).write_text(json.dumps(data))
            registry = directory / "registry.json"
            registry.write_text(json.dumps({"cases": records}))
            output = directory / "candidate.json"
            candidate = ml.train_model(directory, registry, output)
            profile = candidate["profile_support_validation"]["leave_one_family_out_distances"]
            landmarks = candidate["landmark_region_support_validation"]["legs"]
            self.assertEqual(len(landmarks), ml.MIN_CASES)
            self.assertNotEqual(profile, landmarks)
            self.assertAlmostEqual(candidate["max_profile_support_distance"],
                                   ml._quantile(profile, 0.8) * ml.PROFILE_SUPPORT_MARGIN)
            self.assertAlmostEqual(candidate["landmark_region_support_limits"]["legs"],
                                   ml._quantile(landmarks, 0.8) * ml.PROFILE_SUPPORT_MARGIN)
            old = output.read_bytes()
            data["mesh"]["landmark_vertices"] = {"0": [0, 0, 0]}
            (directory / (name + ".json")).write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "landmarks cross holdout"):
                ml.train_model(directory, registry, output)
            self.assertEqual(old, output.read_bytes())

    def test_mirror_command_is_not_a_second_manual_edit(self):
        data = _adjustment()
        event = data["events"][0]
        data["events"].append(dict(event, command="mirror", direct=[]))
        summary = ml.adjustment_summary(data)
        self.assertEqual(summary["direct"], ["l_knee"])
        self.assertEqual(summary["mirrored"], ["r_knee"])
        data["events"].append(dict(event, source="r_knee", targets=["l_knee"],
                                   direct=["r_knee"], mirrored=["l_knee"]))
        self.assertEqual(ml.adjustment_summary(data)["direct"], ["l_knee", "r_knee"])

    def test_reject_invalid_sources_before_capture(self):
        data = _adjustment()
        data["events"][0]["direct"].append("r_knee")
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            ml.adjustment_summary(data)
        data = _adjustment()
        data["before"]["l_thigh"][0] = float("nan")
        with self.assertRaisesRegex(ValueError, "matrix"):
            ml.adjustment_summary(data)


class CaptureTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.atlas = Path(folder.name)
        self.review = _adjustment()
        maya = ModuleType("maya")
        maya.standalone = Mock()
        maya.cmds = Mock()
        maya.api = ModuleType("maya.api")
        maya.api.OpenMaya = ModuleType("maya.api.OpenMaya")
        modules = patch.dict(sys.modules, {
            "maya": maya, "maya.cmds": maya.cmds, "maya.standalone": maya.standalone,
            "maya.api": maya.api, "maya.api.OpenMaya": maya.api.OpenMaya,
        })
        modules.start()
        self.addCleanup(modules.stop)
        path = Path(ml.__file__).with_name("joint_placement_reference_builder.py")
        spec = importlib.util.spec_from_file_location("mock_capture", path)
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        binding = patch.object(Rigging, "joint_placement_reference_builder", builder, create=True)
        binding.start()
        self.addCleanup(binding.stop)
        self.builder = builder
        roles = set(builder.CORE_NAMES).union(*ml.REGION_JOINTS.values())
        root = self.review["root"]
        nodes = {role: f"{root}|{role}" for role in roles}
        nodes["origin"] = root
        nodes.update(self.review["nodes"])
        matrices = {node: self.review["after"].get(role, _matrix()) for role, node in nodes.items()}
        maya.cmds.ls.side_effect = lambda node, **kwargs: [node]
        maya.cmds.file.return_value = "work/rig.ma"
        maya.cmds.listRelatives.side_effect = lambda node, **kwargs: (
            ["|body|shape"] if kwargs.get("shapes") else list(set(matrices) - {root})
        )
        maya.cmds.xform.side_effect = lambda node, **kwargs: matrices[node]
        maya.cmds.exactWorldBoundingBox.return_value = (-1, 0, -1, 1, 2, 1)
        maya.cmds.polyEvaluate.return_value = 2
        point = namedtuple("Point", "x y z")
        builder._mesh_points = lambda mesh: [point(x, 1, 0) for x in (0, 1)]
        builder.mesh_topology_fingerprint = lambda mesh: {"vertex_count": 2}

    def test_capture_alone_does_not_approve_or_rebind(self):
        data = self.builder.capture_scene("", "unreviewed", str(self.atlas), mesh="|body",
                                          root="|rig|root", adjustment=self.review)
        self.assertFalse(ml.approved_reference(data))
        with self.assertRaisesRegex(ValueError, "reviewed live"):
            self.builder.capture_scene("", "wrong", str(self.atlas), mesh="|other",
                                       root="|rig|root", adjustment=self.review)
        self.review["after"]["l_knee"] = _matrix(20)
        with self.assertRaisesRegex(RuntimeError, "Pose changed"):
            self.builder.capture_scene("", "stale", str(self.atlas), mesh="|body",
                                       root="|rig|root", adjustment=self.review)
        self.assertFalse((self.atlas / "stale.json").exists())

    def test_missing_approved_labels_are_not_regenerated_from_an_older_scene(self):
        record = {"case_id": "approved_pose", "status": "approved", "source_scene": "earlier.ma"}
        (self.atlas / "manifest.json").write_text(json.dumps({"captured": [record]}))
        with patch.object(self.builder, "capture_scene") as capture:
            report = self.builder.build_atlas([("approved_pose", "earlier.ma")], self.atlas)
            capture.assert_not_called()
        self.assertEqual(report["captured"], [record])
        self.assertEqual(len(report["failures"]), 1)
        for name in ("../other", "manifest", "training_registry", "trained_profile_model"):
            with self.assertRaisesRegex(ValueError, "reference identifier"):
                self.builder.capture_scene("", name, self.atlas)

    def test_staged_update_uses_verified_revision_and_reuses_existing_features(self):
        examples = self.atlas / "training_examples"
        examples.mkdir()
        original = self.builder.capture_scene("", "base", str(self.atlas), mesh="|body",
                                              root="|rig|root", adjustment=self.review)
        original.pop("adjustment")
        original["mesh"]["vertex_count"] = 100
        original["topology"].update(
            vertex_count=100, face_count=50, connectivity_sha256="a" * 64,
            vertices={str(i): [0, i / 100, 0] for i in range(100)},
        )
        original["source_scene"] = "missing.ma"
        migration.write(examples / "sample.json", dict(original, case_id="sample"))
        original["mesh"].pop("profile_features")
        migration.write(self.atlas / "base.json", original)
        original["skeleton"]["points"]["l_knee"] = [0.1, 0.4, 0.2]
        migration.write(self.atlas / "review.json", dict(original, case_id="review"))
        manifest = {"captured": [{"case_id": "base", "status": "approved"},
                                 {"case_id": "review", "status": "approved", "selection_priority": 2},
                                 {"case_id": "pending", "status": "pending", "selection_priority": 3}]}
        migration.write(self.atlas / "manifest.json", manifest)
        migration.write(self.atlas / "training_registry.json", {
            "cases": [{"case_id": "sample", "family": "artist", "status": "approved"}],
        })
        for filename in ("trained_profile_model.json", "training_history.json"):
            migration.write(self.atlas / filename, {})

        with tempfile.TemporaryDirectory() as output, patch.dict(
            migration.UPDATES, {"sample": "base"}, clear=True
        ), patch.object(ml, "train_model", return_value={
            "active": True, "grouped_holdout_mean_error_over_height": 0.01,
        }), patch.object(
            self.builder, "capture_scene"
        ) as recapture:
            stage = Path(output) / "staged"
            with patch.object(sys, "argv", ["train", str(self.atlas), str(stage), "--recapture"]):
                migration.main()
            recapture.assert_not_called()
            sample = migration.read(stage / "training_examples" / "sample.json")
            self.assertEqual(sample["skeleton"]["points"]["l_knee"], [0.1, 0.4, 0.2])
            self.assertEqual(sample["approved_target_id"], "review")
            self.assertEqual(migration.read(stage / "review.json")["results"]["sample"]["action"],
                             "reused_features")
            self.assertNotEqual(sample, migration.read(examples / "sample.json"))
        sample["topology"]["connectivity_sha256"] = "b" * 64
        with self.assertRaisesRegex(ValueError, "Connectivity"):
            migration._check_geometry(original, sample)
        sample["topology"]["connectivity_sha256"] = "a" * 64
        sample["topology"]["vertices"]["0"][0] = float("nan")
        with self.assertRaisesRegex(ValueError, "Geometry"):
            migration._check_geometry(original, sample)

    def test_late_publish_failure_restores_changed_and_new_files(self):
        stage = self.atlas / "staged"
        stage.mkdir()
        paths = [self.atlas / name for name in ("labels.json", "new.json", "manifest.json")]
        for path in (paths[0], paths[2]):
            path.write_text("original")
        for path in paths:
            (stage / path.name).write_text("replacement")
        replace = os.replace

        def fail_manifest(source, target):
            if target == paths[-1]:
                raise PermissionError("locked manifest")
            return replace(source, target)

        with patch.object(ml.os, "replace", side_effect=fail_manifest):
            with self.assertRaisesRegex(PermissionError, "locked manifest"):
                ml._publish_atlas_files(self.atlas, stage, paths)
        self.assertEqual(paths[0].read_text(), "original")
        self.assertEqual(paths[2].read_text(), "original")
        self.assertFalse(paths[1].exists())
        self.assertFalse(list(self.atlas.glob("atlas_recovery_*")))

    def test_approved_example_and_real_training_count_one_pose(self):
        examples = self.atlas / "training_examples"
        examples.mkdir()
        records = []
        legacy = self.builder.capture_scene("", "example0", str(examples), mesh="|body",
                                            root="|rig|root", adjustment=self.review)
        del legacy["adjustment"]
        for index in range(ml.MIN_CASES - 1):
            name = f"example{index}"
            legacy["case_id"] = name
            legacy["mesh"]["profile_features"][0] = float(index) / ml.MIN_CASES
            (examples / (name + ".json")).write_text(json.dumps(legacy), encoding="utf-8")
            records.append({"case_id": name, "family": name, "status": "approved"})
        registry = self.atlas / "training_registry.json"
        registry.write_text(json.dumps({"cases": records}), encoding="utf-8")
        result = ml.record_approved_scene("reviewed", "family", self.atlas, adjustment=self.review)
        sample = json.loads((examples / "reviewed.json").read_text())
        self.assertEqual(sample, json.loads((self.atlas / "reviewed.json").read_text()))
        self.assertEqual(sample["adjustment"], self.review)
        self.assertEqual(sample["skeleton"]["points"]["l_knee"], [0.5, 0.5, 0])
        self.assertEqual(sample["topology"]["joint_vertices"]["l_knee"][0], 1)
        candidate = json.loads((self.atlas / "trained_profile_model.candidate.json").read_text())
        self.assertEqual(len(candidate["approved_examples"]), ml.MIN_CASES)
        folds = {row["case_id"]: row["family"] for row in candidate["holdout_errors"]}
        self.assertEqual(folds["reviewed"], folds["example0"])
        self.assertNotEqual(folds["reviewed"], folds["example1"])
        self.assertEqual(list(candidate["adjustment_sources"]), ["reviewed"])
        summary = candidate["adjustment_sources"]["reviewed"]
        self.assertEqual(summary["direct"], ["l_knee"])
        self.assertEqual(summary["frames"], ["l_thigh"])
        self.assertEqual(summary["dependent"], ["r_thigh_twist1"])
        self.assertEqual(summary, result["adjustment_summary"])
        history = json.loads((self.atlas / "training_history.json").read_text())
        self.assertEqual(history["runs"][0]["adjustment_summary"], summary)
        sample["adjustment"]["events"][0]["direct"] = []
        (examples / "reviewed.json").write_text(json.dumps(sample), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Inconsistent adjustment provenance"):
            ml.train_model(examples, registry, self.atlas / "invalid.json")
        self.assertFalse((self.atlas / "invalid.json").exists())
