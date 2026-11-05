import ast,unittest,importlib.util
from pathlib import Path
from tech_connector.services import mapping_tuple_contract_service as module
class MappingShapeTests(unittest.TestCase):
 def check(self,body,clause='Return a dict mapping each key to a tuple of values.'):
  return module.mapping_tuple_contract_errors(ast.parse('def f(rows):\n'+body).body[0],[clause])
 def test_direct_list_values_are_reported(self):self.assertTrue(self.check(' result={}\n for key,value in rows:\n  result[key]=[]\n  result[key].append(value)\n return result'))
 def test_tuple_conversion_is_accepted(self):self.assertFalse(self.check(' result={}\n for key,value in rows:\n  result[key]=[]\n  result[key].append(value)\n return {key:tuple(values) for key,values in result.items()}'))
 def test_direct_tuple_assignment_is_accepted(self):self.assertFalse(self.check(' result={}\n for key,value in rows: result[key]=(value,)\n return result'))
 def test_unrequested_shape_is_not_inferred(self):self.assertFalse(self.check(' result={}\n for key,value in rows: result[key]=[]\n return result','Return a dict of lists.'))
 def test_opaque_helper_may_convert_values(self):self.assertFalse(self.check(' result={}\n for key,value in rows: result[key]=[]\n freeze(result)\n return result'))
 def test_plain_dict_copy_does_not_convert_values(self):self.assertTrue(self.check(' result={}\n for key,value in rows: result[key]=[]\n return dict(result)'))
 def test_existing_value_reassignment_is_left_runtime_checked(self):self.assertFalse(self.check(' result={}\n for key,value in rows: result[key]=[]\n for key in result: result[key]=tuple(result[key])\n return result'))
if __name__=='__main__':unittest.main()
