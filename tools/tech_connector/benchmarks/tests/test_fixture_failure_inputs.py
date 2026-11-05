import json,sys,types,unittest
from unittest.mock import patch
from tech_connector.services.fixture_probe_proof_service import scaffold_fixture_probes
class FixtureFailureInputTests(unittest.TestCase):
 def run_case(self,raises='',reference='def probe(state,work): return dict(state)',function=None):
  spec={'test_probe':{'module':'fixture_subject','owner':'probe','test_name':'test_probe','reference_source':reference,'parameters':['state','work'],'positional_only':[],'exceptions':['ValueError'],'collaborator_bindings':[]}}
  row={'arguments':{'state':"{'kept':7}",'work':'[]'},'raises':raises,'unchanged':[],'fresh_from':[],'same_as':[],'observe_helper':False}
  source=scaffold_fixture_probes(json.dumps({'probes':{'test_probe':[row]}}),spec)
  module=types.ModuleType('fixture_subject');module.probe=function or (lambda state,work:{});namespace={}
  with patch.dict(sys.modules,{'fixture_subject':module}):exec(compile(source,'<fixture>','exec'),namespace)
  result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(namespace['GeneratedProof']).run(result)
  return result
 def assert_inputs(self,result):
  records=result.failures+result.errors;self.assertTrue(records)
  diagnostic=str(records[0][0])+records[0][1]
  self.assertIn('work=[]',diagnostic);self.assertIn("state={'kept': 7}",diagnostic)
 def test_result_mismatch_reports_original_input_setup(self):self.assert_inputs(self.run_case())
 def test_missing_rejection_reports_original_input_setup(self):
  self.assert_inputs(self.run_case('ValueError','def probe(state,work): raise ValueError()'))
 def test_early_unexpected_exception_keeps_inputs_in_subtest(self):
  def broken(state,work):raise KeyError('early')
  self.assert_inputs(self.run_case(function=broken))
