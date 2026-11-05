import unittest
from tech_connector.services.file_scope_requirement_service import canonical_requirement_role
class CleanupScopeTests(unittest.TestCase):
 def test_scope_and_exclusions(self):
  for text in ['Clean up the cooldown/ability/HUD subsystem in gameplay/cooldowns.py, gameplay/abilities.py and gameplay/hud.py','do not change gameplay/read_only_notes.py or save_format.py','never edit save.py']:
   self.assertEqual('structure',canonical_requirement_role({'text':text,'semantic_role':'behavior'}),text)
 def test_executable_constraints_are_not_scope(self):
  for text in ['Do not change data.py when validation fails','Clean up the subsystem to reject invalid items in data.py','never remove duplicate entries from data.py','do not change results while iterating']:
   self.assertEqual('behavior',canonical_requirement_role({'text':text,'semantic_role':'behavior'}),text)
