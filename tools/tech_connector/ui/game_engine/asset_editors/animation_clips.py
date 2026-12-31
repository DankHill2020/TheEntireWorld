"""Edit animation curves, keyframes, events, root motion and compression."""

from __future__ import annotations
from copy import deepcopy
import json
import math
from typing import Any
from tech_connector.game_engine.assets.animation_asset_service import validate_animation_clip
from PySide6.QtCore import QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QLineEdit,
    QSlider,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .table_values import (
    _parse_cell_value,
    _table_text,
    _cell_is_checked,
    _json_text,
    _is_float,
    _safe_float,
)


class CurveCanvas(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.keys: list[dict[str, float]] = []
        self.setMinimumHeight(180)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#071018"))
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(QPen(QColor("#173247"), 1))
        for division in range(1, 10):
            x = self.width() * division / 10.0
            painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))
        for division in range(1, 4):
            y = self.height() * division / 4.0
            painter.drawLine(QPointF(0, y), QPointF(self.width(), y))
        if not self.keys:
            painter.setPen(QColor("#7890a1"))
            painter.drawText(self.rect(), Qt.AlignCenter, "Add keys to author a curve")
            return
        frames = [float(item.get("frame", 0.0)) for item in self.keys]
        values = [float(item.get("value", 0.0)) for item in self.keys]
        min_frame, max_frame = min(frames), max(max(frames), min(frames) + 1.0)
        min_value, max_value = min(values), max(max(values), min(values) + 1.0e-6)
        ordered = sorted(self.keys, key=lambda value: float(value.get("frame", 0.0)))

        def project(frame: float, value: float) -> QPointF:
            x = (frame - min_frame) / (max_frame - min_frame) * max(1, self.width() - 16) + 8
            y = self.height() - ((value - min_value) / (max_value - min_value) * max(1, self.height() - 16) + 8)
            return QPointF(x, y)

        points = [project(float(item.get("frame", 0.0)), float(item.get("value", 0.0))) for item in ordered]
        painter.setPen(QPen(QColor("#66e3b4"), 2.0))
        if points:
            curve = QPainterPath(points[0])
            for index, (first, second) in enumerate(zip(ordered, ordered[1:])):
                start = points[index]
                end = points[index + 1]
                if str(first.get("interpolation") or "linear").casefold() == "bezier":
                    frame_delta = max(1.0e-6, float(second["frame"]) - float(first["frame"]))
                    control_a = project(
                        float(first["frame"]) + frame_delta / 3.0,
                        float(first["value"]) + float(first.get("out_tangent", 0.0)) * frame_delta / 3.0,
                    )
                    control_b = project(
                        float(second["frame"]) - frame_delta / 3.0,
                        float(second["value"]) - float(second.get("in_tangent", 0.0)) * frame_delta / 3.0,
                    )
                    painter.setPen(QPen(QColor("#3b6177"), 1.0, Qt.DashLine))
                    painter.drawLine(start, control_a)
                    painter.drawLine(control_b, end)
                    painter.setPen(QPen(QColor("#66e3b4"), 2.0))
                    curve.cubicTo(control_a, control_b, end)
                else:
                    curve.lineTo(end)
            painter.drawPath(curve)
        painter.setBrush(QColor("#eafcff"))
        for point in points:
            painter.drawEllipse(point, 4, 4)


class AssetCurveEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        self.canvas = CurveCanvas(self)
        root.addWidget(self.canvas)
        self.table = QTableWidget(0, 5, self)
        self.table.setHorizontalHeaderLabels(["Frame", "Value", "Interpolation", "In Tangent", "Out Tangent"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        root.addWidget(self.table)
        controls = QHBoxLayout()
        add = QPushButton("+ Key")
        remove = QPushButton("Delete Key")
        controls.addWidget(add)
        controls.addWidget(remove)
        controls.addStretch(1)
        root.addLayout(controls)
        add.clicked.connect(self.add_key)
        remove.clicked.connect(self.delete_selected)
        self.table.itemChanged.connect(self._sync_from_table)

    def load_keys(self, values: list[dict[str, Any]] | None) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for value in values or []:
            self._append_row(
                float(value.get("frame", 0.0)), float(value.get("value", 0.0)),
                str(value.get("interpolation") or "linear"),
                float(value.get("in_tangent", 0.0)), float(value.get("out_tangent", 0.0)),
            )
        self.table.blockSignals(False)
        self._sync_from_table()

    def keys(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self.canvas.keys]

    def validation_issues(self) -> list[str]:
        frames = [float(item["frame"]) for item in self.canvas.keys]
        issues = []
        if len(frames) != len(set(frames)):
            issues.append("Animation curve keys cannot share the same frame.")
        if any(not math.isfinite(float(item["value"])) for item in self.canvas.keys):
            issues.append("Animation curve values must be finite numbers.")
        return issues

    def add_key(
        self, frame: float | None = None, value: float = 0.0, interpolation: str = "linear",
        in_tangent: float = 0.0, out_tangent: float = 0.0,
    ) -> None:
        next_frame = float(frame) if frame is not None else float(self.table.rowCount() * 10)
        self.table.blockSignals(True)
        self._append_row(next_frame, float(value), interpolation, in_tangent, out_tangent)
        self.table.blockSignals(False)
        self._sync_from_table()
        self.changed.emit()

    def _append_row(
        self, frame: float, value: float, interpolation: str, in_tangent: float, out_tangent: float,
    ) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        for column, text in enumerate((
            f"{frame:g}", f"{value:g}", interpolation, f"{in_tangent:g}", f"{out_tangent:g}",
        )):
            self.table.setItem(row, column, QTableWidgetItem(text))

    def delete_selected(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            self.table.removeRow(row)
        self._sync_from_table()
        if rows:
            self.changed.emit()

    def _sync_from_table(self) -> None:
        values = []
        for row in range(self.table.rowCount()):
            try:
                frame = float(self.table.item(row, 0).text())
                value = float(self.table.item(row, 1).text())
            except (AttributeError, ValueError):
                continue
            interpolation = self.table.item(row, 2).text() if self.table.item(row, 2) else "linear"
            try:
                in_tangent = float(self.table.item(row, 3).text())
                out_tangent = float(self.table.item(row, 4).text())
            except (AttributeError, ValueError):
                in_tangent = out_tangent = 0.0
            values.append({
                "frame": frame, "value": value, "interpolation": interpolation,
                "in_tangent": in_tangent, "out_tangent": out_tangent,
            })
        self.canvas.keys = sorted(values, key=lambda item: item["frame"])
        self.canvas.update()


class DopesheetEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        transport = QHBoxLayout()
        self.play_button = QPushButton("Play")
        self.stop_button = QPushButton("Stop")
        self.frame = QSpinBox(self)
        self.frame.setRange(0, 1_000_000)
        self.frame.setPrefix("Frame ")
        self.end_frame = QSpinBox(self)
        self.end_frame.setRange(1, 1_000_000)
        self.end_frame.setValue(120)
        self.end_frame.setPrefix("End ")
        self.fps = QSpinBox(self)
        self.fps.setRange(1, 240)
        self.fps.setValue(30)
        self.fps.setSuffix(" fps")
        self.scrubber = QSlider(Qt.Horizontal, self)
        self.scrubber.setRange(0, 120)
        transport.addWidget(self.play_button)
        transport.addWidget(self.stop_button)
        transport.addWidget(self.frame)
        transport.addWidget(self.scrubber, 1)
        transport.addWidget(self.end_frame)
        transport.addWidget(self.fps)
        root.addLayout(transport)
        self.table = QTableWidget(0, 4, self)
        self.table.setHorizontalHeaderLabels(["Track", "Frame", "Event", "Payload"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        root.addWidget(self.table, 1)
        controls = QHBoxLayout()
        add = QPushButton("+ Event")
        remove = QPushButton("Delete Event")
        controls.addWidget(add)
        controls.addWidget(remove)
        controls.addStretch(1)
        root.addLayout(controls)
        add.clicked.connect(self.add_event)
        remove.clicked.connect(self.delete_selected)
        self.table.itemChanged.connect(self.changed)
        self.play_button.clicked.connect(self.toggle_playback)
        self.stop_button.clicked.connect(self.stop_playback)
        self.frame.valueChanged.connect(self.scrubber.setValue)
        self.scrubber.valueChanged.connect(self.frame.setValue)
        self.end_frame.valueChanged.connect(self._set_end_frame)
        self._playback_timer = QTimer(self)
        self._playback_timer.timeout.connect(self._advance_frame)

    def load_events(self, values: list[dict[str, Any]] | None) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for event in values or []:
            self._append_event(
                str(event.get("track") or "Events"), float(event.get("frame", 0.0)),
                str(event.get("event") or "Event"), str(event.get("payload") or "{}"),
            )
        self.table.blockSignals(False)
        maximum = max((int(float(item.get("frame", 0.0))) for item in values or ()), default=0)
        if maximum > self.end_frame.value():
            self.end_frame.setValue(maximum)

    def toggle_playback(self) -> None:
        if self._playback_timer.isActive():
            self._playback_timer.stop()
            self.play_button.setText("Play")
            return
        self._playback_timer.start(max(1, round(1000.0 / self.fps.value())))
        self.play_button.setText("Pause")

    def stop_playback(self) -> None:
        self._playback_timer.stop()
        self.play_button.setText("Play")
        self.frame.setValue(0)

    def _advance_frame(self) -> None:
        next_frame = self.frame.value() + 1
        self.frame.setValue(0 if next_frame > self.end_frame.value() else next_frame)

    def _set_end_frame(self, value: int) -> None:
        self.scrubber.setMaximum(max(1, int(value)))
        if self.frame.value() > value:
            self.frame.setValue(value)

    def add_event(
        self, track: str = "Events", frame: float | None = None,
        event: str = "Event", payload: str = "{}",
    ) -> None:
        self.table.blockSignals(True)
        self._append_event(track, float(self.table.rowCount() * 10 if frame is None else frame), event, payload)
        self.table.blockSignals(False)
        self.changed.emit()

    def _append_event(self, track: str, frame: float, event: str, payload: str) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        for column, text in enumerate((track, f"{frame:g}", event, payload)):
            self.table.setItem(row, column, QTableWidgetItem(text))

    def delete_selected(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            self.table.removeRow(row)
        if rows:
            self.changed.emit()

    def events(self) -> list[dict[str, Any]]:
        result = []
        for row in range(self.table.rowCount()):
            try:
                frame = float(self.table.item(row, 1).text())
            except (AttributeError, ValueError):
                continue
            result.append({
                "track": self.table.item(row, 0).text() if self.table.item(row, 0) else "Events",
                "frame": frame,
                "event": self.table.item(row, 2).text() if self.table.item(row, 2) else "Event",
                "payload": self.table.item(row, 3).text() if self.table.item(row, 3) else "{}",
            })
        return sorted(result, key=lambda item: (item["frame"], item["track"]))

    def validation_issues(self) -> list[str]:
        issues = []
        for event in self.events():
            try:
                import json
                json.loads(event["payload"])
            except json.JSONDecodeError:
                issues.append(f"{event['event']} at frame {event['frame']:g} has invalid JSON payload.")
        return issues


class AnimationClipTimelineEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent); root = QVBoxLayout(self); form = QFormLayout(); self._loading = False; self._tracks: list[dict[str, Any]] = []
        self.duration = QDoubleSpinBox(self); self.duration.setRange(0.001, 86400.0); self.duration.setDecimals(4)
        self.sample_rate = QDoubleSpinBox(self); self.sample_rate.setRange(1.0, 960.0); self.sample_rate.setDecimals(3)
        self.loop = QCheckBox("Loop during playback", self); self.frame = QSlider(Qt.Horizontal, self); self.frame.setRange(0, 1000)
        form.addRow("Duration Seconds", self.duration); form.addRow("Sample Rate", self.sample_rate); form.addRow("Playback", self.loop); form.addRow("Scrub", self.frame); root.addLayout(form)
        self.table = QTableWidget(0, 5, self); self.table.setHorizontalHeaderLabels(["Track", "Target", "Property", "Keys", "Enabled"]); root.addWidget(self.table, 1)
        self.readout = QLabel("Frame 0"); root.addWidget(self.readout)
        for widget in (self.duration, self.sample_rate): widget.valueChanged.connect(self._edited)
        self.loop.toggled.connect(self._edited); self.table.itemChanged.connect(self._edited); self.frame.valueChanged.connect(self._scrub)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._tracks = deepcopy(list(values.get("tracks") or [])); self._loading = True; self.duration.setValue(float(values.get("duration_seconds", 1.0))); self.sample_rate.setValue(float(values.get("sample_rate", 30.0))); self.loop.setChecked(bool(values.get("loop", True))); self.table.setRowCount(0)
        for index, raw in enumerate(self._tracks):
            track = dict(raw); keys = list(track.get("keys") or track.get("samples") or ()); self._append(str(track.get("id") or f"track_{index}"), str(track.get("target") or track.get("bone") or ""), str(track.get("property") or "transform"), len(keys), bool(track.get("enabled", True)), index)
        self._loading = False; self._scrub()

    def settings(self) -> dict[str, Any]:
        tracks = []
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0); source_index = int(item.data(Qt.UserRole)) if item and item.data(Qt.UserRole) is not None else -1
            track = deepcopy(self._tracks[source_index]) if 0 <= source_index < len(self._tracks) else {}
            track.update({"id": _table_text(self.table, row, 0), "target": _table_text(self.table, row, 1), "property": _table_text(self.table, row, 2) or "transform", "enabled": _cell_is_checked(self.table, row, 4)}); tracks.append(track)
        return {"duration_seconds": self.duration.value(), "sample_rate": self.sample_rate.value(), "loop": self.loop.isChecked(), "tracks": tracks}

    def validation_issues(self) -> list[str]:
        return [item.message for item in validate_animation_clip(self.settings()) if item.severity == "error"]

    def _append(self, name: str, target: str, prop: str, key_count: int, enabled: bool, source_index: int = -1) -> None:
        row = self.table.rowCount(); self.table.insertRow(row)
        for column, value in enumerate((name, target, prop, key_count, "Yes" if enabled else "No")):
            item = QTableWidgetItem(str(value));
            if column == 3: item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(row, column, item)
        self.table.item(row, 0).setData(Qt.UserRole, source_index)
    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()
    def _scrub(self, *_args) -> None:
        seconds = self.duration.value() * self.frame.value() / 1000.0; self.readout.setText(f"{seconds:.3f} s • frame {round(seconds * self.sample_rate.value())}")


class AnimationClipCurvesEditorWidget(QWidget):
    changed = Signal()
    def __init__(self, parent=None) -> None:
        super().__init__(parent); root = QVBoxLayout(self); self._loading = False
        self.table = QTableWidget(0, 4, self); self.table.setHorizontalHeaderLabels(["Curve", "Target", "Type", "Keys JSON"]); root.addWidget(self.table, 1)
        controls = QHBoxLayout(); add = QPushButton("+ Curve"); remove = QPushButton("Delete"); controls.addWidget(add); controls.addWidget(remove); controls.addStretch(1); root.addLayout(controls)
        add.clicked.connect(self._add); remove.clicked.connect(self._remove); self.table.itemChanged.connect(self._edited)
    def load_settings(self, values: dict[str, Any]) -> None:
        self._loading = True; self.table.setRowCount(0)
        for index, raw in enumerate(values.get("curves") or []):
            data = dict(raw); self._append(str(data.get("name") or f"Curve{index + 1}"), str(data.get("target") or ""), str(data.get("type") or "float"), data.get("keys") or [])
        self._loading = False
    def settings(self) -> dict[str, Any]:
        return {"curves": [{"name": _table_text(self.table, row, 0), "target": _table_text(self.table, row, 1), "type": _table_text(self.table, row, 2) or "float", "keys": _parse_cell_value(_table_text(self.table, row, 3)) or []} for row in range(self.table.rowCount()) if _table_text(self.table, row, 0)]}
    def validation_issues(self) -> list[str]:
        names = [_table_text(self.table, row, 0).casefold() for row in range(self.table.rowCount())]
        return ["Animation curve names must be unique."] if len(names) != len(set(names)) else []
    def _append(self, name: str, target: str, kind: str, keys: Any) -> None:
        row = self.table.rowCount(); self.table.insertRow(row)
        for column, value in enumerate((name, target, kind, _json_text(keys))): self.table.setItem(row, column, QTableWidgetItem(str(value)))
    def _add(self) -> None: self._append(f"Curve{self.table.rowCount() + 1}", "", "float", []); self.changed.emit()
    def _remove(self) -> None:
        rows = sorted({item.row() for item in self.table.selectedItems()}, reverse=True)
        for row in rows: self.table.removeRow(row)
        if rows: self.changed.emit()
    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()


class AnimationClipEventsEditorWidget(QWidget):
    changed = Signal()
    def __init__(self, parent=None) -> None:
        super().__init__(parent); root = QVBoxLayout(self); self._loading = False; self.duration = 1.0
        self.events = QTableWidget(0, 4, self); self.events.setHorizontalHeaderLabels(["Time", "Event", "Type", "Payload JSON"]); root.addWidget(QLabel("Events")); root.addWidget(self.events, 1)
        event_actions = QHBoxLayout(); add_event = QPushButton("+ Event"); remove_event = QPushButton("Delete Event"); event_actions.addWidget(add_event); event_actions.addWidget(remove_event); event_actions.addStretch(1); root.addLayout(event_actions)
        self.markers = QTableWidget(0, 2, self); self.markers.setHorizontalHeaderLabels(["Time", "Sync Marker"]); root.addWidget(QLabel("Sync Markers")); root.addWidget(self.markers, 1)
        marker_actions = QHBoxLayout(); add_marker = QPushButton("+ Marker"); remove_marker = QPushButton("Delete Marker"); marker_actions.addWidget(add_marker); marker_actions.addWidget(remove_marker); marker_actions.addStretch(1); root.addLayout(marker_actions)
        add_event.clicked.connect(lambda: self._append_event(0.0, "Event", "gameplay", {})); remove_event.clicked.connect(lambda: self._remove(self.events)); add_marker.clicked.connect(lambda: self._append_marker(0.0, "Footstep")); remove_marker.clicked.connect(lambda: self._remove(self.markers)); self.events.itemChanged.connect(self._edited); self.markers.itemChanged.connect(self._edited)
    def load_settings(self, values: dict[str, Any]) -> None:
        self.duration = float(values.get("duration_seconds", 1.0)); self._loading = True; self.events.setRowCount(0); self.markers.setRowCount(0)
        for raw in values.get("events") or []:
            data = dict(raw); self._append_event(float(data.get("time", 0.0)), str(data.get("name") or data.get("event") or "Event"), str(data.get("type") or "gameplay"), data.get("payload") or {})
        for raw in values.get("sync_markers") or []:
            data = dict(raw); self._append_marker(float(data.get("time", 0.0)), str(data.get("name") or "Marker"))
        self._loading = False
    def settings(self) -> dict[str, Any]:
        return {"events": [{"time": _safe_float(_table_text(self.events, row, 0)), "name": _table_text(self.events, row, 1), "type": _table_text(self.events, row, 2) or "gameplay", "payload": _parse_cell_value(_table_text(self.events, row, 3)) or {}} for row in range(self.events.rowCount())], "sync_markers": [{"time": _safe_float(_table_text(self.markers, row, 0)), "name": _table_text(self.markers, row, 1)} for row in range(self.markers.rowCount())]}
    def validation_issues(self) -> list[str]:
        issues = []
        for table, label in ((self.events, "event"), (self.markers, "sync marker")):
            for row in range(table.rowCount()):
                text = _table_text(table, row, 0)
                if not _is_float(text) or not 0.0 <= _safe_float(text) <= self.duration: issues.append(f"Animation {label} row {row + 1} must lie within the clip duration.")
        return issues
    def _append_event(self, time_value: float, name: str, kind: str, payload: Any) -> None:
        row = self.events.rowCount(); self.events.insertRow(row)
        for column, value in enumerate((time_value, name, kind, _json_text(payload))): self.events.setItem(row, column, QTableWidgetItem(str(value)))
    def _append_marker(self, time_value: float, name: str) -> None:
        row = self.markers.rowCount(); self.markers.insertRow(row)
        for column, value in enumerate((time_value, name)): self.markers.setItem(row, column, QTableWidgetItem(str(value)))
    def _remove(self, table: QTableWidget) -> None:
        rows = sorted({item.row() for item in table.selectedItems()}, reverse=True)
        for row in rows: table.removeRow(row)
        if rows: self.changed.emit()
    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()


class AnimationRootMotionEditorWidget(QWidget):
    changed = Signal()
    def __init__(self, parent=None) -> None:
        super().__init__(parent); form = QFormLayout(self); self._loading = False
        self.mode = QComboBox(self); self.mode.addItems(["preserve", "extract", "consume", "ignore"]); self.root_bone = QLineEdit(self); self.lock_height = QCheckBox("Lock vertical translation", self); self.normalize_scale = QCheckBox("Normalize root scale", self)
        self.additive = QCheckBox("Author as additive animation", self); self.base_pose = QComboBox(self); self.base_pose.addItems(["reference_pose", "first_frame", "clip"]); self.base_clip = QLineEdit(self); self.space = QComboBox(self); self.space.addItems(["local", "mesh"])
        for label, widget in (("Root Motion", self.mode), ("Root Bone", self.root_bone), ("Height", self.lock_height), ("Scale", self.normalize_scale), ("Additive", self.additive), ("Base Pose", self.base_pose), ("Base Clip Asset", self.base_clip), ("Additive Space", self.space)): form.addRow(label, widget)
        for widget in (self.mode, self.base_pose, self.space): widget.currentTextChanged.connect(self._edited)
        for widget in (self.root_bone, self.base_clip): widget.textChanged.connect(self._edited)
        for widget in (self.lock_height, self.normalize_scale, self.additive): widget.toggled.connect(self._edited)
    def load_settings(self, values: dict[str, Any]) -> None:
        root = values.get("root_motion"); root = {"mode": root} if isinstance(root, str) else dict(root or {}); additive = dict(values.get("additive") or {}); self._loading = True
        self.mode.setCurrentText(str(root.get("mode") or "preserve")); self.root_bone.setText(str(root.get("root_bone") or "root")); self.lock_height.setChecked(bool(root.get("lock_height", False))); self.normalize_scale.setChecked(bool(root.get("normalize_scale", True))); self.additive.setChecked(bool(additive.get("enabled", False))); self.base_pose.setCurrentText(str(additive.get("base_pose") or "reference_pose")); self.base_clip.setText(str(additive.get("base_clip_id") or "")); self.space.setCurrentText(str(additive.get("space") or "local")); self._loading = False
    def settings(self) -> dict[str, Any]:
        return {"root_motion": {"mode": self.mode.currentText(), "root_bone": self.root_bone.text().strip() or "root", "lock_height": self.lock_height.isChecked(), "normalize_scale": self.normalize_scale.isChecked()}, "additive": {"enabled": self.additive.isChecked(), "base_pose": self.base_pose.currentText(), "base_clip_id": self.base_clip.text().strip(), "space": self.space.currentText()}}
    def validation_issues(self) -> list[str]:
        return ["Additive clip mode requires a base Animation Clip asset."] if self.additive.isChecked() and self.base_pose.currentText() == "clip" and not self.base_clip.text().strip() else []
    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()


class AnimationCompressionEditorWidget(QWidget):
    changed = Signal()
    def __init__(self, parent=None) -> None:
        super().__init__(parent); form = QFormLayout(self); self._loading = False
        self.preset = QComboBox(self); self.preset.addItems(["lossless", "cinematic", "balanced", "runtime", "mobile"]); self.error = QDoubleSpinBox(self); self.error.setRange(0.0, 10.0); self.error.setDecimals(6); self.rotation = QComboBox(self); self.rotation.addItems(["variable", "quat_96", "quat_48", "full"]); self.translation = QComboBox(self); self.translation.addItems(["variable", "vector_96", "vector_48", "full"]); self.scale = QComboBox(self); self.scale.addItems(["variable", "uniform", "full", "strip"])
        for label, widget in (("Preset", self.preset), ("Error Threshold", self.error), ("Rotation", self.rotation), ("Translation", self.translation), ("Scale", self.scale)): form.addRow(label, widget)
        for widget in (self.preset, self.rotation, self.translation, self.scale): widget.currentTextChanged.connect(self._edited)
        self.error.valueChanged.connect(self._edited)
    def load_settings(self, values: dict[str, Any]) -> None:
        data = dict(values.get("compression") or {}); self._loading = True; self.preset.setCurrentText(str(data.get("preset") or "balanced")); self.error.setValue(float(data.get("error_threshold", 0.001))); self.rotation.setCurrentText(str(data.get("rotation_format") or "variable")); self.translation.setCurrentText(str(data.get("translation_format") or "variable")); self.scale.setCurrentText(str(data.get("scale_format") or "variable")); self._loading = False
    def settings(self) -> dict[str, Any]:
        return {"compression": {"preset": self.preset.currentText(), "error_threshold": self.error.value(), "rotation_format": self.rotation.currentText(), "translation_format": self.translation.currentText(), "scale_format": self.scale.currentText()}}
    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()
