"""Local traceback fixes must not pull unrelated shared DCC APIs into the plan."""

from __future__ import annotations

import unittest

from tech_connector.services.project_edit_workflow_runner_planning import _is_self_contained_traceback_fix


class TracebackGroundingScopeTests(unittest.TestCase):
    def test_named_local_file_and_traceback_is_self_contained(self) -> None:
        prompt = (
            "Debug connector/dcc/frame_range.py. A Maya export with end_frame=None "
            "crashes with TypeError in export_frames. Return inclusive frame integers."
        )
        self.assertTrue(_is_self_contained_traceback_fix(prompt))

    def test_explicit_host_api_call_still_needs_grounding(self) -> None:
        prompt = (
            "Debug blender_tools/io.py after a TypeError. Use the existing Blender host API "
            "to export the selected mesh."
        )
        self.assertFalse(_is_self_contained_traceback_fix(prompt))


if __name__ == "__main__":
    unittest.main()
