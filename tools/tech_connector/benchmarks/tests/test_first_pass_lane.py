"""First-pass evaluation stops before model-authored proof retries."""

import ast
import unittest

from tech_connector.services.project_edit_workflow_part_02 import (
    _repair_requested_python_contract_surface,
)
from tech_connector.services.project_edit_agent_part_02 import (
    format_project_edit_generated_python,
)
from tech_connector.services.project_edit_workflow_runner_attempt_prepare import (
    _runtime_behavior_rows_for_lane,
    _structurally_proven_requirement_ids,
)
from tech_connector.services.project_edit_workflow_runner_attempt_finalize import (
    _repair_models_for_lane,
)
from tech_connector.services.project_edit_workflow_part_08 import (
    _complex_local_repair_model,
)
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage


class FirstPassLaneTests(unittest.TestCase):
    def test_first_pass_pins_exact_owner_synthesis_to_measured_model(self):
        self.assertEqual(
            ("qwen2.5-coder:14b", "qwen2.5-coder:14b"),
            _repair_models_for_lane(
                "ollama:qwen2.5-coder:14b",
                "qwen3.5:35b",
                "qwen3.5:9b",
                first_pass=True,
            ),
        )
        stage = ProjectEditPromptStage(
            key="function_repair",
            label="Repair",
            system_prompt="",
            user_prompt="",
            metadata={"pin_selected_model": True},
        )
        self.assertEqual(
            ("qwen2.5-coder:14b", ""),
            _complex_local_repair_model(
                stage,
                "qwen2.5-coder:14b",
                {
                    "local_quality_escalation_enabled": True,
                    "project_edit_deep_local_enabled": True,
                },
            ),
        )
        self.assertEqual(
            ("qwen3.5:35b", "qwen3.5:9b"),
            _repair_models_for_lane(
                "ollama:qwen2.5-coder:14b",
                "qwen3.5:35b",
                "qwen3.5:9b",
                first_pass=False,
            ),
        )

    def test_formatter_wraps_annotated_mapping_without_model_repair(self):
        source = (
            "def normalize(payload: object) -> dict[str, object]:\n"
            "    result_dict: dict[str, object] = {'ok': bool(payload), "
            "'value': payload, 'error': 'a deliberately long error description'}\n"
            "    return result_dict\n"
        )

        records, fixes = format_project_edit_generated_python(
            [("result.py", source, source)]
        )

        self.assertTrue(fixes)
        self.assertLessEqual(max(map(len, records[0][2].splitlines())), 100)
        self.assertEqual(
            ast.dump(ast.parse(source), include_attributes=False),
            ast.dump(ast.parse(records[0][2]), include_attributes=False),
        )

    def test_first_pass_skips_model_authored_runtime_proofs(self):
        rows = [{"behavior_id": "R1_B01"}]

        self.assertEqual(
            [],
            _runtime_behavior_rows_for_lane(
                rows, {"project_edit_first_pass": True}
            ),
        )
        self.assertIs(
            rows,
            _runtime_behavior_rows_for_lane(
                rows, {"project_edit_first_pass": False}
            ),
        )

    def test_skipped_runtime_rows_are_not_mislabeled_structural(self):
        rows = [{"behavior_id": "R1_B01", "requirement_id": "R1"}]

        self.assertEqual(set(), _structurally_proven_requirement_ids(rows, rows))
        self.assertEqual(
            {"R1"}, _structurally_proven_requirement_ids(rows, [])
        )

    def test_contract_surface_replaces_generic_mapping_return_docs(self):
        source = '''def normalize_command_result(payload):
    """Normalize a command result into an envelope.

    :param payload: Caller-provided command result.
    :return: result
    """
    if payload is None:
        return {"ok": False, "value": None, "error": "empty result"}
    return {"ok": True, "value": payload, "error": ""}
'''
        records, repairs = _repair_requested_python_contract_surface(
            [("result.py", source, source)],
            [
                "Requested useful docstrings are too vague: "
                "normalize_command_result uses a generic return description"
            ],
            request_prompt=(
                "normalize_command_result must treat only None as missing and "
                "return exactly ok, value, and error keys; add clear docstrings."
            ),
        )

        self.assertTrue(repairs)
        docstring = ast.get_docstring(ast.parse(records[0][2]).body[0]) or ""
        self.assertIn("Must treat only None as missing", docstring)
        self.assertIn("``ok``, ``value``, and ``error`` fields", docstring)
        self.assertNotIn(":return: result", docstring)


if __name__ == "__main__":
    unittest.main()
