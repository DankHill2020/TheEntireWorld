"""Short static validation corrections stay executable and owner-scoped."""
import json,os
from unittest.mock import patch
import unittest
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.literal_function_repair_service import prepare_literal_function_repair
from tech_connector.services.repair_prompt_enforcement_service import normalize_repair_response, validate_repair_response
from tech_connector.services.project_edit_agent_part_02 import remove_project_edit_unused_imports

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

    def test_unreferenced_sibling_is_trimmed_but_required_helper_is_not(self):
        contract={'source':'def probe(value): return value','symbol':'probe','callable_name':'probe'}
        stage=ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='Repair.',user_prompt='EXACT REPAIR OWNER\nprobe',metadata={'symbol':'probe','canonical_repair_contract':contract})
        response='def probe(value):\n    return value + 1\n\ndef sibling():\n    return 2\n'
        normalized,changed=normalize_repair_response(stage,response)
        self.assertTrue(changed)
        self.assertNotIn('sibling',normalized)
        self.assertEqual('',validate_repair_response(stage,normalized))
        required='def probe(value):\n    return sibling() + value\n\ndef sibling():\n    return 2\n'
        normalized,changed=normalize_repair_response(stage,required)
        self.assertIn('sibling',normalized)
        self.assertTrue(validate_repair_response(stage,normalized))

    def test_explicit_value_contract_promotes_terminal_expression_to_return(self):
        contract={
            'source':'def build_bundle(graph, roots): return []',
            'symbol':'build_bundle','callable_name':'build_bundle',
            'atomic_owner_capsule_payload':{
                'requirements':[{'text':'Return a list after calling dependency_order.'}],
            },
        }
        stage=ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='Repair.',user_prompt='EXACT REPAIR OWNER\nbuild_bundle',metadata={'symbol':'build_bundle','canonical_repair_contract':contract})
        response='def build_bundle(graph, roots):\n    ordered = dependency_order(graph, roots)\n    list(ordered)\n'
        normalized,changed=normalize_repair_response(stage,response)
        self.assertTrue(changed)
        self.assertIn('return list(ordered)',normalized)
        self.assertEqual('',validate_repair_response(stage,normalized))

    def test_try_return_and_except_raise_satisfy_value_contract(self):
        contract={
            'source':'def build_bundle(graph, roots): return []',
            'symbol':'build_bundle','callable_name':'build_bundle',
            'atomic_owner_capsule_payload':{
                'requirements':[{'text':'Return a list after calling dependency_order.'}],
            },
        }
        stage=ProjectEditPromptStage(key='function_repair',label='Repair',system_prompt='Repair.',user_prompt='EXACT REPAIR OWNER\nbuild_bundle',metadata={'symbol':'build_bundle','canonical_repair_contract':contract})
        source=(
            'def build_bundle(graph, roots):\n'
            '    try:\n'
            '        return list(dependency_order(graph, roots))\n'
            '    except ValueError:\n'
            '        raise\n'
        )
        self.assertEqual('',validate_repair_response(stage,source))

    def test_requested_helper_import_survives_pre_repair_cleanup(self):
        source='from assets.dependencies import dependency_order\n\ndef build_bundle(graph, roots):\n    return list(roots)\n'
        files,fixes=remove_project_edit_unused_imports(
            [('publish.py',source,source)],protected_names={'dependency_order'},
        )
        self.assertIn('import dependency_order',files[0][2])
        self.assertFalse(fixes)
