import json
import os
import unittest
from unittest.mock import patch
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.code_source_envelope_service import prepare_code_source_envelope, unpack_code_source_envelope


class CodeSourceEnvelopeTests(unittest.TestCase):
    def test_protocol_is_opt_in_and_keeps_exact_contract(self):
        stage = ProjectEditPromptStage(key='function_repair', label='Repair',
                    system_prompt='All original rules.', user_prompt='Exact full payload.', num_predict=2000)
        with patch.dict(os.environ, {'TECH_CONNECTOR_CODE_SOURCE_ENVELOPE': '0'}):
            self.assertIs(stage, prepare_code_source_envelope(stage, local=True))
        with patch.dict(os.environ, {'TECH_CONNECTOR_CODE_SOURCE_ENVELOPE': '1'}):
            result = prepare_code_source_envelope(stage, local=True)
            self.assertIs(stage, prepare_code_source_envelope(stage, local=False))
        self.assertEqual(stage.user_prompt, result.user_prompt)
        self.assertTrue(result.system_prompt.startswith(stage.system_prompt))
        self.assertGreaterEqual(result.num_predict, 4096)
        self.assertIn('final_source_envelope', result.metadata)

    def test_only_exact_source_envelopes_are_extracted(self):
        source = 'def probe(value):\n    return value\n'
        self.assertEqual(source, unpack_code_source_envelope(json.dumps({'source':source})))
        for payload in ({'source':source,'passed':True}, {'source':''}, {'source':False}, []):
            with self.assertRaises(ValueError):
                unpack_code_source_envelope(json.dumps(payload))
