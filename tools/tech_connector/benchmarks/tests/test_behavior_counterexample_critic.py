import unittest

from tech_connector.services.behavior_counterexample_service import (
    attach_counterexample_obligations,
    derive_counterexample_obligations,
    missing_counterexample_proofs,
    requirement_counterexamples,
)
from tech_connector.services.project_edit_workflow_part_06 import (
    _build_final_requirement_review_stage,
)


class BehaviorCounterexampleCriticTests(unittest.TestCase):
    def test_derives_only_explicit_edge_cases(self):
        obligations = derive_counterexample_obligations(
            "Preserve stable order for duplicate priorities, reject None with ValueError, "
            "and leave the caller list unchanged."
        )
        cases = {row["case"] for row in obligations}
        self.assertEqual(
            {"explicit_none", "tie_or_duplicate", "aliasing_and_mutation", "single_invalid_dimension"},
            cases,
        )
        self.assertEqual([], derive_counterexample_obligations("Return the requested value."))

    def test_groups_attached_obligations_by_requirement(self):
        rows = attach_counterexample_obligations(
            [
                {
                    "requirement_id": "R1",
                    "requirement_text": "An empty input returns an empty tuple.",
                    "expected_observations": ["result == ()"],
                }
            ]
        )
        grouped = requirement_counterexamples(rows)
        self.assertEqual("explicit_empty", grouped["R1"][0]["case"])

    def test_preflight_requires_mechanical_counterexample_evidence(self):
        row = {
            "test_name": "test_lookup",
            "counterexample_obligations": [
                {"case": "explicit_none"},
                {"case": "single_invalid_dimension"},
            ],
            "owner_execution": {"callable_name": "lookup"},
        }
        weak = "class Proof:\n    def test_lookup(self):\n        self.assertTrue(True)\n"
        strong = (
            "class Proof:\n"
            "    def test_lookup(self):\n"
            "        with self.assertRaises(ValueError):\n"
            "            lookup(None)\n"
        )
        self.assertEqual(1, len(missing_counterexample_proofs(weak, [row])))
        self.assertEqual([], missing_counterexample_proofs(strong, [row]))

    def test_independent_critic_receives_counterexample_contract(self):
        stage = _build_final_requirement_review_stage(
            prompt="Implement lookup.",
            requirement_ledger=[
                {
                    "id": "R1",
                    "text": "Reject None.",
                    "counterexample_obligations": [
                        {
                            "case": "explicit_none",
                            "setup": "Call with None.",
                            "invariant": "Raises ValueError.",
                        }
                    ],
                }
            ],
            generated_files=[
                ("lookup.py", "", "def lookup(value):\n    raise ValueError()\n")
            ],
            project_root=".",
        )
        self.assertIn("counterexample_obligations", stage.user_prompt)
        self.assertIn("audit each case independently", stage.system_prompt)


if __name__ == "__main__":
    unittest.main()
