"""Quality repair describes the returned delay rather than a generic number."""

from __future__ import annotations

import ast
import unittest

from tech_connector.services.project_edit_workflow_part_02 import (
    _repair_requested_python_contract_surface,
)


SOURCE = '''class BackoffTracker:
    def record_failure(self, key: object) -> float:
        """Record a failure and compute its delay.

        :param key: Stable key identifying the item to read, update, or remove.
        :return: The calculated record failure numeric value.
        """
        delay = 0.5
        return delay
'''


class RecordFailureDocstringRepairTests(unittest.TestCase):
    def test_repair_describes_delay_and_key(self) -> None:
        updated, notes = _repair_requested_python_contract_surface(
            [("network/backoff.py", SOURCE, SOURCE)],
            ["network/backoff.py:BackoffTracker.record_failure: Requested useful docstrings are too vague: BackoffTracker.record_failure uses generic parameter or return descriptions"],
            request_prompt="Add useful type hints and project-style docstrings for BackoffTracker.record_failure(key), which returns a capped delay.",
        )
        self.assertTrue(notes)
        tree = ast.parse(updated[0][2])
        method = next(node for node in tree.body[0].body if isinstance(node, ast.FunctionDef))
        docstring = ast.get_docstring(method) or ""
        self.assertIn("capped delay in seconds", docstring)
        self.assertIn("recorded failure count", docstring)
        self.assertNotIn("calculated record failure numeric value", docstring)


if __name__ == "__main__":
    unittest.main()
