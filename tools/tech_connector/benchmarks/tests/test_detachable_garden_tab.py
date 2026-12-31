"""Regression checks for moving the live Garden between top-level windows."""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow

from tech_connector.ui.detachable_tabs import DetachableTabWidget
from tech_connector.ui.game_engine.engine_workspace import EngineWorkspaceWindow


class DetachableGardenTabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    @contextmanager
    def _temporary_garden(self, tabs):
        project = TemporaryDirectory()
        try:
            garden = EngineWorkspaceWindow(Path(project.name), parent=tabs, embedded=True)
            tabs.addTab(garden, "The Garden")
            try:
                yield garden
            finally:
                # The asset inventory can still own SQLite after a tab closes.
                # Drain only this project, after all the timing assertions.
                try:
                    deadline = time.monotonic() + 10
                    while garden.asset_browser._asset_scan_in_progress:
                        self.assertLess(time.monotonic(), deadline, "Asset scan did not finish")
                        self.app.processEvents()
                        time.sleep(0.01)  # Yield the GIL to the inventory worker.
                finally:
                    host = tabs.window()
                    host.close()
                    host.deleteLater()
                    self.app.sendPostedEvents(host, QEvent.Type.DeferredDelete)
        finally:
            # Closing a detached window queues Qt cleanup. A temporary Windows
            # sharing violation can outlive the scan completion signal.
            deadline = time.monotonic() + 2
            while True:
                try:
                    project.cleanup()
                    break
                except PermissionError as error:
                    if getattr(error, "winerror", None) != 32 or time.monotonic() >= deadline:
                        raise
                    self.app.processEvents()
                    time.sleep(0.02)

    def test_drag_outside_defers_detach_until_mouse_event_has_returned(self) -> None:
        tabs = DetachableTabWidget(tab_type="feature")
        with self._temporary_garden(tabs) as garden:
            tabs.resize(900, 600)
            tabs.show()
            self.app.processEvents()

            outside = tabs.mapToGlobal(tabs.rect().bottomRight()) + QPoint(200, 200)
            self.assertTrue(tabs.detach_index_if_dragged_outside(0, outside))
            self.assertEqual(1, tabs.count())

            self.app.processEvents()
            QTest.qWait(140)
            self.app.processEvents()
            self.assertEqual(0, tabs.count())
            self.assertEqual(1, len(tabs._detached_windows))
            self.assertTrue(garden.updatesEnabled())
            self.assertFalse(garden._tab_reparent_in_progress)

    def test_garden_detaches_and_reattaches_without_losing_workspace(self) -> None:
        host = QMainWindow()
        tabs = DetachableTabWidget(host, tab_type="feature")
        host.setCentralWidget(tabs)
        with self._temporary_garden(tabs) as garden:
            host.resize(1200, 760)
            host.show()
            self.app.processEvents()
            gpu_viewport = garden.viewport.gpu_viewport
            for _cycle in range(4):
                started = time.perf_counter()
                tabs.detach_tab_by_index(0)
                self.assertLess((time.perf_counter() - started) * 1000.0, 100.0)
                QTest.qWait(180)
                self.app.processEvents()
                self.app.processEvents()
                self.assertEqual(0, tabs.count())
                self.assertTrue(garden.isVisible())
                self.assertTrue(garden._document_state_timer.isActive())
                if gpu_viewport is None:
                    # Game Home intentionally keeps Quick 3D unallocated. A
                    # tab move must not defeat that startup optimization.
                    self.assertIsNone(garden.viewport.gpu_viewport)
                else:
                    self.assertIsNot(gpu_viewport, garden.viewport.gpu_viewport)
                gpu_viewport = garden.viewport.gpu_viewport

                tabs.reattach_tab("The Garden")
                QTest.qWait(180)
                self.app.processEvents()
                self.app.processEvents()
                self.assertEqual(1, tabs.count())
                self.assertIs(tabs.widget(0), garden)
                self.assertTrue(garden.isVisible())
                self.assertTrue(garden.updatesEnabled())
                if gpu_viewport is None:
                    self.assertIsNone(garden.viewport.gpu_viewport)
                else:
                    self.assertIsNot(gpu_viewport, garden.viewport.gpu_viewport)
                gpu_viewport = garden.viewport.gpu_viewport


if __name__ == "__main__":
    unittest.main()
