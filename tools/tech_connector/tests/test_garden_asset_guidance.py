"""Offscreen navigation checks for dedicated controls and informational tabs."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton
from shiboken6 import isValid

from tech_connector.game_engine.assets import AssetDatabase
from tech_connector.ui.game_engine.asset_editor_workspace import (
    DedicatedAssetEditor,
    editor_pages_for_asset,
)


@pytest.fixture
def editor(tmp_path):
    app = QApplication.instance() or QApplication([])
    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    widget = DedicatedAssetEditor(tmp_path, database)
    widget.resize(900, 590)
    widget.show()
    app.processEvents()
    yield widget
    widget.close()
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def _open(editor, type_id):
    record = editor.operations.create_asset(type_id, "Bridge", properties={"weight": 0.75})
    assert editor.open_asset(record.asset_id)
    QApplication.processEvents()
    return editor.database.asset(record.asset_id)


def _tab(editor, name):
    tabs = editor.pages
    index = next(index for index in range(tabs.count()) if tabs.tabText(index) == name)
    tabs.setCurrentIndex(index)
    return tabs.currentWidget()


def _button(page, name):
    return next(control for control in page.findChildren(QPushButton) if control.text() == name)


def test_informational_debugger_points_to_real_controls_without_editing(editor, monkeypatch):
    record = _open(editor, "tc.behavior")
    original = record.source_path.read_bytes()
    page = _tab(editor, "Debugger")
    index = editor.pages.currentIndex()
    assert "These tabs are guides" in editor.workflow_guide.purpose_label.text()
    assert "debug" not in editor.workflow_guide.steps_label.text().lower()
    assert not editor.pages.tabIcon(index).isNull()
    assert editor.pages.tabBar().accessibleTabName(index) == "Debugger guide"
    assert "no live debugger" in page.findChild(QLabel, "assetPageGuidance").text()
    editor.properties_toggle.setChecked(False)
    QTest.keyClick(_button(page, "Show properties"), Qt.Key_Space)
    assert editor.properties.isVisible()
    assert editor.properties.hasFocus()
    assert editor.properties.currentColumn() == 1
    dialogs = []
    monkeypatch.setattr(QMessageBox, "information", lambda _, title, message: dialogs.append(title))
    _button(page, "Validate asset").click()
    assert dialogs == ["Asset Validation"]
    assert record.source_path.read_bytes() == original
    assert not editor._specialized_dirty


def test_real_tool_opens_first_and_preserves_the_navigation_contract(editor):
    _open(editor, "tc.simulation_profile")
    tabs = editor.pages
    labels = tuple(tabs.tabText(index) for index in range(tabs.count()))
    assert labels == editor_pages_for_asset("tc.simulation_profile")
    assert labels[tabs.currentIndex()] == "Solver Graph"
    assert tabs.tabIcon(tabs.currentIndex()).isNull()
    assert _tab(editor, "Viewport").accessibleName() == "Viewport guide"
    page = _tab(editor, "Profiler")
    assert "Tools → Profiler" in page.findChild(QLabel, "assetPageGuidance").text()
    assert "live cost" not in tabs.tabToolTip(tabs.currentIndex())


def test_dependency_action_and_real_debugger_remain_distinct(editor, monkeypatch):
    _open(editor, "tc.data")
    old = _tab(editor, "Usage")
    dialogs = []
    monkeypatch.setattr(QMessageBox, "information", lambda _, title, message: dialogs.append(title))
    _button(old, "View dependencies").click()
    assert dialogs == ["Asset References"]
    _open(editor, "tc.animation_controller")
    assert "These tabs are guides" not in editor.workflow_guide.purpose_label.text()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert not isValid(old)
    debugger = _tab(editor, "Debugger")
    assert editor.pages.tabIcon(editor.pages.currentIndex()).isNull()
    assert debugger.accessibleName() == "Debugger"
    assert _button(debugger, "Step").isEnabled()
    assert "simulated transitions" in debugger.findChild(QLabel, "assetPageGuidance").text()
