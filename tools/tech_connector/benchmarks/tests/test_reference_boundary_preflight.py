import unittest
from tech_connector.services.reference_boundary_preflight_service import preflight_reference_bound_harness
from tech_connector.services.executable_reference_service import reference_fixture_source
FILES=[('task.py','def publish(value):\n    return value\n','def publish(value):\n    raise RuntimeError("PRODUCTION_EXECUTED")\n')]
REFERENCE='def publish(value):\n    return value\n'

def proof(expected):
    return f'import unittest\nfrom task import publish as call_owner\nclass Checks(unittest.TestCase):\n    def test_result(self):\n        self.assertEqual(call_owner(2), {expected})\n'

class ReferenceBoundaryTests(unittest.TestCase):
    def test_missing_loader_is_restored_for_reference_only_check(self):
        source=proof(2)
        self.assertEqual([],preflight_reference_bound_harness(source,FILES,REFERENCE))
        self.assertNotIn('_tc_model_reference',source)

    def test_wrong_repaired_assertion_is_rejected_without_production(self):
        errors=preflight_reference_bound_harness(proof(3),FILES,REFERENCE)
        self.assertTrue(errors)
        self.assertNotIn('PRODUCTION_EXECUTED',' '.join(errors))

    def test_current_reference_replaces_stale_loader(self):
        old='def publish(value):\n    return 7\n'
        source='import unittest\n'+reference_fixture_source(old)+proof(7)
        self.assertTrue(preflight_reference_bound_harness(source,FILES,REFERENCE))

    def test_future_imports_remain_at_the_start(self):
        self.assertEqual([],preflight_reference_bound_harness('from __future__ import annotations\n'+proof(2),FILES,REFERENCE))

    def test_mocked_delegation_does_not_hide_bad_independent_test(self):
        source=proof(3).replace('import unittest','import unittest\nfrom unittest.mock import patch')
        source+='    def test_delegation(self):\n        with patch("task.helper"):\n            self.assertTrue(True)\n'
        self.assertTrue(preflight_reference_bound_harness(source,FILES,REFERENCE))

    def test_patch_only_harness_is_left_to_existing_checks(self):
        source='import unittest\nfrom unittest.mock import patch\nfrom task import publish as call_owner\nclass Checks(unittest.TestCase):\n    def test_delegate(self):\n        with patch("task.helper"):\n            self.assertEqual(call_owner(2),2)\n'
        self.assertEqual([],preflight_reference_bound_harness(source,FILES,REFERENCE))

    def test_direct_import_without_alias_is_checked(self):
        source=proof(3).replace('from task import publish as call_owner','from task import publish').replace('call_owner(2)','publish(2)')
        self.assertTrue(preflight_reference_bound_harness(source,FILES,REFERENCE))
