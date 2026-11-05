import unittest
from tech_connector.services.project_edit_agent_part_01 import extract_project_edit_artifact_requirements
class RequirementContinuationTests(unittest.TestCase):
 def test_implementation_and_parameter_sentences_keep_owner(self):
  prompt='In wallet.py remove obsolete imports; implement can_pay(balance, cost). Balance is a nonnegative real number. Reject negative cost with ValueError. Return a bool using external_check(balance) and balance >= cost. In panel.py fix summary(balance, cost): use can_pay. Propagate ValueError.'
  rows=extract_project_edit_artifact_requirements(prompt)
  for row in rows:
   text=row['text']
   if any(term in text for term in ['implement can_pay','Balance is','Reject negative','Return a bool']):self.assertTrue(text.startswith('In wallet.py '),text)
   if 'Propagate ValueError' in text:self.assertTrue(text.startswith('In panel.py '),text)
 def test_explicit_new_file_switches_context(self):
  rows=extract_project_edit_artifact_requirements('In first.py implement process(items). In second.py implement finish(items). Return a fresh list of items.')
  self.assertTrue(next(r['text'] for r in rows if 'Return a fresh' in r['text']).startswith('In second.py '))
