"""New-game starter dialog backed by the same public Python API as automation."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import re
from typing import Any

from PySide6.QtCore import QObject, QRect, QRunnable, QSize, QThreadPool, QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.authoring.game_template_service import preview_template_world
from tech_connector.ui.game_engine.template_layout_preview import TemplateLayoutPreview
from tech_connector.game_engine.authoring.presentation_profile_service import (
    VISUAL_STYLE_LABELS,
    available_visual_styles,
    create_presentation_profile,
)


TEMPLATE_ROLE = Qt.UserRole + 1
VARIANT_ROLE = Qt.UserRole + 2


class _TemplateListDelegate(QStyledItemDelegate):
    """Measure wrapped names against the actual viewport, excluding the scrollbar."""

    def sizeHint(self, option, index) -> QSize:
        width = self.parent().viewport().width()
        bounds = QRect(0, 0, max(1, width - 16), 0)
        text = option.fontMetrics.boundingRect(bounds, Qt.TextWordWrap, index.data())
        return QSize(width, text.height() + 12)


class _TemplateCreationSignals(QObject):
    finished = Signal(object)


class _TemplateCreationTask(QRunnable):
    def __init__(self, api: TCEditorAPI, arguments: dict[str, Any]) -> None:
        super().__init__()
        self.api = api
        self.arguments = dict(arguments)
        self.signals = _TemplateCreationSignals()

    def run(self) -> None:
        try:
            payload = {"receipt": self.api.create_game_project_from_template(**self.arguments), "error_type": "", "error": ""}
        except Exception as exc:
            payload = {"receipt": None, "error_type": type(exc).__name__, "error": str(exc)}
        self.signals.finished.emit(payload)


class GameTemplateDialog(QDialog):
    """A concise template + variant + visual-fidelity creation flow."""

    def __init__(
        self,
        project_root: str | Path,
        parent=None,
        *,
        api: TCEditorAPI | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Create Starter Game")
        self.setMinimumSize(700, 440)
        self.resize(960, 684)
        self._chosen_style = False
        self._last_selection = -1
        self.api = api or TCEditorAPI(project_root)
        self.receipt: dict[str, Any] | None = None
        self._creation_task: _TemplateCreationTask | None = None
        self._creation_error: tuple[str, str] | None = None
        self._catalog = self.api.available_game_templates()
        self._quality_profiles = self.api.available_game_quality_profiles()
        self._recommended = next(
            (row for row in self._catalog
             if (row["template_id"], row["variant_id"]) == ("third_person", "none")
             and row.get("maturity", "production") == "production"),
            None,
        )
        self._build_ui()
        self._populate_templates()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)
        self.setObjectName("GardenStarter")
        self.setStyleSheet(
            "QDialog#GardenStarter, QWidget#StarterDetails, QScrollArea {background:#0b1117; border:none;}"
            "QLabel {color:#c3d6e2; background:transparent; border:0;}"
            "QListWidget, QLineEdit, QComboBox {background:#121f2a; color:#e3f0f8;"
            "border:1px solid #314958; border-radius:5px; padding:5px;}"
            "QComboBox QAbstractItemView {background:#121f2a; color:#e3f0f8; selection-background-color:#154866;}"
            "QScrollBar:vertical {background:#0e1921; width:11px; margin:0;}"
            "QScrollBar::handle:vertical {background:#3b586b; min-height:28px; border-radius:5px;}"
            "QScrollBar::handle:vertical:hover {background:#5494b9;}"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {height:0;}"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {background:transparent;}"
            "QListWidget::item {padding:6px 5px; border-radius:4px;}"
            "QListWidget::item:selected {background:#154866; color:white;}"
            "QListWidget::item:hover:!selected {background:#1b303e;}"
            "QPushButton {color:#dbeef9; background:#182933; border:1px solid #375265;"
            "border-radius:5px; padding:7px 12px;}"
            "QPushButton#CreateStarter {background:#127699; color:white; font-weight:700;}"
            "QPushButton:hover, QPushButton#CreateStarter:hover {background:#265977;}"
            "QPushButton:disabled, QPushButton#CreateStarter:disabled {background:#253240; color:#99adba;}"
            "QPushButton:focus, QLineEdit:focus, QListWidget:focus, QComboBox:focus {border:1px solid #82dbff;}"
        )
        title = QLabel("Create a starter game")
        title.setStyleSheet("font-size:22px; font-weight:700; color:#eaf6ff;")
        root.addWidget(title)
        subtitle = QLabel("Choose a template. You can change the level, controls and rules after creation.")
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)

        self.splitter = QSplitter(Qt.Horizontal, self)
        self.splitter.setChildrenCollapsible(False)
        choices = QWidget()
        sidebar = QVBoxLayout(choices)
        sidebar.setContentsMargins(0, 0, 10, 0)
        self.search = QLineEdit()
        self.search.setAccessibleName("Search game templates")
        self.search.setPlaceholderText("Search templates or features")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter_templates)
        sidebar.addWidget(self.search)
        self.template_list = QListWidget()
        self.template_list.setAccessibleName("Game templates")
        self.template_list.setMinimumWidth(192)
        self.template_list.setWordWrap(True)
        self.template_list.setItemDelegate(_TemplateListDelegate(self.template_list))
        self.template_list.setResizeMode(QListView.Adjust)
        self.template_list.setTextElideMode(Qt.ElideNone)
        self.template_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.template_list.currentItemChanged.connect(self._update_preview)
        sidebar.addWidget(self.template_list)
        self.clear_search = QPushButton("Show all templates")
        self.clear_search.setAutoDefault(False)
        self.clear_search.clicked.connect(self.search.clear)
        self.clear_search.hide()
        sidebar.addWidget(self.clear_search)
        self.splitter.addWidget(choices)

        self.details = QScrollArea()
        self.details.setWidgetResizable(True)
        self.details.setMinimumWidth(310)
        detail = QWidget()
        detail.setObjectName("StarterDetails")
        self.details.setWidget(detail)
        self.splitter.addWidget(self.details)
        self.splitter.setSizes([255, 660])
        self.splitter.setStretchFactor(1, 1)
        root.addWidget(self.splitter, 1)
        layout = QVBoxLayout(detail)
        layout.setContentsMargins(8, 0, 12, 8)
        layout.setSpacing(8)
        heading = QHBoxLayout()
        layout.addLayout(heading)
        self.template_title = QLabel()
        self.template_title.setWordWrap(True)
        self.template_title.setTextFormat(Qt.PlainText)
        self.template_title.setStyleSheet("font-size:19px; font-weight:700; color:#f0f7ff;")
        heading.addWidget(self.template_title, 1)
        self.stage = QLabel()
        self.stage.setTextFormat(Qt.PlainText)
        heading.addWidget(self.stage, 0, Qt.AlignTop)
        self.template_facts = QLabel()
        self.template_facts.setStyleSheet("color:#86d6fa;")
        self.setup_hint = QLabel()
        self.setup_hint.setStyleSheet("color:#ffdb99;")
        self.preview = TemplateLayoutPreview()
        self.objective = QLabel()
        self.objective.setStyleSheet("color:#f0f7ff; font-size:14px; font-weight:600;")
        self.instructions = QLabel()
        self.recovery = QLabel()
        for item in (self.template_facts, self.setup_hint, self.objective, self.instructions, self.recovery):
            item.setTextFormat(Qt.PlainText)
            item.setWordWrap(True)
        layout.addWidget(self.template_facts)
        layout.addWidget(self.setup_hint)
        self.guide = QFormLayout()
        self.guide.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.guide.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        for label, field in (("Goal", self.objective), ("Controls", self.instructions), ("Recovery", self.recovery)):
            caption = QLabel(label)
            caption.setStyleSheet("color:#86d6fa; font-weight:600;")
            field.setAccessibleName(label)
            self.guide.addRow(caption, field)
        layout.addLayout(self.guide)
        layout.addWidget(self.preview)

        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        layout.addLayout(form)
        form_host = detail
        self.name_edit = QLineEdit(self._available_project_name("StarterGame"), form_host)
        self.name_edit.setPlaceholderText("A unique asset prefix, such as AdventureGame")
        self.name_edit.setToolTip("Prefix for the new level and supporting assets. Existing files are kept.")
        form.addRow("Game &name", self.name_edit)
        self.visual_style_combo = QComboBox(form_host)
        for style in available_visual_styles():
            self.visual_style_combo.addItem(VISUAL_STYLE_LABELS.get(style, style), style)
        default_style = self.visual_style_combo.findData("stylized_pbr")
        self.visual_style_combo.setCurrentIndex(max(0, default_style))
        self.visual_style_combo.activated.connect(self._remember_style)
        form.addRow("Visual &style", self.visual_style_combo)
        self.style_hint = QLabel(form_host)
        self.style_hint.setWordWrap(True)
        self.style_hint.setTextFormat(Qt.PlainText)
        self.style_hint.setStyleSheet("color:#abc5d6;")
        form.addRow(self.style_hint)
        self.visual_style_combo.currentIndexChanged.connect(self._describe_style)
        self._describe_style()
        self.next_action = QComboBox()
        self.next_action.addItem("Open level in editor", "view")
        self.next_action.addItem("Play in Editor", "play")
        self.next_action.addItem("Return to Game Home", "home")
        form.addRow("&After creation", self.next_action)
        self.more = QPushButton("Show build options")
        self.more.setToolTip("Review features, resolution and the first build target.")
        self.more.setCheckable(True)
        self.more.setAutoDefault(False)
        layout.addWidget(self.more)
        self.advanced = QWidget()
        advanced = QVBoxLayout(self.advanced)
        advanced.setContentsMargins(0, 2, 0, 0)
        self.template_description = QLabel()
        self.systems = QLabel()
        for item in (self.template_description, self.systems):
            item.setTextFormat(Qt.PlainText)
            item.setWordWrap(True)
            advanced.addWidget(item)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        advanced.addLayout(form)
        layout.addWidget(self.advanced)
        self.advanced.hide()
        self.more.toggled.connect(self._show_settings)
        layout.addStretch(1)
        self.quality_combo = QComboBox(form_host)
        self.quality_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.quality_combo.setMinimumContentsLength(16)
        self.quality_combo.addItem("Match visual style", "")
        for profile in self._quality_profiles:
            label = f"{profile['display_name']} — {profile['output_width']} × {profile['output_height']}"
            self.quality_combo.addItem(label, profile["profile_id"])
            self.quality_combo.setItemData(
                self.quality_combo.count() - 1, str(profile["description"]), Qt.ToolTipRole,
            )
        form.addRow("Quality", self.quality_combo)
        self.platform_combo = QComboBox(form_host)
        for label, value in (("Windows", "windows"), ("Linux", "linux"), ("macOS", "macos"), ("Web", "web"), ("Android", "android"), ("iOS", "ios")):
            self.platform_combo.addItem(label, value)
        form.addRow("Build target", self.platform_combo)
        self.build_hint = QLabel()
        self.build_hint.setWordWrap(True)
        self.build_hint.setStyleSheet("color:#ffdb99;")
        advanced.addWidget(self.build_hint)
        self.platform_combo.currentIndexChanged.connect(self._update_build_hint)
        self._update_build_hint()
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setAccessibleName("Creating starter assets and validating the level")
        self.progress.setFixedHeight(5)
        self.progress.hide()
        root.addWidget(self.progress)

        bottom = QHBoxLayout()
        self.status_label = QLabel("Ready")
        self.status_label.setWordWrap(True)
        self.status_label.setTextFormat(Qt.PlainText)
        self.status_label.setStyleSheet("color:#abc5d6;")
        bottom.addWidget(self.status_label, 1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel | QDialogButtonBox.Ok, self)
        self.create_button = self.buttons.button(QDialogButtonBox.Ok)
        self.next_action.currentIndexChanged.connect(self._update_create_button)
        self._update_create_button()
        self.create_button.setObjectName("CreateStarter")
        self.create_button.setStyleSheet(
            "QPushButton {background:#127699; color:white; font-weight:700; padding:9px 20px;}"
            "QPushButton:hover {background:#186889;} QPushButton:disabled {background:#293d47;}"
        )
        self.create_button.setDefault(True)
        self.buttons.rejected.connect(self.reject)
        self.buttons.accepted.connect(self._create)
        bottom.addWidget(self.buttons)
        root.addLayout(bottom)

    def _update_create_button(self) -> None:
        labels = {"view": "Create and open", "play": "Create and play", "home": "Create game"}
        self.create_button.setText(labels[self.next_action.currentData()])

    def _update_build_hint(self) -> None:
        self.build_hint.setText(
            "" if self.platform_combo.currentData() == "windows" else
            "This sets a build profile only. Check target support before exporting."
        )
        self.build_hint.setVisible(bool(self.build_hint.text()))

    def _populate_templates(self) -> None:
        preferred = 0
        for index, row in enumerate(self._catalog):
            if row is self._recommended:
                preferred = index
            badge = self._template_stage(row)
            item = QListWidgetItem(str(row["display_name"]))
            item.setData(TEMPLATE_ROLE, row["template_id"])
            item.setData(VARIANT_ROLE, row["variant_id"])
            item.setData(Qt.AccessibleDescriptionRole, badge)
            item.setToolTip(f"{badge}\n{row.get('description') or ''}")
            self.template_list.addItem(item)
        if self.template_list.count():
            self.template_list.setCurrentRow(preferred)
        else:
            self._update_preview()

    def _template_stage(self, row: dict[str, Any]) -> str:
        if row is self._recommended:
            return "Recommended"
        if "empty_level" in row.get("features", ()):
            return "Empty level"
        maturity = str(row.get("maturity") or "production")
        return "Starter" if maturity == "production" else maturity.replace("_", " ").capitalize()

    def _filter_templates(self, query: str) -> None:
        words = query.lower().replace("-", " ").split()
        first = None
        for index, row in enumerate(self._catalog):
            item = self.template_list.item(index)
            terms = (row["display_name"], self._template_stage(row), row.get("description", ""), row.get("movement_mode", ""),
                     row.get("camera_mode", ""), *row.get("features", ()), *row.get("game_types", ()))
            searchable = " ".join(terms).replace("_", " ").replace("-", " ").lower()
            match = all(word in searchable for word in words)
            item.setHidden(not match)
            if match and first is None:
                first = index
        current = self.template_list.currentItem()
        if current is None or current.isHidden():
            previous = self.template_list.item(self._last_selection)
            if previous is not None and not previous.isHidden():
                self.template_list.setCurrentItem(previous)
            else:
                self.template_list.setCurrentRow(first if first is not None else -1)
        self.clear_search.setVisible(bool(query))

    def keyPressEvent(self, event) -> None:
        # Searching should never create files when the user confirms a query.
        if self.search.hasFocus() and event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Down):
            if self._selected_template():
                self.template_list.setFocus()
            event.accept()
            return
        super().keyPressEvent(event)

    def _show_settings(self, enabled: bool) -> None:
        self.more.setText(("Hide" if enabled else "Show") + " build options")
        self.advanced.setVisible(enabled)
        if enabled:
            QTimer.singleShot(0, self._reveal_settings)

    def _reveal_settings(self) -> None:
        self.details.ensureWidgetVisible(self.platform_combo)

    def _describe_style(self) -> None:
        style = self.visual_style_combo.currentData()
        hint = "Fine-tune the level in View > Lighting and Look."
        if style in {"pixel_8bit", "pixel_16bit"}:
            resolution = create_presentation_profile(style, style).resolution
            hint = (
                f"{resolution.base_width} × {resolution.base_height} · {resolution.palette_limit} colors · "
                f"Sharp pixels. {hint}"
            )
        self.style_hint.setText(hint)

    def _remember_style(self, _index: int) -> None:
        self._chosen_style = True

    def _selected_template(self) -> dict[str, Any] | None:
        item = self.template_list.currentItem()
        if item is None or item.isHidden():
            return None
        template_id = str(item.data(TEMPLATE_ROLE) or "")
        variant_id = str(item.data(VARIANT_ROLE) or "")
        return next(
            (row for row in self._catalog if row["template_id"] == template_id and row["variant_id"] == variant_id),
            None,
        )

    def _update_preview(self, _current=None, _previous=None) -> None:
        row = self._selected_template()
        self.details.widget().setVisible(row is not None)
        self.create_button.setEnabled(row is not None and self._creation_task is None)
        if row is None:
            self.status_label.setText(
                "No matches. Clear the search or try another feature." if self._catalog
                else "No templates are available in this project."
            )
            return
        self._last_selection = self.template_list.currentRow()
        self.details.verticalScrollBar().setValue(0)
        self.status_label.setText("Existing levels and assets will be kept.")
        self.template_title.setText(str(row["display_name"]))
        self.template_description.setText(str(row["description"]))
        self.stage.setText(self._template_stage(row))
        movement = str(row["movement_mode"])
        movement_label = {"vr": "VR", "ar": "AR", "free_3d": "Free 3D", "plane_2d": "2D plane"}.get(
            movement, movement.replace("_", " ").title()
        )
        self.template_facts.setText(
            f"{row['dimensionality'].upper()}  ·  {str(row['camera_mode']).replace('_', ' ').title()} camera"
            f"  ·  {movement_label} movement"
        )
        default_style = self.visual_style_combo.findData(str(row.get("default_visual_style") or "stylized_pbr"))
        if default_style >= 0 and not self._chosen_style:
            self.visual_style_combo.setCurrentIndex(default_style)
        try:
            preview = getattr(self.api, "preview_game_template", preview_template_world)
            world = preview(row["template_id"], row["variant_id"])
        except (KeyError, ValueError):
            # Older third-party adapters may advertise additional recipes.
            world = {}
        if not isinstance(world, Mapping):
            world = {}
        setup = self._setup_advice(row) if world else (
            "No layout is available for this template. You can still create it and inspect the level."
        )
        self.stage.setStyleSheet(
            "border-radius:4px; padding:4px 8px; font-weight:600;" +
            ("color:#ffdb99; background:#352b1c;" if setup else "color:#a1ead4; background:#17362f;")
        )
        self.setup_hint.setText(setup)
        self.setup_hint.setVisible(bool(setup))
        self.preview.setVisible(bool(world))
        self.preview.set_world(world)
        experience = world.get("player_experience")
        info = experience if isinstance(experience, Mapping) else {}
        self.objective.setText(info.get("objective") or row["description"])
        hint = str(info.get("hud_hint") or "")
        controls = hint.partition("\u2014")[2].strip() or hint
        if "empty_level" in row.get("features", ()):
            controls = ""
        self.instructions.setText(controls)
        self.recovery.setText(str(info.get("recovery") or ""))
        for label in (self.instructions, self.recovery):
            self.guide.labelForField(label).setVisible(bool(label.text()))
            label.setVisible(bool(label.text()))
        features = ", ".join(item.replace("_", " ") for item in row.get("features", ()))
        self.systems.setText(features.capitalize())
        # A new guide may wrap to more lines while the scroll area's width stays unchanged.
        detail = self.details.widget()
        detail.layout().invalidate()
        detail.updateGeometry()

    @staticmethod
    def _setup_advice(row: dict[str, Any]) -> str:
        if row["movement_mode"] == "vr":
            return "Full VR requires a compatible headset and controllers. Desktop controls are available below."
        if row["movement_mode"] == "ar":
            return "Surface tracking requires an AR device. Try desktop placement with the controls below."
        if "empty_level" in row.get("features", ()):
            return "Choose a gameplay template if you want to start with a playable objective."
        if row.get("maturity", "production") != "production":
            return "Check the controls in Play in Editor before building on this template."
        return ""

    def _set_busy(self, busy: bool) -> None:
        self.progress.setVisible(busy)
        self.splitter.setEnabled(not busy)
        self.create_button.setEnabled(not busy and self._selected_template() is not None)
        self.buttons.button(QDialogButtonBox.Cancel).setEnabled(not busy)

    def _create(self) -> None:
        if self._creation_task is not None:
            return
        row = self._selected_template()
        if row is None:
            return
        name = self.name_edit.text().strip()
        if not name:
            self.status_label.setText("Enter a name before creating the game.")
            self.name_edit.setFocus()
            return
        available_name = self._available_project_name(name)
        if available_name != name:
            name = available_name
            self.name_edit.setText(name)
            self.status_label.setText(f"That name already exists. Creating {name} instead…")
        else:
            self.status_label.setText("Creating and validating the playable Level…")
        self._set_busy(True)
        self.receipt = None
        self._creation_error = None
        arguments = {
            "template_id": str(row["template_id"]), "variant_id": str(row["variant_id"]),
            "visual_style": str(self.visual_style_combo.currentData()), "project_name": name,
            "quality_profile": str(self.quality_combo.currentData() or ""),
            "platform": str(self.platform_combo.currentData()),
        }
        task = _TemplateCreationTask(self.api, arguments)
        task.signals.finished.connect(self._creation_finished)
        self._creation_task = task
        QThreadPool.globalInstance().start(task)

    def _available_project_name(self, requested: str) -> str:
        resolver = getattr(self.api, "available_game_project_name", None)
        if callable(resolver):
            return str(resolver(requested))
        # Compatibility for lightweight third-party API adapters. New TC API
        # clients always use the authoritative database + filesystem preflight.
        base = str(requested or "StarterGame").strip() or "StarterGame"
        stems = {record.source_path.stem.casefold() for record in self.api.database.list_assets()}
        in_use = lambda candidate: any(
            candidate.casefold() == stem or f"_{candidate.casefold()}_" in f"_{stem}_"
            for stem in stems
        )
        if not in_use(base):
            return base
        numbered = re.match(r"^(.*?)(\d+)$", base)
        stem = numbered.group(1) if numbered and numbered.group(1) else base
        suffix = int(numbered.group(2)) + 1 if numbered and numbered.group(1) else 2
        while in_use(f"{stem}{suffix}"):
            suffix += 1
        return f"{stem}{suffix}"

    def _creation_finished(self, payload: object) -> None:
        result = dict(payload) if isinstance(payload, dict) else {}
        self.receipt = dict(result.get("receipt") or {}) or None
        error_type = str(result.get("error_type") or "")
        message = str(result.get("error") or "")
        self._creation_error = (error_type, message) if error_type or message else None
        self._creation_task = None
        self._set_busy(False)
        if self._creation_error is not None:
            error_type, message = self._creation_error
            if error_type == "FileExistsError":
                current_name = self.name_edit.text()
                availability = getattr(self.api, "game_project_name_availability", None)
                name_is_taken = True
                if callable(availability):
                    name_is_taken = not bool(dict(availability(current_name)).get("available"))
                if name_is_taken:
                    next_name = self._available_project_name(current_name)
                    self.name_edit.setText(next_name)
                    self.name_edit.selectAll()
                    self.name_edit.setFocus()
                    self.status_label.setText(
                        f"That name was taken while creating. Ready to create {next_name}."
                    )
                    return
                self.status_label.setText(
                    "A project resource conflicted; the selected name is still available."
                )
            if error_type != "FileExistsError":
                self.status_label.setText("Creation failed. Review the error before retrying.")
            QMessageBox.critical(self, "Starter game was not created", message)
            return
        if self.receipt is None:
            self.status_label.setText("No result received. Check project assets before retrying.")
            return
        if not self.receipt.get("ready_to_play"):
            self.status_label.setText("Readiness checks failed. Inspect the level before creating another copy.")
            issues = "\n".join(f"• {item['message']}" for item in (self.receipt.get("validation") or {}).get("issues") or ())
            QMessageBox.warning(self, "Starter game needs attention", issues or "Play-readiness checks did not pass.")
            return
        self.accept()

    def reject(self) -> None:
        if self._creation_task is not None:
            self.status_label.setText("Finishing the starter game safely…")
            return
        super().reject()


__all__ = ["GameTemplateDialog"]
