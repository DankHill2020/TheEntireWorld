import ast,unittest
from tech_connector.services.reference_interface_service import inherited_filter_container_requirements as inherit
from tech_connector.services.reference_contract_guard_service import reference_contract_guard_errors as guard
class FilterContainerCompositionTests(unittest.TestCase):
 def deps(self):return [{'signature':'converted(items)','requirements':['Return a tuple of converted records in input order']}]
 def test_named_filter_inherits_only_public_container_kind(self):
  rules=inherit(['Use converted and keep only matching records'],self.deps())
  self.assertEqual(1,len(rules));self.assertIn('tuple result container',rules[0])
  self.assertTrue(any('result container' in error for error in guard(ast.parse('def filtered(items): return [x for x in converted(items)]').body[0],rules)))
  self.assertFalse(any('result container' in error for error in guard(ast.parse('def filtered(items): return tuple(x for x in converted(items))').body[0],rules)))
 def test_requested_conversion_overrides_preservation_default(self):
  self.assertEqual([],inherit(['Use converted and filter records; return a list'],self.deps()))
 def test_no_named_helper_or_ambiguous_helpers_are_not_guessed(self):
  self.assertEqual([],inherit(['Keep only matching records'],self.deps()))
  deps=self.deps()+[{'signature':'other(items)','requirements':['Return a list']}]
  self.assertEqual([],inherit(['Use converted and other and keep only matching records'],deps))
 def test_ordinary_wrapper_gets_no_filter_policy(self):
  self.assertEqual([],inherit(['Use converted and return a report'],self.deps()))

 def test_wrapper_cannot_change_embedded_helper_result_container(self):
  source="def wrapper(items):\n selected = list(filtered(items))\n return {'items': selected}"
  errors=guard(ast.parse(source).body[0],["Use filtered and return exactly {'items': selected}"],delegated_names={'filtered'})
  self.assertTrue(any('unrequested list/tuple conversion' in error for error in errors))
  source="def wrapper(items):\n selected = filtered(items)\n return {'items': selected}"
  self.assertFalse(any('conversion' in error for error in guard(ast.parse(source).body[0],["Use filtered and return exactly {'items': selected}"],delegated_names={'filtered'})))
 def test_explicit_wrapper_conversion_and_internal_materialization_are_allowed(self):
  source='def wrapper(items):\n return list(filtered(items))'
  self.assertFalse(any('conversion' in error for error in guard(ast.parse(source).body[0],['Return a list using filtered'],delegated_names={'filtered'})))
  source='def wrapper(items):\n values=list(filtered(items))\n return len(values)'
  self.assertFalse(any('conversion' in error for error in guard(ast.parse(source).body[0],['Return the item count using filtered'],delegated_names={'filtered'})))

 def test_non_return_phrasings_of_container_request_are_left_to_runtime_review(self):
  source='def wrapper(items): return list(filtered(items))'
  for clause in ('Produce a list using filtered', 'The result is a list of records', 'Convert the filtered output into a list'):
   self.assertFalse(any('conversion' in error for error in guard(ast.parse(source).body[0],[clause],delegated_names={'filtered'})))
