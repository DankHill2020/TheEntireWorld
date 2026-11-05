import unittest,importlib.util
from pathlib import Path
from tech_connector.services import default_state_fixture_service as module
class DefaultStateTests(unittest.TestCase):
 def check(self,clause='Missing items have zero stock.',request='Reject insufficient stock with ValueError.',reference='def consume(stock):\n if not stock: raise ValueError()\n return stock'):
  return module.inherited_default_exceptions(clause,request,reference,'consume')
 def test_public_owner_failure_is_permitted(self):self.assertEqual(self.check(),['ValueError'])
 def test_explicit_success_clause_does_not_inherit(self):self.assertEqual(self.check(clause='Signed positions are allowed.'),[])
 def test_other_owner_failure_is_not_inherited(self):self.assertEqual(self.check(reference='def consume(stock): return stock\ndef other(): raise ValueError()'),[])
 def test_invented_exception_is_not_authorized(self):self.assertEqual(self.check(request='Preserve existing stock.'),[])
 def test_missing_source_is_not_guessed(self):self.assertEqual(self.check(reference='broken invalid source'),[])
if __name__=='__main__':unittest.main()
