"""Add integrations and manage connected applications, logs and notifications."""

from __future__ import annotations

from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)


class IntegrationSettingsMixin:
    """Add integrations and manage connected applications, logs and notifications."""

    def show_add_integration_package_dialog(self):
        from tech_connector.services.integration_package_service import (
            PACKAGE_TYPES,
            build_package_manifest,
            create_integration_package,
            format_integration_plan_card,
            load_integration_packages,
        )

        dialog = QDialog(self)
        dialog.setWindowTitle("Add Integration Package")
        dialog.resize(820, 620)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        title = QLabel("Add Integration Package")
        title.setStyleSheet("font-weight: bold; color: #b9dcff; font-size: 14px;")
        layout.addWidget(title)

        note = QLabel(
            "Create a controlled package for a DCC, communication portal, design board, storage system, devops service, or custom/internal app. The package starts as discovered only; live actions stay disabled until configured and validated."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #888888;")
        layout.addWidget(note)

        form_row = QHBoxLayout()
        form_row.addWidget(QLabel("Name:"))
        name_edit = QLineEdit()
        name_edit.setPlaceholderText("Miro, Microsoft Teams, Houdini, internal review API")
        form_row.addWidget(name_edit, 1)
        form_row.addWidget(QLabel("Type:"))
        type_box = QComboBox()
        type_keys = list(PACKAGE_TYPES.keys())
        for key in type_keys:
            spec = PACKAGE_TYPES[key]
            examples = ", ".join(spec.get("examples", [])[:3])
            type_box.addItem(f"{spec['label']} ({examples})", key)
        form_row.addWidget(type_box, 1)
        layout.addLayout(form_row)

        description_edit = QLineEdit()
        description_edit.setPlaceholderText("What should Tech Connector eventually do with this integration?")
        layout.addWidget(description_edit)

        source_edit = QLineEdit()
        source_edit.setPlaceholderText("Optional official docs/API URL")
        layout.addWidget(source_edit)

        preview = QPlainTextEdit()
        preview.setReadOnly(True)
        preview.setMinimumHeight(220)
        layout.addWidget(preview, 1)

        existing = load_integration_packages()
        existing_label = QLabel(
            f"Existing packages: {len(existing)}"
            + (f" ({', '.join(pkg.get('name', pkg.get('id', '')) for pkg in existing[:5])})" if existing else "")
        )
        existing_label.setWordWrap(True)
        existing_label.setStyleSheet("color: #8fb9c9; font-size: 11px;")
        layout.addWidget(existing_label)

        def current_manifest():
            return build_package_manifest(
                name_edit.text().strip() or "New Integration",
                type_box.currentData() or "custom",
                description_edit.text().strip(),
                source_edit.text().strip(),
            )

        def refresh_preview():
            manifest = current_manifest()
            preview.setPlainText(
                format_integration_plan_card(manifest).replace("**", "").replace("`", "")
            )

        name_edit.textChanged.connect(refresh_preview)
        type_box.currentIndexChanged.connect(refresh_preview)
        description_edit.textChanged.connect(refresh_preview)
        source_edit.textChanged.connect(refresh_preview)
        refresh_preview()

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        create_btn = QPushButton("Create Package")
        cancel_btn = QPushButton("Cancel")
        buttons.addWidget(create_btn)
        buttons.addWidget(cancel_btn)
        layout.addLayout(buttons)

        def create_package():
            name = name_edit.text().strip()
            if not name:
                QMessageBox.information(dialog, "Name Required", "Enter an integration name first.")
                return

            manifest = current_manifest()
            review_card = (
                "**Operation Review: Add Integration Package**\n\n"
                f"Intent: create a scaffold for **{manifest.get('name')}**.\n\n"
                f"Type: {manifest.get('type_label')}.\n\n"
                "Plan: create package folders, write `package.json`, add knowledge/bridge/prompt/test placeholders, keep all live actions disabled until configuration and validation.\n\n"
                "Risk: low. This only writes new scaffold files under `integration_packages/`."
            )
            if hasattr(self, "append"):
                self.append("\n" + review_card + "\n")

            ok, msg, payload = create_integration_package(
                name,
                type_box.currentData() or "custom",
                description_edit.text().strip(),
                source_edit.text().strip(),
            )
            if ok:
                if hasattr(self, "append"):
                    self.append("\n" + format_integration_plan_card(payload, payload.get("path", "")) + "\n")
                if hasattr(self, "update_integrations_status_card"):
                    self.update_integrations_status_card()
                QMessageBox.information(dialog, "Integration Package Created", msg)
                dialog.accept()
            else:
                QMessageBox.warning(dialog, "Integration Package", msg)

        create_btn.clicked.connect(create_package)
        cancel_btn.clicked.connect(dialog.reject)
        dialog.exec()

    def show_backend_log_dialog(self):
        from tech_connector.services.diagnostic_service import clear_backend_log, read_backend_log

        dialog = QDialog(self)
        dialog.setWindowTitle("Backend Operation Log")
        dialog.resize(900, 640)
        layout = QVBoxLayout(dialog)
        title = QLabel("Backend Operation Log")
        title.setStyleSheet("font-weight: bold; color: #b9dcff; font-size: 14px;")
        layout.addWidget(title)

        note = QLabel(
            "Shows backend commands, bridge setup attempts, return codes, stdout/stderr, and captured errors. This is intentionally more verbose than chat."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #888888;")
        layout.addWidget(note)

        log_view = QPlainTextEdit()
        log_view.setReadOnly(True)
        layout.addWidget(log_view, 1)

        def refresh():
            log_view.setPlainText(read_backend_log(limit=400))
            cursor = log_view.textCursor()
            cursor.movePosition(QTextCursor.End)
            log_view.setTextCursor(cursor)

        def clear():
            clear_backend_log()
            refresh()

        buttons = QHBoxLayout()
        refresh_btn = QPushButton("Refresh")
        clear_btn = QPushButton("Clear")
        close_btn = QPushButton("Close")
        refresh_btn.clicked.connect(refresh)
        clear_btn.clicked.connect(clear)
        close_btn.clicked.connect(dialog.accept)
        buttons.addWidget(refresh_btn)
        buttons.addWidget(clear_btn)
        buttons.addStretch(1)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)

        refresh()
        dialog.exec()

    def show_notification_outputs_dialog(self):
        from tech_connector.services.notification_service import send_pipeline_output

        dialog = QDialog(self)
        dialog.setWindowTitle("Notification Outputs")
        dialog.resize(780, 680)
        layout = QVBoxLayout(dialog)

        title = QLabel("Notification Outputs")
        title.setStyleSheet("font-weight: bold; color: #b9dcff; font-size: 14px;")
        layout.addWidget(title)

        note = QLabel(
            "Route pipeline output to Slack, Discord, or email. Webhooks send output; bot/API tokens let Tech Connector load live channel and user names for @mentions."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #888888;")
        layout.addWidget(note)

        slack_enabled = QCheckBox("Enable Slack output")
        slack_enabled.setChecked(bool(self.settings.get("notify_slack_enabled", False)))
        layout.addWidget(slack_enabled)

        slack_row = QHBoxLayout()
        slack_row.addWidget(QLabel("Slack webhook:"))
        slack_webhook_edit = QLineEdit()
        slack_webhook_edit.setEchoMode(QLineEdit.Password)
        slack_webhook_edit.setText(self.settings.get("slack_webhook_url", ""))
        slack_webhook_edit.setPlaceholderText("https://hooks.slack.com/services/...")
        slack_row.addWidget(slack_webhook_edit, 1)
        layout.addLayout(slack_row)

        slack_api_row = QHBoxLayout()
        slack_api_row.addWidget(QLabel("Slack bot token:"))
        slack_token_edit = QLineEdit()
        slack_token_edit.setEchoMode(QLineEdit.Password)
        slack_token_edit.setText(self.settings.get("slack_bot_token", ""))
        slack_token_edit.setPlaceholderText("xoxb-... for live channels/users")
        slack_api_row.addWidget(slack_token_edit, 1)
        slack_api_row.addWidget(QLabel("Default channel:"))
        slack_default_edit = QLineEdit()
        slack_default_edit.setMaximumWidth(160)
        slack_default_edit.setText(self.settings.get("slack_default_channel", ""))
        slack_api_row.addWidget(slack_default_edit)
        layout.addLayout(slack_api_row)

        discord_enabled = QCheckBox("Enable Discord output")
        discord_enabled.setChecked(bool(self.settings.get("notify_discord_enabled", False)))
        layout.addWidget(discord_enabled)

        discord_row = QHBoxLayout()
        discord_row.addWidget(QLabel("Discord webhook:"))
        discord_webhook_edit = QLineEdit()
        discord_webhook_edit.setEchoMode(QLineEdit.Password)
        discord_webhook_edit.setText(self.settings.get("discord_webhook_url", ""))
        discord_webhook_edit.setPlaceholderText("https://discord.com/api/webhooks/...")
        discord_row.addWidget(discord_webhook_edit, 1)
        discord_row.addWidget(QLabel("Name:"))
        discord_name_edit = QLineEdit()
        discord_name_edit.setMaximumWidth(140)
        discord_name_edit.setText(self.settings.get("discord_username", "Tech Connector"))
        discord_row.addWidget(discord_name_edit)
        layout.addLayout(discord_row)

        discord_api_row = QHBoxLayout()
        discord_api_row.addWidget(QLabel("Discord bot token:"))
        discord_token_edit = QLineEdit()
        discord_token_edit.setEchoMode(QLineEdit.Password)
        discord_token_edit.setText(self.settings.get("discord_bot_token", ""))
        discord_token_edit.setPlaceholderText("Bot token for live guild data")
        discord_api_row.addWidget(discord_token_edit, 1)
        discord_api_row.addWidget(QLabel("Guild ID:"))
        discord_guild_edit = QLineEdit()
        discord_guild_edit.setMaximumWidth(180)
        discord_guild_edit.setText(self.settings.get("discord_guild_id", ""))
        discord_api_row.addWidget(discord_guild_edit)
        discord_api_row.addWidget(QLabel("Default:"))
        discord_default_edit = QLineEdit()
        discord_default_edit.setMaximumWidth(150)
        discord_default_edit.setText(self.settings.get("discord_default_channel", ""))
        discord_api_row.addWidget(discord_default_edit)
        layout.addLayout(discord_api_row)

        email_enabled = QCheckBox("Enable email output")
        email_enabled.setChecked(bool(self.settings.get("notify_email_enabled", False)))
        layout.addWidget(email_enabled)

        smtp_row = QHBoxLayout()
        smtp_row.addWidget(QLabel("SMTP host:"))
        smtp_host_edit = QLineEdit()
        smtp_host_edit.setText(self.settings.get("email_smtp_host", "smtp.gmail.com"))
        smtp_row.addWidget(smtp_host_edit, 1)
        smtp_row.addWidget(QLabel("Port:"))
        smtp_port_edit = QLineEdit()
        smtp_port_edit.setMaximumWidth(70)
        smtp_port_edit.setText(str(self.settings.get("email_smtp_port", 587)))
        smtp_row.addWidget(smtp_port_edit)
        layout.addLayout(smtp_row)

        auth_row = QHBoxLayout()
        auth_row.addWidget(QLabel("Username:"))
        email_user_edit = QLineEdit()
        email_user_edit.setText(self.settings.get("email_username", ""))
        auth_row.addWidget(email_user_edit, 1)
        auth_row.addWidget(QLabel("Password/token:"))
        email_password_edit = QLineEdit()
        email_password_edit.setEchoMode(QLineEdit.Password)
        email_password_edit.setText(self.settings.get("email_password", ""))
        auth_row.addWidget(email_password_edit, 1)
        layout.addLayout(auth_row)

        address_row = QHBoxLayout()
        address_row.addWidget(QLabel("From:"))
        email_from_edit = QLineEdit()
        email_from_edit.setText(self.settings.get("email_from", ""))
        email_from_edit.setPlaceholderText("Defaults to username")
        address_row.addWidget(email_from_edit, 1)
        address_row.addWidget(QLabel("To:"))
        email_to_edit = QLineEdit()
        email_to_edit.setText(self.settings.get("email_to", ""))
        email_to_edit.setPlaceholderText("one@example.com, two@example.com")
        address_row.addWidget(email_to_edit, 1)
        layout.addLayout(address_row)

        tls_row = QHBoxLayout()
        email_tls_checkbox = QCheckBox("STARTTLS")
        email_tls_checkbox.setChecked(bool(self.settings.get("email_use_tls", True)))
        email_ssl_checkbox = QCheckBox("SSL")
        email_ssl_checkbox.setChecked(bool(self.settings.get("email_use_ssl", False)))
        tls_row.addWidget(email_tls_checkbox)
        tls_row.addWidget(email_ssl_checkbox)
        tls_row.addStretch(1)
        layout.addLayout(tls_row)

        output = QPlainTextEdit()
        output.setReadOnly(True)
        output.setMaximumHeight(140)
        output.setPlainText("Save settings or send a test notification.")
        layout.addWidget(output)

        def pending_settings():
            data = dict(self.settings)
            data["notify_slack_enabled"] = slack_enabled.isChecked()
            data["slack_webhook_url"] = slack_webhook_edit.text().strip()
            data["slack_bot_token"] = slack_token_edit.text().strip()
            data["slack_default_channel"] = slack_default_edit.text().strip()
            data["notify_discord_enabled"] = discord_enabled.isChecked()
            data["discord_webhook_url"] = discord_webhook_edit.text().strip()
            data["discord_username"] = discord_name_edit.text().strip() or "Tech Connector"
            data["discord_bot_token"] = discord_token_edit.text().strip()
            data["discord_guild_id"] = discord_guild_edit.text().strip()
            data["discord_default_channel"] = discord_default_edit.text().strip()
            data["notify_email_enabled"] = email_enabled.isChecked()
            data["email_smtp_host"] = smtp_host_edit.text().strip()
            try:
                data["email_smtp_port"] = int(smtp_port_edit.text().strip() or 587)
            except ValueError:
                data["email_smtp_port"] = 587
            data["email_username"] = email_user_edit.text().strip()
            data["email_password"] = email_password_edit.text()
            data["email_from"] = email_from_edit.text().strip()
            data["email_to"] = email_to_edit.text().strip()
            data["email_use_tls"] = email_tls_checkbox.isChecked()
            data["email_use_ssl"] = email_ssl_checkbox.isChecked()
            return data

        def save_settings():
            self.settings.update(pending_settings())
            self.service.save_settings(self.settings)
            from tech_connector.services.connected_account_service import connected_account_status

            rows = [
                connected_account_status(self.settings, "slack"),
                connected_account_status(self.settings, "discord"),
                connected_account_status(self.settings, "email"),
            ]
            output.setPlainText("Notification output settings saved.\n" + "\n".join(row["summary"] for row in rows))

        def load_live_names():
            save_settings()
            from tech_connector.services.notification_service import (
                fetch_discord_channels_and_users,
                fetch_slack_channels_and_users,
            )

            lines = []
            slack_ok, slack_data, slack_msg = fetch_slack_channels_and_users(self.settings)
            if slack_ok:
                self.settings["slack_channels"] = slack_data.get("channels", [])
                self.settings["slack_users"] = slack_data.get("users", [])
            lines.append(("OK: " if slack_ok else "Failed: ") + slack_msg)
            discord_ok, discord_data, discord_msg = fetch_discord_channels_and_users(self.settings)
            if discord_ok:
                self.settings["discord_channels"] = discord_data.get("channels", [])
                self.settings["discord_users"] = discord_data.get("users", [])
            lines.append(("OK: " if discord_ok else "Failed: ") + discord_msg)
            self.service.save_settings(self.settings)
            output.setPlainText("\n".join(lines))

        def send_test():
            save_settings()
            results = send_pipeline_output(
                self.settings,
                "Tech Connector Test Pipeline Output",
                "This is a test notification from Tech Connector.",
                status="test",
                source="Notification Outputs",
            )
            output.setPlainText(str(results))

        buttons = QHBoxLayout()
        test_btn = QPushButton("Send Test Output")
        load_live_btn = QPushButton("Load Live Names")
        save_btn = QPushButton("Save")
        close_btn = QPushButton("Close")
        test_btn.clicked.connect(send_test)
        load_live_btn.clicked.connect(load_live_names)
        save_btn.clicked.connect(save_settings)
        close_btn.clicked.connect(dialog.accept)
        buttons.addWidget(test_btn)
        buttons.addWidget(load_live_btn)
        buttons.addStretch(1)
        buttons.addWidget(save_btn)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)

        dialog.exec()

    def show_connected_application_status_dialog(self):
        from tech_connector.services.connected_account_service import format_connected_application_status

        dialog = QDialog(self)
        dialog.setWindowTitle("Connected Application Capability Status")
        dialog.resize(760, 520)
        layout = QVBoxLayout(dialog)
        title = QLabel("Connected Application Capability Status")
        title.setStyleSheet("font-weight: bold; color: #b9dcff; font-size: 14px;")
        layout.addWidget(title)
        output = QPlainTextEdit()
        output.setReadOnly(True)
        layout.addWidget(output, 1)

        def refresh():
            output.setPlainText(format_connected_application_status(self.settings, self.command_router))

        buttons = QHBoxLayout()
        refresh_btn = QPushButton("Refresh")
        close_btn = QPushButton("Close")
        refresh_btn.clicked.connect(refresh)
        close_btn.clicked.connect(dialog.accept)
        buttons.addStretch(1)
        buttons.addWidget(refresh_btn)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)
        refresh()
        dialog.exec()
