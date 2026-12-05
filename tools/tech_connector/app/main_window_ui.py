"""Extracted MainWindow methods. Generated from the uploaded monolithic file."""


from __future__ import annotations

from __future__ import annotations

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from tech_connector.path_bootstrap import ensure_tools_root_on_path

ensure_tools_root_on_path(__file__)

from PySide6.QtCore import QRect, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QDesktopServices,
    QFont,
    QGuiApplication,
    QIcon,
    QPixmap,
    QTextCursor,
    QKeySequence,
    QShortcut,
)
from tech_connector.ui.pipeline_attribute_editor import PipelineAttributeEditor
from tech_connector.ui.pipeline_node_view import PipelineNodeView
from tech_connector.ui.growing_prompt_edit import GrowingPromptEdit
from tech_connector.ui.status_bar import format_status_card
from tech_connector.ui.status_panel import ClickableStatusCard
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QProgressDialog,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tech_connector.models.constants import (
    APP_DISPLAY_NAME,
    APP_SHORT_NAME,
    DEFAULT_CONFIGS,
    DEFAULT_MODEL,
    LOGO_PATH,
    PRIME_PROMPT,
    project_index_db_path,
)

from tech_connector.services.model_provider_service import (
    PROVIDER_ORDER,
    PROVIDERS,
    provider_for_model,
)
from tech_connector.services.ollama_service import (
    AI_MODELS,
    FALLBACK_CODE_MODEL,
    FALLBACK_GENERAL_MODEL,
    as_mcphost_model,
)

from tech_connector.services.settings_service import best_config
from tech_connector.services.native_project_build_service import source_location_from_output_line

from tech_connector.ui.chat_worker_dialogs import ChatLogBrowser
from tech_connector.ui.unreal_editor_dialogs import EditorDiffWidget
from tech_connector.ui.detachable_tabs import DetachableTabWidget
from tech_connector.ui.design_system import set_ui_role
from tech_connector.ui.icons import configure_button, icon
try:
    from tech_connector.editor.editor_widget import CodeEditor
except Exception:
    CodeEditor = None


class NavigableOutputEdit(QPlainTextEdit):
    """Output log that opens source locations embedded in diagnostic lines."""

    sourceLocationActivated = Signal(str, int, int)

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        cursor = self.cursorForPosition(event.position().toPoint())
        location = source_location_from_output_line(cursor.block().text())
        if location is not None:
            self.sourceLocationActivated.emit(*location)


class VoicePromptTranscriptionThread(QThread):
    """Run local or cloud speech recognition without blocking the UI."""

    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, source_path: str, settings: dict, parent=None):
        super().__init__(parent)
        self.source_path = str(source_path)
        self.settings = dict(settings or {})

    def run(self):
        try:
            from tech_connector.services.voice_prompt_service import transcribe_voice_prompt

            self.completed.emit(transcribe_voice_prompt(self.source_path, settings=self.settings).to_dict())
        except Exception as exc:
            self.failed.emit(str(exc))




class MainWindowUiMixin:
    def toggle_voice_prompt_recording(self):
        recorder = getattr(self, "_voice_prompt_recorder", None)
        try:
            if recorder is not None and recorder.recording:
                source = recorder.stop()
                self._voice_prompt_recorded_path = str(source)
                self._set_voice_prompt_recording_ui(False)
                self._begin_voice_prompt_transcription(source)
                return
            from tech_connector.ui.voice_prompt_recorder import VoicePromptRecorder

            recorder = VoicePromptRecorder(self)
            recorder.start()
            self._voice_prompt_recorder = recorder
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self.toggle_voice_prompt_recording)
            timer.start(15 * 60 * 1000)
            self._voice_prompt_recording_limit_timer = timer
            self._set_voice_prompt_recording_ui(True)
            if hasattr(self, "set_live_process"):
                self.set_live_process("Recording voice prompt — click Stop when finished")
        except Exception as exc:
            self._set_voice_prompt_recording_ui(False)
            QMessageBox.warning(self, "Voice input unavailable", str(exc))

    def _set_voice_prompt_recording_ui(self, recording: bool):
        if not recording:
            timer = getattr(self, "_voice_prompt_recording_limit_timer", None)
            if timer is not None:
                timer.stop()
                timer.deleteLater()
                self._voice_prompt_recording_limit_timer = None
        button = getattr(self, "voice_prompt_btn", None)
        if button is None:
            return
        button.setText("Stop" if recording else "Voice")
        button.setToolTip(
            "Stop recording and create an editable transcript"
            if recording else "Record a voice prompt; the transcript is previewed before sending"
        )
        button.setProperty("recording", bool(recording))
        button.style().unpolish(button)
        button.style().polish(button)

    def cancel_voice_prompt_recording(self):
        recorder = getattr(self, "_voice_prompt_recorder", None)
        if recorder is not None:
            recorder.cancel()
        self._set_voice_prompt_recording_ui(False)
        if hasattr(self, "set_live_process"):
            self.set_live_process("Voice recording cancelled")

    def transcribe_voice_prompt_file(self):
        from tech_connector.services.voice_prompt_service import SUPPORTED_AUDIO_EXTENSIONS

        patterns = " ".join(f"*{suffix}" for suffix in sorted(SUPPORTED_AUDIO_EXTENSIONS))
        source, _selected = QFileDialog.getOpenFileName(
            self, "Transcribe voice prompt", "", f"Audio files ({patterns});;All files (*)",
        )
        if source:
            self._voice_prompt_recorded_path = ""
            self._begin_voice_prompt_transcription(source)

    def _begin_voice_prompt_transcription(self, source_path):
        active = getattr(self, "_voice_prompt_transcription_thread", None)
        if active is not None and active.isRunning():
            QMessageBox.information(self, "Voice input", "A voice recording is already being transcribed.")
            return
        button = getattr(self, "voice_prompt_btn", None)
        if button is not None:
            button.setEnabled(False)
            button.setText("Listening…")
        if hasattr(self, "set_live_process"):
            self.set_live_process("Transcribing voice prompt")
        worker = VoicePromptTranscriptionThread(str(source_path), dict(getattr(self, "settings", {}) or {}), self)
        worker.completed.connect(self._voice_prompt_transcription_completed)
        worker.failed.connect(self._voice_prompt_transcription_failed)
        worker.finished.connect(lambda: self._finish_voice_prompt_transcription_worker(worker))
        self._voice_prompt_transcription_thread = worker
        worker.start()

    def _voice_prompt_transcription_completed(self, result):
        text = str(dict(result or {}).get("text") or "").strip()
        current = self.input.text() if hasattr(self, "input") else ""
        if text:
            separator = "" if not current or current[-1:].isspace() else " "
            self.input.setText(current + separator + text)
        self._pending_voice_prompt_metadata = {
            "backend": str(dict(result or {}).get("backend") or ""),
            "model": str(dict(result or {}).get("model") or ""),
            "duration_seconds": dict(result or {}).get("duration_seconds"),
        }
        self._set_voice_prompt_recording_ui(False)
        if hasattr(self, "set_live_process"):
            self.set_live_process("Voice transcript ready to review")
        self.update_unified_prompt_context_label()
        if hasattr(self, "input"):
            self.input.setFocus()

    def _voice_prompt_transcription_failed(self, message: str):
        self._set_voice_prompt_recording_ui(False)
        if hasattr(self, "set_live_process"):
            self.set_live_process("Voice transcription failed")
        QMessageBox.warning(self, "Could not transcribe voice", str(message or "Unknown transcription error"))

    def _finish_voice_prompt_transcription_worker(self, worker):
        button = getattr(self, "voice_prompt_btn", None)
        if button is not None:
            button.setEnabled(True)
            if button.text() == "Listening…":
                button.setText("Voice")
        recorded = str(getattr(self, "_voice_prompt_recorded_path", "") or "")
        if recorded:
            try:
                Path(recorded).unlink(missing_ok=True)
            except OSError:
                pass
            self._voice_prompt_recorded_path = ""
        worker.deleteLater()
        if getattr(self, "_voice_prompt_transcription_thread", None) is worker:
            self._voice_prompt_transcription_thread = None

    def _user_tool_local_context(self):
        context = {}
        try:
            from tech_connector.services.editor_action_context_service import (
                capture_editor_action_context,
                capture_editor_context_label,
            )

            editor_context = capture_editor_action_context(self)
            if editor_context:
                context.update(editor_context)
                if editor_context.get("path"):
                    context["current_file_path"] = str(editor_context["path"])
        except Exception:
            pass
        current_file = str(getattr(self, "current_file_path", "") or "")
        if not current_file:
            active_editor = getattr(self, "code_editor", None)
            current_file = str(getattr(active_editor, "file_path", "") or "")
        if current_file and not context.get("current_file_path"):
            context["current_file_path"] = current_file
        browser = getattr(self, "asset_browser", None)
        selected_ids = []
        if browser is not None and hasattr(browser, "_selected_asset_ids"):
            selected_ids = list(browser._selected_asset_ids())
        if selected_ids:
            context["native_asset_ids"] = selected_ids
        return context

    def _user_tool_remote_context(self):
        selected = self.command_router.unreal_scanner.build_selected_context(
            "user tools current selection"
        )
        context = {
            "unreal_asset_paths": list(selected.get("selected_assets") or []),
            "selected_actor_ids": list(selected.get("selected_actors") or []),
        }
        selection_context = selected.get("selection_context")
        if isinstance(selection_context, dict):
            for name in (
                "active_graph_name", "graph_name", "ordered_selected_nodes",
                "selected_node_ids", "ordered_selected_pins", "selected_pin_ids",
            ):
                if selection_context.get(name) not in (None, "", []):
                    context[name] = selection_context[name]
        return context

    def _execute_unreal_user_tool(self, operation_key, arguments):
        return self.command_router.execute_unreal_operation(operation_key, dict(arguments))

    def _execute_native_user_tool(self, operation_key, arguments):
        from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
        from tech_connector.game_engine.integration.native_editor_operation_service import (
            execute_native_editor_operation,
        )

        project_root = str(self.settings.get("active_project") or "").strip()
        if not project_root:
            roots = list(self.project_roots())
            project_root = str(roots[0]) if roots else ""
        if not project_root:
            raise ValueError("Set an active project before running a native editor tool.")
        database = AssetDatabase(Path(project_root) / ".tech_connector" / "assets.sqlite3")
        return execute_native_editor_operation(
            project_root,
            database,
            operation_key,
            dict(arguments),
        )

    def open_user_tools_workspace_tab(self):
        if hasattr(self, "workspace_tabs") and hasattr(self.workspace_tabs, "set_tab_visible"):
            self.workspace_tabs.set_tab_visible("User Tools", True)
        for container in (
            getattr(self, "workspace_tabs", None),
            getattr(self, "workspace_anchor_tabs", None),
        ):
            if container is None:
                continue
            for index in range(container.count()):
                if container.tabText(index) == "User Tools":
                    container.setCurrentIndex(index)
                    return

    def open_project_intelligence_workspace_tab(self):
        self._show_workspace_tab(
            "Project Intelligence",
            "_project_intelligence_workspace_tab",
            self._build_project_intelligence_workspace_tab,
        )

    def _build_project_intelligence_workspace_tab(self):
        from tech_connector.ui.project_intelligence_panel import ProjectIntelligencePanel

        return ProjectIntelligencePanel(self._project_intelligence_dashboard, self)

    def _project_intelligence_dashboard(self, request: str = ""):
        """Capture cached UI context only; live host checks remain user-controlled."""

        from dataclasses import asdict

        from tech_connector import api as public_api
        from tech_connector.services.app_context_service import (
            window_app_context,
            window_application_selection,
        )
        from tech_connector.services.editor_action_context_service import capture_editor_action_context

        root = Path(str(self.active_project_root_path())).expanduser().resolve()
        editor = capture_editor_action_context(
            self,
            max_buffer_chars=12_000,
            include_runtime_output=False,
        )
        app = window_app_context(self, request)
        application = asdict(app) if app is not None else {}
        selection = window_application_selection(self, app)
        context = public_api.build_project_context_snapshot(
            root,
            editor=editor,
            application=application,
            selection=selection,
        )
        operations = []
        if request:
            try:
                operations = [
                    str(row.get("id") or row.get("name") or row.get("operation") or "")
                    for row in public_api.search_capabilities(
                        request,
                        limit=16,
                        project_root=root,
                    )
                ]
            except Exception:
                operations = []
        health_findings = []
        try:
            maintenance = public_api.maintenance_status()
            for incident in maintenance.get("recent_incidents") or []:
                if str(incident.get("status") or "open") != "open":
                    continue
                incident_context = dict(incident.get("context") or {})
                health_findings.append(
                    {
                        "root_cause": str(
                            incident.get("fingerprint")
                            or incident.get("error_type")
                            or incident.get("message")
                        ),
                        "message": str(incident.get("message") or ""),
                        "impact": str(incident_context.get("impact") or incident.get("message") or ""),
                        "repair": "Open Self Repair diagnostics to inspect a verified repair path.",
                        "severity": str(incident_context.get("severity") or "warning"),
                        "approval_required": True,
                        "rollback": "Use the repair checkpoint and validation receipt.",
                        "incident_id": str(incident.get("incident_id") or ""),
                    }
                )
        except Exception:
            health_findings = []
        connected_hosts = [str(app.id)] if app is not None and selection else []
        return public_api.project_intelligence_dashboard(
            root,
            request=request,
            context=context,
            health_findings=health_findings,
            registered_operations=[item for item in operations if item],
            connected_hosts=connected_hosts,
        )

    def toggle_project_setup_section(self):
        setup = getattr(self, "project_setup_widget", None)
        button = getattr(self, "project_setup_toggle_btn", None)
        if setup is None:
            return
        visible = setup.isHidden()
        setup.setVisible(visible)
        if button is not None:
            button.setText("Setup -" if visible else "Setup +")

    def build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        self.top_section_widget = QWidget()
        self.top_section_widget.setObjectName("appHeader")
        top_layout = QVBoxLayout(self.top_section_widget)
        top_layout.setContentsMargins(6, 4, 6, 5)

        header = QHBoxLayout()
        if LOGO_PATH.exists():
            logo = QLabel()
            logo.setPixmap(
                QPixmap(str(LOGO_PATH)).scaled(
                    44, 44, Qt.KeepAspectRatio, Qt.SmoothTransformation
                )
            )
            logo.setStyleSheet("margin-right: 6px; padding: 0;")
            header.addWidget(logo)

        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        title = QLabel(APP_DISPLAY_NAME)
        set_ui_role(title, "title")
        title_col.addWidget(title)
        subtitle = QLabel(
            "Build, connect, and automate across DCCs and game engines"
        )
        set_ui_role(subtitle, "muted")
        title_col.addWidget(subtitle)
        header.addLayout(title_col)

        self.status = QLabel("Stopped")
        set_ui_role(self.status, "status")
        self.status.setProperty("statusState", "idle")
        self.status.setMinimumWidth(82)
        self.status.setAlignment(Qt.AlignCenter)
        self.status.setToolTip(f"Current {APP_SHORT_NAME} application state. Detailed routing, model, knowledge, DCC, and VCS status is shown in the bottom status panel.")

        self.menu_bar_controls_widget = QWidget()
        self.menu_bar_controls_widget.setObjectName("MenuBarControls")
        self.menu_bar_controls_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.menu_bar_controls_widget.setMaximumHeight(32)

        controls = QHBoxLayout(self.menu_bar_controls_widget)
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(8)

        source_label = QLabel("Source:")
        set_ui_role(source_label, "muted")
        source_label.setFixedWidth(56)
        source_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        controls.addWidget(source_label)
        self.model_source_mode_box = QComboBox()
        self.model_source_mode_box.addItem(
            "Cloud locked / local if unset", "auto_with_local_fallback"
        )
        self.model_source_mode_box.addItem("Always local", "local_only")
        source_mode = self.settings.get("model_source_mode", "auto_with_local_fallback")
        idx = self.model_source_mode_box.findData(source_mode)
        if idx >= 0:
            self.model_source_mode_box.setCurrentIndex(idx)
        self.model_source_mode_box.setToolTip(
            "Uses one configured cloud provider and model for the complete prompt run. "
            "If no cloud credential is configured when the run starts, it uses local Ollama."
        )
        self.model_source_mode_box.currentIndexChanged.connect(
            self.on_model_source_mode_changed
        )
        self.model_source_mode_box.setFixedWidth(180)
        controls.addWidget(self.model_source_mode_box)

        selected_model = self.settings.get("model", DEFAULT_MODEL)

        provider_label = QLabel("Provider:")
        set_ui_role(provider_label, "muted")
        provider_label.setFixedWidth(58)
        provider_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        controls.addWidget(provider_label)
        self.model_provider_box = QComboBox()
        for provider_id in PROVIDER_ORDER:
            self.model_provider_box.addItem(PROVIDERS[provider_id].display_name, provider_id)
        provider_index = self.model_provider_box.findData(
            provider_for_model(selected_model)
        )
        if provider_index >= 0:
            self.model_provider_box.setCurrentIndex(provider_index)
        self.model_provider_box.setToolTip(
            "Choose Local, OpenAI, X, Google, or Anthropic. "
            "The model list only shows models from this provider."
        )
        self.model_provider_box.setFixedWidth(112)
        controls.addWidget(self.model_provider_box)

        model_label = QLabel("Model:")
        set_ui_role(model_label, "muted")
        model_label.setFixedWidth(52)
        model_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        controls.addWidget(model_label)
        self.model_box = QComboBox()
        self.model_box.setEditable(False)

        self._seen_models = set()
        self._installed_ollama_models = []
        self._local_model_options = [
            ("Planning", as_mcphost_model(AI_MODELS["plan"])),
            ("Code 7B", as_mcphost_model(AI_MODELS["code"])),
            ("DCC", as_mcphost_model(AI_MODELS["dcc"])),
            ("Qwen 3.5 4B local", "ollama:qwen3.5:4b"),
            ("Fallback Gen", as_mcphost_model(FALLBACK_GENERAL_MODEL)),
            ("Fallback Code", as_mcphost_model(FALLBACK_CODE_MODEL)),
            ("Default", DEFAULT_MODEL),
        ]
        self.refresh_model_options_for_provider(
            self.model_provider_box.currentData(),
            selected_model=selected_model,
        )

        # Dynamic Ollama Installed Models - Non-blocking
        self.dynamic_models_loaded.connect(self._on_dynamic_models_loaded)
        self.provider_models_loaded.connect(self._on_provider_models_loaded)
        import threading

        def load_models():
            try:
                from tech_connector.services.ollama_service import installed_ollama_models

                self.dynamic_models_loaded.emit(installed_ollama_models())
            except Exception:
                pass

        def start_model_discovery():
            threading.Thread(target=load_models, daemon=True).start()

        QTimer.singleShot(5500, start_model_discovery)

        for i in range(self.model_box.count()):
            if self.model_box.itemData(i) == selected_model:
                self.model_box.setCurrentIndex(i)
                break
        self.model_box.currentIndexChanged.connect(self.on_model_changed)
        self.model_provider_box.currentIndexChanged.connect(
            self.on_model_provider_changed
        )
        self.model_box.setMinimumWidth(260)
        self.model_box.setMaximumWidth(480)
        controls.addWidget(self.model_box, 1)
        controls.addStretch(1)
        controls.addWidget(self.status)

        settings_btn = QPushButton()
        configure_button(
            settings_btn,
            "settings",
            tooltip="Settings — models, safety, knowledge, integrations, and pipelines",
            role="quiet",
            icon_only=True,
        )
        settings_btn.clicked.connect(self.show_settings_dialog)
        controls.addWidget(settings_btn)
        header.addWidget(self.menu_bar_controls_widget, 1)
        top_layout.addLayout(header)

        self.show_reasoning_summary_checkbox = QCheckBox("Show reasoning summary")
        self.show_reasoning_summary_checkbox.setChecked(
            bool(self.settings.get("show_reasoning_summary", True))
        )
        self.show_reasoning_summary_checkbox.setToolTip(
            "Shows safe route/context summaries before answers. This does not expose hidden chain-of-thought."
        )
        self.show_reasoning_summary_checkbox.stateChanged.connect(
            self.on_show_reasoning_summary_changed
        )
        self.show_reasoning_summary_checkbox.setVisible(False)
        # Settings-only: kept alive for state/signal compatibility, hidden from the main toolbar.
        controls.addWidget(self.show_reasoning_summary_checkbox)


        self.active_model_label = QLabel("")
        self.active_model_label.setWordWrap(True)
        self.active_model_label.setStyleSheet(
            "color: #b9dcff; background-color: #000711; border: 1px solid #1e9bff; padding: 5px;"
        )
        # Moved to the bottom status panel so the header stays focused on branding, source, model, state, and settings.
        self.update_active_response_model_label()

        self.model_requirement_label = QLabel("")
        self.model_requirement_label.setWordWrap(True)
        self.update_model_requirement_label()

        self.use_fallback_models_checkbox = QCheckBox("Use fallback models")
        self.use_fallback_models_checkbox.setChecked(
            bool(self.settings.get("use_fallback_models", False))
        )
        self.use_fallback_models_checkbox.setToolTip(
            "Routes plan/docs and code/DCC to configured fallback models. "
            "Changing this restarts routed MCPHost sessions."
        )
        self.use_fallback_models_checkbox.stateChanged.connect(
            self.on_fallback_models_changed
        )
        self.mcphost_manager.set_use_fallback_models(
            self.use_fallback_models_checkbox.isChecked()
        )
        self.use_fallback_models_checkbox.setVisible(False)
        # Settings-only: routed model fallback is configured from Settings/AI menus.
        controls.addWidget(self.use_fallback_models_checkbox)

        self.live_sources_checkbox = QCheckBox("Web/GitHub")
        self.live_sources_checkbox.setChecked(
            bool(self.settings.get("enable_live_sources", False))
        )
        self.live_sources_checkbox.setToolTip(
            "When enabled, normal chat prompts may use live web/GitHub sources. "
            "When disabled, prompts stay local-only."
        )
        self.live_sources_checkbox.stateChanged.connect(self.on_live_sources_changed)
        self.live_sources_checkbox.setVisible(False)
        # Settings-only: live source policy is configured from Settings/AI menus.
        controls.addWidget(self.live_sources_checkbox)

        self.unreal_cpp_bridge_checkbox = QCheckBox("UE C++")
        self.unreal_cpp_bridge_checkbox.setChecked(self.unreal_cpp_bridge_enabled())
        self.unreal_cpp_bridge_checkbox.setToolTip(
            "Allow Unreal planning to recommend reflected C++ plugin bridge functions when Python/editor APIs are incomplete. "
            "Leave off for Blueprint-only projects."
        )
        self.unreal_cpp_bridge_checkbox.stateChanged.connect(
            self.on_unreal_cpp_bridge_changed
        )
        self.unreal_cpp_bridge_checkbox.setVisible(False)
        # Settings-only: Unreal C++ bridge is configured from Settings → Source & Runtime / DCC.
        controls.addWidget(self.unreal_cpp_bridge_checkbox)

        self.config_label = QLabel("Config:")
        self.config_label.setVisible(False)
        controls.addWidget(self.config_label)
        self.config_box = QComboBox()
        self.config_box.setEditable(True)
        self.config_box.setVisible(False)
        self.config_box.setToolTip("MCPHost config. Change this from Settings → Source & Runtime.")
        default_config = self.settings.get("config") or best_config()
        for c in [default_config] + DEFAULT_CONFIGS:
            if self.config_box.findText(c) < 0:
                self.config_box.addItem(c)
        # Settings-only: keep the widget for compatibility with settings/startup code, but do not show it in the main toolbar.
        controls.addWidget(self.config_box, 2)

        setup_btn = QPushButton("Project Dirs")
        setup_btn.setToolTip("Project directories. Also available in the left Project Tools panel and Project menu.")
        setup_btn.clicked.connect(self.show_first_run)
        setup_btn.setVisible(False)
        controls.addWidget(setup_btn)

        self.use_pty_checkbox = QCheckBox("Use PTY")
        self.use_pty_checkbox.setChecked(os.name == "nt")
        self.use_pty_checkbox.setToolTip(
            "Required on Windows for MCPHost 0.34 terminal input and output."
        )
        self.use_pty_checkbox.setVisible(False)
        # Advanced runtime setting. Configure through Tools/Settings.
        controls.addWidget(self.use_pty_checkbox)

        install_btn = QPushButton("Install Components")
        install_btn.setToolTip("Install/update local components. Also available in Tools → Tech Connector.")
        install_btn.clicked.connect(self.install_components)
        install_btn.setVisible(False)
        controls.addWidget(install_btn)

        index_btn = QPushButton("Quick Index")
        index_btn.setToolTip("Refresh only stale/new project files. Use a full rebuild only as a last-resort repair.")
        index_btn.setToolTip("Build the knowledge index. Also available in the left Project Tools panel and Knowledge menu.")
        index_btn.clicked.connect(self.build_index)
        index_btn.setVisible(False)
        controls.addWidget(index_btn)

        daemon_row = QHBoxLayout()
        self.daemon_toggle_btn = QPushButton("Start Unreal Indexer")
        self.daemon_toggle_btn.setToolTip("Start or stop Unreal Indexer. Use Tools → Connected Applications → Unreal Engine.")
        self.daemon_toggle_btn.clicked.connect(self.toggle_unreal_daemon)
        self.daemon_toggle_btn.setVisible(False)
        daemon_row.addWidget(self.daemon_toggle_btn, 1)

        self.daemon_scan_btn = QPushButton("Scan Project")
        self.daemon_scan_btn.setToolTip("Scan the Unreal project. Use Tools → Connected Applications → Unreal Engine.")
        self.daemon_scan_btn.clicked.connect(self.trigger_daemon_scan)
        self.daemon_scan_btn.setEnabled(False)
        self.daemon_scan_btn.setVisible(False)
        daemon_row.addWidget(self.daemon_scan_btn)

        self.unreal_docs_btn = QPushButton("Index Docs")
        self.unreal_docs_btn.clicked.connect(self.refresh_unreal_docs_cache)
        self.unreal_docs_btn.setEnabled(False)
        self.unreal_docs_btn.setVisible(False)
        self.unreal_docs_btn.setToolTip(
            "Cache Unreal Python API docs and build fast API symbol lookup. Use Tools → Connected Applications → Unreal Engine."
        )
        daemon_row.addWidget(self.unreal_docs_btn)
        controls.addLayout(daemon_row)

        status_cards = QHBoxLayout()
        status_cards.setContentsMargins(0, 0, 0, 0)
        status_cards.setSpacing(4)
        self.status_cards = {}
        for key, label in [
            ("ollama", "Ollama"),
            ("mcphost", "MCPHost"),
            ("knowledge", "Knowledge"),
            ("vcs", "VCS"),
            ("maya", "Maya"),
            ("unreal", "Unreal"),
            ("blender", "Blender"),
            ("houdini", "Houdini"),
            ("substance_painter", "Substance"),
            ("motionbuilder", "MotionBuilder"),
            ("unity", "Unity"),
            ("slack", "Slack"),
            ("discord", "Discord"),
            ("github", "GitHub"),
            ("git", "Git"),
            ("perforce", "Perforce"),
            ("gmail", "Gmail"),
            ("integrations", "Integrations"),
        ]:
            card_text, card_style = format_status_card(key, "unknown", "Not checked")
            card = ClickableStatusCard(key, label, self)
            card.setText(card_text)
            card.setTextFormat(Qt.RichText)
            card.setMinimumWidth(54)
            card.setMaximumWidth(118)
            card.setStyleSheet(card_style)
            card.setToolTip(label)
            status_cards.addWidget(card)
            self.status_cards[key] = card
        status_cards.addStretch(1)
        self.status_cards_scroll = QScrollArea()
        self.status_cards_scroll.setWidgetResizable(True)
        self.status_cards_scroll.setMaximumHeight(28)
        self.status_cards_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.status_cards_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.status_cards_scroll.setFrameShape(QFrame.NoFrame)
        self.status_cards_scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QScrollBar:horizontal { background: #00040a; height: 8px; }"
            "QScrollBar::handle:horizontal { background: #1e9bff; border-radius: 4px; min-width: 24px; }"
        )
        self.status_cards_container = QWidget()
        self.status_cards_container.setLayout(status_cards)
        self.status_cards_scroll.setWidget(self.status_cards_container)
        # Moved to the bottom status panel.

        index_row = QHBoxLayout()
        index_row.setContentsMargins(0, 0, 0, 0)
        index_row.setSpacing(6)
        self.index_status = QLabel(
            "Index: " + ("ready" if project_index_db_path().exists() else "missing")
        )
        index_row.addWidget(self.index_status)
        self.index_progress = QProgressBar()
        self.index_progress.setRange(0, 1)
        self.index_progress.setValue(0)
        self.index_progress.setMaximumHeight(18)
        self.index_progress.setTextVisible(True)
        self.index_progress.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        index_row.addWidget(self.index_progress, 1)
        # Moved to the bottom status panel.

        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        top_layout.addWidget(line)

        root.addWidget(self.top_section_widget)

        self.project_restore_btn = QPushButton("Project")
        self.project_restore_btn.setToolTip("Restore the hidden Project panel")
        self.project_restore_btn.setMaximumWidth(64)
        self.project_restore_btn.setMinimumWidth(54)
        configure_button(self.project_restore_btn, "panel_left", text="Project", role="quiet")
        self.project_restore_btn.clicked.connect(self.toggle_project_panel)
        self.project_restore_btn.setVisible(False)

        self.bottom_controls_restore_btn = QPushButton("Show panel")
        self.bottom_controls_restore_btn.setToolTip("Show the hidden Chat and System Status panel")
        self.bottom_controls_restore_btn.setMaximumWidth(110)
        self.bottom_controls_restore_btn.setMinimumWidth(90)
        configure_button(
            self.bottom_controls_restore_btn,
            "chevron_up",
            text="Show panel",
            role="quiet",
        )
        self.bottom_controls_restore_btn.clicked.connect(self.toggle_bottom_controls_panel)

        self.main_splitter = QSplitter(Qt.Horizontal)
        self.main_splitter.setChildrenCollapsible(False)
        self.main_splitter.setHandleWidth(10)

        left = QWidget()
        left.setObjectName("projectSidebar")
        left.setMinimumWidth(220)
        left.setMaximumWidth(900)
        left.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        left_layout = QVBoxLayout(left)

        project_header = QHBoxLayout()
        project_title = QLabel("Project")
        set_ui_role(project_title, "sectionTitle")
        project_header.addWidget(project_title, 1)
        self.toggle_project_btn = QPushButton("Hide")
        configure_button(
            self.toggle_project_btn,
            "panel_left",
            text="Hide",
            tooltip="Hide the project sidebar",
            role="quiet",
        )
        self.toggle_project_btn.clicked.connect(self.toggle_project_panel)
        project_header.addWidget(self.toggle_project_btn)
        left_layout.addLayout(project_header)

        if LOGO_PATH.exists():
            sidebar_logo = QLabel()
            sidebar_logo.setObjectName("projectSidebarLogo")
            sidebar_logo.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            source_logo = QPixmap(str(LOGO_PATH))
            logo_crop = source_logo.copy(
                QRect(
                    70,
                    220,
                    max(1, source_logo.width() - 140),
                    min(590, max(1, source_logo.height() - 220)),
                )
            )
            sidebar_logo.setPixmap(
                logo_crop.scaled(
                    220,
                    72,
                    Qt.KeepAspectRatio,
                    Qt.SmoothTransformation,
                )
            )
            sidebar_logo.setMinimumHeight(64)
            sidebar_logo.setMaximumHeight(78)
            sidebar_logo.setStyleSheet(
                "QLabel1projectSidebarLogo { "
                "background-color: #000102; "
                "border: 0px; "
                "padding: 6px 0px 4px 0px; "
                "}"
            )
            left_layout.addWidget(sidebar_logo)

        self.project_setup_widget = QWidget()
        project_setup_layout = QVBoxLayout(self.project_setup_widget)
        project_setup_layout.setContentsMargins(0, 0, 0, 0)
        project_setup_layout.setSpacing(6)

        self.project_root_label = QLabel("No active project")
        self.project_root_label.setStyleSheet("color: #bdbdbd;")
        self.project_root_label.setWordWrap(True)
        project_setup_layout.addWidget(self.project_root_label)

        self.project_directories_label = QLabel("Game: TCGame  |  Art: ArtSource")
        self.project_directories_label.setStyleSheet("color: #7f9bb3; font-size: 10px;")
        self.project_directories_label.setWordWrap(True)
        project_setup_layout.addWidget(self.project_directories_label)

        self.project_scope_label = QLabel("1 indexed folder • tools/ included")
        self.project_scope_label.setStyleSheet("color: #89a6bd; font-size: 10px;")
        self.project_scope_label.setWordWrap(True)
        project_setup_layout.addWidget(self.project_scope_label)

        project_actions = QHBoxLayout()
        load_project_btn = QPushButton("Set Primary")
        load_project_btn.clicked.connect(self.load_project)
        load_project_btn.setToolTip("Choose the primary project used for saves, builds, and relative paths.")
        project_actions.addWidget(load_project_btn)
        add_project_folder_btn = QPushButton("+ Add Folder")
        add_project_folder_btn.clicked.connect(self.add_project_folder)
        add_project_folder_btn.setToolTip("Add another folder or drive to project search and AI context.")
        project_actions.addWidget(add_project_folder_btn)
        project_setup_layout.addLayout(project_actions)

        project_scope_actions = QHBoxLayout()
        update_project_btn = QPushButton("Refresh")
        update_project_btn.clicked.connect(self.refresh_project_tree_fast)
        project_scope_actions.addWidget(update_project_btn)
        remove_project_folder_btn = QPushButton("Remove Folder")
        remove_project_folder_btn.clicked.connect(self.remove_project_folder)
        remove_project_folder_btn.setToolTip("Remove a secondary folder from this project. Files are not deleted.")
        project_scope_actions.addWidget(remove_project_folder_btn)
        project_setup_layout.addLayout(project_scope_actions)

        self.recent_project_box = QComboBox()
        self.recent_project_box.setToolTip("Recent projects")
        self.recent_project_box.activated.connect(self.load_recent_project)
        project_setup_layout.addWidget(self.recent_project_box)
        self.update_project_header()
        self.refresh_recent_projects()

        left_layout.addWidget(self.project_setup_widget)

        sidebar_scroll = QScrollArea()
        sidebar_scroll.setObjectName("projectSidebarScroll")
        sidebar_scroll.setWidgetResizable(True)
        sidebar_scroll.setFrameShape(QFrame.NoFrame)
        sidebar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sidebar_scroll.setStyleSheet(
            "QScrollArea1projectSidebarScroll { background: transparent; border: 0px; }"
        )
        sidebar_body = QWidget()
        sidebar_body_layout = QVBoxLayout(sidebar_body)
        sidebar_body_layout.setContentsMargins(0, 0, 0, 0)
        sidebar_body_layout.setSpacing(6)
        sidebar_scroll.setWidget(sidebar_body)
        left_layout.addWidget(sidebar_scroll, 1)

        self.project_filter = QLineEdit()
        self.project_filter.setPlaceholderText("Filter project tree...")
        self.project_filter_timer = QTimer(self)
        self.project_filter_timer.setSingleShot(True)
        self.project_filter_timer.setInterval(120)
        self.project_filter_timer.timeout.connect(
            lambda: self.filter_project_tree(self.project_filter.text())
        )
        self.project_filter.textChanged.connect(lambda *_args: self.schedule_project_tree_filter())
        sidebar_body_layout.addWidget(self.project_filter)

        self.recent_file_box = QComboBox()
        self.recent_file_box.setToolTip("Recent files")
        self.recent_file_box.activated.connect(self.open_recent_file_from_dropdown)
        sidebar_body_layout.addWidget(self.recent_file_box)

        self.project_tree = QTreeWidget()
        self.project_tree.setHeaderLabels(["File", "Path"])
        self.project_tree.setHeaderHidden(True)
        self.project_tree.setColumnHidden(1, True)
        self.project_tree.itemDoubleClicked.connect(self.open_tree_file)
        self.project_tree.itemExpanded.connect(self.on_project_tree_expanded)
        self.project_tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.project_tree.customContextMenuRequested.connect(
            self.show_project_tree_context_menu
        )
        self.project_tree.currentItemChanged.connect(
            self.on_project_tree_selection_changed
        )

        self.project_path_edit = QLineEdit()
        self.project_path_edit.setPlaceholderText("Selected file path...")
        self.project_path_edit.setStyleSheet(
            "QLineEdit { background: #0b0f14; border: 1px solid #1e9bff; color: #d7dde5; }"
        )
        self.project_path_edit.returnPressed.connect(self.on_project_path_submitted)
        sidebar_body_layout.addWidget(self.project_path_edit)
        self.project_tree.setMinimumHeight(300)
        self.project_tree.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        sidebar_body_layout.addWidget(self.project_tree)

        self.chat_history_label = QLabel("Conversations")
        set_ui_role(self.chat_history_label, "sectionTitle")
        self.chat_history_search = QLineEdit()
        self.chat_history_search.setPlaceholderText("Search conversations...")
        self.chat_history_search.setClearButtonEnabled(True)
        self.chat_history_search.setToolTip(
            "Search saved conversations by title, preview, model route, or filename"
        )
        self.chat_history_search.textChanged.connect(
            lambda _text: self.refresh_history()
        )
        self.history = QListWidget()
        self.history.itemClicked.connect(self.load_history_item)
        self.history.setContextMenuPolicy(Qt.CustomContextMenu)
        self.history.customContextMenuRequested.connect(self.show_history_context_menu)
        self.history.setMinimumHeight(150)
        self.history.setWordWrap(True)
        self.history.setSpacing(2)
        self.history.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.history.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.history.setStyleSheet(
            "QListWidget { background: #080d14; border: 0; outline: 0; }"
            "QListWidget::item { color: #d8e1ec; border-radius: 7px; "
            "padding: 7px 8px; margin: 1px 0; }"
            "QListWidget::item:hover { background: #111b27; }"
            "QListWidget::item:selected { background: #12324a; color: #ffffff; "
            "border-left: 3px solid #5bd000; }"
            "QListWidget::item:disabled { color: #6f849b; background: transparent; "
            "padding: 10px 6px 4px 6px; font-weight: 700; }"
        )

        hrow = QHBoxLayout()
        self.save_chat_btn = QPushButton("Save current")
        configure_button(
            self.save_chat_btn,
            "save",
            text="Save current",
            tooltip="Save the current conversation locally",
            role="quiet",
        )
        self.save_chat_btn.clicked.connect(self.save_history)
        hrow.addWidget(self.save_chat_btn)
        self.new_chat_btn = QPushButton("New chat")
        configure_button(
            self.new_chat_btn,
            "plus",
            text="New chat",
            tooltip="Save the current conversation and start a new one",
            role="primary",
        )
        self.new_chat_btn.clicked.connect(self.new_chat)
        hrow.addWidget(self.new_chat_btn)

        self.code_snippets_label = QLabel("Code Snippets")
        self.code_list = QListWidget()
        self.code_list.itemDoubleClicked.connect(self.open_selected_snippet_in_editor)
        self.code_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.code_list.customContextMenuRequested.connect(
            self.show_snippets_context_menu
        )
        self.code_list.setMinimumHeight(240)
        self.code_list.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        open_snippet_btn = QPushButton("Open in Editor")
        open_snippet_btn.clicked.connect(self.open_selected_snippet_in_editor)

        self.left_panel = left
        self.main_splitter.addWidget(left)

        main = QWidget()
        main.setMinimumWidth(600)
        main.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        main_layout = QVBoxLayout(main)

        self.workspace_tabs = DetachableTabWidget(self, tab_type="feature")
        self.workspace_tabs.set_tab_close_handler(self.close_workspace_tab)
        self.workspace_tabs.setTabsClosable(True)
        self.main_fullscreen_btn = QPushButton("Full Screen")
        configure_button(self.main_fullscreen_btn, "maximize", text="Focus", role="quiet")
        self.main_fullscreen_btn.setCheckable(True)
        self.main_fullscreen_btn.setToolTip("Focus the current tab by hiding surrounding panels. Detached tabs use real fullscreen.")
        self.main_fullscreen_btn.clicked.connect(self.toggle_main_window_fullscreen)
        self.workspace_tabs.setCornerWidget(self.project_restore_btn, Qt.TopLeftCorner)
        self.workspace_tabs.setCornerWidget(self.main_fullscreen_btn, Qt.TopRightCorner)
        # DetachableTabWidget translates currentChanged into tabActivated and
        # also forwards activations from anchored/detached containers.  Wiring
        # both signals runs every workspace activation twice, including the
        # deferred pipeline-library and persistence work.
        self.workspace_tabs.tabActivated.connect(self.on_workspace_tab_activated)
        self.workspace_tabs.tabVisibilityChanged.connect(lambda *_args: self.schedule_unified_prompt_context_label_update())
        self.workspace_tabs.tabDetachedChanged.connect(lambda *_args: self.schedule_unified_prompt_context_label_update())
        self.workspace_tabs.tabVisibilityChanged.connect(lambda *_args: self.schedule_window_state_save())
        self.workspace_tabs.tabDetachedChanged.connect(lambda *_args: self.schedule_window_state_save())
        self.workspace_tabs.containerEmptied.connect(lambda _container: self._update_workspace_anchor_visibility())

        self.workspace_anchor_tabs = DetachableTabWidget(
            self,
            tab_type="feature",
            root_container=self.workspace_tabs,
        )
        self.workspace_anchor_tabs.set_tab_close_handler(self.close_workspace_tab)
        self.workspace_anchor_tabs.setTabsClosable(True)
        self.workspace_anchor_tabs.setToolTip("Anchored feature tabs. Drag compatible feature tabs here or use Window > Anchor Current Tab Right.")
        self.workspace_anchor_tabs.tabActivated.connect(self.on_workspace_tab_activated)
        self.workspace_anchor_tabs.tabActivated.connect(lambda *_args: self.schedule_window_state_save())
        self.workspace_anchor_tabs.tabVisibilityChanged.connect(lambda *_args: self.schedule_window_state_save())
        self.workspace_anchor_tabs.tabDetachedChanged.connect(lambda *_args: self.schedule_window_state_save())
        self.workspace_anchor_tabs.containerEmptied.connect(lambda _container: self._update_workspace_anchor_visibility())
        self.workspace_anchor_close_btn = QPushButton("Close")
        self.workspace_anchor_close_btn.setToolTip("Move anchored tabs back to the main feature tab container")
        self.workspace_anchor_close_btn.setMaximumWidth(58)
        configure_button(self.workspace_anchor_close_btn, "close", text="Close", role="quiet")
        self.workspace_anchor_close_btn.clicked.connect(self.close_workspace_anchor)
        self.workspace_anchor_tabs.setCornerWidget(self.workspace_anchor_close_btn, Qt.TopRightCorner)
        self.workspace_anchor_tabs.setVisible(False)

        chat_tab = QWidget()
        chat_layout = QVBoxLayout(chat_tab)

        chat_top = QHBoxLayout()
        chat_title = QLabel("Chat")
        set_ui_role(chat_title, "sectionTitle")
        chat_top.addWidget(chat_title, 1)

        self.chat_prev_response_btn = QPushButton("Up")
        self.chat_prev_response_btn.setToolTip("Jump to the previous assistant response")
        configure_button(self.chat_prev_response_btn, "chevron_up", text="Previous", role="quiet")
        self.chat_prev_response_btn.clicked.connect(lambda: self.navigate_chat_response(-1))
        chat_top.addWidget(self.chat_prev_response_btn)

        self.chat_next_response_btn = QPushButton("Down")
        self.chat_next_response_btn.setToolTip("Jump to the next assistant response")
        configure_button(self.chat_next_response_btn, "chevron_down", text="Next", role="quiet")
        self.chat_next_response_btn.clicked.connect(lambda: self.navigate_chat_response(1))
        chat_top.addWidget(self.chat_next_response_btn)

        self.copy_response_header_btn = QPushButton("Copy Response")
        self.copy_response_header_btn.setToolTip("Copy the currently selected assistant response")
        configure_button(self.copy_response_header_btn, "copy", text="Copy response", role="quiet")
        self.copy_response_header_btn.clicked.connect(self.copy_current_chat_response)
        chat_top.addWidget(self.copy_response_header_btn)

        self.copy_thread_header_btn = QPushButton("Copy Thread")
        configure_button(self.copy_thread_header_btn, "copy", text="Copy thread", role="quiet")
        self.copy_thread_header_btn.clicked.connect(self.copy_full_log)
        chat_top.addWidget(self.copy_thread_header_btn)

        self.full_thread_header_btn = QPushButton("Full Thread")
        self.full_thread_header_btn.setToolTip(
            "View the complete canonical conversation, including messages outside the recent render window"
        )
        configure_button(self.full_thread_header_btn, "maximize", text="Full thread", role="quiet")
        self.full_thread_header_btn.clicked.connect(self.show_full_thread)
        chat_top.addWidget(self.full_thread_header_btn)

        self.undo_header_btn = QPushButton("Undo Last Change")
        configure_button(self.undo_header_btn, "undo", text="Undo change", role="danger")
        self.undo_header_btn.clicked.connect(self.undo_last_applied_changes)
        chat_top.addWidget(self.undo_header_btn)

        self.export_pdf_btn = QPushButton("Export PDF")
        configure_button(self.export_pdf_btn, "export", text="Export PDF", role="quiet")
        self.export_pdf_btn.clicked.connect(self.export_log_to_pdf)
        chat_top.addWidget(self.export_pdf_btn)

        # Keep the conversation toolbar task-focused. Less common thread
        # operations remain available from a single, labeled overflow menu.
        for secondary_action in (
            self.copy_thread_header_btn,
            self.full_thread_header_btn,
            self.undo_header_btn,
            self.export_pdf_btn,
        ):
            secondary_action.setVisible(False)
        self.chat_more_btn = QToolButton()
        configure_button(
            self.chat_more_btn,
            "more_horizontal",
            text="More",
            tooltip="More conversation actions",
            role="quiet",
        )
        self.chat_more_btn.setPopupMode(QToolButton.InstantPopup)
        chat_more_menu = QMenu(self.chat_more_btn)
        for label, icon_name, callback in (
            ("Copy thread", "copy", self.copy_full_log),
            ("View full thread", "maximize", self.show_full_thread),
            ("Undo last change", "undo", self.undo_last_applied_changes),
            ("Export PDF", "export", self.export_log_to_pdf),
        ):
            action = chat_more_menu.addAction(icon(icon_name), label)
            action.triggered.connect(
                lambda _checked=False, fn=callback: fn()
            )
        self.chat_more_btn.setMenu(chat_more_menu)
        chat_top.addWidget(self.chat_more_btn)

        self.chat_library_toggle_btn = QPushButton("Library")
        self.chat_library_toggle_btn.setCheckable(True)
        self.chat_library_toggle_btn.setChecked(True)
        self.chat_library_toggle_btn.setToolTip("Show or hide chat history and saved code snippets")
        chat_top.addWidget(self.chat_library_toggle_btn)

        self.simple_response_checkbox = QCheckBox("Simple")
        self.simple_response_checkbox.setChecked(
            bool(self.settings.get("simple_chat_responses", False))
        )
        self.simple_response_checkbox.setToolTip(
            "Use shorter chat reports. Leave off for richer Codex-style feedback."
        )
        self.simple_response_checkbox.stateChanged.connect(
            self.on_simple_chat_responses_changed
        )
        chat_top.addWidget(self.simple_response_checkbox)

        self.chat_fullscreen_btn = QPushButton("Full Screen")
        self.chat_fullscreen_btn.setCheckable(True)
        self.chat_fullscreen_btn.setStyleSheet("padding: 2px 8px; font-size: 11px;")
        self.chat_fullscreen_btn.clicked.connect(self.toggle_fullscreen_mode)
        self.chat_fullscreen_btn.setVisible(False)
        self.copy_thread_header_btn.setText("Copy Thread")
        self.undo_header_btn.setText("Undo Last Change")
        self.export_pdf_btn.setText("Export PDF")
        self.chat_fullscreen_btn.setText("Full Screen")
        chat_layout.addLayout(chat_top)

        self.log = ChatLogBrowser()
        self.log.setOpenLinks(False)
        self.log.anchorClicked.connect(self.handle_log_anchor_clicked)
        self.log.setFont(QFont("Segoe UI", 10))
        self.log.setStyleSheet(
            "QTextBrowser { background: #00040a; border: 1px solid #12324a; "
            "border-radius: 8px; padding: 0px; color: #d7dde5; }"
            "QScrollBar:vertical { background: #00040a; width: 12px; }"
            "QScrollBar::handle:vertical { background: #243041; border-radius: 5px; min-height: 24px; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }"
        )
        self.chat_content_splitter = QSplitter(Qt.Horizontal)
        self.chat_content_splitter.setHandleWidth(6)
        self.chat_content_splitter.addWidget(self.log)

        self.chat_library_panel = QFrame(chat_tab)
        self.chat_library_panel.setObjectName("chatLibraryPanel")
        self.chat_library_panel.setMinimumWidth(260)
        self.chat_library_panel.setMaximumWidth(420)
        self.chat_library_panel.setStyleSheet(
            "QFrame#chatLibraryPanel { background: #080d14; "
            "border-left: 1px solid #1e2936; }"
            "QTabWidget::pane { border: 0; background: #080d14; }"
            "QTabBar::tab { background: #0b121b; color: #8fa1b5; "
            "padding: 7px 12px; border: 0; }"
            "QTabBar::tab:selected { color: #ffffff; "
            "border-bottom: 2px solid #5bd000; }"
            "QLineEdit { background: #0d1520; color: #e7edf5; "
            "border: 1px solid #263443; border-radius: 7px; padding: 7px 9px; }"
            "QLineEdit:focus { border-color: #1e9bff; }"
        )
        library_panel_layout = QVBoxLayout(self.chat_library_panel)
        library_panel_layout.setContentsMargins(6, 2, 0, 0)
        library_panel_layout.setSpacing(0)
        self.chat_library_tabs = QTabWidget(self.chat_library_panel)

        conversations_page = QWidget()
        conversations_layout = QVBoxLayout(conversations_page)
        conversations_layout.setContentsMargins(8, 8, 8, 8)
        conversations_layout.setSpacing(7)
        conversations_header = QHBoxLayout()
        conversations_header.addWidget(self.chat_history_label, 1)
        conversations_layout.addLayout(conversations_header)
        conversations_layout.addWidget(self.chat_history_search)
        conversations_layout.addWidget(self.history, 1)
        conversations_layout.addLayout(hrow)

        snippets_page = QWidget()
        snippets_layout = QVBoxLayout(snippets_page)
        snippets_layout.setContentsMargins(8, 8, 8, 8)
        snippets_layout.setSpacing(7)
        set_ui_role(self.code_snippets_label, "sectionTitle")
        snippets_layout.addWidget(self.code_snippets_label)
        snippets_layout.addWidget(self.code_list, 1)
        snippets_layout.addWidget(open_snippet_btn)

        self.chat_library_tabs.addTab(conversations_page, "Chats")
        self.chat_library_tabs.addTab(snippets_page, "Code")
        library_panel_layout.addWidget(self.chat_library_tabs, 1)
        self.chat_content_splitter.addWidget(self.chat_library_panel)
        self.chat_content_splitter.setCollapsible(0, False)
        self.chat_content_splitter.setCollapsible(1, True)
        self.chat_content_splitter.setStretchFactor(0, 1)
        self.chat_content_splitter.setStretchFactor(1, 0)
        self.chat_content_splitter.setSizes([900, 320])
        self.chat_library_toggle_btn.toggled.connect(self.chat_library_panel.setVisible)
        chat_layout.addWidget(self.chat_content_splitter, 1)
        self.workspace_tabs.addTab(chat_tab, "Chat")

        code_tab = QWidget()
        code_layout = QVBoxLayout(code_tab)
        code_layout.setContentsMargins(0, 0, 0, 0)

        self.normal_editor_widget = QWidget()
        normal_layout = QVBoxLayout(self.normal_editor_widget)
        normal_layout.setContentsMargins(0, 0, 0, 0)
        normal_layout.setSpacing(5)

        editor_tools = QHBoxLayout()
        editor_tools.setSpacing(6)
        file_top = QHBoxLayout()
        self.file_path_label = QLabel("No file open")
        self.file_path_label.setMinimumWidth(220)
        self.file_path_label.setMaximumWidth(460)
        self.file_path_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        file_top.addWidget(self.file_path_label, 1)
        editor_tools.addLayout(file_top)
        self.editor_find = QLineEdit()
        self.editor_find.setPlaceholderText("Find in file...")
        self.editor_find.setMinimumWidth(220)
        self.editor_find.returnPressed.connect(self.find_in_current_file)
        editor_tools.addWidget(self.editor_find, 1)

        self.find_file_btn = QPushButton("Find")
        configure_button(self.find_file_btn, "search", text="Find", role="secondary")
        self.find_file_btn.clicked.connect(self.find_in_current_file)
        editor_tools.addWidget(self.find_file_btn)

        self.editor_find_prev_btn = QPushButton("↑")
        self.editor_find_prev_btn.setToolTip("Previous match in file")
        configure_button(
            self.editor_find_prev_btn,
            "chevron_up",
            tooltip="Previous match in file",
            role="quiet",
            icon_only=True,
        )
        self.editor_find_prev_btn.clicked.connect(self.find_previous_in_current_file)
        editor_tools.addWidget(self.editor_find_prev_btn)

        self.editor_find_next_btn = QPushButton("↓")
        self.editor_find_next_btn.setToolTip("Next match in file")
        configure_button(
            self.editor_find_next_btn,
            "chevron_down",
            tooltip="Next match in file",
            role="quiet",
            icon_only=True,
        )
        self.editor_find_next_btn.clicked.connect(self.find_next_in_current_file)
        editor_tools.addWidget(self.editor_find_next_btn)

        self.goto_line_box = QLineEdit()
        self.goto_line_box.setPlaceholderText("Line")
        self.goto_line_box.setMaximumWidth(70)
        self.goto_line_box.returnPressed.connect(self.goto_line_from_box)
        editor_tools.addWidget(self.goto_line_box)

        self.goto_line_btn = QPushButton("Go")
        configure_button(self.goto_line_btn, "arrow_right", text="Go", role="secondary")
        self.goto_line_btn.clicked.connect(self.goto_line_from_box)
        editor_tools.addWidget(self.goto_line_btn)

        editor_tools.addStretch(1)

        self.go_to_file_button = QPushButton("File location")
        configure_button(self.go_to_file_button, "folder", text="File location", role="quiet")
        self.go_to_file_button.clicked.connect(
            lambda checked=False: self.open_file_location(
                getattr(self, "current_file_path", "")
            )
        )
        editor_tools.addWidget(self.go_to_file_button)

        self.save_file_btn = QPushButton("Save File")
        configure_button(self.save_file_btn, "save", text="Save", role="primary")
        self.save_file_btn.clicked.connect(self.save_code_file)
        editor_tools.addWidget(self.save_file_btn)

        self.editor_analyze_btn = QPushButton("Analyze")
        configure_button(self.editor_analyze_btn, "search", text="Analyze", role="secondary")
        self.editor_analyze_btn.setToolTip("Inspect Python source or build the current CMake project for compiler diagnostics")
        self.editor_analyze_btn.clicked.connect(self.analyze_current_editor_file)
        editor_tools.addWidget(self.editor_analyze_btn)

        self.editor_reformat_btn = QPushButton("Reformat")
        configure_button(self.editor_reformat_btn, "format", text="Format", role="secondary")
        self.editor_reformat_btn.setToolTip("Reformat Python with Black or C/C++ with clang-format")
        self.editor_reformat_btn.clicked.connect(self.reformat_current_editor_file)
        editor_tools.addWidget(self.editor_reformat_btn)

        self.editor_fix_btn = QPushButton("Fix Issues")
        configure_button(self.editor_fix_btn, "wrench", text="Fix issues", role="secondary")
        self.editor_fix_btn.setToolTip("Apply safe automated code-quality fixes. Uses Ruff when available, then formatting cleanup.")
        self.editor_fix_btn.clicked.connect(self.fix_current_editor_quality_issues)
        editor_tools.addWidget(self.editor_fix_btn)

        self.editor_debug_btn = QPushButton("Debug")
        configure_button(
            self.editor_debug_btn,
            "bug",
            text="Debug",
            tooltip="Attach the current file or selection and start a context-aware debugging request",
            role="secondary",
        )
        self.editor_debug_btn.clicked.connect(self.debug_current_editor_context)
        editor_tools.addWidget(self.editor_debug_btn)

        self.editor_build_configuration = QComboBox()
        self.editor_build_configuration.addItems(["Debug", "Release", "RelWithDebInfo"])
        self.editor_build_configuration.setToolTip("CMake build configuration")
        editor_tools.addWidget(self.editor_build_configuration)

        self.editor_build_btn = QToolButton()
        configure_button(self.editor_build_btn, "package", text="Build", role="secondary")
        self.editor_build_btn.setPopupMode(QToolButton.MenuButtonPopup)
        self.editor_build_btn.setToolTip("Build the native project containing the current file")
        self.editor_build_btn.clicked.connect(self.build_current_native_project)
        self.editor_build_menu = QMenu(self.editor_build_btn)
        build_action = self.editor_build_menu.addAction("Build")
        build_action.triggered.connect(lambda checked=False: self.build_current_native_project("build"))
        test_action = self.editor_build_menu.addAction("Build and Test")
        test_action.triggered.connect(lambda checked=False: self.build_current_native_project("build_test"))
        analyze_action = self.editor_build_menu.addAction("Analyze Current File")
        analyze_action.triggered.connect(lambda checked=False: self.build_current_native_project("analyze"))
        rebuild_action = self.editor_build_menu.addAction("Rebuild")
        rebuild_action.triggered.connect(lambda checked=False: self.build_current_native_project("rebuild"))
        clean_action = self.editor_build_menu.addAction("Clean")
        clean_action.triggered.connect(lambda checked=False: self.build_current_native_project("clean"))
        self.editor_build_btn.setMenu(self.editor_build_menu)
        editor_tools.addWidget(self.editor_build_btn)

        self.editor_fullscreen_btn = QPushButton("Full Screen")
        self.editor_fullscreen_btn.setVisible(False)

        self.dup_line_btn = QPushButton("Duplicate Line")
        self.dup_line_btn.clicked.connect(self.duplicate_current_line)
        self.dup_line_btn.setVisible(False)

        self.comment_btn = QPushButton("Comment")
        self.comment_btn.clicked.connect(self.comment_selection_python_style)
        editor_tools.addWidget(self.comment_btn)

        self.trim_spaces_btn = QPushButton("Trim Spaces")
        self.trim_spaces_btn.clicked.connect(self.trim_trailing_spaces)
        self.trim_spaces_btn.setVisible(False)

        # Keep navigation/search separate from code operations. A single long
        # toolbar compressed the file path and made every control harder to scan.
        editor_action_tools = QHBoxLayout()
        editor_action_tools.setContentsMargins(0, 0, 0, 0)
        editor_action_tools.setSpacing(6)
        editor_action_label = QLabel("Code actions")
        editor_action_label.setStyleSheet("color:#6f8598; padding:0 4px;")
        editor_action_tools.addWidget(editor_action_label)
        for action_widget in (
            self.editor_analyze_btn,
            self.editor_reformat_btn,
            self.editor_fix_btn,
            self.editor_debug_btn,
            self.editor_build_configuration,
            self.editor_build_btn,
            self.comment_btn,
        ):
            editor_tools.removeWidget(action_widget)
            editor_action_tools.addWidget(action_widget)
        editor_action_tools.addStretch(1)

        normal_layout.addLayout(editor_tools)
        normal_layout.addLayout(editor_action_tools)

        editor_splitter = QSplitter(Qt.Horizontal)
        structure_panel = QWidget()
        structure_layout = QVBoxLayout(structure_panel)
        structure_layout.setContentsMargins(0, 0, 0, 0)
        structure_layout.setSpacing(3)
        structure_row = QHBoxLayout()
        structure_row.addWidget(QLabel("Structure"), 1)
        self.editor_structure_order_box = QComboBox()
        self.editor_structure_order_box.addItems(["Natural", "A-Z"])
        self.editor_structure_order_box.setCurrentText("A-Z" if self.settings.get("editor_structure_sort", "az") == "az" else "Natural")
        self.editor_structure_order_box.setToolTip("Structure order")
        self.editor_structure_order_box.currentTextChanged.connect(self.on_editor_structure_order_changed)
        structure_row.addWidget(self.editor_structure_order_box)
        structure_layout.addLayout(structure_row)
        self.editor_structure_tree = QTreeWidget()
        self.editor_structure_tree.setHeaderHidden(True)
        structure_panel.setMinimumWidth(210)
        self.editor_structure_tree.setMinimumWidth(200)
        self.editor_structure_tree.setMaximumWidth(360)
        self.editor_structure_tree.setIndentation(14)
        self.editor_structure_tree.setSortingEnabled(False)
        self.editor_structure_tree.setUniformRowHeights(True)
        self.editor_structure_tree.setToolTip("Current file structure. Click a symbol to jump to it.")
        self.editor_structure_tree.itemActivated.connect(self.jump_to_editor_structure_item)
        self.editor_structure_tree.itemClicked.connect(self.jump_to_editor_structure_item)
        structure_layout.addWidget(self.editor_structure_tree, 1)
        editor_splitter.addWidget(structure_panel)

        self.editor_tabs = DetachableTabWidget(self, tab_type="editor_file")
        self.editor_tabs.setTabsClosable(True)
        self.editor_tabs.set_detached_panel_factory(self.build_detached_editor_structure_panel)
        self.editor_tabs.set_tab_close_handler(self.close_editor_tab_from_container)
        # tabActivated covers both the root editor tabs and detached editor
        # containers.  Subscribing to currentChanged as well duplicated the
        # structure parse and settings write on every ordinary tab click.
        self.editor_tabs.tabActivated.connect(self.on_editor_tab_activated_from_container)
        editor_splitter.addWidget(self.editor_tabs)
        editor_splitter.setChildrenCollapsible(False)
        editor_splitter.setHandleWidth(6)
        editor_splitter.setStretchFactor(0, 0)
        editor_splitter.setStretchFactor(1, 1)
        editor_splitter.setSizes([240, 960])
        editor_splitter.setMinimumHeight(170)
        editor_splitter.splitterMoved.connect(
            lambda *_args: self.schedule_window_state_save()
        )
        self.editor_content_splitter = editor_splitter

        self.editor_structure_timer = QTimer(self)
        self.editor_structure_timer.setSingleShot(True)
        self.editor_structure_timer.timeout.connect(self.refresh_editor_structure)

        editor_status_row = QHBoxLayout()
        editor_status_row.setContentsMargins(0, 0, 0, 0)
        self.editor_status_label = QLabel("Line 1, Col 1")
        editor_status_row.addWidget(self.editor_status_label, 1)
        self.editor_problems_toggle = QPushButton("Warnings")
        self.editor_problems_toggle.setCheckable(True)
        self.editor_problems_toggle.setChecked(bool(self.settings.get("editor_problems_visible", False)))
        self.editor_problems_toggle.setToolTip("Show source diagnostics and style warnings")
        self.editor_problems_toggle.setMaximumWidth(88)
        self.editor_problems_toggle.toggled.connect(self.set_editor_problems_visible)
        editor_status_row.addWidget(self.editor_problems_toggle)
        self.engine_play_btn = QPushButton("Play")
        self.engine_play_btn.setToolTip("Run a .tcscene in the standalone TC runtime")
        self.engine_play_btn.clicked.connect(self.play_tc_scene)
        editor_status_row.addWidget(self.engine_play_btn)
        self.engine_stop_btn = QPushButton("Stop")
        self.engine_stop_btn.setToolTip("Stop the active TC Play In Editor runtime")
        self.engine_stop_btn.setEnabled(False)
        self.engine_stop_btn.clicked.connect(self.stop_tc_play_in_editor)
        editor_status_row.addWidget(self.engine_stop_btn)
        self.engine_build_player_btn = QPushButton("Build Player")
        self.engine_build_player_btn.setToolTip("Create a self-contained Windows player from a .tcscene")
        self.engine_build_player_btn.clicked.connect(self.build_tc_windows_player)
        editor_status_row.addWidget(self.engine_build_player_btn)
        self.engine_console_run_btn = QPushButton("Run")
        self.engine_console_run_btn.setToolTip("Execute the current panel input (Ctrl+Enter)")
        self.engine_console_run_btn.clicked.connect(self.execute_engine_console)
        editor_status_row.addWidget(self.engine_console_run_btn)
        self.engine_console_reset_btn = QPushButton("Reset")
        self.engine_console_reset_btn.setToolTip("Reset the persistent Python namespace and clear output")
        self.engine_console_reset_btn.clicked.connect(self.reset_engine_console)
        editor_status_row.addWidget(self.engine_console_reset_btn)
        self.engine_console_auto_expand = QToolButton()
        self.engine_console_auto_expand.setText("Auto-open")
        self.engine_console_auto_expand.setToolTip("Choose when execution automatically opens the panel")
        self.engine_console_auto_expand.setPopupMode(QToolButton.InstantPopup)
        auto_expand_menu = QMenu(self.engine_console_auto_expand)
        self.engine_console_auto_output_action = auto_expand_menu.addAction("On output")
        self.engine_console_auto_output_action.setCheckable(True)
        self.engine_console_auto_output_action.setChecked(
            bool(self.settings.get("engine_console_auto_expand_output", False))
        )
        self.engine_console_auto_output_action.toggled.connect(
            self.set_engine_console_auto_expand_output
        )
        self.engine_console_auto_error_action = auto_expand_menu.addAction("On error")
        self.engine_console_auto_error_action.setCheckable(True)
        self.engine_console_auto_error_action.setChecked(
            bool(self.settings.get("engine_console_auto_expand_error", False))
        )
        self.engine_console_auto_error_action.toggled.connect(
            self.set_engine_console_auto_expand_error
        )
        self.engine_console_auto_expand.setMenu(auto_expand_menu)
        editor_status_row.addWidget(self.engine_console_auto_expand)
        self.engine_console_toggle = QPushButton("Execution Panel")
        self.engine_console_toggle.setCheckable(True)
        self.engine_console_toggle.setChecked(bool(self.settings.get("engine_console_visible", False)))
        self.engine_console_toggle.setToolTip("Show or hide execution input and output (Ctrl+J)")
        self.engine_console_toggle.toggled.connect(self.set_engine_console_visible)
        editor_status_row.addWidget(self.engine_console_toggle)

        self.editor_problems_list = QListWidget()
        self.editor_problems_list.setMaximumHeight(96)
        self.editor_problems_list.setAlternatingRowColors(True)
        self.editor_problems_list.setMouseTracking(True)
        self.editor_problems_list.viewport().setMouseTracking(True)
        self.editor_problems_list.setToolTip("Source and build diagnostics. Hover a row to preview its line; double-click to focus it.")
        self.editor_problems_list.itemEntered.connect(self.preview_editor_problem_item)
        self.editor_problems_list.itemDoubleClicked.connect(self.jump_to_editor_problem_item)
        self.editor_problems_list.setVisible(False)

        self.editor_primary_panel = QWidget()
        editor_primary_layout = QVBoxLayout(self.editor_primary_panel)
        editor_primary_layout.setContentsMargins(0, 0, 0, 0)
        editor_primary_layout.setSpacing(4)
        editor_primary_layout.addWidget(self.editor_content_splitter, 1)
        editor_primary_layout.addLayout(editor_status_row)
        editor_primary_layout.addWidget(self.editor_problems_list)

        self.engine_console_panel = QWidget()
        engine_console_layout = QVBoxLayout(self.engine_console_panel)
        engine_console_layout.setContentsMargins(0, 2, 0, 0)
        engine_console_layout.setSpacing(3)
        engine_console_tools = QHBoxLayout()
        self.engine_console_mode = QComboBox()
        self.engine_console_mode.addItems(["Python", "TC Command"])
        self.engine_console_mode.setToolTip("Python runs in a persistent engine namespace; TC Command executes adaptive command JSON")
        self.engine_console_mode.currentTextChanged.connect(self.on_engine_console_mode_changed)
        engine_console_tools.addWidget(self.engine_console_mode)
        self.engine_console_target = QLabel("Target: active TC scene")
        engine_console_tools.addWidget(self.engine_console_target, 1)
        engine_console_layout.addLayout(engine_console_tools)
        engine_console_splitter = QSplitter(Qt.Vertical)
        self.engine_console_input = CodeEditor()
        self.engine_console_input.setPlaceholderText("engine.create_game_experience('orbit_lab', ['realistic_simulation', 'educational'])")
        self.engine_console_input.setMinimumHeight(40)
        self.engine_console_output = NavigableOutputEdit()
        self.engine_console_output.setReadOnly(True)
        self.engine_console_output.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.engine_console_output.setPlaceholderText("Execution output")
        self.engine_console_output.setMinimumHeight(34)
        self.engine_console_output.setToolTip("Build and runtime output. Click a diagnostic line to open its source location.")
        self.engine_console_output.sourceLocationActivated.connect(self.open_output_source_location)
        engine_console_splitter.addWidget(self.engine_console_input)
        engine_console_splitter.addWidget(self.engine_console_output)
        engine_console_splitter.setSizes([72, 50])
        self.engine_console_content_splitter = engine_console_splitter
        engine_console_layout.addWidget(engine_console_splitter)
        self.engine_console_shortcut = QShortcut(QKeySequence("Ctrl+Return"), self.engine_console_input)
        self.engine_console_shortcut.activated.connect(self.execute_engine_console)
        self.engine_console_panel.setMinimumHeight(112)
        self.engine_console_panel.setVisible(self.engine_console_toggle.isChecked())

        self.editor_vertical_splitter = QSplitter(Qt.Vertical)
        self.editor_vertical_splitter.setChildrenCollapsible(True)
        self.editor_vertical_splitter.setHandleWidth(7)
        self.editor_vertical_splitter.addWidget(self.editor_primary_panel)
        self.editor_vertical_splitter.addWidget(self.engine_console_panel)
        self.editor_vertical_splitter.setCollapsible(0, False)
        self.editor_vertical_splitter.setCollapsible(1, True)
        self.editor_vertical_splitter.setStretchFactor(0, 1)
        self.editor_vertical_splitter.setStretchFactor(1, 0)
        if self.engine_console_toggle.isChecked():
            self.editor_vertical_splitter.setSizes([620, 170])
        else:
            self.editor_vertical_splitter.setSizes([790, 0])
        self.editor_vertical_splitter.splitterMoved.connect(self._on_engine_console_splitter_moved)
        normal_layout.addWidget(self.editor_vertical_splitter, 1)
        self.engine_console_toggle_shortcut = QShortcut(QKeySequence("Ctrl+J"), self)
        self.engine_console_toggle_shortcut.setContext(Qt.ApplicationShortcut)
        self.engine_console_toggle_shortcut.activated.connect(self.toggle_engine_console)

        # The old editor-specific prompt row has been collapsed into the single
        # global Ask line at the bottom of the window. These widgets remain as
        # hidden/backward-compatible action targets so existing editor pipeline
        # methods can still read self.editor_prompt and temporarily disable
        # self.ask_file_btn while a request is running.
        self.editor_prompt = QLineEdit()
        self.editor_prompt.setVisible(False)
        self.editor_prompt.returnPressed.connect(self.ask_about_current_file)

        self.ask_file_btn = QPushButton("Ask About File")
        self.ask_file_btn.setVisible(False)
        self.ask_file_btn.clicked.connect(self.ask_about_current_file)

        self.add_editor_answer_workflow_btn = QToolButton()
        self.add_editor_answer_workflow_btn.setText("Save Answer as Pipeline")
        self.add_editor_answer_workflow_btn.setPopupMode(QToolButton.InstantPopup)
        self.add_editor_answer_workflow_btn.setEnabled(False)
        self.add_editor_answer_workflow_btn.setVisible(False)
        self.add_editor_answer_workflow_menu = QMenu(self.add_editor_answer_workflow_btn)
        self.add_editor_answer_workflow_menu.aboutToShow.connect(
            self.refresh_editor_answer_workflow_menu
        )
        self.add_editor_answer_workflow_btn.setMenu(self.add_editor_answer_workflow_menu)

        code_layout.addWidget(self.normal_editor_widget, 1)

        # Inline side-by-side diff comparison widget
        self.editor_diff_widget = EditorDiffWidget(self)
        self.editor_diff_widget.setVisible(False)
        self.editor_diff_widget.accepted_all.connect(self.handle_diff_accepted)
        self.editor_diff_widget.cancelled.connect(self.handle_diff_cancelled)
        self.editor_diff_widget.repair_requested.connect(
            self.handle_editor_diff_repair_requested
        )
        code_layout.addWidget(self.editor_diff_widget, 1)

        self.workspace_tabs.addTab(code_tab, "Editor")

        search_tab = QWidget()
        search_layout = QVBoxLayout(search_tab)
        search_row = QHBoxLayout()
        self.project_search = QLineEdit()
        self.project_search.setPlaceholderText("Find in project...")
        self.project_search.returnPressed.connect(self.find_in_project)
        search_row.addWidget(self.project_search, 1)
        search_btn = QPushButton("Find")
        configure_button(search_btn, "search", text="Find project", role="primary")
        search_btn.clicked.connect(self.find_in_project)
        search_row.addWidget(search_btn)

        self.search_fullscreen_btn = QPushButton("Full Screen")
        self.search_fullscreen_btn.setCheckable(True)
        self.search_fullscreen_btn.setStyleSheet("padding: 2px 8px; font-size: 11px;")
        self.search_fullscreen_btn.clicked.connect(self.toggle_fullscreen_mode)
        self.search_fullscreen_btn.setVisible(False)
        search_layout.addLayout(search_row)

        self.search_results = QListWidget()
        self.search_results.itemDoubleClicked.connect(self.open_search_result)
        search_layout.addWidget(self.search_results, 1)

        symbol_row = QHBoxLayout()
        self.symbol_query = QLineEdit()
        self.symbol_query.setPlaceholderText("Symbol / function / call name...")
        symbol_row.addWidget(self.symbol_query, 1)
        self.symbol_domain = QComboBox()
        self.symbol_domain.addItems(
            [
                "all",
                "maya_tools",
                "maya",
                "unreal_tools",
                "unreal",
                "blender_tools",
                "blender",
                "mobu_tools",
                "motionbuilder",
                "project",
                "depot",
            ]
        )
        symbol_row.addWidget(self.symbol_domain)
        sym_btn = QPushButton("Symbols")
        sym_btn.clicked.connect(self.run_symbol_search_from_ui)
        symbol_row.addWidget(sym_btn)
        callers_btn = QPushButton("Callers")
        callers_btn.clicked.connect(self.run_callers_search_from_ui)
        symbol_row.addWidget(callers_btn)
        impl_btn = QPushButton("Implementation")
        impl_btn.clicked.connect(self.run_implementation_lookup_from_ui)
        symbol_row.addWidget(impl_btn)
        search_layout.addLayout(symbol_row)
        self.workspace_tabs.addTab(search_tab, "Search / Symbols")

        # Pipelines Tab
        workflows_tab = QWidget()
        workflows_layout = QVBoxLayout(workflows_tab)
        workflows_layout.setContentsMargins(4, 4, 4, 4)
        workflows_layout.setSpacing(4)

        pipelines_top = QHBoxLayout()
        pipelines_title = QLabel("Pipelines")
        pipelines_title.setStyleSheet("font-weight: bold; color: #b9dcff;")
        pipelines_top.addWidget(pipelines_title, 1)
        self.pipelines_fullscreen_btn = QPushButton("Full Screen")
        self.pipelines_fullscreen_btn.setCheckable(True)
        self.pipelines_fullscreen_btn.setStyleSheet("padding: 2px 8px; font-size: 11px;")
        self.pipelines_fullscreen_btn.clicked.connect(self.toggle_fullscreen_mode)
        self.pipelines_fullscreen_btn.setVisible(False)
        workflows_layout.addLayout(pipelines_top)

        workflows_splitter = QSplitter(Qt.Horizontal)

        # Left Panel (Saved Pipelines List)
        left_wf = QWidget()
        left_wf_layout = QVBoxLayout(left_wf)
        left_wf_layout.setContentsMargins(0, 0, 0, 0)

        create_panel_title = QLabel("Create New Pipeline")
        create_panel_title.setStyleSheet("font-weight: bold; color: #b9dcff;")
        left_wf_layout.addWidget(create_panel_title)

        left_wf_layout.addWidget(QLabel("Name:"))
        self.wf_build_name = QLineEdit()
        self.wf_build_name.setPlaceholderText("e.g. character_exporter")
        self.wf_build_name.textEdited.connect(
            lambda text: self._mark_pipeline_metadata_user_edited("name", text)
        )
        self.wf_build_name.textChanged.connect(self.update_builder_code_preview)
        left_wf_layout.addWidget(self.wf_build_name)

        left_wf_layout.addWidget(QLabel("Pipeline Goal / Description:"))
        self.wf_build_goal = QLineEdit()
        self.wf_build_goal.setPlaceholderText("Describe the goal of this pipeline...")
        self.wf_build_goal.textEdited.connect(
            lambda text: self._mark_pipeline_metadata_user_edited("goal", text)
        )
        self.wf_build_goal.textChanged.connect(self.update_builder_code_preview)
        left_wf_layout.addWidget(self.wf_build_goal)

        # Pipelines are cross-DCC by design. Keep a hidden compatibility field for
        # older save/load code, but do not ask the user to choose one global host.
        self.wf_build_host = QComboBox()
        self.wf_build_host.addItems(["cross_dcc"])
        self.wf_build_host.setCurrentText("cross_dcc")
        self.wf_build_host.setVisible(False)
        left_wf_layout.addWidget(self.wf_build_host)

        self.create_wf_btn = QPushButton("Create New Pipeline")
        configure_button(self.create_wf_btn, "edit", text="New pipeline", role="secondary")
        self.create_wf_btn.setToolTip("Clear the composer and start a new pipeline definition")
        self.create_wf_btn.clicked.connect(self.start_new_workflow_builder)
        left_wf_layout.addWidget(self.create_wf_btn)

        self.wf_build_save_btn = QPushButton("Save Pipeline")
        configure_button(self.wf_build_save_btn, "save", text="Save pipeline", role="primary")
        self.wf_build_save_btn.setToolTip("Save and compile the current pipeline")
        self.wf_build_save_btn.clicked.connect(self.save_new_workflow)
        left_wf_layout.addWidget(self.wf_build_save_btn)

        left_wf_layout.addSpacing(8)
        saved_label = QLabel("Saved Pipelines:")
        set_ui_role(saved_label, "sectionTitle")
        left_wf_layout.addWidget(saved_label)
        self.wf_filter_input = QLineEdit()
        self.wf_filter_input.setPlaceholderText("Filter pipelines...")
        self.wf_filter_input.textChanged.connect(self.filter_workflows)
        left_wf_layout.addWidget(self.wf_filter_input)

        self.workflows_list = QListWidget()
        self.workflows_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.workflows_list.setToolTip(
            "Select multiple pipelines with Ctrl-click or Shift-click, then use Delete."
        )
        self.workflows_list.itemSelectionChanged.connect(
            self.on_workflow_selection_changed
        )
        # Double-clicking a saved pipeline opens it directly in the composer
        # instead of showing the legacy details/parameter screen.
        self.workflows_list.itemDoubleClicked.connect(
            lambda *_args: self.load_selected_workflow_to_builder()
        )
        left_wf_layout.addWidget(self.workflows_list, 1)

        refresh_list_btn = QPushButton("Refresh List")
        configure_button(refresh_list_btn, "database", text="Refresh list", role="quiet")
        refresh_list_btn.clicked.connect(self.refresh_workflows_list)
        left_wf_layout.addWidget(refresh_list_btn)

        workflows_splitter.addWidget(left_wf)

        # Right Stacked Panel (Manager or Builder)
        self.wf_stack = QStackedWidget()

        # --- Stack Widget 1: Manager View ---
        self.wf_manager_widget = QWidget()
        manager_layout = QVBoxLayout(self.wf_manager_widget)
        manager_layout.setContentsMargins(0, 0, 0, 0)

        self.wf_header = QLabel("Select a pipeline to view details.")
        set_ui_role(self.wf_header, "sectionTitle")
        manager_layout.addWidget(self.wf_header)

        self.wf_path_lbl = QLabel("")
        self.wf_path_lbl.setStyleSheet(
            "color: #888888; font-family: Consolas; font-size: 11px;"
        )
        self.wf_path_lbl.setWordWrap(True)
        manager_layout.addWidget(self.wf_path_lbl)

        manager_layout.addWidget(QLabel("Goal / Description:"))
        self.wf_goal_display = QTextEdit()
        self.wf_goal_display.setReadOnly(True)
        self.wf_goal_display.setMaximumHeight(50)
        manager_layout.addWidget(self.wf_goal_display)

        manager_layout.addWidget(
            QLabel("Parameters (Slots) - Double-click value to edit:")
        )
        self.wf_slots_table = QTableWidget(0, 2)
        self.wf_slots_table.setHorizontalHeaderLabels(["Parameter Name", "Value"])
        self.wf_slots_table.horizontalHeader().setStretchLastSection(True)
        self.wf_slots_table.setMaximumHeight(150)
        self.wf_slots_table.setStyleSheet("""
            QTableWidget {
                background-color: #00040a;
                color: #d7dde5;
                gridline-color: #12324a;
                border: 1px solid #12324a;
                border-radius: 4px;
            }
            QHeaderView::section {
                background-color: #0f141c;
                color: #b9dcff;
                padding: 4px;
                border: 1px solid #12324a;
            }
            QTableWidget QTableCornerButton::section {
                background-color: #0f141c;
                border: 1px solid #12324a;
            }
        """)
        manager_layout.addWidget(self.wf_slots_table)

        # Actions Row
        actions_row = QHBoxLayout()
        self.wf_save_btn = QPushButton("Save Parameters")
        configure_button(self.wf_save_btn, "save", text="Save parameters", role="secondary")
        self.wf_save_btn.clicked.connect(self.save_workflow_parameter_changes)
        self.wf_save_btn.setEnabled(False)
        actions_row.addWidget(self.wf_save_btn)

        self.wf_run_btn = QPushButton("Run in DCC")
        configure_button(self.wf_run_btn, "play", text="Run in DCC", role="primary")
        self.wf_run_btn.clicked.connect(self.run_selected_workflow)
        self.wf_run_btn.setEnabled(False)
        actions_row.addWidget(self.wf_run_btn)

        self.wf_test_btn = QPushButton("Run Test")
        configure_button(self.wf_test_btn, "test", text="Run test", role="secondary")
        self.wf_test_btn.clicked.connect(self.run_selected_workflow_test)
        self.wf_test_btn.setEnabled(False)
        actions_row.addWidget(self.wf_test_btn)

        self.wf_test_log_btn = QPushButton("View Test Log")
        configure_button(self.wf_test_log_btn, "document", text="Test log", role="quiet")
        self.wf_test_log_btn.clicked.connect(self.view_test_log)
        self.wf_test_log_btn.setEnabled(False)
        actions_row.addWidget(self.wf_test_log_btn)

        self.wf_delete_btn = QPushButton("Delete")
        configure_button(self.wf_delete_btn, "trash", text="Delete", role="danger")
        self.wf_delete_btn.setToolTip("Delete every selected pipeline and its generated companion files")
        self.wf_delete_btn.clicked.connect(self.delete_selected_workflow)
        self.wf_delete_btn.setEnabled(False)
        actions_row.addWidget(self.wf_delete_btn)

        self.wf_edit_btn = QPushButton("Edit Visually")
        configure_button(self.wf_edit_btn, "edit", text="Edit visually", role="secondary")
        self.wf_edit_btn.clicked.connect(self.load_selected_workflow_to_builder)
        self.wf_edit_btn.setEnabled(False)
        actions_row.addWidget(self.wf_edit_btn)

        self.wf_export_btn = QPushButton("Export .py")
        configure_button(self.wf_export_btn, "export", text="Export .py", role="quiet")
        self.wf_export_btn.clicked.connect(self.export_selected_workflow)
        self.wf_export_btn.setEnabled(False)
        self.wf_export_btn.setToolTip(
            "Export the pipeline .py file to a chosen location"
        )
        actions_row.addWidget(self.wf_export_btn)

        self.wf_append_btn = QPushButton("Append to File")
        configure_button(self.wf_append_btn, "document", text="Append to file", role="quiet")
        self.wf_append_btn.clicked.connect(self.append_selected_workflow_to_file)
        self.wf_append_btn.setEnabled(False)
        self.wf_append_btn.setToolTip(
            "Append this pipeline function to an existing .py file"
        )
        actions_row.addWidget(self.wf_append_btn)

        for overflow_button in (
            self.wf_test_log_btn,
            self.wf_delete_btn,
            self.wf_export_btn,
            self.wf_append_btn,
        ):
            overflow_button.setVisible(False)
        self.wf_more_btn = QToolButton()
        configure_button(
            self.wf_more_btn,
            "more_horizontal",
            text="More",
            tooltip="More pipeline actions",
            role="quiet",
        )
        self.wf_more_btn.setPopupMode(QToolButton.InstantPopup)
        workflow_more_menu = QMenu(self.wf_more_btn)
        workflow_more_actions = []
        for label, icon_name, source_button, callback in (
            ("View test log", "document", self.wf_test_log_btn, self.view_test_log),
            ("Export .py", "export", self.wf_export_btn, self.export_selected_workflow),
            ("Append to file", "document", self.wf_append_btn, self.append_selected_workflow_to_file),
            ("Delete pipeline", "trash", self.wf_delete_btn, self.delete_selected_workflow),
        ):
            action = workflow_more_menu.addAction(icon(icon_name), label)
            action.triggered.connect(lambda _checked=False, fn=callback: fn())
            workflow_more_actions.append((action, source_button))

        def sync_workflow_more_actions():
            for action, source_button in workflow_more_actions:
                action.setEnabled(source_button.isEnabled())

        workflow_more_menu.aboutToShow.connect(sync_workflow_more_actions)
        self.wf_more_btn.setMenu(workflow_more_menu)
        actions_row.addWidget(self.wf_more_btn)

        manager_layout.addLayout(actions_row)

        self.wf_test_status = QLabel("")
        self.wf_test_status.setStyleSheet("font-weight: bold;")
        manager_layout.addWidget(self.wf_test_status)

        manager_layout.addWidget(QLabel("Source Code:"))
        self.wf_code_preview = QPlainTextEdit()
        self.wf_code_preview.setReadOnly(True)
        self.wf_code_preview.setFont(QFont("Consolas", 9))
        manager_layout.addWidget(self.wf_code_preview)

        self.wf_stack.addWidget(self.wf_manager_widget)

        # --- Stack Widget 2: Builder View ---
        self.wf_builder_widget = QWidget()
        builder_layout = QVBoxLayout(self.wf_builder_widget)
        builder_layout.setContentsMargins(0, 0, 0, 0)

        # Name/description controls live in the left pipeline rail so the
        # composer area can stay focused on graph editing and execution.

        # Dual-mode Builder Tabs
        self.wf_builder_tabs = DetachableTabWidget(self, tab_type="pipeline")
        self.wf_builder_tabs.tabActivated.connect(
            lambda title, _widget, _container: setattr(self, "_active_pipeline_tab_title", title)
        )

        # --- Tab 1: Node Graph Mode ---
        graph_mode_tab = QWidget()
        graph_mode_layout = QVBoxLayout(graph_mode_tab)
        graph_mode_layout.setContentsMargins(0, 4, 0, 0)

        # Composer actions live with the node graph now. The legacy manager
        # screen remains only as a compatibility fallback for old methods.
        graph_actions_row = QHBoxLayout()
        graph_actions_row.setSpacing(6)

        self.wf_graph_new_btn = QPushButton("New Graph")
        self.wf_graph_new_btn.setToolTip("Clear the current composer and start a new graph")
        self.wf_graph_new_btn.clicked.connect(self.start_new_workflow_builder)
        graph_actions_row.addWidget(self.wf_graph_new_btn)

        self.wf_graph_save_btn = QPushButton("Save / Compile")
        self.wf_graph_save_btn.setToolTip("Save and compile the current node graph / Python pipeline")
        self.wf_graph_save_btn.clicked.connect(self.save_new_workflow)
        graph_actions_row.addWidget(self.wf_graph_save_btn)

        self.wf_graph_undo_btn = QPushButton("Undo Graph")
        self.wf_graph_undo_btn.setToolTip("Undo the last node graph change")
        self.wf_graph_undo_btn.clicked.connect(lambda: self.wf_node_view.undo_last_change() if hasattr(self, "wf_node_view") else None)
        graph_actions_row.addWidget(self.wf_graph_undo_btn)

        self.wf_graph_from_prompt_btn = QPushButton("Build From Prompt")
        self.wf_graph_from_prompt_btn.setToolTip("Resolve the pipeline description into indexed functions, arguments, and graph links")
        self.wf_graph_from_prompt_btn.clicked.connect(self.build_pipeline_graph_from_prompt)
        graph_actions_row.addWidget(self.wf_graph_from_prompt_btn)

        self.wf_use_default_settings_checkbox = QCheckBox("Use Default Settings")
        self.wf_use_default_settings_checkbox.setChecked(True)
        self.wf_use_default_settings_checkbox.setToolTip(
            "Resolve omitted values from host context. Unreal imports use the current Content Browser folder."
        )
        graph_actions_row.addWidget(self.wf_use_default_settings_checkbox)

        self.wf_unreal_destination_edit = QLineEdit()
        self.wf_unreal_destination_edit.setPlaceholderText("/Game/Custom/ImportFolder")
        self.wf_unreal_destination_edit.setToolTip(
            "Custom Unreal import folder used when Default Settings is off"
        )
        self.wf_unreal_destination_edit.setEnabled(False)
        self.wf_unreal_destination_edit.setMaximumWidth(220)
        self.wf_use_default_settings_checkbox.toggled.connect(
            lambda checked: self.wf_unreal_destination_edit.setEnabled(not checked)
        )
        graph_actions_row.addWidget(self.wf_unreal_destination_edit)

        self.wf_graph_run_btn = QPushButton("Run")
        self.wf_graph_run_btn.setToolTip("Run the selected saved pipeline")
        self.wf_graph_run_btn.clicked.connect(self.run_selected_workflow)
        graph_actions_row.addWidget(self.wf_graph_run_btn)

        self.wf_graph_test_btn = QPushButton("Test")
        self.wf_graph_test_btn.setToolTip("Run the selected pipeline test")
        self.wf_graph_test_btn.clicked.connect(self.run_selected_workflow_test)
        graph_actions_row.addWidget(self.wf_graph_test_btn)

        self.wf_graph_log_btn = QPushButton("Test Log")
        self.wf_graph_log_btn.clicked.connect(self.view_test_log)
        graph_actions_row.addWidget(self.wf_graph_log_btn)

        self.wf_graph_export_btn = QPushButton("Export .py")
        self.wf_graph_export_btn.clicked.connect(self.export_selected_workflow)
        graph_actions_row.addWidget(self.wf_graph_export_btn)

        self.wf_graph_append_btn = QPushButton("Append to File")
        self.wf_graph_append_btn.clicked.connect(self.append_selected_workflow_to_file)
        graph_actions_row.addWidget(self.wf_graph_append_btn)

        self.wf_graph_delete_btn = QPushButton("Delete")
        self.wf_graph_delete_btn.clicked.connect(self.delete_selected_workflow)
        graph_actions_row.addWidget(self.wf_graph_delete_btn)

        graph_actions_row.addStretch(1)
        graph_mode_layout.addLayout(graph_actions_row)

        # Legacy step widgets still exist as an invisible backing structure while
        # the workflow code is migrated. They are not part of the visible UI.
        self.wf_steps_container = QWidget()
        self.wf_steps_container.setVisible(False)
        self.wf_steps_layout = QVBoxLayout(self.wf_steps_container)
        self.wf_steps_layout.setContentsMargins(0, 0, 0, 0)
        self.wf_steps_layout.addStretch(1)
        self.wf_steps_scroll = QScrollArea()
        self.wf_steps_scroll.setWidget(self.wf_steps_container)
        self.wf_steps_scroll.setVisible(False)

        add_node_row = QHBoxLayout()
        add_node_row.addWidget(QLabel("DCC:"))
        self.wf_build_dcc_filter = QComboBox()
        self.wf_build_dcc_filter.setToolTip("Filter node candidates by host/DCC package")
        for _label, _value in [
            ("All", "all"),
            ("Maya", "maya"),
            ("Unreal", "unreal"),
            ("Blender", "blender"),
            ("MotionBuilder", "motionbuilder"),
            ("Substance Painter", "substance_painter"),
            ("Unity", "unity"),
            ("Utility", "utility"),
            ("Project", "project"),
        ]:
            self.wf_build_dcc_filter.addItem(_label, _value)
        self.wf_symbol_filter_timer = QTimer(self)
        self.wf_symbol_filter_timer.setSingleShot(True)
        self.wf_symbol_filter_timer.setInterval(120)
        self.wf_symbol_filter_timer.timeout.connect(
            lambda: self.filter_discovered_symbols(self.wf_build_func_filter.text())
        )
        self.wf_build_dcc_filter.currentIndexChanged.connect(
            lambda *_args: self.schedule_pipeline_symbol_filter()
        )
        self.wf_build_dcc_filter.setStyleSheet(
            "QComboBox { background: #000711; border: 1px solid #12324a; color: #b9dcff; }"
        )
        add_node_row.addWidget(self.wf_build_dcc_filter)

        add_node_row.addWidget(QLabel("Search / Filter:"))
        self.wf_build_func_filter = QLineEdit()
        self.wf_build_func_filter.setPlaceholderText(
            "Type to find a function/class to add as a node..."
        )
        self.wf_build_func_filter.setStyleSheet(
            "QLineEdit { background: #0b0f14; border: 1px solid #1e9bff; color: #d7dde5; }"
        )
        self.wf_build_func_filter.textChanged.connect(
            lambda *_args: self.schedule_pipeline_symbol_filter()
        )
        add_node_row.addWidget(self.wf_build_func_filter, 2)

        self.wf_build_func_box = QComboBox()
        self.wf_build_func_box.setStyleSheet(
            "QComboBox { background: #000711; border: 1px solid #12324a; color: #b9dcff; }"
        )
        add_node_row.addWidget(self.wf_build_func_box, 2)

        self.wf_add_node_btn = QPushButton("Add Node")
        self.wf_add_node_btn.clicked.connect(self.add_builder_step)
        add_node_row.addWidget(self.wf_add_node_btn)
        graph_mode_layout.addLayout(add_node_row)

        self.wf_graph_splitter = QSplitter(Qt.Horizontal)
        graph_splitter = self.wf_graph_splitter
        self.wf_node_view = PipelineNodeView()
        self.wf_attribute_editor = PipelineAttributeEditor()
        graph_splitter.addWidget(self.wf_node_view)
        graph_splitter.addWidget(self.wf_attribute_editor)
        graph_splitter.setSizes([820, 260])
        graph_splitter.splitterMoved.connect(lambda *_args: self.schedule_window_state_save())
        graph_mode_layout.addWidget(graph_splitter, 1)

        try:
            self.wf_node_view.graphChanged.connect(self._handle_pipeline_graph_changed)
            self.wf_node_view.literalChanged.connect(self._handle_pipeline_attribute_literal_changed)
            self.wf_node_view.nodeDeleted.connect(self._handle_pipeline_node_deleted)
            self.wf_node_view.toolNodeRequested.connect(lambda symbol: self.add_builder_step(custom_sym=symbol))
            self.wf_node_view.statusMessage.connect(self._report_workflow_builder_event)
            self.wf_node_view.sourceLocationRequested.connect(
                lambda location: self._open_or_focus_file_at_line(
                    str((location or {}).get("path") or ""),
                    int((location or {}).get("line") or 1),
                )
            )
        except Exception:
            pass
        try:
            self.wf_node_view.graphInteractionRequested.connect(
                self.ensure_pipeline_graph_interaction_ready
            )
            self._refresh_pipeline_node_view_tool_symbols()
        except Exception as exc:
            self._report_workflow_builder_event(
                f"Could not connect graph tool inventory: {exc}"
            )
        try:
            self._wire_pipeline_attribute_editor_once()
        except Exception:
            pass

        try:
            self.wf_node_undo_shortcut = QShortcut(QKeySequence.Undo, self.wf_node_view)
            self.wf_node_undo_shortcut.activated.connect(self.wf_node_view.undo_last_change)
        except Exception:
            pass

        self.wf_builder_tabs.addTab(graph_mode_tab, "Node Graph")

        # --- Tab 2: Script Mode (Python Code Editor) ---
        script_mode_tab = QWidget()
        script_mode_layout = QVBoxLayout(script_mode_tab)
        script_mode_layout.setContentsMargins(0, 4, 0, 0)

        # Use the same Python editor class as the rest of the app so undo,
        # syntax/highlighting, shortcuts, and editor behavior stay consistent.
        self.wf_builder_code_edit = CodeEditor() if CodeEditor is not None else QPlainTextEdit()
        try:
            self.wf_builder_code_edit.setFont(QFont("Consolas", 10))
        except Exception:
            pass
        self.wf_builder_code_edit.setStyleSheet("""
            QPlainTextEdit, QTextEdit {
                background-color: #00040a;
                color: #d7dde5;
                border: 1px solid #12324a;
                border-radius: 4px;
            }
        """)
        script_mode_layout.addWidget(self.wf_builder_code_edit, 1)
        self._workflow_python_parse_timer = QTimer(self)
        self._workflow_python_parse_timer.setSingleShot(True)
        self._workflow_python_parse_timer.timeout.connect(self.sync_workflow_graph_from_python)
        self.wf_builder_code_edit.textChanged.connect(self._schedule_workflow_python_to_graph_sync)
        try:
            self.wf_python_undo_shortcut = QShortcut(QKeySequence.Undo, self.wf_builder_code_edit)
            self.wf_python_undo_shortcut.activated.connect(self.wf_builder_code_edit.undo)
        except Exception:
            pass
        self.wf_builder_tabs.addTab(script_mode_tab, "Python")

        self.wf_graph_mode_tab = graph_mode_tab
        self.wf_script_mode_tab = script_mode_tab
        self.wf_pipeline_composer_locked = True
        self.wf_pipeline_current_key = None

        builder_layout.addWidget(self.wf_builder_tabs, 1)

        # Legacy bottom builder actions are hidden now because composer actions
        # live directly in the Node Graph toolbar. Keep the save button object
        # for compatibility with older code paths.
        builder_actions = QHBoxLayout()
        builder_actions_layout = builder_layout.addLayout(builder_actions)

        self.wf_stack.addWidget(self.wf_builder_widget)
        # Pipelines open directly to the composer; the legacy detail screen is
        # not the primary workflow anymore.
        self.wf_stack.setCurrentIndex(1)
        QTimer.singleShot(0, lambda: self.set_pipeline_composer_enabled(False, "Create or select a pipeline to edit the node graph / Python."))

        workflows_splitter.addWidget(self.wf_stack)
        workflows_splitter.setSizes([300, 880])

        workflows_layout.addWidget(workflows_splitter, 1)
        self.workspace_tabs.addTab(workflows_tab, "Pipelines")

        # Keep the first paint independent of the engine API/bridge import
        # graph and project asset count.  Assets hydrates when it is first
        # opened; the lightweight placeholder paints before that work starts.
        self._assets_workspace_tab_loaded = False
        self._assets_workspace_tab_loading = False
        self._assets_workspace_tab = QWidget(self)
        assets_loading_layout = QVBoxLayout(self._assets_workspace_tab)
        assets_loading_layout.addStretch(1)
        assets_loading_label = QLabel("Assets will load when this tab is opened.")
        assets_loading_label.setAlignment(Qt.AlignCenter)
        assets_loading_label.setStyleSheet("color:#8fb9c9; font-size:13px;")
        assets_loading_layout.addWidget(assets_loading_label)
        assets_loading_layout.addStretch(1)
        self.workspace_tabs.addTab(self._assets_workspace_tab, "Assets")

        # Catalog loading is deferred until this tab is opened, keeping the
        # normal startup path independent of the number of registered tools.
        from tech_connector.ui.operation_runner_panel import OperationRunnerPanel

        self.operation_runner_panel = OperationRunnerPanel(
            self._execute_unreal_user_tool,
            self._execute_native_user_tool,
            self,
            local_context_provider=self._user_tool_local_context,
            remote_context_provider=self._user_tool_remote_context,
        )
        self.workspace_tabs.addTab(self.operation_runner_panel, "User Tools")

        self.workspace_area_splitter = QSplitter(Qt.Horizontal)
        self.workspace_area_splitter.setChildrenCollapsible(False)
        self.workspace_area_splitter.setHandleWidth(8)
        self.workspace_area_splitter.addWidget(self.workspace_tabs)
        self.workspace_area_splitter.addWidget(self.workspace_anchor_tabs)
        self.workspace_area_splitter.setSizes([1000, 0])
        self.workspace_area_splitter.splitterMoved.connect(lambda *_args: self.schedule_window_state_save())
        main_layout.addWidget(self.workspace_area_splitter, 1)
        QTimer.singleShot(0, self.install_editor_navigation_hotkeys)

        # Compact attachment strip. Hidden until the user attaches images/files.
        # This replaces the old "Attached images: none" text with visual chips.
        self.attachment_strip = QScrollArea()
        self.attachment_strip.setWidgetResizable(True)
        self.attachment_strip.setMaximumHeight(78)
        self.attachment_strip.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.attachment_strip.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.attachment_strip.setVisible(False)
        self.attachment_strip.setStyleSheet(
            "QScrollArea { background: #000711; border: 1px solid #12324a; border-radius: 8px; }"
        )
        self.attachment_strip_inner = QWidget()
        self.attachment_strip_layout = QHBoxLayout(self.attachment_strip_inner)
        self.attachment_strip_layout.setContentsMargins(6, 5, 6, 5)
        self.attachment_strip_layout.setSpacing(6)
        self.attachment_strip.setWidget(self.attachment_strip_inner)

        # Backward compatibility for older methods that reference image_label.
        self.image_label = QLabel("")
        self.image_label.setVisible(False)

        self.prime_editor = QPlainTextEdit()
        self.prime_editor.setPlainText(PRIME_PROMPT)
        self.prime_editor.setFont(QFont("Consolas", 9))
        self.prime_editor.setMaximumHeight(80)
        self.prime_editor.setVisible(False)
        main_layout.addWidget(self.prime_editor)

        self.bottom_controls_widget = QWidget()
        bottom_layout = QVBoxLayout(self.bottom_controls_widget)
        bottom_layout.setContentsMargins(0, 0, 0, 0)
        self.code_agent_composer_widget = QWidget(self.bottom_controls_widget)
        composer_layout = QVBoxLayout(self.code_agent_composer_widget)
        composer_layout.setContentsMargins(0, 0, 0, 0)
        bottom_layout.addWidget(self.code_agent_composer_widget)

        self.code_agent_actions_widget = QWidget(self.bottom_controls_widget)
        compact_actions = QHBoxLayout(self.code_agent_actions_widget)
        compact_actions.setContentsMargins(0, 0, 0, 0)
        compact_actions.setSpacing(6)

        def _small_action_button(icon_name, tooltip, callback, role="quiet"):
            btn = QPushButton()
            configure_button(
                btn,
                icon_name,
                tooltip=tooltip,
                role=role,
                icon_only=True,
            )
            btn.clicked.connect(callback)
            compact_actions.addWidget(btn)
            return btn

        _small_action_button(
            "cancel",
            "Cancel the active model/tool request",
            self.cancel_active_query,
            role="danger",
        )
        self.approve_editor_plan_btn = QPushButton("Approve Plan")
        self.approve_editor_plan_btn.setToolTip(
            "Approve the reviewed implementation plan and generate a code preview"
        )
        self.approve_editor_plan_btn.clicked.connect(self.approve_pending_editor_plan)
        self.approve_editor_plan_btn.setVisible(False)
        compact_actions.addWidget(self.approve_editor_plan_btn)
        self.apply_fix_compact_btn = _small_action_button(
            "check", "Apply the latest proposed editor fix/diff", self.apply_pending_editor_patch
        )
        _small_action_button("undo", "Undo the last applied project/editor change", self.undo_last_applied_changes)
        _small_action_button("clipboard", "Copy the last model prompt", self.copy_last_prompt)
        _small_action_button("document", "Copy the full conversation log", self.copy_full_log)

        # Pipeline saving is contextual now: the Pipelines tab owns pipeline management,
        # and generated answers can still populate this hidden menu when needed.
        self.workflow_action_btn = QToolButton(self.bottom_controls_widget)
        self.workflow_action_btn.setText("Pipeline")
        self.workflow_action_btn.setToolTip(
            "Pipeline actions are available from the Pipelines tab or contextual response actions."
        )
        self.workflow_action_btn.setPopupMode(QToolButton.InstantPopup)
        self.workflow_action_btn.setEnabled(False)
        self.workflow_action_btn.setVisible(False)
        self.add_editor_answer_workflow_menu = QMenu(self.workflow_action_btn)
        self.add_editor_answer_workflow_menu.aboutToShow.connect(
            self.refresh_editor_answer_workflow_menu
        )
        self.workflow_action_btn.setMenu(self.add_editor_answer_workflow_menu)
        self.add_editor_answer_workflow_btn = self.workflow_action_btn

        composer_layout.addWidget(self.attachment_strip)

        self.clarification_controls_widget = QWidget(self.code_agent_composer_widget)
        self.clarification_controls_layout = QHBoxLayout(self.clarification_controls_widget)
        self.clarification_controls_layout.setContentsMargins(6, 4, 6, 4)
        self.clarification_controls_layout.setSpacing(6)
        self.clarification_controls_widget.setStyleSheet(
            "QWidget { background-color: #000711; border: 1px solid #12324a; border-radius: 6px; }"
            "QPushButton { padding: 4px 10px; }"
            "QComboBox, QLineEdit { padding: 3px 6px; }"
        )
        self.clarification_controls_widget.setVisible(False)
        composer_layout.addWidget(self.clarification_controls_widget)

        code_agent_header = QHBoxLayout()
        code_agent_header.setContentsMargins(0, 0, 0, 0)
        self.code_prompt_options_toggle = QToolButton(self.bottom_controls_widget)
        self.code_prompt_options_toggle.setText("Chat")
        self.code_prompt_options_toggle.setCheckable(True)
        self.code_prompt_options_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.code_prompt_options_toggle.setAccessibleName("Show or hide chat and code agent composer")
        self.code_prompt_options_toggle.setToolTip("Show or hide the chat controls, code agent options, and message input")
        self.code_prompt_options_toggle.setMaximumWidth(78)
        self.code_prompt_options_toggle.setFixedHeight(28)
        code_agent_header.addWidget(self.code_prompt_options_toggle)
        code_agent_header.addWidget(self.code_agent_actions_widget)
        self.code_prompt_options_summary = QLabel(self.bottom_controls_widget)
        code_agent_header.addWidget(self.code_prompt_options_summary)
        code_agent_header.addStretch(1)
        self.toggle_bottom_controls_btn = QPushButton("Hide")
        configure_button(
            self.toggle_bottom_controls_btn,
            "chevron_down",
            text="Hide",
            tooltip="Hide the entire Chat and System Status panel",
            role="quiet",
        )
        self.toggle_bottom_controls_btn.setMaximumWidth(70)
        self.toggle_bottom_controls_btn.clicked.connect(self.toggle_bottom_controls_panel)
        code_agent_header.addWidget(self.toggle_bottom_controls_btn)
        bottom_layout.insertLayout(0, code_agent_header)

        self.code_prompt_profile_widget = QWidget(self.code_agent_composer_widget)
        prompt_profile_row = QHBoxLayout(self.code_prompt_profile_widget)
        prompt_profile_row.setContentsMargins(0, 0, 0, 0)
        prompt_profile_row.setSpacing(6)

        self.code_prompt_mode_box = QComboBox()
        for label, value in (
            ("Auto", "auto"),
            ("Ask", "ask"),
            ("Plan", "plan"),
            ("Edit", "edit"),
            ("Review", "review"),
        ):
            self.code_prompt_mode_box.addItem(label, value)
        self.code_prompt_mode_box.setToolTip(
            "Choose the requested outcome explicitly. Auto keeps natural-language inference enabled."
        )
        prompt_profile_row.addWidget(self.code_prompt_mode_box)

        self.code_prompt_scope_box = QComboBox()
        for label, value in (
            ("Auto scope", "auto"),
            ("Selection", "selection"),
            ("Current file", "file"),
            ("Folder", "folder"),
            ("Project", "project"),
            ("DCC session", "dcc"),
        ):
            self.code_prompt_scope_box.addItem(label, value)
        self.code_prompt_scope_box.setToolTip(
            "Set the maximum context boundary used for discovery and generation."
        )
        prompt_profile_row.addWidget(self.code_prompt_scope_box)

        self.code_prompt_depth_box = QComboBox()
        for label, value in (
            ("Fast", "fast"),
            ("Balanced", "balanced"),
            ("Deep", "deep"),
            ("Maximum quality", "maximum"),
        ):
            self.code_prompt_depth_box.addItem(label, value)
        self.code_prompt_depth_box.setToolTip(
            "Controls the model family member, reasoning effort, response detail, latency, and cost."
        )
        prompt_profile_row.addWidget(self.code_prompt_depth_box)

        self.code_prompt_permission_box = QComboBox()
        for label, value in (
            ("Read only", "read_only"),
            ("Preview changes", "preview"),
            ("Apply after review", "apply_after_review"),
            ("Automatic safe edits", "automatic_safe"),
        ):
            self.code_prompt_permission_box.addItem(label, value)
        self.code_prompt_permission_box.setToolTip(
            "Maximum mutation authority. Destructive and external actions always require separate approval."
        )
        prompt_profile_row.addWidget(self.code_prompt_permission_box)
        self.codex_manager_for_prompt_checkbox = QCheckBox("Codex plan once")
        self.codex_manager_for_prompt_checkbox.setChecked(False)
        self.codex_manager_for_prompt_checkbox.setToolTip(
            "Use Codex for planning and review in this project-edit prompt. "
            "Prompt context is sent to OpenAI when connected; otherwise the "
            "selected local model runs. This resets after Send."
        )
        prompt_profile_row.addWidget(self.codex_manager_for_prompt_checkbox)
        prompt_profile_row.addStretch(1)
        composer_layout.addWidget(self.code_prompt_profile_widget)

        for box, key, default in (
            (self.code_prompt_mode_box, "code_prompt_mode", "auto"),
            (self.code_prompt_scope_box, "code_prompt_scope", "auto"),
            (self.code_prompt_depth_box, "code_prompt_depth", "balanced"),
            (self.code_prompt_permission_box, "code_prompt_permission", "preview"),
        ):
            index = box.findData(self.settings.get(key, default))
            box.setCurrentIndex(index if index >= 0 else box.findData(default))

        def update_code_agent_summary(*_args):
            self.code_prompt_options_summary.setText(
                f"{self.code_prompt_mode_box.currentText()} · "
                f"{self.code_prompt_permission_box.currentText()}"
            )
            self.code_prompt_options_summary.setToolTip(
                " · ".join(box.currentText() for box in (
                    self.code_prompt_mode_box, self.code_prompt_scope_box,
                    self.code_prompt_depth_box, self.code_prompt_permission_box,
                ))
            )

        def toggle_code_agent_options(expanded: bool):
            self.code_agent_composer_widget.setVisible(expanded)
            self.code_agent_actions_widget.setVisible(expanded)
            self.code_prompt_options_toggle.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
            self.code_prompt_options_summary.setVisible(not expanded)
            self.settings["code_prompt_options_expanded"] = expanded
            try:
                self.service.settings.update(self.settings)
                self.service.save_settings()
            except Exception:
                pass

        self.code_prompt_options_toggle.toggled.connect(toggle_code_agent_options)
        for box in (self.code_prompt_mode_box, self.code_prompt_scope_box, self.code_prompt_depth_box, self.code_prompt_permission_box):
            box.currentIndexChanged.connect(update_code_agent_summary)
        update_code_agent_summary()
        expanded = bool(self.settings.get("code_prompt_options_expanded", True))
        self.code_prompt_options_toggle.blockSignals(True)
        self.code_prompt_options_toggle.setChecked(expanded)
        self.code_prompt_options_toggle.blockSignals(False)
        self.code_agent_composer_widget.setVisible(expanded)
        self.code_agent_actions_widget.setVisible(expanded)
        self.code_prompt_options_toggle.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        self.code_prompt_options_summary.setVisible(not expanded)

        def persist_code_prompt_profile(*_args):
            from tech_connector.services.code_prompt_profile_service import (
                normalize_code_prompt_profile,
            )

            profile = normalize_code_prompt_profile(
                {
                    "mode": self.code_prompt_mode_box.currentData(),
                    "scope": self.code_prompt_scope_box.currentData(),
                    "depth": self.code_prompt_depth_box.currentData(),
                    "permission": self.code_prompt_permission_box.currentData(),
                }
            )
            self.settings.update(
                {
                    "code_prompt_mode": profile.mode,
                    "code_prompt_scope": profile.scope,
                    "code_prompt_depth": profile.depth,
                    "code_prompt_permission": profile.permission,
                }
            )
            if (
                bool(self.settings.get("auto_select_openai_model_by_depth", True))
                and hasattr(self, "model_provider_box")
                and self.model_provider_box.currentData() == "openai"
            ):
                from tech_connector.services.code_prompt_profile_service import (
                    preferred_openai_model,
                )

                current_model = str(self.model_box.currentData() or "")
                current_name = current_model.partition(":")[2].lower()
                if not current_name or current_name.startswith(
                    ("gpt-6", "gpt-5.6", "gpt-5.3-codex")
                ):
                    preferred_model = "openai:" + preferred_openai_model(profile.depth)
                    preferred_index = self.model_box.findData(preferred_model)
                    if preferred_index >= 0:
                        self.model_box.setCurrentIndex(preferred_index)
            permission_index = self.code_prompt_permission_box.findData(profile.permission)
            if permission_index >= 0 and permission_index != self.code_prompt_permission_box.currentIndex():
                self.code_prompt_permission_box.blockSignals(True)
                self.code_prompt_permission_box.setCurrentIndex(permission_index)
                self.code_prompt_permission_box.blockSignals(False)
            try:
                self.service.settings.update(self.settings)
                self.service.save_settings()
            except Exception:
                pass
            try:
                self.update_unified_prompt_context_label()
            except Exception:
                pass

        for box in (
            self.code_prompt_mode_box,
            self.code_prompt_scope_box,
            self.code_prompt_depth_box,
            self.code_prompt_permission_box,
        ):
            box.currentIndexChanged.connect(persist_code_prompt_profile)

        input_row = QHBoxLayout()
        self.input = GrowingPromptEdit()
        set_ui_role(self.input, "composer")
        self.input.setPlaceholderText(
            "Ask anything. I’ll infer chat vs current file vs selection vs project search vs pipeline."
        )
        self.input.setToolTip(
            "One prompt line for everything: chat, editor questions, code edits, project search, DCC operations, and pipeline creation."
        )
        self.input.sendRequested.connect(self.send_message)
        self.input.textChangedString.connect(self.on_chat_input_text_changed)
        self.input.installEventFilter(self)
        input_row.addWidget(self.input, 1)
        send_btn = QPushButton("Send")
        configure_button(send_btn, "send", text="Send", tooltip="Send request", role="primary")
        send_btn.clicked.connect(self.send_message)
        input_row.addWidget(send_btn)

        self.voice_prompt_btn = QToolButton(self.code_agent_composer_widget)
        configure_button(
            self.voice_prompt_btn, "microphone", text="Voice",
            tooltip="Record a voice prompt; the editable transcript is inserted without sending",
            role="secondary",
        )
        self.voice_prompt_btn.setPopupMode(QToolButton.MenuButtonPopup)
        self.voice_prompt_btn.clicked.connect(self.toggle_voice_prompt_recording)
        voice_menu = QMenu(self.voice_prompt_btn)
        voice_menu.addAction("Record / stop microphone", self.toggle_voice_prompt_recording)
        voice_menu.addAction("Transcribe audio file…", self.transcribe_voice_prompt_file)
        voice_menu.addAction("Cancel recording", self.cancel_voice_prompt_recording)
        self.voice_prompt_btn.setMenu(voice_menu)
        input_row.addWidget(self.voice_prompt_btn)

        self.prioritize_open_file_context_checkbox = QCheckBox("Prioritize open files")
        self.prioritize_open_file_context_checkbox.setChecked(
            bool(self.settings.get("prioritize_open_file_context", False))
        )
        self.prioritize_open_file_context_checkbox.setToolTip(
            "Prioritize currently open editor files. Off still searches the indexed project; prompts like 'this file' or 'open files' still use them."
        )
        self.prioritize_open_file_context_checkbox.stateChanged.connect(
            self.on_prioritize_open_file_context_changed
        )
        input_row.addWidget(self.prioritize_open_file_context_checkbox)

        attach_file_btn = QPushButton("File")
        attach_file_btn.setToolTip("Attach files to the next prompt. Text/code files are included as searchable context.")
        configure_button(attach_file_btn, "paperclip", text="File", role="secondary")
        attach_file_btn.clicked.connect(self.attach_files)
        input_row.addWidget(attach_file_btn)

        paste_btn = QPushButton("Paste")
        paste_btn.setToolTip("Paste an image from the clipboard and attach it to the next prompt")
        configure_button(paste_btn, "clipboard", text="Paste", role="secondary")
        paste_btn.clicked.connect(self.paste_image_from_clipboard)
        input_row.addWidget(paste_btn)

        attach_btn = QPushButton("Image")
        attach_btn.setToolTip("Attach image files to the next prompt")
        configure_button(attach_btn, "image", text="Image", role="secondary")
        attach_btn.clicked.connect(self.attach_images)
        input_row.addWidget(attach_btn)
        composer_layout.addLayout(input_row)

        self.prompt_context_label = QLabel("Context: Chat • Project • Model")
        set_ui_role(self.prompt_context_label, "context")
        self.prompt_context_label.setToolTip(
            "Shows what context the unified prompt will use. Editor and selection context are inferred automatically."
        )
        self.prompt_context_label.setWordWrap(False)
        self.prompt_context_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self.live_process_label = QLabel("Working: Ready")
        set_ui_role(self.live_process_label, "context")
        self.live_process_label.setToolTip(
            "Shows the current Tech Connector operation, such as searching the project index, building context, routing, or waiting for the model."
        )
        self.live_process_label.setWordWrap(False)
        self.live_process_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self.bottom_system_status_widget = QWidget()
        self.bottom_system_status_widget.setObjectName("bottomSystemStatusWidget")
        self.bottom_system_status_widget.setStyleSheet(
            "QWidget#bottomSystemStatusWidget { background-color: #0c1016; border: 1px solid #273241; border-radius: 6px; }"
        )
        bottom_status_layout = QVBoxLayout(self.bottom_system_status_widget)
        bottom_status_layout.setContentsMargins(6, 5, 6, 5)
        bottom_status_layout.setSpacing(5)

        bottom_status_header = QHBoxLayout()
        bottom_status_header.setContentsMargins(0, 0, 0, 0)
        bottom_status_header.setSpacing(6)
        self.bottom_system_status_title = QLabel("System Status")
        self.bottom_system_status_title.setStyleSheet("font-weight: bold; color: #b9dcff;")
        self.bottom_system_status_title.setWordWrap(False)
        bottom_status_header.addWidget(self.bottom_system_status_title)
        self.bottom_system_status_detail = QLabel("routing • model • knowledge • DCC • VCS")
        self.bottom_system_status_detail.setStyleSheet("color: #8fb9c9; font-size: 11px;")
        self.bottom_system_status_detail.setWordWrap(False)
        bottom_status_header.addWidget(self.bottom_system_status_detail)
        bottom_status_header.addWidget(self.prompt_context_label, 2)
        bottom_status_header.addWidget(self.live_process_label, 2)
        self.bottom_system_status_toggle_btn = QPushButton("Hide details")
        configure_button(
            self.bottom_system_status_toggle_btn,
            "chevron_up",
            text="Hide details",
            role="quiet",
        )
        self.bottom_system_status_toggle_btn.setMaximumWidth(110)
        self.bottom_system_status_toggle_btn.setCheckable(True)
        self.bottom_system_status_toggle_btn.setChecked(True)
        bottom_status_header.addWidget(self.bottom_system_status_toggle_btn)
        bottom_status_layout.addLayout(bottom_status_header)

        self.bottom_status_details_widget = QWidget()
        bottom_status_details_layout = QVBoxLayout(self.bottom_status_details_widget)
        bottom_status_details_layout.setContentsMargins(0, 0, 0, 0)
        bottom_status_details_layout.setSpacing(4)
        bottom_status_details_layout.addWidget(self.active_model_label)
        bottom_status_details_layout.addWidget(self.model_requirement_label)
        bottom_status_details_layout.addWidget(self.status_cards_scroll)
        bottom_status_details_layout.addLayout(index_row)
        bottom_status_layout.addWidget(self.bottom_status_details_widget)

        def _toggle_bottom_status(checked, *, persist=True):
            self.bottom_status_details_widget.setVisible(bool(checked))
            self.bottom_system_status_toggle_btn.setText("Hide details" if checked else "Show details")
            self.bottom_system_status_toggle_btn.setIcon(
                icon("chevron_up" if checked else "chevron_down")
            )
            self.settings["show_system_status"] = bool(checked)
            # Window-state saving below persists this setting after the UI has
            # redrawn. Writing the full settings file here blocks every click.
            if persist:
                self.schedule_window_state_save()

        self.bottom_system_status_toggle_btn.toggled.connect(_toggle_bottom_status)
        initial_status_visible = bool(self.settings.get("show_system_status", False))
        self.bottom_system_status_toggle_btn.blockSignals(True)
        self.bottom_system_status_toggle_btn.setChecked(initial_status_visible)
        self.bottom_system_status_toggle_btn.blockSignals(False)
        _toggle_bottom_status(initial_status_visible, persist=False)
        bottom_layout.addWidget(self.bottom_system_status_widget)

        # ── Model & Safety collapsible bar ─────────────────────────────────
        self._model_safety_visible = False
        ms_toggle_row = QHBoxLayout()
        self._ms_toggle_btn = QPushButton("▶ Model & Safety")
        self._ms_toggle_btn.setFlat(True)
        self._ms_toggle_btn.setStyleSheet(
            "QPushButton { color: #6ab04c; font-size: 11px; text-align:left; padding:0 4px; }"
            "QPushButton:hover { color: #b9dcff; }"
        )
        self._ms_toggle_btn.setFixedHeight(20)
        self._ms_toggle_btn.clicked.connect(self._toggle_model_safety_bar)

        self._route_label = QLabel("")
        self._route_label.setStyleSheet(
            "color:#5a9a3a; font-size:10px; padding-left:8px;"
        )
        self._ms_toggle_btn.setVisible(False)
        self._route_label.setVisible(False)
        ms_toggle_row.addWidget(self._ms_toggle_btn)
        ms_toggle_row.addWidget(self._route_label, 1)
        # Model safety lives in AI → Model & Safety / Settings; keep controls hidden for routing state.
        # bottom_layout.addLayout(ms_toggle_row)

        self._ms_bar_widget = QWidget()
        self._ms_bar_widget.setVisible(False)
        ms_bar_layout = QHBoxLayout(self._ms_bar_widget)
        ms_bar_layout.setContentsMargins(4, 2, 4, 2)
        ms_bar_layout.setSpacing(16)

        self._chk_local_only = QCheckBox("Local model only")
        self._chk_allow_better = QCheckBox("Allow better model for complex tasks")
        self._chk_allow_better.setChecked(True)
        self._chk_allow_modifications = QCheckBox("Allow project modifications")
        self._chk_allow_modifications.setChecked(True)
        self._chk_require_confirm = QCheckBox("Require confirmation before changes")
        self._chk_require_confirm.setChecked(True)
        self._chk_tutorial_mode = QCheckBox("Tutorial / Guidance only")
        self._chk_tutorial_mode.setChecked(bool(self.settings.get("tutorial_mode", False)))
        self._chk_tutorial_mode.setToolTip(
            "Deliver step-by-step guidance, architecture, checks, and code snippets only. "
            "No project mutations."
        )
        self._chk_tutorial_mode.stateChanged.connect(self._apply_tutorial_mode_constraints)
        self._chk_github_search = QCheckBox("Allow GitHub / Community Tool Search")

        _ms_chk_style = "QCheckBox { color:#b9dcff; font-size:11px; } QCheckBox::indicator { width:13px; height:13px; }"
        for chk in (
                self._chk_local_only,
                self._chk_allow_better,
                self._chk_allow_modifications,
                self._chk_require_confirm,
                self._chk_tutorial_mode,
                self._chk_github_search,
        ):
            chk.setStyleSheet(_ms_chk_style)
            chk.stateChanged.connect(lambda *_args: self.schedule_window_state_save())
            ms_bar_layout.addWidget(chk)

        ms_bar_layout.addStretch(1)
        bottom_layout.addWidget(self._ms_bar_widget)
        # ── end Model & Safety bar ─────────────────────────────────────────

        main_layout.addWidget(self.bottom_controls_widget)
        self.bottom_controls_restore_widget = QWidget()
        bottom_controls_restore_layout = QHBoxLayout(
            self.bottom_controls_restore_widget
        )
        bottom_controls_restore_layout.setContentsMargins(0, 2, 0, 0)
        bottom_controls_restore_layout.addStretch(1)
        bottom_controls_restore_layout.addWidget(self.bottom_controls_restore_btn)
        main_layout.addWidget(self.bottom_controls_restore_widget)
        initial_bottom_visible = bool(self.settings.get("show_bottom_controls", True))
        self.bottom_controls_widget.setVisible(initial_bottom_visible)
        self.bottom_controls_restore_widget.setVisible(not initial_bottom_visible)
        self._apply_tutorial_mode_constraints()

        self.main_splitter.addWidget(main)
        self.main_splitter.setSizes([360, 1180])
        self.main_splitter.splitterMoved.connect(lambda *_args: self.schedule_window_state_save())
        root.addWidget(self.main_splitter, 1)
    def get_file_context(self, file_path: str):
        service = self._get_project_intelligence_service()
        return service.get_file_context(file_path) if service else None

    def search_project_files(self, query: str, limit: int = 10):
        service = self._get_project_intelligence_service()
        return service.search_project_files(query, limit) if service else []
    def _toggle_model_safety_bar(self):
        self._model_safety_visible = not self._model_safety_visible
        self._ms_bar_widget.setVisible(self._model_safety_visible)
        self._ms_toggle_btn.setText(
            ("▼" if self._model_safety_visible else "▶") + " Model & Safety"
        )

    def _ms_local_only(self) -> bool:
        return (
                getattr(self, "_chk_local_only", None) is not None
                and self._chk_local_only.isChecked()
        )

    def _ms_allow_better(self) -> bool:
        return (
                getattr(self, "_chk_allow_better", None) is None
                or self._chk_allow_better.isChecked()
        )

    def _ms_require_confirm(self) -> bool:
        return (
                getattr(self, "_chk_require_confirm", None) is None
                or self._chk_require_confirm.isChecked()
        )

    def _ms_tutorial_mode(self) -> bool:
        return (
                getattr(self, "_chk_tutorial_mode", None) is not None
                and self._chk_tutorial_mode.isChecked()
        )

    def _apply_tutorial_mode_constraints(self) -> None:
        if getattr(self, "_chk_allow_modifications", None) is None:
            return
        if self._ms_tutorial_mode():
            self._chk_allow_modifications.setChecked(False)
            self._chk_allow_modifications.setEnabled(False)
        else:
            self._chk_allow_modifications.setEnabled(True)
        self.schedule_window_state_save()

    def _ms_allow_modifications(self) -> bool:
        return (
                getattr(self, "_chk_allow_modifications", None) is None
                or self._chk_allow_modifications.isChecked()
        )

    def _ms_github_search(self) -> bool:
        return (
                getattr(self, "_chk_github_search", None) is not None
                and self._chk_github_search.isChecked()
        )

    def _update_route_label(self, route) -> None:
        """Update the small route-tier label shown next to the Model & Safety toggle."""
        if not hasattr(self, "_route_label"):
            return
        tier = getattr(route, "tier", "")
        model = getattr(route, "model", "") or "?"
        score = getattr(route, "complexity", "")
        score_str = f" | complexity {score}/10" if score != "" else ""
        self._route_label.setText(f"→ {tier} · {model}{score_str}")

    def on_github_tools_checkbox_changed(self, state):
        enabled = state == 2  # Qt.Checked is 2 in PySide6
        self.settings["search_github_tools_when_composing"] = enabled
        self.service.save_settings()
        self.append(
            f"\n[Composer Mode] Sourced GitHub tool composition is now {'ENABLED' if enabled else 'DISABLED'}.\n"
        )

    def open_file_location(self, path=None):
        path = path or getattr(self, "current_file_path", "")

        if not path:
            QMessageBox.information(self, "No file", "No file is currently open.")
            return

        p = Path(path).resolve()

        if not p.exists():
            QMessageBox.warning(self, "File Not Found", f"File does not exist:\n{p}")
            return

        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.parent)))

    def workspace_tab_titles(self):
        if hasattr(self, "workspace_tabs") and hasattr(self.workspace_tabs, "workspace_tab_titles"):
            return self.workspace_tabs.workspace_tab_titles()
        if not hasattr(self, "workspace_tabs"):
            return []
        return [self.workspace_tabs.tabText(i) for i in range(self.workspace_tabs.count())]

    def _find_workspace_tab(self, tab_name: str):
        tabs = getattr(self, "workspace_tabs", None)
        if tabs is None:
            return None
        target = tab_name.strip().lower()
        for index in range(tabs.count()):
            if tabs.tabText(index).strip().lower() == target:
                return tabs.widget(index)
        return None

    def _activate_workspace_tab(self, tab_name: str) -> bool:
        tabs = getattr(self, "workspace_tabs", None)
        if tabs is None:
            return False
        target = tab_name.strip().lower()
        for index in range(tabs.count()):
            if tabs.tabText(index).strip().lower() == target:
                tabs.setCurrentIndex(index)
                self.update_unified_prompt_context_label()
                return True
        return False

    def _ensure_visible_workspace_tab(self, tab_name: str) -> bool:
        if self._activate_workspace_tab(tab_name):
            return True
        self.set_workspace_tab_visible(tab_name, True)
        return self._activate_workspace_tab(tab_name)

    def _show_workspace_tab(self, tab_name: str, cache_name: str, builder) -> None:
        interaction_started = time.perf_counter()
        tabs = getattr(self, "workspace_tabs", None)
        if tabs is None:
            return

        existing = self._find_workspace_tab(tab_name)
        if existing is not None:
            # A restored/reattached tab can outlive its Python cache attribute.
            # Rebind it so cross-workspace features do not
            # incorrectly treat the visible editor as disconnected.
            if getattr(self, cache_name, None) is None:
                setattr(self, cache_name, existing)
            self._ensure_visible_workspace_tab(tab_name)
            try:
                from tech_connector.services.ui_performance_service import observe_ui_latency

                observe_ui_latency(
                    "workspace.tab_switch",
                    (time.perf_counter() - interaction_started) * 1000.0,
                )
            except Exception:
                pass
            return

        if self._ensure_visible_workspace_tab(tab_name):
            return

        widget = getattr(self, cache_name, None)
        if widget is None:
            widget = builder()
            setattr(self, cache_name, widget)
            if widget is None:
                return

        index = self.workspace_tabs.addTab(widget, tab_name)
        self.workspace_tabs.setCurrentIndex(index)
        self.schedule_window_state_save()
        try:
            from tech_connector.services.ui_performance_service import observe_ui_latency

            metric = "garden.interaction" if tab_name == "The Garden" else "workspace.tab_switch"
            budget = 750.0 if metric == "garden.interaction" else None
            observe_ui_latency(
                metric,
                (time.perf_counter() - interaction_started) * 1000.0,
                budget_ms=budget,
            )
        except Exception:
            pass

    def _build_the_kingdom_workspace_tab(self):
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(7)

        header_row = QHBoxLayout()
        header = QLabel("Play & Build  ·  The Garden")
        header.setStyleSheet("font-weight: 700; color: #e9f5ff; font-size: 15px;")
        header_row.addWidget(header)
        self.kingdom_mode_badge = QLabel("EDIT READY")
        self.kingdom_mode_badge.setStyleSheet(
            "background:#123029; color:#63f2ad; border:1px solid #246b53; "
            "border-radius:9px; padding:2px 8px; font-size:10px; font-weight:700;"
        )
        header_row.addWidget(self.kingdom_mode_badge)
        header_row.addStretch(1)
        layout.addLayout(header_row)

        subtitle = QLabel("Garden edits one level document. Play launches its saved .tcscene as an isolated runtime copy.")
        subtitle.setStyleSheet("color:#91a8ba; font-size:11px;")
        layout.addWidget(subtitle)

        action_row = QHBoxLayout()
        garden_btn = QPushButton("Edit Level in Garden")
        garden_btn.setToolTip("Open the authoritative asset and level editing viewport.")
        garden_btn.clicked.connect(self.open_garden_workspace_tab)

        sync_btn = QPushButton("Sync Changes")
        sync_btn.setToolTip("Save the Garden level and publish changed chunks to a connected playtest.")
        sync_btn.clicked.connect(self._save_and_sync_garden_level)

        play_btn = QPushButton("▶  Play Current Level")
        play_btn.setObjectName("primaryAction")
        play_btn.setToolTip("Save the Garden level and launch that exact .tcscene in Play In Editor.")
        play_btn.clicked.connect(self._play_current_garden_level)

        stop_btn = QPushButton("Stop")
        stop_btn.setToolTip("Stop an active runtime session.")
        stop_btn.clicked.connect(self.stop_tc_play_in_editor)
        stop_btn.setEnabled(False)
        self.kingdom_play_btn = play_btn
        self.kingdom_stop_btn = stop_btn

        build_player_btn = QPushButton("Package…")
        build_player_btn.setToolTip("Build a standalone runtime player from this scene.")
        build_player_btn.clicked.connect(self.build_tc_windows_player)

        engine_btn = QPushButton("Console")
        engine_btn.setToolTip("Open advanced runtime diagnostics and command controls.")
        engine_btn.clicked.connect(lambda: self._ensure_visible_workspace_tab("Editor"))

        action_row.addWidget(garden_btn)
        action_row.addWidget(sync_btn)
        action_row.addWidget(play_btn)
        action_row.addWidget(stop_btn)
        action_row.addWidget(build_player_btn)
        action_row.addWidget(engine_btn)
        action_row.addStretch(1)
        layout.addLayout(action_row)

        self.kingdom_level_label = QLabel("Level: No Garden level connected")
        self.kingdom_level_label.setStyleSheet(
            "background:#0b141d; color:#b9d6e8; border:1px solid #1d3242; border-radius:4px; padding:6px 9px;"
        )
        layout.addWidget(self.kingdom_level_label)

        workspace = QSplitter(Qt.Horizontal, container)
        workspace.setChildrenCollapsible(False)

        hierarchy_panel = QFrame(workspace)
        hierarchy_layout = QVBoxLayout(hierarchy_panel)
        hierarchy_layout.setContentsMargins(7, 7, 7, 7)
        hierarchy_layout.addWidget(QLabel("WORLD OUTLINER"))
        self.kingdom_world_outliner = QTreeWidget(hierarchy_panel)
        self.kingdom_world_outliner.setHeaderLabels(["Actor", "Type", "State"])
        self.kingdom_world_outliner.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.kingdom_world_outliner.setContextMenuPolicy(Qt.CustomContextMenu)
        self.kingdom_world_outliner.customContextMenuRequested.connect(self._show_kingdom_outliner_context_menu)
        self.kingdom_world_outliner.setAccessibleName("Garden level world outliner")
        self.kingdom_world_outliner.setAccessibleDescription(
            "Actors in the level document shared with Garden. Select an actor to inspect and edit it."
        )
        self.kingdom_world_outliner.setMinimumWidth(210)
        hierarchy_layout.addWidget(self.kingdom_world_outliner, 1)
        workspace.addWidget(hierarchy_panel)

        viewport_panel = QFrame(workspace)
        viewport_panel.setObjectName("kingdomViewportPanel")
        viewport_layout = QVBoxLayout(viewport_panel)
        viewport_layout.setContentsMargins(0, 0, 0, 0)
        viewport_toolbar_widget = QWidget(viewport_panel)
        viewport_toolbar = QHBoxLayout(viewport_toolbar_widget)
        viewport_toolbar.setContentsMargins(8, 5, 8, 5)
        viewport_toolbar.addWidget(QLabel("LEVEL VIEWPORT"))

        for label, action, tooltip in (
            ("Undo", "undo", "Undo the last shared level edit (Ctrl+Z)."),
            ("Redo", "redo", "Redo the last shared level edit (Ctrl+Y)."),
        ):
            button = QPushButton(label, viewport_panel)
            button.setToolTip(tooltip)
            button.clicked.connect(lambda _checked=False, value=action: self._run_kingdom_editor_action(value))
            viewport_toolbar.addWidget(button)

        self.kingdom_editor_mode_buttons = {}
        for label, mode, shortcut in (
            ("Select", "select", "Q"), ("Move", "translate", "W"),
            ("Rotate", "rotate", "E"), ("Scale", "scale", "R"),
        ):
            button = QPushButton(label, viewport_panel)
            button.setCheckable(True)
            button.setToolTip(f"{label} actors directly in this viewport ({shortcut}).")
            button.clicked.connect(lambda _checked=False, value=mode: self._set_kingdom_editor_mode(value))
            self.kingdom_editor_mode_buttons[mode] = button
            viewport_toolbar.addWidget(button)
        self.kingdom_editor_mode_buttons["select"].setChecked(True)

        self.kingdom_editor_axis_buttons = {}
        for axis in ("X", "Y", "Z"):
            button = QPushButton(axis, viewport_panel)
            button.setCheckable(True)
            button.setFixedWidth(28)
            button.setToolTip(f"Constrain the active transform to world {axis} ({axis}).")
            button.clicked.connect(
                lambda checked=False, value=axis.lower(): self._set_kingdom_editor_axis(value if checked else "")
            )
            self.kingdom_editor_axis_buttons[axis.lower()] = button
            viewport_toolbar.addWidget(button)

        self.kingdom_orientation_combo = QComboBox(viewport_panel)
        self.kingdom_orientation_combo.setToolTip("Transform in world or selected-actor local coordinates.")
        self.kingdom_orientation_combo.addItem("World", "world")
        self.kingdom_orientation_combo.addItem("Local", "local")
        self.kingdom_orientation_combo.addItem("Parent", "parent")
        self.kingdom_orientation_combo.currentIndexChanged.connect(
            lambda _index: self._set_kingdom_editor_orientation(
                str(self.kingdom_orientation_combo.currentData() or "world")
            )
        )
        viewport_toolbar.addWidget(self.kingdom_orientation_combo)

        self.kingdom_pivot_combo = QComboBox(viewport_panel)
        self.kingdom_pivot_combo.setToolTip("Choose the pivot used by the Garden transform gizmo.")
        for label, value in (("Pivot: Object", "object"), ("Pivot: Selection", "selection"), ("Pivot: World", "world"), ("Pivot: Custom", "custom")):
            self.kingdom_pivot_combo.addItem(label, value)
        self.kingdom_pivot_combo.currentIndexChanged.connect(
            lambda _index: self._set_kingdom_editor_pivot(str(self.kingdom_pivot_combo.currentData() or "object"))
        )
        viewport_toolbar.addWidget(self.kingdom_pivot_combo)
        center_pivot_btn = QPushButton("Center Pivot", viewport_panel)
        center_pivot_btn.setToolTip("Move the custom pivot to the selected actor or selection center.")
        center_pivot_btn.clicked.connect(self._center_kingdom_editor_pivot)
        viewport_toolbar.addWidget(center_pivot_btn)

        self.kingdom_snap_target_combo = QComboBox(viewport_panel)
        self.kingdom_snap_target_combo.setToolTip("Snap transforms by increment, grid position, scene vertex, or rendered surface.")
        for label, value in (("Increment", "increment"), ("Grid", "grid"), ("Vertex", "vertex"), ("Surface", "surface")):
            self.kingdom_snap_target_combo.addItem(label, value)
        self.kingdom_snap_target_combo.currentIndexChanged.connect(
            lambda _index: self._set_kingdom_editor_snap_target(
                str(self.kingdom_snap_target_combo.currentData() or "increment")
            )
        )
        viewport_toolbar.addWidget(self.kingdom_snap_target_combo)

        self.kingdom_snap_combo = QComboBox(viewport_panel)
        self.kingdom_snap_combo.setToolTip("Snap move/rotation units and scale percentages.")
        for label, increment in (("Snap Off", 0.0), ("Snap 1", 1.0), ("Snap 5", 5.0), ("Snap 10", 10.0), ("Snap 50", 50.0)):
            self.kingdom_snap_combo.addItem(label, increment)
        self.kingdom_snap_combo.currentIndexChanged.connect(
            lambda _index: self._set_kingdom_editor_snap(
                float(self.kingdom_snap_combo.currentData() or 0.0)
            )
        )
        viewport_toolbar.addWidget(self.kingdom_snap_combo)

        duplicate_btn = QPushButton("Duplicate", viewport_panel)
        duplicate_btn.setToolTip("Duplicate the selected actor (Ctrl+D).")
        duplicate_btn.clicked.connect(lambda: self._run_kingdom_editor_action("duplicate"))
        viewport_toolbar.addWidget(duplicate_btn)
        delete_btn = QPushButton("Delete", viewport_panel)
        delete_btn.setToolTip("Delete the selected actor; Undo restores it (Delete).")
        delete_btn.clicked.connect(lambda: self._run_kingdom_editor_action("delete"))
        viewport_toolbar.addWidget(delete_btn)

        from tech_connector.game_engine.rendering.lighting_profile_service import lighting_profile_groups

        viewport_toolbar.addWidget(QLabel("Lighting:"))
        self.kingdom_lighting_combo = QComboBox(viewport_panel)
        self.kingdom_lighting_combo.setAccessibleName("Garden lighting profile")
        for category, profiles in lighting_profile_groups():
            for profile in profiles:
                self.kingdom_lighting_combo.addItem(
                    f"{category} — {profile.display_name}", profile.profile_id
                )
                self.kingdom_lighting_combo.setItemData(
                    self.kingdom_lighting_combo.count() - 1, profile.description, Qt.ToolTipRole
                )
        self._kingdom_lighting_profile = str(
            self.settings.get("kingdom_lighting_profile") or "daylight"
        )
        selected_profile = self.kingdom_lighting_combo.findData(self._kingdom_lighting_profile)
        self.kingdom_lighting_combo.setCurrentIndex(max(0, selected_profile))
        self._kingdom_lighting_display_name = self.kingdom_lighting_combo.currentText().split(" — ", 1)[-1]
        self.kingdom_lighting_combo.currentIndexChanged.connect(
            lambda _index: self._set_kingdom_lighting_profile(
                str(self.kingdom_lighting_combo.currentData() or "daylight")
            )
        )
        viewport_toolbar.addWidget(self.kingdom_lighting_combo)

        self.kingdom_view_mode_combo = QComboBox(viewport_panel)
        self.kingdom_view_mode_combo.setAccessibleName("Garden viewport shading mode")
        for label, mode in (("Lit", "lit"), ("Unlit", "unlit"), ("Lighting Only", "lighting_only")):
            self.kingdom_view_mode_combo.addItem(label, mode)
        saved_view_mode = str(self.settings.get("kingdom_view_mode") or "lit")
        if saved_view_mode not in {"lit", "unlit", "lighting_only"}:
            saved_view_mode = "lit"
        self.kingdom_view_mode_combo.setCurrentIndex(
            max(0, self.kingdom_view_mode_combo.findData(saved_view_mode))
        )
        self.kingdom_view_mode_combo.setToolTip("Change the editor visualization without modifying the level.")
        self.kingdom_view_mode_combo.currentIndexChanged.connect(
            lambda _index: self._set_kingdom_view_mode(
                str(self.kingdom_view_mode_combo.currentData() or "lit")
            )
        )
        viewport_toolbar.addWidget(self.kingdom_view_mode_combo)

        self.kingdom_exposure_combo = QComboBox(viewport_panel)
        self.kingdom_exposure_combo.setAccessibleName("Garden viewport exposure")
        for label, multiplier in (("½×", 0.5), ("1×", 1.0), ("1½×", 1.5), ("2×", 2.0)):
            self.kingdom_exposure_combo.addItem(f"Exposure {label}", multiplier)
        saved_exposure = float(self.settings.get("kingdom_viewport_exposure", 1.0) or 1.0)
        exposure_index = self.kingdom_exposure_combo.findData(saved_exposure)
        self.kingdom_exposure_combo.setCurrentIndex(exposure_index if exposure_index >= 0 else 1)
        self.kingdom_exposure_combo.currentIndexChanged.connect(
            lambda _index: self._set_kingdom_viewport_exposure(
                float(self.kingdom_exposure_combo.currentData() or 1.0)
            )
        )
        viewport_toolbar.addWidget(self.kingdom_exposure_combo)

        self.kingdom_grid_toggle = QCheckBox("Grid", viewport_panel)
        self.kingdom_grid_toggle.setChecked(bool(self.settings.get("kingdom_show_grid", True)))
        self.kingdom_grid_toggle.toggled.connect(self._set_kingdom_grid_visible)
        viewport_toolbar.addWidget(self.kingdom_grid_toggle)

        frame_level_btn = QPushButton("Frame", viewport_panel)
        frame_level_btn.setToolTip("Frame the complete level in the runtime camera.")
        frame_level_btn.clicked.connect(self._frame_kingdom_level)
        viewport_toolbar.addWidget(frame_level_btn)
        viewport_toolbar.addStretch(1)
        self.kingdom_viewport_status = QLabel("Waiting for a Garden level")
        self.kingdom_viewport_status.setStyleSheet("color:#7fd7ff; font-size:10px;")
        viewport_toolbar.addWidget(self.kingdom_viewport_status)
        viewport_toolbar_widget.setMinimumWidth(viewport_toolbar.sizeHint().width())
        viewport_toolbar_widget.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Preferred)
        viewport_toolbar_scroll = QScrollArea(viewport_panel)
        viewport_toolbar_scroll.setWidgetResizable(True)
        viewport_toolbar_scroll.setFrameShape(QFrame.NoFrame)
        viewport_toolbar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        viewport_toolbar_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        viewport_toolbar_scroll.setFixedHeight(42)
        viewport_toolbar_scroll.setWidget(viewport_toolbar_widget)
        viewport_layout.addWidget(viewport_toolbar_scroll)
        try:
            from tech_connector.ui.three_d_gpu_viewport import ThreeDGpuViewport

            self.kingdom_runtime_viewport = ThreeDGpuViewport(viewport_panel)
            self.kingdom_runtime_viewport.setAccessibleName("Garden editable level viewport")
            self.kingdom_runtime_viewport.setAccessibleDescription(
                "Editable rendered view of the authoritative level shared with Garden. Alt-left or right drag orbits, middle drag pans, and the wheel zooms."
            )
            self.kingdom_runtime_viewport.setMinimumSize(440, 300)
            self.kingdom_runtime_viewport.set_lighting_profile(
                self._kingdom_lighting_profile
            )
            self.kingdom_runtime_viewport.set_viewport_mode(saved_view_mode)
            self.kingdom_runtime_viewport.set_viewport_exposure(saved_exposure)
            self.kingdom_runtime_viewport.set_grid_visible(self.kingdom_grid_toggle.isChecked())
            self.kingdom_runtime_viewport.set_editor_mode("select")
            self.kingdom_runtime_viewport.editor_selection_requested.connect(self._select_kingdom_actor)
            self.kingdom_runtime_viewport.editor_multi_selection_requested.connect(self._select_kingdom_actors)
            self.kingdom_runtime_viewport.editor_transform_requested.connect(self._apply_kingdom_viewport_transform)
            self.kingdom_runtime_viewport.editor_action_requested.connect(self._run_kingdom_editor_action)
            backend_failed = getattr(self.kingdom_runtime_viewport, "backend_failed", None)
            if backend_failed is not None and hasattr(backend_failed, "connect"):
                backend_failed.connect(self._show_kingdom_preview_failure)
            last_error = str(getattr(self.kingdom_runtime_viewport, "last_error", "") or "")
            if last_error:
                self._show_kingdom_preview_failure(last_error)
            viewport_layout.addWidget(self.kingdom_runtime_viewport, 1)
        except Exception as exc:
            self.kingdom_runtime_viewport = None
            unavailable = QLabel(
                "Runtime preview is unavailable on this graphics backend.\n"
                "Level editing remains available in Garden.\n\n" + str(exc)
            )
            unavailable.setAlignment(Qt.AlignCenter)
            unavailable.setStyleSheet("background:#05090d; color:#8fa5b5; padding:24px;")
            viewport_layout.addWidget(unavailable, 1)
        workspace.addWidget(viewport_panel)

        details_panel = QFrame(workspace)
        details_layout = QVBoxLayout(details_panel)
        details_layout.setContentsMargins(8, 7, 8, 7)
        details_layout.addWidget(QLabel("DETAILS · SHARED WITH GARDEN"))
        self.kingdom_details_title = QLabel("Nothing selected")
        self.kingdom_details_title.setStyleSheet("color:#e7f6ff; font-weight:700; font-size:13px;")
        details_layout.addWidget(self.kingdom_details_title)
        self.kingdom_details_body = QLabel(
            "Select an actor in the Outliner or viewport. Transform and component edits update the same level document used by Garden."
        )
        self.kingdom_details_body.setWordWrap(True)
        self.kingdom_details_body.setStyleSheet("color:#91a8ba;")
        details_layout.addWidget(self.kingdom_details_body)
        try:
            from tech_connector.ui.game_engine.engine_workspace import ActorDetailsPanel
            self.kingdom_actor_details = ActorDetailsPanel(self._garden_viewer_widget(), details_panel)
            self.kingdom_actor_details.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            details_scroll = QScrollArea(details_panel)
            details_scroll.setWidgetResizable(True)
            details_scroll.setFrameShape(QFrame.NoFrame)
            details_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            details_scroll.setWidget(self.kingdom_actor_details)
            details_layout.addWidget(details_scroll, 1)
            self.kingdom_actor_details.apply_button.clicked.connect(
                lambda: QTimer.singleShot(0, self._sync_kingdom_preview_from_garden)
            )
        except Exception:
            self.kingdom_actor_details = None
            details_layout.addStretch(1)
        details_panel.setMinimumWidth(220)
        workspace.addWidget(details_panel)
        workspace.setStretchFactor(0, 0)
        workspace.setStretchFactor(1, 1)
        workspace.setStretchFactor(2, 0)
        workspace.setSizes([230, 900, 260])
        layout.addWidget(workspace, 1)

        def _inspect_runtime_actor():
            item = self.kingdom_world_outliner.currentItem()
            if item is None:
                return
            actor_ids = [
                str(selected.data(0, Qt.UserRole) or "")
                for selected in self.kingdom_world_outliner.selectedItems()
                if str(selected.data(0, Qt.UserRole) or "")
            ]
            viewer = self._garden_viewer_widget()
            setter = getattr(viewer, "set_selected_level_actor_ids", None)
            if actor_ids and callable(setter):
                primary_id = str(item.data(0, Qt.UserRole) or actor_ids[-1])
                setter(actor_ids, primary_id=primary_id)
                preview_selection = getattr(getattr(self, "kingdom_runtime_viewport", None), "set_editor_selection", None)
                if callable(preview_selection):
                    preview_selection(primary_id, actor_ids)
            self.kingdom_details_title.setText(item.text(0))
            self.kingdom_details_body.setText(
                f"Type: {item.text(1) or 'Scene object'}\n\n"
                "Authoring source: Garden level document\n"
                "Play source: isolated saved runtime snapshot"
            )
            inspector = getattr(self, "kingdom_actor_details", None)
            if inspector is not None:
                inspector.request_refresh()
            self._update_kingdom_editor_spatial_context()

        self.kingdom_world_outliner.itemSelectionChanged.connect(_inspect_runtime_actor)

        advanced_toggle = QPushButton("Advanced Runtime Commands  ›")
        advanced_toggle.setCheckable(True)
        advanced_toggle.setToolTip("Show the low-level command field. Most users do not need this.")
        layout.addWidget(advanced_toggle)
        advanced_panel = QWidget(container)
        advanced_layout = QVBoxLayout(advanced_panel)
        advanced_layout.setContentsMargins(0, 0, 0, 0)
        command_row = QHBoxLayout()
        command_label = QLabel("Runtime Command:")
        command_row.addWidget(command_label)
        command = QLineEdit()
        command.setPlaceholderText("engine.create_game_experience('my_world', ['realistic_simulation'])")
        command_row.addWidget(command, 1)
        run_btn = QPushButton("Run")
        run_btn.setToolTip("Execute a runtime command in the shared editor engine console context.")

        def _run_command():
            text = command.text().strip()
            if not text:
                return
            editor_input = getattr(self, "engine_console_input", None)
            if editor_input is not None:
                editor_input.setPlainText(text)
            self.execute_engine_console()

        run_btn.clicked.connect(_run_command)
        command_row.addWidget(run_btn)
        advanced_layout.addLayout(command_row)

        hint = QLabel("Output is shown in the shared Engine Console panel on the Editor tab.")
        hint.setStyleSheet("color: #84b5ff; font-size: 11px;")
        advanced_layout.addWidget(hint)
        advanced_panel.setVisible(False)
        advanced_toggle.toggled.connect(advanced_panel.setVisible)
        advanced_toggle.toggled.connect(
            lambda checked: advanced_toggle.setText("Advanced Runtime Commands  ⌄" if checked else "Advanced Runtime Commands  ›")
        )
        layout.addWidget(advanced_panel)
        self._update_kingdom_level_context()
        self._kingdom_last_editor_revision = -1
        self.kingdom_editor_sync_timer = QTimer(container)
        self.kingdom_editor_sync_timer.setInterval(160)
        self.kingdom_editor_sync_timer.timeout.connect(self._sync_kingdom_editor_if_changed)
        self.kingdom_editor_sync_timer.start()
        QTimer.singleShot(0, self._sync_kingdom_preview_from_garden)
        return container

    def _build_assets_workspace_tab(self):
        from tech_connector.services.project_directory_service import resolve_project_directories
        from tech_connector.ui.game_engine.asset_browser import AssetBrowserWidget
        from tech_connector.ui.game_engine.asset_editor_routing import AssetEditorRouter

        directories = resolve_project_directories(getattr(self, "settings", {}) or {})
        browser = AssetBrowserWidget(
            directories.game_project,
            parent=self,
            defer_initial_refresh=True,
        )
        router = AssetEditorRouter()
        router.register("garden", "Garden", self._open_asset_in_garden)
        specialized_routes = {"garden", "ophanim", "texture", "media", "code_graph", "generic"}
        editor_ids = {
            descriptor.editor_id for descriptor in browser.registry.all()
            if descriptor.editor_id not in specialized_routes
        }
        for editor_id in sorted(editor_ids):
            router.register(editor_id, "Asset Editor", self._open_asset_in_dedicated_editor)
        router.register("ophanim", "Ophanim", self._open_asset_in_ophanim)
        router.register("texture", "Ophanim", self._open_asset_in_ophanim)
        router.register("media", "Ophanim", self._open_asset_in_ophanim)
        router.register("code_graph", "Editor", self._open_asset_in_code_editor)
        for editor_id in ("generic",):
            router.register(editor_id, "Assets", self._open_asset_in_assets_inspector)
        self.asset_editor_router = router
        browser.assetActivated.connect(self._open_asset_from_browser)
        browser.assetPlacementRequested.connect(self._place_asset_from_browser)
        browser.statusMessage.connect(self._show_asset_browser_status)
        self.asset_browser = browser
        return browser

    def _ensure_assets_workspace_loaded(self) -> bool:
        """Hydrate the Content Browser once, after its placeholder can paint."""

        if bool(getattr(self, "_assets_workspace_tab_loaded", False)):
            return True
        if bool(getattr(self, "_assets_workspace_tab_loading", False)):
            return False
        self._assets_workspace_tab_loading = True
        placeholder = getattr(self, "_assets_workspace_tab", None)
        try:
            browser = self._build_assets_workspace_tab()
            replaced = False
            for container in (
                getattr(self, "workspace_tabs", None),
                getattr(self, "workspace_anchor_tabs", None),
            ):
                if container is None:
                    continue
                for index in range(container.count()):
                    if container.widget(index) is placeholder or container.tabText(index) == "Assets":
                        was_current = container.currentIndex() == index
                        container.removeTab(index)
                        container.insertTab(index, browser, "Assets")
                        if was_current:
                            container.setCurrentIndex(index)
                        replaced = True
                        break
                if replaced:
                    break
            if not replaced:
                return False
            self._assets_workspace_tab = browser
            self._assets_workspace_tab_loaded = True
            if placeholder is not None and placeholder is not browser:
                placeholder.deleteLater()
            QTimer.singleShot(0, browser.refresh_async)
            return True
        finally:
            self._assets_workspace_tab_loading = False

    def _show_asset_browser_status(self, message: str) -> None:
        text = str(message or "")
        if not text:
            return
        status = getattr(self, "status_label", None)
        if status is not None and hasattr(status, "setText"):
            status.setText(text)
        append = getattr(self, "append", None)
        if callable(append):
            append(f"\n[Assets] {text}\n")

    def _open_asset_from_browser(self, path: str, type_id: str, _asset_id: str = "") -> None:
        source = str(path or "")
        kind = str(type_id or "")
        if not source:
            return
        browser = getattr(self, "asset_browser", None)
        descriptor = browser.registry.descriptor(kind) if browser is not None else None
        router = getattr(self, "asset_editor_router", None)
        if descriptor is None or router is None:
            self._show_asset_browser_status(f"No editor route is registered for {Path(source).name}.")
            return
        receipt = router.open(source, descriptor, _asset_id)
        self._show_asset_browser_status(receipt.message)

    def _place_asset_from_browser(self, path: str, type_id: str, asset_id: str = "") -> bool:
        self.open_garden_workspace_tab()
        viewer = self._garden_viewer_widget()
        place = getattr(viewer, "place_asset_from_browser", None)
        if not callable(place):
            self._show_asset_browser_status("Garden is not ready to place this asset yet.")
            return False
        placed = bool(place({
            "path": str(path or ""),
            "type_id": str(type_id or ""),
            "asset_id": str(asset_id or ""),
            "name": Path(str(path or "Asset")).name,
        }))
        if placed:
            self._show_asset_browser_status(f"Placed {Path(path).name} in the current Garden level.")
        return placed

    def _open_asset_in_garden(self, path: str, descriptor, asset_id: str) -> bool:
        self.open_garden_workspace_tab()
        viewer = self._garden_viewer_widget()
        if viewer is None:
            return False
        if descriptor.type_id == "tc.level":
            loaded, _message = viewer.load_federated_scene_file(path, interactive=True)
            return bool(loaded)
        if hasattr(viewer, "select_asset_for_authoring"):
            return bool(viewer.select_asset_for_authoring(path, descriptor.type_id, asset_id))
        return True

    def _open_asset_in_ophanim(self, path: str, descriptor, _asset_id: str) -> bool:
        self.open_ophanim_workspace_tab()
        editor = getattr(self, "_ophanim_workspace_tab", None)
        if editor is None:
            return False
        loader_name = "load_project_file" if descriptor.type_id == "tc.image_project" else "load_image"
        loader = getattr(editor, loader_name, None)
        return bool(loader(path)) if callable(loader) else False

    def _open_asset_in_code_editor(self, path: str, _descriptor, _asset_id: str) -> bool:
        if not hasattr(self, "open_file_at_line"):
            return False
        self.open_file_at_line(path, 1)
        return True

    def _open_asset_in_assets_inspector(self, _path: str, _descriptor, _asset_id: str) -> bool:
        self._ensure_visible_workspace_tab("Assets")
        return True

    def _build_asset_editor_workspace_tab(self):
        from tech_connector.ui.game_engine.asset_editor_workspace import DedicatedAssetEditor

        browser = getattr(self, "asset_browser", None)
        if browser is None:
            self._ensure_assets_workspace_loaded()
            browser = getattr(self, "asset_browser", None)
        if browser is None:
            return None
        editor = DedicatedAssetEditor(
            browser.project_root, browser.database, browser.registry, parent=self
        )
        editor.previewRequested.connect(self._preview_asset_from_dedicated_editor)
        editor.locateRequested.connect(self._locate_asset_in_browser)
        editor.statusMessage.connect(self._show_asset_browser_status)
        self.dedicated_asset_editor = editor
        return editor

    def _open_asset_in_dedicated_editor(self, _path: str, _descriptor, asset_id: str) -> bool:
        self._show_workspace_tab(
            "Asset Editor", "_asset_editor_workspace_tab", self._build_asset_editor_workspace_tab
        )
        editor = getattr(self, "dedicated_asset_editor", None)
        return bool(editor and editor.open_asset(asset_id))

    def _preview_asset_from_dedicated_editor(self, path: str, type_id: str, asset_id: str) -> None:
        browser = getattr(self, "asset_browser", None)
        descriptor = browser.registry.descriptor(type_id) if browser is not None else None
        if descriptor is None:
            return
        if type_id in {"tc.texture", "tc.video", "tc.image_project"}:
            self._open_asset_in_ophanim(path, descriptor, asset_id)
        else:
            self.open_garden_workspace_tab()
            viewer = self._garden_viewer_widget()
            placeable = {
                "tc.static_mesh", "tc.skeletal_mesh", "tc.prefab", "tc.effect_system",
                "tc.simulation_profile", "tc.audio_clip", "tc.behavior", "tc.gameplay_graph",
            }
            if viewer is not None and type_id in placeable and hasattr(viewer, "place_asset_from_browser"):
                self._place_asset_from_browser(path, type_id, asset_id)
            else:
                self._open_asset_in_garden(path, descriptor, asset_id)

    def _locate_asset_in_browser(self, asset_id: str) -> None:
        from tech_connector.ui.game_engine.asset_browser import ASSET_ID_ROLE

        self._ensure_assets_workspace_loaded()
        self._ensure_visible_workspace_tab("Assets")
        browser = getattr(self, "asset_browser", None)
        if browser is None:
            return
        browser.search_edit.clear()
        browser.set_family_filter("")
        browser.set_folder_filter("")
        for index in range(browser.asset_tree.topLevelItemCount()):
            item = browser.asset_tree.topLevelItem(index)
            if str(item.data(0, ASSET_ID_ROLE) or "") == str(asset_id):
                browser.asset_tree.setCurrentItem(item)
                browser.asset_tree.scrollToItem(item)
                break

    def _garden_viewer_widget(self):
        garden_tab = getattr(self, "_garden_workspace_tab", None)
        if garden_tab is None:
            return None
        return getattr(garden_tab, "garden_viewer", garden_tab)

    def _remember_garden_level(self, path: str) -> bool:
        """Keep the last real Garden level available across tab and app restarts."""
        scene = str(Path(path).expanduser().resolve()) if path else ""
        if not scene or not Path(scene).is_file():
            return False
        self.settings["last_tc_player_scene"] = scene
        service = getattr(self, "service", None)
        save_settings = getattr(service, "save_settings", None)
        if callable(save_settings):
            try:
                save_settings(self.settings)
            except TypeError:
                save_settings()
        return True

    def _restore_last_garden_level(self) -> bool:
        viewer = self._garden_viewer_widget()
        if viewer is None or str(getattr(viewer, "_federated_scene_path", "") or ""):
            return False
        path = str(self.settings.get("last_tc_player_scene") or "")
        if not path or not Path(path).is_file():
            return False
        async_loader = getattr(viewer, "load_federated_scene_file_async", None)
        if callable(async_loader):
            return bool(async_loader(path))
        loader = getattr(viewer, "load_federated_scene_file", None)
        if not callable(loader):
            return False
        loaded, _message = loader(path, interactive=False)
        return bool(loaded)

    def _show_kingdom_preview_failure(self, message: str) -> None:
        self._kingdom_preview_error = str(message or "Runtime preview failed to initialize.")
        status = getattr(self, "kingdom_viewport_status", None)
        if status is not None:
            status.setText(f"Preview unavailable: {self._kingdom_preview_error}")

    def _set_kingdom_lighting_profile(self, profile_id: str, *, persist: bool = True) -> str:
        from tech_connector.game_engine.rendering.lighting_profile_service import lighting_profile

        profile = lighting_profile(profile_id)
        self._kingdom_lighting_profile = profile.profile_id
        self._kingdom_lighting_display_name = profile.display_name
        settings = getattr(self, "settings", None)
        if isinstance(settings, dict):
            settings["kingdom_lighting_profile"] = profile.profile_id
        preview = getattr(self, "kingdom_runtime_viewport", None)
        apply_profile = getattr(preview, "set_lighting_profile", None)
        if callable(apply_profile):
            apply_profile(profile.profile_id)
        combo = getattr(self, "kingdom_lighting_combo", None)
        if combo is not None and combo.currentData() != profile.profile_id:
            index = combo.findData(profile.profile_id)
            if index >= 0:
                combo.blockSignals(True)
                combo.setCurrentIndex(index)
                combo.blockSignals(False)
        if persist:
            save_settings = getattr(getattr(self, "service", None), "save_settings", None)
            if callable(save_settings):
                try:
                    save_settings(settings)
                except TypeError:
                    save_settings()
        self._update_kingdom_level_context()
        return profile.profile_id

    def _store_kingdom_viewport_setting(self, key: str, value) -> None:
        settings = getattr(self, "settings", None)
        if isinstance(settings, dict):
            settings[key] = value
        save_settings = getattr(getattr(self, "service", None), "save_settings", None)
        if callable(save_settings):
            try:
                save_settings(settings)
            except TypeError:
                save_settings()

    def _set_kingdom_view_mode(self, mode: str) -> str:
        normalized = str(mode or "lit")
        preview = getattr(self, "kingdom_runtime_viewport", None)
        setter = getattr(preview, "set_viewport_mode", None)
        if callable(setter):
            normalized = str(setter(normalized))
        self._store_kingdom_viewport_setting("kingdom_view_mode", normalized)
        return normalized

    def _set_kingdom_viewport_exposure(self, multiplier: float) -> float:
        value = max(0.1, min(8.0, float(multiplier)))
        preview = getattr(self, "kingdom_runtime_viewport", None)
        setter = getattr(preview, "set_viewport_exposure", None)
        if callable(setter):
            value = float(setter(value))
        self._store_kingdom_viewport_setting("kingdom_viewport_exposure", value)
        return value

    def _set_kingdom_grid_visible(self, visible: bool) -> bool:
        enabled = bool(visible)
        preview = getattr(self, "kingdom_runtime_viewport", None)
        setter = getattr(preview, "set_grid_visible", None)
        if callable(setter):
            enabled = bool(setter(enabled))
        self._store_kingdom_viewport_setting("kingdom_show_grid", enabled)
        return enabled

    def _frame_kingdom_level(self) -> bool:
        viewer = self._garden_viewer_widget()
        preview = getattr(self, "kingdom_runtime_viewport", None)
        frame_scene = getattr(preview, "frame_scene", None)
        if viewer is None or not callable(frame_scene):
            return False
        camera = getattr(viewer, "viewport_camera", None)
        framed = bool(frame_scene(
            viewer.mesh,
            fov_degrees=float(getattr(camera, "fov_degrees", 45.0)),
            aspect_ratio=float(getattr(camera, "aspect_ratio", 0.0)),
        ))
        if framed:
            self._update_kingdom_level_context()
        return framed

    def _set_kingdom_editor_mode(self, mode: str) -> str:
        value = str(mode or "select").strip().lower()
        aliases = {"move": "translate", "selection": "select"}
        value = aliases.get(value, value)
        if value not in {"select", "translate", "rotate", "scale"}:
            value = "select"
        for key, button in dict(getattr(self, "kingdom_editor_mode_buttons", {}) or {}).items():
            button.blockSignals(True)
            button.setChecked(key == value)
            button.blockSignals(False)
        preview = getattr(self, "kingdom_runtime_viewport", None)
        setter = getattr(preview, "set_editor_mode", None)
        if callable(setter):
            setter(value)
        viewer = self._garden_viewer_widget()
        garden_mode = {"select": "Selection", "translate": "Translate", "rotate": "Rotate", "scale": "Scale"}[value]
        set_mode = getattr(viewer, "set_viewport_interaction_mode", None)
        if callable(set_mode):
            set_mode(garden_mode)
        return value

    def _set_kingdom_editor_axis(self, axis: str = "") -> str:
        value = str(axis or "").strip().lower()
        if value not in {"x", "y", "z"}:
            value = ""
        buttons = dict(getattr(self, "kingdom_editor_axis_buttons", {}) or {})
        for key, button in buttons.items():
            button.blockSignals(True)
            button.setChecked(key == value)
            button.blockSignals(False)
        preview = getattr(self, "kingdom_runtime_viewport", None)
        setter = getattr(preview, "set_editor_axis", None)
        if callable(setter):
            setter(value)
        viewer = self._garden_viewer_widget()
        if viewer is not None:
            viewer.active_transform_axis = value.upper()
            canvas = getattr(viewer, "canvas", None)
            if canvas is not None:
                canvas.update()
        return value

    def _set_kingdom_editor_orientation(self, orientation: str = "world") -> str:
        value = str(orientation or "world").strip().lower()
        if value not in {"world", "local", "parent"}:
            value = "world"
        preview = getattr(self, "kingdom_runtime_viewport", None)
        setter = getattr(preview, "set_editor_orientation", None)
        if callable(setter):
            setter(value)
        viewer = self._garden_viewer_widget()
        garden_value = {"local": "object", "parent": "parent"}.get(value, "world")
        change = getattr(viewer, "change_transform_orientation_mode", None)
        if callable(change):
            change(garden_value)
        elif viewer is not None:
            viewer.transform_orientation_mode = garden_value
        self._update_kingdom_editor_spatial_context()
        return value

    def _set_kingdom_editor_snap(self, increment: float = 0.0) -> float:
        value = max(0.0, float(increment or 0.0))
        preview = getattr(self, "kingdom_runtime_viewport", None)
        setter = getattr(preview, "set_editor_snap_increment", None)
        if callable(setter):
            setter(value)
        viewer = self._garden_viewer_widget()
        configure = getattr(viewer, "configure_transform_snapping", None)
        if callable(configure):
            configure(
                enabled=value > 0.0,
                translation=value,
                rotation=value,
                scale=value / 100.0 if value > 0.0 else 0.0,
            )
        return value

    def _set_kingdom_editor_snap_target(self, target: str = "increment") -> str:
        value = str(target or "increment").strip().lower()
        if value not in {"increment", "grid", "vertex", "surface"}:
            value = "increment"
        preview = getattr(self, "kingdom_runtime_viewport", None)
        setter = getattr(preview, "set_editor_snap_target", None)
        if callable(setter): setter(value)
        viewer = self._garden_viewer_widget()
        configure = getattr(viewer, "configure_transform_snapping", None)
        if callable(configure):
            configure(enabled=True, target="point" if value in {"vertex", "surface"} else value)
        return value

    def _set_kingdom_editor_pivot(self, mode: str = "object") -> str:
        value = str(mode or "object").strip().lower()
        if value not in {"object", "selection", "world", "custom"}: value = "object"
        viewer = self._garden_viewer_widget()
        configure = getattr(viewer, "configure_transform_pivot", None)
        if callable(configure): configure(value)
        self._update_kingdom_editor_spatial_context()
        return value

    def _center_kingdom_editor_pivot(self) -> bool:
        viewer = self._garden_viewer_widget()
        center = getattr(viewer, "center_selected_transform_pivot", None)
        changed = bool(center()) if callable(center) else False
        combo = getattr(self, "kingdom_pivot_combo", None)
        if combo is not None:
            index = combo.findData("custom")
            if index >= 0: combo.setCurrentIndex(index)
        self._update_kingdom_editor_spatial_context()
        return changed

    def _update_kingdom_editor_spatial_context(self) -> None:
        viewer = self._garden_viewer_widget()
        preview = getattr(self, "kingdom_runtime_viewport", None)
        if viewer is None or preview is None: return
        selected = getattr(viewer, "_selected_scene_proxy", None)
        entity = getattr(viewer, "_runtime_entity_for_proxy", lambda _proxy: None)(selected)
        parent_rotation = (0.0, 0.0, 0.0)
        if isinstance(entity, dict):
            parent_id = str(entity.get("parent_entity_id") or "")
            parent = next((item for item in getattr(viewer, "_runtime_world_state", {}).get("entities") or () if str(item.get("entity_id") or "") == parent_id), None)
            if isinstance(parent, dict): parent_rotation = tuple(dict(parent.get("transform") or {}).get("rotation") or parent_rotation)
        set_parent = getattr(preview, "set_editor_parent_rotation", None)
        if callable(set_parent): set_parent(parent_rotation)
        pivot_mode = str(getattr(viewer, "transform_pivot_mode", "object") or "object")
        pivot_position = getattr(viewer, "transform_pivot_display", lambda _proxy=None: None)(selected)
        set_pivot = getattr(preview, "set_editor_pivot", None)
        if callable(set_pivot): set_pivot(pivot_mode, pivot_position)

    def _select_kingdom_actors(self, actor_ids, additive: bool = False, primary_id: str = "") -> bool:
        viewer = self._garden_viewer_widget()
        requested = [str(value) for value in list(actor_ids or ()) if str(value)]
        if viewer is None or not requested:
            return False
        selected_ids = list(requested)
        if additive:
            selected_ids = [
                str(proxy.get("entity_id") or proxy.get("native_id") or "")
                for proxy in list(getattr(viewer, "selected_level_actor_proxies", lambda: [])() or [])
            ] + selected_ids
        selected_ids = list(dict.fromkeys(value for value in selected_ids if value))
        primary = str(primary_id or requested[-1])
        setter = getattr(viewer, "set_selected_level_actor_ids", None)
        if not callable(setter):
            return False
        setter(selected_ids, primary_id=primary)
        preview_selection = getattr(getattr(self, "kingdom_runtime_viewport", None), "set_editor_selection", None)
        if callable(preview_selection):
            preview_selection(primary, selected_ids)
        outliner = getattr(self, "kingdom_world_outliner", None)
        if outliner is not None:
            outliner.blockSignals(True)
            selected_set = set(selected_ids)

            def visit(item):
                item.setSelected(str(item.data(0, Qt.UserRole) or "") in selected_set)
                if str(item.data(0, Qt.UserRole) or "") == primary:
                    outliner.setCurrentItem(item)
                    self.kingdom_details_title.setText(item.text(0))
                for child_index in range(item.childCount()):
                    visit(item.child(child_index))

            for index in range(outliner.topLevelItemCount()):
                visit(outliner.topLevelItem(index))
            outliner.blockSignals(False)
        inspector = getattr(self, "kingdom_actor_details", None)
        if inspector is not None:
            inspector.request_refresh()
        self._update_kingdom_editor_spatial_context()
        return True

    def _select_kingdom_actor(self, actor_id: str, additive: bool = False) -> bool:
        return self._select_kingdom_actors([actor_id], additive, primary_id=str(actor_id or ""))

    def _show_kingdom_outliner_context_menu(self, position) -> None:
        tree = getattr(self, "kingdom_world_outliner", None)
        if tree is None:
            return
        item = tree.itemAt(position)
        if item is not None and not item.isSelected():
            tree.setCurrentItem(item)
        menu = QMenu(tree)
        menu.addAction("Frame Selected", lambda: self._run_kingdom_editor_action("frame_selected"))
        menu.addAction("Duplicate", lambda: self._run_kingdom_editor_action("duplicate"))
        menu.addSeparator()
        menu.addAction("Delete", lambda: self._run_kingdom_editor_action("delete"))
        menu.exec(tree.viewport().mapToGlobal(position))

    def _apply_kingdom_viewport_transform(self, mode: str, values) -> bool:
        viewer = self._garden_viewer_widget()
        transform = getattr(viewer, "transform_selected_level_actors", None)
        if not callable(transform):
            return False
        vector = tuple(float(value) for value in list(values or ())[:3])
        if len(vector) != 3:
            return False
        kind = str(mode or "")
        if kind == "translate":
            changed = int(transform(translation=vector) or 0)
        elif kind == "rotate":
            changed = int(transform(rotation=vector) or 0)
        elif kind == "scale":
            changed = int(transform(scale_multiplier=vector) or 0)
        else:
            return False
        if changed:
            self._sync_kingdom_preview_from_garden()
            inspector = getattr(self, "kingdom_actor_details", None)
            if inspector is not None:
                inspector.request_refresh()
        return changed > 0

    def _run_kingdom_editor_action(self, action: str) -> bool:
        viewer = self._garden_viewer_widget()
        if viewer is None:
            return False
        key = str(action or "").strip().lower()
        if key.startswith("axis:"):
            self._set_kingdom_editor_axis(key.partition(":")[2])
            return True
        if key in {"select", "translate", "rotate", "scale"}:
            self._set_kingdom_editor_mode(key)
            return True
        handlers = {
            "undo": "undo_viewer_action",
            "redo": "redo_viewer_action",
            "duplicate": "duplicate_selected_level_actors",
            "delete": "delete_selected_level_actors",
        }
        if key == "frame_selected":
            handler = getattr(viewer, "focus_selected_scene_element", None)
            changed = bool(handler()) if callable(handler) else False
            if changed:
                camera = getattr(viewer, "viewport_camera", None)
                preview = getattr(self, "kingdom_runtime_viewport", None)
                if camera is not None and preview is not None:
                    preview.set_camera(camera.eye, camera.target, camera.fov_degrees, camera.aspect_ratio)
            return changed
        handler = getattr(viewer, handlers.get(key, ""), None)
        if not callable(handler):
            return False
        result = handler()
        self._sync_kingdom_preview_from_garden()
        inspector = getattr(self, "kingdom_actor_details", None)
        if inspector is not None:
            inspector.request_refresh()
        return result is None or bool(result)

    def _sync_kingdom_editor_if_changed(self) -> None:
        viewer = self._garden_viewer_widget()
        lifecycle = getattr(viewer, "_scene_lifecycle", None)
        revision = int(getattr(lifecycle, "revision", 0) or 0)
        if revision == int(getattr(self, "_kingdom_last_editor_revision", -1)):
            return
        self._kingdom_last_editor_revision = revision
        self._sync_kingdom_preview_from_garden()
        inspector = getattr(self, "kingdom_actor_details", None)
        if inspector is not None:
            inspector.request_refresh()

    def _garden_level_changed(self, path: str) -> None:
        self._remember_garden_level(path)
        self._sync_kingdom_preview_from_garden()

    def _update_kingdom_level_context(self) -> None:
        viewer = self._garden_viewer_widget()
        level_label = getattr(self, "kingdom_level_label", None)
        status_label = getattr(self, "kingdom_viewport_status", None)
        outliner = getattr(self, "kingdom_world_outliner", None)
        try:
            from shiboken6 import isValid
            if level_label is not None and not isValid(level_label): level_label = None
            if status_label is not None and not isValid(status_label): status_label = None
            if outliner is not None and not isValid(outliner): outliner = None
        except ImportError:
            pass
        if viewer is None:
            self._kingdom_outliner_signature = None
            self._kingdom_effects_signature = None
            if level_label is not None:
                level_label.setText("Level: No Garden level connected — choose ‘Edit Level in Garden’ to begin")
            return
        path = str(getattr(viewer, "_federated_scene_path", "") or "")
        dirty = bool(getattr(getattr(viewer, "_scene_lifecycle", None), "dirty", False))
        level_name = Path(path).name if path else "Untitled Garden Level"
        if level_label is not None:
            level_label.setText(f"Level: {level_name}{'  •  Unsaved changes' if dirty else '  •  Synced'}")
        if outliner is not None:
            proxies = list(getattr(getattr(viewer, "mesh", None), "scene_proxy_objects", []) or [])
            entities = {
                str(entity.get("entity_id") or ""): entity
                for entity in list(getattr(viewer, "_runtime_world_state", {}).get("entities") or [])
                if isinstance(entity, dict) and str(entity.get("entity_id") or "")
            }
            rows = []
            for index, proxy in enumerate(proxies):
                getter = proxy.get if hasattr(proxy, "get") else lambda key, default=None: getattr(proxy, key, default)
                name = str(getter("name") or getter("object_name") or getter("path") or f"Actor {index + 1}")
                kind = str(getter("type") or getter("object_type") or getter("provider_id") or "Scene object")
                actor_id = str(getter("entity_id") or getter("native_id") or "")
                entity = entities.get(actor_id, {})
                parent_id = str(entity.get("parent_entity_id") or "")
                if bool(entity.get("editor_locked", False)):
                    state = "Locked"
                elif not bool(entity.get("visible", getter("visible", True))):
                    state = "Hidden"
                elif str(getter("provider_id") or "") != "tech_connector":
                    state = "Source-owned"
                else:
                    state = "Editable"
                rows.append((name, kind, actor_id, parent_id, state))
            if not rows:
                rows.append(("No compiled actors yet", "Open or create assets in Garden", "", "", ""))
            signature = tuple(rows)
            if signature != getattr(self, "_kingdom_outliner_signature", None):
                outliner.clear()
                selected_ids = {
                    str(proxy.get("entity_id") or proxy.get("native_id") or "")
                    for proxy in list(getattr(viewer, "selected_level_actor_proxies", lambda: [])() or [])
                }
                items = {}
                for name, kind, actor_id, _parent_id, state in rows:
                    item = QTreeWidgetItem([name, kind, state])
                    item.setData(0, Qt.UserRole, actor_id)
                    item.setSelected(bool(actor_id and actor_id in selected_ids))
                    items[actor_id] = item
                for _name, _kind, actor_id, parent_id, _state in rows:
                    item = items[actor_id]
                    parent_item = items.get(parent_id)
                    if parent_item is not None and parent_item is not item:
                        parent_item.addChild(item)
                    else:
                        outliner.addTopLevelItem(item)
                outliner.expandAll()
                outliner.resizeColumnToContents(0)
                self._kingdom_outliner_signature = signature
                preview_selection = getattr(getattr(self, "kingdom_runtime_viewport", None), "set_editor_selection", None)
                if callable(preview_selection):
                    preview_selection(next(iter(selected_ids), ""), selected_ids)
        if status_label is not None:
            preview_error = str(getattr(self, "_kingdom_preview_error", "") or "")
            mesh = getattr(viewer, "mesh", None)
            vertices = getattr(mesh, "vertices", ()) or ()
            faces = getattr(mesh, "faces", ()) or ()
            if preview_error:
                status_label.setText(f"Preview unavailable: {preview_error}")
            elif not vertices or not faces:
                status_label.setText("No renderable geometry yet — add or connect scene meshes in Garden")
            else:
                actor_count = len(list(getattr(mesh, "scene_proxy_objects", []) or []))
                source = "Garden scene" if path else "unsaved Garden scene"
                from tech_connector.game_engine.rendering.lighting_profile_service import lighting_profile
                selected_lighting = lighting_profile(
                    str(getattr(self, "_kingdom_lighting_profile", "") or "daylight")
                )
                lighting_name = selected_lighting.display_name
                lighting_model = str(selected_lighting.rendering.get("lighting_model") or "physically_based")
                renderer_name = {"unlit": "Unlit", "toon": "Stylized"}.get(lighting_model, "PBR")
                geometry = getattr(getattr(self, "kingdom_runtime_viewport", None), "geometry", None)
                upload_ms = max(
                    float(getattr(geometry, "last_static_upload_ms", 0.0) or 0.0),
                    float(getattr(geometry, "last_position_upload_ms", 0.0) or 0.0),
                )
                upload_text = f" · upload {upload_ms:.1f} ms" if upload_ms > 0.0 else ""
                status_label.setText(
                    f"Previewing {source} · {lighting_name} · {renderer_name} · "
                    f"{actor_count} actors · {len(faces):,} triangles{upload_text}"
                )

    def _sync_kingdom_preview_from_garden(self) -> bool:
        viewer = self._garden_viewer_widget()
        preview = getattr(self, "kingdom_runtime_viewport", None)
        if viewer is None:
            self._update_kingdom_level_context()
            return False
        if preview is not None:
            try:
                self._kingdom_preview_error = ""
                mesh = viewer.mesh
                topology_signature = str(getattr(viewer, "_last_scene_topology_signature", "") or "")
                lifecycle_revision = int(getattr(getattr(viewer, "_scene_lifecycle", None), "revision", 0) or 0)
                paint_revision = int(getattr(viewer, "_paint_geometry_revision", 0) or 0)
                preview.set_scene(
                    mesh,
                    dict(getattr(viewer, "_dcc_deformation_bindings", {}) or {}),
                    topology_signature=topology_signature,
                    geometry_revision=(paint_revision << 32) + lifecycle_revision,
                )
                camera = getattr(viewer, "viewport_camera", None)
                if camera is not None:
                    preview.set_camera(camera.eye, camera.target, camera.fov_degrees, camera.aspect_ratio)
                lighting_profile = str(
                    getattr(self, "_kingdom_lighting_profile", "")
                    or (getattr(self, "settings", {}) or {}).get("kingdom_lighting_profile")
                    or getattr(viewer, "viewport_lighting_profile", "")
                    or "daylight"
                )
                set_lighting_profile = getattr(preview, "set_lighting_profile", None)
                if callable(set_lighting_profile):
                    set_lighting_profile(lighting_profile)
                vertices = getattr(mesh, "vertices", ()) or ()
                faces = getattr(mesh, "faces", ()) or ()
                level_signature = (
                    id(mesh),
                    str(getattr(viewer, "_federated_scene_path", "") or ""),
                    topology_signature or f"{len(vertices)}:{len(faces)}",
                )
                if level_signature != getattr(self, "_kingdom_framed_scene_signature", None):
                    frame_scene = getattr(preview, "frame_scene", None)
                    framed = bool(frame_scene(
                        mesh,
                        fov_degrees=float(getattr(camera, "fov_degrees", 45.0)),
                        aspect_ratio=float(getattr(camera, "aspect_ratio", 0.0)),
                    )) if callable(frame_scene) else False
                    if framed:
                        self._kingdom_framed_scene_signature = level_signature
                world = getattr(viewer, "simulation_world", None)
                if world is not None:
                    system = getattr(world, "effect_system", None)
                    emitter_signature = tuple(
                        (
                            str(getattr(emitter, "emitter_id", "")),
                            repr(dict(getattr(emitter, "renderer", {}) or {})),
                        )
                        for emitter in list(getattr(system, "emitters", []) or [])
                    )
                    effects_signature = (
                        id(world), id(system), float(getattr(world, "time_seconds", 0.0)),
                        int(getattr(viewer, "simulation_frame", 0)),
                        len(getattr(world, "particles", ()) or ()), emitter_signature,
                    )
                    if effects_signature != getattr(self, "_kingdom_effects_signature", None):
                        preview.update_effects(world)
                        self._kingdom_effects_signature = effects_signature
                else:
                    self._kingdom_effects_signature = None
            except Exception as exc:
                self._kingdom_preview_error = str(exc)
        self._update_kingdom_level_context()
        return True

    def _save_and_sync_garden_level(self) -> str:
        viewer = self._garden_viewer_widget()
        if viewer is None:
            self.open_garden_workspace_tab()
            viewer = self._garden_viewer_widget()
        if viewer is None:
            return ""
        # Keep Play useful even when the user is not ready to name/save a
        # newly authored level yet. Playing still correctly requires a file.
        self._sync_kingdom_preview_from_garden()
        path = str(getattr(viewer, "_federated_scene_path", "") or "")
        saved = viewer._save_federated_scene_to_path(path) if path else viewer.save_federated_scene_dialog()
        if not saved:
            self._set_kingdom_session_state("ready", "Level was not saved; playtest was not changed.")
            return ""
        path = str(getattr(viewer, "_federated_scene_path", "") or "")
        self._remember_garden_level(path)
        self._sync_kingdom_preview_from_garden()
        self._set_kingdom_session_state("ready", "Garden changes saved and synchronized.")
        garden_status = getattr(self, "garden_sync_status", None)
        if garden_status is not None:
            garden_status.setText("SYNCED")
        return path

    def _play_current_garden_level(self) -> bool:
        path = self._save_and_sync_garden_level()
        if not path:
            return False
        self.open_the_garden_workspace_tab()
        self._set_kingdom_session_state("launching", f"Launching {Path(path).name}…")
        return self.play_tc_scene_path(path)

    def _set_kingdom_session_state(self, state: str, message: str) -> None:
        badge = getattr(self, "kingdom_mode_badge", None)
        status = getattr(self, "kingdom_viewport_status", None)
        labels = {
            "playing": ("PLAYING", "background:#183b2d; color:#65f2a7; border-color:#2b8b61;"),
            "launching": ("LAUNCHING", "background:#29334a; color:#8fd4ff; border-color:#42658c;"),
            "error": ("NEEDS ATTENTION", "background:#46252b; color:#ff9ca8; border-color:#88424e;"),
            "ready": ("EDIT READY", "background:#123029; color:#63f2ad; border-color:#246b53;"),
        }
        text, colors = labels.get(str(state), labels["ready"])
        if badge is not None:
            badge.setText(text)
            badge.setStyleSheet(f"{colors} border-style:solid; border-width:1px; border-radius:9px; padding:2px 8px; font-size:10px; font-weight:700;")
        if status is not None:
            status.setText(str(message))
        play_button = getattr(self, "kingdom_play_btn", None)
        stop_button = getattr(self, "kingdom_stop_btn", None)
        if play_button is not None:
            play_button.setEnabled(state not in {"playing", "launching"})
        if stop_button is not None:
            stop_button.setEnabled(state == "playing")
        garden_play = getattr(self, "garden_play_mode_btn", None)
        garden_edit = getattr(self, "garden_edit_mode_btn", None)
        garden_status = getattr(self, "garden_sync_status", None)
        if garden_play is not None:
            active = state in {"playing", "launching"}
            garden_play.setChecked(active)
            if active and garden_edit is not None:
                garden_edit.setChecked(False)
            elif not active and garden_edit is not None and not getattr(
                getattr(self, "garden_simulate_mode_btn", None), "isChecked", lambda: False
            )():
                garden_edit.setChecked(True)
        if garden_status is not None and state in {"playing", "launching", "error"}:
            garden_status.setText({"playing": "PLAYING", "launching": "LAUNCHING", "error": "ERROR"}[state])

    def _build_ophanim_workspace_tab(self):
        try:
            from tech_connector.ui.image_editor_widget import ImageEditorWidget
        except Exception as exc:
            QMessageBox.warning(self, "Ophanim unavailable", str(exc))
            return None
        return ImageEditorWidget(parent=self, session_scope="workspace")

    def _build_the_garden_workspace_tab(self):
        try:
            from tech_connector.services.project_directory_service import resolve_project_directories
            from tech_connector.ui.game_engine.engine_workspace import EngineWorkspaceWindow
        except Exception as exc:
            QMessageBox.warning(self, "The Garden unavailable", str(exc))
            return None
        directories = resolve_project_directories(getattr(self, "settings", {}) or {})
        workspace = EngineWorkspaceWindow(directories.game_project, parent=self, embedded=True)
        workspace.garden_viewer = workspace.viewport
        workspace.viewport.invert_orbit_x = bool(self.settings.get("garden_invert_orbit_x", False))
        workspace.viewport.invert_orbit_y = bool(self.settings.get("garden_invert_orbit_y", False))
        workspace.levelChanged.connect(self._garden_level_changed)
        workspace.playRequested.connect(self.play_tc_scene_path)
        workspace.stopRequested.connect(self.stop_tc_play_in_editor)
        workspace.resetRequested.connect(self.restart_tc_play_in_editor)
        workspace.ejectRequested.connect(self.open_the_garden_workspace_tab)
        workspace.statusMessage.connect(self._show_asset_browser_status)
        self.garden_edit_mode_btn = workspace.edit_action
        self.garden_simulate_mode_btn = workspace.simulate_action
        self.garden_play_mode_btn = workspace.play_action
        self.garden_sync_status = workspace.status_label
        self.engine_workspace = workspace
        # Do not let a large saved level block the Garden tab's first visible frame.
        QTimer.singleShot(150, self._restore_last_garden_level)
        return workspace

    def _prewarm_the_garden_workspace_tab(self) -> bool:
        """Construct Garden while the startup splash still owns the screen."""
        if getattr(self, "_garden_workspace_tab", None) is not None:
            return True
        if self._find_workspace_tab("The Garden") is not None:
            return True
        workspace = self._build_the_garden_workspace_tab()
        if workspace is None:
            return False
        workspace.hide()
        self._garden_workspace_tab = workspace
        return True

    def _build_garden_workspace_tab(self):
        """Compatibility alias for extensions written before the unified Garden editor."""
        return self._build_the_garden_workspace_tab()

    def _set_garden_workspace_mode(self, mode: str) -> bool:
        selected = str(mode or "edit").casefold()
        if selected not in {"edit", "simulate", "play"}:
            raise ValueError(f"Unknown Garden workspace mode: {mode}")
        viewer = self._garden_viewer_widget()
        if viewer is None:
            return False
        if hasattr(viewer, "set_simulation_playing"):
            viewer.set_simulation_playing(selected == "simulate")
        buttons = {
            "edit": getattr(self, "garden_edit_mode_btn", None),
            "simulate": getattr(self, "garden_simulate_mode_btn", None),
            "play": getattr(self, "garden_play_mode_btn", None),
        }
        for key, button in buttons.items():
            if button is not None:
                button.setChecked(key == selected)
        badge = getattr(self, "garden_sync_status", None)
        if badge is not None:
            badge.setText({"edit": "EDITING", "simulate": "SIMULATING", "play": "LAUNCHING"}[selected])
        if selected == "play":
            if self._play_current_garden_level():
                return True
            self._set_garden_workspace_mode("edit")
            return False
        return True

    def open_editor_workspace_tab(self):
        self._ensure_visible_workspace_tab("Editor")

    def open_search_symbols_workspace_tab(self):
        self._ensure_visible_workspace_tab("Search / Symbols")

    def open_pipelines_workspace_tab(self):
        self._ensure_visible_workspace_tab("Pipelines")

    def open_the_garden_workspace_tab(self):
        """Open the sole DCC, level-authoring, asset, Play, and build workspace."""
        # Garden is a local authoring workspace and does not depend on the MCP
        # host.  Waiting for model/bridge startup here added up to 1.5 seconds
        # to every cold open and made a healthy editor look hung.  MCP-backed
        # tools become available independently after the workspace is visible.
        self._show_workspace_tab(
            "The Garden",
            "_garden_workspace_tab",
            self._build_the_garden_workspace_tab,
        )
        workspace = getattr(self, "_garden_workspace_tab", None)
        set_context = getattr(workspace, "set_authoring_context", None)
        if callable(set_context):
            set_context("all")
        last_level = str(self.settings.get("last_tc_player_scene") or "")
        if self._garden_viewer_widget() is None and last_level and Path(last_level).is_file():
            self._restore_last_garden_level()

    def open_the_kingdom_workspace_tab(self):
        """Compatibility alias; Kingdom was folded into The Garden."""
        self.open_the_garden_workspace_tab()
        self._the_kingdom_workspace_tab = getattr(self, "_garden_workspace_tab", None)

    def open_ophanim_workspace_tab(self):
        self._show_workspace_tab(
            "Ophanim (Image & Texture Review Suite)",
            "_ophanim_workspace_tab",
            self._build_ophanim_workspace_tab,
        )

    def open_garden_workspace_tab(self):
        """Compatibility alias for the former DCC-only Garden entry point."""
        self.open_the_garden_workspace_tab()

    def close_workspace_tab(self, _container: DetachableTabWidget, index: int) -> None:
        tabs = getattr(self, "workspace_tabs", None)
        if tabs is None:
            return
        try:
            title = _container.tabText(index)
        except Exception:
            title = ""
        if title:
            if hasattr(self, "set_workspace_tab_visible"):
                self.set_workspace_tab_visible(title, False)
            else:
                if 0 <= index < _container.count():
                    _container.removeTab(index)
            return
        if 0 <= index < _container.count():
            _container.removeTab(index)

    def set_workspace_tab_visible(self, title, visible):
        if hasattr(self, "workspace_tabs") and hasattr(self.workspace_tabs, "set_tab_visible"):
            self.workspace_tabs.set_tab_visible(title, visible)
            self.update_unified_prompt_context_label()
            self.schedule_window_state_save()

    def is_workspace_tab_visible(self, title):
        if hasattr(self, "workspace_tabs") and hasattr(self.workspace_tabs, "is_tab_visible"):
            return self.workspace_tabs.is_tab_visible(title)
        return True

    def detach_current_workspace_tab(self):
        if hasattr(self, "workspace_tabs") and hasattr(self.workspace_tabs, "detach_current_tab"):
            self.workspace_tabs.detach_current_tab()
            self.update_unified_prompt_context_label()

    def anchor_current_workspace_tab_right(self):
        if not hasattr(self, "workspace_tabs") or not hasattr(self, "workspace_anchor_tabs"):
            return
        source = self.workspace_tabs
        index = source.currentIndex()
        if index < 0 or source.count() <= 1:
            return
        self.workspace_anchor_tabs.setVisible(True)
        self.workspace_anchor_tabs.move_tab_from_container(source, index)
        self._update_workspace_anchor_visibility()
        self.schedule_window_state_save()

    def close_workspace_anchor(self):
        if not hasattr(self, "workspace_tabs") or not hasattr(self, "workspace_anchor_tabs"):
            return
        while self.workspace_anchor_tabs.count():
            self.workspace_tabs.move_tab_from_container(self.workspace_anchor_tabs, 0)
        self._update_workspace_anchor_visibility()
        self.schedule_window_state_save()

    def _update_workspace_anchor_visibility(self):
        if not hasattr(self, "workspace_anchor_tabs"):
            return
        visible = self.workspace_anchor_tabs.count() > 0
        self.workspace_anchor_tabs.setVisible(visible)
        if hasattr(self, "workspace_area_splitter"):
            if visible:
                total = sum(self.workspace_area_splitter.sizes()) or 1400
                self.workspace_area_splitter.setSizes([max(650, int(total * 0.62)), max(420, int(total * 0.38))])
            else:
                self.workspace_area_splitter.setSizes([1, 0])
        self.update_unified_prompt_context_label()

    def reattach_all_workspace_tabs(self):
        if hasattr(self, "workspace_tabs") and hasattr(self.workspace_tabs, "reattach_all_tabs"):
            self.workspace_tabs.reattach_all_tabs()
            if hasattr(self, "workspace_anchor_tabs"):
                self.close_workspace_anchor()
            self.update_unified_prompt_context_label()
            self.schedule_window_state_save()

    def show_all_workspace_tabs(self):
        if hasattr(self, "workspace_tabs") and hasattr(self.workspace_tabs, "show_all_tabs"):
            self.workspace_tabs.show_all_tabs()
            self.update_unified_prompt_context_label()
            self.schedule_window_state_save()

    def on_workspace_tab_changed(self, index):
        title = self.workspace_tabs.tabText(index)
        self._active_workspace_title = title or "Chat"
        if str(title or "").strip().casefold() == "assets":
            # Allow the placeholder to paint before constructing engine-backed
            # widgets and starting the first asynchronous inventory query.
            QTimer.singleShot(0, self._ensure_assets_workspace_loaded)
        if str(title or "").strip().casefold() == "pipelines":
            QTimer.singleShot(0, self.ensure_pipeline_library_loaded)
        self.schedule_unified_prompt_context_label_update()
        self.schedule_window_state_save()

    def on_workspace_tab_activated(self, title, widget, container):
        self._active_workspace_title = title or "Chat"
        if str(title or "").strip().casefold() == "assets":
            QTimer.singleShot(0, self._ensure_assets_workspace_loaded)
        if str(title or "").strip().casefold() == "pipelines":
            QTimer.singleShot(0, self.ensure_pipeline_library_loaded)
        self.schedule_unified_prompt_context_label_update()
        self.schedule_window_state_save()

    def active_workspace_title(self):
        active = getattr(self, "_active_workspace_title", "")
        if active:
            return active
        if not hasattr(self, "workspace_tabs"):
            return "Chat"
        try:
            return self.workspace_tabs.tabText(self.workspace_tabs.currentIndex()) or "Chat"
        except Exception:
            return "Chat"

    def schedule_unified_prompt_context_label_update(self):
        timer = getattr(self, "_prompt_context_label_timer", None)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self.update_unified_prompt_context_label)
            self._prompt_context_label_timer = timer

        # Cursor, selection, focus, and tab signals arrive in bursts. Restart
        # one owned timer so context capture runs after the last event instead
        # of racing the first event and repeatedly relaying out the footer.
        # Keep a small margin above the 15.6 ms Windows timer quantum.  A
        # 90 ms interval can expire during a burst of nominal 10 ms event-loop
        # turns when those turns round up under load, causing an avoidable
        # mid-burst refresh.  100 ms still feels immediate while reliably
        # waiting for the final cursor/tab event.
        timer.start(100)

    def update_unified_prompt_context_label(self):
        if not hasattr(self, "prompt_context_label"):
            return

        started = time.perf_counter()

        parts = []
        try:
            profile = self.code_prompt_profile()
            parts.extend(
                [
                    profile.mode.title(),
                    profile.scope.replace("_", " ").title(),
                    profile.depth.title(),
                    profile.permission.replace("_", " ").title(),
                ]
            )
        except Exception:
            pass
        tab = self.active_workspace_title()
        parts.append(tab)

        path = getattr(self, "current_file_path", "")
        if path:
            try:
                parts.append(Path(path).name)
            except Exception:
                parts.append("Current file")

        try:
            from tech_connector.services.editor_action_context_service import (
                capture_editor_context_label,
            )

            editor_context = getattr(self, "_pending_editor_prompt_context", None)
            if not isinstance(editor_context, dict):
                editor_context = capture_editor_context_label(self)
            selected = str(editor_context.get("selection_text") or "").strip()
            if selected:
                parts.append(f"Selection {len(selected.splitlines())} lines")
            current_function = str(editor_context.get("current_function") or "")
            current_class = str(editor_context.get("current_class") or "")
            if current_function:
                parts.append(f"Function {current_function}")
            if current_class:
                parts.append(f"Class {current_class}")
            if editor_context.get("explicitly_attached"):
                parts.append("Attached")
        except Exception:
            pass

        try:
            if getattr(self, "attached_images", None):
                parts.append(f"Images {len(self.attached_images)}")
        except Exception:
            pass

        voice = getattr(self, "_pending_voice_prompt_metadata", None)
        if isinstance(voice, dict) and voice.get("backend"):
            parts.append("Voice transcript")

        try:
            if getattr(self, "_last_index_sync_status", None):
                sync = self._last_index_sync_status
                if sync.get("stale"):
                    parts.append(f"Index stale: {sync.get('total_stale', 0)} files")
                else:
                    parts.append("Index synced")
            elif project_index_db_path().exists():
                parts.append("Index ready")
            else:
                parts.append("Index missing")
        except Exception:
            pass

        try:
            parts.append(self.selected_mcphost_model().replace("ollama:", ""))
        except Exception:
            parts.append("Model")

        try:
            from tech_connector.services.app_context_service import (
                application_selection_context_label,
                window_app_context,
                window_application_selection,
            )

            text = self.input.text() if hasattr(self, "input") else ""
            app_context = window_app_context(self, text)
            if app_context:
                parts.append(app_context.slash_token())
            selection = window_application_selection(self, app_context)
            selection_label = application_selection_context_label(selection)
            if selection_label:
                parts.append(selection_label)
        except Exception:
            pass

        label_text = "Context: " + " • ".join(parts)
        if self.prompt_context_label.text() != label_text:
            self.prompt_context_label.setText(label_text)
        try:
            from tech_connector.services.ui_performance_service import observe_ui_latency

            observe_ui_latency("prompt_context.refresh", (time.perf_counter() - started) * 1000)
        except Exception:
            pass

    def code_prompt_profile(self):
        """Return the current visible code-agent execution profile.

        :return: Normalized code-prompt profile.
        """

        from tech_connector.services.code_prompt_profile_service import (
            normalize_code_prompt_profile,
        )

        return normalize_code_prompt_profile(
            {
                "mode": (
                    self.code_prompt_mode_box.currentData()
                    if hasattr(self, "code_prompt_mode_box")
                    else self.settings.get("code_prompt_mode")
                ),
                "scope": (
                    self.code_prompt_scope_box.currentData()
                    if hasattr(self, "code_prompt_scope_box")
                    else self.settings.get("code_prompt_scope")
                ),
                "depth": (
                    self.code_prompt_depth_box.currentData()
                    if hasattr(self, "code_prompt_depth_box")
                    else self.settings.get("code_prompt_depth")
                ),
                "permission": (
                    self.code_prompt_permission_box.currentData()
                    if hasattr(self, "code_prompt_permission_box")
                    else self.settings.get("code_prompt_permission")
                ),
            },
            settings=self.settings,
        )

# Ctrl+S save shortcut installed by workflow mixin.
