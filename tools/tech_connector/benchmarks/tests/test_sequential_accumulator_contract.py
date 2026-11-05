import ast
import unittest

from tech_connector.services.repair_prompt_enforcement_service import (
    _sequential_accumulator_errors,
)


CLAUSES = [
    "In order update health for each hit and return health after each hit.",
]


class SequentialAccumulatorContractTests(unittest.TestCase):
    def test_rejects_temporary_result_without_state_advance(self):
        node = ast.parse(
            """
def simulate(health, hits):
    results = []
    for damage, armor in hits:
        new_health = apply_hit(health, damage, armor)
        results.append(new_health)
    return tuple(results)
"""
        ).body[0]

        errors = _sequential_accumulator_errors(node, CLAUSES)

        self.assertEqual(1, len(errors))
        self.assertIn("never updates accumulator `health`", errors[0])

    def test_accepts_result_assigned_back_before_append(self):
        node = ast.parse(
            """
def simulate(health, hits):
    results = []
    for damage, armor in hits:
        health = apply_hit(health, damage, armor)
        results.append(health)
    return tuple(results)
"""
        ).body[0]

        self.assertEqual([], _sequential_accumulator_errors(node, CLAUSES))

    def test_does_not_infer_sequential_contract_from_unrelated_iteration(self):
        node = ast.parse(
            """
def render(seed, rows):
    return tuple(format_row(seed, row) for row in rows)
"""
        ).body[0]

        self.assertEqual([], _sequential_accumulator_errors(node, ["Render each row."]))


if __name__ == "__main__":
    unittest.main()
