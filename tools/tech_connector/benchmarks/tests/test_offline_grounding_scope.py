"""Offline DCC code tasks must not inherit unrelated live-host callable evidence."""

from __future__ import annotations

import unittest

from tech_connector.services.project_edit_workflow_runner_planning import (
    _is_self_contained_offline_snapshot_request,
)


class OfflineGroundingScopeTests(unittest.TestCase):
    def test_explicit_offline_dcc_helper(self) -> None:
        self.assertTrue(_is_self_contained_offline_snapshot_request(
            "Implement collect_selected_meshes in blender_pipeline/selection.py. "
            "This offline helper receives iterable Blender mapping snapshots."
        ))

    def test_explicit_pure_python_unreal_plan(self) -> None:
        self.assertTrue(_is_self_contained_offline_snapshot_request(
            "Implement build_import_plan in unreal_pipeline/import_plan.py. "
            "This pure-Python helper prepares Unreal import plans."
        ))

    def test_real_host_api_call_requires_grounding(self) -> None:
        self.assertFalse(_is_self_contained_offline_snapshot_request(
            "Implement an offline helper in blender_pipeline/selection.py that "
            "calls bpy.ops.export_scene.fbx on selected objects."
        ))

    def test_unqualified_export_is_not_assumed_offline(self) -> None:
        self.assertFalse(_is_self_contained_offline_snapshot_request(
            "Export selected Maya meshes with existing project functions in maya_pipeline/export.py."
        ))


if __name__ == "__main__":
    unittest.main()
