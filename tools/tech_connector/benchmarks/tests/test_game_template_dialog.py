from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from tech_connector.ui.game_engine.game_template_dialog import GameTemplateDialog


class _DatabaseStub:
    def __init__(self, stems: tuple[str, ...] = ()) -> None:
        self._records = [SimpleNamespace(source_path=Path(f"C:/project/Assets/{stem}.tcasset")) for stem in stems]

    def list_assets(self):
        return list(self._records)


class _TemplateApiStub:
    def __init__(self, stems: tuple[str, ...] = ()) -> None:
        self.database = _DatabaseStub(stems)
        self.calls: list[dict] = []

    def available_game_templates(self):
        return ({
            "template_id": "playable_sandbox", "variant_id": "standard",
            "display_name": "Playable Sandbox", "description": "A playable starter game.",
            "dimensionality": "3d", "camera_mode": "third_person", "movement_mode": "free_3d",
            "default_visual_style": "stylized_pbr", "maturity": "production",
        },)

    def available_game_quality_profiles(self):
        return ()

    def game_project_name_availability(self, project_name):
        token = str(project_name).casefold()
        stems = {record.source_path.stem.casefold() for record in self.database.list_assets()}
        used = any(token == stem or f"_{token}_" in f"_{stem}_" for stem in stems)
        return {"project_name": project_name, "available": not used, "conflicts": []}

    def create_game_project_from_template(self, **arguments):
        self.calls.append(dict(arguments))
        return {
            "template_id": arguments["template_id"], "variant_id": arguments["variant_id"],
            "level_asset_id": "level-1", "ready_to_play": True,
            "validation": {"ready_to_play": True, "issues": []},
        }


def _wait_for_creation(dialog: GameTemplateDialog, timeout_ms: int = 3000) -> None:
    elapsed = 0
    while dialog._creation_task is not None and elapsed < timeout_ms:
        QTest.qWait(20)
        elapsed += 20
    assert dialog._creation_task is None


def test_template_dialog_chooses_a_collision_free_default_name(tmp_path):
    app = QApplication.instance() or QApplication([])
    api = _TemplateApiStub(("IM_StarterGame", "L_StarterGame2_Default"))
    dialog = GameTemplateDialog(tmp_path, api=api)
    try:
        assert dialog.name_edit.text() == "StarterGame3"
    finally:
        dialog.close()
        app.processEvents()


def test_template_creation_runs_off_ui_thread_and_finishes_safely(tmp_path):
    app = QApplication.instance() or QApplication([])
    api = _TemplateApiStub()
    dialog = GameTemplateDialog(tmp_path, api=api)
    dialog.show()
    try:
        dialog._create()
        assert dialog._creation_task is not None
        assert dialog.create_button.isEnabled() is False
        assert not dialog.name_edit.isEnabled() and not dialog.template_list.isEnabled()
        dialog.reject()
        assert dialog.result() == 0
        _wait_for_creation(dialog)
        assert dialog.result() == QDialog.Accepted
        assert api.calls[0]["project_name"] == "StarterGame"
        assert dialog.receipt["ready_to_play"] is True
    finally:
        dialog.close()
        app.processEvents()


def test_template_collision_race_is_recovered_inline_without_an_error_dialog(tmp_path):
    app = QApplication.instance() or QApplication([])
    api = _TemplateApiStub(("IM_StarterGame",))
    dialog = GameTemplateDialog(tmp_path, api=api)
    try:
        dialog.name_edit.setText("StarterGame")
        dialog._creation_task = None
        dialog._creation_finished({
            "receipt": None, "error_type": "FileExistsError", "error": "race",
        })
        assert dialog.name_edit.text() == "StarterGame2"
        assert "Ready to create StarterGame2" in dialog.status_label.text()
        assert dialog.result() == 0
    finally:
        dialog.close()
        app.processEvents()


def test_non_name_file_collision_reports_the_real_resource_error(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    api = _TemplateApiStub()
    shown = []
    monkeypatch.setattr(
        "tech_connector.ui.game_engine.game_template_dialog.QMessageBox.critical",
        lambda _parent, title, message: shown.append((title, message)),
    )
    dialog = GameTemplateDialog(tmp_path, api=api)
    try:
        dialog._creation_finished({
            "receipt": None, "error_type": "FileExistsError",
            "error": "Shared starter texture differs from the built-in resource.",
        })
        assert dialog.name_edit.text() == "StarterGame"
        assert "resource conflicted" in dialog.status_label.text()
        assert shown == [(
            "Starter game was not created",
            "Shared starter texture differs from the built-in resource.",
        )]
    finally:
        dialog.close()
        app.processEvents()


def test_catalog_preview_is_the_same_read_only_world_for_tools_and_the_picker(tmp_path):
    from tech_connector.services.engine_editor_operation_service import (
        call_preview_game_template, editor_operation_registry,
    )

    app = QApplication.instance() or QApplication([])
    dialog = GameTemplateDialog(tmp_path)
    try:
        assert dialog._selected_template()["qualified_id"] == "third_person/none"
        key = "editor.preview_game_template"
        spec = editor_operation_registry(only=key)[key]
        assert spec.context_read_safe and not spec.mutates_project
        unseen = tmp_path / "not-created"
        for index, row in enumerate(dialog.api.available_game_templates()):
            dialog.template_list.setCurrentRow(index)
            world = call_preview_game_template(project_root=unseen, template_id=row["qualified_id"])
            assert dialog.objective.text() == world["player_experience"]["objective"]
            assert dialog.objective.text()
            assert not dialog.preview.isHidden()
            assert "player_experience" in spec.invocation_contract["result_fields"]
        assert not unseen.exists()
        assert not list(tmp_path.rglob("*.tcscene"))
    finally:
        dialog.close()
        app.processEvents()


def test_filter_retains_user_style_and_recovers_from_empty_results(tmp_path):
    app = QApplication.instance() or QApplication([])
    dialog = GameTemplateDialog(tmp_path)
    try:
        dialog.resize(730, 460)
        dialog.show()
        dialog.visual_style_combo.setCurrentIndex(0)
        dialog.visual_style_combo.activated.emit(0)
        style = dialog.visual_style_combo.currentData()
        dialog.search.setText("no-matching-feature")
        assert not dialog.create_button.isEnabled() and dialog._selected_template() is None
        assert "No matches" in dialog.status_label.text()
        dialog.search.setText("time trial")
        assert dialog.create_button.isEnabled()
        assert dialog._selected_template()["qualified_id"] == "vehicle/time_trial"
        assert dialog.visual_style_combo.currentData() == style
        dialog.more.click()
        QTest.qWait(35)
        assert dialog.advanced.isVisible()
        assert not dialog.platform_combo.visibleRegion().isEmpty()
        assert dialog.details.horizontalScrollBar().maximum() == 0
        dialog.search.clear()
        assert dialog._selected_template()["qualified_id"] == "vehicle/time_trial"
    finally:
        dialog.close()
        app.processEvents()


def _level_workspace(tmp_path):
    from PySide6.QtCore import Signal
    from PySide6.QtWidgets import QWidget
    from tech_connector.ui.game_engine.engine_workspace import EngineWorkspaceWindow

    class Viewport(QWidget):
        scene_load_finished = Signal(bool, str, str, float)
        _federated_scene_path = ""
        _scene_lifecycle = SimpleNamespace(dirty=False)

        def load_federated_scene_file_async(self, path):
            return True

        def finish(self, path, success=True):
            if success:
                self._federated_scene_path = str(path)
            self.scene_load_finished.emit(success, str(path), "" if success else "Bad archive", 2.0)

    window = EngineWorkspaceWindow(tmp_path, viewport_factory=Viewport)
    first = tmp_path / "first.tcscene"
    second = tmp_path / "second.tcscene"
    for path in (first, second):
        path.write_text("{}", encoding="utf8")
    window.editor_state.touch_level(first)
    return window, first, second


def test_play_is_bound_to_one_load_and_returns_to_edit_on_player_exit(tmp_path):
    app = QApplication.instance() or QApplication([])
    window, first, second = _level_workspace(tmp_path)
    launched = []
    window.playRequested.connect(launched.append)
    try:
        assert window.play_current_level_in_editor()
        assert not window.load_level(second)
        assert not window.play_action.isEnabled()
        assert not window.set_mode("play")
        window.viewport.finish(first, False)
        assert "Bad archive" in window.status_label.text()
        assert window.load_level(second)
        window.viewport.finish(second)
        assert launched == []
        assert window.play_current_level_in_editor()
        assert launched == [str(second)]
        window._sync_player_status("error", "Failed to compile")
        assert window._mode == "edit" and window.play_action.isEnabled()
        assert "Failed to compile" in window.status_label.text()
        assert window.play_current_level_in_editor()
        window._sync_player_status("ready", "Player exited")
        assert window._mode == "edit" and window.play_action.isEnabled()
    finally:
        window.close()
        app.processEvents()


def test_stop_cancels_pending_play_and_dirty_edits_survive_cancelled_open(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    app = QApplication.instance() or QApplication([])
    window, first, second = _level_workspace(tmp_path)
    launched = []
    window.playRequested.connect(launched.append)
    try:
        assert window.play_current_level_in_editor()
        assert window.stop_action.isEnabled()
        window.stop_action.trigger()
        window.viewport.finish(first)
        assert not launched and window.current_level_path == str(first)
        window.viewport._scene_lifecycle.dirty = True
        monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Cancel)
        assert not window.load_level(second)
        assert window.current_level_path == str(first) and window.viewport._scene_lifecycle.dirty
        assert not window._pending_level_load_path
    finally:
        window.close()
        app.processEvents()


def test_stop_during_launch_closes_only_the_new_session():
    from tech_connector.app.main_window_editor import MainWindowEditorMixin

    messages, stopped = [], []
    owner = SimpleNamespace(
        _tc_player_worker=SimpleNamespace(action="play"),
        _set_kingdom_session_state=lambda state, text: messages.append(state),
        engine_play_btn=SimpleNamespace(setEnabled=lambda enabled: None),
        engine_stop_btn=SimpleNamespace(setEnabled=lambda enabled: None),
    )
    assert MainWindowEditorMixin.stop_tc_play_in_editor(owner)
    assert owner._tc_player_worker.stop_when_ready
    MainWindowEditorMixin._tc_play_started(owner, SimpleNamespace(stop=lambda: stopped.append(True)))
    assert stopped == [True] and messages[-1] == "ready"
    assert owner._tc_player_worker is None
