import unittest
from tech_connector.services.proof_fixture_precondition_service import rejection_fixture_conflicts


class ProofFixturePreconditionTests(unittest.TestCase):
    def test_proven_competing_invalid_fixture_is_rejected(self):
        source="from owner import write\nclass Proof:\n def test_duplicate(self):\n  value=None\n  with self.assertRaises(KeyError):\n   write({},'existing',value)\n"
        files=[('owner.py','','def write(results,name,value):\n return results\n')]
        errors=rejection_fixture_conflicts(source,files,'Reject value=None with ValueError. Reject duplicate names with KeyError.')
        self.assertEqual(1,len(errors));self.assertIn('Keep value non-None',errors[0])
    def test_valid_and_explicitly_none_rejection_are_not_changed(self):
        files=[('owner.py','','def write(results,name,value):\n return results\n')]
        for expected,value in [('ValueError','None'),('KeyError','0')]:
            source=f'class Proof:\n def test_rejection(self):\n  with self.assertRaises({expected}):\n   write({{}},"x",{value})\n'
            self.assertEqual([],rejection_fixture_conflicts(source,files,'Reject value=None with ValueError'))
    def test_no_inferred_rule_or_ambiguous_owner(self):
        source='class Proof:\n def test_rejection(self):\n  with self.assertRaises(KeyError):\n   write({},"x",None)\n'
        files=[('owner.py','','def write(results,name,value):\n return results\n')]
        self.assertEqual([],rejection_fixture_conflicts(source,files,'Validate input'))
        self.assertEqual([],rejection_fixture_conflicts(source,files+[('other.py','','def other():\n return None\n')],'Reject value=None with ValueError'))
