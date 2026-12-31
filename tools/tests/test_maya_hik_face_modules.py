"""Run from the depot with mayapy -m unittest discover -s tests -p test_maya_hik_face_modules.py."""

import math
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


@unittest.skipUnless(Path(sys.executable).stem.lower() == "mayapy", "requires fresh mayapy")
class HIKFaceModuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        env = patch.dict(os.environ, MAYA_SKIP_USERSETUP_PY="1", TC_MAYA_OFFLINE_BATCH="1",
                         QT_QPA_PLATFORM="offscreen")
        env.start()
        cls.addClassCleanup(env.stop)
        # A standalone Maya session otherwise creates a non-widget application.
        try:
            from PySide2 import QtWidgets
            import shiboken2 as shiboken
        except ImportError:
            from PySide6 import QtWidgets
            import shiboken6 as shiboken
        cls.qt, cls.shiboken = QtWidgets, shiboken
        cls.application = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        import maya.standalone
        maya.standalone.initialize(name="python")
        cls.addClassCleanup(maya.standalone.uninitialize)
        from maya import cmds
        from maya_tools.Rigging import create_rig
        from maya_tools.Rigging.mocap import hik_ui, setup_hik
        cls.c, cls.rig, cls.ui, cls.hik = cmds, create_rig, hik_ui, setup_hik

    def setUp(self):
        c = self.c
        c.file(new=True, force=True)
        c.undoInfo(state=True)
        for name, y in (("origin", 0), ("pelvis", 10), ("spine1", 12), ("spine3", 14),
                        ("spine5", 16), ("neck1", 17), ("neck2", 18), ("head1", 19)):
            c.joint(name=name, position=(0, y, 0))
        self.make_joint("jaw", (0, 18.8, 0.1))

    def make_joint(self, name, position, parent="head1"):
        c = self.c
        c.select(parent, replace=True)
        node = c.joint(name=name, position=position)
        return c.ls(node, long=True)[0]

    def brow(self, names, sign=1):
        return [self.make_joint(name, (sign * (i + 1), 20 - 0.1 * (i - 2) ** 2, 3 - i * 0.1))
                for i, name in enumerate(names)]

    def assert_drives(self, ctrl, joint):
        c = self.c
        before = c.xform(joint, query=True, worldSpace=True, translation=True)
        c.setAttr(ctrl + ".ty", 0.5)
        after = c.xform(joint, query=True, worldSpace=True, translation=True)
        self.assertGreater(math.dist(before, after), 0.02)
        c.setAttr(ctrl + ".ty", 0.0)
        self.assertLess(math.dist(before, c.xform(joint, query=True, worldSpace=True, translation=True)), 1e-5)

    def window(self):
        shell = self.qt.QMainWindow()
        self.addCleanup(self.shiboken.delete, shell)
        ui = self.ui.HIKDefinitionUI(parent=shell, host_mode="maya")
        self.c.select("origin", replace=True)
        ui.auto_detect()
        return ui

    def test_auto_detect_full_build_then_undo_redo(self):
        c = self.c
        brows = {side: self.brow([f"{side}_brow{i}" for i in range(1, 6)], sign)
                 for side, sign in (("l", 1), ("r", -1))}
        chain = self.hik.populate_default_face_map_from_scene()["LipChain"]["joints"]
        for i, name in enumerate(chain):
            angle = 2 * math.pi * i / len(chain)
            self.make_joint(name, (-2 * math.sin(angle), 18 + math.cos(angle), 3))
        ui = self.window()
        self.assertEqual(ui.default_face_map["LeftBrow"]["joints"], brows["l"])
        with patch.object(c, "confirmDialog", return_value="Proceed"):
            modules = ui.build_full_rig()
        self.assertIn("Mouth & Lips", modules)
        self.assertEqual(ui.default_face_map["LeftBrow"]["joints"], brows["l"])
        self.assertTrue(c.objExists("l_brow_l_brow3_folJoint"))
        self.assertTrue(c.objExists("spine5_ctrl"))
        self.assertEqual(c.listRelatives("c_upper_lip_ctrl_pad", parent=True), ["c_upper_lip_main_ctrl"])
        self.assertEqual(c.undoInfo(query=True, undoName=True), "Build Full Rig")
        c.undo()
        self.assertFalse(c.objExists("l_brow3_ctrl"))
        self.assertFalse(c.objExists("lip_main_ctrl"))
        c.redo()
        for side, joints in brows.items():
            self.assertIn(f"Brows ({'Left' if side == 'l' else 'Right'})", modules)
            for i in range(1, 6):
                base = f"{side}_brow{i}"
                self.assertTrue(c.listRelatives(base + "_ctrl", shapes=True, type="nurbsCurve"))
                self.assertEqual(c.listRelatives(base + "_ctrl_pad", parent=True), [side + "_brow_main_ctrl"])
                self.assertFalse(c.getAttr(base + "_driver_pad.visibility"))
            self.assert_drives(side + "_brow3_ctrl", joints[2])
        self.assert_drives("c_upper_lip_main_ctrl", "c_upper_lip")
        self.assertTrue(c.objExists("jaw_ctrl.jawOpen"))

    def test_custom_brow_uses_mapped_path_and_leaves_other_skeleton_alone(self):
        c = self.c
        c.namespace(add="hero")
        names = ["hero:inner_jnt", "hero:arch_jnt", "hero:outer_jnt"]
        paths = self.brow(names)
        other = c.createNode("joint", name="other")
        decoy = c.createNode("joint", name=names[1], parent=other)
        decoy = c.ls(decoy, long=True)[0]
        c.createNode("transform", name="head1_ctrl")
        c.createNode("transform", name="l_brow3_ctrl_pad")
        self.rig.rig_brows_module("l", {"LeftBrow": {"joints": paths}})
        self.assert_drives("hero:arch_ctrl", paths[1])
        self.assert_drives("l_brow_main_ctrl", paths[1])
        self.assertFalse(c.listConnections(decoy, type="constraint"))
        self.assertFalse(c.listRelatives("l_brow3_ctrl_pad", parent=True))

    def test_cancel_then_build_with_partial_brows(self):
        c = self.c
        self.brow(["l_brow1", "l_brow2"])
        self.brow(["r_brow1"], -1)
        ui = self.window()
        with patch.object(c, "confirmDialog", return_value="Cancel"):
            self.assertIsNone(ui.build_full_rig())
        self.assertFalse(c.objExists("head1_ctrl"))
        with patch.object(c, "confirmDialog", return_value="Proceed"):
            modules = ui.build_full_rig()
        self.assertIn("Brows (Left)", modules)
        self.assertNotIn("Brows (Right)", modules)
        self.assertTrue(c.objExists("l_brow_main_ctrl"))
        self.assertFalse(c.objExists("r_brow_main_ctrl"))

    def test_arm_pose_targets_share_hidden_group_and_remove_by_side(self):
        c = self.c
        root = c.createNode("transform", name="origin_ctrl")
        other = c.createNode("transform", name="prop_ik_poseTarget")
        targets = {}
        for side, sign in (("l", 1), ("r", -1)):
            upper = self.make_joint(side + "_upperarm", (2 * sign, 16, 0), "spine5")
            fore = self.make_joint(side + "_lowerarm", (6 * sign, 16, -1), upper)
            hand = self.make_joint(side + "_hand", (10 * sign, 16, 0), fore)
            self.rig.rig_arm_module(side, {}, parent_ctrl=root)
            targets[side] = ["|Do_Not_Touch|" + node.rsplit("|", 1)[-1] + "_ik_poseTarget"
                             for node in (upper, fore, hand)]
            for target in targets[side]:
                self.assertTrue(c.objExists(target), target)
            self.assert_drives(side + "_hand_ik_ctrl", hand)
        self.assertFalse(c.getAttr("Do_Not_Touch.visibility"))
        right = c.ls(targets["r"], uuid=True)
        self.rig.remove_arm_module("l", {})
        self.assertFalse(c.ls(targets["l"]))
        self.assertEqual(c.ls(targets["r"], uuid=True), right)
        self.assertEqual(c.ls(other, long=True), ["|" + other])
        self.assert_drives("r_hand_ik_ctrl", "r_hand")

    def test_isolated_arm_uses_its_own_hidden_group(self):
        c = self.c
        root = c.createNode("transform", name="custom_parent")
        upper = self.make_joint("proximal", (2, 16, 0), "spine5")
        fore = self.make_joint("middle", (6, 16, -1), upper)
        hand = self.make_joint("distal", (10, 16, 0), fore)
        result = self.rig.create_ik_fk_limb([upper, fore, hand], root, module_prefix="extra__")
        self.assertFalse(c.objExists("Do_Not_Touch"))
        self.assertFalse(c.getAttr("extra__measurements.visibility"))
        self.assertEqual(len(result["ik_pose_targets"]), 3)
        for target in result["ik_pose_targets"]:
            self.assertEqual(c.listRelatives(target, parent=True), ["extra__measurements"])
        self.assert_drives(result["ik_ctrl"], hand)

    def test_finger_ik_root_replays_in_metacarpal_space(self):
        c = self.c
        hand = self.make_joint("r_hand", (-68, 138, -2))
        c.setAttr(hand + ".rotate", 8, -35, 22)
        finger = []
        parent = hand
        for i, angle in enumerate((0, -6, 8, 9, 0), 1):
            parent = c.createNode("joint", name=f"r_index_{i:02}", parent=parent)
            c.setAttr(parent + ".translateX", -3)
            c.setAttr(parent + ".rotateY", angle)
            finger.append(c.ls(parent, long=True)[0])
        c.setAttr(finger[0] + ".jointOrientZ", 15)
        c.createNode("transform", name="r_hand_driver")
        c.xform("r_hand_driver", worldSpace=True, matrix=c.xform(hand, query=True, worldSpace=True, matrix=True))

        def matrix(node):
            return c.xform(node, query=True, worldSpace=True, matrix=True)

        before = [matrix(node) for node in finger]
        c.undoInfo(openChunk=True, chunkName="Build Fingers")
        try:
            self.rig.bake_joint_orient_to_rotate(finger)
            self.rig.create_finger_rigs(finger[::-1], hand_driver="r_hand_driver")
        finally:
            c.undoInfo(closeChunk=True)
        nodes = finger + ["r_index_02_ik", "r_index_02_ctrl_pad"]
        built = [matrix(node) for node in nodes]
        c.undo()
        for node, expected in zip(finger, before):
            self.assertLess(math.dist(matrix(node), expected), 1e-5, node)
        c.redo()
        for node, expected in zip(nodes, built):
            self.assertLess(math.dist(matrix(node), expected), 1e-5, node)

    def test_conflicting_control_does_not_get_renamed_or_deleted(self):
        c = self.c
        self.brow([f"l_brow{i}" for i in range(1, 6)])
        ui = self.window()
        existing = c.circle(name="l_brow3_ctrl", ch=False)[0]
        original = c.ls(existing, uuid=True)
        with patch.object(c, "confirmDialog", return_value="Proceed"), patch.object(ui, "_notify_operation") as notify:
            self.assertIsNone(ui.build_full_rig())
        self.assertIn("Brow control name already in use", notify.call_args.args[1])
        self.assertIn("was rolled back", notify.call_args.args[1])
        self.assertEqual(c.ls(existing, uuid=True), original)
        self.assertTrue(c.listRelatives(existing, shapes=True))
        self.assertFalse(c.objExists("head1_ctrl"))
        self.assertFalse(c.objExists("l_brow3_driver"))
