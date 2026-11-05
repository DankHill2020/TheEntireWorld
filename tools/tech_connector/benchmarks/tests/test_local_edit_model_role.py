import os,unittest
from unittest.mock import patch
from tech_connector.services.local_edit_model_role_service import local_edit_model as choose
class LocalEditModelRoleTests(unittest.TestCase):
 def setUp(self):
  self.records=[{'path':'a.py'},{'path':'b.py'}];self.settings={'model_source_mode':'local_only','local_multifile_code_model':'ollama:qwen3.5:4b'}
 def test_multiple_writable_targets_use_explicit_role(self):
  self.assertEqual(choose('primary',self.settings,self.records),'qwen3.5:4b')
 def test_single_target_keeps_primary(self):
  self.assertEqual(choose('primary',self.settings,self.records[:1]),'primary')
 def test_cloud_route_is_unchanged(self):
  self.assertEqual(choose('cloud',{**self.settings,'model_source_mode':'auto_with_local_fallback'},self.records),'cloud')
 def test_no_configured_role_keeps_primary(self):
  with patch.dict(os.environ,{'TECH_CONNECTOR_EXPERIMENTAL_MULTIFILE_MODEL':''}):
   self.assertEqual(choose('primary',{'model_source_mode':'local_only'},self.records),'primary')
 def test_tests_do_not_promote_single_file_to_multifile(self):
  self.assertEqual(choose('primary',self.settings,[self.records[0],{'path':'test_a.py','is_test':True}]),'primary')
