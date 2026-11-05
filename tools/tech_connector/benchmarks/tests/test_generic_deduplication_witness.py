import unittest
from tech_connector.services.project_edit_workflow_part_06 import _ephemeral_harness_behavior_contract_errors as validate
class GenericDeduplicationWitnessTests(unittest.TestCase):
 def errors(self,items,clause):
  source="__TECH_CONNECTOR_BEHAVIOR_BINDINGS__={'test_probe':['R1_B01']}\nimport unittest\nfrom sample.tags import clean_tags as invoke\nclass Proof(unittest.TestCase):\n def test_probe(self):\n  values="+repr(items)+"\n  self.assertEqual(invoke(values),('item',))\n"
  rows=[{'behavior_id':'R1_B01','test_name':'test_probe','requirement_text':clause,'operation':clause,'expected_observations':[clause],'polarity':'transition','owner_execution':{'callable_name':'clean_tags'}}]
  return [error for error in validate(source,rows,generated_files=[('sample/tags.py','','def clean_tags(values): return tuple(values)')],request_prompt=clause) if 'deduplication proof' in error]
 def test_plain_strings_prove_plain_string_contract(self):
  self.assertEqual(self.errors(['item','Item'],'Remove duplicates case-insensitively retaining first spelling.'),[])
 def test_identical_spellings_are_not_case_contrast(self):
  self.assertTrue(self.errors(['item','item'],'Remove duplicates case-insensitively retaining first spelling.'))
 def test_disabled_record_cannot_prove_enabled_contrast(self):
  items=[{'name':'item','enabled':True},{'name':'Item','enabled':False}]
  self.assertTrue(self.errors(items,'Remove duplicates case-insensitively retaining first enabled spelling.'))
 def test_two_enabled_variants_still_prove_record_contract(self):
  items=[{'name':'item','enabled':True},{'name':'Item','enabled':True}]
  self.assertEqual(self.errors(items,'Remove duplicates case-insensitively retaining first enabled spelling.'),[])
