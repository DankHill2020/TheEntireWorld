from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication, QLineEdit

from tech_connector.app.main_window_editor import MainWindowEditorMixin
from tech_connector.editor.editor_widget import CodeEditor
from tech_connector.services.editor_action_context_service import (
    capture_editor_action_context,
)


class _Harness(MainWindowEditorMixin):
    def __init__(self, first_path: str, first: CodeEditor, second_path: str, second: CodeEditor):
        self.current_file_path = first_path
        self.open_editors = {first_path: first, second_path: second}
        self.code_editor = second
        self.input = QLineEdit()
        self.messages: list[str] = []
        self.live_status = ""
        self.context_label_updates = 0
        self.sent_messages = 0

    def append(self, message: str) -> None:
        self.messages.append(message)

    def schedule_editor_syntax_status(self) -> None:
        pass

    def set_live_process(self, message: str) -> None:
        self.live_status = message

    def update_prompt_context_label(self) -> None:
        self.context_label_updates += 1

    def update_unified_prompt_context_label(self) -> None:
        self.context_label_updates += 1

    def send_message(self) -> None:
        self.sent_messages += 1


class _CountingEditor(CodeEditor):
    def __init__(self):
        self.to_plain_text_calls = 0
        super().__init__()

    def toPlainText(self):
        self.to_plain_text_calls += 1
        return super().toPlainText()


def _editor(path: str, source: str) -> CodeEditor:
    editor = CodeEditor()
    editor.file_path = path
    editor.setPlainText(source)
    editor.document().setModified(False)
    return editor


def _select(editor: CodeEditor, start: int, end: int) -> None:
    cursor = editor.textCursor()
    cursor.setPosition(start)
    cursor.setPosition(end, QTextCursor.KeepAnchor)
    editor.setTextCursor(cursor)


def test_bound_comment_action_targets_original_tab_and_is_undoable(tmp_path):
    app = QApplication.instance() or QApplication([])
    first_path = str(tmp_path / "first.py")
    second_path = str(tmp_path / "second.py")
    first = _editor(first_path, "value = 1\n")
    second = _editor(second_path, "value = 2\n")
    harness = _Harness(first_path, first, second_path, second)
    _select(first, 0, len("value = 1"))
    binding = capture_editor_action_context(harness)

    harness.current_file_path = second_path
    assert harness.execute_existing_editor_action("comment", binding) is True
    app.processEvents()

    assert first.toPlainText() == "# value = 1\n"
    assert second.toPlainText() == "value = 2\n"
    assert first.document().isUndoAvailable() is True
    first.undo()
    assert first.toPlainText() == "value = 1\n"


def test_ask_tech_connector_attaches_exact_selection(tmp_path):
    QApplication.instance() or QApplication([])
    first_path = str(tmp_path / "rig.py")
    second_path = str(tmp_path / "other.py")
    first = _editor(first_path, "def repair():\n    broken_call()\n")
    second = _editor(second_path, "pass\n")
    harness = _Harness(first_path, first, second_path, second)
    start = first.toPlainText().index("broken_call")
    _select(first, start, start + len("broken_call()"))

    harness._attach_editor_selection_to_prompt(first)

    attached = harness._pending_editor_prompt_context
    assert attached["path"] == first_path
    assert attached["selection_text"] == "broken_call()"
    assert attached["current_function"] == "repair"
    assert attached["explicitly_attached"] is True
    assert "rig.py" in harness.input.placeholderText()
    assert harness.context_label_updates == 1


def test_debug_action_attaches_selection_and_starts_grounded_request(tmp_path):
    QApplication.instance() or QApplication([])
    first_path = str(tmp_path / "rig.py")
    second_path = str(tmp_path / "other.py")
    first = _editor(first_path, "def repair():\n    broken_call()\n")
    second = _editor(second_path, "pass\n")
    harness = _Harness(first_path, first, second_path, second)
    start = first.toPlainText().index("broken_call")
    _select(first, start, start + len("broken_call()"))

    assert harness.debug_current_editor_context() is True

    attached = harness._pending_editor_prompt_context
    assert attached["path"] == first_path
    assert attached["selection_text"] == "broken_call()"
    assert attached["explicitly_attached"] is True
    assert harness.input.text().startswith("Debug this highlighted code.")
    assert harness.sent_messages == 1
    assert harness.context_label_updates == 1


def test_repeated_cursor_context_reuses_unchanged_qt_buffer(tmp_path):
    QApplication.instance() or QApplication([])
    path = str(tmp_path / "cached.py")
    editor = _CountingEditor()
    editor.file_path = path
    editor.setPlainText("def first():\n    return 1\n\ndef second():\n    return 2\n")
    editor.document().setModified(False)
    harness = _Harness(path, editor, str(tmp_path / "other.py"), _editor("other.py", "pass\n"))

    first = capture_editor_action_context(harness)
    cursor = editor.textCursor()
    cursor.setPosition(editor.toPlainText().index("return 2"))
    editor.setTextCursor(cursor)
    calls_before_second_capture = editor.to_plain_text_calls
    second = capture_editor_action_context(harness)

    assert first["current_function"] == "first"
    assert second["current_function"] == "second"
    assert editor.to_plain_text_calls == calls_before_second_capture

    editor.insertPlainText(" # changed")
    capture_editor_action_context(harness)
    assert editor.to_plain_text_calls == calls_before_second_capture + 1
