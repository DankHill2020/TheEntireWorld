import unittest
from tech_connector.services.project_edit_workflow_part_06 import _ephemeral_harness_behavior_contract_errors
class DisposableFixtureAliasTests(unittest.TestCase):
 def errors(self,source,owner,clause,production,path):
  return _ephemeral_harness_behavior_contract_errors(source,[{'behavior_id':'R1_B01','test_name':'test_probe','requirement_text':clause,'operation':clause,'expected_observations':[clause],'polarity':'rejection','owner_execution':{'callable_name':owner}}],generated_files=[(path,'',production)],request_prompt=clause)
 def selection(self,module='mobu_pipeline.takes'):
  return '\n'.join(['__TECH_CONNECTOR_BEHAVIOR_BINDINGS__ = {"test_probe": ["R1_B01"]}','import unittest','from '+module+' import collect_export_takes as invoke','class Proof(unittest.TestCase):',' def test_probe(self):','  items=[{"name":"Walk","enabled":False}]','  selected_names=["walk"]','  with self.assertRaises(ValueError):','   invoke(items,selected_names)','  items=[{"name":"Walk","enabled":True}]','  selected_names=["Missing"]','  with self.assertRaises(ValueError):','   invoke(items,selected_names)'])
 def test_verified_alias_proves_both_rejection_conditions(self):
  errors=self.errors(self.selection(),'collect_export_takes','Reject unknown or disabled selections with ValueError.','def collect_export_takes(takes,selected_names=None): raise ValueError()','mobu_pipeline/takes.py')
  self.assertFalse(any('unknown-or-disabled' in e for e in errors),errors)
 def test_unrelated_import_does_not_get_owner_credit(self):
  errors=self.errors(self.selection('unrelated'),'collect_export_takes','Reject unknown or disabled selections with ValueError.','def collect_export_takes(takes,selected_names=None): raise ValueError()','mobu_pipeline/takes.py')
  self.assertTrue(any('unknown-or-disabled' in e for e in errors))
 def test_blank_argument_is_resolved_at_its_call_not_last_assignment(self):
  source='\n'.join(['__TECH_CONNECTOR_BEHAVIOR_BINDINGS__ = {"test_probe": ["R1_B01"]}','import unittest','from sample.export import build_export_manifest as invoke','class Proof(unittest.TestCase):',' def test_probe(self):','  folder=""','  preset="valid"','  with self.assertRaises(ValueError):','   invoke([],folder,preset)','  folder="valid"','  preset=""','  with self.assertRaises(ValueError):','   invoke([],folder,preset)'])
  errors=self.errors(source,'build_export_manifest','Reject a blank output_dir or preset with ValueError.','def build_export_manifest(texture_sets,output_dir,preset,selected_names=None): raise ValueError()','sample/export.py')
  self.assertFalse(any('blank `output_dir` proof' in e for e in errors),errors)

 def test_attribute_with_same_spelling_is_not_an_import_alias(self):
  source=self.selection().replace('invoke(items,selected_names)','unrelated_object.invoke(items,selected_names)')
  errors=self.errors(source,'collect_export_takes','Reject unknown or disabled selections with ValueError.','def collect_export_takes(takes,selected_names=None): raise ValueError()','mobu_pipeline/takes.py')
  self.assertTrue(any('unknown-or-disabled' in e for e in errors))
