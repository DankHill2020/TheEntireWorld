"""Fail-closed hierarchy checks for engine FBX export of nonstandard HIK rigs."""

import unittest

from maya_tools.Animation.anim_export.clean_skeleton_export import _joint_order


class GenericRootJointOrderTest(unittest.TestCase):
    def test_reference_root_is_accepted_parent_first(self):
        joints = {
            "RightHand": "|Reference|Hips|RightHand",
            "Hips": "|Reference|Hips",
            "Reference": "|Reference",
        }
        parents = {
            "|Reference": None,
            "|Reference|Hips": "|Reference",
            "|Reference|Hips|RightHand": "|Reference|Hips",
        }
        self.assertEqual(
            _joint_order(joints, parents.get),
            ["Reference", "Hips", "RightHand"],
        )

    def test_two_roots_are_rejected(self):
        joints = {"Reference": "|Reference", "Other": "|Other"}
        with self.assertRaisesRegex(ValueError, "exactly one root"):
            _joint_order(joints, lambda _: None)

    def test_duplicate_scene_node_is_rejected(self):
        joints = {"Reference": "|Reference", "Hips": "|Reference"}
        with self.assertRaisesRegex(ValueError, "distinct scene nodes"):
            _joint_order(joints, lambda _: None)


if __name__ == "__main__":
    unittest.main()
