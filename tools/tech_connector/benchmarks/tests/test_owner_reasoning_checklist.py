import unittest

from tech_connector.services.project_edit_agent_part_01 import (
    _build_owner_reasoning_checklist,
)


class OwnerReasoningChecklistTests(unittest.TestCase):
    def test_derives_interacting_boundary_checks_without_solution_code(self):
        checklist = _build_owner_reasoning_checklist(
            [
                {"id": "R1", "text": "None selects all; an explicit empty selection selects none."},
                {"id": "R2", "text": "Reject bool; frame bounds must be integers."},
                {"id": "R3", "text": "Match selected names case-insensitively in project order."},
                {"id": "R4", "text": "Deduplicate enabled names; the first eligible spelling wins."},
                {"id": "R5", "text": "Return dicts with exactly the requested keys."},
                {"id": "R6", "text": "Never mutate input snapshots."},
            ]
        )

        joined = "\n".join(checklist)
        self.assertIn("omitted/None", joined)
        self.assertIn("bool is an int subclass", joined)
        self.assertIn("Normalize both requested and available", joined)
        self.assertIn("Preserve the explicitly requested source order", joined)
        self.assertIn("explicit selection", joined)
        self.assertIn("eligible acceptance point", joined)
        self.assertIn("exact requested public result shape", joined)
        self.assertIn("caller-owned inputs unchanged", joined)
        self.assertNotIn("def ", joined)

    def test_always_requires_requirement_coverage_audit(self):
        checklist = _build_owner_reasoning_checklist(
            [{"id": "R1", "text": "Return the current value."}]
        )

        self.assertIn("map every owned requirement ID", checklist[0])
        self.assertIn("final silent coverage audit", checklist[-1])


if __name__ == "__main__":
    unittest.main()
