"""New-game starter dialog backed by the same public Python API as automation."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.authoring.presentation_profile_service import (
    VISUAL_STYLE_LABELS,
    available_visual_styles,
)


TEMPLATE_ROLE = Qt.UserRole + 1
VARIANT_ROLE = Qt.UserRole + 2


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
        self.setMinimumSize(760, 530)
        self.api = api or TCEditorAPI(project_root)
        self.receipt: dict[str, Any] | None = None
        self._creation_task: _TemplateCreationTask | None = None
        self._creation_error: tuple[str, str] | None = None
        self._catalog = self.api.available_game_templates()
        self._quality_profiles = self.api.available_game_quality_profiles()
        self._build_ui()
        self._populate_templates()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)
        title = QLabel("Start with a playable game")
        title.setStyleSheet("font-size:20px; font-weight:700; color:#eaf6ff;")
        root.addWidget(title)
        subtitle = QLabel(
            "Choose gameplay and presentation independently. The result is ordinary editable TC assets—no locked sample content."
        )
        subtitle.setWordWrap(True)
        subtitle.setStyleSheet("color:#9db5c5;")
        root.addWidget(subtitle)

        splitter = QSplitter(Qt.Horizontal, self)
        splitter.setChildrenCollapsible(False)
        self.template_list = QListWidget(splitter)
        self.template_list.setMinimumWidth(300)
        self.template_list.currentItemChanged.connect(self._update_preview)
        splitter.addWidget(self.template_list)

        detail = QFrame(splitter)
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(16, 12, 10, 12)
        self.template_title = QLabel("Select a template")
        self.template_title.setStyleSheet("font-size:16px; font-weight:700; color:#eaf6ff;")
        detail_layout.addWidget(self.template_title)
        self.template_description = QLabel("")
        self.template_description.setWordWrap(True)
        self.template_description.setStyleSheet("color:#adc1ce;")
        detail_layout.addWidget(self.template_description)
        self.template_facts = QLabel("")
        self.template_facts.setWordWrap(True)
        self.template_facts.setStyleSheet("color:#75d8ff;")
        detail_layout.addWidget(self.template_facts)

        form_host = QWidget(detail)
        form = QFormLayout(form_host)
        form.setContentsMargins(0, 12, 0, 0)
        self.name_edit = QLineEdit(self._available_project_name("StarterGame"), form_host)
        self.name_edit.setPlaceholderText("A unique asset prefix, such as AdventureGame")
        form.addRow("Name", self.name_edit)
        self.visual_style_combo = QComboBox(form_host)
        for style in available_visual_styles():
            self.visual_style_combo.addItem(VISUAL_STYLE_LABELS.get(style, style), style)
        default_style = self.visual_style_combo.findData("stylized_pbr")
        self.visual_style_combo.setCurrentIndex(max(0, default_style))
        form.addRow("Visual Style", self.visual_style_combo)
        self.quality_combo = QComboBox(form_host)
        self.quality_combo.addItem("Automatic for visual style (Recommended)", "")
        for profile in self._quality_profiles:
            label = f"{profile['display_name']} — {profile['output_width']} × {profile['output_height']}"
            self.quality_combo.addItem(label, profile["profile_id"])
            self.quality_combo.setItemData(
                self.quality_combo.count() - 1, str(profile["description"]), Qt.ToolTipRole,
            )
        form.addRow("Resolution / Quality", self.quality_combo)
        self.platform_combo = QComboBox(form_host)
        for label, value in (("Windows", "windows"), ("Linux", "linux"), ("macOS", "macos"), ("Web", "web"), ("Android", "android"), ("iOS", "ios")):
            self.platform_combo.addItem(label, value)
        form.addRow("First Build Target", self.platform_combo)
        detail_layout.addWidget(form_host)

        created = QLabel(
            "Creates: Default Level · Skinned TC Starter Mannequin V3 · Editable Skeleton + Smooth Skin Binding · "
            "IK + Control Rigs · Facial Shapes · Ragdoll · Character Material + Texture · Player Prefab · "
            "8-Way Locomotion + Transition Clips · Input Map · Physics Scene · "
            "Game Ruleset · Development Build Profile"
        )
        created.setWordWrap(True)
        created.setStyleSheet("color:#8fe3b1; padding:10px; background:#0d211b; border:1px solid #194432;")
        detail_layout.addWidget(created)
        readiness = QLabel(
            "Before finishing, Tech Connector checks the active camera, lighting, skinned character, player spawn and collision, movement, jumping, camera follow, animation states, controls, runtime compile, and packaged dependency closure."
        )
        readiness.setWordWrap(True)
        readiness.setStyleSheet("color:#90a6b5;")
        detail_layout.addWidget(readiness)
        detail_layout.addStretch(1)
        splitter.addWidget(detail)
        splitter.setSizes([310, 430])
        root.addWidget(splitter, 1)

        bottom = QHBoxLayout()
        self.status_label = QLabel("Ready")
        self.status_label.setStyleSheet("color:#8299aa;")
        bottom.addWidget(self.status_label, 1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel | QDialogButtonBox.Ok, self)
        self.create_button = self.buttons.button(QDialogButtonBox.Ok)
        self.create_button.setText("Create Playable Game")
        self.buttons.rejected.connect(self.reject)
        self.buttons.accepted.connect(self._create)
        bottom.addWidget(self.buttons)
        root.addLayout(bottom)

    def _populate_templates(self) -> None:
        for row in self._catalog:
            maturity = str(row.get("maturity") or "production")
            suffix = "  ·  Preview" if maturity != "production" else ""
            item = QListWidgetItem(f"{row['display_name']}{suffix}")
            item.setData(TEMPLATE_ROLE, row["template_id"])
            item.setData(VARIANT_ROLE, row["variant_id"])
            item.setToolTip(str(row.get("description") or ""))
            self.template_list.addItem(item)
        if self.template_list.count():
            self.template_list.setCurrentRow(0)

    def _selected_template(self) -> dict[str, Any] | None:
        item = self.template_list.currentItem()
        if item is None:
            return None
        template_id = str(item.data(TEMPLATE_ROLE) or "")
        variant_id = str(item.data(VARIANT_ROLE) or "")
        return next(
            (row for row in self._catalog if row["template_id"] == template_id and row["variant_id"] == variant_id),
            None,
        )

    def _update_preview(self, _current=None, _previous=None) -> None:
        row = self._selected_template()
        if row is None:
            self.create_button.setEnabled(False)
            return
        self.create_button.setEnabled(True)
        self.template_title.setText(str(row["display_name"]))
        self.template_description.setText(str(row["description"]))
        self.template_facts.setText(
            f"{row['dimensionality'].upper()}  ·  {str(row['camera_mode']).replace('_', ' ').title()} camera"
            f"  ·  {str(row['movement_mode']).replace('_', ' ').title()} movement"
        )
        default_style = self.visual_style_combo.findData(str(row.get("default_visual_style") or "stylized_pbr"))
        if default_style >= 0:
            self.visual_style_combo.setCurrentIndex(default_style)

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
        self.create_button.setEnabled(False)
        self.buttons.button(QDialogButtonBox.Cancel).setEnabled(False)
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
        self.create_button.setEnabled(True)
        self.buttons.button(QDialogButtonBox.Cancel).setEnabled(True)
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
                self.status_label.setText("Nothing was created; review the error and try again.")
            QMessageBox.critical(self, "Starter game was not created", message)
            return
        if self.receipt is None:
            self.status_label.setText("Starter game creation ended without a result. Nothing was changed.")
            return
        if not self.receipt.get("ready_to_play"):
            issues = "\n".join(f"• {item['message']}" for item in self.receipt["validation"].get("issues") or ())
            QMessageBox.warning(self, "Starter game needs attention", issues or "Play-readiness checks did not pass.")
            return
        self.accept()

    def reject(self) -> None:
        if self._creation_task is not None:
            self.status_label.setText("Finishing the starter game safely…")
            return
        super().reject()


__all__ = ["GameTemplateDialog"]
