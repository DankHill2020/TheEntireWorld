"""Selection deduplication proof follows the actual eligibility contract."""

import unittest

from tech_connector.services.project_edit_workflow_part_06 import (
    _duplicate_status_field,
    _ephemeral_harness_behavior_contract_errors,
)


PRODUCTION = "def collect_selected_meshes(snapshot):\n    return []\n"
CONTRACT = [{
    "behavior_id": "R9_B01",
    "test_name": "test_selected_name_deduplication",
    "requirement_text": (
        "Deduplicate names case-insensitively so the first eligible spelling wins."
    ),
    "owner_execution": {"callable_name": "collect_selected_meshes"},
}]
PROMPT = "Collect selected, visible MESH entries; deduplicate names case-insensitively."


def proof_errors(rows: str) -> list[str]:
    harness = '''__TECH_CONNECTOR_BEHAVIOR_BINDINGS__ = {"test_selected_name_deduplication": ["R9_B01"]}
import unittest
from blender_pipeline.export import collect_selected_meshes
class SelectedMeshTests(unittest.TestCase):
    def test_selected_name_deduplication(self):
        snapshot = ROWS
        result = collect_selected_meshes(snapshot)
        self.assertEqual([item["name"] for item in result], ["Hero"])
'''.replace("ROWS", rows)
    return _ephemeral_harness_behavior_contract_errors(
        harness, CONTRACT,
        generated_files=[("blender_pipeline/export.py", "", PRODUCTION)],
        request_prompt=PROMPT,
    )


class SelectedDuplicateProofFieldTests(unittest.TestCase):
    def test_owner_derives_selected_field(self) -> None:
        self.assertEqual(_duplicate_status_field(
            CONTRACT[0]["requirement_text"], "collect_selected_meshes"
        ), "selected")

    def test_eligible_mixed_case_names_are_accepted(self) -> None:
        errors = proof_errors('''[
            {"name": "Hero", "selected": True, "hidden": False, "type": "MESH"},
            {"name": "hERO", "selected": True, "hidden": False, "type": "MESH"},
        ]''')
        self.assertFalse(any("mixed-case duplicate names" in e for e in errors), errors)

    def test_ineligible_duplicate_does_not_count(self) -> None:
        errors = proof_errors('''[
            {"name": "Hero", "selected": True, "hidden": False, "type": "MESH"},
            {"name": "hERO", "selected": True, "hidden": True, "type": "MESH"},
        ]''')
        self.assertTrue(any("selected mixed-case duplicate names" in e for e in errors), errors)


if __name__ == "__main__":
    unittest.main()
