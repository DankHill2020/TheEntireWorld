import ast,json,unittest
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.repair_prompt_enforcement_service import normalize_repair_response
from tech_connector.services.executable_reference_service import parse_reference
class FunctionImportReferenceTests(unittest.TestCase):
 def normalize(self,source):
  stage=ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='',user_prompt='')
  return normalize_repair_response(stage,source)[0]
 def test_numerical_import_retains_alias_and_docstring(self):
  source=self.normalize('import math as m\ndef evaluate(x):\n """Compute a value."""\n return m.floor(x)')
  namespace={};exec(source,namespace)
  self.assertEqual(-2,namespace['evaluate'](-1.5));self.assertEqual('Compute a value.',namespace['evaluate'].__doc__)
  self.assertEqual(1,len(ast.parse(source).body))
 def test_unverified_import_is_not_relocated(self):
  source=self.normalize('import made_up_sdk\ndef evaluate(x): return made_up_sdk.call(x)')
  self.assertFalse(any(isinstance(n,ast.Import) for n in ast.walk(ast.parse(source))))
 def test_default_evaluation_import_is_not_silently_moved(self):
  source=self.normalize('import math\ndef evaluate(x=math.pi): return x')
  self.assertFalse(any(isinstance(n,ast.Import) for n in ast.walk(ast.parse(source))))
 def test_reference_rejects_helper_self_shadowing(self):
  _,errors=parse_reference(json.dumps({'source':'def helper(x): return x\ndef evaluate(rows):\n for row in rows:\n  helper=helper(row)\n return rows'}),[('sample.py','','def evaluate(rows): return rows')])
  self.assertTrue(any('Callable local binding conflict' in e for e in errors),errors)
