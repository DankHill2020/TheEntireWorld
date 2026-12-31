"""Run with mayapy -m unittest discover -s tests -p test_maya_isolated_placement.py.

Tests create disposable local geometry only. Run the production corpus separately
through joint_placement_regression_runner.py --isolated --case <manifest id>.
"""

import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


@unittest.skipUnless(Path(sys.executable).stem.lower() == "mayapy", "requires mayapy")
class IsolatedPlacementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["MAYA_SKIP_USERSETUP_PY"] = os.environ["TC_MAYA_OFFLINE_BATCH"] = "1"
        import maya.standalone
        maya.standalone.initialize(name="python")
        import maya.cmds as cmds
        import maya.api.OpenMaya as om
        from maya_tools.Rigging import joint_placement_regression as regression
        from maya_tools.Rigging import joint_placement_regression_runner as runner

        cls.cmds, cls.om, cls.runner, cls.reg = cmds, om, runner, regression

    @classmethod
    def tearDownClass(cls):
        import maya.standalone
        maya.standalone.uninitialize()

    def setUp(self):
        self.cmds.file(new=True, force=True)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.addCleanup(self.cmds.file, new=True, force=True)
        self.base = Path(temporary.name)
        self.manifest = self.base / "manifest.json"
        self.scene = self.base / "body.ma"
        self.entry = {
            "id": "preview_case", "scene": self.scene.name, "mesh": "|offset|body",
            "template": "must-not-be-loaded.ma", "baseline": "score.json",
            "build_skeleton": False, "use_topology_reference": True,
        }
        self.write_manifest(self.entry)

    def write_manifest(self, *cases):
        self.manifest.write_text(json.dumps({
            "schema_version": self.reg.SCHEMA_VERSION, "cases": cases,
        }), encoding="utf-8")

    def save_fixture(self):
        c = self.cmds
        root = c.createNode("transform", name="offset")
        body = c.polyCube(name="body")[0]
        c.parent(body, root)
        c.setAttr(root + ".translate", 8, 5, -3)
        c.setAttr(root + ".rotateY", 22)
        c.select(clear=True)
        joint = c.joint(name="sourceJoint")
        c.skinCluster(joint, body, toSelectedBones=True)
        c.polySphere(name="otherBody")
        c.spaceLocator(name="l_thigh_guide")
        c.file(rename=self.scene.as_posix())
        c.file(save=True, type="mayaAscii", force=True)
        points, counts, indices = self.runner._copy_body_geometry(c, self.om, self.entry["mesh"])
        c.file(new=True, force=True)
        return points, list(counts), list(indices)

    def test_refuses_nonempty_saved_modified_or_interactive_scene(self):
        c = self.cmds
        with patch.object(c, "about", return_value=False):
            with self.assertRaisesRegex(RuntimeError, "standalone or batch"):
                self.runner.run_manifest(self.manifest, isolated=True)
        c.createNode("network", name="unsavedChanges")
        with self.assertRaisesRegex(RuntimeError, "empty"):
            self.runner.run_manifest(self.manifest, isolated=True)
        self.assertTrue(c.objExists("unsavedChanges"))
        c.file(rename=self.scene.as_posix())
        c.file(save=True, type="mayaAscii", force=True)
        with self.assertRaisesRegex(RuntimeError, "empty"):
            self.runner.run_manifest(self.manifest, isolated=True)
        self.assertTrue(c.objExists("unsavedChanges"))

    def test_exact_case_filter_rejects_unknown_or_duplicate_before_import(self):
        self.write_manifest(self.entry, self.entry)
        for name in ("missing", "preview_case"):
            with self.assertRaisesRegex(ValueError, "exactly one"):
                self.runner.run_manifest(self.manifest, isolated=True, case=name)
        with self.assertRaisesRegex(ValueError, "local"):
            self.runner._local_path("//not-local/rig/scene.ma", self.base)

    def test_normal_preview_path_still_uses_configured_template_and_legacy_mirror_policy(self):
        self.save_fixture()
        passed = {"passed": True, "failures": []}
        with patch.object(self.reg, "evaluate_mesh_against_baseline", return_value=dict(passed)) as preview, \
                patch.object(self.reg.joint_placer, "build_basic_biped_skeleton") as build, \
                patch.object(self.reg, "evaluate_studio_foot_contract", return_value=passed) as foot, \
                patch.object(self.reg, "evaluate_studio_pelvis_contract", return_value=passed):
            report = self.runner.run_manifest(self.manifest, case=self.entry["id"])
        self.assertTrue(report["passed"])
        self.assertFalse(preview.call_args.kwargs["build_skeleton"])
        self.assertTrue(preview.call_args.kwargs["template_path"].endswith(self.entry["template"]))
        self.assertFalse(foot.call_args.kwargs["require_mirror"])
        self.assertEqual(build.call_count, 1)

    def test_mesh_only_round_trip_evaluated_world_space_and_indices(self):
        original, counts, indices = self.save_fixture()
        c = self.cmds
        with patch.object(c, "file", wraps=c.file) as calls:
            mesh, stats = self.runner._isolated_body(c, self.om, self.scene, self.entry)
        imports = [call.kwargs for call in calls.call_args_list if call.kwargs.get("i")]
        self.assertEqual(len(imports), 1)
        self.assertFalse(imports[0]["executeScriptNodes"])
        self.assertEqual(imports[0]["loadReferenceDepth"], "none")
        self.assertEqual(stats, {"vertex_count": 8, "face_count": 6})
        points, actual_counts, actual_indices = self.runner._copy_body_geometry(c, self.om, mesh)
        self.assertEqual(list(actual_counts), counts)
        self.assertEqual(list(actual_indices), indices)
        for before, after in zip(original, points):
            self.assertTrue(before.isEquivalent(after, 1e-5))
        for kind in ("joint", "skinCluster", "locator"):
            self.assertFalse(c.ls(type=kind))
        self.assertEqual(len(c.ls(type="mesh")), 1)
        self.assertFalse(c.ls(selection=True))
        self.assertFalse(c.file(query=True, sceneName=True))

    def test_permutation_preserves_world_faces_and_only_renumbers_disposable_copy(self):
        original, counts, indices = self.save_fixture()
        with self.assertRaisesRegex(ValueError, "isolated"):
            self.runner.run_manifest(self.manifest, reverse_vertex_order=True)
        entry = dict(self.entry, reverse_vertex_order=True)
        mesh, _ = self.runner._isolated_body(self.cmds, self.om, self.scene, entry)
        points, after_counts, remapped = self.runner._copy_body_geometry(self.cmds, self.om, mesh)
        self.assertEqual(list(after_counts), counts)
        self.assertNotEqual(indices, list(remapped))
        for a, b in zip(indices, remapped):
            self.assertEqual(a + b, len(points) - 1)
            self.assertTrue(original[a].isEquivalent(points[b], 1e-5))

    def test_shuffle_reproducible_with_seed_zero_and_preserves_face_corners(self):
        original, counts, indices = self.save_fixture()
        saved = self.scene.read_bytes()
        permutations = []
        for seed in (0, 37, 0):
            entry = dict(self.entry, shuffle_vertex_order=seed)
            mesh, _ = self.runner._isolated_body(self.cmds, self.om, self.scene, entry)
            points, after_counts, remapped = self.runner._copy_body_geometry(self.cmds, self.om, mesh)
            self.assertEqual(list(after_counts), counts)
            self.assertEqual(len(remapped), len(indices))
            self.assertEqual(set(remapped), set(indices))
            self.assertNotEqual(indices, list(remapped))
            for old, new in zip(indices, remapped):
                self.assertTrue(original[old].isEquivalent(points[new], 1e-5))
            permutations.append(list(remapped))
            self.cmds.file(new=True, force=True)
        self.assertEqual(permutations[0], permutations[2])
        self.assertNotEqual(permutations[0], permutations[1])
        self.assertEqual(self.scene.read_bytes(), saved)

    def test_shuffle_options_guard_before_import(self):
        with patch.object(self.runner, "_isolated_body") as importer:
            with self.assertRaisesRegex(ValueError, "isolated"):
                self.runner.run_manifest(self.manifest, shuffle_vertex_order=0)
            with self.assertRaisesRegex(ValueError, "either"):
                self.runner.run_manifest(self.manifest, isolated=True, reverse_vertex_order=True,
                                         shuffle_vertex_order=0)
            with self.assertRaisesRegex(ValueError, "integer"):
                self.runner.run_manifest(self.manifest, isolated=True, shuffle_vertex_order=True)
            importer.assert_not_called()

    def test_exact_shape_mandatory_and_import_failure_cannot_count_as_solver_rejection(self):
        self.save_fixture()
        self.entry.update(mesh="|wrong|body", expected_rejection_contains="exact body")
        self.write_manifest(self.entry)
        report = self.runner.run_manifest(self.manifest, isolated=True)
        self.assertFalse(report["passed"])
        self.assertIn("exact body", report["cases"][0]["failures"][0])
        self.runner._require_empty_batch(self.cmds, self.om)
        mesh = self.cmds.polyCube()[0]
        shape = self.cmds.createNode("mesh", parent=mesh)
        with self.assertRaisesRegex(RuntimeError, "non-intermediate"):
            self.runner._copy_body_geometry(self.cmds, self.om, mesh)
        self.cmds.setAttr(shape + ".intermediateObject", True)
        with self.assertRaisesRegex(RuntimeError, "non-intermediate"):
            self.runner._copy_body_geometry(self.cmds, self.om, shape)

    def test_preview_case_builds_before_evaluation_and_ignores_other_scenes(self):
        self.save_fixture()
        self.write_manifest(dict(self.entry, id="other", scene="nonexistent.ma"), self.entry)
        placer = self.reg.joint_placer
        from maya_tools.Rigging import joint_placement_ml as ml
        sequence = []
        # Do not permit any evaluation baseline in the production reference corpus.
        with patch.object(Path, "read_text", autospec=True, side_effect=Path.read_text) as reads:
            placer._load_reference_placement_corpus()
        self.assertFalse(any("baselines" in call.args[0].parts for call in reads.call_args_list))

        def build(mesh, **kwargs):
            sequence.append(("build", kwargs))
            return SimpleNamespace(
                root_joint="unused", method="test", requires_review=True, points={"wrong": (5, 6, 7)},
                outside_joints=[], anatomical_issues=[], template_joint_count=280, reverse_foot_joint_count=12,
                detail_placement_report={"studio_volume_fit": {
                    "reference_match": {"cases": ["reference"]}, "profile_proposal": {"available": True},
                    "final_toe_ground_rotation": {"l": {"status": "rejected"}},
                }},
            )

        def predict(mesh, *, allow_indexed):
            sequence.append(("predict", allow_indexed))
            return {"head1": [0, .25, 0]}

        def load(path):
            sequence.append(("score", path))
            return {"skeleton": {"anchors": {"head": [0, 0, 0]}}}

        final = {joint: (0, 1, 0) for joint in placer.TEMPLATE_CORE_JOINTS}
        studio = {str(i): (i, 0, 0) for i in range(280)}
        with patch.object(placer, "build_basic_biped_skeleton", side_effect=build), \
                patch.object(placer, "_capture_studio_joint_positions", return_value=studio), \
                patch.object(ml, "predict_mesh", side_effect=predict), \
                patch.object(self.reg, "_template_anchor_points", return_value=final), \
                patch.object(self.reg, "load_baseline", side_effect=load), \
                patch.object(self.reg, "evaluate_points", return_value={"failures": []}) as evaluate, \
                patch.object(self.reg, "evaluate_studio_foot_contract",
                             return_value={"passed": False, "failures": ["foot"]}) as foot, \
                patch.object(self.reg, "evaluate_template_foot_contract",
                             return_value={"passed": False, "failures": ["roll"]}) as authored, \
                patch.object(self.reg, "evaluate_studio_pelvis_contract",
                             return_value={"passed": False, "failures": ["hip"]}):
            report = self.runner.run_manifest(self.manifest, isolated=True, case=self.entry["id"],
                                              shuffle_vertex_order=0)
        self.assertEqual([item[0] for item in sequence], ["build", "predict", "score"])
        self.assertIs(sequence[1][1], False)
        case = report["cases"][0]
        self.assertEqual(case["shuffle_vertex_order"], 0)
        self.assertFalse(case["reverse_vertex_order"])
        self.assertEqual(case["final_studio_positions"], studio)
        self.assertEqual(case["reference_match"], {"cases": ["reference"]})
        self.assertEqual(case["profile_proposal"], {"available": True})
        self.assertEqual(case["profile_only"]["mean_error_over_height"], .25)
        self.assertFalse(case["profile_only"]["holdout"])
        options = sequence[0][1]
        self.assertEqual(options["joint_map"], {})
        self.assertEqual(options["template_path"], placer.DEFAULT_PLACEMENT_TEMPLATE)
        self.assertEqual(options["solver"], "production")
        self.assertTrue(options["template_namespace"])
        self.assertTrue(options["use_topology_reference"])
        self.assertFalse(options["create_guides"])
        self.assertFalse(options["require_interior"])
        self.assertIs(evaluate.call_args.args[1], final)
        self.assertTrue(foot.call_args.kwargs["require_mirror"])
        self.assertEqual(authored.call_args.kwargs["final_toe_ground_rotation"], {"l": {"status": "rejected"}})
        self.assertEqual(case["template_foot_contract"]["failures"], ["roll"])
        self.assertEqual(report["summary"]["case_count"], 1)
        self.assertFalse(report["passed"])
        self.assertCountEqual(report["cases"][0]["failures"], [
            "Production placement requires review", "foot_contract: foot", "pelvis_contract: hip",
        ])

    def foot_fixture(self, hinge):
        c = self.cmds
        mesh = c.polyCube(height=4)[0]
        c.setAttr(mesh + ".translateY", 7.0)
        authored, evidence = {}, {}
        ground = 5.0
        y, z = ((0, 0, 1), (0, -1, 0)) if hinge == "Y" else ((0, 1, 0), (0, 0, 1))
        for side, sign in (("l", 1), ("r", -1)):
            ankle = c.createNode("joint", name=side + "_ankle")
            toe = c.createNode("joint", name=side + "_toe", parent=ankle)
            tip = c.createNode("joint", name=side + "_toeTip", parent=toe)
            c.setAttr(ankle + ".jointOrientX", 90 if hinge == "Y" else 0)
            c.setAttr(toe + ".translateX", sign * 2)
            c.setAttr(tip + ".translateX", sign)
            angle = -20 * sign
            c.setAttr(toe + ".rotate" + hinge, angle)
            c.setAttr(ankle + ".translateY", ground - c.xform(tip, q=True, ws=True, t=True)[1])
            pivot = c.xform(toe, q=True, ws=True, t=True)
            evidence[side] = {
                "status": "grounded", "pivot": pivot, "length": 1.0, "rotate" + hinge: angle,
                "before": (pivot[0] + sign, pivot[1], pivot[2]),
                "after": c.xform(tip, q=True, ws=True, t=True),
            }
            authored[ankle] = {"x": (1, 0, 0), "y": y, "z": z}
            authored[toe] = dict(authored[ankle], translate=(sign * 2, 0, 0))
            # Mimic the studio template's effectively coincident tip bind pivot.
            authored[tip] = {"translate": (1e-14, 0, 0)}
        return mesh, authored, evidence

    def test_authored_hinges_and_strict_legacy_checks_remain_independent(self):
        for hinge in "YZ":
            with self.subTest(hinge=hinge):
                self.cmds.file(new=True, force=True)
                mesh, authored, evidence = self.foot_fixture(hinge)
                with patch.object(self.reg.joint_placer, "extract_studio_template_joint_axes",
                                  return_value=authored) as source:
                    report = self.reg.evaluate_template_foot_contract(mesh, final_toe_ground_rotation=evidence)
                    source.assert_called_once_with(self.reg.DEFAULT_PLACEMENT_TEMPLATE)
                self.assertTrue(report["passed"], report)
                self.assertEqual(report["ground_y"], 5)
                for side, data in report["sides"].items():
                    for joint in ("ankle", "toe"):
                        self.assertEqual(data[joint]["hinge"], hinge)
                        self.assertAlmostEqual(data[joint]["roll_dot"], 1)
                    self.assertEqual(evidence[side]["after"], self.cmds.xform(side + "_toeTip", q=True, ws=True, t=True))
                if hinge == "Y":
                    legacy = self.reg.evaluate_studio_foot_contract(mesh=mesh)
                    self.assertFalse(legacy["passed"])
                    self.assertIn("l:toe_rotate_z_only", legacy["failures"])
                    self.assertIn("r:stable_ankle_roll", legacy["failures"])
                json.dumps(report, allow_nan=False)

    def test_authored_hinge_rejects_roll_sign_ground_and_channel_changes(self):
        mesh, authored, _ = self.foot_fixture("Y")
        with patch.object(self.reg.joint_placer, "extract_studio_template_joint_axes", return_value=authored):
            self.assertTrue(self.reg.evaluate_template_foot_contract(mesh)["passed"])
            self.cmds.setAttr("l_ankle.jointOrientX", -90)
            self.cmds.setAttr("r_toeTip.translateX", 1)
            self.cmds.setAttr("r_toe.rotateZ", 2)
            report = self.reg.evaluate_template_foot_contract(mesh)
        self.assertFalse(report["passed"])
        self.assertIn("l:ankle_roll", report["failures"])
        self.assertIn("l:toe_roll", report["failures"])
        self.assertIn("l:tip_grounded", report["failures"])
        self.assertIn("r:toe_signed_x", report["failures"])
        self.assertIn("r:toe_hinge_only", report["failures"])

    def test_authored_hinge_checks_live_pivot_and_both_segment_lengths(self):
        mesh, authored, evidence = self.foot_fixture("Y")
        evidence["l"]["pivot"][1] += .05
        evidence["r"]["before"] = (0, 0, 0)
        with patch.object(self.reg.joint_placer, "extract_studio_template_joint_axes", return_value=authored):
            report = self.reg.evaluate_template_foot_contract(mesh, final_toe_ground_rotation=evidence)
            missing = self.reg.evaluate_template_foot_contract(mesh, final_toe_ground_rotation={})
        self.assertFalse(report["passed"])
        self.assertIn("l:pivot_unchanged", report["failures"])
        self.assertIn("r:length_unchanged", report["failures"])
        self.assertIn("l:rotation_grounded", missing["failures"])

    def test_signed_roll_threshold_distinguishes_eleven_and_twelve_degrees(self):
        mesh, authored, _ = self.foot_fixture("Y")
        with patch.object(self.reg.joint_placer, "extract_studio_template_joint_axes", return_value=authored):
            for delta, passed in ((11, True), (12, False)):
                self.cmds.setAttr("l_ankle.jointOrientX", 90 + delta)
                report = self.reg.evaluate_template_foot_contract(mesh)
                self.assertEqual(report["sides"]["l"]["checks"]["ankle_roll"], passed)

    def test_unavailable_authored_diagnostic_cannot_downgrade_legacy_pass(self):
        placer = self.reg.joint_placer
        result = SimpleNamespace(
            root_joint="unused", method="test", requires_review=False, detail_placement_report={},
            outside_joints=[], anatomical_issues=[], template_joint_count=280, reverse_foot_joint_count=12,
        )
        final = {joint: (0, 1, 0) for joint in placer.TEMPLATE_CORE_JOINTS}
        with patch.object(placer, "_capture_studio_joint_positions",
                          return_value={str(i): (i, 0, 0) for i in range(280)}), \
                patch.object(self.reg, "_template_anchor_points", return_value=final), \
                patch.object(self.reg, "evaluate_studio_foot_contract", return_value={"passed": True}), \
                patch.object(self.reg, "evaluate_studio_pelvis_contract", return_value={"passed": True}), \
                patch.object(self.reg, "evaluate_template_foot_contract", side_effect=RuntimeError("missing")):
            report = self.runner._isolated_report(self.cmds, self.reg, "mesh", "ns", result, None)
        self.assertTrue(report["passed"])
        self.assertEqual(report["template_foot_contract"], {"passed": False, "failures": ["missing"]})

    def test_reports_evaluated_detail_pivots_under_root_and_detects_lost_descendants(self):
        c = self.cmds
        root = c.createNode("joint", name="rootJoint")
        detail = c.createNode("joint", name="finger", parent=root)
        c.setAttr(root + ".translate", 4, 5, 6)
        c.setAttr(root + ".rotateY", 90)
        c.setAttr(detail + ".translateX", 2)
        c.createNode("joint", name="unrelated")
        result = SimpleNamespace(
            root_joint=root, method="test", requires_review=False, detail_placement_report={},
            outside_joints=[], anatomical_issues=[], template_joint_count=2, reverse_foot_joint_count=12,
        )
        final = {joint: (0, 1, 0) for joint in self.reg.joint_placer.TEMPLATE_CORE_JOINTS}
        with patch.object(self.reg, "_template_anchor_points", return_value=final), \
                patch.object(self.reg, "evaluate_studio_foot_contract", return_value={"passed": True}), \
                patch.object(self.reg, "evaluate_studio_pelvis_contract", return_value={"passed": True}), \
                patch.object(self.reg, "evaluate_template_foot_contract", return_value={"passed": True}):
            before = self.runner._isolated_report(c, self.reg, "mesh", "", result, None)
            c.delete(detail)
            after = self.runner._isolated_report(c, self.reg, "mesh", "", result, None)
        studio = before["final_studio_positions"]
        self.assertEqual(set(studio), {"rootJoint", "finger"})
        self.assertEqual(studio["rootJoint"], (4, 5, 6))
        for value, expected in zip(studio["finger"], (4, 5, 4)):
            self.assertAlmostEqual(value, expected)
        self.assertNotIn("Read back 1 of 2 studio joints", before["failures"])
        self.assertIn("Read back 1 of 2 studio joints", after["failures"])

    def test_profile_metrics_compare_only_matching_finite_roles(self):
        comparison = self.runner._profile_comparison(
            self.reg.joint_placer.TEMPLATE_CORE_JOINTS,
            {"spine1": [0, .3, .4], "head1": [.25, 1, 0], "l_knee": [0, float("nan"), 0],
             "pelvis": [0, 0, 0], "other": [1, 1, 1]},
            {"spine_01": [0, 0, 0], "head": [0, 1, 0], "l_knee": [0, 0, 0],
             "neck": [0, .7, 0], "other": [1, 1, 1]},
            {"spine_01": .2, "head": .3, "l_knee": .8, "neck": 1.0},
        )
        self.assertEqual(comparison["status"], "scored")
        self.assertEqual(comparison["coverage"], .5)
        self.assertEqual(comparison["supported_roles"], ["head", "spine_01"])
        self.assertEqual(comparison["abstained_roles"], ["l_knee", "neck"])
        self.assertAlmostEqual(comparison["mean_error_over_height"], .375)
        self.assertAlmostEqual(comparison["max_error_over_height"], .5)
        self.assertAlmostEqual(comparison["final_fit_same_roles"]["mean_error_over_height"], .25)
        self.assertAlmostEqual(comparison["final_fit_same_roles"]["max_error_over_height"], .3)
        json.dumps(comparison, allow_nan=False)

    def test_mapped_only_baseline_and_abstention_are_not_zero_error(self):
        core = self.reg.joint_placer.TEMPLATE_CORE_JOINTS
        for labels, error, expected_status in (
            ({}, None, "insufficient_anchors"),
            ({"head": [0, 0, 0]}, None, "abstained"),
            ({"head": [0, 0, 0]}, "missing model", "unavailable"),
        ):
            comparison = self.runner._profile_comparison(core, {}, labels, {}, error)
            self.assertEqual(comparison["status"], expected_status)
            self.assertIsNone(comparison["mean_error_over_height"])
            self.assertIsNone(comparison["max_error_over_height"])
            self.assertEqual(comparison["coverage"], 0.0 if labels else None)
            self.assertNotIn("final_fit_same_roles", comparison)
