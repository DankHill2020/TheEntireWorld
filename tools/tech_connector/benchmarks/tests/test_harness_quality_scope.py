"""Standalone documentation requests do not consume runtime proof calls."""

from __future__ import annotations

import unittest

from tech_connector.services.project_edit_workflow_part_06 import (
    _is_nonbehavioral_scope_clause,
    _is_pure_harness_quality_clause,
)


class HarnessQualityScopeTests(unittest.TestCase):
    def test_named_docstring_clause_is_static_quality(self) -> None:
        self.assertTrue(_is_pure_harness_quality_clause(
            "Add useful type hints and a project-style docstring with "
            ":param results:, :param node_name:, :param value:, and :return:."
        ))

    def test_mixed_behavior_still_requires_runtime_proof(self) -> None:
        self.assertFalse(_is_pure_harness_quality_clause(
            "Add type hints and a docstring with :param value: and :return:, "
            "then reject invalid input with ValueError."
        ))

    def test_file_placement_clause_is_static_scope(self) -> None:
        self.assertTrue(_is_nonbehavioral_scope_clause(
            "Implement handoff_manifest(exports, unreal_folder) in pipeline/handoff.py"
        ))

    def test_file_placement_with_behavior_still_requires_proof(self) -> None:
        self.assertFalse(_is_nonbehavioral_scope_clause(
            "Implement handoff_manifest(exports, unreal_folder) in pipeline/handoff.py "
            "and reject missing exports."
        ))


if __name__ == "__main__":
    unittest.main()
