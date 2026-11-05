import json,unittest
from tech_connector.services.repair_prompt_enforcement_service import _algorithmic_repair_guidance
from tech_connector.services.executable_reference_service import build_reference_stage
class ReferenceStyleScopeTests(unittest.TestCase):
 def test_production_keeps_docs_but_oracle_keeps_only_algorithmic_guidance(self):
  clauses=['Add useful public docstrings.','Reject bool inputs even though bool is an int subclass.']
  self.assertIn('Document every new nested helper',_algorithmic_repair_guidance(clauses))
  oracle=_algorithmic_repair_guidance(clauses,include_documentation=False)
  self.assertNotIn('Document every new nested helper',oracle);self.assertIn('bool is an int subclass',oracle)
 def test_reference_context_retains_all_original_clauses(self):
  clauses=['Return a tuple.','Add useful public docstrings.']
  stage=build_reference_stage('Original request',[('subject.py','','def f(value): return value')],'f',clauses)
  self.assertEqual(json.loads(stage.user_prompt)['owner_requirements'],clauses)
  self.assertNotIn('Document every new nested helper',stage.system_prompt)
