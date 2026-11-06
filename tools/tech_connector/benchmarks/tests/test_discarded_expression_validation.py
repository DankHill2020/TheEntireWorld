"""Reject computed values that are silently discarded by generated owners."""

import unittest

from tech_connector.services.implementation_plan_quality_part_04 import (
    validate_generated_files_against_implementation_plan,
)


class DiscardedExpressionValidationTests(unittest.TestCase):
    def test_flags_side_effect_free_standalone_expression(self) -> None:
        source = '''def layers(graph):
    nodes = set(graph)
    nodes | {value for values in graph.values() for value in values}
    return tuple(nodes)
'''
        errors = validate_generated_files_against_implementation_plan(
            {}, [("layers.py", "", source)]
        )
        self.assertTrue(
            any("standalone expression has no effect" in error for error in errors),
            errors,
        )

    def test_allows_calls_and_awaited_side_effects(self) -> None:
        source = '''async def publish(client, payload):
    client.record(payload)
    await client.flush()
    return payload
'''
        errors = validate_generated_files_against_implementation_plan(
            {}, [("publish.py", "", source)]
        )
        self.assertFalse(
            any("standalone expression has no effect" in error for error in errors),
            errors,
        )


if __name__ == "__main__":
    unittest.main()
