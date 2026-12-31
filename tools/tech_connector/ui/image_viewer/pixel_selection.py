"""Select, copy, paste and crop pixels on the active layer."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter, QPainterPath
from PySide6.QtWidgets import QApplication, QMessageBox
from .canvas import ImageLayer


class PixelSelection:
    """Select, copy, paste and crop pixels on the active layer."""

    def invert_selection(self):
        full = QPainterPath()
        full.addRect(QRectF(0, 0, self.stack.width, self.stack.height))
        self._set_selection_path(full.subtracted(self.selection_path) if self.has_selection else full)

    def _set_selection_path(self, path: QPainterPath):
        self.selection_path = QPainterPath(path)
        self.has_selection = not path.isEmpty() and not path.boundingRect().isEmpty()
        self.selection_rect = path.boundingRect() if self.has_selection else QRectF()
        self.view.selection_item.setPath(self.selection_path if self.has_selection else QPainterPath())

    def clear_selection(self):
        self._set_selection_path(QPainterPath())

    def _selected_layer_image(self) -> QImage | None:
        layer = self.stack.active_layer
        if layer is None:
            return None
        result = QImage(self.stack.width, self.stack.height, QImage.Format_ARGB32_Premultiplied)
        result.fill(Qt.transparent)
        painter = QPainter(result)
        if self.has_selection:
            painter.setClipPath(self.selection_path)
        painter.drawImage(0, 0, layer.image)
        painter.end()
        if layer.mask is not None and layer.mask_enabled:
            mask_painter = QPainter(result)
            mask_painter.setCompositionMode(QPainter.CompositionMode_DestinationIn)
            mask_painter.drawImage(0, 0, layer.mask)
            mask_painter.end()
        return result

    def copy_selection_to_clipboard(self):
        image = self._selected_layer_image()
        if image is not None:
            QApplication.clipboard().setImage(image)
            self.view.show_hud_toast("Layer pixels copied to clipboard.")

    def copy_selection_to_new_layer(self):
        image = self._selected_layer_image()
        if image is None:
            return
        source_name = self.stack.active_layer.name
        layer = ImageLayer(f"{source_name} Copy", self.stack.width, self.stack.height)
        layer.image = image
        self.stack.add_layer(layer)
        self.mark_dirty()
        self.update_layer_list_ui()
        self.update_composited_view()

    def delete_selected_pixels(self):
        layer = self.stack.active_layer
        if layer is None or layer.locked or not self.has_selection:
            return
        painter = QPainter(layer.image)
        painter.setClipPath(self.selection_path)
        painter.setCompositionMode(QPainter.CompositionMode_Clear)
        painter.fillRect(layer.image.rect(), Qt.black)
        painter.end()
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()

    def paste_image_as_layer(self):
        image = QApplication.clipboard().image()
        if image.isNull():
            return
        layer = ImageLayer("Pasted Image", self.stack.width, self.stack.height)
        painter = QPainter(layer.image)
        painter.drawImage(0, 0, image)
        painter.end()
        self.stack.add_layer(layer)
        self.mark_dirty()
        self.update_layer_list_ui()
        self.update_composited_view()

    def crop_to_selection(self):
        if not self.has_selection or self.selection_rect.isEmpty():
            QMessageBox.warning(self, "Crop", "No active marquee selection to crop.")
            return
        bounds = self.selection_rect.toAlignedRect().intersected(
            QRectF(0, 0, self.stack.width, self.stack.height).toAlignedRect()
        )
        if bounds.isEmpty():
            return
        rx, ry, rw, rh = bounds.x(), bounds.y(), bounds.width(), bounds.height()
        for layer in self.stack.layers:
            layer.image = layer.image.copy(rx, ry, rw, rh)
            if layer.mask is not None:
                layer.mask = layer.mask.copy(rx, ry, rw, rh)
        self.stack.width = rw
        self.stack.height = rh
        self.clear_selection()
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()
