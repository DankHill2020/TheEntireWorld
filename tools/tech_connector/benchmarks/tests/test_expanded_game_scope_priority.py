import json,unittest
from tech_connector.services.project_edit_agent_part_01 import _select_artifact_requirement_owner as select
from tech_connector.services.owner_checklist_service import unpack_owner_checklist
class ScopePriorityTests(unittest.TestCase):
 def test_explicit_caller_file_beats_dependency_keyword_overlap(self):
  files={'helper':{'path':'gameplay/frames.py','purpose':'Preserve name verbatim use clip_frames for frames and propagate ValueError','public_symbols':['clip_frames']},'caller':{'path':'gameplay/clip_plan.py','purpose':'caller','public_symbols':['build_clip']}}
  self.assertIs(select(files,'In clip_plan.py Preserve name verbatim, use clip_frames for frames, and propagate its ValueError'),files['caller'])
 def test_explicit_relative_path_beats_other_same_basename(self):
  files={'a':{'path':'one/caller.py'},'b':{'path':'two/caller.py'}}
  self.assertIs(select(files,'In two/caller.py return an empty tuple'),files['b'])
 def test_advisory_checklist_order_is_normalized_without_losing_clauses(self):
  value={'source':'def f(): return 1','clause_plan':[{'id':'R2','implementation':'second'},{'id':'R1','implementation':'first'}]}
  source,plan=unpack_owner_checklist(json.dumps(value),['R1','R2'])
  self.assertEqual([row['id'] for row in plan],['R1','R2'])
 def test_missing_clause_is_still_rejected(self):
  with self.assertRaises(ValueError):unpack_owner_checklist(json.dumps({'source':'def f(): return 1','clause_plan':[{'id':'R1','implementation':'first'}]}),['R1','R2'])
