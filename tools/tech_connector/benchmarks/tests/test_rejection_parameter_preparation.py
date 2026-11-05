"""Parameter preparation must remain grounded, request-scoped and advisory."""
import copy,json,os,unittest
from types import SimpleNamespace
from unittest.mock import patch
from tech_connector.services.rejection_parameter_preparation_service import parse_rejection_parameters,prepare_rejection_parameters

class RejectionParameterPreparationTests(unittest.TestCase):
    def rules(self):return [{'id':'R1','text':'Only None is missing (ValueError).','exception':'ValueError'}]

    def test_only_evidenced_parameters_and_exceptions_are_accepted(self):
        valid={'rules':[{'clause_id':'R1','parameter':'payload','exception':'ValueError'}]}
        result=parse_rejection_parameters(json.dumps(valid),self.rules(),['name','payload'])
        self.assertEqual('None',result[0]['rejected_sentinel'])
        for field,value in [('parameter','invented'),('exception','TypeError'),('clause_id','OTHER')]:
            bad=copy.deepcopy(valid);bad['rules'][0][field]=value
            self.assertEqual([],parse_rejection_parameters(json.dumps(bad),self.rules(),['payload']))

    def test_missing_duplicate_or_extra_rules_are_rejected(self):
        row={'clause_id':'R1','parameter':'payload','exception':'ValueError'}
        for rows in ([],[row,row],[{**row,'code':'return value'}]):
            self.assertEqual([],parse_rejection_parameters(json.dumps({'rules':rows}),self.rules(),['payload']))

    def test_preparation_is_cached_without_candidate_body_or_clause_rewrites(self):
        workflow=SimpleNamespace(prompt='Allow zero but only None is missing (ValueError).',selected_model='local',settings={},timeout=45,timings=[],
            generated_files=[('task.py','','def publish(name, payload):\n    SECRET_BODY=998877\n    return payload\n')])
        contract={'symbol':'publish','callable_name':'publish','path':'task.py',
            'atomic_owner_capsule_payload':{'requirements':[{'id':'R1','text':self.rules()[0]['text']}]}}
        original=copy.deepcopy(contract['atomic_owner_capsule_payload'])
        calls=[]
        def query(stage,**kwargs):
            calls.append(stage)
            return json.dumps({'rules':[{'clause_id':'R1','parameter':'payload','exception':'ValueError'}]}),{'elapsed_ms':1}
        with patch.dict(os.environ,{'TECH_CONNECTOR_PREPARE_SENTINEL_RULES':'1'}):
            prepare_rejection_parameters(workflow,contract,query)
            prepare_rejection_parameters(workflow,contract,query)
        self.assertEqual(1,len(calls))
        self.assertNotIn('SECRET_BODY',calls[0].user_prompt)
        self.assertEqual(original,contract['atomic_owner_capsule_payload'])
        self.assertEqual('payload',workflow.reference_rejection_parameters['publish'][0]['parameter'])

    def test_nullable_clause_does_not_start_a_preparation_call(self):
        workflow=SimpleNamespace(prompt='None is allowed.',generated_files=[('task.py','','def publish(value):\n    return value\n')])
        contract={'symbol':'publish','callable_name':'publish','atomic_owner_capsule_payload':{'requirements':[{'id':'R1','text':'None is allowed.'}]}}
        with patch.dict(os.environ,{'TECH_CONNECTOR_PREPARE_SENTINEL_RULES':'1'}):
            prepare_rejection_parameters(workflow,contract,lambda *args,**kwargs:self.fail('Unexpected model call'))

    def test_explicit_installed_local_preparer_does_not_replace_cloud(self):
        def run(selected):
            workflow=SimpleNamespace(prompt='Only None is missing (ValueError).',selected_model=selected,settings={},timeout=45,timings=[],
                generated_files=[('task.py','','def publish(name, payload):\n    return payload\n')])
            contract={'symbol':'publish','callable_name':'publish','atomic_owner_capsule_payload':{'requirements':[{'id':'R1','text':self.rules()[0]['text']}]}}
            calls=[]
            def query(stage,**kwargs):
                calls.append(kwargs['selected_model'])
                return json.dumps({'rules':[{'clause_id':'R1','parameter':'payload','exception':'ValueError'}]}),{}
            with patch.dict(os.environ,{'TECH_CONNECTOR_PREPARE_SENTINEL_RULES':'1','TECH_CONNECTOR_SENTINEL_PREPARATION_MODEL':'ollama:local-preparer'}),patch('tech_connector.services.ollama_service.installed_ollama_models',return_value=['local-preparer']):
                prepare_rejection_parameters(workflow,contract,query)
            return calls
        self.assertEqual(['local-preparer'],run('local-worker'))
        self.assertEqual(['openai:cloud-worker'],run('openai:cloud-worker'))

    def test_uninstalled_preparer_falls_back_without_download(self):
        workflow=SimpleNamespace(prompt='Only None is missing (ValueError).',selected_model='local-worker',settings={},timeout=45,timings=[],
            generated_files=[('task.py','','def publish(payload):\n    return payload\n')])
        contract={'symbol':'publish','callable_name':'publish','atomic_owner_capsule_payload':{'requirements':[{'id':'R1','text':self.rules()[0]['text']}]}}
        calls=[]
        def query(stage,**kwargs):
            calls.append(kwargs['selected_model'])
            return json.dumps({'rules':[{'clause_id':'R1','parameter':'payload','exception':'ValueError'}]}),{}
        with patch.dict(os.environ,{'TECH_CONNECTOR_PREPARE_SENTINEL_RULES':'1','TECH_CONNECTOR_SENTINEL_PREPARATION_MODEL':'ollama:uninstalled'}),patch('tech_connector.services.ollama_service.installed_ollama_models',return_value=[]):
            prepare_rejection_parameters(workflow,contract,query)
        self.assertEqual(['local-worker'],calls)

    def test_direct_professional_directive_reaches_parameter_preparation(self):
        workflow=SimpleNamespace(prompt='Reject None with ValueError. Keep names valid.',selected_model='local-worker',
            settings={},timeout=45,timings=[],generated_files=[('task.py','','def publish(name, payload):\n    return payload\n')])
        contract={'symbol':'publish','callable_name':'publish','atomic_owner_capsule_payload':{
            'requirements':[{'id':'R7','text':'Reject None with ValueError.'}]}}
        calls=[]
        def query(stage,**kwargs):
            calls.append(stage)
            return json.dumps({'rules':[{'clause_id':'R7','parameter':'payload','exception':'ValueError'}]}),{}
        with patch.dict(os.environ,{'TECH_CONNECTOR_PREPARE_SENTINEL_RULES':'1','TECH_CONNECTOR_SENTINEL_PREPARATION_MODEL':''}):
            prepare_rejection_parameters(workflow,contract,query)
        self.assertEqual(1,len(calls))
        self.assertEqual('payload',contract['explicit_rejection_parameters'][0]['parameter'])
        self.assertEqual('Reject None with ValueError.',contract['atomic_owner_capsule_payload']['requirements'][0]['text'])
