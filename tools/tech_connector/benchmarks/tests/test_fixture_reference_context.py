import ast,unittest
from tech_connector.services.fixture_reference_context_service import independent_input_context
class ReferenceInputContextTests(unittest.TestCase):
 def test_input_context_retains_runtime_semantics_without_documentation(self):
  source='def ref(values, key):\n    """Unneeded model documentation."""\n    if key not in values: raise ValueError()\n    return values[key]'
  rendered=independent_input_context(source)
  self.assertNotIn('Unneeded',rendered)
  original=ast.parse(source);original.body[0].body=original.body[0].body[1:]
  self.assertEqual(ast.dump(original,include_attributes=False),ast.dump(ast.parse(rendered),include_attributes=False))
 def test_bad_reference_does_not_expose_unparsed_content(self):
  self.assertEqual('',independent_input_context('def invalid'))
 def test_does_not_execute_reference_code(self):
  source='raise RuntimeError("do not run")'
  self.assertIn('raise RuntimeError',independent_input_context(source))
