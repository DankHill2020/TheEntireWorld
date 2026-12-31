"""On-demand player captures for lighting edits in the Garden workspace."""

from __future__ import annotations

import copy
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Event
import time

from PySide6.QtCore import QObject, QRect, QRunnable, QThreadPool, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QImage, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from tech_connector.game_engine.runtime.player_renderer import (
    DEFAULT_RENDERER, PLAYER_RENDERERS, PREVIEW_DEVICE, player_renderer, preview_adapter,
)


def _revision(viewport: QWidget) -> tuple[str, int]:
    lifecycle = getattr(viewport, "_scene_lifecycle", None)
    return str(getattr(viewport, "_federated_scene_path", "") or ""), int(getattr(lifecycle, "revision", 0))


def _capture_request(viewport: QWidget) -> dict:
    """Read UI-owned state on its thread. Never silently drop pending edits."""
    if not getattr(getattr(viewport, "_scene_lifecycle", None), "dirty", False):
        return {}
    build = getattr(viewport, "build_play_in_editor_document", None)
    if not callable(build):
        raise RuntimeError("This viewport cannot preview unsaved edits. Save the level first.")
    document = build()
    # The PIE builder isolates runtime metadata but borrows the live rig graph.
    document.rig_graph = copy.deepcopy(document.rig_graph)
    return {
        "_document": document,
        "_blobs": {k: bytes(v) for k, v in (getattr(viewport, "_federated_scene_blobs", None) or {}).items()},
    }


def _render(scene: str, snapshot: dict, cancelled: Event, renderer: str = DEFAULT_RENDERER) -> QImage:
    from tech_connector.game_engine.runtime.tc_player_build_service import (
        _resolve_player_executable, compile_tcscene_for_runtime,
    )

    renderer = player_renderer(renderer)
    executable = _resolve_player_executable(None)
    with TemporaryDirectory(prefix="garden-preview-") as directory:
        folder = Path(directory)
        # Reject stale binaries *before* sending a level to an older player.
        support = subprocess.run(
            [str(executable), "--help"], cwd=folder, capture_output=True, timeout=10, check=True,
        )
        if b"--preview-frame" not in support.stdout:
            raise RuntimeError("Update the Windows player to use Game Camera Preview.")
        if cancelled.is_set():
            return QImage()
        receipt = compile_tcscene_for_runtime(scene, folder / "preview.tcruntime", _pie_fast=True, **snapshot)
        if cancelled.is_set():
            return QImage()
        capture = folder / "frame.bmp"
        command = [
            str(executable), "--scene", str(receipt.runtime_manifest), "--preview-frame", str(capture),
            "--screenshot-frame", "12", "--renderer", renderer, "--require-renderer",
        ]
        deadline = time.monotonic() + 90
        with subprocess.Popen(command, cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            while True:
                try:
                    output, errors = process.communicate(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    if cancelled.is_set() or time.monotonic() >= deadline:
                        process.kill()
                        process.communicate()
                        if cancelled.is_set():
                            return QImage()
                        raise TimeoutError("Player took over 90 seconds. Check the GPU and try Refresh.")
        if process.returncode or b"TC_PREVIEW_FRAME_OK" not in output:
            reason = errors.decode("utf-8", errors="replace").strip()
            raise RuntimeError(reason[-600:] or f"Player exited without a capture (code {process.returncode}).")
        lines = output.decode("utf-8", errors="replace").splitlines()
        adapter = preview_adapter(next((line for line in lines if line.startswith(PREVIEW_DEVICE)), ""), renderer)
        image = QImage(str(capture))
        if image.width() != 1280 or image.height() != 720:
            raise RuntimeError("The player returned an incomplete image. Refresh to try again.")
        image.setText("gpu_adapter_name", adapter)
        return image


class _FrameSignals(QObject):
    finished = Signal(object, QImage, str)


class _RenderFrame(QRunnable):
    def __init__(self, scene: str, snapshot: dict, renderer: str) -> None:
        super().__init__()
        self.scene = scene
        self.snapshot = snapshot
        self.renderer = renderer
        self.cancelled = Event()
        self.signals = _FrameSignals()

    def run(self) -> None:
        try:
            image = _render(self.scene, self.snapshot, self.cancelled, self.renderer)
        except Exception as exc:
            # Compiler and graphics failures must reach the editor with context.
            self.signals.finished.emit(self.cancelled, QImage(), str(exc) or type(exc).__name__)
        else:
            self.signals.finished.emit(self.cancelled, image, "")


class _CameraImage(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAccessibleName("Game camera image without HUD")
        self.image = QImage()
        self.pixelated = False

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.black)
        if not self.image.isNull():
            size = self.image.size().scaled(self.size(), Qt.KeepAspectRatio)
            x = (self.width() - size.width()) // 2
            y = (self.height() - size.height()) // 2
            painter.setRenderHint(QPainter.SmoothPixmapTransform, not self.pixelated)
            painter.drawImage(QRect(x, y, size.width(), size.height()), self.image)
        painter.end()


class GameCameraPreview(QWidget):
    """A temporary sibling of the editor viewport, without reparenting native graphics."""

    def __init__(self, viewport: QWidget, parent: QWidget):
        super().__init__(parent)
        self.hide()
        self._viewport = viewport
        self._job: _RenderFrame | None = None
        self._source = ("", 0)
        self.setAutoFillBackground(True)
        self.setAccessibleName("Game Camera Preview")
        self.image = _CameraImage(self)
        self.message = QLabel(self)
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.PlainText)
        self.refresh = QPushButton("Refresh", self)
        self.refresh.clicked.connect(self.request)
        self.back = QPushButton("Back to editing", self)
        self.back.clicked.connect(self.dismiss)
        QShortcut(QKeySequence("Esc"), self, self.dismiss, context=Qt.WidgetWithChildrenShortcut)
        row = QHBoxLayout()
        row.addWidget(self.back)
        row.addStretch()
        row.addWidget(self.refresh)
        layout = QVBoxLayout(self)
        layout.addLayout(row)
        layout.addWidget(self.image, 1)
        layout.addWidget(self.message)
        self._watch = QTimer(self, interval=500)
        self._watch.timeout.connect(self._check_revision)

    def _check_revision(self) -> bool:
        if _revision(self._viewport) != self._source:
            self._watch.stop()
            if self._job:
                self._job.cancelled.set()
            self.message.setText("Level changed. Refresh to preview the latest edits.")
            return False
        return True

    def invalidate_still(self) -> None:
        """Reject frames from an older material even when the scene revision hasn't changed."""
        if self.isHidden() or not self._watch.isActive() and not self._job:
            return
        if self._job:
            self._job.cancelled.set()
            self.destroyed.disconnect(self._job.cancelled.set)
            self._job = None
            self.refresh.setEnabled(True)
        self.request()

    @Slot()
    def request(self) -> None:
        if self._job:
            return
        self._source = _revision(self._viewport)
        if self.isHidden():
            suspend = getattr(self._viewport, "set_viewport_rendering_suspended", None)
            if callable(suspend):
                suspend(True)
            self.setGeometry(self._viewport.geometry())
            self.show()
            self.raise_()
            self.back.setFocus()
        self._watch.stop()
        self.image.image = QImage()
        self.image.update()
        live = getattr(self._viewport, "live_game_viewport", None)
        if live and live.game_camera():
            return
        try:
            snapshot = _capture_request(self._viewport)
        except Exception as exc:
            self.message.setText(f"Could not read the current level. {exc}")
            return
        self._job = _RenderFrame(self._source[0], snapshot, getattr(live, "renderer", DEFAULT_RENDERER))
        self._job.signals.finished.connect(self._finished, Qt.QueuedConnection)
        self.destroyed.connect(self._job.cancelled.set)
        self.message.setText("Rendering the game camera… Back to editing cancels the preview.")
        self.refresh.setEnabled(False)
        self._watch.start()
        QThreadPool.globalInstance().start(self._job)

    @Slot(object, QImage, str)
    def _finished(self, cancelled: Event, image: QImage, error: str) -> None:
        if not self._job or self._job.cancelled is not cancelled:
            return
        self.destroyed.disconnect(cancelled.set)
        renderer = self._job.renderer
        self._job = None
        self.refresh.setEnabled(True)
        if cancelled.is_set() or not self._check_revision():
            return
        if error:
            self._watch.stop()
            self.image.image = QImage()
            self.message.setText(f"Preview failed. {error}")
        else:
            world = getattr(self._viewport, "_runtime_world_state", None) or {}
            self.image.pixelated = (world.get("rendering") or {}).get("texture_filter") == "nearest"
            self.image.image = image
            self.message.setText(f"Game camera • {PLAYER_RENDERERS[renderer]} • 1280 × 720 • HUD hidden")
            self.message.setToolTip(image.text("gpu_adapter_name"))
        self.image.update()

    @Slot()
    def dismiss(self) -> None:
        if self.isHidden():
            return
        self._watch.stop()
        if self._job:
            self._job.cancelled.set()
            self.destroyed.disconnect(self._job.cancelled.set)
            self._job = None
        self.image.image = QImage()
        self.hide()
        suspend = getattr(self._viewport, "set_viewport_rendering_suspended", None)
        if callable(suspend):
            suspend(False)
        live = getattr(self._viewport, "live_game_viewport", None)
        if live:
            live.editor_camera()
