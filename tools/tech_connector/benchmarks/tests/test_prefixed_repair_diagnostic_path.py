"""Repair diagnostics may include owner/scope metadata before a Windows path."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tech_connector.services.project_edit_workflow_part_04 import _repair_explicit_boundary_contracts


class PrefixedRepairDiagnosticPathTests(unittest.TestCase):
    def test_prefixed_diagnostic_does_not_crash_path_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = str(Path(temporary) / "frame_range.py")
            source = "def export_frames(start_frame, end_frame=None):\n    return ()\n"
            error = (
                f"[owner:export_frames] [repair-scope:class] {path}:export_frames: "
                "approved behavior is unchanged"
            )
            files, notes = _repair_explicit_boundary_contracts([(path, source, source)], [error])
            self.assertEqual(files, [(path, source, source)])
            self.assertEqual(notes, [])


if __name__ == "__main__":
    unittest.main()
