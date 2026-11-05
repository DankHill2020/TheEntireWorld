import unittest
from tech_connector.services.project_edit_workflow_runner_verification import merge_candidate_source_layers
class JointDraftLayerTests(unittest.TestCase):
 def test_joint_function_draft_survives_materialized_placeholder(self):
  drafted={'game/math.py':'def result(): return 6'}
  placeholders={'game/math.py':'def result(): return 0','game/other.py':'CONST=3'}
  merged=merge_candidate_source_layers(drafted,placeholders,joint_draft=True)
  namespace={};exec(merged['game/math.py'],namespace);self.assertEqual(6,namespace['result']())
  self.assertEqual('CONST=3',merged['game/other.py']);self.assertEqual('def result(): return 0',placeholders['game/math.py'])
 def test_existing_checkpoint_and_new_chunk_precedence_is_preserved(self):
  old={'task.py':'def result(): return 1'};new={'task.py':'def result(): return 2'}
  merged=merge_candidate_source_layers(old,new)
  namespace={};exec(merged['task.py'],namespace);self.assertEqual(2,namespace['result']())

 def test_existing_file_guard_accepts_only_exact_owner_spliced_source(self):
  from tech_connector.services.project_edit_workflow_runner_verification import existing_verification_source
  from tech_connector.services.project_edit_agent_part_04 import apply_project_edit_generated_symbol_repair
  original='VALUE=7\ndef target(x):\n return 0\ndef unrelated():\n return 11\n'
  files,errors=apply_project_edit_generated_symbol_repair([('task.py',original,original)],path='task.py',symbol='target',replacement_response='def target(x): return x*2',forbidden_names=[])
  self.assertEqual([],errors)
  selected=existing_verification_source(original,files[0][2],owner_scoped_draft=True)
  namespace={};exec(selected,namespace);self.assertEqual(6,namespace['target'](3));self.assertEqual(11,namespace['unrelated']());self.assertEqual(7,namespace['VALUE'])
  self.assertEqual(original,existing_verification_source(original,'VALUE=999',owner_scoped_draft=False))
