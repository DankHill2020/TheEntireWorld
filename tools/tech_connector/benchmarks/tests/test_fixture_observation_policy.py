import json,sys,types,unittest
from unittest.mock import patch
from tech_connector.services.fixture_observation_policy_service import fixture_observation_policy
from tech_connector.services.fixture_probe_proof_service import scaffold_fixture_probes

class FixtureObservationPolicyTests(unittest.TestCase):
    def test_scalar_return_and_rejection_clauses_do_not_invent_identity_or_spies(self):
        bindings=[{'binding':'game.replay.apply_hit'}]
        for clause in ['Return a tuple of health after every hit.','Validate initial health even for no hits.','Reject malformed pairs with ValueError.']:
            self.assertEqual({'same_as':False,'fresh_from':False,'observe_helper':False},fixture_observation_policy(clause,bindings))
        self.assertTrue(fixture_observation_policy('Use the imported helper rather than duplicating its calculation.',bindings)['observe_helper'])
        self.assertFalse(fixture_observation_policy('Never call the helper.',bindings)['observe_helper'])
    def test_unsupported_property_is_invalid_fixture_before_production_execution(self):
        spec={'test_probe':{'module':'policy_subject','owner':'probe','parameters':['value'],'positional_only':[],'exceptions':[],'collaborator_bindings':[],'reference_source':'def probe(value): return (value,)','observation_policy':{'same_as':False,'fresh_from':False,'observe_helper':False}}}
        row={'arguments':{'value':'0'},'raises':'','unchanged':[],'fresh_from':[],'same_as':['value'],'observe_helper':False}
        source=scaffold_fixture_probes(json.dumps({'probes':{'test_probe':[row]}}),spec)
        self.assertIn('unsupported identity',source)
    def test_requested_identity_still_rejects_a_copy(self):
        policy=fixture_observation_policy('Return the same object by identity.',[])
        self.assertTrue(policy['same_as'])
        spec={'test_probe':{'module':'policy_subject','owner':'probe','parameters':['value'],'positional_only':[],'exceptions':[],'collaborator_bindings':[],'reference_source':'def probe(value): return value','observation_policy':policy}}
        row={'arguments':{'value':'[]'},'raises':'','unchanged':[],'fresh_from':[],'same_as':['value'],'observe_helper':False}
        source=scaffold_fixture_probes(json.dumps({'probes':{'test_probe':[row]}}),spec)
        def run(function):
            module=types.ModuleType('policy_subject');module.probe=function;scope={}
            with patch.dict(sys.modules,{'policy_subject':module}):exec(source,scope)
            result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(scope['GeneratedProof']).run(result)
            return result.wasSuccessful()
        self.assertTrue(run(lambda value:value));self.assertFalse(run(lambda value:list(value)))
