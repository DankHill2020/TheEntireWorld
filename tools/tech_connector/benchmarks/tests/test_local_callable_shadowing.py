import ast,importlib.util,unittest
from pathlib import Path
from tech_connector.services import local_callable_shadowing_service as m
class CallableShadowingTests(unittest.TestCase):
 def errors(self,source):return m.local_callable_shadowing_errors(ast.parse(source).body[-1])
 def test_self_assignment_call_before_local_binding(self):
  self.assertIn('use a distinct result name',self.errors('def f(rows):\n for row in rows:\n  helper=helper(row)')[0])
 def test_module_import_does_not_initialize_function_local(self):
  self.assertTrue(self.errors('from x import helper\ndef f(row):\n helper=helper(row)'))
 def test_distinct_result_and_existing_local_callable_are_valid(self):
  for source in ('def f(row):\n result=helper(row)', 'def f(row, helper):\n helper=helper(row)', 'def f(row):\n from x import helper\n helper=helper(row)'):
   self.assertEqual([],self.errors(source))
 def test_global_and_deferred_scopes_remain_untouched(self):
  for source in ('def f(row):\n global helper\n helper=helper(row)', 'def f(row):\n def nested():\n  helper=helper(row)'):
   self.assertEqual([],self.errors(source))
 def test_ambiguous_earlier_binding_is_not_claimed_definite(self):
  self.assertEqual([],self.errors('def f(row):\n if row:\n  from x import helper\n helper=helper(row)'))
