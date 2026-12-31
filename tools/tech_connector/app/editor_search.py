"""Find text and navigate symbol uses across editors and workflow graphs."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QPoint
from PySide6.QtGui import QTextCursor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)


class EditorSearchMixin:
    def _find_matches_in_editor(self, query=None):
        editor = self._current_editor_widget()
        query = query if query is not None else self.editor_find.text()
        query = (query or "").strip()
        self._editor_find_matches = []
        self._editor_find_index = -1
        self._editor_find_query = query
        if editor is None or not query:
            return []

        text = editor.toPlainText()
        flags = re.IGNORECASE
        for m in re.finditer(re.escape(query), text, flags):
            self._editor_find_matches.append((m.start(), m.end()))

        return self._editor_find_matches

    def _select_editor_match(self, index):
        editor = self._current_editor_widget()
        matches = getattr(self, "_editor_find_matches", []) or []
        if editor is None or not matches:
            return
        index = index % len(matches)
        self._editor_find_index = index
        start, end = matches[index]
        cursor = editor.textCursor()
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.KeepAnchor)
        editor.setTextCursor(cursor)
        editor.ensureCursorVisible()
        try:
            self.editor_status_label.setText(f"Find {index + 1}/{len(matches)}")
        except Exception:
            pass

    def find_in_current_file(self):
        """Find from current cursor position using the existing Find in File field."""
        editor = self._current_editor_widget()
        if editor is None:
            return
        query = self.editor_find.text().strip()
        if not query:
            query = self._selected_symbol_or_word()
            if query:
                self.editor_find.setText(query)
        if not query:
            return

        matches = self._find_matches_in_editor(query)
        if not matches:
            try:
                self.editor_status_label.setText("No matches")
            except Exception:
                pass
            return

        current_pos = editor.textCursor().position()
        target_index = 0
        for i, (start, _end) in enumerate(matches):
            if start >= current_pos:
                target_index = i
                break
        self._select_editor_match(target_index)

    def find_next_in_current_file(self):
        query = self.editor_find.text().strip()
        if not query:
            return self.find_in_current_file()
        if query != getattr(self, "_editor_find_query", None) or not getattr(self, "_editor_find_matches", None):
            self._find_matches_in_editor(query)
            self._editor_find_index = -1
        matches = getattr(self, "_editor_find_matches", []) or []
        if not matches:
            return
        self._select_editor_match(getattr(self, "_editor_find_index", -1) + 1)

    def find_previous_in_current_file(self):
        query = self.editor_find.text().strip()
        if not query:
            return self.find_in_current_file()
        if query != getattr(self, "_editor_find_query", None) or not getattr(self, "_editor_find_matches", None):
            self._find_matches_in_editor(query)
            self._editor_find_index = 0
        matches = getattr(self, "_editor_find_matches", []) or []
        if not matches:
            return
        self._select_editor_match(getattr(self, "_editor_find_index", 0) - 1)

    def find_in_current_file_from_shortcut(self):
        """Ctrl+F: populate Find field from selection/current word and jump from current line."""
        query = self._selected_symbol_or_word()
        if query:
            self.editor_find.setText(query)
        self.editor_find.setFocus()
        self.editor_find.selectAll()
        return self.find_in_current_file()

    def _uses_search_pattern(self, query):
        """Return an exact Python-identifier matcher for symbol-use search.

        Ctrl+B/Ctrl+N should find exact function/class/variable uses, not
        similarly named symbols. For example, `_get_joint` must not match
        `_get_joint_hierarchy`.
        """
        query = (query or "").strip()
        if not query:
            return None

        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", query):
            return re.compile(rf"(?<![A-Za-z0-9_]){re.escape(query)}(?![A-Za-z0-9_])")

        return re.compile(re.escape(query), re.IGNORECASE)

    def _line_has_symbol_use(self, line, query):
        pattern = self._uses_search_pattern(query)
        if pattern is None:
            return False
        return bool(pattern.search(line))

    def _uses_popup(self, query, project_wide=False):
        dialog = QDialog(self)
        dialog.setWindowTitle("Find uses in project" if project_wide else "Find uses in file")
        dialog.resize(850, 450)
        layout = QVBoxLayout(dialog)
        row = QHBoxLayout()
        row.addWidget(QLabel("Find uses:"))
        search = QLineEdit()
        search.setText(query or "")
        row.addWidget(search, 1)
        run_btn = QPushButton("Search")
        row.addWidget(run_btn)
        layout.addLayout(row)
        results = QListWidget()
        results.setSelectionMode(QAbstractItemView.SingleSelection)
        results.setEditTriggers(QAbstractItemView.NoEditTriggers)
        layout.addWidget(results, 1)

        def project_roots_for_search():
            try:
                roots = self.project_roots() if hasattr(self, "project_roots") else []
                return [Path(r) for r in roots if r]
            except Exception:
                return []

        def add_result(path, line_no, line):
            label_path = str(path) if path else "current file"
            item = QListWidgetItem(f"{label_path}:{line_no}: {line.strip()[:180]}")
            item.setData(Qt.UserRole, {"path": str(path) if path else "", "line": line_no})
            results.addItem(item)
            if results.count() > 0:
                results.setCurrentRow(0)
                results.setFocus()

        def run_search():
            results.clear()
            q = search.text().strip()
            if not q:
                search.setFocus()
                return
            max_results = 400
            count = 0

            if not project_wide:
                editor = self._current_editor_widget()
                if editor is None:
                    return
                for line_no, line in enumerate(editor.toPlainText().splitlines(), start=1):
                    if self._line_has_symbol_use(line, q):
                        add_result("", line_no, line)
                        count += 1
                        if count >= max_results:
                            QTimer.singleShot(0, results.setFocus)
                            return
                if results.count() > 0:
                    QTimer.singleShot(0, results.setFocus)
                return

            allowed = {".py", ".cpp", ".h", ".hpp", ".cs", ".json", ".yaml", ".yml", ".txt", ".md"}
            skip_names = {".git", "__pycache__", "Intermediate", "Saved", "DerivedDataCache", ".ai_studio"}
            started = time.monotonic()
            scanned_files = 0
            max_files = 2500
            time_budget_seconds = 4.0
            for root in project_roots_for_search():
                if not root.exists():
                    continue
                for file_path in root.rglob("*"):
                    if count >= max_results:
                        return
                    if scanned_files >= max_files or time.monotonic() - started >= time_budget_seconds:
                        QTimer.singleShot(0, results.setFocus if results.count() > 0 else search.setFocus)
                        return
                    if not file_path.is_file() or file_path.suffix.lower() not in allowed:
                        continue
                    if any(part in skip_names for part in file_path.parts):
                        continue
                    scanned_files += 1
                    try:
                        content = file_path.read_text(encoding="utf-8", errors="replace")
                    except Exception:
                        continue
                    for line_no, line in enumerate(content.splitlines(), start=1):
                        if self._line_has_symbol_use(line, q):
                            add_result(file_path, line_no, line)
                            count += 1
                            if count >= max_results:
                                QTimer.singleShot(0, results.setFocus)
                                return
            if results.count() > 0:
                QTimer.singleShot(0, results.setFocus)
            else:
                QTimer.singleShot(0, search.setFocus)

        def open_result(item):
            data = item.data(Qt.UserRole) or {}
            path = data.get("path") or ""
            line_no = int(data.get("line") or 1)
            if path:
                self._open_or_focus_file_at_line(path, line_no)
            else:
                editor = self._current_editor_widget()
                if editor is not None:
                    block = editor.document().findBlockByNumber(line_no - 1)
                    cursor = QTextCursor(block)
                    editor.setTextCursor(cursor)
                    editor.ensureCursorVisible()
            dialog.accept()

        run_btn.clicked.connect(run_search)
        search.returnPressed.connect(run_search)
        results.itemActivated.connect(open_result)
        run_search()
        QTimer.singleShot(0, results.setFocus if results.count() else search.setFocus)
        dialog.exec()

    def _jump_to_uses_result(self, result):
        path = result.get("path") or ""
        line_no = int(result.get("line") or 1)
        if path:
            self._open_or_focus_file_at_line(path, line_no)
            return
        editor = self._current_editor_widget()
        if editor is not None:
            block = editor.document().findBlockByNumber(max(0, line_no - 1))
            cursor = QTextCursor(block)
            editor.setTextCursor(cursor)
            editor.ensureCursorVisible()

    def _focus_quick_uses_list(self, popup, list_widget, index=0):
        """Force the list to be keyboard-active with a highlighted current row."""
        try:
            if list_widget.count() <= 0:
                return
            index = max(0, min(index, list_widget.count() - 1))
            list_widget.setCurrentRow(index)
            item = list_widget.item(index)
            if item is not None:
                item.setSelected(True)
                list_widget.scrollToItem(item)
            list_widget.setFocus(Qt.OtherFocusReason)
            list_widget.activateWindow()
            popup.activateWindow()
            popup.raise_()
        except Exception:
            pass

    def _commit_quick_uses_selection(self, popup, list_widget):
        item = list_widget.currentItem()
        if item is None:
            return
        result = item.data(Qt.UserRole) or {}
        path = result.get("path") or ""
        line_no = int(result.get("line") or 1)
        if path:
            try:
                if getattr(self, "_quick_uses_preview_path", None) and str(Path(path).resolve()) == str(
                        Path(self._quick_uses_preview_path).resolve()):
                    tabs = getattr(self, "editor_tabs", None)
                    idx = getattr(self, "_quick_uses_preview_tab_index", None)
                    if tabs is not None and idx is not None and 0 <= idx < tabs.count():
                        widget = tabs.widget(idx)
                        widget._quick_uses_committed = True
                        self._apply_editor_syntax_for_path(widget, path)
                        self._quick_uses_preview_tab_index = None
                        self._quick_uses_preview_path = None
            except Exception:
                pass
        self._open_file_in_real_editor(path, line_no, preview=False)
        popup.accept()

    def _selected_symbol_or_word(self):
        editor = self._current_editor_widget()
        if editor is None:
            return ""
        cursor = editor.textCursor()
        selected = cursor.selectedText().replace("\u2029", "\n").strip()
        if selected:
            return selected
        cursor.select(QTextCursor.WordUnderCursor)
        word = cursor.selectedText().strip()
        if word:
            return word
        try:
            return self.editor_find.text().strip()
        except Exception:
            return ""

    def _pipeline_graph_uses_results(self, query, max_results=100):
        """Return logical graph uses without treating bridge runners as callers."""

        view = getattr(self, "wf_node_view", None)
        if view is None:
            return []
        query_key = str(query or "").strip().casefold()
        if not query_key:
            return []
        results = []
        execution_order = list(getattr(view, "execution_order", lambda: [])() or [])
        for step_id in execution_order:
            node = getattr(view, "nodes", {}).get(step_id)
            symbol = (getattr(node, "symbol", None) or {}) if node is not None else {}
            identities = {
                str(symbol.get(key) or "").strip().casefold()
                for key in (
                    "name", "qualified_name", "function_path", "pipeline_operation", "operation",
                )
                if str(symbol.get(key) or "").strip()
            }
            short_identities = {value.rsplit(".", 1)[-1] for value in identities}
            if query_key not in identities and query_key not in short_identities:
                continue
            display_name = str(
                symbol.get("function_path")
                or symbol.get("pipeline_operation")
                or symbol.get("operation")
                or symbol.get("name")
                or query
            )
            results.append({
                "path": str(symbol.get("file_path") or ""),
                "line": int(symbol.get("start_line") or symbol.get("line") or symbol.get("lineno") or 1),
                "text": f"Current pipeline function node: {display_name}",
                "kind": "pipeline_graph_use",
                "graph_step_id": str(step_id),
            })
            if len(results) >= max_results:
                break
        return results

    def _focus_pipeline_graph_use(self, result):
        view = getattr(self, "wf_node_view", None)
        step_id = str((result or {}).get("graph_step_id") or "")
        item = getattr(view, "node_items", {}).get(step_id) if view is not None else None
        if item is None:
            return False
        try:
            for candidate in view.node_items.values():
                candidate.setSelected(False)
            item.setSelected(True)
            view.centerOn(item)
            node = view.nodes.get(step_id)
            if node is not None:
                view.nodeSelected.emit(node.step_data)
            view.setFocus(Qt.OtherFocusReason)
            return True
        except Exception:
            return False

    def _collect_uses_results(self, query, project_wide=False, max_results=500):
        results = []
        query = (query or "").strip()
        if not query:
            return results
        if not project_wide:
            editor = self._current_editor_widget()
            if editor is None:
                return results
            for line_no, line in enumerate(editor.toPlainText().splitlines(), start=1):
                if self._line_has_symbol_use(line, query):
                    results.append({"path": "", "line": line_no, "text": line.strip()})
                    if len(results) >= max_results:
                        return results
            return results
        results.extend(self._pipeline_graph_uses_results(query, max_results=max_results))
        if len(results) >= max_results:
            return results[:max_results]
        try:
            roots = self.project_roots() if hasattr(self, "project_roots") else []
        except Exception:
            roots = []
        if not roots:
            root = getattr(self, "current_project_root", None) or getattr(self, "project_root", None)
            roots = [root] if root else [Path.cwd()]
        allowed = {".py", ".pyw", ".cpp", ".cc", ".cxx", ".c", ".h", ".hpp", ".cs", ".json", ".yaml", ".yml", ".txt",
                   ".md"}
        skip = {
            ".git", ".ai_studio", ".pytest_cache", ".mypy_cache", ".ruff_cache",
            ".venv", "venv", "__pycache__", "intermediate", "saved",
            "deriveddatacache", "node_modules", "site-packages", "dist-packages",
            "external_tools", "dist", "build", "out", "coverage", "htmlcov",
        }
        started = time.monotonic()
        scanned_files = 0
        max_files = 20000
        time_budget_seconds = 4.0
        ripgrep = shutil.which("rg")
        for root in [Path(r) for r in roots if r]:
            if len(results) >= max_results:
                break
            if not root.exists():
                continue
            if ripgrep:
                pattern = self._uses_search_pattern(query)
                search_expression = pattern.pattern if pattern is not None else re.escape(query)
                command = [
                    ripgrep, "--json", "--line-number", "--color", "never", "--pcre2",
                ]
                for extension in sorted(allowed):
                    command.extend(("--glob", f"*{extension}"))
                for excluded in sorted(skip):
                    command.extend(("--glob", f"!**/{excluded}/**"))
                command.extend(("--glob", "!**/.*/*", "--", search_expression, "."))
                try:
                    completed = subprocess.run(
                        command,
                        cwd=str(root),
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=time_budget_seconds,
                        check=False,
                    )
                    if completed.returncode in (0, 1):
                        for raw_line in completed.stdout.splitlines():
                            try:
                                event = json.loads(raw_line)
                            except (TypeError, ValueError):
                                continue
                            if event.get("type") != "match":
                                continue
                            data = event.get("data") or {}
                            relative = str((data.get("path") or {}).get("text") or "")
                            text_value = str((data.get("lines") or {}).get("text") or "").strip()
                            if not relative:
                                continue
                            results.append({
                                "path": str((root / relative).resolve()),
                                "line": int(data.get("line_number") or 1),
                                "text": text_value,
                            })
                            if len(results) >= max_results:
                                break
                        continue
                except (OSError, subprocess.SubprocessError):
                    # Portable fallback for installations without a usable rg
                    # binary (or for roots it cannot read).
                    pass
            # Prune before descending. Path.rglob() previously spent the
            # complete budget inside hidden indexes, environments, generated
            # DCC folders, and dependencies before reaching ordinary source.
            for directory, dir_names, file_names in os.walk(root):
                deferred_source_dirs = {"benchmarks", "tests", "docs", "data", "examples"}
                dir_names[:] = sorted(
                    (
                        name for name in dir_names
                        if name.casefold() not in skip
                        and not name.startswith(".")
                        and not name.casefold().startswith("pytest_")
                    ),
                    key=lambda name: (
                        name.casefold() in deferred_source_dirs,
                        name.casefold(),
                    ),
                )
                for file_name in sorted(
                    file_names,
                    key=lambda value: (Path(value).suffix.casefold() != ".py", value.casefold()),
                ):
                    if len(results) >= max_results:
                        return results
                    if scanned_files >= max_files or time.monotonic() - started >= time_budget_seconds:
                        return results
                    file_path = Path(directory) / file_name
                    if file_path.suffix.casefold() not in allowed:
                        continue
                    scanned_files += 1
                    try:
                        content = file_path.read_text(encoding="utf-8", errors="replace")
                    except Exception:
                        continue
                    for line_no, line in enumerate(content.splitlines(), start=1):
                        if self._line_has_symbol_use(line, query):
                            results.append({"path": str(file_path), "line": line_no, "text": line.strip()})
                            if len(results) >= max_results:
                                return results
        query_call = re.compile(rf"(?:\.|\b){re.escape(query)}\s*\(")
        query_definition = re.compile(rf"\b(?:def|class)\s+{re.escape(query)}\b")

        def result_priority(result):
            if result.get("kind") == "pipeline_graph_use":
                return -1, str(result.get("text") or "").casefold(), 0
            path = Path(str(result.get("path") or ""))
            parts = {part.casefold() for part in path.parts}
            text_value = str(result.get("text") or "")
            if path.suffix.casefold() in {".md", ".txt", ".json", ".yaml", ".yml"}:
                group = 4
            elif parts.intersection({"benchmarks", "tests", "test", "examples"}):
                group = 3
            elif query_call.search(text_value) and not query_definition.search(text_value):
                group = 0
            elif query_definition.search(text_value):
                group = 1
            else:
                group = 2
            return group, str(path).casefold(), int(result.get("line") or 0)

        return sorted(results, key=result_priority)[:max_results]

    def _quick_uses_popup(self, query, project_wide=False):
        results = self._collect_uses_results(query, project_wide=project_wide)
        if not results:
            try:
                self.editor_status_label.setText(f"No uses found for {query}")
            except Exception:
                pass
            return
        popup = QDialog(self)
        popup.setWindowTitle("Project uses" if project_wide else "File uses")
        popup.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint)
        popup.setFocusPolicy(Qt.StrongFocus)
        popup.resize(900, min(430, 92 + len(results) * 24))
        layout = QVBoxLayout(popup)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(QLabel(
            f"{'Project' if project_wide else 'File'} uses for: {query}    Up/Down preview - Enter keep/open - Esc close"))
        list_widget = QListWidget()
        list_widget.setFocusPolicy(Qt.StrongFocus)
        list_widget.setSelectionMode(QAbstractItemView.SingleSelection)
        layout.addWidget(list_widget, 1)
        for result in results:
            prefix = (
                "Pipeline graph"
                if result.get("kind") == "pipeline_graph_use"
                else (result.get("path") or "current file")
            )
            item = QListWidgetItem(f"{prefix}:{result.get('line')}: {result.get('text', '')[:180]}")
            item.setData(Qt.UserRole, result)
            list_widget.addItem(item)
        state = {"index": 0}
        timer = QTimer(popup)
        timer.setInterval(3000)
        timer.setSingleShot(True)
        navigation_shortcuts = []

        def reset_timer():
            timer.start()

        def popup_has_focus():
            focus = QApplication.focusWidget()
            return focus is popup or (focus is not None and popup.isAncestorOf(focus))

        def close_if_inactive():
            if popup_has_focus():
                reset_timer()
                return
            popup.accept()

        timer.timeout.connect(close_if_inactive)

        def jump_result(index, preview=True):
            index %= len(results)
            state["index"] = index
            list_widget.setCurrentRow(index)
            item = list_widget.item(index)
            if item is not None:
                item.setSelected(True)
                list_widget.scrollToItem(item)
            result = results[index]
            if result.get("kind") == "pipeline_graph_use":
                self._focus_pipeline_graph_use(result)
            else:
                self._open_or_focus_file_at_line(result.get("path") or "", int(result.get("line") or 1), preview=preview)
            list_widget.setFocus(Qt.OtherFocusReason)
            popup.raise_()
            reset_timer()

        def commit():
            item = list_widget.currentItem()
            if item is None:
                return
            result = item.data(Qt.UserRole) or {}
            if result.get("kind") == "pipeline_graph_use":
                self._focus_pipeline_graph_use(result)
            else:
                self._open_or_focus_file_at_line(result.get("path") or "", int(result.get("line") or 1), preview=False)
            popup.accept()

        def cleanup_preview():
            idx = getattr(self, "_quick_uses_preview_tab_index", None)
            tabs = getattr(self, "editor_tabs", None)
            if tabs is not None and idx is not None and 0 <= idx < tabs.count():
                try:
                    widget = tabs.widget(idx)
                    if not getattr(widget, "_quick_uses_committed", False):
                        tabs.removeTab(idx)
                        widget.deleteLater()
                except Exception:
                    pass
            self._quick_uses_preview_tab_index = None
            self._quick_uses_preview_path = None

        def release_popup_focus():
            for shortcut in navigation_shortcuts:
                shortcut.setEnabled(False)
            cleanup_preview()

        popup.finished.connect(lambda _code: release_popup_focus())
        for target in (popup, list_widget):
            QShortcut(QKeySequence("Return"), target, activated=commit).setContext(Qt.WidgetWithChildrenShortcut)
            QShortcut(QKeySequence("Enter"), target, activated=commit).setContext(Qt.WidgetWithChildrenShortcut)
            QShortcut(QKeySequence("Esc"), target, activated=popup.reject).setContext(Qt.WidgetWithChildrenShortcut)

        def navigate_from_active_popup(direction):
            if not popup.isVisible():
                return
            jump_result(state["index"] + direction)

        for key, direction in ((Qt.Key_Down, 1), (Qt.Key_Up, -1)):
            shortcut = QShortcut(QKeySequence(key), popup)
            shortcut.setContext(Qt.ApplicationShortcut)
            shortcut.activated.connect(lambda step=direction: navigate_from_active_popup(step))
            navigation_shortcuts.append(shortcut)

        list_widget.itemActivated.connect(lambda _item: commit())
        list_widget.currentRowChanged.connect(lambda _row: reset_timer())
        try:
            popup.move(self.mapToGlobal(QPoint(120, 120)))
        except Exception:
            pass
        def focus_results_list():
            try:
                if list_widget.count() > 0:
                    list_widget.setCurrentRow(max(0, min(state["index"], list_widget.count() - 1)))
                    item = list_widget.currentItem()
                    if item is not None:
                        item.setSelected(True)
                        list_widget.scrollToItem(item)
                popup.raise_()
                popup.activateWindow()
                list_widget.setFocus(Qt.OtherFocusReason)
                list_widget.activateWindow()
            except Exception:
                pass

        popup.show()
        jump_result(0, preview=True)
        QTimer.singleShot(0, focus_results_list)
        QTimer.singleShot(50, focus_results_list)
        QTimer.singleShot(150, focus_results_list)
        reset_timer()
        popup._quick_uses_inactivity_timer = timer
        popup._quick_uses_navigation_shortcuts = tuple(navigation_shortcuts)
        self._quick_uses_popup_widget = popup
        return popup

    def find_uses_in_current_file_from_shortcut(self):
        """Find exact uses across the project for the symbol under the cursor.

        A file-only result is misleading when the current file contains only
        the declaration and its callers live in UI, adapter, or integration
        modules.  Keep Ctrl+B as the fast primary gesture, but give it the
        complete project result set.
        """
        query = self._selected_symbol_or_word()
        if not query:
            return
        self._quick_uses_popup(query, project_wide=True)

    def find_uses_in_project_from_shortcut(self):
        query = self._selected_symbol_or_word()
        if not query:
            return
        self._quick_uses_popup(query, project_wide=True)
