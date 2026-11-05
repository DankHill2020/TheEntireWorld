import unittest
from tech_connector.services.explicit_edit_scope_service import narrow_explicit_edit_manifest as narrow
class ExplicitEditScopeTests(unittest.TestCase):
 def test_dependency_is_not_an_edit_target(self):
  records=[{'path':'p/helpers.py'},{'path':'p/caller.py'}]
  self.assertEqual(narrow('Reuse p/helpers.py. Change only caller.py.',records),[records[1]])
 def test_multiple_targets_are_not_silently_dropped(self):
  records=[{'path':'a.py'},{'path':'b.py'}]
  self.assertEqual(narrow('Change only a.py and b.py.',records),records)
 def test_duplicate_basenames_are_not_guessed(self):
  records=[{'path':'a/x.py'},{'path':'b/x.py'}]
  self.assertEqual(narrow('Change only x.py.',records),records)
