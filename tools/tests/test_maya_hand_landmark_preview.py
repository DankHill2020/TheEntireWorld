"""Run under mayapy. The preview must never change the artist's scene."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


@unittest.skipUnless(Path(sys.executable).stem.lower() == 'mayapy', 'requires mayapy')
class HandPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import maya.standalone
        os.environ['MAYA_SKIP_USERSETUP_PY'] = os.environ['TC_MAYA_OFFLINE_BATCH'] = '1'
        maya.standalone.initialize(name='python')
        from maya import cmds
        from maya_tools.Rigging import hand_landmark_preview
        cls.cmds, cls.preview = cmds, hand_landmark_preview

    @classmethod
    def tearDownClass(cls):
        import maya.standalone
        maya.standalone.uninitialize()

    def setUp(self):
        self.cmds.file(new=True, force=True)
        self.mesh = self.cmds.polyCube(ch=False)[0]
        self.cmds.select(self.mesh)
        self.state = self.snapshot()

    def snapshot(self):
        c = self.cmds
        return sorted(c.ls(long=True)), c.ls(sl=True, long=True), c.undoInfo(q=True, undoName=True)

    def test_only_verified_connectivity_can_skip_custom_fit(self):
        def reference(node, *, diagnostics):
            diagnostics.update(method=method, exact_samples=True)
            return {"spine": (0., 1., 0.)}, ["reference"]

        with patch("maya_tools.Rigging.placement.reference_meshes.solve_studio_reference_points", reference), \
                patch("tech_connector.game_engine.authoring.character_fitting.fit_character_template",
                      side_effect=ValueError("custom fit")) as custom:
            for method in ("indexed", "reindexed"):
                result = self.preview.preview_hand_landmarks(self.mesh, python="missing", model="missing")
                self.assertEqual(result["route"], "studio_reference")
                self.assertIsNone(result["observations"])
                custom.assert_not_called()
            method = "surface"
            with self.assertRaisesRegex(ValueError, "custom fit"):
                self.preview.preview_hand_landmarks(self.mesh)
            self.assertEqual(self.state, self.snapshot())

    def test_review_cannot_override_a_rejected_slot_or_apply_world_coordinates(self):
        from maya_tools.Rigging.placement.hand_fit import _review_hand_observations
        probe = {"slots": {}, "positions": {"wrist": [1., 2., 3.]},
                 "digits": {"hands": {}}}
        for observations in ({"units": "cm"}, {"units": "metres", "hands": {"other": {}}},
                             {"units": "metres", "hands": {}, "reviewed_slots": []}):
            report = _review_hand_observations(probe, [[0., 0., 0.], [1., 0., 0.], [0., 1., 0.]],
                                               [[0, 1, 2]], observations)
            self.assertFalse(report["applied"])
        self.assertEqual(probe["positions"], {"wrist": [1., 2., 3.]})
        self.assertEqual(self.snapshot(), self.state)

    def test_measured_rules_keep_caps_and_unmeasured_sides_and_validate_rest_bend(self):
        from maya_tools.Rigging.placement.hand_fit import (
            _measured_digit_issues, conform_measured_fingers, settle_measured_thumbs,
        )
        from maya_tools.Rigging.placement.mesh_sections import _cached_mesh_interior_query
        c = self.cmds
        mesh = c.polyCube(w=14., h=4., d=8., ch=False)[0]
        chains = {}
        for side, sign in (("l", 1.), ("r", -1.)):
            c.select(clear=True)
            hand = c.joint(name=side+"_hand", p=(0., 0., 0.))
            c.setAttr(hand+".rotateX", 90.*sign)
            for digit, z, count in (("index", 0., 5), ("thumb", 2., 4)):
                c.select(hand)
                role = side+"_"+digit
                chains[role] = [c.joint(name=f"{role}_{j:02}", p=(sign*j, 0., z))
                                for j in range(1, count+1)]
        def points(role):
            return [tuple(c.xform(j, q=True, ws=True, t=True)) for j in chains[role]]
        before = {key: points(key) for key in chains}
        roles = {"l_index", "l_thumb"}
        self.assertTrue(_measured_digit_issues("l_thumb", chains["l_thumb"]))
        query = _cached_mesh_interior_query(mesh)
        report = conform_measured_fingers(mesh, "", chains, roles, query)
        self.assertEqual(report["knuckles"]["placed_count"], 4)
        self.assertGreater(points("l_index")[1][1], .01)
        self.assertFalse(_measured_digit_issues("l_thumb", chains["l_thumb"]))
        for digit in ("index", "thumb"):
            for a, b in zip(points("l_"+digit)[-1], before["l_"+digit][-1]):
                self.assertAlmostEqual(a, b)
            self.assertEqual(points("r_"+digit), before["r_"+digit])
        c.xform(chains["l_thumb"][2], ws=True, t=(3., 0., 2.))
        c.xform(chains["l_thumb"][3], ws=True, t=(4., 0., 2.))
        self.assertEqual(settle_measured_thumbs(chains, "", query, roles), {"l_thumb"})
        self.assertFalse(_measured_digit_issues("l_thumb", chains["l_thumb"]))

    def test_final_tip_on_wrong_branch_requires_review(self):
        from maya_tools.Rigging.placement.hand_fit import check_custom_digit_tips
        c = self.cmds
        tips = {"l_index": [10., 0., 1.], "l_middle": [10., 0., 3.]}
        chains = {}
        for name, pt in tips.items():
            c.select(clear=True)
            chains[name] = [c.joint(p=pt)]
        report = {"tips": tips, "unresolved": []}
        check_custom_digit_tips(report, chains)
        self.assertFalse(report["unresolved"])
        c.xform(chains["l_index"][0], ws=True, t=tips["l_middle"])
        check_custom_digit_tips(report, chains)
        self.assertEqual(report["unresolved"], ["Left"])
        self.assertEqual(report["tip_drift_cm"]["l_index"], 2.)

    def test_shape_and_existing_skin_rejected(self):
        shape = self.cmds.listRelatives(self.mesh, shapes=True, fullPath=True)[0]
        with self.assertRaisesRegex(ValueError, "transform"):
            self.preview.preview_hand_landmarks(shape)
        self.assertEqual(self.state, self.snapshot())
        self.cmds.select(clear=True)
        joint = self.cmds.joint()
        self.cmds.skinCluster(joint, self.mesh)
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "unskinned"):
            self.preview.preview_hand_landmarks(self.mesh)
        self.assertEqual(before, self.snapshot())
