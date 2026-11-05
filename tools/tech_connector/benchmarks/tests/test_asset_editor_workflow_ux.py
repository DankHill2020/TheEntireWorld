from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from tech_connector.game_engine.assets import builtin_asset_type_registry
from tech_connector.ui.game_engine.asset_editor_workspace import (
    AssetWorkflowGuide,
    DedicatedAssetEditor,
    EDITOR_PAGES,
)


class AssetEditorWorkflowUxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_every_registered_asset_type_has_plain_language_workflow(self) -> None:
        registry = builtin_asset_type_registry()
        guide = AssetWorkflowGuide()
        try:
            for descriptor in registry.all():
                guide.load_asset(descriptor, "authored")
                purpose = guide.purpose_label.text()
                steps = guide.steps_label.text()
                outcome = guide.outcome_label.text()
                self.assertTrue(purpose.strip(), descriptor.type_id)
                self.assertIn("WORKFLOW", steps, descriptor.type_id)
                self.assertGreaterEqual(steps.count("→"), 2, descriptor.type_id)
                self.assertIn("RESULT", outcome, descriptor.type_id)
                self.assertIn("Readiness:", outcome, descriptor.type_id)
                self.assertIn("Runtime update:", outcome, descriptor.type_id)
        finally:
            guide.close()

    def test_imported_and_read_only_assets_explain_ownership(self) -> None:
        descriptor = builtin_asset_type_registry().require("tc.static_mesh")
        guide = AssetWorkflowGuide()
        try:
            guide.load_asset(descriptor, "import")
            self.assertIn("Reimport Source", guide.purpose_label.text())
            guide.load_asset(descriptor, "readonly")
            self.assertIn("read-only", guide.purpose_label.text())
            self.assertIn("convert a TC asset", guide.purpose_label.text())
        finally:
            guide.close()

    def test_every_declared_editor_page_has_actionable_guidance(self) -> None:
        registry = builtin_asset_type_registry()
        self.assertEqual(
            {descriptor.type_id for descriptor in registry.all()},
            set(EDITOR_PAGES),
            "Every registered asset type must have an intentional editor journey.",
        )
        for type_id, pages in EDITOR_PAGES.items():
            family = registry.require(type_id).family
            for index, page in enumerate(pages):
                guidance = DedicatedAssetEditor._page_task_guidance(
                    type_id, family, page, index, len(pages),
                )
                self.assertIn(f"STEP {index + 1} OF {len(pages)}", guidance)
                self.assertGreater(len(guidance), 60)
                self.assertTrue(guidance.endswith("."), (type_id, page, guidance))


if __name__ == "__main__":
    unittest.main()
