"""Cleanup of duplicate top-level definitions preserves Python's effective owner."""

from __future__ import annotations

import ast
import unittest

from tech_connector.services.project_edit_workflow_part_02 import _remove_shadowed_top_level_functions


class ShadowedTopLevelCleanupTests(unittest.TestCase):
    def test_only_earlier_shadowed_function_is_removed(self) -> None:
        source = (
            "def value():\n    return 1\n\n"
            "def unrelated():\n    return 3\n\n"
            "def value():\n    return 2\n"
        )
        cleaned = _remove_shadowed_top_level_functions(source)
        names = [node.name for node in ast.parse(cleaned).body if isinstance(node, ast.FunctionDef)]
        self.assertEqual(names, ["unrelated", "value"])
        namespace: dict = {}
        exec(cleaned, namespace)
        self.assertEqual(namespace["value"](), 2)

    def test_single_definition_stays_byte_identical(self) -> None:
        source = "def value():\n    return 1\n"
        self.assertEqual(_remove_shadowed_top_level_functions(source), source)


if __name__ == "__main__":
    unittest.main()
