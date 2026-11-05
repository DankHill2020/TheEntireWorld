"""None-rejection evidence respects lexical scope and executed local helpers."""
import unittest
from tech_connector.services.proof_clause_intent_service import missing_none_rejection_proofs


class NoneProofScopeTests(unittest.TestCase):
    def check(self, body):
        source='import unittest\nfrom task import probe as target\nclass Proof(unittest.TestCase):\n    def test_probe(self):\n'+''.join('        '+line+'\n' for line in body.splitlines())
        rows=[{'test_name':'test_probe','requirement_text':'Only None is missing (ValueError).',
               'production_owners':[{'callable_name':'probe'}]}]
        files=[('task.py','','def probe(name, value):\n    return value\n')]
        return missing_none_rejection_proofs(source,rows,files)

    def test_called_nested_helpers_do_not_share_fixture_bindings(self):
        errors=self.check('def rejects_none():\n    value = None\n    with self.assertRaises(ValueError):\n        target("valid", value)\ndef accepts_value():\n    value = 42\n    self.assertEqual(target("valid", value), 42)\nrejects_none()\naccepts_value()')
        self.assertEqual([],errors)

    def test_uncalled_nested_rejection_does_not_count(self):
        errors=self.check('def rejects_none():\n    value = None\n    with self.assertRaises(ValueError):\n        target("valid", value)\nself.assertEqual(target("valid", 42), 42)')
        self.assertTrue(errors)

    def test_later_assignment_cannot_prove_earlier_rejection(self):
        errors=self.check('value = 42\nwith self.assertRaises(ValueError):\n    target("valid", value)\nvalue = None')
        self.assertTrue(errors)

    def test_loop_alias_and_keyword_argument_are_supported(self):
        errors=self.check('values = [0, None]\nfor item in values:\n    if item is None:\n        with self.assertRaises(ValueError):\n            target(name="valid", value=item)')
        self.assertEqual([],errors)

    def test_other_helper_none_variable_does_not_count(self):
        errors=self.check('def unrelated():\n    value = None\n    return value\nvalue = 42\nunrelated()\nwith self.assertRaises(ValueError):\n    target("valid", value)')
        self.assertTrue(errors)
