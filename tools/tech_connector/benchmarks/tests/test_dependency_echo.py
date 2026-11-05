import unittest,importlib.util
from pathlib import Path
from tech_connector.services import verified_dependency_echo_service as module
class EchoTests(unittest.TestCase):
 def check(self,source):return module.normalize_verified_dependency_echo(source,'owner',[{'name':'helper','signature':'helper(value)'}])
 def test_copied_helper_is_discarded_and_existing_helper_is_used(self):
  source='def helper(value): return 999\ndef owner(value): return helper(value)';result,changed=self.check(source);self.assertTrue(changed)
  scope={'helper':lambda value:value+1};exec(result,scope);self.assertEqual(scope['owner'](1),2);self.assertNotIn('999',result)
 def test_unknown_definition_is_rejected(self):
  source='def unknown(value): return 999\ndef owner(value): return helper(value)';self.assertEqual(self.check(source),(source,False))
 def test_top_level_side_effects_are_rejected(self):
  source='side_effect()\ndef owner(value): return helper(value)';self.assertEqual(self.check(source),(source,False))
 def test_ambiguous_owned_definitions_are_rejected(self):
  source='def owner(value): return 1\ndef owner(value): return 2';self.assertEqual(self.check(source),(source,False))
 def test_extra_decorator_is_never_executed(self):
  source='@side_effect()\ndef helper(value): return 999\ndef owner(value): return helper(value)';result,changed=self.check(source);self.assertTrue(changed);scope={'helper':lambda value:value+1};exec(result,scope);self.assertEqual(scope['owner'](1),2)
if __name__=='__main__':unittest.main()
