import ast,tempfile,unittest
from pathlib import Path
from tech_connector.services.verified_callable_import_service import bind_verified_callable_imports as bind
class VerifiedImportTests(unittest.TestCase):
 def test_dependency_and_standard_collection_bindings(self):
  with tempfile.TemporaryDirectory() as directory:
   folder=Path(directory)/'pkg';folder.mkdir();owner=folder/'caller.py';owner.write_text('');(folder/'helper.py').write_text('def canonical(value):\n return value\n')
   source='def f(value):\n return OrderedDict([(canonical(value),1)])\n'
   result=bind(source,str(owner),'Reuse pkg/helper.py.')
   self.assertIn('from pkg.helper import canonical',result);self.assertIn('from collections import OrderedDict',result)
   old=ast.parse(source).body[0].body[-1];new=ast.parse(result).body[0].body[-1]
   self.assertEqual(ast.dump(old),ast.dump(new))
 def test_unknown_api_is_not_invented(self):
  source='def f(value):\n return invented(value)\n'
  self.assertEqual(bind(source,'caller.py',''),source)
 def test_existing_module_binding_is_preserved(self):
  source='def f(value):\n return OrderedDict(value)\n'
  self.assertEqual(bind(source,'caller.py','','OrderedDict = custom_factory'),source)
 def test_parameter_shadowing_is_preserved(self):
  source='def f(OrderedDict):\n return OrderedDict()\n'
  self.assertEqual(bind(source,'caller.py',''),source)
