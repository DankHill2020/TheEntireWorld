"""Keep approved behavior clauses in independent semantic review."""

import unittest

from tech_connector.services.project_edit_workflow_part_07 import (
    _semantic_requirement_ledger,
)


class SemanticBehaviorLedgerTests(unittest.TestCase):
    def test_behavior_role_survives_without_keyword_marker(self) -> None:
        ledger = [
            {"id": "R1", "text": "Include referenced-only entities."},
            {"id": "R2", "text": "Keep the public name."},
        ]
        plan = {
            "chunks": [
                {
                    "requirements": [
                        {"id": "R1", "semantic_role": "behavior"},
                        {"id": "R2", "semantic_role": "quality"},
                    ]
                }
            ]
        }

        self.assertEqual(
            [ledger[0]],
            _semantic_requirement_ledger(
                ledger, implementation_plan=plan
            ),
        )


if __name__ == "__main__":
    unittest.main()
