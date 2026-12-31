"""Create and edit text, linked images and other layers."""

from __future__ import annotations

from pathlib import Path
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QColorDialog,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QInputDialog,
    QLineEdit,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTextEdit,
)
from .canvas import ImageLayer
from .smart_layers import (
    align_data,
    image_content_bounds,
    load_link_source,
    render_linked,
    render_text,
    text_extent,
)


class ImageLayers:
    """Create and edit text, linked images and other layers."""

    def add_new_layer(self):
        self.stack.add_layer(name=f"Layer {len(self.stack.layers) + 1}")
        self.mark_dirty()
        self.update_layer_list_ui()
        self.update_composited_view()

    def add_text_layer(self, text: str, x: float | None = None, y: float | None = None) -> ImageLayer:
        """Create text that remains editable in the saved layered project."""
        data = {
            "text": text,
            "font_family": "Arial",
            "font_size": self.font_size,
            "color": self.primary_color.name(),
            "x": float(self.stack.width / 2 if x is None else x),
            "y": float(self.stack.height / 2 if y is None else y),
        }
        layer = ImageLayer(text.splitlines()[0][:32] or "Text", self.stack.width, self.stack.height)
        layer.smart_kind = "text"
        layer.smart_data = data
        layer.image = render_text(data, self.stack.width, self.stack.height)
        self.stack.add_layer(layer)
        self.mark_dirty()
        self.update_layer_list_ui()
        self.update_composited_view()
        return layer

    def add_text_layer_dialog(self):
        text, ok = QInputDialog.getMultiLineText(self, "Add editable text", "Text:", "Text Label")
        if ok and text.strip():
            self.add_text_layer(text)

    def edit_active_text(self, text: str | None = None, font_size: int | None = None,
                         color: QColor | None = None, font_family: str | None = None) -> bool:
        layer = self.stack.active_layer
        if layer is None or layer.smart_kind != "text" or layer.locked:
            return False
        data = dict(layer.smart_data)
        if text is not None:
            data["text"] = text
        if font_size is not None:
            data["font_size"] = max(6, int(font_size))
        if color is not None:
            data["color"] = color.name()
        if font_family is not None and font_family.strip():
            data["font_family"] = font_family.strip()
        layer.smart_data = data
        layer.image = render_text(data, self.stack.width, self.stack.height)
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_layer_list_ui()
        self.update_composited_view()
        return True

    def edit_active_text_dialog(self):
        layer = self.stack.active_layer
        if layer is None or layer.smart_kind != "text" or layer.locked:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Edit text layer")
        form = QFormLayout(dialog)
        text_field = QTextEdit()
        text_field.setPlainText(str(layer.smart_data.get("text") or ""))
        text_field.setFixedHeight(80)
        family_field = QLineEdit(str(layer.smart_data.get("font_family") or "Arial"))
        size_field = QSpinBox()
        size_field.setRange(6, 280)
        size_field.setValue(int(layer.smart_data.get("font_size") or 32))
        form.addRow("Text", text_field)
        form.addRow("Font", family_field)
        form.addRow("Size (pixels)", size_field)
        chosen_color = [QColor(str(layer.smart_data.get("color") or "#ffffff"))]
        color_btn = QPushButton(chosen_color[0].name())
        def choose_text_color():
            picked = QColorDialog.getColor(chosen_color[0], dialog, "Text color")
            if picked.isValid():
                chosen_color[0] = picked
                color_btn.setText(picked.name())
        color_btn.clicked.connect(choose_text_color)
        form.addRow("Color", color_btn)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, parent=dialog)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() == QDialog.Accepted:
            self.edit_active_text(text_field.toPlainText(), size_field.value(),
                                  chosen_color[0], family_field.text())

    def link_image_layer(self, path: str) -> ImageLayer:
        source = load_link_source(path)
        data = {"source_path": str(Path(path).resolve()), "x": 0.0, "y": 0.0,
                "scale": min(1.0, self.stack.width / source.width(), self.stack.height / source.height()),
                "source_width": source.width(), "source_height": source.height()}
        layer = ImageLayer(Path(path).name, self.stack.width, self.stack.height)
        layer.smart_kind = "linked_image"
        layer.smart_data = data
        layer.image = render_linked(source, data, self.stack.width, self.stack.height)
        self.stack.add_layer(layer)
        self.mark_dirty()
        self.update_layer_list_ui()
        self.update_composited_view()
        return layer

    def link_image_layer_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Link image", "", "Images (*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff)")
        if path:
            try:
                self.link_image_layer(path)
            except ValueError as exc:
                QMessageBox.warning(self, "Link failed", str(exc))

    def refresh_active_link(self) -> bool:
        layer = self.stack.active_layer
        if layer is None or layer.smart_kind != "linked_image" or layer.locked:
            return False
        try:
            source = load_link_source(str(layer.smart_data.get("source_path") or ""))
        except ValueError as exc:
            QMessageBox.warning(self, "Linked image unavailable", f"{exc}\nThe saved image remains visible.")
            return False
        layer.smart_data["source_width"] = source.width()
        layer.smart_data["source_height"] = source.height()
        layer.image = render_linked(source, layer.smart_data, self.stack.width, self.stack.height)
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()
        return True

    def edit_active_link_dialog(self):
        layer = self.stack.active_layer
        if layer is None or layer.smart_kind != "linked_image" or layer.locked:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Linked image")
        form = QFormLayout(dialog)
        path_field = QLineEdit(str(layer.smart_data.get("source_path") or ""))
        browse_btn = QPushButton("Browse")
        def browse_source():
            path, _ = QFileDialog.getOpenFileName(dialog, "Relink image", path_field.text(), "Images (*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff)")
            if path:
                path_field.setText(path)
        browse_btn.clicked.connect(browse_source)
        form.addRow("Source", path_field)
        form.addRow("", browse_btn)
        scale_field = QDoubleSpinBox()
        scale_field.setRange(0.01, 20.0)
        scale_field.setDecimals(2)
        scale_field.setSingleStep(0.1)
        scale_field.setValue(float(layer.smart_data.get("scale", 1.0)))
        form.addRow("Scale", scale_field)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, parent=dialog)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.Accepted:
            return
        try:
            source = load_link_source(path_field.text())
        except ValueError as exc:
            QMessageBox.warning(self, "Linked image unavailable", str(exc))
            return
        data = dict(layer.smart_data)
        data.update({"source_path": str(Path(path_field.text()).resolve()),
                     "source_width": source.width(), "source_height": source.height(),
                     "scale": scale_field.value()})
        layer.smart_data = data
        layer.image = render_linked(source, data, self.stack.width, self.stack.height)
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()

    def align_active_smart_layer(self) -> bool:
        layer = self.stack.active_layer
        if layer is None or layer.locked or layer.smart_kind not in {"text", "linked_image"}:
            return False
        target_name = self.align_target_combo.currentText()
        if target_name == "Selection":
            if not self.has_selection or self.selection_path.isEmpty():
                QMessageBox.information(self, "No selection", "Make a selection before aligning to it.")
                return False
            target = self.selection_path.boundingRect()
        elif target_name == "Visible image content":
            target = image_content_bounds(self.stack.layers, self.stack.width, self.stack.height)
        else:
            target = QRectF(0, 0, self.stack.width, self.stack.height)
        data = dict(layer.smart_data)
        if layer.smart_kind == "text":
            item_width, item_height = text_extent(data)
        else:
            item_width = float(data.get("source_width") or layer.image.width()) * float(data.get("scale", 1.0))
            item_height = float(data.get("source_height") or layer.image.height()) * float(data.get("scale", 1.0))
        data = align_data(data, item_width, item_height, target,
                          self.align_h_combo.currentText(), self.align_v_combo.currentText())
        if layer.smart_kind == "text":
            image = render_text(data, self.stack.width, self.stack.height)
        else:
            try:
                source = load_link_source(str(data.get("source_path") or ""))
            except ValueError as exc:
                QMessageBox.warning(self, "Linked image unavailable", str(exc))
                return False
            image = render_linked(source, data, self.stack.width, self.stack.height)
        layer.smart_data = data
        layer.image = image
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()
        return True

    def duplicate_active_layer(self):
        layer = self.stack.active_layer
        if layer:
            dup = layer.copy()
            self.stack.add_layer(dup)
            self.mark_dirty()
            self.update_layer_list_ui()
            self.update_composited_view()

    def delete_active_layer(self):
        if len(self.stack.layers) > 1 and self.stack.active_index >= 0:
            self.stack.layers.pop(self.stack.active_index)
            self.stack.active_index = max(0, len(self.stack.layers) - 1)
            self.stack.save_snapshot()
            self.mark_dirty()
            self.update_layer_list_ui()
            self.update_composited_view()

    def update_layer_list_ui(self):
        self.layer_list.blockSignals(True)
        self.layer_list.clear()
        for layer in reversed(self.stack.layers):
            item = QListWidgetItem(f"{'🔒 ' if layer.locked else ''}{layer.name}")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if layer.visible else Qt.Unchecked)
            self.layer_list.addItem(item)
        if self.stack.layers:
            self.layer_list.setCurrentRow(len(self.stack.layers) - 1 - self.stack.active_index)
        self.layer_list.blockSignals(False)
        self._sync_active_layer_controls()

    def _sync_active_layer_controls(self):
        layer = self.stack.active_layer
        self.layer_opacity_slider.blockSignals(True)
        self.layer_blend_combo.blockSignals(True)
        self.layer_opacity_slider.setEnabled(layer is not None)
        self.layer_blend_combo.setEnabled(layer is not None)
        self.layer_lock_btn.setEnabled(layer is not None)
        self.edit_text_btn.setEnabled(layer is not None and layer.smart_kind == "text" and not layer.locked)
        self.refresh_link_btn.setEnabled(layer is not None and layer.smart_kind == "linked_image" and not layer.locked)
        self.edit_link_btn.setEnabled(layer is not None and layer.smart_kind == "linked_image" and not layer.locked)
        if layer is not None:
            self.layer_opacity_slider.setValue(round(layer.opacity * 100))
            self.layer_blend_combo.setCurrentText(layer.blend_mode)
            self.layer_lock_btn.setText("Unlock" if layer.locked else "Lock")
        self.layer_opacity_slider.blockSignals(False)
        self.layer_blend_combo.blockSignals(False)

    def _change_layer_visibility(self, item: QListWidgetItem):
        index = len(self.stack.layers) - 1 - self.layer_list.row(item)
        if not 0 <= index < len(self.stack.layers):
            return
        layer = self.stack.layers[index]
        visible = item.checkState() == Qt.Checked
        if layer.visible != visible:
            layer.visible = visible
            self.stack.save_snapshot()
            self.mark_dirty()
            self.update_composited_view()

    def _change_layer_opacity(self, value: int):
        layer = self.stack.active_layer
        if layer is not None and layer.opacity != value / 100.0:
            layer.opacity = value / 100.0
            self.mark_dirty()
            self.update_composited_view()

    def _commit_layer_opacity(self):
        if self.stack.active_layer is not None:
            self.stack.save_snapshot()

    def _change_layer_blend_mode(self, mode: str):
        layer = self.stack.active_layer
        if layer is not None and layer.blend_mode != mode:
            layer.blend_mode = mode
            self.stack.save_snapshot()
            self.mark_dirty()
            self.update_composited_view()

    def toggle_active_layer_lock(self):
        layer = self.stack.active_layer
        if layer is None:
            return
        layer.locked = not layer.locked
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_layer_list_ui()

    def move_active_layer(self, direction: int):
        index = self.stack.active_index
        target = index + direction
        if not 0 <= index < len(self.stack.layers) or not 0 <= target < len(self.stack.layers):
            return
        self.stack.layers[index], self.stack.layers[target] = self.stack.layers[target], self.stack.layers[index]
        self.stack.active_index = target
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_layer_list_ui()
        self.update_composited_view()

    def rename_active_layer(self):
        layer = self.stack.active_layer
        if layer is None:
            return
        name, ok = QInputDialog.getText(self, "Rename Layer", "Layer name:", text=layer.name)
        if ok and name.strip() and name.strip() != layer.name:
            layer.name = name.strip()
            self.stack.save_snapshot()
            self.mark_dirty()
            self.update_layer_list_ui()

    def _select_layer_row(self, row: int):
        if row >= 0:
            self.stack.active_index = len(self.stack.layers) - 1 - row
            self._sync_active_layer_controls()

    def add_layer_mask_to_active(self):
        """Add non-destructive layer mask to active layer."""
        layer = self.stack.active_layer
        if not layer:
            return
        layer.add_mask(fill_white=True)
        self.stack.save_snapshot()
        self.mark_dirty()
        self.update_composited_view()
        if hasattr(self, "view"):
            self.view.show_hud_toast(f"🎭 Added Layer Mask to '{layer.name}'")

    def toggle_layer_mask_edit(self):
        """Toggle painting target between RGB pixels and Layer Mask."""
        layer = self.stack.active_layer
        if not layer or layer.mask is None:
            if hasattr(self, "view"):
                self.view.show_hud_toast("⚠️ Active layer has no mask! Add mask first.")
            return
        layer.editing_mask = not layer.editing_mask
        target = "Mask (Brush=Reveal, Eraser=Conceal)" if layer.editing_mask else "RGB Pixels"
        if hasattr(self, "mask_target_btn"):
            self.mask_target_btn.setText("Edit mask" if layer.editing_mask else "Edit RGB")
        if hasattr(self, "view"):
            self.view.show_hud_toast(f"✏️ Painting Target: {target}")
