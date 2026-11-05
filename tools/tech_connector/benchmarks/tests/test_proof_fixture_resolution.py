import ast,unittest
from tech_connector.services.proof_fixture_resolution_service import CallSiteFixtureResolver
class ProofFixtureResolutionTests(unittest.TestCase):
 def resolve(self,source):
  tree=ast.parse(source);call=next(n for n in ast.walk(tree) if isinstance(n,ast.Call))
  return ast.literal_eval(CallSiteFixtureResolver(tree).at_call(call.args[0],call))
 def test_later_assignment_cannot_supply_an_earlier_witness(self):
  self.assertEqual(self.resolve('value="valid"\nobserve(value)\nvalue=""\n'),'valid')
 def test_same_line_preceding_assignment_is_available(self):
  self.assertEqual(self.resolve('value=""; observe(value)'),'')
 def test_current_assignment_rhs_uses_the_previous_value(self):
  self.assertEqual(self.resolve('value=3\nvalue=observe(value)\n'),3)
 def test_alias_captures_the_value_before_its_source_is_reassigned(self):
  self.assertEqual(self.resolve('value=3\ncopy=value\nvalue=4\nobserve(copy)'),3)
