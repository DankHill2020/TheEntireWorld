"""Analytical orthographic ray integration and exact cell slices for Garden volumes."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from itertools import product
import math
from threading import Event

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QHBoxLayout, QLabel, QSizePolicy, QSlider, QSpinBox, QWidget,
)


UNITS = {"temperature": "K", "density": "kg/m³", "pressure": "Pa", "speed": "m/s",
         "tracer": "fraction", "liquid_fraction": "0–1", "solid_fraction": "0–1"}
_BACKGROUND = (11, 21, 33)
_PLANES = {"XY": (0, 1, 2), "XZ": (0, 2, 1), "YZ": (1, 2, 0)}


@dataclass(frozen=True)
class _Camera:
    yaw: float = -37.
    elevation: float = 25.

    def basis(self):
        a, e = math.radians(self.yaw), math.radians(self.elevation)
        eye = np.array([math.cos(e)*math.sin(a), math.sin(e), math.cos(e)*math.cos(a)])
        right = np.array([math.cos(a), 0., -math.sin(a)])
        return right, np.cross(eye, right), eye


@dataclass(frozen=True)
class _Transfer:
    colors: tuple[str, ...]
    low: float
    high: float
    opacity: int
    cutoff: int
    invert: bool
    light: bool

    def normalize(self, values):
        if self.high == self.low:
            return np.full(values.shape, .5 if self.high else 0., np.float32)
        result = np.clip((values-self.low)/(self.high-self.low), 0., 1.).astype(np.float32)
        return 1.-result if self.invert else result

    def palette(self):
        points = np.array([QColor(c).getRgb()[:3] for c in self.colors])
        t = np.linspace(0., len(points)-1, 256)
        return np.stack([np.interp(t, np.arange(len(points)), channel)
                         for channel in points.T], axis=1).astype(np.float32)


def _image(pixels):
    data = np.ascontiguousarray(np.clip(pixels, 0, 255), dtype=np.uint8)
    h, w = data.shape[:2]
    return QImage(data.data, w, h, data.strides[0], QImage.Format_RGB888).copy()


def _slice(values, transfer, plane, layer):
    x, y, z = _PLANES[plane]
    indices = np.arange(values.size, dtype=np.int32).reshape(values.shape)
    cells = indices.transpose(2-z, 2-y, 2-x)[layer, ::-1]
    data = transfer.normalize(values.ravel()[cells])
    return _image(transfer.palette()[(255 * data).astype(np.uint8)]), cells.copy()


def _integrate(values, size, camera, transfer, resolution, cancel=None):
    """Composite front to back in physical space. Probe the strongest contributing cell.

    Orthographic rays are sampled on planes perpendicular to their dominant grid
    direction. Interpolate across XYZ and scale attenuation by travel distance,
    so opacity stays comparable across grid resolutions.
    """
    right, up, eye = camera.basis()
    shape = np.array(values.shape[::-1])
    size = np.asarray(size, dtype=float)
    diagonal = math.hypot(*size)
    lengths = size / diagonal
    k = int(np.argmax(np.abs(eye) * shape / lengths))
    j, i = [axis for axis in range(3) if axis != k]
    nx, ny, nz = int(shape[i]), int(shape[j]), int(shape[k])
    # A small preview is computed synchronously. The refined raster and normal
    # lighting run on a worker. Neither path downsamples the recorded fields.
    draft = resolution <= 96
    planes = min(nz, 12) if draft else min(2*nz, 128)
    field = transfer.normalize(values).transpose(2-k, 2-j, 2-i)
    light = None
    if transfer.light and min(shape) > 1 and (not draft or values.size <= 65536):
        direction = (.35*right + .72*up + .67*eye)[[k, j, i]]
        delta = lengths[[k, j, i]] / (nz, ny, nx)
        dz, dy, dx = np.gradient(field, *delta)
        norm = np.sqrt(dx*dx + dy*dy + dz*dz + .025)
        diffuse = -(dz * direction[0] + dy * direction[1] + dx * direction[2]) / norm
        light = .72 + .52*np.maximum(diffuse, 0.)
    # Coordinates of a ray where it crosses the zero plane on the depth axis.
    t = ((np.arange(resolution, dtype=np.float32)+.5)/resolution-.5)*1.08
    def coordinates(axis):
        ratio = eye[axis]/eye[k]
        ray = (t[None, :] * (right[axis]-ratio*right[k])
               - t[:, None] * (up[axis]-ratio*up[k]))
        return ((ray / lengths[axis] + .5)*shape[axis] - .5).astype(np.float32).ravel(), float(
            ratio * lengths[k] * shape[axis] / lengths[axis]
        )

    u, du = coordinates(i)
    v, dv = coordinates(j)
    depth = lengths[k] / (abs(eye[k]) * planes)
    weights = np.linspace(0., 1., 256, dtype=np.float32)
    base = transfer.cutoff / 100.
    strength = np.maximum(weights-base, 0.) / max(.01, 1.-base)
    attenuation = -np.expm1(-strength**1.6 * (transfer.opacity*.48) * depth)
    palette = transfer.palette()
    pixels = np.zeros((u.size, 3), np.float32)
    transmittance = np.ones(u.size, np.float32)
    peak = np.zeros(u.size, np.float32)
    hits = np.full(u.size, -1, np.int32)
    strides = np.array([1, shape[0], shape[0] * shape[1]], np.int32)
    for step in range(planes):
        if cancel and cancel.is_set():
            return None
        offset = (.5 - (step+.5)/planes) * (1 if eye[k] > 0 else -1)
        depth_cell = max(0., min(nz-1., (offset+.5) * nz-.5))
        bottom = int(depth_cell)
        z = int(depth_cell+.5)
        x, y = u + du*offset, v + dv*offset
        ids = np.flatnonzero((x >= -.5) & (x <= nx-.5) & (y >= -.5) & (y <= ny-.5)
                             & (transmittance > .001))
        if not len(ids):
            continue
        x, y = np.clip(x[ids], 0, nx-1), np.clip(y[ids], 0, ny-1)
        a, b = x.astype(np.int32), y.astype(np.int32)
        ax, by = np.minimum(a+1, nx-1), np.minimum(b+1, ny-1)
        x -= a
        y -= b
        def sample(grid):
            if bottom == nz-1 or draft:
                layer = grid[z]
            else:
                mix = depth_cell-bottom
                layer = (1.-mix)*grid[bottom] + mix*grid[bottom+1]
            return ((layer[b, a]*(1.-x) + layer[b, ax]*x)*(1.-y)
                    + (layer[by, a]*(1.-x) + layer[by, ax]*x)*y)

        value = sample(field)
        level = (255*value + .5).astype(np.uint8)
        weight = transmittance[ids] * attenuation[level]
        transmittance[ids] -= weight
        best = weight > peak[ids]
        winners = ids[best]
        hits[winners] = (z*strides[k] + (b[best]+(y[best] >= .5))*strides[j]
                         + (a[best]+(x[best] >= .5))*strides[i])
        peak[winners] = weight[best]
        if light is not None:
            weight *= sample(light)
        pixels[ids] += weight[:, None]*palette[level]
    pixels += np.array(_BACKGROUND, np.float32) * transmittance[:, None]
    return _image(pixels.reshape(resolution, resolution, 3)), hits.reshape(resolution, resolution)


class _Ready(QObject):
    rendered = Signal(object, object, str)


class _Render(QRunnable):
    """One immutable snapshot. Obsolete views cooperatively stop between planes."""

    def __init__(self, key, args):
        super().__init__()
        self.key = key
        self.args = args
        self.stop = Event()
        self.signals = _Ready()

    def run(self):
        try:
            raster = _integrate(*self.args, resolution=288, cancel=self.stop)
        except Exception as exc:
            self.signals.rendered.emit(self.key, None, str(exc))
        else:
            self.signals.rendered.emit(self.key, raster, "")


class VolumeView(QWidget):
    """3D field viewer with an exact numerical probe independent of display mapping."""

    probed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setMinimumSize(265, 218)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Volume. Drag to orbit, scroll to zoom, click to probe a cell.")
        self.setToolTip("Drag or use arrow keys to orbit. Scroll to zoom or step through slices. "
                        "Click a slice or the strongest visible contribution along a ray to inspect an exact cell.")
        self.frames = []
        self.index = self.selected = 0
        self.quantity = "temperature"
        self.colors = ()
        self.ranges = {}
        self.probe = (0, 0, 0)
        self.camera = _Camera()
        self.zoom = 1.
        self._drag = None
        self._cache = OrderedDict()
        self._generation = 0
        self._job = self._request = self._field = self._raster = None
        self._error = ""
        self._settle = QTimer(self, singleShot=True, interval=85)
        self._settle.timeout.connect(self._refine)

        self.controls = QWidget(parent)
        row = QHBoxLayout(self.controls)
        row.setContentsMargins(0, 0, 0, 0)
        self.plane = QComboBox()
        self.plane.addItem("3D volume", "")
        for name in _PLANES:
            self.plane.addItem(name + " slice", name)
        self.plane.setAccessibleName("Projection")
        self.plane.currentIndexChanged.connect(self._change_plane)
        row.addWidget(self.plane)
        self.layer = QSpinBox()
        self.layer.setAccessibleName("Slice number")
        self.layer.valueChanged.connect(self._change_layer)
        row.addWidget(self.layer)
        self.layer.hide()

        def slider(name, maximum, value, hint):
            label = QLabel(name)
            row.addWidget(label)
            control = QSlider(Qt.Horizontal)
            control.setRange(0, maximum)
            control.setValue(value)
            control.setAccessibleName(name)
            control.setToolTip(hint)
            control.valueChanged.connect(self.update)
            row.addWidget(control, 1)
            return label, control

        self.opacity_label, self.opacity = slider("Opacity", 100, 60, "Optical thickness of the display only")
        self.cutoff_label, self.cutoff = slider("Cutoff", 99, 8, "Hide the low end of the transfer function")
        self.reverse = QCheckBox("Invert")
        self.reverse.setToolTip("Make lower values more opaque and reverse the false-color legend")
        self.reverse.toggled.connect(self.update)
        row.addWidget(self.reverse)
        self.lighting = QCheckBox("Light")
        self.lighting.setToolTip("Illustrative gradient shading. Turn off for a direct color mapping.")
        self.lighting.setChecked(True)
        self.lighting.toggled.connect(self.update)
        row.addWidget(self.lighting)
        row.addStretch()

    def _change_plane(self):
        plane = self.plane.currentData()
        self.layer.setVisible(bool(plane))
        for widget in (self.opacity_label, self.opacity, self.cutoff_label, self.cutoff, self.lighting):
            widget.setVisible(not plane)
        if plane and self.frames:
            depth = _PLANES[plane][2]
            self.layer.blockSignals(True)
            self.layer.setPrefix("XYZ"[depth] + "   ")
            self.layer.setRange(1, self.shape[depth])
            self.layer.setValue(self.probe[depth]+1)
            self.layer.setSuffix(f" of {self.shape[depth]}")
            self.layer.blockSignals(False)
        self.update()

    def _change_layer(self, value):
        if self.frames and self.plane.currentData():
            cell = list(self.probe)
            cell[_PLANES[self.plane.currentData()][2]] = value - 1
            self.probe = tuple(cell)
            self.probed.emit()
            self.update()

    def clear(self):
        self._generation += 1
        self._cache.clear()
        self._request = self._field = self._raster = None
        self.frames = []
        self._error = ""
        self.cancel_render()

    def cancel_render(self):
        self._settle.stop()
        if self._job:
            self._job.stop.set()
            self._job = None

    def hideEvent(self, event):
        self.cancel_render()
        super().hideEvent(event)

    def set_frames(self, frames, *, reset=False):
        self.clear()
        self.frames = frames
        self.index = len(frames)-1
        volume = frames[0]["volume"]
        self.shape = tuple(volume["shape"])
        self.size_m = tuple(volume["size"])
        if reset:
            self.probe = tuple(n//2 for n in self.shape)
            self.plane.setCurrentIndex(0)
        else:
            self.probe = tuple(min(n-1, j) for n, j in zip(self.shape, self.probe))
        self.ranges = {}
        for frame in frames:
            for key, values in frame["volume"]["fields"].items():
                a = np.asarray(values, dtype=np.float64)
                lo, hi = self.ranges.get(key, (math.inf, -math.inf))
                self.ranges[key] = min(lo, float(a.min())), max(hi, float(a.max()))
        self._change_plane()

    def measurement(self):
        i, j, k = self.probe
        index = i + self.shape[0] * (j + self.shape[1] * k)
        fields = self.frames[self.index]["volume"]["fields"]
        pos = [(a+.5)*s/n for a, n, s in zip(self.probe, self.shape, self.size_m)]
        return {**{key: values[index] for key, values in fields.items()},
                "name": f"Cell {i+1}, {j+1}, {k+1}", "position": pos}

    def fit(self):
        self.camera = _Camera()
        self.zoom = 1.
        self.update()

    def _orbit(self, dx, dy):
        self.camera = _Camera((self.camera.yaw+dx) % 360, max(-89., min(89., self.camera.elevation+dy)))
        self.update()

    def keyPressEvent(self, event):
        moves = {Qt.Key_Left: (-5, 0), Qt.Key_Right: (5, 0), Qt.Key_Up: (0, 5), Qt.Key_Down: (0, -5)}
        if event.key() in moves and not self.plane.currentData():
            self._orbit(*moves[event.key()])
        else:
            super().keyPressEvent(event)

    def wheelEvent(self, event):
        delta = event.angleDelta().y() / 120.
        if self.plane.currentData():
            self.layer.stepBy(round(delta))
        else:
            self.zoom = min(8., max(.5, self.zoom * 1.14**delta))
            self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press = self._drag = event.position()

    def mouseMoveEvent(self, event):
        if self._drag is not None and not self.plane.currentData():
            delta = event.position()-self._drag
            self._drag = event.position()
            self._orbit(-delta.x()*.55, delta.y()*.55)

    def mouseReleaseEvent(self, event):
        click = self._drag is not None and (event.position()-self._press).manhattanLength() < 4
        self._drag = None
        if click and self._raster is not None and self._rect.contains(event.position()):
            image, cells = self._raster
            local = event.position()-self._rect.topLeft()
            x = min(image.width()-1, int(local.x()*image.width()/self._rect.width()))
            y = min(image.height()-1, int(local.y()*image.height()/self._rect.height()))
            cell = int(cells[y, x])
            if cell >= 0:
                nx, ny, _ = self.shape
                self.probe = (cell % nx, cell//nx % ny, cell//(nx*ny))
                self.probed.emit()
                self.update()

    def _refine(self):
        if not self._request or not self.isVisible() or self._job:
            return
        key, args = self._request
        job = self._job = _Render(key, args)
        job.signals.rendered.connect(self._accept)
        QThreadPool.globalInstance().start(job)

    def _accept(self, key, raster, error):
        if self._job is None or self.sender() is not self._job.signals:
            return
        self._job = None
        if self._request and key == self._request[0]:
            self._request = None
            if raster:
                self._cache[key] = (raster, True)
            elif error and key in self._cache:
                self._cache[key] = (self._cache[key][0], True)
            self._error = error
            self.update()
        elif self._request:
            self._settle.start()

    def _render(self):
        data = self.frames[self.index]["volume"]
        plane = self.plane.currentData()
        transfer = _Transfer(self.colors, *self.ranges[self.quantity], self.opacity.value(), self.cutoff.value(),
                             self.reverse.isChecked(), self.lighting.isChecked())
        field_key = self._generation, self.index, self.quantity
        key = field_key, transfer, self.camera, plane, self.layer.value()
        if self._request and self._request[0] != key:
            self._request = None
            self._error = ""
            if self._job:
                self._job.stop.set()
        cached = self._cache.get(key)
        if cached:
            self._cache.move_to_end(key)
            if cached[1]:
                return cached[0]
        if self._field is None or self._field[0] != field_key:
            values = np.asarray(data["fields"][self.quantity], dtype=np.float64)
            self._field = field_key, values.reshape(*self.shape[::-1])
        args = self._field[1], self.size_m, self.camera, transfer
        if not cached:
            raster = (_slice(args[0], transfer, plane, self.layer.value()-1) if plane else
                      _integrate(*args, resolution=84))
            self._cache[key] = raster, bool(plane)
            while len(self._cache) > 16:
                self._cache.popitem(last=False)
        if not plane and self._request is None:
            self._request = key, args
            self._settle.start()
        return self._cache[key][0]

    def _outline(self, painter):
        right, up, eye = self.camera.basis()
        size = np.asarray(self.size_m)
        scale = self._rect.width() / (math.hypot(*size) * 1.08)
        def project(xyz):
            offset = (np.array(xyz)-.5) * size
            return self._rect.center() + QPointF(offset @ right * scale, -(offset @ up)*scale)

        for corner in product((0, 1), repeat=3):
            for axis in range(3):
                if corner[axis]:
                    continue
                end = list(corner)
                end[axis] = 1
                facing = any((corner[k]-.5)*eye[k] > 0 for k in range(3) if k != axis)
                painter.setPen(QPen(QColor("#49738a" if facing else "#293e50"), 1))
                painter.drawLine(project(corner), project(end))
        origin = QPointF(54, self.height()-48)
        for axis, color in enumerate(("#ff9279", "#87debb", "#7eb6ff")):
            painter.setPen(QPen(QColor(color), 1.8))
            end = origin + QPointF(right[axis]*32, -up[axis]*32)
            painter.drawLine(origin, end)
            painter.drawText(end + QPointF(3, 2), "XYZ"[axis])
        return project([(i+.5)/n for i, n in zip(self.probe, self.shape)])

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(*_BACKGROUND))
        if not self.frames or self.quantity not in self.ranges:
            return
        w, h = self.width(), self.height()
        plane = self.plane.currentData()
        if plane:
            i, j, _ = _PLANES[plane]
            factor = min((w-80)/self.size_m[i], (h-105)/self.size_m[j])
            width, height = self.size_m[i]*factor, self.size_m[j]*factor
        else:
            width = height = self.zoom*min(w, h-18)
        self._rect = QRectF((w-width)*.5, (h-height)*.5-5, width, height)
        self._raster = self._render()
        p.setRenderHint(QPainter.SmoothPixmapTransform, not plane)
        p.drawImage(self._rect, self._raster[0])
        if plane:
            probe = self._rect.topLeft() + QPointF(width*(self.probe[i]+.5)/self.shape[i],
                                                   height*(1.-(self.probe[j]+.5)/self.shape[j]))
            p.setPen(QColor("#a9bfd4"))
            p.drawText(14, h-16, f"{plane[0]} right   /   {plane[1]} up")
        else:
            probe = self._outline(p)
        p.setPen(QPen(QColor("#0b1521"), 4))
        p.drawEllipse(probe, 6., 6.)
        p.setPen(QPen(QColor("#f4fbff"), 1.5))
        p.drawEllipse(probe, 6., 6.)
        p.setPen(QColor("#c7dbef"))
        dims = " × ".join(f"{s:.4g}" for s in self.size_m)
        p.drawText(14, 23, f"{dims} m    /    {'Slice' if plane else 'Drag to orbit'}    /    Click to probe")
        if not plane:
            p.drawText(14, 44, f"Yaw {self.camera.yaw % 360:.0f}°   ·   Elevation {self.camera.elevation:.0f}°")
            if self._request:
                p.drawText(w-133, 23, "Interactive draft")
        x, y = w-203, h-32
        gradient = QLinearGradient(x, 0, x+185, 0)
        colors = self.colors[::-1] if self.reverse.isChecked() else self.colors
        for index, color in enumerate(colors):
            gradient.setColorAt(index/(len(colors)-1), QColor(color))
        lo, hi = self.ranges[self.quantity]
        if lo == hi and lo == 0.:
            swatch = QColor(self.colors[0])
        else:
            swatch = QColor(colors[len(colors)//2])
        p.fillRect(QRectF(x, y, 185, 7), gradient if lo < hi else swatch)
        title = f"False color   /   {self.quantity.replace('_', ' ').capitalize()} ({UNITS.get(self.quantity, '')})"
        p.drawText(w-18-p.fontMetrics().horizontalAdvance(title), y-6, title)
        p.drawText(x, h-8, f"{lo:.6g}")
        if hi != lo:
            text = f"{hi:.6g}"
            p.drawText(w-18-p.fontMetrics().horizontalAdvance(text), h-8, text)
        if self._error:
            p.drawText(14, 64, "Preview only. " + self._error)

