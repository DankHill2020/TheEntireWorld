"""Offscreen coverage for choosing, inspecting and changing a Garden starter."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tech_connector.ui.game_engine.game_template_dialog import GameTemplateDialog
from tech_connector.ui.game_engine.template_layout_preview import TemplateLayoutPreview


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def picker(app, tmp_path):
    dialog = GameTemplateDialog(tmp_path)
    dialog.show()
    app.processEvents()
    try:
        yield dialog
    finally:
        dialog.close()
        dialog.deleteLater()
        app.processEvents()


def test_starter_explains_the_first_play_and_next_action(picker):
    assert picker._selected_template()["qualified_id"] == "third_person/none"
    assert picker.stage.text() == "Recommended"
    info = picker.api.preview_game_template("third_person", "none")["player_experience"]
    assert picker.objective.text() == info["objective"]
    assert picker.recovery.text() == info["recovery"]
    assert "WASD" in picker.instructions.text()
    assert not picker.setup_hint.isVisible()
    assert picker.next_action.currentData() == "view"
    for action, label in (("play", "Create and play"), ("home", "Create game"), ("view", "Create and open")):
        picker.next_action.setCurrentIndex(picker.next_action.findData(action))
        assert picker.create_button.text() == label
        assert picker.create_button.isEnabled()


def test_search_confirmation_never_creates_a_game(picker, app, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(picker.api, "create_game_project_from_template", lambda **kw: calls.append(kw))
    picker.search.setFocus()
    picker.search.setText("survival-horror")
    QTest.keyClick(picker.search, Qt.Key_Return)
    app.processEvents()
    assert picker.template_list.hasFocus()
    assert picker._creation_task is None and not calls
    assert picker.stage.text() == "Preview"
    assert picker.create_button.isEnabled() and picker.setup_hint.isVisible()
    assert "flashlight" in picker.instructions.text().lower()
    picker.search.setText("unknown-xz-template")
    assert not picker.create_button.isEnabled()
    picker.clear_search.click()
    assert picker._selected_template()["qualified_id"] == "first_person/survival_horror"
    assert not list(tmp_path.rglob("*.tcscene"))


def test_switching_templates_clears_irrelevant_controls_and_preserves_settings(picker):
    picker.name_edit.setText("MyGame")
    picker.next_action.setCurrentIndex(picker.next_action.findData("play"))
    for query, warning in (("virtual reality", "headset"), ("handheld ar", "AR device")):
        picker.search.setText(query)
        assert picker.stage.text() == "Experimental"
        assert warning in picker.setup_hint.text()
        assert picker.create_button.isEnabled()
    picker.search.setText("blank")
    assert not picker.instructions.isVisible() and "empty" in picker.stage.text().lower()
    picker.search.setText("recommended")
    assert picker.instructions.isVisible() and not picker.setup_hint.isVisible()
    assert picker.name_edit.text() == "MyGame" and picker.next_action.currentData() == "play"
    picker.more.click()
    picker.platform_combo.setCurrentIndex(picker.platform_combo.findData("web"))
    assert picker.build_hint.isVisible() and picker.create_button.isEnabled()
    picker.platform_combo.setCurrentIndex(picker.platform_combo.findData("windows"))
    assert not picker.build_hint.isVisible()


def test_small_picker_wraps_guide_after_each_catalog_change(picker, app):
    font = QFont(picker.font())
    font.setPointSize(14)
    picker.setFont(font)
    picker.resize(700, 440)
    picker.more.click()
    app.processEvents()
    for index in range(picker.template_list.count()):
        picker.template_list.setCurrentRow(index)
        # Qt posts a second layout pass when the scroll area changes its content height.
        app.processEvents()
        app.processEvents()
        assert picker.details.horizontalScrollBar().maximum() == 0
        for item in (picker.objective, picker.instructions, picker.recovery, picker.setup_hint):
            if item.isVisible():
                assert item.height() >= item.heightForWidth(item.width()) - 1, item.text()


def test_unavailable_adapter_preview_does_not_show_previous_level(picker, monkeypatch):
    def unavailable(*_args):
        raise KeyError("Unknown recipe")

    monkeypatch.setattr(picker.api, "preview_game_template", unavailable)
    picker.search.setText("combat")
    assert picker.preview.isHidden() and not picker.preview.markers
    assert picker.objective.text() == picker._selected_template()["description"]
    assert not picker.instructions.isVisible() and not picker.recovery.isVisible()
    assert "No layout" in picker.setup_hint.text()
    assert picker.create_button.isEnabled()


def test_layout_ignores_invalid_geometry_and_resets_cleanly(app):
    widget = TemplateLayoutPreview()
    widget.resize(320, 172)
    widget.set_world({"entities": [
        None, {"role": ["player"]}, {"role": "enemy", "transform": None},
        {"role": "player", "transform": {"position": [1, 0, -2]}},
        {"role": "pickup", "transform": {"position": [0, float("nan"), 0]}},
        {"role": "enemy", "transform": {"position": [0, 0]}},
        {"role": "platforming_obstacle", "transform": {"position": [0, 0, 1]}},
        {"role": "interactive_prop", "transform": {"position": [0, 0, 1], "scale": "xyz"}},
        {"role": "environment_prop", "transform": {"position": [1, 2, 3], "rotation": [0, float("inf"), 0]}},
    ]})
    assert widget.legend == ["Start"] and len(widget.blocks) == 1
    assert widget.bounds.isValid() and not widget.grab().isNull()
    for malformed in (None, {"entities": None}, {"entities": 3}, []):
        widget.set_world(malformed)
        assert not widget.markers and not widget.blocks and not widget.legend
    widget.deleteLater()
