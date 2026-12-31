"""Draw Game Player frames beneath Garden's existing picking and transform tools."""

from __future__ import annotations

import math
import mmap
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
import uuid

from PySide6.QtCore import QObject, QProcess, QRectF, QRunnable, QSignalBlocker, QThreadPool, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QSlider, QSpinBox, QToolButton, QWidget

from tech_connector.game_engine.runtime.player_renderer import (
    DEFAULT_RENDERER, PLAYER_RENDERERS, PREVIEW_DEVICE, player_renderer, preview_adapter,
)
from tech_connector.ui.game_engine.game_camera_preview import _capture_request, _revision


_WIDTH, _HEIGHT = 1280, 720
_ASPECT = _WIDTH / _HEIGHT


def _discard_snapshots(*directories):
    for directory in directories:
        if directory is not None:
            directory.cleanup()


def _editor_camera(viewport, camera=None):
    """Match the editor's projection at any aspect without stretching the native frame."""
    camera = camera or viewport.viewport_camera
    canvas = viewport.canvas
    aspect = camera.aspect_ratio or canvas.width() / max(1, canvas.height())
    if aspect <= 0:
        return None
    # The player renders a fixed aspect. Fit the wider of the two frusta,
    # then crop around the optical center. Picking uses the original FOV.
    width = min(_WIDTH, _HEIGHT * aspect)
    height = min(_HEIGHT, _WIDTH / aspect)
    crop = QRectF((_WIDTH - width) / 2, (_HEIGHT - height) / 2, width, height)
    tangent = math.tan(math.radians(camera.fov_degrees * 0.5))
    fov = math.degrees(2 * math.atan(tangent * _HEIGHT / height))
    args = (*camera.eye, *camera.target, *camera.up, fov)
    x, y, z = (a - b for a, b in zip(camera.target, camera.eye))
    u, v, w = camera.up
    basis = math.hypot(y * w - z * v, z * u - x * w, x * v - y * u)
    length, vertical = math.hypot(x, y, z), math.hypot(*camera.up)
    if (not 1 < fov < 175 or not all(math.isfinite(n) for n in args)
            or min(length, vertical) < 1e-6 or basis <= 1e-6 * length * vertical):
        return None
    return "camera " + " ".join(format(n, ".10g") for n in args), crop


class _CompileSignals(QObject):
    finished = Signal(object, object, str)


class _CompileLevel(QRunnable):
    """Compile an isolated copy off the UI thread, at most once per settled edit."""

    def __init__(self, source, snapshot, player, *, lighting=False):
        super().__init__()
        self.source = source
        self.snapshot = snapshot
        self.player = player
        self.lighting = lighting
        self.camera = None
        self.signals = _CompileSignals()

    def compile_document(self, document, blobs):
        """Called by the scene reader before restoring editable geometry."""
        from tech_connector.ui.dcc_viewer.mesh_painter.viewport_camera import MayaViewportCamera, saved_camera

        try:
            authored, camera = saved_camera(document, MayaViewportCamera())
            if authored:
                self.camera = camera
        except (TypeError, ValueError, AttributeError):
            # The editor reports malformed cameras and chooses a fallback.
            self.camera = None
        self.snapshot = {"_document": document, "_blobs": blobs}
        try:
            self.run()
        finally:
            self.snapshot = None

    def run(self):
        directory = None
        try:
            from tech_connector.game_engine.runtime.tc_player_build_service import (
                _resolve_player_executable, compile_tcscene_for_runtime,
            )

            directory = TemporaryDirectory(prefix="garden-live-", ignore_cleanup_errors=True)
            if not self.player:
                self.player = _resolve_player_executable(None)
                help_text = subprocess.run(
                    [str(self.player), "--help"], cwd=directory.name, capture_output=True,
                    check=True, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                ).stdout
                if b"--preview-stream" not in help_text:
                    raise RuntimeError("Update the Windows player to use the live viewport.")
            manifest = Path(directory.name) / "level.tcruntime"
            if self.lighting:
                from tech_connector.game_engine.runtime.tc_player_build_service import compile_preview_lighting
                self.lighting = compile_preview_lighting(self.source[0], self.snapshot["_document"], manifest)
            if not self.lighting:
                receipt = compile_tcscene_for_runtime(
                    self.source[0], manifest, _pie_fast=True, **self.snapshot,
                )
                manifest = receipt.runtime_manifest
        except Exception as exc:
            _discard_snapshots(directory)
            self.signals.finished.emit(self, None, str(exc) or type(exc).__name__)
        else:
            self.signals.finished.emit(self, (directory, manifest), "")


class LiveGameViewport(QObject):
    """Keep one native renderer alive only while a compatible level is on screen.

    Only one command can own the shared frame at a time. Wait for its acknowledgement
    before writing the next command, even if the user has since moved the camera.
    """

    volumeRejected = Signal(str)

    def __init__(self, workspace):
        super().__init__(workspace)
        self.window = workspace
        self.viewport = workspace.viewport
        self.panel = workspace.camera_preview
        self.supported = os.name == "nt" and hasattr(self.viewport, "canvas")
        self.enabled = self.supported
        self.renderer = DEFAULT_RENDERER
        self.adapter = ""
        self.viewport.live_game_viewport = self
        self.badge = QLabel(workspace)
        self.badge.setAccessibleName("Viewport renderer")
        self.badge.hide()
        self._fx_tick = self._fx_target = self._fx_sent = self._fx_reply = None
        self._build_fx_controls()
        workspace.statusBar().addPermanentWidget(self.badge)
        self._preparing = None
        self._opening_camera = self._staged_frame = None
        self._poll = QTimer(self, interval=80)
        self._poll.timeout.connect(self.update_view)
        self._game = False
        self._player = None
        self._process = None
        self._memory = None
        self._volume_queue = self._volume_mapping = None
        self._volume_linked = False
        self._job = None
        self._active = self._loading = None
        self._look_target = None
        self._folder = self._next_folder = None
        self._desired = self._failed = None
        self._generation = 0
        self._pending = None
        self._image = QImage()
        self._last_camera = ""
        self._stable_after = 0.0
        self._deadline = 0.0
        self._errors = ""
        self._muted_gpu = None
        self._animated = False
        self._fx_active = False
        self._next_animation = 0.0
        self._hidden = False
        self._can_patch = True
        workspace.modeChanged.connect(self.update_view)
        QApplication.instance().aboutToQuit.connect(self.stop)

    def _build_fx_controls(self):
        self.fx_controls = QWidget(self.window)
        self.fx_controls.setAccessibleName("Attached effects timeline")
        layout = QHBoxLayout(self.fx_controls)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.fx_pause = QToolButton()
        self.fx_pause.setText("Pause FX")
        self.fx_pause.setToolTip("Pause or resume attached effects without playing the game.")
        self.fx_pause.clicked.connect(self._toggle_fx)
        self.fx_timeline = QSlider(Qt.Horizontal)
        self.fx_timeline.setAccessibleName("Attached effect frame")
        self.fx_timeline.setToolTip("Scrub attached effects at 60 frames per second. Home returns to the start.")
        self.fx_timeline.setFixedWidth(124)
        self.fx_timeline.sliderReleased.connect(self._show_fx_time)
        self.fx_frame = QSpinBox()
        self.fx_frame.setSuffix(" fr")
        self.fx_frame.setAccessibleName("Effect frame at 60 frames per second")
        self.fx_frame.setToolTip("Enter an exact frame. Frame 0 resets the effects. Playback runs at 60 frames per second.")
        self.fx_frame.setKeyboardTracking(False)
        for control in (self.fx_timeline, self.fx_frame):
            control.setRange(0, 600)
            control.valueChanged.connect(self._seek_fx)
        for control in (self.fx_pause, self.fx_timeline, self.fx_frame):
            layout.addWidget(control)
        self.fx_controls.hide()
        self.window.statusBar().addPermanentWidget(self.fx_controls)

    def _show_fx_time(self):
        frame = self._fx_target if self._fx_target is not None else self._fx_tick
        if frame is None or self._game:
            self.fx_controls.hide()
            return
        self.fx_pause.setText("Resume FX" if self._fx_target is not None else "Pause FX")
        for control in (self.fx_timeline, self.fx_frame):
            with QSignalBlocker(control):
                if frame >= control.maximum() and not self.fx_timeline.isSliderDown():
                    control.setMaximum(min(2**31 - 1, frame + 600))
                # Do not overwrite a partially typed number during live playback.
                if control is self.fx_frame and control.hasFocus() and control.lineEdit().isModified():
                    continue
                control.setValue(frame)
        self.fx_controls.show()

    def _toggle_fx(self):
        self._seek_fx(self._fx_tick if self._fx_target is None else None)

    def _seek_fx(self, frame):
        if self._game or self._fx_tick is None:
            return
        self._fx_target = frame
        self._show_fx_time()
        # One target per scene, not a queue of all intervening mouse positions.
        self.update_view()

    def can_prepare(self, path):
        """Only prepare an incoming level for an explicit, visible edit request."""
        window = self.window
        return (
            self.enabled and window.isVisible() and not window.window().isMinimized()
            and window._pending_level_load_path == path and window._mode == "edit"
            and window._show_loaded_level and not window._level_to_play
            and not window._pending_level_recovery
            and getattr(self.viewport, "_engine_view_mode", "lit") == "lit"
        )

    def prepare_level(self, path):
        """Overlap native initialization with mesh assembly, preserving the commit boundary."""
        self._release()
        self._preparing = (path, None, None, self._generation)
        self._desired = self._preparing
        self._poll.start()
        self._job = _CompileLevel(self._preparing, {}, self._player)
        self._job.signals.finished.connect(self._compiled, Qt.QueuedConnection)
        return self._job.compile_document

    def finish_prepare(self, loaded):
        token, self._preparing = self._preparing, None
        if token is None:
            return
        source = self._source()
        if (not loaded or source[0] != token[0] or source[-1] != token[-1]
                or getattr(self.viewport._scene_lifecycle, "dirty", False)):
            self._release()
            return
        # The scene reader skips ineligible documents. Its compile signal,
        # if sent, is always queued before its load-complete signal.
        if self._job and self._job.source == token:
            self._release()
            return
        if self._failed == token:
            # A missing or incompatible player already failed for this level.
            # Let the editor take over without an identical second probe.
            self._failed = self._desired = source
            return
        if self._loading == token:
            self._loading = source
        if self._active == token:
            self._active = source

    def set_renderer(self, renderer: str):
        """Switch live and still previews together, discarding stale in-flight frames."""
        renderer = player_renderer(renderer)
        if renderer == self.renderer:
            return
        in_camera = not self.panel.isHidden()
        if in_camera:
            self.panel.dismiss()
        self.stop()
        self.renderer = renderer
        self.refresh()
        if in_camera:
            self.panel.request()

    def set_enabled(self, enabled):
        self.enabled = enabled and self.supported
        if not self.enabled:
            if self._game:
                self.panel.dismiss()
            self.stop()
        else:
            self.refresh()

    @Slot()
    def refresh(self):
        self._generation += 1
        self.update_view()

    def game_camera(self):
        if (not self.enabled or not getattr(self.viewport, "_runtime_world_state", None)
                or (not self._game and self._failed == self._source())):
            return False
        if self._game:
            self.refresh()
        self._game = True
        self.fx_controls.hide()
        self._last_camera = ""
        self.panel.message.setText("Opening the live game camera…")
        self.update_view()
        return True

    def editor_camera(self):
        if self._game:
            self._clear_image()
        self._game = False
        self._last_camera = ""
        self.update_view()

    def _source(self):
        return (*_revision(self.viewport), id(getattr(self.viewport, "_runtime_world_state", None)), self._generation)

    def lighting_edited(self, previous_world, previous_revision):
        """Patch only consecutive look and sky edits. New lights and textures require a full scene."""
        if not previous_world or not self._active or not self._can_patch:
            return
        source = self._source()
        previous = (*previous_revision, id(previous_world), self._generation)
        world = self.viewport._runtime_world_state
        if (previous in (self._active, self._look_target)
                and len(world.get("entities", ())) == len(previous_world.get("entities", ()))
                and (world.get("rendering") or {}).get("environment_texture", "") ==
                    (previous_world.get("rendering") or {}).get("environment_texture", "")):
            self._look_target = source
            self.update_view()

    def _visible(self):
        return (
            self.enabled and self.window.isVisible() and not self.window.window().isMinimized()
            and not self.window._pending_level_load_path and self.window._mode == "edit"
            and not getattr(self.window, "_tab_reparent_in_progress", False)
            and self.window.central_pages.currentWidget() is self.viewport
            and (self._game or not getattr(self.viewport, "_viewport_rendering_suspended", False))
            and (self._game or getattr(getattr(self.viewport, "viewport_camera", None), "left_handed", False))
            and bool(getattr(self.viewport, "_federated_scene_path", ""))
            and bool(getattr(self.viewport, "_runtime_world_state", None))
        )

    def _can_edit(self):
        view = self.viewport
        camera = getattr(view, "viewport_camera", None)
        return (
            not self._hidden and getattr(camera, "left_handed", False)
            and getattr(view, "_engine_view_mode", "lit") == "lit"
            and getattr(view, "viewport_display_source", "compiled") == "compiled"
            and getattr(view, "viewport_mode", "Selection") in {"Selection", "Translate", "Rotate", "Scale"}
            and getattr(view, "viewport_shading_mode", "Shaded") in {"Shaded", "Shader"}
            and getattr(view, "viewer_coord_space", "maya") == "maya"
            and not str(getattr(view, "viewer_coord_up_axis", "")).startswith("z")
            and not getattr(view, "show_wireframe", False)
            and not getattr(view, "is_transform_dragging", False)
            and not getattr(camera, "orthographic", False)
            and not getattr(view, "_active_effect_asset", None)
        )

    def _status(self, text, detail=""):
        self.badge.setText(text)
        self.badge.setToolTip(detail or "Change the live renderer in View → Viewport Shading.")
        self.badge.setVisible(bool(text))

    @Slot()
    def update_view(self):
        if not self.enabled or not self.window.isVisible():
            return
        if not self._poll.isActive():
            self._poll.start()
        if self._preparing:
            if not self.can_prepare(self._preparing[0]):
                self._release()
            elif self._deadline and time.monotonic() >= self._deadline:
                self._fail("The player did not respond while opening the level.")
            return
        if not self._visible():
            if self._process or self._job or self._desired:
                self._release()
            return
        source = self._source()
        now = time.monotonic()
        if self._deadline and now >= self._deadline:
            self._fail("The player did not respond. Reload the live viewport to retry.")
            return
        if source != self._desired:
            if self._active and self._active[0] != source[0]:
                self._fx_target = None
            self._desired = source
            lighting = source == self._look_target
            # Debounce edit bursts, but overlap a new level's first compile
            # with Qt's initial mesh upload rather than waiting for a repaint.
            debounce = 0.04 if lighting else 0.15
            self._stable_after = now + debounce if self._active and self._active != source else now
            world = self.viewport._runtime_world_state
            self._hidden = bool(world.get("editor_isolation_visibility")) or any(
                actor.get("visible") is False for actor in world.get("entities", ()) if isinstance(actor, dict)
            )
            rendering = world.get("rendering") or {}
            rain_or_snow = rendering.get("weather") in ("rain", "snow")
            clouds = rendering.get("realistic_sky") and rendering.get("cloud_speed") and rendering.get("cloud_coverage")
            self._animated = rain_or_snow or bool(clouds)
            self._animation_interval = 0.06 if rain_or_snow else 0.25
            if not lighting:
                self._look_target = None
                self._clear_image()
            if self._game:
                self.panel.message.setText("Updating the game camera from your edits…")
            self._status("Updating lighting…" if lighting else "Preparing live view…")
        if self._failed == source:
            return
        if not self._game and (not self._can_edit() or not _editor_camera(self.viewport)):
            if self._muted_gpu or not self._image.isNull():
                self._clear_image()
            if self.badge.text() != "Editor view":
                self._status("Editor view", "Use Lit mode and Show All in the Garden level to resume native lighting.")
            return
        if self._staged_frame:
            command, self._staged_frame = self._staged_frame, None
            request = _editor_camera(self.viewport)
            if self._active == source and not self._game and request and command == request[0]:
                self._publish_frame(command)
                return
        if self._pending or self._job or now < self._stable_after:
            return
        if self._active != source:
            try:
                self._compile(source, _capture_request(self.viewport))
            except Exception as exc:
                self._fail(str(exc))
        else:
            if self._volume_queue and self._send_volume():
                return
            animate = (self._animated or self._fx_active) and now >= self._next_animation and self.window.window().isActiveWindow()
            self._request_frame(animate=animate)

    def _compile(self, source, snapshot):
        self._job = _CompileLevel(
            source, snapshot, self._player, lighting=bool(
                self._process and source == self._look_target and "_document" in snapshot
            ),
        )
        self._job.signals.finished.connect(self._compiled, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(self._job)

    @Slot(object, object, str)
    def _compiled(self, job, compiled, error):
        current = job is self._job
        if current:
            self._job = None
        preparing = self._preparing == job.source and self.can_prepare(job.source[0])
        if not current or (not preparing and (not self._visible() or job.source != self._source())):
            if compiled:
                _discard_snapshots(compiled[0])
            return
        if error:
            self._fail(error)
            return
        self._opening_camera = job.camera if preparing else None
        self._next_folder, manifest = compiled
        self._player = job.player
        self._loading = job.source
        self._pending = "look" if job.lighting else "scene"
        self._deadline = time.monotonic() + 60.0
        if self._process:
            self._send(f"{self._pending} {manifest}")
            return
        name = "Local\\GardenPreview_" + uuid.uuid4().hex
        try:
            self._memory = mmap.mmap(-1, _WIDTH * _HEIGHT * 4, tagname=name)
        except OSError as exc:
            self._fail(str(exc))
            return
        process = self._process = QProcess(self)
        process.setWorkingDirectory(str(Path(self._next_folder.name).parent))
        process.readyReadStandardOutput.connect(self._replies)
        process.readyReadStandardError.connect(self._log_error)
        process.errorOccurred.connect(self._process_error)
        process.finished.connect(self._process_error)
        process.start(str(self._player), [
            "--preview-stream", name, "--scene", str(manifest), "--renderer", self.renderer, "--require-renderer",
            "--screenshot-frame", "12",
        ])

    def preview_volume(self, frame=None, simulation_id=""):
        """Queue only the newest solver sample. Hold the in-flight mapping until the native reply."""
        if frame is None:
            self._volume_queue = (self._active, ()) if self._volume_linked else None
        else:
            from tech_connector.game_engine.runtime.volume_playback import preview_planes

            if (not self._visible() or self._game or not self._can_edit() or not self._process
                    or self._active != self._source() or self._desired != self._active):
                raise ValueError("Open the saved level in Lit view and wait for its first live frame.")
            placement = self.viewport._runtime_world_state.get("scientific_volume") or {}
            if not simulation_id or simulation_id != placement.get("simulation_asset_id"):
                raise ValueError("Bake this experiment to the open level first to set its bounds and fields.")
            self._volume_queue = (self._active, preview_planes(frame, placement))
        if self._volume_queue and not self._pending:
            self.update_view()

    def _close_volume_mapping(self):
        if self._volume_mapping is not None:
            self._volume_mapping.close()
            self._volume_mapping = None

    def _send_volume(self):
        source, planes = self._volume_queue
        self._volume_queue = None
        if source != self._active:
            return False
        name = "restore"
        if planes:
            name = "Local\\GardenVolume_" + uuid.uuid4().hex
            try:
                self._volume_mapping = mmap.mmap(-1, sum(map(len, planes)), tagname=name)
                for plane in planes:
                    self._volume_mapping.write(plane)
            except (OSError, MemoryError, ValueError) as exc:
                self._close_volume_mapping()
                self.volumeRejected.emit(f"Could not share this volume with the player. {exc}")
                return False
        self._volume_linked = bool(planes)
        self._pending = "volume"
        self._deadline = time.monotonic() + 15.
        self._send("volume " + name)
        return True

    def _send(self, command):
        if self._process.write((command + "\n").encode("utf-8")) < 0:
            self._fail("The player stopped accepting camera updates.")

    def _request_frame(self, *, animate=False, request=None):
        if self._pending or not self._process or self._active != self._desired:
            return
        request = request or (("game", None) if self._game else _editor_camera(self.viewport))
        if not request:
            return
        target = self._fx_target if self._fx_tick is not None and request[0] != "game" else None
        if not animate and request[0] == self._last_camera and target == self._fx_sent:
            return
        self._deadline = time.monotonic() + 15.0
        self._fx_active = False
        self._pending = request[0]
        self._fx_sent, self._fx_reply = target, None
        self._send(request[0] if target is None else f"fxseek {target} {request[0]}")

    @Slot()
    def _log_error(self):
        if self.sender() is self._process:
            self._errors = (self._errors + bytes(self._process.readAllStandardError()).decode("utf-8", "replace"))[-600:]

    @Slot()
    def _process_error(self):
        if self._process and self.sender() is self._process:
            self._fail(self._errors.strip() or self._process.errorString() or "The player stopped.")

    @Slot()
    def _replies(self):
        process = self.sender()
        while self._process is process and process.canReadLine():
            line = bytes(process.readLine()).decode("utf-8", "replace").strip()
            if line.startswith(PREVIEW_DEVICE):
                try:
                    self.adapter = preview_adapter(line, self.renderer)
                except ValueError as exc:
                    self._fail(str(exc))
                    return
                continue
            if line.startswith("TC_PREVIEW_ERROR"):
                reason = line.partition(" ")[2] or "The player could not render this level."
                if self._pending == "volume":
                    self._close_volume_mapping()
                    self._pending = self._volume_queue = None
                    self._deadline = 0.
                    self._volume_linked = False
                    self.volumeRejected.emit(reason)
                    self.refresh()
                    return
                if self._pending == "look":
                    # The player has the authoritative light set. If a patch
                    # cannot be applied, retry once with the complete scene.
                    self._can_patch = "Unknown editor preview command" not in reason
                    _discard_snapshots(self._next_folder)
                    self._pending = self._loading = self._next_folder = self._look_target = None
                    self._deadline = 0.0
                    self.window.output_log.appendPlainText(f"Reloading the full scene for lighting. {reason}")
                    self.refresh()
                    return
                self._fail(reason)
                return
            if line.startswith("TC_PREVIEW_FX_CLOCK "):
                value = line.partition(" ")[2]
                if value.isascii() and value.isdecimal() and len(value) <= 10 and int(value) < 2**31:
                    self._fx_reply = int(value)
                continue
            if line in ("TC_PREVIEW_FX_ACTIVE", "TC_PREVIEW_SURFACE_ACTIVE"):
                # The player resolves instance overrides, motion and the last key.
                # No redraws are needed on stationary surfaces after the clip ends.
                self._fx_active = True
                continue
            if line not in ("TC_PREVIEW_READY", "TC_PREVIEW_FRAME"):
                continue
            if not self.adapter:
                self._fail("Update the Windows player to verify the preview device.")
                return
            if not self._pending or (self._pending in ("scene", "look", "volume")) != (line == "TC_PREVIEW_READY"):
                self._fail("Unexpected player response. Reload the live viewport.")
                return
            command = self._pending
            self._pending = None
            self._deadline = 0.0
            if command == "volume":
                self._close_volume_mapping()
                if self._visible() and self._active == self._source() and (self._game or self._can_edit()):
                    self._request_frame(animate=True)
                continue
            if command in ("scene", "look"):
                self._active, self._loading = self._loading, None
                if command == "scene":
                    self._volume_linked = False
                    self._volume_queue = None
                    # Re-probe after hot edits. A removed effect or old player may have no clock.
                    self._fx_tick = self._fx_sent = None
                    _discard_snapshots(self._folder)
                    self._folder = self._next_folder
                else:
                    _discard_snapshots(self._next_folder)
                self._next_folder = None
                self._last_camera = ""
                if self._preparing and self._opening_camera:
                    request = _editor_camera(self.viewport, self._opening_camera)
                    self._opening_camera = None
                    if request:
                        self._request_frame(request=request)
                self.update_view()
                continue
            if self._preparing and self._active == self._preparing:
                # No other frame is requested before commit. Keep the bytes
                # in shared memory and recheck the actual camera at handoff.
                self._staged_frame = command
                continue
            if (not self._visible() or self._active != self._source()
                    or self._game != (command == "game") or (not self._game and not self._can_edit())):
                continue
            if self._image.isNull() and not self._game:
                # The level may have committed between READY and the first
                # frame. Reject an in-flight preview for a different lens.
                current = _editor_camera(self.viewport)
                if not current or command != current[0]:
                    if current:
                        self._request_frame(request=current)
                    continue
            self._publish_frame(command)

    def _publish_frame(self, command):
        if command != "game":
            self._fx_tick = self._fx_reply
            if self._fx_tick is None:
                self._fx_target = None
            if self._fx_tick is not None and self._fx_target != self._fx_sent:
                # Drop stale pixels during a drag or resume. Keep the original
                # camera command for picking, crop and stale-lens checks.
                self._request_frame(animate=True)
                return
            self._show_fx_time()
        # One detached copy prevents the next GPU readback from tearing a Qt repaint.
        self._image = QImage(self._memory, _WIDTH, _HEIGHT, _WIDTH * 4, QImage.Format_RGB32).copy()
        self._last_camera = command
        self._poll.setInterval(40 if self._fx_active else 80)
        self._next_animation = time.monotonic() + (0.035 if self._fx_active else self._animation_interval)
        label = "Live · " + ("Vulkan" if self.renderer == "vulkan" else self.renderer.upper())
        if self.badge.text() != label:
            self._status(label, f"{PLAYER_RENDERERS[self.renderer]} on {self.adapter}")
        if self._game:
            self.panel.image.image = self._image
            self.panel.image.pixelated = self._pixelated()
            self.panel.image.update()
            if not self.panel.message.text().startswith("Live game camera"):
                self.panel.message.setText("Live game camera • 1280 × 720 • Save linked materials or edit lighting to update.")
        else:
            gpu = getattr(self.viewport, "gpu_viewport", None)
            if gpu is not None and gpu.updatesEnabled():
                gpu.setUpdatesEnabled(False)
                self._muted_gpu = gpu
            self.viewport.canvas.update()

    def _pixelated(self):
        return (self.viewport._runtime_world_state.get("rendering") or {}).get("texture_filter") == "nearest"

    def uses_player_surface(self):
        if self._game or self._last_camera == "game" or not self._visible() or not self._can_edit():
            return False
        source = self._source()
        if self._failed == source:
            return False
        return source in (self._active, self._look_target, self._loading)

    def paint(self, painter):
        """Use the latest image as the canvas background and keep editor tools above it."""
        if not self.uses_player_surface():
            return False
        request = _editor_camera(self.viewport)
        if not request:
            return False
        if self._image.isNull():
            # A CPU redraw of the entire scene can block the Qt event
            # delivering the first native frame for seconds.
            painter.save()
            area = self.viewport.canvas.rect()
            painter.fillRect(area, Qt.black)
            painter.setPen(Qt.white)
            painter.drawText(area, Qt.AlignCenter, "Preparing live view…")
            painter.restore()
            self._request_frame(request=request)
            return True
        self._request_frame(request=request)
        painter.save()
        painter.setRenderHint(QPainter.SmoothPixmapTransform, not self._pixelated())
        canvas = self.viewport.canvas
        target = canvas.dcc_viewport_projection_rect()
        if self.viewport.viewport_camera.aspect_ratio:
            painter.fillRect(canvas.rect(), Qt.black)
        painter.drawImage(target, self._image, request[1])
        painter.restore()
        return True

    def _clear_image(self):
        self.fx_controls.hide()
        gpu = getattr(self.viewport, "gpu_viewport", None)
        if gpu is not None and self._muted_gpu is gpu and not getattr(self.viewport, "_viewport_rendering_suspended", False):
            gpu.setUpdatesEnabled(True)
        self._muted_gpu = None
        self._last_camera = ""
        if not self._image.isNull() or self._loading or self._active:
            self._image = QImage()
            self.viewport.canvas.update()
        if self._game:
            self.panel.image.image = QImage()
            self.panel.image.update()

    def _fail(self, reason):
        self._failed = self._desired
        self._release(failed=True)
        self._status("Editor view", reason)
        self.window.output_log.appendPlainText(f"Live viewport unavailable. {reason}")
        if self._game:
            self._game = False
            # Fall back to the on-demand still when an older player is installed.
            if not self.panel.isHidden():
                self.panel.request()

    def _release(self, *, failed=False):
        self.adapter = ""
        self._volume_linked = False
        self._volume_queue = None
        self._close_volume_mapping()
        self._fx_tick = self._fx_target = self._fx_sent = self._fx_reply = None
        self._fx_active = False
        self._poll.setInterval(80)
        if not failed:
            self._preparing = None
        self._opening_camera = self._staged_frame = None
        self._clear_image()
        if not failed:
            self._desired = self._failed = None
            self._status("")
        self._job = None
        self._deadline = 0.0
        self._active = self._loading = self._pending = None
        self._look_target = None
        self._errors = ""
        snapshots = self._folder, self._next_folder
        self._folder = self._next_folder = None
        if self._process:
            process, self._process = self._process, None
            if process.state() != QProcess.NotRunning:
                # Keep snapshots alive until Windows has closed the player's
                # files. Shutdown is asynchronous, even if a driver is stuck.
                process.setParent(QApplication.instance())
                process.finished.connect(lambda: _discard_snapshots(*snapshots))
                process.finished.connect(process.deleteLater)
                process.write(b"quit\n")
                process.closeWriteChannel()
                QTimer.singleShot(1200, process, process.kill)
            else:
                _discard_snapshots(*snapshots)
                process.deleteLater()
        else:
            _discard_snapshots(*snapshots)
        if self._memory:
            self._memory.close()
            self._memory = None
        self._player = None

    @Slot()
    def stop(self):
        self._poll.stop()
        self._release()
