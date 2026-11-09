from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QTabWidget,
    QWidget,
)

from tech_connector.app.main_window_editor import MainWindowEditorMixin


class BottomControlsVisibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _harness(self):
        class Harness(MainWindowEditorMixin):
            def __init__(self) -> None:
                self.bottom_controls_widget = QWidget()
                self.bottom_controls_widget.resize(640, 180)
                self.bottom_controls_widget.show()
                self.bottom_controls_tabs = QTabWidget(self.bottom_controls_widget)
                self.bottom_controls_tabs.addTab(QWidget(), "Chat")
                self.bottom_controls_tabs.addTab(QWidget(), "System Status")
                self.bottom_controls_tabs.setCurrentIndex(1)
                self.bottom_controls_draft = QLineEdit(
                    "Keep this in-progress prompt", self.bottom_controls_widget
                )
                self.bottom_controls_restore_widget = QWidget()
                restore_layout = QHBoxLayout(self.bottom_controls_restore_widget)
                self.bottom_controls_restore_btn = QPushButton(
                    "Show panel", self.bottom_controls_restore_widget
                )
                restore_layout.addWidget(self.bottom_controls_restore_btn)
                self.bottom_controls_restore_widget.hide()
                self.toggle_bottom_controls_btn = QPushButton("Hide")
                self.settings = {"show_bottom_controls": True}
                self.saved = 0

            def schedule_window_state_save(self) -> None:
                self.saved += 1

        return Harness()

    def test_panel_hides_as_one_unit_and_has_a_restore_control(self) -> None:
        window = self._harness()
        panel = window.bottom_controls_widget
        original_size = panel.size()
        window.set_bottom_controls_visible(False)
        self.assertFalse(panel.isVisible())
        self.assertTrue(window.bottom_controls_restore_widget.isVisible())
        self.assertTrue(window.bottom_controls_restore_btn.isVisible())
        self.assertFalse(panel.isAncestorOf(window.bottom_controls_restore_btn))
        self.assertFalse(window.settings["show_bottom_controls"])
        self.assertEqual(1, window.saved)
        window.toggle_bottom_controls_panel()
        self.assertIs(panel, window.bottom_controls_widget)
        self.assertTrue(panel.isVisible())
        self.assertFalse(window.bottom_controls_restore_widget.isVisible())
        self.assertFalse(window.bottom_controls_restore_btn.isVisible())
        self.assertTrue(window.settings["show_bottom_controls"])
        self.assertEqual(original_size, panel.size())
        self.assertEqual(1, window.bottom_controls_tabs.currentIndex())
        self.assertEqual(
            "Keep this in-progress prompt", window.bottom_controls_draft.text()
        )

    def test_fullscreen_exit_respects_saved_bottom_panel_visibility(self) -> None:
        window = self._harness()
        window.settings["show_bottom_controls"] = False
        window.toggle_fullscreen_mode(True)
        window.toggle_fullscreen_mode(False)
        self.assertFalse(window.bottom_controls_widget.isVisible())
        self.assertTrue(window.bottom_controls_restore_btn.isVisible())


if __name__ == "__main__":
    unittest.main()
