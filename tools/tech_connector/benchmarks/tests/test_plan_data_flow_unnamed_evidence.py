"""An unnamed index fragment cannot become a required callable binding."""

from __future__ import annotations

import unittest

from tech_connector.services.plan_data_flow_contract_service import (
    materialize_plan_data_flow_contracts,
)


class UnnamedEvidenceTests(unittest.TestCase):
    def test_top_level_function_task_is_not_labeled_as_method(self) -> None:
        plan = {"chunks": [{
            "path": "maya_tools/Rigging/mocap/setup_hik.py",
            "owner": "t_pose_quadruped",
            "kind": "function",
            "requirements": [{"id": "R1", "text": "Create the T-pose."}],
            "method_tasks": [{
                "name": "t_pose_quadruped",
                "signature": "def t_pose_quadruped(root_joint=None)",
                "requirement_ids": ["R1"],
            }],
        }]}

        result = materialize_plan_data_flow_contracts(plan)

        self.assertEqual(result["hard_errors"], [])
        surface = result["callable_surfaces"][0]
        self.assertEqual(surface["qualified_name"], "t_pose_quadruped")
        self.assertEqual(surface["access_kind"], "function")

    def test_class_method_task_keeps_qualified_method_identity(self) -> None:
        plan = {"chunks": [{
            "path": "maya_tools/Rigging/mocap/setup_hik.py",
            "owner": "QuadrupedRig",
            "kind": "class",
            "requirements": [],
            "method_tasks": [{
                "name": "apply_t_pose",
                "signature": "def apply_t_pose(self, root_joint=None)",
                "requirement_ids": [],
            }],
        }]}

        result = materialize_plan_data_flow_contracts(plan)

        surface = result["callable_surfaces"][0]
        self.assertEqual(
            surface["qualified_name"], "QuadrupedRig.apply_t_pose"
        )
        self.assertEqual(surface["access_kind"], "method")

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
