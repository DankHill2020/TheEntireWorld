"""Edit cloth, fabrics, hair strands and their bindings."""

from __future__ import annotations
from typing import Any
from tech_connector.game_engine.assets import (
    FABRIC_PRESETS,
    automatic_cloth_maps,
    GROOM_GROUP_PRESETS,
    HAIR_MATERIAL_PRESETS,
    automatic_groom_lods,
    hair_material_preset,
    validate_groom_binding_properties,
    validate_groom_properties,
)
from PySide6.QtCore import Signal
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
    _number_or_default,
    _append_table_row,
    _parse_index_ranges,
    _table_text,
    _cell_is_checked,
)


class ClothSetupEditorWidget(QWidget):
    """Guided cloth setup; detailed vertex painting remains in the shared 3D viewport."""

    changed = Signal()
    paint_requested = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        form = QFormLayout()
        self.quality = QComboBox(self)
        self.quality.addItems(["preview", "realtime", "hero", "cinematic", "custom"])
        self.bake_policy = QComboBox(self)
        self.bake_policy.addItems(["automatic", "runtime", "simulation_cache", "geometry_cache", "vertex_animation_texture"])
        self.preserve_skinning = QCheckBox("Preserve imported bone weights", self)
        self.preserve_skinning.setChecked(True)
        self.preserve_skinning.setEnabled(False)
        self.vertex_count = QSpinBox(self)
        self.vertex_count.setRange(0, 100_000_000)
        self.fixed_vertices = QLineEdit(self)
        self.fixed_vertices.setPlaceholderText("Optional fixed vertices, for example: 0, 1, 24-31")
        form.addRow("Quality", self.quality)
        form.addRow("Cook / Bake", self.bake_policy)
        form.addRow("Skinning", self.preserve_skinning)
        form.addRow("Vertex Count", self.vertex_count)
        form.addRow("Initial Fixed Region", self.fixed_vertices)
        root.addLayout(form)

        actions = QHBoxLayout()
        auto_setup = QPushButton("Auto Setup Maps", self)
        auto_setup.setToolTip("Create reversible starting maps without changing imported skin weights.")
        auto_setup.clicked.connect(self._auto_setup)
        actions.addWidget(auto_setup)
        self.paint_target = QComboBox(self)
        for label, key in (
            ("Skin ↔ Simulation", "skin_simulation"),
            ("Animation Drive", "animation_drive"),
            ("Max Distance", "max_distance"),
            ("Backstop Distance", "backstop_distance"),
            ("Backstop Radius", "backstop_radius"),
            ("Stretch Stiffness", "stretch_stiffness"),
            ("Bend Stiffness", "bend_stiffness"),
            ("Collision Thickness", "collision_thickness"),
            ("Drag", "drag"),
        ):
            self.paint_target.addItem(label, key)
        actions.addWidget(self.paint_target)
        paint = QPushButton("Paint in 3D View", self)
        paint.setToolTip("Open this cloth map on the garment in Garden's shared mesh-paint viewport.")
        paint.clicked.connect(lambda: self.paint_requested.emit(str(self.paint_target.currentData())))
        actions.addWidget(paint)
        actions.addStretch(1)
        root.addLayout(actions)

        self.maps = QTableWidget(0, 4, self)
        self.maps.setHorizontalHeaderLabels(["Map", "Samples", "Minimum", "Maximum"])
        self.maps.setEditTriggers(QAbstractItemView.NoEditTriggers)
        root.addWidget(self.maps, 1)
        self.status = QLabel("Imported bone weights remain authoritative. Cloth maps are an independent deformation layer.")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        self._settings: dict[str, Any] = {}
        self.quality.currentTextChanged.connect(self._controls_changed)
        self.bake_policy.currentTextChanged.connect(self._controls_changed)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._settings = dict(values or {})
        self.quality.setCurrentText(str(self._settings.get("quality_profile") or "realtime"))
        self.bake_policy.setCurrentText(str(self._settings.get("bake_policy") or "automatic"))
        maps = dict(self._settings.get("property_maps") or {})
        self.vertex_count.setValue(max((len(value) for value in maps.values() if isinstance(value, list)), default=0))
        self._refresh_maps(maps)

    def settings(self) -> dict[str, Any]:
        result = dict(self._settings)
        result.update({
            "quality_profile": self.quality.currentText(),
            "bake_policy": self.bake_policy.currentText(),
            "preserve_imported_skinning": True,
        })
        return result

    def _controls_changed(self, _value: str = "") -> None:
        self._settings.update({
            "quality_profile": self.quality.currentText(),
            "bake_policy": self.bake_policy.currentText(),
            "preserve_imported_skinning": True,
        })
        self.changed.emit()

    def _auto_setup(self) -> None:
        count = self.vertex_count.value()
        if count <= 0:
            self.status.setText("Enter the imported garment vertex count before running Auto Setup.")
            return
        try:
            fixed = _parse_index_ranges(self.fixed_vertices.text(), count)
            receipt = automatic_cloth_maps(count, fixed_vertices=fixed)
        except (ValueError, IndexError) as exc:
            self.status.setText(str(exc))
            return
        self._settings["property_maps"] = receipt.property_maps
        self._settings["preserve_imported_skinning"] = True
        self._refresh_maps(receipt.property_maps)
        self.status.setText(
            f"Created cloth maps for {count:,} vertices; preserved imported skinning and fixed {len(fixed):,} vertices."
        )
        self.changed.emit()

    def _refresh_maps(self, maps: dict[str, Any]) -> None:
        self.maps.setRowCount(0)
        for name, raw_values in sorted(maps.items()):
            values = [float(value) for value in raw_values] if isinstance(raw_values, list) else []
            row = self.maps.rowCount()
            self.maps.insertRow(row)
            for column, value in enumerate((name, len(values), min(values, default=0.0), max(values, default=0.0))):
                self.maps.setItem(row, column, QTableWidgetItem(str(value)))


class FabricMaterialEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        form = QFormLayout()
        self.preset = QComboBox(self)
        self.preset.addItems(list(FABRIC_PRESETS))
        form.addRow("Fabric Preset", self.preset)
        self.values = QTableWidget(0, 2, self)
        self.values.setHorizontalHeaderLabels(["Physical Property", "Value"])
        root.addLayout(form)
        root.addWidget(self.values, 1)
        self.preset.currentTextChanged.connect(self._apply_preset)
        self._settings: dict[str, Any] = {}

    def load_settings(self, values: dict[str, Any]) -> None:
        self._settings = dict(values or {})
        self.preset.blockSignals(True)
        self.preset.setCurrentText(str(self._settings.get("preset") or "cotton"))
        self.preset.blockSignals(False)
        self._refresh()

    def settings(self) -> dict[str, Any]:
        return dict(self._settings)

    def _apply_preset(self, name: str) -> None:
        self._settings = {"preset": str(name), **FABRIC_PRESETS[str(name)]}
        self._refresh()
        self.changed.emit()

    def _refresh(self) -> None:
        values = {key: value for key, value in self._settings.items() if key != "preset"}
        self.values.setRowCount(0)
        for key, value in values.items():
            row = self.values.rowCount()
            self.values.insertRow(row)
            self.values.setItem(row, 0, QTableWidgetItem(key.replace("_", " ").title()))
            self.values.setItem(row, 1, QTableWidgetItem(str(value)))


class GroomEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent); root = QVBoxLayout(self)
        actions = QHBoxLayout(); self.lod_count = QSpinBox(self); self.lod_count.setRange(1, 8); self.lod_count.setValue(5)
        add = QPushButton("+ Hair Group", self); add.clicked.connect(self.add_group)
        remove = QPushButton("Delete Group", self); remove.clicked.connect(self.delete_group)
        generate = QPushButton("Generate LOD Chain", self); generate.clicked.connect(self.generate_lods)
        actions.addWidget(add); actions.addWidget(remove); actions.addSpacing(16); actions.addWidget(QLabel("LOD Count")); actions.addWidget(self.lod_count); actions.addWidget(generate); actions.addStretch(1); root.addLayout(actions)
        self.groups = QTableWidget(0, 8, self); self.groups.setHorizontalHeaderLabels(("Group", "Preset", "Curves", "Points", "Guides", "Width mm", "Simulate", "Solver")); self.groups.setSelectionBehavior(QAbstractItemView.SelectRows)
        root.addWidget(QLabel("Hair Groups & Guides")); root.addWidget(self.groups, 1)
        self.lods = QTableWidget(0, 8, self); self.lods.setHorizontalHeaderLabels(("LOD", "Screen Size", "Geometry", "Curve Ratio", "Point Ratio", "Thickness", "Binding", "Simulate"))
        root.addWidget(QLabel("LOD Representations — strands can transition to cards and mesh")); root.addWidget(self.lods, 1)
        self.summary = QLabel(self); self.summary.setWordWrap(True); root.addWidget(self.summary)
        self._settings: dict[str, Any] = {}; self._refreshing = False
        self.groups.itemChanged.connect(self._edited); self.lods.itemChanged.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._settings = dict(values or {}); self._refreshing = True; self.groups.setRowCount(0); self.lods.setRowCount(0)
        for group in self._settings.get("groups") or (): self._append_group(dict(group or {}))
        for lod in self._settings.get("lods") or (): self._append_lod(dict(lod or {}))
        self.lod_count.setValue(max(1, self.lods.rowCount())); self._refreshing = False; self._update_summary()

    def settings(self) -> dict[str, Any]:
        result = dict(self._settings); groups = []
        for row in range(self.groups.rowCount()):
            groups.append({"name": _table_text(self.groups, row, 0), "preset": _table_text(self.groups, row, 1),
                           "curve_count": int(_number_or_default(_table_text(self.groups, row, 2), 0)), "point_count": int(_number_or_default(_table_text(self.groups, row, 3), 0)),
                           "guide_count": int(_number_or_default(_table_text(self.groups, row, 4), 0)), "width_mm": _number_or_default(_table_text(self.groups, row, 5), 0.07),
                           "simulation": {"enabled": _cell_is_checked(self.groups, row, 6), "solver": _table_text(self.groups, row, 7)}})
        lods = []
        for row in range(self.lods.rowCount()):
            lods.append({"lod": int(_number_or_default(_table_text(self.lods, row, 0), row)), "screen_size": _number_or_default(_table_text(self.lods, row, 1), 1.0),
                         "geometry_type": _table_text(self.lods, row, 2), "curve_decimation": _number_or_default(_table_text(self.lods, row, 3), 1.0),
                         "vertex_decimation": _number_or_default(_table_text(self.lods, row, 4), 1.0), "thickness_scale": _number_or_default(_table_text(self.lods, row, 5), 1.0),
                         "binding_type": _table_text(self.lods, row, 6), "simulation": _cell_is_checked(self.lods, row, 7), "visible": True,
                         "angular_threshold_degrees": 2.0 + row * 4.0})
        result.update({"groups": groups, "lods": lods}); return result

    def add_group(self) -> None:
        preset = GROOM_GROUP_PRESETS["scalp"]
        self._append_group({"name": f"Hair Group {self.groups.rowCount() + 1}", "preset": "scalp", "curve_count": 10000,
                            "point_count": 160000, "guide_count": 1000, "width_mm": preset["width_mm"],
                            "simulation": {"enabled": True, "solver": preset["solver"]}}); self._edited()

    def delete_group(self) -> None:
        rows = sorted({index.row() for index in self.groups.selectedIndexes()}, reverse=True)
        for row in rows: self.groups.removeRow(row)
        if rows: self._edited()

    def generate_lods(self) -> None:
        self._refreshing = True; self.lods.setRowCount(0)
        for lod in automatic_groom_lods(count=self.lod_count.value()): self._append_lod(lod)
        self._refreshing = False; self._edited()

    def _append_group(self, group: dict[str, Any]) -> None:
        simulation = dict(group.get("simulation") or {})
        _append_table_row(self.groups, (group.get("name", "Group"), group.get("preset", "scalp"), group.get("curve_count", 0), group.get("point_count", 0),
                                        group.get("guide_count", 0), group.get("width_mm", 0.07), simulation.get("enabled", False), simulation.get("solver", "angular_spring")))

    def _append_lod(self, lod: dict[str, Any]) -> None:
        _append_table_row(self.lods, (lod.get("lod", 0), lod.get("screen_size", 1.0), lod.get("geometry_type", "strands"), lod.get("curve_decimation", 1.0),
                                      lod.get("vertex_decimation", 1.0), lod.get("thickness_scale", 1.0), lod.get("binding_type", "skinning"), lod.get("simulation", False)))

    def _edited(self, *_args) -> None:
        if not self._refreshing: self._update_summary(); self.changed.emit()

    def _update_summary(self) -> None:
        issues = validate_groom_properties(self.settings()); curves = sum(int(_number_or_default(_table_text(self.groups, row, 2), 0)) for row in range(self.groups.rowCount()))
        self.summary.setText(f"{self.groups.rowCount()} groups • {curves:,} render curves • {self.lods.rowCount()} LODs • {sum(issue.severity == 'error' for issue in issues)} blocking issue(s)")


class GroomBindingEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent); root = QVBoxLayout(self); form = QFormLayout()
        self.groom = QLineEdit(self); self.target = QLineEdit(self); self.source = QLineEdit(self); self.mode = QComboBox(self); self.mode.addItems(["skinning", "rigid", "rbf"])
        self.maximum = QDoubleSpinBox(self); self.maximum.setRange(0.0, 1000.0); self.maximum.setDecimals(6); self.maximum.setValue(0.05)
        form.addRow("Groom", self.groom); form.addRow("Target Skeletal Mesh", self.target); form.addRow("Source Skeletal Mesh", self.source); form.addRow("Binding Mode", self.mode); form.addRow("Maximum Root Distance", self.maximum); root.addLayout(form)
        self.summary = QLabel(self); self.summary.setWordWrap(True); root.addWidget(self.summary); root.addStretch(1)
        self._settings: dict[str, Any] = {}; self._refreshing = False
        for widget in (self.groom, self.target, self.source): widget.textChanged.connect(self._edited)
        self.mode.currentTextChanged.connect(self._edited); self.maximum.valueChanged.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._settings = dict(values or {}); self._refreshing = True; self.groom.setText(str(self._settings.get("groom_id") or "")); self.target.setText(str(self._settings.get("target_skeletal_mesh_id") or "")); self.source.setText(str(self._settings.get("source_skeletal_mesh_id") or "")); self.mode.setCurrentText(str(self._settings.get("binding_mode") or "skinning")); self.maximum.setValue(float(self._settings.get("maximum_projection_distance", 0.05))); self._refreshing = False; self._update_summary()

    def settings(self) -> dict[str, Any]:
        result = dict(self._settings); result.update({"groom_id": self.groom.text().strip(), "target_skeletal_mesh_id": self.target.text().strip(), "source_skeletal_mesh_id": self.source.text().strip(), "binding_mode": self.mode.currentText(), "maximum_projection_distance": self.maximum.value()}); return result

    def _edited(self, *_args) -> None:
        if not self._refreshing: self._update_summary(); self.changed.emit()

    def _update_summary(self) -> None:
        issues = validate_groom_binding_properties(self.settings()); self.summary.setText(f"{len(self._settings.get('root_projections') or ()):,.0f} cached roots • {sum(issue.severity == 'error' for issue in issues)} blocking issue(s)")


class HairMaterialEditorWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent); root = QVBoxLayout(self); form = QFormLayout(); self.preset = QComboBox(self); self.preset.addItems(sorted(HAIR_MATERIAL_PRESETS)); apply_button = QPushButton("Apply Physical Preset", self); apply_button.clicked.connect(self._apply)
        preset_row = QHBoxLayout(); preset_row.addWidget(self.preset); preset_row.addWidget(apply_button); form.addRow("Preset", preset_row); self.controls: dict[str, QDoubleSpinBox] = {}
        for key, label in (("melanin", "Melanin"), ("melanin_redness", "Melanin Redness"), ("roughness", "Longitudinal Roughness"), ("radial_roughness", "Radial Roughness"), ("scatter", "Multiple Scattering"), ("specular", "Specular"), ("random_hue", "Random Hue")):
            control = QDoubleSpinBox(self); control.setRange(0.0, 1.0); control.setSingleStep(0.01); control.setDecimals(3); control.valueChanged.connect(self._edited); self.controls[key] = control; form.addRow(label, control)
        root.addLayout(form); summary = QLabel("Physical fiber controls are shared by strands, generated cards, and mesh fallbacks.", self); summary.setWordWrap(True); root.addWidget(summary); root.addStretch(1); self._settings: dict[str, Any] = {}; self._refreshing = False

    def load_settings(self, values: dict[str, Any]) -> None:
        self._settings = dict(values or {}); self._refreshing = True; self.preset.setCurrentText(str(self._settings.get("preset") or "brown_hair"))
        for key, control in self.controls.items(): control.setValue(float(self._settings.get(key, 0.0)))
        self._refreshing = False

    def settings(self) -> dict[str, Any]:
        result = dict(self._settings); result["preset"] = self.preset.currentText(); result.update({key: control.value() for key, control in self.controls.items()}); return result

    def _apply(self) -> None:
        values = hair_material_preset(self.preset.currentText()); values.update({key: value for key, value in self._settings.items() if key not in values}); self.load_settings(values); self.changed.emit()

    def _edited(self, *_args) -> None:
        if not self._refreshing: self.changed.emit()
