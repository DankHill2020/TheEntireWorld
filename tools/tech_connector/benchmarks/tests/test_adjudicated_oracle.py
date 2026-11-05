import ast,json,unittest,importlib.util
from pathlib import Path
from copy import deepcopy
import tech_connector.benchmarks.tests.test_reference_counterexample as fixtures
from tech_connector.services import adjudicated_reference_repair_service as module
class AdjudicatedOracleTests(unittest.TestCase):
 def workflow(self):
  workflow=fixtures.ReferenceCounterexampleTests().workflow();workflow.pending_harness_batches=[];workflow.verified_fixture_examples={'subject_mod.f':[{'value':'-1'},{'value':'1'}]};return workflow
 def query(self,source=fixtures.AFTER,old_fixture_decision='test_input_or_assertion',first_decision='reference_implementation'):
  def call(stage,**kwargs):
   self.assertNotIn('CANDIDATE_SECRET',stage.user_prompt)
   if stage.key=='independent_reference_counterexample':
    payload=json.loads(stage.user_prompt);is_old='def test_' in str(payload['model_selected_fixtures'])
    return json.dumps({'decision':old_fixture_decision if is_old else first_decision,'reason':'Original negative-input rejection defines the valid-input domain.'}),{'elapsed_ms':1}
   return source,{'elapsed_ms':1}
  return call
 def test_valid_old_proofs_remain_verified_and_production_is_unchanged(self):
  workflow=self.workflow();before=deepcopy(workflow.generated_files)
  self.assertTrue(module.try_adjudicated_reference_repair(workflow,self.query(),'local'),workflow.batch_errors)
  self.assertEqual(workflow.generated_files,before);self.assertEqual(len(workflow.accepted_harness_sources),1);self.assertEqual(workflow.pending_harness_batches,[]);self.assertEqual(workflow.verified_fixture_examples,{'subject_mod.f':[{'value':'1'}]})
 def test_only_adjudicated_invalid_fixture_is_requeued_with_same_obligation(self):
  workflow=self.workflow();workflow.accepted_harness_sources=[fixtures.proof('test_positive','        self.assertEqual(invoke(-1), -1)')];rows=deepcopy(workflow.runtime_behavior_rows)
  self.assertTrue(module.try_adjudicated_reference_repair(workflow,self.query(),'local'),workflow.batch_errors)
  self.assertEqual(workflow.runtime_behavior_rows,rows);self.assertFalse(workflow.accepted_harness_sources);self.assertEqual(workflow.pending_harness_batches,[[rows[1]]]);self.assertEqual(workflow.pending_harness_batches[0][0]['behavior_id'],'R1_B01')
 def test_proposal_breaking_a_valid_old_proof_is_rejected_atomically(self):
  workflow=self.workflow();before=workflow.independent_reference_source;accepted=list(workflow.accepted_harness_sources)
  bad='def f(value):\n raise ValueError()\n'
  self.assertFalse(module.try_adjudicated_reference_repair(workflow,self.query(bad,old_fixture_decision='reference_implementation'),'local'))
  self.assertEqual(workflow.independent_reference_source,before);self.assertEqual(workflow.accepted_harness_sources,accepted);self.assertEqual(workflow.pending_harness_batches,[])
 def test_fixture_verdict_does_not_rewrite_reference(self):
  workflow=self.workflow();before=workflow.independent_reference_source
  self.assertFalse(module.try_adjudicated_reference_repair(workflow,self.query(first_decision='test_input_or_assertion'),'local'))
  self.assertEqual(workflow.independent_reference_source,before);self.assertEqual(len(workflow.timings),1)
 def test_same_dispute_does_not_repeat_model_calls(self):
  workflow=self.workflow();self.assertFalse(module.try_adjudicated_reference_repair(workflow,self.query(first_decision='unresolved'),'local'));workflow.batch_errors=['Independent reference fixture preflight: ValueError not raised.']
  self.assertFalse(module.try_adjudicated_reference_repair(workflow,lambda *a,**kw:self.fail('Repeated audit'),'local'))
 def test_wrapper_requires_explicit_adjudicated_mode(self):
  from unittest.mock import patch
  import os
  from tech_connector.services.reference_counterexample_workflow_service import try_reference_counterexample_repair
  workflow=self.workflow()
  with patch.dict(os.environ,{'TECH_CONNECTOR_REFERENCE_COUNTEREXAMPLE_REPAIR':'1','TECH_CONNECTOR_ADJUDICATED_REFERENCE_REPAIR':'1'}):
   self.assertTrue(try_reference_counterexample_repair(workflow,self.query(),'local'),workflow.batch_errors)
  self.assertEqual(workflow.timings[0]['adjudication_phase'],'disputed_fixture')
if __name__=='__main__':unittest.main()
