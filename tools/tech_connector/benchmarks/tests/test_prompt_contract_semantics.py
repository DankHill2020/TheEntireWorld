"""Prompt guidance must preserve explicit rejection semantics and stage protocols."""
import tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from tech_connector.services.repair_prompt_enforcement_service import _algorithmic_repair_guidance
from tech_connector.services.project_edit_workflow_part_06 import _is_nonbehavioral_scope_clause,_build_ephemeral_behavior_harness_stage
from tech_connector.services.project_edit_workflow_runner_attempt_prepare import _single_behavior_repair_system_prompt
from tech_connector.services.owner_proof_suite_service import owner_proof_suites

class PromptContractSemanticsTests(unittest.TestCase):
    def test_falsey_allowance_does_not_cancel_none_rejection(self):
        for clause in ('Allow falsey values, but only None is missing and raises ValueError.',
                       'false / 0 / empty text values are legit, only None is missing (ValueError).'):
            result=_algorithmic_repair_guidance([clause])
            self.assertIn('Retain every explicit None rejection',result)
            self.assertNotIn('Never reject a present value merely because it is None',result)
            self.assertNotIn('Replace any `if not value` or `if value is None`',result)

    def test_nullable_payload_is_not_assigned_a_new_rejection(self):
        result=_algorithmic_repair_guidance(['A present payload may be None or any other falsey value. Only absent keys are missing.'])
        self.assertIn('Do not invent a rejection of None',result)
        self.assertIn('only when the request distinguishes an absent mapping key',result)

    def test_scope_is_static_but_mixed_behavior_remains_runtime(self):
        for text in ('hey fix tools/import_scene.py only pls','Debug pipeline/execute.py.','Please edit `tools/my file.py` only.'):
            self.assertTrue(_is_nonbehavioral_scope_clause(text),text)
        for text in ('Fix task.py and reject missing IDs.','Debug task.py; return a fresh mapping.','Keep value unchanged.'):
            self.assertFalse(_is_nonbehavioral_scope_clause(text),text)

    def test_grouped_proof_protocol_survives_every_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            path=str(Path(temp)/'task.py');source='def publish(value):\n    return value\n'
            rows=owner_proof_suites([{'behavior_id':key,'requirement_id':key,'requirement_text':text,
                'production_owners':[{'path':path,'callable_name':'publish','symbol':'publish'}],
                'owner_execution':{'callable_name':'publish'}} for key,text in [('A','Return value'),('B','Preserve the input')]])
            with patch.dict('os.environ',{'TECH_CONNECTOR_SINGLE_BODY_PROOFS':'1','TECH_CONNECTOR_OWNER_PROOF_SUITES':'1'}):
                stage,ids=_build_ephemeral_behavior_harness_stage(prompt='Return value and preserve input.',implementation_plan={},generated_files=[(path,source,source)],project_root=temp,behavior_rows_override=rows)
            self.assertEqual(['A','B'],ids)
            for attempt in range(1,5):
                self.assertEqual(stage.system_prompt,_single_behavior_repair_system_prompt(stage.system_prompt,attempt))

    def test_positive_collision_feedback_does_not_invent_an_expected_error(self):
        from tech_connector.services.project_edit_workflow_runner_attempt_prepare import _single_behavior_fixture_guidance
        message=_single_behavior_fixture_guidance(['Independent reference fixture: KeyError: identifier already exists'])
        self.assertIn('normalized form is absent',message)
        self.assertIn('Do not convert this setup collision',message)
        self.assertNotIn('normalized form is absent',_single_behavior_fixture_guidance(['KeyError: missing entry']))

    def test_wrong_parameter_type_feedback_keeps_varied_value_intact(self):
        from tech_connector.services.project_edit_workflow_runner_attempt_prepare import _single_behavior_fixture_guidance
        message=_single_behavior_fixture_guidance(["Independent reference fixture: AttributeError: bool has no attribute 'strip'"])
        self.assertIn('explicit rejection-parameter bindings',message)
        self.assertIn('Do not stringify the varied value',message)
