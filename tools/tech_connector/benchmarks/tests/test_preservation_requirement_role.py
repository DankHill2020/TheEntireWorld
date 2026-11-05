import unittest
from tech_connector.services.file_scope_requirement_service import canonical_requirement_role as role
class PreservationRoleTests(unittest.TestCase):
 def test_general_preservation_is_quality_not_invented_operation(self):
  self.assertEqual(role({'text':'please keep the other stuff working','semantic_role':'behavior'}),'quality')
 def test_concrete_behavior_is_retained(self):
  self.assertEqual(role({'text':'Keep existing values unchanged when adding a tag','semantic_role':'behavior'}),'behavior')
 def test_combined_rejection_clause_is_not_erased(self):
  self.assertEqual(role({'text':'Keep other stuff working and reject blank names','semantic_role':'behavior'}),'behavior')

class PreservationLedgerTests(unittest.TestCase):
 def test_informal_context_retained_without_fake_runtime_operations(self):
  from tech_connector.services.project_edit_agent_part_01 import extract_project_edit_artifact_requirements
  rows=extract_project_edit_artifact_requirements('hey can you fix this game pipeline thing? Return a tuple. please keep the other stuff working')
  context=next(row for row in rows if row['text'].startswith('hey'))
  preservation=next(row for row in rows if row['text'].startswith('please'))
  self.assertEqual(context['semantic_role'],'structure');self.assertEqual(preservation['semantic_role'],'quality')
  self.assertTrue(any(row['text']=='Return a tuple' for row in rows))
