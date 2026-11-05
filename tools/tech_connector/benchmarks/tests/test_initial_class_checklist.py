import json,os,unittest
from unittest.mock import patch
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.owner_checklist_service import prepare_owner_checklist,unpack_owner_checklist
class InitialClassChecklistTests(unittest.TestCase):
 def stage(self,initial=True):
  return ProjectEditPromptStage('class_set_repair','Class','',''.join([json.dumps({'approved_owner':'C','approved_requirements':[{'id':'R1','text':'Preserve FIFO'},{'id':'R2','text':'Keep payload identity'}]})]),metadata={'initial_class_contract':initial})
 def test_only_marked_initial_class_gets_plan_protocol(self):
  with patch.dict(os.environ,{'TECH_CONNECTOR_OWNER_CHECKLIST':'1'}):
   old=self.stage();prepared=prepare_owner_checklist(old,local=True)
   self.assertEqual(prepared.metadata['owner_checklist_ids'],['R1','R2'])
   self.assertIn('complete approved Python class',prepared.system_prompt)
   ordinary=self.stage(False);self.assertIs(prepare_owner_checklist(ordinary,local=True),ordinary)
 def test_opt_out_and_cloud_keep_existing_stage(self):
  stage=self.stage()
  with patch.dict(os.environ,{'TECH_CONNECTOR_OWNER_CHECKLIST':'0'}):self.assertIs(prepare_owner_checklist(stage,local=True),stage)
  with patch.dict(os.environ,{'TECH_CONNECTOR_OWNER_CHECKLIST':'1'}):self.assertIs(prepare_owner_checklist(stage,local=False),stage)
 def test_plan_never_replaces_source_or_counts_as_runtime_proof(self):
  source='class C:\n    pass\n'
  actual,rows=unpack_owner_checklist(json.dumps({'clause_plan':[{'id':'R1','implementation':'Keep FIFO'},{'id':'R2','implementation':'Keep identity'}],'source':source}),['R1','R2'])
  self.assertEqual(actual,source);self.assertEqual(len(rows),2)
