"""Edit material parameters and inspect previews, shader code and cost."""

from __future__ import annotations
from copy import deepcopy
from functools import lru_cache
import json
from pathlib import Path
from typing import Any
from tech_connector.game_engine.assets import (
    AssetDatabase,
    MATERIAL_BLEND_MODES,
    MATERIAL_DOMAINS,
    MATERIAL_SHADING_MODELS,
    MaterialService,
    analyze_material_graph,
    material_preset,
)
from tech_connector.game_engine.assets.material_asset_service import FINISH_CONTROLS, MATERIAL_EDITOR_PRESETS
from tech_connector.game_engine.rendering.material_layers import LAYER_KEYS
from tech_connector.game_engine.rendering.surface_authoring import (
    ANIMATED_FAMILIES, ELEMENT_CONTROLS, ELEMENT_FAMILIES, TRANSMISSIVE_FAMILIES,
    SURFACE_CONTROLS, SURFACE_FAMILIES, SURFACE_PRESETS, SURFACE_SCHEMA, linear_rgb, normalized_detail,
)
from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QColorDialog,
    QScrollArea,
    QSizePolicy,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QLineEdit,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .table_values import (
    _render_json,
    _parse_cell_value,
    _get_nested_value,
    _set_nested_value,
    _table_text,
    _json_text,
    _value_type,
)


# Each tuple describes the pattern's width, intensity and ideal surface.
_PATTERN_HELP = {
    "water": ("Foam width", "Foam brightness", "Ripples and foam on a horizontal plane."),
    "lava": ("Crack width", "Molten glow", "Flowing lava under a dark crust."),
    "fire": ("Flame width", "Fire glow", "Place on an upright card. Flames rise from the bottom."),
    "rock": ("Vein width", "Mineral glints", "Rough stone with contrasting mineral veins."),
    "crystal": ("Facet width", "Crystal glints", "Reflective facets on a transparent surface."),
    "laser": ("Beam width", "Laser glow", "Use a long card. The beam follows the U axis."),
}


def _resolved_material_instance(materials: MaterialService, values: dict[str, Any]) -> tuple[dict[str, Any], tuple[str, ...]]:
    """Resolve persisted parents plus the instance's current unsaved overrides."""
    parent_id = str(values.get("parent_material_id") or values.get("parent") or "")
    if not parent_id:
        return {}, ()
    try:
        resolution = materials.resolve(parent_id)
    except (KeyError, ValueError):
        return {}, ()
    resolved = deepcopy(resolution.properties)
    for path, value in dict(values.get("overrides") or {}).items():
        _set_nested_value(resolved, str(path), value)
    switches = dict(resolved.get("static_switches") or {})
    switches.update({str(key): bool(value) for key, value in dict(values.get("static_switch_overrides") or {}).items()})
    resolved["static_switches"] = switches
    return resolved, tuple(resolution.inheritance_chain)


def _material_parameter_group(name: str) -> str:
    key = str(name)
    if key.startswith("surface_detail."):
        return "Surface detail"
    if key.startswith("texture_bindings."):
        return "Textures"
    if key in {"base_color", "roughness", "metalness", "specular", "normal_strength"}:
        return "Surface"
    if key.startswith("emissive"):
        return "Emission"
    if key in {"anisotropy", "ior"}:
        return "Surface"
    if key in {"opacity", "transmission"}:
        return "Transparency"
    if key.startswith("clear_coat"):
        return "Clear Coat"
    if key in {"subsurface_color", "sheen"}:
        return "Advanced Shading"
    return "Custom"


class MaterialPreviewCanvas(QWidget):
    """Cached color-managed CPU swatch. Rendering is deferred while its tab is hidden."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.base_color = QColor("#ffffff")
        self.roughness = .5
        self.metalness = self.exposure = 0.
        self.finish = {}
        self.preview_mesh = "Sphere"
        self.environment = "Studio"
        self.channel = "lit"
        self._values = {}
        self._seconds = 0.
        self._layer_preview = ("All", -1)
        self._image = QImage()
        self._previous = QImage()
        self._error = ""
        self._dirty = True
        self._show_original = False
        self.setMinimumHeight(112)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setToolTip(
            "CPU approximation from procedural channels. Use Lit view or Play in Editor to see the scene, "
            "image maps, reflections and native shader."
        )
        self.setAccessibleName("Material swatch")

    def set_values(self, properties):
        self._values = properties
        self.base_color = QColor(str(properties.get("base_color") or "#ffffff"))
        self.roughness = float(properties.get("roughness", .5))
        self.metalness = float(properties.get("metalness", 0.))
        self.finish = {key: properties.get(key, data[3]) for key, data in FINISH_CONTROLS.items()}
        self.finish["transmission"] *= 1 - float(properties.get("opacity", 1.))
        self.preview_mesh = properties.get("preview_mesh", "Sphere")
        self.environment = properties.get("preview_environment", "Studio")
        self.exposure = properties.get("preview_exposure", 0.)
        self.refresh()

    def refresh(self):
        self._dirty = True
        self.update()

    def set_preview_time(self, seconds):
        self._seconds = float(seconds)
        self.refresh()

    def set_layer_preview(self, mode, index):
        self._layer_preview = (mode, index)
        self.refresh()

    def select_channel(self, channel):
        self.channel = channel
        self.refresh()

    def _draw_swatch(self):
        from .material_swatch import render_swatch

        values = dict(self._values, preview_mesh=self.preview_mesh, preview_environment=self.environment,
                      preview_exposure=self.exposure)
        try:
            self._image = render_swatch(values, self.channel, 192, time_seconds=self._seconds,
                                        layer_preview=self._layer_preview)
            self._error = ""
        except (ValueError, TypeError, KeyError, ArithmeticError) as error:
            self._image = QImage()
            self._error = str(error)
        self._dirty = False

    def remember(self):
        if self._dirty:
            self._draw_swatch()
        self._previous = self._image
        return not self._previous.isNull()

    def compare(self, held):
        self._show_original = held
        self.update()

    def paintEvent(self, _event):
        if self._dirty:
            self._draw_swatch()
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            gradient = QLinearGradient(0, 0, 0, self.height())
            gradient.setColorAt(0, QColor("#263443"))
            gradient.setColorAt(1, QColor("#0e1723"))
            painter.fillRect(self.rect(), gradient)
            side = min(self.width(), self.height())
            image = self._previous if self._show_original else self._image
            if not image.isNull():
                rect = QRect((self.width() - side)//2, (self.height() - side)//2, side, side)
                painter.drawImage(rect, image)
            else:
                painter.setPen(QColor("#ffbd96"))
                painter.drawText(self.rect().adjusted(10, 8, -10, -8), Qt.TextWordWrap | Qt.AlignCenter,
                                 self._error or "Choose a material to preview.")
            painter.setPen(QColor("#accbd9"))
            detail = self._values.get("surface_detail")
            family = detail.get("family") if isinstance(detail, dict) else None
            if self._show_original:
                caption = "Pinned"
            elif self._values.get("material_layers"):
                caption = f"CPU  {self._seconds:.2f} s  ·  {self._layer_preview[0]}"
            elif self._values.get("material_animation") or family in ANIMATED_FAMILIES:
                caption = f"CPU  {self._seconds:.2f} s"
            else:
                caption = "CPU"
            painter.fillRect(4, 2, painter.fontMetrics().horizontalAdvance(caption) + 10, 22,
                             QColor(9, 18, 28, 202))
            painter.drawText(9, 18, caption)
        finally:
            painter.end()


def _combo(values, name):
    combo = QComboBox()
    combo.addItems(values)
    combo.setAccessibleName(name)
    combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(7)
    combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return combo


def _number(label, low, high, default, tooltip, *, integral=False):
    control = QDoubleSpinBox()
    control.setDecimals(0 if integral else 4)
    control.setRange(low, high)
    control.setSingleStep(1. if integral or high > 10 else .025)
    control.setKeyboardTracking(False)
    control.setValue(default)
    control.setAccessibleName(label)
    control.setToolTip(tooltip)
    return control


def _color_row(parent, name):
    row = QHBoxLayout()
    field = QLineEdit(parent)
    field.setAccessibleName(name)
    field.setPlaceholderText("#RRGGBB")
    chip = QPushButton(parent)
    chip.setAccessibleName("Pick " + name.lower())
    chip.setToolTip("Choose a color")
    chip.setFixedWidth(54)

    def refresh(text):
        sample = QPixmap(26, 14)
        color = QColor(text)
        sample.fill(color if color.isValid() else QColor("#ff0055"))
        chip.setIconSize(sample.size())
        chip.setIcon(QIcon(sample))

    def pick():
        color = QColorDialog.getColor(QColor(field.text()), parent, name)
        if color.isValid():
            field.setText(color.name())
            field.editingFinished.emit()

    field.textChanged.connect(refresh)
    chip.clicked.connect(pick)
    row.addWidget(field, 1)
    row.addWidget(chip)
    return field, row


def _add_preview_tools(editor, layout):
    channels = {"Lit": "lit", "Color": "base_color", "Roughness": "roughness", "Metalness": "metalness",
                "Normal": "normal", "Height": "height", "Emission": "emissive", "Opacity": "opacity"}
    row = QHBoxLayout()
    editor.channel = _combo(list(channels), "Preview channel")
    editor.channel.currentTextChanged.connect(lambda key: editor.canvas.select_channel(channels[key]))
    editor.pin = QPushButton("Pin")
    editor.pin.setToolTip("Keep a snapshot of this preview for comparison.")
    editor.compare = QPushButton("Hold to compare")
    editor.compare.setToolTip("Hold down to view the pinned snapshot.")
    editor.compare.setEnabled(False)
    editor.pin.clicked.connect(lambda: editor.compare.setEnabled(editor.canvas.remember()))
    editor.compare.pressed.connect(lambda: editor.canvas.compare(True))
    editor.compare.released.connect(lambda: editor.canvas.compare(False))
    row.addWidget(editor.channel, 1)
    row.addWidget(editor.pin)
    row.addWidget(editor.compare)
    layout.addLayout(row)


class MaterialInstanceEditorWidget(QWidget):
    """Inheritance-first Material Instance inspector with explicit override state."""

    changed = Signal()

    def __init__(self, project_root: str | Path, database: AssetDatabase, asset_id: str, parent=None) -> None:
        super().__init__(parent)
        self.materials = MaterialService(project_root, database)
        self.asset_id = str(asset_id)
        self._settings: dict[str, Any] = {}
        self._loading = False
        root = QVBoxLayout(self)
        header = QHBoxLayout()
        self.parent_id = QLineEdit(self)
        self.parent_id.setPlaceholderText("Parent Material asset ID")
        choose_parent = QPushButton("Choose…", self); choose_parent.setAccessibleName("Choose parent Material"); choose_parent.clicked.connect(self._choose_parent)
        self.inheritance = QLabel("No parent resolved", self)
        self.inheritance.setStyleSheet("color:#91aaba;")
        header.addWidget(QLabel("Parent")); header.addWidget(self.parent_id, 1); header.addWidget(choose_parent); header.addWidget(self.inheritance)
        root.addLayout(header)
        self.parameters = QTableWidget(0, 5, self)
        self.parameters.setHorizontalHeaderLabels(["Parameter", "Group", "Inherited", "Override", "State"])
        self.parameters.setSelectionBehavior(QAbstractItemView.SelectRows)
        root.addWidget(self.parameters, 2)
        actions = QHBoxLayout()
        add = QPushButton("Add Override", self); add.clicked.connect(self._add_override)
        revert = QPushButton("Revert Selected", self); revert.clicked.connect(self._revert_selected)
        clear = QPushButton("Revert All", self); clear.clicked.connect(self._revert_all)
        actions.addWidget(add); actions.addWidget(revert); actions.addWidget(clear); actions.addStretch(1)
        root.addLayout(actions)
        self.switches = QTableWidget(0, 4, self)
        self.switches.setHorizontalHeaderLabels(["Static Switch", "Inherited", "Override", "State"])
        root.addWidget(self.switches, 1)
        switch_actions = QHBoxLayout(); override_switch = QPushButton("Override Switch", self); revert_switch = QPushButton("Revert Switch", self); override_switch.clicked.connect(self._override_switch); revert_switch.clicked.connect(self._revert_switch); switch_actions.addWidget(override_switch); switch_actions.addWidget(revert_switch); switch_actions.addStretch(1); root.addLayout(switch_actions)
        self.summary = QLabel(self)
        self.summary.setWordWrap(True)
        root.addWidget(self.summary)
        self.parent_id.editingFinished.connect(self._parent_changed)
        self.parameters.itemChanged.connect(self._edited)
        self.switches.itemChanged.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._loading = True
        self._settings = dict(values or {})
        parent_id = str(self._settings.get("parent_material_id") or self._settings.get("parent") or "")
        self.parent_id.setText(parent_id)
        inherited: dict[str, Any] = {}
        groups: dict[str, Any] = {}
        chain: tuple[str, ...] = ()
        if parent_id:
            try:
                resolution = self.materials.resolve(parent_id)
                inherited = resolution.properties
                groups = dict(inherited.get("parameter_groups") or {})
                chain = resolution.inheritance_chain
            except (KeyError, ValueError):
                pass
        overrides = dict(self._settings.get("overrides") or {})
        standard = (
            "base_color", "roughness", "metalness", "specular", "normal_strength",
            "emissive_color", "emissive_intensity", "opacity", "clear_coat",
            "clear_coat_roughness", "subsurface_color", "transmission", "ior", "sheen", "anisotropy",
        )
        fields = []
        if isinstance(inherited.get("surface_detail"), dict):
            detail = inherited["surface_detail"]
            try:
                detail = normalized_detail(detail)
            except (TypeError, ValueError):
                pass  # Retain unsupported fields for inspection and validation.
            inherited = dict(inherited, surface_detail=detail)
            fields = [f"surface_detail.{key}" for key in detail if key != "schema"]
        names = list(dict.fromkeys([*standard, *fields, *dict(inherited.get("parameters") or {}), *overrides]))
        self.parameters.setRowCount(0)
        for name in names:
            inherited_value = _get_nested_value(inherited, name)
            override = overrides.get(name)
            group = str(dict(groups.get(name) or {}).get("group") or _material_parameter_group(name))
            self._append_parameter(name, group, inherited_value, override, name in overrides)
        switches = dict(inherited.get("static_switches") or {})
        switch_overrides = dict(self._settings.get("static_switch_overrides") or {})
        self.switches.setRowCount(0)
        for name in sorted(set(switches) | set(switch_overrides)):
            row = self.switches.rowCount(); self.switches.insertRow(row)
            inherited_switch = bool(switches.get(name, False)); is_override = name in switch_overrides
            for column, value in enumerate((name, str(inherited_switch).lower(), str(bool(switch_overrides[name])).lower() if is_override else "", "Overridden" if is_override else "Inherited")):
                item = QTableWidgetItem(value)
                if column in {0, 1, 3}: item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                self.switches.setItem(row, column, item)
        self.inheritance.setText(f"{len(chain)} level(s) • root {chain[0]}" if chain else "Parent unresolved")
        self._loading = False
        self._update_summary()

    def settings(self) -> dict[str, Any]:
        result = dict(self._settings)
        result["material_version"] = 2
        result["parent_material_id"] = self.parent_id.text().strip()
        result.pop("parent", None)
        overrides: dict[str, Any] = {}
        for row in range(self.parameters.rowCount()):
            state = _table_text(self.parameters, row, 4)
            name = _table_text(self.parameters, row, 0)
            raw = _table_text(self.parameters, row, 3)
            if state == "Overridden" and name:
                overrides[name] = _parse_cell_value(raw)
        result["overrides"] = overrides
        switches: dict[str, bool] = {}
        for row in range(self.switches.rowCount()):
            if _table_text(self.switches, row, 3) == "Overridden":
                switches[_table_text(self.switches, row, 0)] = _table_text(self.switches, row, 2).casefold() in {"true", "1", "yes", "on"}
        result["static_switch_overrides"] = switches
        return result

    def resolved_properties(self) -> dict[str, Any]:
        return _resolved_material_instance(self.materials, self.settings())[0]

    def validation_issues(self) -> list[str]:
        parent_id = self.parent_id.text().strip()
        if not parent_id:
            return ["Material Instance requires a parent Material or Material Instance."]
        record = self.materials.database.asset(parent_id)
        if record is None or record.asset_type not in {"tc.material", "tc.material_instance"}:
            return ["Parent must reference an existing Material or Material Instance."]
        try:
            normalized_detail(self.resolved_properties().get("surface_detail", {}))
        except (ValueError, TypeError) as error:
            return [str(error)]
        return []

    def _append_parameter(self, name: str, group: str, inherited: Any, override: Any, is_override: bool) -> None:
        row = self.parameters.rowCount(); self.parameters.insertRow(row)
        values = (name, group, _render_json(inherited), _render_json(override) if is_override else "", "Overridden" if is_override else "Inherited")
        for column, value in enumerate(values):
            item = QTableWidgetItem(str(value))
            if column in {0, 1, 2, 4}: item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            if name.startswith("surface_detail."):
                key = name.split(".", 1)[1]
                entry = ELEMENT_CONTROLS.get(key) or SURFACE_CONTROLS.get(key)
                if entry:
                    item.setToolTip(f"{entry[0]} ({entry[1]} to {entry[2]}). {entry[4]}")
            self.parameters.setItem(row, column, item)

    def _add_override(self) -> None:
        row = self.parameters.currentRow()
        if row < 0:
            self._append_parameter("CustomParameter", "Custom", "0.0", 0.0, True)
        else:
            inherited = _table_text(self.parameters, row, 2)
            self.parameters.item(row, 3).setText(inherited)
            self.parameters.item(row, 4).setText("Overridden")
        self._edited()

    def _revert_selected(self) -> None:
        row = self.parameters.currentRow()
        if row >= 0:
            self.parameters.item(row, 3).setText("")
            self.parameters.item(row, 4).setText("Inherited")
            self._edited()

    def _revert_all(self) -> None:
        for row in range(self.parameters.rowCount()):
            self.parameters.item(row, 3).setText("")
            self.parameters.item(row, 4).setText("Inherited")
        self._edited()

    def _parent_changed(self) -> None:
        values = self.settings()
        self.load_settings(values)
        self.changed.emit()

    def _choose_parent(self) -> None:
        from tech_connector.ui.game_engine.asset_picker import AssetPickerDialog
        picker = AssetPickerDialog(self.materials.project_root, self.materials.database, allowed_types=("tc.material", "tc.material_instance"), current_asset_id=self.parent_id.text().strip(), title="Choose Parent Material", parent=self)
        workspace = self.window()
        if hasattr(workspace, "locate_asset"): picker.locateRequested.connect(workspace.locate_asset)
        if hasattr(workspace, "open_asset_id"): picker.inspectRequested.connect(workspace.open_asset_id)
        if picker.exec() == QDialog.Accepted and picker.selected_asset_id != self.asset_id:
            self.parent_id.setText(picker.selected_asset_id); self._parent_changed()

    def _override_switch(self) -> None:
        row = self.switches.currentRow()
        if row < 0: return
        self.switches.item(row, 2).setText(self.switches.item(row, 1).text()); self.switches.item(row, 3).setText("Overridden"); self._edited()

    def _revert_switch(self) -> None:
        row = self.switches.currentRow()
        if row < 0: return
        self.switches.item(row, 2).setText(""); self.switches.item(row, 3).setText("Inherited"); self._edited()

    def _edited(self, item=None) -> None:
        if self._loading:
            return
        if isinstance(item, QTableWidgetItem):
            table = item.tableWidget()
            value_column = 3 if table is self.parameters else 2
            if table is not None and item.column() == value_column:
                # Typing in the override column has the same effect as Add Override.
                # Clearing the cell restores inheritance without losing zero values.
                state = table.item(item.row(), value_column + 1)
                if state is not None:
                    self._loading = True
                    try:
                        state.setText("Overridden" if item.text().strip() else "Inherited")
                    finally:
                        self._loading = False
        self._update_summary(); self.changed.emit()

    def _update_summary(self) -> None:
        overrides = sum(_table_text(self.parameters, row, 4) == "Overridden" for row in range(self.parameters.rowCount()))
        static = sum(_table_text(self.switches, row, 3) == "Overridden" for row in range(self.switches.rowCount()))
        self.summary.setText(f"{overrides} parameter override(s) • {static} static override(s) • up to {2 ** static} compiled permutation(s)")


class MaterialInstancePreviewEditorWidget(QWidget):
    """Live resolved preview for a Material Instance without exposing parent-owned values."""

    changed = Signal()

    def __init__(self, project_root: str | Path, database: AssetDatabase, asset_id: str, parent=None) -> None:
        super().__init__(parent)
        self.materials = MaterialService(project_root, database)
        self.asset_id = str(asset_id)
        self._authoring: dict[str, Any] = {}
        self._loading = False
        root = QVBoxLayout(self)
        self.canvas = MaterialPreviewCanvas(self); root.addWidget(self.canvas, 1)
        _add_preview_tools(self, root)
        controls = QFormLayout()
        controls.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.preview_mesh = _combo(["Sphere", "Cube", "Plane", "Pool"], "Preview shape")
        self.environment = _combo(["Studio", "Outdoor", "Night", "Neutral", "Grazing"], "Light rig")
        self.exposure = _number("Exposure", -5., 5., 0., "Preview exposure in stops.")
        self.exposure.setSingleStep(.25)
        controls.addRow("Shape", self.preview_mesh)
        controls.addRow("Lighting", self.environment)
        controls.addRow("Exposure", self.exposure)
        root.addLayout(controls)
        self.summary = QLabel("", self); self.summary.setWordWrap(True); root.addWidget(self.summary)
        self.preview_mesh.currentTextChanged.connect(self._preview_changed)
        self.environment.currentTextChanged.connect(self._preview_changed)
        self.exposure.valueChanged.connect(self._preview_changed)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._loading = True
        self._authoring = dict(values or {})
        resolved, chain = _resolved_material_instance(self.materials, self._authoring)
        mesh = str(self._authoring.get("preview_mesh") or resolved.get("preview_mesh") or "Sphere")
        environment = str(self._authoring.get("preview_environment") or resolved.get("preview_environment") or "Studio")
        exposure = float(self._authoring.get("preview_exposure", resolved.get("preview_exposure", 0.0)))
        self.preview_mesh.setCurrentText(mesh); self.environment.setCurrentText(environment); self.exposure.setValue(exposure)
        self.canvas.set_values(dict(resolved, preview_mesh=mesh, preview_environment=environment,
                                    preview_exposure=exposure))
        override_count = len(dict(self._authoring.get("overrides") or {}))
        self.summary.setText(f"Resolved through {len(chain)} parent level(s) - {override_count} parameter override(s) - preview updates before save")
        self._loading = False

    load_instance_settings = load_settings

    def settings(self) -> dict[str, Any]:
        return {"preview_mesh": self.preview_mesh.currentText(), "preview_environment": self.environment.currentText(), "preview_exposure": float(self.exposure.value())}

    def _preview_changed(self, *_args) -> None:
        if self._loading:
            return
        self.canvas.preview_mesh = self.preview_mesh.currentText(); self.canvas.environment = self.environment.currentText(); self.canvas.exposure = float(self.exposure.value())
        self.canvas.refresh(); self.changed.emit()


class MaterialInstanceCostEditorWidget(QWidget):
    """Readable inherited shader cost and concrete instance permutation report."""

    def __init__(self, project_root: str | Path, database: AssetDatabase, asset_id: str, parent=None) -> None:
        super().__init__(parent)
        self.materials = MaterialService(project_root, database)
        self.asset_id = str(asset_id)
        self._authoring: dict[str, Any] = {}
        self._report: dict[str, Any] = {}
        root = QVBoxLayout(self)
        toolbar = QHBoxLayout(); self.platform = QComboBox(self); self.platform.addItems(["desktop", "windows", "mobile", "android", "ios", "web"])
        toolbar.addWidget(QLabel("Target Platform")); toolbar.addWidget(self.platform); toolbar.addStretch(1); root.addLayout(toolbar)
        self.table = QTableWidget(0, 2, self); self.table.setHorizontalHeaderLabels(["Metric", "Value"]); self.table.horizontalHeader().setStretchLastSection(True); root.addWidget(self.table, 1)
        self.diagnostics = QLabel("", self); self.diagnostics.setWordWrap(True); root.addWidget(self.diagnostics)
        self.platform.currentTextChanged.connect(lambda _value: self._refresh())

    def load_settings(self, values: dict[str, Any]) -> None:
        self._authoring = dict(values or {}); self._refresh()

    load_instance_settings = load_settings

    def report(self) -> dict[str, Any]:
        return deepcopy(self._report)

    def _refresh(self) -> None:
        resolved, chain = _resolved_material_instance(self.materials, self._authoring)
        issues, stats = analyze_material_graph(dict(resolved.get("graph") or {}), platform=self.platform.currentText())
        overrides = dict(self._authoring.get("overrides") or {}); static_overrides = dict(self._authoring.get("static_switch_overrides") or {})
        active_switches = dict(resolved.get("static_switches") or {})
        permutation_key = ", ".join(f"{name}={'1' if value else '0'}" for name, value in sorted(active_switches.items())) or "Default"
        self._report = {**stats, "inheritance_depth": len(chain), "parameter_overrides": len(overrides), "static_overrides": len(static_overrides), "permutation_key": permutation_key}
        rows = (
            ("Inheritance depth", len(chain)), ("Parameter overrides", len(overrides)), ("Static overrides", len(static_overrides)),
            ("Graph nodes", stats["node_count"]), ("Estimated ALU", stats["estimated_alu"]), ("Texture samples", stats["texture_samples"]),
            ("Potential graph permutations", stats["permutations"]), ("This instance permutation", permutation_key),
        )
        self.table.setRowCount(len(rows))
        for row, (name, value) in enumerate(rows):
            self.table.setItem(row, 0, QTableWidgetItem(str(name))); self.table.setItem(row, 1, QTableWidgetItem(str(value)))
        warnings = [issue.message for issue in issues]
        budget = "HIGH COST" if stats["estimated_alu"] > 120 or stats["texture_samples"] > 12 else "WITHIN GUIDANCE"
        self.diagnostics.setText(f"{budget} - " + (" - ".join(warnings) if warnings else "No graph diagnostics for this target."))


class MaterialCompileInspectorWidget(QWidget):
    """Truthful shader cost, permutation, and generated-source inspection."""

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.platform = QComboBox(self); self.platform.addItems(["desktop", "mobile", "windows", "linux", "macos"])
        self.quality = QComboBox(self); self.quality.addItems(["low", "medium", "high", "cinematic"])
        controls.addWidget(QLabel("Target")); controls.addWidget(self.platform)
        controls.addWidget(QLabel("Quality")); controls.addWidget(self.quality); controls.addStretch(1)
        root.addLayout(controls)
        self.stats = QTableWidget(0, 2, self); self.stats.setHorizontalHeaderLabels(["Metric", "Value"])
        root.addWidget(self.stats, 1)
        self.diagnostics = QLabel(self); self.diagnostics.setWordWrap(True); root.addWidget(self.diagnostics)
        self._values: dict[str, Any] = {}
        self.platform.currentTextChanged.connect(self._refresh)
        self.quality.currentTextChanged.connect(self._refresh)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._values = dict(values or {}); self._refresh()

    def _refresh(self, *_args) -> None:
        issues, stats = analyze_material_graph(dict(self._values.get("graph") or {}), platform=self.platform.currentText())
        rows = (
            ("Nodes", stats["node_count"]), ("Connections", stats["connection_count"]),
            ("Estimated ALU", stats["estimated_alu"]), ("Texture Samples", stats["texture_samples"]),
            ("Static Switches", stats["static_switches"]), ("Maximum Permutations", stats["permutations"]),
            ("Expensive Nodes", ", ".join(stats["expensive_nodes"]) or "None"),
        )
        self.stats.setRowCount(0)
        for label, value in rows:
            row = self.stats.rowCount(); self.stats.insertRow(row)
            self.stats.setItem(row, 0, QTableWidgetItem(str(label))); self.stats.setItem(row, 1, QTableWidgetItem(str(value)))
        messages = [f"{item.severity.upper()} • {item.message}" for item in issues]
        if not any(item.severity == "error" for item in issues):
            from tech_connector.game_engine.assets.material_asset_service import resolve_surface_graph

            try:
                resolve_surface_graph(self._values)
            except ValueError as error:
                messages.append(f"GRAPH ONLY • {error}")
        self.diagnostics.setText("\n".join(messages) or "No graph diagnostics for this target.")


class ShaderGeneratedCodeWidget(QWidget):
    """Inspect the actual graph and its requested stage and target."""

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self); controls = QHBoxLayout()
        self.stage = QComboBox(self); self.stage.addItems(["surface", "vertex", "fragment", "compute", "post_process"])
        self.language = QComboBox(self); self.language.addItems(["portable", "hlsl", "glsl", "metal", "spirv"])
        self.platform = QComboBox(self); self.platform.addItems(["desktop", "windows", "linux", "macos", "mobile"])
        controls.addWidget(QLabel("Stage")); controls.addWidget(self.stage)
        controls.addWidget(QLabel("Language")); controls.addWidget(self.language)
        controls.addWidget(QLabel("Platform")); controls.addWidget(self.platform); controls.addStretch(1)
        root.addLayout(controls)
        self.code = QPlainTextEdit(self); self.code.setReadOnly(True)
        self.code.setStyleSheet("font-family:Consolas,monospace; background:#071018; color:#cde8f6;")
        root.addWidget(self.code, 1)
        self.summary = QLabel(self); root.addWidget(self.summary)
        self._values: dict[str, Any] = {}
        self.stage.currentTextChanged.connect(self._edited)
        self.language.currentTextChanged.connect(self._edited)
        self.platform.currentTextChanged.connect(self._refresh)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._values = dict(values or {})
        for control in (self.stage, self.language): control.blockSignals(True)
        self.stage.setCurrentText(str(self._values.get("stage") or "surface"))
        self.language.setCurrentText(str(self._values.get("language") or "portable"))
        for control in (self.stage, self.language): control.blockSignals(False)
        self._refresh()

    def settings(self) -> dict[str, Any]:
        return {"stage": self.stage.currentText(), "language": self.language.currentText()}

    def _edited(self, *_args) -> None:
        self._refresh(); self.changed.emit()

    def _refresh(self, *_args) -> None:
        graph = dict(self._values.get("graph") or {})
        lines = [
            "Graph inspection · source compilation unavailable in this view",
            f"{self.stage.currentText()}  /  {self.language.currentText()}  /  {self.platform.currentText()}",
            "",
            json.dumps(graph, indent=2, ensure_ascii=False),
        ]
        self.code.setPlainText("\n".join(lines))
        issues, stats = analyze_material_graph(graph, platform=self.platform.currentText())
        self.summary.setText(f"{stats['node_count']} nodes • {stats['estimated_alu']} ALU • {stats['texture_samples']} texture sample(s) • {len(issues)} diagnostic(s)")


@lru_cache(maxsize=1)
def _surface_fields():
    # Only fields owned by presets. The asset editor owns graphs, maps and custom parameters.
    keys = {key for preset in MATERIAL_EDITOR_PRESETS for key in material_preset(preset)}
    return keys.difference({"static_switches", "parameters", "parameter_groups", "texture_bindings",
                            "graph", "platform_overrides", "material_version"})


class MaterialPreviewEditorWidget(QWidget):
    """Edit the material document without replacing graphs, maps or parameters."""

    changed = Signal()

    beforeCommand = Signal()
    OPTIONAL_FIELDS = frozenset(("surface_detail", "material_animation", *LAYER_KEYS))
    _style_fields = ("toon", "bands", "softness", "rim", "halftone", "ink", "highlight")
    _preview_fields = ("preview_mesh", "preview_environment", "preview_exposure")

    def __init__(self, parent=None, *, project=None) -> None:
        super().__init__(parent)
        self._loaded = {}
        self._inputs = {}
        self._loading = True
        self._detail = {}
        self._detail_edits = set()
        self._applied_preset = "default_lit"
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(5)
        presets = QHBoxLayout()
        self.preset = _combo([], "Search material presets")
        self.preset.setEditable(True)
        self.preset.setInsertPolicy(QComboBox.NoInsert)
        self.preset.completer().setFilterMode(Qt.MatchContains)
        self.preset.completer().setCaseSensitivity(Qt.CaseInsensitive)
        self.preset.lineEdit().setClearButtonEnabled(True)
        self.preset.lineEdit().setPlaceholderText("Search finishes")
        self.preset.setToolTip("Type to find a starting point. Press Use preset to change your surface.")
        for name in dict.fromkeys((*SURFACE_PRESETS, *MATERIAL_EDITOR_PRESETS)):
            preset = material_preset(name)
            sample = QPixmap(16, 16)
            sample.fill(QColor(preset.get("base_color", "#ffffff")))
            self.preset.addItem(QIcon(sample), name.replace("_", " ").title(), name)
            if name in _PATTERN_HELP:
                self.preset.setItemData(self.preset.count() - 1, _PATTERN_HELP[name][2], Qt.ToolTipRole)
        self.apply_preset = QPushButton("Use preset")
        self.apply_preset.setToolTip("Replace surface settings. Keep the material graph, maps and custom parameters.")
        self.apply_preset.clicked.connect(self._apply_preset)
        presets.addWidget(self.preset, 1)
        presets.addWidget(self.apply_preset)
        root.addLayout(presets)
        self.canvas = MaterialPreviewCanvas(self)
        root.addWidget(self.canvas, 2)
        _add_preview_tools(self, root)
        self.section = _combo(["Surface", "Pattern and fibers", "Stylized lighting", "Coat and transparency",
                               "Preview lighting", "Render settings", "Animation", "Layers"], "Material controls")
        root.addWidget(self.section)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.NoFrame)
        self.scroll.setMinimumHeight(103)
        root.addWidget(self.scroll, 3)
        self.pages = []
        self.detail_controls = {}
        self._pattern_rows = {}

        def number(label, tooltip, low=0., high=1., default=0.):
            control = _number(label, low, high, default, tooltip)
            control.valueChanged.connect(self._update_preview)
            return control

        def add_detail(form, key):
            if key in ("secondary_color", "shadow_color"):
                label = "Accent color" if key == "secondary_color" else "Shadow color"
                control, row = _color_row(self, label)
                control.editingFinished.connect(lambda: self._detail_changed(key))
            else:
                label, *options = ELEMENT_CONTROLS.get(key) or SURFACE_CONTROLS[key]
                control = row = _number(label, *options, integral=key == "bands")
                control.valueChanged.connect(lambda _v: self._detail_changed(key))
            self.detail_controls[key] = control
            form.addRow(label, row)
            return row

        form = self._page()
        self.base_color, color = _color_row(self, "Base color")
        self.base_color.editingFinished.connect(self._update_preview)
        self.family = _combo(list(SURFACE_FAMILIES), "Surface pattern")
        self.family.setToolTip("Switch patterns and their rendering settings. Use a preset to change the full finish.")
        self.family.currentTextChanged.connect(lambda _v: self._detail_changed("family"))
        self.roughness = number("Roughness", "Lower values sharpen reflected light.", default=.5)
        self.metalness = number("Metalness", "Use 1 for exposed metals and 0 for nonmetals.")
        form.addRow("Base color", color)
        form.addRow("Pattern", self.family)
        self.motion_hint = QLabel()
        self.motion_hint.setWordWrap(True)
        self.motion_hint.setAccessibleName("Surface motion")
        form.addRow(self.motion_hint)
        self.layer_link = QPushButton("Add material layers…")
        self.layer_link.setToolTip("Blend other materials, paint masks or start with a layered example.")
        self.layer_link.clicked.connect(lambda: self.section.setCurrentText("Layers"))
        form.addRow(self.layer_link)
        form.addRow("Roughness", self.roughness)
        form.addRow("Metalness", self.metalness)
        add_detail(form, "wetness")
        add_detail(form, "wear")
        self.emissive_intensity = number("Emission intensity", "Brightness of the emissive color.", high=100000.)
        form.addRow("Emission", self.emissive_intensity)
        self.pattern = self._page()
        self.pattern_name = QLabel()
        self.pattern_name.setWordWrap(True)
        self.pattern.addRow(self.pattern_name)
        for key in (*ELEMENT_CONTROLS, "secondary_color", "scale", "angle", "detail", "variation", "seed", "fuzz",
                    "pile", "thread_width", "compression", "thickness", "scatter", "freckles"):
            self._pattern_rows[key] = add_detail(self.pattern, key)

        self.detail_controls["speed"].setSingleStep(.1)
        self.detail_controls["intensity"].setSingleStep(.1)
        form = self._page()
        style_hint = QLabel("Mix cel shading over any surface. Use zero for the original lighting.")
        style_hint.setWordWrap(True)
        form.addRow(style_hint)
        add_detail(form, "shadow_color")
        for key in self._style_fields:
            add_detail(form, key)

        form = self._page()
        self.finish_controls = {}
        for key, options in FINISH_CONTROLS.items():
            control = _number(*options)
            control.valueChanged.connect(self._update_preview)
            form.addRow(options[0], control)
            self.finish_controls[key] = control
        self.opacity = number("Opacity", "Controls the opaque fraction of transmissive glass.", default=1.)
        form.addRow("Opacity", self.opacity)

        form = self._page()
        self.exposure = number("Exposure", "Preview exposure in stops.", -5., 5.)
        self.exposure.setSingleStep(.25)
        self.preview_mesh = _combo(["Sphere", "Cube", "Plane", "Pool"], "Preview shape")
        self.environment = _combo(["Studio", "Outdoor", "Night", "Neutral", "Grazing"], "Light rig")
        form.addRow("Shape", self.preview_mesh)
        form.addRow("Lighting", self.environment)
        form.addRow("Exposure", self.exposure)
        scope = QLabel("CPU preview uses the procedural maps. Inspect image textures, graph effects and final "
                       "lighting in the native player.")
        scope.setWordWrap(True)
        form.addRow(scope)

        form = self._page()
        self.domain = _combo(list(MATERIAL_DOMAINS), "Domain")
        self.shading_model = _combo(list(MATERIAL_SHADING_MODELS), "Shading model")
        self.blend_mode = _combo(list(MATERIAL_BLEND_MODES), "Blend mode")
        self.two_sided = QCheckBox("Render both sides")
        form.addRow("Domain", self.domain)
        form.addRow("Shading model", self.shading_model)
        form.addRow("Blend mode", self.blend_mode)
        form.addRow(self.two_sided)
        for combo in (self.domain, self.shading_model, self.blend_mode, self.preview_mesh, self.environment):
            combo.currentTextChanged.connect(self._update_preview)
        self.two_sided.toggled.connect(self._update_preview)
        from .material_animation import MaterialAnimationEditor

        form = self._page()
        self.animation = MaterialAnimationEditor(self)
        form.addRow(self.animation)
        self.animation.changed.connect(self._update_preview)
        self.animation.timeChanged.connect(self.canvas.set_preview_time)
        from .material_layers import MaterialLayersEditor

        if project is None and hasattr(parent, "project_root") and hasattr(parent, "database"):
            project = (parent.project_root, parent.database)
        self.layers = MaterialLayersEditor(self.animation, self._preview_properties, project, self)
        self._page().addRow(self.layers)
        self.layers.beforeCommand.connect(self.beforeCommand)
        self.animation.beforeCommand.connect(self.beforeCommand)
        self.layers.changed.connect(self._update_preview)
        self.layers.previewChanged.connect(self.canvas.set_layer_preview)
        self.layers.exampleChosen.connect(self._apply_example)
        self.section.currentIndexChanged.connect(self._select_section)
        self._select_section(0)
        self.load_settings({})

    def _page(self):
        page = QWidget(self)
        page.hide()
        form = QFormLayout(page)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setContentsMargins(3, 4, 8, 5)
        self.pages.append(page)
        return form

    def _select_section(self, index):
        previous = self.scroll.takeWidget()
        if previous is not None:
            previous.hide()
            previous.setParent(self)
        self.scroll.setWidget(self.pages[index])
        self.pages[index].show()
        self.scroll.verticalScrollBar().setValue(0)

    def _refresh_pattern(self):
        family = self.family.currentText()
        self.section.setItemText(1, "Pattern and motion" if family in ANIMATED_FAMILIES else
                                 "Pattern detail" if family in ELEMENT_FAMILIES else "Pattern and fibers")
        if family in _PATTERN_HELP:
            width, intensity, hint = _PATTERN_HELP[family]
            for key, label in (("width", width), ("intensity", intensity)):
                self.pattern.labelForField(self._pattern_rows[key]).setText(label)
                self.detail_controls[key].setAccessibleName(label)
            self.pattern_name.setText(hint)
        else:
            self.pattern_name.setText("Choose a pattern on the Surface page to introduce texture."
                                      if family == "plain" else f"Editing the {family} pattern")
        self._refresh_motion()
        fabric = family in {"weave", "velvet", "carpet"}
        for key, row in self._pattern_rows.items():
            if key in {"speed", "phase"}:
                visible = family in ANIMATED_FAMILIES
            elif key in ELEMENT_CONTROLS:
                visible = family in ELEMENT_FAMILIES
            elif key in {"thickness", "scatter", "freckles"}:
                visible = family == "skin"
            elif key == "fuzz":
                visible = family not in ELEMENT_FAMILIES
            elif key == "thread_width":
                visible = family == "weave"
            elif key in {"pile", "compression"}:
                visible = fabric
            else:
                visible = family != "plain"
            self.pattern.setRowVisible(row, visible)

    def _refresh_motion(self):
        family = self.family.currentText()
        self.motion_hint.setVisible(family in ELEMENT_FAMILIES)
        if family not in ELEMENT_FAMILIES:
            return
        if family in ANIMATED_FAMILIES:
            speed = self.detail_controls["speed"].value()
            state = ("Frozen" if not speed else f"{abs(speed):g}× " + ("reverse" if speed < 0 else "forward"))
            self.motion_hint.setText(f"{state} · Adjust Pattern and motion. Scrub in Animation or save to see it in Lit view.")
        else:
            self.motion_hint.setText(_PATTERN_HELP[family][2] + " Adjust Pattern detail.")

    def load_settings(self, values, *, keep_layers_and_animation=False):
        self._loading = True
        self._loaded = deepcopy({k: v for k, v in values.items() if k in _surface_fields()})
        self._inputs = {k: values[k] for k in ("graph", "parameters") if k in values}
        self._applied_preset = str(values.get("preset") or "default_lit")
        self.preset.setCurrentIndex(self.preset.findData(self._applied_preset))
        if self.preset.currentIndex() < 0:
            self.preset.setEditText(self._applied_preset)
        self.base_color.setText(str(values.get("base_color") or "#ffffff"))
        self.roughness.setValue(float(values.get("roughness", .5)))
        self.metalness.setValue(float(values.get("metalness", 0.)))
        self.opacity.setValue(float(values.get("opacity", 1.)))
        self.emissive_intensity.setValue(float(values.get("emissive_intensity", 0.)))
        for key, control in self.finish_controls.items():
            control.setValue(float(values.get(key, FINISH_CONTROLS[key][3])))
        self.two_sided.setChecked(bool(values.get("two_sided", False)))
        self.exposure.setValue(float(values.get("preview_exposure", 0.)))
        for combo, key, fallback in (
            (self.domain, "domain", "surface"), (self.shading_model, "shading_model", "pbr"),
            (self.blend_mode, "blend_mode", "opaque"), (self.preview_mesh, "preview_mesh", "Sphere"),
            (self.environment, "preview_environment", "Studio"),
        ):
            text = str(values.get(key) or fallback)
            if combo.findText(text) < 0:
                combo.addItem(text)
            combo.setCurrentText(text)
        self._detail_edits.clear()
        self._detail = deepcopy(values.get("surface_detail", {}))
        try:
            data = normalized_detail(self._detail)
        except (ValueError, TypeError):
            # Keep incompatible data intact. Validation explains the source error before save.
            data = normalized_detail({})
        self.family.setCurrentText(data["family"])
        self._previous_family = data["family"]
        self._pattern_settings = {}
        for key, control in self.detail_controls.items():
            if isinstance(control, QLineEdit):
                control.setText(data[key])
            else:
                control.setValue(data[key] if key in data else ELEMENT_CONTROLS[key][3])
        if keep_layers_and_animation:
            self.animation.play.setChecked(False)
        else:
            self.animation.load_settings(values)
            self.layers.load_settings(values)
        self._loading = False
        self._refresh_pattern()
        self._sync_canvas()

    def _switch_pattern(self):
        """Switch render modes without replacing maps, tints, graphs or keyframes."""
        family, previous = self.family.currentText(), self._previous_family
        self._previous_family = family
        if previous not in ELEMENT_FAMILIES and family not in ELEMENT_FAMILIES:
            return
        # Only cache controls that this picker changes. Maps and layers can be large.
        fields = (*ELEMENT_CONTROLS, "scale")
        departing = previous if previous in ELEMENT_FAMILIES else "base"
        arriving = family if family in ELEMENT_FAMILIES else "base"
        self._pattern_settings[departing] = {
            "shading_model": self.shading_model.currentText(), "blend_mode": self.blend_mode.currentText(),
            "two_sided": self.two_sided.isChecked(), "opacity": self.opacity.value(),
            "transmission": self.finish_controls["transmission"].value(), "ior": self.finish_controls["ior"].value(),
            "surface_detail": {key: self.detail_controls[key].value() for key in fields},
            "scale_edited": "scale" in self._detail_edits,
        }
        values = self._pattern_settings.get(arriving)
        if values is None:
            values = material_preset(family if family in ELEMENT_FAMILIES else "default_lit")
        self._loading = True
        try:
            self.shading_model.setCurrentText(values["shading_model"])
            self.blend_mode.setCurrentText(values["blend_mode"])
            self.two_sided.setChecked(values["two_sided"])
            self.opacity.setValue(values["opacity"])
            for key in ("transmission", "ior"):
                self.finish_controls[key].setValue(values[key])
            for key in fields:
                if key in values.get("surface_detail", {}):
                    self.detail_controls[key].setValue(values["surface_detail"][key])
                    self._detail_edits.add(key)
            if arriving == "base" and not values.get("scale_edited"):
                self._detail_edits.discard("scale")
        finally:
            self._loading = False

    def _detail_changed(self, key):
        if self._loading:
            return
        self._detail_edits.add(key)
        if key == "family":
            self._switch_pattern()
            self._refresh_pattern()
        elif key == "speed":
            self._refresh_motion()
        self._update_preview()

    def settings(self):
        values = dict(self._loaded, base_color=self.base_color.text().strip(),
                      roughness=self.roughness.value(), metalness=self.metalness.value(),
                      preset=self._applied_preset, domain=self.domain.currentText(),
                      shading_model=self.shading_model.currentText(), blend_mode=self.blend_mode.currentText(),
                      two_sided=self.two_sided.isChecked(), opacity=self.opacity.value(),
                      emissive_intensity=self.emissive_intensity.value(), preview_exposure=self.exposure.value(),
                      preview_mesh=self.preview_mesh.currentText(), preview_environment=self.environment.currentText())
        values.update({key: control.value() for key, control in self.finish_controls.items()})
        if self._detail_edits or "surface_detail" in self._loaded:
            detail = deepcopy(self._detail)
            if isinstance(detail, dict):
                for key in self._detail_edits:
                    if key == "family":
                        detail[key] = self.family.currentText()
                    else:
                        control = self.detail_controls[key]
                        if isinstance(control, QLineEdit):
                            detail[key] = control.text().strip()
                        else:
                            detail[key] = int(control.value()) if key == "bands" else control.value()
                if "family" in self._detail_edits and self.family.currentText() not in ELEMENT_FAMILIES:
                    for key in ELEMENT_CONTROLS:
                        detail.pop(key, None)
                if self._detail_edits:
                    detail.setdefault("schema", SURFACE_SCHEMA)
            values["surface_detail"] = detail
        values.update(self.layers.payload)
        animation = self.animation.payload
        if animation != {}:
            values["material_animation"] = animation
        return values

    def merge_settings(self, values):
        values.pop("surface_detail", None)
        values.pop("material_animation", None)
        self.layers.clear_fields(values)
        values.update(self.settings())

    def validation_issues(self):
        values = self.settings()
        try:
            linear_rgb(values["base_color"])
            detail = normalized_detail(values.get("surface_detail", {}))
            if detail["family"] in ELEMENT_FAMILIES:
                optical = detail["family"] in TRANSMISSIVE_FAMILIES
                model, blend = ("thin_translucent", "translucent") if optical else ("pbr", "opaque")
                if values["shading_model"] != model or values["blend_mode"] != blend:
                    return [f"Choose {model} and {blend} in Render settings to display {detail['family']}."]
            if "material_animation" in values:
                from tech_connector.game_engine.rendering.material_animation import normalize_animation
                normalize_animation(values["material_animation"], values)
            if self.layers.has_data:
                from tech_connector.game_engine.rendering.material_layers import compiled_layers
                compiled_layers(values)
        except (TypeError, ValueError) as error:
            return [str(error)]
        return []

    def update_inputs(self, values):
        self._inputs = {k: values[k] for k in ("graph", "parameters") if k in values}
        self._sync_canvas()

    def _preview_properties(self):
        return {**self.settings(), **self._inputs}

    def _sync_canvas(self):
        values = self._preview_properties()
        self.animation.update_channels(values)
        count = len(self.layers.layers)
        self.layer_link.setText(f"Edit material layers ({count})…" if count else "Add material layers…")
        self.canvas.set_values(values)

    def _update_preview(self, *_args):
        if self._loading:
            return
        self._sync_canvas()
        self.changed.emit()

    def _apply_preset(self):
        name = self.preset.currentText().strip().casefold().replace(" ", "_")
        if name not in MATERIAL_EDITOR_PRESETS:
            self.preset.lineEdit().selectAll()
            self.preset.showPopup()
            return
        current = self.settings()
        values = material_preset(name)
        values.update(self._inputs)
        previous = current.get("preset")
        default_mesh = material_preset(previous)["preview_mesh"] if previous in MATERIAL_EDITOR_PRESETS else None
        for key in self._preview_fields:
            if key != "preview_mesh" or current[key] != default_mesh:
                values[key] = current[key]
        self.beforeCommand.emit()
        self.load_settings(values, keep_layers_and_animation=True)
        self.changed.emit()

    def _apply_example(self, values):
        self.beforeCommand.emit()
        self.load_settings({**values, **self._inputs})
        self.changed.emit()


class MaterialParameterEditorWidget(QWidget):
    """Named runtime parameters and static permutation switches."""

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        self.table = QTableWidget(0, 5, self)
        self.table.setHorizontalHeaderLabels(["Name", "Type", "Default", "Group", "Static"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        root.addWidget(self.table, 1)
        controls = QHBoxLayout(); add = QPushButton("+ Parameter"); remove = QPushButton("Delete")
        controls.addWidget(add); controls.addWidget(remove); controls.addStretch(1); root.addLayout(controls)
        self.summary = QLabel("0 parameters • 0 static switches"); root.addWidget(self.summary)
        self._loading = False
        add.clicked.connect(self._add); remove.clicked.connect(self._remove); self.table.itemChanged.connect(self._edited)

    def load_settings(self, values: dict[str, Any]) -> None:
        self._loading = True; self.table.setRowCount(0)
        for name, raw in dict(values.get("parameters") or {}).items():
            descriptor = dict(raw) if isinstance(raw, dict) and any(key in raw for key in ("default", "type", "group", "static")) else {"default": raw}
            default = descriptor.get("default")
            kind = str(descriptor.get("type") or _value_type(default))
            self._append(str(name), kind, default, str(descriptor.get("group") or "General"), bool(descriptor.get("static", False)))
        self._loaded_parameters = deepcopy({key: values[key] for key in ("parameters", "parameter_groups")
                                            if key in values})
        self._loading = False
        self._summary()
        self._initial_table = self._table_data()

    def settings(self) -> dict[str, Any]:
        data = self._table_data()
        if data == getattr(self, "_initial_table", None):
            return deepcopy(self._loaded_parameters)
        return data

    def _table_data(self) -> dict[str, Any]:
        parameters = {}
        groups = {}
        for row in range(self.table.rowCount()):
            name = _table_text(self.table, row, 0).strip()
            if not name: continue
            group = _table_text(self.table, row, 3).strip() or "General"
            descriptor = {"type": _table_text(self.table, row, 1) or "float", "default": _parse_cell_value(_table_text(self.table, row, 2)), "group": group, "static": _table_text(self.table, row, 4).casefold() in {"true", "yes", "1", "on"}}
            parameters[name] = descriptor; groups.setdefault(group, []).append(name)
        return {"parameters": parameters, "parameter_groups": groups}

    def validation_issues(self) -> list[str]:
        names = [_table_text(self.table, row, 0).strip() for row in range(self.table.rowCount())]
        issues = []
        if any(not name for name in names): issues.append("Every material parameter needs a name.")
        if len({name.casefold() for name in names}) != len(names): issues.append("Material parameter names must be unique.")
        return issues

    def _append(self, name: str, kind: str, default: Any, group: str, static: bool) -> None:
        row = self.table.rowCount(); self.table.insertRow(row)
        values = (name, kind, _json_text(default), group, "Yes" if static else "No")
        for column, value in enumerate(values): self.table.setItem(row, column, QTableWidgetItem(str(value)))

    def _add(self) -> None:
        self._append(f"Parameter{self.table.rowCount() + 1}", "float", 0.0, "General", False); self.changed.emit()

    def _remove(self) -> None:
        rows = sorted({item.row() for item in self.table.selectedItems()}, reverse=True)
        for row in rows: self.table.removeRow(row)
        if rows: self._summary(); self.changed.emit()

    def _edited(self, *_args) -> None:
        if not self._loading: self._summary(); self.changed.emit()

    def _summary(self) -> None:
        static = sum(_table_text(self.table, row, 4).casefold() in {"yes", "true", "1", "on"} for row in range(self.table.rowCount()))
        self.summary.setText(f"{self.table.rowCount()} parameter(s) • {static} static switch(es) • up to {2 ** static} permutation(s)")
