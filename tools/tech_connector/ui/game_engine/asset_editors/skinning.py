"""Edit skin weights, deformation order, weight transfers and export settings."""

from __future__ import annotations
from typing import Any
from tech_connector.game_engine.deformation.skinning_tool_service import normalize_skin_weights
from PySide6.QtCore import Signal
from PySide6.QtGui import QColor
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
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .table_values import (
    _parse_cell_value,
    _table_float,
    _table_text,
    _cell_is_checked,
    _json_text,
)


class SkinWeightsEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._influences: list[dict[str, Any]] = []
        root = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.max_influences = QSpinBox(self)
        self.max_influences.setRange(1, 16)
        self.max_influences.setValue(4)
        self.prune_threshold = QDoubleSpinBox(self)
        self.prune_threshold.setRange(0.0, 1.0)
        self.prune_threshold.setDecimals(6)
        self.prune_threshold.setValue(0.001)
        normalize = QPushButton("Normalize & Enforce Limit")
        add = QPushButton("+ Weight")
        remove = QPushButton("Delete Weight")
        controls.addWidget(QLabel("Max Influences"))
        controls.addWidget(self.max_influences)
        controls.addWidget(QLabel("Prune Below"))
        controls.addWidget(self.prune_threshold)
        controls.addWidget(normalize)
        controls.addWidget(add)
        controls.addWidget(remove)
        controls.addStretch(1)
        root.addLayout(controls)
        self.table = QTableWidget(0, 3, self)
        self.table.setHorizontalHeaderLabels(["Vertex", "Influence", "Weight"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        root.addWidget(self.table, 1)
        self.summary = QLabel("No vertex weights")
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet("background:#0a121a; color:#9fb7c8; border:1px solid #1b3040; padding:6px;")
        root.addWidget(self.summary)
        normalize.clicked.connect(self.normalize_and_prune)
        add.clicked.connect(self.add_weight)
        remove.clicked.connect(self.delete_selected)
        self.max_influences.valueChanged.connect(self._changed)
        self.prune_threshold.valueChanged.connect(self._changed)
        self.table.itemChanged.connect(self._changed)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._influences = [dict(item) for item in values.get("influences") or () if isinstance(item, dict)]
        self.max_influences.blockSignals(True)
        self.max_influences.setValue(int(values.get("max_influences", 4)))
        self.max_influences.blockSignals(False)
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for vertex in values.get("vertex_weights") or ():
            if not isinstance(vertex, dict):
                continue
            index = int(vertex.get("vertex_index", 0))
            for influence, weight in dict(vertex.get("weights") or {}).items():
                self._append_weight(index, str(influence), float(weight))
        self.table.blockSignals(False)
        self._refresh()

    def settings(self) -> dict[str, Any]:
        by_vertex: dict[int, dict[str, float]] = {}
        influence_names = {str(item.get("name") or "") for item in self._influences}
        for row in range(self.table.rowCount()):
            index = int(_table_float(self.table, row, 0))
            influence = _table_text(self.table, row, 1)
            if not influence:
                continue
            by_vertex.setdefault(index, {})[influence] = max(0.0, _table_float(self.table, row, 2))
            influence_names.add(influence)
        influence_by_name = {str(item.get("name") or ""): dict(item) for item in self._influences}
        influences = [influence_by_name.get(name, {"name": name}) for name in sorted(influence_names) if name]
        return {
            "influences": influences,
            "vertex_weights": [
                {"vertex_index": index, "weights": dict(sorted(weights.items()))}
                for index, weights in sorted(by_vertex.items())
            ],
            "max_influences": self.max_influences.value(), "normalize": True,
        }

    def normalize_and_prune(self) -> None:
        settings = self.settings()
        normalized = []
        for vertex in settings["vertex_weights"]:
            normalized.append({
                "vertex_index": vertex["vertex_index"],
                "weights": normalize_skin_weights(
                    vertex["weights"], max_influences=self.max_influences.value(),
                    threshold=self.prune_threshold.value(),
                ),
            })
        self.load_settings({**settings, "vertex_weights": normalized})
        self.changed.emit()

    def add_weight(self) -> None:
        self.table.blockSignals(True)
        self._append_weight(0, "Joint", 1.0)
        self.table.blockSignals(False)
        self._changed()

    def delete_selected(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            self.table.removeRow(row)
        if rows:
            self._changed()

    def validation_issues(self) -> list[str]:
        issues = []
        for vertex in self.settings()["vertex_weights"]:
            weights = vertex["weights"]
            if len(weights) > self.max_influences.value():
                issues.append(f"Vertex {vertex['vertex_index']} exceeds {self.max_influences.value()} influences.")
            if weights and abs(sum(weights.values()) - 1.0) > 1.0e-4:
                issues.append(f"Vertex {vertex['vertex_index']} weights sum to {sum(weights.values()):.6g}, not 1.")
            if any(value < 0.0 for value in weights.values()):
                issues.append(f"Vertex {vertex['vertex_index']} contains a negative weight.")
        return issues

    def _append_weight(self, vertex: int, influence: str, weight: float) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem(str(vertex)))
        self.table.setItem(row, 1, QTableWidgetItem(influence))
        weight_item = QTableWidgetItem(f"{weight:.8g}")
        intensity = max(0.0, min(1.0, weight))
        weight_item.setBackground(QColor.fromRgbF(0.08 + intensity * 0.75, 0.16 + intensity * 0.25, 0.28 - intensity * 0.18))
        self.table.setItem(row, 2, weight_item)

    def _changed(self, *_args) -> None:
        self._refresh()
        self.changed.emit()

    def _refresh(self) -> None:
        settings = self.settings()
        vertices = settings["vertex_weights"]
        influences = {name for vertex in vertices for name in vertex["weights"]}
        invalid = len(self.validation_issues())
        self.summary.setText(
            f"{len(vertices):,} weighted vertices • {len(influences)} influences • "
            f"{invalid} issue{'s' if invalid != 1 else ''}\n"
            "Portable TC skin data remains canonical for USD Skel, FBX, glTF, Unreal, Unity, Blender, Maya, and Houdini transfer."
        )


class SkinDeformerStackEditorWidget(QWidget):
    changed = Signal()
    def __init__(self, parent=None) -> None:
        super().__init__(parent); root = QVBoxLayout(self); self._loading = False; self.table = QTableWidget(0, 4, self); self.table.setHorizontalHeaderLabels(["Deformer", "Type", "Enabled", "Settings JSON"]); root.addWidget(self.table, 1); controls = QHBoxLayout(); add = QPushButton("+ Deformer"); remove = QPushButton("Delete"); up = QPushButton("Move Up"); controls.addWidget(add); controls.addWidget(remove); controls.addWidget(up); controls.addStretch(1); root.addLayout(controls); add.clicked.connect(self._add); remove.clicked.connect(self._remove); up.clicked.connect(self._up); self.table.itemChanged.connect(self._edited)
    def load_settings(self, values: dict[str, Any]) -> None:
        self._loading = True; self.table.setRowCount(0)
        for index, raw in enumerate(values.get("deformers") or []):
            data = dict(raw); self._append(str(data.get("name") or f"Deformer{index + 1}"), str(data.get("type") or "delta_mush"), bool(data.get("enabled", True)), data.get("settings") or {})
        self._loading = False
    def settings(self) -> dict[str, Any]:
        return {"deformers": [{"name": _table_text(self.table, row, 0), "type": _table_text(self.table, row, 1) or "delta_mush", "enabled": _cell_is_checked(self.table, row, 2), "settings": _parse_cell_value(_table_text(self.table, row, 3)) or {}} for row in range(self.table.rowCount())]}
    def validation_issues(self) -> list[str]:
        names = [_table_text(self.table, row, 0).casefold() for row in range(self.table.rowCount())]; return ["Skin deformer names must be unique."] if len(names) != len(set(names)) else []
    def _append(self, name: str, kind: str, enabled: bool, settings: Any) -> None:
        row = self.table.rowCount(); self.table.insertRow(row)
        for column, value in enumerate((name, kind, "Yes" if enabled else "No", _json_text(settings))): self.table.setItem(row, column, QTableWidgetItem(str(value)))
    def _add(self) -> None: self._append(f"Deformer{self.table.rowCount() + 1}", "delta_mush", True, {"iterations": 10}); self.changed.emit()
    def _remove(self) -> None:
        rows = sorted({item.row() for item in self.table.selectedItems()}, reverse=True)
        for row in rows: self.table.removeRow(row)
        if rows: self.changed.emit()
    def _up(self) -> None:
        row = self.table.currentRow()
        if row <= 0: return
        values = [_table_text(self.table, row, column) for column in range(4)]
        previous = [_table_text(self.table, row - 1, column) for column in range(4)]
        for column in range(4): self.table.item(row - 1, column).setText(values[column]); self.table.item(row, column).setText(previous[column])
        self.table.setCurrentCell(row - 1, 0); self.changed.emit()
    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()


class SkinTransferEditorWidget(QWidget):
    changed = Signal()
    def __init__(self, parent=None) -> None:
        super().__init__(parent); form = QFormLayout(self); self._loading = False; self.source = QLineEdit(self); self.mode = QComboBox(self); self.mode.addItems(["topology", "closest_point", "uv", "cage"]); self.distance = QDoubleSpinBox(self); self.distance.setRange(0.0, 1.0e6); self.distance.setDecimals(6); self.normal_weight = QDoubleSpinBox(self); self.normal_weight.setRange(0.0, 1.0); self.unmatched = QComboBox(self); self.unmatched.addItems(["keep", "nearest", "root", "fail"])
        for label, widget in (("Source Skin Binding", self.source), ("Correspondence", self.mode), ("Maximum Distance", self.distance), ("Normal Weight", self.normal_weight), ("Unmatched Vertices", self.unmatched)): form.addRow(label, widget)
        self.source.textChanged.connect(self._edited); self.mode.currentTextChanged.connect(self._edited); self.distance.valueChanged.connect(self._edited); self.normal_weight.valueChanged.connect(self._edited); self.unmatched.currentTextChanged.connect(self._edited)
    def load_settings(self, values: dict[str, Any]) -> None:
        data = dict(values.get("transfer") or {}); self._loading = True; self.source.setText(str(data.get("source_skin_binding_id") or "")); self.mode.setCurrentText(str(data.get("mode") or "topology")); self.distance.setValue(float(data.get("maximum_distance", 0.01))); self.normal_weight.setValue(float(data.get("normal_weight", 0.5))); self.unmatched.setCurrentText(str(data.get("unmatched_policy") or "keep")); self._loading = False
    def settings(self) -> dict[str, Any]:
        return {"transfer": {"source_skin_binding_id": self.source.text().strip(), "mode": self.mode.currentText(), "maximum_distance": self.distance.value(), "normal_weight": self.normal_weight.value(), "unmatched_policy": self.unmatched.currentText()}}
    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()


class SkinExportEditorWidget(QWidget):
    changed = Signal()
    def __init__(self, parent=None) -> None:
        super().__init__(parent); form = QFormLayout(self); self._loading = False; self.format = QComboBox(self); self.format.addItems(["tcskin", "fbx", "usd", "gltf", "json"]); self.max_influences = QSpinBox(self); self.max_influences.setRange(1, 32); self.bake = QCheckBox("Bake deformer stack into exported weights", self); self.include_names = QCheckBox("Include joint names", self); self.destination = QLineEdit(self)
        for label, widget in (("Format", self.format), ("Maximum Influences", self.max_influences), ("Deformers", self.bake), ("Joint Metadata", self.include_names), ("Destination", self.destination)): form.addRow(label, widget)
        self.format.currentTextChanged.connect(self._edited); self.max_influences.valueChanged.connect(self._edited); self.bake.toggled.connect(self._edited); self.include_names.toggled.connect(self._edited); self.destination.textChanged.connect(self._edited)
    def load_settings(self, values: dict[str, Any]) -> None:
        data = dict(values.get("export") or {}); self._loading = True; self.format.setCurrentText(str(data.get("format") or "tcskin")); self.max_influences.setValue(int(data.get("max_influences", values.get("max_influences", 4)))); self.bake.setChecked(bool(data.get("bake_deformers", False))); self.include_names.setChecked(bool(data.get("include_joint_names", True))); self.destination.setText(str(data.get("destination") or "")); self._loading = False
    def settings(self) -> dict[str, Any]:
        return {"export": {"format": self.format.currentText(), "max_influences": self.max_influences.value(), "bake_deformers": self.bake.isChecked(), "include_joint_names": self.include_names.isChecked(), "destination": self.destination.text().strip()}}
    def validation_issues(self) -> list[str]:
        return ["Choose an export destination before using a package-specific format."] if self.format.currentText() != "tcskin" and not self.destination.text().strip() else []
    def _edited(self, *_args) -> None:
        if not self._loading: self.changed.emit()
