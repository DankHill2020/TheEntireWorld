"""A stalled local socket leaves a recoverable stage result."""

import socket
import unittest
from unittest.mock import patch

from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.project_edit.workflow import model_requests as workflow


class StageSocketTimeoutTests(unittest.TestCase):
    def test_socket_timeout_is_reported_without_crashing_worker(self):
        stage = ProjectEditPromptStage(
            key="ephemeral_behavior_harness",
            label="Compiling behavior proof",
            system_prompt="Write a test.",
            user_prompt="Prove the behavior.",
        )
        with patch.object(workflow, "generate_llm_response", side_effect=socket.timeout("timed out")):
            response, timing = workflow._query_stage(
                stage,
                selected_model="qwen2.5-coder:7b",
                settings={"model_source_mode": "local_only"},
                timeout=30,
            )
        self.assertEqual(response, "")
        self.assertTrue(timing["timed_out"])
        self.assertIn("timed out", timing["error"])


if __name__ == "__main__":
    unittest.main()
