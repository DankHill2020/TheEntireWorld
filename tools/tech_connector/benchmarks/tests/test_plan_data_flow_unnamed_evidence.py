"""An unnamed index fragment cannot become a required callable binding."""

from __future__ import annotations

import unittest

from tech_connector.services.plan_data_flow_contract_service import (
    materialize_plan_data_flow_contracts,
)


class UnnamedEvidenceTests(unittest.TestCase):
    def test_unnamed_selected_fragment_is_ignored(self) -> None:
        plan = {"chunks": [{
            "path": "blender_tools/mesh.py",
            "owner": "normalized_bevel_segments",
            "requirements": [],
            "evidence": [{
                "selected_for_generation": True,
                "qualified_name": "",
                "signature": "auto_skin_mesh(",
                "access_kind": "callable",
            }],
        }]}
        result = materialize_plan_data_flow_contracts(plan)
        self.assertEqual(result["hard_errors"], [])
        self.assertEqual(result["summary"]["selected_callable_count"], 0)

    def test_named_malformed_selected_api_still_fails(self) -> None:
        plan = {"chunks": [{
            "path": "blender_tools/mesh.py",
            "owner": "normalized_bevel_segments",
            "requirements": [],
            "evidence": [{
                "selected_for_generation": True,
                "qualified_name": "maya_tools.Rigging.auto_skinner.auto_skin_mesh",
                "signature": "auto_skin_mesh(",
                "access_kind": "callable",
            }],
        }]}
        result = materialize_plan_data_flow_contracts(plan)
        self.assertTrue(result["hard_errors"])


if __name__ == "__main__":
    unittest.main()
