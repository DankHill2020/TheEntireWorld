import json,os,unittest
from unittest.mock import patch
from tech_connector.services.project_edit_agent_part_02 import build_project_edit_function_repair_stage
from tech_connector.services.runtime_owner_context_service import prepare_runtime_owner_context
from tech_connector.services.literal_function_repair_service import prepare_literal_function_repair
from tech_connector.services.project_edit_workflow_runner_attempt_finalize import _owner_repair_requires_full_contract
class RepairContinuityTests(unittest.TestCase):
 def contract(self):
  return {'path':'task.py','symbol':'caller','callable_name':'caller','signature':'def caller(value):','source':'def caller(value):\n return helper(value)','objective':'Use helper and preserve signed inputs.','atomic_owner_capsule_payload':{'requirements':[{'id':'R1','text':'Use helper.'},{'id':'R2','text':'Preserve signed values.'}]},'all_validation_errors':['Disposable generated-patch validation failed: ValueError: signed inputs rejected']}
 def test_runtime_and_binding_errors_require_complete_contract(self):
  for error in ('Disposable generated-patch validation failed: wrong result','APPROVED BEHAVIOR CONTRACT FAILURE: R2','generated callable has a definite local binding error: helper'):
   self.assertTrue(_owner_repair_requires_full_contract([error]))
  self.assertFalse(_owner_repair_requires_full_contract(['docstring spelling']))
 def test_accepted_diagnosis_survives_builder_and_runtime_context_without_mutating_input(self):
  contract=self.contract();before=json.dumps(contract,sort_keys=True)
  plan={'root_cause':'The signed-value rejection is unauthorized.','algorithm_steps':['Remove that rejection while retaining helper delegation.']}
  stage=build_project_edit_function_repair_stage(contract,repair_plan=plan)
  out=prepare_runtime_owner_context(stage);payload=json.loads(out.user_prompt)
  self.assertEqual(plan,payload['advisory_repair_plan'])
  self.assertEqual(contract['atomic_owner_capsule_payload']['requirements'],payload['owner_clauses'])
  self.assertEqual(before,json.dumps(contract,sort_keys=True))
 def test_literal_adapter_retains_same_diagnosis(self):
  contract=self.contract();plan={'root_cause':'Signed values were rejected.'}
  stage=build_project_edit_function_repair_stage(contract,repair_plan=plan)
  with patch.dict(os.environ,{'TECH_CONNECTOR_LITERAL_FUNCTION_EDITS':'1'}):out=prepare_literal_function_repair(stage)
  self.assertEqual(plan,json.loads(out.user_prompt)['advisory_repair_plan'])
