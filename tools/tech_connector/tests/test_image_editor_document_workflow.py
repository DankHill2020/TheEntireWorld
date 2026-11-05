"""Headless checks for image-editor document creation and typed export."""

import tempfile
from pathlib import Path
import unittest

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from tech_connector.ui.image_viewer.editor import (
    EXPORT_IMAGE_FORMATS,
    ImageEditorTabbedWindow,
    NewCanvasDialog,
    export_path_and_format,
)


class ImageEditorDocumentWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_selected_export_type_supplies_matching_extension(self):
        path, image_format = export_path_and_format(
            "C:/tmp/concept", "JPEG Image (*.jpg *.jpeg)",
        )
        self.assertEqual(path, "C:\\tmp\\concept.jpg")
        self.assertEqual(image_format, "jpeg")

    def test_explicit_supported_extension_wins_over_filter(self):
        path, image_format = export_path_and_format(
            "C:/tmp/concept.webp", "PNG Image (*.png)",
        )
        self.assertEqual(Path(path).suffix, ".webp")
        self.assertEqual(image_format, "webp")

    def test_new_canvas_dialog_exposes_dimensions_and_transparency(self):
        dialog = NewCanvasDialog(sequence=4)
        dialog.preset_combo.setCurrentText("Custom")
        dialog.width_spin.setValue(640)
        dialog.height_spin.setValue(360)
        dialog.background_combo.setCurrentText("Transparent")
        name, width, height, color = dialog.canvas_spec()
        self.assertEqual((name, width, height), ("Untitled-4", 640, 360))
        self.assertEqual(color.alpha(), 0)
        dialog.deleteLater()

    def test_new_tab_uses_requested_canvas_size_and_background(self):
        window = ImageEditorTabbedWindow()
        editor = window.add_new_canvas_tab(
            title="Texture",
            canvas_width=512,
            canvas_height=256,
            background_color=QColor(0, 0, 0, 0),
        )
        self.assertEqual((editor.stack.width, editor.stack.height), (512, 256))
        self.assertEqual(editor.stack.layers[0].image.pixelColor(0, 0).alpha(), 0)
        window.close()
        window.deleteLater()

    def test_flattened_image_exports_to_requested_type(self):
        window = ImageEditorTabbedWindow()
        editor = window.add_new_canvas_tab(canvas_width=64, canvas_height=32, background_color=QColor("red"))
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "preview.png"
            self.assertTrue(editor._save_composite_to_path(str(output), image_format="png"))
            self.assertTrue(output.is_file())
        window.close()
        window.deleteLater()


if __name__ == "__main__":
    unittest.main()
