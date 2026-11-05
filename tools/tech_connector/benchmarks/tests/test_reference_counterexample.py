import ast,json,os,unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.executable_reference_service import reference_fixture_source
from tech_connector.services.reference_counterexample_service import build_counterexample_review,build_counterexample_regeneration,apply_counterexample_verdict,replace_embedded_reference
from tech_connector.services.reference_counterexample_workflow_service import try_reference_counterexample_repair

BEFORE='def f(value):\n    return value\n'
AFTER='def f(value):\n    if value < 0: raise ValueError()\n    return value\n'
FILES=[('subject_mod.py','','def f(value):\n    return "CANDIDATE_SECRET"\n')]
REQUIREMENTS=['Return the supplied value.','Reject negative values with ValueError.']
def verdict(source=AFTER):return json.dumps({'decision':'reference','reason':'The oracle fails to reject the stated negative inputs.','edits':[{'old':BEFORE,'new':source}]})
def proof(name,body):
 return ('import unittest\nfrom copy import deepcopy\nfrom subject_mod import f as invoke\n'+reference_fixture_source(BEFORE)+'\n__TECH_CONNECTOR_BEHAVIOR_BINDINGS__ = '+repr({name:['R2_B01' if name=='test_negative' else 'R1_B01']})+'\nclass Proof(unittest.TestCase):\n    def '+name+'(self):\n'+body+'\n')
def row(name):
 clause=REQUIREMENTS[1] if name=='test_negative' else REQUIREMENTS[0]
 return {'test_name':name,'behavior_id':'R2_B01' if name=='test_negative' else 'R1_B01','requirement_id':'R2' if name=='test_negative' else 'R1','requirement_text':clause,'operation':clause,'expected_observations':[clause],'owner_execution':{'callable_name':'f'},'production_owners':[{'path':'subject_mod.py','callable_name':'f'}],'polarity':'rejection' if name=='test_negative' else 'transition'}
class ReferenceCounterexampleTests(unittest.TestCase):
 def workflow(self):
  current=proof('test_negative','        with self.assertRaises(ValueError):\n            invoke(-1)')
  accepted=proof('test_positive','        self.assertEqual(invoke(1), 1)')
  rows=[row('test_negative'),row('test_positive')]
  return SimpleNamespace(batch_errors=['Independent reference fixture preflight: ValueError not raised.'],batch_stage=ProjectEditPromptStage('fixture_probe_preparation','Proof','','',metadata={'fixture_probe_proofs':{'test_negative':{'owner':'f','reference_source':BEFORE}}}),implementation_plan={'chunks':[{'kind':'function','owner':'f','requirements':[{'text':text} for text in REQUIREMENTS]}]},independent_reference_source=BEFORE,prompt='Return the supplied value and reject negative values with ValueError.',batch_authoring_body='{"probes":{"test_negative":[{"arguments":{"value":"-1"},"raises":"ValueError"}]}}',generated_files=deepcopy(FILES),settings={},timeout=10,timings=[],batch_source=current,batch_response=current,batch=[rows[0]],accepted_harness_sources=[accepted],runtime_behavior_rows=rows,root='.',status_callback=None)
 def test_review_never_receives_production_source(self):
  stage=build_counterexample_review(BEFORE,'f',REQUIREMENTS,'Original request','selected fixture',['reference-only error'])
  self.assertNotIn('CANDIDATE_SECRET',stage.user_prompt);self.assertTrue(stage.metadata['candidate_outputs_excluded'])
 def test_owner_edit_preserves_sibling_and_signature(self):
  source=BEFORE+'\ndef sibling(x):\n    return x*2\n'
  fixed,decision,reason,errors=apply_counterexample_verdict(verdict(),source,'f',FILES,REQUIREMENTS)
  self.assertEqual(errors,[]);self.assertEqual(decision,'reference')
  get=lambda text:ast.dump(next(n for n in ast.parse(text).body if isinstance(n,ast.FunctionDef) and n.name=='sibling'))
  self.assertEqual(get(source),get(fixed))
  bad=AFTER.replace('f(value)','f(value, extra=None)')
  self.assertTrue(apply_counterexample_verdict(verdict(bad),BEFORE,'f',FILES,REQUIREMENTS)[3])
 def test_fixture_verdict_cannot_smuggle_an_oracle_edit(self):
  response=json.dumps({'decision':'fixture','reason':'Bad inputs','edits':[{'old':'value','new':'999'}]})
  fixed,decision,reason,errors=apply_counterexample_verdict(response,BEFORE,'f',FILES,REQUIREMENTS)
  self.assertEqual(fixed,BEFORE);self.assertTrue(errors)
 def test_embed_replacement_does_not_change_assertions_or_input_data(self):
  old=proof('test_negative','        with self.assertRaises(ValueError):\n            invoke(-1)')
  new=replace_embedded_reference(old,BEFORE,AFTER)
  method=lambda text:ast.dump(next(n for n in ast.walk(ast.parse(text)) if isinstance(n,ast.FunctionDef) and n.name=='test_negative'))
  self.assertEqual(method(old),method(new));self.assertIn('if value < 0',new)
 def test_success_rechecks_current_and_previously_accepted_proofs(self):
  workflow=self.workflow();files=deepcopy(workflow.generated_files);calls=[]
  def query(stage,**kwargs):calls.append(stage);return verdict(),{'elapsed_ms':1}
  with patch.dict(os.environ,{'TECH_CONNECTOR_REFERENCE_COUNTEREXAMPLE_REPAIR':'1'}):
   self.assertTrue(try_reference_counterexample_repair(workflow,query,'local'),workflow.batch_errors)
   workflow.batch_errors=['Independent reference fixture preflight: later mismatch.']
   self.assertFalse(try_reference_counterexample_repair(workflow,query,'local'))
  self.assertEqual(len(calls),1);self.assertEqual(workflow.generated_files,files)
  self.assertIn('value < 0',workflow.independent_reference_source);self.assertEqual(workflow.timings[0]['accepted_proofs_revalidated'],1)
 def test_proposal_breaking_a_verified_positive_proof_is_rejected_atomically(self):
  workflow=self.workflow();source=workflow.independent_reference_source;accepted=list(workflow.accepted_harness_sources)
  with patch.dict(os.environ,{'TECH_CONNECTOR_REFERENCE_COUNTEREXAMPLE_REPAIR':'1'}):
   self.assertFalse(try_reference_counterexample_repair(workflow,lambda stage,**kwargs:(verdict('def f(value):\n    raise ValueError()\n'),{'elapsed_ms':1}),'local'))
  self.assertEqual(workflow.independent_reference_source,source);self.assertEqual(workflow.accepted_harness_sources,accepted)
 def test_default_mode_adds_no_adjudication_calls(self):
  workflow=self.workflow()
  with patch.dict(os.environ,{'TECH_CONNECTOR_REFERENCE_COUNTEREXAMPLE_REPAIR':'0'}):
   self.assertFalse(try_reference_counterexample_repair(workflow,lambda *args,**kwargs:self.fail('Unexpected model call'),'local'))

class IndependentRegenerationTests(unittest.TestCase):
 def test_repair_includes_independent_reference_and_retains_signature(self):
  stage=build_counterexample_regeneration('def f(value: int = 2):\n    return "FAULTY_ALGORITHM"\n','f',REQUIREMENTS,'Reject negatives','Missing rejection')
  payload=json.loads(stage.user_prompt)
  self.assertEqual(payload['public_signature'],'f(value: int=2)')
  self.assertIn('FAULTY_ALGORITHM',stage.user_prompt);self.assertNotIn('CANDIDATE_SECRET',stage.user_prompt)
  self.assertNotIn('Correct the fixture',stage.user_prompt)
 def test_complete_reference_response_is_validated(self):
  response=json.dumps({'decision':'reference_implementation','reason':'Missing required rejection','source':AFTER})
  fixed,decision,reason,errors=apply_counterexample_verdict(response,BEFORE,'f',FILES,REQUIREMENTS)
  self.assertEqual(errors,[]);self.assertEqual(decision,'reference');self.assertIn('raise ValueError',fixed)
 def test_non_reference_response_cannot_change_algorithm(self):
  response=json.dumps({'decision':'test_input_or_assertion','reason':'Bad fixture','source':AFTER})
  fixed,decision,reason,errors=apply_counterexample_verdict(response,BEFORE,'f',FILES,REQUIREMENTS)
  self.assertEqual(fixed,BEFORE);self.assertTrue(errors)

class NativeRegenerationWorkflowTests(unittest.TestCase):
 def test_native_source_regeneration_preserves_existing_proofs(self):
  workflow=ReferenceCounterexampleTests().workflow();stages=[]
  def query(stage,**kwargs):
   stages.append(stage)
   self.assertTrue(stage.metadata['native_reference_source'])
   self.assertIsNone(stage.response_format)
   self.assertNotIn('CANDIDATE_SECRET',stage.user_prompt)
   return AFTER,{'stage':stage.key,'elapsed_ms':1}
  with patch.dict(os.environ,{'TECH_CONNECTOR_REFERENCE_COUNTEREXAMPLE_REPAIR':'1'}):
   self.assertTrue(try_reference_counterexample_repair(workflow,query,'local'),workflow.batch_errors)
  self.assertEqual(len(stages),1);self.assertEqual(workflow.batch_errors,[])

class NoOpReferenceRepairTests(unittest.TestCase):
 def test_docstring_only_repair_is_rejected_without_changing_reference(self):
  changed='def f(value):\n    "Reject negative inputs."\n    return value\n'
  response=json.dumps({'decision':'reference_implementation','reason':'Missing rejection','source':changed})
  fixed,decision,reason,errors=apply_counterexample_verdict(response,BEFORE,'f',FILES,REQUIREMENTS)
  self.assertEqual(fixed,BEFORE)
  self.assertTrue(any('no executable body change' in error for error in errors))

class SnippetReferenceRepairTests(unittest.TestCase):
 def test_snippet_protocol_keeps_atomic_proof_validation(self):
  workflow=ReferenceCounterexampleTests().workflow();seen=[]
  def query(stage,**kwargs):
   seen.append(stage)
   self.assertIn('edits',stage.response_format['properties'])
   return json.dumps({'edits':[{'old':BEFORE,'new':AFTER}]}),{'stage':stage.key}
  with patch.dict(os.environ,{'TECH_CONNECTOR_REFERENCE_COUNTEREXAMPLE_REPAIR':'1','TECH_CONNECTOR_REFERENCE_SNIPPET_REPAIR':'1'}):
   self.assertTrue(try_reference_counterexample_repair(workflow,query,'local'),workflow.batch_errors)
  self.assertEqual(len(seen),1);self.assertEqual(workflow.batch_errors,[])
