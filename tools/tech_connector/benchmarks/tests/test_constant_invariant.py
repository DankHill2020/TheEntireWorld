"""Immutable preservation is source evidence, not an invented function call."""
import unittest
from tech_connector.services.constant_invariant_service import constant_invariant_status
from tech_connector.services.implementation_plan_quality_part_04 import validate_generated_files_against_implementation_plan


class ConstantInvariantTests(unittest.TestCase):
    def test_literal_is_proven_but_changes_and_later_writes_are_rejected(self):
        original = 'LIMIT = 100\ndef run():\n    return LIMIT\n'
        request = 'Keep LIMIT unchanged'
        self.assertEqual(constant_invariant_status(request,[('task.py',original,original)]),'proven')
        changed = original.replace('100','101')
        files = [('task.py',original,changed)]
        self.assertEqual(constant_invariant_status(request,files),'changed')
        plan = {'chunks':[{'requirements':[{'text':request}]}]}
        self.assertTrue(any('constant preservation' in error
                            for error in validate_generated_files_against_implementation_plan(plan,files)))
        later = original + '\ndef modify():\n    global LIMIT\n    LIMIT = 0\n'
        self.assertEqual(constant_invariant_status(request,[('task.py',original,later)]),'changed')

    def test_runtime_inputs_and_mutable_constants_do_not_claim_static_proof(self):
        self.assertEqual(constant_invariant_status('Keep inputs unchanged',[('task.py','inputs = 3','inputs = 3')]),'unavailable')
        self.assertEqual(constant_invariant_status('Keep ITEMS unchanged',[('task.py','ITEMS = []','ITEMS = []')]),'unavailable')


if __name__ == '__main__': unittest.main()
