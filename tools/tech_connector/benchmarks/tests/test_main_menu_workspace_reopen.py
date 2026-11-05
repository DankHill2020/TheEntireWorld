"""Regression tests for reopening closed workspace tabs from the Tools menu."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMenu, QWidget

from tech_connector.ui.main_menu import _add_workspace_reopen_actions
from tech_connector.ui.detachable_tabs import DetachableTabWidget


class _WorkspaceWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.opened = []

    def open_editor_workspace_tab(self):
        self.opened.append("Editor")

    def open_search_symbols_workspace_tab(self):
        self.opened.append("Search / Symbols")

    def open_pipelines_workspace_tab(self):
        self.opened.append("Pipelines")


class MainMenuWorkspaceReopenTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_tools_actions_execute_workspace_reopen_methods(self):
        window = _WorkspaceWindow()
        menu = QMenu(window)
        actions = _add_workspace_reopen_actions(menu, window)

        for label in ("Editor", "Search / Symbols", "Pipelines"):
            actions[label].trigger()

        self.assertEqual(
            ["Editor", "Search / Symbols", "Pipelines"],
            window.opened,
        )
        self.assertEqual("Ctrl+Shift+E", actions["Editor"].shortcut().toString())

    def test_closed_editor_tab_can_be_restored(self):
        tabs = DetachableTabWidget(tab_type="feature")
        editor = QWidget()
        tabs.addTab(editor, "Editor")

        tabs.set_tab_visible("Editor", False)
        self.assertEqual(-1, tabs.indexOf(editor))

        tabs.set_tab_visible("Editor", True)
        self.assertGreaterEqual(tabs.indexOf(editor), 0)
        self.assertTrue(tabs.is_tab_visible("Editor"))


if __name__ == "__main__":
    unittest.main()
