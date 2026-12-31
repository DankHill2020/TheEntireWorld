"""Maya XML skin I/O regressions. Run in a fresh mayapy process."""

import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET


@unittest.skipUnless(Path(sys.executable).stem.lower() == "mayapy", "requires mayapy")
class MayaSkinImportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        env = patch.dict(os.environ, MAYA_SKIP_USERSETUP_PY="1", TC_MAYA_OFFLINE_BATCH="1",
                         QT_QPA_PLATFORM="offscreen")
        env.start()
        cls.addClassCleanup(env.stop)
        import maya.standalone
        maya.standalone.initialize(name="python")
        cls.addClassCleanup(maya.standalone.uninitialize)
        from maya_tools.Rigging import skinning_utils
        cls.util, cls.c = skinning_utils, skinning_utils.cmds

    def setUp(self):
        c = self.c
        c.file(new=True, force=True)
        c.undoInfo(state=True)
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.xml = Path(self.folder) / "piece_weights.xml"
        self.mesh = c.polyPlane(name="piece", sx=1, sy=1, ch=False)[0]
        self.root, self.twist = [c.createNode("joint", name=n) for n in ("base", "r_thigh_twist2")]
        self.skin = c.skinCluster(self.root, self.twist, self.mesh, tsb=True)[0]
        self.paint(0.)

    def paint(self, value):
        self.c.skinPercent(self.skin, self.mesh+".vtx[*]", transformValue=[(self.root, 1.), (self.twist, 0.)])
        self.c.skinPercent(self.skin, self.mesh+".vtx[0]",
                           transformValue=[(self.root, 1.-value), (self.twist, value)])

    def weight(self):
        return self.c.skinPercent(self.skin, self.mesh+".vtx[0]", query=True, transform=self.twist)

    def export(self):
        self.util.export_skin_weights([self.mesh], self.folder)
        self.assertTrue(self.xml.exists())

    def load(self):
        return self.util.import_skin_weights([self.mesh], self.folder)

    def test_vertex_zero_and_small_twist_survive_alias_and_sparse_indices(self):
        c = self.c
        self.paint(.000183451)
        self.export()
        spare = c.createNode("joint", name="spare")
        c.skinCluster(self.skin, edit=True, addInfluence=spare, weight=0.)
        self.twist = c.rename(self.twist, "r_thigh2_twist")
        c.skinCluster(self.skin, edit=True, removeInfluence=self.twist)
        c.select(self.mesh, replace=True)
        report = self.load()
        self.assertEqual(report["imported_meshes"], [self.mesh], report)
        self.assertEqual(report["influence_reports"][0]["weighted_twists"], [self.twist])
        self.assertAlmostEqual(self.weight(), .000183451, places=8)
        self.assertEqual(c.ls(sl=True), [self.mesh])

    def test_zero_layer_protects_painted_target_and_keeps_undo_history(self):
        self.export()
        self.paint(.625)
        last = self.c.undoInfo(q=True, undoName=True)
        report = self.load()
        self.assertEqual(report["failure_reports"][0]["reason"], "protected_twist_weights")
        self.assertEqual(self.c.undoInfo(q=True, undoName=True), last)
        self.assertEqual(self.weight(), .625)
        with patch.object(self.util, "_confirm_twist_loss", return_value=True):
            report = self.load()
        self.assertEqual(report["influence_reports"][0]["empty_source_twists"], [self.twist])
        self.assertEqual(self.weight(), 0.)

    def test_source_without_twist_column_cannot_silently_clear_target(self):
        self.c.skinCluster(self.skin, edit=True, removeInfluence=self.twist)
        self.export()
        self.c.skinCluster(self.skin, edit=True, addInfluence=self.twist, weight=0.)
        self.paint(.75)
        self.assertEqual(self.load()["failure_reports"][0]["reason"], "protected_twist_weights")
        self.assertEqual(self.weight(), .75)

    def test_empty_to_empty_is_allowed_and_reported(self):
        self.export()
        result = self.load()
        self.assertEqual(result["imported_meshes"], [self.mesh], result)
        self.assertEqual(result["influence_reports"][0]["empty_source_twists"], [self.twist])

    def test_hik_reports_empty_source_and_prompts_before_replacement(self):
        from maya_tools.Rigging.mocap import hik_ui_skinning as ui
        self.c.select(self.mesh)
        host = Mock(host_mode="maya")
        host.allow_skin_topology_mismatch_checkbox.isChecked.return_value = False
        dialog = Mock()
        dialog.getExistingDirectory.return_value = self.folder
        with patch.object(ui.QtWidgets, "QFileDialog", dialog):
            ui.HIKSkinningMixin.export_skin_weights(host)
            ui.HIKSkinningMixin.import_skin_weights(host)
            _, message, severity = host._notify_operation.call_args.args
            self.assertEqual(severity, "warning")
            self.assertIn(self.twist, message)
            self.paint(.5)
            with patch.object(self.c, "about", return_value=False), \
                    patch.object(self.c, "confirmDialog", return_value="Skip Mesh") as prompt:
                result = ui.HIKSkinningMixin.import_skin_weights(host)
            self.assertEqual(prompt.call_args.kwargs["defaultButton"], "Skip Mesh")
            self.assertFalse(result["imported_meshes"])
            self.assertEqual(self.weight(), .5)

    def test_negligible_xml_residue_cannot_authorize_a_wipe(self):
        self.paint(.1)
        self.export()
        tree = ET.parse(self.xml)
        tree.find("./weights[@source='r_thigh_twist2']/point").set("value", "7.5e-12")
        tree.write(self.xml)
        self.assertEqual(self.load()["failure_reports"][0]["reason"], "protected_twist_weights")
        self.assertAlmostEqual(self.weight(), .1)

    def test_partial_loss_on_weighted_twist_rolls_back(self):
        self.paint(.375)
        self.export()
        self.paint(.75)
        native_import = self.c.deformerWeights

        def partial_import(*args, **kwargs):
            native_import(*args, **kwargs)
            self.c.skinPercent(self.skin, self.mesh+".vtx[1]",
                               transformValue=[(self.root, .5), (self.twist, .5)])

        with patch.object(self.c, "deformerWeights", side_effect=partial_import):
            failure = self.load()["failure_reports"][0]
        self.assertIn("Twist weight mismatch", failure["message"])
        self.assertTrue(failure["rolled_back"])
        self.assertEqual(self.weight(), .75)

    def test_failed_import_never_undoes_an_unrelated_action(self):
        self.paint(.25)
        self.export()
        self.c.undoInfo(openChunk=True, chunkName="Artist Edit")
        self.paint(.75)
        self.c.undoInfo(closeChunk=True)
        with patch.object(self.c, "deformerWeights", side_effect=RuntimeError("failed before write")):
            failure = self.load()["failure_reports"][0]
        self.assertFalse(failure["rolled_back"])
        self.assertEqual(self.c.undoInfo(q=True, undoName=True), "Artist Edit")
        self.assertEqual(self.weight(), .75)

    def test_truncated_range_and_nonzero_defaults(self):
        self.xml.write_text('<deformerWeight><weights source="r_thigh_twist2" defaultValue="0">'
                            '<point index="8" value="0.8"/></weights></deformerWeight>')
        mapping = {self.twist: "|character|" + self.twist}
        tree = ET.parse(self.xml)
        self.assertFalse(self.util._twist_layers(tree, mapping, 4)[1])
        tree.find("weights").set("defaultValue", "0.25")
        self.assertTrue(self.util._twist_layers(tree, mapping, 4)[1])
