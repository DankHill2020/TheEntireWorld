"""Headless exercises of Garden command discovery and state changes."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from tech_connector.ui.game_engine.animation_timeline import AnimationFrameSequence, AnimationTimelineBar
from tech_connector.ui.game_engine.engine_workspace import EngineCommandPalette, EngineWorkspaceWindow


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def workspace(app, tmp_path):
    def build_viewport(parent):
        viewport = QWidget(parent)
        viewport.anim_timeline = AnimationTimelineBar(AnimationFrameSequence(), parent=viewport)
        viewport.selected_level_actor_proxies = lambda: []
        return viewport

    window = EngineWorkspaceWindow(tmp_path, viewport_factory=build_viewport)
    try:
        yield window
    finally:
        window.command_palette.close()
        window.close()
        window.deleteLater()
        app.processEvents()


def test_search_all_shortcuts_and_keep_keyboard_focus(app):
    action = QAction("Zoom selected")
    action.setShortcuts([QKeySequence("Ctrl+R"), QKeySequence("Alt+R")])
    other = QAction("Zoom everything")
    hidden = QAction("Zoom hidden")
    hidden.setVisible(False)
    actions = [action, other, hidden]
    commands = [("Camera", a.text(), a) for a in actions]
    palette = EngineCommandPalette(lambda: commands)
    triggered = []
    palette.commandTriggered.connect(triggered.append)
    palette.show_palette()
    try:
        search = palette.search_edit
        search.setText("alt+r")
        assert palette.command_list.count() == 1
        assert "Zoom selected" in palette.command_list.currentItem().text()
        search.setText("camera zoom")
        assert palette.command_list.count() == 2
        QTest.keyClick(search, Qt.Key_Down)
        assert palette.command_list.currentRow() == 1
        QTest.keyClick(search, Qt.Key_Up)
        QTest.keyClick(search, Qt.Key_Return)
        assert triggered == ["Zoom everything"]
    finally:
        palette.close()


def test_disabled_action_rechecked_before_dispatch_and_on_recovery(app):
    action = QAction("Rebuild")
    action.setStatusTip("Wait for the previous build to finish.")
    performed = []
    action.triggered.connect(lambda: performed.append("rebuilt"))
    palette = EngineCommandPalette(lambda: [("Build", action.text(), action)])
    palette.show_palette()
    try:
        action.setEnabled(False)
        assert "previous build" in palette.hint_label.text()
        assert not palette.activate_current()
        assert palette.isVisible()
        assert "previous build" in palette.hint_label.text()
        assert "previous build" in palette.command_list.currentItem().data(Qt.AccessibleDescriptionRole)
        assert performed == []
        action.setEnabled(True)
        assert "Enter to run" in palette.hint_label.text()
        assert palette.activate_current()
        assert performed == ["rebuilt"]
    finally:
        palette.close()


def test_palette_includes_toolbar_tools_once_and_explains_missing_context(workspace):
    palette = workspace.command_palette
    workspace.show_command_palette()
    assert palette._visible_actions.count(workspace.play_action) == 1
    assert palette._visible_actions.count(workspace.game_home_action) == 1
    palette.search_edit.setText("W")
    assert palette._visible_actions[0] is workspace.tool_actions["translate"]
    assert "Level Editor" in palette.hint_label.text()
    for query, needle in (
        ("Alt+P", "template"), ("F8", "Alt+P"), ("F10", "Alt+S"),
        ("Ctrl+D", "World Outliner"), ("Play Sequence", "Level Sequence"),
    ):
        palette.search_edit.setText(query)
        assert not palette.activate_current(), query
        assert needle in palette.hint_label.text(), query
        assert palette.isVisible()
    palette.search_edit.setText("Alt+P")
    workspace._pending_level_load_path = "pending.tcscene"
    workspace._update_runtime_controls()
    assert not palette.activate_current()
    assert "finish opening" in palette.hint_label.text()


def test_palette_changes_mode_and_explains_why_play_is_unavailable(workspace):
    workspace.show_command_palette()
    palette = workspace.command_palette
    palette.search_edit.setText("Alt+S")
    assert palette.activate_current()
    assert workspace._mode == "simulate"
    workspace.show_command_palette()
    palette.search_edit.setText("Alt+P")
    assert "F8" in palette.hint_label.text()
    assert "unavailable" in palette.command_list.currentItem().text()
    assert not palette.activate_current()
    palette.search_edit.setText("F8")
    assert palette.activate_current()
    assert workspace._mode == "edit"


def test_garden_timeline_and_game_launch_are_distinct(workspace):
    timeline = workspace.viewport.anim_timeline
    assert timeline.play_btn.text() == "Play Animation"
    assert workspace.play_action.text() == "Play in Editor"
    timeline.toggle_playback()
    assert timeline.play_btn.accessibleName() == "Pause Animation"
    assert "Alt+P" in timeline.play_btn.toolTip()
    assert workspace._mode == "edit"
    timeline.toggle_playback()
    assert timeline.play_btn.text() == "Play Animation"


def test_removed_action_does_not_dispatch_a_different_command(app):
    from PySide6.QtCore import QCoreApplication, QEvent

    action = QAction("Old level")
    commands = [("Recent", "Old level", action)]
    palette = EngineCommandPalette(lambda: commands)
    palette.show_palette()
    try:
        commands.clear()
        action.deleteLater()
        QCoreApplication.sendPostedEvents(action, QEvent.DeferredDelete)
        assert not palette.activate_current()
        assert "Search again" in palette.hint_label.text()
        palette.search_edit.setText("new")
        assert "No matching commands" in palette.hint_label.text()
    finally:
        palette.close()
