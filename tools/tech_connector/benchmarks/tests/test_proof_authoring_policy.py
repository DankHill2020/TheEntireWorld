import unittest
from tech_connector.services.project_edit_prompt_policy_service import (
    compact_project_edit_system_prompt,build_project_edit_task_envelope)


class ProofAuthoringPolicyTests(unittest.TestCase):
    def test_fixture_authoring_is_authorized_without_inventing_apis(self):
        text,_=compact_project_edit_system_prompt('Write a test.',stage_key='ephemeral_behavior_harness')
        self.assertIn('fixture values and test assertions is authorized',text)
        self.assertIn('never invent project or host APIs',text)
        self.assertNotIn('Return an explicit blocker',text)

    def test_project_edits_keep_evidence_policy(self):
        text,_=compact_project_edit_system_prompt('Repair source.',stage_key='function_repair')
        self.assertIn('Return an explicit blocker',text)
        self.assertIn('exact owner, member, kind, and signature',text)

    def test_fixture_envelope_has_the_exact_owner(self):
        text,_=build_project_edit_task_envelope(stage_key='ephemeral_behavior_harness',stage_label='Test',
            user_prompt='Missing entries are valid leaves',metadata={'single_body_proof':{'owner':'walk'}})
        self.assertIn('Owner: walk',text)
        self.assertNotIn('return the named blocker',text)
