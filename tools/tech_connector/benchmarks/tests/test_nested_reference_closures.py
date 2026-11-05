import ast,unittest
from tech_connector.services.project_edit_agent_part_03 import _unresolved_generated_names
class NestedReferenceClosureTests(unittest.TestCase):
 def test_closure_inside_conditional_resolves_enclosing_bindings(self):
  source='def f(items):\n result=[]\n if items:\n  selected=set(items)\n  def included(value): return value in selected\n  result=[value for value in items if included(value)]\n return result\n'
  self.assertEqual(_unresolved_generated_names(ast.parse(source)),[])
  namespace={};exec(source,namespace);self.assertEqual(namespace['f']([1,2]),[1,2])
 def test_closure_inside_try_uses_outer_list(self):
  source='def f():\n items=[3]\n try:\n  def values(): return tuple(items)\n  return values()\n except ValueError: return ()\n'
  self.assertEqual(_unresolved_generated_names(ast.parse(source)),[])
 def test_real_missing_name_inside_nested_helper_still_fails(self):
  source='def f(items):\n if items:\n  def included(value): return value in missing_selection\n  return included(items[0])\n return False\n'
  self.assertIn('missing_selection',_unresolved_generated_names(ast.parse(source)))
 def test_top_level_methods_are_still_checked(self):
  self.assertIn('missing_global',_unresolved_generated_names(ast.parse('class C:\n def f(self): return missing_global\n')))
