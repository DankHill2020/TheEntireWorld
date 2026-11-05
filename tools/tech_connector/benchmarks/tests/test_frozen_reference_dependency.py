import unittest
from tech_connector.services.frozen_reference_dependency_service import freeze_reference_imports as freeze
class FrozenReferenceDependencyTests(unittest.TestCase):
 def test_original_helper_linked_without_project_import(self):
  source='from p.helper import canonical\ndef owner(x):\n return canonical(x)\n'
  result=freeze(source,[{'module':'p.helper','original_definitions':'def canonical(x): return x.strip()'}],'owner')
  self.assertNotIn('from p.helper',result);namespace={};exec(result,namespace);self.assertEqual(namespace['owner'](' x '),'x')
 def test_unknown_import_stays_rejected(self):
  source='from unknown import invented\ndef owner(x): return invented(x)\n'
  self.assertEqual(freeze(source,[],'owner'),source)
 def test_alias_not_silently_rewritten(self):
  source='from p.helper import canonical as renamed\ndef owner(x): return renamed(x)\n'
  snapshots=[{'module':'p.helper','original_definitions':'def canonical(x): return x'}]
  self.assertEqual(freeze(source,snapshots,'owner'),source)
