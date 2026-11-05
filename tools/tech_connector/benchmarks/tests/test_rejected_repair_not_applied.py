"""Response validation must reject source at the query boundary, not just log it."""
import importlib,unittest
from unittest.mock import patch
from tech_connector.services import project_edit_workflow_part_08 as workflow
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage

class RejectedRepairTests(unittest.TestCase):
    def test_rejected_source_is_never_returned_to_apply_transaction(self):
        stage=ProjectEditPromptStage(key='routing_probe',label='Probe',system_prompt='Reply.',user_prompt='Check.')
        module=importlib.import_module(workflow._query_stage.__module__)
        with patch.object(module,'generate_llm_response',return_value='def broken(): return missing'), patch('tech_connector.services.repair_prompt_enforcement_service.validate_repair_response',return_value='definite local binding error'):
            response,timing=workflow._query_stage(stage,selected_model='ollama:qwen2.5-coder:7b',settings={},timeout=10)
        self.assertEqual('',response)
        self.assertTrue(timing['response_rejected'])
        self.assertFalse(timing['timed_out'])
        self.assertGreater(timing['rejected_response_chars'],0)
        self.assertIn('binding error',timing['call_error'])

    def test_next_attempt_retains_exact_diagnostic_and_original_source(self):
        from tech_connector.services.repair_rejection_feedback_service import carry_rejection_feedback
        stage=ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='Repair owner.',user_prompt='Original request',metadata={'canonical_repair_contract':{'source':'def probe(): return 1','all_validation_errors':['original finding']}})
        updated=carry_rejection_feedback(stage,'damage read before binding')
        self.assertEqual('def probe(): return 1',updated.metadata['canonical_repair_contract']['source'])
        self.assertEqual(['original finding'],stage.metadata['canonical_repair_contract']['all_validation_errors'])
        self.assertIn('damage read before binding',updated.metadata['canonical_repair_contract']['all_validation_errors'][-1])
        self.assertIn('damage read before binding',updated.user_prompt)

    def test_contract_first_reformatting_does_not_drop_source_rejection(self):
        import json,os
        from tech_connector.services.owner_clause_interpretation_service import contract_first_repair_stage
        diagnostic='Previous proposed source was rejected before application: damage read before binding'
        contract={'source':'SECRET_REJECTED_BODY','callable_name':'probe','signature':'def probe(items):','all_validation_errors':['executable implementation is unchanged from the original despite approved behavior requirements',diagnostic],'atomic_owner_capsule_payload':{'requirements':[{'text':'Process all items.'}]}}
        stage=ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='Repair.',user_prompt='Original request',metadata={'canonical_repair_contract':contract})
        with patch.dict(os.environ,{'TECH_CONNECTOR_CONTRACT_FIRST_CODE':'1'}):updated=contract_first_repair_stage(stage)
        self.assertEqual([diagnostic],json.loads(updated.user_prompt)['rejected_source_findings'])
        self.assertNotIn('SECRET_REJECTED_BODY',updated.user_prompt)

    def test_static_rejection_retry_edits_exact_proposal_without_applying_it(self):
        import os,json
        from tech_connector.services.literal_function_repair_service import prepare_literal_function_repair
        rejected='def probe(values):\n    return all(damage for hit in values)\n'
        contract={'source':'def probe(values): return ()','callable_name':'probe','rejected_source_under_repair':rejected,'all_validation_errors':['Previous proposed source was rejected before application: damage read before binding'],'atomic_owner_capsule_payload':{'requirements':[{'text':'Consume values once.'}]}}
        stage=ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='Repair.',user_prompt='Original request',metadata={'canonical_repair_contract':contract})
        with patch.dict(os.environ,{'TECH_CONNECTOR_LITERAL_FUNCTION_EDITS':'1'}):updated=prepare_literal_function_repair(stage)
        self.assertEqual(rejected,updated.metadata['literal_function_edit']['source'])
        with patch.dict(os.environ,{'TECH_CONNECTOR_LITERAL_FUNCTION_EDITS':'0'}):
            normal=prepare_literal_function_repair(stage)
        self.assertTrue(normal.metadata['complete_validation_repair'])
        self.assertEqual(rejected,json.loads(normal.user_prompt)['source_under_repair'])
        self.assertEqual('probe',updated.metadata['literal_function_edit']['owner'])
        self.assertEqual(rejected,json.loads(updated.user_prompt)['source_under_repair'])
        self.assertEqual(1,len(json.loads(updated.user_prompt)['runtime_failures']))
        self.assertIn('damage read before binding',json.loads(updated.user_prompt)['runtime_failures'][0])
        self.assertEqual('def probe(values): return ()',contract['source'])
        wrong={**contract,'rejected_source_under_repair':'def other(values): return ()'}
        with patch.dict(os.environ,{'TECH_CONNECTOR_LITERAL_FUNCTION_EDITS':'1'}):
            from dataclasses import replace
            other=replace(stage,metadata={'canonical_repair_contract':wrong})
            self.assertIs(other,prepare_literal_function_repair(other))

    def test_candidate_bool_exclusion_is_checked_before_application(self):
        from tech_connector.services.repair_prompt_enforcement_service import validate_repair_response
        stage=ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='Repair.',user_prompt='EXACT REPAIR OWNER\nprobe',metadata={'symbol':'probe','canonical_repair_contract':{'symbol':'probe','callable_name':'probe','atomic_owner_capsule_payload':{'requirements':[{'text':'Input must be a nonnegative integer excluding bool, otherwise raise ValueError.'}]}}})
        bad='def probe(value: int) -> int:\n    if not isinstance(value,int): raise ValueError()\n    return value\n'
        self.assertIn('source contract',validate_repair_response(stage,bad))
        self.assertEqual('',validate_repair_response(stage,bad.replace('isinstance(value,int)','type(value) is int')))

    def test_explicit_input_preservation_rejects_mutation_but_allows_a_copy(self):
        from tech_connector.services.repair_prompt_enforcement_service import validate_repair_response
        contract={'symbol':'probe','callable_name':'probe','atomic_owner_capsule_payload':{'requirements':[{'text':'Do not mutate graph.'}]}}
        stage=ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='Repair.',user_prompt='EXACT REPAIR OWNER\nprobe',metadata={'symbol':'probe','canonical_repair_contract':contract})
        bad='def probe(graph):\n    graph.setdefault("new",())\n    return tuple(graph)\n'
        self.assertIn('directly mutates input',validate_repair_response(stage,bad))
        self.assertEqual('',validate_repair_response(stage,bad.replace('    graph.setdefault','    graph=dict(graph)\n    graph.setdefault')))

    def test_failed_literal_edit_retains_real_source_for_next_attempt(self):
        source='def probe(value): return value'
        stage=ProjectEditPromptStage(key='routing_probe',label='Probe',system_prompt='Repair.',user_prompt='Check.',metadata={'literal_function_edit':{'source':source,'owner':'probe'}})
        module=importlib.import_module(workflow._query_stage.__module__)
        with patch.object(module,'generate_llm_response',return_value='{"edits":[{"old":"not present","new":"replacement"}]}'):
            response,timing=workflow._query_stage(stage,selected_model='ollama:qwen2.5-coder:7b',settings={},timeout=10)
        self.assertEqual('',response)
        self.assertTrue(timing['response_rejected'])
        self.assertEqual(source,timing['rejected_response_source'])
        self.assertIn('Literal source edit failed',timing['call_error'])
        self.assertNotIn('not valid Python',timing['call_error'])


class TransactionRetryContractTests(unittest.TestCase):
    def test_late_binding_error_uses_exact_rejected_owner(self):
        from tech_connector.services.repair_rejection_feedback_service import carry_rejection_feedback
        from tech_connector.services.literal_function_repair_service import prepare_literal_function_repair
        import os
        original='def probe(x): return 0'
        rejected='def probe(x): return math.floor(x)'
        stage=ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='',user_prompt='',metadata={'canonical_repair_contract':{'source':original,'callable_name':'probe','all_validation_errors':['original behavior finding'],'atomic_owner_capsule_payload':{'requirements':[{'text':'Return the floor.'}]}}})
        stage=carry_rejection_feedback(stage,'Repaired owner module introduces undefined names: math.',rejected)
        with patch.dict(os.environ,{'TECH_CONNECTOR_COMPLETE_VALIDATION_REPAIR':'1'}):
            repaired=prepare_literal_function_repair(stage)
        self.assertIn(rejected,repaired.user_prompt)
        self.assertIn('undefined names: math',repaired.user_prompt)
        self.assertEqual(original,repaired.metadata['canonical_repair_contract']['source'])
