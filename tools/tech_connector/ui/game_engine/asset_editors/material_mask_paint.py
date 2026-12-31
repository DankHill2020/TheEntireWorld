"""Author a persistent single-channel UV field without modifying source artwork."""
from __future__ import annotations

from copy import deepcopy

import numpy as np
from PySide6.QtCore import QPointF, QRect, QSize, Qt
from PySide6.QtGui import QImage, QImageReader, QPainter
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel,
    QPushButton, QSlider, QVBoxLayout, QWidget,
)


class _PaintCanvas(QWidget):
    """UV texels with round strokes, interpolated across pointer events."""

    def __init__(self, state, parent):
        super().__init__(parent)
        self.side = state.get("resolution", 64)
        self.values = np.zeros((self.side, self.side))
        if state.get("initial"):
            self.values[:] = np.asarray(state["initial"]).reshape(self.values.shape)
        self.setMinimumSize(190, 190)
        self.setCursor(Qt.CrossCursor)
        self.setAccessibleName("Painted mask. White areas reveal this layer.")
        self.radius = max(1, round(self.side / 15))
        self.erase = False
        self.history = []
        self._last = None

    def _square(self):
        side = min(self.width(), self.height())
        return QRect((self.width() - side) // 2, (self.height() - side) // 2, side, side)

    def paintEvent(self, event):
        gray = np.rint(self.values * 255).astype(np.uint8)
        image = QImage(gray.data, self.side, self.side, self.side, QImage.Format_Grayscale8)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            painter.drawImage(self._square(), image)

    def _point(self, event):
        rect = self._square()
        return (event.position() - QPointF(rect.topLeft())) * ((self.side - 1) / (rect.width() - 1))

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton or not self._square().contains(event.position().toPoint()):
            return
        self._remember()
        self._last = self._point(event)
        self.stroke(self._last, self._last)

    def mouseMoveEvent(self, event):
        if self._last is not None:
            end = self._point(event)
            self.stroke(self._last, end)
            self._last = end

    def mouseReleaseEvent(self, event):
        self._last = None

    def stroke(self, start, end):
        y, x = np.ogrid[:self.side, :self.side]
        dx, dy = x - start.x(), y - start.y()
        delta = end - start
        length = QPointF.dotProduct(delta, delta)
        t = np.clip((dx * delta.x() + dy * delta.y()) / length, 0., 1.) if length else 0.
        coverage = np.clip(self.radius + .5 - np.hypot(dx - t * delta.x(), dy - t * delta.y()), 0., 1.)
        if self.erase:
            self.values = np.minimum(self.values, 1. - coverage)
        else:
            self.values = np.maximum(self.values, coverage)
        self.update()

    def _remember(self):
        self.history.append(self.values.copy())
        del self.history[:-16]  # At most 8 MiB at the largest editable field resolution.

    def undo(self):
        if self.history:
            self.values = self.history.pop()
            self.update()

    def clear(self):
        self._remember()
        self.values.fill(0.)
        self.update()

    def import_png(self, filename):
        reader = QImageReader(str(filename), b"png")
        reader.setScaledSize(QSize(self.side, self.side))
        image = reader.read()
        if image.isNull():
            raise ValueError(reader.errorString())
        image = image.convertToFormat(QImage.Format_RGBA8888)
        pixels = np.frombuffer(image.constBits(), np.uint8).reshape(self.side, self.side, 4)
        self._remember()
        self.values = (pixels[..., :3] @ [.2126, .7152, .0722]) * pixels[..., 3] / (255. * 255.)
        np.clip(self.values, 0., 1., out=self.values)
        self.update()


class MaterialMaskDialog(QDialog):
    def __init__(self, layer, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Paint UV mask")
        self.resize(470, 570)
        self._state = deepcopy(layer.get("state") or {})
        self._mask = layer.get("mask", "1")
        layout = QVBoxLayout(self)
        self.canvas = _PaintCanvas(self._state, self)
        self.mode = QComboBox()
        self.mode.setAccessibleName("How to combine painted coverage")
        if self._state:
            self.mode.addItem("Edit initial field · keep mask and simulation", self._mask)
        self.mode.addItem("Use painted mask", "field(u, v)")
        self.mode.addItem("Paint within current mask", f"({self._mask}) * field(u, v)")
        self.mode.addItem("Add to current mask", f"max(({self._mask}), field(u, v))")
        layout.addWidget(self.mode)
        layout.addWidget(self.canvas, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel("Size"))
        radius = QSlider(Qt.Horizontal)
        radius.setAccessibleName("Brush radius")
        radius.setRange(1, max(1, self.canvas.side // 2))
        radius.setValue(self.canvas.radius)
        radius.valueChanged.connect(lambda n: setattr(self.canvas, "radius", n))
        row.addWidget(radius)
        erase = QCheckBox("Erase")
        erase.toggled.connect(lambda flag: setattr(self.canvas, "erase", flag))
        row.addWidget(erase)
        layout.addLayout(row)
        row = QHBoxLayout()
        for title, slot in (("Import PNG…", self._import), ("Undo stroke", self.canvas.undo),
                            ("Clear", self.canvas.clear)):
            button = QPushButton(title)
            button.clicked.connect(slot)
            row.addWidget(button)
        layout.addLayout(row)
        side = self.canvas.side
        self.note = QLabel(f"White reveals the layer. Black leaves it hidden. PNG luminance and alpha "
                           f"are resampled to {side} × {side} and saved in the material. "
                           "An active source or decay can change coverage during playback.")
        self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.PlainText)
        layout.addWidget(self.note)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _import(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import mask", "", "PNG images (*.png)")
        if path:
            try:
                self.canvas.import_png(path)
            except ValueError as error:
                self.note.setText(str(error))

    def payload(self):
        state = dict(self._state, resolution=self.canvas.side, initial=self.canvas.values.ravel().tolist())
        return {"state": state, "mask": self.mode.currentData()}
