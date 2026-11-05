"""Formatting an agent repair must preserve its executable syntax tree."""

import ast
import unittest

from tech_connector.services.project_edit_agent_service import (
    format_project_edit_generated_python,
)


class GeneratedFormatterLongConditionsTests(unittest.TestCase):
    def test_wraps_long_any_generator_condition_without_behavior_change(self) -> None:
        source = (
            "def bake_frames(start_frame, end_frame, step):\n"
            "    if any((isinstance(value, bool) or not isinstance(value, int)) "
            "for value in (start_frame, end_frame, step)):\n"
            "        raise TypeError('frames must be integers')\n"
            "    return (start_frame, end_frame)\n"
        )
        formatted, _notes = format_project_edit_generated_python(
            [("bake.py", "", source)]
        )
        result = formatted[0][2]
        self.assertLessEqual(max(map(len, result.splitlines())), 100)
        self.assertEqual(
            ast.dump(ast.parse(source), include_attributes=False),
            ast.dump(ast.parse(result), include_attributes=False),
        )


if __name__ == "__main__":
    unittest.main()
