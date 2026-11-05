"""Explicit rejection contracts cannot pass on success-only observations."""
import unittest
from tech_connector.services.proof_clause_intent_service import required_rejection_exceptions,missing_explicit_rejection_proofs


class RejectionProofCoverageTests(unittest.TestCase):
    def errors(self, body):
        source='import unittest\nfrom task import probe as target\nclass Proof(unittest.TestCase):\n    def test_probe(self):\n'+''.join('        '+line+'\n' for line in body.splitlines())
        rows=[{'test_name':'test_probe','requirement_text':'Reject reachable cycles with ValueError.',
            'production_owners':[{'callable_name':'probe'}]}]
        return missing_explicit_rejection_proofs(source,rows,[('task.py','','def probe(graph, roots): return ()')])

    def test_professional_and_rough_directives_are_recognized_without_exception_data(self):
        for text in ('Reject reachable cycles with ValueError.', 'blank or just spaces should ValueError',
                     'if the trimmed name is already there KeyError, dont overwrite it', 'bad input -> ValueError'):
            self.assertTrue(required_rejection_exceptions(text),text)
        for text in ('Do not raise ValueError for empty input.', 'Return a ValueError as data.', 'Only None is not missing (ValueError).'):
            self.assertEqual([],required_rejection_exceptions(text),text)

    def test_positive_only_and_broad_error_do_not_prove_requested_rejection(self):
        self.assertTrue(self.errors('self.assertEqual(target({}, []), ())'))
        self.assertTrue(self.errors('with self.assertRaises(Exception):\n    target({"a":["a"]}, ["a"])'))

    def test_real_owner_with_exact_exception_is_required(self):
        self.assertEqual([],self.errors('with self.assertRaises(ValueError):\n    target({"a":["a"]}, ["a"])'))
        self.assertEqual([],self.errors('self.assertRaises(ValueError, target, {"a":["a"]}, ["a"])'))
        self.assertTrue(self.errors('with self.assertRaises(ValueError):\n    raise ValueError()'))

    def test_uncalled_local_helper_is_not_evidence(self):
        body='def rejected():\n    with self.assertRaises(ValueError):\n        target({"a":["a"]}, ["a"])\nself.assertEqual(target({}, []), ())'
        self.assertTrue(self.errors(body))
        self.assertEqual([],self.errors(body+'\nrejected()'))
