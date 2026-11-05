import ast,unittest,importlib.util
from pathlib import Path
from tech_connector.services import single_pass_precheck_service as module
class SinglePassTests(unittest.TestCase):
 def check(self,body,clause='Consume generator rows once.',parameters='rows'):
  return module.single_pass_precheck_errors(ast.parse('def f('+parameters+'):\n'+body).body[0],[clause])
 def test_validation_then_reuse_consumes_generator(self):
  self.assertTrue(self.check(' if not all(x>0 for x in rows): raise ValueError()\n for x in rows: pass\n return 1'))
 def test_snapshot_is_not_rejected(self):
  self.assertFalse(self.check(' rows=list(rows)\n if not all(x>0 for x in rows): raise ValueError()\n for x in rows: pass\n return 1'))
 def test_list_only_contract_is_not_inferred_single_pass(self):
  self.assertFalse(self.check(' if not all(x>0 for x in rows): raise ValueError()\n for x in rows: pass\n return 1','Rows is a list.'))
 def test_shadowed_predicate_is_not_assumed_builtin(self):
  self.assertFalse(self.check(' if not all(x>0 for x in rows): raise ValueError()\n for x in rows: pass\n return 1',parameters='rows,all'))
 def test_one_pass_validation_and_processing_is_accepted(self):
  self.assertFalse(self.check(' for x in rows:\n  if x<0: raise ValueError()\n return 1'))
 def test_mutually_exclusive_return_is_not_a_precheck(self):
  self.assertFalse(self.check(' if ready: return all(x>0 for x in rows)\n for x in rows: pass\n return 1'))
 def test_nested_helper_does_not_inherit_outer_contract(self):
  self.assertFalse(self.check(' def helper(rows):\n  if not all(x>0 for x in rows): raise ValueError()\n  for x in rows: pass\n return 1'))
if __name__=='__main__':unittest.main()
