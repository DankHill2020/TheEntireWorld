"""Regression checks for the user-facing update action."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget

from tech_connector.ui.main_menu import build_main_menu_bar


class _MenuWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.update_checks = 0

    def check_for_app_updates(self):
        self.update_checks += 1


class MainMenuUpdatesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_help_menu_exposes_working_check_for_updates_action(self):
        window = _MenuWindow()
        menu_bar = build_main_menu_bar(window)
        help_menu = next(action.menu() for action in menu_bar.actions() if action.text() == "Help")
        update_action = next(action for action in help_menu.actions() if action.text() == "Check for Updates...")

        update_action.trigger()

        self.assertEqual(1, window.update_checks)
        window.close()


if __name__ == "__main__":
    unittest.main()
