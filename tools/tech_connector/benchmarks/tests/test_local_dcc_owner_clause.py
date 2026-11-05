"""DCC owner context must not select unrelated indexed host APIs."""

from __future__ import annotations

import unittest

from tech_connector.services.project_edit_workflow_runner_planning import (
    _is_local_dcc_owner_clause,
)


class LocalDccOwnerClauseTests(unittest.TestCase):
    def test_approved_local_signature_is_context(self) -> None:
        owners = {"normalized_bevel_segments", "export_joint_names"}
        self.assertTrue(_is_local_dcc_owner_clause(
            "In Blender's normalized_bevel_segments(value)", owners
        ))
        self.assertTrue(_is_local_dcc_owner_clause(
            "In Maya's export_joint_names(names);", owners
        ))

    def test_unapproved_or_api_request_is_not_hidden(self) -> None:
        owners = {"normalized_bevel_segments"}
        self.assertFalse(_is_local_dcc_owner_clause(
            "In Blender's unknown_function(value)", owners
        ))
        self.assertFalse(_is_local_dcc_owner_clause(
            "In Blender's normalized_bevel_segments(value), call bpy.ops.mesh.bevel",
            owners,
        ))


if __name__ == "__main__":
    unittest.main()
