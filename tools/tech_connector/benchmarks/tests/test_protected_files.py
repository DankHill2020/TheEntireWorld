import importlib.util,unittest
from pathlib import Path
from tech_connector.services import explicit_edit_scope_service as module
class ProtectedFileTests(unittest.TestCase):
 def test_excluded_paths_and_unambiguous_basename(self):
  paths=['C:/root/gameplay/main.py','C:/root/gameplay/notes.py','C:/root/gameplay/save.py']
  records=[{'path':p} for p in paths]
  self.assertEqual(records[:1],module.narrow_explicit_edit_manifest('Edit gameplay/main.py. Do not change gameplay/notes.py or save.py.',records))
 def test_behavioral_negative_is_not_file_exclusion(self):
  records=[{'path':'main.py'}]
  self.assertEqual(records,module.narrow_explicit_edit_manifest('Do not change main.py when validation fails.',records))
 def test_ambiguous_basename_retains_both(self):
  records=[{'path':'a/save.py'},{'path':'b/save.py'}]
  self.assertEqual(records,module.narrow_explicit_edit_manifest('Never edit save.py.',records))
