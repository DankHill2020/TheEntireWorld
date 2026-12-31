"""Host-independent checks for the manual placement mapping and symmetry."""

import math
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from maya_tools import Rigging
from maya_tools.Rigging import joint_adjustment_mapping as mapping


class SymmetryTests(unittest.TestCase):
    def test_rotated_plane_uses_body_instead_of_rig_origin(self):
        plane = mapping.symmetry_plane({
            "origin": (0, 0, 0), "pelvis": (10, 20, 30), "neck1": (10, 40, 30),
            "l_thigh": (13, 20, 34), "r_thigh": (7, 20, 26),
            "l_upperarm": (16, 37, 38), "r_upperarm": (4, 35, 22),
            "l_hand": (100, 30, 15), "r_hand": (-95, 30, 60),
        })
        self.assertEqual(plane[0], (10, 20, 30))
        self.assertLess(math.dist(plane[1], (0.6, 0, 0.8)), 1e-14)
        opposite = mapping.reflect(None, None, (13, 23, 34), plane, "Mirror Absolute")
        self.assertLess(math.dist(opposite, (7, 23, 26)), 1e-12)

    def test_delta_preserves_asymmetry_from_either_side(self):
        plane = ((10, 50, 12), (0, 0, -2))
        left, right = (8, 90, 19), (5, 88, 1)
        delta = mapping.reflect(left, right, (7, 93, 21), plane, "Mirror Delta")
        self.assertEqual(delta, (4, 91, -1))
        self.assertEqual(mapping.reflect(delta, (7, 93, 21), right, plane, "Mirror Delta"), left)
        absolute = mapping.reflect(left, right, (7, 93, 21), plane, "Mirror Absolute")
        self.assertEqual(absolute, (7, 93, 3))
        self.assertEqual(mapping.reflect(left, right, left, plane, "Mirror Delta"), right)
        self.assertEqual(mapping.reflect(left, right, (7, 93, 21), None, "Off"), right)

    def test_repeated_swaps_do_not_drift(self):
        plane = ((90, 11, -16), (2, -3, 4))
        start = position = (105.1, 12, 30.75)
        for _ in range(1000):
            position = mapping.reflect(None, None, position, plane, "Mirror Absolute")
        self.assertLess(math.dist(position, start), 1e-10)

    def test_no_plane_guess_for_missing_or_conflicting_landmarks(self):
        self.assertIsNone(mapping.symmetry_plane({"l_thigh": (1, 2, 3)}))
        self.assertIsNone(mapping.symmetry_plane({
            "l_thigh": (1, 2, 3), "r_thigh": (-1, 2, 3),
            "l_clavicle": (-1, 6, 3), "r_clavicle": (1, 6, 3),
        }))
        point = (1, 1, 1)
        for plane in (None, (point, (0, 0, 0)), (point, (0, math.nan, 1))):
            with self.assertRaises(ValueError):
                mapping.reflect(point, point, point, plane, "Mirror Delta")
        with self.assertRaises(ValueError):
            mapping.reflect(point, point, point, (point, point), "invalid")


class MappingTests(unittest.TestCase):
    """Stub only the existing joint_placer and HIK contracts, without loading Maya."""

    def setUp(self):
        self.root = "|scene|ns:root"
        self.paths = {self.root: self.root}
        self.positions = {}
        self.body = {
            "Reference": self.root,
            "Hips": self.node("anchor", (3, 10, 5)),
            "LeftUpLeg": self.node("r_misleading", (6, 10, 5)),
            "RightUpLeg": self.node("socket", (0, 10, 5)),
            "LeftInHandIndex": self.node("one"),
            "RightInHandIndex": self.node("two"),
            "LeafLeftForearmRoll1": self.node("roll"),
        }
        self.face = {"LeftBrow": {"joints": [self.node("bar")]},
                     "RightBrow": {"joints": [self.node("foo")]}}
        roles = {"Reference": "origin", "Hips": "pelvis"}
        for side, prefix in (("Left", "l_"), ("Right", "r_")):
            for slot, role in (("UpLeg", "thigh"), ("Leg", "knee"),
                               ("Arm", "upperarm"), ("ForeArm", "lowerarm")):
                roles[side + slot] = prefix + role
        hik = SimpleNamespace(
            DEFAULT_JOINT_MAP=self.body,
            hierarchy_joint_paths=lambda root: self.paths if root == self.root else {},
            face_role_nodes=lambda face: {},
            populate_default_face_map_from_scene=lambda: {
                "LeftBrow": {"joints": ["l_brow1", "l_brow2"]},
                "RightBrow": {"joints": ["r_brow1", "r_brow2"]},
            },
            digit_slots=lambda: (("l_index", ["LeftInHandIndex"]), ("r_index", ["RightInHandIndex"])),
        )
        placer = SimpleNamespace(
            setup_hik=hik, HIK_CORE_PLACEMENT_SLOTS=roles, INTERNAL_HEAD_REFERENCE_JOINTS=(),
            TEMPLATE_CORE_JOINTS={role: role for role in roles.values()},
            resolve_placement_mapping=lambda body, face, root: (body, face, "explicit"),
            mapped_anatomical_joints=lambda body: {
                role: body[key] for key, role in roles.items() if key in body
            },
            mapped_hierarchy_missing_slots=lambda body: [],
            _mapped_joint=dict.get,
            cmds=SimpleNamespace(xform=lambda node, **kwargs: self.positions[node]),
        )
        dependency = patch.object(Rigging, "joint_placer", placer, create=True)
        dependency.start()
        self.addCleanup(dependency.stop)

    def node(self, name, position=None):
        path = self.root + "|ns:" + name
        self.paths[path] = self.paths[name] = path
        self.positions[path] = position
        return path

    def test_roles_override_scene_spelling_and_reject_ambiguous_fallback(self):
        self.node("l_thigh", (900, 0, 0))
        self.paths["l_handTip"] = ""
        result = mapping.build_mapping(self.body, self.face)
        self.assertEqual(result["nodes"]["l_thigh"], self.body["LeftUpLeg"])
        self.assertEqual(result["plane"], ((3, 10, 5), (1, 0, 0)))
        self.assertNotIn("l_handTip", result["nodes"])
        self.assertEqual(result["nodes"]["l_lowerarm2_twist"], self.body["LeafLeftForearmRoll1"])
        for role, region in (("thigh", "Legs"), ("index_01", "Hands"), ("brow1", "Face")):
            self.assertEqual(result["pairs"]["l_" + role], "r_" + role)
            self.assertEqual(result["pairs"]["r_" + role], "l_" + role)
            self.assertEqual(result["regions"]["l_" + role], region)

    def test_reject_duplicate_and_out_of_scope_paths(self):
        with self.assertRaisesRegex(RuntimeError, "both"):
            mapping.build_mapping(dict(self.body, LeftUpLeg=self.body["RightUpLeg"]), self.face)
        with self.assertRaisesRegex(RuntimeError, "outside"):
            mapping.build_mapping(dict(self.body, LeftUpLeg="|other|socket"), self.face)


if __name__ == "__main__":
    unittest.main()
