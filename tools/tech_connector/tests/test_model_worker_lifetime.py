import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

from tech_connector.services import ollama_service as service


def test_shared_server_keeps_preexisting_models_and_blocks_late_warmup(monkeypatch):
    monkeypatch.setattr(service, "_runtime_closing", False)
    monkeypatch.setattr(service, "_desktop_tracking", True)
    monkeypatch.setattr(service, "_owned_server", None)
    monkeypatch.setattr(service, "_desktop_loaded_models", set())
    monkeypatch.setattr(service, "_seen_models", set())
    monkeypatch.setattr(service, "loaded_ollama_models", lambda **kw: ["someone-elses:latest"])
    calls = []
    done = threading.Event()

    def unload(names):
        calls.append(tuple(names))
        done.set()

    monkeypatch.setattr(service, "unload_ollama_models", unload)
    service.track_desktop_model("someone-elses")
    service.track_desktop_model("ollama:our-model")
    service.shutdown_desktop_models()
    service.shutdown_desktop_models()
    assert done.wait(2)
    assert calls == [("our-model",)]
    assert not service.ensure_ollama_server()[0]
    with pytest.raises(RuntimeError, match="closing"):
        service.track_desktop_model("late-warmup")


@pytest.mark.skipif(os.name != "nt", reason="Windows process containment")
@pytest.mark.parametrize("abrupt", [False, True])
def test_desktop_exit_releases_running_model_descendant(tmp_path, abrupt):
    import win32api
    import win32con
    import win32event

    ready = tmp_path / "worker"
    release = tmp_path / "quit"
    worker = "import time; time.sleep(60)"
    server = (
        "import pathlib, subprocess, sys, time;"
        f"p=subprocess.Popen([sys.executable,'-c',{worker!r}]);"
        f"pathlib.Path({str(ready)!r}).write_text(str(p.pid));time.sleep(60)"
    )
    desktop = f"""
import os, sys, time
from pathlib import Path
from PySide6.QtCore import QCoreApplication, QTimer
from tech_connector.services import ollama_service as service
from tech_connector.services.owned_model_process import OwnedModelProcess
app = QCoreApplication([])
service._owned_server = OwnedModelProcess([sys.executable, '-c', {server!r}], os.environ.copy())
app.aboutToQuit.connect(service.shutdown_desktop_models)
def poll():
    if Path({str(release)!r}).exists():
        if {abrupt}: os._exit(0)
        app.quit()
timer = QTimer()
timer.timeout.connect(poll)
timer.start(20)
app.exec()
"""
    with subprocess.Popen([sys.executable, "-c", desktop], cwd=Path(__file__).resolve().parents[2]) as parent:
        try:
            end = time.monotonic() + 12
            while not (ready.exists() and ready.stat().st_size) and time.monotonic() < end:
                assert parent.poll() is None
                time.sleep(0.05)
            child = win32api.OpenProcess(win32con.SYNCHRONIZE, False, int(ready.read_text()))
            try:
                assert win32event.WaitForSingleObject(child, 0) == win32event.WAIT_TIMEOUT
                release.touch()
                assert parent.wait(timeout=5) == 0
                assert win32event.WaitForSingleObject(child, 3000) == win32event.WAIT_OBJECT_0
            finally:
                child.Close()
        finally:
            if parent.poll() is None:
                parent.kill()
