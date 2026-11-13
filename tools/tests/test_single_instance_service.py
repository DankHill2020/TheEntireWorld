import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from tech_connector.services.single_instance_service import (
    DesktopSingleInstance,
    desktop_instance_name,
)


def _app():
    return QApplication.instance() or QApplication([])


def test_instance_name_is_stable_and_scoped_by_install(tmp_path):
    executable = tmp_path / "pythonw.exe"
    first = desktop_instance_name(str(executable), tmp_path / "dev")
    assert first == desktop_instance_name(str(executable), tmp_path / "dev")
    assert first != desktop_instance_name(str(executable), tmp_path / "installed")


def test_repeat_launch_notifies_existing_instance(tmp_path):
    app = _app()
    name = desktop_instance_name(str(tmp_path / "pythonw.exe"), Path(tmp_path) / "scope")
    owner = DesktopSingleInstance(name)
    repeat = DesktopSingleInstance(name)
    target = QWidget()
    activations = []
    target.show = lambda: activations.append("show")
    target.raise_ = lambda: activations.append("raise")
    target.activateWindow = lambda: activations.append("activate")
    target.isVisible = lambda: True
    target.isMinimized = lambda: False
    owner.set_activation_target(target)
    try:
        assert owner.claim()
        assert not repeat.claim()
        for _ in range(30):
            app.processEvents()
            if "activate" in activations:
                break
            QTest.qWait(10)
        assert "raise" in activations
        assert "activate" in activations
    finally:
        repeat.close()
        owner.close()
        target.deleteLater()
