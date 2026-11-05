import os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.fixture_probe_proof_service import build_fixture_probe_stage
class OrderedRejectionProbeTests(unittest.TestCase):
 def build(self,text,**environment):
  with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'TECH_CONNECTOR_ORDERED_REJECTION_PROBES':'1','TECH_CONNECTOR_JSON_LITERAL_PROBES':'0',**environment}):
   path=str(Path(folder)/'subject.py')
   row={'test_name':'test_probe','behavior_id':'R1_B01','requirement_id':'R1','requirement_text':text,'production_owners':[{'path':path,'callable_name':'probe'}]}
   stage=ProjectEditPromptStage('ephemeral_behavior_harness','Proof','','',metadata={'behavior_rows':[row]})
   result=build_fixture_probe_stage(stage,[(path,'','def probe(value): return value')],folder,text,'def probe(value): return value')
   return result.response_format['properties']['probes']['properties']['test_probe']
 def test_required_failure_is_first_and_later_successes_remain_allowed(self):
  schema=self.build('Reject None with ValueError.')
  self.assertEqual(schema['properties']['required_rejections']['properties']['ValueError']['items']['properties']['raises']['enum'],['ValueError'])
  self.assertIn('',schema['properties']['additional_probes']['items']['properties']['raises']['enum'])
 def test_each_required_exception_has_its_own_slot(self):
  schema=self.build('Reject bad types with TypeError and invalid values with ValueError.')
  self.assertEqual(set(schema['properties']['required_rejections']['required']),{'TypeError','ValueError'})
  self.assertTrue(all(isinstance(item['items'],dict) for item in schema['properties']['required_rejections']['properties'].values()))
 def test_positive_contract_keeps_ordinary_array_schema(self):
  self.assertIsInstance(self.build('Return the supplied value unchanged.')['items'],dict)
 def test_json_literal_experiment_does_not_receive_incompatible_tuple_schema(self):
  self.assertIsInstance(self.build('Reject None with ValueError.',TECH_CONNECTOR_JSON_LITERAL_PROBES='1')['items'],dict)
