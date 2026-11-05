import ast,unittest
from tech_connector.services.owner_stdlib_import_service import restore_requested_stdlib_imports as repair
class OwnerStdlibImportTests(unittest.TestCase):
 def test_requested_math_call_executes_without_discarding_authored_function(self):
  source='def convert(value):\n """Round a numeric value downward."""\n return math.floor(value)'
  result,modules=repair(source,'def convert(value): return 0','Use math.floor for conversion.')
  self.assertEqual(['math'],modules);scope={};exec(result,scope);self.assertEqual(-2,scope['convert'](-1.2));self.assertEqual('Round a numeric value downward.',ast.get_docstring(ast.parse(result).body[0]))
 def test_existing_project_binding_is_not_shadowed(self):
  source='def convert(value): return math.floor(value)'
  for module in ('math=custom_object\ndef convert(value):return 0','import math\ndef convert(value):return 0'):
   self.assertEqual((source,[]),repair(source,module,'Use math.floor'))
 def test_unrequested_or_unsafe_modules_are_not_invented(self):
  source='def convert(value): return math.floor(value)'
  self.assertEqual((source,[]),repair(source,'','Round downward'))
  source='def convert(value): return os.remove(value)'
  self.assertEqual((source,[]),repair(source,'','Use os.remove'))
 def test_local_parameter_or_binding_is_not_reinterpreted(self):
  source='def convert(math, value): return math.floor(value)'
  self.assertEqual((source,[]),repair(source,'','Use math.floor'))
