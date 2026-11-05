import json,os,unittest
from unittest.mock import patch
from tech_connector.services.input_contract_composition_service import input_contract_composition_guidance as guidance
from tech_connector.services.concise_owner_prompt_service import concise_contract_stage
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
class InputCompositionTests(unittest.TestCase):
 def test_default_does_not_override_rejection(self):
  text=guidance(['Treat missing entries as zero.','Reject insufficient quantities with ValueError.'])
  self.assertIn('same validation as a present value',text)
  self.assertIn('explicitly exempts',text)
 def test_no_default_or_rejection_means_no_added_rule(self):
  self.assertEqual('',guidance(['Reject invalid values.']))
  self.assertEqual('',guidance(['Return a default color.']))
 def test_owner_prompt_preserves_actual_clauses_and_contains_no_fixture_solution(self):
  clauses=[{'id':'R1','text':'Treat missing entries as zero.'},{'id':'R2','text':'Reject insufficient quantities with ValueError.'}]
  stage=ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='',user_prompt=json.dumps({'owner_clauses':clauses,'required_signature':'def consume(values, key, quantity):'}),metadata={'contract_first_owner':True})
  with patch.dict(os.environ,{'TECH_CONNECTOR_CONCISE_OWNER_PROMPT':'1'}):out=concise_contract_stage(stage)
  self.assertEqual(clauses,json.loads(out.user_prompt)['owner_clauses'])
  self.assertIn('same validation',out.system_prompt)
  self.assertNotIn('values.get(',out.system_prompt)
