"""Deduplication proof uses the requested active/enabled eligibility field."""

from __future__ import annotations

import unittest

from tech_connector.services.project_edit_workflow_part_06 import _duplicate_status_field


class DuplicateStatusProofFieldTests(unittest.TestCase):
    def test_active_asset_contract(self) -> None:
        self.assertEqual(_duplicate_status_field(
            "Return active names, keeping the first active spelling of case-insensitive duplicates."
        ), "active")

    def test_enabled_export_contract(self) -> None:
        self.assertEqual(_duplicate_status_field(
            "For case-insensitive duplicates the first enabled spelling wins."
        ), "enabled")


if __name__ == "__main__":
    unittest.main()
