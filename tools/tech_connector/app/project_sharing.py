"""Configure issue trackers, create Jira tasks and share documentation."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)


class ProjectSharingMixin:
    """Configure issue trackers, create Jira tasks and share documentation."""

    def show_atlassian_settings_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Jira / Confluence Login")
        dialog.resize(720, 380)
        layout = QVBoxLayout(dialog)

        title = QLabel("Jira / Confluence Login")
        title.setStyleSheet("font-weight: bold; color: #b9dcff; font-size: 14px;")
        layout.addWidget(title)

        note = QLabel(
            "Sign in to Jira and Confluence Cloud with your Atlassian site, account email, and API token. "
            "These credentials stay in local settings and are never placed in chat."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #888888;")
        layout.addWidget(note)

        site_row = QHBoxLayout()
        site_row.addWidget(QLabel("Site URL:"))
        site_edit = QLineEdit()
        site_edit.setText(self.settings.get("atlassian_site_url", ""))
        site_edit.setPlaceholderText("https://your-domain.atlassian.net")
        site_row.addWidget(site_edit, 1)
        layout.addLayout(site_row)

        auth_row = QHBoxLayout()
        auth_row.addWidget(QLabel("Email:"))
        email_edit = QLineEdit()
        email_edit.setText(self.settings.get("atlassian_email", ""))
        auth_row.addWidget(email_edit, 1)
        auth_row.addWidget(QLabel("API token:"))
        token_edit = QLineEdit()
        token_edit.setEchoMode(QLineEdit.Password)
        token_edit.setText(self.settings.get("atlassian_api_token", ""))
        auth_row.addWidget(token_edit, 1)
        layout.addLayout(auth_row)

        defaults_row = QHBoxLayout()
        defaults_row.addWidget(QLabel("Jira project:"))
        jira_project_edit = QLineEdit()
        jira_project_edit.setMaximumWidth(110)
        jira_project_edit.setText(self.settings.get("jira_project_key", ""))
        defaults_row.addWidget(jira_project_edit)
        defaults_row.addWidget(QLabel("Issue type:"))
        issue_type_edit = QLineEdit()
        issue_type_edit.setMaximumWidth(120)
        issue_type_edit.setText(self.settings.get("jira_issue_type", "Task"))
        defaults_row.addWidget(issue_type_edit)
        defaults_row.addWidget(QLabel("Confluence space ID:"))
        space_edit = QLineEdit()
        space_edit.setText(self.settings.get("confluence_space_id", ""))
        defaults_row.addWidget(space_edit, 1)
        layout.addLayout(defaults_row)

        confluence_parent_row = QHBoxLayout()
        confluence_parent_row.addWidget(QLabel("Confluence parent page ID:"))
        parent_edit = QLineEdit()
        parent_edit.setText(self.settings.get("confluence_parent_id", ""))
        parent_edit.setPlaceholderText("Optional")
        confluence_parent_row.addWidget(parent_edit, 1)
        layout.addLayout(confluence_parent_row)

        status = QPlainTextEdit()
        status.setReadOnly(True)
        status.setMaximumHeight(90)
        status.setPlainText("Settings are saved locally in Tech Connector settings.")
        layout.addWidget(status)

        buttons = QHBoxLayout()
        save_btn = QPushButton("Save")
        load_live_btn = QPushButton("Load Live Data")
        close_btn = QPushButton("Close")
        buttons.addStretch(1)
        buttons.addWidget(load_live_btn)
        buttons.addWidget(save_btn)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)

        def save():
            self.settings["atlassian_site_url"] = site_edit.text().strip()
            self.settings["atlassian_email"] = email_edit.text().strip()
            self.settings["atlassian_api_token"] = token_edit.text()
            self.settings["jira_project_key"] = jira_project_edit.text().strip()
            self.settings["jira_issue_type"] = issue_type_edit.text().strip() or "Task"
            self.settings["confluence_space_id"] = space_edit.text().strip()
            self.settings["confluence_parent_id"] = parent_edit.text().strip()
            self.service.save_settings(self.settings)
            from tech_connector.services.connected_account_service import connected_account_status

            status.setPlainText("Atlassian settings saved.\n" + connected_account_status(self.settings, "atlassian")["summary"])

        def load_live_data():
            save()
            from tech_connector.services.atlassian_service import fetch_atlassian_projects_spaces_users

            ok, data, msg = fetch_atlassian_projects_spaces_users(self.settings)
            if ok:
                self.settings["jira_projects"] = data.get("projects", [])
                self.settings["confluence_spaces"] = data.get("spaces", [])
                self.settings["atlassian_users"] = data.get("users", [])
                self.service.save_settings(self.settings)
            status.setPlainText(("OK: " if ok else "Failed: ") + msg)

        save_btn.clicked.connect(save)
        load_live_btn.clicked.connect(load_live_data)
        close_btn.clicked.connect(dialog.accept)
        dialog.exec()

    def show_clickup_settings_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("ClickUp Settings")
        dialog.resize(620, 300)
        layout = QVBoxLayout(dialog)

        note = QLabel(
            "Add a ClickUp API token and the List ID where Tech Connector should create tasks. "
            "Saving these fields does not test the ClickUp connection."
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        token_row = QHBoxLayout()
        token_row.addWidget(QLabel("API token:"))
        token_edit = QLineEdit()
        token_edit.setEchoMode(QLineEdit.Password)
        token_edit.setText(self.settings.get("clickup_api_token", ""))
        token_row.addWidget(token_edit, 1)
        layout.addLayout(token_row)

        list_row = QHBoxLayout()
        list_row.addWidget(QLabel("Default List ID:"))
        list_edit = QLineEdit()
        list_edit.setText(
            self.settings.get("clickup_default_list_id")
            or self.settings.get("clickup_list_id", "")
        )
        list_row.addWidget(list_edit, 1)
        layout.addLayout(list_row)

        status = QPlainTextEdit()
        status.setReadOnly(True)
        status.setMaximumHeight(75)
        status.setPlainText("Enter both fields, then save. The next approved task creation will report any API error.")
        layout.addWidget(status)

        buttons = QHBoxLayout()
        save_btn = QPushButton("Save")
        close_btn = QPushButton("Close")
        buttons.addStretch(1)
        buttons.addWidget(save_btn)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)

        def save():
            self.settings["clickup_api_token"] = token_edit.text().strip()
            self.settings["clickup_default_list_id"] = list_edit.text().strip()
            self.service.save_settings(self.settings)
            from tech_connector.services.connected_account_service import connected_account_status

            row = connected_account_status(self.settings, "clickup")
            message = "Settings saved; live connection not tested." if row["configured"] else "Settings saved; complete both fields to create tasks."
            status.setPlainText(message)

        save_btn.clicked.connect(save)
        close_btn.clicked.connect(dialog.accept)
        dialog.exec()

    def _default_documentation_text(self) -> str:
        text = (
            getattr(self, "last_assistant_output", "")
            or getattr(self.service, "last_assistant_output", "")
            or getattr(self, "last_tool_output", "")
            or ""
        )
        path = getattr(self, "current_file_path", "")
        if not text and path and path in getattr(self, "open_editors", {}):
            try:
                text = self.open_editors[path].toPlainText()
            except Exception:
                text = ""
        return text or "Documentation generated by Tech Connector."

    def show_upload_to_confluence_dialog(self, initial_text: str = "", title_hint: str = ""):
        from tech_connector.services.atlassian_service import build_confluence_page_payload, create_confluence_page

        dialog = QDialog(self)
        dialog.setWindowTitle("Upload to Confluence")
        dialog.resize(860, 720)
        layout = QVBoxLayout(dialog)

        title = QLabel("Upload to Confluence")
        title.setStyleSheet("font-weight: bold; color: #b9dcff; font-size: 14px;")
        layout.addWidget(title)

        spec_row = QHBoxLayout()
        spec_row.addWidget(QLabel("Page title:"))
        page_title_edit = QLineEdit()
        page_title_edit.setText(title_hint or "Tech Connector Documentation")
        spec_row.addWidget(page_title_edit, 1)
        spec_row.addWidget(QLabel("Space ID:"))
        space_edit = QLineEdit()
        space_edit.setMaximumWidth(150)
        space_edit.setText(self.settings.get("confluence_space_id", ""))
        spec_row.addWidget(space_edit)
        layout.addLayout(spec_row)

        parent_row = QHBoxLayout()
        parent_row.addWidget(QLabel("Parent page ID:"))
        parent_edit = QLineEdit()
        parent_edit.setText(self.settings.get("confluence_parent_id", ""))
        parent_edit.setPlaceholderText("Optional")
        parent_row.addWidget(parent_edit, 1)
        layout.addLayout(parent_row)

        body_edit = QPlainTextEdit()
        body_edit.setPlainText(initial_text or self._default_documentation_text())
        layout.addWidget(body_edit, 1)

        output = QPlainTextEdit()
        output.setReadOnly(True)
        output.setMaximumHeight(110)
        output.setPlainText("Review the page specs and content before uploading.")
        layout.addWidget(output)

        buttons = QHBoxLayout()
        settings_btn = QPushButton("Atlassian Settings")
        upload_btn = QPushButton("Upload")
        close_btn = QPushButton("Close")
        settings_btn.clicked.connect(self.show_atlassian_settings_dialog)
        buttons.addWidget(settings_btn)
        buttons.addStretch(1)
        buttons.addWidget(upload_btn)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)

        def upload():
            self.settings["confluence_space_id"] = space_edit.text().strip()
            self.settings["confluence_parent_id"] = parent_edit.text().strip()
            self.service.save_settings(self.settings)
            payload = build_confluence_page_payload(
                space_edit.text().strip(),
                page_title_edit.text().strip(),
                body_edit.toPlainText(),
                parent_id=parent_edit.text().strip(),
            )
            ok, msg, data = create_confluence_page(self.settings, payload)
            output.setPlainText(("OK: " if ok else "Failed: ") + msg + ("\n" + str(data) if data else ""))
            if hasattr(self, "append"):
                self.append(f"\n[Confluence Upload] {'OK' if ok else 'Failed'}: {msg}\n")

        upload_btn.clicked.connect(upload)
        close_btn.clicked.connect(dialog.accept)
        dialog.exec()

    def show_create_jira_task_from_prompt_dialog(self):
        from tech_connector.services.atlassian_service import build_jira_issue_payload, create_jira_issue

        prompt_text = getattr(self, "last_user_prompt", "") or getattr(self.service, "last_user_prompt", "") or ""
        dialog = QDialog(self)
        dialog.setWindowTitle("Create Jira Task from Prompt")
        dialog.resize(820, 640)
        layout = QVBoxLayout(dialog)

        title = QLabel("Create Jira Task from Prompt")
        title.setStyleSheet("font-weight: bold; color: #b9dcff; font-size: 14px;")
        layout.addWidget(title)

        top = QHBoxLayout()
        top.addWidget(QLabel("Project:"))
        project_edit = QLineEdit()
        project_edit.setMaximumWidth(100)
        project_edit.setText(self.settings.get("jira_project_key", ""))
        top.addWidget(project_edit)
        top.addWidget(QLabel("Issue type:"))
        issue_type_edit = QLineEdit()
        issue_type_edit.setMaximumWidth(120)
        issue_type_edit.setText(self.settings.get("jira_issue_type", "Task"))
        top.addWidget(issue_type_edit)
        top.addWidget(QLabel("Summary:"))
        summary_edit = QLineEdit()
        summary_edit.setText((prompt_text or "Tech Connector task").strip()[:120])
        top.addWidget(summary_edit, 1)
        layout.addLayout(top)

        desc_edit = QPlainTextEdit()
        desc_edit.setPlainText(prompt_text or self._default_documentation_text())
        layout.addWidget(desc_edit, 1)

        output = QPlainTextEdit()
        output.setReadOnly(True)
        output.setMaximumHeight(100)
        output.setPlainText("Review the task details before creating the Jira issue.")
        layout.addWidget(output)

        buttons = QHBoxLayout()
        settings_btn = QPushButton("Atlassian Settings")
        create_btn = QPushButton("Create Jira Task")
        close_btn = QPushButton("Close")
        settings_btn.clicked.connect(self.show_atlassian_settings_dialog)
        buttons.addWidget(settings_btn)
        buttons.addStretch(1)
        buttons.addWidget(create_btn)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)

        def create():
            self.settings["jira_project_key"] = project_edit.text().strip()
            self.settings["jira_issue_type"] = issue_type_edit.text().strip() or "Task"
            self.service.save_settings(self.settings)
            payload = build_jira_issue_payload(
                project_edit.text().strip(),
                summary_edit.text().strip(),
                desc_edit.toPlainText(),
                issue_type=issue_type_edit.text().strip() or "Task",
                labels=["ai-studio"],
            )
            ok, msg, data = create_jira_issue(self.settings, payload)
            output.setPlainText(("OK: " if ok else "Failed: ") + msg + ("\n" + str(data) if data else ""))
            if hasattr(self, "append"):
                self.append(f"\n[Jira Task] {'OK' if ok else 'Failed'}: {msg}\n")

        create_btn.clicked.connect(create)
        close_btn.clicked.connect(dialog.accept)
        dialog.exec()
