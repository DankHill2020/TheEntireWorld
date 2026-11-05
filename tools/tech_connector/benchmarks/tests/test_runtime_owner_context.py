import json,os,unittest
from unittest.mock import patch
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.runtime_owner_context_service import prepare_runtime_owner_context
from tech_connector.services.concise_owner_prompt_service import concise_contract_stage
class RuntimeContextTests(unittest.TestCase):
 def stage(self,errors=None,source='def caller(value):\n return list(helper(value))'):
  contract={'callable_name':'caller','signature':'def caller(value):','source':source,'atomic_owner_capsule_payload':{'requirements':[{'id':'R1','text':'Use helper for the returned field.'}]},'all_validation_errors':errors if errors is not None else ['AssertionError: list differs from tuple'],'verified_dependency_contracts':[{'name':'helper','signature':'helper(value)','requirements':['Return a tuple.']}],'module_imports':['from pkg import helper']}
  return ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='Original system',user_prompt='Original oversized repair context',metadata={'symbol':'caller','canonical_repair_contract':contract})
 def test_current_source_failure_and_every_clause_survive(self):
  stage=self.stage();before=json.dumps(stage.metadata,sort_keys=True)
  with patch.dict(os.environ,{'TECH_CONNECTOR_CONCISE_OWNER_PROMPT':'1','TECH_CONNECTOR_RUNTIME_OWNER_CONTEXT':'1'}):result=concise_contract_stage(stage)
  payload=json.loads(result.user_prompt);contract=stage.metadata['canonical_repair_contract']
  self.assertEqual(payload['current_owner_source'],contract['source']);self.assertEqual(payload['runtime_validation_errors'],contract['all_validation_errors']);self.assertEqual(payload['owner_clauses'],contract['atomic_owner_capsule_payload']['requirements']);self.assertEqual(payload['verified_dependency_contracts'],contract['verified_dependency_contracts']);self.assertEqual(payload['verified_module_imports'],contract['module_imports']);self.assertEqual(json.dumps(stage.metadata,sort_keys=True),before)
 def test_nonruntime_generation_is_unchanged(self):
  stage=self.stage(errors=['Original function is unchanged']);self.assertIs(prepare_runtime_owner_context(stage),stage)
 def test_missing_or_wrong_owner_source_is_unchanged(self):
  stage=self.stage(source='def other(value): return value');self.assertIs(prepare_runtime_owner_context(stage),stage)
 def test_class_state_is_not_discarded(self):
  stage=self.stage();stage.metadata['canonical_repair_contract']['owner_class']='Actor';self.assertIs(prepare_runtime_owner_context(stage),stage)
