"""Isolated geometry recapture must preserve approved rig labels and provenance."""

from collections import namedtuple
from contextlib import redirect_stderr
from copy import deepcopy
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from maya_tools.Rigging import train_existing_references as train


Point = namedtuple("Point", "x y z")


def _reference(points, signature, bounds):
    origin, height, metrics = train._frame(bounds)
    vertices = {
        str(i): [(p[j] - origin[j]) / height for j in range(3)]
        for i, p in enumerate(points)
    }
    return {
        "case_id": "reviewed",
        "mesh": dict(metrics, node="|body"),
        "skeleton": {"points": {"pelvis": [0.1, 0.4, 0.2]}},
        "topology": dict(signature, vertices=vertices),
    }


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.points = [Point(i % 3, i % 11, i % 5 - 2) for i in range(128)]
        self.signature = {"vertex_count": 128, "face_count": 100, "connectivity_sha256": "a" * 64}
        self.shape = (0, 0, -2, 2, 10, 2)
        self.legacy = (-4, -1, -4, 2, 14, 3)
        self.approved = _reference(self.points, self.signature, self.legacy)

    def capture(self):
        return train._verified_features(
            self.approved, self.points, self.signature, self.shape, self.legacy, 17
        )

    def test_legacy_bounds_preserve_world_pivots_on_evaluated_surface(self):
        before = deepcopy(self.approved)
        verified, fresh = self.capture()
        self.assertEqual(before, self.approved)
        evidence = fresh["geometry_verification"]
        self.assertEqual(evidence["frame"], "transform")
        self.assertEqual(evidence["sample_count"], 128)
        self.assertEqual(evidence["max_error_over_height"], 0)
        # Legacy world position (0.5, 5, 2.5), now relative to (1, 0, 0).
        self.assertEqual(verified["skeleton"]["points"]["pelvis"], [-0.05, 0.5, 0.25])
        self.assertEqual(fresh["mesh"]["profile_features"],
                         train.ml._mesh_profile_features(self.points, self.shape, 10))
        self.assertEqual(fresh["mesh"]["landmark_vertices"]["17"], [0.1, 0.6, 0])
        train._check_geometry(verified, fresh)

    def test_refuse_different_geometry_with_matching_counts_and_bounds(self):
        self.points[-1] = self.points[-1]._replace(x=0.25)
        with self.assertRaisesRegex(ValueError, "Geometry differs"):
            self.capture()

    def test_refuse_invalid_connectivity_or_indices_and_nonfinite_surface(self):
        self.signature["connectivity_sha256"] = "b" * 64
        with self.assertRaisesRegex(ValueError, "Connectivity"):
            self.capture()
        self.signature["connectivity_sha256"] = "a" * 64
        samples = self.approved["topology"]["vertices"]
        samples["128"] = samples.pop("127")
        with self.assertRaisesRegex(ValueError, "surface indices"):
            self.capture()
        del samples["128"]
        self.points[-1] = self.points[-1]._replace(z=float("nan"))
        with self.assertRaisesRegex(ValueError, "Non-finite"):
            self.capture()

    def test_selection_cannot_add_unplanned_or_unapproved_cases(self):
        with tempfile.TemporaryDirectory() as folder:
            atlas = Path(folder) / "atlas"
            atlas.mkdir()
            train.write(atlas / "manifest.json", {"captured": []})
            train.write(atlas / "training_registry.json", {"cases": []})
            stage = Path(folder) / "stage"
            for name in ("../hidden", next(iter(train.NEW_CASES))):
                argv = ["train", str(atlas), str(stage), "--recapture", "--case", name]
                with patch.object(sys, "argv", argv), redirect_stderr(io.StringIO()) as log:
                    with self.assertRaises(SystemExit):
                        train.main()
                self.assertIn("Not in the selected approval plan", log.getvalue())
                self.assertFalse(stage.exists())


@unittest.skipUnless(Path(sys.executable).stem.lower() == "mayapy", "requires Maya standalone")
class StandaloneCaptureTests(unittest.TestCase):
    def test_only_recorded_surface_is_read_and_batch_scene_is_disposed(self):
        import maya.standalone
        maya.standalone.initialize(name="python")
        self.addCleanup(maya.standalone.uninitialize)
        import maya.cmds as cmds
        from maya_tools.Rigging import joint_placement_reference_builder as builder

        with tempfile.TemporaryDirectory() as folder:
            scene = Path(folder) / "surface.ma"
            body = cmds.polyCube(name="body", subdivisionsWidth=8, subdivisionsHeight=8,
                                 constructionHistory=False)[0]
            cmds.group(body, name="rig")
            cmds.polyCube(name="other", subdivisionsWidth=16, subdivisionsHeight=16,
                          width=8, constructionHistory=False)
            approved = _reference(builder._mesh_points(body), train.ml.mesh_topology_signature(body),
                                  cmds.exactWorldBoundingBox(body))
            cmds.file(rename=scene.as_posix())
            cmds.file(save=True, type="mayaAscii")
            original = scene.read_bytes()
            with self.assertRaisesRegex(RuntimeError, "empty"):
                train._capture_approved_features(approved, scene)
            self.assertTrue(cmds.objExists(body))
            cmds.file(new=True, force=True)
            with patch.object(cmds, "file", wraps=cmds.file) as file_ops:
                _, fresh = train._capture_approved_features(approved, scene)
            imports = [call.kwargs for call in file_ops.call_args_list if call.kwargs.get("i")]
            self.assertEqual(len(imports), 1)
            self.assertIs(imports[0]["executeScriptNodes"], False)
            self.assertEqual(imports[0]["loadReferenceDepth"], "none")
            self.assertEqual(fresh["mesh"]["node"], "|rig|body")
            self.assertEqual(fresh["skeleton"], approved["skeleton"])
            self.assertFalse(cmds.ls(type="mesh"))
            approved["topology"]["vertices"]["0"][0] += 0.1
            with self.assertRaisesRegex(ValueError, "Geometry differs"):
                train._capture_approved_features(approved, scene)
            self.assertFalse(cmds.ls(type="mesh"))
            self.assertEqual(scene.read_bytes(), original)
