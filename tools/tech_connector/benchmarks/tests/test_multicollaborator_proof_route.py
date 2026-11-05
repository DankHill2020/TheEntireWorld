import json,unittest
from unittest.mock import patch
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.fixture_probe_proof_service import build_fixture_probe_stage
class MultiCollaboratorRouteTests(unittest.TestCase):
 def test_ambiguous_helper_observation_uses_general_test_route(self):
  bindings=[{'binding':'helpers.first'},{'binding':'helpers.second'}]
  entry={'test_name':'test_delegate','target_signature':'target(rows)','requirements':[{'id':'R1','text':'Call the helper instead of duplicating its implementation.'}],'collaborator_bindings':bindings}
  batch=ProjectEditPromptStage(key='body',label='Proof',system_prompt='',user_prompt=json.dumps({'tests':[entry]}),metadata={'batch_body_proofs':{'test_delegate':{'module':'subject','owner':'target','reference_source':'def target(rows): return rows','collaborator_bindings':bindings}}})
  stage=ProjectEditPromptStage(key='proof',label='Proof',system_prompt='',user_prompt='',metadata={'behavior_rows':[]})
  with patch('tech_connector.services.fixture_probe_proof_service.build_body_batch_stage',return_value=batch):
   self.assertIsNone(build_fixture_probe_stage(stage,[],'','Call the helper.','def target(rows): return rows'))
