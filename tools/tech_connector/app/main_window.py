"""Main application window — thin orchestration layer.

This file composes focused MainWindow mixins extracted from the original
monolithic implementation.
"""

from .main_window_imports import (
    AIRouter as AIRouter, AI_MODELS as AI_MODELS, ANSI_RE as ANSI_RE,
    APP_DISPLAY_NAME as APP_DISPLAY_NAME, APP_SHORT_NAME as APP_SHORT_NAME,
    APP_VERSION as APP_VERSION, ApplicationService as ApplicationService,
    ChatLogBrowser as ChatLogBrowser, CodeEditor as CodeEditor,
    CredentialsPromptDialog as CredentialsPromptDialog,
    DCC_TOOL_PACKAGE_DIRS as DCC_TOOL_PACKAGE_DIRS, DEFAULT_CONFIGS as DEFAULT_CONFIGS,
    DEFAULT_MODEL as DEFAULT_MODEL, EditorDiffWidget as EditorDiffWidget,
    FALLBACK_CODE_MODEL as FALLBACK_CODE_MODEL,
    FALLBACK_GENERAL_MODEL as FALLBACK_GENERAL_MODEL, FirstRunDialog as FirstRunDialog,
    GitUpdater as GitUpdater, HISTORY_DIR as HISTORY_DIR, IMAGE_DIR as IMAGE_DIR,
    LOGO_PATH as LOGO_PATH, ModelInstallWorker as ModelInstallWorker,
    PRIME_PROMPT as PRIME_PROMPT, PROVIDERS as PROVIDERS, Path as Path,
    ProjectIntelligenceService as ProjectIntelligenceService, QApplication as QApplication,
    QCheckBox as QCheckBox, QComboBox as QComboBox, QDesktopServices as QDesktopServices,
    QDialog as QDialog, QFileDialog as QFileDialog, QFont as QFont, QFrame as QFrame,
    QGuiApplication as QGuiApplication, QHBoxLayout as QHBoxLayout, QIcon as QIcon,
    QInputDialog as QInputDialog, QLabel as QLabel, QLineEdit as QLineEdit,
    QListWidget as QListWidget, QListWidgetItem as QListWidgetItem, QMenu as QMenu,
    QMessageBox as QMessageBox, QPixmap as QPixmap, QPlainTextEdit as QPlainTextEdit,
    QProgressBar as QProgressBar, QProgressDialog as QProgressDialog,
    QPushButton as QPushButton, QScrollArea as QScrollArea, QSizePolicy as QSizePolicy,
    QSplitter as QSplitter, QStackedWidget as QStackedWidget, QTabWidget as QTabWidget,
    QTableWidget as QTableWidget, QTableWidgetItem as QTableWidgetItem,
    QTextCursor as QTextCursor, QTextEdit as QTextEdit, QThread as QThread, QTimer as QTimer,
    QToolButton as QToolButton, QTreeWidget as QTreeWidget, QUrl as QUrl,
    QVBoxLayout as QVBoxLayout, QWidget as QWidget, Qt as Qt, Signal as Signal,
    SimpleNamespace as SimpleNamespace, TOOLS_ROOT as TOOLS_ROOT,
    UnrealOperationConfirmDialog as UnrealOperationConfirmDialog, VCSWorker as VCSWorker,
    WebImportDialog as WebImportDialog,
    WorkflowOutputSelectorDialog as WorkflowOutputSelectorDialog,
    application_stylesheet as application_stylesheet, apply_patch as apply_patch,
    as_mcphost_model as as_mcphost_model, best_config as best_config,
    comment_selection_python_style as comment_selection_python_style,
    credential_requirement_for_model as credential_requirement_for_model,
    datetime as datetime, duplicate_line as duplicate_line,
    ensure_tools_root_on_path as ensure_tools_root_on_path,
    filter_tree_items as filter_tree_items, find_in_editor as find_in_editor,
    find_in_project as find_in_project, folder_has_children as folder_has_children,
    format_status_card as format_status_card,
    is_credit_or_quota_failure as is_credit_or_quota_failure,
    is_supported_code_file as is_supported_code_file, json as json,
    load_full_project_tree as load_full_project_tree, load_lazy_roots as load_lazy_roots,
    local_answer_about_file as local_answer_about_file, main_utils as main_utils,
    missing_required_models as missing_required_models, os as os,
    populate_folder_entries as populate_folder_entries,
    populate_folder_item as populate_folder_item,
    project_index_db_path as project_index_db_path, provider_for_model as provider_for_model,
    provider_setup_notes as provider_setup_notes, provider_setup_url as provider_setup_url,
    re as re, resolve_model_for_policy as resolve_model_for_policy,
    should_use_local_runtime as should_use_local_runtime, sys as sys, time as time,
    trim_trailing_whitespace as trim_trailing_whitespace,
    warm_required_models_async as warm_required_models_async,
)
from .main_window_core import MainWindowCoreMixin
from .main_window_editor import MainWindowEditorMixin
from .main_window_dcc import MainWindowDccMixin
from .main_window_chat_runtime import MainWindowChatRuntimeMixin
from .main_window_history_assets import MainWindowHistoryAssetsMixin
from .main_window_ui import MainWindowUiMixin
from .main_window_workflows import MainWindowWorkflowsMixin


class MainWindow(
    MainWindowUiMixin,
    MainWindowEditorMixin,
    MainWindowDccMixin,
    MainWindowChatRuntimeMixin,
    MainWindowHistoryAssetsMixin,
    MainWindowWorkflowsMixin,
    MainWindowCoreMixin,
    QWidget,
):
    """Primary IDE window. Delegates business logic to services and bridges."""

    dynamic_models_loaded = Signal(list)
    provider_models_loaded = Signal(str, list)
    thread_log_message = Signal(str)
    live_process_update = Signal(str)
    response_started = Signal(str)
    dcc_statuses_ready = Signal(dict)
    vcs_status_ready = Signal(object)
    integrations_status_ready = Signal(object)
    autocomplete_suggestions_ready = Signal(int, int, int, object)
    editor_diagnostics_ready = Signal(int, str, int, object)
    editor_structure_ready = Signal(int, str, int, bool, object)
    startup_warmup_finished = Signal()


# Backward-compatible alias for any external references to App
App = MainWindow


def show_main_window(win):
    """Show the main window in a normal, foreground-ready state."""
    try:
        win.showNormal()
    except Exception:
        win.show()
    try:
        win.raise_()
        win.activateWindow()
    except Exception:
        pass

if __name__ == "__main__":
    # Optional model warming for users who prefer cold-start avoidance over
    # lowest background resource pressure. Default startup is lazy.
    try:
        import threading

        from tech_connector.services.model_provider_service import should_use_local_runtime
        from tech_connector.services.ollama_resource_service import ollama_keep_alive
        from tech_connector.services.ollama_service import warm_ollama_model
        from tech_connector.services.settings_service import load_settings

        settings = load_settings()
        if bool(settings.get("ollama_preload_on_startup", False)):
            keep_alive = ollama_keep_alive(settings)
            warmed = set()
            for m in settings.get("ollama_preload_models") or []:
                if (
                        m
                        and m not in warmed
                        and provider_for_model(m) == "ollama"
                        and should_use_local_runtime(m, settings)
                ):
                    warmed.add(m)
                    t = threading.Thread(
                        target=warm_ollama_model, args=(m, keep_alive), daemon=True
                    )
                    t.start()
            selected_for_policy = settings.get("model") or "ollama:qwen3.5:4b"
            if (
                    not warmed
                    and provider_for_model(selected_for_policy) == "ollama"
                    and should_use_local_runtime(selected_for_policy, settings)
            ):
                t = threading.Thread(
                    target=warm_ollama_model, args=("qwen3.5:4b", keep_alive), daemon=True
                )
                t.start()
    except Exception:
        pass

    from tech_connector.app.application import run_application
    run_application()
