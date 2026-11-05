"""Owner suites retain obligations and isolate incompatible proof kinds."""
import copy
import unittest
from tech_connector.services.owner_proof_suite_service import owner_proof_suites

class OwnerProofSuiteTests(unittest.TestCase):
    def row(self, identity, text, path='task.py', name='apply'):
        return {'behavior_id':identity,'requirement_id':identity,'requirement_text':text,
                'test_name':'test_'+identity,
                'production_owners':[{'path':path,'callable_name':name}],
                'owner_execution':{'callable_name':name,'collaborator_bindings':[{'binding':'task.helper'}]}}

    def test_all_ids_and_originals_preserved(self):
        rows=[self.row('a','Reject malformed input'),self.row('b','Return fresh data')]
        original=copy.deepcopy(rows)
        result=owner_proof_suites(rows)
        self.assertEqual(rows,original)
        self.assertEqual(['a','b'],[r['behavior_id'] for r in result])
        self.assertEqual(result[0]['test_name'],result[1]['test_name'])

    def test_iterator_delegation_and_other_modules_separate(self):
        rows=[self.row('a','Return fresh data'),self.row('b','Consume generators once'),
              self.row('c','Call imported helper'),self.row('d','Return fresh data','other.py')]
        self.assertEqual(4,len({r['test_name'] for r in owner_proof_suites(rows)}))

    def test_class_proofs_keep_original_binding(self):
        row=self.row('a','Return fresh data')
        row['owner_execution']['class_name']='Owner'
        self.assertEqual([row],owner_proof_suites([row]))

    def test_grouped_stage_keeps_reference_and_all_binding_ids(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
        from tech_connector.services import project_edit_workflow_part_06 as proofs
        with tempfile.TemporaryDirectory() as temp:
            path=str(Path(temp)/'task.py')
            source='def apply(value):\n    return value\n'
            rows=owner_proof_suites([self.row('a','Return value',path),self.row('b','Preserve input',path)])
            base=ProjectEditPromptStage(key='ephemeral_behavior_harness',label='Proof',
                system_prompt='Write tests',user_prompt='Return a unittest module.',metadata={'behavior_rows':rows})
            with patch.dict('os.environ',{'TECH_CONNECTOR_SINGLE_BODY_PROOFS':'1','TECH_CONNECTOR_OWNER_PROOF_SUITES':'1'}),patch.object(proofs,'_build_ephemeral_behavior_harness_stage_legacy',return_value=(base,['a','b'])):
                stage,ids=proofs._build_ephemeral_behavior_harness_stage(prompt='Return value and preserve input.',
                    implementation_plan={},generated_files=[(path,source,source)],project_root=temp,
                    independent_reference_source=source)
            self.assertEqual(['a','b'],ids)
            self.assertEqual(source,stage.metadata['single_body_proof']['reference_source'])
            self.assertTrue(stage.metadata['single_body_proof']['raw_body'])
            self.assertIn('Return value',stage.user_prompt)
            self.assertIn('Preserve input',stage.user_prompt)

    def test_effective_rows_are_authoritative_for_fallback_stage(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from tech_connector.services import project_edit_workflow_part_06 as proofs
        with tempfile.TemporaryDirectory() as temp:
            path=str(Path(temp)/'task.py');source='def apply(value):\n    return value\n'
            rows=owner_proof_suites([self.row('uncached','Return value',path),self.row('boundary','Reject negative values',path)])
            with patch.object(proofs,'_expanded_ephemeral_behavior_rows',side_effect=AssertionError('must not regenerate cached or renamed proofs')):
                stage,ids=proofs._build_ephemeral_behavior_harness_stage_legacy(
                    prompt='GLOBAL_INPUT_CONTEXT',implementation_plan={},generated_files=[(path,source,source)],
                    project_root=temp,behavior_rows_override=rows)
            self.assertEqual(['uncached','boundary'],ids)
            self.assertEqual(rows,stage.metadata['behavior_rows'])
            self.assertIn(rows[0]['test_name'],stage.user_prompt)
            self.assertIn('GLOBAL_INPUT_CONTEXT',stage.user_prompt)
