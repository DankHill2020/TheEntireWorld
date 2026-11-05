import ast,importlib.util,pathlib,unittest
from tech_connector.services import reference_path_api_service as m
class PathApiChecks(unittest.TestCase):
 def errors(self,body):return m.missing_path_api_errors(ast.parse(body))
 def test_missing_method_on_constructed_path_is_found(self):
  self.assertTrue(self.errors('from pathlib import Path\ndef f(x):\n p=Path(x)\n return p.strip()'))
 def test_temporary_and_qualified_alias_paths(self):
  self.assertTrue(self.errors('import pathlib as pl\ndef f(x):\n return pl.Path(x).parent.joinpath("a").with_sufix(".png")'))
 def test_string_properties_are_not_paths(self):
  self.assertEqual(self.errors('from pathlib import Path\ndef f(x):\n p=Path(x)\n return p.name.strip(),p.as_posix().strip(),p.with_suffix(".png")'),[])
 def test_reassignment_and_shadowing_remain_ambiguous(self):
  for body in ['from pathlib import Path\ndef f(Path,x):\n return Path(x).custom()', 'from pathlib import Path\ndef f(x):\n p=Path(x)\n p=str(p)\n return p.strip()']:
   self.assertEqual(self.errors(body),[])
 def test_arbitrary_receiver_is_not_assumed_path(self):
  self.assertEqual(self.errors('def f(obj):\n return obj.strip()'),[])
if __name__=='__main__': unittest.main()
