import ast,unittest
from tech_connector.services.return_expression_documentation_service import describe_return_expression as describe
class ReturnDocumentationTests(unittest.TestCase):
 def test_conditional_summary_is_precise(self):
  node=ast.parse('def f(start,count):\n return start+count-1 if count else None').body[0]
  self.assertEqual(describe(node),'Return `start + count - 1` when `count`, otherwise `None`.')
 def test_nested_helper_return_is_not_owner_return(self):
  node=ast.parse('def f():\n def helper():\n  return 9\n return 2').body[0]
  self.assertEqual(describe(node),'Return the evaluated expression `2`.')
 def test_multiple_returns_are_not_misrepresented(self):
  node=ast.parse('def f(x):\n if x:return 1\n return 2').body[0]
  self.assertEqual(describe(node),'')
