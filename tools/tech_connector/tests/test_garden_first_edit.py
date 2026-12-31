"""Exercise first-use navigation without opening a player or touching the user's project."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QFont, QFontDatabase, QFontMetrics
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

from tech_connector.ui.detachable_tabs import DetachableTabWidget
from tech_connector.ui.game_engine.engine_workspace import EngineWorkspaceWindow, GardenGameHome


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def workspace(app, tmp_path):
    def build(parent):
        viewport = QWidget(parent)
        viewport.anim_timeline = QWidget(viewport)
        viewport._mesh_toolbar_frame = QWidget(viewport)
        viewport.viewer_getting_started_hint = QWidget(viewport)
        viewport.viewer_getting_started_hint.hide()
        viewport.selected_level_actor_proxies = lambda: []
        return viewport

    window = EngineWorkspaceWindow(tmp_path, viewport_factory=build)
    try:
        yield window
    finally:
        window.command_palette.close()
        window.close()
        window.deleteLater()
        app.processEvents()


def test_first_open_and_return_show_only_relevant_actions(app, tmp_path):
    home = GardenGameHome()
    try:
        home.resize(1150, 570)
        home.show()
        app.processEvents()
        assert home.make_template_button.isVisible()
        assert home.preview.isVisible() and home.preview.blocks
        assert not home.view_level_button.isVisible()
        assert not home.play_button.isVisible()
        assert not home.readiness_frame.isVisible()
        home.production_toggle.click()
        assert home.readiness_frame.isVisible() and home.readiness_button.isVisible()
        level = tmp_path / "Rock Garden.tcscene"
        level.touch()
        home.set_level(str(level), loaded=True, world={"player_experience": {"objective": "Find the gate"}})
        assert home.first_play.text() == "Find the gate"
        assert not home.preview.isVisible()  # A different level must never show the starter map.
        assert home.play_button.isEnabled()
        home.show_loading(str(level), True)
        assert not home.play_button.isEnabled()
        assert not home.open_level_button.isEnabled()
        home.set_level()
        assert not home.first_play.text() and not home.level_heading.toolTip()
    finally:
        home.close()


def test_preview_text_has_real_glyphs_and_actions_fit_on_windows(app):
    # The Windows offscreen plugin can start with a font containing no Latin
    # glyphs, which otherwise produces valid PNGs of empty boxes.
    if os.name != "nt":
        return
    font_ids = []
    home = GardenGameHome()
    try:
        for name in ("segoeui", "seguisb", "segoeuib"):
            font = Path(os.environ["WINDIR"]) / "Fonts" / (name + ".ttf")
            if font.is_file():
                font_ids.append(QFontDatabase.addApplicationFont(str(font)))
        home.setFont(QFont("Segoe UI", 10))
        for width in (380, 530, 1000):
            home.resize(width, 412)
            home.show()
            app.processEvents()
            for widget in (home.heading, home.make_template_button, home.open_level_button):
                assert all(QFontMetrics(widget.font()).inFont(c) for c in "Garden123")
                assert widget.mapTo(home.home_content, widget.rect().topRight()).x() < home.home_scroll.viewport().width()
            assert home.preview.isVisible() == (width == 1000)
    finally:
        home.close()
        for font_id in font_ids:
            if font_id >= 0:
                QFontDatabase.removeApplicationFont(font_id)


def test_tool_search_keeps_nested_menu_actions_alive_and_prioritizes_context(workspace, tmp_path):
    palette = workspace.command_palette
    for _ in range(3):
        workspace.game_home.search_button.click()
        assert all(isValid(action) for action in palette._visible_actions)
        assert palette._visible_actions[0] is workspace.new_game_action
        assert workspace.pick_object_action in palette._visible_actions
        palette.search_edit.setText("inspector position")
        assert palette._visible_actions[0] is workspace.move_object_action
        assert not palette.activate_current()
        palette.close()
    path = tmp_path / "Current.tcscene"
    path.touch()
    workspace.viewport._federated_scene_path = str(path)
    workspace.viewport._runtime_world_state = {"player_experience": {"hud_hint": "Space jumps"}}
    workspace._refresh_game_home()
    workspace.command_palette_action.trigger()
    assert palette.level_hint.text() == "Space jumps"
    assert palette._visible_actions[0] is workspace.pick_object_action
    assert palette.activate_current()
    assert workspace.central_pages.currentWidget() is workspace.viewport
    assert not workspace.world_outliner_dock.isHidden()
    assert workspace.tool_actions["select"].isChecked()
    workspace.command_palette_action.trigger()
    palette.search_edit.setText("move an object")
    assert palette.activate_current()
    assert workspace.tool_actions["translate"].isChecked()


def test_game_layout_preserves_user_choices_and_dismissed_panels(workspace):
    view = workspace.viewport
    world = {"player_experience": {"objective": "Take the high route"}}
    workspace._update_level_guide(world)
    assert workspace.current_authoring_context == "engine"
    assert view._mesh_toolbar_frame.isHidden() and view.anim_timeline.isHidden()
    workspace.timeline_action.trigger()
    assert not view.anim_timeline.isHidden()
    combo = workspace.authoring_context
    combo.setCurrentIndex(combo.findData("all"))
    combo.activated.emit(combo.currentIndex())
    workspace._update_level_guide(world)
    assert workspace.current_authoring_context == "all"
    assert not view._mesh_toolbar_frame.isHidden()
    assert view.viewer_getting_started_hint.isHidden()
    view.anim_timeline.is_playing = True
    workspace.set_authoring_context("engine")
    assert not view.anim_timeline.isHidden()


def test_content_browser_uses_the_workspace_creation_flow(monkeypatch, app, tmp_path):
    calls = []
    monkeypatch.setattr(EngineWorkspaceWindow, "create_game_template", lambda self: calls.append(self))
    window = EngineWorkspaceWindow(tmp_path, viewport_factory=lambda parent: QWidget(parent))
    try:
        window.asset_browser.create_starter_game()
        assert calls == [window]
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


def test_tab_move_resumes_painting_before_the_next_event(workspace, monkeypatch):
    source = DetachableTabWidget(tab_type="feature")
    destination = DetachableTabWidget(tab_type="feature")
    source.addTab(workspace, "The Garden")
    try:
        destination.move_tab_from_container(source, 0)
        assert workspace.updatesEnabled()
        assert not workspace._tab_reparent_in_progress
        assert workspace._document_state_timer.isActive()

        def activation_fails(_index):
            raise RuntimeError("Activation failed")

        monkeypatch.setattr(source, "_emit_current_activated", activation_fails)
        with pytest.raises(RuntimeError, match="Activation failed"):
            source.move_tab_from_container(destination, 0)
        assert workspace.updatesEnabled()
        assert not workspace._tab_reparent_in_progress
    finally:
        workspace.setParent(None)
        source.close()
        destination.close()
