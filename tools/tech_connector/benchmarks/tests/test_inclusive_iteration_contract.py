import ast,unittest,importlib.util
from pathlib import Path
from tech_connector.services import inclusive_iteration_contract_service as module
class InclusiveIterationTests(unittest.TestCase):
 def errors(self,source,clause='Return samples while the sampled frame is at most end.'):
  return module.inclusive_iteration_errors(ast.parse(source).body[0],[clause])
 def test_exclusive_while_is_reported(self):
  self.assertTrue(self.errors('def f(start,end):\n value=start\n while value<end:\n  value+=1\n return value'))
 def test_inclusive_while_is_accepted(self):
  self.assertEqual(self.errors('def f(start,end):\n value=start\n while value<=end:\n  value+=1\n return value'),[])
 def test_exclusive_builtin_range_is_reported(self):
  self.assertTrue(self.errors('def f(start,end): return tuple(range(start,end))'))
 def test_adjusted_builtin_range_is_accepted(self):
  self.assertEqual(self.errors('def f(start,end): return tuple(range(start,end+1))'),[])
 def test_unrelated_upper_limit_is_not_reinterpreted(self):
  self.assertEqual(self.errors('def f(start,end): return tuple(range(start,end))','Return an array of length at most end.'),[])
 def test_shadowed_range_is_not_assumed_builtin(self):
  self.assertEqual(self.errors('def f(start,end,range): return range(start,end)'),[])
 def test_nested_local_loop_does_not_get_outer_contract(self):
  self.assertEqual(self.errors('def f(start,end):\n def helper(end):\n  for x in range(end): pass\n return start'),[])

class InclusiveQuotientBoundaryTests(unittest.TestCase):
 def check(self,source,clause='Return samples while the sampled frame is at most end.'):
  return module.inclusive_iteration_errors(ast.parse(source).body[0],[clause])
 def test_naked_quotient_is_zero_at_equality(self):
  self.assertTrue(self.check('def f(start,end,step): return tuple(start+n*step for n in range((end-start)//step))'))
 def test_endpoint_adjustment_is_not_rejected(self):
  self.assertEqual(self.check('def f(start,end,step): return tuple(start+n*step for n in range((end-start)//step+1))'),[])
 def test_unrequested_inclusion_is_not_invented(self):
  self.assertEqual(self.check('def f(start,end,step): return tuple(range((end-start)//step))','Return full steps strictly before end.'),[])

