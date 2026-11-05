"""A reported traceback describes the old failure, not a required result."""

from __future__ import annotations

import unittest

from tech_connector.services.project_edit_workflow_part_06 import _is_historical_failure_context


class HistoricalCrashProofScopeTests(unittest.TestCase):
    def test_reported_crash_is_context(self) -> None:
        self.assertTrue(_is_historical_failure_context(
            "A Maya export with start_frame=10 and end_frame=None crashes in export_frames "
            "with TypeError: '<' not supported."
        ))

    def test_requested_rejection_remains_a_proof(self) -> None:
        self.assertFalse(_is_historical_failure_context(
            "Reject bool bounds with TypeError and prevent the export from crashing."
        ))
        self.assertFalse(_is_historical_failure_context(
            "The function must raise ValueError for reversed bounds."
        ))


if __name__ == "__main__":
    unittest.main()
