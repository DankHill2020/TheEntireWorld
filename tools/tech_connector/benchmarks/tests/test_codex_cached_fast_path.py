"""An unchanged approved Codex plan skips the repeated planning phases."""

from __future__ import annotations

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tech_connector.services.project_edit_workflow_part_01 import (
    ProjectEditWorkflowResult,
)
from tech_connector.services.project_edit_workflow_part_10 import (
    _ProjectEditWorkflowRunner,
)


class CodexCachedFastPathTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = str(Path(folder.name).resolve())
        self.runner = _ProjectEditWorkflowRunner(
            "Edit blender_tools/mesh.py",
            project_root=self.root,
            active_path="",
            selected_model="openai:gpt-6.1-sol",
            settings={},
            timeout=90,
            dry_run=True,
            max_attempts=2,
            status_callback=None,
            approved_plan_id="a" * 64,
            plan_only=False,
            original_prompt="Edit blender_tools/mesh.py",
        )
        self.route = SimpleNamespace(
            cloud_active=True, provider="openai", transport="account",
            model="gpt-6.1-sol",
        )

    def test_valid_cached_plan_returns_before_planning(self) -> None:
        cached = {
            "implementation_plan": {"chunks": []},
            "manifest": [{"path": "blender_tools/mesh.py"}],
            "requirement_ledger": [{"id": "R1", "text": "Edit Blender mesh"}],
        }
        expected = ProjectEditWorkflowResult(ok=True, status="preview_ok")
        with patch(
            "tech_connector.services.llm_router_service.resolve_llm_provider_route",
            return_value=self.route,
        ), patch(
            "tech_connector.services.implementation_plan_quality_service.load_approved_plan_candidate",
            return_value=cached,
        ) as load, patch(
            "tech_connector.services.project_edit_codex_preview_service.try_codex_cloud_preview",
            return_value=expected,
        ) as preview, patch.object(
            self.runner, "_run_planning_phase",
        ) as planning:
            result = self.runner.run()
        self.assertIs(result, expected)
        planning.assert_not_called()
        self.assertEqual(load.call_args.kwargs["prompt"],
                         "Edit blender_tools/mesh.py")
        staged = preview.call_args.args[0]
        self.assertEqual(staged.manifest, cached["manifest"])
        self.assertEqual(staged.timings[0]["stage"], "approved_plan_cache")

    def test_other_transport_does_not_load_approved_plan(self) -> None:
        self.route.transport = "api_key"
        with patch(
            "tech_connector.services.llm_router_service.resolve_llm_provider_route",
            return_value=self.route,
        ), patch(
            "tech_connector.services.implementation_plan_quality_service.load_approved_plan_candidate",
        ) as load:
            self.assertIsNone(self.runner._try_approved_codex_fast_path())
        load.assert_not_called()

    def test_stale_or_unavailable_approval_uses_regular_workflow(self) -> None:
        with patch(
            "tech_connector.services.llm_router_service.resolve_llm_provider_route",
            return_value=self.route,
        ), patch(
            "tech_connector.services.implementation_plan_quality_service.load_approved_plan_candidate",
            return_value=None,
        ), patch(
            "tech_connector.services.project_edit_codex_preview_service.try_codex_cloud_preview",
        ) as preview:
            self.assertIsNone(self.runner._try_approved_codex_fast_path())
        preview.assert_not_called()


if __name__ == "__main__":
    unittest.main()
