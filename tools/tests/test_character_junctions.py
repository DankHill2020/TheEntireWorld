"""Geometry-only regression for overlapping distal probes on a close-legged biped."""
import unittest

import numpy as np

from tech_connector.game_engine.deformation.character_junctions import (
    check_junction_motion, junction_probes,
)


def _close_legs():
    positions = {"Hips": [0., 1., 0.], "Spine3": [0., 1.55, 0.]}
    parents = {}
    for side, sign in (("Left", 1.), ("Right", -1.)):
        for role, x, y, parent in (
            ("Arm", .25, 1.6, "Spine3"), ("ForeArm", .52, 1.6, side + "Arm"),
            ("Hand", .8, 1.6, side + "ForeArm"), ("UpLeg", .1, 1., "Hips"),
            ("Leg", .1, .55, side + "UpLeg"), ("Foot", .1, .1, side + "Leg"),
        ):
            positions[side + role] = [sign * x, y, 0.]
            parents[side + role] = parent
    return dict(family="biped", positions=positions, parents=parents, slots={k: k for k in positions})


class JunctionTests(unittest.TestCase):
    def test_overlapping_calves_detect_foreign_motion_on_either_side(self):
        # Both inner calf points lie within the 0.1575 m probe radius of
        # both bones. A false positive used to reject an otherwise sound bind.
        points = np.array([[.04, .35, 0.], [-.04, .35, 0.], [.16, .32, 0.], [-.16, .32, 0.]])
        probes = junction_probes(_close_legs(), points)
        for side, active, opposite in (("Left", 0, 1), ("Right", 1, 0)):
            posed = points.copy()
            posed[active, 2] = .1
            transform = np.eye(4)
            transform[3, 2] = .1
            matrices = {side + "Leg": transform}
            report = dict(ok=True, issues=[], affected_vertices=[], loss=0.)
            check_junction_motion(probes, points, posed, matrices, report)
            self.assertTrue(report["ok"])
            self.assertEqual(report["junctions"]["adjacent"]["samples"], 2)
            self.assertAlmostEqual(report["junctions"]["adjacent"]["limit_m"], .009)
            posed[opposite, 2] = .02
            check_junction_motion(probes, points, posed, matrices, report)
            self.assertFalse(report["ok"])
            self.assertEqual(report["issues"], ["adjacent_motion"])
            self.assertEqual(report["affected_vertices"], [opposite])

    def test_distal_samples_are_preserved_including_ties_after_reindexing(self):
        points = np.array([[.04, .35, 0.], [0., .35, 0.], [-.04, .35, 0.], [.65, 1.6, 0.]])
        for order in (np.arange(len(points)), np.array([3, 1, 0, 2])):
            neighbors = junction_probes(_close_legs(), points[order]).neighbors
            self.assertEqual(set(order[neighbors["left_leg"]]), {1, 2, 3})
            self.assertEqual(set(order[neighbors["right_leg"]]), {0, 1, 3})
            self.assertEqual(set(order[neighbors["right_arm"]]), {0, 1, 2, 3})
