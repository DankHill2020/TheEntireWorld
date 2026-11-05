import unittest
from tech_connector.services.project_edit_agent_part_01 import extract_project_edit_artifact_requirements as extract
from tech_connector.services.plan_requirement_role_normalization_service import normalize_plan_requirement_roles as normalize
from tech_connector.services.fixture_condition_guidance_service import rejection_fixture_conditions as conditions
class ExpandedPreparationTests(unittest.TestCase):
 def test_helper_usage_keeps_current_file_context(self):
  rows=extract('In caller.py implement caller(rows): return a tuple. Use cell_index for each row. Consume generator rows once.')
  self.assertTrue(any(row['text'].startswith('In caller.py Use cell_index') for row in rows),rows)
  self.assertTrue(any(row['text'].startswith('In caller.py Consume generator') for row in rows),rows)
 def test_project_wide_helper_directive_does_not_inherit_one_file(self):
  rows=extract('In caller.py implement caller(rows): return a tuple. Use existing helpers throughout the project.')
  self.assertTrue(any(row['text'].startswith('Use existing helpers throughout') for row in rows),rows)
 def test_concrete_mutation_requirement_is_retained(self):
  rows=extract('In caller.py implement caller(rows): return a tuple. Do not mutate inputs.')
  self.assertTrue(any(row['text']=='Do not mutate inputs' for row in rows))
 def test_scope_role_survives_enrichment_without_mutating_input(self):
  plan={'chunks':[{'requirements':[{'text':'hey can you fix this game pipeline thing?','semantic_role':'behavior'},{'text':'Consume generator rows once','semantic_role':'behavior'}]}]}
  result=normalize(plan)
  self.assertEqual(result['chunks'][0]['requirements'][0]['semantic_role'],'structure')
  self.assertEqual(result['chunks'][0]['requirements'][1]['semantic_role'],'behavior')
  self.assertEqual(plan['chunks'][0]['requirements'][0]['semantic_role'],'behavior')
 def test_preservation_role_is_quality_not_missing_runtime_work(self):
  result=normalize({'chunks':[{'requirements':[{'text':'please keep the other stuff working','semantic_role':'behavior'}]}]})
  self.assertEqual(result['chunks'][0]['requirements'][0]['semantic_role'],'quality')
 def test_concrete_rejection_is_not_downgraded(self):
  result=normalize({'chunks':[{'requirements':[{'text':'Reject zero amounts with ValueError','semantic_role':'behavior'}]}]})
  self.assertEqual(result['chunks'][0]['requirements'][0]['semantic_role'],'behavior')
 def test_disjunction_and_nonpositive_boundary_get_separate_fixtures(self):
  hints,minimum=conditions('Reject reversed ranges or nonpositive step with ValueError.',['start','end','step'])
  self.assertEqual(minimum,3);self.assertIn('reversed ranges',' '.join(hints));self.assertIn('zero-boundary',' '.join(hints))
 def test_single_nonpositive_condition_includes_zero_and_negative(self):
  self.assertEqual(conditions('Reject nonpositive amount with ValueError.',['amount'])[1],2)
 def test_existing_blank_parameter_guidance_is_preserved(self):
  hints,minimum=conditions('Reject a blank output_dir or preset with ValueError.',['output_dir','preset'])
  self.assertEqual(minimum,2);self.assertIn('raw empty',' '.join(hints))
