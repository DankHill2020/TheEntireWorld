import json
import os
import unittest
from unittest.mock import patch

from tech_connector.services.owner_checklist_service import prepare_owner_checklist, unpack_owner_checklist
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage


class OwnerChecklistTests(unittest.TestCase):
    def test_large_atomic_owner_automatically_requires_clause_accounting(self):
        clauses = [
            {"id": f"R{index}", "text": f"Invariant {index}"}
            for index in range(1, 8)
        ]
        stage = ProjectEditPromptStage(
            key="function_repair",
            label="Repair",
            system_prompt="Return one function.",
            user_prompt="Complete repair prompt.",
            metadata={
                "canonical_repair_contract": {
                    "atomic_owner_capsule_payload": {"requirements": clauses}
                }
            },
        )

        with patch.dict(os.environ, {}, clear=True):
            result = prepare_owner_checklist(stage, local=True)

        self.assertEqual(
            [row["id"] for row in clauses], result.metadata["owner_checklist_ids"]
        )
        self.assertEqual(180, result.timeout)
        self.assertEqual(45, result.no_progress_seconds)
        self.assertEqual(180, result.timeout)
        self.assertEqual(45, result.no_progress_seconds)

    def test_complex_local_route_automatically_requires_clause_accounting(self):
        clauses = [
            {'id': f'R{index}', 'text': f'Invariant {index}'}
            for index in range(1, 9)
        ]
        stage = ProjectEditPromptStage(
            key='function_repair', label='Repair',
            system_prompt='Return one function.',
            user_prompt='Non-JSON complete repair prompt.',
            metadata={
                'deep_local_route': 'owner_requirements=8>=threshold=7',
                'canonical_repair_contract': {
                    'atomic_owner_capsule_payload': {'requirements': clauses},
                },
            },
        )

        with patch.dict(os.environ, {}, clear=True):
            result = prepare_owner_checklist(stage, local=True)

        payload = json.loads(result.user_prompt)
        self.assertEqual('Non-JSON complete repair prompt.', payload['task'])
        self.assertEqual(clauses, payload['clause_checklist'])
        self.assertEqual([row['id'] for row in clauses], result.metadata['owner_checklist_ids'])
        self.assertEqual('object', result.response_format['type'])
        self.assertGreaterEqual(result.num_predict, 1680)

    def test_automatic_checklist_can_be_explicitly_disabled(self):
        stage = ProjectEditPromptStage(
            key='function_repair', label='Repair', system_prompt='', user_prompt='task',
            metadata={'deep_local_route': 'complex'},
        )
        with patch.dict(os.environ, {'TECH_CONNECTOR_OWNER_CHECKLIST': '0'}):
            self.assertIs(stage, prepare_owner_checklist(stage, local=True))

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
        response = json.dumps({'clause_plan': ['R3'],
                               'source':'def run(value):\n    return value\n'})
        source, plan = unpack_owner_checklist(response, ['R3'])
        self.assertEqual('def run(value):\n    return value\n', source)
        foreign_source, foreign_plan = unpack_owner_checklist(response, ['R1'])
        self.assertEqual('def run(value):\n    return value\n', foreign_source)
        self.assertEqual([], foreign_plan)
        partial_source, partial_plan = unpack_owner_checklist(response, ['R3', 'R4'])
        self.assertEqual('def run(value):\n    return value\n', partial_source)
        self.assertEqual(['R3'], partial_plan)
        with self.assertRaises(ValueError):
            unpack_owner_checklist(response.replace('"source"', '"passed"'), ['R3'])
        reordered_source, normalized_ids = unpack_owner_checklist(
            json.dumps({'clause_plan':['R4','R3'],
                'source':'def run(value):\n    return value\n'}), ['R3','R4'])
        self.assertEqual('def run(value):\n    return value\n', reordered_source)
        self.assertEqual(['R4','R3'], normalized_ids)
        _, duplicate_plan = unpack_owner_checklist(
            json.dumps({'clause_plan':['R3','R3'],
                'source':'def run(value):\n    return value\n'}), ['R3','R4'])
        self.assertEqual(['R3'], duplicate_plan)
        _, narrated_plan = unpack_owner_checklist(
            json.dumps({'clause_plan':['R4: preserve ordering'],
                'source':'def run(value):\n    return value\n'}), ['R3','R4'])
        self.assertEqual(['R4'], narrated_plan)

    def test_structured_mechanisms_account_for_every_clause(self):
        response = json.dumps(
            {
                "clause_plan": [
                    {"id": "R1", "implementation": "Read remaining dependencies."},
                    {"id": "R2", "implementation": "Remove one ready layer."},
                ],
                "source": "def run(graph):\n    return ()\n",
            }
        )

        _source, rows = unpack_owner_checklist(response, ["R1", "R2"])

        self.assertEqual(["R1", "R2"], [row["id"] for row in rows])
