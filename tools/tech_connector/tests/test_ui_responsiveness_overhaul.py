from __future__ import annotations

import os
from types import SimpleNamespace
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QObject, QTimer
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QTabWidget,
    QWidget,
)

from tech_connector.app.main_window_core import _run_shutdown_tasks_bounded
from tech_connector.app.main_window_ui import MainWindowUiMixin
from tech_connector.services.editor_structure_service import python_structure_from_text


class _PromptContextDebounceHarness(QObject):
    schedule_unified_prompt_context_label_update = (
        MainWindowUiMixin.schedule_unified_prompt_context_label_update
    )

    def __init__(self) -> None:
        super().__init__()
        self.refresh_count = 0

    def update_unified_prompt_context_label(self) -> None:
        self.refresh_count += 1


def _wait_for_events(milliseconds: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


def test_prompt_context_updates_are_debounced_after_the_last_ui_event() -> None:
    QApplication.instance() or QApplication([])
    harness = _PromptContextDebounceHarness()

    for _ in range(8):
        harness.schedule_unified_prompt_context_label_update()
        _wait_for_events(10)

    assert harness.refresh_count == 0
    # Windows' coarse timer can deliver a 100 ms single-shot late while the
    # full renderer/template suite is releasing worker threads. Keep the
    # product debounce at 100 ms, but give the event-loop assertion enough
    # scheduling margin to remain deterministic under qualification load.
    _wait_for_events(220)
    assert harness.refresh_count == 1


def test_prompt_context_label_includes_the_active_editor_selection() -> None:
    QApplication.instance() or QApplication([])
    editor = QPlainTextEdit()
    editor.file_path = "C:/project/example.py"
    source = "class Example:\n    def calculate(self):\n        return 1\n"
    editor.setPlainText(source)
    cursor = editor.textCursor()
    start = source.index("return 1")
    cursor.setPosition(start)
    cursor.setPosition(start + len("return 1"), QTextCursor.KeepAnchor)
    editor.setTextCursor(cursor)
    editor._tech_connector_structure_cache = (
        (editor.file_path, editor.document().revision(), True),
        python_structure_from_text(source, editor.file_path),
    )

    harness = SimpleNamespace(
        prompt_context_label=QLabel(),
        current_file_path=editor.file_path,
        open_editors={editor.file_path: editor},
        code_editor=editor,
        attached_images=[],
        input=QLineEdit(),
        settings={},
        _pending_editor_prompt_context=None,
        _pending_voice_prompt_metadata=None,
        _last_index_sync_status=None,
        code_prompt_profile=lambda: SimpleNamespace(
            mode="edit", scope="current_file", depth="balanced", permission="preview_changes"
        ),
        active_workspace_title=lambda: "Editor",
        selected_mcphost_model=lambda: "ollama:qwen",
    )

    MainWindowUiMixin.update_unified_prompt_context_label(harness)

    assert "Editor" in harness.prompt_context_label.text()
    assert "example.py" in harness.prompt_context_label.text()
    assert "Selection 1 lines" in harness.prompt_context_label.text()
    assert "Function calculate" in harness.prompt_context_label.text()
    assert "Class Example" in harness.prompt_context_label.text()


def test_shutdown_cleanup_has_one_total_deadline() -> None:
    released = threading.Event()
    later_called = threading.Event()

    def blocked_cleanup() -> None:
        released.wait(1.0)

    started = time.perf_counter()
    completed, unfinished = _run_shutdown_tasks_bounded(
        (
            ("quick", lambda: None),
            ("blocked", blocked_cleanup),
            ("later", later_called.set),
        ),
        timeout_seconds=0.05,
    )
    elapsed = time.perf_counter() - started
    released.set()

    assert elapsed < 0.25
    assert completed == ["quick"]
    assert unfinished == ["blocked", "later"]
    assert not later_called.is_set()


def test_assets_workspace_hydrates_only_when_explicitly_requested() -> None:
    QApplication.instance() or QApplication([])
    placeholder = QWidget()
    tabs = QTabWidget()
    tabs.addTab(placeholder, "Assets")
    refreshes = []

    class Browser(QWidget):
        def refresh_async(self) -> None:
            refreshes.append(True)

    browser = Browser()
    harness = SimpleNamespace(
        _assets_workspace_tab_loaded=False,
        _assets_workspace_tab_loading=False,
        _assets_workspace_tab=placeholder,
        workspace_tabs=tabs,
        workspace_anchor_tabs=QTabWidget(),
        _build_assets_workspace_tab=lambda: browser,
    )

    assert getattr(harness, "asset_browser", None) is None
    assert MainWindowUiMixin._ensure_assets_workspace_loaded(harness)
    assert tabs.widget(0) is browser
    assert harness._assets_workspace_tab_loaded is True
    _wait_for_events(10)
    assert refreshes == [True]
