import unittest
from tech_connector.services.project_edit_agent_part_01 import extract_project_edit_artifact_requirements as extract
class ParameterScopeContinuationTests(unittest.TestCase):
 def test_signed_parameter_clause_keeps_following_rejection_in_owner_file(self):
  rows=extract('In frames.py implement frames(start,end,step=1): return a tuple. Signed start/end frames are allowed. Reject reversed ranges with ValueError. In plan.py implement plan(name): return name.')
  self.assertTrue(any(row['text'].startswith('In frames.py Signed start/end') for row in rows),rows)
  self.assertTrue(any(row['text'].startswith('In frames.py Reject reversed') for row in rows),rows)
 def test_parameter_specific_validation_stays_local(self):
  rows=extract('In grid.py implement cell(position,size): return 0. size must be positive. In plan.py implement plan(rows): return {}.')
  self.assertTrue(any(row['text'].startswith('In grid.py size must') for row in rows),rows)
 def test_new_declaration_replaces_parameter_context(self):
  rows=extract('In a.py implement first(x): return x. In b.py implement second(y): return y. x must remain positive.')
  self.assertTrue(any(row['text']=='x must remain positive' for row in rows),rows)
 def test_generic_global_immutability_is_not_narrowed(self):
  rows=extract('In a.py implement first(x): return x. Do not mutate inputs.')
  self.assertTrue(any(row['text']=='Do not mutate inputs' for row in rows),rows)
 def test_explicit_project_wide_rule_stays_global(self):
  rows=extract('In a.py implement first(x): return x. x must remain unchanged throughout the project.')
  self.assertTrue(any(row['text'].startswith('x must remain unchanged throughout') for row in rows),rows)
