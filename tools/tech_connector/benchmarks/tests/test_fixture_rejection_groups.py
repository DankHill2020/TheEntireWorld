import unittest
from tech_connector.services.fixture_rejection_groups_service import rejection_group_schema,flatten_rejection_groups
class FixtureRejectionGroupTests(unittest.TestCase):
 def test_multiple_same_exception_rows_and_additional_successes_survive(self):
  rows=[{'raises':'ValueError','arguments':{'x':"'disabled'"}},{'raises':'ValueError','arguments':{'x':"'unknown'"}}]
  extra={'raises':'','arguments':{'x':"'valid'"}}
  result,errors=flatten_rejection_groups({'required_rejections':{'ValueError':rows},'additional_probes':[extra]},['ValueError'])
  self.assertEqual(errors,[]);self.assertEqual(result,[*rows,extra])
 def test_missing_or_mislabeled_rejections_are_errors(self):
  for groups in [{},{'ValueError':[]},{'ValueError':[{'raises':'TypeError'}]},{'KeyError':[{'raises':'KeyError'}]}]:
   self.assertTrue(flatten_rejection_groups({'required_rejections':groups,'additional_probes':[]},['ValueError'])[1])
 def test_combined_limit_remains_bounded(self):
  row={'raises':'ValueError'}
  self.assertTrue(flatten_rejection_groups({'required_rejections':{'ValueError':[row]*13},'additional_probes':[]},['ValueError'])[1])
 def test_schema_uses_variable_lists_not_ignored_tuple_extensions(self):
  probe={'type':'object','properties':{'raises':{'type':'string','enum':['','ValueError']}}}
  schema=rejection_group_schema(probe,['ValueError'])
  group=schema['properties']['required_rejections']['properties']['ValueError']
  self.assertIsInstance(group['items'],dict);self.assertGreaterEqual(group['maxItems'],2)
  self.assertNotIn('additionalItems',schema);self.assertEqual(probe['properties']['raises']['enum'],['','ValueError'])

 def test_grouped_proof_executes_every_fixture_and_rejects_bad_code(self):
  import json
  from tech_connector.benchmarks.tests.test_fixture_probe_proofs import FixtureProbeProofTests
  from tech_connector.services.fixture_probe_proof_service import scaffold_fixture_probes
  helper=FixtureProbeProofTests()
  reference='def probe(value):\n    if value < 0: raise ValueError()\n    return value\n'
  specs=helper.specification(reference=reference);specs['test_probe']['grouped_rejection_probes']=['ValueError'];specs['test_probe']['required_rejections']=['ValueError']
  payload={'probes':{'test_probe':{'required_rejections':{'ValueError':[helper.probe({'value':'-1'},raises='ValueError'),helper.probe({'value':'-2'},raises='ValueError')]},'additional_probes':[helper.probe({'value':'0'})]}}}
  source=scaffold_fixture_probes(json.dumps(payload),specs)
  calls=[]
  def correct(value):
   calls.append(value)
   if value<0:raise ValueError()
   return value
  self.assertTrue(helper.execute(source,correct).wasSuccessful());self.assertEqual(calls,[-1,-2,0])
  self.assertFalse(helper.execute(source,lambda value:value).wasSuccessful())
