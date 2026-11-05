"""Clarifications preserve explicit sentinel rules without inventing exceptions."""
import unittest
from tech_connector.services.prompt_clause_semantics_service import explicit_none_rejection_clarifications

class PromptClauseSemanticsTests(unittest.TestCase):
    def test_formal_and_rough_rejections_keep_the_exception_name(self):
        for text in ('only None is missing (ValueError)', 'Only None counts as invalid and raises TypeError'):
            result=explicit_none_rejection_clarifications([text])
            self.assertEqual(1,len(result))
            self.assertIn('None must raise',result[0])
            self.assertIn('Any annotation does not override',result[0])
            self.assertIn('ValueError' if 'ValueError' in text else 'TypeError',result[0])

    def test_allowed_or_negated_none_gets_no_rejection(self):
        for text in ('None is allowed, including falsey values.', 'Only None is not missing (ValueError).',
                     'Only None is missing.', 'Raise ValueError for blank names; None values are allowed.'):
            self.assertEqual([],explicit_none_rejection_clarifications([text]),text)

    def test_original_text_and_duplicate_rules_are_preserved(self):
        clauses=['0 is allowed; only None is missing (ValueError).']
        original=list(clauses)
        self.assertEqual(1,len(explicit_none_rejection_clarifications(clauses*2)))
        self.assertEqual(original,clauses)

    def test_direct_professional_rejection_is_recognized_but_quoted_or_negated_is_not(self):
        for text in ('Reject None with ValueError.', 'Reject payload=None with TypeError.',
                     'Use a fresh mapping; Reject None by raising ValueError.'):
            self.assertEqual(1,len(explicit_none_rejection_clarifications([text])),text)
        for text in ("Do not reject None with ValueError.", "Return the string 'Reject None with ValueError'.",
                     "Never say only None is missing (ValueError).", "Reject blank names with ValueError; None is allowed."):
            self.assertEqual([],explicit_none_rejection_clarifications([text]),text)
