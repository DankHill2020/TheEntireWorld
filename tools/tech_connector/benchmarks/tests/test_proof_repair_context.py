"""Repairs receive model-authored statements, without generated reference code."""
import json
import importlib
import unittest
from unittest.mock import patch
from tech_connector.services.proof_repair_context_service import ProofStageResponse, proof_repair_body
from tech_connector.services import project_edit_workflow_service as workflow
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage


class ProofRepairContextTests(unittest.TestCase):
    def test_keeps_exact_body_and_executable_source_separate(self):
        body='x = [0, False, {}]\nself.assertEqual(target(x), x)'
        source='FRAMEWORK_REFERENCE_SENTINEL\n'+body
        response=ProofStageResponse(source,body)
        self.assertEqual(source,response)
        self.assertEqual(body,proof_repair_body(response))
        self.assertNotIn('FRAMEWORK_REFERENCE_SENTINEL',proof_repair_body(response))
        self.assertEqual(source,json.loads(json.dumps(response)))

    def test_json_body_is_unwrapped_without_dropping_assertions(self):
        body='with self.assertRaises(ValueError):\n    target(None)'
        response=ProofStageResponse('compiled',json.dumps({'body':body}))
        self.assertEqual(body,proof_repair_body(response))
        self.assertEqual('legacy module',proof_repair_body('legacy module'))
        self.assertEqual('{"fixture":0}',proof_repair_body(ProofStageResponse('compiled','{"fixture":0}')))

    def test_query_preserves_provenance_without_adding_it_to_telemetry(self):
        body='result = target(0)\nself.assertEqual(result, 0)'
        stage=ProjectEditPromptStage(key='ephemeral_behavior_harness',label='Proof',
            system_prompt='Return raw statements',user_prompt='Return value',
            metadata={'single_body_proof':{'module':'task','owner':'probe','test_name':'test_probe','raw_body':True}})
        with patch.object(importlib.import_module(workflow._query_stage.__module__),'generate_llm_response',return_value=body):
            response,timing=workflow._query_stage(stage,selected_model='ollama:qwen2.5-coder:7b',
                settings={'model_source_mode':'local_only'},timeout=20)
        self.assertIn('class GeneratedProof',response)
        self.assertEqual(body,proof_repair_body(response))
        self.assertNotIn(body,json.dumps(timing))

    def test_local_reference_artifact_does_not_spend_output_budget_on_thinking(self):
        from tech_connector.services.project_edit_workflow_part_08 import _disable_local_thinking_for_code_repair
        self.assertTrue(_disable_local_thinking_for_code_repair('qwen3.5:4b','independent_executable_reference'))
        self.assertFalse(_disable_local_thinking_for_code_repair('openai:gpt-6.1-sol','independent_executable_reference'))
        self.assertFalse(_disable_local_thinking_for_code_repair('qwen3.5:4b','explicit_rejection_preparation'))
