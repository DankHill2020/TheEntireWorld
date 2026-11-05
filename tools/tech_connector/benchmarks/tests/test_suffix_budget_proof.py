import unittest
from tech_connector.services.suffix_budget_proof_service import repair_suffix_budget_oracles

class SuffixBudgetProofTests(unittest.TestCase):
    request='Implement choose(sizes, budget). Return the lowest index whose suffix sum fits the budget.'
    source='''import unittest
class Proof(unittest.TestCase):
 def test_fit(self):
  sizes=[1024,512,256]
  result=choose(sizes,1024)
  self.assertEqual(result,0)
'''
    def test_correct_candidate_passes_and_wrong_candidate_fails(self):
        source,notes=repair_suffix_budget_oracles(self.source,self.request)
        self.assertTrue(notes)
        for value,expected in [(1,True),(0,False)]:
            namespace={'choose':lambda sizes,budget:value}
            exec(source,namespace)
            result=unittest.TestResult()
            namespace['Proof']('test_fit').run(result)
            self.assertEqual(result.wasSuccessful(),expected)

    def test_unrelated_request_is_untouched(self):
        self.assertEqual(repair_suffix_budget_oracles(self.source,'Choose the largest texture'),(self.source,[]))

    def test_greedy_policy_skips_unaffordable_first_request(self):
        source = "import unittest\nclass Proof(unittest.TestCase):\n def test_fit(self):\n  result=choose([('boss',9),('grunt',2)],5)\n  self.assertEqual(result,('boss',))\n"
        request='Implement choose(requests, capacity). Greedily accept each affordable request in input order.'
        repaired,notes=repair_suffix_budget_oracles(source,request)
        self.assertTrue(notes)
        namespace={'choose':lambda requests,capacity:('grunt',)}
        exec(repaired,namespace)
        result=unittest.TestResult()
        namespace['Proof']('test_fit').run(result)
        self.assertTrue(result.wasSuccessful())

    def test_named_expected_value_is_recalculated(self):
        source="import unittest\nclass Proof(unittest.TestCase):\n def test_fit(self):\n  expected=('unit',)\n  result=choose([('unit',5)],3)\n  self.assertEqual(result,expected)\n"
        repaired,notes=repair_suffix_budget_oracles(source,'Implement choose(requests, capacity). Greedily accept each affordable request in input order.')
        self.assertTrue(notes)
        namespace={'choose':lambda requests,capacity:()}
        exec(repaired,namespace)
        result=unittest.TestResult()
        namespace['Proof']('test_fit').run(result)
        self.assertTrue(result.wasSuccessful())
