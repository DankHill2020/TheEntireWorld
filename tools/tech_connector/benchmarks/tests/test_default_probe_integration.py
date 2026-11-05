import json,sys,types,unittest
from unittest.mock import patch
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.fixture_probe_proof_service import build_fixture_probe_stage,scaffold_fixture_probes
from tech_connector.services.reference_fixture_preflight_service import reference_fixture_preflight
class DefaultProbeIntegrationTests(unittest.TestCase):
 def build(self):
  reference='def consume(stock,item,amount):\n if amount<=0 or stock.get(item,0)<amount: raise ValueError()\n updated=stock.copy()\n updated[item]-=amount\n return updated\n'
  name='test_missing';entry={'test_name':name,'target_signature':'target(stock,item,amount)','requirements':[{'id':'R1','text':'Missing items have zero stock.'}],'collaborator_bindings':[]}
  batch=ProjectEditPromptStage(key='body',label='Proof',system_prompt='',user_prompt=json.dumps({'tests':[entry]}),metadata={'batch_body_proofs':{name:{'module':'fixture_subject','owner':'consume','reference_source':reference,'collaborator_bindings':[]}}})
  stage=ProjectEditPromptStage(key='proof',label='Proof',system_prompt='',user_prompt='',metadata={'behavior_rows':[]})
  with patch('tech_connector.services.fixture_probe_proof_service.build_body_batch_stage',return_value=batch):
   result=build_fixture_probe_stage(stage,[],'','Reject nonpositive amount or insufficient stock with ValueError; missing items have zero stock.',reference)
  return result,reference
 def test_missing_default_schema_permits_reference_verified_rejection(self):
  stage,reference=self.build();entry=json.loads(stage.user_prompt)['tests'][0]
  self.assertEqual(entry['probe_outcome'],'success_or_explicit_rejection');self.assertIn('ValueError',stage.metadata['fixture_probe_proofs']['test_missing']['exceptions'])
 def test_newly_permitted_fixture_still_rejects_wrong_production(self):
  stage,reference=self.build();probe={'arguments':{'stock':'{}','item':"'missing'",'amount':'1'},'raises':'ValueError','unchanged':[],'fresh_from':[],'same_as':[],'observe_helper':False}
  source=scaffold_fixture_probes(json.dumps({'probes':{'test_missing':[probe]}}),stage.metadata['fixture_probe_proofs'])
  self.assertFalse(source.startswith('__TECH_CONNECTOR_PROOF_ERROR__'),source)
  self.assertEqual(reference_fixture_preflight(source,[('fixture_subject.py','',reference)]),[])
  module=types.ModuleType('fixture_subject');module.consume=lambda stock,item,amount:stock.copy();scope={}
  with patch.dict(sys.modules,{'fixture_subject':module}):exec(compile(source,'<proof>','exec'),scope)
  result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(scope['GeneratedProof']).run(result)
  self.assertFalse(result.wasSuccessful())
