import unittest
from tech_connector.services.project_edit_workflow_part_09 import _callable_behavior_fingerprint
from tech_connector.services.project_edit_agent_part_05 import enforce_project_edit_explicit_cleanup
from tech_connector.services.explicit_edit_scope_service import narrow_explicit_edit_manifest
from tech_connector.services.reference_binding_rename_service import reference_binding_rename_stage,apply_reference_binding_rename
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
class EffectiveDefinitionCleanupTests(unittest.TestCase):
 def test_python_last_definition_is_behavior_baseline(self):
  before='def count(x): return x\ndef count(x): return 0'
  self.assertEqual(_callable_behavior_fingerprint(before,'count'),_callable_behavior_fingerprint('def count(x): return 0','count'))
  self.assertNotEqual(_callable_behavior_fingerprint(before,'count'),_callable_behavior_fingerprint('def count(x): return x','count'))
 def test_explicit_unused_private_helper_is_removed_and_not_regenerated(self):
  source='def _old(x): return x\ndef main(x): return x+1\n'
  prompt='In item.py remove obsolete _old and fix main(x).'
  records=narrow_explicit_edit_manifest(prompt,[{'path':'item.py','public_symbols':['_old','main']}])
  self.assertEqual(['main'],records[0]['public_symbols'])
  files,notes=enforce_project_edit_explicit_cleanup([('item.py',source,source)],request_prompt=prompt)
  self.assertNotIn('def _old',files[0][2]);self.assertIn('def main',files[0][2]);self.assertTrue(notes)
 def test_referenced_helper_is_not_silently_deleted(self):
  source='def _old(x): return x\ndef main(x): return _old(x)\n'
  files,_=enforce_project_edit_explicit_cleanup([('item.py',source,source)],request_prompt='Remove obsolete _old.')
  self.assertIn('def _old',files[0][2])
 def test_reference_rename_retains_imports_and_helper_call(self):
  source='import math\ndef build(rows):\n result=[]\n for row in rows:\n  helper=helper(row)\n  result.append(helper)\n return result\n'
  stage=ProjectEditPromptStage(key='reference',label='Reference',system_prompt='',user_prompt='')
  current,plan=reference_binding_rename_stage(stage,source)
  fixed,errors=apply_reference_binding_rename('{"replacement_identifier":"value"}',plan)
  self.assertEqual([],errors);namespace={'helper':lambda x:x+1};exec(fixed,namespace);self.assertEqual([2],namespace['build']([1]));self.assertIn('import math',fixed)
