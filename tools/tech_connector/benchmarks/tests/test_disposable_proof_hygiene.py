import ast,unittest
from tech_connector.services.disposable_proof_hygiene_service import prune_unused_literal_fixtures


class DisposableProofHygieneTests(unittest.TestCase):
    def test_unused_literal_removed_without_touching_call_or_assertions(self):
        source="import unittest\nclass Proof(unittest.TestCase):\n def test_output(self):\n  capacity=10\n  actual=target([1],1)\n  self.assertEqual(actual,('ok',))\n"
        fixed,notes=prune_unused_literal_fixtures(source)
        self.assertEqual(["test_output:capacity"],notes)
        self.assertNotIn("capacity =",fixed)
        self.assertIn("actual = target([1], 1)",fixed)
        self.assertEqual([ast.dump(n) for n in ast.walk(ast.parse(source)) if isinstance(n,ast.Call)],[ast.dump(n) for n in ast.walk(ast.parse(fixed)) if isinstance(n,ast.Call)])
    def test_side_effects_dynamic_locals_and_real_fixtures_remain(self):
        for line in ["unused=target()","unused=1/0","unused=missing.attr","fixture=[1]; self.assertEqual(target(fixture),[1])","unused=10; self.assertIn('unused',locals())"]:
            source="class Proof:\n def test_real(self):\n  "+line+"\n  self.assertTrue(True)\n"
            fixed,notes=prune_unused_literal_fixtures(source)
            self.assertEqual(source,fixed);self.assertEqual([],notes)
    def test_empty_test_not_promoted_to_success_and_invalid_source_not_repaired(self):
        for source in ["class Proof:\n def test_empty(self):\n  unused=10\n","def test_bad(:"]:
            fixed,notes=prune_unused_literal_fixtures(source)
            self.assertEqual(source,fixed);self.assertEqual([],notes)
    def test_wrong_oracle_remains_a_failure(self):
        source="import unittest\nclass Proof(unittest.TestCase):\n def test_wrong(self):\n  unused=10\n  self.assertEqual(target(),2)\n"
        fixed,_=prune_unused_literal_fixtures(source);namespace={"target":lambda:1};exec(fixed,namespace)
        result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(namespace['Proof']).run(result)
        self.assertEqual(1,len(result.failures));self.assertEqual(1,result.testsRun)
