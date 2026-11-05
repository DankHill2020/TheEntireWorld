"""Exact file scope and unscoped docstrings need no owner model call."""

from __future__ import annotations

import unittest

from tech_connector.services.project_edit_agent_service import (
    build_deterministic_project_edit_chunk_plan,
)
from tech_connector.services.project_edit_workflow_runner_planning import (
    _is_file_scope_requirement,
)


class DeterministicDccScopeQualityTests(unittest.TestCase):
    def test_exact_file_scope_and_docstrings_have_proven_owners(self) -> None:
        manifest = [
            {"path": "blender_tools/mesh.py", "public_symbols": ["normalized_bevel_segments"]},
            {"path": "maya_tools/rig.py", "public_symbols": ["export_joint_names"]},
        ]
        requirements = [
            {"id": "R1", "text": "Edit only blender_tools/mesh.py and maya_tools/rig.py"},
            {"id": "R2", "text": "Give parameters and returns type hints and keep docstrings"},
        ]
        self.assertTrue(_is_file_scope_requirement(requirements[0]["text"]))
        assignments, unresolved = build_deterministic_project_edit_chunk_plan(
            manifest, requirements
        )
        self.assertEqual(unresolved, [])
        by_id = {row["requirement_id"]: row for row in assignments}
        self.assertEqual(set(by_id["R1"]["declaration_ids"]),
                         {"D1_MODULE", "D2_MODULE"})
        self.assertEqual(set(by_id["R2"]["declaration_ids"]),
                         {"D1_1", "D2_1"})


if __name__ == "__main__":
    unittest.main()
