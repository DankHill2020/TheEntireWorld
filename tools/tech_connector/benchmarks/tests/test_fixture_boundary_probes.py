"""Contract-derived boundaries reject bad code and never replace model evidence."""
import unittest
from tech_connector.services.fixture_boundary_probe_service import augment_boolean_boundary_probes

class FixtureBoundaryProbeTests(unittest.TestCase):
    def spec(self):return {'parameters':['a','b'],'bool_rejection_parameters':['a','b'],'required_rejections':['ValueError'],'nonnegative_bool_fixture':True}
    def test_separate_contract_boundaries_preserve_model_probes_and_input(self):
        rows=[{'arguments':{'a':'0','b':'2'},'raises':'','unchanged':[],'fresh_from':[],'same_as':[],'observe_helper':False}]
        result=augment_boolean_boundary_probes(rows,self.spec())
        self.assertEqual(1,len(rows));self.assertIs(result[0],rows[0])
        self.assertEqual([{'a':'True','b':'2'},{'a':'0','b':'True'}],[r['arguments'] for r in result[1:]])
        self.assertTrue(all(r['raises']=='ValueError' for r in result[1:]))

    def test_no_guessed_exception_or_invalid_seed(self):
        spec=self.spec();spec['known_valid_arguments']=[{'a':'-1','b':'2'}]
        self.assertEqual([],augment_boolean_boundary_probes([],spec))
        spec['required_rejections']=['ValueError','TypeError'];spec['known_valid_arguments']=[{'a':'0','b':'2'}]
        self.assertEqual([],augment_boolean_boundary_probes([],spec))

    def test_empty_input_clause_needs_empty_seed(self):
        spec=self.spec();spec.update(parameters=['a','b','items'],empty_validation_parameters=['items'],known_valid_arguments=[{'a':'0','b':'2','items':'[1]'}])
        self.assertEqual([],augment_boolean_boundary_probes([],spec))
        spec['known_valid_arguments'][0]['items']='[]'
        self.assertEqual(2,len(augment_boolean_boundary_probes([],spec)))

    def test_scaffold_executes_added_boundaries_against_real_candidate(self):
        import json,sys,types
        from unittest.mock import patch
        from tech_connector.services.fixture_probe_proof_service import scaffold_fixture_probes
        reference='def probe(a,b):\n    if type(a) is not int or type(b) is not int: raise ValueError()\n    return a+b\n'
        spec={**self.spec(),'module':'boundary_subject','owner':'probe','test_name':'test_probe','reference_source':reference,'positional_only':[],'exceptions':['ValueError'],'collaborator_bindings':[]}
        rows=[{'arguments':{'a':'0','b':'2'},'raises':'','unchanged':[],'fresh_from':[],'same_as':[],'observe_helper':False}]
        source=scaffold_fixture_probes(json.dumps({'probes':{'test_probe':rows}}),{'test_probe':spec})
        def run(function):
            module=types.ModuleType('boundary_subject');module.probe=function;scope={}
            with patch.dict(sys.modules,{'boundary_subject':module}):exec(source,scope)
            result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(scope['GeneratedProof']).run(result)
            return result.wasSuccessful()
        scope={};exec(reference,scope)
        self.assertTrue(run(scope['probe']))
        self.assertFalse(run(lambda a,b:a+b))
