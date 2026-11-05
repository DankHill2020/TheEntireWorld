import json
import os
import unittest
from unittest.mock import patch

from tech_connector.services.owner_checklist_service import prepare_owner_checklist, unpack_owner_checklist
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage


class OwnerChecklistTests(unittest.TestCase):
    def test_all_clauses_and_evidence_survive_and_cloud_is_unchanged(self):
        payload = {'owner_clauses': [{'id': 'R3', 'text': 'Value may be negative.'}],
                   'verified_interfaces': ['helper(value)'], 'required_signature': 'def run(value):'}
        stage = ProjectEditPromptStage(key='function_repair', label='Repair',
                    system_prompt='Original requirements.', user_prompt=json.dumps(payload),
                    metadata={'contract_first_owner': True})
        with patch.dict(os.environ, {'TECH_CONNECTOR_OWNER_CHECKLIST': '1'}):
            result = prepare_owner_checklist(stage, local=True)
            self.assertIs(stage, prepare_owner_checklist(stage, local=False))
        self.assertEqual(payload, {k:v for k,v in json.loads(result.user_prompt).items() if k!='clause_checklist'})
        self.assertEqual(['R3'], result.metadata['owner_checklist_ids'])
        self.assertIn('may/can/allowed never means reject', result.system_prompt)

    def test_accounting_is_not_a_substitute_for_returned_code(self):
        response = json.dumps({'clause_plan': [{'id':'R3','implementation':'Allow signed values.'}],
                               'source':'def run(value):\n    return value\n'})
        source, plan = unpack_owner_checklist(response, ['R3'])
        self.assertEqual('def run(value):\n    return value\n', source)
        for ids in (['R1'], ['R3', 'R4']):
            with self.assertRaises(ValueError):
                unpack_owner_checklist(response, ids)
        with self.assertRaises(ValueError):
            unpack_owner_checklist(response.replace('"source"', '"passed"'), ['R3'])
