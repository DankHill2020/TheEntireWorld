import unittest
from tech_connector.services.requested_callable_signature_service import explicit_requested_signature

class RequestedCallableSignatureTests(unittest.TestCase):
    def test_professional_and_rough_declarations_override_old_shape(self):
        for text in ['In module.py change apply_hit to apply_hit(health, damage, armor=0): validate values.', 'apply_hit(health, damage, armor=0) should validate values.']:
            self.assertEqual('def apply_hit(health, damage, armor=0):',explicit_requested_signature('apply_hit',[text]))
    def test_calls_dynamic_defaults_and_conflicts_are_not_declarations(self):
        for clauses in [['Use apply_hit(current, value) in order.'], ['probe(value=load()) should work.'], ['probe(a) should work.','probe(a,b) should work.']]:
            self.assertIsNone(explicit_requested_signature('probe',clauses))
    def test_contract_first_uses_authorized_signature_without_rewriting_original(self):
        import os,json
        from unittest.mock import patch
        from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
        from tech_connector.services.owner_clause_interpretation_service import contract_first_repair_stage
        contract={'callable_name':'probe','signature':'def probe(value):','all_validation_errors':['executable implementation is unchanged from the original despite approved behavior requirements'],'atomic_owner_capsule_payload':{'requirements':[{'text':'change probe to probe(value, strict=True): validate input.'}]}}
        stage=ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='',user_prompt='',metadata={'canonical_repair_contract':contract})
        with patch.dict(os.environ,{'TECH_CONNECTOR_CONTRACT_FIRST_CODE':'1'}):updated=contract_first_repair_stage(stage)
        self.assertEqual('def probe(value, strict=True):',json.loads(updated.user_prompt)['required_signature'])
        self.assertEqual('def probe(value):',contract['signature'])

    def test_implement_declaration_does_not_freeze_stub_return_annotations(self):
        import os,json
        from unittest.mock import patch
        from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
        from tech_connector.services.owner_clause_interpretation_service import contract_first_repair_stage
        clause='Implement probe(value) in module.py. Return a normalized string.'
        self.assertEqual('def probe(value):',explicit_requested_signature('probe',[clause]))
        contract={'callable_name':'probe','signature':'def probe(value: object) -> None:','all_validation_errors':['executable implementation is unchanged from the original despite approved behavior requirements'],'atomic_owner_capsule_payload':{'requirements':[{'text':clause}]}}
        stage=ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='',user_prompt='',metadata={'canonical_repair_contract':contract})
        with patch.dict(os.environ,{'TECH_CONNECTOR_CONTRACT_FIRST_CODE':'1'}):updated=contract_first_repair_stage(stage)
        self.assertEqual('def probe(value):',json.loads(updated.user_prompt)['required_signature'])
        self.assertEqual('def probe(value: object) -> None:',contract['signature'])
        self.assertIsNone(explicit_requested_signature('probe',['Never implement probe(other).']))
        self.assertIsNone(explicit_requested_signature('probe',['Do not change probe to probe(other).']))
