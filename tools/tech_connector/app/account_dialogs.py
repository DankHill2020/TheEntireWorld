"""Manage source control accounts and sign in to collaboration tools."""

from __future__ import annotations

from pathlib import Path
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)


class AccountDialogsMixin:
    """Manage source control accounts and sign in to collaboration tools."""

    def _vcs_account_hint(self, kind=None):
        from tech_connector.services.connected_account_service import connected_account_status

        if kind in (None, "git"):
            github = connected_account_status(self.settings, "github")
            if github.get("connected"):
                return f"GitHub: {github.get('mode')}"
        if kind in (None, "perforce"):
            perforce = connected_account_status(self.settings, "perforce")
            if perforce.get("connected"):
                return f"P4: {perforce.get('mode')}"
        return ""

    def open_google_key_page(self):
        QDesktopServices.openUrl(QUrl("https://aistudio.google.com/app/apikey"))

    def show_vcs_accounts_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("VCS Accounts")
        dialog.resize(750, 560)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        title = QLabel("GitHub and Perforce Accounts")
        title.setStyleSheet("font-weight: bold; color: #b9dcff; font-size: 14px;")
        layout.addWidget(title)

        note = QLabel(
            "These credentials are stored in Tech Connector settings and applied to this app process for GitHub API/repo ingest and Perforce commands."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #888888;")
        layout.addWidget(note)

        github_title = QLabel("GitHub")
        github_title.setStyleSheet(
            "font-weight: bold; color: #64b5f6; margin-top: 8px;"
        )
        layout.addWidget(github_title)

        def make_row(label_text, widget, extra_widgets=None):
            row = QHBoxLayout()
            lbl = QLabel(label_text)
            lbl.setMinimumWidth(110)
            row.addWidget(lbl)
            row.addWidget(widget, 1)
            if extra_widgets:
                for w in extra_widgets:
                    row.addWidget(w)
            return row

        # GitHub Username
        github_user_edit = QLineEdit()
        github_user_edit.setText(self.settings.get("github_username", ""))
        github_user_edit.setPlaceholderText("GitHub username")
        layout.addLayout(make_row("Username:", github_user_edit))

        # GitHub Token
        github_token_edit = QLineEdit()
        github_token_edit.setEchoMode(QLineEdit.Password)
        github_token_edit.setText(self.settings.get("github_token", ""))
        github_token_edit.setPlaceholderText("Fine-grained or classic GitHub token")

        github_login_btn = QPushButton("GitHub Login")
        import_gh_token_btn = QPushButton("Import gh Token")
        open_github_token_btn = QPushButton("Create Token")
        open_github_token_btn.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl("https://github.com/settings/tokens"))
        )
        layout.addLayout(make_row("Token:", github_token_edit, [github_login_btn, import_gh_token_btn, open_github_token_btn]))

        p4_title = QLabel("Perforce")
        p4_title.setStyleSheet("font-weight: bold; color: #64b5f6; margin-top: 8px;")
        layout.addWidget(p4_title)

        # Perforce P4PORT
        p4_port_edit = QLineEdit()
        p4_port_edit.setText(self.settings.get("p4_port", ""))
        p4_port_edit.setPlaceholderText("ssl:perforce.example.com:1666")
        layout.addLayout(make_row("P4PORT:", p4_port_edit))

        # Perforce P4USER
        p4_user_edit = QComboBox()
        p4_user_edit.setEditable(True)
        p4_user_edit.setEditText(self.settings.get("p4_user", ""))
        load_p4_users_btn = QPushButton("Load Users")
        layout.addLayout(make_row("P4USER:", p4_user_edit, [load_p4_users_btn]))

        # Perforce P4CLIENT
        p4_client_edit = QComboBox()
        p4_client_edit.setEditable(True)
        p4_client_edit.setEditText(self.settings.get("p4_client", ""))
        load_p4_clients_btn = QPushButton("Load Workspaces")
        layout.addLayout(make_row("P4CLIENT:", p4_client_edit, [load_p4_clients_btn]))

        # Perforce Password/Ticket
        p4_pass_edit = QLineEdit()
        p4_pass_edit.setEchoMode(QLineEdit.Password)
        p4_pass_edit.setText(self.settings.get("p4_passwd", ""))
        p4_pass_edit.setPlaceholderText("Optional; p4 login tickets also work")
        layout.addLayout(make_row("Password/Ticket:", p4_pass_edit))

        status_box = QPlainTextEdit()
        status_box.setReadOnly(True)
        status_box.setMaximumHeight(120)
        status_box.setPlainText(
            "Use Test GitHub or Test Perforce to verify credentials."
        )
        layout.addWidget(status_box)

        def account_status_text(data):
            from tech_connector.services.connected_account_service import connected_account_status

            rows = [
                connected_account_status(data, "github"),
                connected_account_status(data, "perforce"),
            ]
            return "\n".join(row["summary"] for row in rows)

        status_box.setPlainText(account_status_text(self.settings))

        def pending_settings():
            data = dict(self.settings)
            data["github_username"] = github_user_edit.text().strip()
            data["github_token"] = github_token_edit.text().strip()
            data["p4_port"] = p4_port_edit.text().strip()
            data["p4_user"] = p4_user_edit.currentText().strip()
            data["p4_client"] = p4_client_edit.currentText().strip()
            data["p4_passwd"] = p4_pass_edit.text().strip()
            return data

        def replace_combo_items(combo, values, selected=""):
            selected = (selected or combo.currentText() or "").strip()
            combo.blockSignals(True)
            combo.clear()
            for value in values:
                combo.addItem(value)
            if selected:
                idx = combo.findText(selected)
                if idx >= 0:
                    combo.setCurrentIndex(idx)
                else:
                    combo.setEditText(selected)
            combo.blockSignals(False)

        def github_login():
            from tech_connector.services.version_control_service import launch_github_cli_login

            ok, msg = launch_github_cli_login()
            status_box.setPlainText(("OK: " if ok else "Failed: ") + msg)

        def import_gh_token():
            from tech_connector.services.version_control_service import (
                github_token_from_cli,
                github_user_from_cli,
            )

            ok, token, msg = github_token_from_cli()
            status_lines = [("OK: " if ok else "Failed: ") + msg]
            if ok:
                github_token_edit.setText(token)
                user_ok, user, user_msg = github_user_from_cli()
                status_lines.append(("OK: " if user_ok else "Note: ") + user_msg)
                if user_ok:
                    github_user_edit.setText(user)
            status_box.setPlainText("\n".join(status_lines))

        def load_p4_users():
            from tech_connector.services.version_control_service import list_perforce_users

            active = self.settings.get("active_project", "") or "."
            ok, users, msg = list_perforce_users(pending_settings(), Path(active))
            if ok:
                replace_combo_items(p4_user_edit, users, p4_user_edit.currentText())
            status_box.setPlainText(("OK: " if ok else "Failed: ") + msg)

        def load_p4_clients():
            from tech_connector.services.version_control_service import list_perforce_clients

            active = self.settings.get("active_project", "") or "."
            ok, clients, msg = list_perforce_clients(
                pending_settings(),
                user=p4_user_edit.currentText().strip(),
                cwd=Path(active),
            )
            if ok:
                replace_combo_items(
                    p4_client_edit, clients, p4_client_edit.currentText()
                )
            status_box.setPlainText(("OK: " if ok else "Failed: ") + msg)

        def test_github():
            from tech_connector.services.version_control_service import test_github_credentials

            ok, msg = test_github_credentials(github_token_edit.text().strip())
            status_box.setPlainText(("OK: " if ok else "Failed: ") + msg)

        def test_perforce():
            from tech_connector.services.version_control_service import test_perforce_credentials

            active = self.settings.get("active_project", "") or "."
            ok, msg = test_perforce_credentials(pending_settings(), Path(active))
            status_box.setPlainText(("OK:\n" if ok else "Failed:\n") + msg)

        github_login_btn.clicked.connect(github_login)
        import_gh_token_btn.clicked.connect(import_gh_token)
        load_p4_users_btn.clicked.connect(load_p4_users)
        load_p4_clients_btn.clicked.connect(load_p4_clients)
        p4_port_edit.editingFinished.connect(load_p4_users)
        p4_user_edit.activated.connect(lambda _index: load_p4_clients())
        p4_user_edit.currentTextChanged.connect(lambda _text: p4_client_edit.clear())

        tests_row = QHBoxLayout()
        test_github_btn = QPushButton("Test GitHub")
        test_github_btn.clicked.connect(test_github)
        test_p4_btn = QPushButton("Test Perforce")
        test_p4_btn.clicked.connect(test_perforce)
        tests_row.addWidget(test_github_btn)
        tests_row.addWidget(test_p4_btn)
        tests_row.addStretch(1)
        layout.addLayout(tests_row)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        save_btn = QPushButton("Save")
        cancel_btn = QPushButton("Cancel")
        buttons.addWidget(save_btn)
        buttons.addWidget(cancel_btn)
        layout.addLayout(buttons)

        def save_vcs_settings():
            self.settings.update(pending_settings())
            self.service.save_settings(self.settings)
            try:
                from tech_connector.services.version_control_service import apply_vcs_settings

                apply_vcs_settings(self.settings)
            except Exception:
                pass
            self.update_vcs_status_card()
            self.append("\n[VCS] Saved GitHub/Perforce account settings.\n" + account_status_text(self.settings) + "\n")
            dialog.accept()

        save_btn.clicked.connect(save_vcs_settings)
        cancel_btn.clicked.connect(dialog.reject)
        dialog.exec()

    def show_github_login_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("GitHub Login")
        dialog.resize(680, 360)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        title = QLabel("GitHub Login")
        title.setStyleSheet("font-weight: bold; color: #b9dcff; font-size: 14px;")
        layout.addWidget(title)
        note = QLabel(
            "Used for GitHub API access, repository search/ingest, and Git-backed workflow features. Use GitHub CLI if installed, or paste a fine-grained token."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #888888;")
        layout.addWidget(note)

        user_row = QHBoxLayout()
        user_row.addWidget(QLabel("Username:"))
        username_edit = QLineEdit()
        username_edit.setText(self.settings.get("github_username", ""))
        username_edit.setPlaceholderText("GitHub username")
        user_row.addWidget(username_edit, 1)
        layout.addLayout(user_row)

        token_row = QHBoxLayout()
        token_row.addWidget(QLabel("Token:"))
        token_edit = QLineEdit()
        token_edit.setEchoMode(QLineEdit.Password)
        token_edit.setText(self.settings.get("github_token", ""))
        token_edit.setPlaceholderText("Fine-grained or classic GitHub token")
        token_row.addWidget(token_edit, 1)
        layout.addLayout(token_row)

        output = QPlainTextEdit()
        output.setReadOnly(True)
        output.setMaximumHeight(110)
        output.setPlainText("Use GitHub CLI login, import an existing gh token, paste a token, or test the saved token.")
        layout.addWidget(output)

        def save_settings():
            self.settings["github_username"] = username_edit.text().strip()
            self.settings["github_token"] = token_edit.text().strip()
            self.service.save_settings(self.settings)
            try:
                from tech_connector.services.version_control_service import apply_vcs_settings
                apply_vcs_settings(self.settings)
            except Exception:
                pass
            self.update_vcs_status_card()
            self.set_card("github", "ok" if self.settings.get("github_token") else "unknown", self.settings.get("github_username") or "Token saved")
            output.setPlainText("GitHub settings saved.")

        def github_cli_login():
            from tech_connector.services.version_control_service import launch_github_cli_login
            ok, msg = launch_github_cli_login()
            output.setPlainText(("OK: " if ok else "Failed: ") + msg)

        def import_gh_token():
            from tech_connector.services.version_control_service import github_token_from_cli, github_user_from_cli
            ok, token, msg = github_token_from_cli()
            lines = [("OK: " if ok else "Failed: ") + msg]
            if ok:
                token_edit.setText(token)
                user_ok, user, user_msg = github_user_from_cli()
                lines.append(("OK: " if user_ok else "Note: ") + user_msg)
                if user_ok:
                    username_edit.setText(user)
                save_settings()
            output.setPlainText("\n".join(lines))

        def test_token():
            from tech_connector.services.version_control_service import test_github_credentials
            ok, msg = test_github_credentials(token_edit.text().strip())
            output.setPlainText(("OK: " if ok else "Failed: ") + msg)
            self.set_card("github", "ok" if ok else "bad", msg.replace("GitHub ", ""))

        actions = QHBoxLayout()
        cli_btn = QPushButton("GitHub CLI Login")
        import_btn = QPushButton("Import gh Token")
        token_btn = QPushButton("Create Token")
        test_btn = QPushButton("Test GitHub")
        cli_btn.clicked.connect(github_cli_login)
        import_btn.clicked.connect(import_gh_token)
        token_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://github.com/settings/tokens")))
        test_btn.clicked.connect(test_token)
        actions.addWidget(cli_btn)
        actions.addWidget(import_btn)
        actions.addWidget(token_btn)
        actions.addWidget(test_btn)
        actions.addStretch(1)
        layout.addLayout(actions)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        save_btn = QPushButton("Save")
        close_btn = QPushButton("Close")
        save_btn.clicked.connect(save_settings)
        close_btn.clicked.connect(dialog.accept)
        buttons.addWidget(save_btn)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)
        dialog.exec()

    def show_slack_login_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Slack Login")
        dialog.resize(720, 420)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        title = QLabel("Slack Login")
        title.setStyleSheet("font-weight: bold; color: #b9dcff; font-size: 14px;")
        layout.addWidget(title)
        note = QLabel("Configure Slack output and live channel/user lookup. Webhooks send messages; bot tokens enable @channel and @user discovery.")
        note.setWordWrap(True)
        note.setStyleSheet("color: #888888;")
        layout.addWidget(note)

        enabled = QCheckBox("Enable Slack output")
        enabled.setChecked(bool(self.settings.get("notify_slack_enabled", False)))
        layout.addWidget(enabled)

        webhook_row = QHBoxLayout()
        webhook_row.addWidget(QLabel("Webhook:"))
        webhook_edit = QLineEdit()
        webhook_edit.setEchoMode(QLineEdit.Password)
        webhook_edit.setText(self.settings.get("slack_webhook_url", ""))
        webhook_edit.setPlaceholderText("https://hooks.slack.com/services/...")
        webhook_row.addWidget(webhook_edit, 1)
        layout.addLayout(webhook_row)

        token_row = QHBoxLayout()
        token_row.addWidget(QLabel("Bot token:"))
        token_edit = QLineEdit()
        token_edit.setEchoMode(QLineEdit.Password)
        token_edit.setText(self.settings.get("slack_bot_token", ""))
        token_edit.setPlaceholderText("xoxb-... with conversations:read/users:read")
        token_row.addWidget(token_edit, 1)
        token_row.addWidget(QLabel("Default channel:"))
        default_edit = QLineEdit()
        default_edit.setMaximumWidth(180)
        default_edit.setText(self.settings.get("slack_default_channel", ""))
        token_row.addWidget(default_edit)
        layout.addLayout(token_row)

        output = QPlainTextEdit()
        output.setReadOnly(True)
        output.setMaximumHeight(120)
        output.setPlainText("Save, load live names, or send a test Slack output.")
        layout.addWidget(output)

        def save_settings():
            self.settings["notify_slack_enabled"] = enabled.isChecked()
            self.settings["slack_webhook_url"] = webhook_edit.text().strip()
            self.settings["slack_bot_token"] = token_edit.text().strip()
            self.settings["slack_default_channel"] = default_edit.text().strip()
            self.service.save_settings(self.settings)
            self.set_card("slack", "ok" if (self.settings.get("slack_bot_token") or self.settings.get("slack_webhook_url")) else "unknown", self.settings.get("slack_default_channel") or "Configured")
            output.setPlainText("Slack settings saved.")

        def load_live_names():
            save_settings()
            from tech_connector.services.notification_service import fetch_slack_channels_and_users
            ok, data, msg = fetch_slack_channels_and_users(self.settings)
            if ok:
                self.settings["slack_channels"] = data.get("channels", [])
                self.settings["slack_users"] = data.get("users", [])
                self.service.save_settings(self.settings)
            output.setPlainText(("OK: " if ok else "Failed: ") + msg)
            self.set_card("slack", "ok" if ok else "bad", msg)

        def send_test():
            save_settings()
            from tech_connector.services.notification_service import send_slack_webhook
            ok, msg = send_slack_webhook(webhook_edit.text().strip(), "Tech Connector Slack test output")
            output.setPlainText(("OK: " if ok else "Failed: ") + msg)
            self.set_card("slack", "ok" if ok else "bad", "Webhook test")

        actions = QHBoxLayout()
        test_btn = QPushButton("Send Test")
        live_btn = QPushButton("Load Live Names")
        app_btn = QPushButton("Create Slack App")
        test_btn.clicked.connect(send_test)
        live_btn.clicked.connect(load_live_names)
        app_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://api.slack.com/apps")))
        actions.addWidget(test_btn)
        actions.addWidget(live_btn)
        actions.addWidget(app_btn)
        actions.addStretch(1)
        layout.addLayout(actions)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        save_btn = QPushButton("Save")
        close_btn = QPushButton("Close")
        save_btn.clicked.connect(save_settings)
        close_btn.clicked.connect(dialog.accept)
        buttons.addWidget(save_btn)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)
        dialog.exec()

    def show_discord_login_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Discord Login")
        dialog.resize(720, 460)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        title = QLabel("Discord Login")
        title.setStyleSheet("font-weight: bold; color: #b9dcff; font-size: 14px;")
        layout.addWidget(title)
        note = QLabel("Configure Discord output and live guild channel/user lookup. Webhooks send messages; bot tokens enable live @channel and @user discovery.")
        note.setWordWrap(True)
        note.setStyleSheet("color: #888888;")
        layout.addWidget(note)

        enabled = QCheckBox("Enable Discord output")
        enabled.setChecked(bool(self.settings.get("notify_discord_enabled", False)))
        layout.addWidget(enabled)

        webhook_row = QHBoxLayout()
        webhook_row.addWidget(QLabel("Webhook:"))
        webhook_edit = QLineEdit()
        webhook_edit.setEchoMode(QLineEdit.Password)
        webhook_edit.setText(self.settings.get("discord_webhook_url", ""))
        webhook_edit.setPlaceholderText("https://discord.com/api/webhooks/...")
        webhook_row.addWidget(webhook_edit, 1)
        webhook_row.addWidget(QLabel("Name:"))
        name_edit = QLineEdit()
        name_edit.setMaximumWidth(150)
        name_edit.setText(self.settings.get("discord_username", "Tech Connector"))
        webhook_row.addWidget(name_edit)
        layout.addLayout(webhook_row)

        token_row = QHBoxLayout()
        token_row.addWidget(QLabel("Bot token:"))
        token_edit = QLineEdit()
        token_edit.setEchoMode(QLineEdit.Password)
        token_edit.setText(self.settings.get("discord_bot_token", ""))
        token_edit.setPlaceholderText("Discord bot token")
        token_row.addWidget(token_edit, 1)
        token_row.addWidget(QLabel("Guild ID:"))
        guild_edit = QLineEdit()
        guild_edit.setMaximumWidth(180)
        guild_edit.setText(self.settings.get("discord_guild_id", ""))
        token_row.addWidget(guild_edit)
        layout.addLayout(token_row)

        default_row = QHBoxLayout()
        default_row.addWidget(QLabel("Default channel:"))
        default_edit = QLineEdit()
        default_edit.setText(self.settings.get("discord_default_channel", ""))
        default_row.addWidget(default_edit, 1)
        layout.addLayout(default_row)

        output = QPlainTextEdit()
        output.setReadOnly(True)
        output.setMaximumHeight(120)
        output.setPlainText("Save, load live names, or send a test Discord output.")
        layout.addWidget(output)

        def save_settings():
            self.settings["notify_discord_enabled"] = enabled.isChecked()
            self.settings["discord_webhook_url"] = webhook_edit.text().strip()
            self.settings["discord_username"] = name_edit.text().strip() or "Tech Connector"
            self.settings["discord_bot_token"] = token_edit.text().strip()
            self.settings["discord_guild_id"] = guild_edit.text().strip()
            self.settings["discord_default_channel"] = default_edit.text().strip()
            self.service.save_settings(self.settings)
            self.set_card("discord", "ok" if (self.settings.get("discord_bot_token") or self.settings.get("discord_webhook_url")) else "unknown", self.settings.get("discord_default_channel") or "Configured")
            output.setPlainText("Discord settings saved.")

        def load_live_names():
            save_settings()
            from tech_connector.services.notification_service import fetch_discord_channels_and_users
            ok, data, msg = fetch_discord_channels_and_users(self.settings)
            if ok:
                self.settings["discord_channels"] = data.get("channels", [])
                self.settings["discord_users"] = data.get("users", [])
                self.service.save_settings(self.settings)
            output.setPlainText(("OK: " if ok else "Failed: ") + msg)
            self.set_card("discord", "ok" if ok else "bad", msg)

        def send_test():
            save_settings()
            from tech_connector.services.notification_service import send_discord_webhook
            ok, msg = send_discord_webhook(webhook_edit.text().strip(), "Tech Connector Discord test output", username=name_edit.text().strip() or "Tech Connector")
            output.setPlainText(("OK: " if ok else "Failed: ") + msg)
            self.set_card("discord", "ok" if ok else "bad", "Webhook test")

        actions = QHBoxLayout()
        test_btn = QPushButton("Send Test")
        live_btn = QPushButton("Load Live Names")
        app_btn = QPushButton("Developer Portal")
        test_btn.clicked.connect(send_test)
        live_btn.clicked.connect(load_live_names)
        app_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://discord.com/developers/applications")))
        actions.addWidget(test_btn)
        actions.addWidget(live_btn)
        actions.addWidget(app_btn)
        actions.addStretch(1)
        layout.addLayout(actions)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        save_btn = QPushButton("Save")
        close_btn = QPushButton("Close")
        save_btn.clicked.connect(save_settings)
        close_btn.clicked.connect(dialog.accept)
        buttons.addWidget(save_btn)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)
        dialog.exec()
