import json,os,unittest
from unittest.mock import patch
from tech_connector.services.project_edit_workflow_part_06 import _is_simple_module_function_proof
from tech_connector.services.literal_function_repair_service import prepare_literal_function_repair
from tech_connector.services.line_owner_edit_service import prepare_line_owner_edit,apply_line_owner_edit
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
class LargerProofLayoutTests(unittest.TestCase):
 def files(self,n):return [(str(i)+'.py','','def owner_'+str(i)+'(value): return value') for i in range(n)]
 def test_four_functions_may_be_spread_over_four_files(self):self.assertTrue(_is_simple_module_function_proof(self.files(4)))
 def test_function_complexity_cap_is_not_increased(self):self.assertFalse(_is_simple_module_function_proof(self.files(5)))
 def test_host_sdk_and_classes_still_use_existing_routes(self):
  self.assertFalse(_is_simple_module_function_proof([('one.py','','import maya.cmds\ndef f():pass')]))
  self.assertFalse(_is_simple_module_function_proof([('one.py','','class Rig:pass')]))
 def test_binding_rejection_uses_existing_numbered_edit_protocol(self):
  source='def collect(rows):\n result=[]\n for row in rows:\n  helper=helper(row)\n  result.append(helper)\n return result\n'
  contract={'source':source,'rejected_source_under_repair':source,'callable_name':'collect','all_validation_errors':['Previous proposed source was rejected before application: Callable local binding conflict: helper'],'atomic_owner_capsule_payload':{'requirements':[{'text':'Use helper for each row.'}]}}
  stage=ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='',user_prompt='',metadata={'canonical_repair_contract':contract})
  with patch.dict(os.environ,{'TECH_CONNECTOR_COMPLETE_VALIDATION_REPAIR':'1','TECH_CONNECTOR_LINE_OWNER_EDITS':'1'}):
   literal=prepare_literal_function_repair(stage);numbered=prepare_line_owner_edit(literal)
  self.assertTrue(literal.metadata['complete_validation_repair'])
  self.assertIn('update ALL uses', literal.system_prompt)
  self.assertIn('Callable local binding conflict',literal.user_prompt)
