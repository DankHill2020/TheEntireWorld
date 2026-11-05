import ast,json,os,sys,types,unittest
from unittest.mock import patch
from tech_connector.services.fixture_probe_proof_service import scaffold_fixture_probes,build_fixture_probe_stage
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
class ReferenceDefaultOutcomeTests(unittest.TestCase):
 def spec(self,reference=None):
  return {'test_probe':{'module':'fixture_subject','owner':'probe','test_name':'test_probe','reference_source':reference or 'def probe(mapping,key):\n if key not in mapping: raise ValueError()\n return mapping[key]','parameters':['mapping','key'],'positional_only':[],'exceptions':['ValueError'],'collaborator_bindings':[],'reference_outcome_exceptions':['ValueError']}}
 def render(self,mapping='{}',raises='reference',spec=None):
  row={'arguments':{'mapping':mapping,'key':"'x'"},'raises':raises,'unchanged':['mapping'],'fresh_from':[],'same_as':[],'observe_helper':False}
  return scaffold_fixture_probes(json.dumps({'probes':{'test_probe':[row]}}),spec or self.spec())
 def run_proof(self,source,function):
  module=types.ModuleType('fixture_subject');module.probe=function;namespace={}
  with patch.dict(sys.modules,{'fixture_subject':module}):exec(compile(source,'<proof>','exec'),namespace)
  result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(namespace['GeneratedProof']).run(result);return result
 def test_authorized_reference_rejection_still_rejects_wrong_production(self):
  source=self.render();ast.parse(source)
  def correct(mapping,key):raise ValueError()
  self.assertTrue(self.run_proof(source,correct).wasSuccessful())
  self.assertFalse(self.run_proof(source,lambda mapping,key:-1).wasSuccessful())
 def test_reference_success_still_checks_result(self):
  source=self.render("{'x':7}")
  self.assertTrue(self.run_proof(source,lambda mapping,key:mapping[key]).wasSuccessful())
  self.assertFalse(self.run_proof(source,lambda mapping,key:8).wasSuccessful())
 def test_unrequested_reference_exception_is_not_accepted(self):
  source=self.render(spec=self.spec('def probe(mapping,key):\n raise TypeError()'))
  result=self.run_proof(source,lambda *a,**k:0)
  self.assertFalse(result.wasSuccessful());self.assertIn('TypeError',result.errors[0][1])
 def test_reference_mode_cannot_be_used_without_authorization(self):
  spec=self.spec();spec['test_probe'].pop('reference_outcome_exceptions')
  self.assertIn('__TECH_CONNECTOR_PROOF_ERROR__',self.render(spec=spec))
 def test_default_mode_requires_its_declared_protocol(self):
  self.assertIn('requires the independent reference outcome',self.render(raises=''))
 def stage(self,clause,request):
  entry={'test_name':'test_probe','target_signature':'target(mapping,key)','requirements':[{'id':'R1','text':clause}],'explicit_rejection_parameters':[],'collaborator_bindings':[]}
  batch=ProjectEditPromptStage(key='batch',label='Fixture',system_prompt='',user_prompt=json.dumps({'original_request':request,'tests':[entry]}),metadata={'batch_body_proofs':{'test_probe':{'module':'fixture_subject','owner':'probe','test_name':'test_probe','reference_source':self.spec()['test_probe']['reference_source']}},'behavior_rows':[]})
  with patch('tech_connector.services.fixture_probe_proof_service.build_body_batch_stage',return_value=batch),patch.dict(os.environ,{'TECH_CONNECTOR_REFERENCE_DEFAULT_OUTCOMES':'1'}):
   return build_fixture_probe_stage(batch,[],'',request,self.spec()['test_probe']['reference_source'])
 def test_only_missing_default_clause_gets_reference_protocol(self):
  stage=self.stage('Missing entries have zero value.','Reject invalid values with ValueError. Missing entries have zero value.')
  self.assertEqual(['reference'],stage.response_format['properties']['probes']['properties']['test_probe']['items']['properties']['raises']['enum'])
  self.assertIn('reference_outcome_exceptions',stage.metadata['fixture_probe_proofs']['test_probe'])
 def test_explicit_rejection_stays_required_and_valid_input_stays_success_only(self):
  for clause,expected in [('Reject invalid values with ValueError.',['ValueError']),('Return the requested value.',[''])]:
   stage=self.stage(clause,clause)
   self.assertNotIn('reference_outcome_exceptions',stage.metadata['fixture_probe_proofs']['test_probe'])
   probe=stage.response_format['properties']['probes']['properties']['test_probe']
   if 'items' in probe:
    if clause.startswith('Reject'):self.assertEqual(expected,probe['contains']['properties']['raises']['enum'])
    else:self.assertEqual(expected,probe['items']['properties']['raises']['enum'])
