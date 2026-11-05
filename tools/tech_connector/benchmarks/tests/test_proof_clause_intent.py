import unittest
from tech_connector.services.proof_clause_intent_service import clause_proof_focus

class ProofClauseIntentTests(unittest.TestCase):
    def test_formal_and_rough_rejections_share_authorized_intent(self):
        for text in ('Reject existing names with KeyError.', 'if the trimmed name is already there KeyError, dont overwrite it', 'blank or just spaces should ValueError'):
            focus=clause_proof_focus(text)
            self.assertIn('assertRaises',focus)
            self.assertIn('keep every other input valid',focus)
    def test_exception_values_and_negated_raises_remain_positive(self):
        for text in ('Return a KeyError as data.', 'Never raise ValueError on a valid empty input.', 'The ValueError class is available.', 'Validate inputs.'):
            self.assertEqual('',clause_proof_focus(text))
    def test_informal_ownership_gets_snapshot_not_domain_oracle(self):
        focus=clause_proof_focus('give me a NEW dict with that name + value, leave the old map and value alone')
        self.assertIn('snapshot',focus);self.assertIn('distinct identity',focus)

    def test_only_none_clause_keeps_both_positive_and_rejection_coverage(self):
        focus=clause_proof_focus('False and 0 are legit, only None is missing (ValueError).')
        self.assertIn('accepted and rejected',focus)
        self.assertIn('assertRaises(ValueError)',focus)
        self.assertIn('allowed falsey',focus)
