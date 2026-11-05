import unittest
from copy import deepcopy
from tech_connector.services.atomic_rejection_requirement_service import expand_atomic_rejections as expand
class AtomicRejectionTests(unittest.TestCase):
 def rows(self,text):return [{'id':'R1','text':text,'source_span':text,'scope':'code','exact_code_spans':[]},{'id':'R2','text':'Preserve the input.','source_span':'Preserve the input.'}]
 def test_independent_rejections_keep_scope_exception_and_original_evidence(self):
  rows=self.rows('In stock.py Reject nonpositive amount or insufficient stock with ValueError');before=deepcopy(rows);result=expand(rows)
  self.assertEqual([r['text'] for r in result[:2]],['In stock.py Reject nonpositive amount with ValueError','In stock.py Reject insufficient stock with ValueError']);self.assertEqual([r['id'] for r in result],['R1','R2','R3']);self.assertEqual(rows,before);self.assertEqual(result[0]['source_span'],before[0]['source_span'])
 def test_unqualified_alternative_is_not_invented(self):
  rows=self.rows('Reject negative x or y with ValueError');self.assertIs(expand(rows),rows)
 def test_conditional_or_nested_rules_remain_unchanged(self):
  for text in ['Reject negative x or invalid y with ValueError unless debug','Reject negative x unless debug or invalid y with ValueError','Reject (negative x or invalid y) with ValueError']:
   rows=self.rows(text);self.assertIs(expand(rows),rows)
 def test_option_selection_is_not_a_rejection_rule(self):
  rows=self.rows('Use Maya or Blender for export');self.assertIs(expand(rows),rows)
 def test_full_comparison_conditions_are_independent(self):
  result=expand(self.rows('Reject value is None or count < 0 with ValueError'));self.assertEqual(len(result),3)

class AtomicExtractionIntegrationTests(unittest.TestCase):
 def test_real_requirement_flow_keeps_both_rejections_in_the_same_file(self):
  import os
  from unittest.mock import patch
  from tech_connector.services.project_edit_agent_part_01 import extract_project_edit_artifact_requirements
  prompt='In stock.py implement consume(stock,item,amount): return a new dict. Reject nonpositive amount or insufficient stock with ValueError. Never mutate stock.'
  with patch.dict(os.environ,{'TECH_CONNECTOR_ATOMIC_REJECTION_REQUIREMENTS':'1'}):rows=extract_project_edit_artifact_requirements(prompt)
  texts=[row['text'] for row in rows];self.assertIn('In stock.py Reject nonpositive amount with ValueError',texts);self.assertIn('In stock.py Reject insufficient stock with ValueError',texts);self.assertEqual(len({row['id'] for row in rows}),len(rows));self.assertTrue(any(' or ' in row['source_span'] for row in rows))
 def test_default_preparation_is_unchanged(self):
  import os
  from unittest.mock import patch
  from tech_connector.services.project_edit_agent_part_01 import extract_project_edit_artifact_requirements
  with patch.dict(os.environ,{'TECH_CONNECTOR_ATOMIC_REJECTION_REQUIREMENTS':'0'}):rows=extract_project_edit_artifact_requirements('Reject nonpositive amount or insufficient stock with ValueError.')
  self.assertTrue(any(' or ' in row['text'] for row in rows))
