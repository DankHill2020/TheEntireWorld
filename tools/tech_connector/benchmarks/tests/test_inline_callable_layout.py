import ast,unittest
from tech_connector.services.inline_callable_layout_service import expand_inline_callable_bodies
class InlineCallableLayoutTests(unittest.TestCase):
 def test_colons_and_comment_survive(self):
  source='def task(x="a: b"): return x+"!" # retain this\n'
  fixed=expand_inline_callable_bodies(source);namespace={};exec(fixed,namespace)
  self.assertEqual('a: b!',namespace['task']());self.assertIn('# retain this',fixed)
 def test_unicode_offsets_and_nested_method(self):
  source='class Café:\n def résumé(self, coût=2): return coût+1\n'
  fixed=expand_inline_callable_bodies(source);namespace={};exec(fixed,namespace)
  self.assertEqual(3,namespace['Café']().résumé())
 def test_async_and_existing_multiline_are_preserved(self):
  source='async def task(x): return x\n'
  fixed=expand_inline_callable_bodies(source);self.assertIsInstance(ast.parse(fixed).body[0],ast.AsyncFunctionDef)
  source='def task(x):\n return x\n';self.assertEqual(source,expand_inline_callable_bodies(source))
