import unittest
from tech_connector.services.nonmutation_proof_service import repair_nonmutation_proofs

class NonmutationProofTests(unittest.TestCase):
    source = '''from __future__ import annotations
import unittest
class Proof(unittest.TestCase):
 def test_snapshot(self):
  objects = [{'name': 'Cube'}]
  result = owner(objects)
  self.assertEqual(result, ('Cube',))
  self.assertTrue(all(a == b for a,b in zip(result,objects)))
'''
    rows = [{'test_name':'test_snapshot', 'requirement_text':'Do not mutate snapshots'}]

    def run_proof(self, owner):
        source, notes = repair_nonmutation_proofs(self.source, self.rows)
        self.assertTrue(notes)
        namespace = {'owner':owner}
        exec(compile(source, '<proof>', 'exec'), namespace)
        return unittest.TestResult(), namespace['Proof']('test_snapshot')

    def test_different_return_shape_is_accepted(self):
        result, test = self.run_proof(lambda objects: ('Cube',))
        test.run(result)
        self.assertTrue(result.wasSuccessful())

    def test_real_nested_mutation_is_rejected(self):
        def mutate(objects):
            objects[0]['name']='Changed'
            return ('Cube',)
        result, test = self.run_proof(mutate)
        test.run(result)
        self.assertEqual(len(result.failures), 1)

    def test_unbound_and_positive_contracts_are_unchanged(self):
        self.assertEqual(repair_nonmutation_proofs(self.source, []), (self.source, []))
        self.assertEqual(repair_nonmutation_proofs(self.source, [{'test_name':'test_snapshot','requirement_text':'Return names'}]), (self.source, []))

    def test_missing_preservation_assertion_is_added_and_detects_mutation(self):
        original=self.source.replace('  self.assertTrue(all(a == b for a,b in zip(result,objects)))\n','')
        repaired,notes=repair_nonmutation_proofs(original,self.rows)
        self.assertTrue(notes)
        self.assertFalse(repair_nonmutation_proofs(repaired,self.rows)[1])
        def mutate(objects):
            objects[0]['name']='Changed'
            return ('Cube',)
        namespace={'owner':mutate}
        exec(repaired,namespace)
        result=unittest.TestResult()
        namespace['Proof']('test_snapshot').run(result)
        self.assertEqual(len(result.failures),1)

    def test_one_shot_input_is_not_copied_or_consumed_by_snapshot_repair(self):
        original=self.source.replace("objects = [{'name': 'Cube'}]", "objects = iter([{'name': 'Cube'}])")
        self.assertEqual((original, []), repair_nonmutation_proofs(original, self.rows))

    def test_unknown_fixture_factory_is_not_assumed_reusable(self):
        original=self.source.replace("objects = [{'name': 'Cube'}]", "objects = fixture_factory()")
        self.assertEqual((original, []), repair_nonmutation_proofs(original, self.rows))
