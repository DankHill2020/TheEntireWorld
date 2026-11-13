"""Extracted MainWindow methods. Generated from the uploaded monolithic file."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Callable

from tech_connector.path_bootstrap import ensure_tools_root_on_path

ensure_tools_root_on_path(__file__)

import re
import time
import json

from PySide6.QtCore import QObject, Qt, QThread, QTimer, QUrl, Signal, QEvent, QPoint
from PySide6.QtGui import QTextCursor, QKeySequence, QShortcut

from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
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
    QVBoxLayout,
    QWidget,
    QHeaderView
)

from tech_connector.ui.chat_worker_dialogs import WorkflowOutputSelectorDialog
from tech_connector.ui.pipeline_node_view import ContextPatternDialog, pipeline_tool_query_rank



from .main_window_workflow_authoring_mixin import MainWindowWorkflowAuthoringMixin


def _add_builder_step_deferred(owner, symbol):
    """Bulk-add when supported, with compatibility for lightweight adapters."""
    import inspect

    add_step = owner.add_builder_step
    try:
        supports_deferred = "defer_updates" in inspect.signature(add_step).parameters
    except (TypeError, ValueError):
        supports_deferred = False
    if supports_deferred:
        return add_step(custom_sym=symbol, defer_updates=True)
    return add_step(custom_sym=symbol)


class PipelineBridgeRunWorker(QThread):
    """Execute one bridge call without blocking the Qt event loop."""

    progress = Signal(str)
    completed = Signal(bool, object)
    failed = Signal(str)

    def __init__(
        self,
        executor: Callable[..., tuple[bool, Any]],
        host: str,
        source: str,
        *,
        timeout_seconds: float = 120.0,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.executor = executor
        self.host = str(host)
        self.source = str(source)
        self.timeout_seconds = max(0.1, min(3600.0, float(timeout_seconds)))

    def run(self) -> None:
        try:
            self.progress.emit(f"Dispatching pipeline to {self.host}…")
            ok, raw = self.executor(
                self.host, self.source, timeout=self.timeout_seconds,
            )
            self.completed.emit(bool(ok), raw)
        except Exception as exc:
            self.failed.emit(str(exc))


def _discover_pipeline_manifests(roots, manifest_cache=None):
    """Read pipeline manifests without touching Qt widgets.

    The filesystem walk can take seconds on a large or cold project tree, so
    callers that originate from a tab activation must run this helper in a
    worker thread and only publish the completed snapshot on the UI thread.
    """

    manifest_cache = manifest_cache or {}
    refreshed_cache = {}
    discovered = []
    seen_roots: set[Path] = set()
    for root in roots:
        project_root = Path(root).expanduser().resolve()
        if project_root in seen_roots:
            continue
        seen_roots.add(project_root)
        workflows_dir = project_root / "workflows"
        if not workflows_dir.is_dir():
            continue
        for path in sorted(workflows_dir.rglob("*.workflow.json")):
            if not path.is_file():
                continue
            try:
                path_key = str(path)
                stat = path.stat()
                signature = (int(stat.st_mtime_ns), int(stat.st_size))
                cached = manifest_cache.get(path_key)
                if cached and cached[0] == signature:
                    data = cached[1]
                else:
                    data = json.loads(path.read_text(encoding="utf-8"))
                refreshed_cache[path_key] = (signature, data)
                discovered.append((path_key, path, data))
            except (OSError, UnicodeDecodeError, ValueError, TypeError):
                continue
    return refreshed_cache, discovered


class PipelineLibraryDiscoveryWorker(QThread):
    """Discover saved pipelines without delaying workspace tab paints."""

    completed = Signal(object, object)
    failed = Signal(str)

    def __init__(self, roots, manifest_cache=None, parent=None):
        super().__init__(parent)
        self.roots = tuple(roots or ())
        self.manifest_cache = dict(manifest_cache or {})

    def run(self) -> None:
        try:
            refreshed_cache, discovered = _discover_pipeline_manifests(
                self.roots,
                self.manifest_cache,
            )
            self.completed.emit(refreshed_cache, discovered)
        except Exception as exc:
            self.failed.emit(str(exc))


class MainWindowWorkflowsMixin(MainWindowWorkflowAuthoringMixin):
    def sync_workflow_graph_from_python(self):
        """Synchronize Python into the graph without blocking the UI index path.

        :return: Result from the workflow-authoring implementation.
        """

        self._ensure_pipeline_symbols_available_nonblocking()
        return super().sync_workflow_graph_from_python()

    def _rebuild_pipeline_graph_from_steps(self):
        """Rebuild the graph through the consolidated authoring mixin.

        :return: Result from the workflow-authoring implementation.
        """

        return super()._rebuild_pipeline_graph_from_steps()

    # ------------------------------------------------------------------
    # Pipeline composer enabled/locked state
    # ------------------------------------------------------------------
    def set_pipeline_composer_enabled(self, enabled: bool, reason: str = ""):
        """Enable/disable the node graph and Python composer area.

        The left rail and composer stay active so the user can create a new
        pipeline, select an existing one, or edit Python without first escaping
        a locked state.
        """
        enabled = bool(enabled)
        self.wf_pipeline_composer_locked = not enabled

        # The composer should never become a dead surface. Keep graph tabs,
        # filters, Add Node, and the Python editor interactive so the user can
        # start or inspect a pipeline from whichever surface currently has focus.
        try:
            if hasattr(self, "wf_builder_tabs"):
                for idx in range(self.wf_builder_tabs.count()):
                    self.wf_builder_tabs.setTabEnabled(idx, True)
        except Exception:
            pass

        # Saved-pipeline-only actions should still require an actual selected item.
        has_saved_selection = False
        try:
            has_saved_selection = bool(self.workflows_list.selectedItems())
        except Exception:
            pass
        for attr in (
            "wf_graph_run_btn",
            "wf_graph_export_btn",
            "wf_graph_append_btn",
            "wf_graph_delete_btn",
            "wf_graph_test_btn",
            "wf_graph_log_btn",
        ):
            widget = getattr(self, attr, None)
            if widget is not None:
                try:
                    widget.setEnabled(enabled and has_saved_selection)
                except Exception:
                    pass

        try:
            if hasattr(self, "wf_test_status"):
                self.wf_test_status.setText("" if enabled else (reason or "Create or select a pipeline to edit."))
                self.wf_test_status.setStyleSheet("color: #8fb9c9;" if not enabled else "font-weight: bold;")
        except Exception:
            pass

    def _ensure_pipeline_composer_unlocked(self, reason: str = "") -> bool:
        if not getattr(self, "wf_pipeline_composer_locked", False):
            return True
        self.set_pipeline_composer_enabled(False, reason or "Create or select a pipeline before editing the node graph / Python.")
        return False

    def refresh_workflows_list(self):
        selected = {item.data(Qt.UserRole) for item in self.workflows_list.selectedItems()}
        manifest_cache = getattr(self, "_workflow_manifest_cache", {}) or {}
        refreshed_cache, discovered = _discover_pipeline_manifests(
            self._pipeline_library_roots(),
            manifest_cache,
        )
        self._apply_pipeline_library_snapshot(refreshed_cache, discovered, selected)

    def _pipeline_library_roots(self):
        roots = list(
            self.all_roots()
            if hasattr(self, "all_roots")
            else self.project_roots()
            if hasattr(self, "project_roots")
            else []
        )
        roots.append(Path(__file__).resolve().parents[2])
        return roots

    def _apply_pipeline_library_snapshot(self, refreshed_cache, discovered, selected=None):
        """Publish a fully discovered library in one short UI-thread update."""

        selected = set(selected or ())
        self._workflow_manifest_cache = refreshed_cache
        self.loaded_workflows = {path_key: data for path_key, _path, data in discovered}

        # Rebuilding a long QListWidget one row at a time used to fire selection
        # handlers repeatedly, causing detail/code panes to repaint during the
        # scan. Publish the completed snapshot as one UI update instead.
        self.workflows_list.setUpdatesEnabled(False)
        self.workflows_list.blockSignals(True)
        try:
            self.workflows_list.clear()
            for path_key, path, data in discovered:
                host = data.get("host", "unknown")
                func = data.get("function", "unnamed")
                item = QListWidgetItem(f"[{host}] {func}")
                item.setData(Qt.UserRole, path_key)
                item.setToolTip(f"{path}\n{data.get('goal', '')}")
                self.workflows_list.addItem(item)
                if path_key in selected:
                    item.setSelected(True)
        finally:
            self.workflows_list.blockSignals(False)
            self.workflows_list.setUpdatesEnabled(True)
        if hasattr(self, "wf_filter_input"):
            self.filter_workflows(self.wf_filter_input.text())
        if selected and self.workflows_list.selectedItems() and hasattr(self, "wf_header"):
            self.on_workflow_selection_changed()
        self._pipeline_library_loaded = True
        self._pipeline_library_loading = False

    def ensure_pipeline_library_loaded(self) -> None:
        """Populate the library asynchronously after Pipelines has painted."""

        if getattr(self, "_pipeline_library_loaded", False):
            return
        if getattr(self, "_pipeline_library_loading", False):
            return
        self._pipeline_library_loading = True
        selected = {item.data(Qt.UserRole) for item in self.workflows_list.selectedItems()}
        worker = PipelineLibraryDiscoveryWorker(
            self._pipeline_library_roots(),
            getattr(self, "_workflow_manifest_cache", {}) or {},
            parent=self if isinstance(self, QObject) else None,
        )
        self._pipeline_library_worker = worker
        self._pipeline_library_selected_paths = selected
        worker.completed.connect(self._on_pipeline_library_discovered)
        worker.failed.connect(self._on_pipeline_library_discovery_failed)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _on_pipeline_library_discovered(self, refreshed_cache, discovered) -> None:
        """Apply worker results through the main-window QObject thread."""

        selected = getattr(self, "_pipeline_library_selected_paths", set())
        self._apply_pipeline_library_snapshot(refreshed_cache, discovered, selected)

    def _on_pipeline_library_discovery_failed(self, message: str) -> None:
        self._pipeline_library_loading = False
        print(f"[Workflow Builder] Pipeline discovery failed: {message}", flush=True)

    def _report_workflow_error(self, label: str, exc: BaseException):
        from tech_connector.services.chat_report_service import format_error_report
        graph_report = {}
        try:
            view = getattr(self, "wf_node_view", None)
            if view is not None and hasattr(view, "graph_intelligence_report"):
                graph_report = view.graph_intelligence_report()
        except Exception:
            graph_report = {}

        msg = "\n" + format_error_report(
            title="Workflow Builder Error",
            summary=label,
            operation="Pipeline / node graph workflow builder",
            exception=exc,
            context={
                "active_file": getattr(self, "current_file_path", ""),
                "selected_node": getattr(getattr(self, "wf_node_view", None), "selected_node_id", lambda: "")(),
                "graph_status": graph_report.get("status", ""),
                "graph_summary": graph_report.get("summary", ""),
            },
            recovery=[
                "Check the highlighted node or the Python tab for missing inputs, syntax errors, or broken data-flow connections.",
                *list((graph_report.get("next_actions") or [])[:3]),
                "Use Undo Graph Change if the failure happened immediately after a graph edit.",
                "Retry after saving/compiling only when the validation state is green or the report explains why it is safe.",
            ],
            validation=[
                "The workflow builder did not complete the requested operation.",
                *list((graph_report.get("validation_gates") or [])[:3]),
                "Inspect the node graph border/status colors before running or exporting the pipeline.",
            ],
        ) + "\n"

        if hasattr(self, "append"):
            self.append(msg)
        else:
            print(msg, flush=True)

    def filter_workflows(self, text):
        text = text.lower()
        for i in range(self.workflows_list.count()):
            item = self.workflows_list.item(i)
            item.setHidden(text not in item.text().lower())

    def on_workflow_selection_changed(self):
        selected = self.workflows_list.selectedItems()
        has_sel = bool(selected)
        try:
            self.set_pipeline_composer_enabled(has_sel, "Create or select a pipeline to edit the node graph / Python.")
        except Exception:
            pass
        for btn in (
                self.wf_save_btn,
                self.wf_run_btn,
                self.wf_test_btn,
                self.wf_test_log_btn,
                self.wf_delete_btn,
                self.wf_edit_btn,
                self.wf_export_btn,
                self.wf_append_btn,
        ):
            btn.setEnabled(has_sel)

        # Pipelines now open directly in the graph composer.  The old manager
        # page remains for compatibility but is normally hidden behind
        # wf_builder_widget.  Populating its table and loading the companion
        # Python file on every list click can take seconds on a cold disk while
        # producing no visible result.  Keep selection/action state instant and
        # hydrate those legacy details only if that page is actually visible.
        stack = getattr(self, "wf_stack", None)
        manager = getattr(self, "wf_manager_widget", None)
        if stack is not None and manager is not None:
            try:
                if stack.currentWidget() is not manager:
                    return
            except Exception:
                pass

        if not selected:
            self.wf_header.setText("Select a pipeline to view details.")
            self.wf_path_lbl.setText("")
            self.wf_goal_display.clear()
            self.wf_slots_table.setRowCount(0)
            self.wf_code_preview.clear()
            self.wf_test_status.setText("")
            return

        manifest_path_str = selected[0].data(Qt.UserRole)
        data = self.loaded_workflows.get(manifest_path_str)
        if not data:
            return

        host = data.get("host", "unknown")
        func = data.get("function", "unnamed")
        goal = data.get("goal", "")

        self.wf_header.setText(f"[{host.upper()}] {func}")
        self.wf_path_lbl.setText(f"Manifest: {manifest_path_str}")
        self.wf_goal_display.setPlainText(goal)

        # Populate slots table
        slots = data.get("slots", {})
        self.wf_slots_table.setRowCount(0)
        self.wf_slots_table.setRowCount(len(slots))
        for idx, (key, value) in enumerate(slots.items()):
            key_item = QTableWidgetItem(key)
            key_item.setFlags(key_item.flags() & ~Qt.ItemIsEditable)  # readonly key
            val_item = QTableWidgetItem(str(value) if value is not None else "")
            self.wf_slots_table.setItem(idx, 0, key_item)
            self.wf_slots_table.setItem(idx, 1, val_item)

        # Display source code
        manifest_path = Path(manifest_path_str)
        code_path = manifest_path.with_name(manifest_path.name.removesuffix(".workflow.json") + ".py")
        if code_path.exists():
            try:
                self.wf_code_preview.setPlainText(code_path.read_text(encoding="utf-8"))
            except Exception as e:
                self.wf_code_preview.setPlainText(f"Error reading source: {e}")
        else:
            self.wf_code_preview.setPlainText("Source file not found.")

        self.wf_save_btn.setEnabled(True)
        self.wf_run_btn.setEnabled(True)
        self.wf_test_btn.setEnabled(True)
        self.wf_delete_btn.setEnabled(True)
        self.wf_edit_btn.setEnabled(True)
        self.wf_test_log_btn.setEnabled(False)
        self.wf_test_status.setText("")

    def save_workflow_parameter_changes(self):
        selected = self.workflows_list.selectedItems()
        if not selected:
            return
        manifest_path_str = selected[0].data(Qt.UserRole)
        data = self.loaded_workflows.get(manifest_path_str)
        if not data:
            return

        # Read table rows
        slots = {}
        for r in range(self.wf_slots_table.rowCount()):
            key_item = self.wf_slots_table.item(r, 0)
            val_item = self.wf_slots_table.item(r, 1)
            if key_item and val_item:
                p_val = val_item.text().strip()
                # Parse python literal if possible
                try:
                    import ast

                    parsed_val = ast.literal_eval(p_val) if p_val else None
                except Exception:
                    parsed_val = p_val if p_val else None
                slots[key_item.text()] = parsed_val

        data["slots"] = slots
        try:
            import json

            Path(manifest_path_str).write_text(
                json.dumps(data, indent=2), encoding="utf-8"
            )
            self.wf_test_status.setText("Parameters saved successfully.")
            self.wf_test_status.setStyleSheet("color: #5bd000;")

            # Reload display code preview just in case (parameters in file itself won't change,
            # but this keeps manifest json and state consistent)
            self.on_workflow_selection_changed()
        except Exception as e:
            QMessageBox.critical(
                self, "Error Saving", f"Failed to save parameters:\n{e}"
            )

    def _workflow_python_launcher(self) -> list[str]:
        """Return a portable Python launcher command for user-visible terminal runs."""
        import os
        import sys

        return [sys.executable or ("python" if os.name == "nt" else "python3")]

    def _quote_workflow_command(self, parts: list[str]) -> str:
        """Format a command so it is copyable in the embedded terminal."""
        import os
        import shlex
        import subprocess

        cleaned = [str(part) for part in parts if str(part) != ""]
        if os.name == "nt":
            return subprocess.list2cmdline(cleaned)
        return " ".join(shlex.quote(part) for part in cleaned)

    def _show_embedded_terminal_for_workflow(self) -> None:
        """Best-effort focus/open of whatever terminal panel exists in this build."""
        terminal_names = {"terminal", "console", "output"}
        for tab_attr in ("bottom_tabs", "workspace_tabs", "tabs", "main_tabs"):
            tabs = getattr(self, tab_attr, None)
            if not tabs or not hasattr(tabs, "count") or not hasattr(tabs, "setCurrentIndex"):
                continue
            try:
                for idx in range(tabs.count()):
                    label = str(tabs.tabText(idx)).lower() if hasattr(tabs, "tabText") else ""
                    if any(name in label for name in terminal_names):
                        tabs.setCurrentIndex(idx)
                        tab_widget = tabs.widget(idx) if hasattr(tabs, "widget") else None
                        if tab_widget and hasattr(tab_widget, "setVisible"):
                            tab_widget.setVisible(True)
                        return
            except Exception:
                pass

        for attr in ("terminal_dock", "terminal_panel", "terminal_widget", "terminal_output"):
            widget = getattr(self, attr, None)
            if not widget:
                continue
            try:
                widget.setVisible(True)
                widget.raise_()
                widget.setFocus()
                return
            except Exception:
                pass

    def _send_workflow_command_to_terminal(self, command: str, cwd: str, label: str = "Workflow") -> bool:
        """Open the terminal and send the exact command the user can re-run manually."""
        command = (command or "").strip()
        if not command:
            return False

        self._show_embedded_terminal_for_workflow()

        # Prefer an already-created embedded terminal/session if the app has one.
        for attr in ("terminal_session", "embedded_terminal_session", "workflow_terminal_session"):
            session = getattr(self, attr, None)
            if session and hasattr(session, "send"):
                try:
                    if hasattr(session, "cd"):
                        session.cd(cwd)
                    session.send(command)
                    return True
                except Exception:
                    pass

        # Fall back to creating a persistent TerminalSession. Its output is routed to chat/log
        # if no dedicated terminal widget has been attached yet.
        try:
            from tech_connector.services.terminal_service import TerminalSession, TerminalSessionConfig

            session = TerminalSession(TerminalSessionConfig(cwd=cwd), parent=self)
            session.output.connect(lambda text: self.append(text) if hasattr(self, "append") else print(text, end="", flush=True))
            session.start()
            session.send(command)
            self.workflow_terminal_session = session
            return True
        except Exception as exc:
            try:
                self.append(f"\n[{label} command] {command}\n[terminal unavailable] {exc}\n")
            except Exception:
                pass
            return False

    def _write_workflow_runner_script(self, project_root: str, dotted_module: str, func_name: str, slots: dict) -> Path:
        """Create a readable runner file instead of stuffing multiline Python into -c."""
        import json

        root = Path(project_root or ".").expanduser().resolve()
        runtime_dir = root / ".ai_studio_runtime"
        runtime_dir.mkdir(parents=True, exist_ok=True)
        runner_path = runtime_dir / "run_workflow.py"
        slots_json = json.dumps(slots or {}, indent=2, sort_keys=True)
        runner_path.write_text(
            "import importlib\n"
            "import json\n"
            "import sys\n"
            "import traceback\n"
            "from pathlib import Path\n\n"
            f"project_root = Path({str(root)!r})\n"
            "project_root_text = str(project_root)\n"
            "if project_root_text not in sys.path:\n"
            "    sys.path.insert(0, project_root_text)\n\n"
            f"module_name = {dotted_module!r}\n"
            f"function_name = {func_name!r}\n"
            f"kwargs = json.loads({slots_json!r})\n\n"
            "try:\n"
            "    module = importlib.import_module(module_name)\n"
            "    module = importlib.reload(module)\n"
            "    func = getattr(module, function_name)\n"
            "    result = func(**kwargs)\n"
            "    print('PIPELINE_EXECUTION_SUCCESS')\n"
            "    print('Result:', result)\n"
            "except Exception as exc:\n"
            "    traceback.print_exc()\n"
            "    print('PIPELINE_EXECUTION_FAILED:', exc)\n"
            "    raise\n",
            encoding="utf-8",
        )
        return runner_path

    # ------------------------------------------------------------------
    # Pipeline run path: DCC bridge first, terminal only as fallback
    # ------------------------------------------------------------------
    def _pipeline_project_root(self, manifest_path_str: str = "") -> Path:
        if manifest_path_str:
            manifest = Path(manifest_path_str).expanduser().resolve()
            if manifest.parent.parent.name == "workflows":
                return manifest.parent.parent.parent
        roots = self.project_roots() if hasattr(self, "project_roots") else []
        if roots:
            return Path(roots[0]).expanduser().resolve()
        if manifest_path_str:
            try:
                return Path(manifest_path_str).expanduser().resolve().parent.parent.parent
            except Exception:
                pass
        return Path(".").resolve()

    def _pipeline_safe_slug(self, name: str, fallback: str = "pipeline") -> str:
        import re
        slug = re.sub(r"[^A-Za-z0-9_]+", "_", str(name or fallback)).strip("_").lower()
        slug = re.sub(r"_+", "_", slug) or fallback
        if slug[0].isdigit():
            slug = f"pipeline_{slug}"
        return slug

    def _pipeline_function_name_from_code(self, code: str, fallback: str = "unnamed_workflow") -> str:
        import ast
        try:
            from tech_connector.services.workflow_service import extract_python_code

            code = extract_python_code(code)
        except Exception:
            pass
        try:
            tree = ast.parse(code or "")
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    return node.name
        except Exception:
            pass
        return fallback

    def _current_pipeline_code_and_meta(self):
        self.update_builder_code_preview()
        code = ""
        if hasattr(self, "wf_builder_code_edit"):
            try:
                code = self.wf_builder_code_edit.toPlainText()
            except Exception:
                pass
        code = code or getattr(self, "_last_workflow_generated_code", "") or ""
        try:
            from tech_connector.services.workflow_service import extract_python_code

            code = extract_python_code(code)
        except Exception:
            pass
        name_text = "unnamed_workflow"
        try:
            name_text = self.wf_build_name.text().strip() or name_text
        except Exception:
            pass
        fn = self._pipeline_function_name_from_code(code, self._pipeline_safe_slug(name_text, "unnamed_workflow"))
        slots = self._pipeline_slots_from_builder()
        host = self._infer_pipeline_host_from_builder()
        root = self._pipeline_project_root("")
        return code, fn, slots, host, root, "current graph"

    def _selected_pipeline_code_and_meta(self):
        selected = self.workflows_list.selectedItems() if hasattr(self, "workflows_list") else []
        if not selected:
            return None
        manifest_path_str = selected[0].data(Qt.UserRole)
        data = self.loaded_workflows.get(manifest_path_str) if hasattr(self, "loaded_workflows") else None
        if not data:
            return None
        manifest_path = Path(manifest_path_str)
        py_path = manifest_path.with_name(manifest_path.name.removesuffix(".workflow.json") + ".py")
        if not py_path.exists():
            maybe = data.get("code_path") or data.get("source_path")
            if maybe:
                py_path = Path(maybe)
        code = py_path.read_text(encoding="utf-8", errors="replace") if py_path.exists() else ""
        fn = data.get("function") or self._pipeline_function_name_from_code(code)
        slots = data.get("slots", {}) or {}
        host = self._infer_pipeline_host(data)
        root = self._pipeline_project_root(manifest_path_str)
        return code, fn, slots, host, root, manifest_path.name

    def _pipeline_slots_from_builder(self) -> dict:
        slots = {}
        for idx, step in enumerate(getattr(self, "wf_builder_steps", []) or [], start=1):
            params_table = step.get("table")
            if not params_table:
                continue
            for r in range(params_table.rowCount()):
                param_name_item = params_table.item(r, 0)
                cell_widget = params_table.cellWidget(r, 1)
                if not param_name_item or not cell_widget:
                    continue
                p_name = param_name_item.text()
                val_edit = cell_widget.findChild(QLineEdit)
                conn_check = cell_widget.findChild(QCheckBox)
                if conn_check and conn_check.isChecked():
                    continue
                p_val = val_edit.text().strip() if val_edit else ""
                wrapper_arg_name = f"step{idx}_{p_name}"
                try:
                    import ast
                    slots[wrapper_arg_name] = ast.literal_eval(p_val) if p_val else None
                except Exception:
                    slots[wrapper_arg_name] = p_val if p_val else None
        return slots

    def _infer_pipeline_host_from_builder(self) -> str:
        candidates = []
        for step in getattr(self, "wf_builder_steps", []) or []:
            sym = step.get("symbol") or {}
            text = " ".join(str(sym.get(k) or "") for k in ("host", "package", "module", "file_path", "source_package", "function_path")).lower()
            if "maya" in text:
                candidates.append("maya")
            elif "unreal" in text:
                candidates.append("unreal")
            elif "blender" in text or "bpy" in text:
                candidates.append("blender")
            elif "substance" in text:
                candidates.append("substance_painter")
            elif "unity" in text:
                candidates.append("unity")
            elif "motionbuilder" in text:
                candidates.append("motionbuilder")
        non_utility = [c for c in candidates if c]
        return non_utility[0] if non_utility else "local"

    def _infer_pipeline_host(self, manifest: dict | None = None) -> str:
        manifest = manifest or {}
        host = str(manifest.get("host") or "").lower().strip()
        if host and host not in {"cross_dcc", "unknown", "local"}:
            return host
        selected = manifest.get("selected_capabilities") or manifest.get("selected_items") or []
        for sym in selected:
            if not isinstance(sym, dict):
                continue
            text = " ".join(str(sym.get(k) or "") for k in ("host", "package", "module", "file_path", "source_package", "function_path")).lower()
            if "maya" in text:
                return "maya"
            if "unreal" in text:
                return "unreal"
            if "blender" in text or "bpy" in text:
                return "blender"
            if "substance" in text:
                return "substance_painter"
            if "unity" in text:
                return "unity"
            if "motionbuilder" in text:
                return "motionbuilder"
        return self._infer_pipeline_host_from_builder()

    def _pipeline_runtime_source(self, code: str, function_name: str, slots: dict, project_root: Path) -> str:
        import base64
        import json
        encoded_code = base64.b64encode((code or "").encode("utf-8")).decode("ascii")
        slots_json = json.dumps(slots or {}, default=str)
        template = r'''
# Tech Connector DCC pipeline runner. This entire block executes inside the host app.
import base64, importlib, importlib.util, io, json, os, sys, traceback
from pathlib import Path
_PROJECT_ROOT = Path(__PROJECT_ROOT__)
for _p in [str(_PROJECT_ROOT), str(_PROJECT_ROOT / "tools"), str(_PROJECT_ROOT / "src")]:
    if _p and _p not in sys.path:
        sys.path.insert(0, _p)
_REAL_IMPORT_MODULE = importlib.import_module

def _ai_import_module(name, package=None):
    if isinstance(name, str) and (":" in name or "\\" in name or "/" in name):
        raw = name.replace("\\", "/")
        guesses = []
        if ":." in raw:
            guesses.append(raw.replace(":.", ":/"))
        guesses.append(raw)
        for guess in list(guesses):
            if ":" in guess and "/" not in guess.split(":", 1)[1]:
                drive, rest = guess.split(":", 1)
                guesses.append(drive + ":/" + rest.lstrip(".").replace(".", "/"))
        for guess in guesses:
            path = Path(guess)
            py_path = path if path.suffix == ".py" else Path(str(path) + ".py")
            if py_path.exists():
                module_name = py_path.stem
                spec = importlib.util.spec_from_file_location(module_name, str(py_path))
                module = importlib.util.module_from_spec(spec)
                sys.modules[module_name] = module
                spec.loader.exec_module(module)
                return module
    return _REAL_IMPORT_MODULE(name, package=package)
importlib.import_module = _ai_import_module
_CODE = base64.b64decode(__ENCODED_CODE__.encode("ascii")).decode("utf-8")
_FUNCTION_NAME = __FUNCTION_NAME__
_KWARGS = json.loads(__SLOTS_JSON__)
_GLOBALS = {"__name__": "__ai_studio_pipeline__", "__file__": "<ai_studio_pipeline>"}
_STDOUT, _STDERR = sys.stdout, sys.stderr
_OUT, _ERR = io.StringIO(), io.StringIO()
_envelope = {"ok": False, "result": None, "stdout": "", "stderr": "", "error": None, "traceback": None}
try:
    sys.stdout = _OUT
    sys.stderr = _ERR
    exec(compile(_CODE, "<ai_studio_pipeline>", "exec"), _GLOBALS, _GLOBALS)
    _func = _GLOBALS.get(_FUNCTION_NAME)
    if _func is None:
        raise RuntimeError("Pipeline function not found: " + str(_FUNCTION_NAME))
    _result = _func(**_KWARGS)
    _envelope.update({"ok": True, "result": _result})
except Exception as _exc:
    _envelope.update({"ok": False, "error": str(_exc), "traceback": traceback.format_exc()})
finally:
    _envelope["stdout"] = _OUT.getvalue()
    _envelope["stderr"] = _ERR.getvalue()
    sys.stdout = _STDOUT
    sys.stderr = _STDERR
print("__AI_STUDIO_PIPELINE_JSON_START__")
print(json.dumps(_envelope, default=str))
print("__AI_STUDIO_PIPELINE_JSON_END__")
'''
        return (template
            .replace("__PROJECT_ROOT__", repr(str(project_root)))
            .replace("__ENCODED_CODE__", repr(encoded_code))
            .replace("__FUNCTION_NAME__", repr(function_name))
            .replace("__SLOTS_JSON__", repr(slots_json)))

    def _parse_pipeline_bridge_output(self, raw):
        import json
        if isinstance(raw, dict):
            data = raw.get("python_result") or raw.get("result") or raw.get("data") or raw
            if isinstance(data, dict) and "ok" in data:
                return data
            raw = raw.get("python_stdout") or raw.get("raw") or str(raw)
        text = str(raw or "")
        start = "__AI_STUDIO_PIPELINE_JSON_START__"
        end = "__AI_STUDIO_PIPELINE_JSON_END__"
        if start in text and end in text:
            payload = text.split(start, 1)[1].split(end, 1)[0].strip()
            try:
                return json.loads(payload)
            except Exception:
                return {"ok": False, "result": None, "stdout": text, "stderr": "", "error": "Could not parse pipeline JSON envelope."}
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
        return {"ok": True, "result": text, "stdout": text, "stderr": "", "error": None}

    def _execute_pipeline_via_bridge(self, host: str, source: str, timeout: float = 120.0):
        host = (host or "").lower()
        if host == "maya":
            from tech_connector.bridges.maya.maya_bridge import MayaBridge
            return MayaBridge().execute(source, timeout=timeout)
        if host == "blender":
            from tech_connector.bridges.blender.blender_bridge import BlenderBridge
            return BlenderBridge().execute(source, timeout=timeout)
        if host == "unreal":
            from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge
            response = UnrealBridge().execute_python(source, timeout=timeout, reset_globals=True)
            return bool(response.get("ok", True)), response
        if host == "substance_painter":
            from tech_connector.bridges.substance_painter.substance_painter_bridge import SubstancePainterBridge
            return SubstancePainterBridge().execute(source, timeout=timeout)
        if host == "unity":
            from tech_connector.bridges.unity.unity_bridge import UnityBridge
            return UnityBridge().execute(source, timeout=timeout)
        if host == "houdini":
            from tech_connector.bridges.houdini.houdini_bridge import HoudiniBridge
            return HoudiniBridge().execute(source, timeout=timeout)
        return False, f"No direct pipeline bridge configured for host: {host}"

    def _pipeline_bridge_port(self, host: str):
        host = (host or "").lower()
        router = getattr(self, "command_router", None)
        bridge = getattr(router, host, None) if router else None
        if bridge is None and host == "substance":
            bridge = getattr(router, "substance_painter", None) if router else None
        if bridge is None or not hasattr(bridge, "find_port"):
            return None
        try:
            return bridge.find_port()
        except Exception:
            return None

    def _cross_dcc_pipeline_hosts(self) -> list[str]:
        supported = {
            "maya",
            "blender",
            "unreal",
            "motionbuilder",
            "houdini",
            "substance_painter",
            "unity",
        }
        hosts: list[str] = []
        for step in getattr(self, "wf_builder_steps", []) or []:
            symbol = dict(step.get("symbol") or {})
            host = str(symbol.get("provider_id") or symbol.get("host") or "").strip().lower()
            if host in supported and host not in hosts:
                hosts.append(host)
        if hosts:
            return hosts

        flow = dict(getattr(self, "_last_pipeline_prompt_flow", {}) or {})
        plan = dict(flow.get("workflow_plan") or {})
        for step in plan.get("steps") or []:
            symbol = dict(step.get("symbol") or {})
            host = str(symbol.get("provider_id") or symbol.get("host") or "").strip().lower()
            if host in supported and host not in hosts:
                hosts.append(host)
        return hosts

    def _notify_pipeline_output(self, title: str, body: str, *, status: str = "", source: str = ""):
        try:
            if not (
                self.settings.get("notify_slack_enabled")
                or self.settings.get("notify_email_enabled")
            ):
                return
            from tech_connector.services.notification_service import send_pipeline_output

            results = send_pipeline_output(self.settings, title, body, status=status, source=source)
            if hasattr(self, "append"):
                self.append(f"\n[Notification Outputs]\n{results}\n")
        except Exception as exc:
            if hasattr(self, "append"):
                self.append(f"\n[Notification Outputs Failed] {exc}\n")

    def _set_pipeline_run_controls(self, enabled: bool) -> None:
        for name in ("wf_test_btn", "wf_graph_run_btn"):
            control = getattr(self, name, None)
            if control is not None:
                control.setEnabled(bool(enabled))

    def _pipeline_bridge_run_completed(self, ok: bool, raw: object) -> None:
        context = dict(getattr(self, "_pipeline_bridge_run_context", {}) or {})
        host = str(context.get("host") or "DCC")
        func_name = str(context.get("func_name") or "pipeline")
        envelope = self._parse_pipeline_bridge_output(raw)
        self._last_workflow_result = envelope.get("result")
        self._last_workflow_envelope = envelope
        self._last_test_output += "\nRaw bridge output:\n" + str(raw) + "\n\nEnvelope:\n" + str(envelope)
        succeeded = bool(ok and envelope.get("ok"))
        self.wf_test_status.setText(
            f"Pipeline completed in {host} bridge."
            if succeeded else f"Pipeline failed in {host} bridge. See Test Log."
        )
        self.wf_test_status.setStyleSheet("color: #5bd000;" if succeeded else "color: #e05252;")
        if hasattr(self, "append"):
            self.append(f"\n[Pipeline Bridge Run: {host}] ok={ok} result={self._last_workflow_result!r}\n")
        self._notify_pipeline_output(
            f"Tech Connector Pipeline: {func_name}", self._last_test_output,
            status="ok" if succeeded else "failed", source=f"{host} bridge",
        )
        self._finish_pipeline_bridge_run("workflow_run_completed", succeeded=succeeded)

    def _pipeline_bridge_run_failed(self, message: str) -> None:
        context = dict(getattr(self, "_pipeline_bridge_run_context", {}) or {})
        host = str(context.get("host") or "DCC")
        func_name = str(context.get("func_name") or "pipeline")
        self._last_test_output += "\nBridge execution exception:\n" + str(message)
        self.wf_test_status.setText(f"Bridge run failed: {message}")
        self.wf_test_status.setStyleSheet("color: #e05252;")
        self._notify_pipeline_output(
            f"Tech Connector Pipeline Failed: {func_name}", self._last_test_output,
            status="exception", source=f"{host} bridge",
        )
        self._finish_pipeline_bridge_run("workflow_run_failed", succeeded=False)

    def _finish_pipeline_bridge_run(self, lifecycle_reason: str, *, succeeded: bool = False) -> None:
        self._workflow_run_in_flight = False
        self._set_pipeline_run_controls(True)
        try:
            lifecycle = getattr(self, "_interaction_lifecycle", None)
            if lifecycle is not None:
                if succeeded:
                    lifecycle.complete_current()
                else:
                    lifecycle.cancel_current(reason=lifecycle_reason)
        except Exception:
            pass

    def _pipeline_bridge_worker_finished(self) -> None:
        worker = getattr(self, "_pipeline_bridge_worker", None)
        if worker is not None:
            worker.deleteLater()
        self._pipeline_bridge_worker = None
        if getattr(self, "_workflow_run_in_flight", False):
            self._finish_pipeline_bridge_run("workflow_worker_stopped", succeeded=False)

    def run_selected_workflow(self):
        if getattr(self, "_workflow_run_in_flight", False):
            self.wf_test_status.setText("Pipeline run is already active.")
            self.wf_test_status.setStyleSheet("color: #f1d38a;")
            return
        try:
            from tech_connector.services.interaction_lifecycle_service import InteractionLifecycleManager

            lifecycle = getattr(self, "_interaction_lifecycle", None)
            if lifecycle is None:
                lifecycle = InteractionLifecycleManager()
                self._interaction_lifecycle = lifecycle
            operation = lifecycle.start_operation(origin_message_id="workflow_run")
            if not lifecycle.claim_action(
                operation_id=operation.operation_id,
                action_id="run_workflow",
                idempotency_key="workflow:run:selected",
            ):
                self.wf_test_status.setText("Pipeline run is already active.")
                self.wf_test_status.setStyleSheet("color: #f1d38a;")
                return
            self._workflow_run_in_flight = True
        except Exception:
            pass
        selected_meta = self._selected_pipeline_code_and_meta()
        if selected_meta is None:
            selected_meta = self._current_pipeline_code_and_meta()
        if selected_meta is None:
            self.wf_test_status.setText("No pipeline is selected or ready to run.")
            self.wf_test_status.setStyleSheet("color: #e05252;")
            self._finish_pipeline_bridge_run("workflow_missing_selection", succeeded=False)
            return
        code, func_name, slots, host, project_root, label = selected_meta
        if not code.strip():
            self.wf_test_status.setText("No pipeline code to run. Save/compile or add nodes first.")
            self.wf_test_status.setStyleSheet("color: #e05252;")
            self._finish_pipeline_bridge_run("workflow_missing_code", succeeded=False)
            return
        if not func_name:
            self.wf_test_status.setText("Could not determine pipeline function name.")
            self.wf_test_status.setStyleSheet("color: #e05252;")
            self._finish_pipeline_bridge_run("workflow_missing_function", succeeded=False)
            return
        runtime_source = self._pipeline_runtime_source(code, func_name, slots, project_root)
        self._last_test_output = f"Host: {host}\nFunction: {func_name}\nSource: {label}\nProject: {project_root}\n"
        self.wf_test_log_btn.setEnabled(True)
        if host == "cross_dcc":
            for required_host in self._cross_dcc_pipeline_hosts():
                if self._pipeline_bridge_port(required_host):
                    continue
                self.wf_test_status.setText(
                    f"{required_host} is required by this cross-DCC pipeline. Waiting for its bridge."
                )
                self.wf_test_status.setStyleSheet("color: #e05252;")
                try:
                    if hasattr(self, "set_card"):
                        self.set_card(required_host, "bad", "Not open")
                    if hasattr(self, "_prompt_launch_missing_dcc_bridge"):
                        self._prompt_launch_missing_dcc_bridge(
                            required_host,
                            f"This cross-DCC pipeline requires {required_host}, but its Tech Connector bridge is not connected.",
                            self.run_selected_workflow,
                            f"Resume cross-DCC pipeline: {func_name}",
                        )
                finally:
                    self._finish_pipeline_bridge_run("workflow_bridge_missing", succeeded=False)
                return
        if host and host not in {"local", "cross_dcc", "unknown"}:
            port = self._pipeline_bridge_port(host)
            if not port:
                self.wf_test_status.setText(f"{host} is not connected. Open it, then run the pipeline again.")
                self.wf_test_status.setStyleSheet("color: #e05252;")
                try:
                    if hasattr(self, "set_card"):
                        self.set_card(host, "bad", "Not open")
                    if hasattr(self, "_prompt_launch_missing_dcc_bridge"):
                        self._prompt_launch_missing_dcc_bridge(
                            host,
                            f"{host} is not open or its Tech Connector bridge is not connected.",
                            self.run_selected_workflow,
                            f"Run pipeline: {func_name}",
                        )
                finally:
                    self._finish_pipeline_bridge_run("workflow_bridge_missing", succeeded=False)
                return
            self.wf_test_status.setText(f"Running pipeline in {host} bridge...")
            self.wf_test_status.setStyleSheet("color: #4aa3ff;")
            self._pipeline_bridge_run_context = {"host": host, "func_name": func_name}
            self._set_pipeline_run_controls(False)
            worker = PipelineBridgeRunWorker(
                self._execute_pipeline_via_bridge, host, runtime_source,
                timeout_seconds=120.0, parent=self,
            )
            worker.progress.connect(self.wf_test_status.setText)
            worker.completed.connect(self._pipeline_bridge_run_completed)
            worker.failed.connect(self._pipeline_bridge_run_failed)
            worker.finished.connect(self._pipeline_bridge_worker_finished)
            self._pipeline_bridge_worker = worker
            worker.start()
            return
        runner_path = self._write_workflow_runner_script(str(project_root), "", func_name, slots)
        runner_path.write_text(runtime_source, encoding="utf-8")
        command = self._quote_workflow_command([*self._workflow_python_launcher(), "-u", str(runner_path)])
        sent = self._send_workflow_command_to_terminal(command, str(project_root), label="Pipeline")
        self._last_test_output += f"\nLocal fallback command:\n{command}\n"
        self.wf_test_status.setText("Sent local pipeline command to terminal." if sent else "Pipeline command prepared, but terminal could not be opened.")
        self.wf_test_status.setStyleSheet("color: #4aa3ff;" if sent else "color: #e05252;")
        self._notify_pipeline_output(
            f"Tech Connector Pipeline Command: {func_name}",
            self._last_test_output,
            status="sent_to_terminal" if sent else "terminal_unavailable",
            source="local fallback",
        )
        self._finish_pipeline_bridge_run(
            "workflow_command_dispatched" if sent else "workflow_terminal_unavailable",
            succeeded=bool(sent),
        )

    def run_selected_workflow_test(self):
        selected = self.workflows_list.selectedItems()
        if not selected:
            return
        manifest_path_str = selected[0].data(Qt.UserRole)

        manifest_path = Path(manifest_path_str)
        project_root = manifest_path.parent.parent.parent
        slug = manifest_path.name.removesuffix(".workflow.json")
        host = manifest_path.parent.name
        test_file = project_root / "tests" / f"test_workflow_{host}_{slug}.py"

        if not test_file.exists():
            self.wf_test_status.setText("Test file not found.")
            self.wf_test_status.setStyleSheet("color: #e05252;")
            return

        command = self._quote_workflow_command([*self._workflow_python_launcher(), "-u", "-m", "pytest", str(test_file)])

        self.wf_test_status.setText("Sent pytest command to terminal.")
        self.wf_test_status.setStyleSheet("color: #4aa3ff;")
        self._last_test_output = f"Command:\n{command}\n\nTest file:\n{test_file}"
        self.wf_test_log_btn.setEnabled(True)

        sent = self._send_workflow_command_to_terminal(command, str(project_root), label="Pytest")
        if hasattr(self, "append"):
            self.append(f"\n[Pipeline Test Command]\n{command}\n[cwd] {project_root}\n")
        if not sent:
            self.wf_test_status.setText("Test command prepared, but terminal could not be opened.")
            self.wf_test_status.setStyleSheet("color: #e05252;")

    def view_test_log(self):
        log = getattr(self, "_last_test_output", "No test run log available.")
        QMessageBox.information(self, "Pytest Output Log", log)

    def load_selected_workflow_to_builder(self):
        """Load one saved pipeline without reacting to each intermediate node."""
        self._pipeline_graph_bulk_loading = True
        view = getattr(self, "wf_node_view", None)
        if view is not None:
            view.setUpdatesEnabled(False)
        timer = getattr(self, "_pipeline_graph_refresh_timer", None)
        if timer is not None:
            timer.stop()
        try:
            return self._load_selected_workflow_to_builder_impl()
        finally:
            self._pipeline_graph_bulk_loading = False
            if view is not None:
                view.setUpdatesEnabled(True)
                view.viewport().update()

    def _restore_saved_pipeline_python_preview(self, manifest_path_str: str) -> bool:
        """Restore compiled source without regenerating it during graph hydration."""
        manifest_path = Path(str(manifest_path_str or ""))
        code_path = manifest_path.with_name(
            manifest_path.name.removesuffix(".workflow.json") + ".py"
        )
        try:
            composed_code = code_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return False
        editor = getattr(self, "wf_builder_code_edit", None)
        self._last_workflow_generated_code = composed_code
        self._workflow_python_manually_edited = False
        if editor is not None and editor.toPlainText() != composed_code:
            previous_signal_state = editor.blockSignals(True)
            try:
                editor.setPlainText(composed_code)
            finally:
                editor.blockSignals(previous_signal_state)
        self._set_pipeline_python_warning("")
        return True

    def _load_selected_workflow_to_builder_impl(self):
        selected = self.workflows_list.selectedItems()
        if not selected:
            return

        manifest_path_str = selected[0].data(Qt.UserRole)
        data = self.loaded_workflows.get(manifest_path_str)
        if not data:
            return

        self.set_pipeline_composer_enabled(True)
        self.wf_pipeline_current_key = manifest_path_str

        selected_capabilities = data.get("selected_capabilities", [])
        saved_steps = [
            step for step in (data.get("steps") or [])
            if isinstance(step, dict)
        ]
        slots = data.get("slots", {})
        links = data.get("links", [])
        host = data.get("host", "maya")
        goal = data.get("goal", "")
        function_name = data.get("naming", {}).get("original_function") or data.get(
            "function", ""
        )

        self._pipeline_auto_name = ""
        self._pipeline_auto_goal = ""
        self._pipeline_name_user_edited = bool(str(function_name or "").strip())
        self._pipeline_goal_user_edited = bool(str(goal or "").strip())
        self.wf_build_name.setText(function_name)
        self.wf_build_goal.setText(goal)

        idx = self.wf_build_host.findText(host.lower())
        if idx >= 0:
            self.wf_build_host.setCurrentIndex(idx)

        for i in reversed(range(self.wf_steps_layout.count())):
            item = self.wf_steps_layout.itemAt(i)
            widget = item.widget()
            if widget:
                widget.setParent(None)
                widget.deleteLater()

        self.wf_steps_layout.addStretch(1)
        self.wf_builder_steps = []
        self._rebuild_pipeline_graph_from_steps()

        # Loading a saved graph does not require the global Add Node catalog.
        # On a cold start that catalog may contain tens of thousands of symbols
        # and merging it here makes the first pipeline activation look frozen.
        # UI startup/graph interaction prepares it independently.

        if saved_steps:
            for saved_step in saved_steps:
                symbol = saved_step.get("symbol") or saved_step
                step_data = _add_builder_step_deferred(self, symbol)
                if not step_data:
                    continue
                step_data["params"] = list(
                    saved_step.get("params") or symbol.get("params") or []
                )
                step_data["outputs"] = list(
                    saved_step.get("outputs") or symbol.get("outputs") or []
                )
                step_data["literal_values"] = dict(
                    saved_step.get("literal_values") or {}
                )
                step_data["literal_value_provenance"] = dict(
                    saved_step.get("literal_value_provenance") or {}
                )
                step_data["literal_value_details"] = dict(
                    saved_step.get("literal_value_details") or {}
                )
                step_data["unresolved_inputs"] = list(
                    saved_step.get("unresolved_inputs") or []
                )
                step_data["operation_contract"] = dict(
                    saved_step.get("operation_contract") or {}
                )
        else:
            for cap in selected_capabilities:
                _add_builder_step_deferred(self, cap)

        # The current composer is graph-backed. Restore its typed literals and
        # links directly instead of passing through the retired table widgets.
        if self.wf_builder_steps and all(
            step.get("table") is None for step in self.wf_builder_steps
        ):
            import ast

            for step_index, step in enumerate(self.wf_builder_steps, start=1):
                if not saved_steps:
                    for param in step.get("params") or []:
                        param_name = str(param.get("name") or "")
                        slot_key = f"step{step_index}_{param_name}"
                        if not param_name or slot_key not in slots:
                            continue
                        value = slots[slot_key]
                        if isinstance(value, str):
                            try:
                                value = ast.literal_eval(value)
                            except (SyntaxError, ValueError):
                                pass
                        step.setdefault("literal_values", {})[param_name] = value

                view = getattr(self, "wf_node_view", None)
                if view and hasattr(view, "refresh_node_literals"):
                    view.refresh_node_literals(
                        step,
                        emit_signal=False,
                        validate=False,
                    )

            data_links = list(data.get("data_links") or [])
            if not data_links:
                for link in links:
                    source = str(link.get("from") or "")
                    target = str(link.get("to") or "")
                    source_match = re.fullmatch(r"step(\d+)\.(.+)", source)
                    target_match = re.fullmatch(r"step(\d+)\.(.+)", target)
                    if source_match and target_match:
                        data_links.append({
                            "from_step": int(source_match.group(1)),
                            "from_output": source_match.group(2),
                            "to_step": int(target_match.group(1)),
                            "to_input": target_match.group(2),
                        })
            flow_links = list(data.get("flow_links") or [])
            if not flow_links:
                flow_links = [
                    {"from_step": index, "to_step": index + 1}
                    for index in range(1, len(self.wf_builder_steps))
                ]
            self._apply_workflow_intent_links(
                self.wf_builder_steps,
                {"data_links": data_links, "flow_links": flow_links},
            )
            restored_saved_code = self._restore_saved_pipeline_python_preview(
                manifest_path_str
            )
            if not restored_saved_code:
                self.update_builder_code_preview(force=True)
            for step_idx in range(1, len(self.wf_builder_steps) + 1):
                self._refresh_builder_output_consumers(step_idx)
            self.wf_stack.setCurrentIndex(1)
            return

        for idx, step in enumerate(self.wf_builder_steps, start=1):
            params_table = step["table"]

            for r in range(params_table.rowCount()):
                param_name_item = params_table.item(r, 0)
                cell_widget = params_table.cellWidget(r, 1)

                if param_name_item and cell_widget:
                    p_name = param_name_item.text()
                    val_edit = cell_widget.findChild(QLineEdit)
                    conn_combo = cell_widget.findChild(QComboBox)
                    conn_check = cell_widget.findChild(QCheckBox)

                    matching_link = None
                    target_str = f"step{idx}.{p_name}"
                    for link in links:
                        if link.get("to") == target_str:
                            matching_link = link
                            break

                    if matching_link:
                        conn_check.setChecked(True)
                        from_str = matching_link.get("from", "")
                        # New format: "step1.varname" or legacy "step1.output"
                        if from_str.startswith("step"):
                            parts = from_str.split(".", 1)
                            prev_step_num = parts[0].replace("step", "").strip()
                            out_var = parts[1] if len(parts) > 1 else "result"
                            # Build the $step combo key - new format uses dot, legacy used no dot
                            if out_var == "output":
                                combo_val = f"$step{prev_step_num}"
                            else:
                                combo_val = f"$step{prev_step_num}.{out_var}"
                            combo_idx = -1
                            for c_i in range(conn_combo.count()):
                                cd = conn_combo.itemData(c_i) or ""
                                if cd == combo_val:
                                    combo_idx = c_i
                                    break
                            if combo_idx < 0 and out_var == "output":
                                legacy_val = f"$step{prev_step_num}.result"
                                for c_i in range(conn_combo.count()):
                                    if (conn_combo.itemData(c_i) or "") == legacy_val:
                                        combo_idx = c_i
                                        break
                            if combo_idx >= 0:
                                conn_combo.setCurrentIndex(combo_idx)
                            else:
                                conn_combo.setEditText(combo_val)
                    else:
                        conn_check.setChecked(False)
                        slot_key = f"step{idx}_{p_name}"
                        if slot_key in slots:
                            val = slots[slot_key]
                            if isinstance(val, str):
                                val_edit.setText(val)
                            else:
                                val_edit.setText(repr(val) if val is not None else "")

        self.update_builder_code_preview()
        for step_idx in range(1, len(self.wf_builder_steps) + 1):
            self._refresh_builder_output_consumers(step_idx)
        self.wf_stack.setCurrentIndex(1)

    def delete_selected_workflow(self):
        selected = self.workflows_list.selectedItems()
        if not selected:
            return

        manifests: list[Path] = []
        seen: set[str] = set()
        for item in selected:
            value = str(item.data(Qt.UserRole) or "").strip()
            if not value:
                continue
            manifest = Path(value).expanduser().resolve()
            key = str(manifest).casefold()
            if key in seen:
                continue
            seen.add(key)
            manifests.append(manifest)
        if not manifests:
            return

        targets: list[tuple[Path, Path, Path]] = []
        for manifest_path in manifests:
            py_path = manifest_path.with_name(
                manifest_path.name.removesuffix(".workflow.json") + ".py"
            )
            slug = manifest_path.name.removesuffix(".workflow.json")
            host = manifest_path.parent.name
            project_root = manifest_path.parent.parent.parent
            test_path = project_root / "tests" / f"test_workflow_{host}_{slug}.py"
            targets.append((manifest_path, py_path, test_path))

        preview_names = [manifest.name for manifest, _py, _test in targets[:8]]
        preview = "\n".join(f"- {name}" for name in preview_names)
        if len(targets) > len(preview_names):
            preview += f"\n- …and {len(targets) - len(preview_names)} more"
        noun = "pipeline" if len(targets) == 1 else "pipelines"

        reply = QMessageBox.question(
            self,
            "Confirm Delete",
            f"Delete {len(targets)} selected {noun}?\n\n{preview}\n\n"
            "Each pipeline's manifest, generated Python file, and generated test file will be removed.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )

        if reply == QMessageBox.Yes:
            failures: list[str] = []
            deleted = 0
            for manifest_path, py_path, test_path in targets:
                pipeline_failed = False
                for path in (manifest_path, py_path, test_path):
                    try:
                        if path.exists():
                            path.unlink()
                    except Exception as exc:
                        pipeline_failed = True
                        failures.append(f"{path}: {exc}")
                if not pipeline_failed:
                    deleted += 1
            self.refresh_workflows_list()
            if failures:
                detail = "\n".join(failures[:12])
                if len(failures) > 12:
                    detail += f"\n…and {len(failures) - 12} more error(s)"
                QMessageBox.critical(
                    self,
                    "Error Deleting",
                    f"Deleted {deleted} of {len(targets)} selected {noun}.\n\n{detail}",
                )
            else:
                QMessageBox.information(
                    self,
                    "Success",
                    f"{len(targets)} selected {noun} deleted successfully.",
                )

    def export_selected_workflow(self):
        """Copy the pipeline .py to a user-chosen destination."""
        selected = self.workflows_list.selectedItems()
        if not selected:
            return

        manifest_path = Path(selected[0].data(Qt.UserRole))
        py_path = manifest_path.with_name(manifest_path.name.removesuffix(".workflow.json") + ".py")
        if not py_path.exists():
            QMessageBox.warning(
                self, "Not Found", f"Workflow .py not found:\n{py_path}"
            )
            return

        start_dir = self.settings.get("active_project") or str(Path.home())
        dest, _ = QFileDialog.getSaveFileName(
            self,
            "Export Pipeline",
            str(Path(start_dir) / py_path.name),
            "Python Files (*.py);;All Files (*)",
        )
        if not dest:
            return

        try:
            import shutil

            shutil.copy2(str(py_path), dest)
            self.append(f"\n[Pipeline exported to: {dest}]\n")
        except Exception as e:
            QMessageBox.critical(self, "Export Failed", str(e))

    def append_selected_workflow_to_file(self):
        """Append this pipeline's function code to an existing .py file."""
        selected = self.workflows_list.selectedItems()
        if not selected:
            return

        manifest_path = Path(selected[0].data(Qt.UserRole))
        py_path = manifest_path.with_name(manifest_path.name.removesuffix(".workflow.json") + ".py")
        if not py_path.exists():
            QMessageBox.warning(
                self, "Not Found", f"Workflow .py not found:\n{py_path}"
            )
            return

        wf_code = py_path.read_text(encoding="utf-8", errors="replace")

        start_dir = self.settings.get("active_project") or str(Path.home())
        dest, _ = QFileDialog.getOpenFileName(
            self,
            "Append to Existing Python File",
            start_dir,
            "Python Files (*.py);;All Files (*)",
        )
        if not dest:
            return

        try:
            dest_path = Path(dest)
            existing = dest_path.read_text(encoding="utf-8", errors="replace")

            # Separate the function definition from any __main__ block / imports
            # Append after the last non-empty line
            separator = f"\n\n# --- Appended pipeline: {manifest_path.stem} ---\n"
            dest_path.write_text(
                existing.rstrip() + separator + wf_code, encoding="utf-8"
            )

            self.append(f"\n[Pipeline appended to: {dest}]\n")

            # Offer to open it
            reply = QMessageBox.question(
                self,
                "Open File?",
                f"Appended to {dest_path.name}.\nOpen it in the editor?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )
            if reply == QMessageBox.Yes:
                self.open_code_file(dest)
        except Exception as e:
            QMessageBox.critical(self, "Append Failed", str(e))

    def _ordered_pipeline_symbols(self) -> list[dict]:
        steps = list(getattr(self, "wf_builder_steps", []) or [])
        if not steps:
            return []
        by_step_id = {
            str(step.get("graph_step_id") or ""): step
            for step in steps
            if step.get("graph_step_id")
        }
        ordered_steps = []
        seen = set()
        view = getattr(self, "wf_node_view", None)
        if view is not None and hasattr(view, "execution_order"):
            try:
                for step_id in view.execution_order() or []:
                    step = by_step_id.get(str(step_id))
                    if step is not None and id(step) not in seen:
                        ordered_steps.append(step)
                        seen.add(id(step))
            except Exception:
                pass
        ordered_steps.extend(step for step in steps if id(step) not in seen)
        return [
            step.get("symbol") or {}
            for step in ordered_steps
            if isinstance(step.get("symbol") or {}, dict)
        ]

    def _automatic_pipeline_metadata(self) -> tuple[str, str]:
        import re

        symbols = self._ordered_pipeline_symbols()
        names = [
            str(
                symbol.get("function_display_name")
                or symbol.get("display_name")
                or symbol.get("name")
                or ""
            ).strip()
            for symbol in symbols
        ]
        names = [name for name in names if name]
        if not names:
            return "", ""

        slugs = [self._pipeline_safe_slug(name, "step") for name in names]
        if len(slugs) <= 3:
            generated_name = "_to_".join(slugs)
        else:
            generated_name = f"{slugs[0]}_through_{len(slugs) - 2}_steps_to_{slugs[-1]}"
        if not generated_name.endswith(("_pipeline", "_workflow")):
            generated_name = f"{generated_name}_pipeline"

        def humanize(value: str) -> str:
            text = re.sub(r"[_\-\s]+", " ", value).strip()
            return text[:1].upper() + text[1:] if text else "Run step"

        actions = [humanize(name) for name in names]
        if len(actions) == 1:
            generated_goal = f"Run {actions[0]}."
        else:
            generated_goal = f"Run {', then '.join(actions)} in pipeline order."
        return generated_name, generated_goal

    def _mark_pipeline_metadata_user_edited(self, field: str, text: str):
        field = str(field or "").strip().lower()
        if field not in {"name", "goal"}:
            return
        setattr(self, f"_pipeline_{field}_user_edited", bool(str(text or "").strip()))
        if not str(text or "").strip():
            self._refresh_pipeline_auto_metadata()

    def _refresh_pipeline_auto_metadata(self):
        name_widget = getattr(self, "wf_build_name", None)
        goal_widget = getattr(self, "wf_build_goal", None)
        if name_widget is None or goal_widget is None:
            return
        generated_name, generated_goal = self._automatic_pipeline_metadata()
        if not generated_name:
            name_widget.setPlaceholderText("e.g. character_exporter")
            goal_widget.setPlaceholderText("Describe the goal of this pipeline...")
            return

        name_widget.setPlaceholderText(generated_name)
        goal_widget.setPlaceholderText(generated_goal)
        for field, widget, generated in (
            ("name", name_widget, generated_name),
            ("goal", goal_widget, generated_goal),
        ):
            previous = str(getattr(self, f"_pipeline_auto_{field}", "") or "")
            current = widget.text().strip()
            user_edited = bool(getattr(self, f"_pipeline_{field}_user_edited", False))
            if user_edited or (current and current != previous):
                continue
            setattr(self, f"_pipeline_auto_{field}", generated)
            if current != generated:
                widget.setText(generated)

    def start_new_workflow_builder(self):
        try:
            if hasattr(self, "workflows_list"):
                self.workflows_list.clearSelection()
        except Exception:
            pass
        self.set_pipeline_composer_enabled(True)
        self.wf_pipeline_current_key = "new"
        self._workflow_python_manually_edited = False
        try:
            self.wf_stack.setCurrentIndex(1)
            self.wf_builder_tabs.setCurrentIndex(0)
            self.wf_node_view.setFocus()
        except Exception:
            pass
        self._pipeline_auto_name = ""
        self._pipeline_auto_goal = ""
        self._pipeline_name_user_edited = False
        self._pipeline_goal_user_edited = False
        self.wf_build_name.clear()
        self.wf_build_goal.clear()

        # Clear steps layout
        for i in reversed(range(self.wf_steps_layout.count())):
            item = self.wf_steps_layout.itemAt(i)
            widget = item.widget()
            if widget:
                widget.setParent(None)
                widget.deleteLater()

        # Re-add stretch at bottom
        self.wf_steps_layout.addStretch(1)
        self.wf_builder_steps = []
        self._rebuild_pipeline_graph_from_steps()
        self._refresh_pipeline_auto_metadata()

        self._ensure_pipeline_symbols_available_nonblocking()

        # Clearing the filter textbox automatically triggers filter_discovered_symbols("")
        self.wf_build_func_filter.clear()
        self.filter_discovered_symbols("")

        self.wf_stack.setCurrentIndex(1)

    def _pipeline_symbol_inventory(self) -> list[dict]:
        """Return one live inventory shared by the selector and graph menu."""

        current = getattr(self, "all_discovered_symbols", []) or []
        cached = getattr(self, "_cached_discovered_symbols", []) or []
        prior = getattr(self, "_pipeline_symbol_inventory_cache", None)
        if prior is not None:
            previous_current, previous_cached, merged, current_len, cached_len = prior
            if (
                cached is previous_cached
                and len(cached) == cached_len
                and (
                    (current is previous_current and len(current) == current_len)
                    or (current is merged and len(current) == len(merged))
                )
            ):
                return merged

        merged: list[dict] = []
        seen: set[tuple[str, ...]] = set()
        seen_objects: set[int] = set()
        for collection in (current, cached):
            for symbol in collection:
                if not isinstance(symbol, dict):
                    continue
                object_id = id(symbol)
                if object_id in seen_objects:
                    continue
                seen_objects.add(object_id)
                identity = tuple(
                    str(symbol.get(key) or "").replace("\\", "/").casefold()
                    for key in (
                        "provider_id",
                        "host",
                        "package",
                        "module",
                        "function_path",
                        "file_path",
                        "name",
                    )
                )
                if identity in seen:
                    continue
                seen.add(identity)
                merged.append(symbol)
        self._pipeline_symbol_inventory_cache = (
            current, cached, merged, len(current), len(cached)
        )
        return merged

    def _ensure_pipeline_symbols_available_nonblocking(self) -> bool:
        symbols = self._pipeline_symbol_inventory()
        if symbols:
            self.all_discovered_symbols = symbols
            self._refresh_pipeline_node_view_tool_symbols()
            return True
        self.all_discovered_symbols = []
        self._refresh_pipeline_node_view_tool_symbols()
        try:
            self.start_async_symbol_indexing()
            if not getattr(self, "_pipeline_symbol_poll_active", False):
                self._pipeline_symbol_poll_active = True
                self._report_workflow_builder_event("Function list is preparing in the background.")
                self._poll_pipeline_symbol_cache_for_graph()
        except Exception as exc:
            self._report_workflow_builder_event(f"Could not start function discovery: {exc}")
        return False

    def ensure_pipeline_graph_interaction_ready(self):
        """Make the node graph immediately usable when the user clicks into it.

        This path is intentionally lighter than the New Graph button: it must not
        wait on indexing or run a project-wide symbol scan from a mouse event.
        """
        if getattr(self, "_pipeline_graph_interaction_bootstrap_active", False):
            return
        self._pipeline_graph_interaction_bootstrap_active = True
        try:
            view = getattr(self, "wf_node_view", None)
            if view is None:
                return

            active_key = str(getattr(self, "wf_pipeline_current_key", "") or "")
            if not active_key:
                try:
                    if hasattr(self, "workflows_list"):
                        self.workflows_list.clearSelection()
                except Exception:
                    pass
                try:
                    self.set_pipeline_composer_enabled(True)
                except Exception:
                    pass
                self.wf_pipeline_current_key = "new"
                self._workflow_python_manually_edited = False
                if not isinstance(getattr(self, "wf_builder_steps", None), list):
                    self.wf_builder_steps = []
                try:
                    self._rebuild_pipeline_graph_from_steps()
                except Exception:
                    pass

            self._ensure_pipeline_symbols_available_nonblocking()
        finally:
            self._pipeline_graph_interaction_bootstrap_active = False

    def _poll_pipeline_symbol_cache_for_graph(self, attempts: int = 0):
        symbols = self._pipeline_symbol_inventory()
        if symbols:
            self._pipeline_symbol_poll_active = False
            self.all_discovered_symbols = symbols
            self._refresh_pipeline_node_view_tool_symbols()
            try:
                self._report_workflow_builder_event(f"Function list ready: {len(symbols)} symbols available.")
            except Exception:
                pass
            return
        thread = getattr(self, "_indexing_thread", None)
        if thread is not None and getattr(thread, "is_alive", lambda: False)() and attempts < 240:
            QTimer.singleShot(500, lambda: self._poll_pipeline_symbol_cache_for_graph(attempts + 1))
        else:
            self._pipeline_symbol_poll_active = False

    def _workflow_intent_roots(self) -> list[str]:
        roots = []
        try:
            roots.extend(self.all_roots() if hasattr(self, "all_roots") else [])
        except Exception:
            pass
        try:
            from tech_connector.models.project import dcc_tool_roots
            roots.extend(dcc_tool_roots(getattr(self, "settings", {}) or {}))
        except Exception:
            pass
        normalized = []
        for root in roots:
            try:
                resolved = str(Path(root).resolve())
            except Exception:
                resolved = str(root)
            if resolved and resolved not in normalized:
                normalized.append(resolved)
        return normalized

    @staticmethod
    def _prompt_requests_usage_context(prompt: str) -> bool:
        from tech_connector.services.prompt.pipeline_language_intent_service import (
            compile_pipeline_language_intent,
        )

        return compile_pipeline_language_intent(prompt).context_policy == "indexed_usage"

    def _select_prompt_usage_context(self, prompt: str, plan: dict) -> dict:
        """Reuse Add From Context choices for prompt-built terminal nodes."""
        result = {"requested": False, "choice_count": 0, "selected": None}
        if not MainWindowWorkflowsMixin._prompt_requests_usage_context(prompt):
            return result
        result["requested"] = True
        view = getattr(self, "wf_node_view", None)
        planned_steps = list((plan or {}).get("steps") or [])
        if view is None or not planned_steps:
            return result
        target_symbol = dict(planned_steps[-1].get("symbol") or {})
        choices = [
            choice
            for choice in view.context_addition_plans(
                target_symbol,
                include_existing=False,
            )
            if choice.get("available") or choice.get("reuse")
        ]
        result.update({"choice_count": len(choices), "target_symbol": target_symbol})
        if len(choices) == 1:
            result["selected"] = choices[0]
            return result
        if len(choices) < 2:
            return result
        dialog = ContextPatternDialog(self, target_symbol, choices[:12])
        try:
            dialog.sourceRequested.connect(
                lambda location: self._open_or_focus_file_at_line(
                    str((location or {}).get("path") or ""),
                    int((location or {}).get("line") or 1),
                )
            )
        except Exception:
            pass
        if dialog.exec() == QDialog.Accepted:
            result["selected"] = dialog.selected_plan
        return result

    @staticmethod
    def _context_selection_satisfies_plan_gaps(plan: dict, selection: dict) -> bool:
        """Allow a verified context pattern to satisfy its target's inputs."""
        selected = dict((selection or {}).get("selected") or {})
        target = dict((selection or {}).get("target_symbol") or {})
        gaps = list((plan or {}).get("capability_gaps") or [])
        if not selected or not target or not gaps:
            return False
        target_name = str(target.get("name") or "")
        inputs = dict((selected.get("pattern") or {}).get("inputs") or {})
        if not inputs:
            return False
        return all(
            str(gap.get("kind") or "") == "missing_required_argument"
            and str(gap.get("callable") or "") == target_name
            and str(gap.get("argument") or "") in inputs
            for gap in gaps
        )

    @staticmethod
    def _pipeline_name_from_prompt(prompt: str) -> str:
        from tech_connector.services.prompt.pipeline_language_intent_service import (
            compile_pipeline_language_intent,
        )

        return compile_pipeline_language_intent(prompt).requested_name

    def _explicit_context_pipeline_flow(self, prompt: str) -> dict | None:
        """Resolve an explicit @callable + Context request without replanning.

        The indexed usage pattern already is the grounded plan. Sending this
        narrow request through generic request understanding and the complete
        action planner adds latency and can incorrectly ask the user to restate
        an unambiguous graph operation.
        """
        text = str(prompt or "").strip()
        view = getattr(self, "wf_node_view", None)
        symbols = list(getattr(view, "tool_symbols", []) or [])
        if not symbols:
            symbols = list(getattr(self, "all_discovered_symbols", []) or [])
        from tech_connector.services.prompt.pipeline_language_intent_service import (
            compile_pipeline_language_intent,
        )

        intent = compile_pipeline_language_intent(text, symbols=symbols)
        if (
            not intent.ready_to_compose
            or intent.context_policy != "indexed_usage"
            or len(intent.grounded_targets) != 1
        ):
            return None
        target = dict(intent.grounded_targets[0])
        if not list(target.get("usage_patterns") or []):
            return None
        gaps = [
            {
                "kind": "missing_required_argument",
                "callable": str(target.get("name") or ""),
                "argument": str(param.get("name") or ""),
            }
            for param in list(target.get("params") or [])
            if param.get("required") and not param.get("has_default")
            and str(param.get("name") or "")
        ]
        plan = {
            "success": not gaps,
            "steps": [{
                "symbol": target,
                "params": list(target.get("params") or []),
                "outputs": list(target.get("outputs") or []),
                "literal_values": {},
            }],
            "data_links": [],
            "flow_links": [],
            "capability_gaps": gaps,
            "diagnostics": ["Using indexed Add From Context evidence for the explicit callable."],
        }
        return {
            "ok": True,
            "original_prompt": text,
            "route_decision": {
                "route": "pipeline_graph",
                "provider": "action_graph",
                "execution_route": "engine.action_graph",
                "operation_mode": "compose_pipeline",
            },
            "understanding_validation": {"valid": True, "reasons": []},
            "action_graph": {"intent": "explicit_context_pipeline"},
            "workflow_plan": plan,
            "fast_path": "explicit_indexed_context",
            "pipeline_language_intent": intent.to_dict(),
        }

    def build_pipeline_graph_from_prompt(self, precomputed_flow=None, prompt_text=None):
        prompt = str(prompt_text or "").strip()
        prompt_was_supplied = bool(prompt)
        try:
            if not prompt:
                prompt = self.wf_build_goal.text().strip()
        except Exception:
            pass
        if not prompt:
            QMessageBox.information(
                self,
                "Pipeline Prompt Needed",
                "Describe the pipeline in the Pipeline Goal / Description field first.",
            )
            return

        # A chat/prompt build always creates a new draft. Its explicit name
        # must outrank the name of whichever saved pipeline happened to be
        # loaded in the editor before the request arrived.
        name = MainWindowWorkflowsMixin._pipeline_name_from_prompt(prompt)
        if not name and isinstance(precomputed_flow, dict):
            name = str(
                (precomputed_flow.get("pipeline_language_intent") or {}).get("requested_name")
                or ""
            ).strip()
        if not name and not prompt_was_supplied:
            try:
                name = self.wf_build_name.text().strip()
            except Exception:
                pass

        if not isinstance(precomputed_flow, dict):
            precomputed_flow = self._explicit_context_pipeline_flow(prompt)

        try:
            from tech_connector.services.prompt.pipeline_prompt_flow_service import (
                resolve_pipeline_prompt_flow,
            )
            roots = self._workflow_intent_roots()
            flow_result = precomputed_flow if isinstance(precomputed_flow, dict) else resolve_pipeline_prompt_flow(
                prompt,
                roots,
                host_hint="cross_dcc",
                decision_facts={
                    "settings": dict(getattr(self, "settings", {}) or {}),
                    "planning_preferences": {
                        "use_default_settings": bool(
                            self.wf_use_default_settings_checkbox.isChecked()
                        ),
                        "semantic_verification": True,
                        "semantic_understanding": True,
                        "custom_settings": {
                            "unreal_destination_path": self.wf_unreal_destination_edit.text().strip(),
                        },
                    },
                },
                progress_callback=self._report_pipeline_prompt_progress,
            )
            route_data = dict(flow_result.get("route_decision") or {})
            self._last_prompt_route_decision = route_data
            self._last_pipeline_prompt_flow = flow_result
            if route_data.get("route") not in {"pipeline_graph", "action_graph"}:
                QMessageBox.information(
                    self,
                    "Prompt Needs Different Route",
                    "This prompt does not look like a pipeline graph request yet.\n\n"
                    f"Route: {route_data.get('route')}\n"
                    f"Mode: {route_data.get('operation_mode')}\n"
                    f"Missing: {', '.join(route_data.get('missing_info') or []) or 'none'}",
                )
                return
            validation = dict(flow_result.get("understanding_validation") or {})
            if not validation.get("valid"):
                QMessageBox.information(
                    self,
                    "Pipeline Prompt Needs Clarification",
                    "\n".join(validation.get("reasons") or ["The requested pipeline is ambiguous."]),
                )
                return
            action_graph = dict(flow_result.get("action_graph") or {})
            plan = flow_result.get("workflow_plan")
            if (
                plan
                and not plan.get("success")
                and not self.wf_use_default_settings_checkbox.isChecked()
                and plan.get("unresolved_inputs")
            ):
                custom_settings = {
                    "unreal_destination_path": self.wf_unreal_destination_edit.text().strip(),
                }
                stage_lookup = {
                    str(row.get("id") or ""): row
                    for row in action_graph.get("stages") or []
                }
                for unresolved in plan.get("unresolved_inputs") or []:
                    parameter = str(unresolved.get("required_output") or "").strip()
                    question = str(
                        unresolved.get("question")
                        or f"What should `{parameter}` use?"
                    )
                    value, accepted = QInputDialog.getText(
                        self,
                        "Pipeline Setting Required",
                        question,
                    )
                    if not accepted:
                        return
                    value = value.strip()
                    if not value:
                        QMessageBox.information(
                            self,
                            "Pipeline Setting Required",
                            f"`{parameter}` cannot be empty while Default Settings is off.",
                        )
                        return
                    stage = stage_lookup.get(str(unresolved.get("step") or ""), {})
                    operation = str(stage.get("operation") or "")
                    host = str(stage.get("host") or unresolved.get("host") or "")
                    key = (
                        f"{host}.{operation}.{parameter}"
                        if host and operation
                        else parameter
                    )
                    custom_settings[key] = value
                flow_result = resolve_pipeline_prompt_flow(
                    prompt,
                    roots,
                    host_hint="cross_dcc",
                    decision_facts={
                        "settings": dict(getattr(self, "settings", {}) or {}),
                        "planning_preferences": {
                            "use_default_settings": False,
                            "semantic_verification": True,
                            "semantic_understanding": True,
                            "custom_settings": custom_settings,
                        },
                    },
                    progress_callback=self._report_pipeline_prompt_progress,
                )
                action_graph = dict(flow_result.get("action_graph") or {})
                plan = flow_result.get("workflow_plan")
                self._last_pipeline_prompt_flow = flow_result
            if not plan:
                validation = action_graph.get("validation") or {}
                diagnostics = action_graph.get("diagnostics") or []
                QMessageBox.information(
                    self,
                    "Action Plan Created",
                    "The prompt produced an action graph, but not a pipeline graph yet.\n\n"
                    + "\n".join(diagnostics or [f"Intent: {action_graph.get('intent')}"])
                    + f"\n\nValidation: {'valid' if validation.get('valid') else 'needs attention'}",
                )
                return
        except Exception as exc:
            self._report_workflow_error("Prompt-to-graph resolution failed", exc)
            return

        diagnostics = plan.get("diagnostics") or []
        context_selection = MainWindowWorkflowsMixin._select_prompt_usage_context(
            self,
            prompt,
            plan,
        )
        if (
            context_selection.get("requested")
            and int(context_selection.get("choice_count") or 0) > 1
            and not context_selection.get("selected")
        ):
            self._report_workflow_builder_event("Pipeline context selection was cancelled.")
            return
        context_satisfies_gaps = MainWindowWorkflowsMixin._context_selection_satisfies_plan_gaps(
            plan,
            context_selection,
        )
        if not plan.get("success") and not context_satisfies_gaps:
            unresolved = list(plan.get("unresolved_inputs") or [])
            questions = [
                str(item.get("question") or "").strip()
                for item in unresolved
                if str(item.get("question") or "").strip()
            ]
            QMessageBox.warning(
                self,
                "Could Not Build Graph",
                "\n".join(
                    questions
                    or diagnostics[-4:]
                    or ["The prompt did not map cleanly to indexed functions."]
                ),
            )
            return

        try:
            self.start_new_workflow_builder()
            if name and hasattr(self, "wf_build_name"):
                self.wf_build_name.setText(name)
            elif hasattr(self, "wf_build_name"):
                self.wf_build_name.setText("prompt_pipeline")
            if hasattr(self, "wf_build_goal"):
                self.wf_build_goal.setText(prompt)

            view = getattr(self, "wf_node_view", None)
            selected_context = context_selection.get("selected")
            if selected_context and view is not None:
                self._pipeline_graph_bulk_loading = True
                try:
                    view.add_tool_node_with_context(
                        context_selection.get("target_symbol") or {},
                        selected_context,
                    )
                    added_steps = [
                        view.nodes[step_id].step_data
                        for step_id in view.execution_order()
                        if step_id in view.nodes
                    ]
                    self.wf_builder_steps = added_steps
                finally:
                    self._pipeline_graph_bulk_loading = False
                expected_links = len(getattr(view, "links", []) or [])
            else:
                added_steps = []
                for planned_step in plan.get("steps") or []:
                    step_data = _add_builder_step_deferred(
                        self,
                        planned_step.get("symbol") or {}
                    )
                    if not step_data:
                        continue
                    step_data["params"] = planned_step.get("params") or step_data.get("params") or []
                    step_data["outputs"] = planned_step.get("outputs") or step_data.get("outputs") or []
                    step_data["literal_values"] = planned_step.get("literal_values") or {}
                    step_data["literal_value_provenance"] = planned_step.get("literal_value_provenance") or {}
                    step_data["literal_value_details"] = planned_step.get("literal_value_details") or {}
                    step_data["unresolved_inputs"] = planned_step.get("unresolved_inputs") or []
                    step_data["operation_contract"] = planned_step.get("operation_contract") or {}
                    added_steps.append(step_data)

                if len(added_steps) != len(plan.get("steps") or []):
                    raise RuntimeError(
                        f"Only {len(added_steps)} of {len(plan.get('steps') or [])} planned nodes were added."
                    )
                self._apply_workflow_intent_links(added_steps, plan)
                expected_links = len(plan.get("data_links") or []) + len(plan.get("flow_links") or [])

            if view is None or len(getattr(view, "links", [])) < expected_links:
                raise RuntimeError("The graph did not materialize every planned link.")
            if view and hasattr(view, "focus_all"):
                view.focus_all()
            self.update_builder_code_preview()

            unconnected_details = []
            if view:
                for idx, step in enumerate(added_steps, start=1):
                    step_id = step.get("graph_step_id")
                    symbol = step.get("symbol") or {}
                    params = step.get("params") or []
                    literals = step.get("literal_values") or {}
                    for p in params:
                        p_name = p.get("name")
                        if not p_name or p_name.startswith("*"):
                            continue
                        if "default" in p:
                            continue
                        has_value = view._param_has_value_or_link(
                            step_id,
                            step,
                            p_name,
                            required=bool(p.get("required")),
                        )
                        if not has_value:
                            unconnected_details.append(f"- Step {idx} ({symbol.get('name')}): Param '{p_name}' is unconnected")

            if unconnected_details:
                QMessageBox.warning(
                    self,
                    "Pipeline Connections Incomplete",
                    "The generated pipeline contains unconnected inputs:\n\n"
                    + "\n".join(unconnected_details)
                    + "\n\nSwitching to the Pipelines builder tab so you can connect them manually."
                )
                if hasattr(self, "workspace_tabs"):
                    self.workspace_tabs.setCurrentIndex(3)

            if hasattr(self, "workspace_tabs"):
                self.workspace_tabs.setCurrentIndex(3)
            self._report_workflow_builder_event(
                f"Graph built in Pipelines: {len(added_steps)} node(s), "
                f"{len(plan.get('data_links') or [])} data link(s), "
                f"{len(plan.get('flow_links') or [])} flow link(s). "
                "Unsaved draft; use Save / Compile to keep it."
            )
            self._last_action_graph = action_graph
            self._last_pipeline_prompt_flow = flow_result
            return {
                "built": True,
                "nodes": len(added_steps),
                "data_links": len(plan.get("data_links") or []),
                "flow_links": len(plan.get("flow_links") or []),
                "saved": False,
            }
        except Exception as exc:
            self._report_workflow_error("Build graph from prompt failed", exc)

    def _apply_workflow_intent_links(self, steps: list[dict], plan: dict):
        view = getattr(self, "wf_node_view", None)
        if not view:
            return
        try:
            from tech_connector.ui.pipeline_node_types import FLOW_PORT
            from tech_connector.ui.pipeline_node_view import PipelineGraphLink
        except Exception:
            return

        view.links.clear()
        for step in steps:
            if hasattr(view, "refresh_node_literals"):
                view.refresh_node_literals(step, emit_signal=False, validate=False)

        def step_id(step_index):
            idx = int(step_index or 0) - 1
            if idx < 0 or idx >= len(steps):
                return ""
            return steps[idx].get("graph_step_id") or ""

        for link in plan.get("data_links") or []:
            source = step_id(link.get("from_step"))
            target = step_id(link.get("to_step"))
            if source and target:
                view.links.append(
                    PipelineGraphLink(
                        source,
                        link.get("from_output") or "result",
                        target,
                        link.get("to_input") or "",
                        "data",
                    )
                )
        for link in plan.get("flow_links") or []:
            source = step_id(link.get("from_step"))
            target = step_id(link.get("to_step"))
            if source and target:
                view.links.append(PipelineGraphLink(source, FLOW_PORT, target, FLOW_PORT, "flow"))
        view.refresh_links(rebuild=True)
        if hasattr(view, "refresh_all_node_literals"):
            view.refresh_all_node_literals(emit_signal=False)
        view.graphChanged.emit()
        view.orderChanged.emit(view.execution_order())

    def start_async_symbol_indexing(self):
        import threading

        if hasattr(self, "_indexing_thread") and self._indexing_thread.is_alive():
            return

        def run_indexing():
            try:
                symbols = self.get_all_available_symbols()
                # Prepare search labels off the UI thread before exposing the
                # finished catalog. The first search then avoids normalizing
                # tens of thousands of symbols while the user is typing.
                prepared = {
                    id(symbol): (symbol, self._build_pipeline_symbol_filter_meta(symbol))
                    for symbol in symbols
                }
                self._pipeline_symbol_prepared_meta = prepared
                self._cached_discovered_symbols = symbols
            except Exception as e:
                print(f"Error during async symbol indexing: {e}")

        self._indexing_thread = threading.Thread(target=run_indexing, daemon=True)
        self._indexing_thread.start()

    def _pipeline_symbol_dcc_keys(self, sym: dict) -> set[str]:
        text = " ".join(
            str((sym or {}).get(k) or "")
            for k in ("host", "package", "module", "file_path", "source_package", "function_path", "kind", "utility_kind")
        ).lower().replace("\\", "/")
        keys = set()
        if "maya" in text:
            keys.add("maya")
        if "unreal" in text:
            keys.add("unreal")
        if "blender" in text or "bpy" in text:
            keys.add("blender")
        if "motionbuilder" in text or "mobu" in text:
            keys.add("motionbuilder")
        if "substance" in text or "painter" in text:
            keys.add("substance_painter")
        if "unity" in text:
            keys.add("unity")
        if "utility" in text or (sym or {}).get("utility_kind"):
            keys.add("utility")
        if not keys:
            keys.add("project")
        return keys

    def _refresh_pipeline_node_view_tool_symbols(self):
        view = getattr(self, "wf_node_view", None)
        if view is not None and hasattr(view, "set_tool_symbols"):
            try:
                symbols = self._pipeline_symbol_inventory()
                if (
                    getattr(self, "_pipeline_node_view_symbols", None) is symbols
                    and getattr(self, "_pipeline_node_view_target", None) is view
                ):
                    return
                view.set_tool_symbols(symbols)
                self._pipeline_node_view_symbols = symbols
                self._pipeline_node_view_target = view
            except Exception as exc:
                self._report_workflow_builder_event(
                    f"Could not refresh graph tool inventory: {exc}"
                )

    def _current_pipeline_dcc_filter(self) -> str:
        box = getattr(self, "wf_build_dcc_filter", None)
        if not box:
            return "all"
        try:
            return str(box.currentData() or box.currentText() or "all").lower().strip().replace(" ", "_")
        except Exception:
            return "all"

    def schedule_pipeline_symbol_filter(self):
        timer = getattr(self, "wf_symbol_filter_timer", None)
        if timer is not None:
            try:
                timer.start()
                return
            except Exception:
                pass
        try:
            self.filter_discovered_symbols(self.wf_build_func_filter.text())
        except Exception:
            pass

    def _pipeline_symbol_filter_meta(self, idx: int, sym: dict) -> dict:
        catalog = getattr(self, "all_discovered_symbols", None)
        if getattr(self, "_pipeline_symbol_filter_catalog", None) is not catalog:
            self._pipeline_symbol_filter_catalog = catalog
            self._pipeline_symbol_filter_cache = {}
        cache = self._pipeline_symbol_filter_cache
        cached = cache.get(idx)
        if cached is not None and cached[0] is sym:
            return cached[1]

        prepared = getattr(self, "_pipeline_symbol_prepared_meta", {}).get(id(sym))
        if prepared is not None and prepared[0] is sym:
            result = prepared[1]
        else:
            result = self._build_pipeline_symbol_filter_meta(sym)
        cache[idx] = (sym, result)
        return result

    def _build_pipeline_symbol_filter_meta(self, sym: dict) -> dict:
        name = str(sym.get("name") or "unnamed")
        kind = str(sym.get("kind") or "function")
        host = str(sym.get("host") or "").lower()
        package = str(sym.get("package") or sym.get("source_package") or "").lower()
        module = str(sym.get("module") or sym.get("function_path") or "").lower()
        file_path = str(sym.get("file_path") or "")
        file_name = Path(file_path).name
        dcc_keys = self._pipeline_symbol_dcc_keys(sym)
        dcc_label = "/".join(sorted(dcc_keys))
        search_text = " ".join(
            (
                name.lower(),
                kind.lower(),
                host,
                package,
                module,
                file_name.lower(),
                file_path.lower(),
                str(sym.get("description") or sym.get("docstring") or "").lower(),
                str(sym.get("signature") or "").lower(),
            )
        )
        return {
            "name_lower": name.lower(),
            "dcc_keys": dcc_keys,
            "display": f"{kind}: {name} [{file_name}] - {dcc_label}",
            "search_text": search_text,
            "label_lower": f"{kind}: {name} [{file_name}] - {dcc_label}".lower(),
            "path_lower": file_path.lower(),
            "priority": 0,
        }

    def filter_discovered_symbols(self, text):
        query = (text or "").strip().lower()
        selected_dcc = self._current_pipeline_dcc_filter()
        terms = query.split()

        matched_items = []
        for idx, sym in enumerate(getattr(self, "all_discovered_symbols", []) or []):
            if str(sym.get("name") or "").strip() == "__init__":
                continue
            meta = self._pipeline_symbol_filter_meta(idx, sym)
            if selected_dcc not in {"", "all"} and selected_dcc not in meta["dcc_keys"]:
                continue
            if not terms or all(term in meta["search_text"] for term in terms):
                rank = pipeline_tool_query_rank(
                    {
                        "name": meta["name_lower"],
                        "label_lower": meta["label_lower"],
                        "path_lower": meta["path_lower"],
                        "priority": meta["priority"],
                    },
                    terms,
                )
                matched_items.append((rank, meta["display"], idx))

        if not matched_items and query:
            import difflib

            scored_items = []
            for idx, sym in enumerate(getattr(self, "all_discovered_symbols", []) or []):
                if str(sym.get("name") or "").strip() == "__init__":
                    continue
                meta = self._pipeline_symbol_filter_meta(idx, sym)
                if selected_dcc not in {"", "all"} and selected_dcc not in meta["dcc_keys"]:
                    continue
                name = meta["name_lower"]
                # Avoid constructing a costly SequenceMatcher for every symbol
                # when a long query shares no likely prefix/suffix with it.
                middle = len(query) // 2
                if len(query) >= 5 and not (
                    query[:2] in name
                    or query[-2:] in name
                    or query[middle - 1 : middle + 2] in name
                ):
                    continue
                matcher = difflib.SequenceMatcher(None, query, name)
                if matcher.real_quick_ratio() <= 0.4 or matcher.quick_ratio() <= 0.4:
                    continue
                ratio = matcher.ratio()
                if ratio > 0.4:
                    scored_items.append((ratio, f"{meta['display']} (Fuzzy Match)", idx))
            scored_items.sort(key=lambda item: item[0], reverse=True)
            matched_items.extend((0, display, idx) for _ratio, display, idx in scored_items[:10])

        matched_items.sort(key=lambda item: (item[0], item[1].lower()))
        max_items = 80 if not query else 80
        box = getattr(self, "wf_build_func_box", None)
        if box is None:
            return
        box.blockSignals(True)
        try:
            box.clear()
            for _score, display, idx in matched_items[:max_items]:
                try:
                    box.addItem(display, self.all_discovered_symbols[idx])
                except Exception:
                    box.addItem(display, idx)
            if len(matched_items) > max_items:
                box.addItem(f"Type more to narrow {len(matched_items) - max_items} more matches...", None)
        finally:
            box.blockSignals(False)

        if matched_items:
            try:
                box.setCurrentIndex(0)
            except Exception:
                pass

    def get_all_available_symbols(self):
        from tech_connector.models.constants import EXTERNAL_TOOLS_DIR
        from tech_connector.services.tool_discovery_service import (
            list_ingested_tools,
            list_internal_functions,
        )

        # The Node Graph catalog follows the project selected in the UI.  This
        # runs on the background indexing thread, so finish the inventory rather
        # than returning a misleading partial list after the interactive
        # scanner's five-second safety budget.
        roots = list(self.project_roots() if hasattr(self, "project_roots") else [])
        # The selected project may configure game and art folders outside the
        # active code root. Include those folders in the same function catalog.
        try:
            from tech_connector.services.project_directory_service import resolve_project_directories

            directories = resolve_project_directories(getattr(self, "settings", {}) or {})
            for directory in (
                directories.tools_project,
                directories.game_project,
                directories.art_source,
            ):
                path = str(directory)
                if path not in roots:
                    roots.append(path)
            unreal_project = str(
                (getattr(self, "settings", {}) or {}).get("unreal_uproject_path") or ""
            ).strip()
            if unreal_project:
                project_folder = str(Path(unreal_project).parent)
                if project_folder not in roots:
                    roots.append(project_folder)
        except Exception:
            pass
        symbols = list_internal_functions(
            roots,
            max_files=None,
            time_budget_seconds=None,
        )
        # Build producer/consumer and UI-entrypoint context after the complete
        # background inventory is available. This keeps the interactive scan
        # fast while giving Add with Context grounded, selectable workflows.
        from tech_connector.services.pipeline_usage_context_service import (
            enrich_symbols_with_project_usage,
        )
        symbols = enrich_symbols_with_project_usage(symbols, roots)

        ext_tools = self.settings.get("external_tools_dir", "") or str(EXTERNAL_TOOLS_DIR)
        if Path(ext_tools).exists():
            symbols.extend(list_ingested_tools(Path(ext_tools)))

        return symbols

    def _extract_init_params(self, class_source):
        import ast

        params = []
        try:
            tree = ast.parse(class_source)
            for node in ast.walk(tree):
                if (
                        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and node.name == "__init__"
                ):
                    args = (
                            list(getattr(node.args, "posonlyargs", []))
                            + list(node.args.args)
                            + list(node.args.kwonlyargs)
                    )
                    for arg in args:
                        if arg.arg in {"self", "cls"}:
                            continue
                        annotation = ""
                        if arg.annotation:
                            try:
                                annotation = ast.unparse(arg.annotation).strip()
                            except Exception:
                                pass
                        params.append({"name": arg.arg, "annotation": annotation})
                    break
        except Exception:
            pass
        return params

    def are_types_compatible(self, input_type: str, output_type: str) -> bool:
        input_type = (input_type or "").strip().lower()
        output_type = (output_type or "").strip().lower()

        # If either is unspecified (Any or empty), allow it to be user-proof and flexible
        if (
                not input_type
                or not output_type
                or "any" in input_type
                or "any" in output_type
        ):
            return True

        # Direct match
        if input_type == output_type:
            return True

        # Numbers compatibility (e.g. float accepts int)
        if input_type in {"float", "number"} and output_type in {
            "int",
            "float",
            "number",
        }:
            return True

        # Union types (e.g. Union[str, int])
        if "union" in input_type:
            if output_type in input_type:
                return True

        return False

    def _normalized_builder_outputs(self, sym):
        outputs = sym.get("outputs") or []
        if not outputs:
            if sym.get("kind") == "class":
                outputs = [{"name": "instance", "annotation": sym.get("name", "")}]
            else:
                outputs = [
                    {
                        "name": "result",
                        "annotation": sym.get("return_annotation", "") or "",
                    }
                ]
        normalized = []
        for idx, out in enumerate(outputs):
            fallback_name = "result" if idx == 0 else f"output_{idx + 1}"
            normalized.append(
                {
                    "name": (out.get("name") or fallback_name).strip(),
                    "annotation": (out.get("annotation") or "").strip(),
                }
            )
        sym["outputs"] = normalized
        return normalized

    def _builder_output_supports_indexing(self, annotation):
        anno = (annotation or "").lower()
        return any(
            token in anno
            for token in ("tuple", "list", "sequence", "iterable", "set", "[]")
        )

    def _builder_output_supports_keying(self, annotation):
        anno = (annotation or "").lower()
        return "dict" in anno or "mapping" in anno

    def _builder_selector_tail_is_safe(self, selector_tail):
        if selector_tail is None:
            return False
        if selector_tail == "":
            return True
        return bool(re.fullmatch(r"(?:\[(?:\d+|'[^']*'|\"[^\"]*\")\])+", selector_tail))

    def _builder_output_ref_parts(self, output_ref):
        match = re.match(
            r"^(?P<name>[A-Za-z_][A-Za-z0-9_]*)(?P<selectors>(?:\[(?:\d+|'[^']*'|\"[^\"]*\")\])*)$",
            output_ref or "",
        )
        if not match:
            return output_ref or "result", ""
        return match.group("name"), match.group("selectors") or ""

    def _builder_step_output_expr(self, prev_step_num, output_ref):
        output_name, selector_tail = self._builder_output_ref_parts(output_ref)
        base_expr = f"step{prev_step_num}_outputs.get('{output_name}', step{prev_step_num}_result)"
        if self._builder_selector_tail_is_safe(selector_tail):
            return f"{base_expr}{selector_tail}"
        return base_expr

    def _builder_step_ref_expr(self, step_ref):
        ref = (step_ref or "").strip()
        match = re.match(
            r"^(?P<num>\d+)(?P<selectors>(?:\[(?:\d+|'[^']*'|\"[^\"]*\")\])*)$", ref
        )
        if match and self._builder_selector_tail_is_safe(
                match.group("selectors") or ""
        ):
            return f"step{match.group('num')}_result{match.group('selectors') or ''}"
        if "." in ref:
            prev_step_num, out_var = ref.split(".", 1)
            return self._builder_step_output_expr(prev_step_num, out_var)
        return f"step{ref}_result"

    def _builder_combo_connection_value(self, combo):
        if not combo:
            return ""
        current_text = (combo.currentText() or "").strip()
        if current_text.startswith("$step"):
            return current_text
        data = combo.itemData(combo.currentIndex()) if combo.currentIndex() > 0 else ""
        return (data or current_text or "").strip()

    def _populate_builder_connection_combo(
            self, combo, param_annotation, max_prev_steps, selected_data=None
    ):
        combo.blockSignals(True)
        combo.setEditable(True)
        combo.clear()
        combo.addItem(f"Select step output ({param_annotation or 'Any'})...")
        combo.setToolTip(f"Expected type: {param_annotation or 'Any'}")
        selected_index = 0

        for prev_idx, prev_step in enumerate(
                self.wf_builder_steps[:max_prev_steps], start=1
        ):
            prev_sym = prev_step["symbol"]
            prev_outputs = self._normalized_builder_outputs(prev_sym)
            for out in prev_outputs:
                out_name = out.get("name", "result")
                out_anno = out.get("annotation", "")
                if (
                        self.are_types_compatible(param_annotation, out_anno)
                        or not param_annotation
                ):
                    label = f"Step {prev_idx} > {prev_sym.get('name')} -> {out_name}"
                    if out_anno:
                        label += f" ({out_anno})"
                    data = f"$step{prev_idx}.{out_name}"
                    combo.addItem(label, data)
                    if data == selected_data:
                        selected_index = combo.count() - 1
                if self._builder_output_supports_indexing(out_anno):
                    for index in range(6):
                        indexed_ref = f"{out_name}[{index}]"
                        label = (
                            f"Step {prev_idx} > {prev_sym.get('name')} -> {indexed_ref}"
                        )
                        if out_anno:
                            label += f" ({out_anno})"
                        data = f"$step{prev_idx}.{indexed_ref}"
                        combo.addItem(label, data)
                        if data == selected_data:
                            selected_index = combo.count() - 1
                if self._builder_output_supports_keying(out_anno):
                    label = (
                        f"Step {prev_idx} > {prev_sym.get('name')} -> {out_name}['key']"
                    )
                    if out_anno:
                        label += f" ({out_anno})"
                    data = f"$step{prev_idx}.{out_name}['key']"
                    combo.addItem(label, data)
                    if data == selected_data:
                        selected_index = combo.count() - 1

        combo.setCurrentIndex(selected_index)
        if (
                selected_data
                and selected_index == 0
                and str(selected_data).startswith("$step")
        ):
            combo.setEditText(str(selected_data))
        combo.blockSignals(False)

    def open_builder_output_picker(self, combo, conn_check, current_step_num):
        output_refs = []
        for prev_idx, prev_step in enumerate(
                self.wf_builder_steps[: max(0, current_step_num - 1)], start=1
        ):
            prev_sym = prev_step["symbol"]
            for out in self._normalized_builder_outputs(prev_sym):
                out_name = out.get("name", "result")
                out_anno = out.get("annotation", "")
                label = f"Step {prev_idx} > {prev_sym.get('name')} -> {out_name}"
                if out_anno:
                    label += f" ({out_anno})"
                output_refs.append(
                    {
                        "label": label,
                        "ref": f"$step{prev_idx}.{out_name}",
                        "annotation": out_anno,
                    }
                )

        if not output_refs:
            QMessageBox.information(
                self,
                "No Outputs",
                "Add an earlier pipeline step before linking this input.",
            )
            return

        dialog = WorkflowOutputSelectorDialog(
            output_refs,
            current_ref=self._builder_combo_connection_value(combo),
            parent=self,
        )
        if dialog.exec() != QDialog.Accepted:
            return

        selected_ref = dialog.selected_ref()
        if not selected_ref:
            return
        if not selected_ref.startswith("$step"):
            QMessageBox.warning(
                self,
                "Invalid Reference",
                "Pipeline output references must start with $step.",
            )
            return

        conn_check.setChecked(True)
        combo.setEditText(selected_ref)
        self.update_builder_code_preview()

    def _refresh_builder_connection_options(self, start_step=1):
        for step_idx, step in enumerate(self.wf_builder_steps, start=1):
            if step_idx < start_step:
                continue
            params_table = step["table"]
            for row in range(params_table.rowCount()):
                param_item = params_table.item(row, 0)
                cell_widget = params_table.cellWidget(row, 1)
                if not param_item or not cell_widget:
                    continue
                combo = cell_widget.findChild(QComboBox)
                if not combo:
                    continue
                selected_data = self._builder_combo_connection_value(combo)
                param_annotation = param_item.data(Qt.UserRole) or ""
                self._populate_builder_connection_combo(
                    combo, param_annotation, step_idx - 1, selected_data
                )

    def _builder_step_index_for_output_table(self, out_table):
        for idx, step in enumerate(self.wf_builder_steps, start=1):
            if step.get("outputs_table") is out_table:
                return idx
        return -1

    def _builder_step_index_for_widget(self, step_widget):
        for idx, step in enumerate(self.wf_builder_steps, start=1):
            if step.get("widget") is step_widget:
                return idx
        return -1

    def _builder_connection_records(self):
        records = []
        for target_idx, target_step in enumerate(self.wf_builder_steps, start=1):
            params_table = target_step["table"]
            for row in range(params_table.rowCount()):
                param_item = params_table.item(row, 0)
                cell_widget = params_table.cellWidget(row, 1)
                if not param_item or not cell_widget:
                    continue
                combo = cell_widget.findChild(QComboBox)
                check = cell_widget.findChild(QCheckBox)
                if not combo or not check or not check.isChecked():
                    continue
                data = self._builder_combo_connection_value(combo)
                if not data.startswith("$step"):
                    continue
                ref = data[len("$step"):].strip()
                if "." in ref:
                    source_num, output_name = ref.split(".", 1)
                else:
                    source_num, output_name = ref, "result"
                try:
                    source_idx = int(source_num)
                except ValueError:
                    continue
                if not 1 <= source_idx <= len(self.wf_builder_steps):
                    continue
                records.append(
                    {
                        "source_step": self.wf_builder_steps[source_idx - 1],
                        "output_name": output_name,
                        "target_step": target_step,
                        "target_row": row,
                    }
                )
        return records

    def _restore_builder_connection_records(self, records):
        for target_step in self.wf_builder_steps:
            params_table = target_step["table"]
            for row in range(params_table.rowCount()):
                cell_widget = params_table.cellWidget(row, 1)
                if not cell_widget:
                    continue
                check = cell_widget.findChild(QCheckBox)
                combo = cell_widget.findChild(QComboBox)
                if check and combo and check.isChecked():
                    check.setChecked(False)

        for record in records:
            if (
                    record["source_step"] not in self.wf_builder_steps
                    or record["target_step"] not in self.wf_builder_steps
            ):
                continue
            source_idx = self.wf_builder_steps.index(record["source_step"]) + 1
            target_step = record["target_step"]
            target_idx = self.wf_builder_steps.index(target_step) + 1
            if source_idx >= target_idx:
                continue
            params_table = target_step["table"]
            if record["target_row"] >= params_table.rowCount():
                continue
            cell_widget = params_table.cellWidget(record["target_row"], 1)
            if not cell_widget:
                continue
            check = cell_widget.findChild(QCheckBox)
            combo = cell_widget.findChild(QComboBox)
            if not check or not combo:
                continue
            wanted = f"$step{source_idx}.{record['output_name']}"
            for idx in range(combo.count()):
                if combo.itemData(idx) == wanted:
                    check.setChecked(True)
                    combo.setCurrentIndex(idx)
                    break
            else:
                check.setChecked(True)
                combo.setEditText(wanted)

    def _renumber_builder_steps(self):
        for idx, step in enumerate(self.wf_builder_steps, start=1):
            sym = step["symbol"]
            step["header_lbl"].setText(
                f"Step {idx}: {sym.get('kind')} {sym.get('name')} {step.get('dcc_tag', '')}"
            )
        self._refresh_builder_connection_options()
        for idx in range(1, len(self.wf_builder_steps) + 1):
            self._refresh_builder_output_consumers(idx)

    def _rename_builder_output_references(self, step_num, old_name, new_name):
        if not old_name or old_name == new_name:
            return
        old_ref = f"$step{step_num}.{old_name}"
        new_ref = f"$step{step_num}.{new_name}"
        for later_idx, later_step in enumerate(self.wf_builder_steps, start=1):
            if later_idx <= step_num:
                continue
            params_table = later_step["table"]
            for row in range(params_table.rowCount()):
                cell_widget = params_table.cellWidget(row, 1)
                if not cell_widget:
                    continue
                combo = cell_widget.findChild(QComboBox)
                if combo:
                    current_ref = self._builder_combo_connection_value(combo)
                    if current_ref == old_ref:
                        if combo.currentIndex() > 0:
                            combo.setItemData(combo.currentIndex(), new_ref)
                        combo.setEditText(new_ref)
                    elif current_ref.startswith(old_ref + "["):
                        renamed_ref = new_ref + current_ref[len(old_ref):]
                        if combo.currentIndex() > 0:
                            combo.setItemData(combo.currentIndex(), renamed_ref)
                        combo.setEditText(renamed_ref)

    def _refresh_builder_output_consumers(self, step_num):
        if step_num < 1 or step_num - 1 >= len(self.wf_builder_steps):
            return
        step = self.wf_builder_steps[step_num - 1]
        out_table = step.get("outputs_table")
        if not out_table:
            return
        outputs = self._normalized_builder_outputs(step["symbol"])
        out_table.blockSignals(True)
        for out_idx, out in enumerate(outputs):
            out_name = out.get("name", "result")
            key_item = out_table.item(out_idx, 2)
            if key_item:
                key_item.setText(f"$step{step_num}.{out_name}")

            consumers = []
            for later_idx, later_step in enumerate(self.wf_builder_steps, start=1):
                if later_idx <= step_num:
                    continue
                later_table = later_step["table"]
                for row in range(later_table.rowCount()):
                    p_item = later_table.item(row, 0)
                    cell_widget = later_table.cellWidget(row, 1)
                    if not p_item or not cell_widget:
                        continue
                    chk = cell_widget.findChild(QCheckBox)
                    combo = cell_widget.findChild(QComboBox)
                    if chk and chk.isChecked() and combo:
                        data = self._builder_combo_connection_value(combo)
                        if (
                                data == f"$step{step_num}.{out_name}"
                                or data.startswith(f"$step{step_num}.{out_name}[")
                                or data == f"$step{step_num}"
                        ):
                            consumers.append(f"Step {later_idx} > {p_item.text()}")
            used_item = out_table.item(out_idx, 3)
            if used_item:
                used_item.setText(", ".join(consumers) if consumers else "-")
                used_item.setForeground(Qt.cyan if consumers else Qt.gray)
        out_table.blockSignals(False)

    def _handle_builder_output_changed(self, item, out_table):
        step_num = self._builder_step_index_for_output_table(out_table)
        if item.column() not in (0, 1) or step_num - 1 >= len(self.wf_builder_steps):
            return
        step = self.wf_builder_steps[step_num - 1]
        outputs = self._normalized_builder_outputs(step["symbol"])
        row = item.row()
        if row >= len(outputs):
            return

        old_name = outputs[row].get("name", "result")
        new_text = item.text().strip()
        if item.column() == 0:
            import keyword

            if (
                    not new_text
                    or not new_text.isidentifier()
                    or keyword.iskeyword(new_text)
            ):
                item.setText(old_name)
                return
            duplicate = any(
                idx != row and out.get("name") == new_text
                for idx, out in enumerate(outputs)
            )
            if duplicate:
                item.setText(old_name)
                return
            outputs[row]["name"] = new_text
            item.setData(Qt.UserRole, new_text)
            self._rename_builder_output_references(step_num, old_name, new_text)
            self._refresh_builder_connection_options(start_step=step_num + 1)
        else:
            outputs[row]["annotation"] = new_text
            self._refresh_builder_connection_options(start_step=step_num + 1)

        self._refresh_builder_output_consumers(step_num)
        self.update_builder_code_preview()

    def _builder_output_validation_errors(self):
        import keyword

        errors = []
        for step_idx, step in enumerate(self.wf_builder_steps, start=1):
            seen = set()
            for out in self._normalized_builder_outputs(step["symbol"]):
                name = out.get("name", "")
                if not name or not name.isidentifier() or keyword.iskeyword(name):
                    errors.append(
                        f"Step {step_idx}: output '{name or '(blank)'}' must be a valid Python identifier."
                    )
                elif name in seen:
                    errors.append(f"Step {step_idx}: output '{name}' is duplicated.")
                seen.add(name)
        return errors

    def add_builder_step(self, custom_sym=None, *, defer_updates: bool = False):
        try:
            return self._add_builder_step_impl(
                custom_sym,
                defer_updates=defer_updates,
            )
        except Exception as exc:
            self._report_workflow_error("Add Node failed", exc)
            return None

    def _add_builder_step_impl(self, custom_sym=None, *, defer_updates: bool = False):
        """Add a function/capability as a node in the pipeline graph.

        This intentionally bypasses the old Visual Steps / table-card builder.
        The graph is the composer now; wf_builder_steps is kept only as the
        lightweight backing list used by codegen/save paths.
        """
        import copy

        if isinstance(custom_sym, bool):
            custom_sym = None

        if custom_sym is not None:
            sym = copy.deepcopy(custom_sym)
        else:
            selected = self.wf_build_func_box.currentData()
            if isinstance(selected, dict):
                sym = copy.deepcopy(selected)
            elif selected is None:
                self._report_workflow_builder_event("No function selected for Add Node.")
                return None
            else:
                try:
                    idx = int(selected)
                except Exception:
                    self._report_workflow_builder_event("Selected function is not a valid node candidate.")
                    return None
                if idx < 0 or idx >= len(getattr(self, "all_discovered_symbols", []) or []):
                    self._report_workflow_builder_event("Selected function index is stale. Refreshing function filter.")
                    self.filter_discovered_symbols(
                        self.wf_build_func_filter.text() if hasattr(self, "wf_build_func_filter") else "")
                    return None
                sym = copy.deepcopy(self.all_discovered_symbols[idx])

        if sym.get("kind") == "class":
            params = self._extract_init_params(sym.get("source", ""))
        else:
            params = sym.get("params", []) or []

        outputs = self._normalized_builder_outputs(sym)

        file_path_lower = (sym.get("file_path", "") or "").lower()
        if "maya" in file_path_lower:
            dcc_tag = "[MAYA]"
        elif "unreal" in file_path_lower:
            dcc_tag = "[UNREAL]"
        elif "blender" in file_path_lower:
            dcc_tag = "[BLENDER]"
        elif "substance" in file_path_lower:
            dcc_tag = "[SUBSTANCE]"
        elif "unity" in file_path_lower:
            dcc_tag = "[UNITY]"
        elif "motionbuilder" in file_path_lower or "mobu" in file_path_lower:
            dcc_tag = "[MOTIONBUILDER]"
        else:
            dcc_tag = "[GENERAL]"

        step_data = {
            "widget": None,
            "symbol": sym,
            "params": params,
            "outputs": outputs,
            "table": None,
            "outputs_table": None,
            "header_lbl": None,
            "dcc_tag": dcc_tag,
            "literal_values": {},
        }

        self.wf_builder_steps.append(step_data)
        self._sync_builder_step_to_graph(
            step_data,
            emit_signals=not defer_updates,
            push_undo=not defer_updates,
        )
        if not defer_updates and getattr(self, "wf_node_view", None) is None:
            self.update_builder_code_preview()

        if not defer_updates:
            try:
                self._report_workflow_builder_event(f"Added node: {sym.get('name', 'unnamed')}")
            except Exception:
                pass
        return step_data

    def update_step_connections_list(self, step_num, conn_list):
        conn_list.clear()

        if step_num < 1 or step_num - 1 >= len(self.wf_builder_steps):
            return
        step = self.wf_builder_steps[step_num - 1]
        params_table = step["table"]

        incoming = []
        for r in range(params_table.rowCount()):
            param_name_item = params_table.item(r, 0)
            cell_widget = params_table.cellWidget(r, 1)
            if param_name_item and cell_widget:
                p_name = param_name_item.text()
                conn_combo = cell_widget.findChild(QComboBox)
                conn_check = cell_widget.findChild(QCheckBox)

                if conn_check and conn_check.isChecked():
                    p_val = self._builder_combo_connection_value(conn_combo)
                    if p_val.startswith("$step"):
                        ref = p_val[len("$step"):].strip()
                        if "." in ref:
                            prev_step_num, out_var = ref.split(".", 1)
                            incoming.append(
                                f"[Incoming] Parameter '{p_name}' <- Step {prev_step_num} -> {out_var}"
                            )
                        else:
                            prev_step_num = ref
                            incoming.append(
                                f"[Incoming] Parameter '{p_name}' <- Step {prev_step_num} -> {out_var}"
                            )

        if incoming:
            for item in incoming:
                conn_list.addItem(item)
        else:
            conn_list.addItem(
                "No incoming connections (all parameters use literal values)."
            )

        outgoing = []
        for idx, other_step in enumerate(self.wf_builder_steps, start=1):
            if idx <= step_num:
                continue
            other_table = other_step["table"]
            other_sym = other_step["symbol"]

            for r in range(other_table.rowCount()):
                param_name_item = other_table.item(r, 0)
                cell_widget = other_table.cellWidget(r, 1)
                if param_name_item and cell_widget:
                    p_name = param_name_item.text()
                    conn_combo = cell_widget.findChild(QComboBox)
                    conn_check = cell_widget.findChild(QCheckBox)

                    if conn_check and conn_check.isChecked():
                        p_val = self._builder_combo_connection_value(conn_combo)
                        if p_val == f"$step{step_num}" or p_val.startswith(
                                f"$step{step_num}."
                        ):
                            ref = p_val[len("$step"):].strip()
                            out_var = ref.split(".", 1)[1] if "." in ref else "result"
                            outgoing.append(
                                f"[Outgoing] Output '{out_var}' -> Step {idx} ({other_sym.get('name')}) Parameter '{p_name}'"
                            )

        if outgoing:
            conn_list.addItem("")
            for item in outgoing:
                conn_list.addItem(item)
        else:
            conn_list.addItem("")
            conn_list.addItem(
                "No outgoing connections (no subsequent steps link to this output)."
            )

    def remove_builder_step(self, step_widget):
        target_idx = -1
        for idx, step in enumerate(self.wf_builder_steps):
            if step["widget"] == step_widget:
                target_idx = idx
                break

        if target_idx >= 0:
            connection_records = self._builder_connection_records()
            step = self.wf_builder_steps.pop(target_idx)
            step["widget"].setParent(None)
            step["widget"].deleteLater()
            self._renumber_builder_steps()
            self._restore_builder_connection_records(connection_records)
            for idx in range(1, len(self.wf_builder_steps) + 1):
                self._refresh_builder_output_consumers(idx)

            self._rebuild_pipeline_graph_from_steps()
            # Update code preview
            self.update_builder_code_preview()

    def move_builder_step(self, step_widget, direction):
        current_idx = self._builder_step_index_for_widget(step_widget) - 1
        if current_idx < 0:
            return
        new_idx = current_idx + direction
        if new_idx < 0 or new_idx >= len(self.wf_builder_steps):
            return

        connection_records = self._builder_connection_records()
        step = self.wf_builder_steps.pop(current_idx)
        self.wf_builder_steps.insert(new_idx, step)

        self.wf_steps_layout.removeWidget(step["widget"])
        self.wf_steps_layout.insertWidget(new_idx, step["widget"])

        self._renumber_builder_steps()
        self._restore_builder_connection_records(connection_records)
        for idx in range(1, len(self.wf_builder_steps) + 1):
            self._refresh_builder_output_consumers(idx)
        self._rebuild_pipeline_graph_from_steps()
        self.update_builder_code_preview()

    def update_builder_code_preview(self, force: bool = False):
        if getattr(self, "_pipeline_graph_bulk_loading", False) and not force:
            return
        wf_name = getattr(self, "wf_build_name", None)
        if not wf_name:
            return
        if getattr(self, "_workflow_python_manually_edited", False) and not force:
            return
        name_str = wf_name.text().strip() or "unnamed_workflow"
        goal_str = self.wf_build_goal.text().strip()
        host_str = "cross_dcc"

        # Prefer the node graph as the source of truth when it exists.
        # This reconnects live graph edits, graph order, links, and attribute literals
        # directly to the Python Code tab. The older table-based generator remains
        # below as a fallback for builds without the graph widgets.
        view = getattr(self, "wf_node_view", None)
        if view is not None:
            try:
                from tech_connector.services.workflow_codegen_service import generate_pipeline_code_from_graph
                composed_code = generate_pipeline_code_from_graph(
                    name_str,
                    goal_str,
                    getattr(self, "wf_builder_steps", []) or [],
                    view=view,
                )
                self._last_workflow_generated_code = composed_code
                if hasattr(self, "wf_builder_code_edit"):
                    if self.wf_builder_code_edit.toPlainText() == composed_code:
                        self._workflow_python_manually_edited = False
                        self._set_pipeline_python_warning("")
                        return
                    cursor = self.wf_builder_code_edit.textCursor()
                    self._updating_workflow_python_from_graph = True
                    previous_signal_state = self.wf_builder_code_edit.blockSignals(True)
                    try:
                        self.wf_builder_code_edit.setPlainText(composed_code)
                        self.wf_builder_code_edit.setTextCursor(cursor)
                    finally:
                        self.wf_builder_code_edit.blockSignals(previous_signal_state)
                        self._updating_workflow_python_from_graph = False
                    self._workflow_python_manually_edited = False
                    self._set_pipeline_python_warning("")
                return
            except Exception as exc:
                try:
                    self._report_workflow_builder_event(f"Graph code generation fell back to table builder: {exc}")
                except Exception:
                    pass

        roots = self.project_roots() if hasattr(self, "project_roots") else []
        project_root = Path(roots[0]) if roots else Path(".")

        lines = []
        lines.append(f'"""Generated pipeline: {name_str}')
        if goal_str:
            lines.append(f"Goal: {goal_str}")
        lines.append('"""\n')
        lines.append("import sys")
        lines.append("import traceback\n")

        func_args = []
        step_calls = []

        for idx, step in enumerate(self.wf_builder_steps, start=1):
            sym = step["symbol"]
            params_table = step["table"]

            file_path = Path(sym.get("file_path", ""))
            try:
                rel_path = None
                for root in self.all_roots():
                    try:
                        rel_path = file_path.relative_to(Path(root))
                        break
                    except ValueError:
                        pass
                if not rel_path:
                    rel_path = file_path.relative_to(project_root)
                module_dotted = ".".join(rel_path.with_suffix("").parts)
            except Exception:
                module_dotted = file_path.stem

            func_name = sym.get("name", "unnamed")
            kind = sym.get("kind", "function")

            arg_mappings = []

            for r in range(params_table.rowCount()):
                param_name_item = params_table.item(r, 0)
                cell_widget = params_table.cellWidget(r, 1)

                if param_name_item and cell_widget:
                    p_name = param_name_item.text()

                    val_edit = cell_widget.findChild(QLineEdit)
                    conn_combo = cell_widget.findChild(QComboBox)
                    conn_check = cell_widget.findChild(QCheckBox)

                    if conn_check and conn_check.isChecked():
                        p_val = self._builder_combo_connection_value(conn_combo)
                    else:
                        p_val = val_edit.text().strip() if val_edit else ""

                    if p_val.startswith("$step"):
                        # Format: $step{n} or $step{n}.{var_name}
                        ref = p_val[
                              len("$step"):
                              ].strip()  # e.g. "1" or "1.body_joint_map"
                        arg_mappings.append(
                            f"{p_name}={self._builder_step_ref_expr(ref)}"
                        )
                    else:
                        wrapper_arg_name = f"step{idx}_{p_name}"
                        try:
                            import ast

                            parsed_val = ast.literal_eval(p_val) if p_val else None
                        except Exception:
                            parsed_val = p_val if p_val else None

                        default_repr = (
                            repr(parsed_val) if parsed_val is not None else "None"
                        )
                        func_args.append(f"{wrapper_arg_name}={default_repr}")
                        arg_mappings.append(f"{p_name}={wrapper_arg_name}")

            step_calls.append((idx, module_dotted, func_name, kind, arg_mappings))

        from tech_connector.services.workflow_service import GITHUB_INGEST_FUNCTION_SUFFIX, slugify

        composed_func_name = f"{slugify(name_str)}{GITHUB_INGEST_FUNCTION_SUFFIX}"

        args_str = ", ".join(func_args)
        lines.append(f"def {composed_func_name}({args_str}):")
        lines.append("    results = {}")

        for idx, mod_path, name, kind, arg_mappings in step_calls:
            lines.append(f"    # Step {idx}: {mod_path}.{name} ({kind})")
            lines.append(f"    try:")
            lines.append(f"        import {mod_path}")
            lines.append(f"        import importlib")
            lines.append(f"        importlib.reload({mod_path})")

            lines.append(f"        target = getattr({mod_path}, '{name}')")

            args_mapping_str = ", ".join(arg_mappings)
            if kind == "class":
                lines.append(f"        # Instantiate class")
                lines.append(f"        step{idx}_result = target({args_mapping_str})")
            else:
                lines.append(f"        step{idx}_result = target({args_mapping_str})")

            # Unpack tuple results into named output dict for downstream steps
            step_sym = self.wf_builder_steps[idx - 1]["symbol"]
            step_outputs = self._normalized_builder_outputs(step_sym)
            if len(step_outputs) > 1:
                out_names = [o["name"] for o in step_outputs]
                unpack_str = ", ".join(out_names)
                lines.append(f"        # Unpack outputs: {unpack_str}")
                lines.append(f"        try:")
                lines.append(
                    f"            ({unpack_str},) = (step{idx}_result if isinstance(step{idx}_result, (list, tuple)) else [step{idx}_result])"
                )
                lines.append(
                    f"            step{idx}_outputs = {{{', '.join(repr(n) + ': ' + n for n in out_names)}}}"
                )
                lines.append(f"        except (TypeError, ValueError):")
                lines.append(
                    f"            step{idx}_outputs = {{'result': step{idx}_result}}"
                )
            else:
                out_name = step_outputs[0]["name"] if step_outputs else "result"
                lines.append(
                    f"        step{idx}_outputs = {{'{out_name}': step{idx}_result}}"
                )

            lines.append(f"        results['step{idx}'] = step{idx}_result")
            lines.append(f"    except Exception as e:")
            lines.append(f"        print(f'Step {idx} failed: {{e}}')")
            lines.append(f"        traceback.print_exc()")
            lines.append(f"        raise e\n")

        if step_calls:
            lines.append(f"    return results['step{len(step_calls)}']")
        else:
            lines.append("    return None")

        composed_code = "\n".join(lines)
        self._last_workflow_generated_code = composed_code
        if hasattr(self, "wf_builder_code_edit"):
            self._updating_workflow_python_from_graph = True
            self.wf_builder_code_edit.blockSignals(True)
            self.wf_builder_code_edit.setPlainText(composed_code)
            self.wf_builder_code_edit.blockSignals(False)
            self._updating_workflow_python_from_graph = False
            self._workflow_python_manually_edited = False

    def _save_pipeline_direct_fallback(self, project_root, composed_code, goal, slots, workflow_links, selected_symbols, host):
        """Last-resort save path so the builder always writes a visible pipeline."""
        import ast
        import json
        from pathlib import Path

        root = Path(project_root).expanduser().resolve()
        name_text = self.wf_build_name.text().strip() if hasattr(self, "wf_build_name") else "pipeline"
        slug = self._pipeline_safe_slug(name_text, "pipeline")
        function_name = self._pipeline_function_name_from_code(composed_code, slug)
        save_host = (host or self._infer_pipeline_host_from_builder() or "cross_dcc").lower()
        workflows_dir = root / "workflows" / save_host
        workflows_dir.mkdir(parents=True, exist_ok=True)
        py_path = workflows_dir / f"{slug}.py"
        manifest_path = workflows_dir / f"{slug}.workflow.json"
        py_path.write_text(composed_code or "", encoding="utf-8")
        manifest = {
            "host": save_host,
            "function": function_name,
            "module": "",
            "code_path": str(py_path),
            "goal": goal or "",
            "slots": slots or {},
            "workflow_links": workflow_links or [],
            "selected_capabilities": selected_symbols or [],
            "selected_items": selected_symbols or [],
            "naming": {"original_function": function_name, "slug": slug},
        }
        manifest_path.write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
        class SavedFallback:
            pass
        saved = SavedFallback()
        saved.manifest_path = manifest_path
        saved.module_path = py_path
        saved.test_path = root / "tests" / f"test_workflow_{save_host}_{slug}.py"
        saved.function_path = function_name
        return saved

