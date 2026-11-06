import unittest
from unittest.mock import patch

from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.project_edit_workflow_part_08 import (
    _complex_local_repair_model,
    _repair_no_progress_seconds,
    _repair_stage_timeout,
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
    def test_deep_local_repair_gets_quality_model_time_budget(self):
        stage = _stage(8)
        stage.timeout = 90

        self.assertEqual(
            360,
            _repair_stage_timeout(
                stage,
                "qwen3.5:9b",
                {"router_local_deep": "qwen3.5:9b"},
                360,
                explicit_cloud=False,
            ),
        )
        self.assertEqual(
            90,
            _repair_stage_timeout(
                stage,
                "qwen2.5-coder:7b",
                {"router_local_deep": "qwen3.5:9b"},
                360,
                explicit_cloud=False,
            ),
        )
        self.assertEqual(
            180,
            _repair_no_progress_seconds(
                stage,
                "qwen3.5:9b",
                {"router_local_deep": "qwen3.5:9b"},
                360,
                explicit_cloud=False,
            ),
        )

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

    @patch(
        "tech_connector.services.ollama_service.installed_ollama_models",
        return_value=["qwen2.5-coder:7b", "qwen3.5:9b"],
    )
    def test_coherent_class_set_uses_installed_deep_model(self, _installed):
        stage = ProjectEditPromptStage(
            key="class_set_repair",
            label="Repairing coherent class chunks",
            system_prompt="",
            user_prompt="",
        )

        model, reason = _complex_local_repair_model(
            stage,
            "ollama:qwen2.5-coder:7b",
            {
                "local_quality_escalation_enabled": True,
                "project_edit_deep_local_enabled": True,
                "router_local_deep": "qwen3.5:9b",
            },
        )

        self.assertEqual("qwen3.5:9b", model)
        self.assertEqual("coherent_class_set", reason)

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

    @patch(
        "tech_connector.services.ollama_service.installed_ollama_models",
        return_value=["qwen2.5-coder:7b", "qwen3.5:9b"],
    )
    def test_second_semantic_correction_can_remain_deep(self, _installed):
        stage = _stage(12)
        contract = stage.metadata["canonical_repair_contract"]
        contract["rejected_source_under_repair"] = (
            "def owner(rows, selected_names=None):\n    return ()\n"
        )
        contract["all_validation_errors"] = [
            "selected_names selection does not preserve project order"
        ]
        stage.metadata["symbol_attempt"] = 2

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

        self.assertEqual("qwen3.5:9b", model)
        self.assertIn("semantic_correction=2", reason)


if __name__ == "__main__":
    unittest.main()
