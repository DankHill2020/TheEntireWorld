"""Check files out for edits, save them and manage changelists."""

from __future__ import annotations

import sys
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)
from tech_connector.ui.unreal_editor_dialogs import VCSWorker


class EditorVersionControlMixin:
    """Check files out for edits, save them and manage changelists."""

    def ensure_file_writable_for_save(self, path: str, action: str = "save") -> bool:
        if not path:
            return True

        vcs = self.service.version_control_for_path(path)
        if vcs and vcs.kind == "perforce" and self.service.is_read_only_file(path):
            if self.settings.get("auto_checkout_on_change", True):
                ok, msg = vcs.checkout_file(Path(path))
                if ok:
                    self.append(f"\n[Perforce] Auto checked out for edit: {msg}\n")
                    return True
                else:
                    self.append(f"\n[Perforce Error] p4 edit failed: {msg}\n")
            else:
                reply = QMessageBox.question(
                    self,
                    "Check out from Perforce?",
                    f"This file is read-only:\n\n{path}\n\nWould you like to run 'p4 edit' to check it out?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.Yes,
                )
                if reply == QMessageBox.Yes:
                    ok, msg = vcs.checkout_file(Path(path))
                    if ok:
                        self.append(f"\n[Perforce] Checked out for edit: {msg}\n")
                        return True
                    else:
                        self.append(f"\n[Perforce Error] p4 edit failed: {msg}\n")

        if not self.service.is_read_only_file(path):
            return True

        if self.settings.get("auto_checkout_on_change", True):
            ok, msg = self.service.make_file_writable(path)
            if ok:
                self.append(f"\n[File permissions] Auto made writable: {msg}\n")
                return True
            else:
                QMessageBox.critical(self, "Could not make file writable", msg)
                return False

        reply = QMessageBox.question(
            self,
            "File is read-only",
            f"This file is read-only:\n\n{path}\n\nMake it writable and {action}?",
            QMessageBox.Ok | QMessageBox.Cancel,
            QMessageBox.Cancel,
        )
        if reply != QMessageBox.Ok:
            self.append(f"\n[Save cancelled] File remains read-only: {path}\n")
            return False

        ok, msg = self.service.make_file_writable(path)
        if not ok:
            QMessageBox.critical(self, "Could not make file writable", msg)
            return False

        self.append(f"\n[File permissions] Made writable: {msg}\n")
        return True

    def prepare_vcs_for_write(self, path: str, action: str = "save") -> bool:
        """Prepare existing files for writes; new files are marked after saving."""
        if not path:
            return True
        p = Path(path)
        if not p.exists():
            return True
        return self.ensure_file_writable_for_save(path, action)

    def finalize_vcs_after_write(self, path: str, *, existed_before: bool) -> None:
        if not path:
            return
        vcs = self.service.version_control_for_path(path)
        if not vcs:
            return
        p = Path(path)
        if not existed_before and vcs.kind == "perforce":
            ok, msg = vcs.mark_for_add(p)
            self.append(
                f"\n[Perforce] {'Marked for add' if ok else 'Mark for add failed'}: {msg}\n"
            )
        elif not existed_before and vcs.kind == "git":
            _ok, msg = vcs.mark_for_add(p)
            self.append(f"\n[Git] {msg}\n")
        try:
            self.update_vcs_status_card()
        except Exception:
            pass

    def write_text_with_vcs(self, path: str, content: str, action: str = "save") -> bool:
        if not path:
            return False
        existed_before = Path(path).exists()
        if not self.prepare_vcs_for_write(path, action):
            return False
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(content, encoding="utf-8")
        self.finalize_vcs_after_write(path, existed_before=existed_before)
        try:
            from tech_connector.services.project_service import queue_project_index_updates

            queue_project_index_updates([path])
        except Exception:
            pass
        return True

    def update_vcs_status_card(self):
        active = self.settings.get("active_project", "")
        if not active:
            account_hint = self._vcs_account_hint()
            self.set_card("vcs", "off", account_hint or "None")
            return

        import threading

        if getattr(self, "_vcs_status_thread", None) is not None and self._vcs_status_thread.is_alive():
            return
        self.set_card("vcs", "unknown", "Checking")
        settings_snapshot = dict(getattr(self, "settings", {}) or {})

        def run():
            state = "off"
            detail = "None"
            try:
                from tech_connector.services.version_control_service import detect_version_controls_for_path

                providers = detect_version_controls_for_path(Path(active))
            except Exception:
                try:
                    providers = [self.service.version_control_for_path(active)]
                    providers = [provider for provider in providers if provider]
                except Exception:
                    providers = []
            if providers:
                details = []
                for vcs in providers:
                    if vcs.kind == "git":
                        account_hint = self._vcs_account_hint("git")
                        checkout_state = {}
                        try:
                            checkout_state = vcs.checkout_state(Path(active))
                        except Exception:
                            pass
                        item = checkout_state.get("label") or "Git"
                        if account_hint:
                            item += f" / {account_hint}"
                        details.append(item)
                    elif vcs.kind == "perforce":
                        client = ""
                        checkout_state = {}
                        try:
                            import subprocess

                            creationflags = 0
                            if sys.platform == "win32":
                                creationflags = 0x08000000
                            res = subprocess.run(
                                ["p4", "info"],
                                cwd=active,
                                capture_output=True,
                                text=True,
                                creationflags=creationflags,
                                check=False,
                                timeout=2.5,
                            )
                            if res.returncode == 0:
                                for line in res.stdout.splitlines():
                                    if line.startswith("Client name:"):
                                        client = f" ({line.split(':', 1)[1].strip()})"
                                        break
                            checkout_state = vcs.checkout_state(Path(active))
                        except Exception:
                            pass
                        account_hint = self._vcs_account_hint("perforce")
                        item = f"Perforce{client}"
                        if checkout_state.get("label"):
                            item += f" / {checkout_state.get('label')}"
                        if account_hint:
                            item += f" / {account_hint}"
                        details.append(item)
                state = "ok"
                detail = " | ".join(details) if details else "Detected"
            try:
                self.vcs_status_ready.emit((state, detail, active, settings_snapshot))
            except Exception:
                pass

        self._vcs_status_thread = threading.Thread(target=run, daemon=True, name="vcs-status-card")
        self._vcs_status_thread.start()

    def _apply_vcs_status_card(self, payload):
        try:
            state, detail, active, _settings_snapshot = payload
        except Exception:
            state, detail, active = "warn", "Status unavailable", ""
        if active and active != self.settings.get("active_project", ""):
            return
        self.set_card("vcs", state, detail)

    def _active_vcs_root(self) -> Path | None:
        active = self.settings.get("active_project", "") or getattr(self, "current_file_path", "")
        if not active:
            return None
        return Path(active)

    def _detected_vcs_providers(self, root: Path):
        from tech_connector.services.version_control_service import detect_version_controls_for_path

        return detect_version_controls_for_path(root)

    def show_vcs_changelists_dialog(self):
        root = self._active_vcs_root()
        if not root:
            QMessageBox.information(self, "Current Changelists", "Load a project first.")
            return
        providers = self._detected_vcs_providers(root)
        if not providers:
            QMessageBox.information(self, "Current Changelists", "No Git or Perforce provider detected for this project.")
            return

        dialog = QDialog(self)
        dialog.setWindowTitle("Current Changelists")
        dialog.resize(780, 520)
        layout = QVBoxLayout(dialog)
        title = QLabel("Current Changelists")
        title.setStyleSheet("font-weight: bold; color: #b9dcff; font-size: 14px;")
        layout.addWidget(title)

        body = QPlainTextEdit()
        body.setReadOnly(True)
        lines = []
        for provider in providers:
            ok, msg, items = provider.current_changelists(root)
            lines.append(f"{provider.kind.upper()}: {msg}")
            if not ok:
                lines.append("  Failed to query changelists.")
            elif not items:
                lines.append("  None")
            else:
                for item in items:
                    desc = item.get("description") or ""
                    count = item.get("file_count")
                    count_label = f" ({count} files)" if count is not None else ""
                    extra = item.get("path") or item.get("owner") or ""
                    lines.append(f"  {item.get('id', '<unknown>')}{count_label}: {desc}")
                    if extra:
                        lines.append(f"    {extra}")
            lines.append("")
        body.setPlainText("\n".join(lines).strip())
        layout.addWidget(body, 1)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(dialog.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close_btn)
        layout.addLayout(row)
        dialog.exec()

    def create_vcs_changelist_dialog(self):
        root = self._active_vcs_root()
        if not root:
            QMessageBox.information(self, "Create Changelist", "Load a project first.")
            return
        providers = self._detected_vcs_providers(root)
        if not providers:
            QMessageBox.information(self, "Create Changelist", "No Git or Perforce provider detected for this project.")
            return

        provider_files = {}
        for provider in providers:
            try:
                provider_files[provider.kind] = provider.changed_files(root)
            except Exception as exc:
                provider_files[provider.kind] = [{"path": f"Unable to query changes: {exc}", "status": "error", "source": "error"}]

        dialog = QDialog(self)
        dialog.setWindowTitle("Create Changelist from Updated Files")
        dialog.resize(820, 620)
        layout = QVBoxLayout(dialog)
        title = QLabel("Create Changelist from Updated Files")
        title.setStyleSheet("font-weight: bold; color: #b9dcff; font-size: 14px;")
        layout.addWidget(title)

        description_edit = QLineEdit()
        description_edit.setPlaceholderText("Description")
        layout.addWidget(description_edit)

        provider_checks = {}
        if len(providers) > 1:
            provider_row = QHBoxLayout()
            provider_row.addWidget(QLabel("Create in:"))
            for provider in providers:
                checkbox = QCheckBox(provider.kind.title())
                checkbox.setChecked(True)
                provider_checks[provider.kind] = checkbox
                provider_row.addWidget(checkbox)
            provider_row.addStretch(1)
            layout.addLayout(provider_row)
        else:
            provider_checks[providers[0].kind] = None

        tree = QTreeWidget()
        tree.setHeaderLabels(["Provider / File", "Status", "Source"])
        tree.setColumnWidth(0, 480)
        provider_nodes = {}
        for provider in providers:
            files = provider_files.get(provider.kind, [])
            parent = QTreeWidgetItem([f"{provider.kind.title()} ({len(files)} updated)", "", ""])
            parent.setFlags(parent.flags() | Qt.ItemIsUserCheckable)
            parent.setCheckState(0, Qt.Checked)
            parent.setData(0, Qt.UserRole, {"provider": provider.kind, "path": ""})
            tree.addTopLevelItem(parent)
            provider_nodes[provider.kind] = parent
            for item in files:
                child = QTreeWidgetItem([
                    item.get("path", ""),
                    item.get("status", ""),
                    item.get("source", ""),
                ])
                child.setFlags(child.flags() | Qt.ItemIsUserCheckable)
                child.setCheckState(0, Qt.Checked if item.get("status") != "error" else Qt.Unchecked)
                child.setData(0, Qt.UserRole, {"provider": provider.kind, "path": item.get("path", "")})
                parent.addChild(child)
            parent.setExpanded(True)
        layout.addWidget(tree, 1)

        output = QPlainTextEdit()
        output.setReadOnly(True)
        output.setMaximumHeight(120)
        output.setPlainText("Select providers and files, then create the changelist.")
        layout.addWidget(output)

        def sync_children(item, column):
            if column != 0 or item.parent() is not None:
                return
            state = item.checkState(0)
            for idx in range(item.childCount()):
                item.child(idx).setCheckState(0, state)

        tree.itemChanged.connect(sync_children)

        def selected_files_for(kind):
            parent = provider_nodes.get(kind)
            if not parent or parent.checkState(0) != Qt.Checked:
                return []
            selected = []
            for idx in range(parent.childCount()):
                child = parent.child(idx)
                data = child.data(0, Qt.UserRole) or {}
                path_text = data.get("path", "")
                if child.checkState(0) == Qt.Checked and path_text and not path_text.startswith("Unable to query changes:"):
                    selected.append(path_text)
            return selected

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        create_btn = QPushButton("Create")
        cancel_btn = QPushButton("Cancel")
        buttons.addWidget(create_btn)
        buttons.addWidget(cancel_btn)
        layout.addLayout(buttons)

        def create_selected():
            description = description_edit.text().strip() or "Tech Connector changelist"
            results = []
            any_created = False
            for provider in providers:
                checkbox = provider_checks.get(provider.kind)
                if checkbox is not None and not checkbox.isChecked():
                    continue
                files = selected_files_for(provider.kind)
                if not files:
                    results.append(f"{provider.kind.upper()}: no files selected.")
                    continue
                ok, msg, payload = provider.create_changelist(root, description, files)
                any_created = any_created or ok
                results.append(f"{provider.kind.upper()}: {'OK' if ok else 'Failed'} - {msg}")
                if payload.get("path"):
                    results.append(f"  {payload['path']}")
            output.setPlainText("\n".join(results) or "No provider selected.")
            if any_created:
                self.append("\n[VCS] Created changelist(s):\n" + "\n".join(results) + "\n")
                self.update_vcs_status_card()

        create_btn.clicked.connect(create_selected)
        cancel_btn.clicked.connect(dialog.reject)
        dialog.exec()

    def run_vcs_command_async(self, fn, path_obj, label):
        self.append(f"\n[{label}] Starting...\n")
        self.vcs_worker = VCSWorker(fn, path_obj)

        def on_finished(ok, msg):
            status = "Success" if ok else "Failed"
            self.append(f"\n[{label} - {status}]\n{msg}\n")
            if (
                    "revert" in label.lower()
                    or "edit" in label.lower()
                    or "pull" in label.lower()
                    or "sync" in label.lower()
            ):
                self.refresh_project_tree_fast()
                self.reload_active_tab_if_needed()
            self.update_vcs_status_card()

        self.vcs_worker.finished.connect(on_finished)
        self.vcs_worker.start()

    def run_vcs_command_dialog(self, fn, path_obj, label):
        self.setCursor(Qt.WaitCursor)
        try:
            res = fn(path_obj)
            self.unsetCursor()
            dialog = QMessageBox(self)
            dialog.setWindowTitle(label)
            dialog.setText(f"VCS Command Output for {label}:")
            dialog.setDetailedText(res)
            dialog.setStandardButtons(QMessageBox.Ok)
            dialog.exec()
        except Exception as e:
            self.unsetCursor()
            QMessageBox.critical(self, f"{label} Error", str(e))
