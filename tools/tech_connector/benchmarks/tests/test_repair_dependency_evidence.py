import json,os,unittest
from unittest.mock import patch
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.literal_function_repair_service import prepare_literal_function_repair
class RepairEvidenceTests(unittest.TestCase):
 def stage(self, errors, rejected=''):
  source='def caller(value):\n    return helper(value)\n'
  contract={'source':source,'callable_name':'caller','all_validation_errors':errors,'rejected_source_under_repair':rejected,'generated_interfaces':['other.py: helper(value)'],'module_symbols':['existing'],'callsite_excerpts':['caller(value=2)'],'atomic_owner_capsule_payload':{'requirements':[{'text':'Use helper.'}]}}
  return ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='',user_prompt='',metadata={'canonical_repair_contract':contract})
 def test_targeted_runtime_edit_retains_all_dependency_evidence(self):
  stage=self.stage(['Disposable generated-patch validation failed: Required collaborator pkg.helper was not called'])
  with patch.dict(os.environ,{'TECH_CONNECTOR_LITERAL_FUNCTION_EDITS':'0','TECH_CONNECTOR_TARGETED_DELEGATION_EDITS':'1'}):out=prepare_literal_function_repair(stage)
  self.assertIn('literal_function_edit',out.metadata)
  payload=json.loads(out.user_prompt)
  self.assertEqual(['other.py: helper(value)'],payload['verified_project_interfaces'])
  self.assertEqual(['existing'],payload['available_module_symbols'])
  self.assertEqual(['caller(value=2)'],payload['relevant_callers'])
 def test_unrelated_runtime_failure_keeps_existing_protocol(self):
  stage=self.stage(['Disposable generated-patch validation failed: wrong result'])
  with patch.dict(os.environ,{'TECH_CONNECTOR_LITERAL_FUNCTION_EDITS':'0','TECH_CONNECTOR_TARGETED_DELEGATION_EDITS':'1'}):self.assertIs(stage,prepare_literal_function_repair(stage))
 def test_complete_static_repair_keeps_evidence(self):
  source='def caller(value):\n    return helper(value)\n'
  stage=self.stage(['Previous proposed source was rejected before application: binding error'],source)
  with patch.dict(os.environ,{'TECH_CONNECTOR_COMPLETE_VALIDATION_REPAIR':'1'}):out=prepare_literal_function_repair(stage)
  self.assertTrue(out.metadata['complete_validation_repair'])
  self.assertEqual(['other.py: helper(value)'],json.loads(out.user_prompt)['verified_project_interfaces'])
