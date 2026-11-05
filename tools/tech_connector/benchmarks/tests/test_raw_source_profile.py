import os
import unittest
from unittest.mock import patch
from tech_connector.services.code_source_envelope_service import prepare_code_source_envelope
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.project_edit_workflow_part_08 import _resident_local_context


class RawSourceProfileTests(unittest.TestCase):
    def test_raw_reference_does_not_spend_budget_on_production_docs(self):
        stage=ProjectEditPromptStage(key='independent_executable_reference',label='Reference',system_prompt='Original contract.',user_prompt='Exact immutable clauses.',num_predict=2000)
        with patch.dict(os.environ,{'TECH_CONNECTOR_CODE_SOURCE_ENVELOPE':'1','TECH_CONNECTOR_RAW_OWNER_SOURCE':'1'}):
            result=prepare_code_source_envelope(stage,local=True)
        self.assertIsNone(result.response_format)
        self.assertFalse(result.metadata['final_source_envelope'])
        self.assertTrue(result.metadata['complete_source_budget'])
        self.assertEqual(stage.user_prompt,result.user_prompt)
        self.assertIn('runtime behavior only',result.system_prompt)

    def test_resident_context_is_opt_in_and_preserves_large_capsules(self):
        with patch.dict(os.environ,{'TECH_CONNECTOR_RESIDENT_LOCAL_CONTEXT':'0'}):
            self.assertEqual(4096,_resident_local_context('qwen3:4b-instruct',4096,'short','prompt',180))
        with patch.dict(os.environ,{'TECH_CONNECTOR_RESIDENT_LOCAL_CONTEXT':'1'}):
            self.assertEqual(8192,_resident_local_context('qwen3:4b-instruct',4096,'short','prompt',180))
            self.assertEqual(16384,_resident_local_context('qwen3:4b-instruct',16384,'x'*30000,'prompt',2000))
