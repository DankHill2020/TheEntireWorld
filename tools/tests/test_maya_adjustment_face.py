"""Run in fresh mayapy with unittest discover -s tests -p test_maya_adjustment_face.py."""

import math
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import test_maya_adjustment_session as session_tests


@unittest.skipUnless(Path(sys.executable).stem.lower() == "mayapy", "requires fresh mayapy")
class FaceAdjustmentTests(unittest.TestCase):
    matrices = session_tests.AdjustmentSessionTests.matrices
    assert_pose = session_tests.AdjustmentSessionTests.assert_pose

    @classmethod
    def setUpClass(cls):
        environment = patch.dict(os.environ, MAYA_SKIP_USERSETUP_PY="1", TC_MAYA_OFFLINE_BATCH="1")
        environment.start()
        cls.addClassCleanup(environment.stop)
        import maya.standalone
        maya.standalone.initialize(name="python")
        cls.addClassCleanup(maya.standalone.uninitialize)
        from maya import cmds
        from maya_tools.Rigging import joint_adjustment
        from maya_tools.Rigging.mocap import setup_hik
        cls.c = cmds
        cls.adjustment = joint_adjustment
        cls.labels = setup_hik.populate_default_face_map_from_scene()

    def setUp(self):
        c = self.c
        c.file(new=True, force=True)
        self.addCleanup(c.file, new=True, force=True)
        c.undoInfo(state=True)
        # A turned, shallow mesh keeps the sampled forehead normal on the front face.
        mesh = c.polyCube(width=100, height=210, depth=20, constructionHistory=False)[0]
        c.move(20, 90, 8, mesh)
        c.setAttr(mesh + ".rotateY", -math.degrees(math.atan2(.6, .8)))
        group = c.createNode("transform")

        def pivot(parent, *point):
            node = c.createNode("joint", name="marker#", parent=parent, skipSelect=True)
            c.xform(node, worldSpace=True, translation=session_tests.world(*point))
            return c.ls(node, long=True)[0]

        root = pivot(group, 0, 0, 0)
        hips = pivot(root, 0, 92, 0)
        neck = pivot(hips, 0, 150, 0)
        head = pivot(neck, 0, 165, 0)
        body = {"Reference": root, "Hips": hips, "Neck": neck, "Head": head,
                "LeftArm": pivot(hips, 18, 143, 0), "RightArm": pivot(hips, -18, 143, 0)}
        face = {}
        self.paths = {}

        def arc(slot, positions):
            roles = self.labels[slot]["joints"]
            self.assertEqual(len(roles), len(positions))
            if slot.endswith("Eyelid"):
                eye = face[slot[:-3]]["joint"]
                origin = c.xform(eye, query=True, worldSpace=True, translation=True)
                paths = []
                for point in positions:
                    parent = pivot(head, 0, 0, 0)
                    c.xform(parent, worldSpace=True, translation=origin)
                    paths.append(pivot(parent, *point))
            else:
                paths = [pivot(head, *point) for point in positions]
            self.paths.update(zip(roles, paths))
            face[slot] = {"joints": paths}

        # Complete HIK order, with independent right-side offsets to detect
        # accidental absolute reflection and loss of the original curvature.
        self.lips = self.labels["LipChain"]["joints"]
        mouth = []
        for i in range(20):
            angle = math.pi * i / 10
            x = -3.7 * math.sin(angle)
            mouth.append((x, 161 + 1.25 * math.cos(angle) + .04 * x, 9 - .07 * x * x))
        arc("LipChain", mouth)
        for slot in ("UpperLipCenter", "LowerLipCenter", "LeftLipCorner", "RightLipCorner"):
            face[slot] = {"joint": self.paths[self.labels[slot]["joint"]]}
        for side, sign, raise_by in (("Left", 1, 0), ("Right", -1, .13)):
            arc(side + "Brow", [(sign * (1.6 + i), 171 + raise_by - .14 * (i - 2) ** 2,
                                8.5 - .06 * i * i) for i in range(5)])
            face[side + "Eye"] = {"joint": pivot(head, sign * 3.5, 168 + raise_by, 6)}
            lid = []
            for i in range(22):
                angle = math.pi * (i / 12 if i <= 12 else 1 + (i - 12) / 10)
                lid.append((sign * (3.5 - 1.7 * math.cos(angle)),
                            168 + raise_by + .84 * math.sin(angle),
                            8.9 - .46 * math.cos(angle) ** 2))
            slot = side + "Eyelid"
            arc(slot, lid)
            for corner in ("inner", "outer"):
                face[slot][corner] = {"joint": self.paths[self.labels[slot][corner]["joint"]]}

        # Deliberately leave misleading template names in this same hierarchy.
        self.decoys = [c.createNode("joint", name=role, parent=head, skipSelect=True)
                       for role in ("l_nostril", "l_lip_corner1", "r_inner_eyelid")]
        for side, sign in (("Left", 1), ("Right", -1)):
            face[side + "Nostril"] = {"joint": pivot(head, sign, 164, 9)}
        self.body, self.face = body, face
        self.session = self.adjustment.AdjustmentSession(body, face, mesh=mesh).enable()
        self.initial = self.matrices()

    def assert_position(self, role, expected):
        s = self.session
        session_tests.AdjustmentSessionTests.assert_position(self, role, expected)
        for handles in (s.surface_controls, s.face_main_controls):
            if role in handles:
                point = self.c.xform(handles[role], query=True, worldSpace=True, translation=True)
                self.assertLess(math.dist(point, expected), 1e-6, role)

    def assert_offset(self, role, delta=(0, 0, 0), weight=1.0):
        origin = self.initial[role][12:15]
        self.assert_position(role, [a + weight * d for a, d in zip(origin, delta)])

    def partial_weight(self, role, delta):
        # Measure world-space motion independently of the ribbon sampler.
        point = self.c.xform(self.session.nodes[role], query=True, worldSpace=True, translation=True)
        weight = math.dist(point, self.initial[role][12:15]) / math.hypot(*delta)
        self.assertGreater(weight, .001, role)
        self.assertLess(weight, .999, role)
        self.assert_offset(role, delta, weight)
        return weight

    def move(self, node, delta):
        self.c.move(*delta, node, worldSpace=True, relative=True)
        self.assertFalse(self.session.error)

    def test_face_defaults_and_mapped_driver_pivots(self):
        c, s = self.c, self.session
        self.assertEqual(s.mode, "Mirror Delta")
        self.assertIn("Face", s.visible_regions)
        expected = {self.lips[i] for i in (0, 2, 5, 8, 10, 12, 15, 18)}
        for side in ("Left", "Right"):
            expected.update(self.labels[side + "Brow"]["joints"])
            lid = self.labels[side + "Eyelid"]["joints"]
            expected.update(lid[i] for i in (0, 3, 6, 9, 12, 15, 18, 20))
        self.assertEqual(set(s.surface_controls), expected)
        self.assertEqual(set(s.face_main_controls), {"c_lower_lip", "l_brow3", "r_brow3"})
        for role, path in self.paths.items():
            self.assertEqual(s.nodes[role], path)
            self.assertTrue(c.getAttr(s.controls[role] + ".visibility"))
            self.assert_offset(role)
        for handles in (s.surface_controls, s.face_main_controls):
            for role, node in handles.items():
                self.assertNotEqual(node, s.controls[role])
                self.assertTrue(c.getAttr(node + ".visibility"))
                shapes = c.listRelatives(node, shapes=True, fullPath=True)
                self.assertTrue(shapes)
                self.assertTrue(all(c.getAttr(shape + ".alwaysDrawOnTop") for shape in shapes))

    def test_custom_face_slots_and_tip_parents_override_template_names(self):
        s, c = self.session, self.c
        for key in ("l_nostril", "l_lip_corner1", "r_inner_eyelid"):
            self.assertTrue(s.nodes[key].split("|")[-1].startswith("marker"))
        self.assertEqual(s.nodes["r_inner_eyelidTip"].rpartition("|")[0], s.nodes["r_inner_eyelid"])
        before = [c.xform(n, q=True, m=True, ws=True) for n in self.decoys]
        self.move(s.controls["l_nostril"], (.04, .15, .28))
        self.assert_offset("r_nostril", (-.28, .15, .04))
        self.move(s.surface_controls["l_lip_corner1"], (.07, .12, .04))
        self.move(s.surface_controls["r_inner_eyelidTip"], (-.07, .12, .04))
        self.assertEqual(before, [c.xform(n, q=True, m=True, ws=True) for n in self.decoys])
        for side in ("l_", "r_"):
            pivot = self.matrices()[side + "inner_eyelid"]
            tip = self.matrices()[side + "inner_eyelidTip"]
            direction = [x - y for x, y in zip(tip[12:15], pivot[12:15])]
            self.assertLess(math.dist(pivot[:3], [x / math.hypot(*direction) for x in direction]), 1e-6)

    def test_mirrored_corner_pulls_both_arcs_and_reverse_source(self):
        c, s = self.c, self.session
        # The turned character's lateral normal is (.8, 0, .6).
        delta, reflected = (.04, .15, .28), (-.28, .15, .04)
        for driver, upper, lower, fixed in (
                ("lip_corner1", "upper_lip2", "lower_lip2",
                 ("c_upper_lip", "c_lower_lip", "l_inner_eyelidTip")),
                ("inner_eyelidTip", "upper_eyelidTip10", "lower_eyelidTip8",
                 ("l_outer_eyelidTip", "r_outer_eyelidTip", "r_lip_corner1"))):
            with self.subTest(driver=driver):
                self.move(s.surface_controls["r_" + driver], delta)
                event = s.history[-1]["event"]
                self.assertEqual(event["direct"], ["r_" + driver])
                self.assertEqual(event["mirrored"], ["l_" + driver])
                self.assert_offset("r_" + driver, delta)
                self.assert_offset("l_" + driver, reflected)
                for part in (upper, lower):
                    weight = self.partial_weight("r_" + part, delta)
                    self.assert_offset("l_" + part, reflected, weight)
                    for side in ("r_", "l_"):
                        self.assertIn(side + part, event["dependent"])
                for role in fixed + ("head1", "r_brow3", "l_eye", "r_eye"):
                    self.assert_offset(role)
                moved = self.matrices()
                c.undo()
                self.assert_pose(self.initial)
                c.redo()
                self.assert_pose(moved)
                self.move(s.surface_controls["l_" + driver], tuple(-x for x in reflected))
                self.assertEqual(s.history[-1]["event"]["direct"], ["l_" + driver])
                for role in self.paths:
                    self.assert_offset(role)
                c.undo()
                self.assert_pose(moved)
                c.undo()
                self.assert_pose(self.initial)

    def test_unilateral_surface_and_local_detail_are_distinct(self):
        c, s = self.c, self.session
        s.mode = "Off"
        delta = (.11, -.2, .06)
        for driver, neighbor in (("r_upper_lip3", "r_upper_lip4"),
                                 ("l_inner_eyelidTip", "l_upper_eyelidTip10"),
                                 ("r_brow3", "r_brow2")):
            with self.subTest(driver=driver):
                self.move(s.surface_controls[driver], delta)
                self.assert_offset(driver, delta)
                self.partial_weight(neighbor, delta)
                for role in self.paths:
                    if role[:2] != driver[:2]:
                        self.assert_offset(role)
                moved = self.matrices()
                self.move(s.controls[driver], (.03, .06, -.08))
                for role in self.paths:
                    x, y, z = moved[role][12:15]
                    expected = (x + .03, y + .06, z - .08) if role == driver else (x, y, z)
                    self.assert_position(role, expected)
                c.undo()
                self.assert_pose(moved)
                c.undo()
                self.assert_pose(self.initial)

    def test_upper_lip_diamond_and_whole_mouth_have_different_reach(self):
        c, s = self.c, self.session
        delta = (.05, .28, -.04)
        self.move(s.surface_controls["c_upper_lip"], delta)
        self.assert_offset("c_upper_lip", delta)
        for side in ("l_", "r_"):
            self.partial_weight(side + "upper_lip3", delta)
        self.assert_offset("c_lower_lip")
        c.undo()
        self.assert_pose(self.initial)
        self.move(s.face_main_controls["c_lower_lip"], delta)
        for role in self.paths:
            self.assert_offset(role, delta, float(role in self.lips))
        moved = self.matrices()
        c.undo()
        self.assert_pose(self.initial)
        c.redo()
        self.assert_pose(moved)

    def test_selected_renamed_lid_tip_also_aims_its_pivot(self):
        c, s, placer = self.c, self.session, self.adjustment.placer
        s.discard()
        key = "r_inner_eyelidTip"
        pivot = "r_inner_eyelid"
        start = self.matrices()
        decoy = self.decoys[-1]
        untouched = c.xform(decoy, q=True, ws=True, m=True)
        # Isolate selected-fit scoping from the character reference database.
        def place_arc(*args, **kwargs):
            for role in (key, "l_outer_eyelidTip"):
                c.move(.25, -.31, .16, s.nodes[role], r=True, ws=True)

        with patch.object(placer, "fit_studio_eyelid_joints_to_surface", side_effect=place_arc):
            report = placer.fit_selected_mapped_joints(
                s.mesh, self.body, [s.nodes[key]], face_joint_map=self.face)
        after = self.matrices()
        self.assertEqual(report["orientations"]["dependent_frames"], [pivot])
        self.assertGreater(math.dist(after[key][12:15], start[key][12:15]), .2)
        self.assertLess(math.dist(after[pivot][12:15], start[pivot][12:15]), 1e-6)
        ray = [v - u for u, v in zip(after[pivot][12:15], after[key][12:15])]
        self.assertLess(math.dist(after[pivot][:3], [v / math.hypot(*ray) for v in ray]), 1e-6)
        self.assertLess(math.dist(after[pivot][:12], after[key][:12]), 1e-6)
        for role in set(start) - {pivot, key}:
            self.assertLess(math.dist(start[role], after[role]), 1e-6, role)
        self.assertEqual(untouched, c.xform(decoy, q=True, ws=True, m=True))

    def test_tiny_brow_drag_preserves_existing_rotation_offset(self):
        # The fixture starts with unaligned world axes on a turned forehead.
        self.move(self.session.surface_controls["r_brow3"], (.0001, .0001, -.0001))
        for role, matrix in self.matrices().items():
            self.assertLess(math.dist(self.initial[role][:12], matrix[:12]), 1e-6, role)
        self.c.undo()
        self.assert_pose(self.initial)

    def test_renamed_brow_and_lid_axes_match_placement_during_edits(self):
        c, s, placer = self.c, self.session, self.adjustment.placer
        mesh = s.mesh
        s.discard()
        decoy = c.createNode("joint", name="l_brow3", parent=self.body["Head"], skipSelect=True)
        c.setAttr(decoy + ".rotateZ", -24)
        other = self.decoys[-1]
        untouched = {n: c.xform(n, q=True, ws=True, m=True) for n in (decoy, other)}

        @placer._placement_operation
        def fit():
            body, face, _ = placer.resolve_placement_mapping(self.body, self.face)
            placer._bind_studio_roles(body, "", face)
            placer.orient_studio_face_local_y_up(s.root)
            brows = placer.orient_studio_brow_joints(mesh=mesh)
            lids = placer.orient_studio_eyelid_chains_to_tips(s.root)
            tips = placer.zero_studio_eyelid_tip_rotates(s.root)
            self.assertEqual((len(brows), len(lids), len(tips)), (10, 44, 44))

        fit()
        self.session = s = self.adjustment.AdjustmentSession(self.body, self.face, mesh=mesh).enable()
        fitted = self.matrices()
        for key in fitted:
            if "brow" in key:
                sign = 1 if key.startswith("l_") else -1
                self.assertLess(math.dist(fitted[key][:3], (.8 * sign, 0, .6 * sign)), 1e-6)
                self.assertLess(math.dist(fitted[key][4:7], (0, 1, 0)), 1e-6)
        for key in ("l_brow3", "r_inner_eyelidTip"):
            self.move(s.surface_controls[key], (.0001, -.0001, .0001))
            for role, matrix in self.matrices().items():
                self.assertLess(math.dist(matrix[:12], fitted[role][:12]), .001, role)
            c.undo()
            self.assert_pose(fitted)
        self.move(s.face_main_controls["r_brow3"], (.14, -.21, .03))
        self.move(s.surface_controls["l_inner_eyelidTip"], (.2, .45, -.06))
        moved = self.matrices()
        for key, tip in moved.items():
            if "eyelidTip" not in key:
                continue
            pivot = moved[key.replace("eyelidTip", "eyelid")]
            ray = [v - u for u, v in zip(pivot[12:15], tip[12:15])]
            self.assertLess(math.dist(pivot[:3], [x / math.hypot(*ray) for x in ray]), 1e-6)
            self.assertAlmostEqual(pivot[9], 0, places=6)
            self.assertGreater(pivot[5], 0)
            self.assertEqual(c.getAttr(s.nodes[key] + ".rotate")[0], (0, 0, 0))
        s.discard()
        # Feed placement the same edited positions, starting from the original axes.
        for key, matrix in moved.items():
            if "brow" in key or "eyelidTip" in key:
                c.xform(s.nodes[key], ws=True, t=matrix[12:15])
        fit()
        for role, matrix in self.matrices().items():
            if "brow" in role or "eyelid" in role:
                self.assertLess(math.dist(matrix, moved[role]), 1e-6, role)
        for node, matrix in untouched.items():
            self.assertEqual(c.xform(node, q=True, ws=True, m=True), matrix)

    def test_placer_and_adjustment_match_on_renamed_lips(self):
        c, s, placer = self.c, self.session, self.adjustment.placer
        s.align_lip_frames()
        expected = self.matrices()
        s.discard()
        decoy = self.decoys[1]
        c.setAttr(decoy + ".rotateY", 23.0)
        untouched = c.xform(decoy, q=True, ws=True, m=True)

        @placer._placement_operation
        def fit():
            body, face, _ = placer.resolve_placement_mapping(self.body, self.face)
            placer._bind_studio_roles(body, "", face)
            return placer.orient_studio_face_local_y_up(s.root)

        report = fit()
        placed = self.matrices()
        for key in self.lips:
            self.assertIn(key, report)
            self.assertLess(math.dist(placed[key], expected[key]), 1e-6, key)
        self.assertEqual(untouched, c.xform(decoy, q=True, ws=True, m=True))

    def test_align_lip_frames_is_one_orientation_only_revision(self):
        c, s = self.c, self.session
        lateral = set(self.lips) - {"c_upper_lip", "c_lower_lip"}
        decoys = [c.xform(n, q=True, ws=True, m=True) for n in self.decoys]
        s.align_lip_frames()
        self.assertFalse(s.error)
        self.assertEqual(len(s.history), 1)
        event = s.history[0]["event"]
        self.assertEqual(event["direct"], [])
        self.assertEqual(event["mirrored"], [])
        self.assertEqual(set(event["frames"]), lateral)
        aligned = self.matrices()
        for key, matrix in aligned.items():
            # Check the original asymmetric positions on both sides, including
            # each center and the shared upper/lower corners.
            self.assert_offset(key)
            if key not in lateral:
                self.assertLess(math.dist(matrix, self.initial[key]), 1e-7, key)
                continue
            self.assertGreater(matrix[5], 0, key)  # Local Y faces up.
            for attr in (".jointOrient", ".rotateAxis"):
                self.assertEqual(c.getAttr(s.nodes[key] + attr)[0], (0, 0, 0), key)
            for handles in (s.controls, s.surface_controls):
                if key in handles:
                    handle = c.xform(handles[key], q=True, ws=True, m=True)
                    self.assertLess(math.dist(matrix, handle), 1e-6, key)
        self.assertEqual(decoys, [c.xform(n, q=True, ws=True, m=True) for n in self.decoys])

        # Compare to the measured outward secant of each row on the turned
        # character. A fixed world axis or a single flat forehead normal fails.
        for side, sign in (("l_", 1), ("r_", -1)):
            corner = side + "lip_corner1"
            for row in ("upper_lip", "lower_lip"):
                chain = ["c_" + row] + [side + row + str(i) for i in (4, 3, 2, 1)] + [corner]
                for i, role in enumerate(chain[1:], 1):
                    x = aligned[role][:3]
                    self.assertGreater(sign * (.8 * x[0] + .6 * x[2]), 0, role)
                    a = self.initial[chain[i - 1]][12:15]
                    b = self.initial[chain[min(i + 1, 5)]][12:15]
                    tangent = [v - u for u, v in zip(a, b)]
                    cosine = sum(u * v for u, v in zip(x, tangent)) / math.hypot(*tangent)
                    # A single corner frame bisects two different incoming slopes.
                    self.assertGreater(cosine, 0 if role == corner else .95, role)
                self.assertGreater(math.dist(aligned[chain[1]][:3], aligned[chain[4]][:3]), .05)
        c.undo()
        self.assertFalse(s.history)
        self.assert_pose(self.initial)
        c.redo()
        self.assertEqual(len(s.history), 1)
        self.assert_pose(aligned)

    def assert_tiny_lip_edit(self, before):
        c, s = self.c, self.session
        delta = (.0002, .0003, -.0001)
        self.move(s.controls["r_upper_lip2"], delta)
        self.assert_offset("r_upper_lip2", delta)
        after = self.matrices()
        self.assertGreater(math.dist(before["r_upper_lip3"][:12], after["r_upper_lip3"][:12]), 1e-8)
        for role in self.lips:
            # For two orthonormal frames, the squared Frobenius distance is
            # 8 sin²(angle / 2). This remains stable near zero and at Euler wraps.
            distance = math.dist(before[role][:12], after[role][:12])
            self.assertLess(distance, math.sqrt(8) * math.sin(math.radians(.25)), role)
        c.undo()
        self.assert_pose(before)

    def test_small_lip_edit_after_alignment_does_not_jump(self):
        self.session.align_lip_frames()
        self.assert_tiny_lip_edit(self.matrices())

    def test_small_lip_edit_preserves_legacy_unaligned_frames(self):
        # These anonymous joints start with identity rotations despite the
        # character's yaw. A first move must not snap them to the mesh frame.
        self.assert_tiny_lip_edit(self.initial)

    def test_lip_corner_updates_only_its_side_and_reverses_cleanly(self):
        c, s = self.c, self.session
        s.align_lip_frames()
        s.mode = "Off"
        before = self.matrices()
        node = s.surface_controls["r_lip_corner1"]
        delta = (.3, .21, -.4)
        self.move(node, delta)
        self.assert_offset("r_lip_corner1", delta)
        moved = self.matrices()
        for role in before:
            if role not in self.lips or not role.startswith("r_"):
                self.assertLess(math.dist(before[role], moved[role]), 1e-6, role)
        for row in ("r_upper_lip", "r_lower_lip"):
            angles = [math.dist(before[row + str(i)][:12], moved[row + str(i)][:12])
                      for i in range(1, 5)]
            self.assertGreater(max(angles), .01, row)
        self.move(node, tuple(-d for d in delta))
        self.assert_pose(before)
        c.undo()
        self.assert_pose(moved)
        c.redo()
        self.assert_pose(before)

    def test_mouth_bar_translates_aligned_curve_without_reorienting_it(self):
        c, s = self.c, self.session
        s.align_lip_frames()
        before = self.matrices()
        delta = (-.34, .28, .46)
        self.move(s.face_main_controls["c_lower_lip"], delta)
        moved = self.matrices()
        for role, matrix in before.items():
            self.assert_offset(role, delta, float(role in self.lips))
            self.assertLess(math.dist(matrix[:12], moved[role][:12]), 1e-6, role)
        c.undo()
        self.assert_pose(before)
        c.redo()
        self.assert_pose(moved)

    def assert_face_mirror_modes(self, handles, source, target, driver, followers, fixed):
        c, s = self.c, self.session
        s.mode = "Off"
        self.move(s.controls[target + driver], (.09, -.06, .12))
        self.move(s.controls[target + followers[0]], (-.08, .14, -.03))
        before = self.matrices()
        delta = (.04, .15, .28)
        destinations = []
        for mode in ("Mirror Delta", "Mirror Absolute"):
            with self.subTest(mode=mode):
                s.mode = mode
                self.move(handles[source + driver], delta)
                after = self.matrices()
                self.assert_offset(source + driver, delta)
                for part in (driver,) + followers:
                    a, b = source + part, target + part
                    x, y, z = after[a][12:15]
                    # Independent projection onto the rotated fixture's lateral axis.
                    if mode == "Mirror Delta":
                        x, y, z = (v - u for v, u in zip((x, y, z), before[a][12:15]))
                        d = .8 * x + .6 * z
                        bx, by, bz = before[b][12:15]
                        x, y, z = bx + x, by + y, bz + z
                    else:
                        d = .8 * (x - 20) + .6 * (z - 8)
                    self.assert_position(b, (x - 1.6 * d, y, z - 1.2 * d))
                for part in followers:
                    self.partial_weight(source + part, delta)
                for key in fixed:
                    self.assertLess(math.dist(before[key], after[key]), 1e-6, key)
                destinations.append(after[target + driver][12:15])
                c.undo()
                self.assert_pose(before)
                c.redo()
                self.assert_pose(after)
                c.undo()
                self.assert_pose(before)
        self.assertGreater(math.dist(*destinations), .03)

    def test_brow_bar_mirror_modes_after_one_sided_edits(self):
        self.assert_face_mirror_modes(self.session.face_main_controls, "l_", "r_", "brow3",
                                      ("brow4", "brow5"), ("head1", "r_eye", "l_upper_lip3"))

    def test_lid_diamond_mirror_modes_after_one_sided_edits(self):
        self.assert_face_mirror_modes(self.session.surface_controls, "r_", "l_", "inner_eyelidTip",
                                      ("upper_eyelidTip10", "lower_eyelidTip8"),
                                      ("r_outer_eyelidTip", "l_outer_eyelidTip", "l_brow3", "r_eye"))

    def test_optional_unpaired_brow_end_reverses_via_other_side(self):
        c, s = self.c, self.session
        mesh = s.mesh
        s.discard()
        end = c.createNode("joint", name="extraMarker", parent=self.body["Head"], skipSelect=True)
        c.xform(end, ws=True, t=session_tests.world(6.5, 170, 6.6))
        self.face["LeftBrowEnd"] = {"joint": c.ls(end, long=True)[0]}
        self.session = s = self.adjustment.AdjustmentSession(self.body, self.face, mesh=mesh).enable()
        self.initial = self.matrices()
        self.move(s.face_main_controls["l_brow3"], (0, .6, 0))
        self.assert_offset("l_brow_end", (0, .2, 0))
        self.move(s.face_main_controls["r_brow3"], (0, -.6, 0))
        self.assert_pose(self.initial)
        s.mode = "Off"
        self.move(s.face_main_controls["r_brow3"], (0, .6, 0))
        self.assert_offset("l_brow_end")

    def test_brow_main_uses_authored_falloff_on_both_sides(self):
        c, s = self.c, self.session
        delta = (0, .6, 0)
        self.move(s.face_main_controls["l_brow3"], delta)
        for side in ("l_", "r_"):
            for i, weight in enumerate((1, 1, 1, 2 / 3, 1 / 3), 1):
                self.assert_offset(side + "brow" + str(i), delta, weight)
        for role in self.paths:
            if "brow" not in role:
                self.assert_offset(role)
        moved = self.matrices()
        c.undo()
        self.assert_pose(self.initial)
        c.redo()
        self.assert_pose(moved)

    def test_locked_opposite_follower_rejects_entire_face_gesture(self):
        c, s = self.c, self.session
        for driver, locked in ((s.surface_controls["r_lip_corner1"], "l_lower_lip2"),
                               (s.surface_controls["l_inner_eyelidTip"], "r_upper_eyelidTip10"),
                               (s.face_main_controls["r_brow3"], "l_brow5")):
            with self.subTest(driver=driver):
                plug = s.controls[locked] + ".translateY"
                c.setAttr(plug, lock=True)
                try:
                    c.move(.08, .21, -.03, driver, worldSpace=True, relative=True)
                    self.assertTrue(s.error)
                    self.assertFalse(s.history)
                    self.assert_pose(self.initial)
                finally:
                    c.setAttr(plug, lock=False)
