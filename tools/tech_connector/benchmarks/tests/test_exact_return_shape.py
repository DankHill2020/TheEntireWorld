import ast,unittest
from tech_connector.services.exact_return_shape_service import exact_mapping_return_errors as errors
class ExactMappingShapeTests(unittest.TestCase):
 def check(self,body,clauses=None):return errors(ast.parse('def report(value):\n '+body).body[0],clauses or ["Return exactly {'label': label, 'items': items}"])
 def test_tuple_and_wrong_keys_are_rejected_without_computing_values(self):
  self.assertTrue(self.check('return (value, ())'));self.assertTrue(self.check("return {'label':value}"))
 def test_exact_keys_and_unknown_delegation_are_not_rewritten(self):
  self.assertEqual([],self.check("return {'label':value,'items':other(value)}"));self.assertEqual([],self.check('return other(value)'))
 def test_ambiguous_or_nonliteral_contracts_are_not_guessed(self):
  self.assertEqual([],self.check('return ()',['Return an item sequence']))
  self.assertEqual([],self.check('return ()',["Return exactly {'x': x}","Return exactly {'y': y}"]))
 def test_request_expression_is_never_executed(self):
  self.assertTrue(self.check('return ()',["Return exactly {'label': __import__('not_a_real_module'), 'items': items}"]))
 def test_simple_result_variable_is_checked_without_following_computation(self):
  self.assertTrue(self.check('result=(value, ())\n return result'))

 def test_conditional_or_alternative_return_shapes_are_left_for_runtime_checks(self):
  self.assertEqual([],self.check('return ()',["When selected, return exactly {'label': label, 'items': items}"]))
  self.assertEqual([],self.check('return ()',["Return exactly {'label': label, 'items': items}",'Return a tuple on missing input']))
