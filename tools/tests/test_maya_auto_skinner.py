"""Run with mayapy -m unittest discover -s tests -p test_maya_auto_skinner.py."""

import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


@unittest.skipUnless(Path(sys.executable).stem.lower() == 'mayapy', 'requires mayapy')
class SurfaceBindingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import maya.standalone
        os.environ['MAYA_SKIP_USERSETUP_PY'] = os.environ['TC_MAYA_OFFLINE_BATCH'] = '1'
        maya.standalone.initialize(name='python')
        from maya_tools.Rigging import auto_skinner, skin_quality, skin_weight_command
        cls.skin, cls.quality, cls.command = auto_skinner, skin_quality, skin_weight_command
        cls.cmds = auto_skinner.cmds

    @classmethod
    def tearDownClass(cls):
        import maya.standalone
        maya.standalone.uninitialize()

    def setUp(self):
        self.cmds.file(new=True, force=True)
        self.cmds.undoInfo(state=True)

    def _sheets(self, order):
        # Two almost touching quads. Every vertex is close to both joints,
        # but their surfaces have no connecting edge.
        om = self.skin.om
        xyz = [(x, y, z) for z in (0., .02) for x, y in ((-1,-1), (1,-1), (1,1), (-1,1))]
        idx = [order.index(i) for i in range(8)]
        obj = om.MFnMesh().create([om.MPoint(*xyz[i]) for i in order], [4, 4], idx)
        mesh = om.MFnDagNode(obj).fullPathName()
        joints = []
        for name, z in (("near", 0.), ("far", .02)):
            self.cmds.select(clear=True)
            joints.append(self.cmds.joint(name=name, p=(0, 0, z)))
        return mesh, joints

    def _weights(self, mesh):
        state = self.quality.weight_state(mesh)
        return [{self.skin._short_name(k): state[5][v * state[6] + i] for i, k in enumerate(state[7])}
                for v in range(state[2].numVertices)]

    def test_disconnected_surfaces_keep_their_own_weights_after_reindexing_and_redo(self):
        for order in (list(range(8)), [7, 3, 0, 4, 5, 1, 6, 2]):
            self.cmds.file(new=True, force=True)
            mesh, joints = self._sheets(order)
            params = dict(mesh_name=mesh, influence_joints=joints, smooth_iterations=2)
            preview = self.skin.preview_auto_skin(**params)
            self.assertIsNone(self.skin.find_skin_cluster(mesh))
            self.assertEqual(preview['solver'], 'surface_distance')
            report = self.skin.auto_skin(**params, expected_context_fingerprint=preview['context_fingerprint'])
            expected = [{'near': float(i < 4), 'far': float(i >= 4)} for i in order]
            self.assertEqual(self._weights(mesh), expected)
            self.assertTrue(report['inspection']['ok'])
            self.cmds.undo()
            self.assertIsNone(self.skin.find_skin_cluster(mesh))
            self.cmds.redo()
            self.assertEqual(self._weights(mesh), expected)

    def test_stale_preview_rejects_a_changed_solve_even_when_the_scene_did_not_change(self):
        mesh, joints = self._sheets(list(range(8)))
        preview = self.skin.preview_auto_skin(mesh, joints)
        with self.assertRaisesRegex(ValueError, 'preview'):
            self.skin.auto_skin(mesh, joints, falloff=3, expected_context_fingerprint=preview['context_fingerprint'])
        self.assertIsNone(self.skin.find_skin_cluster(mesh))

    def test_locked_and_unselected_rows_survive_batched_edits(self):
        mesh, joints = self._sheets(list(range(8)))
        result = self.skin.auto_skin(mesh, joints)
        self.cmds.skinPercent(result['skin_cluster'], mesh + ".vtx[0]", transformValue=[("near", .4), ("far", .6)])
        self.cmds.setAttr("far.liw", 1)
        before = self._weights(mesh)
        params = dict(mesh_name=mesh, influence_joints=joints, vertex_indices=[0, 1])
        with self.assertRaisesRegex(ValueError, 'protected influence'):
            self.skin.preview_auto_skin(**params, region_masks=[dict(vertices=[0], influences=['near'])])
        with self.assertRaisesRegex(ValueError, 'protected'):
            self.skin.auto_skin_mesh(mesh, root_joint=joints[0])
        # Force one row per native call without changing the geometry.
        with patch.object(self.quality, "MAX_WEIGHT_VALUES", 2):
            self.skin.auto_skin(**params, overwrite_existing_weights=True)
        self.assertEqual(self._weights(mesh), before)

    def test_failure_in_later_batch_rolls_back_the_whole_bind(self):
        mesh, joints = self._sheets(list(range(8)))
        apply = self.command.apply_weights
        calls = []

        def fail_second(*args, **kwargs):
            calls.append(args[2])
            if len(calls) == 2:
                raise RuntimeError("injected second batch failure")
            return apply(*args, **kwargs)

        with patch.object(self.quality, "MAX_WEIGHT_VALUES", 6), \
                patch.object(self.command, "apply_weights", side_effect=fail_second):
            with self.assertRaisesRegex(RuntimeError, "injected second batch failure"):
                self.skin.auto_skin(mesh, joints)
        self.assertEqual(len(calls), 2)
        self.assertIsNone(self.skin.find_skin_cluster(mesh))

    def test_connected_strip_respects_painted_regions_and_an_actual_bend(self):
        c = self.cmds
        mesh = c.polyPlane(width=6, height=1, subdivisionsX=12, subdivisionsY=2,
                           constructionHistory=False)[0]
        c.select(clear=True)
        root = c.joint(name="base", p=(-3, 0, 0))
        tip = c.joint(name="hinge", p=(0, 0, 0))
        c.joint(name="end", p=(3, 0, 0))
        xs = [c.xform(f"{mesh}.vtx[{i}]", query=True, worldSpace=True, translation=True)[0]
              for i in range(c.polyEvaluate(mesh, vertex=True))]
        # This mask deliberately overrides the nearest driver past the hinge.
        masks = [dict(vertices=[i for i, x in enumerate(xs) if x <= .5], influences=[root])]
        self.skin.auto_skin(mesh, root_joint=root, region_masks=masks, smooth_iterations=2)
        weights = self._weights(mesh)
        self.assertTrue(all(row["base"] == 1 for x, row in zip(xs, weights) if x <= .5))
        self.assertTrue(any(row["hinge"] > .5 for x, row in zip(xs, weights) if x > .5))
        protected, distal = xs.index(min(xs)), xs.index(max(xs))
        result = self.quality.test_skin_poses(
            mesh, [dict(name="bend", rotations={tip: [0, 0, 20]})], vertex_indices=[protected, distal]
        )
        self.assertTrue(result['ok'] and result['restored'])
        moved = result['poses'][0]['vertex_displacements']
        self.assertFalse(moved[0]["moved"])
        self.assertTrue(moved[1]["moved"])
        self.assertEqual(weights, self._weights(mesh))

    def test_explicit_partial_palette_preserves_the_rest_even_without_locks(self):
        mesh, joints = self._sheets(list(range(8)))
        result = self.skin.auto_skin(mesh, joints)
        self.cmds.skinPercent(result['skin_cluster'], mesh + ".vtx[0]", transformValue=[("near", .4), ("far", .6)])
        before = self._weights(mesh)
        self.skin.auto_skin(mesh, joints[:1], vertex_indices=[0], overwrite_existing_weights=True)
        self.assertEqual(self._weights(mesh), before)

    def test_studio_taper_respects_the_rig_axes_and_painted_vertices(self):
        try:
            import numpy
        except ImportError:
            self.skipTest("Anatomical taper unavailable without NumPy")
        from tech_connector.game_engine.deformation.skinning_tool_service import SkinInfluence

        # The rig's up axis is Z and its left side faces +Y in this scene.
        influences = [
            SkinInfluence(name, point, metadata={'parent_id': parent})
            for name, point, parent in (
                ('pelvis', (0, 0, 1), ''), ('neck1', (0, 0, 1.8), 'pelvis'),
                ('l_upperarm', (0, .2, 1.6), 'neck1'),
                ('l_thigh', (0, .1, 1), 'pelvis'), ('r_thigh', (0, -.1, 1), 'pelvis'),
                ('l_knee', (0, .08, .5), 'l_thigh'), ('r_knee', (0, -.08, .5), 'r_thigh'),
            )
        ]
        vertices = [(0, .08, .5), (0, .08, .51), (0, 0, 0), (0, 0, 2)]
        original = {'l_knee': .9, 'r_knee': .1}
        rows = {0: dict(original), 1: dict(original)}
        self.assertTrue(self.skin._taper_studio_rows(vertices, influences, rows, {1: set(original)}, 4))
        self.assertEqual(rows[0], {'l_knee': 1.})
        self.assertEqual(rows[1], original)

    def test_stale_foreign_weight_edit_does_not_consume_artist_undo(self):
        mesh, joints = self._sheets(list(range(8)))
        c = self.cmds
        report = self.skin.auto_skin(mesh, joints)
        before = self._weights(mesh)
        args = dict(mesh_name=mesh, influence_joints=joints[:1], vertex_indices=[0])
        preview = self.skin.preview_auto_skin(**args)
        c.skinPercent(report['skin_cluster'], mesh + ".vtx[0]", transformValue=[("near", .7), ("far", .3)])
        changed = self._weights(mesh)
        self.assertNotEqual(before, changed)
        with self.assertRaisesRegex(ValueError, 'changed after the preview'):
            self.skin.auto_skin(**args, overwrite_existing_weights=True,
                                expected_context_fingerprint=preview['context_fingerprint'])
        self.assertEqual(self._weights(mesh), changed)
        c.undo()
        self.assertEqual(self._weights(mesh), before)
        c.redo()
        self.assertEqual(self._weights(mesh), changed)

    def test_overlapping_masks_cannot_exclude_every_driver(self):
        mesh, joints = self._sheets(list(range(8)))
        masks = [dict(vertices=[2], influences=[j]) for j in joints]
        with self.assertRaisesRegex(ValueError, "Overlapping region masks"):
            self.skin.preview_auto_skin(mesh, joints, region_masks=masks)
        self.assertIsNone(self.skin.find_skin_cluster(mesh))
