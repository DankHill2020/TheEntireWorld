import tempfile,unittest
from pathlib import Path
from tech_connector.services.read_only_dependency_evidence_service import dependency_interfaces
class DependencyEvidenceTests(unittest.TestCase):
 def test_real_helper_is_evidenced_without_modification(self):
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory);folder=root/'pkg';folder.mkdir();owner=folder/'caller.py';owner.write_text('');helper=folder/'helper.py';source='def canonical(value):\n return value\n';helper.write_text(source)
   result=dependency_interfaces('Reuse pkg/helper.py.',str(owner))
   self.assertIn('from pkg.helper import canonical',result);self.assertIn('canonical(value)',result);self.assertEqual(helper.read_text(),source)
 def test_missing_dependency_does_not_invent_api(self):
  with tempfile.TemporaryDirectory() as directory:
   self.assertEqual(dependency_interfaces('Use pkg/missing.py.',str(Path(directory)/'caller.py')),'')

class OriginalDependencyIsolationTests(unittest.TestCase):
 def test_editable_provider_bodies_are_not_treated_as_read_only(self):
  from tech_connector.services.read_only_dependency_evidence_service import original_dependency_sources
  with tempfile.TemporaryDirectory() as directory:
   folder=Path(directory)/'pkg';folder.mkdir();caller=folder/'caller.py';helper=folder/'helper.py';caller.write_text('def owner(): return "CANDIDATE_SECRET"');helper.write_text('def dependency(x): return "CHANGED_SECRET"')
   files=[(str(caller),'def owner(): pass',caller.read_text()),(str(helper),'def dependency(x): return x',helper.read_text())]
   result=str(original_dependency_sources('Reuse pkg/helper.py.',files,'owner'))
   self.assertEqual(result,'[]');self.assertNotIn('CANDIDATE_SECRET',result);self.assertNotIn('CHANGED_SECRET',result)

class EditedDependencyContractTests(unittest.TestCase):
 def test_new_local_import_supplies_contract_not_candidate_body(self):
  from tech_connector.services.executable_reference_service import reference_dependency_apis
  files=[('sample/publish.py','def publish(values): return values','def publish(values):\n from .tags import clean_tags\n return clean_tags(values)'),('sample/tags.py','def clean_tags(values): return values','def clean_tags(values): return "CANDIDATE_SECRET"')]
  chunks=[{'owner':'clean_tags','requirements':[{'text':'Return stripped, unique tags as a tuple.'}]}]
  result=reference_dependency_apis(files,'publish',chunks)
  self.assertTrue(any(row['name']=='clean_tags' and row['requirements'] for row in result))
  self.assertNotIn('CANDIDATE_SECRET',str(result));self.assertNotIn('return values',str(result))
