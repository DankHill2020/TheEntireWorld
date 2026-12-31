"""Run in a fresh mayapy process with unittest discover -s tests -p test_maya_adjustment_session.py."""

import math
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


def world(lateral, height, depth):
    """Independent fixture axes. The skeleton is translated and turned about Y."""
    return (20 + 0.8 * lateral - 0.6 * depth, height, 8 + 0.6 * lateral + 0.8 * depth)


@unittest.skipUnless(Path(sys.executable).stem.lower() == "mayapy", "requires fresh mayapy")
class AdjustmentSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Keep user startup scripts and any live Maya bridge out of this host.
        environment = patch.dict(os.environ, MAYA_SKIP_USERSETUP_PY="1", TC_MAYA_OFFLINE_BATCH="1")
        environment.start()
        cls.addClassCleanup(environment.stop)
        import maya.standalone
        maya.standalone.initialize(name="python")
        cls.addClassCleanup(maya.standalone.uninitialize)
        from maya import cmds
        from maya_tools.Rigging import joint_adjustment
        cls.c = cmds
        cls.adjustment = joint_adjustment

    def setUp(self):
        c = self.c
        c.file(new=True, force=True)
        self.addCleanup(c.file, new=True, force=True)
        c.undoInfo(state=True)
        mesh = c.polyCube(width=150, height=180, depth=110, constructionHistory=False)[0]
        c.move(20, 90, 8, mesh)
        group = c.createNode("transform")
        c.setAttr(group + ".translate", *world(0, 0, 0))
        body = {}

        def joint(slot, parent, *coords):
            # None of the actual node names identify the side or anatomy.
            node = c.createNode("joint", name="pivot#", parent=parent, skipSelect=True)
            c.xform(node, worldSpace=True, translation=world(*coords))
            body[slot] = c.ls(node, long=True)[0]
            return node

        root = joint("Reference", group, 0, 0, 0)
        pelvis = joint("Hips", root, 0, 92, 0)
        lumbar = joint("Spine", pelvis, 0, 98, -1)
        middle = joint("Spine1", lumbar, 0, 112, 2)
        thoracic = joint("Spine2", middle, 0, 130, 1)
        spine = joint("Spine3", thoracic, 0, 142, 0)
        neck = joint("Neck", spine, 0, 150, 0)
        neck2 = joint("Neck1", neck, 0, 157, 0)
        joint("Head", neck2, 0, 165, 0)
        swing = joint("HipSwing", lumbar, 0, 91, 0)
        for side, x, y, z, sign in (("Left", 8, 47, 2, 1), ("Right", -9, 45, 3, -1)):
            hip = joint(side + "UpLeg", swing, x, 90, 0)
            knee = joint(side + "Leg", hip, x, y, z)
            ankle = joint(side + "Foot", knee, x, 7, 0)
            # Keep both feet on their side of the mesh center after the yaw.
            toe = joint(side + "ToeBase", ankle, x, 2, 6)
            joint(side + "ToeTip", toe, x, 2, 9)
            for i in range(4):
                fraction = (i + 1) / 5
                slot = side + "UpLegRoll" if not i else "Leaf" + side + "UpLegRoll" + str(i)
                joint(slot, hip, x, 90 + (y - 90) * fraction, z * fraction)
            shoulder = joint(side + "Arm", spine, 18 * sign, 143, 0)
            elbow = joint(side + "ForeArm", shoulder, 39 * sign, 136, -2)
            hand = joint(side + "Hand", elbow, 63 * sign, 130, 0)
            palm = joint(side + "HandTip", hand, 65 * sign, 130, 0)
            palm_roll = 173 if sign < 0 else 8
            c.setAttr(palm + ".rotateX", palm_roll)
            for i in range(4):
                t = (i + 1) / 5
                slot = side + "ForeArmRoll" if not i else "Leaf" + side + "ForearmRoll" + str(i)
                joint(slot, elbow, (39 + 24 * t) * sign, 136 - 6 * t, -2 + 2 * t)
            for digit, depth in (("Thumb", 2), ("Index", 0), ("Middle", -2)):
                parent = hand
                if digit != "Thumb":
                    parent = joint(side + "InHand" + digit, palm, 64 * sign, 130, depth)
                    # The synthetic digits curl vertically regardless of palm roll.
                    c.setAttr(parent + ".rotateX", -palm_roll)
                for i, lateral in enumerate((66, 69, 71, 72), 1):
                    parent = joint(side + "Hand" + digit + str(i), parent, lateral * sign, 130, depth)
        self.body = body
        self.session = self.adjustment.AdjustmentSession(body, {}, mesh=mesh).enable()
        self.initial = self.matrices()

    def matrices(self):
        return {role: self.c.xform(node, query=True, worldSpace=True, matrix=True)
                for role, node in self.session.nodes.items()}

    def assert_pose(self, matrices):
        for role, matrix in self.matrices().items():
            self.assertLess(math.dist(matrix, matrices[role]), 1e-6, role)
            if self.session.active:
                self.assert_position(role, matrix[12:15])

    def assert_position(self, role, expected):
        s = self.session
        for node in (s.nodes[role], s.controls.get(role), s.move_all_controls.get(role),
                     s.limb_controls.get(role), s.foot_controls.get(role)):
            if node:
                actual = self.c.xform(node, query=True, translation=True, worldSpace=True)
                self.assertLess(math.dist(actual, expected), 1e-6, node)
        self.assertLess(math.dist(s.points[role], expected), 1e-6, role)

    def test_adjustment_control_names_preserve_role_numbers(self):
        c, s = self.c, self.session
        self.assertEqual(s.group, "|anatomicalAdjustment")
        self.assertEqual(set(s.limb_controls), {"l_hand", "r_hand", "l_ankle", "r_ankle"})
        self.assertEqual(set(s.foot_controls), {"l_toeTip", "r_toeTip"})
        for prefix, controls in (("adjust_", s.controls), ("adjustMoveAll_", s.move_all_controls),
                                 ("adjustLimb_", s.limb_controls), ("adjustFoot_", s.foot_controls)):
            for role, control in controls.items():
                self.assertEqual(control, s.group + "|" + prefix + role)
                self.assertTrue(c.objExists(control))
        self.assertEqual(s.controls["neck1"].split("|")[-1], "adjust_neck1")
        self.assertEqual(s.controls["l_index_03"].split("|")[-1], "adjust_l_index_03")
        for chain, line in s.lines.items():
            self.assertEqual(line, s.group + "|adjustPlane_" + chain[1])

    def test_digit_handles_visible_and_smaller_than_body(self):
        c, s = self.c, self.session
        body = c.exactWorldBoundingBox(s.controls["pelvis"])
        for side in ("l_", "r_"):
            for digit, count in (("thumb", 4), ("index", 5), ("middle", 5)):
                for i in range(1, count + 1):
                    handle = s.controls[f"{side}{digit}_{i:02d}"]
                    self.assertTrue(c.getAttr(handle + ".visibility"), handle)
                    bounds = c.exactWorldBoundingBox(handle)
                    self.assertGreater(bounds[3] - bounds[0], 0, handle)
                    self.assertLess(bounds[3] - bounds[0], body[3] - body[0], handle)

    def test_digit_endpoints_follow_by_length_and_switch_sides(self):
        c, s = self.c, self.session
        s.mode = "Mirror Delta"
        for digit, first, depth in (("index", 2, 0), ("thumb", 1, 2)):
            with self.subTest(digit=digit):
                left = [f"l_{digit}_{i:02d}" for i in range(first, first + 4)]
                right = [s.pairs[key] for key in left]
                before = self.matrices()
                # Segments of length 3, 2 and 1 give tip weights 1/2 and 5/6.
                c.setAttr(s.controls[left[-1]] + ".translate", *world(75, 133, depth))
                self.assertFalse(s.error)
                for chain, sign in ((left, 1), (right, -1)):
                    self.assert_position(chain[0], world(66 * sign, 130, depth))
                    self.assert_position(chain[1], world(70.5 * sign, 131.5, depth))
                    self.assert_position(chain[2], world(73.5 * sign, 132.5, depth))
                    self.assert_position(chain[3], world(75 * sign, 133, depth))
                tip_pose = self.matrices()
                c.undo()
                self.assert_pose(before)
                c.redo()
                self.assert_pose(tip_pose)

                # Switch source hands and pull the base down, keeping the tip fixed.
                c.setAttr(s.controls[right[0]] + ".translateY", 127)
                self.assertFalse(s.error)
                for chain, sign in ((left, 1), (right, -1)):
                    self.assert_position(chain[0], world(66 * sign, 127, depth))
                    self.assert_position(chain[1], world(70.5 * sign, 130, depth))
                    self.assert_position(chain[2], world(73.5 * sign, 132, depth))
                    self.assert_position(chain[3], world(75 * sign, 133, depth))
                event = s.history[-1]["event"]
                self.assertEqual(event["direct"], [right[0]])
                self.assertEqual(event["mirrored"], [left[0]])
                self.assertCountEqual(event["dependent"], left[1:3] + right[1:3])
                self.assert_position("l_index_01", world(64, 130, 0))
                self.assert_position("r_index_01", world(-64, 130, 0))
                both = self.matrices()
                for role, matrix in both.items():
                    if not role[2:].startswith(digit + "_"):
                        self.assertLess(math.dist(matrix, before[role]), 1e-6, role)
                c.undo()
                self.assert_pose(tip_pose)
                c.redo()
                self.assert_pose(both)

    def test_digit_manual_curl_and_tip_reset(self):
        c, s = self.c, self.session
        c.setAttr(s.controls["l_index_03"] + ".translateY", 131)
        c.setAttr(s.controls["l_index_05"] + ".translateY", 133)
        self.assertFalse(s.error)
        self.assert_position("l_index_03", world(69, 132.5, 0))
        self.assert_position("l_index_04", world(71, 132.5, 0))
        # Editing the first knuckle again must retain the neighboring pivot's
        # share of tip movement when projecting it into the curl plane.
        c.setAttr(s.controls["l_index_03"] + ".translateY", 132)
        self.assertFalse(s.error)
        self.assert_position("l_index_04", world(71, 132.5, 0))
        c.select(s.controls["l_index_05"], replace=True)
        s.reset_selected()
        self.assert_position("l_index_03", world(69, 130.5, 0))
        self.assert_position("l_index_04", world(71, 130, 0))
        self.assert_position("l_index_05", world(72, 130, 0))

    def test_inner_knuckle_stays_in_existing_curl_plane(self):
        c, original = self.c, self.session
        # Start with a bent finger and no manual history protecting either pivot.
        original.discard()
        # Equal absolute slopes preserve the original 3:2:1 segment length ratio.
        for i, lateral, height in ((3, 69, 129.25), (4, 71, 129.75), (5, 72, 130)):
            c.xform(original.nodes[f"l_index_0{i}"], worldSpace=True,
                    translation=world(lateral, height, 0))
        self.session = s = self.adjustment.AdjustmentSession(self.body, {}, mesh=original.mesh).enable()
        s.mode = "Off"  # Isolate this knuckle from its opposite for the plane check.
        c.setAttr(s.controls["l_index_05"] + ".translateY", 131.2)
        self.assertFalse(s.error)
        self.assert_position("l_index_03", world(69, 129.85, 0))
        self.assert_position("l_index_04", world(71, 130.75, 0))
        before = self.matrices()
        # Depth is perpendicular to the existing curl plane on this turned character.
        for key, lateral, height, depth in (("l_index_04", 71.1, 130.25, .75),
                                           ("l_index_03", 68.9, 129.9, -.5)):
            with self.subTest(key=key):
                c.setAttr(s.controls[key] + ".translate", *world(lateral, height, depth))
                self.assertFalse(s.error)
                self.assert_position(key, world(lateral, height, 0))
                for other, matrix in before.items():
                    if other != key:
                        self.assert_position(other, matrix[12:15])
                event = s.history[-1]["event"]
                self.assertEqual(event["direct"], [key])
                self.assertFalse(event["dependent"])
                after = self.matrices()
                c.undo()
                self.assert_pose(before)
                c.redo()
                self.assert_pose(after)
                c.undo()
                self.assert_pose(before)

    def test_digit_mirror_preserves_already_matching_knuckles(self):
        c, s = self.c, self.session
        s.mode = "Off"
        c.setAttr(s.controls["l_index_05"] + ".translateY", 133)
        for key in ("l_index_03", "l_index_04"):
            c.setAttr(s.controls[key] + ".translateY", 130)
        self.assertFalse(s.error)
        before = self.matrices()
        s.mirror("Mirror Left to Right", "Anatomical Region", "Hands")
        self.assert_position("r_index_05", world(-72, 133, 0))
        self.assert_position("r_index_03", world(-69, 130, 0))
        self.assert_position("r_index_04", world(-71, 130, 0))
        c.undo()
        self.assert_pose(before)
        # With only the tip selected the two knuckles are free to follow.
        c.select(s.controls["l_index_05"], replace=True)
        s.mirror("Mirror Selected to Opposite Side")
        self.assert_position("r_index_03", world(-69, 131.5, 0))
        self.assert_position("r_index_04", world(-71, 132.5, 0))

    def test_locked_opposite_knuckle_blocks_digit_edit(self):
        c, s = self.c, self.session
        s.mode = "Mirror Delta"
        blocked = s.nodes["r_index_04"]
        c.setAttr(blocked + ".translateY", lock=True)
        try:
            c.setAttr(s.controls["l_index_05"] + ".translateY", 133)
            self.assertIn(blocked, s.error)
            self.assertFalse(s.history)
            self.assert_pose(self.initial)
            s.mode = "Off"
            c.setAttr(s.controls["l_index_05"] + ".translateY", 133)
            self.assertFalse(s.error)
            self.assert_position("l_index_04", world(71, 132.5, 0))
            self.assert_position("r_index_04", world(-71, 130, 0))
            self.assert_position("r_index_05", world(-72, 130, 0))
        finally:
            c.setAttr(blocked + ".translateY", lock=False)

    def test_delta_native_move_and_reverse_source(self):
        c, s = self.c, self.session
        self.assertEqual(s.mode, "Mirror Delta")
        s.begin_drag()
        try:
            c.move(0.2, 1, 1.4, s.controls["l_knee"], relative=True, worldSpace=True)
        finally:
            s.end_drag()
        self.assertFalse(s.error)
        self.assert_position("l_knee", world(9, 48, 3))
        self.assert_position("r_knee", world(-10, 46, 4))
        # Only the change in thigh length is distributed along its new axis.
        first = self.matrices()
        for side, sign in (("l_", 1), ("r_", -1)):
            thigh, knee = side + "thigh", side + "knee"
            start, end = first[thigh][12:15], first[knee][12:15]
            length = math.dist(start, end)
            growth = length - math.dist(self.initial[thigh][12:15], self.initial[knee][12:15])
            for i, weight in enumerate((0, .25, .50, .75), 1):
                key = side + "thigh_twist" + str(i)
                station = math.dist(self.initial[thigh][12:15], self.initial[key][12:15]) + weight * growth
                self.assert_position(key, [a + (b - a) * station / length for a, b in zip(start, end)])
                local = c.getAttr(s.nodes[key] + ".translate")[0]
                self.assertAlmostEqual(local[0], sign * station, places=7)
                self.assertEqual(local[1:], (0, 0))
                self.assertLess(math.dist(first[key][:12], first[thigh][:12]), 1e-7)
        for side, sign in (("l_", 1), ("r_", -1)):
            for parent, child in (("thigh", "knee"), ("knee", "ankle")):
                matrix = first[side + parent]
                start, end = matrix[12:15], first[side + child][12:15]
                expected = [sign * (b - a) / math.dist(start, end) for a, b in zip(start, end)]
                self.assertLess(math.dist(matrix[:3], expected), 1e-6)
                for attr in ("jointOrient", "rotateAxis"):
                    self.assertEqual(c.getAttr(s.nodes[side + parent] + "." + attr)[0], (0, 0, 0))
            angles = c.getAttr(s.nodes[side + "knee"] + ".rotate")[0]
            self.assertLess(abs(angles[0]) + abs(angles[2]), 1e-6)
            for untouched in ("ankle", "upperarm", "lowerarm", "hand"):
                role = side + untouched
                self.assertLess(math.dist(first[role], self.initial[role]), 1e-6)
        self.assertEqual(len(s.history), 1)
        c.undo()
        self.assert_pose(self.initial)
        c.redo()
        self.assert_pose(first)

        c.setAttr(s.controls["r_knee"] + ".translate", *world(-9, 45, 3))
        self.assertFalse(s.error)
        self.assert_position("l_knee", world(8, 47, 2))
        self.assert_position("r_knee", world(-9, 45, 3))
        self.assertEqual(s.history[-1]["event"]["direct"], ["r_knee"])
        self.assertEqual(s.history[-1]["event"]["mirrored"], ["l_knee"])
        c.undo()
        self.assert_pose(first)

    def test_pelvis_follow_uses_character_space(self):
        c, s = self.c, self.session
        s.mode = "Mirror Delta"
        # Lateral 3, up 4, forward 2 on the rotated character.
        c.setAttr(s.controls["pelvis"] + ".translate", *world(3, 96, 2))
        self.assertFalse(s.error)
        self.assert_position("hipswing", world(3, 95, 2))
        self.assert_position("l_thigh", world(8, 94, 2))
        self.assert_position("r_thigh", world(-9, 94, 2))
        self.assert_position("l_knee", world(8, 47, 2))
        self.assert_position("r_knee", world(-9, 45, 3))
        self.assert_position("neck1", world(0, 150, 0))
        event = s.history[-1]["event"]
        self.assertEqual(event["direct"], ["pelvis"])
        self.assertTrue({"hipswing", "l_thigh", "r_thigh"} <= set(event["dependent"]))
        after = self.matrices()
        c.undo()
        self.assert_pose(self.initial)
        c.redo()
        self.assert_pose(after)
        c.setAttr(s.controls["pelvis"] + ".translate", *world(-1, 96, 2))
        self.assert_position("hipswing", world(-1, 95, 2))
        self.assert_position("l_thigh", world(8, 94, 2))
        self.assert_position("r_thigh", world(-9, 94, 2))

    def test_proportional_spine_from_both_ends(self):
        c, s = self.c, self.session
        # Nonuniform heights above the pelvis yield tip weights .12, .40, .76.
        chain = ("spine1", "spine3", "spine5")
        c.setAttr(s.controls["pelvis"] + ".translate", *world(0, 97, 2))
        self.assertFalse(s.error)
        for role, height, depth in zip(chain, (102.4, 115, 131.2), (.76, 3.2, 1.48)):
            self.assert_position(role, world(0, height, depth))
        self.assert_position("spine5_Tip", world(0, 142, 0))
        self.assert_position("hipswing", world(0, 96, 2))
        self.assert_position("l_thigh", world(8, 95, 2))
        self.assert_position("l_knee", world(8, 47, 2))
        self.assertTrue(set(chain) <= set(s.history[-1]["event"]["dependent"]))
        lower = self.matrices()
        c.setAttr(s.controls["spine5_Tip"] + ".translate", *world(0, 147, 2))
        self.assertFalse(s.error)
        for role, height, depth in zip(chain, (103, 117, 135), (1, 4, 3)):
            self.assert_position(role, world(0, height, depth))
        both = self.matrices()
        for key in chain + ("spine5_Tip",):
            self.assertLess(math.dist(both[key][:12], self.initial[key][:12]), 1e-7)
        for key in ("pelvis", "neck1", "head1", "l_upperarm", "r_upperarm", "hipswing", "l_thigh"):
            self.assertLess(math.dist(both[key], lower[key]), 1e-7)
        self.assertEqual(s.history[-1]["event"]["direct"], ["spine5_Tip"])
        self.assertEqual(set(s.history[-1]["event"]["dependent"]), set(chain))
        c.undo()
        self.assert_pose(lower)
        c.redo()
        self.assert_pose(both)
        s.discard()
        self.assert_pose(self.initial)

    def test_spine_drag_round_trip_and_blocked_middle(self):
        c, s = self.c, self.session
        c.setAttr(s.controls["spine3"] + ".translate", *world(0, 114, -1))
        custom = self.matrices()
        for _ in range(3):
            s.begin_drag()
            try:
                for h in (143, 145, 147):
                    c.setAttr(s.controls["spine5_Tip"] + ".translate", *world(0, h, 3))
                self.assert_position("spine3", world(0, 116.2, .32))
            finally:
                s.end_drag()
            c.setAttr(s.controls["spine5_Tip"] + ".translate", *world(0, 142, 0))
            self.assert_pose(custom)
        c.setAttr(s.nodes["spine3"] + ".translateY", lock=True)
        try:
            c.setAttr(s.controls["pelvis"] + ".translate", *world(0, 97, 1))
            self.assertIn(s.nodes["spine3"], s.error)
            self.assert_pose(custom)
        finally:
            c.setAttr(s.nodes["spine3"] + ".translateY", lock=False)
        c.setAttr(s.controls["spine5_Tip"] + ".translate", *world(0, 92, 0))
        self.assertIn("separated", s.error)
        self.assert_pose(custom)

    def test_spine_straightness_scrub_is_one_reversible_edit(self):
        c, s = self.c, self.session
        self.assertEqual(s.spine_straightness, 0)
        s.begin_spine_drag()
        try:
            for percent in (50, 100, 0, 37, 100, 25, 0, 100, 50, 50):
                s.set_spine_straightness(percent)
                self.assertEqual(s.spine_straightness, percent)
                # This fixture starts with a vertical endpoint line and
                # signed depth offsets -1, +2 and +1 at unequal heights.
                remaining = 1 - percent / 100
                self.assert_position("spine1", world(0, 98, -remaining))
                self.assert_position("spine3", world(0, 112, 2 * remaining))
                self.assert_position("spine5", world(0, 130, remaining))
        finally:
            s.end_spine_drag()
        self.assertEqual(len(s.history), 1)
        halfway = self.matrices()
        for key, matrix in halfway.items():
            if key in ("spine1", "spine3", "spine5"):
                self.assertLess(math.dist(matrix[:12], self.initial[key][:12]), 1e-7, key)
            else:
                self.assertLess(math.dist(matrix, self.initial[key]), 1e-7, key)
        c.undo()
        self.assertEqual(s.spine_straightness, 0)
        self.assert_pose(self.initial)
        c.redo()
        self.assertEqual(s.spine_straightness, 50)
        self.assert_pose(halfway)
        s.set_spine_straightness(0)
        self.assert_pose(self.initial)

    def test_spine_straightness_tracks_a_moving_line(self):
        c, s = self.c, self.session
        s.set_spine_straightness(50)
        c.setAttr(s.controls["pelvis"] + ".translate", *world(2, 96, 3))
        c.setAttr(s.controls["spine5_Tip"] + ".translate", *world(-1, 151, -2))
        self.assertFalse(s.error)
        self.assertEqual(s.spine_straightness, 50)
        # The original 12%, 40%, 76% heights now span a tilted 55-unit torso.
        halfway = self.matrices()
        for percent, depths in ((50, (1.9, 2, -.3)), (100, (2.4, 1, -.8)), (0, (1.4, 3, .2))):
            if percent != 50:
                s.set_spine_straightness(percent)
            self.assert_position("spine1", world(1.64, 102.6, depths[0]))
            self.assert_position("spine3", world(.8, 118, depths[1]))
            self.assert_position("spine5", world(-.28, 137.8, depths[2]))
            self.assert_position("pelvis", world(2, 96, 3))
            self.assert_position("spine5_Tip", world(-1, 151, -2))
        s.set_spine_straightness(50)
        self.assert_pose(halfway)

    def test_manual_spine_edit_establishes_new_slider_origin(self):
        c, s = self.c, self.session
        s.set_spine_straightness(50)
        halfway = self.matrices()
        c.setAttr(s.controls["spine3"] + ".translate", *world(2, 114, -2))
        self.assertEqual(s.spine_straightness, 0)
        custom = self.matrices()
        c.undo()
        self.assertEqual(s.spine_straightness, 50)
        self.assert_pose(halfway)
        c.redo()
        self.assertEqual(s.spine_straightness, 0)
        self.assert_pose(custom)
        s.set_spine_straightness(100)
        self.assert_position("spine3", world(0, 114, 0))
        s.set_spine_straightness(50)
        self.assert_position("spine1", world(0, 98, -.25))
        self.assert_position("spine3", world(1, 114, -1))
        self.assert_position("spine5", world(0, 130, .25))
        s.set_spine_straightness(0)
        self.assert_pose(custom)

    def test_blocked_spine_slider_preserves_curve_and_value(self):
        c, s = self.c, self.session
        s.set_spine_straightness(25)
        accepted = self.matrices()
        for node in (s.controls["spine3"], s.nodes["spine5"]):
            plug = node + ".translateZ"
            c.setAttr(plug, lock=True)
            try:
                with self.assertRaises(RuntimeError):
                    s.set_spine_straightness(100)
                self.assertEqual(s.spine_straightness, 25)
                self.assertEqual(len(s.history), 1)
                self.assert_pose(accepted)
            finally:
                c.setAttr(plug, lock=False)
        s.set_spine_straightness(0)
        self.assert_pose(self.initial)

    def test_midpoint_and_shared_frame_from_either_neck_endpoint(self):
        c, s = self.c, self.session
        for role, target, expected in (
                ("neck1", world(0, 149, -2), world(0, 157, -1)),
                ("head1", world(0, 166, 3), world(0, 157.5, .5))):
            c.setAttr(s.controls[role] + ".translate", *target)
            self.assertFalse(s.error)
            self.assert_position("neck2", expected)
            pose = self.matrices()
            self.assertLess(math.dist(pose["neck1"][:12], pose["neck2"][:12]), 1e-7)
            self.assertEqual(c.getAttr(s.nodes["neck2"] + ".rotate")[0], (0, 0, 0))
            self.assertEqual(s.history[-1]["event"]["direct"], [role])
            self.assertIn("neck2", s.history[-1]["event"]["dependent"])
            c.undo()
            c.redo()
            self.assert_pose(pose)
        s.discard()
        self.assert_pose(self.initial)

    def test_hand_tip_keeps_wrist_curves_and_digits_still_while_aiming(self):
        c, s = self.c, self.session
        s.mode = "Mirror Delta"
        s.options["preserve_distal"] = False
        wrists = [group[side + "hand"] for side in ("l_", "r_")
                  for group in (s.controls, s.move_all_controls, s.limb_controls)]

        def vertices():
            return [v for shape in c.listRelatives(wrists, shapes=True, fullPath=True)
                    for v in c.xform(shape + ".cv[*]", query=True, worldSpace=True, translation=True)]

        original = vertices()
        for source in ("l_", "r_"):
            c.move(.25, .6, -.35, s.controls[source + "handTip"], worldSpace=True, relative=True)
            self.assertFalse(s.error)
            moved = self.matrices()
            for role in s.nodes:
                if not role.endswith("_handTip"):
                    self.assert_position(role, self.initial[role][12:15])
            for side, sign in (("l_", 1), ("r_", -1)):
                wrist = moved[side + "hand"]
                tip = moved[side + "handTip"][12:15]
                distance = math.dist(tip, wrist[12:15])
                self.assertGreater(math.dist(tip, self.initial[side + "handTip"][12:15]), .5)
                expected = [sign * (t - w) / distance for t, w in zip(tip, wrist[12:15])]
                self.assertLess(math.dist(wrist[:3], expected), 1e-6)
                palm = moved[side + "handTip"]
                self.assertLess(math.dist(palm[:3], expected), 1e-6)
                # These two joints started with parallel X but different roll.
                roll = math.radians(173 if sign < 0 else 8)
                self.assertAlmostEqual(sum(a * b for a, b in zip(wrist[4:7], palm[4:7])),
                                       math.cos(roll), places=6)
                for group in (s.controls, s.move_all_controls, s.limb_controls):
                    axes = c.xform(group[side + "hand"], query=True, worldSpace=True, matrix=True)
                    self.assertLess(math.dist(axes, wrist), 1e-6)
            self.assertLess(math.dist(original, vertices()), 1e-6)
            c.undo()
            self.assert_pose(self.initial)
            self.assertLess(math.dist(original, vertices()), 1e-6)
            c.redo()
            self.assert_pose(moved)
            self.assertLess(math.dist(original, vertices()), 1e-6)
            c.undo()
            self.assert_pose(self.initial)

    def test_move_all_limb_and_local_handles(self):
        c, s = self.c, self.session
        self.assertEqual(set(s.move_all_controls), {"l_hand", "r_hand", "l_ankle", "r_ankle"})
        s.set_visibility("Hands", False)
        for base, middle, end, child in (("upperarm", "lowerarm", "hand", "index_04"),
                                          ("thigh", "knee", "ankle", "toeTip")):
            with self.subTest(end=end):
                key = "r_" + end
                boxes = c.listRelatives(s.move_all_controls[key], shapes=True, fullPath=True)
                self.assertTrue(boxes)
                self.assertTrue(all(c.getAttr(shape + ".alwaysDrawOnTop") for shape in boxes))
                s.mode = "Mirror Delta"
                s.options["preserve_distal"] = False
                before = self.matrices()
                c.move(.2, .75, 1.4, s.move_all_controls[key], worldSpace=True, relative=True)
                self.assertFalse(s.error)
                event = s.history[-1]["event"]
                self.assertEqual(event["command"], "Move All")
                self.assertEqual(event["direct"], [key])
                self.assertEqual(event["mirrored"], ["l_" + end])
                for side, delta in (("r_", (.2, .75, 1.4)), ("l_", (-1.4, .75, .2))):
                    a, b, d = (before[side + k][12:15] for k in (base, middle, end))
                    weight = math.dist(a, b) / (math.dist(a, b) + math.dist(b, d))
                    self.assert_position(side + base, a)
                    self.assert_position(side + middle, [v + x * weight for v, x in zip(b, delta)])
                    self.assertIn(side + middle, event["dependent"])
                    self.assertIn(side + child, event["dependent"])
                    for role, node in s.nodes.items():
                        if role == side + end or node.startswith(s.nodes[side + end] + "|"):
                            point = before[role][12:15]
                            self.assert_position(role, [v + x for v, x in zip(point, delta)])
                after = self.matrices()
                c.undo()
                self.assert_pose(before)
                c.redo()
                self.assert_pose(after)
                s.mode = "Off"
                c.move(.3, -.7, .45, s.controls[key], worldSpace=True, relative=True)
                self.assertFalse(s.error)
                self.assert_position(key, [v + x for v, x in zip(after[key][12:15], (.3, -.7, .45))])
                self.assert_position("r_" + middle, after["r_" + middle][12:15])
                self.assert_position("r_" + child, after["r_" + child][12:15])
                for node in (s.move_all_controls[key], s.controls[key]):
                    self.assertLess(math.dist(c.xform(node, q=True, ws=True, m=True),
                                              self.matrices()[key]), 1e-6)
                c.undo()
                self.assert_pose(after)
                c.undo()
                self.assert_pose(before)

    def test_limb_and_foot_handles_share_motion_only_with_the_middle_joint(self):
        c, s = self.c, self.session
        s.mode = "Mirror Delta"
        s.options["preserve_distal"] = False
        # On this turned skeleton the lateral axis is (.8, 0, .6).
        delta, reflected = (.2, .75, 1.4), (-1.4, .75, .2)
        for handles, base, middle, end in ((s.limb_controls, "upperarm", "lowerarm", "hand"),
                                           (s.limb_controls, "thigh", "knee", "ankle"),
                                           (s.foot_controls, "ankle", "toe", "toeTip")):
            for source, opposite in (("l_", "r_"), ("r_", "l_")):
                with self.subTest(driver=source + end):
                    key = source + end
                    c.move(*delta, handles[key], worldSpace=True, relative=True)
                    self.assertFalse(s.error)
                    event = s.history[-1]["event"]
                    self.assertEqual(event["direct"], [key])
                    self.assertEqual(event["mirrored"], [opposite + end])
                    for side, offset in ((source, delta), (opposite, reflected)):
                        a, b, d = (self.initial[side + k][12:15] for k in (base, middle, end))
                        upper, lower = math.dist(a, b), math.dist(b, d)
                        weight = upper / (upper + lower)
                        self.assert_position(side + base, a)
                        self.assert_position(side + middle, [v + x * weight for v, x in zip(b, offset)])
                        self.assert_position(side + end, [v + x for v, x in zip(d, offset)])
                        self.assertIn(side + middle, event["dependent"])
                        for role, node in s.nodes.items():
                            if node.startswith(s.nodes[side + end] + "|"):
                                self.assert_position(role, self.initial[role][12:15])
                                self.assertNotIn(role, event["dependent"])
                    self.assert_position("pelvis", self.initial["pelvis"][12:15])
                    moved = self.matrices()
                    c.undo()
                    self.assert_pose(self.initial)
                    c.redo()
                    self.assert_pose(moved)

                    # A second gesture on the same joint's local handle leaves
                    # the hinge where the group gesture put it, including toes.
                    c.move(0, .35, 0, s.controls[key], worldSpace=True, relative=True)
                    self.assertFalse(s.error)
                    for side in (source, opposite):
                        self.assert_position(side + middle, moved[side + middle][12:15])
                        x, y, z = moved[side + end][12:15]
                        self.assert_position(side + end, (x, y + .35, z))
                    c.undo()
                    self.assert_pose(moved)
                    c.undo()
                    self.assert_pose(self.initial)

    def test_limb_and_foot_selected_mirror_and_reset_scope(self):
        c, s = self.c, self.session
        s.mode = "Off"
        s.options["preserve_distal"] = False
        for handles, middle, end, fixed in ((s.limb_controls, "lowerarm", "hand", "index_05"),
                                            (s.limb_controls, "knee", "ankle", "toe"),
                                            (s.foot_controls, "toe", "toeTip", "ankle")):
            with self.subTest(end=end):
                key = "l_" + end
                c.select(handles[key], replace=True)
                self.assertEqual(s.selected(), [key])
                c.move(.45, .8, -.2, handles[key], worldSpace=True, relative=True)
                self.assertFalse(s.error)
                moved = self.matrices()
                for part in (middle, end):
                    self.assert_position("r_" + part, self.initial["r_" + part][12:15])
                s.mirror("Mirror Selected to Opposite Side")
                for part in (middle, end):
                    x, y, z = moved["l_" + part][12:15]
                    distance = (x - 20) * .8 + (z - 8) * .6
                    self.assert_position("r_" + part, (x - 1.6 * distance, y, z - 1.2 * distance))
                    self.assert_position("l_" + part, (x, y, z))
                self.assert_position("r_" + fixed, self.initial["r_" + fixed][12:15])
                c.undo()
                self.assert_pose(moved)
                s.reset_selected()
                for part in (middle, end, fixed):
                    self.assert_position("l_" + part, self.initial["l_" + part][12:15])
                c.undo()
                self.assert_pose(moved)
                c.undo()
                self.assert_pose(self.initial)

    def test_limb_and_foot_locked_opposite_follower_is_atomic(self):
        c, s = self.c, self.session
        s.options["preserve_distal"] = False
        s.mode = "Mirror Delta"
        for handle, follower in ((s.limb_controls["l_hand"], "r_lowerarm"),
                                 (s.limb_controls["r_ankle"], "l_knee"),
                                 (s.foot_controls["l_toeTip"], "r_toe")):
            with self.subTest(follower=follower):
                plug = s.controls[follower] + ".translateY"
                c.setAttr(plug, lock=True)
                try:
                    c.move(.2, .6, -.3, handle, worldSpace=True, relative=True)
                    self.assertTrue(s.error)
                    self.assertFalse(s.history)
                    self.assert_pose(self.initial)
                finally:
                    c.setAttr(plug, lock=False)

    def test_limb_and_foot_visibility_and_reselection(self):
        c, s = self.c, self.session
        arm = s.limb_controls["r_hand"]
        leg = s.limb_controls["l_ankle"]
        foot = s.foot_controls["r_toeTip"]
        for region, handles in (("Arms", [arm]), ("Legs", [leg, foot])):
            s.set_visibility(region, False)
            for node in (arm, leg, foot):
                self.assertEqual(c.getAttr(node + ".visibility"), node not in handles)
            s.set_visibility(region, True)
            for node in handles:
                self.assertTrue(c.getAttr(node + ".visibility"))
                shapes = c.listRelatives(node, shapes=True, fullPath=True)
                self.assertTrue(shapes)
                self.assertTrue(all(c.getAttr(shape + ".alwaysDrawOnTop") for shape in shapes))
        c.select([arm, leg, foot], replace=True)
        self.assertEqual(s.selected(), ["r_hand", "l_ankle", "r_toeTip"])
        s.discard()
        self.session = new = self.adjustment.AdjustmentSession(self.body, {}, mesh=s.mesh).enable()
        self.assertEqual(c.ls(selection=True, long=True), [new.limb_controls["r_hand"],
                                                          new.limb_controls["l_ankle"],
                                                          new.foot_controls["r_toeTip"]])

    def test_move_all_rollback_and_reselection(self):
        c, s = self.c, self.session
        box = s.move_all_controls["l_hand"]
        c.select(box, replace=True)
        s.mode = "Mirror Delta"
        plug = s.controls["r_thumb_02"] + ".translateX"
        c.setAttr(plug, lock=True)
        try:
            c.move(.3, .4, .5, box, worldSpace=True, relative=True)
            self.assertTrue(s.error)
            self.assert_pose(self.initial)
            self.assertFalse(s.history)
        finally:
            c.setAttr(plug, lock=False)
        s.set_visibility("Arms", False)
        self.assertFalse(c.getAttr(box + ".visibility"))
        s.set_visibility("Arms", True)
        c.select(box, replace=True)
        s.discard()
        self.session = new = self.adjustment.AdjustmentSession(self.body, {}, mesh=s.mesh).enable()
        self.assertEqual(c.ls(selection=True, long=True), [new.move_all_controls["l_hand"]])
        self.assertEqual(new.selected(), ["l_hand"])

    def test_move_all_forearm_twists_use_signed_x(self):
        c, s = self.c, self.session
        for driver in (s.move_all_controls["r_hand"], s.controls["r_hand"]):
            c.move(2.4, -1.2, .7, driver, worldSpace=True, relative=True)
            self.assertFalse(s.error)
            matrices = self.matrices()
            elbow = matrices["r_lowerarm"]
            length = math.dist(elbow[12:15], matrices["r_hand"][12:15])
            stations = []
            for i in range(1, 5):
                key = f"r_lowerarm{i}_twist"
                offset = c.getAttr(s.nodes[key] + ".translate")[0]
                self.assertEqual(offset[1:], (0, 0))
                self.assertEqual(c.getAttr(s.nodes[key] + ".rotate")[0], (0, 0, 0))
                self.assertLess(math.dist(matrices[key][:12], elbow[:12]), 1e-7)
                self.assertTrue(-length < offset[0] < 0)
                stations.append(-offset[0])
            self.assertEqual(stations, sorted(stations))

    def test_move_all_reset_and_mirror_scope(self):
        c, s = self.c, self.session
        s.mode = "Off"  # The one-shot mirror needs a unilateral starting edit.
        box = s.move_all_controls["l_hand"]
        c.select(box, replace=True)
        c.move(.25, .5, -.6, box, worldSpace=True, relative=True)
        self.assertFalse(s.error)
        moved = self.matrices()
        s.mirror("Mirror Selected to Opposite Side")
        for part in ("lowerarm", "hand", "thumb_03", "index_05"):
            point = moved["l_" + part][12:15]
            distance = (point[0] - 20) * .8 + (point[2] - 8) * .6
            self.assert_position("r_" + part, (point[0] - 1.6 * distance,
                                               point[1], point[2] - 1.2 * distance))
        c.undo()
        self.assert_pose(moved)
        s.reset_selected()
        for part in ("lowerarm", "hand", "thumb_03", "index_05"):
            self.assert_position("l_" + part, self.initial["l_" + part][12:15])
        c.undo()
        self.assert_pose(moved)

    def test_shortened_twists_stay_ordered_and_return(self):
        c, s = self.c, self.session
        start, end = s.points["l_lowerarm"], s.points["l_hand"]
        length = math.dist(start, end)
        for factor in (.1, 1.0):
            point = [a + factor * (b - a) for a, b in zip(start, end)]
            c.move(*point, s.controls["l_hand"], worldSpace=True, absolute=True)
            self.assertFalse(s.error)
            stations = [c.getAttr(s.nodes[f"l_lowerarm{i}_twist"] + ".translateX")
                        for i in range(1, 5)]
            self.assertTrue(all(0 < a < b < length * factor for a, b in zip(stations, stations[1:])))
        for i in range(1, 5):
            role = f"l_lowerarm{i}_twist"
            self.assert_position(role, self.initial[role][12:15])

    def test_twist_weights_and_inherited_roll(self):
        c, s = self.c, self.session
        s.mode = "Mirror Delta"
        c.undoInfo(openChunk=True, chunkName="Thigh drag")
        s.begin_drag()
        try:
            for height in (91, 93, 94, 94):
                c.setAttr(s.controls["r_thigh"] + ".translateY", height)
                self.assertFalse(s.error)
        finally:
            s.end_drag()
            c.undoInfo(closeChunk=True)
        after = self.matrices()
        for side, sign in (("l_", 1), ("r_", -1)):
            thigh, knee = side + "thigh", side + "knee"
            start, end = after[thigh][12:15], after[knee][12:15]
            length = math.dist(start, end)
            growth = length - math.dist(self.initial[thigh][12:15], self.initial[knee][12:15])
            for i in range(1, 5):
                key = side + "thigh_twist" + str(i)
                station = math.dist(self.initial[thigh][12:15], self.initial[key][12:15]) + (i - 1) * growth / 4
                self.assert_position(key, [a + (b - a) * station / length for a, b in zip(start, end)])
                local = c.getAttr(s.nodes[key] + ".translate")[0]
                self.assertAlmostEqual(local[0], sign * station, places=7)
                self.assertEqual(local[1:], (0, 0))
                self.assertLess(math.dist(after[key][:12], after[side + "thigh"][:12]), 1e-7)
                self.assertEqual(c.getAttr(s.nodes[key] + ".rotate")[0], (0, 0, 0))
        c.undo()
        self.assert_pose(self.initial)
        c.redo()
        self.assert_pose(after)

        # Pull the thigh exactly four units away from the stationary knee.
        # With no swing, the four world displacements are 100%, 75%, 50%, 25%.
        start, end = after["r_thigh"][12:15], after["r_knee"][12:15]
        axis = [(a - b) / math.dist(start, end) for a, b in zip(start, end)]
        c.setAttr(s.controls["r_thigh"] + ".translate", *[a + 4 * d for a, d in zip(start, axis)])
        self.assertFalse(s.error)
        self.assert_position("r_knee", end)
        extended = self.matrices()
        for i, distance in enumerate((4, 3, 2, 1), 1):
            key = "r_thigh_twist" + str(i)
            self.assert_position(key, [a + distance * d for a, d in zip(after[key][12:15], axis)])
            self.assertEqual(c.getAttr(s.nodes[key] + ".translate")[0][1:], (0, 0))
            self.assertLess(math.dist(extended[key][:12], extended["r_thigh"][:12]), 1e-7)
        c.undo()
        self.assert_pose(after)

        s.options["twists"] = False
        c.move(.1, 0, -.7, s.controls["r_knee"], relative=True, worldSpace=True)
        self.assertFalse(s.error)
        locked_positions = self.matrices()
        new_end = locked_positions["r_knee"][12:15]
        length = math.dist(start, new_end)
        for i in range(1, 5):
            key = "r_thigh_twist" + str(i)
            station = math.dist(start, after[key][12:15])
            self.assert_position(key, [a + (b - a) * station / length for a, b in zip(start, new_end)])
            local = c.getAttr(s.nodes[key] + ".translate")[0]
            self.assertAlmostEqual(local[0], -station, places=7)
            self.assertEqual(local[1:], (0, 0))
            self.assertLess(math.dist(locked_positions[key][:12], locked_positions["r_thigh"][:12]), 1e-7)

    def test_handle_axes_follow_joint_rotation_and_aim(self):
        c, s = self.c, self.session

        def assert_aligned():
            for key in ("neck1", "neck2", "head1"):
                joint, handle = (c.xform(node, query=True, worldSpace=True, matrix=True)
                                 for node in (s.nodes[key], s.controls[key]))
                self.assert_position(key, joint[12:15])
                for i in (0, 4, 8):
                    a, b = joint[i:i + 3], handle[i:i + 3]
                    expected = [v / math.hypot(*a) for v in a]
                    actual = [v / math.hypot(*b) for v in b]
                    self.assertLess(math.dist(actual, expected), 1e-6, (key, i))

        c.setAttr(s.nodes["neck1"] + ".rotateX", 15)
        self.assertFalse(s.error)
        rotated = self.matrices()
        assert_aligned()
        delta = (.25, .5, 1)
        c.move(*delta, s.controls["head1"], relative=True, worldSpace=True)
        self.assertFalse(s.error)
        self.assert_position("head1", [a + b for a, b in zip(rotated["head1"][12:15], delta)])
        aimed = self.matrices()
        self.assertGreater(math.dist(rotated["neck1"][:3], aimed["neck1"][:3]), .1)
        assert_aligned()
        c.undo()
        self.assert_pose(rotated)
        assert_aligned()
        c.redo()
        self.assert_pose(aimed)
        assert_aligned()

    def test_visible_handles_and_direct_rotation(self):
        c, s = self.c, self.session
        for node in s.controls.values():
            shapes = c.listRelatives(node, shapes=True, fullPath=True)
            self.assertEqual(len(shapes), 3)
            for shape in shapes:
                self.assertEqual(c.nodeType(shape), "nurbsCurve")
                self.assertTrue(c.getAttr(shape + ".alwaysDrawOnTop"))
        c.setAttr(s.nodes["neck1"] + ".rotateX", 2.5)
        first = self.matrices()
        self.assert_position("head1", first["head1"][12:15])
        c.setAttr(s.nodes["neck1"] + ".rotateX", 0)
        self.assert_pose(self.initial)
        c.undo()
        self.assert_pose(first)
        c.redo()
        self.assert_pose(self.initial)
        c.setAttr(s.nodes["neck1"] + ".rotateX", -1)
        manual = self.matrices()
        result = s.apply()
        self.assert_pose(manual)
        self.assertEqual(result["events"][0]["direct"], ["neck1"])
        self.assertEqual(result["events"][0]["component"], "rotate")
        self.assertIn("head1", result["events"][0]["dependent"])

    def test_absolute_selection_and_off(self):
        c, s = self.c, self.session
        s.mode = "Off"
        c.setAttr(s.controls["l_knee"] + ".translateY", 48)
        self.assert_position("r_knee", world(-9, 45, 3))
        before = self.matrices()
        c.select(s.controls["l_knee"], replace=True)
        s.mirror("Mirror Selected to Opposite Side")
        self.assert_position("r_knee", world(-8, 48, 2))
        self.assert_position("r_thigh", world(-9, 90, 0))
        mirrored = self.matrices()
        c.undo()
        self.assert_pose(before)
        c.redo()
        self.assert_pose(mirrored)
        s.mode = "Mirror Absolute"
        c.setAttr(s.controls["r_lowerarm"] + ".translate", *world(-38, 138, -4))
        self.assert_position("l_lowerarm", world(38, 138, -4))
        self.assert_position("r_lowerarm", world(-38, 138, -4))
        c.undo()
        self.assert_pose(mirrored)

    def test_drag_samples_restore_together(self):
        c, s = self.c, self.session
        s.mode = "Mirror Delta"
        # Represent an interactive gesture with several translate samples
        # inside a single native undo entry.
        c.undoInfo(openChunk=True, chunkName="Knee drag")
        s.begin_drag()
        try:
            for value in (48.0, 49.5, 48.5):
                c.setAttr(s.controls["l_knee"] + ".translateY", value)
                self.assert_position("r_knee", world(-9, value - 2, 3))
        finally:
            s.end_drag()
            c.undoInfo(closeChunk=True)
        self.assertEqual(len(s.history), 1)
        after = self.matrices()
        c.undo()
        self.assert_pose(self.initial)
        c.redo()
        self.assert_pose(after)

    def test_failed_command_does_not_consume_previous_undo(self):
        c, s = self.c, self.session
        c.select(s.controls["l_knee"], replace=True)
        s.mirror("Mirror Left to Right")
        self.assert_position("r_knee", world(-8, 47, 2))
        previous = self.matrices()
        plug = s.controls["r_thigh"] + ".translateY"
        c.setAttr(plug, lock=True)
        with self.assertRaises(RuntimeError):
            s.mirror("Mirror Left to Right", "Anatomical Region", "Legs")
        self.assert_pose(previous)
        # This undoes either the failed command's revision or the plug lock.
        # In both cases the earlier successful mirror must still be applied.
        c.undo()
        self.assert_pose(previous)
        self.assertEqual(len(s.history), 1)
        c.redo()
        self.assert_pose(previous)
        self.assertEqual(len(s.history), 1)

    def test_locked_control_and_joint_are_atomic(self):
        c, s = self.c, self.session
        s.mode = "Mirror Delta"
        for target in (s.controls["r_knee"], s.nodes["r_knee"]):
            c.setAttr(target + ".translateY", lock=True)
            try:
                c.setAttr(s.controls["l_knee"] + ".translateY", 49)
                self.assertIn(target, s.error)
                self.assert_pose(self.initial)
                self.assertFalse(s.history)
                c.undo()
                self.assert_pose(self.initial)
                c.redo()
                self.assert_pose(self.initial)
                self.assertFalse(s.history)
            finally:
                c.setAttr(target + ".translateY", lock=False)
        c.setAttr(s.controls["l_knee"] + ".translateY", 49)
        self.assertFalse(s.error)
        self.assert_position("r_knee", world(-9, 47, 3))
        c.undo()
        self.assert_pose(self.initial)

    def test_adjustment_tool_and_handle_selection(self):
        c = self.c
        self.session.discard()
        mesh = self.session.mesh
        joint = self.session.nodes["r_knee"]
        c.select(joint, replace=True)
        tool = ["RotateSuperContext"]

        def _activate(context):
            tool[0] = context

        with patch.object(c, "currentCtx", side_effect=lambda: tool[0]), \
                patch.object(c, "contextInfo", return_value=True), \
                patch.object(c, "setToolTo", side_effect=_activate):
            self.session = s = self.adjustment.AdjustmentSession(self.body, {}, mesh=mesh).enable()
            self.assertEqual(tool[0], "moveSuperContext")
            self.assertEqual(s.selected(), ["r_knee"])
            c.undo()
            self.assertFalse(s.active)
            self.assertEqual(tool[0], "RotateSuperContext")
            self.assertEqual(c.ls(selection=True, long=True), [joint])
            tool[0] = "selectSuperContext"
            c.redo()
            self.assertTrue(s.active)
            self.assertEqual(tool[0], "moveSuperContext")
            self.assertEqual(s.selected(), ["r_knee"])
            with patch.object(s, "validate", side_effect=ValueError("blocked")):
                with self.assertRaises(ValueError):
                    s.apply()
            self.assertEqual(tool[0], "moveSuperContext")
            self.assertEqual(s.selected(), ["r_knee"])
            tool[0] = "scaleSuperContext"
            s.apply()
            self.assertEqual(tool[0], "selectSuperContext")
            self.assertEqual(c.ls(selection=True, long=True), [joint])
            c.undo()
            self.assertTrue(s.active)
            self.assertEqual(tool[0], "moveSuperContext")
            self.assertEqual(s.selected(), ["r_knee"])
            s.discard()
            self.assertEqual(tool[0], "selectSuperContext")
            self.assertEqual(c.ls(selection=True, long=True), [joint])

    def test_initial_control_visibility_and_mesh_selection(self):
        c = self.c
        self.session.discard()
        mesh = self.session.mesh
        c.select(mesh, replace=True)
        self.session = s = self.adjustment.AdjustmentSession(self.body, {}, mesh=mesh).enable()
        self.assertEqual(s.selected(), ["pelvis"])
        s.discard()
        self.assertEqual(c.ls(selection=True, long=True), [mesh])

        c.select(s.nodes["l_knee"], replace=True)
        self.session = s = self.adjustment.AdjustmentSession(self.body, {}, mesh=mesh)
        s.visible_regions = {"Hands"}
        s.enable()
        self.assertEqual(len(s.selected()), 1)
        key = s.selected()[0]
        self.assertEqual(s.regions[key], "Hands")
        self.assertTrue(c.getAttr(s.controls[key] + ".visibility"))
        # Leave an explicit non-rig selection made during the session intact.
        c.select(mesh, replace=True)
        s.discard()
        self.assertEqual(c.ls(selection=True, long=True), [mesh])

    def test_remember_control_selection_after_apply_and_discard(self):
        c = self.c
        self.session.discard()
        mesh = self.session.mesh
        original = self.session.nodes["r_knee"]
        c.select(original, replace=True)
        self.session = s = self.adjustment.AdjustmentSession(self.body, {}, mesh=mesh).enable()
        keys = ["r_hand", "l_index_03", "neck1"]
        c.select([s.controls[k] for k in keys], replace=True)
        s.apply()
        self.assertEqual(c.ls(selection=True, long=True), [original])
        c.undo()
        self.assertEqual(s.selected(), keys)
        c.redo()
        self.assertEqual(c.ls(selection=True, long=True), [original])

        # Force the recreated rig to use different transform paths.
        c.createNode("transform", name=s.group.rsplit("|", 1)[-1], skipSelect=True)
        self.session = resumed = self.adjustment.AdjustmentSession(self.body, {}, mesh=mesh).enable()
        self.assertNotEqual(resumed.group, s.group)
        self.assertEqual(resumed.selected(), keys)
        self.assertFalse(resumed.history)
        c.select([resumed.controls[k] for k in reversed(keys)], replace=True)
        resumed.discard()

        c.select(mesh, replace=True)
        self.session = filtered = self.adjustment.AdjustmentSession(self.body, {}, mesh=mesh)
        filtered.visible_regions = {"Head", "Arms"}
        filtered.enable()
        self.assertEqual(filtered.selected(), ["neck1", "r_hand"])
        filtered.discard()
        self.assertEqual(c.ls(selection=True, long=True), [mesh])
        c.select(filtered.nodes["l_thigh"], replace=True)
        self.session = self.adjustment.AdjustmentSession(self.body, {}, mesh=mesh).enable()
        self.assertEqual(self.session.selected(), ["l_thigh"])

    def test_remember_control_selection_per_skeleton(self):
        c, s = self.c, self.session
        c.select(s.controls["r_thumb_02"], replace=True)
        s.discard()
        root = self.body["Reference"]
        other = c.ls(c.duplicate(root, returnRootsOnly=True)[0], long=True)[0]
        other_body = {slot: path.replace(root, other, 1) for slot, path in self.body.items()}
        c.select(s.mesh, replace=True)
        self.session = second = self.adjustment.AdjustmentSession(other_body, {}, mesh=s.mesh).enable()
        self.assertEqual(second.selected(), ["pelvis"])
        c.select(second.controls["l_knee"], replace=True)
        second.discard()
        self.session = self.adjustment.AdjustmentSession(self.body, {}, mesh=s.mesh).enable()
        self.assertEqual(self.session.selected(), ["r_thumb_02"])

    def test_move_space_follows_rig_lifetime(self):
        # Standalone Maya has no Move context. Exercise the real rig and its
        # native undo callbacks with just the context query/edit substituted.
        c = self.c
        self.session.discard()
        mesh = self.session.mesh
        state = dict(mode=2, orientAxes=(0.1, -0.3, 0.45))

        def _move_context(name, exists=False, query=False, edit=False, **flags):
            if name != "Move":
                raise RuntimeError("Unexpected context " + name)
            if exists:
                return True
            if query:
                return state[next(iter(flags))]
            if edit:
                state.update(flags)

        with patch.object(c, "manipMoveContext", side_effect=_move_context):
            self.session = s = self.adjustment.AdjustmentSession(self.body, {}, mesh=mesh).enable()
            self.assertEqual(state["mode"], 0)
            c.undo()
            self.assertFalse(s.active)
            self.assertEqual(state["mode"], 2)
            state["mode"] = 1
            c.redo()
            self.assertTrue(s.active)
            self.assertEqual(state["mode"], 0)
            with patch.object(s, "validate", side_effect=ValueError("blocked")):
                with self.assertRaises(ValueError):
                    s.apply()
            self.assertTrue(s.active)
            self.assertEqual(state["mode"], 0)
            s.apply()
            self.assertEqual(state["mode"], 1)
            state["mode"] = 6
            original = state.copy()
            c.undo()
            self.assertTrue(s.active)
            self.assertEqual(state["mode"], 0)
            state.update(mode=6, orientAxes=(0.8, 0.4, 0.2))
            c.redo()
            self.assertFalse(s.active)
            self.assertEqual(state, original)
            c.undo()
            self.assertEqual(state["mode"], 0)
            s.discard()
            self.assertEqual(state, original)

            # Object is a valid saved value, even if changed during the session.
            state["mode"] = 0
            self.session = self.adjustment.AdjustmentSession(self.body, {}, mesh=mesh).enable()
            state["mode"] = 2
            c.file(new=True, force=True)
            self.assertFalse(self.session.active)
            self.assertEqual(state["mode"], 0)

    def _session_with_helper(self):
        c = self.c
        self.session.discard()
        helper = c.createNode("joint", name="secondary", parent=self.body["Spine2"])
        c.setAttr(helper + ".rotateOrder", 4)
        c.setAttr(helper + ".jointOrient", 0, 0, 180)
        c.setAttr(helper + ".rotateAxis", -11, 27, 8)
        c.setAttr(helper + ".rotate", 23, 0, 41)
        c.setAttr(helper + ".translate", 5, 2, 1)
        child = c.createNode("joint", name="terminal", parent=helper)
        c.setAttr(child + ".translateX", 4)
        self.session = self.adjustment.AdjustmentSession(self.body, {}, mesh=self.session.mesh).enable()
        return helper, child

    def test_studio_apply_preserves_helper_frames_and_replays_offsets(self):
        c = self.c
        helper, child = self._session_with_helper()
        s = self.session
        c.move(.1, .02, 0, s.controls["l_knee"], relative=True, worldSpace=True)
        before = self.adjustment._channels([helper])
        matrices = {node: self.adjustment._world(node) for node in (helper, child)}
        edited = self.matrices()

        def check_frames():
            self.assert_pose(edited)
            for node in matrices:
                self.assertLess(math.dist(matrices[node], self.adjustment._world(node)), 1e-6)

        def check_offsets(*args, **kwargs):
            self.assertTrue(kwargs["validate_orientations"])
            for attr in ("jointOrient", "rotateAxis"):
                self.assertEqual(c.getAttr(helper + "." + attr)[0], (0, 0, 0))
            check_frames()

        placer = self.adjustment.placer
        with patch.object(placer, "is_studio_template_skeleton", return_value=True), \
                patch.object(placer, "validate_studio_final_joint_placement", side_effect=check_offsets) as validate:
            result = s.apply()
            validate.assert_called_once()
        self.assertTrue(result["events"])
        self.assertEqual(c.undoInfo(query=True, undoName=True), "Apply Adjustments")
        check_frames()
        c.undo()
        self.assertTrue(s.active)
        self.assertEqual(self.adjustment._channels([helper]), before)
        check_frames()
        c.redo()
        self.assertFalse(s.active)
        check_offsets(validate_orientations=True)

    def test_failed_studio_apply_keeps_edits_and_protected_channels(self):
        c = self.c
        helper, child = self._session_with_helper()
        s = self.session
        c.move(.1, .02, 0, s.controls["l_knee"], relative=True, worldSpace=True)
        edited = self.matrices()
        original = self.adjustment._channels([helper, child])
        placer = self.adjustment.placer
        with patch.object(placer, "is_studio_template_skeleton", return_value=True):
            c.setAttr(helper + ".rotateX", lock=True)
            with self.assertRaisesRegex(RuntimeError, "Locked or driven"):
                s.apply()
            self.assertTrue(c.getAttr(helper + ".rotateX", lock=True))
            c.setAttr(helper + ".rotateX", lock=False)
            with patch.object(s, "validate", side_effect=ValueError("other failure")):
                with self.assertRaisesRegex(ValueError, "other failure"):
                    s.apply()
            self.assertEqual(self.adjustment._channels([helper, child]), original)
            self.assertTrue(s.active)
            self.assert_pose(edited)
            c.setAttr(helper + ".jointOrientZ", 90)
            with self.assertRaisesRegex(RuntimeError, "outside the adjustment rig"):
                s.apply()
            self.assertEqual(c.getAttr(helper + ".jointOrientZ"), 90)
            self.assertTrue(s.active)
            s.discard()
            self.assertEqual(c.getAttr(helper + ".jointOrientZ"), 90)

    def test_discard_undo_apply_and_reopen(self):
        c, s = self.c, self.session
        s.mode = "Mirror Delta"
        c.setAttr(s.controls["r_knee"] + ".translateY", 44)
        self.assert_position("l_knee", world(8, 46, 2))
        edited = self.matrices()
        s.discard()
        self.assertIsNone(self.adjustment.active_session())
        self.assertFalse(c.objExists(s.group))
        self.assert_pose(self.initial)
        c.undo()
        self.assertIs(self.adjustment.active_session(), s)
        self.assert_pose(edited)
        result = s.apply()
        self.assertFalse(c.objExists(s.group))
        self.assertIsNone(self.adjustment.active_session())
        self.assert_pose(edited)
        self.assertEqual(result["events"][0]["direct"], ["r_knee"])
        self.assertEqual(result["events"][0]["mirrored"], ["l_knee"])
        c.undo()
        self.assertIs(self.adjustment.active_session(), s)
        self.assert_pose(edited)
        c.redo()
        self.assertIsNone(self.adjustment.active_session())
        self.assertFalse(c.objExists(s.group))
        self.assert_pose(edited)

    def test_missing_target_and_ambiguous_selection(self):
        c, s = self.c, self.session
        left, right = s.controls["l_knee"], s.controls["r_knee"]
        c.select(clear=True)
        with self.assertRaises(ValueError):
            s.mirror("Mirror Left to Right")
        c.select(left, right)
        with self.assertRaises(ValueError):
            s.mirror("Mirror Selected to Opposite Side")
        self.assert_pose(self.initial)
        s.mode = "Mirror Delta"
        c.delete(right)
        c.setAttr(left + ".translateY", 48)
        self.assertIn("r_knee", s.error)
        self.assertFalse(s.history)
        self.assertEqual(c.getAttr(left + ".translateY"), 47)
        s.discard()
        self.assert_pose(self.initial)

    def test_failed_write_leaves_unrelated_edits_and_prior_pose_intact(self):
        c, s = self.c, self.session
        s.mode = "Mirror Delta"
        c.setAttr(s.controls["l_knee"] + ".translateY", 48)
        c.setAttr(s.nodes["r_hand"] + ".rotateY", 23)
        before = self.matrices()
        original = self.adjustment.frames.cmds.xform

        def fail(node, **kwargs):
            if node == s.nodes["r_knee"] and not kwargs.get("query"):
                raise RuntimeError("interrupted write")
            return original(node, **kwargs)

        with patch.object(self.adjustment.frames.cmds, "xform", side_effect=fail):
            c.setAttr(s.controls["l_knee"] + ".translateY", 49)
        self.assertIn("interrupted write", s.error)
        self.assertEqual(len(s.history), 1)
        for key, matrix in self.matrices().items():
            self.assertLess(math.dist(matrix, before[key]), 1e-6, key)
        self.assertEqual(c.getAttr(s.controls["l_knee"] + ".translateY"), 48)
        self.assertTrue(c.undoInfo(query=True, state=True))
        self.assertFalse(s._busy)
        s.discard()
        self.assertAlmostEqual(c.getAttr(s.nodes["r_hand"] + ".rotateY"), 23)

    def test_temporary_controls_cannot_be_saved(self):
        c, s = self.c, self.session
        with tempfile.TemporaryDirectory() as temp:
            scene = Path(temp) / "pose.ma"
            c.file(rename=str(scene))
            try:
                c.file(save=True, type="mayaAscii", force=True)
            except RuntimeError:
                self.assertIn("before saving", s.error)
            self.assertFalse(scene.exists())
            self.assertTrue(s.active)
            s.discard()
            c.file(save=True, type="mayaAscii", force=True)
            self.assertTrue(scene.is_file())

    def test_new_scene_detaches_listeners(self):
        self.c.file(new=True, force=True)
        self.assertIsNone(self.adjustment.active_session())
        self.assertFalse(self.session.active)


if __name__ == "__main__":
    unittest.main()
