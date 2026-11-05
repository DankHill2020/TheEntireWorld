import unittest
from tech_connector.services.source_api_contract_service import source_proves_public_api_clause
from tech_connector.services.project_edit_workflow_part_02 import _normalize_generated_files
from tech_connector.services.project_edit_agent_part_05 import enforce_project_edit_explicit_cleanup
class StructuralQualityCleanupTests(unittest.TestCase):
 def test_blanket_signatures_require_real_shape_match(self):
  before='def task(x, *, limit=3): return x'
  self.assertTrue(source_proves_public_api_clause('Keep public APIs',[('task.py',before,'def task(x: int, *, limit=3): return x+1')]))
  self.assertFalse(source_proves_public_api_clause('Keep public APIs',[('task.py',before,'def task(x, limit=4): return x')]))
  self.assertFalse(source_proves_public_api_clause('Keep public APIs and reject empty inputs',[('task.py',before,before)]))
 def test_unsupported_dynamic_exports_stay_on_general_route(self):
  source='SCHEMA=3\ndef task(x): return x'
  self.assertTrue(source_proves_public_api_clause('Preserve public interfaces',[('task.py',source,source)]))
  self.assertFalse(source_proves_public_api_clause('Preserve public interfaces',[('task.py',source,source.replace('SCHEMA=3','SCHEMA=4'))]))
 def test_private_only_cleanup_keeps_other_statements_and_references(self):
  source='obsolete = 4\ndef _old(x): return x\ndef task(x): return _old(x)\n'
  files,_=enforce_project_edit_explicit_cleanup([('task.py',source,source)],request_prompt='Remove obsolete _old.',private_declarations_only=True)
  self.assertEqual(source,files[0][2])
 def test_nested_definition_does_not_delete_unrelated_outer_branch(self):
  source='if True:\n def _old(x): return x\n MARKER=7\ndef task(x): return x\n'
  files,_=enforce_project_edit_explicit_cleanup([('task.py',source,source)],request_prompt='Remove obsolete _old.',private_declarations_only=True)
  self.assertEqual(source,files[0][2])
 def test_official_normalizer_removes_only_explicit_unused_private_helper(self):
  source='def _old(x): return x\ndef task(x): return x+1\n'
  files=_normalize_generated_files([('task.py',source,source)],project_root='.',request_prompt='In task.py remove obsolete _old. Keep task(x).')
  self.assertNotIn('def _old',files[0][2]);self.assertIn('def task',files[0][2])
