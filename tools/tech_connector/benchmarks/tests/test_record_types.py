import ast,unittest,importlib.util
from pathlib import Path
from tech_connector.services import unrequested_record_type_service as module
class RecordTypeTests(unittest.TestCase):
 def check(self,source,clause='Preserve each identifier and use the helper for each row.'):
  return module.unrequested_record_type_errors(ast.parse(source).body[0],[clause])
 def test_invented_loop_field_numeric_rejection(self):
  self.assertTrue(self.check('def f(rows):\n for identifier,pos in rows:\n  if not isinstance(identifier,int): raise TypeError()\n return rows'))
 def test_explicit_record_domain_is_preserved(self):
  self.assertFalse(self.check('def f(rows):\n for identifier,pos in rows:\n  if not isinstance(identifier,int): raise TypeError()\n return rows','Each identifier must be an integer.'))
 def test_scalar_type_guards_are_not_reinterpreted(self):
  self.assertFalse(self.check('def f(rows,size):\n if not isinstance(size,int): raise ValueError()\n for identifier,pos in rows: pass\n return rows'))
 def test_dispatch_without_rejection_is_not_a_guard(self):
  self.assertFalse(self.check('def f(rows):\n for identifier,pos in rows:\n  if isinstance(identifier,int): name=str(name)\n return rows'))
 def test_nested_helper_has_its_own_domain(self):
  self.assertFalse(self.check('def f(rows):\n def helper(rows):\n  for a,b in rows:\n   if not isinstance(a,int): raise TypeError()\n return rows'))
 def test_shadowed_type_predicate_is_not_assumed_builtin(self):
  self.assertFalse(self.check('def f(rows,isinstance):\n for a,b in rows:\n  if not isinstance(a,int): raise TypeError()\n return rows'))
 def test_numeric_filter_drops_preserved_identifiers(self):
  self.assertTrue(self.check('def f(rows):\n result=[]\n for identifier,pos in rows:\n  if not isinstance(identifier,int): continue\n  result.append(identifier)\n return tuple(result)'))
 def test_continue_without_filtering_returned_data_is_not_rejection(self):
  self.assertFalse(self.check('def f(rows):\n for identifier,pos in rows:\n  if not isinstance(identifier,int): continue\n  log(identifier)\n return rows'))
if __name__=='__main__':unittest.main()
