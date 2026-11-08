"""Preserve source and structured data exactly in project-edit user envelopes."""
from pathlib import Path
import importlib.util,unittest,json
from tech_connector.services import project_edit_prompt_policy_service as module
class UserEvidencePreservationTests(unittest.TestCase):
 def envelope(self,source):
  return module.build_project_edit_task_envelope(stage_key='function_repair',stage_label='Repair',user_prompt=source)[0]
 def test_unfenced_repeated_python_lines_remain_exact(self):
  source='def f(a,b):\n    if a:\n        return 0\n    if b:\n        return 0\n    return 1\n'
  self.assertTrue(self.envelope(source).endswith(source))
 def test_pretty_json_repeated_scalars_and_braces_remain_valid(self):
  source=json.dumps({'files':[{'name':'a','values':[1,1]},{'name':'b','values':[1,1]}]},indent=2)
  self.assertTrue(self.envelope(source).endswith(source))
 def test_repeated_literals_and_blank_lines_are_evidence(self):
  source='a = """\nvalue\nvalue\n\n\n"""\n'
  self.assertTrue(self.envelope(source).endswith(source))
 def test_amateur_loop_wording_gets_final_dfs_probes(self):
  source='depth first through dependencies; reachable loops raise; missing keys are leaves'
  envelope=self.envelope(source)
  self.assertIn('FINAL STRUCTURAL COUNTEREXAMPLE PROBES',envelope)
  self.assertIn('separate active-path and completed sets',envelope)
  self.assertIn('append that node to the output exactly once',envelope)
 def test_professional_cycle_wording_keeps_original_envelope(self):
  source='depth-first through dependencies; reject reachable cycles; missing keys are leaves'
  envelope=self.envelope(source)
  self.assertNotIn('FINAL STRUCTURAL COUNTEREXAMPLE PROBES',envelope)
  self.assertTrue(envelope.endswith(source))
if __name__=='__main__':unittest.main()
