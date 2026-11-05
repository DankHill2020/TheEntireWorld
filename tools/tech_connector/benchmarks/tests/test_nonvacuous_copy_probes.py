import json,sys,types,unittest
from unittest.mock import patch
from tech_connector.services.nonvacuous_copy_probe_service import nonvacuous_copy_probe_error
from tech_connector.services.fixture_probe_proof_service import scaffold_fixture_probes
class NonvacuousCopyProbeTests(unittest.TestCase):
 rule={'source_parameter':'state','empty_parameters':['work']}
 def row(self,state="{'kept':7}",work='[]'):
  return {'arguments':{'state':state,'work':work},'raises':'','unchanged':['state'],'fresh_from':['state'],'same_as':[],'observe_helper':False}
 def test_nonempty_starting_state_with_empty_work_is_a_witness(self):self.assertEqual('',nonvacuous_copy_probe_error([self.row()],self.rule))
 def test_empty_source_cannot_witness_data_preservation(self):self.assertIn('nonempty state',nonvacuous_copy_probe_error([self.row('{}')],self.rule))
 def test_nonempty_work_cannot_witness_the_empty_branch(self):self.assertTrue(nonvacuous_copy_probe_error([self.row(work='[1]')],self.rule))
 def test_additional_empty_edge_probe_remains_allowed(self):self.assertEqual('',nonvacuous_copy_probe_error([self.row('{}'),self.row(work='single_pass([])')],self.rule))
 def test_no_rule_does_not_add_a_requirement(self):self.assertEqual('',nonvacuous_copy_probe_error([self.row('{}')],None))
 def test_actual_proof_rejects_dropping_data_not_just_identity(self):
  spec={'test_probe':{'module':'fixture_subject','owner':'probe','test_name':'test_probe','reference_source':'def probe(state,work):\n return dict(state)','parameters':['state','work'],'positional_only':[],'exceptions':[],'collaborator_bindings':[],'nonvacuous_copy_probe':self.rule}}
  source=scaffold_fixture_probes(json.dumps({'probes':{'test_probe':[self.row()]}}),spec)
  def run(function):
   module=types.ModuleType('fixture_subject');module.probe=function;namespace={}
   with patch.dict(sys.modules,{'fixture_subject':module}):exec(compile(source,'<copy-proof>','exec'),namespace)
   result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(namespace['GeneratedProof']).run(result);return result
  self.assertTrue(run(lambda state,work:dict(state)).wasSuccessful())
  self.assertFalse(run(lambda state,work:{}).wasSuccessful())
