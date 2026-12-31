"""An explicit, asynchronous hardware check for the selected mask, never a renderer fallback."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal, Slot
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from tech_connector.game_engine.rendering.material_layers import effective_layer
from tech_connector.services.frozen_worker_service import is_frozen_runtime, module_worker_command


class _Signals(QObject):
    ready = Signal(dict)


class _Compare(QRunnable):
    def __init__(self, payload):
        super().__init__()
        self.payload = payload
        self.signals = _Signals()

    def run(self):
        # Do not load project Python or pass image paths, graphs or user shader code to this job.
        root = Path(__file__).resolve().parents[4]
        env = os.environ.copy()
        if not is_frozen_runtime():
            env.update(PYTHONPATH=str(root), PYTHONDONTWRITEBYTECODE="1")
        if sys.platform == "win32":
            env["QT_QPA_PLATFORM"] = "windows"
        try:
            with TemporaryDirectory(prefix="tc-mask-") as job:
                folder = Path(job)
                (folder / "request.json").write_text(self.payload, encoding="utf8")
                command = module_worker_command(
                    "tech_connector.game_engine.rendering.material_mask_gpu", ["--job", folder.name],
                )
                proc = subprocess.run(
                    command, cwd=root, env=env, text=True, encoding="utf8", errors="replace",
                    stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                path = folder / "result.json"
                if not path.is_file():
                    raise RuntimeError(proc.stderr.strip()[-320:] or f"GPU process exited with {proc.returncode}.")
                result = json.loads(path.read_text(encoding="utf8"))
            required = {"verified", "device", "mismatches", "sample_count", "max_error"}
            if not isinstance(result, dict) or (
                not result.get("error") and (proc.returncode or not required.issubset(result))
            ):
                raise RuntimeError("Incomplete hardware comparison.")
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            result = {"error": str(exc)}
        self.signals.ready.emit(result)


class MaterialMaskCheck(QWidget):
    """Compare one UV mask snapshot with the CPU on an explicitly chosen GPU backend."""

    def __init__(self, editor, animation):
        super().__init__(editor)
        self._editor = editor
        self._seconds = 0.
        self._running = None
        self._request = ""
        self.report = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.backend = QComboBox()
        self.backend.setAccessibleName("GPU mask backend")
        self.backend.addItem("Vulkan", "vulkan")
        if sys.platform == "win32":
            self.backend.addItem("Direct3D 12", "d3d12")
            self.backend.addItem("Direct3D 11", "d3d11")
        if sys.platform == "darwin":
            self.backend.addItem("Metal", "metal")
        self.check = QPushButton("Compare on GPU")
        self.check.setToolTip("Check this mask on a flat 192 × 192 UV grid against the CPU. "
                              "Uses current keyframes and field sources. Scene volume and field history are excluded.")
        self.check.clicked.connect(self._compare)
        row.addWidget(self.backend, 1)
        row.addWidget(self.check)
        layout.addLayout(row)
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.hide()
        layout.addWidget(self.status)
        editor.changed.connect(self.clear)
        editor.selection.currentIndexChanged.connect(self.clear)
        self.backend.currentIndexChanged.connect(self.clear)
        animation.timeChanged.connect(self._seek)

    def _message(self, text):
        self.status.setText(text)
        self._fit_message()

    def _fit_message(self):
        # A form inside a scrolling page can otherwise clip wrapped diagnostics.
        self.status.setMinimumHeight(max(0, self.status.heightForWidth(max(80, self.width() - 5))) + 2)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.status.isHidden():
            self._fit_message()

    def _seek(self, seconds):
        if seconds != self._seconds:
            self._seconds = seconds
            self.clear()

    def clear(self):
        self.report = {}
        if self._running is None:
            self.status.hide()

    def _payload(self):
        editor = self._editor
        index = editor.selection.currentIndex()
        if index < 0:
            raise ValueError("Select a layer to check.")
        layer = effective_layer(editor._values, editor.layers[index])
        allowed = ("enabled", "weight", "mask", "state", "animation", "parameters", "functions")
        return json.dumps(dict(layer={k: layer[k] for k in allowed if k in layer}, width=192, height=192,
                               seconds=self._seconds, backend=self.backend.currentData()), allow_nan=False)

    def _compare(self):
        if self._running is not None:
            return
        self.report = {}
        self.status.show()
        if not is_frozen_runtime() and not Path(sys.executable).stem.casefold().startswith("python"):
            self._message("GPU comparison requires the Garden Python worker.")
            return
        try:
            self._request = self._payload()
        except (TypeError, ValueError) as exc:
            self._message(str(exc))
            return
        self._message("Reading GPU results and checking coverage…")
        self.check.setEnabled(False)
        job = _Compare(self._request)
        self._running = job.signals
        self._running.ready.connect(self._complete, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(job)

    @Slot(dict)
    def _complete(self, report):
        self._running = None
        self.check.setEnabled(True)
        try:
            changed = self._payload() != self._request
        except (TypeError, ValueError):
            changed = True
        self._request = ""
        if changed:
            self._message("The inputs changed during this check. Compare the current frame again.")
            return
        if report.get("error"):
            self._message(f"GPU check unavailable. {report['error']}")
            return
        self.report = report
        result = "Matched" if report["verified"] else f"{report['mismatches']:,} mismatches"
        self._message(f"{result} · {report['device']} · {report['sample_count']:,} samples. "
                      f"Max error {report['max_error']:.3g} at {self._seconds:.3f} s. "
                      "UV snapshot only. Scene volume and field history excluded.")
