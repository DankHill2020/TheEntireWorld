from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter, sleep
import unittest
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget

from tech_connector.game_engine.assets.competitive_readiness_service import (
    COMPETITIVE_READINESS_SCHEMA,
    build_competitive_readiness_report,
    format_competitive_readiness_report,
)
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.ui.game_engine.engine_workspace import EngineWorkspaceWindow, GardenGameHome
from tech_connector.ui.game_engine.production_tools import LaunchReadinessPanel
from tech_connector.game_engine.assets import AssetDatabase
from tech_connector.game_engine.integration.launch_readiness_service import (
    LaunchReadinessAuditCanceled,
    audit_launch_readiness,
)
from tech_connector.services.prompt.prompt_route_service import classify_prompt_route


class CompetitiveReadinessExperienceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    @staticmethod
    def _capability_report() -> dict:
        return {
            "asset_type_count": 267,
            "editor_operation_count": 483,
            "maturity_counts": {
                "authoring_preview": 2,
                "runtime_ready": 253,
                "production_ready": 12,
                "production_ready": 0,
            },
            "unavailable_declared_operations": [],
        }

    def test_report_describes_complete_user_jobs_without_claiming_parity(self) -> None:
        report = build_competitive_readiness_report(self._capability_report())

        self.assertEqual(COMPETITIVE_READINESS_SCHEMA, report["schema"])
        self.assertFalse(report["standalone_replacement_ready"])
        self.assertEqual(0, report["evidence"]["production_ready_asset_type_count"])
        workflows = {item["id"]: item for item in report["workflows"]}
        self.assertEqual("usable", workflows["create_and_prototype"]["status"])
        self.assertEqual("external_host_required", workflows["produce_dcc_content"]["status"])
        self.assertEqual("not_qualified", workflows["ship_and_support"]["status"])
        self.assertIn("Maya or Blender", workflows["produce_dcc_content"]["external_tools_recommended"])
        self.assertEqual("open_dcc_authoring", workflows["produce_dcc_content"]["ui_action"])
        self.assertEqual("open_build_and_deploy", workflows["ship_and_support"]["ui_action"])

    def test_editor_api_exposes_readiness_as_a_declared_versioned_operation(self) -> None:
        with TemporaryDirectory() as directory:
            editor = TCEditorAPI(Path(directory))
            self.assertIn("competitive_readiness_report", editor.capability_contract()["launch_operations"])
            report = editor.competitive_readiness_report()
            self.assertEqual(COMPETITIVE_READINESS_SCHEMA, report["schema"])
            self.assertIn("workflows", report)

    def test_game_home_renders_the_shared_readiness_contract(self) -> None:
        home = GardenGameHome()
        try:
            home.set_competitive_readiness(
                build_competitive_readiness_report(self._capability_report())
            )
            prototype_status, _detail = home.readiness_lanes["create_and_prototype"]
            dcc_status, _detail = home.readiness_lanes["produce_dcc_content"]
            ship_status, _detail = home.readiness_lanes["ship_and_support"]
            self.assertEqual("Ready to explore", prototype_status.text())
            self.assertEqual("DCC host required", dcc_status.text())
            self.assertEqual("Not shipping-ready", ship_status.text())
            self.assertEqual("Review Readiness…", home.readiness_button.text())
        finally:
            home.close()

    def test_game_home_scrolls_instead_of_crushing_cards_when_chat_is_expanded(self) -> None:
        home = GardenGameHome()
        try:
            home.resize(1200, 430)
            home.show()
            self.app.processEvents()

            self.assertGreater(home.home_scroll.verticalScrollBar().maximum(), 0)
            self.assertGreaterEqual(home.level_card.height(), 76)
            self.assertGreaterEqual(home.readiness_frame.height(), 96)
            self.assertGreaterEqual(home.make_template_button.height(), 44)

            home.resize(1200, 760)
            self.app.processEvents()
            self.assertEqual(0, home.home_scroll.verticalScrollBar().maximum())
        finally:
            home.close()

    def test_launch_readiness_shows_user_workflows_and_audits_off_ui_thread(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            panel = LaunchReadinessPanel(root, database, auto_refresh=False)
            try:
                self.assertEqual(4, panel.workflow_table.rowCount())
                requested_actions: list[str] = []
                panel.workflowActionRequested.connect(requested_actions.append)
                panel.workflow_table.selectRow(1)
                self.app.processEvents()
                self.assertTrue(panel.workflow_action_button.isEnabled())
                self.assertTrue(panel.open_selected_workflow())
                self.assertEqual(["open_dcc_authoring"], requested_actions)

                def audit(*, production: bool = False, cancel_requested=None) -> dict:
                    sleep(0.05)
                    return {
                        "schema": "tech_connector.launch_readiness.v1",
                        "status": "blocked",
                        "production": production,
                        "blocking_gates": ["playable_project_qualification"],
                        "gates": [{
                            "gate": "playable_project_qualification",
                            "status": "blocked",
                            "blockers": ["qualification receipt is missing"],
                            "remediation": ["Run playable-project qualification."],
                            "evidence": {},
                        }],
                    }

                panel.api.audit_launch_readiness = audit
                started = perf_counter()
                panel.refresh()
                self.assertLess(perf_counter() - started, 0.04)
                self.assertFalse(panel.refresh_button.isEnabled())
                deadline = perf_counter() + 2.0
                while panel._worker is not None and perf_counter() < deadline:
                    self.app.processEvents()
                    sleep(0.005)
                self.app.processEvents()
                self.assertIsNone(panel._worker)
                self.assertEqual(1, panel.gates.rowCount())
                self.assertIn("BLOCKED", panel.summary.text())
                self.assertTrue(panel.refresh_button.isEnabled())
            finally:
                panel.close()

    def test_workspace_routes_readiness_workflows_into_existing_tools(self) -> None:
        with TemporaryDirectory() as directory:
            window = EngineWorkspaceWindow(
                Path(directory), viewport_factory=lambda parent: QWidget(parent),
            )
            try:
                self.assertTrue(window.open_competitive_workflow("open_dcc_authoring"))
                self.assertEqual("dcc", window._authoring_context)
                self.assertTrue(window.open_competitive_workflow("open_engine_authoring"))
                self.assertEqual("engine", window._authoring_context)
                self.assertFalse(window.content_dock.isHidden())
                self.assertTrue(window.open_competitive_workflow("open_build_and_deploy"))
                self.assertFalse(window.build_dock.isHidden())
            finally:
                window.close()

    def test_launch_readiness_audit_honors_safe_boundary_cancellation(self) -> None:
        with TemporaryDirectory() as directory:
            with pytest.raises(LaunchReadinessAuditCanceled):
                audit_launch_readiness(directory, cancel_requested=lambda: True)

    def test_natural_prompts_route_to_readiness_and_template_api_operations(self) -> None:
        roots = [str(Path.cwd())]
        template = classify_prompt_route(
            "Create a fighting game template named Arena", project_roots=roots,
        )
        self.assertEqual("native_engine_capability", template.route)
        self.assertEqual("native.create_game_project_from_template", template.target_identifier)
        self.assertEqual("fighting", template.keyword_args["template_id"])
        self.assertEqual("versus", template.keyword_args["variant_id"])
        self.assertEqual("Arena", template.keyword_args["project_name"])
        self.assertTrue(template.requires_confirmation)

        readiness = classify_prompt_route(
            "What is missing before this game is production ready?", project_roots=roots,
        )
        self.assertEqual("native.competitive_readiness_report", readiness.target_identifier)
        self.assertEqual("read_only", readiness.mutation_scope)
        self.assertFalse(readiness.requires_confirmation)

        audit = classify_prompt_route(
            "Run launch readiness for the current game project", project_roots=roots,
        )
        self.assertEqual("native.audit_launch_readiness", audit.target_identifier)
        self.assertEqual("read_only", audit.mutation_scope)
        self.assertFalse(audit.requires_confirmation)

    def test_readiness_prompt_formatter_returns_workflows_and_next_actions(self) -> None:
        text = format_competitive_readiness_report(
            build_competitive_readiness_report(self._capability_report())
        )
        self.assertIn("## Competitive readiness", text)
        self.assertIn("### Produce DCC content", text)
        self.assertIn("Still recommended today: Maya or Blender", text)
        self.assertIn("Next:", text)


if __name__ == "__main__":
    unittest.main()
