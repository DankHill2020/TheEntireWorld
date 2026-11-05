import ast,unittest
from tech_connector.services.verified_delegate_call_service import verified_delegate_call_errors as check
class VerifiedDelegateCallTests(unittest.TestCase):
 def call(self,source,signature='helper(events, fps)',module=''):
  return check(ast.parse(source).body[0],[{'name':'helper','signature':signature}],module_tree=ast.parse(module))
 def test_missing_argument_in_generator_call_is_caller_finding(self):
  result=self.call('def owner(events): return helper((x for x in events))');self.assertEqual(1,len(result));self.assertIn('helper(fps)',result[0])
 def test_positional_and_keyword_binding(self):
  self.assertFalse(self.call('def owner(events): return helper(events, fps=24)'))
 def test_import_alias(self):
  self.assertTrue(self.call('def owner(events): return h(events)',module='from gameplay.helpers import helper as h'))
 def test_defaults_and_required_keyword_only(self):
  self.assertIn('clamp',self.call('def owner(events): return helper(events,24)','helper(events, fps, /, optional=2, *, clamp)')[0]);self.assertFalse(self.call('def owner(events): return helper(events,24,clamp=True)','helper(events, fps, /, optional=2, *, clamp)'))
 def test_dynamic_expansion_or_shadowing_is_not_guessed(self):
  self.assertFalse(self.call('def owner(events): return helper(*events,**{})'));self.assertFalse(self.call('def owner(helper): return helper(1)'));self.assertFalse(self.call('def owner(events): return unrelated.helper(events)'))

class MissingArgumentRepairContextTests(unittest.TestCase):
 def test_compact_binding_repair_preserves_full_task_and_verified_signature(self):
  import json,os
  from unittest.mock import patch
  from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
  from tech_connector.services.concise_owner_prompt_service import concise_contract_stage
  task='Use helper(events, fps) and filter its computed frames inclusively; preserve tuple output.'
  contract={'objective':task,'callable_name':'owner','signature':'def owner(events, fps):','source':'def owner(events, fps): return helper(events)','all_validation_errors':['Verified project helper call omits required arguments: helper(fps).'],'atomic_owner_capsule_payload':{'requirements':[{'id':'R1','text':'Declare owner(events, fps).'}]},'verified_dependency_contracts':[{'name':'helper','signature':'helper(events, fps)'}]}
  stage=ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='policy',user_prompt='VERIFIED FEDERATED SYMBOL EVIDENCE:\nunrelated.history'*1000,metadata={'symbol':'owner','canonical_repair_contract':contract})
  with patch.dict(os.environ,{'TECH_CONNECTOR_CONCISE_OWNER_PROMPT':'1','TECH_CONNECTOR_RUNTIME_OWNER_CONTEXT':'1'}):out=concise_contract_stage(stage)
  payload=json.loads(out.user_prompt);self.assertEqual(task,payload['original_task_constraints']);self.assertEqual(contract['verified_dependency_contracts'],payload['verified_dependency_contracts']);self.assertNotIn('unrelated.history',out.user_prompt);self.assertLess(len(out.user_prompt),2000)

 def test_missing_argument_repair_keeps_every_owner_obligation(self):
  from tech_connector.services.project_edit_workflow_runner_attempt_finalize import _owner_repair_requires_full_contract
  self.assertTrue(_owner_repair_requires_full_contract(['file.py:caller: Verified project helper call omits required arguments: helper(fps).']))
  self.assertFalse(_owner_repair_requires_full_contract(['cosmetic docstring edit']))
