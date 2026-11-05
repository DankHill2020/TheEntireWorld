"""Keep deterministic quality clauses out of redundant model review."""

import unittest

from tech_connector.services.project_edit_workflow_part_07 import (
    _deterministically_proven_quality_requirement_ids,
)


class DeterministicQualityRequirementReviewTests(unittest.TestCase):
    def test_only_explicit_quality_rows_are_selected(self) -> None:
        plan = {
            "chunks": [
                {
                    "requirements": [
                        {"id": "R1", "semantic_role": "behavior"},
                        {"id": "R2", "semantic_role": "quality"},
                        {"id": "R3", "semantic_role": "structure"},
                    ]
                }
            ]
        }
        ledger = [{"id": "R1"}, {"id": "R2"}, {"id": "R3"}]
        self.assertEqual(
            _deterministically_proven_quality_requirement_ids(plan, ledger),
            {"R2"},
        )

    def test_unclassified_and_absent_rows_remain_unproven(self) -> None:
        plan = {
            "chunks": [
                {
                    "requirements": [
                        {"id": "R1", "semantic_role": "quality"},
                        {"id": "R2"},
                    ]
                }
            ]
        }
        self.assertEqual(
            _deterministically_proven_quality_requirement_ids(
                plan, [{"id": "R2"}, {"id": "R3"}]
            ),
            set(),
        )


if __name__ == "__main__":
    unittest.main()
