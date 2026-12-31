"""Fit and test a continuous character before saving a separate Garden rig."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from threading import Event

from PySide6.QtCore import QPointF, QRunnable, QSignalBlocker, Qt, QThreadPool, Slot
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QHBoxLayout, QLabel,
    QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from .figure_pose_dialog import _Projection, _Signals, _draw_surface


def _available(api):
    base = Path(api.project_root) / "Assets"
    sources = []
    for item in api.database.list_assets(status="ready"):
        accepted = (item.asset_type == "tc.editable_mesh" or
                    (item.asset_type in {"tc.static_mesh", "tc.skeletal_mesh"} and
                     item.source_path.suffix.lower() in {".obj", ".glb"}))
        if accepted and item.source_path.is_relative_to(base):
            sources.append((item.source_path.relative_to(base).as_posix(), item.asset_id))
    return sorted(sources)


def _layer_color(index):
    """Vary hue by layer so adjacent surfaces and their selectors are distinguishable."""
    from colorsys import hsv_to_rgb

    return tuple(round(value*255) for value in hsv_to_rgb((.078+index*.618034) % 1., .56, .96))


def _hand_frame(fit, pose):
    """Orient curl tests along the palm so the spread and the bend are both visible."""
    import numpy as np

    joints = set(pose.get("fk", {}))
    for side, hand in fit.get("digits", {}).get("hands", {}).items():
        fingers = {key for digit in hand.values() for key in digit["chain"]}
        if not joints or not joints <= fingers:
            continue
        wrist = fit["slots"][side + "Hand"]
        pivots = fit["positions"]
        palm = np.asarray(pivots[wrist])
        length = np.asarray(pivots[hand["Middle"]["chain"][-1]]) - palm
        across = np.subtract(pivots[hand["Index"]["chain"][0]], pivots[hand["Pinky"]["chain"][0]])
        normal = np.cross(across, length)
        if np.linalg.norm(normal) < 1.e-10:
            continue
        up = length / np.linalg.norm(length)
        depth = normal / np.linalg.norm(normal)
        if side == "Right":
            depth = -depth
        basis = np.column_stack((np.cross(up, depth), up, depth))
        return basis, fingers | {wrist}, side
    return None


def _projections(preview, pose, check, *, zoom=True):
    """Rasterize the actual skin and corresponding skeleton in the same coordinates."""
    import numpy as np

    from tech_connector.game_engine.authoring.character_limbs import solve_character_pose
    from tech_connector.game_engine.deformation.character_correctives import deform_character
    from tech_connector.game_engine.deformation.character_binding import inspect_deformation

    fit = preview["fit"]
    bind, faces = np.asarray(preview["vertices"]), np.asarray(preview["faces"])
    solved = solve_character_pose(fit, pose)
    moved, _ = deform_character(fit, bind, preview["document"], solved["matrices"])
    stats = inspect_deformation(bind, faces, moved)
    stats["limited_limbs"] = [name for name, info in solved["limbs"].items()
                              if info["clamped"] and info["blend"] > 0]
    tint = [151, 187, 222]
    layers = preview.get("layers", [])
    if layers:
        from tech_connector.game_engine.deformation.character_layers import posed_layers

        check()
        deformed = posed_layers(fit, layers, preview["document"], solved["matrices"])
        if len(layers) != len(deformed):
            raise ValueError("The number of posed garments differs from the selected layers.")
        # Resolve the body and every garment together in one depth buffer.
        indices, rest = [faces], [bind]
        offset = len(bind)
        for garment in layers:
            indices.append(offset + np.asarray(garment["faces"]))
            rest.append(np.asarray(garment["vertices"]))
            offset += len(rest[-1])
        faces = np.concatenate(indices)
        bind = np.concatenate(rest)
        moved = np.concatenate([moved, *deformed])
        palette = [tint] + [_layer_color(i) for i in range(len(layers))]
        tint = np.repeat(np.asarray(palette, dtype=np.uint8), list(map(len, indices)), axis=0)
    drivers = set(fit["sections"])
    start, end = fit["positions"], solved["positions"]
    front = np.concatenate((bind, moved))
    frame = _hand_frame(fit, pose) if zoom else None
    if frame:
        basis, drivers, stats["hand"] = frame
        start, end = ({k: np.asarray(p[k]) @ basis for k in drivers} for p in (start, end))
        bind, moved = bind @ basis, moved @ basis
        front = np.array([p[k] for p in (start, end) for k in drivers])
        center = .5 * (front.min(axis=0) + front.max(axis=0))
        radius = np.ptp(front, axis=0).max() * .76
        # Cull on the bind surface to keep the opposite hand or torso out of the profile.
        visible = (np.abs(bind-center) < radius).all(axis=1)[faces].any(axis=1)
        faces = faces[visible]
        if layers:
            tint = tint[visible]
    views = [(bind, start, False), (moved, end, False), (moved[:, [2, 1, 0]] * [1, 1, -1], end, True)]
    span = np.ptp(front, axis=0)
    midpoint = .5 * (front.min(axis=0) + front.max(axis=0))
    scale = min(350/max(span[0], span[2]), 426/span[1]) * (.83 if frame else 1.)
    output = []
    for vertices, pivots, side in views:
        check()
        center = midpoint[[2, 1] if side else [0, 1]]
        project = np.array([scale, -scale])
        xy = (vertices[:, :2]-center)*project + [192, 232]
        triangles = vertices[faces]
        normal = np.cross(triangles[:, 1]-triangles[:, 0], triangles[:, 2]-triangles[:, 0])
        normal /= np.maximum(1e-14, np.linalg.norm(normal, axis=1)[:, None])
        normal[normal[:, 2] < 0] *= -1
        brightness = .34 + .66*np.maximum(0, normal @ [-.4, .6, .65])
        colors = (brightness[:, None] * tint).astype("uint8")
        image = _draw_surface(xy[faces], triangles[:, :, 2], normal[:, 2], colors, check)
        skeleton = image.copy()
        dots = {k: QPointF(*((np.asarray(pivots[k])[[2, 1] if side else [0, 1]]-center)
                             * project + [192, 232])) for k in drivers}
        painter = QPainter(skeleton)
        try:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(QColor("#192C3D"), 2.6))
            for key, point in dots.items():
                parent = fit["parents"][key]
                while parent and parent not in dots:
                    parent = fit["parents"][parent]
                if parent:
                    painter.drawLine(point, dots[parent])
            painter.setPen(QPen(QColor("#122638"), 1))
            for key, point in dots.items():
                color = "#FF9F6E" if key in fit["uncertain_joints"] else "#5BF8DC"
                painter.setBrush(QColor(color))
                painter.drawEllipse(point, 3., 3.)
        finally:
            painter.end()
        output.append((image, skeleton))
    return output, stats, solved["warnings"]


def _save_rig(api, preview):
    if preview["ok"] is not True:
        raise ValueError("Fix the fit and pose warnings before saving.")
    document = preview["document"]
    receipt = api.ingest_dcc_rig(preview["source_asset_id"], document)
    saved = api.export_rig_document(receipt["rig_definition_asset_id"])
    for name in ("joints", "controls", "deformers", "test_poses", "capture_metadata",
                 "blend_shapes", "pose_space_deformers"):
        if name in document and saved.get(name) != document[name]:
            raise ValueError(f"Rig saved but {name} differed on reopening. Inspect it before retrying.")
    return receipt


class _Work(QRunnable):
    def __init__(self, root, task, preview, options):
        super().__init__()
        self.root, self.task, self.preview, self.options = root, task, preview, options
        self.signals = _Signals()
        self.stopped = Event()

    def check(self):
        if self.stopped.is_set():
            raise InterruptedError("Preview cancelled.")

    @Slot()
    def run(self):
        try:
            from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
            api = TCEditorAPI(self.root)
            if self.task == "sources":
                output = _available(api)
            elif self.task == "export":
                rig_id, path = self.options
                if path.suffix.lower() != ".glb" or path.exists():
                    raise ValueError("Choose a new .glb filename. Existing files are preserved.")
                data = api.character_glb_bytes(rig_id)
                with path.open("xb") as file:
                    file.write(data)
                output = str(path)
            elif self.task == "save":
                output = _save_rig(api, self.preview)
            else:
                if self.task == "fit":
                    self.preview = api.preview_character_rig(**self.options)
                    zoom = True
                    pose_name = self.preview["pose_name"]
                    pose = self.preview["test_poses"][pose_name]
                else:
                    pose_name, pose, zoom = self.options
                self.check()
                self.signals.progress.emit("Rendering the rest mesh and deformed skin…")
                images, stats, warnings = _projections(self.preview, pose, self.check, zoom=zoom)
                self.check()
                output = (self.preview, pose_name, pose, images, stats, warnings)
        except Exception as exc:
            self.signals.finished.emit(None, str(exc) or type(exc).__name__)
        else:
            self.signals.finished.emit(output, "")


def _choices(label, options=()):
    box = QComboBox()
    box.setAccessibleName(label)
    box.addItems(options)
    box.setMinimumContentsLength(6)
    box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    box.currentTextChanged.connect(box.setToolTip)
    return box


def _row(layout, *items):
    row = QHBoxLayout()
    layout.addLayout(row)
    for item in items:
        if isinstance(item, str):
            row.addWidget(QLabel(item))
        else:
            row.addWidget(item, int(isinstance(item, (QComboBox, QDoubleSpinBox))))


class CharacterDialog(QDialog):
    """All fitting and animation checks are drafts until Save separate rig."""

    def __init__(self, parent, root):
        super().__init__(parent)
        self.setWindowTitle("Rig an imported character")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.resize(910, 680)
        self.root = root
        self.work = self.preview = self.saved = None
        self.images = []
        layout = QVBoxLayout(self)
        self.options = QWidget()
        source = QVBoxLayout(self.options)
        source.setContentsMargins(0, 0, 0, 0)
        self.asset = _choices("Character mesh")
        self.family = _choices("Body type", ["Biped", "Quadruped"])
        self.refresh = QPushButton("Refresh")
        self.refresh.clicked.connect(lambda: self.start("sources"))
        _row(source, "Mesh", self.asset, self.refresh, "Body", self.family)
        axes = ["Y", "Z", "X", "-Y", "-Z", "-X"]
        self.up, self.forward = _choices("Source up", axes), _choices("Source forward", axes)
        self.forward.setCurrentText("Z")
        self.scale = QDoubleSpinBox()
        self.scale.setAccessibleName("Metres per source unit")
        self.scale.setDecimals(6)
        self.scale.setRange(.000001, 1000)
        self.scale.setSingleStep(.01)
        self.scale.setValue(1.)
        self.scale.setToolTip("Metres per source unit. Use 0.01 for centimetres.")
        self.run = QPushButton("Fit and test poses")
        self.run.clicked.connect(self.fit)
        self.run.setToolTip("Start a new fit. This clears any draft pivot and motion edits.")
        _row(source, "Up", self.up, "Forward", self.forward, "Metres per unit", self.scale, self.run)
        self.garment = _choices("Registered garment mesh")
        self.garment.setPlaceholderText("No more meshes")
        self.add_layer = QPushButton("Add")
        self.add_layer.setToolTip("Add this garment outside the existing layers. Use the body's units and axes.")
        self.add_layer.clicked.connect(self.add_garment)
        self.layers = _choices("Clothing layers, inside to outside")
        self.layers.setPlaceholderText("None")
        self.layers.currentIndexChanged.connect(self.sync_layer_actions)
        self.move_in = QPushButton("Inward")
        self.move_in.setToolTip("Move the selected garment one layer closer to the body.")
        self.move_in.clicked.connect(lambda: self.change_layer(-1))
        self.move_out = QPushButton("Outward")
        self.move_out.setToolTip("Move the selected garment one layer away from the body.")
        self.move_out.clicked.connect(lambda: self.change_layer(1))
        self.remove_layer = QPushButton("Remove")
        self.remove_layer.setToolTip("Remove the selected garment from this rig draft. The mesh is unchanged.")
        self.remove_layer.clicked.connect(lambda: self.change_layer(0))
        _row(source, "Garment", self.garment, self.add_layer, "Inside → out", self.layers,
             self.move_in, self.move_out, self.remove_layer)
        self.asset.currentIndexChanged.connect(lambda: self.set_layers([]))
        for box in (self.family, self.up, self.forward):
            box.currentIndexChanged.connect(self.invalidate)
        self.scale.valueChanged.connect(self.invalidate)
        layout.addWidget(self.options)
        self.panels = []
        gallery = QHBoxLayout()
        layout.addLayout(gallery, 1)
        for title in ("Rest", "Test pose", "Side view"):
            column = QVBoxLayout()
            gallery.addLayout(column)
            column.addWidget(QLabel(title))
            view = _Projection()
            view.setAccessibleName(title)
            view.setMinimumSize(145, 145)
            column.addWidget(view, 1)
            self.panels.append(view)
        self.draft = QWidget()
        edit = QVBoxLayout(self.draft)
        edit.setContentsMargins(0, 0, 0, 0)
        self.poses = _choices("Pose test")
        self.poses.currentIndexChanged.connect(self.change_pose)
        self.overlay = QCheckBox("Show fitted joints")
        self.overlay.setToolTip("Orange pivots need inspection. Green pivots passed the surface check.")
        self.overlay.setChecked(True)
        self.overlay.toggled.connect(self.display)
        self.zoom = QCheckBox("Hand close-up")
        self.zoom.setChecked(True)
        self.zoom.setToolTip("Compare the fingers from the front and side during a curl test.")
        self.zoom.toggled.connect(self.change_pose)
        self.zoom.hide()
        _row(edit, "Inspect", self.poses, self.zoom, self.overlay)
        self.mode = _choices("Edit type", ["Pivot (m)", "FK (degrees)", "IK"])
        self.target = _choices("Joint or limb")
        self.ik_field = _choices("IK control")
        self.ik_field.hide()
        self.ik_field.setMinimumContentsLength(14)
        self.ik_field.currentIndexChanged.connect(self.set_channels)
        self.mode.currentIndexChanged.connect(self.set_targets)
        self.target.currentIndexChanged.connect(self.set_channels)
        self.channels = []
        for axis in "XYZ":
            spin = QDoubleSpinBox()
            spin.setPrefix(axis + "  ")
            spin.setAccessibleName(axis + " coordinate")
            spin.setDecimals(6)
            spin.setRange(-1.e6, 1.e6)
            spin.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            spin.setMinimumWidth(90)
            spin.valueChanged.connect(self.changed)
            self.channels.append(spin)
        self.undo_edit = QPushButton("Revert")
        self.undo_edit.setToolTip("Discard the current control edit and restore the last tested value.")
        self.undo_edit.clicked.connect(self.revert)
        self.apply_edit = QPushButton("Retest edit")
        self.apply_edit.clicked.connect(self.retest)
        _row(edit, self.mode, self.target, self.ik_field, *self.channels, self.undo_edit, self.apply_edit)
        layout.addWidget(self.draft)
        self.metrics = QLabel()
        self.status = QLabel()
        for label in (self.metrics, self.status):
            label.setWordWrap(True)
            label.setTextFormat(Qt.PlainText)
            label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            layout.addWidget(label)
        self.stop = QPushButton("Cancel check")
        self.stop.clicked.connect(self.cancel)
        self.save = QPushButton("Save separate rig")
        self.save.clicked.connect(lambda: self.start("save"))
        self.export = QPushButton("Export GLB…")
        self.export.clicked.connect(self.choose_path)
        _row(layout, self.stop, self.save, self.export)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        self.invalidate()
        self.start("sources")

    def layer_ids(self):
        return [self.layers.itemData(i) for i in range(self.layers.count())]

    def set_layers(self, keys, current=0):
        """Keep one ordered list. Never offer the body or an already selected layer."""
        body = self.asset.currentData()
        catalog = {self.asset.itemData(i): self.asset.itemText(i) for i in range(self.asset.count())
                   if self.asset.itemData(i) != body}
        keys = [key for key in dict.fromkeys(keys) if key in catalog]
        with QSignalBlocker(self.layers):
            self.layers.clear()
            for i, key in enumerate(keys):
                swatch = QPixmap(12, 12)
                swatch.fill(QColor(*_layer_color(i)))
                self.layers.addItem(QIcon(swatch), f"{i+1} / {len(keys)}  {catalog.pop(key)}", key)
            self.layers.setCurrentIndex(min(current, len(keys)-1))
        self.garment.clear()
        for key, path in catalog.items():
            self.garment.addItem(path, key)
        self.garment.setCurrentIndex(0 if catalog else -1)
        self.garment.setEnabled(bool(catalog))
        self.add_layer.setEnabled(bool(catalog))
        self.layers.setEnabled(bool(keys))
        self.remove_layer.setEnabled(bool(keys))
        self.sync_layer_actions()
        self.invalidate()

    def sync_layer_actions(self):
        index = self.layers.currentIndex()
        self.move_in.setEnabled(index > 0)
        self.move_out.setEnabled(0 <= index < self.layers.count()-1)
        self.layers.setToolTip("\n".join(self.layers.itemText(i) for i in range(self.layers.count()))
                               or "Optional. Add the closest garment first, then outer clothing.")

    def add_garment(self):
        key = self.garment.currentData()
        if key:
            keys = self.layer_ids()
            self.set_layers(keys + [key], len(keys))

    def change_layer(self, direction):
        keys, index = self.layer_ids(), self.layers.currentIndex()
        if not 0 <= index + direction < len(keys):
            return
        key = keys.pop(index)
        if direction:
            keys.insert(index + direction, key)
        self.set_layers(keys, index + direction)

    def invalidate(self):
        self.preview = self.saved = None
        self.limited_limbs = []
        self.dirty = False
        self.images = []
        self.apply_edit.setEnabled(False)
        for panel in self.panels:
            panel.image = None
            panel.update()
        self.metrics.clear()
        self.metrics.setToolTip("")
        self.zoom.hide()
        self._displayed_pose = None
        self.status.setToolTip("")
        self.status.setText("Use a standing character with separated limbs. Check the original up and facing axes.")
        self.enable_controls()

    def enable_controls(self):
        idle = self.work is None
        self.options.setEnabled(idle and not self.dirty)
        self.run.setEnabled(bool(self.asset.currentData()))
        self.draft.setEnabled(idle and bool(self.preview) and not self.saved)
        self.stop.setEnabled(not idle and self.work.task in ("fit", "inspect"))
        self.save.setEnabled(idle and not self.saved and self.ready_to_save())
        self.export.setEnabled(idle and bool(self.saved))

    def ready_to_save(self):
        return bool(self.preview and self.preview["ok"] and not self.dirty and not self.limited_limbs)

    def display(self):
        for panel, images in zip(self.panels, self.images):
            panel.image = images[int(self.overlay.isChecked())]
            panel.update()

    def fit(self):
        if self.up.currentText()[-1] == self.forward.currentText()[-1]:
            self.status.setText("Choose perpendicular up and forward axes.")
            return
        self.invalidate()
        options = dict(source_asset_id=self.asset.currentData(), family=self.family.currentText().lower(),
                       up_axis=self.up.currentText(), forward_axis=self.forward.currentText(), scale=self.scale.value())
        if self.layers.count():
            options["layer_asset_ids"] = self.layer_ids()
        self.start("fit", options)

    def change_pose(self):
        key = self.poses.currentData()
        if self.preview and key:
            self.start("inspect", (key, self.preview["test_poses"][key], self.zoom.isChecked()))

    def set_targets(self, *, focus=False):
        fit = self.preview["fit"]
        selected = self.target.currentData()
        self.ik_field.setVisible(self.mode.currentIndex() == 2)
        with QSignalBlocker(self.target):
            self.target.clear()
            if self.mode.currentIndex() == 2:
                field = self.ik_field.currentData()
                with QSignalBlocker(self.ik_field):
                    self.ik_field.clear()
                    self.ik_field.addItem("Target (m)", "target")
                    self.ik_field.addItem("Pole (m)", "pole")
                    if fit["family"] == "quadruped":
                        self.ik_field.addItem("Hock (m)", "hock")
                    self.ik_field.addItem("End rotation (°)", "rotation")
                    self.ik_field.addItem("FK → IK blend", "blend")
                    self.ik_field.setCurrentIndex(max(0, self.ik_field.findData(field)))
                for control in self.preview["document"]["controls"]:
                    if control["type"] == "ik":
                        limb = control["limb"]
                        self.target.addItem(limb.replace("_", " ").title(), limb)
            else:
                names = {v: k for k, v in fit["slots"].items()}
                options = fit["positions"] if self.mode.currentIndex() else fit["sections"]
                for key in options:
                    self.target.addItem(names.get(key, key), key)
            if self.mode.currentIndex() != 2 and (focus or self.target.findData(selected) < 0):
                active = self.preview["test_poses"][self.poses.currentData()].get("fk", {})
                joint = next(iter(active), None)
                # Pick the nearest editable ancestor when a digit has no manual pivot handle.
                while joint and self.target.findData(joint) < 0:
                    joint = fit["parents"].get(joint)
                selected = joint or selected
            self.target.setCurrentIndex(max(0, self.target.findData(selected)))
            self.target.setToolTip(self.target.currentText())
        self.set_channels()

    def set_channels(self):
        from tech_connector.game_engine.authoring.character_limbs import match_character_limb, solve_character_pose

        fit, name, mode = self.preview["fit"], self.target.currentData(), self.mode.currentIndex()
        pose = self.preview["test_poses"][self.poses.currentData()]
        field = self.ik_field.currentData() if mode == 2 else None
        blend = field == "blend"
        angle = mode == 1 or field == "rotation"
        if mode == 2:
            # Rematching a blended pose bakes its current result into a new
            # full-strength target, losing the artist's original controls.
            if name not in pose.get("ik", {}):
                pose = match_character_limb(fit, pose, name, "ik")
            value = pose["ik"][name].get(field)
            if value is None:
                value = 1. if blend else match_character_limb(fit, pose, name, "ik")["ik"][name][field]
            coordinates = [value] if blend else value
        elif mode == 1:
            if pose.get("ik"):
                for limb, control in solve_character_pose(fit, pose)["limbs"].items():
                    if name in control["joints"] and control["blend"] == 1.:
                        pose = match_character_limb(fit, pose, limb, "fk")
            coordinates = pose.get("fk", {}).get(name, [0., 0., 0.])
        else:
            coordinates = fit["positions"][name]
        self.edit_pose = pose
        self.coordinates = list(coordinates)
        for index, spin in enumerate(self.channels):
            spin.setVisible(index < len(coordinates))
            if index >= len(coordinates):
                continue
            with QSignalBlocker(spin):
                axis = "XYZ"[index]
                spin.setAccessibleName("IK blend, zero FK to one IK" if blend else axis + " coordinate")
                spin.setPrefix("Blend  " if blend else axis + "  ")
                spin.setDecimals(2 if angle else 6)
                if blend:
                    spin.setRange(0., 1.)
                else:
                    spin.setRange(-1.e6, 1.e6)
                spin.setSingleStep(.05 if blend else 5 if angle else .01)
                spin.setValue(coordinates[index])
        self.displayed = [spin.value() for spin in self.channels]
        self.dirty = False
        self.apply_edit.setEnabled(False)
        self.undo_edit.setEnabled(False)

    def revert(self):
        for box in (self.mode, self.target, self.poses, self.ik_field):
            box.setEnabled(True)
        self.set_channels()
        self.enable_controls()
        self.status.setText("Edit reverted. The displayed pose is unchanged.")

    def changed(self):
        self.dirty = True
        self.enable_controls()
        self.apply_edit.setEnabled(True)
        self.undo_edit.setEnabled(True)
        self.poses.setEnabled(False)
        self.target.setEnabled(False)
        self.mode.setEnabled(False)
        self.ik_field.setEnabled(False)
        self.status.setText("Retest this change before saving. Pivots and targets use Y-up, Z-forward metres.")

    def retest(self):
        key, mode = self.target.currentData(), self.mode.currentIndex()
        # Preserve the exact matched coordinates on every untouched axis.
        values = [original if spin.value() == shown else spin.value()
                  for spin, shown, original in zip(self.channels, self.displayed, self.coordinates)]
        pose = deepcopy(self.edit_pose)
        meta = self.preview["document"]["capture_metadata"]
        options = deepcopy(meta["options"])
        if self.layers.count():
            options["layer_asset_ids"] = self.layer_ids()
        if mode == 2:
            field = self.ik_field.currentData()
            pose["ik"][key][field] = values[0] if field == "blend" else values
        elif mode == 1:
            pose.setdefault("fk", {})[key] = values
        else:
            options["landmarks"] = dict(options.get("landmarks") or {})
            options["landmarks"][key] = values
        if mode:
            options["pose"] = pose
        self.start("fit", dict(options, source_asset_id=self.preview["source_asset_id"],
                               family=meta["family"], template_id=meta["template_id"]))

    def choose_path(self):
        selector = QFileDialog(self, "Export a new GLB", str(self.root), "Binary glTF (*.glb)")
        selector.setAttribute(Qt.WA_DeleteOnClose)
        selector.setAcceptMode(QFileDialog.AcceptSave)
        selector.setDefaultSuffix("glb")
        # New files only. Never show an overwrite action that we cannot honour.
        selector.setOption(QFileDialog.DontConfirmOverwrite, True)
        rig = self.saved
        selector.fileSelected.connect(lambda path: self.start("export", (rig, Path(path))))
        selector.open()

    def cancel(self):
        if self.work and self.work.task in ("fit", "inspect"):
            self.work.stopped.set()
            self.stop.setEnabled(False)
            self.status.setText("Stopping after the current operation…")

    def reject(self):
        if self.work and self.work.task in ("save", "export"):
            self.status.setText("Finishing the write. Keep this window open.")
            return
        self.cancel()
        super().reject()

    def closeEvent(self, event):
        if self.work and self.work.task in ("save", "export"):
            self.status.setText("Finishing the write. Keep this window open.")
            event.ignore()
            return
        self.cancel()
        super().closeEvent(event)

    def start(self, task, options=None):
        if self.work:
            return
        if task == "save" and (self.saved or not self.ready_to_save()):
            self.status.setText("Resolve pose warnings and retest unsaved changes before saving.")
            return
        if self.root != Path(self.parent().workspace.project_root).resolve():
            self.invalidate()
            self.status.setText("Project changed. Reopen the designer in the intended project.")
            return
        self.work = _Work(self.root, task, self.preview, options)
        self.enable_controls()
        self.status.setText({"sources": "Looking for character meshes…",
                             "fit": "Fitting the template and testing skin deformation…",
                             "inspect": "Checking the selected pose…", "save": "Verifying and reopening the rig…",
                             "export": "Writing the rigged mesh…"}[task])
        self.work.signals.progress.connect(self.status.setText, Qt.QueuedConnection)
        self.work.signals.finished.connect(self._finished, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(self.work)

    @Slot(object, str)
    def _finished(self, output, error):
        task, self.work = self.work.task, None
        self.enable_controls()
        if error:
            self.save.setEnabled(False)
            self.status.setText(error)
            return
        if task == "sources":
            current = self.asset.currentData()
            layers = self.layer_ids()
            layer_index = self.layers.currentIndex()
            with QSignalBlocker(self.asset):
                self.asset.clear()
                for path, key in output:
                    self.asset.addItem(path, key)
                self.asset.setCurrentIndex(max(0, self.asset.findData(current)))
                self.asset.setToolTip(self.asset.currentText())
            self.set_layers(layers if current == self.asset.currentData() else [], max(0, layer_index))
            if not output:
                self.status.setText("Import an OBJ, GLB or Garden editable mesh into Assets, then choose Refresh.")
        elif task == "save":
            self.saved = output["rig_definition_asset_id"]
            self.status.setText(f"Saved and reopened {len(output['asset_ids'])} assets in Assets/Rigging/Converted."
                                " The source mesh is unchanged.")
        elif task == "export":
            self.status.setText("Exported " + output)
        else:
            self.preview, name, pose, self.images, stats, warnings = output
            result = self.preview
            if task == "fit":
                self.limited_limbs = stats["limited_limbs"]
            layer_issues = {pose for check in result.get("layer_checks", []) for pose in check["issues"]}
            with QSignalBlocker(self.poses):
                self.poses.clear()
                for key, row in result["after"]["poses"].items():
                    title = key.replace("_", " ").title()
                    if not row["ok"] or key in layer_issues:
                        title += "  ·  Inspect"
                    self.poses.addItem(title, key)
                self.poses.setCurrentIndex(self.poses.findData(name))
                self.poses.setToolTip(self.poses.currentText())
            for box in (self.mode, self.target, self.poses, self.ik_field):
                box.setEnabled(True)
            self.set_targets(focus=name != getattr(self, "_displayed_pose", None))
            self._displayed_pose = name
            self.display()
            poses = result["after"]["poses"]
            self.zoom.setVisible(bool(poses[name].get("finger_motion")))
            if task == "fit":
                with QSignalBlocker(self.zoom):
                    self.zoom.setChecked(True)
            passed = sum(p["ok"] and k not in layer_issues for k, p in poses.items())
            shape_methods = {"pose_space_corrective", "garment_corrective"}
            weight_edits = sum(r["accepted"] and r["method"] not in shape_methods
                               for r in result["repairs"])
            shapes = len(result["document"]["blend_shapes"])
            before, after = result["before"], result["after"]
            active = len(poses[name]["corrective_weights"])
            layer_count = len(result.get("layers", []))
            layer_summary = ""
            if layer_count:
                edits = sum(row["method"] == "garment_corrective" and row["accepted"] for row in result["repairs"])
                layer_summary = f"  ·  Garments {layer_count} ({edits} corrections)"
            details = []
            for check in result.get("layer_checks", []):
                old = check["before"][name]
                new = check["after"][name]
                details.append(f"{check['name']}  ·  Distortions {old['distortion_count']} → {new['distortion_count']}"
                               f"  ·  Clearance losses {old['lost_clearance']} → {new['lost_clearance']}")
            for finger, motion in poses[name].get("finger_motion", {}).items():
                action = "curl" if motion["active"] else "hold"
                details.append(f"{finger}  ·  {action}  ·  Movement {motion['relative_movement']:.1%} of finger length")
            self.metrics.setToolTip("\n".join(details))
            self.metrics.setText(
                f"{result['fit']['template_id']}  ·  {passed}/{len(poses)} poses passed  ·  "
                f"Weight repairs {weight_edits}  ·  Correctives {active}/{shapes} active{layer_summary}\n"
                f"Distortions {before['distortion_count']} → {after['distortion_count']}  ·  "
                f"Misplaced weights on {before['locality']['count']} → {after['locality']['count']} vertices\n"
                f"{stats['moved_vertices']:,} vertices moved  ·  Peak stretch {stats['max_stretch']:.2f}×  ·  "
                f"{stats['collapsed_triangles']:,} collapsed triangles")
            notes = list(dict.fromkeys(result["warnings"] + warnings))
            if self.limited_limbs:
                limbs = ", ".join(key.replace("_", " ") for key in self.limited_limbs)
                notes.insert(0, f"Move the {limbs} target within reach and retest before saving.")
            if notes:
                message = "\n".join(notes)
            else:
                message = "Inspect the poses or edit a joint. Save creates a separate rig in Assets/Rigging/Converted."
            self.status.setToolTip(message)
            self.status.setText(message if len(message) < 250 else message[:245] + "…")
        self.enable_controls()
