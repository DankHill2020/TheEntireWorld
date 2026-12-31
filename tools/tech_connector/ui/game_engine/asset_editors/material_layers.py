"""Edit copied surfaces and spatial masks on the material Preview page."""
from __future__ import annotations

from copy import deepcopy
import json

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, QSignalBlocker, Signal
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSlider, QVBoxLayout, QWidget,
)

from tech_connector.game_engine.assets import MaterialService, material_preset
from tech_connector.game_engine.assets.material_asset_service import MATERIAL_EDITOR_PRESETS
from tech_connector.game_engine.rendering.material_layers import LAYER_KEYS, compiled_layers, effective_layer, mask_language
from .materials import _combo, _number

_SHARED = tuple(key for key in LAYER_KEYS if key != "material_layers")
_MASKS = {
    "Everywhere": "1",
    "Volume density": "volume_density",
    "Volume heat": "volume_heat",
    "Soft edge": "smoothstep(0.35, 0.65, u)",
    "Band": "1 - smoothstep(0.08, 0.16, abs(v - 0.5))",
    "Patches": "smoothstep(0.4, 0.6, noise(u * 7, v * 7))",
    "Steep faces": "smoothstep(0.2, 0.8, slope)",
    "Moving edge": "smoothstep(0.4, 0.6, v + 0.12 * sin(2 * time + u * 6))",
}
_HELP = ("Mask intensity runs from 0 (hidden) to 1 (visible). Inputs include "
         + ", ".join(mask_language()["inputs"]) + ". Functions include "
         + ", ".join(mask_language()["functions"]) + ". Use field(u,v) for a layer with saved state. "
         "Volume inputs require a baked 3D field in the level.")


def _line(*widgets):
    row = QHBoxLayout()
    for widget in widgets:
        row.addWidget(widget)
    return row


def _note(text=""):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.PlainText)
    return label


def _action(title, help_text, slot):
    button = QPushButton(title)
    button.setToolTip(help_text)
    button.clicked.connect(slot)
    return button


class _ShaderFeedback(QObject):
    completed = Signal(str)


class _CompileShader(QRunnable):
    def __init__(self, source):
        super().__init__()
        self.source, self.feedback = source, _ShaderFeedback()

    def run(self):
        from tech_connector.game_engine.rendering.material_shader import check_material_shader
        try:
            check_material_shader(self.source)
        except (OSError, ValueError, RuntimeError) as exc:
            self.feedback.completed.emit(str(exc))
        else:
            self.feedback.completed.emit("")


class LayerShaderDialog(QDialog):
    """Only accept the exact checked text. Closing during compilation discards the result."""
    def __init__(self, parent, source):
        super().__init__(parent)
        self.setWindowTitle("Layer shader · Windows D3D11")
        self.resize(610, 430)
        layout = QVBoxLayout(self)
        layout.addWidget(_note(
            "Write an HLSL function body that returns float4 RGBA. Garden applies the layer mask afterward. "
            "Use the Lit viewport or Play to see the result. Clear the editor to restore standard shading."))
        layout.addWidget(_note(
            "float4 shaded    ·    float2 uv    ·    float seconds\n"
            "float3 positionWS, normalWS, toEye    ·    float2 volume (density, heat from the level field)"))
        self.code = QPlainTextEdit(source)
        self.code.setAccessibleName("HLSL pixel shader body")
        self.code.setPlaceholderText("float pulse = 0.75 + 0.25 * sin(seconds * 3.0);\n"
                                     "return float4(shaded.rgb * pulse, shaded.a);")
        layout.addWidget(self.code, 1)
        self.status = _note("Local math and branches are available. Loops, includes and new entry points are disabled.")
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.apply = buttons.addButton("Compile and apply", QDialogButtonBox.AcceptRole)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.check)
        layout.addWidget(buttons)

    def check(self):
        source = self.code.toPlainText()
        if not source.strip():
            self.accept()
            return
        self.apply.setEnabled(False)
        self.code.setReadOnly(True)
        self.status.setText("Compiling on this computer… Cancel leaves the layer unchanged.")
        self.job = _CompileShader(source)
        self.job.feedback.completed.connect(self._finished, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(self.job)

    def _finished(self, error):
        if not self.isVisible():
            return
        if error:
            self.status.setText(error[:600])
            self.code.setReadOnly(False)
            self.apply.setEnabled(True)
        else:
            self.accept()


class MaterialLayersEditor(QWidget):
    """The base surface lives in the other pages. Each added layer is an editable copy."""

    beforeCommand = Signal()
    changed = Signal()
    previewChanged = Signal(str, int)
    exampleChosen = Signal(dict)

    def __init__(self, animation, material_values, project=None, parent=None):
        super().__init__(parent)
        self.material_values = material_values
        self.project = project
        self._values = {}
        self._unsupported = {}
        self._loading = False
        self.setAcceptDrops(project is not None)
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.source = _combo([], "Add a material layer")
        self.source.setMinimumContentsLength(4)
        if project is not None:
            self.source.addItem("Project material…", "")
        for name in MATERIAL_EDITOR_PRESETS:
            self.source.addItem(name.replace("_", " ").title(), name)
        self.add = _action("Add", "Copy a surface onto the top of this material.", self._add)
        self.examples = QPushButton("Examples")
        self.examples.setToolTip("Start from an editable base and layer stack.")
        menu = QMenu(self.examples)
        menu.aboutToShow.connect(self._examples_menu)
        self.examples.setMenu(menu)
        form.addRow(_line(self.source, self.add, self.examples))
        self.parameters = _combo([], "Shared mask parameter")
        self.parameters.setMinimumContentsLength(4)
        self.parameter_value = _number("Shared value", -1e8, 1e8, 0., "Change this value across all masks.")
        self.parameter_value.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.parameter_value.setMinimumWidth(87)
        self.parameter_value.setSingleStep(.025)
        self.parameters.currentIndexChanged.connect(self._parameter_selected)
        self.parameter_value.valueChanged.connect(self._parameter_edited)
        self.shared = _action("Shared…", "Edit shared mask parameters and functions.", lambda: self._advanced(True))
        shared = _line(self.parameters, self.parameter_value, self.shared)
        shared.setStretch(0, 1)
        shared.setStretch(1, 1)
        form.addRow(shared)
        self.selection = _combo([], "Layer, from base to top")
        self.earlier = _action("Earlier", "Blend closer to the base.", lambda: self.move(-1))
        self.later = _action("Later", "Blend closer to the top.", lambda: self.move(1))
        self.remove = _action("Remove", "Delete just this layer. Undo to recover it.", self._remove)
        self.selection.currentIndexChanged.connect(self._selected)
        self.controls = QWidget()
        details = QFormLayout(self.controls)
        details.setContentsMargins(0, 0, 0, 0)
        details.setRowWrapPolicy(QFormLayout.WrapLongRows)
        details.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        details.addRow("Layer", self.selection)
        details.addRow(_line(self.earlier, self.later, self.remove))
        self.preview = _combo(["All", "Solo", "Mask"], "Preview all, solo surface or mask")
        self.preview.setToolTip("Solo shows this surface alone. Mask shows coverage on the UV tile before surface opacity.")
        self.preview.currentIndexChanged.connect(self.refresh_preview)
        self.scrub = QSlider(Qt.Horizontal)
        self.scrub.setAccessibleName("Scrub layer masks and surface animation")
        self.scrub.setRange(0, 1000)
        self.scrub.valueChanged.connect(lambda n: animation.time.setValue(n * animation.duration.value() / 1000.))
        self.time = QLabel("0.00 s")

        def sync_time(seconds):
            with QSignalBlocker(self.scrub):
                self.scrub.setValue(round(seconds * 1000 / animation.duration.value()))
            self.time.setText(f"{seconds:.2f} s")

        animation.timeChanged.connect(sync_time)
        details.addRow("Preview", _line(self.preview, self.scrub, self.time))
        from .material_mask_check import MaterialMaskCheck
        self.gpu_check = MaterialMaskCheck(self, animation)
        self.gpu_check.hide()
        details.addRow(self.gpu_check)
        self.name = QLineEdit()
        self.name.setAccessibleName("Layer name")
        self.name.editingFinished.connect(lambda: self._modify("name", self.name.text().strip()))
        self.enabled = QCheckBox("Enabled")
        self.enabled.toggled.connect(lambda value: self._modify("enabled", value))
        details.addRow("Name", _line(self.name, self.enabled))
        self.weight = _number("Layer weight", 0, 1, 1, "Scale the mask from transparent to full strength.")
        self.weight.valueChanged.connect(lambda value: self._modify("weight", value))
        self.edit = _action("Edit surface…", "Change this copy's color, detail, animation and layers.", self.edit_surface)
        details.addRow("Weight", _line(self.weight, self.edit))
        self.starter = _combo(["Custom", *_MASKS], "Mask pattern")
        self.starter.activated.connect(self._set_mask)
        self.advanced = _action("Advanced…", "Edit local functions, parameters and state.", lambda: self._advanced(False))
        self.animate = _action("Animate…", "Key this layer’s weight or a mask parameter.", self._animate)
        details.addRow("Mask", _line(self.starter, self.animate))
        self.mask = QLineEdit()
        self.mask.setAccessibleName("Mask expression")
        self.mask.setToolTip(_HELP)
        self.mask.editingFinished.connect(lambda: self._modify("mask", self.mask.text().strip()))
        details.addRow(self.mask)
        self.paint = _action("Paint mask…", "Paint a UV mask or import a grayscale PNG.", self._paint)
        details.addRow(_line(self.paint, self.advanced))
        self.shader = _action("Add shader…", "Customize this layer with HLSL in the Windows player.", self._shader)
        details.addRow("Pixel color", self.shader)
        form.addRow(self.controls)
        self.info = _note()
        form.addRow(self.info)

    @property
    def layers(self):
        return self._values.get("material_layers", [])

    @property
    def payload(self):
        return deepcopy(self._unsupported or self._values)

    def load_settings(self, values):
        self.gpu_check.clear()
        self._values = {k: deepcopy(values[k]) for k in LAYER_KEYS if k in values}
        self._unsupported = {}
        # A malformed property edit should be repairable in the raw tree without losing the original.
        parameters = self._values.get("material_layer_parameters", {})
        if (not isinstance(self.layers, list)
                or any(not isinstance(layer, dict) or not isinstance(layer.get("surface"), dict)
                       or not isinstance(layer.get("name", ""), str) or not isinstance(layer.get("mask", ""), str)
                       or type(layer.get("weight", 1)) not in (int, float)
                       or type(layer.get("enabled", True)) is not bool for layer in self.layers)
                or not isinstance(parameters, dict)
                or any(type(v) not in (float, int) for v in parameters.values())):
            self._unsupported, self._values = self._values, {}
        self.add.setEnabled(not self._unsupported)
        self.shared.setEnabled(not self._unsupported)
        self.preview.setCurrentIndex(0)
        self._refresh(len(self.layers) - 1)

    @property
    def has_data(self):
        return bool(self._values or self._unsupported)

    @staticmethod
    def clear_fields(values):
        for key in LAYER_KEYS:
            values.pop(key, None)

    def _refresh(self, index):
        with QSignalBlocker(self.selection):
            self.selection.clear()
            for n, layer in enumerate(self.layers):
                name = layer.get("name") or "Untitled"
                suffix = "" if layer.get("enabled", True) else " (off)"
                self.selection.addItem(f"{n+1}  ·  {name}{suffix}")
            self.selection.setCurrentIndex(index)
        current = self.parameters.currentText()
        with QSignalBlocker(self.parameters):
            self.parameters.clear()
            self.parameters.addItems(list(self._values.get(_SHARED[0], {})))
            self.parameters.setCurrentText(current)
            self.parameters.setVisible(bool(self.parameters.count()))
            self.parameter_value.setVisible(bool(self.parameters.count()))
        self._parameter_selected()
        self._selected()

    def _parameter_selected(self):
        name = self.parameters.currentText()
        if name:
            with QSignalBlocker(self.parameter_value):
                self.parameter_value.setValue(self._values[_SHARED[0]][name])

    def _parameter_edited(self, value):
        name = self.parameters.currentText()
        if name:
            self._values[_SHARED[0]][name] = value
            self.changed.emit()

    def _selected(self):
        index = self.selection.currentIndex()
        self.controls.setVisible(index >= 0)
        if index >= 0:
            self._loading = True
            layer = self.layers[index]
            self.name.setText(layer.get("name", ""))
            self.enabled.setChecked(layer.get("enabled", True))
            self.weight.setValue(layer.get("weight", 1.))
            expression = layer.get("mask", "1")
            self.mask.setText(expression)
            self.mask.setCursorPosition(0)
            self.starter.setCurrentText(next((name for name, expr in _MASKS.items() if expr == expression), "Custom"))
            self.animate.setText("Edit keys…" if layer.get("animation") else "Animate…")
            self.shader.setText("Edit shader…" if layer.get("shader") else "Add shader…")
            self.earlier.setEnabled(index > 0)
            self.later.setEnabled(index + 1 < len(self.layers))
            self._loading = False
        self.refresh_preview()

    def refresh_preview(self):
        index = self.selection.currentIndex()
        mode = self.preview.currentText() if index >= 0 and self.isVisible() else "All"
        self.gpu_check.setVisible(mode == "Mask")
        self.previewChanged.emit(mode, index)
        if self._unsupported:
            self.info.setText("Invalid layers. Repair the material properties or undo the last edit.")
        elif index < 0:
            self.info.setText("Add a layer or choose an editable example. Each layer is a copy. "
                              "The Surface page controls the base." + (" Drop a material here to copy it." if self.project else ""))
        elif any(token in self.layers[index].get("mask", "") for token in ("volume_density", "volume_heat")):
            self.info.setText("The swatch uses zero for volume inputs. Bake a 3D simulation into the level, "
                              "then check the Lit viewport or Play. You can hide the volume and keep the field.")
        elif self.layers[index].get("shader"):
            self.info.setText("The swatch shows the underlying material. Save and use Lit view or Play for the shader.")
        elif mode == "Mask":
            self.info.setText("White reveals the layer. Black keeps what is underneath. Preview uses a flat UV tile.")
        else:
            self.info.setText("Layers blend from first to last over the base. The swatch approximates geometry "
                              "and shows field sources. Check field history in the running scene.")

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_preview()

    def hideEvent(self, event):
        self.previewChanged.emit("All", -1)
        super().hideEvent(event)

    def _modify(self, field, value):
        index = self.selection.currentIndex()
        if self._loading or index < 0 or self.layers[index].get(field) == value:
            return
        if field != "weight":
            self.beforeCommand.emit()
        self.layers[index][field] = value
        self._refresh(index)
        self.changed.emit()

    def _set_mask(self, index):
        label = self.starter.itemText(index)
        if label in _MASKS:
            self._modify("mask", _MASKS[label])
        else:
            self.mask.setFocus()
            self.mask.selectAll()

    def move(self, offset):
        index = self.selection.currentIndex()
        target = index + offset
        if index < 0 or not 0 <= target < len(self.layers):
            return
        self.beforeCommand.emit()
        self.layers.insert(target, self.layers.pop(index))
        self._refresh(target)
        self.changed.emit()

    def _remove(self):
        index = self.selection.currentIndex()
        if index < 0:
            return
        self.beforeCommand.emit()
        del self.layers[index]
        if not self.layers:
            self._values.pop("material_layers")
        self._refresh(min(index, len(self.layers) - 1))
        self.changed.emit()

    def _add(self):
        key = self.source.currentData()
        if key:
            self.add_surface(self.source.currentText(), material_preset(key))
            return
        from tech_connector.ui.game_engine.asset_picker import AssetPickerDialog

        picker = AssetPickerDialog(*self.project, allowed_types=("tc.material", "tc.material_instance"),
                                   title="Copy a material as a layer", parent=self)
        if picker.exec() == QDialog.Accepted:
            self.copy_material(picker.selected_asset_id)
        picker.deleteLater()

    def copy_material(self, asset_id):
        try:
            root, database = self.project
            record = database.asset(asset_id)
            if not record or record.asset_type not in {"tc.material", "tc.material_instance"}:
                raise ValueError("Choose a material or material instance.")
            properties = MaterialService(root, database).resolve(asset_id).properties
            return self.add_surface(record.source_path.stem, properties)
        except (KeyError, TypeError, ValueError, OSError) as error:
            self.info.setText(str(error))
            return False

    def add_surface(self, name, surface):
        if self._unsupported:
            return False
        names = {layer.get("name") for layer in self.layers}
        title, count = name, 1
        while title in names:
            count += 1
            title = f"{name} {count}"
        layer = {"name": title, "surface": deepcopy(surface), "weight": 1., "enabled": True, "mask": "1"}
        try:
            compiled_layers(dict(self._values, material_layers=[*self.layers, layer]))
        except (TypeError, ValueError) as error:
            self.info.setText(str(error))
            return False
        self.beforeCommand.emit()
        self._values.setdefault("material_layers", []).append(layer)
        self._refresh(len(self.layers) - 1)
        self.changed.emit()
        return True

    def _dropped_material(self, event):
        from tech_connector.ui.game_engine.asset_browser import TC_ASSET_MIME_TYPE

        if not self.project or not event.mimeData().hasFormat(TC_ASSET_MIME_TYPE):
            return ""
        try:
            data = json.loads(bytes(event.mimeData().data(TC_ASSET_MIME_TYPE)))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return ""
        if isinstance(data, dict) and data.get("type_id") in ("tc.material", "tc.material_instance"):
            return str(data.get("asset_id") or "")
        return ""

    def dragEnterEvent(self, event):
        if self._dropped_material(event):
            event.acceptProposedAction()

    def dropEvent(self, event):
        asset_id = self._dropped_material(event)
        if asset_id and self.copy_material(asset_id):
            event.acceptProposedAction()

    def _examples_menu(self):
        from tech_connector.game_engine.rendering.material_layer_examples import layer_examples

        menu = self.examples.menu()
        menu.clear()
        for key, label in layer_examples().items():
            menu.addAction(label, lambda checked=False, name=key: self._example(name))

    def _example(self, name):
        from tech_connector.game_engine.rendering.material_layer_examples import layer_example

        response = QMessageBox.question(
            self, "Use this example?",
            "Replace the base finish, animation and layers with an editable example? "
            "Your material graph and image bindings stay in place.",
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
        if response == QMessageBox.Yes:
            self.exampleChosen.emit(layer_example(name))

    def edit_surface(self):
        from .materials import MaterialPreviewEditorWidget

        index = self.selection.currentIndex()
        if index < 0:
            return
        layer = self.layers[index]
        dialog = QDialog(self)
        dialog.setWindowTitle("Edit layer · " + layer.get("name", "Untitled"))
        dialog.resize(470, min(730, dialog.screen().availableGeometry().height() - 76))
        layout = QVBoxLayout(dialog)
        editor = MaterialPreviewEditorWidget(dialog, project=self.project)
        editor.load_settings(layer["surface"])
        layout.addWidget(editor)
        report = _note()
        layout.addWidget(report)
        buttons = QDialogButtonBox(QDialogButtonBox.Apply | QDialogButtonBox.Cancel)
        layout.addWidget(buttons)

        def apply():
            errors = editor.validation_issues()
            if errors:
                report.setText(" ".join(errors))
                return
            result = deepcopy(layer["surface"])
            editor.merge_settings(result)
            self._modify("surface", result)
            dialog.accept()

        buttons.button(QDialogButtonBox.Apply).clicked.connect(apply)
        buttons.rejected.connect(dialog.reject)
        dialog.exec()
        dialog.deleteLater()

    def _shader(self):
        index = self.selection.currentIndex()
        if index < 0:
            return
        layer = self.layers[index]
        dialog = LayerShaderDialog(self, layer.get("shader", ""))
        try:
            if dialog.exec() != QDialog.Accepted or index != self.selection.currentIndex() or layer is not self.layers[index]:
                return
            body = dialog.code.toPlainText()
            if body.strip():
                self._modify("shader", body)
            elif "shader" in layer:
                self.beforeCommand.emit()
                del layer["shader"]
                self._refresh(index)
                self.changed.emit()
        finally:
            dialog.deleteLater()

    def _animate(self):
        from .material_animation import MaterialAnimationEditor
        from .materials import MaterialPreviewCanvas

        index = self.selection.currentIndex()
        if index < 0:
            return
        values = self.material_values()
        layer = values["material_layers"][index]
        if layer["surface"].get("material_layers"):
            self.info.setText("Open Edit surface and animate the individual layers in this group.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Animate layer · " + layer.get("name", "Untitled"))
        dialog.resize(460, min(765, dialog.screen().availableGeometry().height() - 76))
        layout = QVBoxLayout(dialog)
        canvas = MaterialPreviewCanvas(dialog)
        layout.addWidget(canvas, 2)
        show_mask = QCheckBox("Show mask only")
        show_mask.toggled.connect(lambda show: canvas.set_layer_preview("Mask" if show else "All", index))
        layout.addWidget(show_mask)
        editor = MaterialAnimationEditor(dialog, layer=True)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(editor)
        layout.addWidget(scroll, 3)
        message = _note()
        layout.addWidget(message)
        buttons = QDialogButtonBox(QDialogButtonBox.Apply | QDialogButtonBox.Cancel)
        layout.addWidget(buttons)

        def preview():
            payload = editor.payload
            if payload:
                layer["animation"] = payload
            else:
                layer.pop("animation", None)
            canvas.set_values(values)
            try:
                compiled_layers(values)
            except (TypeError, ValueError) as error:
                message.setText(str(error))
                buttons.button(QDialogButtonBox.Apply).setEnabled(False)
            else:
                message.clear()
                buttons.button(QDialogButtonBox.Apply).setEnabled(True)

        editor.timeChanged.connect(canvas.set_preview_time)
        editor.changed.connect(preview)
        editor.load_settings(effective_layer(values, layer))
        preview()
        buttons.rejected.connect(dialog.reject)
        buttons.button(QDialogButtonBox.Apply).clicked.connect(dialog.accept)
        if dialog.exec() == QDialog.Accepted and layer != self.layers[index]:
            self.beforeCommand.emit()
            self.layers[index] = layer
            self._refresh(index)
            self.changed.emit()
        dialog.deleteLater()

    def _paint(self):
        from .material_mask_paint import MaterialMaskDialog

        index = self.selection.currentIndex()
        if index < 0:
            return
        layer = self.layers[index]
        if layer["surface"].get("material_layers"):
            self.info.setText("Open Edit surface and paint an individual layer in this group.")
            return
        dialog = MaterialMaskDialog(layer, self)
        if dialog.exec() == QDialog.Accepted:
            changes = dialog.payload()
            candidate = self.payload
            candidate["material_layers"][index].update(changes)
            try:
                compiled_layers(candidate)
            except (TypeError, ValueError) as error:
                self.info.setText(str(error))
                dialog.deleteLater()
                return
            self.beforeCommand.emit()
            layer.update(changes)
            self._refresh(index)
            self.changed.emit()
        dialog.deleteLater()

    def _advanced(self, shared):
        """Validate edits on an independent copy. Keep the original until Apply succeeds."""
        index = self.selection.currentIndex()
        fields = _SHARED if shared else ("parameters", "functions", "state", "animation")
        values = self._values if shared else self.layers[index]
        dialog = QDialog(self)
        dialog.setWindowTitle("Shared mask inputs" if shared else "Layer mask inputs")
        dialog.resize(460, 460)
        layout = QVBoxLayout(dialog)
        layout.addWidget(_note(_HELP))
        note = 'Parameters hold numbers, for example {"edge": 0.5}. Functions hold expressions such as {"wave": "sin(time + u)"}.'
        if not shared:
            note += ' Use "state" with "source", "decay", "flow" and "resolution" for a persistent field.'
            note += ' Use Animate to key weight or a parameter. Example "animation" value is {"tracks":{"weight":[[0,0],[1,1]]}}.'
        layout.addWidget(_note(note))
        source = QPlainTextEdit()
        source.setAccessibleName("Editable mask input JSON")
        source.setPlainText(json.dumps({k: values.get(k, {}) for k in fields if k not in ("state", "animation") or k in values}, indent=2))
        layout.addWidget(source)
        error = _note()
        layout.addWidget(error)
        buttons = QDialogButtonBox(QDialogButtonBox.Apply | QDialogButtonBox.Cancel)
        layout.addWidget(buttons)

        def apply():
            candidate = self.payload
            target = candidate if shared else candidate["material_layers"][index]
            try:
                changes = json.loads(source.toPlainText())
                if not isinstance(changes, dict) or changes.keys() - set(fields):
                    raise ValueError(f"Use only {', '.join(fields)}.")
                for key in fields:
                    target.pop(key, None)
                    if key in changes and changes[key] != {}:
                        if not isinstance(changes[key], dict):
                            raise ValueError(f"Use an object for {key}.")
                        target[key] = changes[key]
                if shared and any(type(v) not in (float, int) for v in target.get(_SHARED[0], {}).values()):
                    raise ValueError("Shared parameters need numerical values.")
                compiled_layers(candidate)
            except (TypeError, ValueError, KeyError) as issue:
                error.setText(str(issue))
                return
            self.beforeCommand.emit()
            self._values = candidate
            self._refresh(index)
            self.changed.emit()
            dialog.accept()

        buttons.button(QDialogButtonBox.Apply).clicked.connect(apply)
        buttons.rejected.connect(dialog.reject)
        dialog.exec()
        dialog.deleteLater()
