"""Fixture mistakes must never be attributed to candidate code."""
import unittest
from tech_connector.services.executable_reference_service import reference_fixture_source
from tech_connector.services.reference_fixture_preflight_service import reference_fixture_preflight
from tech_connector.services.proof_clause_intent_service import missing_none_rejection_proofs

class ReferenceFixturePreflightTests(unittest.TestCase):
    files=[('task.py','','def probe(value):\n    raise RuntimeError("CANDIDATE_MUST_NOT_RUN")\n')]
    def module(self,body):
        reference='def probe(value):\n    if value is None or value < 0: raise ValueError("negative or absent")\n    return value\n'
        return 'import unittest\nfrom copy import deepcopy\nfrom task import probe as target\n'+reference_fixture_source(reference)+'\nclass Proof(unittest.TestCase):\n    def test_value(self):\n'+'\n'.join('        '+line for line in body.splitlines())+'\n'
    def test_valid_fixtures_use_only_reference_bindings(self):
        source=self.module('self.assertEqual(target(1),1)\nwith self.assertRaises(ValueError):\n    target(-1)')
        self.assertEqual([],reference_fixture_preflight(source,self.files))
    def test_invalid_exception_fixture_is_rejected_without_candidate_execution(self):
        errors=reference_fixture_preflight(self.module('with self.assertRaises(ValueError):\n    target(0)'),self.files)
        self.assertTrue(errors);self.assertIn('ValueError not raised',errors[0])
        self.assertNotIn('CANDIDATE_MUST_NOT_RUN',errors[0])
    def test_wrong_model_oracle_is_not_rewritten_or_accepted(self):
        source=self.module('self.assertEqual(target(1),999)')
        self.assertTrue(reference_fixture_preflight(source,self.files))
        self.assertIn('999',source)
    def test_explicit_none_rejection_cannot_disappear_from_a_mixed_clause(self):
        row={'test_name':'test_value','requirement_text':'0 is allowed; only None is missing (ValueError).',
             'production_owners':[{'callable_name':'probe'}]}
        positive=self.module('self.assertEqual(target(0),0)')
        self.assertTrue(missing_none_rejection_proofs(positive,[row],self.files))
        complete=self.module('self.assertEqual(target(0),0)\nwith self.assertRaises(ValueError):\n    target(None)')
        self.assertEqual([],missing_none_rejection_proofs(complete,[row],self.files))
        self.assertEqual([],reference_fixture_preflight(complete,self.files))
    def test_nonrejection_clause_does_not_gain_an_assertion(self):
        row={'test_name':'test_value','requirement_text':'None is allowed.', 'production_owners':[{'callable_name':'probe'}]}
        source=self.module('self.assertIsNone(target(None))')
        self.assertEqual([],missing_none_rejection_proofs(source,[row],self.files))
