"""Behavioral checks for the Garden viewport and structured asset inspector."""

from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget
from PySide6.QtGui import QPixmap

from tech_connector.game_engine.assets import AssetDatabase, builtin_asset_type_registry
from tech_connector.ui.game_engine.asset_editor_workspace import DedicatedAssetEditor
from tech_connector.ui.game_engine.asset_structure_view import (
    AssetStructureViewerWidget, has_structure, structure_rows,
)
from tech_connector.ui.dcc_viewer.mesh_painter.widget import ThreeDMeshPainterViewport
from tech_connector.ui.game_engine.engine_workspace import EngineWorkspaceWindow, GARDEN_FEATURE_CAPABILITIES


class GardenViewportAndStructureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_former_garden_features_are_present_in_the_single_world_editor(self) -> None:
        missing = {
            group: [name for name in capabilities if not callable(getattr(ThreeDMeshPainterViewport, name, None))]
            for group, capabilities in GARDEN_FEATURE_CAPABILITIES.items()
        }
        self.assertTrue(GARDEN_FEATURE_CAPABILITIES)
        self.assertFalse({group: names for group, names in missing.items() if names})

    def test_feature_migration_report_is_machine_checkable(self) -> None:
        with TemporaryDirectory() as directory:
            window = EngineWorkspaceWindow(Path(directory), viewport_factory=lambda parent: QWidget(parent))
            try:
                for capabilities in GARDEN_FEATURE_CAPABILITIES.values():
                    for name in capabilities:
                        setattr(window.viewport, name, lambda: None)
                report = window.garden_feature_migration_report()
                self.assertTrue(report["complete"])
                self.assertTrue(report["single_viewport"])
                self.assertTrue(all(group["complete"] for group in report["groups"].values()))
            finally:
                window.close()

    def test_embedded_garden_does_not_auto_present_recovery_surface(self) -> None:
        previous_platform = os.environ.pop("QT_QPA_PLATFORM", None)
        calls = []

        class ProbeWorkspace(EngineWorkspaceWindow):
            def _show_startup_recovery_if_needed(self):
                calls.append("recovery")
                return False

        try:
            with TemporaryDirectory() as directory:
                window = ProbeWorkspace(
                    Path(directory), embedded=True,
                    viewport_factory=lambda parent: QWidget(parent),
                )
                try:
                    window.show()
                    self.app.processEvents()
                    self.app.processEvents()
                    self.assertEqual([], calls)
                finally:
                    window.close()
        finally:
            if previous_platform is not None:
                os.environ["QT_QPA_PLATFORM"] = previous_platform

    def test_viewport_has_space_and_focus_restores_prior_docks(self) -> None:
        with TemporaryDirectory() as directory:
            window = EngineWorkspaceWindow(Path(directory), viewport_factory=lambda parent: QWidget(parent))
            try:
                window.resize(1400, 900)
                window.show()
                self.app.processEvents()
                self.app.processEvents()
                # The viewport-first default keeps Content Browser closed.
                # Explicitly request it before testing focus restoration.
                window.show_content_browser()
                self.app.processEvents()
                before = window.viewport.size()
                self.assertGreater(before.width(), 700)
                self.assertGreater(before.height(), 400)
                window.details_dock.hide()
                self.app.processEvents()
                window.toggle_viewport_focus()
                self.app.processEvents()
                self.assertGreater(window.viewport.width(), before.width())
                self.assertGreater(window.viewport.height(), before.height())
                self.assertFalse(window.content_dock.isVisible())
                window.toggle_viewport_focus()
                self.app.processEvents()
                self.assertTrue(window.world_outliner_dock.isVisible())
                self.assertTrue(window.content_dock.isVisible())
                self.assertFalse(window.details_dock.isVisible())
            finally:
                window.close()

    def test_short_embedded_layout_collapses_and_restores_content_browser(self) -> None:
        with TemporaryDirectory() as directory:
            window = EngineWorkspaceWindow(Path(directory), viewport_factory=lambda parent: QWidget(parent))
            try:
                window.resize(1400, 900)
                window.show()
                self.app.processEvents()
                window.show_content_browser()
                self.app.processEvents()
                window.resize(1400, 460)
                self.app.processEvents()
                self.app.processEvents()
                self.assertFalse(window.content_dock.isVisible())
                self.assertGreater(window.viewport.height(), 350)
                window.resize(1400, 900)
                self.app.processEvents()
                self.app.processEvents()
                self.assertTrue(window.content_dock.isVisible())
                self.assertLessEqual(window.content_dock.height(), 230)
            finally:
                window.close()

    def test_structure_projects_components_and_authored_transforms(self) -> None:
        values = {
            "entities": [{"name": "Hero", "transform": {"location": [1, 2, 3]},
                          "components": [{"name": "Camera", "translation": [0, 2, 0]}]},
                         {"name": "Sidekick", "components": [{"name": "Camera"}]}],
            "transform": {"scale": [2, 2, 2]},
        }
        self.assertTrue(has_structure(values))
        rows, truncated = structure_rows(values)
        self.assertFalse(truncated)
        self.assertEqual([row["kind"] for row in rows],
                         ["entity", "component", "entity", "component", "transform"])
        self.assertEqual(rows[1]["parent"], "Hero")
        self.assertEqual(rows[3]["parent"], "Sidekick")
        self.assertNotEqual(rows[1]["key"], rows[3]["key"])
        viewer = AssetStructureViewerWidget()
        viewer.load_structure(values)
        self.assertEqual(viewer.tree.topLevelItemCount(), 2)
        viewer.close()

    def test_control_rig_opens_linked_skeleton_structure(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            skeleton_id = "tc.asset.0123456789abcdef01234567"
            skeleton = root / "test.skeleton.tcasset"
            skeleton.write_text(json.dumps({"type_id": "tc.skeleton", "properties": {"bones": [
                {"name": "root", "reference_translation": [0, 0, 0]},
                {"name": "hand", "parent": "root", "reference_translation": [1, 0, 0]},
            ]}}), encoding="utf-8")
            rig = root / "test.controlrig.tcasset"
            rig.write_text(json.dumps({"type_id": "tc.control_rig", "properties": {
                "skeleton_id": skeleton_id,
                "controls": [{"name": "hand_ctrl", "bone": "hand", "shape": "cube"}],
                "graph": {"nodes": [], "connections": []},
            }}), encoding="utf-8")
            database = AssetDatabase(root / "assets.sqlite3")
            database.register_asset(skeleton, "tc.skeleton", asset_id=skeleton_id)
            record = database.register_asset(rig, "tc.control_rig")
            editor = DedicatedAssetEditor(root, database, builtin_asset_type_registry())
            try:
                self.assertTrue(editor.open_asset(record.asset_id))
                self.assertEqual(editor.pages.tabText(0), "Structure")
                viewer = editor.pages.widget(0).findChild(AssetStructureViewerWidget)
                self.assertIsNotNone(viewer)
                self.assertEqual(len(viewer.viewport._bones), 2)
                self.assertEqual(len(viewer.viewport._controls), 1)
                self.assertIn("control:hand_ctrl", viewer._items)
                viewer.tree.setCurrentItem(viewer._items["control:hand_ctrl"])
                self.assertEqual(viewer.viewport._selected, "hand")
                self.assertEqual(viewer.viewport._selected_control, "hand_ctrl")
                viewer.viewport.resize(500, 400)
                viewer.viewport.render(QPixmap(500, 400))
            finally:
                editor.close()
            window = EngineWorkspaceWindow(root, database=database,
                                           viewport_factory=lambda parent: QWidget(parent))
            try:
                window.resize(1400, 900)
                window.show()
                self.app.processEvents()
                self.app.processEvents()
                self.assertTrue(window.open_asset_id(record.asset_id))
                self.app.processEvents()
                self.assertEqual(window.width(), 1400)
                self.assertGreater(window.viewport.x(), 0)
                self.assertGreater(window.viewport.width(), 600)
                self.assertGreaterEqual(window.asset_editor_dock.width(), 500)
                dock_viewer = window.asset_editor.findChild(AssetStructureViewerWidget)
                self.assertIsNotNone(dock_viewer)
                self.assertGreater(dock_viewer.width(), 400)
                self.assertGreaterEqual(dock_viewer.viewport.width(), 200)
                self.assertFalse(window.asset_editor.properties.isVisible())
                window.asset_editor.properties_toggle.setChecked(True)
                self.app.processEvents()
                self.assertTrue(window.asset_editor.properties.isVisible())
                window.asset_editor.properties_toggle.setChecked(False)
                window.toggle_viewport_focus()
                self.app.processEvents()
                self.assertGreater(window.viewport.width(), 1000)
                window.toggle_viewport_focus()
                self.app.processEvents()
                self.assertTrue(window.asset_editor_dock.isVisible())
                self.assertGreater(window.viewport.width(), 600)
            finally:
                window.close()


if __name__ == "__main__":
    unittest.main()
