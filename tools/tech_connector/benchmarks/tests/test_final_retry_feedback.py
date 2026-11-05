import importlib,json,os,unittest
from unittest.mock import patch
from tech_connector.services.project_edit_workflow_part_08 import _query_stage
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
class FinalRetryFeedbackTests(unittest.TestCase):
 def test_feedback_survives_contract_first_rebuild(self):
  contract={'callable_name':'probe','symbol':'probe','signature':'def probe(value):','source':'def probe(value): return 0','all_validation_errors':['executable implementation is unchanged from the original despite approved behavior requirements'],'atomic_owner_capsule_payload':{'requirements':[{'id':'R1','text':'Return the given value.'}]}}
  stage=ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='Repair.',user_prompt='request',metadata={'canonical_repair_contract':contract})
  module=importlib.import_module(_query_stage.__module__)
  feedback='Repaired owner module introduces undefined names: engine_clock. Import the verified helper inside the function.'
  with patch.dict(os.environ,{'TECH_CONNECTOR_CONTRACT_FIRST_CODE':'1'}),patch.object(module,'generate_llm_response',return_value='def probe(value): return value') as generate:
   _query_stage(stage,selected_model='ollama:qwen2.5-coder:7b',settings={},timeout=10,suffix=feedback)
  self.assertIn(feedback,str(generate.call_args))
  self.assertNotIn('latest_attempt_feedback',contract)
