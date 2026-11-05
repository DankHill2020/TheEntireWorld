import json,sys,types,unittest
from unittest.mock import patch
from tech_connector.services.fixture_probe_proof_service import scaffold_fixture_probes
from tech_connector.services.reference_fixture_preflight_service import reference_fixture_preflight
class IteratorResultProofTests(unittest.TestCase):
 def proof(self,reference,raises='',same_as=None,arguments=None):
  spec={'module':'iterator_subject','owner':'operation','reference_source':reference,'parameters':['items'],'positional_only':[],'exceptions':['ValueError'],'collaborator_bindings':[]}
  row={'arguments':arguments or {'items':'[1,2]'},'raises':raises,'unchanged':[],'fresh_from':[],'same_as':same_as or [],'observe_helper':False}
  return scaffold_fixture_probes(json.dumps({'probes':{'test_operation':[row]}}),{'test_operation':spec})
 def run_candidate(self,source,function):
  module=types.ModuleType('iterator_subject');module.operation=function;scope={}
  with patch.dict(sys.modules,{'iterator_subject':module}):exec(compile(source,'<proof>','exec'),scope)
  result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(scope['GeneratedProof']).run(result);return result
 def test_identical_generator_reference_is_valid_and_wrong_values_fail(self):
  reference='def operation(items):\n for item in items: yield item+1\n'
  source=self.proof(reference)
  self.assertFalse(source.startswith('__TECH_CONNECTOR_PROOF_ERROR__'),source)
  self.assertEqual([],reference_fixture_preflight(source,[('iterator_subject.py','',reference)]))
  self.assertTrue(self.run_candidate(source,lambda items:(x+1 for x in items)).wasSuccessful())
  self.assertFalse(self.run_candidate(source,lambda items:(x+2 for x in items)).wasSuccessful())
 def test_concrete_tuple_reference_does_not_accept_generator_container(self):
  reference='def operation(items): return tuple(items)'
  source=self.proof(reference)
  self.assertTrue(self.run_candidate(source,lambda items:tuple(items)).wasSuccessful())
  self.assertFalse(self.run_candidate(source,lambda items:iter(items)).wasSuccessful())
 def test_original_iterator_identity_is_retained(self):
  reference='def operation(items): return items'
  source=self.proof(reference,same_as=['items'],arguments={'items':'iter([1,2])'})
  self.assertTrue(self.run_candidate(source,lambda items:items).wasSuccessful())
 def test_lazy_authorized_exception_is_exercised(self):
  reference='def operation(items):\n if not items: raise ValueError()\n yield from items\n'
  source=self.proof(reference,raises='ValueError',arguments={'items':'[]'})
  scope={};exec(reference,scope)
  self.assertTrue(self.run_candidate(source,scope['operation']).wasSuccessful())
  self.assertFalse(self.run_candidate(source,lambda items:iter(items)).wasSuccessful())
