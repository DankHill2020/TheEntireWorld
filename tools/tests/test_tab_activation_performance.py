import os
import subprocess
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tech_connector.app.main_window_editor import MainWindowEditorMixin
from tech_connector.services.knowledge_background_service import KnowledgeBuildWorker


def _app():
    return QApplication.instance() or QApplication([])


class _EditorStateHost(QObject, MainWindowEditorMixin):
    def __init__(self):
        super().__init__()
        self.save_count = 0
        self.structure_count = 0
        self.editor_structure_timer = QTimer(self)
        self.editor_structure_timer.setSingleShot(True)
        self.editor_structure_timer.timeout.connect(self.refresh_editor_structure)

    def save_editor_state(self):
        self.save_count += 1

    def refresh_editor_structure(self):
        self.structure_count += 1


def test_editor_tab_persistence_is_deferred_and_coalesced():
    app = _app()
    host = _EditorStateHost()

    for _ in range(8):
        host.schedule_editor_state_save()

    QTest.qWait(100)
    assert host.save_count == 0

    QTest.qWait(450)
    assert host.save_count == 1
    assert app is QApplication.instance()
    host.deleteLater()


def test_editor_outline_refresh_waits_for_repaint_and_coalesces():
    app = _app()
    host = _EditorStateHost()

    for _ in range(8):
        host.schedule_editor_structure_refresh()

    assert host.structure_count == 0
    QTest.qWait(70)
    assert host.structure_count == 1
    assert app is QApplication.instance()
    host.deleteLater()


def test_windows_index_worker_yields_priority_to_the_ui():
    worker = KnowledgeBuildWorker(project_roots=[])
    with patch("tech_connector.services.knowledge_background_service.os.name", "nt"):
        flags = worker._creationflags()

    assert flags & getattr(subprocess, "CREATE_NO_WINDOW", 0)
    assert flags & getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
    worker.deleteLater()
