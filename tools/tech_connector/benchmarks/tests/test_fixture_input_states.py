"""Model fixture preparation isolates rejection conditions without expected outputs."""
import json,tempfile,unittest
from pathlib import Path
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.fixture_probe_proof_service import build_fixture_probe_stage

class FixtureInputStateTests(unittest.TestCase):
    def test_duplicate_rejection_keeps_unrelated_none_precondition(self):
        with tempfile.TemporaryDirectory() as root:
            path=str(Path(root)/'task.py')
            rules=[{'clause_id':'R2','parameter':'payload','exception':'ValueError','rejected_sentinel':'None'}]
            row={'test_name':'test_duplicate','behavior_id':'R1_B01','requirement_id':'R1','requirement_text':'Reject existing name with KeyError','production_owners':[{'path':path,'callable_name':'store'}],'owner_execution':{'explicit_rejection_parameters':rules}}
            stage=ProjectEditPromptStage(key='ephemeral_behavior_harness',label='Proof',system_prompt='',user_prompt='',metadata={'behavior_rows':[row]})
            result=build_fixture_probe_stage(stage,[(path,'','def store(entries, name, payload):\n    CANDIDATE_SECRET=123\n    return entries')],root,'Reject existing name with KeyError. Reject None payload with ValueError.','def store(entries, name, payload): return entries',verified_examples={'task.store':[{'entries':'{}','name':"'valid'",'payload':'7'}]})
            entry=json.loads(result.user_prompt)['tests'][0]
            self.assertTrue(any('SAME key/name' in rule for rule in entry['required_input_states']))
            self.assertTrue(any('payload MUST be non-None' in rule for rule in entry['required_input_states']))
            self.assertNotIn('CANDIDATE_SECRET',result.user_prompt)
            self.assertEqual(['KeyError'],entry['required_rejection_exceptions'])

            arguments=result.response_format['properties']['probes']['properties']['test_duplicate']['items']['properties']['arguments']['properties']
            self.assertEqual(['7'],arguments['payload']['enum'])
            self.assertNotIn('enum',arguments['name'])

    def test_caller_propagation_uses_only_unambiguous_original_exception(self):
        with tempfile.TemporaryDirectory() as root:
            path=str(Path(root)/'task.py')
            row={'test_name':'test_propagation','behavior_id':'R2_B01','requirement_id':'R2','requirement_text':'Filtering must not hide cycles','production_owners':[{'path':path,'callable_name':'publish'}],'owner_execution':{'collaborator_bindings':[{'binding':'task.order'}]}}
            stage=ProjectEditPromptStage(key='ephemeral_behavior_harness',label='Proof',system_prompt='',user_prompt='',metadata={'behavior_rows':[row]})
            files=[(path,'','def publish(graph, roots, excluded=()): return []')]
            result=build_fixture_probe_stage(stage,files,root,'Reject reachable cycles with ValueError. Filtering must not hide cycles.','def publish(graph, roots, excluded=()): return []')
            entry=json.loads(result.user_prompt)['tests'][0]
            self.assertEqual(['ValueError'],entry['required_rejection_exceptions'])
            self.assertIn('imported helper',entry['inherited_rejection_contract'])
            ambiguous=build_fixture_probe_stage(stage,files,root,'Reject reachable cycles with ValueError. Reject duplicate keys with KeyError.','def publish(graph, roots, excluded=()): return []')
            self.assertEqual([],json.loads(ambiguous.user_prompt)['tests'][0]['required_rejection_exceptions'])

    def test_missing_entry_schema_requires_concrete_fixture_shapes(self):
        with tempfile.TemporaryDirectory() as root:
            path=str(Path(root)/'task.py')
            row={'test_name':'test_leaf','behavior_id':'R1_B01','requirement_id':'R1','requirement_text':'Missing entries are leaf items','production_owners':[{'path':path,'callable_name':'order'}],'owner_execution':{}}
            stage=ProjectEditPromptStage(key='ephemeral_behavior_harness',label='Proof',system_prompt='',user_prompt='',metadata={'behavior_rows':[row]})
            result=build_fixture_probe_stage(stage,[(path,'','def order(graph, roots): return tuple(roots)')],root,'Missing entries are leaf items.','def order(graph, roots): return tuple(roots)')
            arguments=result.response_format['properties']['probes']['properties']['test_leaf']['items']['properties']['arguments']['properties']
            import re
            self.assertTrue(re.search(arguments['roots']['pattern'],"['missing']"))
            self.assertFalse(re.search(arguments['roots']['pattern'],"'missing'"))
            self.assertTrue(re.search(arguments['graph']['pattern'],'{}'))
            self.assertTrue(all(value['pattern'].startswith('^') and value['pattern'].endswith('$') for value in arguments.values()))
