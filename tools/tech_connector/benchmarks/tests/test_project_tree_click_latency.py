"""Regression checks for root-folder expansion latency."""

from __future__ import annotations

import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QTreeWidget, QTreeWidgetItem

from tech_connector.app.main_window_editor import MainWindowEditorMixin


class ProjectTreeClickLatencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_root_prefetch_populates_without_expanding_rows(self):
        tree = QTreeWidget()
        unloaded = QTreeWidgetItem(["tools", "C:/depot/tools"])
        unloaded.setData(0, Qt.UserRole + 1, "unloaded")
        loaded = QTreeWidgetItem(["project", "C:/project"])
        loaded.setData(0, Qt.UserRole + 1, "loaded")
        tree.addTopLevelItems([unloaded, loaded])
        expand = Mock()
        owner = SimpleNamespace(project_tree=tree, on_project_tree_expanded=expand)

        MainWindowEditorMixin._prefetch_project_tree_roots(owner)

        expand.assert_called_once_with(unloaded)
        self.assertFalse(unloaded.isExpanded())
        self.assertFalse(loaded.isExpanded())
        tree.close()

    def test_lazy_tree_schedules_prefetch_after_initial_paint(self):
        tree = QTreeWidget()
        status = SimpleNamespace(setText=Mock())
        owner = SimpleNamespace(
            project_tree=tree,
            _project_tree_folder_workers={},
            project_roots=lambda: ["C:/depot/tools"],
            style=lambda: self.app.style(),
            status=status,
            update_project_header=Mock(),
            _prefetch_project_tree_roots=Mock(),
        )

        with patch("tech_connector.app.main_window_editor.QTimer.singleShot") as schedule:
            MainWindowEditorMixin.load_project_tree_lazy(owner)

        schedule.assert_called_once_with(40, owner._prefetch_project_tree_roots)
        self.assertEqual(1, tree.topLevelItemCount())
        self.assertFalse(tree.topLevelItem(0).isExpanded())
        tree.close()


if __name__ == "__main__":
    unittest.main()
