"""Short static validation corrections stay executable and owner-scoped."""
import json,os
from unittest.mock import patch
import unittest
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.literal_function_repair_service import prepare_literal_function_repair
from tech_connector.services.repair_prompt_enforcement_service import validate_repair_response

class CompleteValidationRepairTests(unittest.TestCase):
    def test_small_rejected_function_uses_complete_correction_by_default(self):
        source="def probe(value: int) -> int:\n    return value\n"
        contract={'source':'def probe(value): return 0','symbol':'probe','callable_name':'probe',
            'rejected_source_under_repair':source,
            'all_validation_errors':['Previous proposed source was rejected before application: explicit bool exclusion'],
            'atomic_owner_capsule_payload':{'requirements':[{'text':'Input must be an integer excluding bool.'}]}}
        stage=ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='Repair.',user_prompt='EXACT REPAIR OWNER\nprobe',metadata={'symbol':'probe','canonical_repair_contract':contract})
        with patch.dict(os.environ,{},clear=True):
            correction=prepare_literal_function_repair(stage)
        self.assertTrue(correction.metadata['complete_validation_repair'])
        self.assertNotIn('literal_function_edit',correction.metadata)

    def test_complete_response_is_still_subject_to_bool_contract_and_owner_scope(self):
        source="def probe(value: int) -> int:\n    if not isinstance(value,int): raise ValueError()\n    return value\n"
        contract={'source':'def probe(value): return 0','symbol':'probe','callable_name':'probe',
            'rejected_source_under_repair':source,
            'all_validation_errors':['Previous proposed source was rejected before application: explicit bool exclusion'],
            'atomic_owner_capsule_payload':{'requirements':[{'text':'Input must be an integer excluding bool, otherwise raise ValueError.'}]}}
        stage=ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='Repair.',user_prompt='EXACT REPAIR OWNER\nprobe',metadata={'symbol':'probe','canonical_repair_contract':contract})
        with patch.dict(os.environ,{'TECH_CONNECTOR_COMPLETE_VALIDATION_REPAIR':'1'}):
            correction=prepare_literal_function_repair(stage)
        self.assertIsNone(correction.response_format)
        self.assertEqual(source,json.loads(correction.user_prompt)['source_under_repair'])
        self.assertIn('source contract',validate_repair_response(correction,source))
        good=source.replace('isinstance(value,int)','type(value) is int')
        self.assertEqual('',validate_repair_response(correction,good))
        self.assertTrue(validate_repair_response(correction,good+'\ndef sibling(): return 1\n'))
        self.assertEqual('def probe(value): return 0',contract['source'])

    def test_protected_input_finding_can_use_complete_scoped_correction(self):
        source='def consume(stock,item,amount):\n    if item not in stock: stock[item]=0\n    result=dict(stock)\n    result[item]-=amount\n    return result\n'
        contract={'source':'def consume(stock,item,amount): return stock','symbol':'consume','callable_name':'consume','rejected_source_under_repair':source,'all_validation_errors':['Previous proposed source was rejected before application: directly mutates input stock'],'atomic_owner_capsule_payload':{'requirements':[{'text':'Never mutate stock.'}]}}
        stage=ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='Repair.',user_prompt='EXACT REPAIR OWNER\nconsume',metadata={'symbol':'consume','canonical_repair_contract':contract})
        with patch.dict(os.environ,{'TECH_CONNECTOR_COMPLETE_VALIDATION_REPAIR':'1'}):correction=prepare_literal_function_repair(stage)
        self.assertIsNone(correction.response_format);self.assertIn('source_under_repair',json.loads(correction.user_prompt))
        self.assertIn('source contract',validate_repair_response(correction,source))
        good='def consume(stock,item,amount):\n    result=dict(stock)\n    result[item]=stock.get(item,0)-amount\n    return result\n'
        self.assertEqual(validate_repair_response(correction,good),'')
