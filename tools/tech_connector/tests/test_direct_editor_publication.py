"""Offline checks for editor-specific publication through the guarded writer."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tech_connector.app import main_window_editor as ui
from tech_connector.editor import diff
from tech_connector.services import project_service
from tech_connector.services.project_edit import publication


SOURCE = "def get_count():\n    return 2\n"
PATCH = {"old": "return 2", "new": "return 3"}


def _window(monkeypatch, path):
    monkeypatch.setattr(ui, "QMessageBox", Mock())
    monkeypatch.setattr(project_service, "queue_project_index_updates", Mock())
    editor = Mock()
    editor.toPlainText.return_value = SOURCE
    editor.textCursor.return_value = None
    editor.document.return_value.isModified.return_value = False
    editor.blockSignals.return_value = False
    path.write_text(SOURCE, encoding="utf-8")
    window = Mock(current_file_path=str(path), code_editor=editor, open_editors={str(path): editor},
                  pending_editor_patch={**PATCH, "path": str(path), "reviewed_source": SOURCE},
                  last_applied_backup={"prior": {}})
    window.prepare_vcs_for_write.return_value = True
    return window


@pytest.mark.parametrize("action", ["apply_pending_editor_patch", "add_docstrings_to_current_file"])
@pytest.mark.parametrize("event", ["success", "unsaved", "checkout", "disk", "cancel"])
def test_editor_write_preserves_user_edits(monkeypatch, tmp_path, action, event):
    path = tmp_path / "subject.py"
    window = _window(monkeypatch, path)
    editor = window.code_editor
    if event == "unsaved":
        editor.document.return_value.isModified.return_value = True
    if event == "disk":
        path.write_text("# external\n" + SOURCE, encoding="utf-8")
    if event == "checkout":
        def edit_during_checkout(*args):
            editor.toPlainText.return_value = SOURCE + "# unsaved\n"
            return True
        window.prepare_vcs_for_write.side_effect = edit_during_checkout
    if event == "cancel":
        window.prepare_vcs_for_write.return_value = False
    before = path.read_bytes()
    getattr(ui.MainWindowEditorMixin, action)(window)
    if event == "success":
        after = path.read_text(encoding="utf-8")
        assert after != SOURCE
        editor.setPlainText.assert_called_once_with(after)
        window.prepare_vcs_for_write.assert_called_once()
        window.finalize_vcs_after_write.assert_called_once_with(str(path), existed_before=True)
        project_service.queue_project_index_updates.assert_called_once_with([str(path)])
        assert window.last_applied_backup[str(path)] == {"action": "modify", "content": SOURCE, "after": after}
    else:
        assert path.read_bytes() == before
        editor.setPlainText.assert_not_called()
        window.finalize_vcs_after_write.assert_not_called()
        assert window.last_applied_backup == {"prior": {}}


def test_worker_owns_patch_target_and_source(tmp_path):
    target = str(tmp_path / "subject.py")
    worker = SimpleNamespace(path=target, content=SOURCE)
    supplied = {**PATCH, "path": target, "reviewed_source": "invented"}
    assert ui._reviewed_symbol_patch(worker, supplied)["reviewed_source"] == SOURCE
    assert ui._reviewed_symbol_patch(worker, dict(supplied, path="other.py")) is None
    assert ui._reviewed_symbol_patch(worker, dict(supplied, production_readiness={"ready": False})) is None
    assert ui._reviewed_symbol_patch(worker, dict(supplied, production_readiness={"ready": "false"})) is None
    assert ui._reviewed_symbol_patch(worker, {"type": "project_changes"}) is None


def test_symbol_patch_refuses_ambiguous_or_changed_blocks(tmp_path):
    path = tmp_path / "subject.py"
    for content in (SOURCE * 2, "# edited\n" + SOURCE):
        path.write_text(content, encoding="utf-8")
        patch = {**PATCH, "path": str(path), "reviewed_source": content if content == SOURCE * 2 else SOURCE}
        assert diff.apply_patch(patch)[0] is False
        assert path.read_text(encoding="utf-8") == content


def test_symbol_patch_does_not_replace_competing_writer(monkeypatch, tmp_path):
    path = tmp_path / "subject.py"
    window = _window(monkeypatch, path)
    write = publication.write_reviewed_file

    def race(target, before, after):
        if target == path:
            target.write_text("newer", encoding="utf-8")
        write(target, before, after)

    monkeypatch.setattr(publication, "write_reviewed_file", race)
    ui.MainWindowEditorMixin.apply_pending_editor_patch(window)
    assert path.read_text(encoding="utf-8") == "newer"
    window.code_editor.setPlainText.assert_not_called()


def test_tab_change_blocks_patch(monkeypatch, tmp_path):
    path = tmp_path / "subject.py"
    window = _window(monkeypatch, path)
    window.current_file_path = str(tmp_path / "other.py")
    ui.MainWindowEditorMixin.apply_pending_editor_patch(window)
    assert path.read_text(encoding="utf-8") == SOURCE
    window.prepare_vcs_for_write.assert_not_called()
