"""Optimize geometry and edit mesh and character levels of detail."""

from __future__ import annotations
from typing import Any
from tech_connector.game_engine.assets import (
    CHARACTER_PERFORMANCE_PROFILES,
    generate_bone_lods,
    recommended_mesh_lods,
    validate_character_lods,
    GEOMETRY_OPTIMIZATION_PRESETS,
    GEOMETRY_PROCESSORS,
    geometry_optimization_preset,
    plan_geometry_optimization,
)
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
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
    _number_or_default,
    _table_float,
    _table_text,
)


class GeometryOptimizationEditorWidget(QWidget):
    """Ordered processor UX with honest local-backend availability."""

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        toolbar = QHBoxLayout()
        self.preset = QComboBox(self); self.preset.addItems(sorted(GEOMETRY_OPTIMIZATION_PRESETS))
        apply_preset = QPushButton("Apply Preset", self); apply_preset.clicked.connect(self._apply_preset)
        add = QPushButton("+ Processor", self); add.clicked.connect(self.add_stage)
        remove = QPushButton("Delete Stage", self); remove.clicked.connect(self.delete_selected)
        toolbar.addWidget(QLabel("Preset")); toolbar.addWidget(self.preset); toolbar.addWidget(apply_preset)
        toolbar.addWidget(add); toolbar.addWidget(remove); toolbar.addStretch(1)
        root.addLayout(toolbar)
        self.table = QTableWidget(0, 6, self)
        self.table.setHorizontalHeaderLabels(("Stage", "Processor", "Target", "Components", "Backend", "Readiness"))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        root.addWidget(self.table, 1)
        self.summary = QLabel(self)
        self.summary.setWordWrap(True)
        root.addWidget(self.summary)
        self._settings: dict[str, Any] = {}; self._refreshing = False
        self.table.itemChanged.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._settings = dict(values or {})
        self._refreshing = True
        self.preset.setCurrentText(str(self._settings.get("preset") or "character_balanced"))
        self.table.setRowCount(0)
        for stage in self._settings.get("stages") or ():
            self._append_stage(dict(stage or {}))
        self._refreshing = False
        self._update_summary()

    def settings(self) -> dict[str, Any]:
        result = dict(self._settings); stages = []
        for row in range(self.table.rowCount()):
            processor = _table_text(self.table, row, 1).strip().casefold()
            target = _table_text(self.table, row, 2).strip()
            settings: dict[str, Any] = {}
            if processor in {"reduction", "quad_reduction"}: settings["triangle_ratio"] = _number_or_default(target, 1.0)
            elif processor in {"remeshing", "occlusion_mesh"}: settings["on_screen_size"] = int(_number_or_default(target, 256))
            elif processor == "impostor": settings["views"] = int(_number_or_default(target, 16))
            components = [value.strip() for value in _table_text(self.table, row, 3).split(",") if value.strip()]
            stages.append({"stage_id": _table_text(self.table, row, 0), "processor": processor,
                           "enabled": True, "components": components, "settings": settings})
        result.update({"preset": self.preset.currentText(), "stages": stages})
        return result

    def add_stage(self) -> None:
        self._append_stage({"stage_id": f"stage_{self.table.rowCount() + 1}", "processor": "reduction",
                            "enabled": True, "components": [], "settings": {"triangle_ratio": 0.5}})
        self._edited()

    def delete_selected(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        for row in rows: self.table.removeRow(row)
        if rows: self._edited()

    def _apply_preset(self) -> None:
        keep = {key: value for key, value in self._settings.items() if key in {"source_asset_ids", "selection_sets", "execution", "reports"}}
        keep.update(geometry_optimization_preset(self.preset.currentText()))
        self.load_settings(keep)
        self.changed.emit()

    def _append_stage(self, stage: dict[str, Any]) -> None:
        processor = str(stage.get("processor") or "reduction")
        descriptor = GEOMETRY_PROCESSORS.get(processor, {})
        settings = dict(stage.get("settings") or {})
        target = settings.get("triangle_ratio", settings.get("on_screen_size", settings.get("views", "—")))
        values = (stage.get("stage_id", "stage"), processor, target, ", ".join(stage.get("components") or ()),
                  descriptor.get("backend", "unavailable"), descriptor.get("maturity", "experimental"))
        row = self.table.rowCount(); self.table.insertRow(row)
        for column, value in enumerate(values):
            item = QTableWidgetItem(str(value))
            if column in {4, 5}: item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(row, column, item)

    def _edited(self, *_args) -> None:
        if not self._refreshing:
            self._update_summary(); self.changed.emit()

    def _update_summary(self) -> None:
        plan = plan_geometry_optimization(self.settings())
        unavailable = sum(stage["execution_backend"] == "recipe_only" for stage in plan["stages"])
        self.summary.setText(
            f"{len(plan['stages'])} processor stages • {unavailable} awaiting a local backend • "
            "Reduction preserves mesh data; remeshing/proxy stages create new geometry."
        )


class MeshLodEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        guidance = QLabel(
            "Author non-destructive runtime LOD targets. LOD 0 is the source mesh; lower screen sizes transition to reduced geometry."
        )
        guidance.setWordWrap(True)
        guidance.setStyleSheet("color:#9cb4c5;")
        root.addWidget(guidance)
        self.table = QTableWidget(0, 4, self)
        self.table.setHorizontalHeaderLabels(["LOD", "Screen Size", "Triangles %", "Max Deviation"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        root.addWidget(self.table, 1)
        controls = QHBoxLayout()
        add = QPushButton("+ LOD")
        generate = QPushButton("Generate Recommended")
        remove = QPushButton("Delete LOD")
        controls.addWidget(add)
        controls.addWidget(generate)
        controls.addWidget(remove)
        controls.addStretch(1)
        self.cost = QLabel("No authored LOD targets")
        controls.addWidget(self.cost)
        root.addLayout(controls)
        add.clicked.connect(self.add_lod)
        generate.clicked.connect(self.generate_recommended)
        remove.clicked.connect(self.delete_selected)
        self.table.itemChanged.connect(self._table_changed)

    def load_lods(self, values: list[dict[str, Any]] | None) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for index, value in enumerate(values or ()):
            self._append_lod(
                index,
                float(value.get("screen_size", max(0.05, 1.0 / (index + 1)))),
                float(value.get("triangle_percent", 100.0 if index == 0 else 50.0)),
                float(value.get("max_deviation", 0.0)),
            )
        self.table.blockSignals(False)
        self._update_cost()

    def lods(self) -> list[dict[str, Any]]:
        result = []
        for row in range(self.table.rowCount()):
            result.append({
                "level": row,
                "screen_size": _table_float(self.table, row, 1),
                "triangle_percent": _table_float(self.table, row, 2),
                "max_deviation": _table_float(self.table, row, 3),
            })
        return result

    def add_lod(self) -> None:
        row = self.table.rowCount()
        previous = self.lods()[-1] if row else None
        self.table.blockSignals(True)
        self._append_lod(
            row,
            max(0.01, float(previous["screen_size"]) * 0.5) if previous else 1.0,
            max(1.0, float(previous["triangle_percent"]) * 0.5) if previous else 100.0,
            float(previous["max_deviation"]) + 0.5 if previous else 0.0,
        )
        self.table.blockSignals(False)
        self._table_changed()

    def generate_recommended(self) -> None:
        self.load_lods([
            {"screen_size": 1.0, "triangle_percent": 100.0, "max_deviation": 0.0},
            {"screen_size": 0.5, "triangle_percent": 50.0, "max_deviation": 0.5},
            {"screen_size": 0.2, "triangle_percent": 25.0, "max_deviation": 1.5},
            {"screen_size": 0.08, "triangle_percent": 12.5, "max_deviation": 4.0},
        ])
        self.changed.emit()

    def delete_selected(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            self.table.removeRow(row)
        if rows:
            self._renumber()
            self._table_changed()

    def validation_issues(self) -> list[str]:
        lods = self.lods()
        issues = []
        if lods and (lods[0]["triangle_percent"] != 100.0 or lods[0]["screen_size"] != 1.0):
            issues.append("LOD 0 must preserve 100% triangles at screen size 1.0.")
        for previous, current in zip(lods, lods[1:]):
            if current["screen_size"] >= previous["screen_size"]:
                issues.append("LOD screen sizes must decrease at every level.")
                break
            if current["triangle_percent"] >= previous["triangle_percent"]:
                issues.append("LOD triangle percentages must decrease at every level.")
                break
        if any(not 0.0 < lod["screen_size"] <= 1.0 for lod in lods):
            issues.append("LOD screen size must be greater than 0 and at most 1.")
        if any(not 0.0 < lod["triangle_percent"] <= 100.0 for lod in lods):
            issues.append("LOD triangle percentage must be greater than 0 and at most 100.")
        return issues

    def _append_lod(self, level: int, screen_size: float, triangles: float, deviation: float) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        level_item = QTableWidgetItem(str(level))
        level_item.setFlags(level_item.flags() & ~Qt.ItemIsEditable)
        self.table.setItem(row, 0, level_item)
        self.table.setItem(row, 1, QTableWidgetItem(f"{screen_size:.4g}"))
        self.table.setItem(row, 2, QTableWidgetItem(f"{triangles:.4g}"))
        self.table.setItem(row, 3, QTableWidgetItem(f"{deviation:.4g}"))

    def _renumber(self) -> None:
        for row in range(self.table.rowCount()):
            self.table.item(row, 0).setText(str(row))

    def _table_changed(self, *_args) -> None:
        self._update_cost()
        self.changed.emit()

    def _update_cost(self) -> None:
        lods = self.lods()
        if not lods:
            self.cost.setText("No authored LOD targets")
            return
        average = sum(float(item["triangle_percent"]) for item in lods) / len(lods)
        self.cost.setText(f"{len(lods)} levels • average {average:.1f}% source triangles")


class CharacterLodEditorWidget(QWidget):
    """Coupled Mesh LOD and Bone LOD workflow for skinned characters."""

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        summary = QLabel(
            "Mesh LODs reduce geometry while Bone LODs reduce pose evaluation. Source geometry, skeleton, and DCC weights remain unchanged."
        )
        summary.setWordWrap(True)
        root.addWidget(summary)
        controls = QHBoxLayout()
        self.profile = QComboBox(self)
        self.profile.addItems(list(CHARACTER_PERFORMANCE_PROFILES))
        self.lod_count = QSpinBox(self); self.lod_count.setRange(1, 5); self.lod_count.setValue(4)
        self.bone_source = QLineEdit(self)
        self.bone_source.setPlaceholderText("Optional hierarchy: pelvis, spine:pelvis, head:spine, finger:hand")
        self.preserve = QLineEdit(self)
        self.preserve.setPlaceholderText("Always evaluate: weapon_socket, ik_hand_l")
        generate = QPushButton("Generate Mesh + Bone LODs", self)
        generate.clicked.connect(self.generate_recommended)
        for label, widget in (("Profile", self.profile), ("Levels", self.lod_count), ("Bones", self.bone_source), ("Preserve", self.preserve)):
            controls.addWidget(QLabel(label)); controls.addWidget(widget)
        controls.addWidget(generate)
        root.addLayout(controls)
        self.mesh_lods = QTableWidget(0, 7, self)
        self.mesh_lods.setHorizontalHeaderLabels(["LOD", "Screen Size", "Triangles %", "Max Deviation", "Influences", "Bone LOD", "Hysteresis"])
        root.addWidget(self.mesh_lods, 1)
        self.bone_lods = QTableWidget(0, 5, self)
        self.bone_lods.setHorizontalHeaderLabels(["Bone LOD", "Retained", "Removed", "Remapped", "Update Divisor"])
        self.bone_lods.setEditTriggers(QAbstractItemView.NoEditTriggers)
        root.addWidget(self.bone_lods, 1)
        self.cost = QLabel("Generate LODs to see the runtime cost plan.", self)
        self.cost.setWordWrap(True)
        root.addWidget(self.cost)
        self._settings: dict[str, Any] = {}
        self._bone_lod_values: list[dict[str, Any]] = []
        self._refreshing = False
        self.profile.currentTextChanged.connect(self._edited)
        self.mesh_lods.itemChanged.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._settings = dict(values or {})
        self._refreshing = True
        self.profile.setCurrentText(str(self._settings.get("performance_profile") or "balanced"))
        lods = list(self._settings.get("lods") or ())
        self.lod_count.setValue(max(1, min(5, len(lods) or 4)))
        self.mesh_lods.setRowCount(0)
        for index, lod in enumerate(lods):
            self._append_mesh_lod(index, lod)
        self._bone_lod_values = [dict(value) for value in self._settings.get("bone_lods") or ()]
        self._refresh_bone_lods()
        self._refreshing = False
        self._update_cost()

    def settings(self) -> dict[str, Any]:
        result = dict(self._settings)
        result.update({"performance_profile": self.profile.currentText(), "lods": self._mesh_lod_values(),
                       "bone_lods": [dict(value) for value in self._bone_lod_values]})
        return result

    def validation_issues(self) -> list[str]:
        return [issue.message for issue in validate_character_lods(self.settings()) if issue.severity == "error"]

    def generate_recommended(self) -> None:
        count = self.lod_count.value()
        hierarchy = []
        for token in (item.strip() for item in self.bone_source.text().split(",")):
            if not token:
                continue
            name, _separator, parent = token.partition(":")
            hierarchy.append({"name": name.strip(), "parent": parent.strip()})
        preserve = [item.strip() for item in self.preserve.text().split(",") if item.strip()]
        self._refreshing = True
        self.mesh_lods.setRowCount(0)
        for index, lod in enumerate(recommended_mesh_lods(count)):
            self._append_mesh_lod(index, lod)
        self._bone_lod_values = generate_bone_lods(hierarchy, count=count, preserve_bones=preserve)
        self._refresh_bone_lods()
        self._refreshing = False
        self._update_cost()
        self.changed.emit()

    def _mesh_lod_values(self) -> list[dict[str, Any]]:
        values = []
        for row in range(self.mesh_lods.rowCount()):
            values.append({"level": row, "screen_size": _table_float(self.mesh_lods, row, 1),
                           "triangle_percent": _table_float(self.mesh_lods, row, 2),
                           "max_deviation": _table_float(self.mesh_lods, row, 3),
                           "max_influences": int(_table_float(self.mesh_lods, row, 4)),
                           "bone_lod": int(_table_float(self.mesh_lods, row, 5)),
                           "hysteresis": _table_float(self.mesh_lods, row, 6)})
        return values

    def _append_mesh_lod(self, index: int, lod: dict[str, Any]) -> None:
        row = self.mesh_lods.rowCount(); self.mesh_lods.insertRow(row)
        values = (index, lod.get("screen_size", 1.0), lod.get("triangle_percent", 100.0), lod.get("max_deviation", 0.0),
                  lod.get("max_influences", 4), lod.get("bone_lod", index), lod.get("hysteresis", 0.0))
        for column, value in enumerate(values):
            item = QTableWidgetItem(str(value))
            if column == 0: item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.mesh_lods.setItem(row, column, item)

    def _refresh_bone_lods(self) -> None:
        self.bone_lods.setRowCount(0)
        for index, value in enumerate(self._bone_lod_values):
            row = self.bone_lods.rowCount(); self.bone_lods.insertRow(row)
            cells = (index, len(value.get("retained_bones") or ()), len(value.get("removed_bones") or ()),
                     len(value.get("parent_remap") or {}), value.get("evaluation_rate_divisor", 1))
            for column, cell in enumerate(cells): self.bone_lods.setItem(row, column, QTableWidgetItem(str(cell)))

    def _edited(self, *_args) -> None:
        if not self._refreshing:
            self._update_cost(); self.changed.emit()

    def _update_cost(self) -> None:
        lods = self._mesh_lod_values()
        if not lods:
            self.cost.setText("No Mesh LODs are authored; LOD 0 will be used at every distance.")
            return
        details = [f"LOD {item['level']}: {item['triangle_percent']:.1f}% triangles, {item['max_influences']} influences" for item in lods]
        self.cost.setText(f"{self.profile.currentText().title()} • " + " • ".join(details))
