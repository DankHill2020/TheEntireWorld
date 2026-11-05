import unittest
from tech_connector.services.project_edit_agent_service import build_project_edit_function_repair_stage


class InformalWorkerContractTests(unittest.TestCase):
    def test_worker_preserves_raw_objective_and_informal_constraints(self):
        objective='pls return a NEW dict and leave my old mapping alone'
        for atomic in (False,True):
            contract={'objective':objective,'symbol':'record_step','signature':'def record_step(results, name, value):','source':'def record_step(results, name, value):\n    return results\n','atomic_owner_capsule':atomic}
            stage=build_project_edit_function_repair_stage(contract)
            self.assertIn(objective,stage.user_prompt)
