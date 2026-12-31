"""Offline contracts plus disposable Maya standalone integration checks.

Run this module with mayapy -m unittest discover -s tests -p test_maya_joint_placement.py
for the Maya checks. No artist scenes are opened or saved.
"""
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from maya_tools.Rigging import joint_placement_ml as ml
from maya_tools.Rigging import joint_placement_topology as topology


class ReferenceTests(unittest.TestCase):
    def test_generated_capture_approval_is_bound_to_saved_pivots_and_scene(self):
        import hashlib
        points = {"neck1": [0, .8, -.03]}
        digest = hashlib.sha256(b'{"neck1":[0,0.8,-0.03]}').hexdigest()
        record = dict(case_id="snapshot", source_type="artist_review", status="approved",
                      source_sha256="a" * 64)
        provenance = dict(autoJointPlacerGenerated=True, snapshot_joint_digest=digest)
        data = dict(record, skeleton={"points": points}, capture_provenance=provenance)
        self.assertFalse(ml.approved_reference(data, record))
        provenance["review"] = dict(source_sha256=record["source_sha256"], snapshot_joint_digest=digest)
        self.assertTrue(ml.approved_reference(data, record))
        self.assertFalse(ml.approved_reference(data, dict(record, source_sha256="b" * 64)))
        points["neck1"][1] += .01
        self.assertFalse(ml.approved_reference(data, record))

    def test_approval_requires_evidence_and_respects_rejection(self):
        data = {"case_id": "sample_approved"}
        self.assertFalse(ml.approved_reference(data))
        self.assertTrue(ml.approved_reference(data, dict(data, status="approved")))
        self.assertFalse(ml.approved_reference(data, {"case_id": "other", "status": "approved"}))
        for status in ("pending", "generated", "experimental", "rejected", "preplacer"):
            self.assertFalse(ml.approved_reference(dict(data, status=status), legacy_capture=True))
            self.assertFalse(ml.approved_reference(
                {"case_id": "sample_" + status, "status": "approved"}
            ))

    def test_winding_and_connectivity(self):
        canonical = topology._canonical_face
        self.assertEqual(canonical([1, 2, 3, 4]), canonical([2, 1, 4, 3]))
        self.assertNotEqual(canonical([1, 2, 3, 4]), canonical([1, 3, 2, 4]))

    def test_depth_frame_preserves_sides_and_abstains_without_foot_evidence(self):
        features = [0.0] * (ml.FEATURES_PER_BIN * ml.PROFILE_BINS)
        features[3:5], features[13:15] = [-0.04, 0.09], [-0.045, -0.005]
        features[38:40] = [-0.051, 0.03]
        features[35:38] = [-0.13, 0.02, 0.18]
        model = ml._fit([{"features": features, "points": {"l_thigh": [0.1, 0.52, -0.02]}}])
        reversed_depth = list(features)
        for n in range(3, len(features), 5):
            reversed_depth[n:n+2] = [-features[n+1], -features[n]]
        aligned, sign = ml._profile_depth_frame(model, reversed_depth)
        self.assertEqual((aligned, sign), (features, -1))
        self.assertEqual(ml._predict_in_input_frame(model, aligned, sign)["l_thigh"],
                         [0.1, 0.52, 0.02])
        self.assertEqual(ml._profile_depth_frame(model, features), (features, 1))
        reversed_depth[3:5] = [0.0, 0.0]
        self.assertEqual(ml._profile_depth_frame(model, reversed_depth)[1], 1)

    def test_profile_only_never_evaluates_vertex_indices(self):
        features = [0.1] * (ml.FEATURES_PER_BIN * ml.PROFILE_BINS)
        region = ml._fit([{"features": features, "points": {"pelvis": [0, .52, 0]}}])
        model = dict(region, active=True, region_models={"spine": region},
                     active_regions={"spine": True}, region_profile_support_limits={"spine": .1},
                     landmark_region_models={"spine": region},
                     landmark_topology_signature={"connectivity_sha256": "same"})
        with patch.object(Path, "read_text", return_value=json.dumps(model)), \
                patch.object(ml, "mesh_profile_features", return_value=features), \
                patch.object(ml, "mesh_topology_signature", side_effect=AssertionError("index lookup")):
            evidence = {}
            self.assertEqual(ml.predict_mesh("shape", allow_indexed=False, diagnostics=evidence),
                             {"pelvis": [0, .52, 0]})
            self.assertEqual(evidence["profile"], ["spine"])
            features[15] = 10
            self.assertFalse(ml.predict_mesh("shape", allow_indexed=False, diagnostics=evidence))
            self.assertEqual(evidence["abstained"]["spine"], "unsupported_profile")

    def test_indexed_predictions_use_only_verified_correspondence(self):
        from maya_tools.Rigging import vertex_correspondence as correspondence

        shape = [0.1] * (ml.FEATURES_PER_BIN * ml.PROFILE_BINS)
        landmarks = [0.1] * 6
        points = {"pelvis": [0, .52, 0]}
        region = ml._fit([{"features": landmarks, "points": points}])
        approved = {"vertex_count": 4, "face_count": 4, "connectivity_sha256": "a" * 64}
        current = dict(approved, connectivity_sha256="b" * 64)
        model = dict(ml._fit([{"features": shape, "points": points}]),
                     active=True, region_models={"spine": region}, active_regions={"spine": False},
                     landmark_region_models={"spine": region}, landmark_active_regions={"spine": True},
                     landmark_region_support_limits={"spine": .1}, landmark_vertex_ids=[0, 2],
                     landmark_topology_signature=approved)
        with patch.object(Path, "read_text", return_value=json.dumps(model)), \
                patch.object(ml, "mesh_profile_features", return_value=shape), \
                patch.object(ml, "mesh_topology_signature", return_value=current), \
                patch.object(ml, "_mesh_landmark_features", return_value=landmarks) as sample, \
                patch.object(correspondence, "mesh_vertex_order",
                             return_value=(approved, [2, 0, 3, 1])) as recover:
            audit = {}
            self.assertEqual(ml.predict_mesh("body", diagnostics=audit), points)
            self.assertTrue(audit["reindexed"])
            sample.assert_called_once_with("body", [2, 3], approved)
            sample.reset_mock()
            recover.return_value = current, None
            self.assertEqual(ml.predict_mesh("body", diagnostics=audit), {})
            self.assertFalse(audit["reindexed"])
            sample.assert_not_called()
            recover.reset_mock()
            self.assertEqual(ml.predict_mesh("body", allow_indexed=False), {})
            recover.assert_not_called()

    def test_profile_without_landmark_models_cannot_emit_fine_face_points(self):
        features = [.1] * (ml.FEATURES_PER_BIN * ml.PROFILE_BINS)
        region = ml._fit([{"features": features, "points": {"l_brow1": [.01, .95, .03]}}],
                         output_names=["l_brow1"])
        model = dict(region, active=True, region_models={"brows": region},
                     active_regions={"brows": True}, region_profile_support_limits={"brows": .1})
        with patch.object(Path, "read_text", return_value=json.dumps(model)), \
                patch.object(ml, "mesh_profile_features", return_value=features):
            evidence = {}
            self.assertEqual(ml.predict_mesh("body", allow_indexed=False, diagnostics=evidence), {})
            self.assertEqual(evidence["abstained"]["brows"], "needs_correspondence")

    def test_invalid_points(self):
        self.assertTrue(ml.finite_point((0, 0.1, -3)))
        for point in ([], None, (1, 2), (0, 0, math.inf), (0, "x", 2), (0, math.nan, 1)):
            self.assertFalse(ml.finite_point(point))

    def test_rejected_case_cannot_overwrite_candidate(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            record = {"case_id": "sample", "status": "approved", "family": "example"}
            registry = directory / "registry.json"
            registry.write_text(json.dumps({"cases": [record]}))
            (directory / "sample.json").write_text(json.dumps(dict(record, status="rejected")))
            output = directory / "model.json"
            output.write_text("unchanged")
            with self.assertRaisesRegex(ValueError, "Unapproved"):
                ml.train_model(directory, registry, output)
            self.assertEqual(output.read_text(), "unchanged")


@unittest.skipUnless(Path(sys.executable).stem.lower() == "mayapy", "requires mayapy")
class StandaloneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import maya.standalone
        # Maya initializes its plug-in search paths in os.environ. Restoring
        # the whole dictionary here would also discard those paths.
        os.environ["MAYA_SKIP_USERSETUP_PY"] = os.environ["TC_MAYA_OFFLINE_BATCH"] = "1"
        maya.standalone.initialize(name="python")
        from maya_tools.Rigging import joint_placer
        cls.placer = joint_placer
        cls.cmds = joint_placer.cmds

    @classmethod
    def tearDownClass(cls):
        import maya.standalone
        maya.standalone.uninitialize()

    def setUp(self):
        self.cmds.file(new=True, force=True)

    def test_symmetric_reindex_is_checked_even_when_fingerprint_is_identical(self):
        from maya_tools.Rigging import vertex_correspondence as vc
        import maya.api.OpenMaya as om
        # Closed asymmetric subdivision with one reflection symmetry.
        points = [(0, 0, 0), (1, 0, 0), (0, 2, 0), (0, 0, 3)]
        faces = [(0, 2, 1), (0, 1, 3), (1, 2, 3), (2, 0, 3)]
        for i in (0, 3, 5, 7, 5, 12):
            face = faces.pop(i)
            points.append(tuple(sum(points[j][k] for j in face) / 3 for k in range(3)))
            faces.extend((face[j - 1], v, len(points) - 1) for j, v in enumerate(face))
        ids = [v for face in faces for v in face]
        counts = [3] * len(faces)
        order = [0, 1, 8, 9, 5, 4, 6, 7, 2, 3]
        signature = topology.connectivity_fingerprint(len(points), counts, ids)
        record = vc.capture_vertex_order(counts, ids, points, signature)
        obj = om.MFnMesh().create([om.MPoint(*points[j]) for j in order],
                                  counts, [order[j] for j in ids])
        mesh = om.MFnDagNode(obj).fullPathName()
        self.assertEqual(ml.mesh_topology_signature(mesh), signature)
        digest = signature["connectivity_sha256"]
        with tempfile.TemporaryDirectory() as folder, patch.object(vc, "ORDER_DIRECTORY", Path(folder)):
            path = Path(folder, digest + ".json")
            path.write_text(json.dumps(record))
            self.assertEqual(vc.mesh_vertex_order(mesh, signature, [digest]), (signature, order))
            path.write_text("{}")
            invalid, recovered = vc.mesh_vertex_order(mesh, signature, [digest])
            self.assertIsNone(invalid["connectivity_sha256"])
            self.assertIsNone(recovered)
            self.assertEqual(ml.mesh_topology_signature(mesh), signature)

    def test_validated_axis_offset_requires_joint_surface_agreement(self):
        from maya_tools.Rigging.placement.reference_meshes import _local_axis_offset
        samples = {str(i): (0., .5, 0.) for i in range(18)}
        ids = list(range(len(samples)))
        def shift(values):
            return _local_axis_offset(ids, samples, [(0., 50. + v, 0.) for v in values],
                                      (0., 0., 0.), 100., 1)
        self.assertAlmostEqual(shift([2.] * 17 + [-10.]), 2.)
        self.assertEqual(shift([2., -2.] * 9), 0.)
        self.assertEqual(shift([14.] * 18), 0.)

    def test_thumb_tip_backtracking_is_rejected_even_inside_mesh(self):
        from maya_tools.Rigging.placement import placement_checks as checks
        c = self.cmds
        mesh = c.polyCube(width=20, height=20, depth=20, ch=False)[0]
        c.select(clear=True)
        root = c.joint(name="origin", p=(0., 0., 0.))
        for i, x in enumerate((1., 2., 3., 2.5), start=1):
            c.joint(name=f"l_thumb_{i:02}", p=(x, 0., 0.))
        with self.assertRaisesRegex(RuntimeError, "l_thumb_terminal_direction"):
            checks.validate_studio_final_joint_placement(
                mesh, root, validate_orientations=True, validate_fingertip_centering=False
            )

    @staticmethod
    def _t_pose_fixture():
        import maya.api.OpenMaya as om

        points = {"spine1": (0, 50, -2), "spine3": (0, 60, 0), "spine5": (0, 69, 0),
                  "spine5_Tip": (0, 75, 0), "neck1": (0, 76, 0), "head1": (0, 90, 1)}
        for side, sign in (("l_", 1), ("r_", -1)):
            for name, x in (("upperarm", 15), ("lowerarm", 35), ("hand", 54)):
                points[side + name] = (sign * x, 75, -3)
            for name, z in zip(("index", "middle", "ring", "pinky"), (1, -1, -5, -7)):
                points[side + name + "_02"] = (sign * 64, 75, z)
            for i, z in enumerate((1, 3, 4, 5), 1):
                points[f"{side}thumb_{i:02d}"] = (sign * (55 + 3 * i), 74 - i, z)

        def section(point, axis):
            x, y, z = point
            taper = abs(abs(x) - 54)
            if axis == "y":
                return (x, 75, z), 2 + taper, True
            return (x, y, -3), 4 + taper, True

        query = MagicMock(tolerance=1e-5)
        query.bounds = {"height": 100, "center": om.MVector(0, 50, 0)}
        query.recenter_axis.side_effect = section
        query.axis_intervals.return_value = [(-10, 5)]
        query.point_inside.return_value = True
        return points, query

    def test_raised_neck_requires_bilateral_support_and_a_contained_chain(self):
        from maya_tools.Rigging.placement.reference_meshes import _raised_neck_targets
        points, query = self._t_pose_fixture()
        fit = _raised_neck_targets(points, query)
        self.assertEqual(set(fit), {"neck1", "neck2", "spine5_Tip", "spine3", "spine5"})
        self.assertLess(75, fit["neck1"][1])
        self.assertLess(fit["spine5_Tip"][1], fit["neck1"][1])
        self.assertEqual(fit["neck1"][2], -3)
        self.assertEqual(fit["spine5_Tip"][2], points["spine1"][2])
        self.assertEqual(fit["neck2"], tuple((a + b) / 2 for a, b in zip(fit["neck1"], points["head1"])))
        for change in (dict(r_hand=(-54, 65, -3)), dict(l_upperarm=(15, 78, -3)),
                       dict(head1=(0, 76, 0)), dict(spine5=(0, 80, 0))):
            self.assertFalse(_raised_neck_targets(dict(points, **change), query))
        query.axis_intervals.return_value = [(-3.01, 6)]
        self.assertFalse(_raised_neck_targets(points, query))
        query.axis_intervals.return_value = [(-10, 5)]
        query.point_inside.side_effect = lambda p: p != fit["neck2"]
        self.assertFalse(_raised_neck_targets(points, query))

    def test_custom_wrist_reseats_parent_without_dragging_authored_children(self):
        import numpy as np
        from maya_tools.Rigging.placement.hand_fit import fit_custom_wrist_sections

        c = self.cmds
        mesh = c.polyCylinder(axis=(1, 0, 0), radius=2, height=16, sx=24, sy=40, ch=False)[0]
        for j in range(c.polyEvaluate(mesh, vertex=True)):
            component = f"{mesh}.vtx[{j}]"
            x, y, z = c.pointPosition(component, world=True)
            factor = float(np.interp(x, [-6., -3., -2.4, 1.], [1.3, .8, .8, 1.45]))
            c.xform(component, ws=True, t=(x, y*factor, z*factor))
        c.select(clear=True)
        c.joint(name="l_lowerarm", p=(-20., 0., 0.))
        hand = c.joint(name="l_hand", p=(0., 0., 0.))
        marker = c.joint(name="l_thumb_01", p=(3., 1., 0.))
        result = fit_custom_wrist_sections(mesh, "")
        self.assertIn("l_hand", result)
        self.assertTrue(-3.2 < c.xform(hand, q=True, ws=True, t=True)[0] < -1.8)
        np.testing.assert_allclose(c.xform(marker, q=True, ws=True, t=True), [3., 1., 0.], atol=1.e-6)
        self.assertFalse(fit_custom_wrist_sections(mesh, ""))

    def test_raised_thumb_uses_supported_wrist_and_retains_distal_reach(self):
        from maya_tools.Rigging.placement.reference_meshes import _raised_thumb_targets
        points, query = self._t_pose_fixture()
        for side, sign in (("l", 1), ("r", -1)):
            root, hinge = side + "_thumb_01", side + "_thumb_02"
            fit = _raised_thumb_targets(points, side, query)
            self.assertEqual(set(fit), {root, hinge})
            self.assertLess(54, sign * fit[root][0])
            self.assertLess(sign * fit[root][0], sign * points[root][0])
            self.assertLess(math.dist(fit[hinge], points[hinge]), math.dist(fit[root], points[root]))
            self.assertFalse(_raised_thumb_targets(dict(points, **fit), side, query))
        for change in (dict(l_index_02=(64, 84, -7)), dict(l_lowerarm=(35, 67, -3)),
                       dict(l_thumb_04=points["l_thumb_02"])):
            self.assertFalse(_raised_thumb_targets(dict(points, **change), "l", query))
        query.axis_intervals.return_value = [(-10, -4), (0, 5)]
        self.assertFalse(_raised_thumb_targets(points, "l", query))
        query.recenter_axis.side_effect = lambda p, axis: (p, 0., False)
        self.assertFalse(_raised_thumb_targets(points, "l", query))

    def test_captured_thumb_requires_a_whole_forward_chain_inside_the_mesh(self):
        from maya_tools.Rigging.placement.reference_meshes import _supported_thumb_chain
        points, query = self._t_pose_fixture()
        for side in ("l", "r"):
            names = _supported_thumb_chain(points, side, query)
            self.assertEqual(len(names), 4)
            missing = points.copy()
            del missing[names[2]]
            self.assertFalse(_supported_thumb_chain(missing, side, query))
            folded = dict(points, **{names[-1]: points[names[1]]})
            self.assertFalse(_supported_thumb_chain(folded, side, query))
        query.point_inside.side_effect = lambda p: p != points["l_thumb_04"]
        self.assertFalse(_supported_thumb_chain(points, "l", query))

    def test_rejected_training_thumb_is_not_reused_without_correspondence(self):
        from maya_tools.Rigging.placement import reference_meshes as refs
        points, query = self._t_pose_fixture()
        surface = {k: p for k, p in points.items() if "thumb_" in k}
        surface.update({role: (0, 0, 0) for role in self.placer.TEMPLATE_CORE_JOINTS.values()})
        del surface["l_thumb_02"]
        support = {"source": "approved_training", "exact_samples": True, "method": "surface"}
        mesh = self.cmds.polyCube()[0]
        for fallback in ({}, {"l_thumb_01": (2, 0, 0)}):
            with patch.object(refs, "solve_topology_reference_points", return_value=(dict(fallback), [])), \
                    patch.object(refs, "_reference_order", return_value=(None, None)), \
                    patch.object(refs, "_surface_reference_points",
                                 return_value=(dict(surface), ["saved"], dict(support))), \
                    patch.object(refs, "_cached_mesh_interior_query", return_value=query):
                evidence = {}
                fit, _ = refs.solve_studio_reference_points(mesh, diagnostics=evidence)
                self.assertEqual(evidence["approved_thumbs"], ["r"])
                self.assertEqual(fit.get("l_thumb_01"), fallback.get("l_thumb_01"))
                self.assertNotIn("l_thumb_03", fit)
                self.assertTrue(all(fit[k] == p for k, p in surface.items() if k.startswith("r_thumb")))

    def test_skull_depth_uses_ear_frame_only_for_supported_outliers(self):
        from maya_tools.Rigging.placement.reference_meshes import _skull_from_ear_bases
        source = dict(l_ear_base=(8, 92, 3), r_ear_base=(-8, 92, 3), head1=(0, 90, 0))
        points = dict(l_ear_base=(5, 46, 7), r_ear_base=(-3, 46, 7),
                      head1=(1, 43, 3), neck1=(1, 39, 4))
        query = MagicMock()
        query.axis_intervals.return_value = [(2, 7)]
        query.point_inside.return_value = True
        expected = dict(head1=(1, 45, 5.5), neck1=(1, 39, 4.5), neck2=(1, 42, 5))
        self.assertEqual(_skull_from_ear_bases(source, points, query), expected)
        for changes in (expected, dict(l_ear_base=None), dict(l_ear_base=(-3, 46, 7)),
                        dict(l_ear_base=(5, 55, 7)), dict(neck1=(1, 47, 4))):
            self.assertEqual(_skull_from_ear_bases(source, dict(points, **changes), query), {})
        for blocked in expected.values():
            query.point_inside.side_effect = lambda p: p != blocked
            self.assertEqual(_skull_from_ear_bases(source, points, query), {})

    def test_preview_and_build_keep_only_verified_spines(self):
        from maya_tools.Rigging.placement import reference_meshes as refs
        points, query = self._t_pose_fixture()
        points.update(refs._raised_neck_targets(points, query))
        self.assertFalse(refs._supported_studio_spine(points, query, {}))
        raised = {"raised_arm_adjustments": ["neck1"]}
        exact = {"surface_support": {"exact_samples": True}}
        for evidence in (raised, exact):
            self.assertEqual(refs._supported_studio_spine(points, query, evidence)["neck1"], points["neck1"])
            inverted = dict(points, spine5_Tip=(0, 80, 0))
            self.assertFalse(refs._supported_studio_spine(inverted, query, evidence))
        query.point_inside.return_value = False
        self.assertFalse(refs._supported_studio_spine(points, query, raised))

    def test_under_eye_fallback_needs_supported_anchors_and_nearby_surface(self):
        from maya_tools.Rigging.placement import reference_meshes as refs
        _, query = self._t_pose_fixture()
        marker = "l_undereye_2"
        anchors = {"l_inner_eyelidTip": (2, 92, 4), "l_outer_eyelidTip": (5, 92, 4)}
        def capture(x):
            point = (x, 91, 4)
            return {"detail_points": {**anchors, marker: point},
                    "topology": {"vertices": {"1": point}, "joint_vertices": {marker: [1]}}}
        cases = [capture(3), capture(4)]
        with patch.object(refs, "_load_reference_placement_corpus", return_value=cases):
            self.assertFalse(refs._under_eye_surface_fallback(anchors, {marker}, query))
            cases.append(capture(3.5))
            fit = refs._under_eye_surface_fallback(anchors, {marker}, query)
            self.assertEqual(fit[marker][:2], (3.5, 91))
            self.assertLess(fit[marker][2], 5.)
            query.axis_intervals.return_value = [(-20, -10)]
            self.assertFalse(refs._under_eye_surface_fallback(anchors, {marker}, query))
            self.assertFalse(refs._under_eye_surface_fallback({}, {marker}, query))

    def test_world_frame_redo_under_rotated_parent_and_offset(self):
        from maya_tools.Rigging.placement.joint_axes import _set_joint_world_matrix
        c = self.cmds
        c.undoInfo(state=True)
        parent = c.joint(name="parent", p=(2, 160, 3))
        child = c.joint(name="child", p=(0, 170, 5))
        c.setAttr(parent + ".rotate", 37, 54, 22)
        offset = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 2, -3, 1, 1]
        c.setAttr(child + ".offsetParentMatrix", *offset, type="matrix")
        read = lambda: c.xform(child, query=True, worldSpace=True, matrix=True)
        before = read()
        goal = before[:]
        goal[12] += 1.5
        _set_joint_world_matrix(child, goal)
        self.assertLess(math.dist(goal, read()), 1.e-7)
        c.undo()
        self.assertLess(math.dist(before, read()), 1.e-7)
        c.redo()
        self.assertLess(math.dist(goal, read()), 1.e-7)

    def test_raised_arm_inset_tracks_deltoid_rotation_only_for_supported_pose(self):
        from maya_tools.Rigging.placement.reference_meshes import _raised_arm_pivot

        labels = {"l_upperarm": (.12, .8, 0.), "l_lowerarm": (.27, .7, 0.)}
        source, target = {}, {}
        for i in range(16):
            u, v = (i % 4 - 1.5) * .01, (i // 4 - 1.5) * .01
            # Rotate the surface through 45 degrees about the arm root.
            source[str(i)] = (.12 + (.05 + u) / math.sqrt(2), .8 + (.05 - u) / math.sqrt(2), v)
            target[i] = (12. + u * 100., 85., v * 100.)
        reference = {"topology": {"vertices": source, "joint_vertices": {"l_upperarm": list(target)}},
                     "detail_points": labels}
        fitted = {"l_clavicle": (3., 80., 0.), "l_lowerarm": (28., 80., 0.),
                  "l_hand": (43., 80., 0.)}
        query = MagicMock()
        query.recenter_axis.side_effect = lambda p, axis: (p, 5., True)
        query.point_inside.return_value = True
        def solve():
            return _raised_arm_pivot(reference, target, 100., "l", fitted, query)
        self.assertLess(math.dist(solve(), (12., 80., 0.)), 1e-6)
        query.point_inside.return_value = False
        self.assertIsNone(solve())
        query.point_inside.return_value = True
        fitted["l_hand"] = (43., 70., 0.)
        self.assertIsNone(solve())
        fitted["l_hand"] = (43., 80., 0.)
        labels["l_lowerarm"] = (.27, .8, 0.)
        self.assertIsNone(solve())
        labels["l_lowerarm"] = (.27, .7, 0.)
        target.update({i: (12. + i, 85., 0.) for i in range(16)})
        self.assertIsNone(solve())

    def test_detached_hand_uses_forearm_rotation_and_preserves_supported_side(self):
        from maya_tools.Rigging.placement.reference_landmarks import _align_displaced_digits

        bounds = {"min": (-6, -12, -5), "max": (6, 12, 5), "height": 24}
        source = {"l_lowerarm": (4, 5, 0), "l_hand": (8, 5, 0), "l_index_01": (9, 5, 1),
                  "l_index_02": (10, 5, 1), "r_lowerarm": (-2, 5, 0), "r_hand": (-4, 5, 0),
                  "r_index_01": (-5, 5, 0), "l_eye": (1, 9, 0)}
        pose = {"l_lowerarm": (4, 4, 1), "l_hand": (4, 0, 1),
                "r_lowerarm": (-4, 4, 1), "r_hand": (-4, 0, 1)}
        result = _align_displaced_digits(source, pose, bounds)
        self.assertLess(math.dist(result["l_index_01"], (4, -1, 2)), 1e-6)
        self.assertAlmostEqual(math.dist(result["l_index_01"], result["l_index_02"]), 1)
        self.assertEqual(source["l_index_01"], (9, 5, 1))
        for role in ("l_hand", "r_index_01", "l_eye"):
            self.assertEqual(result[role], source[role])
        self.assertEqual(_align_displaced_digits(source, {}, bounds), source)

    def test_unmapped_flat_body_rejected_before_template_import(self):
        mesh = self.cmds.polyCube(width=6, height=2, depth=10)[0]
        with self.assertRaisesRegex(ValueError, "requires a Y-up character mesh"):
            self.placer.build_basic_biped_skeleton(mesh, solver="production", joint_map={})
        self.assertFalse(self.cmds.ls(type="joint"))

    def test_toe_section_respects_facing_and_rejects_reversed_digits(self):
        from maya_tools.Rigging.placement.body_fit import _supported_toe_terminal
        from maya_tools.Rigging.placement.mesh_sections import MeshInteriorQuery

        query = MeshInteriorQuery(self.cmds.polyCube(width=2, height=4, depth=6)[0])
        for sign in (-1, 1):
            ankle, ball = (0.2, 1, 0), (0.2, -1.7, sign)
            tip = (0.2, -3, sign * 6)
            target = _supported_toe_terminal(query, ankle, ball, tip)
            self.assertTrue(2.9 < sign * target[2] < 3)
            self.assertTrue(query.point_inside(target))
            reversed_tip = (0.2, -3, -sign * 6)
            self.assertEqual(_supported_toe_terminal(query, ankle, ball, reversed_tip), reversed_tip)

    def test_terminal_stops_at_first_exit_of_parent_volume(self):
        from maya_tools.Rigging.placement.body_fit import _supported_terminal
        from maya_tools.Rigging.placement.mesh_sections import MeshInteriorQuery

        base = self.cmds.polyCube(width=2, height=8, depth=2)[0]
        other = self.cmds.polyCube()[0]
        self.cmds.move(0, 0, 2, other)
        mesh = self.cmds.polyUnite(base, other, constructionHistory=False)[0]
        query = MeshInteriorQuery(mesh)
        tip = (0.1, 0.2, 2.6)
        corrected = _supported_terminal(query, (0.1, 0.2, 0.0), tip)
        self.assertTrue(query.point_inside(corrected))
        self.assertTrue(0.95 < corrected[2] < 1.0)
        self.assertEqual(_supported_terminal(query, (0, 0, 1.3), tip), tip)
        self.assertEqual(_supported_terminal(query, (0, 0, 0), (0, 0, 0)), (0, 0, 0))

    def test_nested_namespace_and_manual_scope(self):
        c = self.cmds
        c.namespace(add="asset")
        c.namespace(add="asset:rig")
        root = c.joint(name="asset:rig:origin")
        for finger, count in (("thumb", 4), ("ring", 5)):
            c.select(root)
            for index in range(1, count + 1):
                c.joint(name=f"asset:rig:l_{finger}_{index:02d}")
        c.select(root)
        c.joint(name="asset:rig:l_brow1")
        manual = c.joint(name="asset:rig:widget")
        c.select(clear=True)
        outsider = c.joint(name="widget")
        p = self.placer
        body, face, source = p.resolve_placement_mapping(root_joint=root)
        self.assertEqual(source, "setup_hik")
        self.assertTrue(face["LeftBrow"]["joints"][0].startswith("|asset:rig:origin|"))
        for slot, tail in (("LeftHandThumb4", "thumb_04"), ("LeftHandRing1", "ring_02"),
                           ("LeftInHandRing", "ring_01")):
            self.assertTrue(p._mapped_joint(body, slot).endswith(tail))
        body, _, _ = p.resolve_placement_mapping({"Reference": root, "Head": "widget"})
        self.assertEqual(p._mapped_joint(body, "Head"), c.ls(manual, long=True)[0])
        self.assertIn("Hips", p.mapped_hierarchy_missing_slots(body))
        with self.assertRaisesRegex(RuntimeError, "Head"):
            p.resolve_placement_mapping({"Reference": root, "Head": "|" + outsider})

    def test_stale_assignment_does_not_fall_through_to_another_character(self):
        c = self.cmds
        root = c.joint(name="hero")
        head = c.joint(name="head")
        p = self.placer
        body, face, _ = p.resolve_placement_mapping({"Reference": root, "Head": head})
        c.rename(head, "renamed")
        with self.assertRaisesRegex(RuntimeError, "Head"):
            p.resolve_placement_mapping(body, face)
        with self.assertRaisesRegex(RuntimeError, "missing skeleton root"):
            p.setup_hik.create_rig_mapping("missing")
        with self.assertRaisesRegex(RuntimeError, "exact"):
            p.setup_hik.create_rig_mapping("her*")

    def test_origin_is_rig_space_and_preserves_anatomy(self):
        c = self.cmds
        root = c.joint(name="origin", p=(0, 1, -7))
        hip = c.joint(name="pelvis", p=(0, 80, 2))
        child = c.joint(name="l_thigh", p=(6, 79, 3))
        before = [c.xform(n, q=True, ws=True, m=True) for n in (hip, child)]
        self.placer.zero_origin_translation_preserving_children(root)
        self.assertEqual(tuple(c.xform(root, q=True, ws=True, t=True)), (0, 0, 0))
        for node, matrix in zip((hip, child), before):
            self.assertLess(math.dist(matrix, c.xform(node, q=True, ws=True, m=True)), 1e-6)

    def test_duplicate_leaf_requires_path(self):
        c = self.cmds
        root = c.joint(name="origin")
        for name in ("first", "second"):
            c.select(root)
            c.joint(name=name)
            c.joint(name="socket")
        resolve = self.placer.resolve_placement_mapping
        with self.assertRaisesRegex(RuntimeError, "ambiguous"):
            resolve({"Reference": root, "Head": "socket"})
        path = "|origin|second|socket"
        body, _, _ = resolve({"Reference": root, "Head": path})
        self.assertEqual(self.placer._mapped_joint(body, "Head"), path)

    def test_selected_assignment_aliases_and_descendants(self):
        c, p = self.cmds, self.placer
        c.undoInfo(state=True)
        mesh = c.polyCube()[0]
        c.select(clear=True)
        c.namespace(add="hero")
        root = c.joint(name="hero:origin")
        wrist = c.joint(name="hero:socket", p=(2, 4, 3))
        digit = c.joint(name="hero:digit", p=(3, 4, 3))
        child = c.joint(name="hero:tip", p=(4, 4, 3))
        c.select(clear=True)
        other = c.joint(name="socket", p=(10, 12, 1))
        body = {"Reference": root, "LeftHand": wrist, "LeftHandIndex1": digit}
        before = {n: c.xform(n, q=True, ws=True, m=True) for n in (root, wrist, digit, child, other)}
        goal = (2.5, 3.7, 3.1)
        with patch.object(p, "preview_biped_joint_placement") as preview:
            preview.return_value.points = {"l_hand": goal}
            for token in ("LeftHand", "l_hand", "socket", wrist, c.ls(wrist, long=True)[0]):
                result = p.fit_selected_mapped_joints(mesh, body, [token])
                self.assertEqual(result["placed"], {"l_hand": goal})
                self.assertLess(result["diagnostics"]["l_hand"]["drift"], 1e-6)
                self.assertLess(math.dist(c.xform(wrist, q=True, ws=True, t=True), goal), 1e-6)
                for node in (root, digit, child, other):
                    self.assertLess(math.dist(before[node], c.xform(node, q=True, ws=True, m=True)), 1e-6)
            with self.assertRaisesRegex(RuntimeError, "selection"):
                p.fit_selected_mapped_joints(mesh, body, ["|socket"])
            with self.assertRaisesRegex(RuntimeError, "selection"):
                p.fit_selected_mapped_joints(mesh, body, ["*igit"])
            with patch.object(p, "solve_studio_reference_points", return_value=({"l_index_02": goal}, [])), \
                    patch.object(p, "solve_reference_detail_points", return_value=({}, [])), \
                    patch.object(p, "solve_reference_internal_head_points", return_value=({}, [])):
                result = p.fit_selected_mapped_joints(mesh, body, ["LeftHandIndex1"])
                self.assertEqual(result["placed"], {"l_index_02": goal})

    def test_role_resolution_protects_other_skeleton_and_partial_brow(self):
        p, c = self.placer, self.cmds
        root = c.joint(name="active")
        renamed = c.joint(name="hinge")
        brow = c.joint(name="arc")
        c.select(clear=True)
        c.joint(name="l_knee")
        c.joint(name="r_knee")
        body = {"Reference": root, "LeftLeg": renamed}
        face = {"LeftBrow": {"joints": [brow]}}

        @p._placement_operation
        def check():
            resolved, face_map, _ = p.resolve_placement_mapping(body, face)
            bound = p._bind_studio_roles(resolved, "", face_map)
            self.assertEqual(p._find_template_joint("l_knee"), c.ls(renamed, long=True)[0])
            self.assertIsNone(p._find_template_joint("r_knee"))
            self.assertEqual(bound[c.ls(brow, long=True)[0]], "l_brow1")
        check()
        with self.assertRaisesRegex(RuntimeError, "LeftEye"):
            p.resolve_placement_mapping(body, {"LeftEye": {"joint": "|l_knee"}})
        with self.assertRaisesRegex(RuntimeError, "LeftLeg|RightLeg"):
            p.resolve_placement_mapping(dict(body, RightLeg=renamed))

    def test_signed_aim_preserves_duplicate_leaf_and_dof(self):
        c, p = self.cmds, self.placer
        decoy = c.joint(name="tip")
        c.select(clear=True)
        parent = c.joint(name="arm")
        c.createNode("joint", name="tip", parent=parent)
        child = "|arm|tip"
        c.setAttr(child + ".translate", 2, 1, 3)
        c.setAttr(child + ".jointOrientZ", 5.9)
        c.joint(parent, edit=True, degreeOfFreedom="z")
        matrices = {n: c.xform(n, q=True, ws=True, m=True) for n in ("|" + decoy, child)}
        p._orient_joint_x_to_child(parent, child, aim_sign=-1)
        self.assertEqual(c.joint(parent, q=True, degreeOfFreedom=True), "z")
        for node, matrix in matrices.items():
            self.assertTrue(c.objExists(node), node)
            self.assertLess(math.dist(matrix, c.xform(node, q=True, ws=True, m=True)), 1e-6)
        self.assertAlmostEqual(c.getAttr(child + ".jointOrientZ"), 5.9)
        self.assertAlmostEqual(c.getAttr(child + ".translateX"), -math.sqrt(14))
        c.setAttr(child + ".translate", 0, 0, 0)
        p._orient_joint_x_to_child(parent, child)
        self.assertEqual(c.joint(parent, q=True, degreeOfFreedom=True), "z")

    def test_mapped_bundled_bipeds_are_stable_and_match_readback(self):
        """Fit a renamed duplicate and verify the imported skinned control stays intact."""
        c, p = self.cmds, self.placer
        c.loadPlugin("fbxmaya", quiet=True)
        assets = Path(p.__file__).parent / "joint_placement_regression_cases" / "assets"
        for asset in ("Superhero_Female_FullBody.fbx", "Superhero_Male_FullBody.fbx"):
            with self.subTest(asset=asset):
                c.file(new=True, force=True)
                c.file((assets / "quaternius_universal_base" / asset).as_posix(),
                       i=True, type="FBX", executeScriptNodes=False)
                shape = max(c.ls(type="mesh", noIntermediate=True, long=True),
                            key=lambda n: c.polyEvaluate(n, vertex=True))
                mesh = c.listRelatives(shape, parent=True, fullPath=True)[0]
                joints = c.ls(type="joint", long=True)
                root = min(joints, key=lambda n: n.count("|"))
                body, _ = p.setup_hik.create_rig_mapping(root)
                for slot, side in (("LeftToeBase", "l"), ("RightToeBase", "r")):
                    self.assertTrue(body[slot]["joint"].endswith("|ball_" + side))
                self.assertFalse(p.mapped_hierarchy_missing_slots(body))
                pairs = {}

                def pair_nodes(old, new):
                    pairs[old] = c.ls(new, long=True)[0]
                    children = dict(children=True, fullPath=True, type="joint")
                    for a, b in zip(c.listRelatives(old, **children) or [],
                                    c.listRelatives(new, **children) or []):
                        pair_nodes(a, b)

                pair_nodes(root, c.duplicate(root, renameChildren=True, returnRootsOnly=True)[0])
                self.assertEqual(set(pairs), set(joints))
                mapping = {k: dict(v, joint=pairs.get(v["joint"], "")) for k, v in body.items()}

                def pose(nodes):
                    return {n: c.xform(n, q=True, ws=True, m=True) for n in nodes}

                before = pose(joints)
                initial_fit = None
                for _ in range(2):
                    stages = []
                    with patch.object(p, "FIT_PROGRESS_CALLBACK", lambda percent, label: stages.append(percent)):
                        result = p.build_basic_biped_skeleton(
                            mesh, joint_map=mapping, face_joint_map={}, template_path=""
                        )
                    self.assertEqual(stages, sorted(stages))
                    self.assertGreaterEqual(len([v for v in stages if 25 < v < 94]), 6)
                    self.assertFalse(result.requires_review, (result.outside_joints, result.anatomical_issues))
                    self.assertEqual(result.template_joint_count, len(joints))
                    self.assertEqual(before, pose(joints))
                    observed = pose(pairs.values())
                    for role, joint in p.mapped_anatomical_joints(mapping).items():
                        self.assertLess(math.dist(observed[joint][12:15], result.points[role]), 1e-6)
                        trace = result.detail_placement_report["anchor_stages"][role]
                        reading = result.detail_placement_report["final_readback"]["joints"][role]
                        self.assertEqual(len(trace["initial_local"]), 16)
                        self.assertEqual(len(trace["initial_world"]), 16)
                        self.assertEqual(reading["final_world"], observed[joint])
                        self.assertAlmostEqual(reading["accepted_delta"],
                                               math.dist(trace["accepted"], observed[joint][12:15]))
                        self.assertFalse(reading["outside"])
                    self.assertEqual(len(result.detail_placement_report["mapped_digit_orientation"]
                                         ["mesh_tip_centering_final_offsets"]), 10)
                    if initial_fit:
                        self.assertLess(max(math.dist(mat, observed[n])
                                            for n, mat in initial_fit.items()), 1e-6)
                    initial_fit = observed

    def test_refit_preserves_only_unassigned_spine_leaf_positions(self):
        c, p = self.cmds, self.placer
        root = c.createNode("joint", name="origin")
        spine = c.createNode("joint", name="spine3", parent=root)
        pin = c.createNode("joint", name="chestPin", parent=spine)
        c.setAttr(pin + ".translate", 2, 4, 1)
        branch = c.createNode("joint", name="bridge", parent=spine)
        c.createNode("joint", name="tip", parent=branch)
        c.createNode("joint", name="measured", parent=spine)
        c.createNode("joint", name="outside", parent=root)
        joints = p._studio_joint_keys(root)
        retained = p._untargeted_spine_leaves(joints, {"measured": (0, 1, 2)})
        self.assertEqual(retained, {"chestPin": (2, 4, 1)})
        for depth in (-4, 0, -4, 0):
            p._restore_studio_joint_world_positions(root, dict(retained, spine3=(0, 0, depth)))
            self.assertEqual(c.xform(pin, q=True, ws=True, t=True), [2, 4, 1])

    def test_bound_studio_refit_is_rejected_before_writes(self):
        from maya_tools.Rigging.placement.skeleton_layout import HIGH_RES_TEMPLATE_SIGNATURE
        c, p = self.cmds, self.placer
        mesh = c.polyCube()[0]
        root = c.createNode("joint", name="origin")
        for role in (*p.TEMPLATE_CORE_JOINTS.values(), *HIGH_RES_TEMPLATE_SIGNATURE):
            if role != root:
                c.createNode("joint", name=role, parent=root)
        self.assertTrue(p.is_studio_template_skeleton(root))
        # A bound root does not disqualify an independent unweighted leaf.
        skin = c.skinCluster(root, mesh, toSelectedBones=True)[0]
        goal = (0, .25, 0)
        with patch.object(p, "solve_studio_reference_points", return_value=({"pelvis": goal}, ["rig"])), \
                patch.object(p, "preview_biped_joint_placement") as preview:
            result = p.fit_selected_mapped_joints(mesh, {"Reference": root}, ["pelvis"], face_joint_map={})
            self.assertEqual(result["placed"], {"pelvis": goal})
            preview.assert_not_called()
        with patch.object(p, "solve_studio_reference_points", return_value=({}, [])), \
                patch.object(p, "preview_biped_joint_placement") as preview:
            preview.return_value.points = {"pelvis": (0, .2, 0)}
            p.fit_selected_mapped_joints(mesh, {"Reference": root}, ["pelvis"], face_joint_map={})
            self.assertEqual(preview.call_args.kwargs["joint_map"].root, "|origin")
        original = c.xform(root, q=True, ws=True, m=True)
        unrelated = c.createNode("joint", name="other")
        p._require_unbound_studio_joints([unrelated])
        with self.assertRaisesRegex(RuntimeError, "unskinned studio"):
            p.fit_selected_mapped_joints(mesh, {"Reference": root}, [root], face_joint_map={})
        with self.assertRaisesRegex(RuntimeError, "unskinned studio"):
            p.fit_studio_template_skeleton({}, mesh=mesh)
        self.assertTrue(c.objExists(skin))
        self.assertEqual(c.xform(root, q=True, ws=True, m=True), original)

    def _low_transfer_fixture(self, scale=1.0, joined=False):
        from maya_tools.Rigging.placement.mesh_sections import MeshInteriorQuery
        c = self.cmds
        # Independent block model with separate leg sockets and shoulder caps.
        def p(x, y, z=0):
            return (3 + scale * x, -7 + scale * y, 2 + scale * z)

        def box(x, y, w, h):
            part = c.polyCube(w=scale * w, h=scale * h, d=scale * 8, ch=False)[0]
            c.xform(part, ws=True, t=p(x, y))
            return part

        parts = [box(0, 70, 14, 60)]
        if joined:
            parts.append(box(0, 20, 14, 40))
        points = {"pelvis": p(0, 45), "hipswing": p(0, 45), "spine1": p(0, 51)}
        for side, sign in (("l_", 1), ("r_", -1)):
            parts.append(box(11 * sign, 76, 6, 12))
            if not joined:
                parts.append(box(4 * sign, 20, 5, 40))
            for name, x, y in (("clavicle", 2, 81), ("upperarm", 11, 76),
                               ("lowerarm", 24, 68), ("thigh", 4, 45),
                               ("knee", 4, 27), ("ankle", 4, 5)):
                points[side + name] = p(x * sign, y)
        mesh = c.polyUnite(*parts, ch=False)[0]
        return mesh, points, MeshInteriorQuery(mesh)

    def test_low_transferred_pivots_match_sections_at_two_scales(self):
        from maya_tools.Rigging.placement import reference_meshes as refs
        for scale in (0.5, 3.0):
            _, points, query = self._low_transfer_fixture(scale)
            shoulders = refs._deltoid_height_targets(points, query)
            hips = refs._pelvic_height_targets(points, query)
            self.assertEqual(set(shoulders), {"l_upperarm", "r_upperarm"})
            self.assertEqual(set(hips), {"l_thigh", "r_thigh", "hipswing", "pelvis"})
            self.assertEqual(hips["hipswing"], hips["pelvis"])
            for name, target in {**shoulders, **hips}.items():
                self.assertEqual(target[::2], points[name][::2])
                self.assertTrue(query.point_inside(target))
                lift = (target[1] - points[name][1]) / scale
                self.assertAlmostEqual(lift, 2.15 if name in shoulders else 2.24, places=4)
            fitted = {**points, **shoulders, **hips}
            self.assertFalse(refs._deltoid_height_targets(fitted, query))
            self.assertFalse(refs._pelvic_height_targets(fitted, query))

    def test_transfer_abstains_on_ambiguous_or_inconsistent_geometry(self):
        from maya_tools.Rigging.placement import reference_meshes as refs
        _, points, query = self._low_transfer_fixture(joined=True)
        self.assertFalse(refs._pelvic_height_targets(points, query))
        _, points, query = self._low_transfer_fixture()
        self.assertFalse(refs._pelvic_height_targets(dict(points, r_knee=(-1, 20, 14)), query))
        self.assertFalse(refs._pelvic_height_targets(dict(points, spine1=points["pelvis"]), query))
        # One horizontal arm and one unsupported shoulder. Neither should lift.
        points["l_lowerarm"] = (27, 69, 2)
        points["r_upperarm"] = (-8, 69, 20)
        self.assertFalse(refs._deltoid_height_targets(points, query))

    def test_exact_capture_keeps_authored_heights_even_with_indexed_donor(self):
        from maya_tools.Rigging.placement import reference_meshes as refs
        mesh, points, query = self._low_transfer_fixture()
        capture = dict.fromkeys(refs.TEMPLATE_CORE_JOINTS.values(), (0, 0, 0))
        capture.update(points)
        support = {"method": "surface", "source": "studio", "exact_samples": True}
        donor = dict(points, pelvis=(3, 35, 2), hipswing=(3, 35, 2))
        with patch.object(refs, "solve_topology_reference_points", return_value=(donor, ["other"])), \
                patch.object(refs, "_reference_order", return_value=(None, None)), \
                patch.object(refs, "_surface_reference_points", return_value=(capture, ["saved"], support)), \
                patch.object(refs, "_cached_mesh_interior_query", return_value=query):
            evidence = {}
            result, _ = refs.solve_studio_reference_points(mesh, diagnostics=evidence)
        self.assertTrue(evidence["surface_support"]["exact_samples"])
        self.assertNotIn("height_adjustments", evidence)
        for name, point in points.items():
            self.assertEqual(result[name], point)

    def test_brow_patch_requires_consistent_evidence_at_every_joint(self):
        from maya_tools.Rigging.placement import reference_meshes as ref

        signature = {"connectivity_sha256": "graph", "vertex_count": 120, "face_count": 99}
        labels, patches, samples = {}, {}, {}
        for side, sign in (("l", 1), ("r", -1)):
            for i in range(1, 6):
                role = f"{side}_brow{i}"
                labels[role] = (sign * i * .005, .94, .04)
                ids = patches[role] = list(range(len(samples), len(samples) + 12))
                for n, index in enumerate(ids):
                    samples[str(index)] = (sign * i * .005, .94 + .0002 * n, .04)
        row = {"case_id": "capture", "detail_points": labels,
               "topology": dict(signature, joint_vertices=patches, vertices=samples)}
        target = {int(i): (20 + x * 150, 1 + y * 150, z * 150) for i, (x, y, z) in samples.items()}
        with patch.object(ref, "_reference_order", return_value=(signature, None)), \
                patch.object(ref, "_reference_vertices", return_value=target), \
                patch.object(ref, "_load_reference_placement_corpus", return_value=[row]) as corpus:
            case, arc = ref._matching_brow_patch("actor")
            self.assertEqual(case, "capture")
            self.assertLess(math.dist(arc["r_brow5"], (16.25, 142, 6)), 1.e-6)
            corpus.return_value = [row, dict(row, case_id="ambiguous")]
            self.assertIsNone(ref._matching_brow_patch("actor"))
            corpus.return_value = [row]
            for i in patches["l_brow1"][:6]:
                x, y, z = target[i]
                target[i] = (x, y + .01, z)
            self.assertIsNone(ref._matching_brow_patch("actor"))
            signature["connectivity_sha256"] = "unrelated"
            self.assertIsNone(ref._matching_brow_patch("actor"))

    def test_surface_match_ignores_vertex_ids_and_rejects_different_surface(self):
        from maya_tools.Rigging.placement import reference_meshes as references
        import maya.api.OpenMaya as om
        c, p = self.cmds, self.placer
        mesh = c.polySphere(radius=1, sx=20, sy=16, ch=False)[0]
        verts = om.MFnMesh(p._mesh_dag_path(mesh)).getPoints(om.MSpace.kWorld)
        samples = {str(90000 + i): [v.x / 2, (v.y + 1) / 2, v.z / 2] for i, v in enumerate(verts)}
        labels = {name: (0, .5, 0) for name in p.TEMPLATE_CORE_JOINTS.values()}
        labels["l_ankle"] = (.07, .06, -.02)
        labels.update({f"l_brow{i}": (i * .03, .75, .36) for i in range(1, 6)})
        data = {"case_id": "surface", "detail_points": labels, "selection_priority": 0,
                "width_over_height": 1, "depth_over_height": 1,
                "topology": {"vertices": samples, "joint_vertices": {
                    name: list(samples)[:20] for name in labels}}}
        c.polyTriangulate(mesh, ch=False)
        c.setAttr(mesh + ".translate", 4, 8, -4)
        c.setAttr(mesh + ".scale", 5, 5, 5)
        other = c.polyCube(w=10, h=10, d=10, ch=False)[0]
        with patch.object(references, "_rank_reference_entries", return_value=[(0, data)]):
            self.assertFalse(p.solve_topology_reference_points(mesh)[0])
            evidence = {}
            points, cases = p.solve_studio_reference_points(mesh, diagnostics=evidence)
            self.assertEqual(cases, ["surface"])
            self.assertNotIn("l_brow1", points)
            self.assertLess(math.dist(evidence["approved_brows"]["l_brow1"], (4.3, 10.5, -.4)), 1.e-5)
            labels["l_brow3"], labels["l_brow4"] = labels["l_brow4"], labels["l_brow3"]
            self.assertNotIn("approved_brows", references._surface_reference_points(mesh)[2])
            labels["l_brow3"], labels["l_brow4"] = labels["l_brow4"], labels["l_brow3"]
            self.assertLess(math.dist(points["l_ankle"], (4.7, 3.6, -4.2)), 1e-5)
            self.assertFalse(p.solve_studio_reference_points(other)[0])
            indexed = {"l_ankle": (0, 0, 0), "l_eye": (0, 1, 2)}
            with patch.object(references, "solve_topology_reference_points",
                              side_effect=lambda mesh: (dict(indexed), ["indexed"])):
                same, _ = references.solve_studio_reference_points(mesh)
                self.assertEqual(same["l_eye"], indexed["l_eye"])
                self.assertEqual(same["l_ankle"], points["l_ankle"])
                different, _ = references.solve_studio_reference_points(other)
                self.assertEqual(different, indexed)
            # A registered training pose must match every measured sample.
            # Even one outlier below the approximate studio threshold blocks it.
            with patch.object(references, "_rank_reference_entries", return_value=[]), \
                    patch.object(references, "_load_reference_placement_corpus", return_value=[data]):
                exact, _, evidence = references._surface_reference_points(mesh)
                self.assertTrue(evidence["exact_samples"])
                self.assertEqual(evidence["source"], "approved_training")
                self.assertLess(math.dist(exact["l_ankle"], (4.7, 3.6, -4.2)), 1e-5)
                key = max(samples, key=lambda i: samples[i][1])
                samples[key][1] += .0005
                self.assertFalse(references._surface_reference_points(mesh)[0])
            self.assertNotIn("approved_brows", references._surface_reference_points(mesh)[2])
            data["topology"]["vertices"] = dict(list(samples.items())[:12])
            self.assertFalse(p.solve_studio_reference_points(mesh)[0])

    def test_profile_owns_arrays_and_samples_the_evaluated_shape(self):
        import maya.api.OpenMaya as om
        c, p = self.cmds, self.placer
        mesh = c.polyCube(width=24, height=32, depth=12, ch=False)[0]
        bind = c.listRelatives(mesh, shapes=True)[0]
        c.setAttr(bind + ".intermediateObject", True)
        body = c.polySphere(sx=40, sy=32, ch=False)[0]
        c.parent(c.listRelatives(body, shapes=True)[0], mesh, shape=True, relative=True)
        dag = p._mesh_dag_path(mesh)
        self.assertFalse(c.getAttr(dag.fullPathName() + ".intermediateObject"))
        points = om.MFnMesh(dag).getPoints(om.MSpace.kWorld)
        expected = ml._mesh_profile_features(points, (-1, -1, -1, 1, 1, 1), 2)
        for _ in range(3):
            actual = ml.mesh_profile_features(mesh)
            self.assertLess(max(abs(a-b) for a, b in zip(expected, actual)), 1e-5)
        query = p._cached_mesh_interior_query(mesh)
        hits = query._ray_hits((-2, .05, .02), om.MFloatVector(1, 0, 0), 4)
        self.assertIsInstance(hits, om.MFloatPointArray)
        self.assertEqual(len(hits), 2)
        self.assertLess(hits[0].x, -.95)

    def test_same_counts_do_not_establish_connectivity(self):
        c = self.cmds
        mesh = c.polyCube()[0]
        p = self.placer
        signature = topology.mesh_topology_fingerprint(mesh)
        self.assertTrue(p._topology_reference_matches_mesh(mesh, {"topology": signature}))
        other = dict(signature, connectivity_sha256="different")
        self.assertFalse(p._topology_reference_matches_mesh(mesh, {"topology": other}))
        before = p._placement_mesh_signature(mesh)
        with patch("maya_tools.Rigging.placement.reference_meshes._mesh_topology_for_current_fit",
                   return_value=dict(signature, connectivity_sha256="ff" * 32)):
            self.assertNotEqual(before, p._placement_mesh_signature(mesh))
        second = c.polyCube()[0]
        child = c.listRelatives(second, shapes=True)[0]
        extra = c.parent(child, mesh, shape=True, relative=True)[0]
        before = p._placement_mesh_signature(mesh)
        c.move(0, 1, 0, extra + ".vtx[0]", relative=True)
        self.assertNotEqual(before, p._placement_mesh_signature(mesh))

    def test_half_turn_roundoff(self):
        wrap = self.placer._bounded_degrees
        self.assertEqual(wrap(180 - 1e-11), wrap(-180 + 1e-11))
        self.assertAlmostEqual(wrap(179.99), 179.99)
        self.assertAlmostEqual(wrap(-179.99), -179.99)

    def test_orientation_preserves_descendant_matrices(self):
        c = self.cmds
        root = c.joint(name="origin")
        brow = c.joint(name="l_brow1", relative=True, p=(1, 2, 3))
        c.setAttr(brow + ".jointOrientZ", 5.9)
        c.setAttr(brow + ".rotateAxisY", 7.0)
        child = c.joint(name="l_brow2", relative=True, p=(1, 0, 0))
        before = [c.xform(n, q=True, ws=True, m=True) for n in (brow, child)]
        self.placer.move_all_studio_joint_orientation_to_rotate(root)
        for node, matrix in zip((brow, child), before):
            self.assertLess(math.dist(matrix, c.xform(node, q=True, ws=True, m=True)), 1e-6)
            for attr in (".jointOrient", ".rotateAxis"):
                self.assertLess(max(map(abs, c.getAttr(node + attr)[0])), 1e-6)

    def test_grounding_keeps_length_and_rejects_unreachable_plane(self):
        c = self.cmds
        ankle = c.joint(name="l_ankle")
        c.setAttr(ankle + ".rotateX", 90)
        toe = c.joint(name="l_toe", p=(0, 1, 0))
        tip = c.joint(name="l_toeTip", relative=True, p=(2, 0, 0))
        ground = self.placer.ground_studio_toe_tips_by_rotation
        report = ground()["l"]
        self.assertIn("rotateY", report)
        self.assertAlmostEqual(report["after"][1], 0.0)
        self.assertAlmostEqual(math.dist(report["pivot"], report["after"]), 2.0)
        rotation = c.getAttr(toe + ".rotate")
        self.assertEqual(ground(ground_y=50)["l"]["status"], "rejected")
        self.assertEqual(c.getAttr(toe + ".rotate"), rotation)
        self.assertEqual(c.getAttr(tip + ".translateX"), 2)

    def test_t_pose_only_snaps_helpers_for_the_mapped_character(self):
        c, p = self.cmds, self.placer
        rigs = {}
        for ns, x in (("hero", 3), ("extra", 15)):
            c.namespace(add=ns)
            c.select(clear=True)
            root = c.joint(name=ns + ":origin")
            pelvis = c.joint(name=ns + ":pelvis", p=(x, 6, 0))
            ankle = c.joint(name=ns + ":l_ankle", p=(x, 1, 0))
            c.joint(name=ns + ":l_toe", p=(x, 0.5, 1))
            c.joint(name=ns + ":l_toeTip", p=(x, 0, 2))
            c.select(clear=True)
            for name, z in (("heel", -1), ("toeTip", 2), ("toe", 1), ("ankle", 0)):
                helper = c.joint(name=ns + ":l_" + name + "_RFL", p=(0, 0, z))
            rigs[ns] = (root, pelvis, ankle, helper)
        root, pelvis, ankle, helper = rigs["hero"]
        other = rigs["extra"][-1]
        before = c.xform(other, q=True, ws=True, m=True)
        mapping = {"Reference": root, "Hips": pelvis}
        with patch.object(p.setup_hik, "_matches_t_pose_snapshot", return_value=True):
            report = p.setup_hik.set_t_pose(joint_map=mapping, snap_rfl=False)
            self.assertTrue(report["rfl_snap"]["skipped"])
            self.assertEqual(c.xform(helper, q=True, ws=True, t=True)[0], 0)
            report = p.setup_hik.set_t_pose(joint_map=mapping)
        self.assertEqual(report["rfl_snap"]["skeleton_count"], 1)
        self.assertLess(math.dist(c.xform(helper, q=True, ws=True, t=True),
                                  c.xform(ankle, q=True, ws=True, t=True)), 1e-6)
        self.assertEqual(c.xform(other, q=True, ws=True, m=True), before)
        with self.assertRaisesRegex(RuntimeError, "skeleton root"):
            p.setup_hik.set_t_pose(joint_map=dict(mapping, LeftHand=rigs["extra"][1]))

    def test_ui_cancels_selected_fit_after_write(self):
        from maya_tools.Rigging.mocap import hik_ui
        c, p = self.cmds, self.placer
        c.undoInfo(state=True)
        mesh = c.polyCube()[0]
        c.select(clear=True)
        root = c.joint(name="base")
        wrist = c.joint(name="wrist", p=(1, 2, 3))
        window = MagicMock()
        window._placement_mapping.return_value = ({"Reference": root, "LeftHand": wrist}, {})
        c.select(mesh, wrist)
        queries = []

        def progress(**options):
            if options.get("query"):
                queries.append(c.xform(wrist, q=True, ws=True, t=True))
                return queries[-1][0] == 7
            return True

        with patch.object(c, "progressWindow", side_effect=progress), \
                patch.object(p, "preview_biped_joint_placement") as preview:
            preview.return_value.points = {"l_hand": (7, 2, 3)}
            self.assertIsNone(hik_ui.HIKDefinitionUI.fit_template_to_selected_mesh(window))
        self.assertEqual(queries[-1][0], 7)
        self.assertEqual(c.xform(wrist, q=True, ws=True, t=True), [1, 2, 3])
        self.assertIsNone(p.FIT_PROGRESS_CALLBACK)

    def test_progress_none_checks_ownership_and_closes_only_our_window(self):
        from maya_tools.Rigging.mocap import hik_ui
        c = self.cmds
        c.select(c.polyCube()[0])
        window = MagicMock()
        window._placement_mapping.return_value = ({}, {})
        window.rig_template_namespace_field.text.return_value = ""
        window.rig_template_path_field.text.return_value = ""
        for owned in (False, True):
            events = []

            def progress(**options):
                events.append(options)
                if options.get("query") and options.get("status"):
                    return events[0]["status"] if owned else "Another operation"

            with patch.object(c, "progressWindow", side_effect=progress), \
                    patch.object(self.placer, "build_basic_biped_skeleton", side_effect=RuntimeError("stop")), \
                    patch.object(hik_ui.traceback, "print_exc"):
                with self.assertRaisesRegex(RuntimeError, "stop"):
                    hik_ui.HIKDefinitionUI.fit_template_to_selected_mesh(window)
            self.assertEqual([e for e in events if e.get("endProgress")], [{"endProgress": True}] if owned else [])
            self.assertEqual(any(e.get("edit") and e["progress"] == 1 for e in events), owned)
            self.assertIsNone(self.placer.FIT_PROGRESS_CALLBACK)

    def test_ui_undo_ownership(self):
        from maya_tools.Rigging.mocap import hik_ui

        c = self.cmds
        c.undoInfo(state=True)
        mesh = c.polyCube()[0]
        c.select(mesh)
        window = MagicMock()
        window._placement_mapping.return_value = ({}, {})
        window.rig_template_namespace_field.text.return_value = ""
        window.rig_template_path_field.text.return_value = ""
        fit = hik_ui.HIKDefinitionUI.fit_template_to_selected_mesh
        c.setAttr(mesh + ".translateZ", 7.0)
        with patch.object(c, "progressWindow", return_value=True):
            self.assertIsNone(fit(window))
        self.assertEqual(c.getAttr(mesh + ".translateZ"), 7.0)

        def fail(mesh, solver, template_path, template_namespace, joint_map, **kwargs):
            c.setAttr(mesh + ".translateZ", 8.0)
            raise RuntimeError("simulated fit failure")

        with patch.object(c, "progressWindow", return_value=False) as progress, \
                patch.object(self.placer, "build_basic_biped_skeleton", fail), \
                patch.object(hik_ui.traceback, "print_exc"):
            with self.assertRaisesRegex(RuntimeError, "simulated fit failure"):
                fit(window)
            # Maya declined creation because another window owns progress.
            self.assertEqual(progress.call_count, 1)
        self.assertEqual(c.getAttr(mesh + ".translateZ"), 7.0)
        self.assertIsNone(self.placer.FIT_PROGRESS_CALLBACK)

    def test_cache_reset_on_cancellation(self):
        p = self.placer

        @p._placement_operation
        def cancel():
            p._FIT_CACHE.get()["test"] = True
            raise RuntimeError("cancelled")

        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            cancel()
        self.assertIsNone(p._FIT_CACHE.get())
        self.assertFalse(p._MESH_INTERIOR_QUERY_CACHE)
