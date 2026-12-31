"""Single-body proof generation must retain global input rules and static coverage."""
import tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.project_edit.proof import authoring as proofs
from tech_connector.services.project_edit.proof.requirements import _is_pure_harness_quality_clause
from tech_connector.services.executable_reference_service import build_reference_stage

class ProofContextRetentionTests(unittest.TestCase):
    def test_single_file_proof_retains_whole_request_and_exact_binding(self):
        with tempfile.TemporaryDirectory() as temp:
            path=str(Path(temp)/'task.py')
            source='def probe(value):\n    return value\n'
            row={'behavior_id':'R1','requirement_id':'R1','test_name':'test_exact',
                 'requirement_text':'Reject negative values with ValueError',
                 'production_owners':[{'path':path,'symbol':'probe','callable_name':'probe'}],
                 'owner_execution':{'callable_name':'probe','class_name':''}}
            base=ProjectEditPromptStage(key='ephemeral_behavior_harness',label='Proof',system_prompt='Write tests',user_prompt='Return a unittest module.',metadata={'behavior_rows':[row]})
            request='GLOBAL_DOMAIN_SENTINEL: values are nonnegative integers excluding bool. Reject negatives with ValueError.'
            with patch.dict('os.environ',{'TECH_CONNECTOR_SINGLE_BODY_PROOFS':'1'}),patch.object(proofs,'_build_ephemeral_behavior_harness_stage_legacy',return_value=(base,['R1'])):
                stage,_=proofs._build_ephemeral_behavior_harness_stage(prompt=request,implementation_plan={},generated_files=[(path,source,source)],project_root=temp,independent_reference_source='def probe(value): return value')
            self.assertIn('GLOBAL_DOMAIN_SENTINEL',stage.user_prompt)
            self.assertIn('nonnegative integers excluding bool',stage.user_prompt)
            self.assertEqual('test_exact',stage.metadata['single_body_proof']['test_name'])
            self.assertIn('assertRaises',stage.metadata['proof_authoring_focus'])
    def test_reference_receives_original_request_without_candidate_body(self):
        source='def probe(value):\n    secret_candidate_body=999991\n    return value\n'
        stage=build_reference_stage('GLOBAL_DOMAIN_SENTINEL', [('task.py','def probe(value): return value\n',source)], 'probe',['Return value'])
        self.assertIn('GLOBAL_DOMAIN_SENTINEL',stage.user_prompt)
        self.assertNotIn('999991',stage.user_prompt)
    def test_only_pure_documentation_clauses_skip_runtime_generation(self):
        for text in ('Add useful type hints and a project-style docstring with :param results:', ':param node_name:', 'and :return:', 'also proper type hints and helpful docstring with :param x:, :return:'):
            self.assertTrue(_is_pure_harness_quality_clause(text),text)
        for text in ('Add docstrings and reject invalid input with ValueError.', 'Add annotations and return a fresh copy.', ':param x: then delete the input', 'Return a new dictionary.'):
            self.assertFalse(_is_pure_harness_quality_clause(text),text)

    def test_prepared_parameter_binding_reaches_compact_reference_body_prompt(self):
        import json
        with tempfile.TemporaryDirectory() as temp:
            path=str(Path(temp)/'task.py');source='def publish(name, payload):\n    return payload\n'
            rules=[{'clause_id':'R1','parameter':'payload','exception':'ValueError','rejected_sentinel':'None'}]
            row={'behavior_id':'R1','requirement_id':'R1','test_name':'test_payload',
                'requirement_text':'Only None is missing (ValueError).',
                'production_owners':[{'path':path,'symbol':'publish','callable_name':'publish'}],
                'owner_execution':{'callable_name':'publish','explicit_rejection_parameters':rules}}
            with patch.dict('os.environ',{'TECH_CONNECTOR_SINGLE_BODY_PROOFS':'1','TECH_CONNECTOR_OWNER_PROOF_SUITES':'0'}):
                stage,_=proofs._build_ephemeral_behavior_harness_stage(prompt='Original approved request.',
                    implementation_plan={},generated_files=[(path,source,source)],project_root=temp,
                    behavior_rows_override=[row],independent_reference_source=source)
            payload=json.loads(stage.user_prompt)
            self.assertEqual(rules,payload['explicit_rejection_parameters'])
            self.assertEqual('Original approved request.',payload['original_request'])

    def test_suite_preserves_all_clauses_in_natural_order_and_exposes_bindings(self):
        import json
        with tempfile.TemporaryDirectory() as temp:
            path=str(Path(temp)/'task.py');source='def publish(name, payload):\n    return payload\n'
            rules=[{'clause_id':'R7','parameter':'payload','exception':'ValueError','rejected_sentinel':'None'}]
            rows=[{'behavior_id':key+'_B01','requirement_id':key,'test_name':'test_suite',
                'requirement_text':text,'production_owners':[{'path':path,'symbol':'publish','callable_name':'publish'}],
                'owner_execution':{'callable_name':'publish','explicit_rejection_parameters':rules}}
                for key,text in [('R10','Reject existing names with KeyError'),('R3','Return a fresh mapping'),('R7','Reject None with ValueError')]]
            with patch.dict('os.environ',{'TECH_CONNECTOR_SINGLE_BODY_PROOFS':'1','TECH_CONNECTOR_OWNER_PROOF_SUITES':'1'}):
                stage,_=proofs._build_ephemeral_behavior_harness_stage(prompt='All original requirements.',implementation_plan={},
                    generated_files=[(path,source,source)],project_root=temp,behavior_rows_override=rows,independent_reference_source=source)
            payload=json.loads(stage.user_prompt)
            self.assertEqual(['R3_B01','R7_B01','R10_B01'],[r['id'] for r in payload['bound_requirements']])
            self.assertEqual(rules,payload['explicit_rejection_parameters'])
            self.assertEqual({'R10_B01','R3_B01','R7_B01'},{r['behavior_id'] for r in stage.metadata['behavior_rows']})
