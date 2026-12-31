"""Bake channel maps and apply saved Garden materials through the public API."""
from __future__ import annotations

from PySide6.QtCore import Qt, QObject, QRunnable, QThreadPool, Signal, Slot
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton, QSizePolicy, QVBoxLayout,
)

from tech_connector.game_engine.assets import MaterialService
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.runtime.player_renderer import DEFAULT_RENDERER, PLAYER_RENDERERS

_ERRORS = (ValueError, KeyError, OSError, RuntimeError, TypeError)


def _label(text):
    label = QLabel()
    label.setTextFormat(Qt.PlainText)
    label.setText(text)
    label.setWordWrap(True)
    return label


def _saved_material(editor, asset_id):
    if editor.asset_id != asset_id or editor.has_unsaved_changes():
        raise ValueError("Save the material first so the operation uses the surface you see.")
    return editor._require_current_asset()


def add_material_actions(editor, widget, asset_id):
    row = QHBoxLayout()
    if editor.material_actor_action is not None:
        apply = QPushButton("Apply to level…")
        apply.setToolTip("Choose actors and view this material in the Lit viewport and Play in Editor.")
        apply.clicked.connect(lambda: editor.material_actor_action(asset_id))
        row.addWidget(apply, 1)
    if editor.material_view_action is not None:
        lit = QPushButton("Lit view")
        lit.setToolTip("Show the open level with the Play renderer where available.")
        lit.clicked.connect(editor.material_view_action)
        row.addWidget(lit)
    options = QPushButton("More")
    options.setAccessibleName("Material samples and map export")
    menu = QMenu(options)
    menu.addAction("Compare samples…", lambda: _show_output(editor, asset_id, "render"))
    menu.addAction("Bake maps…", lambda: _show_output(editor, asset_id, "bake"))
    options.setMenu(menu)
    row.addWidget(options)
    widget.layout().addLayout(row)


class _OutputSignals(QObject):
    completed = Signal(dict, str)


class _MaterialJob(QRunnable):
    """Load a separate project reader on the worker. Keep all widgets on the UI thread."""

    def __init__(self, root, asset_id, expected_hash, operation, options):
        super().__init__()
        self.root, self.asset_id, self.expected_hash = root, asset_id, expected_hash
        self.operation, self.options = operation, options
        self.signals = _OutputSignals()

    def run(self):
        try:
            api = TCEditorAPI(self.root)
            record = api.database.asset(self.asset_id)
            if not record or record.content_hash != self.expected_hash:
                raise ValueError("This material has changed. Reopen the saved version.")
            if self.operation == "render":
                result = api.render_material_preview([self.asset_id], **self.options)
            else:
                result = api.bake_material_textures(self.asset_id, **self.options)
            if not result.get("verified"):
                raise RuntimeError("Could not verify the output.")
        except Exception as error:  # A QRunnable cannot propagate failures to the dialog.
            self.signals.completed.emit({}, str(error) or type(error).__name__)
            return
        self.signals.completed.emit(result, "")


class MaterialOutputDialog(QDialog):
    """Run, compare light rigs and inspect the returned image or map locations."""

    def __init__(self, editor, record, operation):
        super().__init__(editor)
        self.editor = editor
        self.record = record
        self.operation = operation
        self._signals = None
        self._image = QPixmap()
        self.setWindowTitle(f"{'Compare samples' if operation == 'render' else 'Bake maps'} · {record.source_path.name}")
        layout = QVBoxLayout(self)
        self.config = QFormLayout()
        self.config.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignCenter)
        self.image.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.image.setAccessibleName("Native material preview")
        if operation == "render":
            self.resize(820, 710)
            self.lighting = QComboBox()
            self.lighting.addItems(["Studio", "Daylight", "Grazing", "Backlight"])
            self.mesh = QComboBox()
            self.mesh.addItems(["Sphere", "Fabric", "Plane", "Pool"])
            self.mesh.setToolTip("Plane is an upright UV card for fire or lasers. Pool shows water on a tilted plane.")
            surface = MaterialService(editor.project_root, editor.database).resolve(record.asset_id)
            detail = surface.properties.get("surface_detail")
            family = detail.get("family") if isinstance(detail, dict) else None
            if family in ("fire", "laser"):
                self.mesh.setCurrentText("Plane")
            elif family in ("water", "lava"):
                self.mesh.setCurrentText("Pool")
            elif family in ("weave", "velvet", "carpet"):
                self.mesh.setCurrentText("Fabric")
            self.config.addRow("Lighting", self.lighting)
            self.config.addRow("Shape", self.mesh)
            self.renderer = QComboBox()
            for backend, title in PLAYER_RENDERERS.items():
                self.renderer.addItem(title, backend)
            selected = getattr(getattr(editor.window(), "live_view", None), "renderer", DEFAULT_RENDERER)
            self.renderer.setCurrentIndex(self.renderer.findData(selected))
            self.config.addRow("Player renderer", self.renderer)
            layout.addLayout(self.config)
            self.image.setMinimumHeight(140)
            self.image.setText("Choose a lighting setup and render the saved material.")
            self.image.setStyleSheet("background:#0a1017; color:#b5d0da;")
            layout.addWidget(self.image, 1)
        else:
            self.image.setParent(self)
            self.image.hide()
            self.resize(450, 285)
            layout.addWidget(_label("Export color, roughness, metalness, normal, height and packed ORM maps "
                                    "to Exports/Materials, plus emission and opacity where available. "
                                    "Baking captures a still. Image maps, lighting and view effects are excluded."))
            self.size_choice = QComboBox()
            self.size_choice.addItems(["256", "512", "1024"])
            self.size_choice.setCurrentText("512")
            self.convention = QComboBox()
            self.convention.addItem("OpenGL (+Y)", "opengl")
            self.convention.addItem("DirectX (−Y)", "directx")
            self.config.addRow("Square size (px)", self.size_choice)
            self.config.addRow("Normal map", self.convention)
            layout.addLayout(self.config)
        self.message = _label("")
        self.message.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        layout.addWidget(self.message)
        self.output_path = QLineEdit()
        self.output_path.setAccessibleName("Output path")
        self.output_path.setReadOnly(True)
        self.output_path.hide()
        layout.addWidget(self.output_path)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.buttons.rejected.connect(self.reject)
        self.start = self.buttons.addButton("Render" if operation == "render" else "Bake maps", QDialogButtonBox.ActionRole)
        self.start.clicked.connect(self._begin)
        layout.addWidget(self.buttons)

    def _begin(self):
        if not self.start.isEnabled():
            return
        try:
            _saved_material(self.editor, self.record.asset_id)
        except _ERRORS as exc:
            self.message.setText(str(exc))
            return
        if self.operation == "render":
            options = dict(lighting=self.lighting.currentText().lower(), mesh=self.mesh.currentText().lower(),
                           renderer=self.renderer.currentData())
            self._image = QPixmap()
            self.image.setText("Rendering with the Garden player…")
        else:
            edge = int(self.size_choice.currentText())
            options = dict(width=edge, height=edge, normal_convention=self.convention.currentData())
        self.output_path.hide()
        self._busy(True)
        self.message.setText("Working on the saved asset. Closing this window lets the job finish in the background.")
        job = _MaterialJob(self.editor.project_root, self.record.asset_id, self.record.content_hash,
                           self.operation, options)
        self._signals = job.signals
        self._signals.completed.connect(self._complete, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(job)

    def _busy(self, busy):
        self.start.setEnabled(not busy)
        for i in range(self.config.count()):
            widget = self.config.itemAt(i).widget()
            if widget is not None:
                widget.setEnabled(not busy)

    @Slot(dict, str)
    def _complete(self, result, error):
        self._busy(False)
        if error:
            self.message.setText(error)
            self.image.setText("No verified image.")
            return
        if self.operation == "render":
            self._image = QPixmap(result["image"])
            if self._image.isNull():
                self.image.setText("The rendered PNG could not be opened.")
                self.message.setText(result["image"])
                return
            self._fit()
            self.message.setText(f"{result['lighting'].title()} · {result['mesh'].title()} · "
                                 f"{PLAYER_RENDERERS[result['renderer']]} on {result['adapter']}")
            path = result["image"]
        else:
            message = f"Saved {len(result['channels'])} maps in {result['directory']}"
            self.editor.statusMessage.emit(message)
            self.message.setText("\n".join([f"Saved {len(result['channels'])} maps.", *result.get("limitations", ())]))
            path = result["directory"]
        self.output_path.setText(path)
        self.output_path.setToolTip(path)
        self.output_path.setCursorPosition(0)
        self.output_path.show()

    def _fit(self):
        if not self._image.isNull():
            self.image.setPixmap(self._image.scaled(self.image.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()


def _show_output(editor, asset_id, operation):
    try:
        record = _saved_material(editor, asset_id)
        dialog = MaterialOutputDialog(editor, record, operation)
    except _ERRORS as error:
        QMessageBox.warning(editor, "Material output", str(error))
        return
    dialog.setAttribute(Qt.WA_DeleteOnClose)
    dialog.open()


def _saved_level(host):
    path = host.current_level_path
    level = host.database.asset_for_path(path) if path else None
    if not level or level.asset_type != "tc.level":
        raise ValueError("Open and save a Garden level before applying a material.")
    host._check_saved_level(level.source_path, "applying a material")
    return level


class MaterialTargetsDialog(QDialog):
    """Select explicit targets even if the viewport has no current selection."""

    def __init__(self, parent, level, material, actors, selection, *, save_material=False):
        super().__init__(parent)
        self.setWindowTitle("Apply material to actors")
        self.resize(470, 525)
        root = QVBoxLayout(self)
        root.addWidget(_label(f"Link {material.source_path.name} to actors in {level.source_path.name}. "
                              "Saving this material updates the Lit viewport and the next Play in Editor session."))
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find an actor")
        self.search.setAccessibleName("Filter actors")
        root.addWidget(self.search)
        self.actors = QListWidget()
        self.actors.setAccessibleName("Material targets")
        root.addWidget(self.actors, 1)
        self.keep_maps = QCheckBox("Keep existing maps in unassigned slots")
        self.keep_maps.setChecked(True)
        root.addWidget(self.keep_maps)
        self.tint_color = QCheckBox("Tint retained color maps with this material")
        self.tint_color.setToolTip("Leave off to preserve painted colors, including existing character skin.")
        self.keep_maps.toggled.connect(self.tint_color.setEnabled)
        root.addWidget(self.tint_color)
        root.addWidget(_label("Material maps take priority. Uncheck to clear other color, normal, roughness, "
                              "metallic and emission maps. This saves the level outside viewport undo."))
        self.issue = _label("")
        root.addWidget(self.issue)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Save).setText("Save material and apply" if save_material else "Apply to level")
        self.buttons.rejected.connect(self.reject)
        self.buttons.accepted.connect(self.accept)
        root.addWidget(self.buttons)
        for actor in actors:
            actor_id = actor.get("entity_id")
            if not actor_id or not actor.get("render"):
                continue
            item = QListWidgetItem(str(actor.get("name") or actor_id))
            item.setData(Qt.UserRole, actor_id)
            item.setToolTip(actor_id)
            item.setCheckState(Qt.Checked if actor_id in selection else Qt.Unchecked)
            if actor.get("editor_locked"):
                item.setText(item.text() + "  ·  Locked")
                item.setCheckState(Qt.Unchecked)
                item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
            self.actors.addItem(item)
        self.actors.itemChanged.connect(self._refresh)
        self.search.textChanged.connect(self._refresh)
        self._refresh()

    def checked_ids(self):
        return [self.actors.item(i).data(Qt.UserRole) for i in range(self.actors.count())
                if self.actors.item(i).checkState() == Qt.Checked]

    def _refresh(self, *_args):
        query = self.search.text().casefold().strip()
        hidden_selected = 0
        for index in range(self.actors.count()):
            item = self.actors.item(index)
            item.setHidden(query not in item.text().casefold())
            hidden_selected += int(item.isHidden() and item.checkState() == Qt.Checked)
        count = len(self.checked_ids())
        if not self.actors.count():
            self.issue.setText("No actors with a render component in this level.")
        elif hidden_selected:
            self.issue.setText(f"{hidden_selected} checked actor(s) hidden. Clear the filter to review them.")
        else:
            self.issue.setText(f"{count} checked" if count else "Check at least one unlocked actor.")
        self.buttons.button(QDialogButtonBox.Save).setEnabled(bool(count and not hidden_selected))


def apply_material(host, asset_id):
    editor = host.asset_editor
    dialog = None
    try:
        if editor.asset_id != asset_id:
            raise ValueError("Reopen the material before choosing actors.")
        material = editor._require_current_asset()
        dirty = editor.has_unsaved_changes()
        level = _saved_level(host)
        api = TCEditorAPI(host.project_root, database=host.database, registry=host.registry)
        proxies = getattr(host.viewport, "selected_level_actor_proxies", lambda: ())()
        selected = {p.get("entity_id") or p.get("native_id") for p in proxies}
        dialog = MaterialTargetsDialog(host, level, material, api.level_actors(level.asset_id), selected,
                                       save_material=dirty)
        if dialog.exec() != QDialog.Accepted:
            return
        current = _saved_level(host)
        if (current.asset_id, current.content_hash) != (level.asset_id, level.content_hash):
            raise ValueError("The level changed. Reopen the actor list to review the current targets.")
        if editor.asset_id != asset_id or editor._require_current_asset() != material:
            raise ValueError("The material changed. Review the current version before applying.")
        if dirty and not editor.save():
            raise ValueError("The material could not be saved and validated. Check Asset Editor diagnostics.")
        _saved_material(editor, asset_id)
        targets = dialog.checked_ids()
        receipt = api.apply_material_to_level_actors(
            level.asset_id, targets, asset_id, preserve_maps=dialog.keep_maps.isChecked(),
            tint_existing_color=dialog.keep_maps.isChecked() and dialog.tint_color.isChecked(),
        )
        if not receipt.get("verified") or set(receipt.get("actor_ids", ())) != set(targets):
            raise ValueError("Could not verify all actor materials. Inspect the level before another save.")
        host._status(f"Applied {material.source_path.name} to {len(targets)} actor(s) and saved the level.")
        host._reload_bound_level(
            str(level.source_path), material_actors=targets,
            warning="Material saved. Reopen the level to see the new finish.",
        )
    except _ERRORS as error:
        host._status(str(error))
        QMessageBox.warning(host, "Apply material", str(error))
    finally:
        if dialog is not None:
            dialog.deleteLater()
