"""Review a local figure design before creating a separate Garden level."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import re

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QInputDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from tech_connector.services.prompt.figure_design import style_options


def _api(root, licensing, *, configured=False):
    from tech_connector.api import TechConnectorHeadlessAPI

    if not (root / ".tech_connector" / "assets.sqlite3").is_file():
        raise ValueError("Open an initialized Garden project before designing a figure.")
    from tech_connector.services.licensing_startup_policy import development_entitlement_bypass_allowed

    api = TechConnectorHeadlessAPI(project_root=root, licensing_context=licensing,
                                   require_entitlement=not development_entitlement_bypass_allowed())
    if not configured:
        api.settings.update(local_only=True, model_source_mode="local_only")
    return api


def _review(api, prompt, style, design, progress, *, configured=False):
    from tech_connector.game_engine.authoring.figure_asset_service import _level_path
    from tech_connector.services.prompt.prompt_execution_context_service import _development_route_lock

    root = Path(api.project_root)
    if design and _level_path(root, design["name"]).exists():
        raise ValueError("That level already exists. Choose a different variant name.")
    with _development_route_lock(api.settings):
        result = api.plan_figure(prompt, host="tech_connector", style=style,
                                 figure_design=design, progress_callback=progress,
                                 **({"allow_cloud_design": True} if configured else {}))
    if result.get("ok") is not True:
        raise ValueError(result.get("error") or result.get("status") or "No complete design was returned.")
    proposal = result["visual_review"]["design"]
    graph = result["graph"]
    params = graph["actions"][0]["args"]["params"]
    if (params.get("name") != proposal["name"] or (design and design["name"] != proposal["name"])
            or graph["actions"][-1]["args"].get("operation") != "editor.inspect_figure"):
        raise ValueError("The design or its inspection changed during planning. Review again.")
    if _level_path(root, proposal["name"]).exists():
        raise ValueError("That level already exists. Review a design with a new name.")
    return {"prompt": prompt, "design": proposal, "graph": graph}


def _build(api, review):
    graph = review["graph"]
    read_id = graph["actions"][-1]["id"]
    report = api.execute_action_graph(graph, approved=True, policy={
        "original_prompt": review["prompt"], "require_recoverable_writes": True,
    })
    if report.get("status") != "completed" or (report.get("acceptance") or {}).get("verified") is not True:
        details = report.get("validation", {}).get("errors") or []
        raise ValueError(report.get("error") or " ".join(map(str, details))
                         or "Build unconfirmed. Inspect the project before retrying.")
    read = report.get("results", {}).get(read_id, {})
    receipt = read.get("raw_result") or {}
    actual = receipt.get("result") or {}
    name = review["design"]["name"]
    path = Path(api.project_root) / "Assets" / "Figures" / name / (name + ".tcscene")
    if (read.get("ok") is not True or receipt.get("ok") is not True or actual.get("ok") is not True
            or receipt.get("operation") != "editor.inspect_figure" or receipt.get("host") != "tech_connector"
            or actual.get("name") != name or actual.get("has_geometry") is not True
            or actual.get("path") != str(path) or not path.is_file()):
        raise ValueError("No verified figure was returned. Inspect the level before retrying.")
    return {"path": str(path)}


class _Signals(QObject):
    progress = Signal(str)
    finished = Signal(object, str)


class _Job(QRunnable):
    def __init__(self, root, licensing, review, inputs):
        super().__init__()
        self.signals = _Signals()
        self.root, self.licensing, self.review, self.inputs = root, licensing, review, inputs
        self.configured = False

    def run(self):
        try:
            if self.inputs == "hardware":
                from tech_connector.services.local_model_optimizer_service import inspect_3d_generation_options
                self.signals.finished.emit({"hardware": inspect_3d_generation_options()}, "")
                return
            api = _api(self.root, self.licensing, **({"configured": True} if self.configured else {}))
            if self.review is None:
                result = _review(api, *self.inputs, lambda event: self.signals.progress.emit(event["message"]),
                                 configured=self.configured)
            else:
                result = _build(api, self.review)
        except Exception as exc:
            self.signals.finished.emit(None, str(exc) or type(exc).__name__)
        else:
            self.signals.finished.emit(result, "")


class FigureDialog(QDialog):
    def __init__(self, workspace):
        super().__init__(workspace)
        self.setWindowTitle("Design a character or creature")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.resize(520, 450)
        self.workspace = workspace
        self.root = Path(workspace.project_root).resolve()
        self.review = self.design = self.source = None
        self.busy = False
        layout = QVBoxLayout(self)
        hint = QLabel("Describe a character or creature. Build a static figure, then fit the matching rig and test a pose. "
                      "Approval creates a separate level and editable parts, leaving the current scene open.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.inputs = QWidget()
        fields = QFormLayout(self.inputs)
        fields.setContentsMargins(0, 0, 0, 0)
        self.prompt = QPlainTextEdit()
        self.prompt.setPlaceholderText("Describe the silhouette, pose, features and colors…")
        self.prompt.setMaximumHeight(100)
        fields.addRow("Description", self.prompt)
        self.configured = QCheckBox("Use configured planner (may send prompt and project context to the cloud)")
        self.configured.setToolTip("Off uses local processing. On allows the selected provider and may use credits. No preview images are sent.")
        fields.addRow("Model", self.configured)
        self.configured.toggled.connect(self._invalidate)
        self.name = QLineEdit()
        self.name.setMaxLength(28)
        fields.addRow("Variant name", self.name)
        self.name.hide()
        fields.labelForField(self.name).hide()
        self.fields = fields
        self.options = {}
        styles = style_options()
        for key, title in (("preset", "Finish"), ("palette", "Palette")):
            control = QComboBox()
            control.addItem("From description", None)
            for value in styles[key]["enum"]:
                control.addItem(value.replace("_", " ").title(), value)
            fields.addRow(title, control)
            self.options[key] = control
            control.currentIndexChanged.connect(self._invalidate)
        for key, title in (("head_scale", "Head size"), ("eye_scale", "Eye size")):
            control = QDoubleSpinBox()
            bounds = styles[key]
            control.setRange(bounds["minimum"] - .05, bounds["maximum"])
            control.setSingleStep(.05)
            control.setSuffix(" ×")
            control.setSpecialValueText("From description")
            control.setValue(control.minimum())
            fields.addRow(title, control)
            self.options[key] = control
            control.valueChanged.connect(self._invalidate)
        self.prompt.textChanged.connect(self._invalidate)
        self.name.textChanged.connect(self._invalidate)
        layout.addWidget(self.inputs)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.PlainText)
        self.summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.summary, 1)
        self.status = QLabel("No changes until you approve a reviewed design.")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.variant = QPushButton("Make variant")
        self.variant.clicked.connect(self._variant)
        self.variant.setEnabled(False)
        self.plan = QPushButton("Review design")
        self.plan.clicked.connect(self._plan)
        self.approve = QPushButton("Approve and create")
        tools = QHBoxLayout()
        self.motion = QPushButton("Rig and pose a saved figure…")
        self.motion.clicked.connect(self._pose)
        self.imported = QPushButton("Rig an imported mesh…")
        self.imported.setToolTip("Fit a biped or quadruped, bind its skin and inspect pose tests.")
        self.imported.clicked.connect(self._rig_mesh)
        self.hardware = QPushButton("Check 3D options")
        self.hardware.clicked.connect(lambda: self._start(None, "hardware"))
        for button in (self.motion, self.imported, self.hardware):
            button.setAutoDefault(False)
            tools.addWidget(button)
        layout.addLayout(tools)
        self.approve.clicked.connect(self._approve)
        self.approve.setEnabled(False)
        for button in (self.variant, self.plan, self.approve):
            button.setAutoDefault(False)
            actions.addWidget(button)

    def _rig_mesh(self):
        from .character_dialog import CharacterDialog

        if self.busy or Path(self.workspace.project_root).resolve() != self.root:
            self.status.setText("Reopen the designer in the intended project.")
            return
        dialog = self.findChild(CharacterDialog) or CharacterDialog(self, self.root)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _pose(self):
        from .figure_pose_dialog import FigurePoseDialog

        if self.busy or Path(self.workspace.project_root).resolve() != self.root:
            self.status.setText("Reopen the designer in the intended project.")
            return
        selected = self.design["name"] if self.design else ""
        name, ok = QInputDialog.getText(self, "Pose a saved figure", "Saved figure name", text=selected)
        if ok and name.strip():
            FigurePoseDialog(self, self.root, name.strip()).show()

    def _invalidate(self):
        self.review = None
        self.approve.setEnabled(False)
        self.summary.clear()
        self.status.setText("Review the design before creating a level.")

    def _variant(self):
        self._invalidate()
        self.source = None if self.source else deepcopy(self.design)
        enabled = bool(self.source)
        self.variant.setText("New description" if enabled else "Make variant")
        self.name.setVisible(enabled)
        self.fields.labelForField(self.name).setVisible(enabled)
        self.prompt.setReadOnly(enabled)
        if enabled:
            self.name.setText(self.source["name"][:24] + "_Alt")
            self.name.selectAll()
            self.name.setFocus()
            self.status.setText("Anatomy and pose are locked. Give the variant a new name and adjust its style.")

    def _plan(self):
        self._invalidate()
        prompt = self.prompt.toPlainText().strip()
        if not prompt:
            self.status.setText("Describe a character or creature first.")
            return
        source = deepcopy(self.source)
        if source:
            name = self.name.text().strip()
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,27}", name) or name.casefold() == source["name"].casefold():
                self.status.setText("Use a new name starting with a letter. Only letters, digits and underscores are allowed.")
                return
            source["name"] = name
            prompt = f"Create a {source['kind']} variation named {name} using the reviewed anatomy and selected style."
        style = {}
        for key, widget in self.options.items():
            if isinstance(widget, QComboBox) and widget.currentData():
                style[key] = widget.currentData()
            elif isinstance(widget, QDoubleSpinBox) and widget.value() > widget.minimum():
                style[key] = widget.value()
        self._start(None, (prompt, style, source))

    def _approve(self):
        if self.review and not self.busy:
            self._start(deepcopy(self.review), None)

    def _start(self, review, inputs):
        if self.busy:
            return
        if self.root != Path(self.workspace.project_root).resolve():
            self._invalidate()
            self.status.setText("The project changed. Reopen this dialog in the intended project.")
            return
        if inputs != "hardware":
            self.review = None
        self.busy = True
        for widget in (self.inputs, self.plan, self.variant, self.approve, self.motion, self.imported, self.hardware):
            widget.setEnabled(False)
        self.status.setText("Creating and verifying the level…" if review else "Preparing the local design…")
        service = getattr(self.workspace.window(), "service", None)
        task = _Job(self.root, getattr(service, "licensing_context", None), review, inputs)
        task.configured = self.configured.isChecked()
        if inputs == "hardware":
            self.status.setText("Checking available memory and installed 3D tools…")
        elif not review:
            self.status.setText("Preparing the figure design…")
        task.signals.progress.connect(self.status.setText, Qt.QueuedConnection)
        task.signals.finished.connect(self._finished, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(task)

    @Slot(object, str)
    def _finished(self, result, error):
        self.busy = False
        self.inputs.setEnabled(True)
        self.motion.setEnabled(True)
        self.imported.setEnabled(True)
        self.hardware.setEnabled(True)
        self.approve.setEnabled(bool(self.review))
        self.plan.setEnabled(True)
        self.variant.setEnabled(bool(self.design))
        if error:
            self.status.setText(error)
        elif result.get("hardware"):
            self.status.setText(result["hardware"]["summary"])
        elif result.get("path"):
            self.status.setText("Verified level\n" + result["path"] + "\nChoose Rig and pose to fit the skeleton.")
            self.workspace.statusBar().showMessage("Verified figure level at " + result["path"], 12000)
        else:
            self.review = result
            self.design = result["design"]
            style = self.design["style"]
            params = result["graph"]["actions"][0]["args"]["params"]
            features = ", ".join(f"{key} {value}" if value is not True else key
                                 for key, value in self.design["form"].items() if value and value != "none")
            self.summary.setText(
                f"{self.design['name']}  ·  {self.design['kind'].title()}  ·  "
                f"{sum(part.get('count', 1) for part in params['parts'])} parts\n"
                f"{style['preset'].replace('_', ' ').title()}  ·  {style['palette'].title()}  ·  "
                f"Head {style['head_scale']:g}×  ·  Eyes {style['eye_scale']:g}×\n{features}")
            self.status.setText(f"New level in {self.root / 'Assets' / 'Figures' / self.design['name']}")
            self.variant.setEnabled(True)
            self.approve.setEnabled(True)


def show_figure_dialog(workspace):
    """Keep a single nonmodal designer per Garden workspace."""
    dialog = workspace.findChild(FigureDialog)
    if dialog is None:
        dialog = FigureDialog(workspace)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog
