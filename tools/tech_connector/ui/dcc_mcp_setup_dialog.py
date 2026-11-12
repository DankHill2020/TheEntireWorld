"""Focused MCP server setup dialog launched from DCC status cards."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QVBoxLayout,
)

from tech_connector.models.constants import TOOLS_ROOT
from tech_connector.services.mcp_config_service import McpConfigError, save_external_mcp_server


class DccMcpSetupDialog(QDialog):
    def __init__(self, host: str, settings: dict, parent=None, *, providers=None):
        super().__init__(parent)
        self.host = str(host or "dcc").strip().casefold()
        self.settings = settings
        self.providers = list(providers or [])
        self.saved_server_name = ""
        self.setWindowTitle(f"Connect {self.host.title()} to MCP")
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        explanation = QLabel(
            "Choose a detected MCP server or define a connection for this application. "
            "The Tech Connector bridge remains available if you switch back later."
        )
        explanation.setWordWrap(True)
        layout.addWidget(explanation)

        form = QFormLayout()
        self.provider_box = QComboBox()
        if self.providers:
            for provider in self.providers:
                self.provider_box.addItem(
                    str(provider.get("label") or provider.get("server") or "Detected MCP"),
                    str(provider.get("server") or ""),
                )
            self.provider_box.addItem("Set up a new MCP connection…", "")
            self.provider_box.currentIndexChanged.connect(self._sync_connection_fields)
            form.addRow("MCP server", self.provider_box)
        self.name_edit = QLineEdit(f"third_party_{self.host}")
        form.addRow("Server name", self.name_edit)
        self.transport_box = QComboBox()
        self.transport_box.addItem("Local command (stdio)", "stdio")
        self.transport_box.addItem("HTTP MCP endpoint", "http")
        form.addRow("Connection", self.transport_box)
        self.command_edit = QLineEdit()
        self.command_edit.setPlaceholderText("Full path to executable, uvx, npx, or python")
        form.addRow("Command or URL", self.command_edit)
        self.args_edit = QPlainTextEdit()
        self.args_edit.setPlaceholderText("Arguments, one per line")
        self.args_edit.setMaximumHeight(92)
        form.addRow("Arguments", self.args_edit)
        self.env_edit = QPlainTextEdit()
        self.env_edit.setPlaceholderText("Optional environment entries, one KEY=VALUE per line")
        self.env_edit.setMaximumHeight(92)
        form.addRow("Environment", self.env_edit)
        layout.addLayout(form)

        hint = QLabel(
            "Prefer environment references for secrets. External MCP tools remain subject to "
            "Tech Connector approval and read-only metadata checks."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("Connect")
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._sync_connection_fields()

    def _sync_connection_fields(self):
        use_existing = bool(self.providers and self.provider_box.currentData())
        for widget in (
            self.name_edit,
            self.transport_box,
            self.command_edit,
            self.args_edit,
            self.env_edit,
        ):
            widget.setEnabled(not use_existing)

    def _target_path(self) -> Path:
        configured = str(self.settings.get("tools_project_dir") or "").strip()
        root = Path(configured).expanduser() if configured else Path(TOOLS_ROOT)
        return root / ".mcp.json"

    def _save(self):
        existing = str(self.provider_box.currentData() or "") if self.providers else ""
        if existing:
            self.saved_server_name = existing
            self.accept()
            return
        name = self.name_edit.text().strip()
        endpoint = self.command_edit.text().strip()
        transport = str(self.transport_box.currentData() or "stdio")
        if not endpoint:
            QMessageBox.warning(self, "MCP setup", "Enter a command or HTTP MCP URL.")
            return
        if transport == "http":
            spec = {"type": "http", "url": endpoint}
        else:
            spec = {
                "command": endpoint,
                "args": [line.strip() for line in self.args_edit.toPlainText().splitlines() if line.strip()],
            }
            environment = {}
            for line in self.env_edit.toPlainText().splitlines():
                line = line.strip()
                if not line:
                    continue
                if "=" not in line:
                    QMessageBox.warning(self, "MCP setup", f"Environment entry needs KEY=VALUE: {line}")
                    return
                key, value = line.split("=", 1)
                environment[key.strip()] = value.strip()
            if environment:
                spec["env"] = environment
        try:
            save_external_mcp_server(self._target_path(), name, spec)
        except McpConfigError as exc:
            QMessageBox.warning(self, "MCP setup", str(exc))
            return
        self.saved_server_name = name
        self.accept()
