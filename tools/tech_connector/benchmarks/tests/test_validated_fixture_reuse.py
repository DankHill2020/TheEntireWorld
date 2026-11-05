import json,unittest
from tech_connector.services.validated_fixture_reuse_service import declaration_argument_choices as choices
from tech_connector.services.fixture_probe_proof_service import scaffold_fixture_probes
class ValidatedFixtureReuseTests(unittest.TestCase):
 clause='In state.py implement probe(state, key, amount): state maps names to nonnegative integer counts and amount is an integer'
 example={'state':"{'kept':2}",'key':"'kept'",'amount':'1'}
 def test_declaration_can_reuse_an_admitted_model_input_without_modifying_it(self):
  before=dict(self.example);actual=choices([self.clause],list(self.example),[self.example])
  self.assertEqual([self.example],actual);self.assertIsNot(self.example,actual[0]);self.assertEqual(before,self.example)
 def test_behavior_boundary_and_ordering_clauses_keep_independent_setup(self):
  for clause in ('In state.py implement probe(state,key,amount): return a new dictionary','In state.py implement probe(state,key,amount): inputs are integers excluding bool','In state.py implement probe(state,key,amount): inputs are signed integers','In state.py implement probe(state,key,amount): state is an ordered iterable'):
   self.assertEqual([],choices([clause],list(self.example),[self.example]))
 def test_incomplete_or_nonliteral_inputs_are_not_reused(self):
  self.assertEqual([],choices([self.clause],list(self.example),[{'amount':'1'}]))
  self.assertEqual([],choices([self.clause],list(self.example),[{**self.example,'state':'fetch_state()'}]))
 def test_multiple_clauses_cannot_be_collapsed_into_declaration_reuse(self):
  self.assertEqual([],choices([self.clause,'Reject invalid amount.'],list(self.example),[self.example]))
 def test_scaffold_rejects_mixed_or_reinvented_setup(self):
  spec={'test_probe':{'module':'fixture_subject','owner':'probe','test_name':'test_probe','reference_source':'def probe(state,key,amount):return state','parameters':list(self.example),'positional_only':[],'exceptions':[],'collaborator_bindings':[],'reference_validated_argument_choices':[self.example]}}
  row={'arguments':{**self.example,'state':'{}'},'raises':'','unchanged':[],'fresh_from':[],'same_as':[],'observe_helper':False}
  rendered=scaffold_fixture_probes(json.dumps({'probes':{'test_probe':[row]}}),spec)
  self.assertIn('complete reference-validated argument set',rendered)
 def test_reuse_follows_selected_protocol_not_global_json_preference(self):
  import os,tempfile
  from pathlib import Path
  from unittest.mock import patch
  from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
  from tech_connector.services.fixture_probe_proof_service import build_fixture_probe_stage
  with tempfile.TemporaryDirectory() as root:
   path=str(Path(root)/'task.py');row={'test_name':'test_probe','behavior_id':'R1_B01','requirement_id':'R1','requirement_text':self.clause,'production_owners':[{'path':path,'callable_name':'probe'}]}
   stage=ProjectEditPromptStage(key='ephemeral_behavior_harness',label='Proof',system_prompt='',user_prompt='',metadata={'behavior_rows':[row]})
   with patch.dict(os.environ,{'TECH_CONNECTOR_REUSE_DECLARATION_FIXTURES':'1','TECH_CONNECTOR_JSON_LITERAL_PROBES':'1','TECH_CONNECTOR_TYPED_JSON_FIXTURES':'1'}):
    result=build_fixture_probe_stage(stage,[(path,'','def probe(state,key,amount):return state')],root,self.clause,'def probe(state,key,amount):return state',verified_examples={'task.probe':[self.example]})
   self.assertEqual([self.example],result.metadata['fixture_probe_proofs']['test_probe']['reference_validated_argument_choices']);self.assertEqual('python_literals',result.metadata['fixture_transport'])
