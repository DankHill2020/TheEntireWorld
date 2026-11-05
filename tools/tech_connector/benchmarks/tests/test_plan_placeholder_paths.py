"""A literal Unreal path example is a valid requirement, not a TODO."""

import unittest

from tech_connector.services.implementation_plan_quality_part_02 import (
    _contains_placeholder_mechanic,
)


class PlanPlaceholderPathTests(unittest.TestCase):
    def test_literal_game_path_pattern_is_allowed(self) -> None:
        self.assertFalse(_contains_placeholder_mechanic(
            "Validate /Game or /Game/... path of safe segments"
        ))

    def test_unfinished_ellipsis_is_rejected(self) -> None:
        self.assertTrue(_contains_placeholder_mechanic("Validate the path ..."))


if __name__ == "__main__":
    unittest.main()
