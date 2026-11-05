"""Generated cleanup proofs must use only the requested observable behavior."""

from __future__ import annotations

import unittest

from tech_connector.services.project_edit_workflow_part_06 import (
    _repair_ephemeral_literal_oracles,
)


PROMPT = (
    "Keep active_asset_names(records) as the public API. Each record must be a "
    "mapping with a nonblank string name and a strict bool active field; reject "
    "malformed records with ValueError. Return a tuple of active asset names in "
    "input order, keeping the first active spelling of case-insensitive duplicates. "
    "A disabled record must not reserve its name."
)


class ActiveAssetProofOracleTests(unittest.TestCase):
    def test_literal_expected_names_follow_all_active_records(self) -> None:
        source = '''def test_disabled_name_does_not_reserve(self):
    records = [{'name': 'asset1', 'active': False},
               {'name': 'asset1', 'active': True},
               {'name': 'asset3', 'active': True}]
    verified_call_result = active_asset_names(records)
    expected_result = ('asset1',)
    self.assertEqual(verified_call_result, expected_result)
'''
        repaired, notes = _repair_ephemeral_literal_oracles(source, PROMPT)
        self.assertIn("('asset1', 'asset3')", repaired)
        self.assertIn("project order", " ".join(notes))

    def test_contract_sentence_is_not_an_exact_exception_message(self) -> None:
        source = '''def test_malformed_name(self):
    with self.assertRaises(ValueError) as context:
        active_asset_names([{'name': ' ', 'active': True}])
    self.assertIn('Each record must be a mapping with a nonblank string name and a strict bool active field', str(context.exception))
'''
        repaired, notes = _repair_ephemeral_literal_oracles(source, PROMPT)
        self.assertNotIn("self.assertIn", repaired)
        self.assertIn("removed unrequested exact exception message", " ".join(notes))


if __name__ == "__main__":
    unittest.main()
