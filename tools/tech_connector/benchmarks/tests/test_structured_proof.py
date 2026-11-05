import json
import unittest
from tech_connector.services.structured_proof_service import decode_structured_proof

class StructuredProofTests(unittest.TestCase):
    def test_data_fixture_compiles_tuple_and_exception_checks(self):
        fixtures=[({'imports':'from builtins import tuple','tuple_result':True,'tests':{'test_value':[{'args':[[1,2]],'expected':[1,2],'raises':'','unchanged':True}]}},True),
                  ({'imports':'from builtins import int','tuple_result':False,'tests':{'test_value':[{'args':['invalid'],'expected':None,'raises':'ValueError','unchanged':True}]}},True)]
        for payload,expected in fixtures:
            source=decode_structured_proof(json.dumps(payload),['test_value'])
            namespace={}
            exec(source,namespace)
            result=unittest.TestResult()
            namespace['GeneratedProof']('test_value').run(result)
            self.assertEqual(result.wasSuccessful(),expected)

    def test_data_fixture_detects_input_mutation(self):
        payload={'imports':'from builtins import sorted','tests':{'test_value':[{'args':[[2,1]],'expected':[1,2],'raises':'','unchanged':True}]}}
        namespace={}
        exec(decode_structured_proof(json.dumps(payload),['test_value']),namespace)
        def mutating(values):
            values.sort()
            return values
        namespace['sorted']=mutating
        result=unittest.TestResult()
        namespace['GeneratedProof']('test_value').run(result)
        self.assertEqual(len(result.failures),1)

    def test_valid_body_survives_a_malformed_sibling(self):
        from tech_connector.services.project_edit_workflow_part_06 import _parse_ephemeral_behavior_harness
        payload=json.dumps({'imports':'','tests':{'test_good':'self.assertEqual(1,1)','test_bad':'self.assertEqual('}})
        source,errors=_parse_ephemeral_behavior_harness(payload,['R1_B01'],['test_good'])
        self.assertFalse(errors)
        self.assertIn('def test_good',source)
        self.assertNotIn('def test_bad',source)

    def test_matching_complete_method_is_unwrapped_and_actually_executes(self):
        source=decode_structured_proof(json.dumps({'imports':'','tests':{'test_value':'def test_value(self):\n    self.fail("executed")'}}),['test_value'])
        namespace={}
        exec(source,namespace)
        result=unittest.TestResult()
        namespace['GeneratedProof']('test_value').run(result)
        self.assertEqual(len(result.failures),1)

    def test_schema_rejection_is_authorized_without_allowing_unrelated_negative_tests(self):
        from tech_connector.services.project_edit_workflow_part_06 import _ephemeral_harness_behavior_contract_errors as audit
        source="__TECH_CONNECTOR_BEHAVIOR_BINDINGS__={'test_schema':['R1_B01']}\nimport unittest\nfrom game.task import probe\nclass Proof(unittest.TestCase):\n def test_schema(self):\n  with self.assertRaises(ValueError): probe(None)\n"
        files=[('game/task.py','','def probe(data):\n if not isinstance(data,dict): raise ValueError()\n return data\n')]
        row={'behavior_id':'R1_B01','test_name':'test_schema','requirement_text':'Accept a mapping with a version field','operation':'Accept a mapping','owner_execution':{'callable_name':'probe'}}
        errors=audit(source,[row],generated_files=files,request_prompt='Accept a mapping. Reject malformed input with ValueError.')
        self.assertFalse(any('invents assertRaises' in e for e in errors))
        row['requirement_text']='Preserve name spelling'
        errors=audit(source,[row],generated_files=files,request_prompt='Preserve name spelling. Reject malformed input with ValueError.')
        self.assertTrue(any('invents assertRaises' in e for e in errors))

    def test_named_body_executes_with_deterministic_scaffold(self):
        source=decode_structured_proof(json.dumps({'imports':'from math import sqrt','tests':{'test_value':'self.assertEqual(sqrt(4),2)'}}),['test_value'])
        namespace={}
        exec(source,namespace)
        result=unittest.TestResult()
        namespace['GeneratedProof']('test_value').run(result)
        self.assertTrue(result.wasSuccessful())

    def test_missing_required_name_is_rejected(self):
        with self.assertRaises(ValueError):
            decode_structured_proof('{"imports":"","tests":{}}',['test_value'])

    def test_executable_header_and_placeholder_are_rejected(self):
        for payload in ({'imports':'raise RuntimeError()','tests':{'test_value':'self.assertTrue(True)'}},
                        {'imports':'','tests':{'test_value':'pass'}}):
            with self.assertRaises(ValueError): decode_structured_proof(json.dumps(payload),['test_value'])
