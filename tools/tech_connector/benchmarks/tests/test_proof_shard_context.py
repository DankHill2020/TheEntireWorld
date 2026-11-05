import unittest
from contextlib import ExitStack
from unittest.mock import patch
from tech_connector.services.project_edit_workflow_runner_attempt_prepare import _preflight_behavior_capsule,_salvage_behavior_proof_batch
class ProofShardContextTests(unittest.TestCase):
 def run_preflight(self,context=None):
  batch=[{'test_name':'test_default','behavior_id':'R1'}];full=context if context is not None else batch
  with ExitStack() as stack:
   for target in ('tech_connector.services.project_edit_workflow_runner_attempt_prepare._deps._ephemeral_harness_call_graph_errors','tech_connector.services.project_edit_workflow_runner_attempt_prepare._disposable_harness_invalid_imports','tech_connector.services.proof_fixture_precondition_service.rejection_fixture_conflicts','tech_connector.services.reference_fixture_preflight_service.reference_fixture_preflight'):
    stack.enter_context(patch(target,return_value=[]))
   checker=stack.enter_context(patch('tech_connector.services.project_edit_workflow_runner_attempt_prepare._deps._ephemeral_harness_behavior_contract_errors',return_value=[]))
   missing=stack.enter_context(patch('tech_connector.services.proof_clause_intent_service.missing_explicit_rejection_proofs',return_value=[]))
   stack.enter_context(patch('tech_connector.services.proof_clause_intent_service.missing_none_rejection_proofs',return_value=[]))
   errors=_preflight_behavior_capsule('def test_default(self):pass',batch,[],request_prompt='Original request.',context_behavior_rows=context)
  self.assertEqual([],errors)
  self.assertIs(checker.call_args.args[1],full)
  self.assertIs(missing.call_args.args[1],batch)
 def test_full_contract_context_does_not_expand_required_shard_coverage(self):
  self.run_preflight([{'test_name':'test_default','behavior_id':'R1'},{'test_name':'test_reject','behavior_id':'R2'}])
 def test_legacy_call_uses_local_contract_context(self):self.run_preflight()
 def test_salvage_carries_context_to_singleton_preflight(self):
  batch=[{'test_name':'test_default','behavior_id':'R1'}];full=batch+[{'test_name':'test_reject','behavior_id':'R2'}]
  with patch('tech_connector.services.project_edit_workflow_runner_attempt_prepare._deps._parse_ephemeral_behavior_harness',return_value=('def test_default(self):pass',[])),patch('tech_connector.services.project_edit_workflow_runner_attempt_prepare._normalize_disposable_builtin_exception_imports',return_value=('def test_default(self):pass',[])),patch('tech_connector.services.project_edit_workflow_runner_attempt_prepare._preflight_behavior_capsule',return_value=[]) as preflight:
   accepted,retry=_salvage_behavior_proof_batch('source',batch,[],request_prompt='Original request.',project_root='.',context_behavior_rows=full)
  self.assertEqual(1,len(accepted));self.assertEqual([],retry)
  self.assertIs(full,preflight.call_args.kwargs['context_behavior_rows'])
