"""A same-owner malformed-input clause can authorize a schema rejection proof."""

import unittest

from tech_connector.services.project_edit_workflow_part_06 import (
    _ephemeral_harness_behavior_contract_errors,
)


HARNESS = '''__TECH_CONNECTOR_BEHAVIOR_BINDINGS__ = {"test_schema": ["R6_B01"]}
import unittest
from sample.rows import collect_rows
class RowTests(unittest.TestCase):
    def test_schema(self):
        with self.assertRaises(ValueError):
            collect_rows([{"type": None, "selected": True, "hidden": False}])
'''
PRODUCTION = "def collect_rows(rows):\n    return rows\n"
SCHEMA = {
    "behavior_id": "R6_B01",
    "test_name": "test_schema",
    "requirement_text": "Require type to be a string and selected/hidden to be strict bools.",
    "owner_execution": {"callable_name": "collect_rows"},
}


def proof_errors(contracts, prompt=""):
    return _ephemeral_harness_behavior_contract_errors(
        HARNESS, contracts,
        generated_files=[("sample/rows.py", "", PRODUCTION)],
        request_prompt=prompt,
    )


class SchemaRejectionProofPairTests(unittest.TestCase):
    def test_same_owner_malformed_rejection_authorizes_schema_fixture(self):
        errors = proof_errors([SCHEMA, {
            "behavior_id": "R7_B01",
            "requirement_text": "Reject malformed rows with ValueError.",
            "owner_execution": {"callable_name": "collect_rows"},
        }])
        self.assertFalse(any("invents assertRaises" in e for e in errors), errors)

    def test_unrelated_owner_does_not_authorize_rejection(self):
        errors = proof_errors([SCHEMA, {
            "behavior_id": "R7_B01",
            "requirement_text": "Reject malformed rows with ValueError.",
            "owner_execution": {"callable_name": "other_rows"},
        }])
        self.assertTrue(any("invents assertRaises" in e for e in errors), errors)

    def test_full_request_authorizes_sharded_schema_fixture(self):
        errors = proof_errors([SCHEMA], prompt=(
            "Require type to be a string and selected/hidden strict bools; "
            "reject malformed rows with ValueError."
        ))
        self.assertFalse(any("invents assertRaises" in e for e in errors), errors)


if __name__ == "__main__":
    unittest.main()
