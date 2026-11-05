"""Keep local repair diagnostics inside the parameter's approved clause."""

import unittest

from tech_connector.services.implementation_plan_quality_part_04 import (
    _requires_non_bool_integer,
)


class NonBoolIntegerRequirementScopeTests(unittest.TestCase):
    def test_does_not_assign_integer_constraint_to_delay_parameters(self):
        requirements = [
            "BackoffTracker(max_attempts, base_delay, max_delay). max_attempts is a "
            "positive non-bool integer; delays are nonnegative numbers and "
            "max_delay must be at least base_delay."
        ]
        self.assertTrue(_requires_non_bool_integer("max_attempts", requirements))
        self.assertFalse(_requires_non_bool_integer("base_delay", requirements))
        self.assertFalse(_requires_non_bool_integer("max_delay", requirements))

    def test_does_not_cross_separate_requirements_or_commas(self):
        requirements = [
            "base_delay is a nonnegative number, max_attempts is a non-bool integer",
            "max_delay may be a float; max_attempts must reject bool",
        ]
        self.assertFalse(_requires_non_bool_integer("base_delay", requirements))
        self.assertFalse(_requires_non_bool_integer("max_delay", requirements))
        self.assertTrue(_requires_non_bool_integer("max_attempts", requirements))


if __name__ == "__main__":
    unittest.main()
