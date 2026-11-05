import unittest
from tech_connector.services.condition_consequence_service import adjacent_exception_consequence

class ConditionConsequenceTests(unittest.TestCase):
    def test_exception_trigger_keeps_immediate_same_owner_action(self):
        clause='On an Exception from callback index i (zero based)'
        action='stop and raise RuntimeError with the original exception as its cause'
        result=adjacent_exception_consequence(clause,[clause,action])
        self.assertEqual(result,{'clause':action,'exception_types':['RuntimeError']})

    def test_no_invented_or_distant_exception_contract(self):
        clause='On an Exception from a callback'
        for rows in ([clause,'return the error as data'],[clause,'keep the input unchanged','raise RuntimeError'],[clause,'raise CustomError'],[clause,clause,'raise RuntimeError']):
            self.assertEqual(adjacent_exception_consequence(clause,rows),{})
        self.assertEqual(adjacent_exception_consequence('On an error, return None',['On an error, return None','raise RuntimeError']),{})
