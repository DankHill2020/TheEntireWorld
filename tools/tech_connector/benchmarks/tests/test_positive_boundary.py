import ast,unittest,importlib.util
from pathlib import Path
from tech_connector.services import explicit_numeric_contract_service as module
class PositiveBoundaryTests(unittest.TestCase):
 def check(self,source,clause='Reject nonpositive amount with ValueError.'):
  return module.explicit_numeric_contract_errors(ast.parse(source).body[0],[clause])
 def test_negative_only_omits_zero(self):
  self.assertTrue(self.check('def f(amount):\n if amount<0: raise ValueError()\n return amount'))
 def test_nonpositive_guard_is_accepted(self):
  self.assertFalse(self.check('def f(amount):\n if amount<=0: raise ValueError()\n return amount'))
 def test_separate_zero_rejection_is_accepted(self):
  self.assertFalse(self.check('def f(amount):\n if amount<0: raise ValueError()\n if amount==0: raise ValueError()\n return amount'))
 def test_nonnegative_domain_does_not_reject_zero(self):
  self.assertFalse(self.check('def f(amount):\n if amount<0: raise ValueError()\n return amount','Reject negative amount with ValueError.'))
 def test_rebound_parameter_requires_runtime_evidence(self):
  self.assertFalse(self.check('def f(amount):\n amount=amount-1\n if amount<0: raise ValueError()\n return amount'))
 def test_unknown_helper_may_reject_zero(self):
  self.assertFalse(self.check('def f(amount):\n if amount<0: raise ValueError()\n return validate_positive(amount)'))
if __name__=='__main__':unittest.main()
