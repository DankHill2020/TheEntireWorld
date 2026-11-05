import ast,unittest
from tech_connector.services.default_outcome_authorization_service import reference_default_rejection_authorized as authorize
class DefaultOutcomeAuthorizationTests(unittest.TestCase):
 def contracts(self,name='probe',path='one.py',exception='ValueError'):
  owner={'path':path,'callable_name':name}
  return [{'requirement_text':'Missing entries have zero value.','production_owners':[owner]}, {'requirement_text':'Reject invalid values with '+exception+'.','production_owners':[owner]}]
 def check(self,source=None,contracts=None,bound=None):
  source=source or "def test_probe(self):\n try:\n  result=_tc_model_reference['probe'](values={})\n except ValueError:\n  with self.assertRaises(ValueError):target({})\n else:\n  self.assertEqual(target({}),result)"
  test=ast.parse(source).body[0];assertions=[n for n in ast.walk(test) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=='assertRaises'];contracts=contracts or self.contracts()
  return authorize(test,bound or contracts[:1],contracts,assertions)
 def test_exact_owner_original_exception_authorizes_reference_branch(self):self.assertTrue(self.check())
 def test_different_owner_cannot_authorize_exception(self):
  contracts=self.contracts();contracts[1]['production_owners'][0]={'path':'two.py','callable_name':'probe'}
  self.assertFalse(self.check(contracts=contracts))
 def test_ordinary_positive_clause_cannot_gain_rejection(self):
  contracts=self.contracts();contracts[0]['requirement_text']='Return the requested value.'
  self.assertFalse(self.check(contracts=contracts))
 def test_unrequested_exception_is_rejected(self):self.assertFalse(self.check(contracts=self.contracts(exception='TypeError')))
 def test_unconditional_assertion_is_not_authorized(self):
  self.assertFalse(self.check('def test_probe(self):\n with self.assertRaises(ValueError):target({})'))
 def test_different_reference_owner_is_not_authorized(self):
  self.assertFalse(self.check("def test_probe(self):\n try:\n  result=_tc_model_reference['other'](values={})\n except ValueError:\n  with self.assertRaises(ValueError):target({})"))
 def test_exception_in_success_branch_is_not_authorized(self):
  self.assertFalse(self.check("def test_probe(self):\n try:\n  result=_tc_model_reference['probe'](values={})\n except ValueError:pass\n else:\n  with self.assertRaises(ValueError):target({})"))
 def test_exact_iterator_materialization_scaffold_is_authorized(self):
  source="def test_probe(self):\n try:\n  _tc_expected=_tc_model_reference['probe'](values={})\n  _tc_reference_was_iterator = isinstance(_tc_expected, _tc_result_iterator)\n  if _tc_reference_was_iterator: _tc_expected = tuple(_tc_expected)\n except ValueError:\n  with self.assertRaises(ValueError):target({})\n else:\n  self.assertEqual(target({}),_tc_expected)"
  self.assertTrue(self.check(source));self.assertFalse(self.check(source.replace('tuple(_tc_expected)','target({})')))
