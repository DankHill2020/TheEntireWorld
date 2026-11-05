"""Cloud ownership batching preserves exact manifest validation and local routing."""

from __future__ import annotations

import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tech_connector.services import project_edit_workflow_runner_planning as planning


class CloudChunkPlanBatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.plan = SimpleNamespace(prompt="Edit the selected Blender and Maya helpers")
        self.manifest = [
            {"path": "blender_tools/mesh.py", "public_symbols": ["make_lod"]},
            {"path": "maya_tools/rig.py", "public_symbols": ["validate_joints"]},
        ]
        self.unresolved = [
            {"id": "R1", "text": "make_lod must preserve selected meshes"},
            {"id": "R2", "text": "validate_joints must reject duplicate names"},
            {"id": "R3", "text": "make_lod must preserve material slots"},
        ]

    def call_batch(self, *, cloud_active: bool = True):
        return planning._try_cloud_chunk_plan_batch(
            cloud_active=cloud_active,
            unresolved=self.unresolved,
            plan=self.plan,
            manifest=self.manifest,
            grounding_packet={},
            selected_model="openai:gpt-6.1-sol",
            settings={},
            timeout=90,
        )

    def test_complete_batch_uses_one_call_and_exact_owners(self) -> None:
        response = json.dumps({"assignments": [
            {"requirement_id": "R1", "declaration_ids": ["D1_1"]},
            {"requirement_id": "R2", "declaration_ids": ["D2_1"]},
            {"requirement_id": "R3", "declaration_ids": ["D1_1"]},
        ]})
        with patch.object(planning._deps, "_query_stage", return_value=(response, {})) as query:
            assignments, timing, errors = self.call_batch()
        self.assertEqual(query.call_count, 1)
        self.assertEqual(errors, [])
        self.assertEqual([row["requirement_id"] for row in assignments], ["R1", "R2", "R3"])
        self.assertEqual(timing["requirement_count"], 3)
        self.assertEqual(timing["owner"], "cloud_requirement_batch")

    def test_incomplete_or_invented_batch_is_rejected_whole(self) -> None:
        for rows in (
            [{"requirement_id": "R1", "declaration_ids": ["D1_1"]}],
            [
                {"requirement_id": "R1", "declaration_ids": ["D1_1"]},
                {"requirement_id": "R2", "declaration_ids": ["made_up"]},
                {"requirement_id": "R3", "declaration_ids": ["D1_1"]},
            ],
        ):
            with self.subTest(rows=rows), patch.object(
                planning._deps, "_query_stage",
                return_value=(json.dumps({"assignments": rows}), {}),
            ):
                assignments, _timing, errors = self.call_batch()
                self.assertEqual(assignments, [])
                self.assertTrue(errors)

    def test_local_and_single_requirement_keep_existing_path(self) -> None:
        with patch.object(planning._deps, "_query_stage") as query:
            self.assertIsNone(self.call_batch(cloud_active=False))
            self.unresolved = self.unresolved[:1]
            self.assertIsNone(self.call_batch())
        query.assert_not_called()

    def test_larger_plan_is_bounded_without_omitting_a_requirement(self) -> None:
        requirements = [
            {"id": f"R{index}", "text": "Assign exact owner"}
            for index in range(1, 13)
        ]
        groups = planning._cloud_requirement_groups(requirements)
        self.assertEqual([len(group) for group in groups], [8, 4])
        self.assertEqual(
            [row["id"] for group in groups for row in group],
            [row["id"] for row in requirements],
        )

    def test_twelve_requirements_use_two_validated_cloud_calls(self) -> None:
        requirements = [
            {"id": f"R{index}", "text": f"make_lod must handle case {index}"}
            for index in range(1, 13)
        ]

        def answer(stage, **_kwargs):
            owner = next(
                row["declaration_id"]
                for row in stage.metadata["declarations"]
                if row["owner"] == "make_lod"
            )
            return json.dumps({"assignments": [
                {"requirement_id": row["requirement_id"], "declaration_ids": [owner]}
                for row in stage.metadata["requirements"]
            ]}), {}

        with patch.object(planning._deps, "_query_stage", side_effect=answer) as query:
            assignments, timings, failures = planning._resolve_cloud_requirement_groups(
                cloud_active=True,
                unresolved=requirements,
                plan=self.plan,
                manifest=self.manifest,
                grounding_packet={},
                selected_model="openai:gpt-6.1-sol",
                settings={},
                timeout=90,
            )
        self.assertEqual(query.call_count, 2)
        self.assertEqual([row["requirement_id"] for row in assignments],
                         [row["id"] for row in requirements])
        self.assertEqual([row["requirement_count"] for row in timings], [8, 4])
        self.assertEqual(failures, 0)


if __name__ == "__main__":
    unittest.main()
