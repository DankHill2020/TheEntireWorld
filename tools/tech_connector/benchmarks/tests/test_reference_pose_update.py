"""Reference-pose sampling, staged editor edits and non-rebinding checks."""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtWidgets import QApplication,QDialog
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.ui.game_engine.reference_pose_dialog import ReferencePoseDialog,stage_reference_pose_update
from tech_connector.ui.game_engine.asset_editor_workspace import DedicatedAssetEditor


class ReferencePoseUpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.api=TCEditorAPI(self.temp.name)
        self.skeleton=self.api.create_skeleton("Hero",bones=[{"name":"root","parent":"","reference_pose":{"translation":[0,0,0],"rotation":[0,0,0],"scale":[1,1,1]}},{"name":"hips","parent":"root","reference_pose":{"translation":[0,1,0],"rotation":[0,0,0],"scale":[1,1,1]},"reference_translation":[0,1,0]}])
        self.clip=self.api.animation.create_clip("PoseClip",skeleton_id=self.skeleton.asset_id,duration_seconds=1,sample_rate=30)
        self.api.animation.update(self.clip.asset_id,{"tracks":[{"bone":"hips","keys":[{"time":0,"translation":[0,1,0],"rotation":[0,170,0]},{"time":1,"translation":[0,3,0],"rotation":[0,-170,0]}]}]})
    def tearDown(self):self.app.processEvents();self.temp.cleanup()
    def test_animation_frame_sampling_preserves_hierarchy_and_unselected_channels(self):
        original=self.api.properties(self.skeleton.asset_id)
        result=self.api.preview_skeleton_pose_update(self.skeleton.asset_id,self.clip.asset_id,frame=15)
        hips=result["properties"]["bones"][1]
        self.assertEqual([0,2,0],hips["reference_pose"]["translation"])
        self.assertEqual([0,180,0],hips["reference_pose"]["rotation"])
        self.assertEqual([1,1,1],hips["reference_pose"]["scale"])
        self.assertEqual([0,2,0],hips["reference_translation"])
        self.assertEqual("root",hips["parent"])
        self.assertEqual(original,self.api.properties(self.skeleton.asset_id))
        self.assertTrue(result["warnings"])
    def test_pose_asset_updates_retarget_only(self):
        pose=self.api.create_pose_asset("TPose",skeleton_id=self.skeleton.asset_id,bones={"hips":{"rotation":[0,45,0]}})
        before=self.api.properties(self.skeleton.asset_id)
        self.api.update_skeleton_pose_from_asset(self.skeleton.asset_id,pose.asset_id,target="retarget")
        after=self.api.properties(self.skeleton.asset_id)
        self.assertEqual(before["bones"],after["bones"])
        self.assertEqual([0,45,0],after["retarget_pose"]["hips"]["rotation"])
    def test_channel_options_and_strict_partial_validation(self):
        result=self.api.preview_skeleton_pose_update(self.skeleton.asset_id,self.clip.asset_id,frame=30,channels=["rotation"])
        self.assertEqual([0,1,0],result["properties"]["bones"][1]["reference_pose"]["translation"])
        with self.assertRaises(ValueError):self.api.preview_skeleton_pose_update(self.skeleton.asset_id,self.clip.asset_id,allow_partial=False)
        with self.assertRaises(ValueError):self.api.preview_skeleton_pose_update(self.skeleton.asset_id,self.clip.asset_id,bones=["missing"])
    def test_additive_other_skeleton_out_of_range_and_nonfinite_rejected(self):
        for frame in [-1,31,float("nan")]:
            with self.assertRaises(ValueError):self.api.preview_skeleton_pose_update(self.skeleton.asset_id,self.clip.asset_id,frame=frame)
        self.api.animation.update(self.clip.asset_id,{"additive":{"enabled":True}})
        with self.assertRaises(ValueError):self.api.preview_skeleton_pose_update(self.skeleton.asset_id,self.clip.asset_id)
        self.api.animation.update(self.clip.asset_id,{"additive":{"enabled":False},"skeleton_id":"other"})
        with self.assertRaises(ValueError):self.api.preview_skeleton_pose_update(self.skeleton.asset_id,self.clip.asset_id)
    def test_skin_payload_stays_unchanged(self):
        mesh=self.api.create_skeletal_mesh_asset("Mesh",skeleton_id=self.skeleton.asset_id,bones=["root","hips"])
        skin=self.api.create_skin_binding("Skin",mesh_id=mesh.asset_id,skeleton_id=self.skeleton.asset_id,dcc_payload={"influences":[{"name":"root","inverse_bind_matrix":[1]*16}],"vertex_weights":[{"vertex_index":0,"weights":{"root":1}}]})
        before=self.api.database.asset(skin.asset_id).source_path.read_bytes()
        self.api.update_skeleton_pose_from_asset(self.skeleton.asset_id,self.clip.asset_id,frame=15)
        self.assertEqual(before,self.api.database.asset(skin.asset_id).source_path.read_bytes())
    def test_dialog_invalidates_preview_after_option_change(self):
        dialog=ReferencePoseDialog(self.api,self.skeleton.asset_id,self.api.properties(self.skeleton.asset_id))
        try:
            dialog.source.setCurrentIndex(dialog.source.findData(self.clip.asset_id));dialog.preview()
            self.assertTrue(dialog.apply_button.isEnabled())
            dialog.frame.setValue(15);self.assertFalse(dialog.apply_button.isEnabled())
            dialog.preview();self.assertEqual([0,2,0],dialog.result_values["bones"][1]["reference_pose"]["translation"])
        finally:dialog.close();dialog.deleteLater();self.app.processEvents()
    def test_editor_stages_then_undoes_and_saves(self):
        editor=DedicatedAssetEditor(self.temp.name,self.api.database)
        try:
            self.assertTrue(editor.open_asset(self.skeleton.asset_id))
            original=self.api.properties(self.skeleton.asset_id)
            editor_original=editor._collect_editor_values()
            def choose(dialog):
                dialog.source.setCurrentIndex(dialog.source.findData(self.clip.asset_id));dialog.frame.setValue(15);dialog.preview()
                return QDialog.Accepted
            with patch.object(ReferencePoseDialog,"exec",choose):stage_reference_pose_update(editor)
            self.assertEqual(original,self.api.properties(self.skeleton.asset_id))
            self.assertEqual([0,2,0],editor._collect_editor_values()["bones"][1]["reference_pose"]["translation"])
            self.assertTrue(editor.undo());self.assertEqual(editor_original["bones"],editor._collect_editor_values()["bones"])
            self.assertTrue(editor.redo());self.assertTrue(editor.save(compile_after=False))
            self.assertEqual([0,2,0],self.api.properties(self.skeleton.asset_id)["bones"][1]["reference_pose"]["translation"])
        finally:editor.close();editor.deleteLater();self.app.processEvents()

    def test_empty_unknown_and_nonfinite_pose_presets_rejected(self):
        for bones in [{},{"missing":{"translation":[0,0,0]}},{"hips":{"rotation":[float("nan"),0,0]}}]:
            with self.assertRaises(ValueError):self.api.create_pose_asset("Invalid",skeleton_id=self.skeleton.asset_id,bones=bones)
    def test_duplicate_animation_times_fail_without_modifying_target(self):
        before=self.api.properties(self.skeleton.asset_id)
        self.api.animation.update(self.clip.asset_id,{"tracks":[{"bone":"hips","keys":[{"time":0,"translation":[0,1,0]},{"time":0,"translation":[0,2,0]}]}]})
        with self.assertRaises(ValueError):self.api.update_skeleton_pose_from_asset(self.skeleton.asset_id,self.clip.asset_id)
        self.assertEqual(before,self.api.properties(self.skeleton.asset_id))
