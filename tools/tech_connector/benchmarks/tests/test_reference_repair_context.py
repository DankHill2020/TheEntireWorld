import ast,unittest
from tech_connector.services.reference_repair_context_service import compact_reference_repair_context
class ReferenceRepairContextTests(unittest.TestCase):
 def test_runtime_body_is_preserved_and_conflicting_model_docs_removed(self):
  source='def f(value):\n    """The model incorrectly claims the folder must exist."""\n    return value + 1\n'
  compact=compact_reference_repair_context(source)
  self.assertNotIn('must exist',compact)
  before=ast.parse(source).body[0];before.body=before.body[1:]
  self.assertEqual(ast.dump(before),ast.dump(ast.parse(compact).body[0]))
  namespace={};exec(compact,namespace);self.assertEqual(namespace['f'](2),3)
 def test_docstring_introspection_is_never_changed(self):
  source='def f():\n    """Visible result"""\n    return f.__doc__\n'
  self.assertEqual(compact_reference_repair_context(source),source)
 def test_invalid_source_and_plain_code_stay_identical(self):
  for source in ['def f(', 'def f(value):\n    return value\n']:
   self.assertEqual(compact_reference_repair_context(source),source)
