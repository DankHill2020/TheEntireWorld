"""An explicit no-dependency answer is not a failed semantic plan audit."""

from __future__ import annotations

import unittest

from tech_connector.services.project_edit_workflow_runner_generation import (
    _meaningful_dependency_corrections,
)


class DependencyNoopCorrectionTests(unittest.TestCase):
    def test_empty_rows_do_not_create_a_dependency(self) -> None:
        rows = [
            {"chunk_id": "D1_1", "depends_on_chunk_ids": [],
             "reason": "Blender helper is independent"},
            {"chunk_id": "D2_1", "depends_on_chunk_ids": ["D1_1"],
             "reason": "Maya helper consumes Blender output"},
        ]
        self.assertEqual(_meaningful_dependency_corrections(rows), [rows[1]])

    def test_malformed_rows_remain_visible_to_validation(self) -> None:
        rows = [{"chunk_id": "D1_1"}, "bad row"]
        self.assertEqual(_meaningful_dependency_corrections(rows), rows)


if __name__ == "__main__":
    unittest.main()
