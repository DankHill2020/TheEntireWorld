"""Edit project files, inspect diagnostics and run the current project."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import sys
import threading
from pathlib import Path

from tech_connector.path_bootstrap import ensure_tools_root_on_path

ensure_tools_root_on_path(__file__)

import re
import time

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDesktopServices,
    QFont,
    QGuiApplication,
    QIcon,
    QPixmap,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QProgressDialog,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)
from . import main_utils
from tech_connector.editor.diff import apply_patch
from tech_connector.editor.editor_widget import CodeEditor
from tech_connector.editor.search import (
    comment_selection_python_style,
    duplicate_line,
    find_in_editor,
    trim_trailing_whitespace,
)
from tech_connector.knowledge.search import find_in_project, local_answer_about_file
from tech_connector.services.project_search_service import (
    build_deterministic_project_search_answer,
    build_project_search_prompt,
    gather_project_search_context,
    is_project_scope_request,
)
from tech_connector.services.editor_code_quality_service import (
    EditorDiagnostic,
    fix_python_quality_issues,
    python_quality_diagnostics,
    reformat_python_source,
)
from tech_connector.services.native_project_build_service import (
    create_native_build_plan,
    reformat_native_source,
    run_native_build,
)
from tech_connector.game_engine.runtime.player_renderer import DEFAULT_RENDERER
from tech_connector.game_engine.runtime.tc_player_build_service import (
    build_windows_player,
    launch_play_in_editor,
)

from tech_connector.models.constants import SKIP_DIRS
from tech_connector.models.files import is_supported_code_file

from tech_connector.services.project_service import (
    folder_has_children,
    populate_folder_entries,
)

from tech_connector.ui.project_tree import (
    append_folder_entries,
    filter_tree_items,
    load_lazy_roots,
    populate_folder_item,
)

from tech_connector.ui.unreal_editor_dialogs import VCSWorker



from .editor_version_control import EditorVersionControlMixin
from .account_dialogs import AccountDialogsMixin
from .integration_settings import IntegrationSettingsMixin
from .project_sharing import ProjectSharingMixin
from .editor_outline import EditorOutlineMixin


class ProjectFolderLoadWorker(QThread):
    """Stream one directory into the tree without waiting for a full scan."""

    batch_ready = Signal(str, object, int)
    completed = Signal(str, int)
    failed = Signal(str, str)

    def __init__(self, folder_path: str, parent=None, batch_size: int = 24):
        super().__init__(parent)
        self.folder_path = str(folder_path or "")
        self.batch_size = max(8, int(batch_size or 24))

    def run(self):
        entries = []
        total = 0
        try:
            folder_path = Path(self.folder_path)
            with os.scandir(folder_path) as iterator:
                for child in iterator:
                    if self.isInterruptionRequested():
                        return
                    if child.name in SKIP_DIRS:
                        continue

                    try:
                        if child.is_dir(follow_symlinks=False):
                            entry = (child.name, child.path, "folder")
                        elif child.is_file(follow_symlinks=False):
                            child_path = Path(child.path)
                            if not is_supported_code_file(child_path):
                                continue
                            entry = (child.name, child.path, "file")
                        else:
                            continue
                    except OSError:
                        continue

                    entries.append(entry)
                    total += 1

                    if len(entries) >= self.batch_size:
                        self._emit_batch(entries, total)
                        entries = []

            if entries:
                self._emit_batch(entries, total)

            self.completed.emit(self.folder_path, total)
        except Exception as exc:
            self.failed.emit(self.folder_path, str(exc))

    def _emit_batch(self, entries, total):
        # Each queued signal owns a separate list. Never clear it after dispatch.
        entries.sort(key=lambda row: (row[2] != "folder", str(row[0]).casefold()))
        self.batch_ready.emit(self.folder_path, entries, total)


class NativeProjectBuildWorker(QThread):
    """Run CMake configure/build phases without blocking the Qt event loop."""

    output_ready = Signal(str)
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, plan, parent=None):
        super().__init__(parent)
        self.plan = plan

    def run(self):
        try:
            receipt = run_native_build(
                self.plan,
                emit=self.output_ready.emit,
                is_cancelled=self.isInterruptionRequested,
            )
            self.completed.emit(receipt)
        except Exception as exc:
            self.failed.emit(str(exc))


class TCPlayerActionWorker(QThread):
    """Compile or package a scene without stalling the editor heartbeat."""

    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, action: str, scene: str, output: str = "", parent=None, *, document=None, blobs=None,
                 snapshot_key: str = "", renderer: str | None = None):
        super().__init__(parent)
        self.action = str(action)
        self.scene = str(scene)
        self.output = str(output)
        self.document = document
        self.blobs = dict(blobs or {})
        self.snapshot_key = str(snapshot_key or "")
        self.renderer = renderer

    def run(self):
        try:
            if self.action == "play":
                result = launch_play_in_editor(
                    self.scene, document=self.document, blobs=self.blobs,
                    snapshot_key=self.snapshot_key, renderer=self.renderer,
                )
            elif self.action == "build":
                result = build_windows_player(self.scene, self.output)
            else:
                raise ValueError(f"Unknown TC player action: {self.action}")
            self.completed.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc))


def _reviewed_symbol_patch(worker, patch):
    """Bind a direct editor patch to the buffer the worker actually analyzed."""
    if not isinstance(patch, dict) or not patch.get("old") or "new" not in patch:
        return None
    if patch.get("type") not in (None, "single_symbol"):
        return None
    if "production_readiness" in patch and (patch["production_readiness"] or {}).get("ready") is not True:
        return None
    path = getattr(worker, "path", "")
    source = getattr(worker, "content", None)
    if not path or not isinstance(source, str) or not patch.get("path") or Path(path) != Path(patch["path"]):
        return None
    return {**patch, "path": str(path), "reviewed_source": source, "force_apply": False}


def _editor_matches_review(window, editor, path, before):
    return (
        isinstance(before, str)
        and window.current_file_path == path
        and window.open_editors.get(path, window.code_editor) is editor
        and not editor.document().isModified()
        and editor.toPlainText() == before
    )


def _finish_reviewed_editor_write(window, editor, path, before, after):
    window.last_applied_backup = {path: {"action": "modify", "content": before, "after": after}}
    if _editor_matches_review(window, editor, path, before):
        previous = editor.blockSignals(True)
        try:
            editor.setPlainText(after)
            editor.document().setModified(False)
            editor._loaded_disk_digest = hashlib.sha256(after.encode("utf-8")).hexdigest()
        finally:
            editor.blockSignals(previous)
    try:
        window.finalize_vcs_after_write(path, existed_before=True)
    except Exception as exc:
        window.append(f"\n[VCS] Saved the file but could not refresh version control: {exc}\n")
    try:
        from tech_connector.services.project_service import queue_project_index_updates

        queue_project_index_updates([path])
    except Exception as exc:
        window.append(f"\n[Index] Could not queue the saved file: {exc}\n")


class MainWindowEditorMixin(
    EditorVersionControlMixin,
    AccountDialogsMixin,
    IntegrationSettingsMixin,
    ProjectSharingMixin,
    EditorOutlineMixin,
):
    def _choose_tc_scene(self) -> str:
        previous = str(self.settings.get("last_tc_player_scene") or "")
        start = str(Path(previous).parent) if previous else str(Path.cwd())
        path, _ = QFileDialog.getOpenFileName(self, "Choose TC Scene", start, "TC Scene (*.tcscene)")
        if path:
            self.settings["last_tc_player_scene"] = str(Path(path).resolve())
        return path

    def play_tc_scene(self) -> bool:
        scene = self._choose_tc_scene()
        if not scene:
            return False
        return self.play_tc_scene_path(scene)

    def play_tc_scene_path(self, scene: object) -> bool:
        """Launch a known level without reopening the legacy scene picker."""
        snapshot = dict(scene) if isinstance(scene, dict) else {}
        scene = str(snapshot.get("scene_path") or scene or "")
        scene = str(Path(scene).resolve()) if scene else ""
        if not scene or not Path(scene).is_file():
            self._set_kingdom_session_state("error", "Save or choose a .tcscene level before playing.")
            QMessageBox.warning(self, "Level unavailable", "Save or choose a .tcscene level before playing.")
            return False
        active = getattr(self, "_tc_player_worker", None)
        if active is not None:
            if active.action == "play":
                self._set_kingdom_session_state("launching", "A player is already starting.")
            else:
                self._set_kingdom_session_state("error", "Wait for the player build to finish, then press Play.")
            return False
        running = getattr(self, "_tc_pie_session", None)
        if running is not None and running.process.poll() is None:
            self._set_kingdom_session_state("playing", "Stop the current player before starting another level.")
            return False
        self.settings["last_tc_player_scene"] = scene
        self.engine_console_output.appendPlainText(
            ("Preparing unsaved Play In Editor snapshot: " if snapshot.get("document") is not None
             else "Preparing Play In Editor scene: ") + scene
        )
        self._tc_pre_pie_window_state = self.windowState()
        self.engine_play_btn.setEnabled(False)
        worker = TCPlayerActionWorker(
            "play", scene, parent=self,
            document=snapshot.get("document"), blobs=snapshot.get("blobs"),
            snapshot_key=str(snapshot.get("snapshot_key") or ""), renderer=snapshot.get("renderer", DEFAULT_RENDERER),
        )
        worker.completed.connect(self._tc_play_started)
        worker.failed.connect(self._tc_player_action_failed)
        worker.finished.connect(worker.deleteLater)
        self._tc_player_worker = worker
        self._set_kingdom_session_state("launching", f"Opening {Path(scene).name} for play...")
        worker.start()
        return True

    def build_tc_windows_player(self) -> bool:
        if getattr(self, "_tc_player_worker", None) is not None:
            self.engine_console_output.appendPlainText("Wait for the active player action to finish before building.")
            return False
        scene = self._choose_tc_scene()
        if not scene:
            return False
        default = str(Path(scene).with_name(Path(scene).stem + "_WindowsPlayer"))
        output = QFileDialog.getExistingDirectory(self, "Windows Player Output", str(Path(default).parent))
        if not output:
            return False
        output = str(Path(output) / (Path(scene).stem + "_WindowsPlayer"))
        self.engine_console_output.appendPlainText(f"Building Windows player: {output}")
        self.engine_build_player_btn.setEnabled(False)
        worker = TCPlayerActionWorker("build", scene, output, self)
        worker.completed.connect(self._tc_player_built)
        worker.failed.connect(self._tc_player_action_failed)
        worker.finished.connect(worker.deleteLater)
        self._tc_player_worker = worker
        worker.start()
        return True

    def stop_tc_play_in_editor(self) -> bool:
        worker = getattr(self, "_tc_player_worker", None)
        if getattr(worker, "action", None) == "play":
            worker.stop_when_ready = True
            self._set_kingdom_session_state("ready", "Play cancelled. The pending player will close on startup.")
            return True
        session = getattr(self, "_tc_pie_session", None)
        if session is None or session.process.poll() is not None:
            self.engine_stop_btn.setEnabled(False)
            self.engine_console_output.appendPlainText("No TC Play In Editor session is running.")
            return False
        session.stop()
        timer = getattr(self, "_tc_runtime_log_timer", None)
        if timer is not None:
            timer.stop()
        self.poll_tc_runtime_log()
        self._record_tc_pie_performance(session)
        self.engine_stop_btn.setEnabled(False)
        self.engine_console_output.appendPlainText("TC Play In Editor stopped.")
        self._set_kingdom_session_state("ready", "Playtest stopped. Editing state is preserved in Garden.")
        return True

    def restart_tc_play_in_editor(self, scene: str) -> bool:
        """Restart PIE from the same saved level used by the engine workspace."""
        active = getattr(self, "_tc_pie_session", None)
        if active is not None and active.process.poll() is None:
            self.stop_tc_play_in_editor()
        return self.play_tc_scene_path(scene)

    def _tc_play_started(self, session) -> None:
        if getattr(getattr(self, "_tc_player_worker", None), "stop_when_ready", False):
            self._tc_player_worker = None
            session.stop()
            self.engine_play_btn.setEnabled(True)
            self.engine_stop_btn.setEnabled(False)
            self._set_kingdom_session_state("ready", "Play cancelled. Your level is still open.")
            return
        previous_state = getattr(self, "_tc_pre_pie_window_state", None)
        if self.isMinimized():
            if previous_state is not None and bool(previous_state & Qt.WindowFullScreen):
                self.showFullScreen()
            elif previous_state is not None and bool(previous_state & Qt.WindowMaximized):
                self.showMaximized()
            else:
                self.showNormal()
        self.engine_play_btn.setEnabled(True)
        self._tc_player_worker = None
        self._tc_pie_session = session
        self.engine_stop_btn.setEnabled(True)
        self._tc_runtime_log_offset = 0
        self._tc_pie_first_frame_observed = False
        self._tc_pie_performance_recorded = False
        timer = getattr(self, "_tc_runtime_log_timer", None)
        if timer is None:
            timer = QTimer(self)
            timer.setInterval(250)
            timer.timeout.connect(self.poll_tc_runtime_log)
            self._tc_runtime_log_timer = timer
        timer.start()
        self.engine_console_output.appendPlainText(
            f"TC standalone PIE started (PID {session.process.pid}).\n"
            f"Runtime profile: {session.profile_log}\n"
            f"Startup: {session.startup_timings.get('total_ms', 0.0):.0f} ms "
            f"(player {session.startup_timings.get('player_discovery_ms', 0.0):.0f}, "
            f"scene {session.startup_timings.get('scene_compile_ms', 0.0):.0f}, "
            f"process {session.startup_timings.get('process_start_ms', 0.0):.0f})"
        )
        self._maybe_auto_expand_engine_console(has_output=True)
        self._set_kingdom_session_state("playing", f"Playing current level (PID {session.process.pid})")

    def poll_tc_runtime_log(self) -> None:
        session = getattr(self, "_tc_pie_session", None)
        if session is None:
            return
        path = Path(session.profile_log)
        last_profile = None
        if path.is_file():
            try:
                with path.open("r", encoding="utf-8", errors="replace") as stream:
                    stream.seek(int(getattr(self, "_tc_runtime_log_offset", 0)))
                    chunk = stream.read()
                    self._tc_runtime_log_offset = stream.tell()
                    for line in chunk.splitlines():
                        text = line.strip()
                        if not text:
                            continue
                        if text.startswith("{"):
                            try:
                                payload = json.loads(text)
                            except json.JSONDecodeError:
                                self.engine_console_output.appendPlainText(text)
                            else:
                                if payload.get("type") == "frame":
                                    last_profile = payload
                        else:
                            self.engine_console_output.appendPlainText(text)
            except OSError as exc:
                self.engine_console_output.appendPlainText(f"Runtime log read failed: {exc}")
        if last_profile:
            if not bool(getattr(self, "_tc_pie_first_frame_observed", False)):
                self._tc_pie_first_frame_observed = True
                first_frame_ms = (
                    float(session.startup_timings.get("total_ms", 0.0) or 0.0)
                    + max(0.0, time.monotonic() - float(session.launched_at_monotonic)) * 1000.0
                )
                session.startup_timings["first_frame_ms"] = first_frame_ms
                try:
                    from tech_connector.services.ui_performance_service import observe_ui_latency

                    observe_ui_latency("pie.first_frame", first_frame_ms)
                except Exception:
                    pass
                self.engine_console_output.appendPlainText(
                    f"First playable frame: {first_frame_ms:.0f} ms from Play request."
                )
            self.engine_console_target.setText(
                f"PIE: {float(last_profile.get('frame_ms') or 0.0):.2f} ms | "
                f"{int(last_profile.get('entities') or 0)} entities | "
                f"{int(last_profile.get('draw_calls') or 0)} draws"
            )
        return_code = session.process.poll()
        if return_code is not None:
            timer = getattr(self, "_tc_runtime_log_timer", None)
            if timer is not None:
                timer.stop()
            self.engine_stop_btn.setEnabled(False)
            self.engine_console_target.setText("Target: active TC scene")
            self.engine_console_output.appendPlainText(f"TC Play In Editor exited with code {return_code}.")
            self._set_kingdom_session_state("ready", f"Playtest exited with code {return_code}.")
            self._record_tc_pie_performance(session)

    def _record_tc_pie_performance(self, session) -> None:
        """Persist completed native timings without blocking the Qt thread."""

        if bool(getattr(self, "_tc_pie_performance_recorded", False)):
            return
        self._tc_pie_performance_recorded = True

        def record() -> None:
            try:
                from tech_connector.game_engine.runtime.pie_performance_history_service import (
                    record_pie_performance_session,
                )

                result = record_pie_performance_session(session)
            except Exception as exc:
                print(f"[PIE Performance] Could not record session: {exc}", flush=True)
                return
            print(
                "[PIE Performance] "
                f"{result.get('status')}: {result.get('history_path')}",
                flush=True,
            )

        threading.Thread(
            target=record,
            name="tc-pie-performance-recorder",
            daemon=True,
        ).start()

    def _tc_player_built(self, receipt) -> None:
        self.engine_build_player_btn.setEnabled(True)
        self._tc_player_worker = None
        self.engine_console_output.appendPlainText(
            f"Windows player ready: {receipt.player_executable}\n"
            f"{receipt.entities} entities, {len(receipt.assets)} assets, {receipt.graph_operations} graph operations."
        )
        for warning in receipt.warnings:
            self.engine_console_output.appendPlainText(f"Warning: {warning}")
        self._maybe_auto_expand_engine_console(has_output=True)

    def _tc_player_action_failed(self, message: str) -> None:
        action = getattr(getattr(self, "_tc_player_worker", None), "action", "")
        self.engine_play_btn.setEnabled(True)
        self.engine_build_player_btn.setEnabled(True)
        self._tc_player_worker = None
        self.engine_console_output.appendPlainText(f"TC player action failed: {message}")
        self._maybe_auto_expand_engine_console(is_error=True)
        if action != "build":
            self._set_kingdom_session_state("error", str(message))

    def update_cursor_status(self):
        if not hasattr(self, "editor_status_label"):
            return
        started = time.perf_counter()
        cursor = self.code_editor.textCursor()
        line = cursor.blockNumber() + 1
        col = cursor.positionInBlock() + 1
        dirty = " • modified" if self.code_editor.document().isModified() else ""

        status_text = f"Line {line}, Col {col}{dirty}{self._editor_syntax_suffix}"
        if self.editor_status_label.text() != status_text:
            self.editor_status_label.setText(status_text)
        try:
            from tech_connector.services.ui_performance_service import (
                observe_ui_latency,
            )

            observe_ui_latency(
                "editor.cursor_status",
                (time.perf_counter() - started) * 1000,
            )
        except Exception:
            pass

    def schedule_cursor_status_update(self):
        """Coalesce cursor bursts so status-bar layout never gates navigation."""

        timer = getattr(self, "_cursor_status_timer", None)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self.update_cursor_status)
            self._cursor_status_timer = timer
        if not timer.isActive():
            timer.start(16)

    def schedule_editor_syntax_status(self):
        path = getattr(self, "current_file_path", "")
        if path and path.endswith(".py"):
            self._editor_syntax_suffix = " | Checking Python syntax..."
            self.editor_status_timer.start(450)
        else:
            self._editor_syntax_suffix = ""
        self.update_cursor_status()
        self.schedule_editor_structure_refresh()

    def update_editor_syntax_status(self):
        path = getattr(self, "current_file_path", "")
        if not path or not path.endswith(".py"):
            self._editor_syntax_suffix = ""
            self.update_editor_problems([])
            self.update_cursor_status()
            return
        editor = self.code_editor
        try:
            revision = int(editor.document().revision())
        except Exception:
            revision = -1
        cached = getattr(editor, "_tech_connector_diagnostics_cache", None)
        if (
            isinstance(cached, tuple)
            and len(cached) == 2
            and cached[0] == (path, revision)
        ):
            self._apply_editor_diagnostics(cached[1])
            return
        try:
            source = editor.toPlainText()
        except Exception as e:
            self._editor_syntax_suffix = f" | Check Error: {e}"
            self.update_editor_problems([])
            self.update_cursor_status()
            return

        token = int(getattr(self, "_editor_diagnostics_token", 0) or 0) + 1
        self._editor_diagnostics_token = token
        self._editor_syntax_suffix = " | Checking Python quality..."
        self.update_cursor_status()

        def run_diagnostics():
            try:
                payload = {
                    "diagnostics": python_quality_diagnostics(source, path),
                    "error": "",
                }
            except Exception as exc:
                payload = {"diagnostics": [], "error": str(exc)}
            try:
                self.editor_diagnostics_ready.emit(
                    token, path, revision, payload
                )
            except Exception:
                pass

        threading.Thread(
            target=run_diagnostics,
            daemon=True,
            name=f"editor-diagnostics-{token}",
        ).start()

    def _apply_editor_diagnostics_result(
        self, token: int, path: str, revision: int, payload
    ) -> None:
        """Apply only the newest diagnostics for the still-current buffer."""

        if token != int(getattr(self, "_editor_diagnostics_token", 0) or 0):
            return
        if str(getattr(self, "current_file_path", "") or "") != str(path):
            return
        editor = self.code_editor
        try:
            if int(editor.document().revision()) != int(revision):
                return
        except Exception:
            return
        result = dict(payload or {})
        error = str(result.get("error") or "")
        diagnostics = list(result.get("diagnostics") or [])
        if error:
            self._editor_syntax_suffix = f" | Check Error: {error}"
            self.update_editor_problems([])
            self.update_cursor_status()
            return
        editor._tech_connector_diagnostics_cache = (
            (str(path), int(revision)),
            diagnostics,
        )
        self._apply_editor_diagnostics(diagnostics)

    def _apply_editor_diagnostics(self, diagnostics) -> None:
        diagnostics = list(diagnostics or [])
        self.update_editor_problems(diagnostics)
        errors = [item for item in diagnostics if item.severity == "error"]
        warnings = [item for item in diagnostics if item.severity != "error"]
        if errors:
            first = errors[0]
            self._editor_syntax_suffix = (
                f" | Error {first.code} line {first.line}: {first.message}"
            )
        elif warnings:
            self._editor_syntax_suffix = f" | {len(warnings)} warning(s)"
        else:
            self._editor_syntax_suffix = " | Python Quality OK"
        self.update_cursor_status()

    def update_editor_problems(self, diagnostics: list[EditorDiagnostic]) -> None:
        problems = getattr(self, "editor_problems_list", None)
        if problems is None:
            return
        problems.clear()
        self._editor_problem_count = len(diagnostics or [])
        for diagnostic in diagnostics[:120]:
            item = QListWidgetItem(diagnostic.display_text())
            item.setData(
                Qt.UserRole,
                {
                    "line": diagnostic.line,
                    "column": diagnostic.column,
                    "path": str(getattr(diagnostic, "file", "") or ""),
                },
            )
            if diagnostic.severity == "error":
                item.setForeground(QBrush(QColor("#ff6b6b")))
            elif diagnostic.fixable:
                item.setForeground(QBrush(QColor("#ffd166")))
            else:
                item.setForeground(QBrush(QColor("#9cc7d8")))
            problems.addItem(item)
        self._sync_editor_problems_visibility()

    def set_editor_problems_visible(self, visible: bool) -> None:
        visible = bool(visible)
        self.settings["editor_problems_visible"] = visible
        try:
            self.service.settings["editor_problems_visible"] = visible
            self.service.save_settings()
        except Exception:
            pass
        self._sync_editor_problems_visibility()

    def _save_engine_console_settings(self) -> None:
        try:
            self.service.settings.update(
                {
                    "engine_console_visible": bool(self.settings.get("engine_console_visible", False)),
                    "engine_console_height": int(self.settings.get("engine_console_height", 170) or 170),
                    "engine_console_auto_expand_output": bool(
                        self.settings.get("engine_console_auto_expand_output", False)
                    ),
                    "engine_console_auto_expand_error": bool(
                        self.settings.get("engine_console_auto_expand_error", False)
                    ),
                }
            )
            self.service.save_settings()
        except Exception:
            pass

    def set_engine_console_visible(self, visible: bool, focus: bool = True) -> None:
        visible = bool(visible)
        self.settings["engine_console_visible"] = visible
        panel = getattr(self, "engine_console_panel", None)
        splitter = getattr(self, "editor_vertical_splitter", None)
        if splitter is not None and hasattr(splitter, "setSizes"):
            if visible:
                if panel is not None:
                    panel.setVisible(True)
                sizes = splitter.sizes()
                total = max(600, sum(sizes) or splitter.height())
                remembered = int(self.settings.get("engine_console_height", 170) or 170)
                console_height = min(max(120, remembered), max(120, total - 320))
                splitter.setSizes([max(320, total - console_height), console_height])
            else:
                sizes = splitter.sizes()
                if len(sizes) > 1 and int(sizes[1]) >= 80:
                    self.settings["engine_console_height"] = int(sizes[1])
                splitter.setSizes([max(600, splitter.height()), 0])
                if panel is not None:
                    panel.setVisible(False)
        elif panel is not None:
            panel.setVisible(visible)
        self._save_engine_console_settings()
        if hasattr(self, "schedule_window_state_save"):
            self.schedule_window_state_save()
        if visible and focus and hasattr(self, "engine_console_input"):
            self.engine_console_input.setFocus()

    def toggle_engine_console(self) -> None:
        toggle = getattr(self, "engine_console_toggle", None)
        if toggle is not None:
            toggle.setChecked(not toggle.isChecked())

    def _on_engine_console_splitter_moved(self, *_args) -> None:
        splitter = getattr(self, "editor_vertical_splitter", None)
        if splitter is None:
            return
        sizes = splitter.sizes()
        if len(sizes) < 2:
            return
        visible = int(sizes[1]) >= 80
        if visible:
            self.settings["engine_console_height"] = int(sizes[1])
        self.settings["engine_console_visible"] = visible
        toggle = getattr(self, "engine_console_toggle", None)
        if toggle is not None and toggle.isChecked() != visible:
            toggle.blockSignals(True)
            toggle.setChecked(visible)
            toggle.blockSignals(False)
        panel = getattr(self, "engine_console_panel", None)
        if panel is not None and not visible:
            panel.setVisible(False)
        self._save_engine_console_settings()
        if hasattr(self, "schedule_window_state_save"):
            self.schedule_window_state_save()

    def restore_engine_console_state(self) -> None:
        visible = bool(self.settings.get("engine_console_visible", False))
        self.set_engine_console_visible(visible, focus=False)

    def set_engine_console_auto_expand_output(self, enabled: bool) -> None:
        self.settings["engine_console_auto_expand_output"] = bool(enabled)
        self._save_engine_console_settings()

    def set_engine_console_auto_expand_error(self, enabled: bool) -> None:
        self.settings["engine_console_auto_expand_error"] = bool(enabled)
        self._save_engine_console_settings()

    def _maybe_auto_expand_engine_console(
        self, *, has_output: bool = False, is_error: bool = False
    ) -> bool:
        should_expand = (
            is_error and bool(self.settings.get("engine_console_auto_expand_error", False))
        ) or (
            has_output and bool(self.settings.get("engine_console_auto_expand_output", False))
        )
        if not should_expand:
            return False
        toggle = getattr(self, "engine_console_toggle", None)
        if toggle is not None:
            toggle.setChecked(True)
        else:
            self.set_engine_console_visible(True)
        return True

    def on_engine_console_mode_changed(self, mode: str) -> None:
        editor = getattr(self, "engine_console_input", None)
        if editor is None:
            return
        if str(mode) == "TC Command":
            editor.setPlaceholderText('{"command": "world_ai.find_path", "payload": {"graph_id": "town", "start": "a", "goal": "b"}}')
        else:
            editor.setPlaceholderText("print(world.world_facts)\nengine.validate_game_experience(game_profile)")

    def execute_engine_console(self) -> bool:
        editor = getattr(self, "engine_console_input", None)
        output = getattr(self, "engine_console_output", None)
        if editor is None or output is None:
            return False
        source = editor.toPlainText()
        if not source.strip():
            return False
        from tech_connector.services.engine_console_service import EngineConsoleSession

        session = getattr(self, "_engine_console_session", None)
        if session is None:
            session = EngineConsoleSession()
            self._engine_console_session = session
        mode = self.engine_console_mode.currentText()
        if mode == "TC Command":
            from tech_connector.game_engine.integration.active_viewer_command_service import execute_active_viewer_command

            receipt = session.execute_tc_command(source, execute_active_viewer_command)
        else:
            from tech_connector.game_engine.integration.active_viewer_command_service import (
                active_viewer,
                execute_active_viewer_command,
            )
            from tech_connector.game_engine.runtime.tc_engine_api import engine

            viewer = active_viewer()
            context = {
                "engine": engine,
                "run_command": execute_active_viewer_command,
                "viewer": viewer,
                "world": getattr(viewer, "character_world", None) if viewer is not None else None,
                "game_profile": getattr(viewer, "game_experience_profile", None) if viewer is not None else None,
                "runtime_state": getattr(viewer, "world_intelligence_runtime", None) if viewer is not None else None,
                "scene_document": viewer.build_federated_scene_document() if viewer is not None else None,
            }
            receipt = session.execute_python(source, context)
        state = "OK" if receipt.ok else "ERROR"
        output.appendPlainText(f"[{receipt.mode} {state} {receipt.elapsed_ms:.2f} ms]")
        if receipt.output:
            output.appendPlainText(receipt.output.rstrip())
        if receipt.result_repr:
            output.appendPlainText(receipt.result_repr)
        if receipt.error:
            output.appendPlainText(receipt.error.rstrip())
        output.appendPlainText("")
        scrollbar = output.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
        self._maybe_auto_expand_engine_console(
            has_output=bool(receipt.output or receipt.result_repr),
            is_error=not receipt.ok,
        )
        return receipt.ok

    def reset_engine_console(self) -> None:
        session = getattr(self, "_engine_console_session", None)
        if session is not None:
            session.reset()
            session.history.clear()
        output = getattr(self, "engine_console_output", None)
        if output is not None:
            output.clear()

    def _sync_editor_problems_visibility(self) -> None:
        problems = getattr(self, "editor_problems_list", None)
        if problems is None:
            return
        enabled = bool(self.settings.get("editor_problems_visible", False))
        count = int(getattr(self, "_editor_problem_count", 0) or 0)
        problems.setVisible(enabled and count > 0)
        toggle = getattr(self, "editor_problems_toggle", None)
        if toggle is not None:
            if toggle.isChecked() != enabled:
                toggle.blockSignals(True)
                toggle.setChecked(enabled)
                toggle.blockSignals(False)
            toggle.setText(f"Warnings {count}" if count else "Warnings")
            toggle.setToolTip(
                f"Show source diagnostics and style warnings ({count} found)"
                if count
                else "Show source diagnostics and style warnings"
            )

    def preview_editor_problem_item(self, item: QListWidgetItem) -> None:
        self._goto_editor_problem_item(item, focus_editor=False)

    def jump_to_editor_problem_item(self, item: QListWidgetItem) -> None:
        self._goto_editor_problem_item(item, focus_editor=True)

    def _goto_editor_problem_item(self, item: QListWidgetItem, *, focus_editor: bool) -> None:
        data = item.data(Qt.UserRole) or {}
        line = int(data.get("line") or 1)
        column = int(data.get("column") or 1)
        path = str(data.get("path") or "")
        if focus_editor and path and Path(path).is_file():
            self.open_code_file(path)
        editor = self.open_editors.get(getattr(self, "current_file_path", ""), self.code_editor)
        if hasattr(editor, "goto_line"):
            editor.goto_line(line)
        cursor = editor.textCursor()
        cursor.movePosition(QTextCursor.Start)
        for _ in range(max(0, line - 1)):
            cursor.movePosition(QTextCursor.Down)
        for _ in range(max(0, column - 1)):
            cursor.movePosition(QTextCursor.Right)
        editor.setTextCursor(cursor)
        if focus_editor:
            editor.setFocus()

    def toggle_fullscreen_mode(self, checked):
        if hasattr(self, "editor_fullscreen_btn"):
            self.editor_fullscreen_btn.blockSignals(True)
            self.editor_fullscreen_btn.setChecked(checked)
            self.editor_fullscreen_btn.blockSignals(False)
        if hasattr(self, "chat_fullscreen_btn"):
            self.chat_fullscreen_btn.blockSignals(True)
            self.chat_fullscreen_btn.setChecked(checked)
            self.chat_fullscreen_btn.blockSignals(False)

        if hasattr(self, "left_panel"):
            self.left_panel.setVisible(not checked)
        if hasattr(self, "top_section_widget"):
            self.top_section_widget.setVisible(not checked)
        if hasattr(self, "bottom_controls_widget"):
            if checked:
                self.bottom_controls_widget.setVisible(False)
            else:
                self.set_bottom_controls_visible(
                    bool(getattr(self, "settings", {}).get("show_bottom_controls", True)),
                    persist=False,
                )

    def find_in_current_file(self):
        query = self.editor_find.text().strip()
        if not query:
            return
        if not find_in_editor(self.code_editor, query):
            self.append(f"\n[Find in file] No match for: {query}\n")

    def goto_line_from_box(self):
        text = self.goto_line_box.text().strip()
        if not text:
            return
        try:
            self.code_editor.goto_line(int(text))
        except Exception:
            self.append(f"\n[Go To Line] Invalid line: {text}\n")

    def duplicate_current_line(self):
        duplicate_line(self.code_editor)
        self.update_cursor_status()

    def comment_selection_python_style(self, target_context=None):
        target = target_context if isinstance(target_context, dict) else None
        editor, _path = self._resolve_editor_action_target(target)
        if editor is None:
            return False
        if target:
            try:
                cursor = editor.textCursor()
                cursor.setPosition(int(target.get("selection_start") or 0))
                cursor.setPosition(
                    int(target.get("selection_end") or target.get("selection_start") or 0),
                    QTextCursor.KeepAnchor,
                )
                editor.setTextCursor(cursor)
            except Exception:
                pass
        comment_selection_python_style(editor)
        editor.document().setModified(True)
        self.schedule_editor_syntax_status()
        return True

    def format_python_basic(self):
        trim_trailing_whitespace(self.code_editor)
        self.append("\n[Editor] Trimmed trailing whitespace.\n")

    def apply_pending_editor_patch(self):
        patch = getattr(self, "pending_editor_patch", None)
        if not patch:
            QMessageBox.information(
                self, "No patch", "No safe pending patch is available yet."
            )
            return

        reviewed = patch.copy()
        path = patch.get("path")
        before = patch.get("reviewed_source")
        editor = self.open_editors.get(path, self.code_editor)
        if not _editor_matches_review(self, editor, path, before):
            QMessageBox.warning(self, "Patch paused", "The open file or buffer changed. Review a new patch.")
            return
        if not self.prepare_vcs_for_write(path, "apply this fix"):
            return
        if (patch is not self.pending_editor_patch or patch != reviewed
                or not _editor_matches_review(self, editor, path, before)):
            QMessageBox.warning(self, "Patch paused", "The reviewed request changed during checkout.")
            return
        ok, msg, updated = apply_patch(reviewed)
        if not ok:
            QMessageBox.critical(self, "Patch failed", msg)
            return

        self.pending_editor_patch = None
        _finish_reviewed_editor_write(self, editor, path, before, updated)
        self.update_cursor_status()

        path = Path(patch["path"])
        backup = path.with_suffix(path.suffix + ".tew_backup")
        try:
            from tech_connector.services.chat_report_service import format_code_change_report

            report = format_code_change_report(
                [
                    {
                        "path": str(path),
                        "action": patch.get("action", "modify"),
                        "before": patch.get("old", ""),
                        "after": patch.get("new", ""),
                        "line": patch.get("start") or 1,
                        "summary": patch.get("summary", "Applied safe local patch."),
                    }
                ],
                title="Editor Patch Applied",
                validation=[f"Backup written: `{backup}`"],
            )
            self.append(f"\nASSISTANT [Code Change Report]:\n{report}\n")
        except Exception:
            self.append(
                "\\n[Applied Editor Patch]\\n"
                f"File: {path}\\n"
                f"Change: {patch.get('summary', 'Applied safe local patch.')}\\n"
                f"Backup: {backup}\\n"
            )

    def _start_editor_assist_progress(self, initial_stage: str) -> None:
        """Show the active editor-assist stage with a live elapsed time."""

        timer = getattr(self, "_editor_assist_progress_timer", None)
        if timer is not None:
            timer.stop()
            timer.deleteLater()
        self._editor_assist_progress_started_at = time.monotonic()
        self._editor_assist_progress_stage = str(initial_stage or "Editor assist working")
        timer = QTimer(self)
        timer.setInterval(1000)
        timer.timeout.connect(self._refresh_editor_assist_progress)
        self._editor_assist_progress_timer = timer
        timer.start()
        self._refresh_editor_assist_progress()

    def _on_editor_assist_status(self, stage: str) -> None:
        self._editor_assist_progress_stage = str(stage or "Editor assist working")
        self._refresh_editor_assist_progress()

    def _refresh_editor_assist_progress(self) -> None:
        started_at = float(getattr(self, "_editor_assist_progress_started_at", time.monotonic()))
        elapsed = max(0, int(time.monotonic() - started_at))
        stage = str(getattr(self, "_editor_assist_progress_stage", "Editor assist working"))
        if hasattr(self, "set_live_process"):
            self.set_live_process(f"{stage} ({elapsed}s)")

    def _stop_editor_assist_progress(self) -> None:
        timer = getattr(self, "_editor_assist_progress_timer", None)
        if timer is not None:
            timer.stop()
            timer.deleteLater()
        self._editor_assist_progress_timer = None

    def approve_pending_editor_plan(self):
        """Resume project-edit generation only after the user approves its plan."""

        plan_payload = getattr(self, "pending_editor_plan", None)
        if not isinstance(plan_payload, dict):
            QMessageBox.information(self, "No plan", "No implementation plan is waiting for approval.")
            return
        path = str(plan_payload.get("path") or getattr(self, "current_file_path", ""))
        question = str(plan_payload.get("question") or getattr(self, "editor_prompt_question", ""))
        if not path or not question:
            QMessageBox.critical(self, "Plan unavailable", "The pending plan is missing its target or request.")
            return

        self.pending_editor_plan = None
        if hasattr(self, "approve_editor_plan_btn"):
            self.approve_editor_plan_btn.setVisible(False)
        self.ask_file_btn.setEnabled(False)
        self.editor_prompt.setEnabled(False)
        self.ask_file_btn.setText("Generating...")
        self._editor_assist_resume_from_plan = True
        self.append("\nYOU [Plan Approval]:\nApproved implementation plan for preview generation.\n")
        self._start_editor_assist_progress("Approved plan; generating code preview")
        self.editor_assist_worker = EditorAssistWorker(
            path,
            question,
            self.code_editor.toPlainText(),
            self,
            approved_plan=plan_payload,
        )
        if hasattr(self.editor_assist_worker, "status"):
            self.editor_assist_worker.status.connect(self._on_editor_assist_status)
        self.editor_assist_worker.finished_ok.connect(self.on_editor_assist_finished)
        self.editor_assist_worker.finished.connect(self.editor_assist_worker.deleteLater)
        self.editor_assist_worker.start()

    def ask_about_current_file(self):
        path = getattr(self, "current_file_path", "")
        if not path:
            QMessageBox.information(self, "No file", "Open a file first.")
            return
        question = self.editor_prompt.text().strip()
        if not question:
            QMessageBox.information(
                self, "No question", "Type a question about the current file first."
            )
            return

        self.ask_file_btn.setEnabled(False)
        self.editor_prompt.setEnabled(False)
        self.ask_file_btn.setText("Analyzing...")
        self.editor_prompt_question = question
        self._start_editor_assist_progress("Editor assist: gathering current file context")

        # Run the local AST/LLM analysis in a background thread to prevent GUI freezing
        self.editor_assist_worker = EditorAssistWorker(
            path, question, self.code_editor.toPlainText(), self
        )
        if hasattr(self.editor_assist_worker, "status"):
            self.editor_assist_worker.status.connect(self._on_editor_assist_status)
        self.editor_assist_worker.finished_ok.connect(self.on_editor_assist_finished)
        self.editor_assist_worker.finished.connect(self.editor_assist_worker.deleteLater)
        print("[EditorAssist] Starting worker", flush=True)
        self.editor_assist_worker.start()

    def on_editor_assist_finished(self, result, patch):
        worker = getattr(self, "editor_assist_worker", None)
        sender = self.sender() if callable(getattr(self, "sender", None)) else None
        if sender is not None and sender is not worker:
            return
        self._stop_editor_assist_progress()
        resumed_from_plan = bool(getattr(self, "_editor_assist_resume_from_plan", False))
        self._editor_assist_resume_from_plan = False
        self.ask_file_btn.setEnabled(True)
        self.editor_prompt.setEnabled(True)
        self.ask_file_btn.setText("Ask About File")
        if hasattr(self, "set_live_process"):
            self.set_live_process("Editor assist complete")

        is_plan = isinstance(patch, dict) and patch.get("type") == "project_edit_plan"
        production_readiness = (
            dict(patch.get("production_readiness") or {})
            if isinstance(patch, dict)
            else {}
        )
        self.last_production_readiness = production_readiness
        if production_readiness and not production_readiness.get("ready"):
            readiness_summary = str(
                production_readiness.get("summary")
                or "The generated candidate is not production ready."
            )
            if hasattr(self, "set_live_process"):
                self.set_live_process(readiness_summary)
        self.pending_editor_patch = _reviewed_symbol_patch(worker, patch)
        self.last_user_prompt = self.editor_prompt_question
        self.service.last_user_prompt = self.editor_prompt_question
        self.last_assistant_output = result
        self.service.last_assistant_output = result
        self.last_editor_assist_payload = {
            "title": f"Ask About File: {Path(getattr(self, 'current_file_path', '')).name}",
            "source": "Ask About File",
            "content": f"Question:\n{self.editor_prompt_question}\n\nAnswer:\n{result}",
        }
        if hasattr(self, "add_editor_answer_workflow_btn"):
            self.add_editor_answer_workflow_btn.setEnabled(True)
        self.workspace_tabs.setCurrentIndex(0)
        if not resumed_from_plan:
            self.append("\nYOU [Editor Question]:\n" + self.editor_prompt_question + "\n")
        response_label = (
            "Implementation Plan"
            if is_plan
            else (
                "Production Ready"
                if production_readiness.get("ready")
                else "Not Production Ready"
            )
        )
        self.append(f"\nASSISTANT [{response_label}]:\n{result}\n")

        if is_plan:
            self.pending_editor_plan = patch
            if hasattr(self, "approve_editor_plan_btn"):
                self.approve_editor_plan_btn.setVisible(True)
                self.approve_editor_plan_btn.setEnabled(True)
            if hasattr(self, "set_live_process"):
                self.set_live_process("Implementation plan awaiting approval")
            return
        self.pending_editor_plan = None
        if hasattr(self, "approve_editor_plan_btn"):
            self.approve_editor_plan_btn.setVisible(False)

        if patch and production_readiness.get("ready", True):
            changes_list = []

            if patch.get("type") == "project_changes":
                for change in patch["changes"]:
                    path = change["path"]
                    action = change["action"]

                    if action == "create":
                        changes_list.append(
                            {
                                "path": path,
                                "action": "create",
                                "original_content": "",
                                "new_content": change["new_content"],
                            }
                        )
                    elif action == "modify":
                        ok, content = self.service.read_file(path)
                        if ok:
                            orig = change["original_content"]
                            rep = change["new_content"]
                            from tech_connector.knowledge.search import replace_content_resilient

                            matched, full_new_content = replace_content_resilient(
                                content, orig, rep
                            )
                            changes_list.append(
                                {
                                    "path": path,
                                    "action": "modify",
                                    "original_content": content,
                                    "new_content": full_new_content
                                    if matched
                                    else content,
                                }
                            )
            else:
                path = patch.get("file")
                if path:
                    ok, content = self.service.read_file(path)
                    if ok:
                        orig = patch.get("original", "")
                        rep = patch.get("new", "")
                        from tech_connector.knowledge.search import replace_content_resilient

                        matched, full_new_content = replace_content_resilient(
                            content, orig, rep
                        )
                        changes_list.append(
                            {
                                "path": path,
                                "action": "modify",
                                "original_content": content,
                                "new_content": full_new_content if matched else content,
                            }
                        )

            if changes_list:
                self.workspace_tabs.setCurrentIndex(1)
                self.normal_editor_widget.setVisible(False)
                from .review_chat_changes import show_reviewed_diff
                show_reviewed_diff(self, changes_list, prompt=self.editor_prompt_question)
                self.editor_diff_widget.set_validation_evidence(
                    {
                        "summary": production_readiness.get("summary", ""),
                        "validation": production_readiness.get("validation", []),
                        "errors": patch.get("validation_errors", []),
                    }
                )
                self.editor_diff_widget.setVisible(True)
                self.append(
                    "\n[Status] Proposed code changes loaded into the Editor Diff comparison view.\n"
                )

    def perform_project_wide_swap(self, old_name, new_name):
        if not old_name or not new_name or old_name == new_name:
            return

        from tech_connector.models.constants import SKIP_DIRS, SUPPORTED_CODE_EXTS

        project_dirs = self.project_roots()
        current_file = getattr(self, "current_file_path", "")

        extra_dirs_resolved = [
            str(Path(d).resolve()) for d in project_dirs if Path(d).exists()
        ]
        if current_file:
            extra_dirs_resolved.append(str(Path(current_file).parent.resolve()))
            p = Path(current_file).parent
            while p != p.parent:
                if (p / ".git").exists() or (
                        p / "knowledge" / "mcp_unreal_maya_knowledge_config.json"
                ).exists():
                    extra_dirs_resolved.append(str(p.resolve()))
                    break
                p = p.parent

        project_dirs_resolved = sorted(list(set(extra_dirs_resolved)))
        if not project_dirs_resolved:
            project_dirs_resolved = [os.getcwd()]

        module_name = None
        if current_file:
            module_name = main_utils.get_python_module_name(
                current_file, project_dirs_resolved
            )

        modified_count = 0
        occurrence_count = 0
        pattern = re.compile(rf"\b{re.escape(old_name)}\b")

        for pdir in project_dirs_resolved:
            for root, dirs, files in os.walk(pdir):
                dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
                for file in files:
                    fpath = Path(root) / file
                    if fpath.suffix.lower() not in SUPPORTED_CODE_EXTS:
                        continue
                    if current_file and fpath.resolve() == Path(current_file).resolve():
                        continue

                    try:
                        content = fpath.read_text(encoding="utf-8", errors="replace")
                        if pattern.search(content):
                            new_content, count = pattern.subn(new_name, content)
                            if count > 0:
                                fpath.write_text(new_content, encoding="utf-8")
                                modified_count += 1
                                occurrence_count += count

                                if module_name:
                                    main_utils.insert_import_if_needed(
                                        fpath, module_name, new_name
                                    )
                    except Exception as e:
                        print(f"Failed to swap in file {fpath}: {e}")

        msg = f"Project swap complete: replaced '{old_name}' with '{new_name}' in {modified_count} files ({occurrence_count} occurrences)."
        self.append(f"\n[Refactor] {msg}\n")
        QMessageBox.information(self, "Swap Complete", msg)

    def ask_about_file_with_llm(self):
        path = getattr(self, "current_file_path", "")
        if not path:
            QMessageBox.information(self, "No file", "Open a file first.")
            return
        question = self.editor_prompt.text().strip()
        if not question:
            QMessageBox.information(
                self, "No question", "Type a question about the current file first."
            )
            return
        local_context, _ = local_answer_about_file(
            path, question, self.code_editor.toPlainText(), query_llm=False
        )
        prompt = self.prompt_router.editor_llm_question(question, local_context)
        self.workspace_tabs.setCurrentIndex(0)
        self.send_raw(prompt, "Editor LLM Question")

    def ask_about_selection(self):
        path = getattr(self, "current_file_path", "")
        if not path:
            QMessageBox.information(self, "No file", "Open a file first.")
            return
        question = (
                self.editor_prompt.text().strip()
                or "Explain this selected code and suggest improvements."
        )
        cursor = self.code_editor.textCursor()
        selected = cursor.selectedText().replace("\u2029", "\n").strip()
        if not selected:
            QMessageBox.information(
                self,
                "No selection",
                "Select code in the editor first, or use Ask About File.",
            )
            return
        if len(selected) > 8000:
            selected = selected[:8000] + "\n\n...[selection truncated]..."
        self.last_editor_assist_payload = {
            "title": f"Ask Selection: {Path(path).name}",
            "source": "Ask Selection",
            "content": f"Question:\n{question}\n\nSelected code:\n{selected}",
        }
        if hasattr(self, "add_editor_answer_workflow_btn"):
            self.add_editor_answer_workflow_btn.setEnabled(True)
        prompt = self.prompt_router.editor_selection_question(path, question, selected)
        self.workspace_tabs.setCurrentIndex(0)
        self.send_raw(prompt, "Editor Selection Question")

    def ask_for_edit_plan(self):
        path = getattr(self, "current_file_path", "")
        if not path:
            QMessageBox.information(self, "No file", "Open a file first.")
            return
        request = self.editor_prompt.text().strip()
        if not request:
            QMessageBox.information(self, "No request", "Type the edit you want first.")
            return
        prompt = self.prompt_router.editor_edit_plan(path, request)
        self.workspace_tabs.setCurrentIndex(0)
        self.send_raw(prompt, "Editor Edit Plan")

    def load_project_tree_lazy(self):
        if not hasattr(self, "project_tree"):
            return

        workers = getattr(self, "_project_tree_folder_workers", {})
        for worker in list(workers.values()):
            try:
                worker.requestInterruption()
            except Exception:
                pass
        self._project_tree_folder_workers = {}

        load_lazy_roots(self.project_tree, self.project_roots(), self.style())
        self.status.setText("Project loaded")
        self.update_project_header(check_vcs=False)
        # Prime only the visible root level after the tree has painted.  The
        # roots remain collapsed, but their first-level entries are ready when
        # the user clicks the disclosure arrow.  Deeper folders stay lazy.
        QTimer.singleShot(40, self._prefetch_project_tree_roots)

    def _prefetch_project_tree_roots(self):
        tree = getattr(self, "project_tree", None)
        if tree is None:
            return
        for index in range(min(4, tree.topLevelItemCount())):
            item = tree.topLevelItem(index)
            if item is None or item.data(0, Qt.UserRole + 1) != "unloaded":
                continue
            self.on_project_tree_expanded(item)

    def update_project_header(self, *, check_vcs: bool = True):
        active = self.settings.get("active_project", "")
        display = active or "No active project"
        if hasattr(self, "project_root_label"):
            self.project_root_label.setText(display)
            self.project_root_label.setToolTip(f"Tools Project\n{display}")
        if hasattr(self, "project_directories_label"):
            try:
                directories = self.service.resolved_project_directories()
                game_name = directories.game_project.name or str(directories.game_project)
                art_name = directories.art_source.name or str(directories.art_source)
                self.project_directories_label.setText(f"Game: {game_name}  |  Art: {art_name}")
                self.project_directories_label.setToolTip(
                    f"Game Project\n{directories.game_project}\n\nArt Source\n{directories.art_source}"
                )
            except Exception:
                self.project_directories_label.setText("Game and Art paths unavailable")
        if hasattr(self, "project_scope_label"):
            roots = self.project_roots()
            secondary_count = len(
                [value for value in self.settings.get("extra_dirs", []) if str(value).strip()]
            )
            folder_word = "folder" if len(roots) == 1 else "folders"
            self.project_scope_label.setText(
                f"{len(roots)} indexed {folder_word} • {secondary_count} added • tools/ included"
            )
            self.project_scope_label.setToolTip(
                "Project search and AI context use these folders:\n\n" + "\n".join(roots)
            )
        if not check_vcs or getattr(self, "_startup_defer_expensive_status", False):
            self.set_card("vcs", "unknown", "Checking later")
            return
        self.update_vcs_status_card()

    def refresh_recent_projects(self):
        if not hasattr(self, "recent_project_box"):
            return

        active = self.settings.get("active_project", "")
        self.recent_project_box.blockSignals(True)
        self.recent_project_box.clear()
        recents = self.service.recent_projects()
        if recents:
            for path in recents:
                self.recent_project_box.addItem(Path(path).name or path, path)
        else:
            self.recent_project_box.addItem("No recent projects", "")
        idx = self.recent_project_box.findData(active)
        if idx >= 0:
            self.recent_project_box.setCurrentIndex(idx)
        self.recent_project_box.blockSignals(False)

    def reload_active_tab_if_needed(self):
        path = self.current_file_path
        if path and path in self.open_editors:
            editor = self.open_editors[path]
            ok, content = self.service.read_file(path)
            if ok:
                cursor = editor.textCursor()
                pos = cursor.position()
                editor.setPlainText(content)
                editor.document().setModified(False)
                editor._loaded_disk_digest = hashlib.sha256(
                    content.encode("utf-8")
                ).hexdigest()
                cursor.setPosition(min(pos, len(content)))
                editor.setTextCursor(cursor)

    def show_project_tree_context_menu(self, pos):
        item = self.project_tree.itemAt(pos)
        path_str = item.text(1) if item else ""
        target_path = path_str or self.settings.get("active_project", "")
        if not target_path:
            return

        menu = QMenu(self)
        self._project_tree_context_menu = menu
        loading_act = menu.addAction("Checking VCS...")
        loading_act.setEnabled(False)

        def hydrate_vcs_actions():
            started = time.perf_counter()
            menu.clear()
            vcs = self.service.version_control_for_path(target_path)
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            if elapsed_ms > 80 and hasattr(self, "record_ui_diagnostic_event"):
                self.record_ui_diagnostic_event(
                    "menu_hydrate",
                    {"menu": "project_tree", "section": "vcs_detect", "duration_ms": elapsed_ms},
                )
            if not vcs:
                info_act = menu.addAction("VCS: None detected")
                info_act.setEnabled(False)
                return

            if vcs.kind == "git":
                state = vcs.checkout_state(Path(target_path))
                state_act = menu.addAction(state.get("label") or "Git status unknown")
                state_act.setEnabled(False)
                status_act = menu.addAction("Show Git Status")
                sync_act = menu.addAction("Git Pull (Sync)")
                create_cl_act = menu.addAction("Create Changelist from Updated Files...")
                view_cls_act = menu.addAction("View Current Changelists...")
                open_remote_act = menu.addAction("Open Git Remote (GitHub)")
                desktop_act = menu.addAction("Open in GitHub Desktop")
                revert_act = (
                    menu.addAction("Discard Git Changes in File")
                    if (item and item.data(0, Qt.UserRole) == "file")
                    else None
                )
                status_act.triggered.connect(lambda: self.run_vcs_command_dialog(vcs.status, Path(target_path), "Git Status"))
                sync_act.triggered.connect(lambda: self.run_vcs_command_async(vcs.sync, Path(target_path), "Git Pull"))
                create_cl_act.triggered.connect(self.create_vcs_changelist_dialog)
                view_cls_act.triggered.connect(self.show_vcs_changelists_dialog)

                def open_remote():
                    url = vcs.get_remote_url(Path(target_path))
                    if url:
                        import webbrowser
                        webbrowser.open(url)
                        self.append(f"\n[Git] Opened remote: {url}\n")
                    else:
                        QMessageBox.warning(self, "No Remote URL", "Could not retrieve git remote URL.")

                def open_desktop():
                    from tech_connector.services.version_control_service import launch_github_desktop
                    ok = launch_github_desktop(Path(target_path))
                    if ok:
                        self.append(f"\n[Git] Opened repository in GitHub Desktop client.\n")
                    else:
                        QMessageBox.warning(self, "Failed to Open", "Could not open repository in GitHub Desktop/git-gui.")

                open_remote_act.triggered.connect(open_remote)
                desktop_act.triggered.connect(open_desktop)
                if revert_act:
                    def revert_file():
                        reply = QMessageBox.question(
                            self,
                            "Revert file?",
                            f"Are you sure you want to revert changes to:\n\n{item.text(0)}?",
                            QMessageBox.Yes | QMessageBox.No,
                        )
                        if reply == QMessageBox.Yes:
                            self.run_vcs_command_async(vcs.revert_file, Path(path_str), "Git Revert")
                    revert_act.triggered.connect(revert_file)
                return

            if vcs.kind == "perforce":
                state = vcs.checkout_state(Path(target_path))
                state_act = menu.addAction(state.get("label") or "P4 status unknown")
                state_act.setEnabled(False)
                edit_act = (
                    menu.addAction("P4 Edit / Check Out File")
                    if (item and item.data(0, Qt.UserRole) == "file")
                    else None
                )
                revert_act = (
                    menu.addAction("P4 Revert Opened File")
                    if (item and item.data(0, Qt.UserRole) == "file")
                    else None
                )
                sync_act = menu.addAction("P4 Sync")
                status_act = menu.addAction("P4 Opened Files")
                create_cl_act = menu.addAction("Create Changelist from Updated Files...")
                view_cls_act = menu.addAction("View Current Changelists...")
                info_act = menu.addAction("P4 Checkout Detail")
                p4v_act = menu.addAction("Open in P4V")
                if edit_act:
                    edit_act.triggered.connect(lambda: self.run_vcs_command_async(vcs.checkout_file, Path(path_str), "P4 Edit"))
                if revert_act:
                    def revert_p4_file():
                        reply = QMessageBox.question(
                            self,
                            "Revert file?",
                            f"Are you sure you want to revert changes to:\n\n{item.text(0)}?",
                            QMessageBox.Yes | QMessageBox.No,
                        )
                        if reply == QMessageBox.Yes:
                            self.run_vcs_command_async(vcs.revert_file, Path(path_str), "P4 Revert")
                    revert_act.triggered.connect(revert_p4_file)
                sync_act.triggered.connect(lambda: self.run_vcs_command_async(vcs.sync, Path(target_path), "P4 Sync"))
                status_act.triggered.connect(lambda: self.run_vcs_command_dialog(vcs.status, Path(target_path), "P4 Opened Files"))
                create_cl_act.triggered.connect(self.create_vcs_changelist_dialog)
                view_cls_act.triggered.connect(self.show_vcs_changelists_dialog)
                info_act.triggered.connect(
                    lambda: self.run_vcs_command_dialog(
                        lambda _p: "\n".join(
                            part for part in [
                                state.get("label") or "",
                                state.get("detail") or "",
                                state.get("raw") or "",
                            ]
                            if part
                        ) or "No Perforce checkout detail available.",
                        Path(target_path),
                        "P4 Checkout Detail",
                    )
                )

                def open_p4v():
                    from tech_connector.services.version_control_service import launch_p4v
                    ok = launch_p4v(Path(target_path))
                    if ok:
                        self.append(f"\n[Perforce] Opened client in P4V.\n")
                    else:
                        QMessageBox.warning(
                            self,
                            "Failed to Open",
                            "Could not open client in P4V. Make sure P4V is installed in C:\\Program Files\\Perforce\\p4v.exe.",
                        )

                p4v_act.triggered.connect(open_p4v)

        QTimer.singleShot(0, hydrate_vcs_actions)
        menu.popup(self.project_tree.mapToGlobal(pos))
        return

    def toggle_auto_checkout(self, checked):
        self.settings["auto_checkout_on_change"] = checked
        self.service.save_settings()
        self.append(f"\n[Settings] Auto Checkout on Change set to: {checked}\n")

    def load_project(self):
        start = self.settings.get("active_project") or str(Path.cwd())
        path = QFileDialog.getExistingDirectory(self, "Load Project", start)
        if not path:
            return
        if not self.authorize_project_path(path):
            return
        active = self.service.set_active_project(path)
        self.settings = self.service.settings
        self.update_project_header()
        self.refresh_recent_projects()
        self.load_project_tree_lazy()
        self.start_async_symbol_indexing()
        QTimer.singleShot(50, self.build_index)
        self.append(f"\n[Project] Loaded: {active}\n")

    def add_project_folder(self):
        start = self.settings.get("active_project") or str(Path.cwd())
        path = QFileDialog.getExistingDirectory(self, "Add Project Folder", start)
        if not path:
            return
        if not self.authorize_project_path(path):
            return
        normalized = self.service.add_project_folder(path)
        self.settings = self.service.settings
        self.update_project_header(check_vcs=False)
        self.load_project_tree_lazy()
        self.start_async_symbol_indexing()
        QTimer.singleShot(50, self.build_index)
        self.append(f"\n[Project] Added folder: {normalized}\n")

    def remove_project_folder(self):
        extras = [str(value) for value in self.settings.get("extra_dirs", []) if str(value).strip()]
        if not extras:
            QMessageBox.information(
                self,
                "No Added Folders",
                "There are no secondary folders to remove. The primary project and Tech Connector folder stay included.",
            )
            return
        labels = [f"{Path(path).name or path} — {path}" for path in extras]
        label, accepted = QInputDialog.getItem(
            self,
            "Remove Project Folder",
            "Remove from project search and AI context (files stay on disk):",
            labels,
            0,
            False,
        )
        if not accepted:
            return
        selected = extras[labels.index(label)]
        if self.service.remove_project_folder(selected):
            self.settings = self.service.settings
            self.update_project_header(check_vcs=False)
            self.load_project_tree_lazy()
            self.start_async_symbol_indexing()
            QTimer.singleShot(50, self.build_index)
            self.append(f"\n[Project] Removed folder from scope: {selected}\n")

    def load_recent_project(self, *_args):
        if not hasattr(self, "recent_project_box"):
            return
        path = self.recent_project_box.currentData()
        if not path:
            return
        if not self.authorize_project_path(path):
            return
        active = self.service.set_active_project(path)
        self.settings = self.service.settings
        self.update_project_header()
        self.refresh_recent_projects()
        self.load_project_tree_lazy()
        self.start_async_symbol_indexing()
        QTimer.singleShot(50, self.build_index)
        self.append(f"\n[Project] Loaded recent: {active}\n")

    def on_project_tree_expanded(self, item):
        """Stream folder entries progressively while keeping Qt responsive."""
        path = item.text(1)
        state = item.data(0, Qt.UserRole + 1)
        if not path or state in {"loaded", "loading"}:
            return

        item.setData(0, Qt.UserRole + 1, "loading")
        item.takeChildren()
        item.addChild(QTreeWidgetItem(["Loading...", ""]))

        workers = getattr(self, "_project_tree_folder_workers", None)
        if workers is None:
            workers = {}
            self._project_tree_folder_workers = workers

        existing = workers.get(path)
        if existing is not None and existing.isRunning():
            return

        worker = ProjectFolderLoadWorker(path, self, batch_size=20)
        workers[path] = worker
        first_batch = {"received": False}

        def release_worker():
            current = workers.get(path)
            if current is worker:
                workers.pop(path, None)
            worker.deleteLater()

        def apply_batch(loaded_path, entries, total_seen):
            if item.treeWidget() is None or item.text(1) != loaded_path:
                return

            tree = item.treeWidget()
            tree.setUpdatesEnabled(False)
            try:
                if not first_batch["received"]:
                    item.takeChildren()
                    first_batch["received"] = True
                append_folder_entries(item, entries, self.style())
                item.setData(0, Qt.UserRole + 1, "loading")
            finally:
                tree.setUpdatesEnabled(True)
                if item.isExpanded():
                    tree.viewport().update()

            try:
                self.status.setText(
                    f"Loading {Path(loaded_path).name}: {int(total_seen)} items..."
                )
            except Exception:
                pass

        def finish_loading(loaded_path, total):
            if item.treeWidget() is not None and item.text(1) == loaded_path:
                if not first_batch["received"]:
                    item.takeChildren()
                item.setData(0, Qt.UserRole + 1, "loaded")
                if item.isExpanded():
                    item.treeWidget().viewport().update()
                try:
                    self.status.setText(
                        f"Loaded {Path(loaded_path).name}: {int(total)} items"
                    )
                except Exception:
                    pass
            release_worker()

        def apply_error(failed_path, message):
            if item.treeWidget() is not None and item.text(1) == failed_path:
                item.takeChildren()
                item.addChild(
                    QTreeWidgetItem([
                        f"[error: {message or 'could not read folder'}]",
                        failed_path,
                    ])
                )
                item.setData(0, Qt.UserRole + 1, "failed")
            release_worker()

        worker.batch_ready.connect(apply_batch)
        worker.completed.connect(finish_loading)
        worker.failed.connect(apply_error)
        worker.start()

    def schedule_project_tree_filter(self):
        timer = getattr(self, "project_filter_timer", None)
        if timer is not None:
            try:
                timer.start()
                return
            except Exception:
                pass
        try:
            self.filter_project_tree(self.project_filter.text())
        except Exception:
            pass

    def filter_project_tree(self, text):
        cleaned = text.strip().strip('"').strip("'")
        if not cleaned:
            filter_tree_items(self.project_tree, "")
            return

        is_path = False
        try:
            p = Path(cleaned)
            if ("/" in cleaned or "\\" in cleaned) or p.is_absolute() or p.exists():
                is_path = True
        except Exception:
            pass

        if is_path:
            success = self.select_path_in_tree(cleaned)
            if success:
                filter_tree_items(self.project_tree, "")
                # Clear the search box to keep the layout clean after navigating
                self.project_filter.blockSignals(True)
                self.project_filter.clear()
                self.project_filter.blockSignals(False)
            else:
                filter_tree_items(self.project_tree, cleaned)
        else:
            filter_tree_items(self.project_tree, cleaned)

    def toggle_project_panel(self):
        if not hasattr(self, "left_panel") or not hasattr(self, "main_splitter"):
            return
        if self.left_panel.isVisible():
            sizes = self.main_splitter.sizes()
            if sizes and sizes[0] > 40:
                self._last_project_panel_width = sizes[0]
            self.left_panel.setVisible(False)
            self.toggle_project_btn.setText("Show")
            if hasattr(self, "project_restore_btn"):
                self.project_restore_btn.setVisible(True)
        else:
            self.left_panel.setVisible(True)
            width = getattr(self, "_last_project_panel_width", 360)
            sizes = self.main_splitter.sizes()
            total = sum(sizes) if sizes else 1500
            self.main_splitter.setSizes([width, max(700, total - width)])
            self.toggle_project_btn.setText("Hide")
            if hasattr(self, "project_restore_btn"):
                self.project_restore_btn.setVisible(False)

    def set_bottom_controls_visible(
        self, visible: bool, *, persist: bool = True
    ) -> None:
        """Show or hide Chat and System Status as one recoverable workspace panel."""
        panel = getattr(self, "bottom_controls_widget", None)
        if panel is None:
            return
        shown = bool(visible)
        panel.setVisible(shown)
        restore = getattr(self, "bottom_controls_restore_btn", None)
        if restore is not None:
            restore.setVisible(not shown)
        restore_row = getattr(self, "bottom_controls_restore_widget", None)
        if restore_row is not None:
            restore_row.setVisible(not shown)
        button = getattr(self, "toggle_bottom_controls_btn", None)
        if button is not None:
            button.setText("Hide" if shown else "Show")
        settings = getattr(self, "settings", None)
        if isinstance(settings, dict):
            settings["show_bottom_controls"] = shown
        if persist:
            schedule_save = getattr(self, "schedule_window_state_save", None)
            if callable(schedule_save):
                schedule_save()

    def toggle_bottom_controls_panel(self) -> None:
        panel = getattr(self, "bottom_controls_widget", None)
        if panel is not None:
            self.set_bottom_controls_visible(not panel.isVisible())

    def expand_project_panel(self):
        if not hasattr(self, "main_splitter"):
            return
        self.left_panel.setVisible(True)
        self.toggle_project_btn.setText("Hide")
        if hasattr(self, "project_restore_btn"):
            self.project_restore_btn.setVisible(False)
        total = sum(self.main_splitter.sizes()) or 1500
        self.main_splitter.setSizes([520, max(700, total - 520)])

    def collapse_project_panel(self):
        if not hasattr(self, "main_splitter"):
            return
        self.left_panel.setVisible(True)
        self.toggle_project_btn.setText("Hide")
        if hasattr(self, "project_restore_btn"):
            self.project_restore_btn.setVisible(False)
        total = sum(self.main_splitter.sizes()) or 1500
        self.main_splitter.setSizes([260, max(900, total - 260)])

    def refresh_project_tree_fast(self):
        self.load_project_tree_lazy()
        roots = ", ".join(self.project_roots())
        self.append(f"\n[Project Tree] Updated: {roots}\n")
        if hasattr(self, "refresh_workflows_list"):
            self.refresh_workflows_list()

    def select_path_in_tree(self, path_str):
        if not path_str or not hasattr(self, "project_tree"):
            return False

        try:
            target_path = Path(path_str).resolve()
        except Exception:
            return False

        # Find the root that is a prefix of target_path
        best_root_item = None
        best_root_len = -1

        for i in range(self.project_tree.topLevelItemCount()):
            item = self.project_tree.topLevelItem(i)
            root_path_str = item.text(1)
            if not root_path_str:
                continue
            try:
                root_path = Path(root_path_str).resolve()
                if target_path == root_path or root_path in target_path.parents:
                    root_len = len(root_path.parts)
                    if root_len > best_root_len:
                        best_root_len = root_len
                        best_root_item = item
            except Exception:
                pass

        if not best_root_item:
            return False

        current_item = best_root_item
        # Expand current item to ensure it is populated
        if current_item.data(0, Qt.UserRole + 1) != "loaded":
            self.on_project_tree_expanded(current_item)
        current_item.setExpanded(True)

        # Get components of target path relative to the root
        try:
            root_path = Path(current_item.text(1)).resolve()
            relative_parts = target_path.relative_to(root_path).parts
        except Exception:
            return False

        accumulated_path = root_path
        for part in relative_parts:
            accumulated_path = accumulated_path / part
            found_child = None
            for i in range(current_item.childCount()):
                child = current_item.child(i)
                child_path_str = child.text(1)
                if not child_path_str:
                    continue
                try:
                    if Path(child_path_str).resolve() == accumulated_path:
                        found_child = child
                        break
                except Exception:
                    pass

            if found_child:
                current_item = found_child
                if current_item.data(0, Qt.UserRole + 1) != "loaded":
                    self.on_project_tree_expanded(current_item)
                current_item.setExpanded(True)
            else:
                break

        # Select and scroll to the final item we reached
        self.project_tree.setCurrentItem(current_item)
        self.project_tree.scrollToItem(current_item)
        return True

    def on_project_tree_selection_changed(self, current, previous):
        if current and hasattr(self, "project_path_edit"):
            path = current.text(1)
            if path:
                self.project_path_edit.blockSignals(True)
                self.project_path_edit.setText(path)
                self.project_path_edit.blockSignals(False)

    def on_project_path_submitted(self):
        if not hasattr(self, "project_path_edit"):
            return
        path_str = self.project_path_edit.text().strip()
        if path_str:
            self.select_path_in_tree(path_str)

    def open_tree_file(self, item, column=0):
        path = item.text(1)
        if not path:
            return
        p = Path(path)
        if p.is_file() and is_supported_code_file(p):
            self.open_code_file(str(p))

    def open_code_file(self, path, *, restore: bool = False):
        path = str(Path(path).resolve())
        if path in self.open_editors:
            editor = self.open_editors[path]
            if not editor.document().isModified():
                ok, disk_content = self.service.read_file(path)
                if ok:
                    disk_digest = hashlib.sha256(
                        disk_content.encode("utf-8")
                    ).hexdigest()
                    if disk_digest != getattr(editor, "_loaded_disk_digest", ""):
                        cursor_position = editor.textCursor().position()
                        editor.setPlainText(disk_content)
                        editor.document().setModified(False)
                        editor._loaded_disk_digest = disk_digest
                        cursor = editor.textCursor()
                        cursor.setPosition(min(cursor_position, len(disk_content)))
                        editor.setTextCursor(cursor)
            idx = self.editor_tabs.indexOf(editor)
            if idx != -1:
                self.editor_tabs.setCurrentIndex(idx)
                self.current_file_path = path
                self.file_path_label.setText(path)
                self.schedule_editor_syntax_status()
                if not restore:
                    self.select_path_in_tree(path)
                    self.refresh_editor_structure()
                    self.remember_recent_file(path)
                return

        ok, content = self.service.read_file(path)
        if not ok:
            QMessageBox.critical(self, "Open failed", content)
            return

        editor = CodeEditor()
        editor.setFont(QFont("Consolas", 10))
        editor.setPlainText(content)
        editor.document().setModified(False)
        editor._loaded_disk_digest = hashlib.sha256(
            content.encode("utf-8")
        ).hexdigest()
        editor.cursorPositionChanged.connect(self.schedule_cursor_status_update)
        editor.textChanged.connect(self.schedule_editor_syntax_status)
        editor.file_path = path
        self._install_editor_prompt_context_menu(editor)

        self.open_editors[path] = editor
        title = Path(path).name
        idx = self.editor_tabs.addTab(editor, title)
        self.editor_tabs.setTabToolTip(idx, path)
        self.editor_tabs.setCurrentIndex(idx)

        self.current_file_path = path
        self.file_path_label.setText(path)
        self.schedule_editor_syntax_status()
        if not restore:
            self.append(f"\n[Opened file: {path}]\n")
            self.save_editor_state()
            self.select_path_in_tree(path)
            self.refresh_editor_structure()
            self.remember_recent_file(path)

    def save_code_file(self):
        path = getattr(self, "current_file_path", "")
        if not path:
            QMessageBox.information(self, "No file", "No file is currently open.")
            return
        # Get active editor for this path
        editor = self.open_editors.get(path, self.code_editor)
        editor_content = editor.toPlainText()
        try:
            disk_content = Path(path).read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            disk_content = ""
        loaded_digest = getattr(editor, "_loaded_disk_digest", "")
        disk_digest = hashlib.sha256(disk_content.encode("utf-8")).hexdigest()
        if (
            loaded_digest
            and disk_digest != loaded_digest
            and disk_content != editor_content
        ):
            QMessageBox.warning(
                self,
                "File changed on disk",
                "This file was updated outside the editor. Reopen it before "
                "saving so those changes are not overwritten.",
            )
            return
        try:
            if not self.write_text_with_vcs(path, editor_content, "save it"):
                return
            msg = path
        except Exception as exc:
            QMessageBox.critical(self, "Save failed", str(exc))
            return
        editor.document().setModified(False)
        editor._loaded_disk_digest = hashlib.sha256(
            editor_content.encode("utf-8")
        ).hexdigest()
        self.schedule_editor_syntax_status()
        self.start_async_symbol_indexing()
        self.append(f"\n[Saved file: {msg}]\n")

    def _capture_editor_action_target(self, editor=None, path: str = "") -> dict:
        from tech_connector.services.editor_action_context_service import (
            capture_editor_action_context,
        )

        return capture_editor_action_context(self, editor=editor, path=path)

    def _resolve_editor_action_target(self, target_context=None):
        from tech_connector.services.editor_action_context_service import (
            resolve_bound_editor,
        )

        target = (
            dict(target_context)
            if isinstance(target_context, dict)
            else self._capture_editor_action_target()
        )
        if not target:
            QMessageBox.information(self, "No file", "Open a code file before running this action.")
            return None, ""
        editor, error = resolve_bound_editor(self, target, require_unchanged=True)
        if editor is None:
            self.append(f"\n[Editor Action Blocked] {error}\n")
            return None, str(target.get("path") or "")
        return editor, str(target.get("path") or "")

    def execute_existing_editor_action(self, action: str, target_context=None) -> bool:
        """Shared dispatcher used by toolbar shortcuts and natural-language prompts."""
        handlers = {
            "analyze": self.analyze_current_editor_file,
            "format": self.reformat_current_editor_file,
            "reformat": self.reformat_current_editor_file,
            "fix_issues": self.fix_current_editor_quality_issues,
            "fix_quality": self.fix_current_editor_quality_issues,
            "comment": self.comment_selection_python_style,
        }
        handler = handlers.get(str(action or "").strip().lower())
        if handler is None:
            return False
        return bool(handler(target_context))

    def debug_current_editor_context(self, target_context=None) -> bool:
        """Send a grounded debugging request for the captured editor target."""

        context = (
            dict(target_context)
            if isinstance(target_context, dict)
            else self._capture_editor_action_target()
        )
        if not context:
            QMessageBox.information(self, "No file", "Open a code file before debugging.")
            return False
        if not hasattr(self, "input"):
            return False
        context["explicitly_attached"] = True
        self._pending_editor_prompt_context = context
        selected = str(context.get("selection_text") or "").strip()
        if selected:
            request = (
                "Debug this highlighted code. Diagnose the root cause, inspect relevant "
                "callers and diagnostics, and propose the smallest safe fix. Show the diff "
                "and validation before applying changes."
            )
            scope = "highlighted code"
        else:
            request = (
                "Debug this file. Diagnose the root cause, inspect relevant dependencies, "
                "callers, diagnostics, and runtime output, then propose the smallest safe "
                "fix. Show the diff and validation before applying changes."
            )
            scope = Path(str(context.get("path") or "")).name or "current file"
        self.input.setText(request)
        updater = getattr(self, "update_unified_prompt_context_label", None)
        if callable(updater):
            updater()
        self.set_live_process(f"Debug context attached: {scope}")
        sender = getattr(self, "send_message", None)
        if callable(sender):
            sender()
        else:
            self.input.setFocus()
        return True

    def _install_editor_prompt_context_menu(self, editor) -> None:
        if editor is None or getattr(editor, "_tech_connector_prompt_menu", False):
            return
        editor._tech_connector_prompt_menu = True
        editor.setContextMenuPolicy(Qt.CustomContextMenu)
        editor.customContextMenuRequested.connect(
            lambda position, target=editor: self._show_editor_prompt_context_menu(target, position)
        )

    def _show_editor_prompt_context_menu(self, editor, position) -> None:
        menu = editor.createStandardContextMenu()
        menu.addSeparator()
        ask_action = menu.addAction("Ask Tech Connector")
        ask_action.triggered.connect(
            lambda checked=False, target=editor: self._attach_editor_selection_to_prompt(target)
        )
        menu.exec(editor.mapToGlobal(position))

    def _attach_editor_selection_to_prompt(self, editor) -> None:
        path = str(getattr(editor, "file_path", "") or "")
        context = self._capture_editor_action_target(editor, path)
        if not context:
            return
        context["explicitly_attached"] = True
        self._pending_editor_prompt_context = context
        selection = str(context.get("selection_text") or "").strip()
        target = Path(path).name if path else "current editor"
        detail = f"{target}, lines {context.get('selection_start_line')}-{context.get('selection_end_line')}" if selection else target
        if hasattr(self, "input"):
            self.input.setPlaceholderText(f"Ask Tech Connector about {detail}")
            self.input.setFocus()
        updater = getattr(self, "update_unified_prompt_context_label", None)
        if not callable(updater):
            updater = getattr(self, "update_prompt_context_label", None)
        if callable(updater):
            updater()
        self.set_live_process(f"Attached editor context: {detail}")

    def analyze_current_editor_file(self, target_context=None) -> bool:
        editor, path = self._resolve_editor_action_target(
            target_context if isinstance(target_context, dict) else None
        )
        if editor is None:
            return False
        if not path:
            QMessageBox.information(self, "No file", "Open a Python file before running analysis.")
            return False
        if Path(path).suffix.lower() in {".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx"}:
            if path != str(getattr(self, "current_file_path", "") or ""):
                self.append("\n[Editor Action Blocked] Native analysis target is no longer the active file.\n")
                return False
            return self.build_current_native_project("analyze")
        if not str(path).lower().endswith(".py"):
            QMessageBox.information(self, "Unsupported file", "Analysis supports Python and CMake-based C/C++ projects.")
            return False
        diagnostics = python_quality_diagnostics(editor.toPlainText(), path)
        self.update_editor_problems(diagnostics)
        problems = getattr(self, "editor_problems_list", None)
        count = problems.count() if problems is not None else 0
        if hasattr(self, "append"):
            self.append(f"\n[Editor Analysis] {Path(path).name}: {count} problem(s).\n")
        return True

    def build_current_native_project(self, action: str = "build") -> bool:
        path = getattr(self, "current_file_path", "")
        if not path:
            QMessageBox.information(self, "No file", "Open a file inside a CMake project before building.")
            return False
        active = getattr(self, "_native_build_worker", None)
        if active is not None and active.isRunning():
            QMessageBox.information(self, "Build active", "A native project build is already running.")
            return False
        configuration = self.editor_build_configuration.currentText()
        try:
            plan = create_native_build_plan(path, configuration, action)
        except ValueError as exc:
            QMessageBox.information(self, "C++ Build", str(exc))
            return False
        self.editor_build_btn.setEnabled(False)
        self.editor_build_btn.setText("Building...")
        self.editor_problems_toggle.setChecked(True)
        self.editor_problems_list.clear()
        self.engine_console_output.clear()
        self.engine_console_output.appendPlainText(
            f"CMake {plan.action.replace('_', ' ').title()} {plan.configuration}: {plan.project_root}\n"
        )
        worker = NativeProjectBuildWorker(plan, self)
        worker.output_ready.connect(self.engine_console_output.appendPlainText)
        worker.completed.connect(self._native_build_completed)
        worker.failed.connect(self._native_build_failed)
        worker.finished.connect(worker.deleteLater)
        self._native_build_worker = worker
        self._last_native_build_root = plan.project_root
        worker.start()
        return True

    def _native_build_completed(self, receipt) -> None:
        self.editor_build_btn.setEnabled(True)
        self.editor_build_btn.setText("Build")
        self.update_editor_problems(receipt.diagnostics)
        state = "cancelled" if receipt.cancelled else ("succeeded" if receipt.ok else "failed")
        self.engine_console_output.appendPlainText(
            f"\nBuild {state} in {receipt.elapsed_seconds:.2f}s; "
            f"{len(receipt.diagnostics)} diagnostic(s)."
        )
        self._maybe_auto_expand_engine_console(
            has_output=True,
            is_error=not receipt.ok,
        )
        self._native_build_worker = None

    def _native_build_failed(self, message: str) -> None:
        self.editor_build_btn.setEnabled(True)
        self.editor_build_btn.setText("Build")
        self.engine_console_output.appendPlainText(f"\nBuild could not start: {message}")
        self._maybe_auto_expand_engine_console(is_error=True)
        self._native_build_worker = None

    def open_output_source_location(self, path: str, line: int, column: int) -> bool:
        candidate = Path(path)
        if not candidate.is_absolute():
            worker = getattr(self, "_native_build_worker", None)
            root = getattr(getattr(worker, "plan", None), "project_root", "") or getattr(
                self, "_last_native_build_root", ""
            )
            candidate = Path(root or Path.cwd()) / candidate
        candidate = candidate.resolve()
        if not candidate.is_file():
            self.engine_console_output.appendPlainText(f"Source file was not found: {candidate}")
            return False
        self.open_code_file(str(candidate))
        editor = self.open_editors.get(str(candidate), self.code_editor)
        cursor = editor.document().findBlockByLineNumber(max(0, int(line) - 1))
        text_cursor = QTextCursor(cursor)
        text_cursor.movePosition(QTextCursor.Right, QTextCursor.MoveAnchor, max(0, int(column) - 1))
        editor.setTextCursor(text_cursor)
        editor.setFocus()
        return True

    def reformat_current_editor_file(self, target_context=None) -> bool:
        editor, path = self._resolve_editor_action_target(
            target_context if isinstance(target_context, dict) else None
        )
        if editor is None:
            return False
        if Path(path).suffix.lower() in {".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx"}:
            return self._apply_editor_quality_transform(
                editor,
                lambda text: reformat_native_source(text, path),
                "Reformat File",
            )
        if not str(path).lower().endswith(".py"):
            QMessageBox.information(self, "Unsupported file", "Reformat File supports Python and C/C++ files.")
            return False
        return self._apply_editor_quality_transform(
            editor,
            lambda text: reformat_python_source(text, path),
            "Reformat File",
        )

    def fix_current_editor_quality_issues(self, target_context=None) -> bool:
        editor, path = self._resolve_editor_action_target(
            target_context if isinstance(target_context, dict) else None
        )
        if editor is None:
            return False
        if not str(path).lower().endswith(".py"):
            QMessageBox.information(self, "Unsupported file", "Fix Issues is currently enabled for Python files.")
            return False
        return self._apply_editor_quality_transform(
            editor,
            lambda text: fix_python_quality_issues(text, path),
            "Fix Issues",
        )

    def _apply_editor_quality_transform(self, editor, transform, label: str) -> bool:
        if editor is None:
            return False
        before = editor.toPlainText()
        cursor = editor.textCursor()
        position = cursor.position()
        selection_start = cursor.selectionStart()
        selection_end = cursor.selectionEnd()
        has_selection = bool(cursor.hasSelection())
        transform_source = (
            str(cursor.selectedText() or "").replace("\u2029", "\n")
            if has_selection
            else before
        )
        try:
            transformed, messages = transform(transform_source)
        except Exception as exc:
            QMessageBox.warning(self, label, str(exc))
            return False
        if transformed == transform_source:
            if hasattr(self, "append"):
                self.append(f"\n[Editor {label}] No changes needed.\n")
            self.update_editor_syntax_status()
            return True
        edit_cursor = editor.textCursor()
        if has_selection:
            edit_cursor.setPosition(selection_start)
            edit_cursor.setPosition(selection_end, QTextCursor.KeepAnchor)
        else:
            edit_cursor.select(QTextCursor.Document)
        edit_cursor.beginEditBlock()
        edit_cursor.insertText(transformed)
        edit_cursor.endEditBlock()
        cursor = editor.textCursor()
        cursor.setPosition(min(position, len(editor.toPlainText())))
        editor.setTextCursor(cursor)
        editor.document().setModified(True)
        self.schedule_editor_syntax_status()
        if hasattr(self, "append"):
            detail = " ".join(str(message) for message in messages if message)
            scope = "selection" if has_selection else "current buffer"
            self.append(f"\n[Editor {label}] Updated {scope}. {detail}\n")
        return True

    def add_docstrings_to_current_file(self, request_text: str = "") -> bool:
        path = getattr(self, "current_file_path", "")
        if not path:
            self.append("\n[Docstrings] Open a Python file first, then ask again.\n")
            return True
        if not str(path).lower().endswith(".py"):
            self.append(f"\n[Docstrings] Current file is not a Python file: {path}\n")
            return True

        editor = self.open_editors.get(path, self.code_editor)
        before = editor.toPlainText()
        cursor = editor.textCursor()
        selection_start_line = None
        selection_end_line = None
        if cursor and cursor.hasSelection():
            selection_start_line = editor.document().findBlock(cursor.selectionStart()).blockNumber() + 1
            selection_end_line = editor.document().findBlock(cursor.selectionEnd()).blockNumber() + 1

        try:
            from tech_connector.services.docstring_service import add_missing_docstrings
            from tech_connector.services.chat_report_service import format_code_change_report

            result = add_missing_docstrings(
                before,
                selection_start_line=selection_start_line,
                selection_end_line=selection_end_line,
            )
            if result.error:
                self.append(f"\n[Docstrings] Could not add docstrings: {result.error}\n")
                return True
            if not result.changed:
                scope = "selected code" if selection_start_line and selection_end_line else "current file"
                self.append(f"\n[Docstrings] No missing function docstrings or params found in the {scope}.\n")
                return True

            from tech_connector.services.project_edit.publication import write_reviewed_file

            if not _editor_matches_review(self, editor, path, before):
                self.append("\n[Docstrings] Save your changes and request docstrings again.\n")
                return True
            if not self.prepare_vcs_for_write(path, "add missing docstrings"):
                return True
            if not _editor_matches_review(self, editor, path, before):
                self.append("\n[Docstrings] The file or buffer changed during checkout.\n")
                return True
            write_reviewed_file(Path(path), before, result.source)
            if Path(path).read_text(encoding="utf-8") != result.source:
                self.append("\n[Docstrings] File changed during publication. Check the saved version.\n")
                return True
            _finish_reviewed_editor_write(self, editor, path, before, result.source)
            self.schedule_editor_syntax_status()
            self.start_async_symbol_indexing()

            added = [item.name for item in result.added if not item.updated_existing]
            repaired = [item.name for item in result.added if item.updated_existing]
            documented_params = [
                f"{item.name}({', '.join(item.params)})"
                for item in result.added
                if item.params
            ]
            summary_bits = []
            if added:
                summary_bits.append(f"added docstrings to {len(added)} function(s)")
            if repaired:
                summary_bits.append(f"added missing params/returns to {len(repaired)} existing docstring(s)")
            summary = "; ".join(summary_bits) or "updated function docstrings"
            if request_text:
                summary += f" from chat request: {request_text[:120]}"

            report = format_code_change_report(
                [
                    {
                        "path": str(path),
                        "action": "modify",
                        "before": before,
                        "after": result.source,
                        "summary": summary,
                        "line": result.added[0].line if result.added else 1,
                    }
                ],
                title="Docstrings Added",
                validation=[
                    f"Added new docstrings: {', '.join(added) or 'none'}",
                    f"Repaired existing docstrings: {', '.join(repaired) or 'none'}",
                    "Documented argument contracts: " + (", ".join(documented_params) or "no arguments"),
                    "Each generated docstring includes a behavioral summary and an explicit return contract.",
                    "Existing docstrings were preserved unless params/return entries were missing.",
                ],
            )
            self.workspace_tabs.setCurrentIndex(0)
            self.append(f"\nASSISTANT [Docstrings]:\n{report}\n")
            return True
        except Exception as exc:
            self.append(f"\n[Docstrings Error] {exc}\n")
            return True

    def close_editor_tab_from_container(self, tabs, index):
        editor = tabs.widget(index)
        if isinstance(editor, CodeEditor):
            path = getattr(editor, "file_path", "")
            if editor.document().isModified():
                res = QMessageBox.question(
                    self,
                    "Save Changes",
                    f"File '{Path(path).name}' has unsaved changes. Save before closing?",
                    QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                )
                if res == QMessageBox.Yes:
                    tabs.setCurrentIndex(index)
                    self.on_editor_tab_activated_from_container("", editor, tabs)
                    self.save_code_file()
                elif res == QMessageBox.Cancel:
                    return

            tabs.removeTab(index)
            if path in self.open_editors:
                del self.open_editors[path]
            editor.deleteLater()

        if getattr(tabs, "detached_window", None) is not None:
            tabs.detached_window.close_if_empty()

        if self.editor_tabs.count() == 0 and not self.open_editors:
            self.current_file_path = ""
            self.file_path_label.setText("No file open")
            self.update_cursor_status()
            self.refresh_editor_structure()
        self.save_editor_state()

    def close_editor_tab(self, index):
        self.close_editor_tab_from_container(self.editor_tabs, index)

    def remember_recent_file(self, path: str) -> None:
        if not path:
            return
        recent = [item for item in self.settings.get("recent_files", []) if item and item != path]
        recent.insert(0, path)
        self.settings["recent_files"] = recent[:20]
        try:
            self.service.save_settings()
        except Exception:
            pass
        self.refresh_recent_files_dropdown()

    def refresh_recent_files_dropdown(self):
        combo = getattr(self, "recent_file_box", None)
        if combo is None:
            return
        current = combo.currentData()
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("Recent files...", "")
        for path in self.settings.get("recent_files", [])[:20]:
            if not path or not Path(path).exists():
                continue
            combo.addItem(Path(path).name, path)
            index = combo.count() - 1
            combo.setItemData(index, path, Qt.ToolTipRole)
        if current:
            idx = combo.findData(current)
            if idx >= 0:
                combo.setCurrentIndex(idx)
        combo.blockSignals(False)

    def open_recent_file_from_dropdown(self, index: int):
        combo = getattr(self, "recent_file_box", None)
        if combo is None:
            return
        path = combo.itemData(index)
        if path:
            self.open_code_file(str(path))

    def on_editor_tab_changed(self, index):
        """Compatibility entry point for callers that still provide an index."""
        editor = self.editor_tabs.widget(index)
        self.on_editor_tab_activated_from_container(
            self.editor_tabs.tabText(index), editor, self.editor_tabs
        )

    def on_editor_tab_activated_from_container(self, title, editor, container):
        if isinstance(editor, CodeEditor):
            self.current_file_path = getattr(editor, "file_path", "")
            self.file_path_label.setText(self.current_file_path)
            try:
                editor.setFocus()
            except Exception:
                pass
        else:
            self.current_file_path = ""
            self.file_path_label.setText("No file open")
        self.schedule_editor_syntax_status()
        tree = getattr(container, "_detached_structure_tree", None)
        if tree is not None:
            self.schedule_editor_structure_refresh_for_container(container, tree)
        else:
            self.schedule_editor_structure_refresh()
        self.schedule_editor_state_save()

    def save_editor_state(self):
        paths = list(self.open_editors.keys())
        self.settings["open_files"] = paths
        self.settings["active_file"] = self.current_file_path
        self.service.save_settings()
        self.refresh_recent_files_dropdown()

    def restore_editor_state(self):
        paths = self.settings.get("open_files", [])
        active = self.settings.get("active_file", "")
        # Temporarily block signals to avoid multiple writes during restoration
        self.editor_tabs.blockSignals(True)
        try:
            for path in paths:
                if Path(path).exists():
                    self.open_code_file(path, restore=True)
        finally:
            self.editor_tabs.blockSignals(False)

        if active and active in self.open_editors:
            editor = self.open_editors[active]
            idx = self.editor_tabs.indexOf(editor)
            if idx != -1:
                self.editor_tabs.setCurrentIndex(idx)
                self.current_file_path = active
                self.file_path_label.setText(active)
                self.update_cursor_status()
                self.schedule_editor_syntax_status()
                self.refresh_editor_structure()
        self.refresh_recent_files_dropdown()

    def find_in_project(self):
        query = self.project_search.text().strip()
        if not query:
            return
        self.search_results.clear()
        for line in find_in_project(self.project_roots(), query):
            self.search_results.addItem(line)

    def open_search_result(self, item):
        text = item.text()
        if "::" not in text:
            return
        path, rest = text.split("::", 1)
        self.open_code_file(path)
        try:
            line_no = int(rest.split(" ", 1)[0])
            cursor = self.code_editor.textCursor()
            cursor.movePosition(QTextCursor.Start)
            for _ in range(max(0, line_no - 1)):
                cursor.movePosition(QTextCursor.Down)
            self.code_editor.setTextCursor(cursor)
            self.code_editor.setFocus()
        except Exception:
            pass

    def run_symbol_search_from_ui(self):
        q = self.symbol_query.text().strip()
        domain = self.symbol_domain.currentText().strip() or "all"
        if not q:
            return
        self.send_raw(self.prompt_router.symbol_search(q, domain), "Symbol Search")

    def run_callers_search_from_ui(self):
        q = self.symbol_query.text().strip()
        domain = self.symbol_domain.currentText().strip() or "all"
        if not q:
            return
        self.send_raw(self.prompt_router.find_callers(q, domain), "Find Callers")

    def run_implementation_lookup_from_ui(self):
        q = self.symbol_query.text().strip()
        domain = self.symbol_domain.currentText().strip() or "all"
        if not q:
            return
        self.send_raw(
            self.prompt_router.read_implementation(q, domain), "Read Implementation"
        )

# Public compatibility exports live in a focused, independently testable service.
from .editor_assist_service import (
    EditorAssistWorker,
    answer_editor_code_request,
    answer_project_index_request,
    build_editor_code_request_prompt,
    build_project_request_prompt,
    detect_editor_intent,
    gather_project_index_context,
    query_project_index_model_text,
)
