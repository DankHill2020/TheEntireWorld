"""Standalone facial geometry tests use only disposable Maya scenes."""

from __future__ import annotations

import math
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from tech_connector.game_engine.authoring import joint_placement


class SharedGeometryTests(unittest.TestCase):
    def test_sphere_fit_is_independent_of_translation_and_scale(self):
        for scale in (.001, 1, 1000):
            center = (-12, 301, 90)
            samples = [tuple(origin + scale * sign * (i == axis) for i, origin in enumerate(center))
                       for axis in range(3) for sign in (-1, 1)]
            samples += [samples[0]] * 18
            pivot, radius, error = joint_placement.fit_eye_sphere(samples)
            self.assertLess(math.dist(pivot, center), 1e-9)
            self.assertAlmostEqual(radius, scale, places=8)
            self.assertLess(error, 1e-9)

    def test_invalid_or_flat_samples_do_not_propose_an_eye(self):
        for points in ([], [(0, 0, 0)] * 8, [(i, i, -i) for i in range(8)],
                       [(0, 0, 1), (0, 1, 0), (1, 0, 0), (0, 0, math.nan)]):
            self.assertIsNone(joint_placement.fit_eye_sphere(points))

    def test_landmark_normal_depth_scales_with_tangent_stretch(self):
        source = {0: (0, 0, 0), 1: (1, 0, 0), 2: (0, 1, 0)}
        target = {0: (0, 2, 3), 1: (2, 2, 3), 2: (0, 2, 11)}
        for tri in ((0, 1, 2), (1, 0, 2)):
            for z in (-.2, 0, .2):
                p = joint_placement.transfer_surface_landmark((.2, .4, z), source, target, [tri])
                self.assertLess(math.dist(p, (.4, 2 - 4*z, 6.2)), 1e-9)

    def test_landmark_requires_local_correspondence(self):
        valid = {0: (0, 0, 0), 1: (1, 0, 0), 2: (0, 1, 0)}
        collapsed = dict(valid)
        collapsed[2] = (.3, 0, 0)
        for point, source, target in (((.7, .6, .1), valid, valid),
                                      ((.3, .1, 8), valid, valid),
                                      ((.3, .1, .1), collapsed, valid),
                                      ((.3, .1, .1), valid, collapsed)):
            self.assertIsNone(joint_placement.transfer_surface_landmark(
                point, source, target, [(0, 1, 2)]))


@unittest.skipUnless(Path(sys.executable).stem.lower() == "mayapy", "requires fresh mayapy")
class FacialGeometryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        environment = patch.dict(os.environ, MAYA_SKIP_USERSETUP_PY="1", TC_MAYA_OFFLINE_BATCH="1")
        environment.start()
        cls.addClassCleanup(environment.stop)
        import maya.standalone
        maya.standalone.initialize(name="python")
        cls.addClassCleanup(maya.standalone.uninitialize)
        from maya_tools.Rigging import joint_placer
        from maya_tools.Rigging.placement import face_fit
        cls.placer = joint_placer
        cls.face = face_fit
        cls.c = joint_placer.cmds

    def setUp(self):
        self.c.file(new=True, force=True)
        self.addCleanup(self.placer.clear_mesh_query_cache)
        self.group = self.c.group(empty=True, name="actor")
        self.body = self.c.polyCube(width=16, height=30, depth=10, ch=False, name="skin")[0]
        self.c.parent(self.body, self.group)

    @staticmethod
    def ring(x, y=9.0):
        return {"l_" + name + "_eyelidTip": (x + dx, y + dy, 4.8)
                for name, dx, dy in (("inner", -.6, 0), ("outer", .6, 0),
                                     ("upper", 0, .6), ("lower", 0, -.6))}

    def test_foreign_character_cannot_supply_a_pivot(self):
        eye = self.c.polySphere(ch=False, name="eye")[0]
        self.c.move(3, 9, 4, eye)
        self.c.group(eye, name="other_actor")
        self.assertEqual(self.placer.solve_reference_eye_centers(self.body, self.ring(3)), {})

    def test_surface_matched_lids_do_not_require_sharing_vertex_indices(self):
        from maya_tools.Rigging.placement import reference_landmarks as landmarks
        c = self.c
        eye = c.polySphere(ch=False, name="globe")[0]
        c.move(3, 9, 4, eye)
        c.parent(eye, self.group)
        for method in ("surface", "none"):
            def surface(mesh, diagnostics):
                diagnostics["method"] = method
                return dict(self.ring(3), jaw=(0, 4, 0), l_upper_eyelidTip3=(math.nan, 9, 5)), []
            with patch.object(landmarks, "_rank_reference_entries", return_value=[]), \
                    patch.object(landmarks, "solve_studio_reference_points", side_effect=surface):
                tips = landmarks.solve_reference_eyelid_tip_points(self.body)
                self.assertEqual(tips, self.ring(3) if method == "surface" else {})
                centers = landmarks.solve_reference_eye_centers(self.body)
                self.assertEqual(set(centers), {"l_eye"} if method == "surface" else set())

    def test_renamed_body_finds_globes_only_in_its_asset_branch(self):
        c = self.c
        for ns in ("main", "sibling"):
            c.namespace(add=ns)
            branch = c.group(em=True, name=ns + ":geometry", parent=self.group)
            if ns == "main":
                c.parent(self.body, branch)
            # A neighboring actor under the same root has its own eye shell.
            eye = c.polySphere(ch=False, name=ns + ":eye")[0]
            c.move(3 if ns == "main" else -3, 9, 4, eye)
            c.parent(eye, branch)
        for solve in (self.placer.solve_scene_eye_mesh_centers,
                      lambda mesh: self.placer.solve_reference_eye_centers(mesh, self.ring(3))):
            centers = solve(self.body)
            self.assertEqual(set(centers), {"l_eye"})
            self.assertLess(math.dist(centers["l_eye"], (3, 9, 4)), 1.e-5)
        c.rename("main:eye", "leftEye")
        self.body = c.rename(self.body, "main:skin")
        self.assertEqual(set(self.placer.solve_scene_eye_mesh_centers(self.body)), {"l_eye"})

    def test_hinge_stays_on_skull_side_of_a_split_section(self):
        c = self.c
        from maya_tools.Rigging.placement import scene_face_landmarks as landmarks
        back = c.polyCube(w=12, h=25, d=10, ch=False)[0]
        c.move(0, 0, -4, back)
        front = c.polyCube(w=12, h=25, d=5, ch=False)[0]
        c.move(0, 0, 6.5, front)
        mesh = c.polyUnite(back, front, ch=False)[0]
        for name, point in dict(neck1=(0, -4, -3), neck2=(0, 0, -2), head1=(0, 4, 0),
                                l_eye=(2, 9, 6), r_eye=(-2, 9, 6), c_upper_lip=(0, 2, 8),
                                c_lower_lip=(0, 1, 8), jaw=(0, 4, 0), nose_tip=(0, 6, 9)).items():
            c.select(clear=True)
            c.joint(name=name, p=point)
        fit = landmarks.fit_studio_face_pivots_to_mesh(mesh, skull_base=(0, 4, 0))
        self.assertLess(fit["jaw"][2], 1)
        self.assertGreater(fit["jaw"][2], 0)

    def test_unnamed_brows_use_paired_globes_and_ignore_vertex_density(self):
        c = self.c
        strips = []
        for side, sign, divisions in (("l", 1, 6), ("r", -1, 31)):
            eye = c.polySphere(ch=False, name=side + "_eye_geo")[0]
            c.move(sign * 3, 9, 4, eye)
            strip = c.polyPlane(w=3.8, h=.55, sx=divisions, sy=1, ax=(0, 0, 1), ch=False)[0]
            c.move(sign * 3.25, 10.6, 5.1, strip)
            c.parent(eye, strip, self.group)
            strips.append(strip)
        c.select(clear=True)
        root = c.joint(name="origin")
        names = [side + "_brow" + i for side in "lr" for i in ("1", "2", "3", "4", "5", "_end")]
        for name in names:
            c.createNode("joint", name=name, parent=root)
        donor = {name: ((1 if i < 6 else -1) * (1 + i % 6), 8, 4.95)
                 for i, name in enumerate(names)}
        with patch.object(self.face, "solve_studio_reference_points", return_value=(donor, ["donor"])):
            report = self.face._brow_targets(self.body, set(names))
            self.assertEqual(report["source"], "scene_brows_on_skin")
            points = report["placed"]
            self.assertEqual(set(points), set(names))
            for left, right in zip(names[:6], names[6:]):
                x, y, z = points[left]
                self.assertAlmostEqual(y, 10.6, places=5)
                self.assertTrue(4.99 < z < 5)
                self.assertLess(math.dist(points[right], (-x, y, z)), 1.e-5)
            self.assertLess(points["l_brow1"][0], 1.7)
            self.assertGreater(points["l_brow_end"][0], 4.9)
            selected = self.placer.fit_selected_mapped_joints(
                self.body, {"Reference": root}, ["l_brow1"], face_joint_map={})
            self.assertEqual(selected["placed_count"], 1)
            self.assertLess(math.dist(c.xform(names[0], q=True, ws=True, t=True), points[names[0]]), 1.e-5)
            for name in names[1:]:
                self.assertEqual(c.xform(name, q=True, ws=True, t=True), [0., 0., 0.])
            # Never mix partial or ambiguous strip samples into the donor.
            extra = c.duplicate(strips[0])[0]
            self.assertEqual(self.face._brow_targets(self.body, set(names))["placed"], donor)
            c.delete(extra)
            c.move(0, 0, 1., strips[1], relative=True)
            self.assertEqual(self.face._brow_targets(self.body, set(names))["placed"], donor)
            c.parent(strips[1], world=True)
            self.assertEqual(self.placer.solve_scene_brow_mesh_points(self.body), {})

    def test_brow_spacing_separates_five_pivot_rows_and_rejects_inversions(self):
        from maya_tools.Rigging.placement import reference_meshes, scene_face_landmarks as scene

        def row(xs):
            labels = {side + "_brow" + suffix: (sign * x, 1, 0)
                      for side, sign in (("l", 1), ("r", -1))
                      for suffix, x in zip(("1", "2", "3", "4", "5", "_end"), xs)}
            return {"detail_points": labels}

        rows = [row([1, 3, 5, 6, 9]), row([1, 5, 4, 7, 8]), row([1, 2, 3, 4, 5, 9])]
        with patch.object(reference_meshes, "_load_reference_placement_corpus", return_value=rows):
            self.assertEqual(scene._brow_stations(5), [0, .25, .5, .625, 1])
            self.assertEqual(scene._brow_stations(6), [0, .125, .25, .375, .5, 1])

    def test_approved_five_pivot_capture_supplies_its_own_tail_and_skin_depth(self):
        arc = {"l_brow%d" % i: (i, 10, 5.12 if i == 1 else 4.97) for i in range(1, 6)}
        mapped = set(arc) | {"l_brow_end"}

        def match(mesh, diagnostics):
            diagnostics.update(surface_support={"exact_samples": True, "approved_brows": arc,
                                                "cases": ["verified"]})
            return {"l_brow_end": (7, 7, 4.9)}, ["other"]

        with patch.object(self.face, "solve_studio_reference_points", side_effect=match):
            result = self.face._brow_targets(self.body, mapped)
            self.assertEqual(result["references"], ["verified"])
            self.assertEqual(result["interpolated"], ["l_brow5"])
            self.assertEqual(result["depth_adjusted"], ["l_brow1"])
            self.assertEqual(result["placed"]["l_brow_end"], arc["l_brow5"])
            self.assertEqual(result["placed"]["l_brow5"], (4.5, 10, 4.97))
            self.assertTrue(4.99 < result["placed"]["l_brow1"][2] < 5)
            self.assertNotIn("l_brow_end", arc)
            native = self.face._brow_targets(self.body, set(arc))
            self.assertEqual(native["placed"]["l_brow5"], arc["l_brow5"])
            arc["l_brow2"] = (2, 10, 14)
            self.assertEqual(self.face._brow_targets(self.body, mapped), {})

    def test_brow_strip_guides_spacing_but_depth_comes_from_skin(self):
        c = self.c
        brow = c.polyPlane(w=4, h=.2, sx=5, sy=1, ax=(0, 0, 1), name="leftEyeBrow", ch=False)[0]
        c.parent(brow, self.group)
        c.move(3, 10, 5.25, brow)
        c.select(clear=True)
        root = c.joint(name="origin")
        for number in range(1, 6):
            c.joint(name="l_brow%d" % number, p=(number, 10, 5))
        with patch.object(self.face, "solve_reference_detail_points",
                          side_effect=AssertionError("complete scene brow skipped")):
            report = self.face.fit_studio_brow_arcs_to_surface(self.body, root)
        self.assertEqual(report["source"], "scene_brows_on_skin")
        positions = [c.xform("l_brow%d" % n, q=True, ws=True, t=True) for n in range(1, 6)]
        for previous, current in zip(positions, positions[1:]):
            self.assertGreater(current[0] - previous[0], .5)
            self.assertTrue(4.99 < current[2] < 5)

    def test_incomplete_lip_rows_leave_other_joints_untouched(self):
        c = self.c
        c.select(clear=True)
        joints = {"l_lip_corner1": (2, 6, 4.9), "r_lip_corner1": (-2, 6, 4.9),
                  "c_upper_lip": (0, 6.3, 4.9)}
        for side, direction in (("l", 1), ("r", -1)):
            for n in range(1, 5):
                joints["%s_upper_lip%d" % (side, n)] = (direction * (5-n) / 2.5, 6.1, 4.9)
        for name, point in joints.items():
            c.joint(name=name, p=point)
        with self.assertRaisesRegex(RuntimeError, "c_lower_lip"):
            self.face.fit_studio_lip_joints_to_surface(self.body)
        for name, point in joints.items():
            self.assertLess(math.dist(c.xform(name, q=True, ws=True, t=True), point), 1e-6)

    def test_transformed_eye_rejects_eyelashes_and_flat_iris(self):
        c = self.c
        for name, point in (("leftEyeBall01", (3, 9, 4)), ("eyeLashes", (3.5, 9, 4))):
            eye = c.polySphere(ch=False, name=name)[0]
            c.parent(eye, self.group)
            c.move(*point, eye)
        iris = c.polyPlane(name="right_eye_iris", ch=False)[0]
        c.parent(iris, self.group)
        c.move(-3, 9, 4, iris)
        c.setAttr(self.group + ".translate", 20, -4, 7)
        c.setAttr(self.group + ".scale", 2, .5, 1.5)
        centers = self.placer.solve_scene_eye_mesh_centers(self.body)
        self.assertEqual(set(centers), {"l_eye"})
        self.assertLess(math.dist(centers["l_eye"], (26, .5, 13)), 1e-5)

    def test_reference_preserves_signed_face_depth_and_does_not_snap_pivots(self):
        from maya_tools.Rigging.placement import reference_meshes
        from maya_tools.Rigging.joint_placement_topology import mesh_topology_fingerprint
        c = self.c
        mesh = c.polyCube(width=2, height=2, depth=2, sx=4, sy=4, name="head", ch=False)[0]
        vertices = [c.pointPosition(v) for v in c.ls(mesh + ".vtx[*]", flatten=True)]
        # Identity correspondence with a 3x scale, translation and a turned face.
        ids = [i for i, v in enumerate(vertices) if v[2] == 1]
        markers = {"l_undereye_1": (.2, .3, .92), "l_upper_cheek": (.25, .3, 1.04),
                   "l_brow1": (.2, .4, .93), "jaw": (0, .5, -.3)}
        signature = mesh_topology_fingerprint(mesh)
        signature.update(vertices={str(i): vertices[i] for i in ids},
                         joint_vertices={name: ids for name in markers if name != "jaw"})
        reference = {"case_id": "fixture", "topology": signature, "detail_points": markers}
        c.setAttr(mesh + ".translate", 10, -8, 4)
        c.setAttr(mesh + ".rotateY", 90)
        c.setAttr(mesh + ".scale", 3, 3, 3)
        with patch.object(reference_meshes, "_rank_reference_entries", return_value=[(0., reference)]):
            positions, _ = self.placer.solve_topology_reference_points(mesh)
        for key, (x, y, z) in markers.items():
            if key != "jaw":
                self.assertLess(math.dist(positions[key], (10 + 3*z, -8 + 3*y, 4 - 3*x)), 1e-5, key)
        # Jaw follows the internal height-normalized anchor from mesh min-Y.
        self.assertLess(math.dist(positions["jaw"], (10, -8, 2.2)), 1e-6)

    def test_combined_eye_shells_survive_asymmetric_body_bounds(self):
        c = self.c
        c.move(4, 0, 0, self.body)
        eyes = []
        for x in (3, -3):
            eye = c.polySphere(ch=False)[0]
            c.move(x, 9, 4, eye)
            eyes.append(eye)
        pair = c.polyUnite(eyes, ch=False, name="eyes")[0]
        c.parent(pair, self.group)
        centers = self.placer.solve_scene_eye_mesh_centers(self.body)
        for side, x in (("l", 3), ("r", -3)):
            self.assertLess(math.dist(centers[side + "_eye"], (x, 9, 4)), 1e-5)

    def test_uneven_sampling_and_outlying_cornea(self):
        c = self.c
        eye = c.polySphere(ch=False, name="l_eye", sx=18, sy=12)[0]
        c.parent(eye, self.group)
        c.move(3, 9, 4, eye)
        front = max(c.ls(eye + ".vtx[*]", flatten=True), key=lambda v: c.pointPosition(v)[2])
        c.move(0, 0, .36, front, relative=True, worldSpace=True)
        centers = self.placer.solve_scene_eye_mesh_centers(self.body)
        self.assertLess(math.dist(centers["l_eye"], (3, 9, 4)), 1e-5)
        self.assertEqual(self.placer.solve_reference_eye_centers(self.body, self.ring(3)), centers)

    def test_hierarchy_translation_cannot_redirect_tip_ray(self):
        c = self.c
        c.select(clear=True)
        root = c.joint(name="origin")
        c.joint(name="l_eye", p=(3, 9, 4))
        pivot = c.joint(name="l_upper_eyelid1", p=(3.4, 9, 4))
        tip = c.joint(name="l_upper_eyelidTip1", p=(3, 9.5, 5))
        with patch.object(self.face, "solve_reference_eyelid_tip_points", return_value={}):
            result = self.face.fit_studio_eyelid_joints_to_surface(self.body, root)
        self.assertEqual(result["projected_tip_count"], 1)
        self.assertEqual(result["unverified_pivots"], ["l_eye"])
        self.assertLess(math.dist(c.xform(pivot, q=True, ws=True, t=True), (3, 9, 4)), 1e-6)
        self.assertAlmostEqual(c.xform(tip, q=True, ws=True, t=True)[0], 3.0, places=6)

    def test_inner_shell_cannot_steal_a_mapped_lid_tip(self):
        c = self.c
        socket = c.polySphere(radius=.35, ch=False)[0]
        c.move(3, 9, 4, socket)
        mesh = c.polyUnite(self.body, socket, ch=False, name="skin_with_socket")[0]
        c.select(clear=True)
        root = c.joint(name="origin")
        c.joint(name="l_eye", p=(3, 9, 4))
        c.joint(name="l_upper_eyelid1", p=(3, 9, 4))
        tip = c.joint(name="l_upper_eyelidTip1", p=(3, 9.2, 5))
        targets = {tip: (3, 9.2, 5)}
        with patch.object(self.face, "solve_reference_eyelid_tip_points", return_value=targets):
            result = self.face.fit_studio_eyelid_joints_to_surface(mesh, root)
        self.assertEqual(result["projected_tip_count"], 1)
        self.assertAlmostEqual(c.xform(tip, q=True, ws=True, t=True)[2], 5, delta=.01)

    def test_reject_lid_projection_when_only_distant_geometry_exists(self):
        c = self.c
        c.select(clear=True)
        root = c.joint(name="origin")
        c.joint(name="l_eye", p=(3, 9, 0))
        c.joint(name="l_upper_eyelid1", p=(3, 9, 0))
        tip = c.joint(name="l_upper_eyelidTip1", p=(3, 9.2, 1))
        with patch.object(self.face, "solve_reference_eyelid_tip_points", return_value={}):
            result = self.face.fit_studio_eyelid_joints_to_surface(self.body, root)
        self.assertEqual(result["failed_projection"], [tip])
        self.assertEqual(result["projected_tip_count"], 0)
        self.assertLess(math.dist(c.xform(tip, q=True, ws=True, t=True), (3, 9.2, 1)), 1e-6)

    def test_repeated_conversion_rechecks_channels_and_dof(self):
        from maya_tools.Rigging.placement import joint_axes
        c = self.c
        c.select(clear=True)
        root = c.joint(name="origin")
        neck = c.joint(name="neck1", p=(0, 4, 0))
        c.setAttr(neck + ".jointOrientY", 15)

        @self.placer._placement_operation
        def run():
            convert = joint_axes.move_all_studio_joint_orientation_to_rotate
            with patch.object(joint_axes, "_move_joint_orientation_to_rotate",
                              wraps=joint_axes._move_joint_orientation_to_rotate) as move:
                initial = convert(root)
                self.assertEqual(move.call_count, 2)
                self.assertEqual(initial, convert(root))
                self.assertEqual(move.call_count, 2)
                c.setAttr(neck + ".rotateZ", lock=True)
                convert(root)
                self.assertEqual(move.call_count, 3)
                self.assertFalse(c.getAttr(neck + ".rotateZ", lock=True))
                c.joint(neck, edit=True, degreeOfFreedom="xy")
                convert(root)
                self.assertEqual(move.call_count, 4)
                self.assertEqual(c.joint(neck, query=True, degreeOfFreedom=True), "xyz")
                c.setAttr(neck + ".rotateAxisX", 25)
                before = c.xform(neck, q=True, ws=True, m=True)
                convert(root)
                self.assertEqual(move.call_count, 5)
                self.assertLess(math.dist(c.xform(neck, q=True, ws=True, m=True), before), 1e-6)
        run()

    def test_rotate_conversion_preserves_near_singular_joint_and_child(self):
        c, p = self.c, self.placer
        c.setAttr(self.group + ".rotate", 27, -11, 36)
        c.setAttr(self.group + ".scale", 1.5, .7, 1.1)
        joint = c.createNode("joint", parent=self.group)
        child = c.createNode("joint", parent=joint)
        c.setAttr(child + ".translate", 7, -3, 5)
        c.setAttr(joint + ".translate", 4, 7, -1)
        c.setAttr(joint + ".scale", .8, 1.2, 1.0)
        for order, axes in enumerate(("xyz", "yzx", "zxy", "xzy", "yxz", "zyx")):
            c.setAttr(joint + ".rotateOrder", order)
            for middle in (89.999866, -89.999866, 90, -90, 32):
                with self.subTest(order=axes, middle=middle):
                    # Split a three-axis pose across all three channel groups.
                    for channel, axis, angle in zip(
                        (".rotateAxis", ".rotate", ".jointOrient"), axes, (-96, middle, -172)
                    ):
                        c.setAttr(joint + channel, 0, 0, 0)
                        c.setAttr(joint + channel + axis.upper(), angle)
                    before = {node: c.xform(node, q=True, ws=True, m=True)
                              for node in (joint, child)}
                    for _ in range(2):
                        p._move_joint_orientation_to_rotate(joint)
                        self.assertEqual(c.getAttr(joint + ".rotateOrder"), order)
                        for channel in (".jointOrient", ".rotateAxis"):
                            self.assertEqual(c.getAttr(joint + channel)[0], (0, 0, 0))
                        for node, matrix in before.items():
                            self.assertLess(math.dist(c.xform(node, q=True, ws=True, m=True),
                                                      matrix), 1e-8)

    def test_rotate_frames_preserve_dag_paths_and_world_transforms(self):
        from maya_tools.Rigging.placement import spine_and_face_orientation as frames
        c = self.c
        c.select(clear=True)
        c.joint(name="marker")  # A world-level name collision if a joint is detached.
        carrier = c.group(empty=True, name="carrier")
        c.setAttr(carrier + ".rotate", 12, -16, 31)
        root = c.createNode("joint", name="origin", parent=carrier)
        c.createNode("joint", name="l_brow2", parent=root)
        c.xform("l_brow2", ws=True, t=(3, 9, 5))
        passes = (
            ("origin", frames.orient_studio_root_pelvis_hipswing_y_up, (), "y", (0, 1, 0)),
            ("spine1", frames.orient_studio_spine_vertical, (), "x", (0, 1, 0)),
            ("upper_teeth", frames.orient_studio_teeth_scene_y_up, (), "y", (0, 1, 0)),
            ("l_upper_cheek", frames.orient_studio_surface_face_joints, (self.body, root), "z", (0, 0, 1)),
            ("l_brow1", frames.orient_studio_brow_joints, (self.body,), "y", (0, 1, 0)),
            ("r_eye", frames.orient_studio_face_local_y_up, (root,), "x", (-1, 0, 0)),
        )
        for name, orient, arguments, axis, expected in passes:
            with self.subTest(name=name):
                joint = root if name == "origin" else c.createNode("joint", name=name, parent=root)
                c.xform(joint, ws=True, t=(2, 9, 5))
                c.setAttr(joint + ".rotateOrder", 4)
                c.setAttr(joint + ".jointOrientZ", 5.9)
                c.setAttr(joint + ".rotateAxisY", -8)
                c.joint(joint, edit=True, degreeOfFreedom="xy")
                children = {}
                for kind, leaf in (("joint", "marker"), ("transform", "guide")):
                    node = c.createNode(kind, name=leaf, parent=joint)
                    node = c.ls(node, long=True)[0]
                    c.setAttr(node + ".translate", 1, 2, 3)
                    c.setAttr(node + ".rotate", 4, -7, 19)
                    children[node] = c.xform(node, q=True, ws=True, m=True)
                for _ in range(2):
                    self.assertIn(name, orient(*arguments))
                    for node, matrix in children.items():
                        self.assertTrue(c.objExists(node), node)
                        self.assertLess(math.dist(c.xform(node, q=True, ws=True, m=True), matrix), 1e-6)
                    for channel in (".jointOrient", ".rotateAxis"):
                        self.assertLess(math.hypot(*c.getAttr(joint + channel)[0]), 1e-7)
                    self.assertEqual(c.joint(joint, q=True, degreeOfFreedom=True), "xy")
                    self.assertTrue(c.getAttr(joint + ".rotateZ", lock=True))
                    self.assertEqual(c.getAttr(joint + ".rotateOrder"), 4)
                    self.assertLess(math.dist(frames._joint_world_axes(joint)[axis], expected), 1e-6)
                c.joint(joint, edit=True, degreeOfFreedom="xyz")

    def test_bound_fit_cannot_unlock_or_reorient_detached_helpers(self):
        c, p = self.c, self.placer
        c.select(clear=True)
        root = c.joint(name="active")
        knee = c.joint(name="hinge")
        c.select(clear=True)
        other = c.group(empty=True, name="foreign")
        heel = c.createNode("joint", name="l_heel_RFL", parent=other)
        c.setAttr(heel + ".jointOrientZ", 8)
        c.setAttr(heel + ".translateX", lock=True)
        c.setAttr(heel + ".visibility", keyable=False)

        @p._placement_operation
        def run():
            body, face, _ = p.resolve_placement_mapping({"Reference": root, "LeftLeg": knee}, {})
            p._bind_studio_roles(body, None, face)
            p.move_all_studio_joint_orientation_to_rotate(body.root)
            p.unlock_studio_joint_channels(body.root)
            return p._find_template_joint("l_heel_RFL")

        resolved = run()
        self.assertTrue(c.getAttr(heel + ".translateX", lock=True))
        self.assertFalse(c.getAttr(heel + ".visibility", keyable=True))
        self.assertAlmostEqual(c.getAttr(heel + ".jointOrientZ"), 8)
        self.assertIsNone(resolved)

    def test_separate_shoes_use_anatomical_banks_and_sole_height(self):
        from maya_tools.Rigging.placement import reverse_foot as foot
        c = self.c
        for side, sign in (("l", 1), ("r", -1)):
            # The shoe is offset outward from its ankle. Rotate the entire
            # footprint so world X cannot be used to distinguish the banks.
            shoe = c.polyCube(w=6, h=3, d=16, sd=30, sw=6, ch=False)[0]
            c.rotate(0, 90, 0, shoe)
            c.move(35, -1, 20 - sign, shoe)
            query = foot.MeshInteriorQuery(shoe)
            args = (query, side, (30, 2, 20), (38, 0, 20), (43, -1, 20))
            pivots = foot._solve_reverse_foot_ground_pivots(*args, ground_y=None)
            self.assertEqual(set(pivots), {"heel", "innerBank", "outerBank"})
            self.assertGreater((20 - pivots["outerBank"][2]) * sign, 3)
            self.assertLess((20 - pivots["innerBank"][2]) * sign, 0)
            for point in pivots.values():
                self.assertAlmostEqual(point[1], -2.5)
            # The ordinary body-mesh fallback must retain the toe ground plane.
            body = foot._solve_reverse_foot_ground_pivots(*args, ground_y=-1)
            self.assertEqual(set(body), set(pivots))
            for point in body.values():
                self.assertAlmostEqual(point[1], -1)

    def test_reverse_foot_count_stays_scoped_to_template(self):
        c, p = self.c, self.placer
        c.namespace(add="hero")
        root = c.createNode("joint", name="hero:origin", parent=self.group)
        other = c.group(empty=True, name="foreign")
        helpers = []
        for group in (self.group, other):
            for side in ("l", "r"):
                parent = group
                for role in ("heel", "innerBank", "outerBank", "toeTip", "toe", "ankle"):
                    joint = c.createNode("joint", name=f"hero:{side}_{role}_RFL", parent=parent)
                    parent = c.ls(joint, long=True)[0]
                    if group == self.group:
                        helpers.append(parent)
        root = c.ls(root, long=True)[0]
        self.assertEqual(len(helpers), 12)
        self.assertEqual(p._studio_reverse_foot_joints(root, {"rfl_joints": helpers}), set(helpers))
        self.assertEqual(p._studio_reverse_foot_joints(root, None), set(helpers))

    def test_approved_rerun_keeps_duplicate_leaf_snapshots_separate(self):
        c, p = self.c, self.placer
        c.select(clear=True)
        root = c.joint(name="origin")
        for index, label in enumerate(("a", "b")):
            branch = c.createNode("joint", name=label, parent=root)
            marker = c.createNode("joint", name="marker", parent=branch)
            c.setAttr(marker + ".translateX", index * 10 + 1)
            c.setAttr(marker + ".rotateZ", 13 - index * 7)
        paths = c.ls("marker", long=True, type="joint")
        matrices = {path: c.xform(path, q=True, ws=True, m=True) for path in paths}
        snapshot = p._capture_studio_joint_world_matrices(root)
        pivots = p._capture_studio_joint_positions(root)
        self.assertIn("origin", snapshot)
        for path in paths:
            c.setAttr(path + ".translateX", -1)
            c.setAttr(path + ".rotateZ", 0)
        p._restore_studio_joint_world_matrices(root, snapshot)
        for path in paths:
            self.assertLess(math.dist(c.xform(path, q=True, ws=True, m=True), matrices[path]), 1e-6)
            c.setAttr(path + ".translateX", -2)
        p._restore_studio_joint_world_positions(root, pivots)
        p._restore_studio_joint_world_positions(root, {"marker": (-20, 0, 0)})
        for path in paths:
            self.assertLess(math.dist(c.xform(path, q=True, ws=True, m=True), matrices[path]), 1e-6)

    def test_selected_lid_preserves_unselected_tip_locks_and_channels(self):
        c, p = self.c, self.placer
        c.select(clear=True)
        root = c.joint(name="origin")
        eye = c.joint(name="l_eye", p=(3, 9, 4))
        tips = []
        for i in (1, 2):
            c.select(eye)
            c.joint(name="l_upper_eyelid%d" % i, p=(3, 9, 4))
            tips.append(c.joint(name="l_upper_eyelidTip%d" % i, p=(3, 9+i*.25, 4.85)))
        selected, other = tips
        c.joint(other, edit=True, degreeOfFreedom="z")
        c.setAttr(other + ".rotateZ", 18)
        c.setAttr(other + ".translateY", lock=True)
        before = c.xform(other, q=True, ws=True, m=True)
        with patch.object(self.face, "solve_reference_eyelid_tip_points", return_value={}):
            report = p.fit_selected_mapped_joints(self.body, {"Reference": root}, [selected])
        self.assertEqual(set(report["placed"]), {selected})
        self.assertGreater(c.xform(selected, q=True, ws=True, t=True)[2], 4.95)
        self.assertEqual(c.joint(other, q=True, degreeOfFreedom=True), "z")
        self.assertTrue(c.getAttr(other + ".rotateX", lock=True))
        self.assertTrue(c.getAttr(other + ".translateY", lock=True))
        self.assertAlmostEqual(c.getAttr(other + ".rotateZ"), 18)
        self.assertLess(math.dist(c.xform(other, q=True, ws=True, m=True), before), 1e-6)
        self.assertEqual(set(report["orientations"]["eyelids"]), {"l_upper_eyelid1"})
