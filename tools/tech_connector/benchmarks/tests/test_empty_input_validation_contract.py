import unittest
from tech_connector.services.empty_input_validation_service import empty_input_validation_contract as contract
from tech_connector.services.reference_interface_service import inherited_scalar_validation_requirements as inherit
class EmptyInputValidationTests(unittest.TestCase):
 def test_untyped_scalar_validation_is_retained(self):
  result=contract('Validate rate even when records is empty',['records','rate'],'Reject nonpositive rate with ValueError. Return results.')
  self.assertEqual(['rate'],result['scalars']);self.assertEqual(['records'],result['containers']);self.assertEqual(['Reject nonpositive rate with ValueError.'],result['rejection_clauses'])
 def test_unrelated_rejection_is_not_inherited(self):
  result=contract('Validate rate even when records is empty',['records','rate'],'Reject negative count with ValueError.')
  self.assertEqual([],result['rejection_clauses'])
 def test_empty_result_without_validation_has_no_scalar_rule(self):
  self.assertEqual([],contract('Return empty records',['records','rate'],'Reject rate with ValueError.')['scalars'])
 def test_shared_positive_bound_inherits_explicit_exception(self):
  result=inherit(['Validate rate even when records is empty'],[{'signature':'convert(value, rate)','requirements':['reject nonpositive rate with ValueError']}],{'records','rate'})
  self.assertEqual(1,len(result));self.assertIn('nonpositive rate',result[0])
 def test_promised_type_does_not_invent_rejection(self):
  self.assertEqual([],inherit(['Validate rate even when records is empty'],[{'signature':'convert(value, rate)','requirements':['rate is a positive integer']}],{'records','rate'}))

 def test_probe_rejects_nonempty_only_witness_and_executes_empty_witness(self):
  import json
  from tech_connector.benchmarks.tests.test_fixture_probe_proofs import FixtureProbeProofTests
  from tech_connector.services.fixture_probe_proof_service import scaffold_fixture_probes
  helper=FixtureProbeProofTests()
  reference='def probe(records, rate):\n if rate<=0:raise ValueError()\n return tuple(records)\n'
  specs=helper.specification(('records','rate'),reference)
  specs['test_probe'].update(required_rejections=['ValueError'],require_empty_rejection=True,empty_validation_parameters=['records'])
  source=scaffold_fixture_probes(json.dumps({'probes':{'test_probe':[helper.probe({'records':'[1]','rate':'0'},raises='ValueError')]}}),specs)
  self.assertIn('containers empty',source)
  source=scaffold_fixture_probes(json.dumps({'probes':{'test_probe':[helper.probe({'records':'[]','rate':'0'},raises='ValueError')]}}),specs)
  def broken(records,rate):
   if not records:return ()
   if rate<=0:raise ValueError()
   return tuple(records)
  self.assertFalse(helper.execute(source,broken).wasSuccessful())
  scope={};exec(reference,scope);self.assertTrue(helper.execute(source,scope['probe']).wasSuccessful())

 def test_stage_retains_empty_rejection_with_object_annotations(self):
  import json
  from pathlib import Path
  from tech_connector.services.fixture_probe_proof_service import build_fixture_probe_stage
  from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
  root=Path('fixture_project').resolve();path=str(root/'task.py')
  clause='Validate rate even when records is empty'
  stage=ProjectEditPromptStage(key='test',label='test',system_prompt='',user_prompt='',metadata={'behavior_rows':[{'test_name':'test_empty','behavior_id':'R1_B01','requirement_id':'R1','requirement_text':clause,'production_owners':[{'path':path,'callable_name':'probe'}]}]})
  source='def probe(records: object, rate: object): return ()'
  built=build_fixture_probe_stage(stage,[(path,source,source)],str(root),'Reject nonpositive rate with ValueError. '+clause,'def probe(records,rate):\n if rate<=0:raise ValueError()\n return tuple(records)')
  self.assertIsNotNone(built)
  spec=built.metadata['fixture_probe_proofs']['test_empty']
  self.assertTrue(spec['require_empty_rejection']);self.assertEqual(['ValueError'],spec['required_rejections']);self.assertEqual(['records'],spec['empty_validation_parameters'])

 def test_positive_scalar_inheritance_does_not_invent_bool_exclusion(self):
  import ast
  from tech_connector.services.reference_contract_guard_service import reference_contract_guard_errors as guard
  source='def probe(records,rate):\n if rate<=0:raise ValueError()\n return tuple(records)'
  clauses=['Before iterating, validate `rate` even on empty inputs using its original shared parameter contract: reject nonpositive rate with ValueError']
  self.assertFalse(any('bool exclusion' in error for error in guard(ast.parse(source).body[0],clauses)))
 def test_actual_inherited_bool_exclusion_still_requires_empty_guard(self):
  import ast
  from tech_connector.services.reference_contract_guard_service import reference_contract_guard_errors as guard
  clauses=['Before iterating, validate `rate` even on empty inputs using its original shared parameter contract: integers excluding bool, otherwise raise ValueError']
  source='def probe(records,rate):\n return tuple(records)'
  self.assertTrue(any('bool exclusion' in error for error in guard(ast.parse(source).body[0],clauses)))

 def test_typed_transport_requires_first_rejection_but_keeps_positive_followups(self):
  import os
  from pathlib import Path
  from unittest.mock import patch
  from tech_connector.services.fixture_probe_proof_service import build_fixture_probe_stage
  from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
  root=Path('fixture_project').resolve();path=str(root/'task.py');clause='Validate rate even when records is empty'
  stage=ProjectEditPromptStage(key='test',label='test',system_prompt='',user_prompt='',metadata={'behavior_rows':[{'test_name':'test_empty','behavior_id':'R1_B01','requirement_id':'R1','requirement_text':clause,'production_owners':[{'path':path,'callable_name':'probe'}]}]})
  source='def probe(records: object, rate: object): return ()'
  with patch.dict(os.environ,{'TECH_CONNECTOR_JSON_LITERAL_PROBES':'1','TECH_CONNECTOR_TYPED_JSON_FIXTURES':'1'}):
   built=build_fixture_probe_stage(stage,[(path,source,source)],str(root),'rate is a positive integer. Reject nonpositive rate with ValueError. '+clause,'def probe(records,rate):\n if rate<=0:raise ValueError()\n return tuple(records)')
  array=built.response_format['properties']['probes']['properties']['test_empty']
  self.assertEqual(['ValueError'],array['items'][0]['properties']['raises']['enum'])
  self.assertIn('',array['additionalItems']['properties']['raises']['enum'])
  self.assertEqual({'type':'integer','maximum':0},array['items'][0]['properties']['arguments']['properties']['rate'])
  self.assertEqual({'type':'integer'},array['additionalItems']['properties']['arguments']['properties']['rate'])
