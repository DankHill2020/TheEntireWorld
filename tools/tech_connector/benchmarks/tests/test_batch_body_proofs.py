"""Batched bodies keep every exact clause, method and real assertion."""
import ast,json,tempfile,unittest
from pathlib import Path
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.batch_body_proof_service import body_batches,build_body_batch_stage,scaffold_body_batch


class BatchBodyProofTests(unittest.TestCase):
    def test_grouping_never_merges_method_or_owner_identity(self):
        rows=[{'test_name':name,'behavior_id':name,'production_owners':[{'path':path,'callable_name':'probe'}]}
            for path,name in [('a.py','test_a1'),('b.py','test_b'),('a.py','test_a2')]]
        batches=body_batches(rows,maximum=1)
        self.assertEqual(3,len(batches))
        self.assertEqual({'test_a1','test_a2','test_b'},{row['behavior_id'] for group in batches for row in group})
        self.assertTrue(all(len({row['test_name'] for row in group})==1 for group in batches))

    def test_schema_requires_every_original_test_and_never_exposes_candidate_body(self):
        with tempfile.TemporaryDirectory() as temp:
            path=str(Path(temp)/'task.py')
            rows=[{'test_name':name,'behavior_id':identity,'requirement_id':identity,'requirement_text':text,
                'production_owners':[{'path':path,'callable_name':'probe'}],'owner_execution':{'callable_name':'probe'}}
                for name,identity,text in [('test_reject','R10','Reject None with ValueError'),('test_accept','R2','Return falsey values')]]
            base=ProjectEditPromptStage(key='ephemeral_behavior_harness',label='Proof',system_prompt='',user_prompt='',metadata={'behavior_rows':rows})
            stage=build_body_batch_stage(base,[(path,'','def probe(value):\n    SECRET_CANDIDATE=887766\n    return value\n')],temp,'ORIGINAL_REQUEST','def probe(value): return value')
            self.assertEqual(['test_accept','test_reject'],stage.response_format['properties']['bodies']['required'])
            self.assertNotIn('SECRET_CANDIDATE',stage.user_prompt)
            self.assertIn('ORIGINAL_REQUEST',stage.user_prompt)
            self.assertEqual(rows,stage.metadata['behavior_rows'])
            self.assertEqual({'test_accept','test_reject'},set(stage.metadata['batch_body_proofs']))

    def test_compiler_retains_model_assertions_and_exact_names(self):
        specs={name:{'module':'task','owner':'probe','test_name':name} for name in ['test_accept','test_reject']}
        bodies={'test_accept':'self.assertEqual(target(0), 0)',
                'test_reject':'with self.assertRaises(ValueError):\n    target(None)'}
        source=scaffold_body_batch(json.dumps({'bodies':bodies}),specs)
        tree=ast.parse(source)
        methods={node.name for node in ast.walk(tree) if isinstance(node,ast.FunctionDef) and node.name.startswith('test_')}
        self.assertEqual(set(specs),methods)
        self.assertIn('assertEqual',source);self.assertIn('assertRaises(ValueError)',source)
        self.assertIn('None',source)

    def test_missing_or_invented_methods_are_not_accepted(self):
        specs={'test_one':{'module':'task','owner':'probe','test_name':'test_one'}}
        for payload in ({'bodies':{}},{'bodies':{'test_other':'pass'}},{'bodies':{'test_one':''}}, {'body':'pass'}):
            self.assertTrue(scaffold_body_batch(json.dumps(payload),specs).startswith('__TECH_CONNECTOR_PROOF_ERROR__'))
