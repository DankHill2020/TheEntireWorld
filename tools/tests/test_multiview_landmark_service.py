"""Offline rays and disposable Maya host checks. Run via mayapy -m unittest discover
-s tests -p test_multiview_landmark_service.py to include actual scene readbacks.
"""
from copy import deepcopy
import math
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tech_connector.services import multiview_landmark_service as service


def _views(points):
    """Orthographic cameras looking along +Z and +X, in Maya centimetres."""
    front = [150, 0, 0, 0, 0, 150, 0, 90, 0, 0, 200, 0, 0, 0, 0, 1]
    side = [0, 0, 200, 0, 0, 150, 0, 90, -150, 0, 0, 0, 0, 0, 0, 1]
    return [
        dict(name=name, inverse_view_projection=matrix, detections={
            key: dict(x=.5 + (x if name == "front" else -z) / 300,
                      y=.5 - (y - 90) / 300, confidence=.99)
            for key, (x, y, z) in points.items()
        })
        for name, matrix in (("front", front), ("side", side))
    ]


class CalibrationTests(unittest.TestCase):
    def test_independent_views_and_disagreement(self):
        expected = {"left": (-28, 107, -7), "right": (25, 138, 3)}
        views = _views(expected)
        views[1]["detections"]["right"]["y"] += .012
        points, report = service.triangulate_multiview_landmarks(views, maximum_ray_error=.05)
        self.assertEqual(set(points), {"left"})
        self.assertLess(math.dist(points["left"], expected["left"]), 1e-10)
        self.assertLess(report["accepted"]["left"]["max_ray_error"], 1e-10)
        self.assertIn("disagreement", report["rejected"]["right"])

    def test_projection_and_threshold_preflight(self):
        for offset, value in ((0, 0), (15, 0), (10, 0), (7, math.nan), (11, -math.inf)):
            with self.subTest(offset=offset):
                views = _views({"head": (0, 165, 2)})
                views[0]["inverse_view_projection"][offset] = value
                with self.assertRaises(ValueError):
                    service.triangulate_multiview_landmarks(views)
        views = _views({"head": (0, 165, 2)})
        for args in (dict(minimum_confidence=math.nan), dict(maximum_ray_error=-1),
                     dict(maximum_ray_error=math.inf), dict(minimum_confidence=2)):
            with self.assertRaises(ValueError):
                service.triangulate_multiview_landmarks(views, **args)
        views[1]["clip_depth_range"] = [0, 0]
        with self.assertRaises(ValueError):
            service.triangulate_multiview_landmarks(views)

    def test_intersections_must_be_visible_and_nonparallel(self):
        for translation in (300, -300, None):
            views = _views({"pelvis": (12, 91, 8)})
            if translation is None:
                views[0]["inverse_view_projection"] = views[1]["inverse_view_projection"]
            else:
                views[0]["inverse_view_projection"][11] = translation
            points, report = service.triangulate_multiview_landmarks(views)
            self.assertEqual(points, {})
            self.assertIn("pelvis", report["rejected"])
        with self.assertRaisesRegex(ValueError, "behind"):
            service.triangulate_rays([dict(origin=(0, 0, 1), direction=(0, 0, 1)),
                                      dict(origin=(-1, 0, 0), direction=(1, 0, 0))])

    def test_malformed_coordinates_are_not_valid_detections(self):
        views = _views({"pelvis": (12, 91, 8)})
        for key, value in (("confidence", math.inf), ("confidence", 1.01), ("x", None),
                           ("x", math.nan), ("y", True), ("y", "bad")):
            invalid = deepcopy(views)
            invalid[1]["detections"]["pelvis"][key] = value
            with self.assertRaises(ValueError):
                service.triangulate_multiview_landmarks(invalid)
        for direction in ((0, 0), (1, 2, 3, 4), (0, math.nan, 1), (0, 0, 0)):
            with self.assertRaises(ValueError):
                service.triangulate_rays([dict(origin=(0, 0, 0), direction=direction)])

    def test_image_stem_names_match_model_response_without_network(self):
        fake = SimpleNamespace(OLLAMA_BASE_URL="local", model_for_role=lambda _: "mock",
                               track_desktop_model=lambda _: None, short_task_models=lambda _: [])
        views = _views({"head": (9, 155, -5)})
        detected = {view.pop("name"): view.pop("detections") for view in views}
        for name, view in zip(detected, views):
            view["image_path"] = name + ".png"
        with patch.dict(sys.modules, {"tech_connector.services.ollama_service": fake}), \
                patch.object(Path, "is_file", return_value=True), \
                patch.object(Path, "read_bytes", return_value=b"placeholder"), \
                patch.object(service, "_read_landmark_views", return_value=detected) as read:
            points, report = service.detect_and_triangulate_landmarks(views)
            self.assertLess(math.dist(points["head"], (9, 155, -5)), 1e-9)
            self.assertEqual(report["views"], ["front", "side"])
            self.assertNotIn("name", views[0])
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                service.detect_landmarks_in_images([views[0], views[0]])
            read.assert_called_once()


@unittest.skipUnless(Path(sys.executable).stem.lower() == "mayapy", "requires mayapy")
class MayaCameraFitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import maya.standalone

        os.environ["MAYA_SKIP_USERSETUP_PY"] = os.environ["TC_MAYA_OFFLINE_BATCH"] = "1"
        maya.standalone.initialize(name="python")
        cls.addClassCleanup(maya.standalone.uninitialize)

    def test_calibrated_placement_and_rejected_inputs_leave_other_rig_intact(self):
        from maya import cmds
        from maya_tools.Rigging import rigging_host_adapter as adapter

        placer = adapter.joint_placer
        asset = (Path(placer.__file__).parent / "joint_placement_regression_cases" / "assets"
                 / "quaternius_universal_base" / "Superhero_Female_FullBody.fbx")
        cmds.loadPlugin("fbxmaya", quiet=True)
        cmds.file(asset.as_posix(), i=True, type="FBX", executeScriptNodes=False)
        shape = max(cmds.ls(type="mesh", noIntermediate=True, long=True),
                    key=lambda n: cmds.polyEvaluate(n, vertex=True))
        mesh = cmds.listRelatives(shape, parent=True, fullPath=True)[0]
        originals = cmds.ls(type="joint", long=True)
        root = min(originals, key=lambda n: n.count("|"))
        body, _ = placer.setup_hik.create_rig_mapping(root)
        pairs = {}

        def pair(old, new):
            pairs[old] = cmds.ls(new, long=True)[0]
            children = dict(children=True, fullPath=True, type="joint")
            for a, b in zip(cmds.listRelatives(old, **children) or [], cmds.listRelatives(new, **children) or []):
                pair(a, b)

        pair(root, cmds.duplicate(root, renameChildren=True, returnRootsOnly=True)[0])
        self.assertEqual(set(pairs), set(originals))
        mapping = {key: dict(row, joint=pairs.get(row["joint"], "")) for key, row in body.items()}
        anatomy = placer.mapped_anatomical_joints(mapping)

        def pose(nodes):
            return {n: cmds.xform(n, q=True, ws=True, m=True) for n in nodes}

        def place(views, **kwargs):
            return adapter.execute("rig.place_joints", dict(
                mesh=mesh, joint_map=mapping, landmark_views=views, template_path="",
                maximum_landmark_ray_error=.05, **kwargs,
            ))

        all_joints = originals + list(pairs.values())
        initial = pose(all_joints)
        scene = set(cmds.ls(dag=True, long=True))
        source = {name: initial[anatomy[name]][12:15]
                  for name in ("pelvis", "l_hand", "r_hand", "l_knee", "r_knee")}
        source.update(head=(0, 165, 2), neck=(0, 151, 2))
        views = _views(source)
        wrong = _views(dict(source, head=(0, 135, 2)))
        singular = deepcopy(views)
        singular[0]["inverse_view_projection"][0] = 0
        behind = deepcopy(views)
        behind[0]["inverse_view_projection"][11] = 300
        malformed = deepcopy(views)
        malformed[0]["detections"]["l_hand"]["confidence"] = math.inf
        for bad in (singular, behind, malformed, [], _views({"unsupported": (0, 138, 0)}), wrong):
            reply = place(bad, create_guides=True)
            self.assertFalse(reply["ok"], reply["message"])
            self.assertFalse(reply["changed_ids"])
            self.assertEqual(set(cmds.ls(dag=True, long=True)), scene)
            self.assertEqual(pose(all_joints), initial)
        self.assertIn("review", reply["message"])
        preview = place(views, preview=True)
        self.assertTrue(preview["ok"], preview["message"])
        self.assertFalse(preview["data"]["preview"]["requires_review"])
        self.assertEqual(pose(all_joints), initial)
        result = place(views)
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(len(result["changed_ids"]), len(pairs))
        self.assertEqual(pose(originals), {n: initial[n] for n in originals})
        data = result["data"]
        self.assertEqual(set(data["landmark_detection"]["accepted"]), set(source))
        self.assertFalse(data["placement"]["requires_review"])
        observed = pose(pairs.values())
        for role in source:
            self.assertLess(math.dist(observed[anatomy[role]][12:15],
                                      data["placement"]["points"][role]), 1e-6)
        self.assertAlmostEqual(observed[anatomy["head"]][13], source["head"][1], places=5)
