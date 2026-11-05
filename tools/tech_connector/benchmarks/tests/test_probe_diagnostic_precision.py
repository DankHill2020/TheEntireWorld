import ast,json,unittest
from pathlib import Path
from tech_connector.services.fixture_condition_guidance_service import rejection_fixture_conditions as conditions
from tech_connector.services.implementation_plan_declaration_validation_service import validate_approved_declaration_contracts
class ProbeDiagnosticPrecisionTests(unittest.TestCase):
 def test_nonpositive_binding_names_only_the_correct_parameter(self):
  hints,count=conditions('Reject reversed ranges or nonpositive step with ValueError',['start','end','step'])
  text=' '.join(hints);self.assertEqual(count,3);self.assertIn('ONLY to named parameter(s) step',text);self.assertIn('end less than start',text)
 def check(self,clause):
  path=str(Path('task.py').resolve());source='def collect(rows):\n result=[]\n for row in rows:\n  result.append(row)\n return result\n';errors=[]
  validate_approved_declaration_contracts({'chunks':[{'path':path,'owner':'collect','declaration_contract':{},'requirements':[{'text':clause}]}]},{path:ast.parse(source)},errors,{})
  return errors
 def test_valid_scalar_size_does_not_require_record_filter(self):
  self.assertFalse(any('eligibility predicate' in error for error in self.check('Return {} for empty rows with valid size.')))
 def test_genuine_active_filter_remains_required(self):
  self.assertTrue(any('eligibility predicate' in error for error in self.check('Return records for active assets.')))

class SubtestProbeDiagnosticsTests(unittest.TestCase):
 def test_each_failing_fixture_is_reported_with_its_index(self):
  from tech_connector.benchmarks.tests.test_fixture_probe_proofs import FixtureProbeProofTests
  from tech_connector.services.fixture_probe_proof_service import scaffold_fixture_probes
  helper=FixtureProbeProofTests();reference='def probe(value):\n if value<0:raise ValueError()\n return value\n';specs=helper.specification(reference=reference)
  payload={'probes':{'test_probe':[helper.probe({'value':'-1'},raises='ValueError'),helper.probe({'value':'-2'},raises='ValueError'),helper.probe({'value':'0'})]}}
  source=scaffold_fixture_probes(json.dumps(payload),specs)
  result=helper.execute(source,lambda value:value)
  self.assertFalse(result.wasSuccessful());self.assertEqual(len(result.failures),2)
  names=[str(test) for test,_ in result.failures]
  self.assertIn('probe_index=0',names[0]);self.assertIn('probe_index=1',names[1])
