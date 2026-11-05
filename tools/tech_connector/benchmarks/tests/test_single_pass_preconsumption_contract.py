import ast
import unittest

from tech_connector.services.repair_prompt_enforcement_service import (
    _single_pass_preconsumption_errors,
)


CLAUSES = ["Hits may be a generator and must be consumed once."]


class SinglePassPreconsumptionContractTests(unittest.TestCase):
    def test_rejects_probe_then_validation_then_execution(self):
        node = ast.parse(
            """
def simulate(health, hits):
    validate(next(iter(hits)))
    for hit in hits:
        validate(hit)
    for hit in hits:
        health = apply_hit(health, *hit)
    return health
"""
        ).body[0]

        errors = _single_pass_preconsumption_errors(node, CLAUSES)

        self.assertEqual(1, len(errors))
        self.assertIn("`hits` is traversed 3 times", errors[0])

    def test_accepts_validation_and_execution_in_one_loop(self):
        node = ast.parse(
            """
def simulate(health, hits):
    for hit in hits:
        validate(hit)
        health = apply_hit(health, *hit)
    return health
"""
        ).body[0]

        self.assertEqual([], _single_pass_preconsumption_errors(node, CLAUSES))

    def test_accepts_one_materialization_then_local_reuse(self):
        node = ast.parse(
            """
def simulate(health, hits):
    rows = tuple(hits)
    for hit in rows:
        validate(hit)
    return rows
"""
        ).body[0]

        self.assertEqual([], _single_pass_preconsumption_errors(node, CLAUSES))


if __name__ == "__main__":
    unittest.main()
