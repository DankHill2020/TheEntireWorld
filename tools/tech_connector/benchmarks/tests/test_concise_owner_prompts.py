import json,os,unittest
from unittest.mock import patch
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.concise_owner_prompt_service import concise_contract_stage

class ConciseOwnerPromptTests(unittest.TestCase):
    def test_no_owned_clause_or_dependency_is_lost(self):
        payload={'original_request':'DUPLICATE WHOLE PROJECT REQUEST','required_signature':'def probe(value):','owner_clauses':[{'id':'R1','text':'Validate value.'},{'id':'R2','text':'Preserve inputs.'}],'shared_input_validation_clauses':['Check initial value even when empty.'],'verified_interfaces':['helper(value)'],'rejected_source_findings':['Exact failure']}
        stage=ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='Old.',user_prompt=json.dumps(payload),metadata={'contract_first_owner':True})
        with patch.dict(os.environ,{'TECH_CONNECTOR_CONCISE_OWNER_PROMPT':'1'}):result=concise_contract_stage(stage)
        actual=json.loads(result.user_prompt)
        self.assertEqual({k:v for k,v in payload.items() if k!='original_request'},{k:v for k,v in actual.items() if k!='runtime_evidence'})
        self.assertIn('python', actual['runtime_evidence'])
        self.assertNotIn('DUPLICATE WHOLE PROJECT REQUEST',result.user_prompt)
        self.assertEqual(payload,json.loads(stage.user_prompt))
    def test_reference_keeps_independent_requirements_and_output_protocol(self):
        payload={'original_request':'All project changes','owner':'probe','owner_requirements':['Return a new sequence.'],'already_defined_dependencies':[{'name':'helper','signature':'helper(value)'}],'original_pre_edit_owner':'BROKEN_BODY'}
        stage=ProjectEditPromptStage(key='independent_executable_reference',label='Reference',system_prompt='',user_prompt=json.dumps(payload),response_format={'type':'object'},metadata={'reference_independent_of_candidate_body':True})
        with patch.dict(os.environ,{'TECH_CONNECTOR_CONCISE_OWNER_PROMPT':'1'}):result=concise_contract_stage(stage)
        self.assertEqual(payload['owner_requirements'],json.loads(result.user_prompt)['owner_requirements'])
        self.assertEqual(payload['already_defined_dependencies'],json.loads(result.user_prompt)['already_defined_dependencies'])
        self.assertIn('Return JSON with only source',result.system_prompt)
        self.assertNotIn('BROKEN_BODY',result.user_prompt)
        self.assertEqual(stage.response_format,result.response_format)

    def test_owner_last_preserves_all_dependency_and_owned_evidence(self):
        payload={'required_signature':'def caller(rows):','owner_clauses':[{'id':'R1','text':'Use helper for each row.'}],'verified_dependency_contracts':[{'name':'helper','requirements':['Implement helper(value).']}],'rejected_source_findings':['preserve input'],'verified_interfaces':['helper(value)']}
        stage=ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='',user_prompt=json.dumps(payload),metadata={'contract_first_owner':True})
        with patch.dict(os.environ,{'TECH_CONNECTOR_CONCISE_OWNER_PROMPT':'1','TECH_CONNECTOR_OWNER_LAST_CONTEXT':'1'}):result=concise_contract_stage(stage)
        actual=json.loads(result.user_prompt)
        self.assertEqual(payload,{k:v for k,v in actual.items() if k!='runtime_evidence'})
        self.assertEqual(list(actual)[-2:],['required_signature','owner_clauses'])
        self.assertEqual(json.loads(stage.user_prompt),payload)

    def test_owner_last_experiment_is_disabled_by_default(self):
        payload={'required_signature':'def caller(rows):','owner_clauses':[{'id':'R1','text':'Return rows.'}],'verified_interfaces':['helper(value)']}
        stage=ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='',user_prompt=json.dumps(payload),metadata={'contract_first_owner':True})
        with patch.dict(os.environ,{'TECH_CONNECTOR_CONCISE_OWNER_PROMPT':'1','TECH_CONNECTOR_OWNER_LAST_CONTEXT':'0'}):result=concise_contract_stage(stage)
        self.assertNotIn('Final output boundary:',result.system_prompt)
        self.assertEqual(list(json.loads(result.user_prompt))[0],'required_signature')
