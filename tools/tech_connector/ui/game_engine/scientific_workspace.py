"""Garden's SI simulation workspace. All edits stay in a draft until Save."""

from __future__ import annotations

import copy
from functools import partial
import json
import math
from pathlib import Path
from threading import Event
import time

from PySide6.QtCore import QObject, QPointF, QRectF, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import (
    QColor, QKeySequence, QLinearGradient, QPainter, QPainterPath, QPen, QShortcut,
    QUndoCommand, QUndoStack,
)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog,
    QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy,
    QSlider, QSplitter, QTabWidget, QVBoxLayout, QWidget,
)

from tech_connector.game_engine.runtime import scientific_simulation as simulation
from tech_connector.game_engine.runtime.physical_quantities import material_presets, si


_PALETTES = {
    "Cool to warm": ("#628aff", "#55d9ff", "#dcf5e2", "#ffcb69", "#ff7250"),
    "Ocean": ("#331c63", "#2c5c94", "#1d8e93", "#61ca91", "#f5e94d"),
    "Grayscale": ("#516476", "#adbbc9", "#ffffff"),
}
_TRAILS = ("#59e1cb", "#f6c665", "#9ea6ff", "#f097cb", "#75bfff")


def _mapped_color(fraction: float, colors) -> QColor:
    value = min(1., max(0., fraction)) * (len(colors) - 1)
    index = min(int(value), len(colors) - 2)
    a, b = (QColor(color) for color in colors[index:index + 2])
    return QColor.fromRgbF(*(x + (y - x) * (value - index)
                             for x, y in zip(a.getRgbF(), b.getRgbF())))


class TrajectoryView(QWidget):
    """Plot solver samples in the XY plane without altering the physical record."""

    picked = Signal(int)

    def __init__(self, parent):
        super().__init__(parent)
        self.setMinimumSize(260, 195)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAccessibleName("Physical positions in the XY plane")
        self.setToolTip("Scroll to zoom. Drag to pan. Select a body to inspect its values. Marker sizes are symbolic.")
        self.frames = []
        self.index = self.selected = 0
        self.quantity = ""
        self.colors = _PALETTES["Cool to warm"]
        self.cells = False
        self.links = []
        self.velocity = False
        self.zoom = 1.
        self.pan = QPointF()
        self._drag = None
        self._markers = []

    def fit(self):
        self.zoom, self.pan = 1., QPointF()
        self.update()

    def set_frames(self, frames):
        self.frames = frames
        self.index = len(frames) - 1
        # Measure extents once, never on every scrub or paint. Keep a common
        # temperature scale across time so cooling cannot look like heating.
        xmin = ymin = math.inf
        xmax = ymax = -math.inf
        self.ranges = {key: [math.inf, -math.inf] for key in ("temperature", "pressure", "density")
                       if key in frames[0]["bodies"][0]}
        for frame in frames:
            for body in frame["bodies"]:
                x, y = body["position"][:2]
                xmin, xmax = min(xmin, x), max(xmax, x)
                ymin, ymax = min(ymin, y), max(ymax, y)
                for key, bounds in self.ranges.items():
                    bounds[0], bounds[1] = min(bounds[0], body[key]), max(bounds[1], body[key])
        self.center = (xmin + (xmax - xmin) / 2, ymin + (ymax - ymin) / 2)
        self.span = (xmax - xmin, ymax - ymin)
        self.update()

    def wheelEvent(self, event):
        old = self.zoom
        self.zoom = min(1.e8, max(.2, self.zoom * 1.18 ** (event.angleDelta().y() / 120)))
        delta = event.position() - self._origin
        self.pan += delta * (1. - self.zoom / old)
        self.update()

    def mousePressEvent(self, event):
        self._drag = event.position()
        if self._markers:
            dist, i = min(((pt - self._drag).manhattanLength(), i) for i, pt in enumerate(self._markers))
            if dist < 18:
                self.picked.emit(i)

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            self.pan += event.position() - self._drag
            self._drag = event.position()
            self.update()

    def mouseReleaseEvent(self, event):
        self._drag = None

    def _temperature_history(self, painter, w, h, low, high):
        """Time history for a static experiment, sharing the temperature legend."""
        if len(self.frames) < 2 or self.frames[-1]["time_s"] <= 0 or w < 360 or h < 315:
            return
        left, width, top, height = 66, w - 96, 56, min(98, h/2 - 95)

        def project(frame):
            temp = frame["bodies"][self.selected]["temperature"]
            ratio = (temp - low)/(high - low) if low < high else .5
            return QPointF(left + width * frame["time_s"] / self.frames[-1]["time_s"], top + (1-ratio)*height)

        p = painter
        p.setPen(QColor("#8ba2b9"))
        p.drawText(14, 46, "Selected temperature   /   Kelvin over time")
        for y, val in ((top, high), (top + height, low)):
            p.drawText(QPointF(14, y+5), f"{val:.4g}")
            p.drawLine(QPointF(left, y), QPointF(left + width, y))
        p.drawText(QPointF(left, top + height + 18), "0 s")
        label = f'{self.frames[-1]["time_s"]:.5g} s'
        p.drawText(QPointF(left + width - p.fontMetrics().horizontalAdvance(label), top + height + 18), label)
        trace = QPainterPath(project(self.frames[0]))
        stride = max(1, math.ceil(len(self.frames) / 1800))
        for i in range(stride, len(self.frames), stride):
            trace.lineTo(project(self.frames[i]))
        trace.lineTo(project(self.frames[-1]))
        p.setPen(QPen(QColor("#82cec9"), 2))
        p.setBrush(Qt.NoBrush)
        p.drawPath(trace)
        point = project(self.frames[self.index])
        p.setPen(QPen(QColor("#fafcff"), 1))
        p.drawLine(QPointF(point.x(), top), QPointF(point.x(), top+height))
        p.setBrush(QColor("#0b1521"))
        p.drawEllipse(point, 5, 5)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor("#0b1521"))
        if not self.frames:
            return
        self._origin = QPointF(w / 2, h / 2 - 5) + self.pan
        unit = max(self.span[0] / max(1, w - 124), self.span[1] / max(1, h - 108)) or 1. / 120
        if not math.isfinite(unit) or unit < 1.e-298 or unit > 1.e298:
            p.setPen(QColor("#eff6ff"))
            p.drawText(self.rect(), Qt.AlignCenter, "Positions outside the display range")
            return
        scale = self.zoom / unit
        mapped = self.quantity in self.ranges
        low, high = self.ranges.get(self.quantity, (0., 0.))
        profile = self.cells and mapped

        def fraction(body):
            return (body[self.quantity] - low) / (high - low) if high > low else .5

        def project(body):
            x, y = body["position"][:2]
            vertical = (.5 - fraction(body)) * (h - 155) if profile else (self.center[1] - y) * scale
            return self._origin + QPointF((x - self.center[0]) * scale, vertical)

        # Prefer useful 1/2/5 intervals while panning across orders of magnitude.
        base = 10 ** math.floor(math.log10(60 / scale))
        spacing = next(k * base for k in (1, 2, 5, 10) if k * base * scale >= 59.99)
        pitch = spacing * scale
        p.setPen(QPen(QColor("#183042"), 1))
        for start, size, vertical in ((self._origin.x(), w, True), (self._origin.y(), h, False)):
            x = start % pitch
            while x < size:
                if vertical:
                    p.drawLine(QPointF(x, 0), QPointF(x, h))
                else:
                    p.drawLine(QPointF(0, x), QPointF(w, x))
                x += pitch

        bodies = self.frames[self.index]["bodies"]
        min_speed = max(math.hypot(*body["velocity"][:2]) for body in bodies) * 1e-6 if self.velocity else 0.
        # Decimate only the displayed polylines. A dense run keeps full
        # precision in the timeline, probes and exports.
        stride = max(1, math.ceil((self.index + 1) * len(bodies) / 20000))
        stride = max(stride, math.ceil((self.index + 1) / 1800))
        points = self._markers = [project(body) for body in bodies]

        def tint_for(i):
            if mapped:
                return _mapped_color(fraction(bodies[i]), self.colors)
            return QColor(_TRAILS[i % len(_TRAILS)])

        if profile:
            p.setPen(QPen(QColor("#7494b7"), 1.4, Qt.DashLine))
            initial = [project(body) for body in self.frames[0]["bodies"]]
            trace = QPainterPath(initial[0])
            for point in initial[1:]:
                trace.lineTo(point)
            p.drawPath(trace)
            p.setPen(QPen(QColor("#80bcd8"), 1.4))
            for i, (a, b) in enumerate(zip(points, points[1:])):
                p.drawLine(a, b)
                p.fillRect(QRectF(a.x(), h - 70, b.x()-a.x()+.5, 12), tint_for(i))
            p.setPen(QColor("#abcbe2"))
            for value in (low, high) if low != high else (low,):
                y = self._origin.y()
                if low != high:
                    y += (.5 if value == low else -.5) * (h - 155)
                p.drawText(QPointF(12, y + 4), f"{value:.4g}")
        for a, b in self.links:
            if points[a] != points[b]:
                blend = QLinearGradient(points[a], points[b])
                blend.setColorAt(0., tint_for(a))
                blend.setColorAt(1., tint_for(b))
                p.setPen(QPen(blend, 5.))
                p.drawLine(points[a], points[b])
        for i, pos in enumerate(points if not self.cells else ()):
            trail = QPainterPath()
            trail.moveTo(project(self.frames[0]["bodies"][i]))
            for j in range(stride, self.index, stride):
                trail.lineTo(project(self.frames[j]["bodies"][i]))
            trail.lineTo(pos)
            tint = QColor(_TRAILS[i % len(_TRAILS)])
            tint.setAlpha(225 if i == self.selected else 145)
            p.setPen(QPen(tint, 2 if i == self.selected else 1.4))
            p.drawPath(trail)
        for i, (body, pos) in enumerate(zip(bodies, points)):
            tint = tint_for(i)
            if self.velocity and (not self.cells or i == self.selected):
                vx, vy = body["velocity"][:2]
                speed = math.hypot(vx, vy)
                if speed > min_speed:
                    direction = QPointF(vx / speed, -vy / speed)
                    cross = QPointF(direction.y(), -direction.x())
                    end = pos + direction * 38
                    p.setPen(QPen(tint, 1.5))
                    p.drawLine(pos, end)
                    for side in (-1, 1):
                        p.drawLine(end, end - direction * 8 + cross * (side * 4))
            p.setPen(Qt.NoPen)
            p.setBrush(tint)
            radius = 2.6 if self.cells and i != self.selected else 7.
            p.drawEllipse(pos, radius, radius)
            if i == self.selected:
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor("#ecf9ff"), 1.5))
                p.drawEllipse(pos, 11, 11)
            if len(points) <= 8 or i == self.selected:
                p.setPen(QColor("#d7e8f4"))
                label = str(body["name"])
                width = p.fontMetrics().horizontalAdvance(label)
                offset = 15 if pos.x() + width + 18 < w else -width - 15
                p.drawText(pos + QPointF(offset, -9), label)

        p.setPen(QColor("#acc8df"))
        suffix = "    /    Velocity direction" if self.velocity else ""
        title = f"{self.quantity.capitalize()} along X    /    Dashed line shows initial values" if profile else "XY   /   Markers not to scale"
        p.drawText(14, 23, title + suffix)
        p.drawLine(QPointF(15, h - 28), QPointF(15 + pitch, h - 28))
        for x in (15, 15 + pitch):
            p.drawLine(QPointF(x, h - 32), QPointF(x, h - 24))
        p.drawText(15, h - 9, f"{spacing:.3g} m")
        if mapped:
            x, y = w - 164, h - 32
            stops = QLinearGradient(x, 0, x + 148, 0)
            for i, color in enumerate(self.colors):
                stops.setColorAt(i / (len(self.colors) - 1), QColor(color))
            p.fillRect(QRectF(x, y, 148, 7), stops if low != high else _mapped_color(.5, self.colors))
            unit = {"temperature": "Kelvin", "pressure": "Pa", "density": "kg/m³"}[self.quantity]
            p.drawText(x, y - 5, "False color   /   " + unit)
            p.drawText(x, h - 9, f"{low:.5g}")
            if high != low:
                text = f"{high:.5g}"
                p.drawText(w - 16 - p.fontMetrics().horizontalAdvance(text), h - 9, text)
            if self.quantity == "temperature" and not self.cells and not self.span[1] and self.pan.isNull():
                self._temperature_history(p, w, h, low, high)


class _RunSignals(QObject):
    progress = Signal(int, int)
    preview = Signal(object)
    done = Signal(object, str)


class _Run(QRunnable):
    def __init__(self, spec, source_job=None):
        super().__init__()
        self.setAutoDelete(True)
        self.spec = copy.deepcopy(spec)
        self.source_job = source_job
        self.signals = _RunSignals()
        self.cancel = Event()
        self.resume = Event()
        self.resume.set()
        self._next_update = self._next_sample = 0.

    def stop(self):
        self.cancel.set()
        self.resume.set()

    def cancelled(self):
        self.resume.wait()
        return self.cancel.is_set()

    def progress(self, step, total):
        if time.monotonic() >= self._next_update or step == total:
            self.signals.progress.emit(step, total)
            self._next_update = time.monotonic() + .05

    def on_sample(self, frame):
        if time.monotonic() >= self._next_sample:
            self.signals.preview.emit(frame)
            self._next_sample = time.monotonic() + .08

    def run(self):
        try:
            if self.source_job:
                result = self.source_job(self.spec)
            else:
                result = simulation.simulate(
                    self.spec, progress=self.progress, cancelled=self.cancelled, on_sample=self.on_sample
                )
        except InterruptedError:
            self.signals.done.emit(None, "Cancelled")
        except Exception as exc:
            self.signals.done.emit(None, str(exc))
        else:
            self.signals.done.emit(result, "")


class _Change(QUndoCommand):
    def __init__(self, editor, spec):
        super().__init__("Edit simulation")
        self.editor = editor
        self.before = editor.spec
        self.after = spec

    def undo(self):
        self.editor.show_spec(self.before)

    def redo(self):
        self.editor.show_spec(self.after)


def _button(text, callback, tip=""):
    button = QPushButton(text)
    button.setAutoDefault(False)
    button.setToolTip(tip)
    button.clicked.connect(lambda: callback())
    return button


def _label(text=""):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.PlainText)
    label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return label


class SimulationWorkspace(QDialog):
    """A detached project editor. Simulating a draft never writes to the level."""

    saved = Signal(str)

    def __init__(self, api, parent=None):
        super().__init__(parent)
        self.api = api
        self.asset_id = ""
        self.spec = self.result = self.worker = self._baseline = None
        self._updating = self._dirty_fields = False
        self.history = QUndoStack(self)
        self.history.setUndoLimit(60)
        self.history.indexChanged.connect(self._title)
        self.materials = material_presets()
        self.resize(1120, 745)
        self.setObjectName("SimulationWorkspace")
        self.setStyleSheet("""
            QDialog#SimulationWorkspace { background: #101a27; color: #e4eef8; }
            QDialog#SimulationWorkspace QLabel, QDialog#SimulationWorkspace QCheckBox { color: #c6d8e9; }
            QDialog#SimulationWorkspace QLabel#heading { font-size: 18px; font-weight: 650; color: #f1f8ff; }
            QDialog#SimulationWorkspace QLabel#status { font-weight: bold; color: #65dfcd; }
            QDialog#SimulationWorkspace QScrollArea, QDialog#SimulationWorkspace QTabWidget::pane {
                background: #132131; border: 1px solid #2c4057; }
            QDialog#SimulationWorkspace QScrollArea QWidget#form { background: #132131; }
            QDialog#SimulationWorkspace QTabBar::tab {
                background: #1a2b3e; color: #97afc2; padding: 8px 10px; }
            QDialog#SimulationWorkspace QTabBar::tab:selected {
                color: #effaff; border-bottom: 2px solid #54d9cb; }
            QDialog#SimulationWorkspace QLineEdit, QDialog#SimulationWorkspace QPlainTextEdit,
            QDialog#SimulationWorkspace QComboBox, QDialog#SimulationWorkspace QAbstractSpinBox {
                background: #0c1623; color: #e0eff9;
                border: 1px solid #30445c; border-radius: 4px; padding: 6px; min-height: 17px; }
            QDialog#SimulationWorkspace QPushButton {
                background: #1e3448; padding: 6px 10px; color: #e5f2ff; border-radius: 4px;
                border: 1px solid #32495d; min-height: 17px; }
            QDialog#SimulationWorkspace QPushButton:hover { background: #275171; }
            QDialog#SimulationWorkspace QPushButton#run:enabled { background: #53dcbd; color: #082328; font-weight: bold; }
            QDialog#SimulationWorkspace QPushButton:disabled { color: #6f8598; background: #192536; }
            QDialog#SimulationWorkspace QPushButton:focus, QDialog#SimulationWorkspace QLineEdit:focus,
            QDialog#SimulationWorkspace QComboBox:focus { border: 1px solid #59cfec; }
            QDialog#SimulationWorkspace QProgressBar { border-radius: 3px; background: #1c3048; }
            QDialog#SimulationWorkspace QProgressBar::chunk { background: #58dabe; }
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(17, 14, 17, 14)
        outer.setSpacing(10)
        heading = QLabel("Physics and Simulation")
        heading.setObjectName("heading")
        self.templates = QComboBox()
        self.templates.setMinimumContentsLength(18)
        self.templates.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.templates.setAccessibleName("Start from a template")
        self.templates.addItem("New from template…", "")
        for key, name in simulation.templates().items():
            self.templates.addItem(name, key)
        self.templates.activated.connect(self._new)
        self.save_button = _button("Save", self.save, "Save this definition as a project asset")
        self.undo = _button("Undo", self.history.undo)
        self.redo = _button("Redo", self.history.redo)
        self.history.canUndoChanged.connect(self.undo.setEnabled)
        self.history.canRedoChanged.connect(self.redo.setEnabled)
        self.export = _button("Export data…", self.export_frames, "Export cached numerical values in SI units")
        bar = QHBoxLayout()
        bar.addWidget(heading)
        bar.addStretch()
        self.file_controls = QWidget()
        files = QHBoxLayout(self.file_controls)
        files.setContentsMargins(0, 0, 0, 0)
        for widget in (self.templates, _button("Open…", self._pick), self.save_button,
                       _button("Save as…", lambda: self.save(as_new=True)), self.undo, self.redo):
            files.addWidget(widget)
        bar.addWidget(self.file_controls)
        bar.addWidget(self.export)
        outer.addLayout(bar)
        area = QSplitter(Qt.Horizontal)
        area.setChildrenCollapsible(False)
        area.setHandleWidth(12)
        self.inspector = QTabWidget()
        self.inspector.setMinimumWidth(280)
        area.addWidget(self.inspector)
        self._setup_controls()
        self._setup_plot(area)
        area.setSizes([318, 740])
        area.setStretchFactor(0, 0)
        area.setStretchFactor(1, 1)
        outer.addWidget(area, 1)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setFixedHeight(5)
        self.progress.setTextVisible(False)
        self.progress.setAccessibleName("Solver progress")
        outer.addWidget(self.progress)
        self.status = _label()
        self.status.setObjectName("status")
        self.run_button = _button("Run simulation", self.run)
        self.run_button.setObjectName("run")
        self.pause = _button("Pause", self._pause)
        self.cancel = _button("Cancel", self.stop)
        row = QHBoxLayout()
        row.addWidget(self.status, 1)
        for widget in (self.pause, self.cancel, self.run_button):
            row.addWidget(widget)
        outer.addLayout(row)
        QShortcut(QKeySequence.Save, self, activated=self.save)
        QShortcut(QKeySequence.Undo, self, activated=self.undo.click)
        QShortcut(QKeySequence.Redo, self, activated=self.redo.click)
        QApplication.instance().aboutToQuit.connect(self.stop)
        self._busy(False)
        self.new_template(self.templates.itemData(1))

    def _setup_controls(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        sheet = QWidget()
        sheet.setObjectName("form")
        form = self.form = QFormLayout(sheet)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setVerticalSpacing(8)
        self.fields = {}
        self.name = _label()
        self.name.setStyleSheet("font-size: 16px; font-weight: bold")
        form.addRow(self.name)

        def field(key, label, tip):
            box = QLineEdit()
            box.setToolTip(tip)
            box.setAccessibleName(label)
            box.textEdited.connect(self._edited)
            box.editingFinished.connect(self._apply_fields)
            self.fields[key] = box
            form.addRow(label, box)

        self.mode = QComboBox()
        for mode in simulation.MODES:
            self.mode.addItem(mode.capitalize(), mode)
        form.addRow("Accuracy", self.mode)
        self.gravity = QCheckBox("Mutual gravity")
        form.addRow(self.gravity)
        field("step", "Time step", "Time per solver step in seconds, or enter a time with units.")
        field("steps", "Steps", "Total number of solver steps.")
        field("sample_every", "Record every", "Number of solver steps between stored frames.")
        self.estimate = _label()
        form.addRow(self.estimate)
        self.body = QComboBox()
        self.body.setMinimumContentsLength(12)
        self.body.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.body.setAccessibleName("Selected body")
        self.body.currentIndexChanged.connect(self._select)
        form.addRow("Body", self.body)
        self.material = QComboBox()
        for key in self.materials:
            self.material.addItem(key.replace("_", " ").title(), key)
        form.addRow("Material", self.material)
        field("mass", "Mass", "Kilograms. Scientific notation and compatible units are accepted.")
        field("temperature", "Temperature", "Absolute temperature, such as 288 K.")
        field("position", "Position", "X, Y, Z in metres. Separate values with commas.")
        field("velocity", "Velocity", "X, Y, Z in metres per second. Separate values with commas.")
        field("cells", "Cells", "Number of equal cells in the tube. More cells resolve finer details and cost more.")
        for side in ("left", "right"):
            field(side + ".pressure", side.capitalize() + " pressure", "Pressure in pascals, such as 100 kPa.")
            field(side + ".density", side.capitalize() + " density", "Mass per volume, such as 1.2 kg/m3.")
        self.backend = QComboBox()
        for key in ("auto", "cpu", "gpu"):
            self.backend.addItem(key.upper() if key != "auto" else "Automatic", key)
        self.backend.setToolTip("Automatic favors CPU float64 for scientific accuracy. GPU compute requires a supported gas solver.")
        form.addRow("Solver", self.backend)
        self.backend.activated.connect(self._choice)
        field("volume.shape", "Grid", "Number of cells on each axis in X, Y, Z order (minimum 3 each).")
        field("volume.size", "Size", "Physical side lengths in metres, X, Y, Z.")
        field("volume.temperature", "Base temperature", "Background temperature, such as 295 K.")
        field("volume.temperature_delta", "Heat offset", "Signed difference in kelvin. A negative value cools the source.")
        field("volume.thermal_conductivity", "Conductivity", "Thermal conductivity in W/(m·K).")
        field("volume.density", "Density", "Mass per unit volume, kg/m³.")
        self.fields["volume.thermal_conductivity"].setPlaceholderText("Material default")
        self.fields["volume.density"].setPlaceholderText("Material default")
        self.volume_source = QWidget()
        source_row = QHBoxLayout(self.volume_source)
        source_row.setContentsMargins(0, 0, 0, 0)
        self.mesh = _button("Use mesh as source…", self._use_mesh)
        self.clear_mesh = _button("Clear", self._clear_mesh, "Return to a Gaussian source on this grid")
        source_row.addWidget(self.mesh, 1)
        source_row.addWidget(self.clear_mesh)
        form.addRow(self.volume_source)
        self.phase = _button("Phase change…", self._phase_change)
        form.addRow(self.phase)
        self.instructions = _label()
        form.addRow(self.instructions)
        self.revert_fields = _button("Revert invalid inputs", self._reset_inputs)
        form.addRow(self.revert_fields)
        self.material.activated.connect(self._choice)
        self.mode.activated.connect(self._choice)
        self.gravity.clicked.connect(self._choice)
        scroll.setWidget(sheet)
        self.inspector.addTab(scroll, "Setup")
        advanced = QWidget()
        layout = QVBoxLayout(advanced)
        layout.addWidget(_label("Edit the domain, initial conditions and solver options. Apply validates the entire definition."))
        self.json = QPlainTextEdit()
        self.json.setAccessibleName("Simulation definition")
        self.json.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.json.textChanged.connect(self._edited)
        layout.addWidget(self.json)
        actions = QHBoxLayout()
        actions.addWidget(_button("Revert", self._revert))
        actions.addWidget(_button("Apply changes", self._apply_json))
        layout.addLayout(actions)
        self.inspector.addTab(advanced, "Advanced")
        self.diagnostics = QPlainTextEdit()
        self.diagnostics.setReadOnly(True)
        self.inspector.addTab(self.diagnostics, "Solver")


    def _setup_plot(self, parent):
        panel = QWidget()
        parent.addWidget(panel)
        layout = self.plot_layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        view = QHBoxLayout()
        self.colors = QComboBox()
        self.colors.setAccessibleName("Color by measured quantity")
        self.colors.setToolTip("Use one false-color range across the complete recording")
        self.arrows = QCheckBox("Velocity")
        self.palette_box = QComboBox()
        self.palette_box.setAccessibleName("False color scale")
        self.palette_box.addItems(list(_PALETTES))
        self.palette_box.currentIndexChanged.connect(self._display)
        self.arrows.setToolTip("Show directions in XY. Arrows omit speeds at or below one millionth of the "
                               "fastest XY speed in this frame. Select any body for the full speed.")
        self.plot = self.trajectory = TrajectoryView(self)
        self.volume_view = None
        self.in_volume = False
        self.plot.picked.connect(self._pick_body)
        self.colors.currentIndexChanged.connect(self._display)
        self.arrows.toggled.connect(self._display)
        view.addWidget(QLabel("Color by"))
        view.addWidget(self.colors)
        view.addWidget(self.palette_box)
        view.addWidget(self.arrows)
        self.bake = _button("Bake to level…", self._bake, "Save the displayed channel in a project level after a verified run")
        self.bake.hide()
        view.addWidget(self.bake)
        view.addStretch()
        self.reference = None
        self.compare = _button("Pin sample", self._compare, "Keep the selected sample for comparison while editing and rerunning")
        view.addWidget(self.compare)
        view.addWidget(_button("Fit view", lambda: self.plot.fit()))
        layout.addLayout(view)
        layout.addWidget(self.plot, 1)
        self.readout = _label()
        self.readout.setAccessibleName("Selected body measurements")
        layout.addWidget(self.readout)
        self.comparison = _label()
        self.comparison.setStyleSheet("color: #95e3d3")
        self.comparison.hide()
        layout.addWidget(self.comparison)
        playback = QHBoxLayout()
        self.link_volume = QCheckBox("Preview in level")
        self.link_volume.hide()
        self.link_volume.setToolTip("Send running and scrubbed samples to Lit view. Uses the level’s baked "
                                    "placement and ranges. Uncheck to restore its recording.")
        self.link_volume.toggled.connect(self._toggle_volume)
        renderer = getattr(self.parentWidget(), "live_view", None)
        if renderer and hasattr(renderer, "volumeRejected"):
            renderer.volumeRejected.connect(self._volume_rejected)
        playback.addWidget(self.link_volume)
        self.play = _button("Play", self._play, "Play cached samples without changing the solver step")
        playback.addWidget(self.play)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setAccessibleName("Recorded frame")
        self.slider.valueChanged.connect(self._seek)
        self.slider.sliderPressed.connect(self._stop_playback)
        playback.addWidget(self.slider, 1)
        self.speed = QComboBox()
        self.speed.setAccessibleName("Playback speed")
        self.speed.addItems(["0.25×", "1×", "4×"])
        self.speed.setCurrentIndex(1)
        self.speed.currentIndexChanged.connect(self._set_speed)
        playback.addWidget(self.speed)
        self.clock = QLabel()
        playback.addWidget(self.clock)
        self.timer = QTimer(self, interval=42)
        self.timer.timeout.connect(self._next)
        layout.addLayout(playback)
        self.summary = _label()
        layout.addWidget(self.summary)

    def has_unsaved_changes(self):
        return self._dirty_fields or not self.history.isClean()

    def _title(self):
        self.setWindowTitle("Physics and Simulation   /   " + self.name.text() +
                            (" *" if self.has_unsaved_changes() else ""))

    def _edited(self):
        if self._updating:
            return
        self._dirty_fields = True
        self.bake.setEnabled(False)
        self._title()
        self.export.setEnabled(False)
        self.body.setEnabled(False)
        self.undo.setEnabled(False)
        self.redo.setEnabled(False)
        self.inspector.setTabEnabled(2, False)
        self.inspector.setTabEnabled(0 if self.inspector.currentIndex() == 1 else 1, False)
        self.status.setText("Apply your changes to update the preview.")

    def _choice(self):
        self._edited()
        self._apply_fields()

    def _revert(self):
        self.revert_fields.hide()
        self._updating = True
        self.json.setPlainText(json.dumps(self.spec, indent=2, ensure_ascii=False))
        self._updating = False
        for i in (0, 1, 2):
            self.inspector.setTabEnabled(i, True)
        self._dirty_fields = False
        self.body.setEnabled(True)
        self.undo.setEnabled(self.history.canUndo())
        self.redo.setEnabled(self.history.canRedo())
        self.export.setEnabled(bool(self.result))
        self.bake.setEnabled(bool(self.result and self.result["verified"]))
        self._title()

    def _reset_inputs(self):
        self.mode.setCurrentIndex(self.mode.findData(self.spec.get("mode", "scientific")))
        self.gravity.setChecked(self.spec.get("gravity", False))
        self._select(self.plot.selected)
        self._revert()
        self.status.setText("Restored the saved input values.")

    def _try_change(self, spec):
        simulation.inspect_spec(spec)
        if spec != self.spec:
            self.history.push(_Change(self, spec))
        else:
            self._revert()
        return True

    def _apply_json(self):
        try:
            value = json.loads(self.json.toPlainText())
            if not isinstance(value, dict):
                raise ValueError("Use a JSON object for the simulation definition.")
            previous = self.spec.get("volume", {})
            current = value.get("volume", {})
            if (previous.get("profile") == "mesh" and isinstance(current, dict)
                    and current.get("profile") == "mesh"
                    and any(previous.get(k) != current.get(k) for k in ("source", "shape", "size"))):
                raise ValueError("Clear the mesh source before changing its baked grid or source data.")
            return self._try_change(value)
        except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
            self.status.setText(f"Check the definition. {exc}")
            return False

    def _apply_fields(self):
        if self._updating or not self._dirty_fields:
            return True
        if self.inspector.currentIndex() == 1:
            return self._apply_json()
        try:
            spec = copy.deepcopy(self.spec)
            body = spec["bodies"][self.body.currentIndex()] if spec.get("bodies") else {}
            if body and self.material.currentData() != body.get("material", "steel"):
                body["material"] = self.material.currentData()
            if self.mode.currentData() != spec.get("mode", "scientific"):
                spec["mode"] = self.mode.currentData()
            if self.in_volume and self.backend.currentData() != spec.get("backend", "auto"):
                spec["backend"] = self.backend.currentData()
            if self.gravity.isChecked() != spec.get("gravity", False):
                spec["gravity"] = self.gravity.isChecked()
            for key, box in self.fields.items():
                text = box.text().strip()
                if text == self._values[key]:
                    continue
                if key.startswith("volume."):
                    attr = key.split(".", 1)[1]
                    if attr == "shape":
                        spec["volume"][attr] = [int(part.strip()) for part in text.split(",")]
                    elif attr == "size":
                        spec["volume"][attr] = [si(part.strip(), "length") for part in text.split(",")]
                    elif not text and attr in ("thermal_conductivity", "density"):
                        spec["volume"].pop(attr, None)
                    else:
                        dim = "temperature_difference" if attr == "temperature_delta" else attr
                        spec["volume"][attr] = si(text, dim)
                elif key == "cells":
                    spec["gas"]["cells"] = int(text)
                elif "." in key:
                    side, quantity = key.split(".")
                    spec["gas"][side][quantity] = si(text, quantity)
                elif key in ("steps", "sample_every"):
                    spec[key] = int(text)
                elif key == "step":
                    spec[key] = si(text, "time")
                elif key in ("velocity", "position"):
                    dim = "length" if key == "position" else key
                    body[key] = [si(part.strip(), dim) for part in text.split(",")]
                else:
                    body[key] = si(text, key)
            return self._try_change(spec)
        except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
            self.revert_fields.show()
            self.status.setText(f"Check the setup values. {exc}")
            return False

    def _pick_body(self, index):
        if self.body.isEnabled():
            self.body.setCurrentIndex(index)

    def _select(self, index):
        if self._updating or index < 0:
            return
        self.plot.selected = index
        free_bodies = bool(self.spec.get("bodies"))
        body = self.spec["bodies"][index] if free_bodies else {} if self.in_volume else self.initial["bodies"][index]
        self.form.setRowVisible(self.backend, self.in_volume)
        self.form.setRowVisible(self.volume_source, self.in_volume)
        self.form.setRowVisible(self.phase, self.in_volume and self.spec["volume"]["model"] == "solid")
        self.form.setRowVisible(self.body, not self.in_volume)
        self.form.setRowVisible(self.material, free_bodies)
        self.material.setCurrentIndex(self.material.findData(body.get("material", "steel")) if free_bodies else -1)
        self.form.setRowVisible(self.gravity, free_bodies)
        self.form.labelForField(self.body).setText("Body" if free_bodies else "Inspect cell")
        self.instructions.setText("World units are m, kg, s and K. Vectors follow X, Y, Z. Select a marker to inspect its motion."
                                  if free_bodies else "Enter pressure in Pa and density in kg/m³. Select a point to inspect that cell.")
        if self.in_volume:
            volume = self.spec["volume"]
            baked = volume.get("profile") == "mesh"
            for key in ("volume.shape", "volume.size"):
                self.fields[key].setReadOnly(baked)
            self.mesh.setText("Replace mesh…" if baked else "Use mesh as source…")
            self.clear_mesh.setVisible(baked)
            self.phase.setText("Phase change enabled…" if "melting_point" in volume else "Phase change…")
            self.backend.model().item(self.backend.findData("gpu")).setEnabled(volume["model"] == "ideal_gas")
            self.backend.setCurrentIndex(self.backend.findData(self.spec.get("backend", "auto")))
            self.instructions.setText("Clear the mesh before changing grid size. Undo restores the source." if baked else
                                      "Grid and size follow X, Y, Z. Use m, K, W/(m·K) and kg/m³. "
                                      "Display controls do not change the simulation.")
        self._values = {}
        for key, box in self.fields.items():
            common = key in ("step", "steps", "sample_every")
            volume_only = key.startswith("volume.")
            gas_only = key == "cells" or "." in key
            enabled = common or (volume_only if self.in_volume else not volume_only and gas_only != free_bodies)
            self.form.setRowVisible(box, enabled)
            box.setEnabled(enabled)
            if not enabled:
                self._values[key] = ""
                box.clear()
                continue
            value = self.spec.get(key, 1) if common else body.get(key)
            if volume_only:
                attr = key.split(".", 1)[1]
                value = volume.get(attr, 0 if attr == "temperature_delta" else "")
                if isinstance(value, (list, tuple)):
                    value = ", ".join(f"{v:.7g}" if box.isReadOnly() and isinstance(v, float) else str(v)
                                      for v in value)
            elif gas_only:
                value = self.spec["gas"]
                for part in key.split("."):
                    value = value[part]
            if key == "temperature" and value is None:
                value = self.initial["bodies"][index]["temperature"]
            if key in ("velocity", "position"):
                value = ", ".join(map(str, value or (0, 0, 0)))
            self._values[key] = str(value)
            box.setText(str(value))
            box.setCursorPosition(0)
        self._seek(self.plot.index)

    def _display(self):
        self.plot.quantity = self.colors.currentData()
        self.plot.colors = _PALETTES[self.palette_box.currentText()]
        self.palette_box.setVisible(bool(self.plot.quantity))
        if not self.in_volume:
            self.plot.velocity = self.arrows.isChecked()
        self.plot.update()

    def _set_presentation(self, initial, fresh):
        volume = "volume" in initial
        if volume and self.volume_view is None:
            from .scientific_volume_view import VolumeView

            self.volume_view = VolumeView(self)
            self.volume_view.probed.connect(lambda: self._seek(self.plot.index))
            self.plot_layout.insertWidget(1, self.volume_view.controls)
            self.plot_layout.insertWidget(2, self.volume_view, 1)
        if volume != self.in_volume:
            self.in_volume = volume
            self.trajectory.setVisible(not volume)
            self.arrows.setVisible(not volume)
            self.bake.setVisible(volume)
            if not volume:
                self.link_volume.setChecked(False)
            self.link_volume.setVisible(volume)
            self.volume_view.controls.setVisible(volume)
            self.volume_view.setVisible(volume)
            self.plot = self.volume_view if volume else self.trajectory
            if volume:
                self.trajectory.frames = []
            else:
                self.volume_view.clear()
        if volume:
            self.plot.set_frames([initial], reset=fresh)
        else:
            self.plot.selected = 0
            self.plot.cells = not bool(self.spec.get("bodies"))
            self.plot.set_frames([initial])
            indices = {body["name"]: i for i, body in enumerate(initial["bodies"])}
            self.plot.links = [(indices[link["a"]], indices[link["b"]]) for link in self.spec.get("thermal_links", ())]

    def show_spec(self, spec, *, fresh=False):
        if fresh:
            self.link_volume.setChecked(False)
        self._stop_playback()
        info = simulation.inspect_spec(spec)
        initial = simulation.initial_frame(spec)
        self._detach()
        self.initial = initial
        self.result = None
        self.spec = spec
        self._set_presentation(initial, fresh)
        bodies = self.initial["bodies"]
        preferred = self.colors.currentData()
        if self.in_volume and (fresh or preferred not in self.plot.ranges):
            preferred = "tracer" if "tracer" in self.plot.ranges else "temperature"
        elif fresh:
            thermal = self.plot.links or any(body.get("luminosity") or body.get("radiating_area")
                                             for body in spec.get("bodies", ()))
            preferred = "density" if "density" in self.plot.ranges else "temperature" if thermal else ""
        self.colors.clear()
        if not self.in_volume and not self.plot.cells:
            self.colors.addItem("Body", "")
        for quantity in self.plot.ranges:
            self.colors.addItem(quantity.replace("_", " ").capitalize(), quantity)
        self.colors.setCurrentIndex(max(0, self.colors.findData(preferred)))
        if fresh or not self.in_volume:
            self.plot.fit()
        self.progress.setValue(0)
        self.slider.setRange(0, 0)
        self.slider.setEnabled(False)
        self.play.setEnabled(False)
        self._updating = True
        self.mode.setCurrentIndex(self.mode.findData(info["mode"]))
        self.gravity.setChecked(spec.get("gravity", False))
        index = 0 if fresh else max(0, min(self.body.currentIndex(), len(bodies) - 1))
        self.body.clear()
        self.body.addItems([body["name"] for body in bodies])
        self.body.setCurrentIndex(index)
        self._updating = False
        self._select(index)
        self._revert()
        self.estimate.setText(f'{info["duration_s"]:.5g} s   ·   {info["estimated_frames"]:,} samples\n'
                              f'Estimated memory   {info["estimated_bytes"] / 1048576:.2f} MiB')
        self.summary.setText(f'{info["backend"].upper()}   /   {info["precision"]}    ·    Energy tolerance {info["energy_tolerance"]:g}'
                             "    ·    See Solver for assumptions.")
        self.diagnostics.setPlainText(self._report(info))
        self.status.setText("Initial conditions. Run to calculate trajectories and temperatures." if spec.get("bodies")
                            else "Set the initial gas state and run to see the wave. Advanced includes tube dimensions.")
        if self.in_volume:
            self.status.setText(f'{info["model"].replace("_", " ").title()}   ·   {info["backend_reason"]}')
        self.run_button.setText("Run simulation")

    def _report(self, data):
        settings = {key: value for key, value in data.items()
                    if key not in ("frames", "limitations", "definition", "checkpoint", "materials")}
        return ("Model limits\n\n" + "\n\n".join(data["limitations"]) +
                "\n\nSolver and units\n\n" + json.dumps(settings, indent=2))

    def _busy(self, busy):
        self.inspector.setEnabled(not busy)
        self.file_controls.setEnabled(not busy)
        self.run_button.setEnabled(not busy)
        self.pause.setEnabled(busy)
        self.pause.setText("Pause")
        self.cancel.setEnabled(busy)
        self.compare.setEnabled(not busy)
        self.bake.setEnabled(bool(not busy and self.result and self.result["verified"]))
        self.export.setEnabled(not busy and bool(self.result))
        self.play.setEnabled(self.export.isEnabled())
        self.slider.setEnabled(self.export.isEnabled())
        self.undo.setEnabled(self.history.canUndo())
        self.redo.setEnabled(self.history.canRedo())

    def run(self):
        if self.worker or not self._apply_fields():
            return
        self._launch(_Run(self.spec))

    def _launch(self, job):
        self._stop_playback()
        self._busy(True)
        self.pause.setEnabled(not job.source_job)
        self.status.setText("Sampling mesh occupancy…" if job.source_job else "Starting solver…")
        self.progress.setRange(0, 0 if job.source_job else 100)
        self.progress.setValue(0)
        self.worker = job
        self._live = []
        self.destroyed.connect(job.stop)
        job.signals.progress.connect(self._progress)
        job.signals.preview.connect(self._preview)
        job.signals.done.connect(self._finished)
        QThreadPool.globalInstance().start(job)

    def _progress(self, step, total):
        if (self.worker and self.sender() is self.worker.signals
                and self.worker.resume.is_set() and not self.worker.cancel.is_set()):
            value = int(100 * step / total)
            self.progress.setValue(value)
            self.status.setText(f"Solving   {value}%    ·    Step {step:,} of {total:,}")

    def _preview(self, frame):
        if self.worker and self.sender() is self.worker.signals and not self.worker.cancel.is_set():
            if self.in_volume:
                self._live.clear()
            self._live.append(frame)
            if len(self._live) > 200:
                self._live = self._live[::2]
            self.plot.set_frames(self._live)
            self._seek(self.plot.index)

    def _pause(self):
        if not self.worker:
            return
        if self.worker.resume.is_set():
            self.worker.resume.clear()
            self.pause.setText("Resume")
            self.status.setText(f"Paused at {self.progress.value()}%")
        else:
            self.worker.resume.set()
            self.pause.setText("Pause")
            self.status.setText("Resuming…")

    def stop(self):
        if self.worker:
            self.worker.stop()
            self.pause.setEnabled(False)
            self.status.setText("Cancelling…")
        self._stop_playback()

    def _detach(self):
        """Release a cancelled run without waiting on the UI thread or accepting stale queued signals."""
        if self.worker:
            self.worker.stop()
            self._complete(None, "Cancelled")

    def _finished(self, result, error):
        if self.worker and self.sender() is self.worker.signals:
            self._complete(result, error)

    def _complete(self, result, error):
        job = self.worker
        self.destroyed.disconnect(job.stop)
        self.worker = None
        self._live.clear()
        if job.source_job:
            self.progress.setRange(0, 100)
            self.progress.setValue(100 if self.result else 0)
            self._busy(False)
            if job.cancel.is_set():
                self.status.setText("Mesh sampling cancelled. The previous source is unchanged.")
            elif error:
                self.status.setText(f"Could not use the mesh. {error}")
            else:
                self._try_change(result["spec"])
                self.status.setText(f'{result["occupied_cells"]:,} cells occupied. Save the experiment to keep the source.')
            return
        if result and not job.cancel.is_set():
            self.result = result
            self.plot.set_frames(result["frames"])
            self.slider.setRange(0, len(result["frames"]) - 1)
            self.slider.setValue(self.slider.maximum())
            self._seek(self.plot.index)
            self.diagnostics.setPlainText(self._report(result))
            d = result["diagnostics"]
            self.summary.setText(f'{result["backend"].upper()}   /   {result["precision"]}    ·    '
                                 f'{d["elapsed_ms"]:.1f} ms elapsed    ·    '
                                 f'Peak energy error {d["max_relative_energy_error"]:.3g}    ·    '
                                 f'Tolerance {result["energy_tolerance"]:.3g}')
            if "max_relative_state_difference" in d:
                check = "Grid" if not self.in_volume and self.plot.cells else "Step"
                self.summary.setText(self.summary.text() + f'    ·    {check} sensitivity {d["max_relative_state_difference"]:.3g}')
            self.status.setText("Solver checks passed. Scrub the timeline to inspect samples."
                                if result["verified"] else "Check Solver for accuracy limits. Reduce the time step and run again.")
            self.progress.setValue(100)
            self.run_button.setText("Run again")
        else:
            self.plot.set_frames(self.result["frames"] if self.result else [self.initial])
            self._seek(self.slider.value())
            self.progress.setValue(0)
            label = "Cancelled" if job.cancel.is_set() else error
            self.status.setText(label + (". Previous result restored." if self.result else ""))
        self._busy(False)

    def _measurement(self, frame):
        if self.in_volume:
            return self.volume_view.measurement()
        body = frame["bodies"][self.plot.selected]
        return {**body, "speed": math.hypot(*body["velocity"])}

    def _compare(self):
        if self.reference is None:
            frame = self.plot.frames[self.plot.index]
            body = self._measurement(frame)
            self.reference = (self.name.text(), frame["time_s"], body)
            self.compare.setText("Unpin sample")
            self._seek(self.plot.index)
        else:
            self.reference = None
            self.compare.setText("Pin sample")
        self.comparison.setVisible(self.reference is not None)

    def _volume_rejected(self, detail):
        self.link_volume.setChecked(False)
        self.status.setText(f"Level preview stopped. {detail}")

    def _toggle_volume(self, enabled):
        renderer = getattr(self.parentWidget(), "live_view", None)
        if not enabled:
            if renderer and hasattr(renderer, "preview_volume"):
                renderer.preview_volume()
            return
        if not renderer or not hasattr(renderer, "preview_volume") or not self.plot.frames:
            self._volume_rejected("Open a Garden level in Lit view first.")
            return
        try:
            renderer.preview_volume(self.plot.frames[self.plot.index], self.asset_id)
        except (ValueError, RuntimeError, OSError, MemoryError) as exc:
            self._volume_rejected(str(exc))

    def hideEvent(self, event):
        self.link_volume.setChecked(False)
        super().hideEvent(event)

    def _seek(self, index):
        self.plot.index = index
        self.plot.update()
        frame = self.plot.frames[index]
        if self.link_volume.isChecked():
            self._toggle_volume(True)
        body = self._measurement(frame)
        position = ", ".join(f"{value:.5g}" for value in body["position"])
        self.clock.setText(f'{frame["time_s"]:.5g} s   /   Step {frame["step"]:,}')
        quantities = (("temperature", "K"), ("speed", "m/s"), ("density", "kg/m³"), ("pressure", "Pa"),
                      ("tracer", "tracer"), ("absorbed_power_w", "W absorbed"),
                      ("liquid_fraction", "liquid"), ("solid_fraction", "solid"))
        if self.reference is not None:
            name, t, previous = self.reference
            change = "   ·   ".join(f"{body[key]-previous[key]:+.5g} {unit}" for key, unit in quantities
                                   if key in previous and key in body and (key != "absorbed_power_w" or
                                                                         body[key] or previous[key]))
            self.comparison.setText(f'Change from {name} / {previous["name"]} at {t:.5g} s    ·    {change}')
        readings = "    ·    ".join(f"{body[key]:.6g} {unit}" for key, unit in quantities
                                   if key in body and (key != "absorbed_power_w" or body[key]))
        self.readout.setText(f'{body["name"]}    ·    {readings}'
                             f'    ·    Position ({position}) m\n'
                             f'Energy {frame["diagnostics"]["energy_j"]:.6g} J    ·    '
                             f'Relative error {frame["diagnostics"]["relative_energy_error"]:.3g}')

    def _play(self):
        if self.timer.isActive():
            self._stop_playback()
        elif self.result and not self.worker:
            if self.slider.value() == self.slider.maximum():
                self.slider.setValue(0)
            self.timer.start()
            self.play.setText("Pause playback")

    def _set_speed(self, index):
        self.timer.setInterval((167, 42, 10)[index])

    def _next(self):
        self.slider.setValue(self.slider.value() + 1)
        if self.slider.value() == self.slider.maximum():
            self._stop_playback()

    def _stop_playback(self):
        self.timer.stop()
        self.play.setText("Play")


    def _confirm(self):
        if self.worker:
            self.status.setText("Cancel the current run before switching experiments.")
            return False
        if not self.has_unsaved_changes():
            return True
        choice = QMessageBox.question(
            self, "Save experiment?", "Save changes to the simulation before leaving?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save,
        )
        return choice == QMessageBox.Discard or (choice == QMessageBox.Save and self.save())

    def reject(self):
        self._detach()
        if self._confirm():
            self.stop()
            if self.has_unsaved_changes():
                self.history.clear()
                self.show_spec(self._baseline)
            super().reject()

    def new_template(self, key):
        if not key or not self._confirm():
            return
        self.history.clear()
        self.name.setText(simulation.templates()[key])
        self.asset_id = ""
        self._baseline = simulation.template(key)
        self.show_spec(self._baseline, fresh=True)
        self.inspector.setCurrentIndex(0)

    def _new(self, index):
        key = self.templates.itemData(index)
        self.templates.setCurrentIndex(0)
        self.new_template(key)

    def _pick_asset(self, type_id, title, current=""):
        from .asset_picker import AssetPickerDialog

        picker = AssetPickerDialog(
            self.api.project_root, self.api.database, registry=self.api.registry,
            allowed_types=(type_id,) if isinstance(type_id, str) else tuple(type_id),
            current_asset_id=current, title=title, parent=self,
        )
        chosen = picker.selected_asset_id if picker.exec() == QDialog.Accepted else ""
        picker.deleteLater()
        return chosen

    def _pick(self):
        chosen = self._pick_asset("tc.procedural_simulation_graph", "Open a physical simulation graph", self.asset_id)
        if chosen:
            self.open_asset(chosen)

    def _use_mesh(self):
        from .scientific_volume_dialogs import mesh_options

        if self.worker or not self.in_volume or not self._apply_fields():
            return
        source = self._pick_asset("tc.static_mesh", "Choose a registered OBJ for the initial source")
        if source and (options := mesh_options(self)):
            self._launch(_Run(self.spec, partial(self.api.scientific_volume_from_mesh, source, **options)))

    def _clear_mesh(self):
        if not self.worker and self.in_volume and self._apply_fields():
            spec = copy.deepcopy(self.spec)
            spec["volume"].pop("source", None)
            spec["volume"]["profile"] = "gaussian"
            try:
                self._try_change(spec)
            except (ValueError, ArithmeticError) as exc:
                self.status.setText(f"Could not reset this source. {exc}")

    def _phase_change(self):
        from .scientific_volume_dialogs import phase_options

        if not self.worker and self.in_volume and self._apply_fields():
            spec = copy.deepcopy(self.spec)
            volume = spec["volume"]
            try:
                values = phase_options(self, volume)
                if values is not None:
                    volume.pop("melting_point", None)
                    volume.pop("latent_heat", None)
                    volume.update(values)
                    self._try_change(spec)
            except (ValueError, ArithmeticError) as exc:
                self.status.setText(f"Could not change phase settings. {exc}")

    def _bake(self):
        from tech_connector.game_engine.authoring.playable_level_service import bake_scientific_volume
        from .scientific_volume_dialogs import placement_options

        if self.worker or not self.in_volume or not self.result or not self.result["verified"]:
            return
        self._stop_playback()
        if self.has_unsaved_changes() or not self.asset_id:
            self.status.setText("Save this experiment first. Its saved definition must match the current run.")
            return
        host = self.parentWidget()
        path = getattr(host, "current_level_path", "")
        active = self.api.database.asset_for_path(path) if path else None
        asset_id = self._pick_asset("tc.level", "Choose a saved level for this volume", active.asset_id if active else "")
        if not asset_id:
            return
        target = self.api.database.asset(asset_id)
        if target is None or not target.source_path.is_file():
            self.status.setText("Choose a saved project level.")
            return
        try:
            index, channel = self.plot.index, self.plot.quantity
            frame = self.result["frames"][index]
            values = placement_options(self, target.source_path.name, frame["time_s"], channel, self.plot.size_m)
            if not values:
                return
            if host:
                host._check_saved_level(target.source_path, "baking the volume")
            receipt = bake_scientific_volume(
                self.api, asset_id, self.asset_id, result=self.result, sample=index, channel=channel, **values,
            )
        except (KeyError, OSError, ValueError, RuntimeError, TypeError) as exc:
            self.status.setText(f"Could not bake this volume. {exc}")
            return
        detail = (f'{receipt["samples"]} samples over {receipt["playback_seconds"]:g} s'
                  if receipt.get("playback_seconds") else f'step {receipt["step"]}')
        if values.get("target_mesh_asset_id"):
            detail += f', forming into the selected mesh over {values["form_seconds"]:g} s'
        self.status.setText(f'Baked {channel} ({detail}) in {target.source_path.name}. Reopen the level to inspect it.')
        if host:
            host._reload_bound_level(receipt["path"], warning="Volume saved. Reopen the level to view the update.")

    def _set_receipt(self, receipt):
        self.asset_id = receipt["asset_id"]
        self.name.setText(Path(self.api.database.asset(self.asset_id).source_path).stem)
        self._baseline = receipt["spec"]
        self._version = receipt["experiment"]
        self.history.setClean()
        self._title()

    def _load(self, receipt):
        self.history.clear()
        self._set_receipt(receipt)
        self.show_spec(receipt["spec"], fresh=True)
        self.inspector.setCurrentIndex(0)

    def open_asset(self, asset_id):
        if not self._confirm():
            return False
        try:
            self._load(self.api.inspect_scientific_simulation(asset_id))
            return True
        except (KeyError, OSError, ValueError, RuntimeError, TypeError) as exc:
            self.status.setText(f"Could not open this experiment. {exc}")
            return False

    def save(self, *, as_new=False, name=""):
        if self.worker or not self._apply_fields():
            return False
        try:
            if not self.asset_id or as_new:
                if not name:
                    name, ok = QInputDialog.getText(
                        self, "Save experiment", "Project asset name", text=self.name.text().replace(" ", "_")
                    )
                    if not ok or not name.strip():
                        return False
                record = self.api.create_scientific_simulation(name.strip(), self.spec)
            else:
                record = self.api.update_scientific_simulation(
                    self.asset_id, self.spec, expected_experiment=self._version
                )
            self._set_receipt(record)
            self.saved.emit(self.asset_id)
            self.status.setText("Saved initial conditions in the project. Export data to keep the recorded samples.")
            return True
        except (KeyError, OSError, ValueError, RuntimeError, TypeError) as exc:
            self.status.setText(f"Could not save this experiment. {exc} Try Save as… to keep a separate copy.")
            return False

    def export_frames(self, path=None):
        if not self.result or self.worker or self._dirty_fields:
            return False
        if not path:
            filename, fmt = QFileDialog.getSaveFileName(
                self, "Export recorded data", str(Path(self.api.project_root) / self.name.text()),
                "All samples (*.csv);;Full result (*.json);;Last sample (*.vtk)"
            )
            if not filename:
                return False
            path = Path(filename)
            if not path.suffix:
                path = path.with_suffix(fmt.split("*")[-1].rstrip(")"))
                if path.exists() and QMessageBox.question(
                    self, "Replace file?", f"Replace {path.name}?"
                ) != QMessageBox.Yes:
                    return False
        try:
            simulation.export_data(self.result, path)
            self.status.setText(f"Exported {path}")
            return True
        except (OSError, ValueError, RuntimeError) as exc:
            self.status.setText(f"Could not export data. {exc}")
            return False
