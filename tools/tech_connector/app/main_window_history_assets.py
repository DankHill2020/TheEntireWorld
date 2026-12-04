"""Main application window — thin orchestration layer."""

from __future__ import annotations

from __future__ import annotations

from __future__ import annotations

import os
import sys
from pathlib import Path

from tech_connector.path_bootstrap import ensure_tools_root_on_path

ensure_tools_root_on_path(__file__)

import json
import re
import time

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import (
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
    QVBoxLayout,
    QWidget,
)


from tech_connector.models.constants import (

    DCC_TOOL_PACKAGE_DIRS,
    DEFAULT_CONFIGS,
    EXTERNAL_TOOLS_DIR,

    HISTORY_DIR,
    IMAGE_DIR,

    TOOLS_ROOT,
    project_index_db_path,
)

from tech_connector.services.model_provider_service import (
    PROVIDERS,
    credential_requirement_for_model,

    provider_setup_notes,
    provider_setup_url,
)
from tech_connector.services.ollama_service import (

    as_mcphost_model,

)

from tech_connector.services.settings_service import best_config
from tech_connector.ui.first_run_dialog import FirstRunDialog
from tech_connector.ui.chat_worker_dialogs import CredentialsPromptDialog
from tech_connector.ui.unreal_editor_dialogs import WebImportDialog
from tech_connector.ui.design_system import set_ui_role
from tech_connector.ui.icons import configure_button

from tech_connector.services.knowledge_background_service import KnowledgeBuildWorker, KnowledgeBuildPhase


class BlenderLabMcpInstallWorker(QThread):
    completed = Signal(dict)
    failed = Signal(str)

    def __init__(self, python_command: str, parent=None):
        super().__init__(parent)
        self.python_command = python_command

    def run(self):
        try:
            from tech_connector.services.blender_lab_mcp_service import (
                install_blender_lab_mcp,
            )

            self.completed.emit(install_blender_lab_mcp(
                python_command=self.python_command,
            ))
        except Exception as exc:
            self.failed.emit(str(exc))



# Compatibility imports that the original monolithic file referenced indirectly.
try:
    from tech_connector.services.model_provider_service import should_use_local_runtime
except Exception:
    def should_use_local_runtime(model, settings):
        return True



class MainWindowHistoryAssetsMixin:
    def show_first_run(self):
        previous_roots = tuple(self.project_roots())
        dlg = FirstRunDialog(self.settings, self)
        if dlg.exec():
            self.service.reload_settings()
            self.settings = self.service.settings
            self.append("\n[Project directories updated.]\n")
            try:
                if hasattr(self, "confirm_and_run_first_time_dcc_installers"):
                    self.confirm_and_run_first_time_dcc_installers()
            except Exception as exc:
                self.append(f"\n[DCC Setup] First-time installer launch failed: {exc}\n")
            self.refresh_project_tree_fast()
            self.update_project_header(check_vcs=False)
            scope_changed = tuple(self.project_roots()) != previous_roots
            first_index = self.settings.get("auto_index_on_first_run") and not project_index_db_path().exists()
            if scope_changed or first_index:
                worker = getattr(self, "index_worker", None)
                if worker and worker.isRunning():
                    self._project_scope_reindex_pending = True
                else:
                    QTimer.singleShot(50, self.build_index)

    def install_components(self):
        try:
            cfg = self.service.install_components()
            self.append(
                f"\n[Installed Knowledge v2 and quiet Maya MCP. Updated config: {cfg}]\n"
            )
            self.config_box.setEditText(cfg)
        except Exception as e:
            QMessageBox.critical(self, "Install failed", str(e))

    def trigger_web_import(
        self,
        initial_query="",
        workflow_goal="",
        auto_search=False,
        auto_select_after_search=False,
    ):
        dialog = WebImportDialog(
            self,
            initial_query=initial_query,
            workflow_goal=workflow_goal,
            auto_search=auto_search,
            auto_select_after_search=auto_select_after_search,
        )
        if dialog.exec_() == QDialog.Accepted:
            if dialog.ingested_path:
                self.append(
                    f"\n[Import] Repository successfully ingested into: {dialog.ingested_path}\n"
                )
                self.refresh_project_tree_fast()
                self.append(
                    "[Import] Re-indexing workspace database to include imported files...\n"
                )
                self.build_index()
            if dialog.composed_code.strip():
                composed_prompt = (
                    "Review and apply this composed workflow function to the appropriate project file(s). "
                    "Preserve the selected workflow intent and use normal project-change review before writing files.\n\n"
                    f"{dialog.composed_code.strip()}"
                )
                self.input.setText(composed_prompt)
                self.append(
                    "[Composer] Inserted composed workflow into the chat input for review/application.\n"
                )
        else:
            self.append(
                "\n[Source Mode] Web import canceled. Performing deeper local analysis...\n"
            )
            self.settings["last_search_cancelled"] = True
            self.service.save_settings()

    def populate_add_to_workflow_menu(self, menu, payload):
        menu.clear()
        new_action = menu.addAction("New Workflow")
        new_action.triggered.connect(
            lambda _checked=False, p=dict(payload): self.add_artifact_to_workflow(p)
        )
        menu.addSeparator()

        if not hasattr(self, "loaded_workflows"):
            loading = menu.addAction("Loading saved pipelines...")
            loading.setEnabled(False)

            def hydrate():
                started = time.perf_counter()
                self.refresh_workflows_list()
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                if elapsed_ms > 80 and hasattr(self, "record_ui_diagnostic_event"):
                    self.record_ui_diagnostic_event(
                        "menu_hydrate",
                        {"menu": "add_to_workflow", "section": "refresh_workflows", "duration_ms": elapsed_ms},
                    )
                self.populate_add_to_workflow_menu(menu, payload)

            QTimer.singleShot(0, hydrate)
            return
        if not getattr(self, "loaded_workflows", {}):
            menu.addAction("No saved workflows found").setEnabled(False)
            return

        for manifest_path, data in sorted(
                self.loaded_workflows.items(), key=lambda item: item[1].get("function", "")
        ):
            label = (
                    data.get("naming", {}).get("original_function")
                    or data.get("function")
                    or Path(manifest_path).stem
            )
            host = data.get("host", "")
            action = menu.addAction(f"{label} [{host}]")
            action.triggered.connect(
                lambda _checked=False, p=dict(payload), manifest=manifest_path: (
                    self.add_artifact_to_workflow(p, manifest)
                )
            )

    def add_artifact_to_workflow(self, payload, manifest_path=None):
        title = (payload or {}).get("title", "Workflow Reference")
        source = (payload or {}).get("source", "Tech Connector")
        content = (payload or {}).get("content", "").strip()
        if not content:
            QMessageBox.information(
                self, "No Content", "There is no content to add to a workflow."
            )
            return

        self.workspace_tabs.setCurrentIndex(3)
        if manifest_path:
            self.refresh_workflows_list()
            for idx in range(self.workflows_list.count()):
                item = self.workflows_list.item(idx)
                if item.data(Qt.UserRole) == manifest_path:
                    self.workflows_list.setCurrentItem(item)
                    self.load_selected_workflow_to_builder()
                    break
            else:
                QMessageBox.warning(
                    self,
                    "Workflow Not Found",
                    "The selected workflow could not be loaded.",
                )
                return
        else:
            self.start_new_workflow_builder()
            safe_name = (
                    re.sub(r"[^A-Za-z0-9_]+", "_", title).strip("_").lower()
                    or "workflow_reference"
            )
            self.wf_build_name.setText(safe_name[:64])

        existing_goal = self.wf_build_goal.toPlainText().strip()
        note = f"[{source}] {title}"
        if note not in existing_goal:
            self.wf_build_goal.setPlainText(
                (existing_goal + "\n\n" if existing_goal else "") + note
            )

        comment_lines = [f"1 Workflow reference from {source}: {title}"]
        comment_lines.extend(
            f"1 {line}" if line.strip() else "1" for line in content.splitlines()
        )
        current_code = self.wf_builder_code_edit.toPlainText().rstrip()
        self.wf_builder_code_edit.setPlainText(
            (current_code + "\n\n" if current_code else "") + "\n".join(comment_lines)
        )
        self.wf_builder_tabs.setCurrentIndex(1)
        self.append(f"\n[Workflow] Added '{title}' as workflow reference context.\n")

    def refresh_editor_answer_workflow_menu(self):
        if not hasattr(self, "add_editor_answer_workflow_menu"):
            return
        payload = getattr(self, "last_editor_assist_payload", None)
        self.populate_add_to_workflow_menu(
            self.add_editor_answer_workflow_menu, payload or {}
        )

    def should_open_github_import_for_prompt(self, text):
        if not bool(self.settings.get("search_github_tools_when_composing", False)):
            return False
        lower = (text or "").lower()
        import re

        if "github.com/" in lower or (
                re.search(r"\b[a-zA-Z0-9_-]+/[a-zA-Z0-9_-]+\b", lower) and "github" in lower
        ):
            return True
        wants_tool_source = any(
            phrase in lower
            for phrase in [
                "ingest a tool",
                "ingest tool",
                "import a tool",
                "find a tool",
                "github tool",
                "third party tool",
                "third-party tool",
                "external tool",
            ]
        )
        wants_composition = any(
            word in lower
            for word in [
                "compose",
                "combine",
                "chain",
                "workflow",
                "hook it",
                "connect",
                "orchestrate",
            ]
        )
        return wants_tool_source or ("github" in lower and wants_composition)

    def has_internal_workflow_matches_for_prompt(self, text):
        try:
            from tech_connector.services.external_tool_service import rank_symbols
            from tech_connector.services.tool_discovery_service import list_internal_functions

            roots = self.project_roots() if hasattr(self, "project_roots") else []
            ranked = rank_symbols(list_internal_functions(roots), text or "", limit=5)
            return any(int(item.get("score") or 0) > 0 for item in ranked)
        except Exception:
            return False

    def should_offer_research_for_unknown_dcc_request(self, text, prompt_route_decision=None):
        lower = (text or "").lower()
        host_terms = (
            "unreal", "ue5", "ue4", "maya", "blender", "houdini",
            "motionbuilder", "motion builder", "substance painter", "unity",
        )
        if not any(term in lower for term in host_terms):
            return False
        if not any(
            term in lower
            for term in (
                "create", "make", "build", "implement", "add", "setup", "set up",
                "develop", "script", "tool", "plugin", "api", "node", "blueprint",
                "material", "shader", "rig", "animation", "workflow", "pipeline",
            )
        ):
            return False

        decision = (
            prompt_route_decision.to_dict()
            if hasattr(prompt_route_decision, "to_dict")
            else (prompt_route_decision or {})
        )
        route = str(decision.get("route") or "")
        execution_route = str(decision.get("execution_route") or "")
        target = str(decision.get("target_identifier") or decision.get("callable_name") or "")
        unknown_target = not target or target in {"llm_fallback", "unknown"}
        routed_to_dcc = (
            route in {"dcc_execute", "dcc_prototype", "unreal_operation", "action_graph"}
            or execution_route in {"dcc.execution_pipeline", "dcc.prototype_pipeline", "unreal.capability_pipeline"}
        )
        return bool(routed_to_dcc and unknown_target and not self.has_internal_workflow_matches_for_prompt(text))

    def build_index(self, full: bool = False):
        """Refresh stale searchable index files first, then rebuild graph only if needed."""
        worker = getattr(self, "index_worker", None)
        if worker and worker.isRunning():
            QMessageBox.information(
                self, "Index running", "Knowledge indexing is already running in the background."
            )
            return

        try:
            self.service.install_components()
        except Exception as exc:
            self.append(f"\n[Knowledge] Component install/update warning: {exc}\n")

        roots = []
        try:
            roots = self.project_roots()
        except Exception:
            roots = []

        if hasattr(self, "index_progress"):
            self.index_progress.setRange(0, 0)
        if hasattr(self, "index_status"):
            self.index_status.setText("Knowledge: full index rebuild..." if full else "Knowledge: bootstrapping files/symbols...")
        self.set_card("knowledge", "busy", "Full index rebuild" if full else "Bootstrapping symbols")

        self._knowledge_worker_phase = KnowledgeBuildPhase.FULL_REBUILD if full else KnowledgeBuildPhase.BOOTSTRAP_SYMBOLS
        self.index_worker = KnowledgeBuildWorker(
            project_roots=roots,
            phase=self._knowledge_worker_phase,
            parent=self,
        )
        self.index_worker.status.connect(self.on_knowledge_build_status)
        self.index_worker.progress.connect(self.on_index_progress)
        self.index_worker.finished_ok.connect(self.on_index_finished)
        self.index_worker.start()

    def build_full_index(self):
        """Explicit nuclear option for repairing a badly stale or corrupted index."""
        return self.build_index(full=True)

    def on_knowledge_build_status(self, status):
        label = f"Knowledge: {status}"
        if hasattr(self, "index_status"):
            self.index_status.setText(label)
        if status.lower() == "dependency graph":
            self.set_card("knowledge", "busy", "Graph building")
        elif status.lower() == "ready":
            self.set_card("knowledge", "ok", "Index + graph ready")
        else:
            self.set_card("knowledge", "busy", status)

    def on_index_progress(self, current=0, total=0, label="Indexing"):
        if not hasattr(self, "index_status"):
            return
        if total:
            self.index_status.setText(f"Knowledge: {label} {current}/{total}")
        elif current:
            self.index_status.setText(f"Knowledge: {label} updated {current}")
        else:
            self.index_status.setText(f"Knowledge: {label}...")

    def on_index_finished(self, ok, msg):
        phase = getattr(self, "_knowledge_worker_phase", "")

        if hasattr(self, "index_progress"):
            self.index_progress.setRange(0, 1)
            self.index_progress.setValue(1 if ok else 0)

        self.append(f"\n[Knowledge] {msg}\n")

        if getattr(self, "_project_scope_reindex_pending", False):
            self._project_scope_reindex_pending = False
            QTimer.singleShot(500, self.build_index)
            return

        if phase == KnowledgeBuildPhase.BOOTSTRAP_SYMBOLS:
            if ok:
                self.settings["multi_root_index_version"] = 1
                self.settings["multi_root_index_pending"] = False
                self.service.save_settings()
                if hasattr(self, "index_status"):
                    self.index_status.setText("Knowledge: symbols ready; rich search queued")
                self.set_card("knowledge", "busy", "Symbols ready / search queued")
                QTimer.singleShot(250, self.build_rich_index_only)
            else:
                if hasattr(self, "index_status"):
                    self.index_status.setText("Knowledge: bootstrap failed")
                self.set_card("knowledge", "bad", "Bootstrap failed")
            return

        if phase == KnowledgeBuildPhase.QUICK_INDEX:
            if ok:
                updated = 0
                try:
                    updated = int(getattr(self.index_worker, "summary_metrics", {}).get("Updated files", 0))
                except Exception:
                    updated = 0
                if updated <= 0:
                    if hasattr(self, "index_status"):
                        self.index_status.setText("Knowledge: index already current")
                    self.set_card("knowledge", "ok", "Index current")
                    return
                if hasattr(self, "index_status"):
                    self.index_status.setText("Knowledge: index ready; graph queued")
                self.set_card("knowledge", "busy", "Index ready / graph queued")
                # Start the heavier graph after the UI has a moment to repaint.
                QTimer.singleShot(700, self.build_dependency_graph_only)
            else:
                if hasattr(self, "index_status"):
                    self.index_status.setText("Knowledge: quick index failed")
                self.set_card("knowledge", "bad", "Index failed")
            return

        if phase == KnowledgeBuildPhase.DEPENDENCY_GRAPH:
            if ok:
                if hasattr(self, "index_status"):
                    self.index_status.setText("Knowledge: index + graph ready")
                self.set_card("knowledge", "ok", "Index + graph ready")
            else:
                # The search index is still usable even if graph analysis failed.
                if hasattr(self, "index_status"):
                    self.index_status.setText("Knowledge: index ready; graph failed")
                self.set_card("knowledge", "warn", "Index ready / graph failed")
            return

        if hasattr(self, "index_status"):
            self.index_status.setText("Knowledge: ready" if ok else "Knowledge: failed")
        self.set_card(
            "knowledge", "ok" if ok else "bad", "Index + graph ready" if ok else "Index failed"
        )

    def build_rich_index_only(self):
        """Complete chunks/search tables after the first-pass symbol bootstrap."""
        worker = getattr(self, "index_worker", None)
        if worker and worker.isRunning():
            QMessageBox.information(self, "Index running", "Knowledge work is already running.")
            return
        roots = []
        try:
            roots = self.project_roots()
        except Exception:
            roots = []
        self.set_card("knowledge", "busy", "Rich search building")
        if hasattr(self, "index_progress"):
            self.index_progress.setRange(0, 0)
        if hasattr(self, "index_status"):
            self.index_status.setText("Knowledge: building rich search tables...")
        self._knowledge_worker_phase = KnowledgeBuildPhase.QUICK_INDEX
        self.index_worker = KnowledgeBuildWorker(
            project_roots=roots,
            phase=KnowledgeBuildPhase.QUICK_INDEX,
            parent=self,
        )
        self.index_worker.status.connect(self.on_knowledge_build_status)
        self.index_worker.progress.connect(self.on_index_progress)
        self.index_worker.finished_ok.connect(self.on_index_finished)
        self.index_worker.start()

    def build_dependency_graph_only(self):
        """Rebuild only the graph from the existing index. Useful after a quick index."""
        worker = getattr(self, "index_worker", None)
        if worker and worker.isRunning():
            QMessageBox.information(self, "Index running", "Knowledge work is already running.")
            return
        roots = []
        try:
            roots = self.project_roots()
        except Exception:
            roots = []
        self.set_card("knowledge", "busy", "Graph building")
        if hasattr(self, "index_progress"):
            self.index_progress.setRange(0, 0)
        if hasattr(self, "index_status"):
            self.index_status.setText("Knowledge: rebuilding dependency graph...")
        self._knowledge_worker_phase = KnowledgeBuildPhase.DEPENDENCY_GRAPH
        self.index_worker = KnowledgeBuildWorker(
            project_roots=roots,
            phase=KnowledgeBuildPhase.DEPENDENCY_GRAPH,
            parent=self,
        )
        self.index_worker.status.connect(self.on_knowledge_build_status)
        self.index_worker.progress.connect(self.on_index_progress)
        self.index_worker.finished_ok.connect(self.on_index_finished)
        self.index_worker.start()

    def attach_images(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "Attach images", "", "Images (*.png *.jpg *.jpeg *.webp *.bmp)"
        )
        self.attached_images.extend(files)
        self.update_image_label()

    def paste_image_from_clipboard(self):
        cb = QGuiApplication.clipboard()
        mime = cb.mimeData()
        saved = []
        if mime.hasImage():
            image = cb.image()
            if not image.isNull():
                path = IMAGE_DIR / f"clipboard_{time.strftime('%Y%m%d_%H%M%S')}.png"
                image.save(str(path), "PNG")
                saved.append(str(path))
        if saved:
            self.attached_images.extend(saved)
            self.update_image_label()
            self.append(f"\n[Attached pasted image: {Path(saved[0]).name}]\n")

    def update_image_label(self):
        self.image_label.setText(
            "Attached images: "
            + (
                "; ".join(Path(p).name for p in self.attached_images)
                if self.attached_images
                else "none"
            )
        )

    def _thread_history_title(self, session=None):
        """Derive a readable title from the latest substantive user request."""
        candidates = []
        for message in list(session or self.current_session or []):
            if not isinstance(message, dict):
                continue
            role = str(message.get("role") or "").lower()
            if "user" not in role:
                continue
            content = self._history_content_to_text(message.get("content", ""))
            content = re.sub(r"\s+", " ", content).strip()
            if len(content) >= 12:
                candidates.append(content)

        title = candidates[-1] if candidates else "New Conversation"
        title = re.sub(
            r"^(?:please\s+|can\s+we\s+|could\s+we\s+|let(?:'s|s)\s+|"
            r"i\s+(?:also\s+)?think\s+|i(?:'d|\s+would)\s+like\s+(?:to\s+)?|"
            r"we\s+(?:also\s+)?need\s+to\s+)",
            "",
            title,
            flags=re.IGNORECASE,
        ).strip(" .,:;-")
        title = re.split(r"(?:\.\.\.|[.!?]\s)", title, maxsplit=1)[0].strip()
        if len(title) > 72:
            title = title[:72].rsplit(" ", 1)[0].rstrip(" .,:;-")
        return title[:1].upper() + title[1:] if title else "New Conversation"

    def _thread_history_filename(self, session=None):
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        title = self._thread_history_title(session)
        slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")
        if len(slug) > 64:
            slug = slug[:64].rsplit("_", 1)[0]
        return f"chat_{timestamp}_{slug or 'conversation'}.json"

    def _history_display_name(self, path):
        match = re.match(
            r"^chat_(\d{8})_(\d{6})(?:_(.+))?$",
            path.stem,
            flags=re.IGNORECASE,
        )
        if not match:
            return path.stem.replace("_", " ").strip().title()
        date_text, time_text, slug = match.groups()
        if slug:
            return slug.replace("_", " ").strip().title()
        try:
            parsed = time.strptime(date_text + time_text, "%Y%m%d%H%M%S")
            return time.strftime("Conversation - %b %d, %Y %I:%M %p", parsed)
        except ValueError:
            return path.stem

    def _history_item_filename(self, item):
        if item is None:
            return ""
        stored = item.data(Qt.UserRole)
        if stored is not None:
            return str(stored)
        return str(item.text() or "")

    def refresh_history(self):
        started = time.perf_counter()
        from tech_connector.ui.chat_history_model import (
            apply_history_metadata,
            filter_history_entries,
            load_history_metadata,
            load_chat_history_entry,
            select_history_paths,
        )

        self.history.clear()
        query = ""
        if hasattr(self, "chat_history_search"):
            query = self.chat_history_search.text().strip()

        cache = getattr(self, "_chat_history_entry_cache", {})
        refreshed_cache = {}
        entries = []
        metadata = load_history_metadata(HISTORY_DIR)
        self._chat_history_metadata = metadata
        paths = [
            path
            for path in HISTORY_DIR.glob("chat_*.json")
            if path.is_file()
        ]
        available_history_count = len(paths)
        paths = select_history_paths(paths, metadata, query)
        for path in paths:
            try:
                stat = path.stat()
                signature = (stat.st_mtime_ns, stat.st_size)
            except OSError:
                continue
            cached = cache.get(path.name)
            if cached and cached[0] == signature:
                base_entry = cached[1]
            else:
                base_entry = load_chat_history_entry(path)
            refreshed_cache[path.name] = (signature, base_entry)
            entry = apply_history_metadata(
                base_entry,
                metadata.get(path.name),
            )
            entries.append(entry)
        self._chat_history_entry_cache = refreshed_cache

        entries.sort(
            key=lambda entry: (entry.pinned, entry.timestamp),
            reverse=True,
        )
        entries = filter_history_entries(entries, query)
        if not entries:
            empty_label = (
                "No conversations match your search"
                if query
                else "No saved conversations yet"
            )
            empty = QListWidgetItem(empty_label)
            empty.setData(Qt.UserRole, "")
            empty.setFlags(Qt.NoItemFlags)
            self.history.addItem(empty)
            return

        current_group = ""
        for idx, entry in enumerate(entries[:200]):
            if entry.group != current_group:
                current_group = entry.group
                group_item = QListWidgetItem(current_group.upper())
                group_item.setData(Qt.UserRole, "")
                group_item.setFlags(Qt.NoItemFlags)
                self.history.addItem(group_item)

            if entry.group in {"Today", "Yesterday"}:
                time_label = entry.timestamp.strftime("%I:%M %p").lstrip("0")
            else:
                time_label = entry.timestamp.strftime("%b %d")
            details = [time_label, f"{entry.message_count} messages"]
            if entry.route_label:
                details.append(entry.route_label)
            title = entry.title[:72].rstrip()
            preview = entry.preview[:112].rstrip()
            item = QListWidgetItem(
                f"{title}\n{'  |  '.join(details)}\n{preview}"
            )
            item.setData(Qt.UserRole, entry.filename)
            item.setData(int(Qt.UserRole) + 1, entry.title)
            item.setData(int(Qt.UserRole) + 2, entry.pinned)
            item.setToolTip(
                f"{entry.title}\n\n{entry.preview}\n\n{entry.filename}"
            )
            self.history.addItem(item)
        omitted_count = max(0, available_history_count - 200) if not query else max(0, len(entries) - 200)
        if omitted_count:
            omitted = QListWidgetItem(
                f"{omitted_count} older conversations omitted"
            )
            omitted.setData(Qt.UserRole, "")
            omitted.setFlags(Qt.NoItemFlags)
            self.history.addItem(omitted)
        try:
            from tech_connector.services.ui_performance_service import observe_ui_latency

            observe_ui_latency("history.refresh", (time.perf_counter() - started) * 1000)
        except Exception:
            pass

    def save_history(self):
        if not self.current_session:
            if hasattr(self, "set_live_process"):
                self.set_live_process("Nothing to save yet")
            return
        p = HISTORY_DIR / self._thread_history_filename(self.current_session)
        p.write_text(json.dumps(self.current_session, indent=2), encoding="utf-8")
        if hasattr(self, "_chat_history_entry_cache"):
            self._chat_history_entry_cache.pop(p.name, None)
        self.refresh_history()
        self.append(f"\n[Saved chat: {self._thread_history_title(self.current_session)}]\n")

    def _history_content_to_text(self, content):
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict):
                    parts.append(str(item.get("text") or item.get("content") or item))
                else:
                    parts.append(str(item))
            return "\n".join(part for part in parts if part)
        if content is None:
            return ""
        return str(content)

    def _history_role_label(self, role):
        role_text = str(role or "").strip().lower()
        labels = {
            "assistant": "ASSISTANT",
            "assistant_or_tool_output": "ASSISTANT",
            "tool": "TOOL",
            "system": "SYSTEM",
            "user": "YOU",
        }
        return labels.get(role_text, role_text.upper() or "MESSAGE")

    def _history_session_to_transcript(self, session):
        full_text = []
        for message in session or []:
            if not isinstance(message, dict):
                continue
            role = self._history_role_label(message.get("role", ""))
            content = self._history_content_to_text(message.get("content", ""))
            if not content.strip():
                continue
            full_text.append(f"\n{role}:\n{content}\n")
        return "".join(full_text)

    def new_chat(self):
        if self.current_session:
            self.save_history()
        self.current_session = []
        self.service.current_session = self.current_session
        self.code_snippets = []
        self.service.code_snippets = self.code_snippets
        self.code_list.clear()
        self.output_cleaner.reset()
        if hasattr(self, "clear_visible_chat_state"):
            self.clear_visible_chat_state()
        else:
            self.chat_history_raw = ""
            self.log.clear()
        self.last_user_prompt = ""
        self.last_assistant_output = ""
        self.last_tool_output = ""
        self.service.last_user_prompt = ""
        self.service.last_assistant_output = ""
        self.service.last_tool_output = ""
        self.attached_images = []
        self.service.attached_images = self.attached_images
        if hasattr(self, "attached_files"):
            self.attached_files = []
        if hasattr(self, "update_attachment_strip"):
            self.update_attachment_strip()
        elif hasattr(self, "update_image_label"):
            self.update_image_label()
        if hasattr(self, "input"):
            self.input.clear()
            self.input.setFocus()
        if hasattr(self, "set_live_process"):
            self.set_live_process("New chat ready")

    def load_history_item(self, item):
        filename = self._history_item_filename(item)
        if not filename:
            return
        p = HISTORY_DIR / filename
        try:
            payload = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                payload = payload.get("messages") or payload.get("session") or []
            if not isinstance(payload, list):
                raise ValueError("Conversation file does not contain a message list")
            self.current_session = payload
            self.service.current_session = self.current_session
        except Exception as e:
            self.append(f"\n[History] Error reading history file: {e}\n")
            return

        if hasattr(self, "clear_visible_chat_state"):
            self.clear_visible_chat_state()
        else:
            self.log.clear()
            self.chat_history_raw = ""
        self.code_snippets = []
        self.service.code_snippets = self.code_snippets
        self.code_list.clear()

        self.chat_history_raw = self._history_session_to_transcript(self.current_session)
        if hasattr(self, "_trim_visible_chat_history"):
            self._trim_visible_chat_history()
        if hasattr(self, "extract_code_blocks"):
            self.extract_code_blocks(self.chat_history_raw)
        if hasattr(self, "render_chat_history"):
            self._chat_render_pending_bottom = True
            self.render_chat_history()
        elif hasattr(self, "log"):
            self.log.setPlainText(self.chat_history_raw)
        self.refresh_snippets_list()

    def show_history_context_menu(self, pos):
        from tech_connector.ui.chat_history_model import save_history_metadata

        item = self.history.itemAt(pos)
        filename = self._history_item_filename(item)
        menu = QMenu(self)
        load_act = menu.addAction("Load Chat")
        rename_act = menu.addAction("Rename")
        pinned = bool(item.data(int(Qt.UserRole) + 2)) if item else False
        pin_act = menu.addAction("Unpin" if pinned else "Pin")
        delete_act = menu.addAction("Delete Chat")
        clear_all_act = menu.addAction("Clear All History")

        if not item or not filename:
            load_act.setEnabled(False)
            rename_act.setEnabled(False)
            pin_act.setEnabled(False)
            delete_act.setEnabled(False)

        action = menu.exec(self.history.mapToGlobal(pos))
        if action == load_act and item and filename:
            self.load_history_item(item)
        elif action == rename_act and item and filename:
            current_title = str(item.data(int(Qt.UserRole) + 1) or "")
            title, accepted = QInputDialog.getText(
                self,
                "Rename Conversation",
                "Conversation name:",
                text=current_title,
            )
            title = re.sub(r"\s+", " ", title).strip()
            if accepted and title:
                metadata = dict(getattr(self, "_chat_history_metadata", {}) or {})
                values = dict(metadata.get(filename) or {})
                values["title"] = title[:96]
                metadata[filename] = values
                save_history_metadata(HISTORY_DIR, metadata)
                self._chat_history_entry_cache.pop(filename, None)
                self.refresh_history()
        elif action == pin_act and item and filename:
            metadata = dict(getattr(self, "_chat_history_metadata", {}) or {})
            values = dict(metadata.get(filename) or {})
            values["pinned"] = not pinned
            metadata[filename] = values
            save_history_metadata(HISTORY_DIR, metadata)
            self._chat_history_entry_cache.pop(filename, None)
            self.refresh_history()
        elif action == delete_act and item and filename:
            p = HISTORY_DIR / filename
            try:
                if p.exists():
                    p.unlink()
                if hasattr(self, "_chat_history_entry_cache"):
                    self._chat_history_entry_cache.pop(filename, None)
                metadata = dict(getattr(self, "_chat_history_metadata", {}) or {})
                if filename in metadata:
                    metadata.pop(filename, None)
                    save_history_metadata(HISTORY_DIR, metadata)
                self.refresh_history()
                self.append(f"\n[History] Deleted chat log: {filename}\n")
            except Exception as e:
                QMessageBox.critical(
                    self, "Delete Failed", f"Could not delete history file:\n{e}"
                )
        elif action == clear_all_act:
            if (
                    QMessageBox.question(
                        self,
                        "Clear All History",
                        "Are you sure you want to delete all chat history files?",
                        QMessageBox.Yes | QMessageBox.No,
                    )
                    == QMessageBox.Yes
            ):
                for p in HISTORY_DIR.glob("*.json"):
                    if not p.name.startswith("chat_"):
                        continue
                    try:
                        p.unlink()
                    except Exception:
                        pass
                save_history_metadata(HISTORY_DIR, {})
                self.refresh_history()
                if hasattr(self, "clear_visible_chat_state"):
                    self.clear_visible_chat_state()
                else:
                    self.log.clear()
                    self.chat_history_raw = ""
                self.append("[History] All chat history cleared.\n")

    def refresh_snippets_list(self):
        self.code_snippets = []
        self.code_list.clear()
        from tech_connector.models.constants import CODE_SNIPPETS_DIR

        for idx, p in enumerate(sorted(CODE_SNIPPETS_DIR.glob("*.*"))):
            if idx >= 200:
                self.code_list.addItem("... more snippets omitted at startup ...")
                break
            if p.is_file():
                self.code_snippets.append(str(p.resolve()))
                self.code_list.addItem(p.name)

    def open_selected_snippet_in_editor(self):
        item = self.code_list.currentItem()
        if not item:
            return
        idx = self.code_list.row(item)
        if 0 <= idx < len(self.code_snippets):
            filepath = self.code_snippets[idx]
            self.open_code_file(filepath)

    def show_snippets_context_menu(self, pos):
        item = self.code_list.itemAt(pos)
        menu = QMenu(self)
        open_act = menu.addAction("Open in Editor")
        copy_act = menu.addAction("Copy to Clipboard")
        delete_act = menu.addAction("Delete Snippet")
        clear_all_act = menu.addAction("Clear All Snippets")

        if not item:
            open_act.setEnabled(False)
            copy_act.setEnabled(False)
            delete_act.setEnabled(False)

        action = menu.exec(self.code_list.mapToGlobal(pos))
        if action == open_act and item:
            self.open_selected_snippet_in_editor()
        elif action == copy_act and item:
            idx = self.code_list.row(item)
            if 0 <= idx < len(self.code_snippets):
                try:
                    code = Path(self.code_snippets[idx]).read_text(encoding="utf-8")
                    QGuiApplication.clipboard().setText(code)
                    self.append(f"\n[Snippets] Copied code snippet to clipboard.\n")
                except Exception:
                    pass
        elif action == delete_act and item:
            idx = self.code_list.row(item)
            if 0 <= idx < len(self.code_snippets):
                p = Path(self.code_snippets[idx])
                try:
                    if p.exists():
                        p.unlink()
                    self.refresh_snippets_list()
                    self.append(f"\n[Snippets] Deleted snippet: {p.name}\n")
                except Exception as e:
                    QMessageBox.critical(
                        self, "Delete Failed", f"Could not delete snippet:\n{e}"
                    )
        elif action == clear_all_act:
            if (
                    QMessageBox.question(
                        self,
                        "Clear All Snippets",
                        "Are you sure you want to delete all code snippets?",
                        QMessageBox.Yes | QMessageBox.No,
                    )
                    == QMessageBox.Yes
            ):
                from tech_connector.models.constants import CODE_SNIPPETS_DIR

                for p in CODE_SNIPPETS_DIR.glob("*.*"):
                    try:
                        p.unlink()
                    except Exception:
                        pass
                self.refresh_snippets_list()
                self.append("[Snippets] All code snippets cleared.\n")

    def load_project_tree(self):
        """Refresh the visible project tree without recursively walking roots."""
        if not hasattr(self, "project_tree"):
            return
        self.load_project_tree_lazy()
        if hasattr(self, "refresh_workflows_list"):
            self.refresh_workflows_list()

    def add_model_option(self, label, model, seen_models):
        model = (model or "").strip()
        if not model or model in seen_models:
            return
        seen_models.add(model)
        self.model_box.addItem(f"{label} - {model}", model)

    def refresh_model_options_for_provider(
        self,
        provider_id=None,
        *,
        selected_model=None,
    ):
        """Rebuild the model dropdown with only one provider category."""
        from tech_connector.services.model_provider_service import (
            models_for_provider,
            provider_for_model,
        )

        provider_box = getattr(self, "model_provider_box", None)
        provider_id = str(
            provider_id
            or (provider_box.currentData() if provider_box is not None else "")
            or "ollama"
        )
        selected_model = str(
            selected_model or self.settings.get("model") or ""
        ).strip()
        if selected_model and provider_for_model(selected_model) != provider_id:
            selected_model = ""

        self.model_box.blockSignals(True)
        self.model_box.clear()
        self._seen_models = set()
        if provider_id == "ollama":
            for label, model in getattr(self, "_local_model_options", []):
                self.add_model_option(label, model, self._seen_models)
            for model in getattr(self, "_installed_ollama_models", []):
                self.add_model_option("Installed", model, self._seen_models)
        else:
            provider = PROVIDERS[provider_id]
            for model in models_for_provider(
                provider_id,
                self.settings.get("provider_model_catalog") or {},
            ):
                self.add_model_option(provider.display_name, model, self._seen_models)

        index = self.model_box.findData(selected_model)
        self.model_box.setCurrentIndex(index if index >= 0 else 0)
        self.model_box.blockSignals(False)

    def on_model_provider_changed(self):
        """Filter models and persist the newly selected provider category."""
        provider_id = self.model_provider_box.currentData() or "ollama"
        self.settings["model_provider_category"] = provider_id
        self.refresh_model_options_for_provider(provider_id)
        self.on_model_changed()

    def selected_mcphost_model(self):
        model = self.model_box.currentData()
        if isinstance(model, str) and model.strip():
            return model.strip()

        text = self.model_box.currentText().strip()
        if " - ollama:" in text:
            return text.rsplit(" - ", 1)[-1].strip()
        if " - " in text:
            return text.rsplit(" - ", 1)[-1].strip()
        return text

    def on_model_changed(self):
        model = self.selected_mcphost_model()
        if not model:
            return

        from tech_connector.services.model_provider_service import (
            credential_requirement_for_model,
            provider_for_model,
            should_use_local_runtime,
        )

        info = credential_requirement_for_model(model, self.settings)
        if info["required"]:
            provider_id = provider_for_model(model)
            dialog = CredentialsPromptDialog(self, model, provider_id)
            if dialog.exec():
                key = dialog.api_key
                if key:
                    self.settings[f"{provider_id}_api_key"] = key
                if key and provider_id in {"google", "gemini"}:
                    self.settings["gemini_api_key"] = key
                    self.settings["google_api_key"] = key
                    os.environ["GOOGLE_API_KEY"] = key
                    os.environ["GEMINI_API_KEY"] = key
                elif key and provider_id == "openai":
                    os.environ["OPENAI_API_KEY"] = key
                elif key and provider_id == "anthropic":
                    os.environ["ANTHROPIC_API_KEY"] = key
                elif key and provider_id == "x":
                    self.settings["xai_api_key"] = key
                    os.environ["XAI_API_KEY"] = key

                self.service.save_settings(self.settings)
                self.append(
                    f"\n[Settings] Connected {provider_id.upper()} and activated model {model}.\n"
                )
            else:
                self.model_box.blockSignals(True)
                idx = self.model_box.findData(self.last_selected_model)
                if idx >= 0:
                    self.model_box.setCurrentIndex(idx)
                else:
                    self.model_box.setEditText(self.last_selected_model)
                self.model_box.blockSignals(False)
                return

        # Save to settings
        self.settings["model"] = model
        if provider_for_model(model) != "ollama":
            self.settings["cloud_provider_model"] = model
            self.settings["cloud_model_unavailable"] = False
        self.last_selected_model = model
        self.service.save_settings(self.settings)

        # Warm the newly selected model in the background immediately
        import threading

        from tech_connector.services.ollama_service import warm_ollama_model

        if provider_for_model(model) == "ollama" and should_use_local_runtime(
                model, self.settings
        ):
            t = threading.Thread(
                target=warm_ollama_model, args=(model, "24h"), daemon=True
            )
            t.start()
        self.update_model_requirement_label()
        self.update_active_response_model_label(model)

    def on_fallback_models_changed(self, state):
        enabled = bool(state)
        self.settings["use_fallback_models"] = enabled
        self.service.save_settings()
        self.mcphost_manager.set_use_fallback_models(enabled)
        self.mcphost_manager.stop_all()
        mode = "fallback" if enabled else "primary"
        self.append(
            f"\n[Router] Using {mode} routed models. Routed MCPHost sessions will restart on next prompt.\n"
        )

    def on_live_sources_changed(self, state):
        enabled = bool(state)
        self.service.set_live_sources_enabled(enabled)
        self.settings = self.service.settings
        self.append(
            "\n[Source Mode] "
            + (
                "Live web/GitHub sourcing enabled for normal chat prompts. Review sources before ingesting code.\n"
                if enabled
                else "Local-only mode enabled. Normal chat prompts will avoid live web/GitHub sourcing.\n"
            )
        )

    def lock_ai_knowledge_snapshot(self):
        from tech_connector.services.ai_work_memory_service import lock_current_knowledge

        name, ok = QInputDialog.getText(self, "Lock Knowledge", "Snapshot name:")
        if not ok:
            return
        note, note_ok = QInputDialog.getMultiLineText(
            self,
            "Lock Knowledge",
            "Optional note about why this state is good:",
            "",
        )
        if not note_ok:
            note = ""
        try:
            path = lock_current_knowledge(
                self.settings, name.strip() or "Knowledge Lock", note
            )
            self.append(f"\n[AI Knowledge] Locked current work knowledge:\n{path}\n")
        except Exception as e:
            QMessageBox.critical(self, "Lock Knowledge Failed", str(e))

    def show_ai_knowledge_summary(self):
        from tech_connector.services.ai_work_memory_service import knowledge_status_summary

        QMessageBox.information(
            self, "AI Knowledge", knowledge_status_summary(self.settings)
        )

    def on_model_source_mode_changed(self, index):
        mode = self.model_source_mode_box.currentData() or "auto_with_local_fallback"
        self.service.set_model_source_mode(mode)
        self.settings = self.service.settings
        self.mcphost_manager.settings = self.settings
        label = self.model_source_mode_box.currentText()
        self.update_model_requirement_label()
        self.update_active_response_model_label()
        self.append(
            f"\n[Model Provider] Source mode set to {label}. Routed sessions will restart on next prompt.\n"
        )

    def on_show_reasoning_summary_changed(self, state):
        enabled = bool(state)
        self.settings["show_reasoning_summary"] = enabled
        self.service.save_settings(self.settings)
        self.append(
            f"\n[Settings] Reasoning summary display {'enabled' if enabled else 'disabled'}.\n"
        )

    def on_simple_chat_responses_changed(self, state):
        enabled = bool(state)
        self.settings["simple_chat_responses"] = enabled
        self.service.save_settings(self.settings)
        self.append(
            "\n[Settings] "
            + (
                "Simple chat responses enabled. Tech Connector will keep deterministic reports short.\n"
                if enabled
                else "Rich chat responses enabled. Tech Connector will include clearer plans, status, and next steps.\n"
            )
        )

    def on_unreal_cpp_bridge_changed(self, state):
        enabled = bool(state)
        self.settings["allow_unreal_cpp_bridge"] = enabled
        self.service.save_settings(self.settings)
        if hasattr(self, "unreal_cpp_bridge_checkbox"):
            self.unreal_cpp_bridge_checkbox.blockSignals(True)
            self.unreal_cpp_bridge_checkbox.setChecked(enabled)
            self.unreal_cpp_bridge_checkbox.blockSignals(False)
        self.append(
            "\n[Unreal Capability] "
            + (
                "C++ bridge planning enabled. Tech Connector may recommend reflected C++ plugin functions when Python is incomplete.\n"
                if enabled
                else "C++ bridge planning disabled. Unreal operations will stay Python/editor-API first and report C++ needs as unavailable.\n"
            )
        )

    def unreal_cpp_bridge_enabled(self):
        return bool(self.settings.get("allow_unreal_cpp_bridge", False))

    def update_model_requirement_label(self):
        if not hasattr(self, "model_requirement_label") or not hasattr(
                self, "model_box"
        ):
            return
        info = credential_requirement_for_model(
            self.selected_mcphost_model(), self.settings
        )
        if info["required"]:
            text = f"Action required: {info['status']} {info['action']}"
            style = "color: #ffe0a3; background-color: #33280d; border: 1px solid #80621d; padding: 5px;"
        else:
            text = info["status"]
            style = "color: #b9dcff; background-color: #000711; border: 1px solid #1e9bff; padding: 5px;"
        self.model_requirement_label.setText(text)
        self.model_requirement_label.setStyleSheet(style)

    def show_model_provider_setup(self, provider_id="openai"):
        provider = PROVIDERS.get(provider_id)
        if not provider:
            QMessageBox.warning(
                self, "Model Provider", f"Unknown provider: {provider_id}"
            )
            return

        QMessageBox.information(
            self,
            f"{provider.display_name} Setup",
            provider_setup_notes(provider_id),
        )

    def open_model_provider_setup(self, provider_id):
        url = provider_setup_url(provider_id)
        if not url:
            self.show_model_provider_setup(provider_id)
            return
        QDesktopServices.openUrl(QUrl(url))
        self.append(
            f"\n[Model Provider] Opened official setup page for {PROVIDERS[provider_id].display_name}: {url}\n"
        )

    def show_customization_panel_dialog(self, active_tab: int = 0):
        from tech_connector.ui.customization_panel import CustomizationPanel
        dialog = CustomizationPanel(self, active_tab=active_tab)
        dialog.exec()

    def show_customization_panel_models(self):
        self.show_customization_panel_dialog(active_tab=0)

    def show_customization_panel_cloud(self):
        self.show_customization_panel_dialog(active_tab=1)

    def show_customization_panel_services(self):
        self.show_customization_panel_dialog(active_tab=2)

    def show_customization_panel_ext(self):
        self.show_customization_panel_dialog(active_tab=3)

    def show_settings_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Settings")
        dialog.resize(920, 820)

        dialog_layout = QVBoxLayout(dialog)
        settings_header = QHBoxLayout()
        settings_title = QLabel("Settings")
        set_ui_role(settings_title, "title")
        settings_header.addWidget(settings_title, 1)
        settings_header.addWidget(QLabel("Jump to:"))
        settings_nav = QComboBox()
        settings_nav.setMinimumWidth(210)
        settings_header.addWidget(settings_nav)
        dialog_layout.addLayout(settings_header)
        settings_scroll = QScrollArea(dialog)
        settings_scroll.setWidgetResizable(True)
        settings_scroll.setFrameShape(QFrame.NoFrame)
        settings_body = QWidget(settings_scroll)
        layout = QVBoxLayout(settings_body)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)
        settings_scroll.setWidget(settings_body)
        dialog_layout.addWidget(settings_scroll)

        directory_title = QLabel("Project Directories")
        set_ui_role(directory_title, "sectionTitle")
        layout.addWidget(directory_title)

        directory_help = QLabel(
            "Tools contains Tech Connector and pipeline code. Game accepts a TC, Unreal, Unity, "
            "Godot, or other engine project. Art Source contains editable source assets."
        )
        directory_help.setWordWrap(True)
        set_ui_role(directory_help, "muted")
        layout.addWidget(directory_help)

        directories = self.service.resolved_project_directories()
        path_style = (
            "QLineEdit { background: #0c1016; border: 1px solid #273241; "
            "color: #edf2f7; padding: 5px; border-radius: 6px; }"
        )

        tools_directory_row = QHBoxLayout()
        tools_directory_row.addWidget(QLabel("Tools Project:"))
        tools_project_edit = QLineEdit(str(directories.tools_project))
        tools_project_edit.setStyleSheet(path_style)
        tools_project_edit.setToolTip("The source workspace used by the editor, index, pipelines, and Tech Connector tools.")
        tools_directory_row.addWidget(tools_project_edit, 1)
        browse_tools_project_btn = QPushButton("Browse")
        configure_button(browse_tools_project_btn, "folder", text="Browse", role="secondary")
        tools_directory_row.addWidget(browse_tools_project_btn)
        layout.addLayout(tools_directory_row)

        game_directory_row = QHBoxLayout()
        custom_game_directory_checkbox = QCheckBox("Custom Game Project")
        custom_game_directory_checkbox.setChecked(directories.custom_game_project)
        custom_game_directory_checkbox.setToolTip("Use an existing Unreal, Unity, Godot, TC, or other engine project.")
        game_directory_row.addWidget(custom_game_directory_checkbox)
        game_project_edit = QLineEdit(str(directories.game_project))
        game_project_edit.setStyleSheet(path_style)
        game_directory_row.addWidget(game_project_edit, 1)
        browse_game_project_btn = QPushButton("Browse")
        configure_button(browse_game_project_btn, "folder", text="Browse", role="secondary")
        game_directory_row.addWidget(browse_game_project_btn)
        layout.addLayout(game_directory_row)

        art_directory_row = QHBoxLayout()
        custom_art_directory_checkbox = QCheckBox("Custom Art Source")
        custom_art_directory_checkbox.setChecked(directories.custom_art_source)
        custom_art_directory_checkbox.setToolTip("Use a separate source-art depot instead of the TC game's ArtSource folder.")
        art_directory_row.addWidget(custom_art_directory_checkbox)
        art_source_edit = QLineEdit(str(directories.art_source))
        art_source_edit.setStyleSheet(path_style)
        art_directory_row.addWidget(art_source_edit, 1)
        browse_art_source_btn = QPushButton("Browse")
        configure_button(browse_art_source_btn, "folder", text="Browse", role="secondary")
        art_directory_row.addWidget(browse_art_source_btn)
        layout.addLayout(art_directory_row)

        project_kind_label = QLabel("")
        project_kind_label.setStyleSheet("color: #8fb5d8; font-size: 11px;")
        layout.addWidget(project_kind_label)

        remembered_game = [str(self.settings.get("game_project_dir") or directories.game_project)]
        remembered_art = [str(self.settings.get("art_source_dir") or directories.art_source)]

        def sync_project_directory_controls(*_args):
            tools_path = Path(tools_project_edit.text().strip() or str(TOOLS_ROOT)).expanduser()
            game_custom = custom_game_directory_checkbox.isChecked()
            game_path = Path(remembered_game[0]).expanduser() if game_custom and remembered_game[0] else tools_path / "TCGame"
            art_custom = custom_art_directory_checkbox.isChecked()
            art_path = Path(remembered_art[0]).expanduser() if art_custom and remembered_art[0] else game_path / "ArtSource"
            game_project_edit.blockSignals(True)
            art_source_edit.blockSignals(True)
            game_project_edit.setText(str(game_path))
            art_source_edit.setText(str(art_path))
            game_project_edit.blockSignals(False)
            art_source_edit.blockSignals(False)
            game_project_edit.setEnabled(game_custom)
            browse_game_project_btn.setEnabled(game_custom)
            art_source_edit.setEnabled(art_custom)
            browse_art_source_btn.setEnabled(art_custom)
            from tech_connector.services.project_directory_service import detect_game_project_kind

            kind = detect_game_project_kind(game_path).replace("_", " ").title()
            mode = "custom" if game_custom else "TC default"
            project_kind_label.setText(f"Game: {kind} ({mode})  |  Art: {'custom' if art_custom else 'TC default'}")

        def browse_directory(edit, title, remember=None):
            selected = QFileDialog.getExistingDirectory(
                dialog,
                title,
                edit.text().strip() or str(Path.home()),
            )
            if selected:
                if remember is not None:
                    remember[0] = selected
                edit.setText(selected)
                sync_project_directory_controls()

        tools_project_edit.textChanged.connect(sync_project_directory_controls)
        custom_game_directory_checkbox.toggled.connect(sync_project_directory_controls)
        custom_art_directory_checkbox.toggled.connect(sync_project_directory_controls)
        game_project_edit.textEdited.connect(lambda value: remembered_game.__setitem__(0, value))
        art_source_edit.textEdited.connect(lambda value: remembered_art.__setitem__(0, value))
        browse_tools_project_btn.clicked.connect(
            lambda: browse_directory(tools_project_edit, "Select Tools Project")
        )
        browse_game_project_btn.clicked.connect(
            lambda: browse_directory(game_project_edit, "Select Game Project", remembered_game)
        )
        browse_art_source_btn.clicked.connect(
            lambda: browse_directory(art_source_edit, "Select Art Source", remembered_art)
        )
        sync_project_directory_controls()

        title = QLabel("Model Providers")
        set_ui_role(title, "sectionTitle")
        layout.addWidget(title)

        help_text = QLabel(
            "Choose local Ollama or a cloud provider. A cloud provider/model is locked "
            "for the complete prompt run and failures are reported without silently "
            "switching models."
        )
        help_text.setWordWrap(True)
        set_ui_role(help_text, "muted")
        layout.addWidget(help_text)

        source_row = QHBoxLayout()
        source_row.addWidget(QLabel("Model source:"))
        source_box = QComboBox()
        source_box.addItem(
            "Cloud locked / local if unset", "auto_with_local_fallback"
        )
        source_box.addItem("Always local", "local_only")
        idx = source_box.findData(
            self.settings.get("model_source_mode", "auto_with_local_fallback")
        )
        if idx >= 0:
            source_box.setCurrentIndex(idx)
        source_row.addWidget(source_box, 1)
        layout.addLayout(source_row)

        provider_row = QHBoxLayout()
        provider_row.addWidget(QLabel("Provider:"))
        provider_box = QComboBox()
        from tech_connector.services.model_provider_service import (
            PROVIDER_ORDER,
            models_for_provider,
            provider_for_model,
        )
        for provider_id in PROVIDER_ORDER:
            provider_box.addItem(PROVIDERS[provider_id].display_name, provider_id)
        provider_row.addWidget(provider_box, 1)
        layout.addLayout(provider_row)

        model_row = QHBoxLayout()
        model_row.addWidget(QLabel("Model:"))
        model_box = QComboBox()
        model_box.setEditable(False)
        selected = self.selected_mcphost_model()

        provider_index = provider_box.findData(provider_for_model(selected))
        if provider_index >= 0:
            provider_box.setCurrentIndex(provider_index)

        def populate_settings_models():
            provider_id = provider_box.currentData() or "ollama"
            model_box.clear()
            seen = set()
            if provider_id == "ollama":
                choices = list(getattr(self, "_local_model_options", []))
                choices.extend(
                    ("Installed", model)
                    for model in getattr(self, "_installed_ollama_models", [])
                )
            else:
                choices = [
                    (PROVIDERS[provider_id].display_name, model)
                    for model in models_for_provider(
                        provider_id,
                        self.settings.get("provider_model_catalog") or {},
                    )
                ]
            for label, model in choices:
                if model and model not in seen:
                    seen.add(model)
                    model_box.addItem(f"{label} - {model}", model)
            index = model_box.findData(selected)
            model_box.setCurrentIndex(index if index >= 0 else 0)

        populate_settings_models()
        provider_box.currentIndexChanged.connect(
            lambda _index: populate_settings_models()
        )
        model_row.addWidget(model_box, 1)
        refresh_catalog_btn = QPushButton("Refresh models")
        configure_button(refresh_catalog_btn, "database", text="Refresh models", role="secondary")
        refresh_catalog_btn.setToolTip(
            "Fetch the selected provider's current model catalog with the configured API key."
        )
        model_row.addWidget(refresh_catalog_btn)
        layout.addLayout(model_row)

        def refresh_provider_catalog():
            provider_id = str(provider_box.currentData() or "ollama")
            if provider_id == "ollama":
                populate_settings_models()
                return
            from tech_connector.services.model_provider_service import provider_api_key

            api_key = provider_api_key(provider_id, self.settings)
            if not api_key:
                QMessageBox.information(
                    dialog,
                    "Provider model catalog",
                    "A provider API key is required for catalog discovery. Account-login sessions remain usable with the built-in compatibility catalog.",
                )
                return
            refresh_catalog_btn.setEnabled(False)
            refresh_catalog_btn.setText("Refreshing...")

            def worker():
                models = []
                try:
                    from tech_connector.services.provider_model_catalog_service import (
                        discover_provider_models,
                    )

                    models = list(
                        discover_provider_models(
                            provider_id,
                            api_key=api_key,
                            refresh=True,
                        )
                    )
                except Exception as exc:
                    self.thread_log_message.emit(
                        f"\n[Model Catalog] {provider_id} refresh failed: {exc}\n"
                    )
                self.provider_models_loaded.emit(provider_id, models)

            import threading

            threading.Thread(target=worker, daemon=True).start()

        refresh_catalog_btn.clicked.connect(refresh_provider_catalog)

        def on_dialog_catalog(provider_id, models):
            if str(provider_id) != str(provider_box.currentData() or ""):
                return
            refresh_catalog_btn.setEnabled(True)
            refresh_catalog_btn.setText("Refresh models")
            populate_settings_models()

        self.provider_models_loaded.connect(on_dialog_catalog)

        def disconnect_dialog_catalog(*_args):
            try:
                self.provider_models_loaded.disconnect(on_dialog_catalog)
            except (RuntimeError, TypeError):
                pass

        dialog.finished.connect(disconnect_dialog_catalog)

        selected_requirement = QLabel("")
        selected_requirement.setWordWrap(True)
        layout.addWidget(selected_requirement)

        def update_dialog_requirement():
            model = model_box.currentData()
            if not isinstance(model, str) or not model.strip():
                model = model_box.currentText().strip()
            temp_settings = dict(self.settings)
            temp_settings["model_source_mode"] = (
                    source_box.currentData() or "auto_with_local_fallback"
            )
            info = credential_requirement_for_model(model, temp_settings)
            if info["required"]:
                selected_requirement.setText(
                    f"Action required: {info['status']} {info['action']}"
                )
                selected_requirement.setStyleSheet(
                    "color: #ffe0a3; background-color: #33280d; border: 1px solid #80621d; padding: 6px;"
                )
            else:
                selected_requirement.setText(info["status"])
                selected_requirement.setStyleSheet(
                    "color: #b9dcff; background-color: #000711; border: 1px solid #1e9bff; padding: 6px;"
                )

        model_box.currentIndexChanged.connect(lambda _idx: update_dialog_requirement())
        model_box.currentTextChanged.connect(lambda _text: update_dialog_requirement())
        source_box.currentIndexChanged.connect(lambda _idx: update_dialog_requirement())
        update_dialog_requirement()

        runtime_title = QLabel("Source & Runtime")
        set_ui_role(runtime_title, "sectionTitle")
        layout.addWidget(runtime_title)

        config_row = QHBoxLayout()
        config_row.addWidget(QLabel("MCPHost config:"))
        settings_config_box = QComboBox()
        settings_config_box.setEditable(True)
        current_config = (
            self.config_box.currentText().strip()
            if hasattr(self, "config_box")
            else self.settings.get("config", "")
        )
        current_config = current_config or self.settings.get("config") or best_config()
        for cfg in [current_config] + DEFAULT_CONFIGS:
            if settings_config_box.findText(cfg) < 0:
                settings_config_box.addItem(cfg)
        settings_config_box.setEditText(current_config)
        settings_config_box.setToolTip("Config file passed to MCPHost with --config.")
        config_row.addWidget(settings_config_box, 1)
        browse_config_btn = QPushButton("Browse")
        configure_button(browse_config_btn, "folder", text="Browse", role="secondary")
        config_row.addWidget(browse_config_btn)
        manage_mcp_btn = QPushButton("MCP Servers")
        configure_button(manage_mcp_btn, "settings", text="MCP Servers", role="secondary")
        manage_mcp_btn.setToolTip(
            "Review configured MCP servers and import existing Claude, Cursor, VS Code, or Codex setups."
        )
        config_row.addWidget(manage_mcp_btn)
        external_mcp_checkbox = QCheckBox("Use MCPs from other apps")
        external_mcp_checkbox.setChecked(
            bool(self.settings.get("include_discovered_mcp_servers", True))
        )
        external_mcp_checkbox.setToolTip(
            "Automatically detect trusted MCP definitions already configured for Claude, Codex, Cursor, "
            "VS Code, Copilot, Windsurf, or this workspace. Tech Connector builds a temporary combined "
            "runtime configuration and does not rewrite those applications' files."
        )
        config_row.addWidget(external_mcp_checkbox)
        layout.addLayout(config_row)

        def browse_config_file():
            start = str(
                Path(settings_config_box.currentText().strip() or current_config).parent
            )
            selected, _ = QFileDialog.getOpenFileName(
                dialog,
                "Select MCPHost Config",
                start,
                "JSON Files (*.json);;All Files (*)",
            )
            if selected:
                settings_config_box.setEditText(selected)

        browse_config_btn.clicked.connect(browse_config_file)

        def show_mcp_server_manager():
            from tech_connector.services.mcp_config_service import (
                MANAGED_MCP_SERVERS,
                McpConfigError,
                discover_mcp_configs,
                inspect_mcp_config,
                merge_mcp_configs,
            )
            from tech_connector.services.settings_service import update_mcp_config
            from tech_connector.services.vendor_mcp_service import (
                official_vendor_mcp_catalog,
                official_vendor_mcp_provider,
            )
            from tech_connector.services.mcp_coverage_service import (
                preinstalled_mcp_coverage,
            )

            manager = QDialog(dialog)
            manager.setWindowTitle("MCP and Agent Tools")
            manager.resize(940, 680)
            manager_layout = QVBoxLayout(manager)
            heading = QLabel("MCP and Agent Tools")
            set_ui_role(heading, "sectionTitle")
            manager_layout.addWidget(heading)
            intro = QLabel(
                "MCP lets Tech Connector and other assistants use approved tools from DCC applications, "
                "project services, and local or remote servers. Tech Connector includes its own DCC servers, "
                "preconfigures verified vendor servers where they exist, and can safely import servers you use elsewhere."
            )
            intro.setWordWrap(True)
            set_ui_role(intro, "muted")
            manager_layout.addWidget(intro)

            steps = QLabel(
                "Keep ‘Use MCPs from other apps’ enabled for the quick path. Tech Connector detects supported "
                "client and workspace configurations, layers valid servers over its built-in tools at runtime, "
                "and leaves every source file unchanged. Restart an active routed chat after changing this option."
            )
            steps.setWordWrap(True)
            steps.setStyleSheet(
                "background-color: #071421; border: 1px solid #24577a; border-radius: 6px; padding: 9px;"
            )
            manager_layout.addWidget(steps)

            use_detected_checkbox = QCheckBox("Automatically use detected MCP servers")
            use_detected_checkbox.setChecked(external_mcp_checkbox.isChecked())
            use_detected_checkbox.setToolTip(
                "External MCP processes start with your user permissions when an MCP-enabled chat needs them."
            )
            use_detected_checkbox.toggled.connect(external_mcp_checkbox.setChecked)
            manager_layout.addWidget(use_detected_checkbox)
            detected_summary = QLabel()
            detected_summary.setWordWrap(True)
            set_ui_role(detected_summary, "muted")
            manager_layout.addWidget(detected_summary)

            active_path = QLabel()
            active_path.setWordWrap(True)
            manager_layout.addWidget(active_path)
            summary_label = QLabel()
            summary_label.setWordWrap(True)
            manager_layout.addWidget(summary_label)
            server_table = QTableWidget(0, 5, manager)
            server_table.setAccessibleName("Configured MCP servers")
            server_table.setHorizontalHeaderLabels(
                ("Server", "Provided by", "Connection", "Starts with", "Configuration")
            )
            server_table.setEditTriggers(QTableWidget.NoEditTriggers)
            server_table.setSelectionBehavior(QTableWidget.SelectRows)
            server_table.horizontalHeader().setStretchLastSection(True)
            manager_layout.addWidget(server_table, 1)

            import_title = QLabel("Import an existing MCP setup")
            set_ui_role(import_title, "sectionTitle")
            manager_layout.addWidget(import_title)
            detected_row = QHBoxLayout()
            detected_box = QComboBox()
            detected_box.setAccessibleName("Detected MCP configuration")
            detected_box.addItem("Choose Claude, Cursor, VS Code, Codex, or another detected setup", "")
            for found in discover_mcp_configs(workspace=tools_project_edit.text().strip()):
                detected_box.addItem(f"{found['client']}  |  {found['path']}", found["path"])
            detected_row.addWidget(detected_box, 1)
            import_detected_btn = QPushButton("Import selected")
            import_detected_btn.setEnabled(False)
            configure_button(import_detected_btn, "download", text="Import selected", role="secondary")
            detected_row.addWidget(import_detected_btn)
            browse_import_btn = QPushButton("Choose file…")
            configure_button(browse_import_btn, "folder", text="Choose file…", role="secondary")
            detected_row.addWidget(browse_import_btn)
            manager_layout.addLayout(detected_row)

            result_label = QLabel("")
            result_label.setWordWrap(True)
            manager_layout.addWidget(result_label)
            close_row = QHBoxLayout()
            restore_btn = QPushButton("Restore built-in and vendor MCP tools")
            restore_btn.setToolTip(
                "Recreate Tech Connector's managed tools and verified vendor definitions while preserving imported servers."
            )
            configure_button(restore_btn, "refresh", text="Restore built-in and vendor MCP tools", role="secondary")
            close_row.addWidget(restore_btn)
            blender_mcp_btn = QPushButton("Install official Blender MCP")
            blender_mcp_btn.setToolTip(
                "Install the pinned Blender Foundation server and enable its extension in detected Blender 5.1+ installations."
            )
            configure_button(blender_mcp_btn, "download", text="Install official Blender MCP", role="secondary")
            close_row.addWidget(blender_mcp_btn)
            refresh_btn = QPushButton("Refresh")
            configure_button(refresh_btn, "refresh", text="Refresh", role="secondary")
            close_row.addWidget(refresh_btn)
            open_folder_btn = QPushButton("Open config folder")
            configure_button(open_folder_btn, "folder", text="Open config folder", role="secondary")
            close_row.addWidget(open_folder_btn)
            guide_btn = QPushButton("How to use MCP")
            configure_button(guide_btn, "help", text="How to use MCP", role="secondary")
            close_row.addWidget(guide_btn)
            close_row.addStretch(1)
            close_btn = QPushButton("Close")
            close_row.addWidget(close_btn)
            manager_layout.addLayout(close_row)

            def target_path() -> str:
                return settings_config_box.currentText().strip() or best_config()

            def refresh_server_table():
                report = inspect_mcp_config(target_path())
                active_path.setText(f"Configuration file: {report['path']}")
                rows = list(report.get("servers") or [])
                server_table.setRowCount(len(rows))
                built_in_count = 0
                vendor_count = 0
                configured_count = 0
                for row_index, row in enumerate(rows):
                    built_in = row["name"] in MANAGED_MCP_SERVERS
                    built_in_count += int(built_in)
                    configured_count += int(bool(row.get("valid")))
                    vendor = official_vendor_mcp_provider(row["name"])
                    vendor_count += int(bool(vendor))
                    provider = f"{vendor} (official)" if vendor else ("Tech Connector" if built_in else "Imported")
                    connection = "Local process" if row.get("transport") == "stdio" else "Remote server"
                    launch = Path(str(row.get("command") or "")).name or "URL"
                    if row.get("has_environment") or row.get("has_headers"):
                        launch += " + protected settings"
                    status = "Configured" if row.get("valid") else "; ".join(row.get("errors") or ["Needs attention"])
                    values = (row["name"], provider, connection, launch, status)
                    for column, value in enumerate(values):
                        item = QTableWidgetItem(str(value))
                        if column == 3 and row.get("command"):
                            item.setToolTip(str(row.get("command")))
                        server_table.setItem(row_index, column, item)
                server_table.resizeColumnsToContents()
                tech_connector_count = max(0, built_in_count - vendor_count)
                imported_count = max(0, len(rows) - built_in_count)
                summary_label.setText(
                    f"{configured_count} of {len(rows)} definitions are valid: "
                    f"{tech_connector_count} Tech Connector, {vendor_count} official vendor, and {imported_count} imported. "
                    "Configured means the definition is valid; use Chat or Connected Applications to confirm a live connection."
                )
                try:
                    coverage = preinstalled_mcp_coverage(target_path())
                    if coverage["ok"]:
                        summary_label.setText(
                            summary_label.text()
                            + f" Preinstalled service coverage: {coverage['configured_count']}/{coverage['required_count']}."
                        )
                    else:
                        result_label.setText(
                            "Missing preinstalled MCP services: " + ", ".join(coverage["missing"])
                        )
                except Exception as exc:
                    result_label.setText(f"MCP coverage check failed: {exc}")
                if report.get("errors"):
                    result_label.setText(" ".join(report["errors"]))
                elif not rows:
                    result_label.setText(
                        "No MCP tools are configured yet. Choose Restore built-in and vendor MCP tools to add the defaults."
                    )
                catalog = official_vendor_mcp_catalog()
                if not result_label.text():
                    result_label.setText(
                        f"{len(catalog)} verified vendor integrations tracked. Official host setup: Blender Lab requires "
                        "explicit installation because it executes generated "
                        "Python without data guards. Maya and 3ds Max 2027.3+ create a per-session port and token; copy "
                        "their entry from MCP Preferences and import it here. Adobe's local MCP is still a preview."
                    )

            def refresh_detected_summary():
                discovered = discover_mcp_configs(workspace=tools_project_edit.text().strip())
                valid_servers = 0
                clients = []
                for found in discovered:
                    report = inspect_mcp_config(found["path"])
                    count = sum(1 for row in report.get("servers") or [] if row.get("valid"))
                    if count:
                        valid_servers += count
                        clients.append(f"{found['client']} ({count})")
                if clients:
                    mode = "will be available alongside Tech Connector tools" if use_detected_checkbox.isChecked() else "are detected but currently disabled"
                    summary = (
                        f"Detected {valid_servers} valid external MCP server(s): {', '.join(clients)}. They {mode}."
                    )
                else:
                    summary = "No valid external MCP servers were detected in supported client or workspace locations."
                try:
                    from tech_connector.services.mcp_environment_detection_service import (
                        detect_mcp_environment,
                    )

                    environment = detect_mcp_environment(
                        tools_project_edit.text().strip() or Path.cwd(),
                        probe=False,
                    )
                    inferred = [
                        row for row in environment.get("servers") or []
                        if not row.get("declared")
                    ]
                    missing = [
                        row for row in environment.get("servers") or []
                        if row.get("health") == "missing_dependency"
                    ]
                    policy = environment.get("claude_policy") or {}
                    details = []
                    if inferred:
                        details.append(
                            "Host settings also report "
                            + ", ".join(
                                f"{row.get('name')} on {row.get('endpoint')} ({row.get('suggested_action', 'report')})"
                                for row in inferred
                            )
                        )
                    if missing:
                        details.append(
                            "Missing declared command: "
                            + ", ".join(str(row.get("name") or "") for row in missing)
                        )
                    if policy.get("files"):
                        details.append(
                            "Claude project policy resolves to "
                            + str(policy.get("resolution") or "client_default").replace("_", " ")
                        )
                    if environment.get("fallbacks"):
                        details.append("An Unreal Python MCP fallback is available")
                    if details:
                        summary += " " + ". ".join(details) + "."
                except Exception as exc:
                    summary += f" Extended host detection was unavailable: {exc}."
                detected_summary.setText(summary)

            def import_source(source: str):
                if not source:
                    return
                choice = QMessageBox.question(
                    manager,
                    "Trust MCP Configuration?",
                    "Imported local MCP servers can start programs with your user permissions. "
                    "Only continue if you trust this configuration and every server it declares.",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if choice != QMessageBox.Yes:
                    return
                try:
                    result = merge_mcp_configs(target_path(), [source])
                except McpConfigError as exc:
                    QMessageBox.warning(manager, "MCP Import", str(exc))
                    return
                imported = ", ".join(result["imported"]) or "none"
                skipped = ", ".join(result["skipped"]) or "none"
                invalid = ", ".join(result["invalid"]) or "none"
                result_label.setText(
                    f"Imported: {imported}. Preserved existing: {skipped}. Invalid: {invalid}. "
                    "Restart the active routed chat to load the updated tool list."
                )
                refresh_server_table()

            def browse_import_source():
                selected, _ = QFileDialog.getOpenFileName(
                    manager,
                    "Import MCP Configuration",
                    str(Path.home()),
                    "MCP Configs (*.json *.toml);;All Files (*)",
                )
                if selected:
                    import_source(selected)

            import_detected_btn.clicked.connect(
                lambda: import_source(str(detected_box.currentData() or ""))
            )
            detected_box.currentIndexChanged.connect(
                lambda _index: import_detected_btn.setEnabled(bool(detected_box.currentData()))
            )
            browse_import_btn.clicked.connect(browse_import_source)
            refresh_btn.clicked.connect(refresh_server_table)
            refresh_btn.clicked.connect(refresh_detected_summary)
            use_detected_checkbox.toggled.connect(lambda _checked: refresh_detected_summary())
            open_folder_btn.clicked.connect(
                lambda: QDesktopServices.openUrl(
                    QUrl.fromLocalFile(str(Path(target_path()).expanduser().resolve().parent))
                )
            )

            def restore_managed_servers():
                choice = QMessageBox.question(
                    manager,
                    "Restore built-in and vendor MCP tools?",
                    "This recreates Tech Connector's managed knowledge and DCC server definitions plus verified vendor MCPs. "
                    "Imported servers are preserved, and a backup is kept when possible.",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.Yes,
                )
                if choice != QMessageBox.Yes:
                    return
                try:
                    restored = update_mcp_config(target_path())
                except Exception as exc:
                    QMessageBox.warning(manager, "MCP Setup", str(exc))
                    return
                settings_config_box.setEditText(restored)
                result_label.setText(
                    "Built-in and official vendor MCP tools restored. Restart the active routed chat before testing them."
                )
                refresh_server_table()

            def install_official_blender_mcp():
                choice = QMessageBox.warning(
                    manager,
                    "Install official Blender MCP?",
                    "Blender Foundation warns that this MCP can execute model-generated Python without guards "
                    "against data deletion or data being sent elsewhere. Tech Connector will install the pinned "
                    "official v1.0.3 source and enable its extension in detected Blender 5.1+ installations.\n\n"
                    "Close Blender first, use trusted projects, and review every requested action. Continue?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if choice != QMessageBox.Yes:
                    return
                from tech_connector.services.settings_service import resolve_mcp_python_command

                progress = QProgressDialog(
                    "Installing the verified Blender Lab MCP server and extension…",
                    "",
                    0,
                    0,
                    manager,
                )
                progress.setWindowTitle("Official Blender MCP")
                progress.setCancelButton(None)
                progress.setWindowModality(Qt.WindowModal)
                progress.show()
                worker = BlenderLabMcpInstallWorker(resolve_mcp_python_command(), manager)
                manager._blender_mcp_worker = worker

                def finished(result):
                    progress.close()
                    blender_mcp_btn.setEnabled(True)
                    installed = list(result.get("installed_blenders") or [])
                    failures = list(result.get("failures") or [])
                    if result.get("needs_blender"):
                        message = (
                            "The official server and Blender extension package are installed. No compatible Blender "
                            "installation was detected, so enable the cached extension after Blender 5.1+ is installed."
                        )
                    elif failures:
                        message = (
                            f"The official server is installed. The extension was enabled in {len(installed)} Blender "
                            f"installation(s), with {len(failures)} installation(s) needing attention."
                        )
                    else:
                        message = (
                            f"Official Blender MCP v{result.get('version')} is installed and its extension was enabled "
                            f"in {len(installed)} Blender installation(s). Ensure Blender Online Access is enabled, "
                            "then restart Blender and the routed chat."
                        )
                    result_label.setText(message)
                    refresh_server_table()

                def failed(error):
                    progress.close()
                    blender_mcp_btn.setEnabled(True)
                    QMessageBox.warning(manager, "Blender MCP Setup", error)

                worker.completed.connect(finished)
                worker.failed.connect(failed)
                blender_mcp_btn.setEnabled(False)
                worker.start()

            def open_mcp_guide():
                from tech_connector.ui.documentation_browser import show_ui_documentation

                browser = show_ui_documentation(self)
                guide = Path(__file__).resolve().parents[1] / "docs" / "MCP_USER_GUIDE.md"
                if browser is not None:
                    browser.open_page(guide)

            restore_btn.clicked.connect(restore_managed_servers)
            blender_mcp_btn.clicked.connect(install_official_blender_mcp)
            guide_btn.clicked.connect(open_mcp_guide)
            close_btn.clicked.connect(manager.accept)
            refresh_server_table()
            refresh_detected_summary()
            manager.exec()

        manage_mcp_btn.clicked.connect(show_mcp_server_manager)

        source_settings_row = QHBoxLayout()
        live_sources_settings_checkbox = QCheckBox("Allow live Web/GitHub sources")
        live_sources_settings_checkbox.setChecked(
            bool(self.settings.get("enable_live_sources", False))
        )
        live_sources_settings_checkbox.setToolTip(
            "Allows normal chat prompts to use live web/GitHub sources when useful."
        )
        source_settings_row.addWidget(live_sources_settings_checkbox)

        github_tools_settings_checkbox = QCheckBox(
            "Allow GitHub tools in workflow composition"
        )
        github_tools_settings_checkbox.setChecked(
            bool(self.settings.get("search_github_tools_when_composing", False))
        )
        github_tools_settings_checkbox.setToolTip(
            "Allows the workflow composer to search GitHub and use the configured external tools folder."
        )
        source_settings_row.addWidget(github_tools_settings_checkbox)

        reasoning_summary_settings_checkbox = QCheckBox("Show reasoning summary")
        reasoning_summary_settings_checkbox.setChecked(
            bool(self.settings.get("show_reasoning_summary", True))
        )
        reasoning_summary_settings_checkbox.setToolTip(
            "Shows safe routing/context summaries before answers without exposing hidden chain-of-thought."
        )
        source_settings_row.addWidget(reasoning_summary_settings_checkbox)

        simple_chat_settings_checkbox = QCheckBox("Simple chat responses")
        simple_chat_settings_checkbox.setChecked(
            bool(self.settings.get("simple_chat_responses", False))
        )
        simple_chat_settings_checkbox.setToolTip(
            "Keeps deterministic reports short. Disable for richer Codex-style feedback."
        )
        source_settings_row.addWidget(simple_chat_settings_checkbox)

        unreal_cpp_settings_checkbox = QCheckBox("Allow Unreal C++ bridge")
        unreal_cpp_settings_checkbox.setChecked(self.unreal_cpp_bridge_enabled())
        unreal_cpp_settings_checkbox.setToolTip(
            "Allows Tech Connector to recommend reflected C++ plugin bridge functions when Unreal Python is incomplete. "
            "Keep disabled for Blueprint-only projects."
        )
        source_settings_row.addWidget(unreal_cpp_settings_checkbox)
        source_settings_row.addStretch(1)
        layout.addLayout(source_settings_row)

        routing_title = QLabel("Model Routing")
        set_ui_role(routing_title, "sectionTitle")
        layout.addWidget(routing_title)

        routing_row = QHBoxLayout()
        routing_row.addWidget(QLabel("LLM planning:"))
        llm_planning_mode_box = QComboBox()
        llm_planning_mode_box.addItem("Fast first", "fast_first")
        llm_planning_mode_box.addItem("Manual/deep when requested", "manual_deep")
        idx = llm_planning_mode_box.findData(
            self.settings.get("llm_planning_mode", "fast_first")
        )
        if idx >= 0:
            llm_planning_mode_box.setCurrentIndex(idx)
        llm_planning_mode_box.setToolTip(
            "Use deterministic planning first, then a fast planner model unless a deep route is justified."
        )
        routing_row.addWidget(llm_planning_mode_box)

        routing_row.addWidget(QLabel("Deep route:"))
        deep_route_scope_box = QComboBox()
        deep_route_scope_box.addItem("Engine/complex only", "engine_complex_only")
        deep_route_scope_box.addItem("Engine + complex code", "engine_and_complex_code")
        deep_route_scope_box.addItem("All complex prompts", "all_complex")
        idx = deep_route_scope_box.findData(
            self.settings.get("deep_route_scope", "engine_complex_only")
        )
        if idx >= 0:
            deep_route_scope_box.setCurrentIndex(idx)
        deep_route_scope_box.setToolTip(
            "Controls when the router may use the deep model. Keep narrow for snappier indexed chat."
        )
        routing_row.addWidget(deep_route_scope_box)

        routing_row.addWidget(QLabel("Code deep threshold:"))
        deep_code_threshold_edit = QLineEdit()
        deep_code_threshold_edit.setText(
            str(self.settings.get("deep_code_complexity_threshold", 7))
        )
        deep_code_threshold_edit.setMaximumWidth(48)
        deep_code_threshold_edit.setToolTip("0-10 complexity threshold for complex code deep routing.")
        routing_row.addWidget(deep_code_threshold_edit)

        allow_30b_deep_checkbox = QCheckBox("Allow 30B deep route")
        allow_30b_deep_checkbox.setChecked(
            bool(self.settings.get("allow_30b_deep_route", False))
        )
        allow_30b_deep_checkbox.setToolTip(
            "Keep disabled unless you explicitly want the router to use a configured 30B deep model."
        )
        routing_row.addWidget(allow_30b_deep_checkbox)
        routing_row.addStretch(1)
        layout.addLayout(routing_row)

        research_title = QLabel("Research Mode")
        set_ui_role(research_title, "sectionTitle")
        layout.addWidget(research_title)

        research_row_1 = QHBoxLayout()
        research_project_snapshot_checkbox = QCheckBox("Project snapshot")
        research_project_snapshot_checkbox.setChecked(
            bool(self.settings.get("research_project_snapshot", True))
        )
        research_project_snapshot_checkbox.setToolTip(
            "Always prefer local project and loaded-level facts before external research."
        )
        research_row_1.addWidget(research_project_snapshot_checkbox)

        research_unreal_capabilities_checkbox = QCheckBox("Unreal capabilities")
        research_unreal_capabilities_checkbox.setChecked(
            bool(self.settings.get("research_unreal_capabilities", True))
        )
        research_unreal_capabilities_checkbox.setToolTip(
            "Inspect enabled Unreal plugins/modules/features before inventing custom systems."
        )
        research_row_1.addWidget(research_unreal_capabilities_checkbox)

        research_official_docs_checkbox = QCheckBox("Official docs")
        research_official_docs_checkbox.setChecked(
            bool(self.settings.get("research_official_docs", True))
        )
        research_official_docs_checkbox.setToolTip(
            "Prefer official engine/tool docs before general web sources."
        )
        research_row_1.addWidget(research_official_docs_checkbox)

        research_best_practices_checkbox = QCheckBox("Best-practice lookup")
        research_best_practices_checkbox.setChecked(
            bool(self.settings.get("research_best_practices", False))
        )
        research_best_practices_checkbox.setToolTip(
            "When local guidance is missing, stale, version-specific, or risky, offer authoritative best-practice research before planning."
        )
        research_row_1.addWidget(research_best_practices_checkbox)
        research_row_1.addStretch(1)
        layout.addLayout(research_row_1)

        research_row_2 = QHBoxLayout()
        research_web_techniques_checkbox = QCheckBox("Web techniques")
        research_web_techniques_checkbox.setChecked(
            bool(self.settings.get("research_web_techniques", False))
        )
        research_web_techniques_checkbox.setToolTip(
            "Allow curated web research for production techniques and patterns."
        )
        research_row_2.addWidget(research_web_techniques_checkbox)

        research_github_examples_checkbox = QCheckBox("GitHub examples")
        research_github_examples_checkbox.setChecked(
            bool(self.settings.get("research_github_examples", False))
        )
        research_github_examples_checkbox.setToolTip(
            "Allow GitHub candidates only when local and official guidance is insufficient. "
            "Self-maintenance asks first, stages repositories in isolation, checks license and "
            "executable files, and never activates downloaded code automatically."
        )
        research_row_2.addWidget(research_github_examples_checkbox)

        research_compare_architectures_checkbox = QCheckBox("Compare architectures")
        research_compare_architectures_checkbox.setChecked(
            bool(self.settings.get("research_compare_architectures", True))
        )
        research_compare_architectures_checkbox.setToolTip(
            "Ask the model to compare viable approaches before committing to a plan."
        )
        research_row_2.addWidget(research_compare_architectures_checkbox)
        research_row_2.addStretch(1)
        layout.addLayout(research_row_2)

        research_row_3 = QHBoxLayout()
        research_generate_plan_checkbox = QCheckBox("Plan before edit")
        research_generate_plan_checkbox.setChecked(
            bool(self.settings.get("research_generate_plan", True))
        )
        research_generate_plan_checkbox.setToolTip(
            "Require an implementation plan before project mutation unless auto implement is enabled."
        )
        research_row_3.addWidget(research_generate_plan_checkbox)

        research_auto_implement_checkbox = QCheckBox("Auto implement")
        research_auto_implement_checkbox.setChecked(
            bool(self.settings.get("research_auto_implement", False))
        )
        research_auto_implement_checkbox.setToolTip(
            "Allow controlled endpoints to attempt implementation after planning."
        )
        research_row_3.addWidget(research_auto_implement_checkbox)

        maintenance_title = QLabel("Self-Maintenance")
        set_ui_role(maintenance_title, "sectionTitle")
        layout.addWidget(maintenance_title)

        maintenance_row = QHBoxLayout()
        maintenance_enabled_checkbox = QCheckBox("Diagnose process failures")
        maintenance_enabled_checkbox.setChecked(
            bool(self.settings.get("maintenance_enabled", True))
        )
        maintenance_enabled_checkbox.setToolTip(
            "Capture redacted failures from editor, prompt, DCC, engine, indexing, and packaging processes."
        )
        maintenance_row.addWidget(maintenance_enabled_checkbox)

        maintenance_row.addWidget(QLabel("Changes:"))
        maintenance_approval_mode_box = QComboBox()
        maintenance_approval_mode_box.addItem("Ask before changes", "ask_before_changes")
        maintenance_approval_mode_box.addItem("Diagnose only", "diagnose_only")
        maintenance_approval_mode_box.addItem("Auto-apply safe proven repairs", "auto_safe_proven")
        saved_maintenance_mode = str(
            self.settings.get("maintenance_approval_mode") or "ask_before_changes"
        )
        maintenance_mode_index = maintenance_approval_mode_box.findData(saved_maintenance_mode)
        maintenance_approval_mode_box.setCurrentIndex(max(0, maintenance_mode_index))
        maintenance_approval_mode_box.setToolTip(
            "Automatic mode is limited to reversible, checkpointed repairs with repeated successful validation."
        )
        maintenance_row.addWidget(maintenance_approval_mode_box)

        maintenance_web_research_checkbox = QCheckBox("Research web when local evidence is weak")
        maintenance_web_research_checkbox.setChecked(
            bool(self.settings.get("maintenance_web_research_enabled", True))
        )
        maintenance_web_research_checkbox.setToolTip(
            "Requires Live sources and asks before sending a redacted error summary. Web advice never executes directly."
        )
        maintenance_row.addWidget(maintenance_web_research_checkbox)
        maintenance_row.addStretch(1)
        layout.addLayout(maintenance_row)

        ai_work_memory_checkbox = QCheckBox("Use previous AI work")
        ai_work_memory_checkbox.setChecked(
            bool(self.settings.get("ai_work_memory_enabled", True))
        )
        ai_work_memory_checkbox.setToolTip(
            "Include compact relevant records from previous Tech Connector operations."
        )
        research_row_3.addWidget(ai_work_memory_checkbox)

        ai_work_locked_checkbox = QCheckBox("Use locked knowledge")
        ai_work_locked_checkbox.setChecked(
            bool(self.settings.get("ai_work_memory_include_locked", True))
        )
        ai_work_locked_checkbox.setToolTip(
            "Include user-locked knowledge snapshots when planning."
        )
        research_row_3.addWidget(ai_work_locked_checkbox)
        research_row_3.addStretch(1)
        layout.addLayout(research_row_3)

        external_tools_row = QHBoxLayout()
        external_tools_row.addWidget(QLabel("External tools folder:"))
        external_tools_edit = QLineEdit()
        external_tools_edit.setText(self.settings.get("external_tools_dir", ""))
        external_tools_edit.setPlaceholderText(str(EXTERNAL_TOOLS_DIR))
        external_tools_edit.setToolTip(
            "Folder used for ingested GitHub/external Python tools."
        )
        external_tools_edit.setStyleSheet(
            "QLineEdit { background: #0b0f14; border: 1px solid #1e9bff; color: #d7dde5; padding: 4px; }"
        )
        external_tools_row.addWidget(external_tools_edit, 1)
        browse_tools_btn = QPushButton("Browse")
        configure_button(browse_tools_btn, "folder", text="Browse", role="secondary")
        external_tools_row.addWidget(browse_tools_btn)
        layout.addLayout(external_tools_row)

        dcc_packages = [str(path) for path in DCC_TOOL_PACKAGE_DIRS]
        dcc_package_label = QLabel(
            "Built-in DCC packages: "
            + (
                ", ".join(Path(path).name for path in dcc_packages)
                if dcc_packages
                else "none found under tools root"
            )
        )
        dcc_package_label.setWordWrap(True)
        dcc_package_label.setToolTip("\n".join(dcc_packages))
        dcc_package_label.setStyleSheet("color: #888888; font-size: 11px;")
        layout.addWidget(dcc_package_label)

        def browse_external_tools_dir():
            start = external_tools_edit.text().strip() or str(EXTERNAL_TOOLS_DIR)
            selected = QFileDialog.getExistingDirectory(
                dialog, "Select External Tools Folder", start
            )
            if selected:
                external_tools_edit.setText(selected)

        browse_tools_btn.clicked.connect(browse_external_tools_dir)

        provider_title = QLabel("Enterprise Connections & API Keys")
        set_ui_role(provider_title, "sectionTitle")
        layout.addWidget(provider_title)

        vcs_row = QHBoxLayout()
        vcs_row.addWidget(QLabel("VCS Accounts:"))
        vcs_summary = QLabel(
            self._vcs_account_hint() or "No GitHub/Perforce account saved"
        )
        vcs_summary.setStyleSheet("color: #888888;")
        vcs_row.addWidget(vcs_summary, 1)
        vcs_login_btn = QPushButton("GitHub / Perforce Login")
        vcs_login_btn.clicked.connect(self.show_vcs_accounts_dialog)
        vcs_row.addWidget(vcs_login_btn)
        layout.addLayout(vcs_row)

        account_row = QHBoxLayout()
        account_row.addWidget(QLabel("Account login:"))
        for provider_id in ("openai", "x", "google", "anthropic"):
            provider = PROVIDERS[provider_id]
            button = QPushButton(
                "OpenAI browser sign-in" if provider_id == "openai" else provider.display_name
            )
            button.setToolTip(
                f"Launch {provider.display_name}'s official account login."
            )

            def launch_login(_checked=False, selected_provider=provider_id):
                from tech_connector.services.authenticated_provider_service import (
                    begin_provider_login,
                )

                try:
                    result = begin_provider_login(selected_provider)
                    next_step = (
                        " Complete sign-in, then select the provider model again."
                        if result.startswith("Opened") else ""
                    )
                    self.append(f"\n[Model Provider] {result}{next_step}\n")
                except (OSError, ValueError) as exc:
                    QMessageBox.warning(dialog, "Provider Login", str(exc))

            button.clicked.connect(launch_login)
            account_row.addWidget(button)
        account_row.addStretch(1)
        layout.addLayout(account_row)

        advanced_key_toggle = QCheckBox("Advanced: show direct API-key fallbacks")
        advanced_key_toggle.setChecked(False)
        layout.addWidget(advanced_key_toggle)

        # Gemini Row
        gemini_row = QHBoxLayout()
        gemini_lbl = QLabel("Google API Key:")
        gemini_lbl.setMinimumWidth(100)
        gemini_row.addWidget(gemini_lbl)

        gemini_key_edit = QLineEdit()
        gemini_key_edit.setEchoMode(QLineEdit.Password)
        gemini_key_edit.setStyleSheet(
            "QLineEdit { background: #0b0f14; border: 1px solid #1e9bff; color: #d7dde5; padding: 4px; }"
        )
        gemini_key_edit.setText(
            self.settings.get("gemini_api_key", self.settings.get("google_api_key", ""))
        )
        gemini_row.addWidget(gemini_key_edit, 1)

        google_signin_btn = QPushButton("Open Google AI Studio Keys")
        google_signin_btn.setStyleSheet(
            "QPushButton { background-color: #0f141c; border: 1px solid #1e9bff; color: #b9dcff; padding: 4px 10px; } QPushButton:hover { background-color: #062b40; color: #ffffff; }"
        )
        gemini_row.addWidget(google_signin_btn)
        layout.addLayout(gemini_row)

        google_status = QLabel("")
        google_status.setStyleSheet(
            "color: #5bd000; font-size: 11px; margin-left: 104px;"
        )
        if self.settings.get("gemini_api_key") or self.settings.get("google_api_key"):
            google_status.setText("Connected")
        layout.addWidget(google_status)

        # Google Gemini currently uses API keys here. Open the official key page instead of a fake OAuth flow.
        def run_settings_google_auth():
            self.open_google_key_page()
            google_status.setText("Create/copy a Gemini API key, then paste it here.")

        google_signin_btn.clicked.connect(run_settings_google_auth)

        # OpenAI Row
        openai_row = QHBoxLayout()
        openai_lbl = QLabel("OpenAI API Key:")
        openai_lbl.setMinimumWidth(100)
        openai_row.addWidget(openai_lbl)

        openai_key_edit = QLineEdit()
        openai_key_edit.setEchoMode(QLineEdit.Password)
        openai_key_edit.setStyleSheet(
            "QLineEdit { background: #0b0f14; border: 1px solid #1e9bff; color: #d7dde5; padding: 4px; }"
        )
        openai_key_edit.setText(self.settings.get("openai_api_key", ""))
        openai_row.addWidget(openai_key_edit, 1)
        layout.addLayout(openai_row)

        # Anthropic Row
        anthropic_row = QHBoxLayout()
        anthropic_lbl = QLabel("Anthropic Key:")
        anthropic_lbl.setMinimumWidth(100)
        anthropic_row.addWidget(anthropic_lbl)

        anthropic_key_edit = QLineEdit()
        anthropic_key_edit.setEchoMode(QLineEdit.Password)
        anthropic_key_edit.setStyleSheet(
            "QLineEdit { background: #0b0f14; border: 1px solid #1e9bff; color: #d7dde5; padding: 4px; }"
        )
        anthropic_key_edit.setText(self.settings.get("anthropic_api_key", ""))
        anthropic_row.addWidget(anthropic_key_edit, 1)
        layout.addLayout(anthropic_row)

        # X Row
        xai_row = QHBoxLayout()
        xai_lbl = QLabel("X API Key:")
        xai_lbl.setMinimumWidth(100)
        xai_row.addWidget(xai_lbl)
        xai_key_edit = QLineEdit()
        xai_key_edit.setEchoMode(QLineEdit.Password)
        xai_key_edit.setStyleSheet(
            "QLineEdit { background: #0b0f14; border: 1px solid #1e9bff; color: #d7dde5; padding: 4px; }"
        )
        xai_key_edit.setText(self.settings.get("xai_api_key", ""))
        xai_row.addWidget(xai_key_edit, 1)
        layout.addLayout(xai_row)

        advanced_key_widgets = (
            gemini_lbl,
            gemini_key_edit,
            google_signin_btn,
            google_status,
            openai_lbl,
            openai_key_edit,
            anthropic_lbl,
            anthropic_key_edit,
            xai_lbl,
            xai_key_edit,
        )
        for advanced_widget in advanced_key_widgets:
            advanced_widget.setVisible(False)

        def show_advanced_keys(visible):
            for advanced_widget in advanced_key_widgets:
                advanced_widget.setVisible(bool(visible))

        advanced_key_toggle.toggled.connect(show_advanced_keys)

        layout.addStretch(1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        save_btn = QPushButton("Save")
        cancel_btn = QPushButton("Cancel")
        configure_button(save_btn, "check", text="Save settings", role="primary")
        configure_button(cancel_btn, "close", text="Cancel", role="quiet")
        buttons.addWidget(save_btn)
        buttons.addWidget(cancel_btn)
        layout.addLayout(buttons)

        def save_settings_from_dialog():
            mode = source_box.currentData() or "auto_with_local_fallback"
            model = model_box.currentData()
            if not isinstance(model, str) or not model.strip():
                model = model_box.currentText().strip()

            # Save keys from UI
            gemini_key = gemini_key_edit.text().strip()
            openai_key = openai_key_edit.text().strip()
            anthropic_key = anthropic_key_edit.text().strip()
            xai_key = xai_key_edit.text().strip()

            tools_project = tools_project_edit.text().strip()
            if not tools_project:
                QMessageBox.warning(dialog, "Project Directories", "Tools Project is required.")
                return
            if not self.authorize_project_path(tools_project):
                return

            self.settings["gemini_api_key"] = gemini_key
            self.settings["google_api_key"] = gemini_key
            self.settings["openai_api_key"] = openai_key
            self.settings["anthropic_api_key"] = anthropic_key
            self.settings["xai_api_key"] = xai_key

            previous_tools_project = str(self.settings.get("active_project") or "")
            resolved_directories = self.service.set_project_directories(
                tools_project=tools_project,
                custom_game_project=custom_game_directory_checkbox.isChecked(),
                game_project=remembered_game[0],
                custom_art_source=custom_art_directory_checkbox.isChecked(),
                art_source=remembered_art[0],
            )
            self.settings = self.service.settings

            if gemini_key:
                os.environ["GEMINI_API_KEY"] = gemini_key
                os.environ["GOOGLE_API_KEY"] = gemini_key
            if openai_key:
                os.environ["OPENAI_API_KEY"] = openai_key
            if anthropic_key:
                os.environ["ANTHROPIC_API_KEY"] = anthropic_key
            if xai_key:
                os.environ["XAI_API_KEY"] = xai_key

            self.service.set_model_source_mode(mode)
            self.settings = self.service.settings
            self.settings["model"] = model
            self.settings["config"] = (
                    settings_config_box.currentText().strip() or best_config()
            )
            self.settings["include_discovered_mcp_servers"] = (
                external_mcp_checkbox.isChecked()
            )
            self.settings["enable_live_sources"] = (
                live_sources_settings_checkbox.isChecked()
            )
            self.settings["show_reasoning_summary"] = (
                reasoning_summary_settings_checkbox.isChecked()
            )
            self.settings["simple_chat_responses"] = (
                simple_chat_settings_checkbox.isChecked()
            )
            self.settings["allow_unreal_cpp_bridge"] = (
                unreal_cpp_settings_checkbox.isChecked()
            )
            self.settings["search_github_tools_when_composing"] = (
                github_tools_settings_checkbox.isChecked()
            )
            self.settings["research_project_snapshot"] = (
                research_project_snapshot_checkbox.isChecked()
            )
            self.settings["research_unreal_capabilities"] = (
                research_unreal_capabilities_checkbox.isChecked()
            )
            self.settings["research_official_docs"] = (
                research_official_docs_checkbox.isChecked()
            )
            self.settings["research_best_practices"] = (
                research_best_practices_checkbox.isChecked()
            )
            self.settings["research_web_techniques"] = (
                research_web_techniques_checkbox.isChecked()
            )
            self.settings["research_github_examples"] = (
                research_github_examples_checkbox.isChecked()
            )
            self.settings["research_compare_architectures"] = (
                research_compare_architectures_checkbox.isChecked()
            )
            self.settings["research_generate_plan"] = (
                research_generate_plan_checkbox.isChecked()
            )
            self.settings["research_auto_implement"] = (
                research_auto_implement_checkbox.isChecked()
            )
            self.settings["maintenance_enabled"] = (
                maintenance_enabled_checkbox.isChecked()
            )
            self.settings["maintenance_approval_mode"] = (
                maintenance_approval_mode_box.currentData() or "ask_before_changes"
            )
            self.settings["maintenance_web_research_enabled"] = (
                maintenance_web_research_checkbox.isChecked()
            )
            self.settings["maintenance_web_research_requires_approval"] = True
            self.settings["llm_planning_mode"] = (
                llm_planning_mode_box.currentData() or "fast_first"
            )
            self.settings["deep_route_scope"] = (
                deep_route_scope_box.currentData() or "engine_complex_only"
            )
            try:
                threshold = int(deep_code_threshold_edit.text().strip())
            except Exception:
                threshold = 7
            self.settings["deep_code_complexity_threshold"] = max(0, min(10, threshold))
            self.settings["allow_30b_deep_route"] = (
                allow_30b_deep_checkbox.isChecked()
            )
            if (
                not self.settings["allow_30b_deep_route"]
                and str(self.settings.get("router_local_deep", "")).strip() == "qwen3:4b-instruct"
            ):
                self.settings["router_local_deep"] = "qwen3.5:9b"
            self.settings["ai_work_memory_enabled"] = (
                ai_work_memory_checkbox.isChecked()
            )
            self.settings["ai_work_memory_include_locked"] = (
                ai_work_locked_checkbox.isChecked()
            )
            self.settings["external_tools_dir"] = external_tools_edit.text().strip()
            self.service.save_settings(self.settings)
            try:
                self.service.command_service.configure_maintenance(self.settings)
            except Exception as exc:
                self.append(f"\n[Maintenance] Could not refresh maintenance settings: {exc}\n")
            self.mcphost_manager.settings = self.settings
            try:
                self.mcphost_manager.stop_all()
            except Exception:
                pass

            self.model_source_mode_box.blockSignals(True)
            idx = self.model_source_mode_box.findData(mode)
            if idx >= 0:
                self.model_source_mode_box.setCurrentIndex(idx)
            self.model_source_mode_box.blockSignals(False)

            self.add_model_option(
                "Saved Manual",
                model,
                {self.model_box.itemData(i) for i in range(self.model_box.count())},
            )
            idx = self.model_box.findData(model)
            if idx >= 0:
                self.model_box.setCurrentIndex(idx)
            else:
                self.model_box.setEditText(model)

            self.config_box.setEditText(self.settings["config"])
            self.live_sources_checkbox.blockSignals(True)
            self.live_sources_checkbox.setChecked(self.settings["enable_live_sources"])
            self.live_sources_checkbox.blockSignals(False)
            if hasattr(self, "show_reasoning_summary_checkbox"):
                self.show_reasoning_summary_checkbox.blockSignals(True)
                self.show_reasoning_summary_checkbox.setChecked(
                    bool(self.settings.get("show_reasoning_summary", True))
                )
                self.show_reasoning_summary_checkbox.blockSignals(False)
            if hasattr(self, "simple_response_checkbox"):
                self.simple_response_checkbox.blockSignals(True)
                self.simple_response_checkbox.setChecked(
                    bool(self.settings.get("simple_chat_responses", False))
                )
                self.simple_response_checkbox.blockSignals(False)
            if hasattr(self, "unreal_cpp_bridge_checkbox"):
                self.unreal_cpp_bridge_checkbox.blockSignals(True)
                self.unreal_cpp_bridge_checkbox.setChecked(
                    self.unreal_cpp_bridge_enabled()
                )
                self.unreal_cpp_bridge_checkbox.blockSignals(False)

            self.set_card("ollama", "unknown", "Not checked")
            self.update_active_response_model_label(model)
            self.append(
                f"\n[Settings] Saved provider/source/runtime settings: {mode}, {model}\n"
                f"[Projects] Tools: {resolved_directories.tools_project}\n"
                f"[Projects] Game: {resolved_directories.game_project}\n"
                f"[Projects] Art: {resolved_directories.art_source}\n"
            )
            if previous_tools_project != str(resolved_directories.tools_project):
                self.update_project_header()
                self.refresh_recent_projects()
                self.load_project_tree_lazy()
                self.start_async_symbol_indexing()
            dialog.accept()

        save_btn.clicked.connect(save_settings_from_dialog)
        cancel_btn.clicked.connect(dialog.reject)

        settings_sections = (
            ("Project directories", directory_title),
            ("Model provider", title),
            ("Source & runtime", runtime_title),
            ("Model routing", routing_title),
            ("Research mode", research_title),
            ("Self-maintenance", maintenance_title),
            ("Connections & API keys", provider_title),
        )
        for section_label, _section_widget in settings_sections:
            settings_nav.addItem(section_label)

        def navigate_settings_section(index):
            if 0 <= index < len(settings_sections):
                settings_scroll.ensureWidgetVisible(settings_sections[index][1], 0, 12)

        settings_nav.currentIndexChanged.connect(navigate_settings_section)
        dialog.exec()

    def _on_dynamic_models_loaded(self, models):
        from tech_connector.models.constants import DEFAULT_MODEL

        selected_model = self.settings.get("model", DEFAULT_MODEL)
        self._installed_ollama_models = [as_mcphost_model(model) for model in models]
        if (
            hasattr(self, "model_provider_box")
            and self.model_provider_box.currentData() == "ollama"
        ):
            self.refresh_model_options_for_provider(
                "ollama",
                selected_model=selected_model,
            )

    def _on_provider_models_loaded(self, provider_id, models):
        """Persist and display a refreshed cloud-provider model catalog.

        :param provider_id: Tech Connector provider identifier.
        :param models: Raw provider model identifiers.
        """

        provider_id = str(provider_id or "").strip()
        values = [str(item).strip() for item in list(models or []) if str(item).strip()]
        if not provider_id or not values:
            return
        catalog = dict(self.settings.get("provider_model_catalog") or {})
        catalog[provider_id] = values
        self.settings["provider_model_catalog"] = catalog
        try:
            self.service.settings["provider_model_catalog"] = catalog
            self.service.save_settings()
        except Exception:
            pass
        if (
            hasattr(self, "model_provider_box")
            and self.model_provider_box.currentData() == provider_id
        ):
            self.refresh_model_options_for_provider(
                provider_id,
                selected_model=self.settings.get("model"),
            )
        self.append(
            f"\n[Model Catalog] Loaded {len(values)} current {provider_id} model(s).\n"
        )
