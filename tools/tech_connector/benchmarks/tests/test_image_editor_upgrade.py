"""Offscreen editor and fake-network checks; never sends to real accounts."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, r"C:\depot\tools")

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QApplication

from tech_connector.services.image_share_service import attach_png_to_jira_issue, send_png_to_discord
from tech_connector.ui.image_viewer.adjustments import apply_hsv_vibrance, apply_levels, make_drop_shadow
from tech_connector.ui.image_viewer.canvas import ImageLayer, ImageViewerGraphicsView, LayerStack
from tech_connector.ui.image_viewer.editor import ImageEditorWidget

PNG = b"\x89PNG\r\n\x1a\n" + b"fake-png-for-request-inspection"


class FakeResponse:
    def __init__(self, status, body):
        self.status = status
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self):
        return self.body


class ImageEditorUpgradeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_canvas_guides_render_independently_of_perspective(self):
        view = ImageViewerGraphicsView()
        self.addCleanup(view.close)
        view.perspective_mode = "Off"
        blank = QImage(320, 180, QImage.Format_ARGB32)
        blank.fill(Qt.transparent)
        view.pixmap_item.setPixmap(QPixmap.fromImage(blank))
        for option, setting in (
            ("show_golden_ratio_overlay", True),
            ("camera_aspect_mode", "1:1 Square"),
            ("camera_fov_mode", "50mm Standard (47°)"),
        ):
            with self.subTest(overlay=option):
                previous = getattr(view, option)
                setattr(view, option, setting)
                image = blank.copy()
                painter = QPainter(image)
                try:
                    view.drawForeground(painter, QRectF(image.rect()))
                finally:
                    painter.end()
                    setattr(view, option, previous)
                self.assertNotEqual(image, blank)

    def test_layer_controls_and_undo(self):
        editor = ImageEditorWidget()
        editor.stack = LayerStack(4, 4)
        editor.stack.add_layer(name="Red", fill_color=QColor(255, 0, 0))
        editor.stack.add_layer(name="Blue", fill_color=QColor(0, 0, 255))
        editor.update_layer_list_ui()
        self.assertEqual(editor.stack.active_layer.name, "Blue")
        editor.layer_list.item(0).setCheckState(Qt.Unchecked)
        self.assertFalse(editor.stack.active_layer.visible)
        self.assertEqual(editor.stack.composite().pixelColor(0, 0).red(), 255)
        editor.undo()
        self.assertTrue(editor.stack.active_layer.visible)
        editor.layer_opacity_slider.setValue(50)
        editor._commit_layer_opacity()
        self.assertAlmostEqual(editor.stack.active_layer.opacity, 0.5)
        editor.layer_blend_combo.setCurrentText("Multiply")
        self.assertEqual(editor.stack.active_layer.blend_mode, "Multiply")
        editor.toggle_active_layer_lock()
        self.assertTrue(editor.stack.active_layer.locked)
        editor.move_active_layer(-1)
        self.assertEqual(editor.stack.active_index, 0)
        editor.undo()
        self.assertEqual(editor.stack.active_index, 1)
        editor.close()

    def test_mask_survives_project_round_trip(self):
        layer = ImageLayer("Masked", 3, 3, QColor(255, 0, 0))
        layer.add_mask(fill_white=False)
        layer.mask.setPixelColor(1, 1, QColor(255, 255, 255))
        saved = layer.to_project_dict()
        restored = ImageLayer.from_project_dict(saved, 3, 3)
        self.assertIsNotNone(restored.mask)
        self.assertEqual(restored.mask.pixelColor(0, 0).alpha(), 0)
        self.assertEqual(restored.mask.pixelColor(1, 1).alpha(), 255)

    def test_flattened_png_preserves_transparency(self):
        stack = LayerStack(2, 2)
        stack.add_layer(name="Transparent")
        stack.active_layer.image.setPixelColor(0, 0, QColor(255, 0, 0, 255))
        result = stack.composite()
        self.assertEqual(result.pixelColor(0, 0).alpha(), 255)
        self.assertEqual(result.pixelColor(1, 1).alpha(), 0)

    def test_send_to_menu_and_clipboard(self):
        editor = ImageEditorWidget()
        actions = [action.text() for action in editor.send_to_btn.menu().actions()]
        self.assertEqual(actions, ["Copy image for messaging", "Attach PNG to Jira issue...",
                                   "Send PNG to Discord..."])
        editor.copy_image_for_messaging()
        self.assertFalse(QApplication.clipboard().image().isNull())
        editor.close()

    def test_jpeg_uses_white_matte_for_transparency(self):
        editor = ImageEditorWidget()
        editor.stack = LayerStack(4, 4)
        editor.stack.add_layer(name="Transparent")
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "image.jpg")
            self.assertTrue(editor._save_composite_to_path(path))
            saved = QImage(path)
            self.assertGreater(saved.pixelColor(2, 2).red(), 245)
        editor.close()

    def test_real_levels_and_hue_adjustments(self):
        image = QImage(2, 1, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        image.setPixelColor(0, 0, QColor(120, 60, 30, 255))
        image.setPixelColor(1, 0, QColor(255, 0, 0, 90))
        leveled = apply_levels(image, 60, 180, 1.0)
        self.assertEqual(leveled.pixelColor(0, 0).red(), 128)
        self.assertEqual(leveled.pixelColor(0, 0).green(), 0)
        shifted = apply_hsv_vibrance(image, 120, 0, 0)
        self.assertGreater(shifted.pixelColor(1, 0).green(), 240)
        self.assertLess(shifted.pixelColor(1, 0).red(), 15)
        self.assertEqual(shifted.pixelColor(1, 0).alpha(), 90)

    def test_marquee_fill_and_invert_are_real_selections(self):
        editor = ImageEditorWidget()
        editor.stack = LayerStack(8, 8)
        editor.stack.add_layer(name="Pixels")
        editor.update_layer_list_ui()
        editor.update_composited_view()
        editor.active_tool = "rect_select"
        editor._handle_viewport_stroke_finished(QPainterPath(), QPointF(1, 1), QPointF(4, 4), "brush")
        self.assertTrue(editor.has_selection)
        self.assertIs(editor.view.selection_item.scene(), editor.view.scene)
        self.assertEqual(editor.stack.active_layer.image.pixelColor(2, 2).alpha(), 0)
        editor.active_tool = "fill"
        editor.primary_color = QColor(255, 0, 0)
        editor._handle_viewport_stroke_finished(QPainterPath(), QPointF(2, 2), QPointF(2, 2), "brush")
        self.assertEqual(editor.stack.active_layer.image.pixelColor(2, 2).red(), 255)
        self.assertEqual(editor.stack.active_layer.image.pixelColor(6, 6).alpha(), 0)
        editor.invert_selection()
        editor.primary_color = QColor(0, 0, 255)
        editor._handle_viewport_stroke_finished(QPainterPath(), QPointF(6, 6), QPointF(6, 6), "brush")
        self.assertEqual(editor.stack.active_layer.image.pixelColor(2, 2).red(), 255)
        self.assertEqual(editor.stack.active_layer.image.pixelColor(6, 6).blue(), 255)
        editor.clear_selection()
        self.assertFalse(editor.has_selection)
        editor.close()

    def test_lasso_copy_delete_paste_and_undo(self):
        editor = ImageEditorWidget()
        editor.stack = LayerStack(8, 8)
        editor.stack.add_layer(name="Source", fill_color=QColor(200, 10, 10))
        editor.update_layer_list_ui()
        editor.update_composited_view()
        lasso = QPainterPath(QPointF(1, 1))
        lasso.lineTo(6, 1)
        lasso.lineTo(1, 6)
        editor.active_tool = "lasso_select"
        editor._handle_viewport_stroke_finished(lasso, QPointF(1, 1), QPointF(1, 6), "brush")
        self.assertTrue(editor.has_selection)
        editor.copy_selection_to_new_layer()
        self.assertEqual(len(editor.stack.layers), 2)
        self.assertEqual(editor.stack.active_layer.image.pixelColor(2, 2).red(), 200)
        self.assertEqual(editor.stack.active_layer.image.pixelColor(7, 7).alpha(), 0)
        editor.delete_selected_pixels()
        self.assertEqual(editor.stack.active_layer.image.pixelColor(2, 2).alpha(), 0)
        editor.undo()
        self.assertEqual(editor.stack.active_layer.image.pixelColor(2, 2).red(), 200)
        editor.copy_selection_to_clipboard()
        editor.paste_image_as_layer()
        self.assertEqual(len(editor.stack.layers), 3)
        self.assertEqual(editor.stack.active_layer.image.pixelColor(7, 7).alpha(), 0)
        editor.close()

    def test_opening_another_image_clears_old_selection(self):
        editor = ImageEditorWidget()
        path = QPainterPath()
        path.addRect(0, 0, 10, 10)
        editor._set_selection_path(path)
        with tempfile.TemporaryDirectory() as folder:
            image_path = str(Path(folder) / "next.png")
            image = QImage(4, 4, QImage.Format_ARGB32)
            image.fill(QColor(1, 2, 3))
            self.assertTrue(image.save(image_path))
            self.assertTrue(editor.load_image(image_path))
        self.assertFalse(editor.has_selection)
        self.assertTrue(editor.view.selection_item.path().isEmpty())
        editor.close()

    def test_ellipse_selection_clips_brush_without_drawing_outline(self):
        editor = ImageEditorWidget()
        editor.stack = LayerStack(12, 12)
        editor.stack.add_layer(name="Paint")
        editor.update_layer_list_ui()
        editor.update_composited_view()
        editor.active_tool = "ellipse_select"
        editor._handle_viewport_stroke_finished(QPainterPath(), QPointF(2, 2), QPointF(10, 10), "brush")
        self.assertEqual(editor.stack.active_layer.image.pixelColor(6, 6).alpha(), 0)
        editor.active_tool = "brush"
        editor.brush_size = 2
        editor.primary_color = QColor(0, 255, 0)
        stroke = QPainterPath(QPointF(0, 6))
        stroke.lineTo(11, 6)
        editor._handle_viewport_stroke_finished(stroke, QPointF(0, 6), QPointF(11, 6), "brush")
        self.assertGreater(editor.stack.active_layer.image.pixelColor(6, 6).green(), 200)
        self.assertEqual(editor.stack.active_layer.image.pixelColor(0, 6).alpha(), 0)
        editor.close()

    def test_drop_shadow_creates_editable_alpha_layer_pixels(self):
        image = QImage(8, 8, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        image.setPixelColor(2, 2, QColor(255, 0, 0))
        shadow = make_drop_shadow(image, 2, 1, 0, 50)
        self.assertEqual(shadow.pixelColor(2, 2).alpha(), 0)
        self.assertIn(shadow.pixelColor(4, 3).alpha(), range(126, 129))
        self.assertEqual(shadow.pixelColor(4, 3).red(), 0)
        opaque = QImage(8, 8, QImage.Format_ARGB32_Premultiplied)
        opaque.fill(QColor(255, 0, 0))
        with self.assertRaises(ValueError):
            make_drop_shadow(opaque, 1, 1, 2, 50)

    def test_jira_attachment_request(self):
        seen = []
        def opener(request, timeout):
            seen.append((request, timeout))
            return FakeResponse(200, b'[{"id":"42"}]')
        settings = {"atlassian_site_url": "https://example.atlassian.net",
                    "atlassian_email": "artist@example.com", "atlassian_api_token": "example-token"}
        ok, detail = attach_png_to_jira_issue(settings, "art-123", PNG, opener=opener)
        self.assertTrue(ok, detail)
        request = seen[0][0]
        self.assertTrue(request.full_url.endswith("/rest/api/3/issue/ART-123/attachments"))
        self.assertIn(PNG, request.data)
        self.assertEqual(request.get_header("X-atlassian-token"), "no-check")
        self.assertFalse(attach_png_to_jira_issue(settings, "invalid", PNG, opener=opener)[0])
        self.assertEqual(len(seen), 1)

    def test_discord_image_upload_request(self):
        seen = []
        def opener(request, timeout):
            seen.append(request)
            return FakeResponse(204, b"")
        settings = {"discord_webhook_url": "https://discord.com/api/webhooks/1/example",
                    "discord_username": "Tech Connector"}
        ok, detail = send_png_to_discord(settings, PNG, "Review this texture", opener=opener)
        self.assertTrue(ok, detail)
        self.assertIn(PNG, seen[0].data)
        self.assertIn(b"Review this texture", seen[0].data)
        self.assertFalse(send_png_to_discord({"discord_webhook_url": "https://example.com/a"}, PNG, opener=opener)[0])
        self.assertEqual(len(seen), 1)


if __name__ == "__main__":
    unittest.main()
