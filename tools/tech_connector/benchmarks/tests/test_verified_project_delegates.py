import ast,json,unittest
from pathlib import Path
from tech_connector.services.verified_project_delegate_service import verified_project_delegate_apis as apis
from tech_connector.services.discarded_delegate_result_service import missing_verified_delegate_errors as missing
from tech_connector.services.implementation_plan_declaration_validation_service import validate_approved_declaration_contracts as validate
from tech_connector.services.executable_reference_service import reference_dependency_apis
class ProjectDelegateTests(unittest.TestCase):
 def trees(self):return {str(Path('a.py').resolve()):ast.parse('def helper(x): return PRIVATE_BODY_MARKER+x'),str(Path('b.py').resolve()):ast.parse('def wrapper(x): return x')}
 def test_exact_helper_is_available_before_any_import_without_body_leak(self):
  result=apis(self.trees(),'wrapper',['Use the official helper'])
  self.assertEqual(['helper'],[item['name'] for item in result]);self.assertNotIn('PRIVATE_BODY_MARKER',json.dumps(result))
 def test_ambiguous_or_unknown_helpers_are_not_guessed(self):
  trees=self.trees();trees[str(Path('c.py').resolve())]=ast.parse('def helper(x):return x')
  self.assertEqual([],apis(trees,'wrapper',['Use helper']));self.assertEqual([],apis(self.trees(),'wrapper',['Use unknown']))
 def test_optional_use_is_not_required_but_polite_request_is(self):
  for clause in ('You may use helper','You can use helper','Optionally use helper'):
   self.assertEqual([],apis(self.trees(),'wrapper',[clause]))
  self.assertEqual(['helper'],[item['name'] for item in apis(self.trees(),'wrapper',['Can you use the official helper'])])
 def test_chained_helpers_are_all_required(self):
  trees=self.trees();trees[str(Path('c.py').resolve())]=ast.parse('def other(x):return x')
  deps=apis(trees,'wrapper',['Use helper and other'])
  self.assertEqual(['helper','other'],[item['name'] for item in deps])
  findings=missing(ast.parse('def wrapper(x):return helper(x)').body[0],['Use helper and other'],deps)
  self.assertTrue(any('other' in error for error in findings))
 def test_module_and_local_import_aliases_are_recognized(self):
  deps=apis(self.trees(),'wrapper',['Use helper'])
  for source in ('from a import helper as selected\ndef wrapper(x):return selected(x)','def wrapper(x):\n from a import helper as selected\n return selected(x)'):
   tree=ast.parse(source);node=next(node for node in tree.body if isinstance(node,ast.FunctionDef))
   self.assertEqual([],missing(node,['Use helper'],deps,module_tree=tree))
 def test_initial_declaration_validation_rejects_missing_required_helper(self):
  trees=self.trees();path=str(Path('b.py').resolve());errors=[]
  plan={'chunks':[{'path':path,'owner':'wrapper','declaration_contract':{},'requirements':[{'text':'Use the official helper'}]}]}
  validate(plan,trees,errors,{})
  self.assertTrue(any(':wrapper:' in error and 'mandatory helper' in error for error in errors),errors)
  trees[path]=ast.parse('from a import helper as selected\ndef wrapper(x):return selected(x)');errors=[];validate(plan,trees,errors,{})
  self.assertFalse(any('mandatory helper' in error for error in errors),errors)
 def test_reference_dependency_visibility_does_not_require_existing_import(self):
  root=Path('project').resolve();a=str(root/'a.py');b=str(root/'b.py')
  files=[(a,'def helper(x):return 0','def helper(x):return x'),(b,'def wrapper(x):return x','def wrapper(x):return x')]
  chunks=[{'path':a,'owner':'helper','requirements':[{'text':'Return the unchanged input'}]},{'path':b,'owner':'wrapper','requirements':[{'text':'Use helper'}]}]
  deps=reference_dependency_apis(files,'wrapper',chunks)
  self.assertEqual(['helper'],[item['name'] for item in deps]);self.assertNotIn('return x',json.dumps(deps))

 def test_precise_caller_diagnostic_does_not_select_mentioned_callee(self):
  from tech_connector.services.project_edit_workflow_part_02 import _callable_repair_targets
  a=str(Path('a.py').resolve());b=str(Path('b.py').resolve())
  files=[(a,'','def helper(x):return x'),(b,'','def wrapper(x):return x')]
  error=b+':wrapper: Verified mandatory helper is absent from executable owner: helper.'
  self.assertEqual([{'path':b,'symbol':'wrapper'}],_callable_repair_targets(files,[error]))
