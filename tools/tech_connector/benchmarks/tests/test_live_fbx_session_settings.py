"""Session-global FBX settings and animation take selection controls."""
import tempfile,unittest,sys,types
from pathlib import Path
from unittest.mock import Mock,patch
from maya_tools.Animation.bridge_import import import_fbx
from blender_tools.io import export_fbx
class LiveFbxSessionTests(unittest.TestCase):
 def host(self,fail=False):
  cmds=Mock();cmds.pluginInfo.return_value=True;cmds.namespace.side_effect=lambda **kw:kw.get('exists')=='clip';cmds.objExists.return_value=True;cmds.ls.return_value=[]
  def file(*args,**kwargs):
   if kwargs.get('query'):return 'unsaved_rig.mb'
   if fail:raise RuntimeError('import failed')
   return ['clip_1:root']
  cmds.file.side_effect=file;mel=Mock();mel.eval.side_effect=lambda code:'merge' if code=='FBXImportMode -q' else None
  return cmds,mel
 def test_default_import_is_isolated_and_restores_saved_merge_mode(self):
  cmds,mel=self.host()
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'clip.fbx';p.write_bytes(b'fixture')
   with patch.dict(sys.modules,{'maya':types.SimpleNamespace(cmds=cmds,mel=mel),'maya.cmds':cmds,'maya.mel':mel}):r=import_fbx(str(p))
   self.assertEqual('clip_1',r['namespace']);actual=[c for c in cmds.file.call_args_list if c.kwargs.get('i')][0];self.assertEqual('clip_1',actual.kwargs['namespace']);self.assertFalse(actual.kwargs['mergeNamespacesOnClash']);self.assertEqual(['FBXImportMode -q','FBXImportMode -v "add"','FBXImportMode -v "merge"'],[c.args[0] for c in mel.eval.call_args_list])
 def test_import_failure_also_restores_session_mode(self):
  cmds,mel=self.host(True)
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'clip.fbx';p.write_bytes(b'fixture')
   with patch.dict(sys.modules,{'maya':types.SimpleNamespace(cmds=cmds,mel=mel),'maya.cmds':cmds,'maya.mel':mel}):
    with self.assertRaisesRegex(RuntimeError,'import failed'):import_fbx(str(p))
   self.assertEqual('FBXImportMode -v "merge"',mel.eval.call_args.args[0])
 def test_scene_export_does_not_rebase_all_action_takes(self):
  with patch.dict(sys.modules,{'bpy':Mock()}),patch('blender_tools.io.export_fbx_file',return_value=Path('out.fbx')) as exporter:
   export_fbx('out.fbx');options=exporter.call_args.kwargs;self.assertTrue(options['bake_anim']);self.assertFalse(options['bake_anim_use_all_actions']);self.assertFalse(options['bake_anim_use_nla_strips']);self.assertFalse(options['add_leaf_bones'])
