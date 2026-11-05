import unittest
from unittest.mock import patch

from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.project_edit_workflow_part_08 import (
    _complex_local_repair_model,
)


def _stage(requirement_count: int) -> ProjectEditPromptStage:
    return ProjectEditPromptStage(
        key="function_repair",
        label="Repairing owner",
        system_prompt="",
        user_prompt="",
        metadata={
            "canonical_repair_contract": {
                "atomic_owner_capsule_payload": {
                    "requirements": [
                        {"id": f"R{index}", "text": f"Clause {index}"}
                        for index in range(requirement_count)
                    ]
                }
            }
        },
    )


class DeepLocalRepairRoutingTests(unittest.TestCase):
    @patch(
        "tech_connector.services.ollama_service.installed_ollama_models",
        return_value=["qwen2.5-coder:7b", "qwen3.5:9b"],
    )
    def test_complex_callable_uses_installed_deep_model(self, _installed):
        model, reason = _complex_local_repair_model(
            _stage(8),
            "ollama:qwen2.5-coder:7b",
            {
                "local_quality_escalation_enabled": True,
                "project_edit_deep_local_enabled": True,
                "deep_code_complexity_threshold": 7,
                "router_local_deep": "qwen3.5:9b",
            },
        )

        self.assertEqual("qwen3.5:9b", model)
        self.assertIn("owner_requirements=8", reason)

    @patch(
        "tech_connector.services.ollama_service.installed_ollama_models",
        return_value=["qwen2.5-coder:7b", "qwen3.5:9b"],
    )
    def test_simple_callable_stays_on_fast_selected_model(self, _installed):
        model, reason = _complex_local_repair_model(
            _stage(3),
            "ollama:qwen2.5-coder:7b",
            {
                "local_quality_escalation_enabled": True,
                "project_edit_deep_local_enabled": True,
                "deep_code_complexity_threshold": 7,
                "router_local_deep": "qwen3.5:9b",
            },
        )

        self.assertEqual("qwen2.5-coder:7b", model)
        self.assertEqual("", reason)

    def test_cloud_model_is_never_replaced_by_local_route(self):
        model, reason = _complex_local_repair_model(
            _stage(20),
            "openai:gpt-6.1-sol",
            {
                "local_quality_escalation_enabled": True,
                "project_edit_deep_local_enabled": True,
            },
        )

        self.assertEqual("openai:gpt-6.1-sol", model)
        self.assertEqual("", reason)

    @patch(
        "tech_connector.services.ollama_service.installed_ollama_models",
        return_value=["qwen2.5-coder:7b", "qwen3.5:9b"],
    )
    def test_rejected_deep_proposal_uses_fast_correction(self, _installed):
        stage = _stage(12)
        stage.metadata["canonical_repair_contract"][
            "rejected_source_under_repair"
        ] = "def owner(value):\n    return value\n"

        model, reason = _complex_local_repair_model(
            stage,
            "ollama:qwen2.5-coder:7b",
            {
                "local_quality_escalation_enabled": True,
                "project_edit_deep_local_enabled": True,
                "deep_code_complexity_threshold": 7,
                "router_local_deep": "qwen3.5:9b",
            },
        )

        self.assertEqual("qwen2.5-coder:7b", model)
        self.assertEqual("", reason)


if __name__ == "__main__":
    unittest.main()
