"""Collect explicit project/source changes for the analytical volume viewer."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout,
    QColorDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QVBoxLayout, QWidget,
)

from tech_connector.game_engine.runtime.physical_quantities import si


def _options(parent, title, message, fields, action):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.setMinimumWidth(400)
    layout = QFormLayout(dialog)
    layout.setContentsMargins(18, 18, 18, 18)
    label = QLabel(message)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    layout.addRow(label)
    for name, widget in fields:
        if name:
            layout.addRow(name, widget)
        else:
            layout.addRow(widget)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Ok).setText(action)
    buttons.button(QDialogButtonBox.Cancel).setDefault(True)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addRow(buttons)
    accepted = dialog.exec() == QDialog.Accepted
    dialog.deleteLater()
    return accepted


def mesh_options(parent):
    mode = QComboBox()
    mode.addItem("Solid   /   Closed mesh", "solid")
    mode.addItem("Surface   /   Open mesh", "surface")
    padding = QDoubleSpinBox()
    padding.setSuffix(" %")
    padding.setRange(0., 100.)
    padding.setValue(20.)
    accepted = _options(
        parent, "Use mesh as source",
        "Bake occupied cells from a project OBJ. This replaces the initial source in the draft only. "
        "Padding is relative to the longest dimension.",
        (("Fill", mode), ("Padding", padding)), "Use mesh",
    )
    if accepted:
        return dict(mode=mode.currentData(), padding=padding.value()/100.)


def phase_options(parent, volume):
    enabled = QCheckBox("Enable phase change")
    enabled.setChecked(True)
    melting = QLineEdit(str(volume.get("melting_point", "")))
    heat = QLineEdit(str(volume.get("latent_heat", "")))
    enabled.toggled.connect(melting.setEnabled)
    enabled.toggled.connect(heat.setEnabled)
    accepted = _options(
        parent, "Melting and solidification",
        "Set the temperature where phase change begins and the energy per kilogram needed to melt. "
        "Clear the checkbox to return to conduction only.",
        (("", enabled), ("Melting point (K)", melting), ("Latent heat (J/kg)", heat)), "Apply to draft",
    )
    if accepted:
        if not enabled.isChecked():
            return {}
        return dict(melting_point=si(melting.text(), "temperature"), latent_heat=si(heat.text(), "specific_energy"))


def _asset_choice(label, pick, clear):
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    choose = QPushButton(label)
    choose.setAutoDefault(False)
    choose.clicked.connect(pick)
    reset = QPushButton("Clear")
    reset.setAutoDefault(False)
    reset.clicked.connect(lambda: clear())
    layout.addWidget(choose, 1)
    layout.addWidget(reset)

    def update(record):
        reset.setEnabled(record is not None)
        choose.setText(record.source_path.stem if record else label)
        choose.setToolTip(str(record.source_path) if record else label)

    update(None)
    return row, update


class VolumeLayersDialog(QDialog):
    """Edit the transfer functions without mutating the recorded grid or its range."""
    def __init__(self, parent, channel, volume=None):
        super().__init__(parent)
        from tech_connector.game_engine.runtime.volume_playback import volume_appearance

        self.setWindowTitle("Volume layers")
        volume = volume or {}
        self.layers = volume_appearance(transfer_layers=volume.get("transfer_layers"))["transfer_layers"]
        outer = QVBoxLayout(self)
        self.visible_field = QCheckBox("Render the volume in the level")
        self.visible_field.setChecked(volume.get("visible", True))
        outer.addWidget(self.visible_field)
        help_text = QLabel("Clear to drive surface masks without showing the volume. Empty stacks use default shading. "
                           "Each enabled layer blends over the previous one at every step through the volume.")
        help_text.setWordWrap(True)
        outer.addWidget(help_text)
        columns = QHBoxLayout()
        outer.addLayout(columns, 1)
        stack = QVBoxLayout()
        columns.addLayout(stack, 1)
        self.stack = QListWidget()
        self.stack.setAccessibleName("Volume layers in shading order")
        stack.addWidget(self.stack)
        controls = QHBoxLayout()
        stack.addLayout(controls)
        self.buttons = []
        for name, slot in (("Add", self._add), ("Remove", self._remove),
                           ("Up", lambda: self._move(-1)), ("Down", lambda: self._move(1))):
            button = QPushButton(name)
            button.setAutoDefault(False)
            button.clicked.connect(slot)
            self.buttons.append(button)
            controls.addWidget(button)
        self.editor = QWidget()
        columns.addWidget(self.editor, 1)
        form = QFormLayout(self.editor)
        self.name = QLineEdit()
        self.active = QCheckBox("Enabled")
        self.channel = QComboBox()
        self.channel.addItem("Density · " + str(channel).replace("_", " "), "density")
        self.channel.addItem("Heat · temperature", "heat")
        self.tint = QPushButton()
        self.tint.setAutoDefault(False)
        self.tint.clicked.connect(self._tint)
        form.addRow("Name", self.name)
        form.addRow(self.active)
        form.addRow("Field", self.channel)
        form.addRow("Tint", self.tint)
        self.numbers = {}
        for key, label in (("low", "Starts at"), ("high", "Full at"), ("opacity", "Opacity"), ("emission", "Emission")):
            spin = QDoubleSpinBox()
            spin.setRange(0., 16. if key == "emission" else 1.)
            spin.setDecimals(5)
            spin.setSingleStep(.05)
            form.addRow(label, spin)
            self.numbers[key] = spin
            spin.valueChanged.connect(lambda value, k=key: self._update(k, value))
        self.name.textEdited.connect(lambda text: self._update("name", text))
        self.active.toggled.connect(lambda value: self._update("enabled", value))
        self.channel.currentIndexChanged.connect(lambda: self._update("channel", self.channel.currentData()))
        hint = QLabel("Both fields use a 0 to 1 range. Swap start and full for a reverse fade, "
                      "or match them for a hard edge. Up to 16 layers can be active.")
        hint.setWordWrap(True)
        form.addRow(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        self.stack.currentRowChanged.connect(self._select)
        self.resize(700, 448)
        self._refresh(0)

    def _refresh(self, index):
        self.stack.clear()
        for layer in self.layers:
            self.stack.addItem(QListWidgetItem())
            self._label(self.stack.count()-1)
        self.stack.setCurrentRow(min(index, len(self.layers)-1))
        self._select(self.stack.currentRow())

    def _label(self, index):
        layer = self.layers[index]
        item = self.stack.item(index)
        item.setText(layer["name"] + ("" if layer["enabled"] else " (off)"))
        swatch = QPixmap(18, 18)
        swatch.fill(QColor(layer["tint"]))
        item.setIcon(QIcon(swatch))

    def _select(self, index):
        self.editor.setEnabled(index >= 0)
        self.buttons[1].setEnabled(index >= 0)
        self.buttons[2].setEnabled(index > 0)
        self.buttons[3].setEnabled(0 <= index < len(self.layers)-1)
        if index < 0:
            return
        layer = self.layers[index]
        self.loading = True
        self.name.setText(layer["name"])
        self.active.setChecked(layer["enabled"])
        self.channel.setCurrentIndex(self.channel.findData(layer["channel"]))
        self.tint.setText(layer["tint"])
        for key, spin in self.numbers.items():
            spin.setValue(layer[key])
        self.loading = False

    def _update(self, key, value):
        index = self.stack.currentRow()
        if not self.loading and index >= 0:
            self.layers[index][key] = value
            self._label(index)

    def _add(self):
        self.layers.append(dict(name=f"Layer {len(self.layers)+1}", enabled=True, channel="density",
                                low=0., high=1., opacity=1., emission=0., tint="#ffffff"))
        self._refresh(len(self.layers)-1)

    def _remove(self):
        index = self.stack.currentRow()
        self.layers.pop(index)
        self._refresh(index)

    def _move(self, offset):
        index = self.stack.currentRow()
        self.layers.insert(index+offset, self.layers.pop(index))
        self._refresh(index+offset)

    def _tint(self):
        color = QColorDialog.getColor(QColor(self.tint.text()), self, "Layer tint")
        if color.isValid():
            self.tint.setText(color.name())
            self._update("tint", color.name())

    def accept(self):
        from tech_connector.game_engine.runtime.volume_playback import volume_appearance
        try:
            self.appearance = volume_appearance(transfer_layers=self.layers, visible=self.visible_field.isChecked())
        except ValueError as exc:
            QMessageBox.warning(self, "Volume layers", str(exc))
            return
        super().accept()


def show_volume_layers(host):
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from .mesh_effects import _active_level

    try:
        record = _active_level(host)
        api = TCEditorAPI(host.project_root, database=host.database, registry=host.registry)
        volume = api.level_authoring._load(record.asset_id)[3].get("scientific_volume")
        if not volume:
            raise ValueError("Open Physics and Simulation, run a 3D experiment and bake it to this level first.")
        dialog = VolumeLayersDialog(host, volume["channel"], volume)
        try:
            if dialog.exec() != QDialog.Accepted:
                return
            if _active_level(host) != record:
                raise ValueError("The level changed during editing. Reopen its volume layers.")
            api.set_volume_appearance(record.asset_id, **dialog.appearance)
        finally:
            dialog.deleteLater()
        host._reload_bound_level(str(record.source_path), warning="Volume saved. Reopen the level to refresh.")
        host._status("Volume layers saved. The recorded simulation is unchanged.")
    except (OSError, KeyError, ValueError, RuntimeError) as exc:
        host._status(str(exc))
        QMessageBox.warning(host, "Volume layers", str(exc))


def placement_options(parent, level_name, time_s, channel, size):
    center = QLineEdit("0, 1.5, 2")
    extent = QLineEdit(", ".join(map(str, size)))
    extinction = QLineEdit("3")
    animated = QCheckBox("Play the full recording before any mesh transition")
    duration = QDoubleSpinBox()
    duration.setRange(.01, 86400.)
    duration.setValue(3.)
    duration.setSuffix(" s")
    duration.setEnabled(False)
    animated.toggled.connect(duration.setEnabled)
    transition = QDoubleSpinBox()
    transition.setRange(.01, 86400.)
    transition.setValue(2.)
    transition.setSuffix(" s")
    pose_time = QDoubleSpinBox()
    pose_time.setDecimals(4)
    pose_time.setSuffix(" s")
    pose_time.setSingleStep(.1)
    mesh_id = clip_id = ""

    def set_pose(record=None):
        nonlocal clip_id
        clip_id = record.asset_id if record else ""
        show_pose(record)
        animated_pose = bool(record and record.asset_type == "tc.animation_clip")
        pose_time.setEnabled(animated_pose)
        pose_time.setValue(0.)
        if animated_pose:
            pose_time.setMaximum(float(parent.api.properties(clip_id).get("duration_seconds", 0.)))

    def set_mesh(record=None):
        nonlocal mesh_id
        mesh_id = record.asset_id if record else ""
        show_mesh(record)
        transition.setEnabled(bool(mesh_id))
        pose_row.setEnabled(bool(record and record.asset_type == "tc.skeletal_mesh"))
        set_pose()

    def choose_mesh():
        selected = parent._pick_asset(("tc.static_mesh", "tc.skeletal_mesh"), "Choose the final mesh", mesh_id)
        if selected:
            set_mesh(parent.api.database.asset(selected))

    def choose_pose():
        selected = parent._pick_asset(("tc.animation_clip", "tc.data"), "Choose an animation or local pose", clip_id)
        if selected:
            set_pose(parent.api.database.asset(selected))

    mesh_row, show_mesh = _asset_choice("Choose a mesh…", choose_mesh, set_mesh)
    pose_row, show_pose = _asset_choice("Reference pose · choose a pose…", choose_pose, set_pose)
    set_mesh()
    appearance = {}
    layers = QPushButton("Edit volume layers…")
    layers.setAutoDefault(False)

    def edit_layers():
        dialog = VolumeLayersDialog(layers, channel, appearance)
        if dialog.exec() == QDialog.Accepted:
            appearance.update(dialog.appearance)
            active = sum(row["enabled"] for row in appearance["transfer_layers"])
            layers.setText(f"Edit layers ({active} enabled)…" if appearance["visible"] else "Surface inputs only…")
        dialog.deleteLater()

    layers.clicked.connect(edit_layers)
    replace = QCheckBox("Allow replacement of an existing baked volume")
    accepted = _options(
        parent, "Bake to level",
        f"Write {channel.replace('_', ' ')} to {level_name}?\n\n"
        f"Use the selected sample at {time_s:.6g} s or play the recording. A final mesh fits inside the same box. "
        "Viewer lighting and colors stay local. This write is outside the experiment undo history.",
        (("Center XYZ (m)", center), ("Size XYZ (m)", extent), ("Extinction (1/m)", extinction),
         ("", animated), ("Playback duration", duration), ("Form into (optional)", mesh_row),
         ("Transition duration", transition), ("Skeletal pose", pose_row), ("Sample clip at", pose_time),
         ("Shading", layers), ("", replace)), "Write level",
    )
    if accepted:
        def vector(text):
            values = tuple(si(part.strip(), "length") for part in text.split(","))
            if len(values) != 3:
                raise ValueError("Use X, Y, Z in metres.")
            return values

        return dict(center=vector(center.text()), size=vector(extent.text()), extinction=float(extinction.text()),
                    playback_seconds=duration.value() if animated.isChecked() else 0.,
                    target_mesh_asset_id=mesh_id, target_clip=clip_id, target_time_s=pose_time.value(),
                    form_seconds=transition.value() if mesh_id else 0.,
                    replace_existing=replace.isChecked(), **appearance)
