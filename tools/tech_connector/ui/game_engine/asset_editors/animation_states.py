"""Edit blend spaces, animation states, parameters and transitions."""

from __future__ import annotations
from copy import deepcopy
import math
from pathlib import Path
from typing import Any
import uuid
from tech_connector.game_engine.assets import AssetDatabase
from tech_connector.game_engine.assets.animation_asset_service import (
    evaluate_animation_controller,
    evaluate_blend_space,
    validate_blend_space,
)
from PySide6.QtCore import QSignalBlocker
from PySide6.QtCore import QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .table_values import (
    _parse_cell_value,
    _table_text,
    _json_text,
    _is_float,
    _safe_float,
    _value_type,
)


class BlendSpaceEditorWidget(QWidget):
    """Focused Blend Space authoring with live weights and actionable validation."""

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._loading = False
        self._values: dict[str, Any] = {}
        layout = QVBoxLayout(self)
        from ..blend_space_plot import BlendSpacePlot
        self.plot = BlendSpacePlot(self)
        self.plot.positionChanged.connect(self._set_plot_position)
        title = QLabel("Blend Space Preview")
        title.setStyleSheet("font-size: 16px; font-weight: 600;")
        layout.addWidget(title)
        subtitle = QLabel("Move the preview inputs to inspect normalized runtime sample weights. Samples remain editable in the table.")
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)
        controls = QHBoxLayout()
        self.x_label = QLabel("X")
        self.x = QDoubleSpinBox(); self.x.setDecimals(3); self.x.setKeyboardTracking(False)
        self.y_label = QLabel("Y")
        self.y = QDoubleSpinBox(); self.y.setDecimals(3); self.y.setKeyboardTracking(False)
        controls.addWidget(self.x_label); controls.addWidget(self.x); controls.addWidget(self.y_label); controls.addWidget(self.y); controls.addStretch(1)
        layout.addLayout(controls)
        layout.addWidget(self.plot)
        self.samples = QTableWidget(0, 6)
        self.samples.setHorizontalHeaderLabels(("Sample", "Animation Clip", "X", "Y", "Rate", "Mirror"))
        self.samples.setAlternatingRowColors(True)
        self.samples.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        layout.addWidget(self.samples, 1)
        actions = QHBoxLayout()
        add = QPushButton("Add Sample"); remove = QPushButton("Remove Selected")
        actions.addWidget(add); actions.addWidget(remove); actions.addStretch(1)
        layout.addLayout(actions)
        self.weights = QLabel("No preview weights")
        self.weights.setWordWrap(True)
        self.diagnostics = QLabel("")
        self.diagnostics.setWordWrap(True)
        layout.addWidget(self.weights); layout.addWidget(self.diagnostics)
        self.x.valueChanged.connect(self._refresh_preview); self.y.valueChanged.connect(self._refresh_preview)
        self.samples.itemChanged.connect(self._table_changed)
        add.clicked.connect(self._add_sample); remove.clicked.connect(self._remove_selected)

    def load_settings(self, values: dict[str, Any] | None) -> None:
        self._loading = True
        self._values = deepcopy(dict(values or {}))
        dimensions = 1 if int(self._values.get("dimensions", 2) or 2) == 1 else 2
        axes = list(self._values.get("axes") or [])
        for spin, label, index in ((self.x, self.x_label, 0), (self.y, self.y_label, 1)):
            axis = dict(axes[index]) if index < len(axes) else {"name": "XY"[index], "minimum": -1.0, "maximum": 1.0}
            spin.setRange(float(axis.get("minimum", -1.0)), float(axis.get("maximum", 1.0)))
            label.setText(str(axis.get("name") or "XY"[index]))
        self.y.setVisible(dimensions == 2); self.y_label.setVisible(dimensions == 2)
        preview = dict(self._values.get("preview") or {})
        self.x.setValue(float(preview.get("x", 0.0))); self.y.setValue(float(preview.get("y", 0.0)))
        rows = list(self._values.get("samples") or [])
        self.samples.setRowCount(len(rows))
        for row_index, value in enumerate(rows):
            row = dict(value); position = list(row.get("position") or [0.0, 0.0])
            columns = [row.get("id", f"sample_{row_index}"), row.get("clip_asset_id", ""), position[0] if position else 0.0, position[1] if len(position) > 1 else 0.0, row.get("rate_scale", 1.0), "Yes" if row.get("mirror") else "No"]
            for column, item in enumerate(columns): self.samples.setItem(row_index, column, QTableWidgetItem(str(item)))
        self._loading = False
        self._refresh_preview()

    def settings(self) -> dict[str, Any]:
        values = deepcopy(self._values); dimensions = 1 if int(values.get("dimensions", 2) or 2) == 1 else 2
        rows = []
        for index in range(self.samples.rowCount()):
            text = lambda column: self.samples.item(index, column).text().strip() if self.samples.item(index, column) else ""
            try: position = [float(text(2) or 0.0)] + ([float(text(3) or 0.0)] if dimensions == 2 else [])
            except ValueError: position = [0.0] * dimensions
            try: rate = float(text(4) or 1.0)
            except ValueError: rate = 1.0
            rows.append({"id": text(0) or f"sample_{index}", "clip_asset_id": text(1), "position": position, "rate_scale": rate, "mirror": text(5).casefold() in {"yes", "true", "1", "on"}, "sync_marker": ""})
        values["samples"] = rows; values["preview"] = {"x": float(self.x.value()), "y": float(self.y.value())}
        return values

    def validation_issues(self) -> list[str]:
        return [item.message for item in validate_blend_space(self.settings())]

    def _set_plot_position(self, x: float, y: float) -> None:
        with QSignalBlocker(self.x), QSignalBlocker(self.y):
            self.x.setValue(x)
            self.y.setValue(y)
        self._refresh_preview()

    def _refresh_preview(self, *_args) -> None:
        if self._loading: return
        values = self.settings(); weights = evaluate_blend_space(values, x=self.x.value(), y=self.y.value())
        self.plot.set_preview(values, weights, self.x.value(), self.y.value())
        self.weights.setText("Weights • " + ("  ·  ".join(f"{name}: {weight:.1%}" for name, weight in weights.items()) if weights else "No samples"))
        issues = validate_blend_space(values)
        self.diagnostics.setText("Ready to cook" if not issues else "  •  ".join(f"{item.severity.title()}: {item.message}" for item in issues))

    def _table_changed(self, *_args) -> None:
        if self._loading: return
        self._refresh_preview(); self.changed.emit()

    def _add_sample(self) -> None:
        row = self.samples.rowCount(); self.samples.insertRow(row)
        for column, value in enumerate((f"sample_{row}", "", self.x.value(), self.y.value(), 1.0, "No")): self.samples.setItem(row, column, QTableWidgetItem(str(value)))
        self.changed.emit()

    def _remove_selected(self) -> None:
        rows = sorted({item.row() for item in self.samples.selectedItems()}, reverse=True)
        for row in rows: self.samples.removeRow(row)
        if rows: self._refresh_preview(); self.changed.emit()


class AnimationStateMachineEditorWidget(QWidget):
    """Layer and state authoring with explicit entry state and motion assignment."""

    changed = Signal()

    def __init__(self, project_root: str | Path, database: AssetDatabase, parent=None) -> None:
        super().__init__(parent); self.setAccessibleName("Animation state machine editor"); self.project_root = Path(project_root).resolve(); self.database = database
        self._layers: list[dict[str, Any]] = []; self._current_layer = -1; self._loading = False
        root = QVBoxLayout(self)
        root.addWidget(QLabel("Animation Layers"))
        self.layers_table = QTableWidget(0, 5, self); self.layers_table.setAccessibleName("Animation layers"); self.layers_table.setHorizontalHeaderLabels(["ID", "Name", "Weight", "Blend", "Mask Asset"]); self.layers_table.setMaximumHeight(145); self.layers_table.setSelectionBehavior(QAbstractItemView.SelectRows); root.addWidget(self.layers_table)
        layer_actions = QHBoxLayout(); add_layer = QPushButton("+ Layer"); remove_layer = QPushButton("Delete Layer"); layer_actions.addWidget(add_layer); layer_actions.addWidget(remove_layer); layer_actions.addStretch(1); root.addLayout(layer_actions)
        entry_row = QHBoxLayout(); self.entry_state = QComboBox(self); self.entry_state.setAccessibleName("Animation entry state"); entry_row.addWidget(QLabel("Entry State")); entry_row.addWidget(self.entry_state); entry_row.addStretch(1); root.addLayout(entry_row)
        self.states = QTableWidget(0, 7, self); self.states.setAccessibleName("Animation states"); self.states.setHorizontalHeaderLabels(["ID", "Name", "Motion Type", "Motion Asset", "Speed", "Loop", "Blend Parameters"]); self.states.setSelectionBehavior(QAbstractItemView.SelectRows); root.addWidget(self.states, 1)
        state_actions = QHBoxLayout(); add_state = QPushButton("+ State"); remove_state = QPushButton("Delete State"); choose_motion = QPushButton("Choose Motion..."); state_actions.addWidget(add_state); state_actions.addWidget(remove_state); state_actions.addWidget(choose_motion); state_actions.addStretch(1); root.addLayout(state_actions)
        self.summary = QLabel("", self); root.addWidget(self.summary)
        add_layer.clicked.connect(self._add_layer); remove_layer.clicked.connect(self._remove_layer); add_state.clicked.connect(self._add_state); remove_state.clicked.connect(self._remove_state); choose_motion.clicked.connect(self._choose_motion)
        self.layers_table.currentCellChanged.connect(self._switch_layer); self.layers_table.itemChanged.connect(self._layer_edited); self.states.itemChanged.connect(self._states_edited); self.entry_state.currentTextChanged.connect(self._entry_edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._loading = True; self._layers = deepcopy(list(values.get("layers") or []))
        if not self._layers:
            self._layers = [{"id": "base", "name": "Base Layer", "weight": 1.0, "blend_mode": "override", "mask_asset_id": "", "state_machine": {"entry_state": "entry", "states": [{"id": "entry", "name": "Entry", "motion": None, "speed": 1.0, "loop": True}], "transitions": []}}]
        self.layers_table.setRowCount(0)
        for layer in self._layers:
            row = self.layers_table.rowCount(); self.layers_table.insertRow(row)
            for column, value in enumerate((layer.get("id", "base"), layer.get("name", "Layer"), layer.get("weight", 1.0), layer.get("blend_mode", "override"), layer.get("mask_asset_id", ""))): self.layers_table.setItem(row, column, QTableWidgetItem(str(value)))
        self._current_layer = 0; self.layers_table.selectRow(0); self._load_layer(0); self._loading = False; self._update_summary()

    def settings(self) -> dict[str, Any]:
        self._sync_layer(self._current_layer)
        return {"layers": deepcopy(self._layers)}

    def validation_issues(self) -> list[str]:
        values = self.settings(); issues = []
        for index, layer in enumerate(values["layers"]):
            machine = dict(layer.get("state_machine") or {}); ids = [str(row.get("id") or "") for row in machine.get("states") or []]
            if not ids or any(not value for value in ids): issues.append(f"Animation layer {index + 1} needs named states.")
            if len(ids) != len(set(ids)): issues.append(f"Animation layer {index + 1} has duplicate state IDs.")
            if str(machine.get("entry_state") or "") not in ids: issues.append(f"Animation layer {index + 1} entry state must reference a state.")
        return issues

    def _load_layer(self, row: int) -> None:
        self.states.setRowCount(0); self.entry_state.clear()
        if not 0 <= row < len(self._layers): return
        machine = dict(self._layers[row].get("state_machine") or {})
        for raw in machine.get("states") or []:
            state = dict(raw); motion = state.get("motion"); motion = dict(motion) if isinstance(motion, dict) else ({"type": "clip", "asset_id": motion} if motion else {})
            target = self.states.rowCount(); self.states.insertRow(target)
            values = (state.get("id", "state"), state.get("name", "State"), motion.get("type", "clip"), motion.get("asset_id", ""), state.get("speed", 1.0), "Yes" if state.get("loop", True) else "No", _json_text(motion.get("parameters", {})))
            for column, value in enumerate(values): self.states.setItem(target, column, QTableWidgetItem(str(value)))
            self.entry_state.addItem(str(state.get("id") or ""))
        self.entry_state.setCurrentText(str(machine.get("entry_state") or ""))

    def _sync_layer(self, row: int) -> None:
        if not 0 <= row < len(self._layers): return
        layer = self._layers[row]
        if row < self.layers_table.rowCount():
            layer.update({"id": _table_text(self.layers_table, row, 0) or f"layer_{row}", "name": _table_text(self.layers_table, row, 1) or f"Layer {row + 1}", "weight": _safe_float(_table_text(self.layers_table, row, 2), 1.0), "blend_mode": _table_text(self.layers_table, row, 3) or "override", "mask_asset_id": _table_text(self.layers_table, row, 4)})
        machine = layer.setdefault("state_machine", {}); states = []
        for index in range(self.states.rowCount()):
            motion_asset = _table_text(self.states, index, 3); motion = None
            if motion_asset or _table_text(self.states, index, 2): motion = {"type": _table_text(self.states, index, 2) or "clip", "asset_id": motion_asset, "parameters": _parse_cell_value(_table_text(self.states, index, 6)) or {}}
            states.append({"id": _table_text(self.states, index, 0), "name": _table_text(self.states, index, 1), "motion": motion, "speed": _safe_float(_table_text(self.states, index, 4), 1.0), "loop": _table_text(self.states, index, 5).casefold() in {"yes", "true", "1", "on"}})
        machine["states"] = states; machine["entry_state"] = self.entry_state.currentText(); machine.setdefault("transitions", [])

    def _switch_layer(self, current_row: int, _current_column: int, previous_row: int, _previous_column: int) -> None:
        if self._loading or current_row < 0: return
        self._sync_layer(previous_row); self._loading = True; self._current_layer = current_row; self._load_layer(current_row); self._loading = False; self._update_summary()

    def _add_layer(self) -> None:
        self._sync_layer(self._current_layer); index = len(self._layers); layer_id = f"layer_{index + 1}"
        self._layers.append({"id": layer_id, "name": f"Layer {index + 1}", "weight": 1.0, "blend_mode": "override", "mask_asset_id": "", "state_machine": {"entry_state": "entry", "states": [{"id": "entry", "name": "Entry", "motion": None, "speed": 1.0, "loop": True}], "transitions": []}})
        self.load_settings({"layers": self._layers}); self.layers_table.selectRow(index); self.changed.emit()

    def _remove_layer(self) -> None:
        row = self.layers_table.currentRow()
        if row < 0 or len(self._layers) <= 1: return
        self._layers.pop(row); self.load_settings({"layers": self._layers}); self.changed.emit()

    def _add_state(self) -> None:
        index = self.states.rowCount(); state_id = f"state_{index + 1}"; self.states.insertRow(index)
        for column, value in enumerate((state_id, f"State {index + 1}", "clip", "", 1.0, "Yes", "{}")): self.states.setItem(index, column, QTableWidgetItem(str(value)))
        self._states_edited()

    def _remove_state(self) -> None:
        row = self.states.currentRow()
        if row >= 0: self.states.removeRow(row); self._states_edited()

    def _choose_motion(self) -> None:
        row = self.states.currentRow()
        if row < 0: return
        from tech_connector.ui.game_engine.asset_picker import AssetPickerDialog
        kind = _table_text(self.states, row, 2).casefold(); allowed = ("tc.blend_space",) if kind == "blend_space" else ("tc.animation_clip", "tc.blend_space")
        picker = AssetPickerDialog(self.project_root, self.database, allowed_types=allowed, current_asset_id=_table_text(self.states, row, 3), title="Choose State Motion", parent=self)
        if picker.exec() == QDialog.Accepted:
            self.states.item(row, 3).setText(picker.selected_asset_id)

    def _layer_edited(self, *_args) -> None:
        if not self._loading: self._sync_layer(self._current_layer); self._update_summary(); self.changed.emit()

    def _states_edited(self, *_args) -> None:
        if self._loading: return
        selected = self.entry_state.currentText(); self._loading = True; self.entry_state.clear(); self.entry_state.addItems([_table_text(self.states, row, 0) for row in range(self.states.rowCount())]); self.entry_state.setCurrentText(selected); self._loading = False
        self._sync_layer(self._current_layer); self._update_summary(); self.changed.emit()

    def _entry_edited(self, *_args) -> None:
        if not self._loading: self._sync_layer(self._current_layer); self.changed.emit()

    def _update_summary(self) -> None:
        states = sum(len(dict(layer.get("state_machine") or {}).get("states") or []) for layer in self._layers); self.summary.setText(f"{len(self._layers)} layer(s) - {states} state(s) - supports clips and Blend Spaces")


class AnimationControllerPreviewCanvas(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent); self.state_name = ""; self.normalized_time = 0.0; self.root_motion: dict[str, Any] = {}; self.setMinimumHeight(260)

    def set_preview(self, state_name: str, normalized_time: float, root_motion: dict[str, Any]) -> None:
        self.state_name = str(state_name); self.normalized_time = float(normalized_time); self.root_motion = dict(root_motion or {}); self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self); painter.setRenderHint(QPainter.Antialiasing, True); painter.fillRect(self.rect(), QColor("#071018"))
        center = QPointF(self.width() * .5, self.height() * .55); phase = math.sin(self.normalized_time * math.tau)
        painter.setPen(QPen(QColor("#70d6ff"), 4)); painter.drawLine(center + QPointF(0, -75), center + QPointF(0, 0)); painter.drawEllipse(center + QPointF(-13, -102), 13, 13)
        painter.drawLine(center + QPointF(0, -55), center + QPointF(-32 - phase * 8, -18)); painter.drawLine(center + QPointF(0, -55), center + QPointF(32 + phase * 8, -18)); painter.drawLine(center, center + QPointF(-24 + phase * 10, 55)); painter.drawLine(center, center + QPointF(24 - phase * 10, 55))
        mode = str(self.root_motion.get("mode") or "in_place"); distance = 0.0 if mode in {"in_place", "ignore"} else 70.0 * self.normalized_time
        painter.setPen(QPen(QColor("#f5bd50"), 3)); painter.drawLine(center + QPointF(-35, 78), center + QPointF(-35 + distance, 78)); painter.drawText(12, 22, f"State: {self.state_name or 'None'} | Root Motion: {mode} | t={self.normalized_time:.2f}")


class AnimationControllerDebuggerWidget(QWidget):
    """Deterministic editor simulation with live state, trace, pose, and root-motion feedback."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent); self._values: dict[str, Any] = {}; self._state = ""; self._time = 0.0
        root = QVBoxLayout(self); controls = QHBoxLayout(); self.layer = QComboBox(self); self.play = QPushButton("Play"); self.play.setCheckable(True); step = QPushButton("Step"); reset = QPushButton("Reset")
        controls.addWidget(QLabel("Layer")); controls.addWidget(self.layer); controls.addWidget(self.play); controls.addWidget(step); controls.addWidget(reset); controls.addStretch(1); root.addLayout(controls)
        self.canvas = AnimationControllerPreviewCanvas(self); root.addWidget(self.canvas, 1)
        self.parameters = QTableWidget(0, 3, self); self.parameters.setHorizontalHeaderLabels(["Parameter", "Preview Value", "Type"]); self.parameters.setMaximumHeight(150); root.addWidget(self.parameters)
        self.current = QLabel("No active state", self); root.addWidget(self.current); self.trace = QListWidget(self); self.trace.setMaximumHeight(120); root.addWidget(self.trace)
        self.timer = QTimer(self); self.timer.setInterval(100); self.timer.timeout.connect(self._tick); self.play.toggled.connect(lambda enabled: self.timer.start() if enabled else self.timer.stop()); step.clicked.connect(self._tick); reset.clicked.connect(self.reset); self.layer.currentTextChanged.connect(lambda _value: self.reset()); self.parameters.itemChanged.connect(lambda _item: self._evaluate())

    def load_settings(self, values: dict[str, Any]) -> None:
        self._values = deepcopy(values or {}); self.layer.blockSignals(True); self.layer.clear()
        for layer in self._values.get("layers") or []: self.layer.addItem(str(layer.get("name") or layer.get("id") or "Layer"), str(layer.get("id") or "base"))
        self.layer.blockSignals(False); self.parameters.blockSignals(True); self.parameters.setRowCount(0)
        for name, raw in dict(self._values.get("parameters") or {}).items():
            spec = dict(raw) if isinstance(raw, dict) else {"default": raw}; row = self.parameters.rowCount(); self.parameters.insertRow(row)
            for column, value in enumerate((name, _json_text(spec.get("default")), spec.get("type", _value_type(spec.get("default"))))): self.parameters.setItem(row, column, QTableWidgetItem(str(value)))
            self.parameters.item(row, 0).setFlags(self.parameters.item(row, 0).flags() & ~Qt.ItemIsEditable); self.parameters.item(row, 2).setFlags(self.parameters.item(row, 2).flags() & ~Qt.ItemIsEditable)
        self.parameters.blockSignals(False); self.reset()

    def reset(self) -> None:
        self._state = ""; self._time = 0.0; self.trace.clear(); self._evaluate()

    def preview_state(self) -> dict[str, Any]:
        return {"state": self._state, "normalized_time": self._time, "trace_count": self.trace.count()}

    def _parameter_values(self) -> dict[str, Any]:
        return {_table_text(self.parameters, row, 0): _parse_cell_value(_table_text(self.parameters, row, 1)) for row in range(self.parameters.rowCount())}

    def _tick(self) -> None:
        self._time += 0.1; self._evaluate()

    def _evaluate(self) -> None:
        result = evaluate_animation_controller(self._values, parameter_values=self._parameter_values(), layer_id=str(self.layer.currentData() or ""), current_state=self._state, normalized_time=self._time)
        if result["transitioned"]:
            self.trace.insertItem(0, f"{result['previous_state']} -> {result['current_state']} ({result['transition_id'] or 'transition'})"); self._time = 0.0
        if result.get("consumed_triggers"):
            blocker = QSignalBlocker(self.parameters)
            for row in range(self.parameters.rowCount()):
                if _table_text(self.parameters, row, 0) in result["consumed_triggers"]:
                    self.parameters.item(row, 1).setText("false")
            del blocker
        self._state = str(result["current_state"] or ""); self.current.setText(f"ACTIVE: {self._state or 'None'} - t={self._time:.2f} - motion={result['motion'] or 'None'}")
        self.canvas.set_preview(self._state, self._time, dict(result.get("root_motion") or {}))


class AnimationControllerParametersEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent); root = QVBoxLayout(self)
        self.table = QTableWidget(0, 4, self); self.table.setHorizontalHeaderLabels(["Name", "Type", "Default", "Replicated"]); self.table.setSelectionBehavior(QAbstractItemView.SelectRows); root.addWidget(self.table, 1)
        controls = QHBoxLayout(); add = QPushButton("+ Parameter"); remove = QPushButton("Delete"); controls.addWidget(add); controls.addWidget(remove); controls.addStretch(1); root.addLayout(controls)
        self._loading = False; add.clicked.connect(self._add); remove.clicked.connect(self._remove); self.table.itemChanged.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._loading = True; self.table.setRowCount(0)
        for name, raw in dict(values.get("parameters") or {}).items():
            descriptor = dict(raw) if isinstance(raw, dict) else {"default": raw}
            self._append(str(name), str(descriptor.get("type") or _value_type(descriptor.get("default"))), descriptor.get("default"), bool(descriptor.get("replicated", False)))
        self._loading = False

    def settings(self) -> dict[str, Any]:
        return {"parameters": {_table_text(self.table, row, 0): {"type": _table_text(self.table, row, 1) or "float", "default": _parse_cell_value(_table_text(self.table, row, 2)), "replicated": _table_text(self.table, row, 3).casefold() in {"yes", "true", "1", "on"}} for row in range(self.table.rowCount()) if _table_text(self.table, row, 0)}}

    def validation_issues(self) -> list[str]:
        names = [_table_text(self.table, row, 0) for row in range(self.table.rowCount())]
        return ["Animation parameter names must be unique."] if len(names) != len(set(names)) else []

    def _append(self, name: str, kind: str, default: Any, replicated: bool) -> None:
        row = self.table.rowCount(); self.table.insertRow(row)
        for column, value in enumerate((name, kind, _json_text(default), "Yes" if replicated else "No")): self.table.setItem(row, column, QTableWidgetItem(str(value)))
    def _add(self) -> None: self._append(f"parameter_{self.table.rowCount() + 1}", "float", 0.0, False); self.changed.emit()
    def _remove(self) -> None:
        rows = sorted({item.row() for item in self.table.selectedItems()}, reverse=True)
        for row in rows: self.table.removeRow(row)
        if rows: self.changed.emit()
    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()


class AnimationControllerTransitionsEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent); root = QVBoxLayout(self)
        self.table = QTableWidget(0, 7, self); self.table.setHorizontalHeaderLabels(["Layer", "From", "To", "Condition JSON", "Blend s", "Exit Time", "Interrupt"]); self.table.setSelectionBehavior(QAbstractItemView.SelectRows); root.addWidget(self.table, 1)
        controls = QHBoxLayout(); add = QPushButton("+ Transition"); remove = QPushButton("Delete"); controls.addWidget(add); controls.addWidget(remove); controls.addStretch(1); root.addLayout(controls)
        self._layers: list[dict[str, Any]] = []; self._loading = False; add.clicked.connect(self._add); remove.clicked.connect(self._remove); self.table.itemChanged.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._layers = deepcopy(list(values.get("layers") or [])); self._loading = True; self.table.setRowCount(0)
        for layer in self._layers:
            machine = dict(layer.get("state_machine") or {})
            for transition in machine.get("transitions") or []:
                row = dict(transition); self._append(str(layer.get("id") or "base"), str(row.get("from") or row.get("source") or ""), str(row.get("to") or row.get("target") or ""), row.get("conditions") or row.get("condition") or [], float(row.get("blend_seconds", row.get("duration", 0.2))), row.get("exit_time", ""), str(row.get("interrupt") or "none"), transition_id=str(row.get("id") or ""))
        self._loading = False

    def settings(self) -> dict[str, Any]:
        layers = deepcopy(self._layers) or [{"id": "base", "name": "Base Layer", "state_machine": {"entry_state": "", "states": [], "transitions": []}}]
        by_id = {str(layer.get("id") or "base"): layer for layer in layers}
        for layer in layers: layer.setdefault("state_machine", {})["transitions"] = []
        for row in range(self.table.rowCount()):
            layer_id = _table_text(self.table, row, 0) or "base"; layer = by_id.setdefault(layer_id, {"id": layer_id, "name": layer_id, "state_machine": {"states": [], "transitions": []}})
            item = self.table.item(row, 0)
            transition_id = str(item.data(Qt.UserRole) or "") if item else ""
            machine = layer.setdefault("state_machine", {}); machine.setdefault("transitions", []).append({"id": transition_id or f"transition_{uuid.uuid4().hex[:10]}", "from": _table_text(self.table, row, 1), "to": _table_text(self.table, row, 2), "conditions": _parse_cell_value(_table_text(self.table, row, 3)) or [], "blend_seconds": _safe_float(_table_text(self.table, row, 4), 0.2), "exit_time": _parse_cell_value(_table_text(self.table, row, 5)), "interrupt": _table_text(self.table, row, 6) or "none"})
        return {"layers": list(by_id.values())}

    def apply_to(self, values: dict[str, Any]) -> None:
        """Apply only transition edits to the latest layer/state authoring from the State Machine page."""
        authored_layers = deepcopy(list(values.get("layers") or self._layers))
        edited = self.settings()["layers"]
        transitions_by_id = {
            str(layer.get("id") or "base"): deepcopy(dict(layer.get("state_machine") or {}).get("transitions") or [])
            for layer in edited
        }
        for layer in authored_layers:
            layer_id = str(layer.get("id") or "base")
            layer.setdefault("state_machine", {})["transitions"] = transitions_by_id.get(layer_id, [])
        values["layers"] = authored_layers

    def validation_issues(self) -> list[str]:
        return [
            f"Transition row {row + 1} needs a numeric blend duration."
            for row in range(self.table.rowCount())
            if not _is_float(_table_text(self.table, row, 4))
        ]

    def _append(self, layer: str, source: str, target: str, condition: Any, blend: float, exit_time: Any, interrupt: str, *, transition_id: str = "") -> None:
        row = self.table.rowCount(); self.table.insertRow(row)
        for column, value in enumerate((layer, source, target, _json_text(condition), blend, _json_text(exit_time), interrupt)): self.table.setItem(row, column, QTableWidgetItem(str(value)))
        self.table.item(row, 0).setData(Qt.UserRole, transition_id or f"transition_{uuid.uuid4().hex[:10]}")
    def _add(self) -> None: self._append("base", "", "", [], 0.2, "", "none"); self.changed.emit()
    def _remove(self) -> None:
        rows = sorted({item.row() for item in self.table.selectedItems()}, reverse=True)
        for row in rows: self.table.removeRow(row)
        if rows: self.changed.emit()
    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()
