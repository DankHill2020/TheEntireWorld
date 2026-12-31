"""Place mesh-based effects through Garden's saved-level authoring API."""

from __future__ import annotations

from collections import Counter
import math
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QColorDialog, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

_ERRORS = (OSError, RuntimeError, KeyError, TypeError, ValueError)


def _active_level(host):
    path = host.current_level_path
    level = host.database.asset_for_path(path) if path else None
    if not level or level.asset_type != "tc.level" or not level.source_path.is_file():
        raise ValueError("Open a saved Garden level before adding a mesh effect.")
    host._check_saved_level(level.source_path, "adding a mesh effect")
    return level


def show_mesh_effects(host):
    _show_effect(host, MeshEffectsDialog, "Mesh Effects")


def show_wave_surface(host):
    _show_effect(host, WaveSurfaceDialog, "Wave Surface")


def _show_effect(host, dialog_type, title):
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI

    try:
        level = _active_level(host)
        api = TCEditorAPI(host.project_root, database=host.database, registry=host.registry)
        dialog = dialog_type(host, api, level)
    except _ERRORS as exc:
        host._status(str(exc))
        QMessageBox.warning(host, title, str(exc))
        return
    try:
        if dialog.exec() == QDialog.Accepted:
            host._status(dialog.summary + " Saved. Use Play in Editor to see the effect.")
            host._reload_bound_level(
                str(level.source_path), warning="Mesh effect saved. Reopen the level to see the update.",
            )
    finally:
        dialog.deleteLater()


def _text(text):
    label = QLabel()
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setText(text)
    return label


def _number(value, suffix="", low=0., high=86400., decimals=2):
    field = QDoubleSpinBox()
    field.setDecimals(decimals)
    field.setRange(low, high)
    field.setValue(value)
    field.setSuffix(suffix)
    field.setSingleStep(1 if suffix == " %" else .1)
    return field


def _choices():
    combo = QComboBox()
    combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(12)
    return combo


def _form(panel):
    layout = QFormLayout(panel)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
    layout.setRowWrapPolicy(QFormLayout.WrapLongRows)
    return layout


class MeshEffectsDialog(QDialog):
    def __init__(self, host, api, level):
        super().__init__(host)
        self.host, self.api, self.level = host, api, level
        self.summary = ""
        self.setWindowTitle("Mesh Effects")
        self.resize(560, min(675, self.screen().availableGeometry().height() - 70))
        outer = QVBoxLayout(self)
        self.mode = _choices()
        self.mode.addItem("Melt and reform", "melt")
        self.mode.addItem("Gather particles on mesh", "gather")
        self.mode.setAccessibleName("Mesh effect")
        outer.addWidget(self.mode)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        content = QVBoxLayout(body)
        self.melt, self.gather = QWidget(), QWidget()
        content.addWidget(self.melt)
        content.addWidget(self.gather)
        content.addStretch()
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        self.mesh, self.effect = _choices(), _choices()
        for asset in sorted(api.database.list_assets(status="ready"), key=lambda r: r.source_path.name.casefold()):
            if asset.asset_type == "tc.static_mesh" and asset.source_path.suffix.lower() == ".obj":
                picker = self.mesh
            elif asset.asset_type == "tc.effect_system":
                picker = self.effect
            else:
                continue
            if asset.source_path.is_file():
                picker.addItem(f"{asset.source_path.name}  ·  {asset.source_path.parent.name}", asset.asset_id)
                picker.setItemData(picker.count() - 1, str(asset.source_path), Qt.ToolTipRole)

        self.actors = api.level_actors(level.asset_id)
        self.names = Counter(actor.get("name") for actor in self.actors)
        self.used_names = {name.casefold() for name in self.names if name}
        self.source, self.target = _choices(), _choices()
        for actor in self.actors:
            name = actor.get("name")
            if not name or self.names[name] != 1:
                continue
            if actor.get("entity_id") and not actor.get("editor_locked"):
                self.source.addItem(name, actor["entity_id"])
            render = actor.get("render") or {}
            mesh = Path(str(render.get("mesh") or ""))
            if mesh.suffix.lower() == ".obj" and (
                (api.project_root / mesh).is_file() or (level.source_path.parent / mesh).is_file()
            ):
                self.target.addItem(name + ("  ·  Skinned" if render.get("skin_binding") else ""), name)

        self._melt_controls()
        self._gather_controls()
        self.issue = _text("")
        outer.addWidget(self.issue)
        outer.addWidget(_text(f"Changes are saved directly to {level.source_path.name} and reload the level. "
                              "They are outside viewport undo."))
        actions = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.save = actions.button(QDialogButtonBox.Ok)
        self.save.setText("Save and reload level")
        actions.button(QDialogButtonBox.Cancel).setDefault(True)
        actions.accepted.connect(self._save)
        actions.rejected.connect(self.reject)
        outer.addWidget(actions)
        if not self.mesh.count() and self.target.count():
            self.mode.setCurrentIndex(1)
        self.mode.currentIndexChanged.connect(self._refresh)
        self.name.textChanged.connect(self._refresh)
        self.source.currentIndexChanged.connect(self._refresh)
        self.target.currentIndexChanged.connect(self._refresh)
        self.effect.currentIndexChanged.connect(self._refresh)
        self.start.valueChanged.connect(self._refresh)
        self.finish.valueChanged.connect(self._refresh)
        self._refresh()

    def _melt_controls(self):
        form = _form(self.melt)
        form.addRow(_text("Add a new actor with animated collision. It softens toward the bottom along local Y, "
                          "then returns to its original shape. The imported OBJ stays unchanged."))
        name = "MeltingMesh"
        suffix = 2
        while name.casefold() in self.used_names:
            name = f"MeltingMesh_{suffix}"
            suffix += 1
        self.name = QLineEdit(name)
        self.xyz = [_number(v, low=-1.e9, high=1.e9, decimals=3) for v in (0., 1., 0.)]
        position = QHBoxLayout()
        for axis, box in zip("XYZ", self.xyz):
            box.setPrefix(axis + " ")
            box.setAccessibleName("Center " + axis)
            position.addWidget(box)
        self.scale = _number(1., low=.0001, high=1.e6, decimals=4)
        self.tint = QPushButton()
        self._set_tint(QColor.fromRgbF(.6, .4, .2))
        self.tint.clicked.connect(self._choose_color)
        self.amount, self.threshold = _number(80., " %", 1, 99), _number(0., " %", 0, 99)
        self.spread = _number(1., " ×", high=100.)
        self.duration = _number(2., " s", .01)
        self.hold = _number(.5, " s")
        self.reform = _number(1.5, " s", .01)
        for label, field in (("Static mesh", self.mesh), ("New actor name", self.name),
                             ("World center", position), ("Uniform scale", self.scale), ("Color", self.tint),
                             ("Height removed", self.amount), ("Base kept solid", self.threshold),
                             ("Outward spread", self.spread), ("Melt time", self.duration),
                             ("Hold", self.hold), ("Reform time", self.reform)):
            form.addRow(label, field)

    def _set_tint(self, color):
        self.color = color
        swatch = QPixmap(20, 20)
        swatch.fill(color)
        self.tint.setIcon(QIcon(swatch))
        self.tint.setText("Choose color  " + color.name())

    def _choose_color(self):
        color = QColorDialog.getColor(self.color, self, "Mesh color")
        if color.isValid():
            self._set_tint(color)

    def _gather_controls(self):
        form = _form(self.gather)
        form.addRow(_text("Attach an effect to the emitter actor. Each particle moves onto the target surface "
                          "during the selected part of its lifetime and follows the pose as it moves. "
                          "Screen flashes and vignettes stay on screen."))
        self.start, self.finish = _number(10., " %", 0, 99), _number(65., " %", 1, 100)
        for label, field in (("Effect system", self.effect), ("Emitter actor", self.source),
                             ("Target mesh actor", self.target), ("Start gathering", self.start),
                             ("On the surface", self.finish)):
            form.addRow(label, field)

    def _problem(self):
        if self.mode.currentData() == "melt":
            if not self.mesh.count():
                return "Import an OBJ as a Static Mesh in Assets, then reopen Mesh Effects."
            if not self.name.text().strip() or self.name.text().strip().casefold() in self.used_names:
                return "Choose a new, unique actor name."
        else:
            if not self.target.count():
                return "Place a static or skinned OBJ in the level with a unique actor name, then save the level."
            if not self.source.count():
                return "Unlock a uniquely named actor to emit the particles and save the level."
            if not self.effect.count():
                return "Create and save a particle Effect System in Assets, then reopen Mesh Effects."
            if self.start.value() >= self.finish.value():
                return "Start gathering must be earlier than arrival on the surface."
        return ""

    def _refresh(self):
        melt = self.mode.currentData() == "melt"
        self.melt.setVisible(melt)
        self.gather.setVisible(not melt)
        issue = self._problem()
        self.issue.setText(issue)
        self.save.setEnabled(not issue)

    def _attach(self):
        from tech_connector.game_engine.runtime.player_effect_records import prepare_effects

        source, effect = self.source.currentData(), self.effect.currentData()
        parameters = {"formation": {"target": self.target.currentData(), "start": self.start.value()/100,
                                    "finish": self.finish.value()/100}}
        # Preflight only the new component using the same cooker as Play.
        component = dict(type="effect", effect_asset_id=effect, parameters=parameters)
        actors = [dict(row, components=[component] if row.get("entity_id") == source else [])
                  for row in self.actors]
        records, _ = prepare_effects(self.level.source_path, {}, actors, [])
        if not any(row.startswith("FX_DRAW\t") and row.split("\t")[1] not in ("flash", "vignette")
                   for row in records):
            raise ValueError("Choose an effect that emits spatial particles.")
        result = self.api.attach_effect_to_level_actors(self.level.asset_id, [source], effect, parameters=parameters)
        if not result.get("component_ids"):
            raise ValueError("No emitter was changed. Reopen Mesh Effects and check the actor lock.")

    def _save(self):
        melt = self.mode.currentData() == "melt"
        name = self.name.text().strip()
        detail = (f"Add {name} from {self.mesh.currentText()}." if melt else
                  f"Attach {self.effect.currentText()} to {self.source.currentText()} "
                  f"and gather on {self.target.currentData()}.")
        choice = QMessageBox.question(
            self, "Save mesh effect?", f"{detail}\n\nSave and reload {self.level.source_path.name}?",
            QMessageBox.Save | QMessageBox.Cancel, QMessageBox.Cancel,
        )
        if choice != QMessageBox.Save:
            return
        try:
            current = _active_level(self.host)
            if (current.asset_id, current.content_hash) != (self.level.asset_id, self.level.content_hash):
                raise ValueError("The level changed. Reopen Mesh Effects to review the current actors.")
            if melt:
                stage = dict(kind="melt", axis="y", duration=self.duration.value(), amount=self.amount.value()/100,
                             threshold=self.threshold.value()/100, spread=self.spread.value(),
                             hold=self.hold.value(), return_duration=self.reform.value())
                self.api.place_mesh_effect(
                    current.asset_id, self.mesh.currentData(), name, [stage],
                    position=tuple(field.value() for field in self.xyz), scale=self.scale.value(),
                    color=self.color.getRgbF()[:3],
                )
                self.summary = f"Added {name}."
            else:
                self._attach()
                self.summary = f"Attached particles to {self.source.currentText()}."
        except _ERRORS as exc:
            self.issue.setText(str(exc))
            return
        self.accept()


class WaveSurfaceDialog(QDialog):
    """Author one physical, animated sheet while keeping the actor and material."""

    def __init__(self, host, api, level):
        from tech_connector.game_engine.authoring.wave_surfaces import _check_target, _frame

        super().__init__(host)
        self.host, self.api, self.level = host, api, level
        self.summary = ""
        self.setWindowTitle("Wave Surface")
        self.resize(510, min(600, self.screen().availableGeometry().height() - 70))
        outer = QVBoxLayout(self)
        outer.addWidget(_text(
            "Turn a static cube into a moving sheet. Its center sets the still height. "
            "Choose a solid surface or water with buoyancy. The material stays linked."
        ))
        self.target = _choices()
        self.target.setAccessibleName("Surface actor")
        self.actors = {}
        selected = {p.get("entity_id") or p.get("native_id") for p in
                    getattr(host.viewport, "selected_level_actor_proxies", lambda: ())()}
        actors = sorted(api.level_actors(level.asset_id), key=lambda a: (
            a.get("entity_id") not in selected, not a.get("wave_surface"), str(a.get("name")).casefold()))
        for actor in actors:
            key = actor.get("entity_id")
            if not key or actor.get("editor_locked"):
                continue
            if not actor.get("wave_surface"):
                try:
                    _check_target(actor)
                    _frame(actor)
                except ValueError:
                    continue
            self.actors[key] = actor
            name = actor.get("name") or key
            suffix = "  ·  Water" if "water" in (actor.get("collider") or {}) else "  ·  Waves"
            self.target.addItem(name + suffix if actor.get("wave_surface") else name, key)
            self.target.setItemData(self.target.count() - 1, key, Qt.ToolTipRole)
        outer.addWidget(self.target)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        form = _form(body)
        form.setContentsMargins(6, 6, 6, 6)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        self.width_field, self.depth = _number(1., "", .001, decimals=3), _number(1., "", .001, decimals=3)
        self.amplitude = _number(.12, "", .001, decimals=3)
        self.wavelength = _number(3., "", .001, decimals=3)
        self.period = _number(2., " s", .001, decimals=3)
        self.direction = _number(90., "°", -180., 180., 3)
        self.phase = _number(0., "°", -360., 360., 3)
        self.divisions = QSpinBox()
        self.divisions.setRange(2, 256)
        for label, field in (("Width (X)", self.width_field), ("Depth (Z)", self.depth),
                             ("Height above center", self.amplitude), ("Crest spacing", self.wavelength),
                             ("Time per wave", self.period), ("Travel direction", self.direction),
                             ("Starting phase", self.phase), ("Divisions per side", self.divisions)):
            form.addRow(label, field)
            field.setAccessibleName(label)
            field.valueChanged.connect(self._describe)
        form.addRow(_text("Distances use level units. Travel 0° follows the cube’s X axis, 90° follows Z."))
        self._add_water_controls(form)
        self.issue = _text("")
        outer.addWidget(self.issue)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.save = buttons.button(QDialogButtonBox.Save)
        self.restore = buttons.addButton("Restore Cube", QDialogButtonBox.ActionRole)
        self.restore.clicked.connect(lambda: self._commit(False))
        buttons.accepted.connect(lambda: self._commit(True))
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        if self.actors:
            self.target.currentIndexChanged.connect(self._load)
            self._load()
        else:
            self.save.setEnabled(False)
            self.restore.hide()
            scroll.hide()
            self.issue.setText("Add and save an unlocked, horizontal cube without a rigid body or rig first.")
            self.adjustSize()

    def _add_water_controls(self, form):
        from tech_connector.game_engine.runtime.player_actor_records import water_schema

        self.interaction = _choices()
        self.interaction.setAccessibleName("Interaction")
        self.interaction.addItem("Solid, supports walking", False)
        self.interaction.addItem("Water, floats rigid bodies", True)
        form.addRow("Interaction", self.interaction)
        self.water_panel = QWidget()
        form.addRow(self.water_panel)
        water_form = _form(self.water_panel)
        water_form.addRow(_text(
            "Water replaces solid contact. Use dynamic rigid bodies with box, sphere or capsule "
            "colliders on matching layers. Bodies denser than the water sink. Add a separate floor "
            "for a basin. The material controls the appearance independently."
        ))
        self.water_controls = {}
        specs = water_schema()["properties"]
        for key, label, suffix in (("density", "Density", " kg/m³"), ("depth", "Water depth", " m"),
                                   ("drag", "Drag", ""), ("angular_damping", "Spin damping", " /s"),
                                   ("flow_x", "Current along world X", " m/s"),
                                   ("flow_z", "Current along world Z", " m/s"),
                                   ("wake_strength", "Wake strength", "")):
            axis = key.startswith("flow_")
            spec = specs["flow"]["items"] if axis else specs[key]
            field = _number(0., suffix, spec.get("minimum", .001), spec["maximum"], decimals=3)
            field.setAccessibleName(label)
            field.setSingleStep(10. if key == "density" else .05)
            water_form.addRow(label, field)
            self.water_controls[key] = field
        self.interaction.currentIndexChanged.connect(self._describe)

    def _water_parameters(self):
        if not self.interaction.currentData():
            return False
        values = {key: control.value() for key, control in self.water_controls.items()}
        values["flow"] = [values.pop("flow_x"), values.pop("flow_z")]
        return values

    def _load(self):
        from tech_connector.game_engine.runtime.player_actor_records import water_settings

        actor = self.actors[self.target.currentData()]
        collider = actor.get("collider") or {}
        settings = water_settings(collider.get("water", {}))
        settings["flow_x"], settings["flow_z"] = settings.pop("flow")
        for key, field in self.water_controls.items():
            field.setValue(settings[key])
        self.interaction.setCurrentIndex(int("water" in collider))
        wave = actor.get("wave_surface") or {}
        sx, _, sz = (actor.get("transform") or {}).get("scale", (1., 1., 1.))
        width, depth = wave.get("size", (sx, sz))
        dx, dz = wave.get("direction", (0., 1.))
        self.width_field.setValue(width)
        self.depth.setValue(depth)
        self.amplitude.setValue(wave.get("amplitude", .12))
        self.wavelength.setValue(wave.get("wavelength", 3.))
        self.period.setValue(wave.get("period", 2.))
        self.direction.setValue(math.degrees(math.atan2(dz, dx)))
        self.phase.setValue(math.remainder(wave.get("phase", 0.), 360.))
        self.divisions.setValue(wave.get("divisions", 48))
        self.restore.setVisible(bool(wave))
        self.save.setText("Update Waves" if wave else "Create Waves")
        self._describe()

    def _describe(self):
        self.water_panel.setVisible(bool(self.interaction.currentData()))
        triangles = 2 * self.divisions.value()**2
        speed = self.wavelength.value() / self.period.value()
        self.issue.setText(f"{triangles:,} triangles. {speed:.2f} units/s. "
                           f"{2 * self.amplitude.value():g} units from trough to crest.")

    def _commit(self, enabled):
        key = self.target.currentData()
        name = self.actors[key].get("name") or key
        water = self._water_parameters() if enabled else False
        mode = "water with buoyancy" if water else "solid waves"
        detail = f"Save {mode} on {name}" if enabled else f"Remove the waves and restore the cube on {name}"
        if QMessageBox.question(self, "Save Wave Surface?", f"{detail} and reload {self.level.source_path.name}?",
                                QMessageBox.Save | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Save:
            return
        try:
            current = _active_level(self.host)
            if (current.asset_id, current.content_hash) != (self.level.asset_id, self.level.content_hash):
                raise ValueError("The level changed. Reopen Wave Surface to review the current actors.")
            angle = math.radians(self.direction.value())
            self.api.set_wave_surface(
                current.asset_id, key, enabled=enabled, size=(self.width_field.value(), self.depth.value()),
                amplitude=self.amplitude.value(), wavelength=self.wavelength.value(), period=self.period.value(),
                direction=(round(math.cos(angle), 12), round(math.sin(angle), 12)), phase=self.phase.value(),
                divisions=self.divisions.value(), water=water,
            )
            self.summary = f"Updated waves on {name}." if enabled else f"Restored the cube on {name}."
        except _ERRORS as exc:
            self.issue.setText(str(exc))
            return
        self.accept()
