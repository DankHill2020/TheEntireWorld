"""
The Entire World Tech Connector — modular application entry point.

Use this file to launch the studio after the architecture refactor.
The app root is derived from this file so the launcher remains relocatable.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from tech_connector.path_bootstrap import ensure_tools_root_on_path

ensure_tools_root_on_path(__file__)


_WINDOWED_RELAUNCH_ENV = "AI_STUDIO_WINDOWED_RELAUNCH"
_ALLOW_CONSOLE_ENV = "AI_STUDIO_ALLOW_CONSOLE"


def _windowed_python_executable(executable: str | Path) -> Path | None:
    """Return the adjacent pythonw executable for a console Python launch."""
    if os.name != "nt" or os.environ.get(_ALLOW_CONSOLE_ENV):
        return None
    if os.environ.get(_WINDOWED_RELAUNCH_ENV):
        return None

    current = Path(executable).resolve()
    if current.name.lower() in {"pythonw.exe", "pyw.exe"}:
        return None

    candidate = current.with_name("pythonw.exe")
    return candidate if candidate.is_file() else None


def _relaunch_windowed_if_needed() -> bool:
    """Hand console Python launches to pythonw so the desktop app has no prompt."""
    pythonw = _windowed_python_executable(sys.executable)
    if pythonw is None:
        return False

    tools_root = Path(__file__).resolve().parent.parent
    environment = os.environ.copy()
    environment[_WINDOWED_RELAUNCH_ENV] = "1"
    environment.setdefault("AI_STUDIO_TOOLS_ROOT", str(tools_root))
    subprocess.Popen(
        [str(pythonw), "-m", "tech_connector.studio_main", *sys.argv[1:]],
        cwd=str(tools_root),
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return True

if __name__ == "__main__":
    from tech_connector.services.frozen_worker_service import run_requested_frozen_worker

    worker_exit_code = run_requested_frozen_worker()
    if worker_exit_code is not None:
        raise SystemExit(worker_exit_code)

    if _relaunch_windowed_if_needed():
        raise SystemExit(0)

    from tech_connector.app.application import run_application

    run_application()
