import ast,unittest,importlib.util
from pathlib import Path
from tech_connector.services import discarded_delegate_result_service as module
class FoldResultTests(unittest.TestCase):
 def check(self,body,clause='Apply adjust in order to the running copy.',pure=True):
  return module.discarded_delegate_result_errors(ast.parse('def f(state,rows):\n'+body).body[0],[clause],[{'name':'adjust','requirements':['Return a new dict.','Never mutate state.'] if pure else ['Mutate state in place.']}])
 def test_bare_pure_update_is_discarded(self):
  self.assertTrue(self.check(' for row in rows:\n  adjust(state,row)\n return state'))
 def test_assigned_fold_is_valid(self):
  self.assertFalse(self.check(' for row in rows:\n  state=adjust(state,row)\n return state'))
 def test_mutating_helper_is_not_reinterpreted(self):
  self.assertFalse(self.check(' for row in rows:\n  adjust(state,row)\n return state',pure=False))
 def test_validation_call_is_not_a_state_fold(self):
  self.assertFalse(self.check(' adjust(state,rows)\n return state',clause='Validate state using adjust.'))
 def test_verified_import_alias_is_supported(self):
  self.assertTrue(self.check(' from package import adjust as update\n for row in rows:\n  update(state,row)\n return state'))
class MissingDelegateTests(unittest.TestCase):
 def check(self,body,clause='Use adjust for each row.'):
  return module.missing_verified_delegate_errors(ast.parse('def f(rows):\n'+body).body[0],[clause],[{'name':'adjust','signature':'adjust(row)'}])
 def test_missing_required_dependency_is_reported(self):
  self.assertTrue(self.check(' return tuple(rows)'))
 def test_direct_call_is_preserved(self):
  self.assertFalse(self.check(' return tuple(adjust(row) for row in rows)'))
 def test_indirect_map_is_left_for_runtime_proof(self):
  self.assertFalse(self.check(' return tuple(map(adjust,rows))'))
 def test_alias_is_resolved(self):
  self.assertFalse(self.check(' from package import adjust as update\n return update(rows)'))
 def test_optional_use_is_not_mandatory(self):
  self.assertFalse(self.check(' return rows','You may use adjust for each row.'))
 def test_scalar_shadow_does_not_count_as_helper_use(self):
  self.assertTrue(self.check(' adjust=1\n return adjust'))
 def test_verified_alias_is_kept_when_result_shadows_helper_name(self):
  self.assertFalse(self.check(' from package import adjust as invoke\n adjust=invoke(rows)\n return adjust'))
 def test_nested_wrapper_may_delegate_to_existing_helper(self):
  self.assertFalse(self.check(' def wrapper(value): return adjust(value)\n return tuple(wrapper(row) for row in rows)'))
 def test_cleanup_after_a_real_call_is_not_rejected(self):
  self.assertFalse(self.check(' from package import adjust as invoke\n result=invoke(rows)\n invoke=None\n return result'))
 def test_cached_callable_alias_remains_an_indirect_use(self):
  self.assertFalse(self.check(' from package import adjust\n operation=adjust\n adjust=None\n return tuple(map(operation,rows))'))
if __name__=='__main__':unittest.main()
