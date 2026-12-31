"""Exercise Garden's document ownership, save and switch boundaries without a player."""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.ui.game_engine.animation_timeline import AnimationFrameSequence, AnimationTimelineBar
from tech_connector.ui.game_engine.asset_editor_session import AssetEditorSession
from tech_connector.ui.game_engine.engine_workspace import EngineWorkspaceWindow


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def workspace(app, tmp_path, monkeypatch):
    def build_viewport(parent):
        viewport = QWidget(parent)
        viewport.anim_timeline = AnimationTimelineBar(AnimationFrameSequence(), parent=viewport)
        viewport.selected_level_actor_proxies = lambda: []
        viewport._scene_lifecycle = SimpleNamespace(dirty=False)
        return viewport

    def unexpected_dialog(_parent, title, message, *_args):
        pytest.fail(f"Unexpected dialog {title}: {message}")

    monkeypatch.setattr(QMessageBox, "warning", unexpected_dialog)
    monkeypatch.setattr(QMessageBox, "question", unexpected_dialog)
    window = EngineWorkspaceWindow(tmp_path, viewport_factory=build_viewport)
    try:
        yield window
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


def _edit_settings(window, title):
    api = TCEditorAPI(window.project_root, database=window.database)
    record = api.create_project_settings()
    assert window.open_asset_id(record.asset_id)
    editor = window.asset_editor
    page = dict(editor._specialized_widgets)["__project_settings__"]
    page.display_name.setText(title)
    page.display_name.editingFinished.emit()
    assert editor.has_unsaved_changes()
    return window.database.asset(record.asset_id)


def _edit_sequence(window, title="Intro"):
    record = window.sequence_service.create(title)
    assert window.open_asset_id(record.asset_id)
    window.sequence_editor.add_binding("Lighting")
    assert window._sequence_dirty
    return window.database.asset(record.asset_id)


def _name(record):
    return json.loads(record.source_path.read_bytes())["properties"]["project"]["display_name"]


def test_save_all_covers_asset_sequence_and_dirty_level_before_delayed_snapshot(workspace, monkeypatch):
    window = workspace
    project = _edit_settings(window, "Paper Valley")
    sequence = _edit_sequence(window)
    writes = []

    def save_level():
        writes.append("level")
        window.viewport._scene_lifecycle.dirty = False
        return True

    monkeypatch.setattr(window, "save_level", save_level)
    window.viewport._scene_lifecycle.dirty = True
    window.save_action.trigger()
    assert writes == ["level"]
    assert _name(project) == "Paper Valley"
    assert window.sequence_service.properties(sequence.asset_id)["bindings"][0]["name"] == "Lighting"
    assert not window._update_document_state_indicators()
    revision = window.database.asset(sequence.asset_id).revision
    assert window.save_all()
    assert window.database.asset(sequence.asset_id).revision == revision
    assert writes == ["level"]


def test_asset_only_save_never_opens_empty_level_dialog(workspace, monkeypatch):
    project = _edit_settings(workspace, "Oxbow")
    monkeypatch.setattr(workspace, "save_level", lambda: pytest.fail("No level to save"))
    assert workspace.save_all()
    assert _name(project) == "Oxbow"
    assert not workspace.asset_editor.session.recovery_path.exists()


def test_project_settings_reject_invalid_links_before_writing(workspace):
    project = _edit_settings(workspace, "Grove")
    before = project.source_path.read_bytes()
    page = dict(workspace.asset_editor._specialized_widgets)["__project_settings__"]
    page.default_level.setText("missing-level")
    assert not workspace.save_all()
    assert project.source_path.read_bytes() == before
    assert "missing-level" in workspace.status_label.text()
    assert workspace.asset_editor.has_unsaved_changes()
    page.default_level.clear()
    assert workspace.save_all()
    assert _name(project) == "Grove"


def test_pending_level_holds_drafts_until_loading_finishes(workspace):
    project = _edit_settings(workspace, "Harbor")
    before = project.source_path.read_bytes()
    workspace._pending_level_load_path = "Opening.tcscene"
    assert not workspace.save_all()
    assert project.source_path.read_bytes() == before
    assert workspace.asset_editor.has_unsaved_changes()
    workspace._pending_level_load_path = ""
    assert workspace.save_all()
    assert _name(project) == "Harbor"


@pytest.mark.parametrize("loaded", [False, True])
def test_recovery_changes_document_ownership_only_after_success(workspace, loaded):
    viewport = workspace.viewport
    old_path = str(workspace.project_root / "Current.tcscene")
    recovery_path = str(workspace.project_root / "Recovery.tcscene")
    viewport._federated_scene_path = old_path
    lifecycle = viewport._scene_lifecycle
    lifecycle.mark_dirty = lambda: setattr(lifecycle, "dirty", True)
    viewport.load_federated_scene_file_async = lambda path: path == recovery_path
    assert workspace.open_recovery_scene(recovery_path)
    assert workspace.current_level_path == old_path
    assert not lifecycle.dirty
    if loaded:
        viewport._federated_scene_path = recovery_path
    workspace._on_async_level_loaded(loaded, recovery_path, "", 0.0)
    assert workspace.current_level_path == ("" if loaded else old_path)
    assert lifecycle.dirty == loaded
    assert not workspace._pending_level_recovery
    if loaded:
        assert workspace._update_document_state_indicators() == ("Level",)
        assert "Save All" in workspace.status_label.text()
    else:
        assert "Could not open" in workspace.status_label.text()


def test_sequence_changed_by_another_editor_keeps_local_draft(workspace):
    sequence = _edit_sequence(workspace)
    local = workspace.sequence_editor.settings()
    external = workspace.sequence_service.properties(sequence.asset_id)
    external["display_name"] = "External timeline"
    workspace.sequence_service.update(sequence.asset_id, external)
    assert not workspace.save_all()
    assert "changed" in workspace.status_label.text()
    assert workspace.sequence_service.properties(sequence.asset_id) == external
    assert workspace.sequence_editor.settings() == local
    assert workspace._sequence_dirty


def test_dirty_sequence_cannot_bypass_failed_asset_compilation(workspace):
    sequence = _edit_sequence(workspace)
    workspace.asset_editor.compile_failed = True
    assert not workspace._confirm_pending_edits(for_play=True)
    assert "compilation" in workspace.status_label.text()
    assert workspace._sequence_dirty
    assert not workspace.sequence_service.properties(sequence.asset_id)["bindings"]


@pytest.mark.parametrize("reregister", [False, True])
def test_stale_draft_never_overwrites_external_edits(workspace, reregister):
    project = _edit_settings(workspace, "Local draft")
    sequence = _edit_sequence(workspace)
    original = sequence.source_path.read_bytes()
    document = json.loads(project.source_path.read_bytes())
    document["properties"]["project"]["display_name"] = "External version"
    project.source_path.write_text(json.dumps(document), encoding="utf-8")
    if reregister:
        workspace.database.register_asset(project.source_path, project.asset_type, asset_id=project.asset_id)
    assert not workspace.save_all()
    assert _name(project) == "External version"
    assert sequence.source_path.read_bytes() == original
    assert workspace.asset_editor.has_unsaved_changes() and workspace._sequence_dirty
    assert "Skipped" in workspace.status_label.text()
    assert "changed" in workspace.status_label.text()
    assert workspace.asset_editor.session.recovery_path.exists()


def test_partial_save_reports_saved_files_and_keeps_unsaved_sequence(workspace, monkeypatch):
    project = _edit_settings(workspace, "Pine Loop")
    sequence = _edit_sequence(workspace)
    before = sequence.source_path.read_bytes()
    monkeypatch.setattr(workspace.sequence_service, "update", lambda *_: None)
    assert not workspace.save_all()
    assert _name(project) == "Pine Loop"
    assert sequence.source_path.read_bytes() == before
    assert workspace._update_document_state_indicators() == ("Sequence",)
    assert "Already saved" in workspace.status_label.text()
    assert "could not be confirmed" in workspace.status_label.text()


def test_cancel_play_then_save_only_dependent_documents(workspace, monkeypatch):
    project = _edit_settings(workspace, "Secret Garden")
    sequence = _edit_sequence(workspace)
    workspace.viewport._scene_lifecycle.dirty = True
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Cancel)
    assert not workspace.set_mode("play")
    assert workspace._mode == "edit"
    assert _name(project) != "Secret Garden"
    assert not workspace.sequence_service.properties(sequence.asset_id)["bindings"]
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Save)
    assert workspace._confirm_pending_edits(for_play=True)
    assert _name(project) == "Secret Garden"
    assert workspace._update_document_state_indicators() == ("Level",)


def test_selecting_the_same_sequence_preserves_draft_and_cancel_keeps_owner(workspace, monkeypatch):
    first = _edit_sequence(workspace, "Arrival")
    second = workspace.sequence_service.create("Departure")
    assert workspace.open_asset_id(first.asset_id)
    before = workspace.sequence_editor.settings()
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Cancel)
    assert not workspace.open_asset_id(second.asset_id)
    assert workspace._sequence_asset_id == first.asset_id
    assert workspace.sequence_editor.settings() == before
    assert workspace._sequence_dirty
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Save)
    assert workspace.open_asset_id(second.asset_id)
    assert workspace.sequence_service.properties(first.asset_id) == before
    assert workspace._sequence_asset_id == second.asset_id


def test_missing_target_and_cancel_leave_asset_draft_intact(workspace, monkeypatch):
    project = _edit_settings(workspace, "Hidden Mill")
    assert not workspace.open_asset("missing", "tc.material", "unknown")
    assert workspace.open_asset_id(project.asset_id)
    assert workspace.asset_editor.has_unsaved_changes()
    other = TCEditorAPI(workspace.project_root, database=workspace.database).create_data_schema("Entries")
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Cancel)
    assert not workspace.open_asset_id(other.asset_id)
    assert workspace.asset_editor.asset_id == project.asset_id
    assert workspace.save_all()
    assert _name(project) == "Hidden Mill"


def test_edit_after_undo_cannot_inherit_discarded_saved_revision(tmp_path):
    session = AssetEditorSession(tmp_path)
    session.begin("example", "original", {"speed": 1})
    session.mark_saved({"speed": 2})
    assert session.undo() == {"speed": 1}
    session.record({"speed": 3}, "Change speed")
    assert session.dirty and not session.can_redo
    assert session.write_recovery({"speed": 3}).exists()
    assert session.read_recovery()["values"] == {"speed": 3}
