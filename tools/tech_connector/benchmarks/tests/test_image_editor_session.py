"""Offscreen checks for retaining Ophanim's layered document across reopen."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, r"C:\depot\tools")

from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import QApplication

from tech_connector.ui.image_viewer.canvas import LayerStack
from tech_connector.ui.image_viewer.editor import ImageEditorWidget


class ImageEditorSessionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_reopen_recovers_layer_list_and_unsaved_state(self):
        with tempfile.TemporaryDirectory() as folder:
            session = str(Path(folder) / "session.tcimg")
            project = str(Path(folder) / "art.tcimg")
            first = ImageEditorWidget(session_path=session)
            first.stack = LayerStack(60, 30)
            first.stack.add_layer(name="Base", fill_color=QColor("#112233"))
            first.update_layer_list_ui()
            first.add_text_layer("Keep me", 3, 4)
            first.project_path = project
            self.assertTrue(first.dirty)
            self.assertTrue(first.persist_session())
            self.assertEqual(first.layer_list.count(), 2)
            first.close()

            reopened = ImageEditorWidget(session_path=session)
            try:
                self.assertEqual(reopened.layer_list.count(), 2)
                self.assertEqual(reopened.stack.active_layer.smart_data["text"], "Keep me")
                self.assertEqual(reopened.project_path, project)
                self.assertTrue(reopened.dirty)
                self.assertEqual(reopened.stack.composite().pixelColor(0, 0).red(), 17)
            finally:
                reopened.close()

    def test_flattened_export_does_not_clear_layered_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            editor = ImageEditorWidget(session_path=str(Path(folder) / "session.tcimg"))
            try:
                editor.add_text_layer("Editable")
                self.assertTrue(editor.dirty)
                self.assertTrue(editor._save_composite_to_path(str(Path(folder) / "flat.png")))
                self.assertTrue(editor.dirty)
                self.assertTrue(editor.persist_session())
                saved = json.loads(Path(folder, "session.tcimg").read_text(encoding="utf-8"))
                self.assertTrue(saved["session_dirty"])
                self.assertEqual(saved["layers"][-1]["smart_kind"], "text")
            finally:
                editor.close()

    def test_save_shortcut_writes_layered_project(self):
        with tempfile.TemporaryDirectory() as folder:
            editor = ImageEditorWidget(session_path=str(Path(folder) / "session.tcimg"))
            try:
                editor.add_text_layer("Editable")
                project = Path(folder) / "saved.tcimg"
                editor.project_path = str(project)
                shortcut = next(s for s in editor._standard_shortcuts
                                if s.key().toString() == QKeySequence(QKeySequence.Save).toString())
                shortcut.activated.emit()
                self.assertTrue(project.is_file())
                payload = json.loads(project.read_text(encoding="utf-8"))
                self.assertEqual(len(payload["layers"]), 2)
                self.assertEqual(payload["layers"][-1]["smart_kind"], "text")
                self.assertFalse(editor.dirty)
            finally:
                editor.close()

    def test_bad_session_falls_back_to_fresh_document(self):
        with tempfile.TemporaryDirectory() as folder:
            session = Path(folder) / "session.tcimg"
            session.write_text("{broken", encoding="utf-8")
            editor = ImageEditorWidget(session_path=str(session))
            try:
                self.assertEqual(editor.layer_list.count(), 1)
                self.assertEqual(editor.stack.active_layer.name, "Background")
            finally:
                editor.close()


if __name__ == "__main__":
    unittest.main()
