"""Refresh and navigate the symbol tree for each editor tab."""

from __future__ import annotations

import threading
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QTextCursor
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)
from tech_connector.editor.editor_widget import CodeEditor


class EditorOutlineMixin:
    """Refresh and navigate the symbol tree for each editor tab."""

    def schedule_editor_structure_refresh(self):
        timer = getattr(self, "editor_structure_timer", None)
        if timer is not None:
            timer.start(40)

    def schedule_editor_structure_refresh_for_container(self, container, tree):
        """Refresh a detached outline after its tab has visibly switched."""
        timers = getattr(self, "_detached_editor_structure_timers", None)
        if timers is None:
            timers = {}
            self._detached_editor_structure_timers = timers
        key = id(container)
        timer = timers.get(key)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(
                lambda host=container, outline=tree: self.refresh_editor_structure_for_container(
                    host, outline
                )
            )
            timers[key] = timer
        timer.start(40)

    def schedule_editor_state_save(self):
        """Coalesce active-file persistence so it never blocks a tab repaint."""
        timer = getattr(self, "_editor_state_save_timer", None)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self.save_editor_state)
            self._editor_state_save_timer = timer
        timer.start(500)

    def on_editor_structure_order_changed(self, text: str):
        self.settings["editor_structure_sort"] = "natural" if text == "Natural" else "az"
        try:
            self.service.save_settings()
        except Exception:
            pass
        self.refresh_editor_structure()

    def refresh_editor_structure(self):
        tree = getattr(self, "editor_structure_tree", None)
        if tree is None:
            return
        tree.clear()
        path = getattr(self, "current_file_path", "")
        editor = self.open_editors.get(path) if hasattr(self, "open_editors") else None
        if editor is None:
            tree.addTopLevelItem(QTreeWidgetItem(["No file open"]))
            return
        try:
            sort_alpha = self.settings.get("editor_structure_sort", "az") != "natural"
            revision = int(editor.document().revision())
            cache_key = (str(path or ""), revision, bool(sort_alpha))
            cached = getattr(editor, "_tech_connector_structure_cache", None)
            if not (
                isinstance(cached, tuple)
                and len(cached) == 2
                and cached[0] == cache_key
            ) and hasattr(self, "editor_structure_ready"):
                tree.addTopLevelItem(QTreeWidgetItem(["Loading structure…"]))
                self._request_editor_structure_refresh(
                    editor,
                    path,
                    revision=revision,
                    sort_alpha=sort_alpha,
                )
                return
            items = self._cached_editor_structure_items(editor, path, sort_alpha=sort_alpha)
        except Exception:
            items = []
        self._populate_structure_tree(tree, items)

    @staticmethod
    def _populate_structure_tree(tree, items):
        """Render the same hierarchy and navigation metadata in both views."""
        if not items:
            tree.addTopLevelItem(QTreeWidgetItem(["No Python structure"]))
            return
        stack: list[QTreeWidgetItem] = []
        for entry in items:
            node = QTreeWidgetItem([entry.label()])
            node.setToolTip(0, entry.signature or entry.kind)
            node.setData(0, Qt.UserRole, {"line": entry.line, "kind": entry.kind, "name": entry.name})
            if entry.kind == "class":
                node.setForeground(0, QBrush(QColor("#d7b46a")))
                font = node.font(0)
                font.setBold(True)
                node.setFont(0, font)
            elif entry.kind == "async function":
                node.setForeground(0, QBrush(QColor("#5bd000")))
                font = node.font(0)
                font.setItalic(True)
                node.setFont(0, font)
            else:
                node.setForeground(0, QBrush(QColor("#5bd000")))
            while len(stack) > entry.depth:
                stack.pop()
            if stack:
                stack[-1].addChild(node)
            else:
                tree.addTopLevelItem(node)
            stack.append(node)
        tree.expandAll()

    def _request_editor_structure_refresh(
        self,
        editor,
        path: str,
        *,
        revision: int,
        sort_alpha: bool,
    ) -> None:
        """Parse a first-use outline away from the Qt event thread."""

        key = (str(path or ""), int(revision), bool(sort_alpha))
        if getattr(editor, "_tech_connector_structure_pending_key", None) == key:
            return
        editor._tech_connector_structure_pending_key = key
        try:
            source = editor.toPlainText()
        except Exception:
            editor._tech_connector_structure_pending_key = None
            return
        token = int(getattr(self, "_editor_structure_token", 0) or 0) + 1
        self._editor_structure_token = token

        def parse_structure():
            try:
                from tech_connector.services.editor_structure_service import (
                    python_structure_from_text,
                )

                items = python_structure_from_text(
                    source,
                    path,
                    sort_alpha=sort_alpha,
                )
            except Exception:
                items = []
            try:
                self.editor_structure_ready.emit(
                    token,
                    str(path or ""),
                    int(revision),
                    bool(sort_alpha),
                    items,
                )
            except Exception:
                pass

        threading.Thread(
            target=parse_structure,
            name="tc-editor-structure",
            daemon=True,
        ).start()

    def _apply_editor_structure_result(
        self,
        token: int,
        path: str,
        revision: int,
        sort_alpha: bool,
        items,
    ) -> None:
        """Cache a background outline and repaint only its still-current editor."""

        editor = getattr(self, "open_editors", {}).get(str(path or ""))
        if editor is None:
            return
        key = (str(path or ""), int(revision), bool(sort_alpha))
        editor._tech_connector_structure_pending_key = None
        try:
            if int(editor.document().revision()) != int(revision):
                if str(getattr(self, "current_file_path", "") or "") == str(path or ""):
                    self.schedule_editor_structure_refresh()
                return
        except Exception:
            return
        editor._tech_connector_structure_cache = (key, list(items or []))
        if str(getattr(self, "current_file_path", "") or "") == str(path or ""):
            self.refresh_editor_structure()

    def build_detached_editor_structure_panel(self, container):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        row = QHBoxLayout()
        row.addWidget(QLabel("Structure"), 1)
        order_box = QComboBox()
        order_box.addItems(["Natural", "A-Z"])
        order_box.setCurrentText("A-Z" if self.settings.get("editor_structure_sort", "az") == "az" else "Natural")
        row.addWidget(order_box)
        layout.addLayout(row)
        tree = QTreeWidget()
        tree.setHeaderHidden(True)
        tree.setMinimumWidth(170)
        tree.setMaximumWidth(300)
        tree.setIndentation(14)
        tree.setSortingEnabled(False)
        tree.setUniformRowHeights(True)
        tree.setToolTip("Structure for the active file in this detached editor window.")
        layout.addWidget(tree, 1)
        container._detached_structure_tree = tree
        order_box.currentTextChanged.connect(lambda _text: self.refresh_editor_structure_for_container(container, tree))
        tree.itemActivated.connect(lambda item, column=0: self.jump_to_editor_structure_item_for_container(container, item))
        tree.itemClicked.connect(lambda item, column=0: self.jump_to_editor_structure_item_for_container(container, item))
        self.refresh_editor_structure_for_container(container, tree)
        return panel

    def _cached_editor_structure_items(self, editor, path, *, sort_alpha):
        """Reuse an outline until the editor document actually changes."""
        try:
            revision = int(editor.document().revision())
        except Exception:
            revision = -1
        cache_key = (str(path or ""), revision, bool(sort_alpha))
        cached = getattr(editor, "_tech_connector_structure_cache", None)
        if isinstance(cached, tuple) and len(cached) == 2 and cached[0] == cache_key:
            return cached[1]
        from tech_connector.services.editor_structure_service import (
            python_structure_from_text,
        )

        items = python_structure_from_text(
            editor.toPlainText(), path, sort_alpha=sort_alpha
        )
        editor._tech_connector_structure_cache = (cache_key, items)
        return items

    def refresh_editor_structure_for_container(self, container, tree):
        if tree is None:
            return
        tree.clear()
        editor = container.currentWidget() if container is not None else None
        path = getattr(editor, "file_path", "") if isinstance(editor, CodeEditor) else ""
        if not path:
            tree.addTopLevelItem(QTreeWidgetItem(["No file open"]))
            return
        try:
            sort_alpha = self.settings.get("editor_structure_sort", "az") != "natural"
            items = self._cached_editor_structure_items(
                editor, path, sort_alpha=sort_alpha
            )
        except Exception:
            items = []
        self._populate_structure_tree(tree, items)

    def jump_to_editor_structure_item_for_container(self, container, item):
        data = item.data(0, Qt.UserRole) if item is not None else None
        if not data:
            return
        editor = container.currentWidget() if container is not None else None
        if not isinstance(editor, CodeEditor):
            return
        line_no = int(data.get("line") or 1)
        block = editor.document().findBlockByNumber(max(0, line_no - 1))
        cursor = QTextCursor(block)
        editor.setTextCursor(cursor)
        editor.ensureCursorVisible()
        editor.setFocus()

    def jump_to_editor_structure_item(self, item, column=0):
        data = item.data(0, Qt.UserRole) if item is not None else None
        if not data:
            return
        line_no = int(data.get("line") or 1)
        editor = self.open_editors.get(getattr(self, "current_file_path", "")) if hasattr(self, "open_editors") else None
        if editor is None:
            return
        block = editor.document().findBlockByNumber(max(0, line_no - 1))
        cursor = QTextCursor(block)
        editor.setTextCursor(cursor)
        editor.ensureCursorVisible()
        editor.setFocus()
