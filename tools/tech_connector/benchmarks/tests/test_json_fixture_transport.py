import ast
import json
import unittest
from tech_connector.services.json_fixture_transport_service import json_probe_rows,fixture_expression_json
from tech_connector.services.fixture_probe_proof_service import scaffold_fixture_probes
from tech_connector.services.reference_fixture_preflight_service import reference_fixture_preflight

class JsonFixtureTransportTests(unittest.TestCase):
    def row(self,value):
        return {'arguments':{'value':value},'raises':'','unchanged':[],'same_as':[],'fresh_from':[],'observe_helper':False}

    def test_native_values_preserve_strings_booleans_none_and_containers(self):
        for value in ('png','None',None,False,0,{'name':'Body','enabled':True},[1,False,None]):
            rows,errors=json_probe_rows([self.row(value)])
            self.assertEqual(errors,[])
            self.assertEqual(ast.literal_eval(rows[0]['arguments']['value']),value)
            self.assertIs(type(ast.literal_eval(rows[0]['arguments']['value'])),type(value))

    def test_explicit_expression_and_reserved_literal_mapping_are_lossless(self):
        rows,errors=json_probe_rows([self.row({'$expr':'(1, 2)'})])
        self.assertEqual(rows[0]['arguments']['value'],'(1, 2)')
        value={'$expr':'not executed'}
        encoded=fixture_expression_json(repr(value))
        rows,errors=json_probe_rows([self.row(encoded)])
        self.assertEqual(ast.literal_eval(rows[0]['arguments']['value']),value)
        self.assertEqual(fixture_expression_json('(1, 2)'),{'$expr':'(1, 2)'})

    def test_real_reference_preflight_uses_plain_string_without_extra_quotes(self):
        source='def probe(value):\n    return value\n'
        spec={'test_probe':{'module':'task','owner':'probe','parameters':['value'],'positional_only':[],
            'reference_source':source,'exceptions':[],'collaborator_bindings':[],'argument_encoding':'json_literals'}}
        proof=scaffold_fixture_probes(json.dumps({'probes':{'test_probe':[self.row('png')]}}),spec)
        self.assertFalse(proof.startswith('__TECH_CONNECTOR_PROOF_ERROR__'),proof)
        self.assertEqual(reference_fixture_preflight(proof,[('task.py','',source)]),[])
        rejected=scaffold_fixture_probes(json.dumps({'probes':{'test_probe':[self.row({'$expr':"__import__('os')"})]}}),spec)
        self.assertTrue(rejected.startswith('__TECH_CONNECTOR_PROOF_ERROR__'))

    def test_multiple_probe_groups_do_not_double_encode_arguments(self):
        source='def probe(value):\n    return value\n'
        spec={name:{'module':'task','owner':'probe','parameters':['value'],'positional_only':[],
            'reference_source':source,'exceptions':[],'collaborator_bindings':[],'argument_encoding':'json_literals'} for name in ('test_a','test_b')}
        proof=scaffold_fixture_probes(json.dumps({'probes':{name:[self.row('png')] for name in spec}}),spec)
        self.assertEqual(reference_fixture_preflight(proof,[('task.py','',source)]),[])
        self.assertNotIn("'\\'png\\''",proof)
