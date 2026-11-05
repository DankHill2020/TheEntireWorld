"""Offscreen behavioral checks for editable text, linked images, and alignment."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, r"C:\depot\tools")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainterPath
from PySide6.QtWidgets import QApplication

from tech_connector.ui.image_viewer.canvas import LayerStack
from tech_connector.ui.image_viewer.editor import ImageEditorWidget
from tech_connector.ui.image_viewer.smart_layers import image_content_bounds, text_extent


class SmartLayerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make_editor(self, width=240, height=120):
        editor = ImageEditorWidget()
        editor.stack = LayerStack(width, height)
        editor.stack.add_layer(name="Raster")
        editor.update_layer_list_ui()
        editor.update_composited_view()
        return editor

    def test_text_edit_align_save_load_and_undo(self):
        editor = self.make_editor()
        try:
            layer = editor.add_text_layer("Original", 10, 12)
            self.assertEqual(layer.smart_kind, "text")
            self.assertTrue(editor.edit_active_text("Revised", 20, QColor("#ff0000")))
            self.assertEqual(layer.smart_data["text"], "Revised")
            editor.align_target_combo.setCurrentText("Canvas")
            editor.align_h_combo.setCurrentText("Right")
            editor.align_v_combo.setCurrentText("Bottom")
            self.assertTrue(editor.align_active_smart_layer())
            width, height = text_extent(layer.smart_data)
            self.assertAlmostEqual(layer.smart_data["x"] + width, 240, delta=1)
            self.assertAlmostEqual(layer.smart_data["y"] + height, 120, delta=1)
            with tempfile.TemporaryDirectory() as folder:
                path = str(Path(folder) / "text.tcimg")
                self.assertTrue(editor._save_project_to_path(path))
                restored = self.make_editor()
                try:
                    self.assertTrue(restored.load_project_file(path))
                    loaded = restored.stack.active_layer
                    self.assertEqual(loaded.smart_kind, "text")
                    self.assertEqual(loaded.smart_data["text"], "Revised")
                    self.assertEqual(loaded.smart_data["color"], "#ff0000")
                    self.assertFalse(loaded.image.isNull())
                finally:
                    restored.close()
            editor.undo()
            self.assertEqual(editor.stack.active_layer.smart_data["x"], 10)
        finally:
            editor.close()

    def test_selection_and_image_content_alignment(self):
        editor = self.make_editor()
        try:
            raster = editor.stack.active_layer
            for y in range(20, 61):
                for x in range(30, 101):
                    raster.image.setPixelColor(x, y, QColor("#00ff00"))
            bounds = image_content_bounds(editor.stack.layers, 240, 120)
            self.assertEqual((bounds.x(), bounds.y(), bounds.width(), bounds.height()), (30, 20, 71, 41))
            layer = editor.add_text_layer("Label")
            editor.align_target_combo.setCurrentText("Visible image content")
            editor.align_h_combo.setCurrentText("Left")
            editor.align_v_combo.setCurrentText("Top")
            self.assertTrue(editor.align_active_smart_layer())
            self.assertEqual((layer.smart_data["x"], layer.smart_data["y"]), (30, 20))
            path = QPainterPath()
            path.addRect(80, 70, 100, 30)
            editor._set_selection_path(path)
            editor.align_target_combo.setCurrentText("Selection")
            self.assertTrue(editor.align_active_smart_layer())
            self.assertEqual((layer.smart_data["x"], layer.smart_data["y"]), (80, 70))
        finally:
            editor.close()

    def test_link_refresh_and_cached_project_survives_missing_source(self):
        editor = self.make_editor(40, 40)
        try:
            with tempfile.TemporaryDirectory() as folder:
                source_path = Path(folder) / "source.png"
                project_path = Path(folder) / "linked.tcimg"
                source = QImage(10, 10, QImage.Format_ARGB32)
                source.fill(QColor("#ff0000"))
                self.assertTrue(source.save(str(source_path)))
                layer = editor.link_image_layer(str(source_path))
                self.assertEqual(layer.smart_kind, "linked_image")
                self.assertEqual(layer.image.pixelColor(1, 1).red(), 255)
                source.fill(QColor("#0000ff"))
                self.assertTrue(source.save(str(source_path)))
                self.assertTrue(editor.refresh_active_link())
                self.assertEqual(layer.image.pixelColor(1, 1).blue(), 255)
                editor.align_target_combo.setCurrentText("Canvas")
                editor.align_h_combo.setCurrentText("Right")
                editor.align_v_combo.setCurrentText("Bottom")
                self.assertTrue(editor.align_active_smart_layer())
                self.assertEqual((layer.smart_data["x"], layer.smart_data["y"]), (30, 30))
                self.assertTrue(editor._save_project_to_path(str(project_path)))
                source_path.unlink()
                restored = self.make_editor(40, 40)
                try:
                    self.assertTrue(restored.load_project_file(str(project_path)))
                    self.assertEqual(restored.stack.active_layer.image.pixelColor(31, 31).blue(), 255)
                finally:
                    restored.close()
        finally:
            editor.close()

    def test_smart_layer_cannot_be_accidentally_painted(self):
        editor = self.make_editor()
        try:
            layer = editor.add_text_layer("Protected", 10, 10)
            before = layer.image.copy()
            editor.active_tool = "fill"
            editor._handle_viewport_stroke_finished(QPainterPath(), QPointF(0, 0), QPointF(0, 0), "fill")
            self.assertEqual(layer.image, before)
        finally:
            editor.close()


if __name__ == "__main__":
    unittest.main()
