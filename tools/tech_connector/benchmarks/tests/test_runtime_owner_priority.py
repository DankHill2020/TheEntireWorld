import unittest
from tech_connector.services.runtime_owner_priority_service import prioritize_named_runtime_owner as rank
class RuntimeOwnerPriorityTests(unittest.TestCase):
 def test_wrapper_diagnostic_is_not_overwritten_by_helper_order(self):
  owners=[{'symbol':'normalize','path':'a.py'},{'symbol':'assemble','path':'b.py'}]
  result=rank(owners,[{'symbol':'GeneratedProof.test_assemble_004'}])
  self.assertEqual(['assemble','normalize'],[x['symbol'] for x in result]);self.assertEqual('normalize',owners[0]['symbol'])
 def test_ambiguous_diagnostic_retains_all_original_candidates(self):
  owners=[{'symbol':'a'},{'symbol':'b'}];self.assertEqual(owners,rank(owners,[{'symbol':'test_a_b_1'}]))
 def test_unknown_diagnostic_does_not_invent_a_target(self):
  owners=[{'symbol':'existing'}];self.assertEqual(owners,rank(owners,[{'symbol':'test_missing_1'}]))
 def test_shared_names_are_not_guessed_between_files(self):
  owners=[{'symbol':'run','path':'a.py'},{'symbol':'run','path':'b.py'}];self.assertEqual(owners,rank(owners,[{'symbol':'test_run_1'}]))

 def test_multiple_failed_wrappers_still_precede_unmatched_utility(self):
  owners=[{'symbol':'utility'},{'symbol':'convert_batch'},{'symbol':'package_batch'}]
  result=rank(owners,[{'symbol':'test_convert_batch_1'},{'symbol':'test_package_batch_1'}])
  self.assertEqual(['convert_batch','package_batch','utility'],[x['symbol'] for x in result])

 def test_old_documentation_edit_cannot_lock_new_wrapper_runtime_failure(self):
  from tech_connector.services.runtime_owner_priority_service import choose_audited_runtime_targets as choose
  owners=[{'symbol':'utility','path':'a.py'},{'symbol':'convert_batch','path':'b.py'},{'symbol':'package_batch','path':'c.py'}]
  targets=choose(owners,[{'symbol':'test_convert_batch_1'},{'symbol':'test_package_batch_1'}],('a.py','utility'))
  self.assertEqual(['convert_batch','package_batch','utility'],[x['symbol'] for x in targets])
 def test_current_changed_owner_evidence_is_retained_when_named(self):
  from tech_connector.services.runtime_owner_priority_service import choose_audited_runtime_targets as choose
  owners=[{'symbol':'utility','path':'a.py'},{'symbol':'wrapper','path':'b.py'}]
  self.assertEqual([owners[1]],choose(owners,[{'symbol':'test_wrapper_1'}],('b.py','wrapper')))
