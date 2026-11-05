"""Controls for live transfer prompt scope and qualified operation names."""
import unittest
from tech_connector.game_engine.integration.dynamic_pipeline_compiler_service import extract_explicit_operation_mentions, infer_dcc_export_scope, _requests_blender_control_rig
from tech_connector.services.prompt.pipeline_prompt_flow_service import resolve_pipeline_prompt_flow
class LivePromptScopeTests(unittest.TestCase):
 def test_fully_qualified_blender_import_does_not_request_maya_import(self):
  rows,missing=extract_explicit_operation_mentions('Export from Maya using maya_tools.Animation.anim_export.bridge_export.export_fbx and import into Blender using blender_tools.io.import_fbx.', ['maya','blender'])
  self.assertFalse(missing);self.assertEqual([('maya','animation.export'),('blender','io.import_fbx')],[(r['contract'].host,r['contract'].operation) for r in rows])
 def test_build_pipeline_does_not_build_rig(self):
  self.assertFalse(_requests_blender_control_rig('Build a pipeline to export the selected rig from Maya and import into Blender.'))
  for p in ('remake our official rig in Blender','build a control rig for the imported armature','create editable controls on the imported rig'):
   self.assertTrue(_requests_blender_control_rig(p),p)
 def test_selected_animated_mesh_requires_selection(self):
  self.assertTrue(infer_dcc_export_scope('export the selected animated mesh and skeleton',host='maya',subject='animation')['require_selection'])
 def test_named_host_selected_character_requires_selection(self):
  for prompt,host in [('export the selected Maya character skeleton','maya'),('export the selected Blender rig','blender')]:
   self.assertTrue(infer_dcc_export_scope(prompt,host=host,subject='skeletal_mesh')['require_selection'],prompt)
 def test_full_transfer_has_only_requested_stages(self):
  f=resolve_pipeline_prompt_flow('Build a pipeline to export the selected animated mesh and skeleton from Maya to C:/tmp/live.fbx using maya_tools.Animation.anim_export.bridge_export.export_fbx with frames 1 to 24 and import that FBX into Blender using blender_tools.io.import_fbx.', ['C:/depot/tools'])
  self.assertTrue(f['ok']);stages=f['action_graph']['stages'];self.assertEqual([('maya','animation.export'),('blender','io.import_fbx')],[(s['host'],s['operation']) for s in stages]);self.assertTrue(stages[0]['params']['nodes']['require_selection'])
