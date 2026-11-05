import tempfile,unittest
from pathlib import Path
from tech_connector.services.project_edit_agent_part_04 import build_deterministic_project_edit_chunk_plan
from tech_connector.services.project_edit_agent_part_01 import build_user_visible_implementation_plan,build_project_edit_chunk_plan_stage,extract_project_edit_artifact_requirements
from tech_connector.services.project_edit_agent_service import ProjectEditPlan
class CleanupPlanIdTests(unittest.TestCase):
 def test_retired_helper_does_not_shift_already_assigned_declaration_ids(self):
  from types import SimpleNamespace
  with tempfile.TemporaryDirectory() as root:
   path=Path(root)/'ability.py';path.write_text('def _old(x): return x\ndef ready(x): return bool(x)\n')
   prompt='In ability.py remove obsolete _old; implement ready(x). Return a bool.'
   ledger=extract_project_edit_artifact_requirements(prompt)
   manifest=[{'path':'ability.py','absolute_path':str(path),'public_symbols':['_old(x)','ready(x)'],'requirements':[r['text'] for r in ledger],'requirement_ids':[r['id'] for r in ledger]}]
   assignments,unresolved=build_deterministic_project_edit_chunk_plan(manifest,ledger)
   plan=SimpleNamespace(prompt=prompt)
   stage=build_project_edit_chunk_plan_stage(plan,manifest,ledger)
   valid={r['declaration_id'] for r in stage.metadata['declarations']}
   self.assertTrue(all(set(row['declaration_ids'])<=valid for row in assignments))
   self.assertFalse(any(r['owner']=='_old' for r in stage.metadata['declarations']))
   # This used to raise KeyError when the late filter retired the helper.
   build_user_visible_implementation_plan(manifest,ledger,assignments)
