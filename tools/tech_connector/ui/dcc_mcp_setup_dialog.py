"""Focused MCP server setup dialog launched from DCC status cards."""

from __future__ import annotations

from pathlib import Path
from html import escape

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QListWidget,
    QTextBrowser,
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

        explore = QPushButton("Explore free open-source MCP options…")
        explore.clicked.connect(lambda: FreeMcpOptionsDialog(self.host, self).exec())
        layout.addWidget(explore)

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


class FreeMcpOptionsDialog(QDialog):
    """Offline optional-provider browser; never starts or installs a server."""

    def __init__(self, host: str = "", parent=None):
        super().__init__(parent)
        from tech_connector.services.vendor_mcp_service import free_open_source_mcp_options
        self.options = free_open_source_mcp_options()
        self.setWindowTitle("Free open-source MCP options")
        self.resize(880, 580)
        layout = QVBoxLayout(self)
        intro = QLabel(
            "Optional community tools with reviewed open-source licenses. "
            "Choose an option to see its purpose, license and setup requirements. "
            "Browsing this list does not install plugins or start servers."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.host_box = QComboBox()
        self.host_box.setAccessibleName("Filter open-source MCP options by application")
        self.host_box.addItem("All applications", "")
        for name in sorted({name for entry in self.options.values() for name in entry['hosts']}):
            self.host_box.addItem({'unreal':'Unreal Engine', '3dsmax':'3ds Max'}.get(name, name.title()), name)
        layout.addWidget(self.host_box)
        row = QHBoxLayout()
        self.option_list = QListWidget()
        self.option_list.setAccessibleName("Free open-source MCP options")
        self.option_list.setMinimumWidth(210)
        row.addWidget(self.option_list, 1)
        self.details = QTextBrowser()
        self.details.setAccessibleName("MCP option license and setup details")
        self.details.setOpenExternalLinks(True)
        row.addWidget(self.details, 2)
        layout.addLayout(row, 1)
        footer = QHBoxLayout()
        self.setup_button = QPushButton("View upstream setup")
        self.setup_button.clicked.connect(self._open_setup)
        footer.addWidget(self.setup_button)
        footer.addStretch(1)
        close_button = QPushButton("Close")
        close_button.clicked.connect(self.reject)
        footer.addWidget(close_button)
        layout.addLayout(footer)
        self.host_box.currentIndexChanged.connect(self._refresh)
        self.option_list.currentRowChanged.connect(self._show_option)
        index = self.host_box.findData(str(host).casefold())
        if index >= 0:
            self.host_box.setCurrentIndex(index)
        self._refresh()

    def _refresh(self):
        host = self.host_box.currentData() or ''
        self.visible_options = [(key, entry) for key, entry in self.options.items()
                                if not host or host in entry['hosts']]
        self.option_list.clear()
        self.option_list.addItems([entry['name'] for _key, entry in self.visible_options])
        self.option_list.setCurrentRow(0 if self.visible_options else -1)

    def _show_option(self, index):
        valid = 0 <= index < len(self.visible_options)
        self.setup_button.setEnabled(valid)
        if not valid:
            self.details.setPlainText("No reviewed options for this application yet. The Tech Connector bridge remains available.")
            return
        entry = self.visible_options[index][1]
        text = lambda key: escape(str(entry[key]))
        components = entry.get('component_licenses') or {}
        license_note = ('<p>The source and Python package are MIT licensed. '
                        'The Blender Extensions ZIP is GPL-3.0-or-later; retain its separate notices.</p>') if components else ''
        self.details.setHtml(
            f"<h2>{text('name')}</h2><p>Community open source · {text('license')}</p>"
            f"<p>{text('purpose')}</p><h3>Compatibility</h3><p>{text('compatibility')}</p>"
            f"<h3>Setup</h3><p>{text('setup')}</p>"
            "<p><b>Not installed by this catalog. Live integration not yet qualified.</b> "
            "Install and connect a chosen provider through the existing MCP manager. "
            "Keep one preferred provider per application to avoid redundant discovery and startup work.</p>"
            f"<h3>Source and license</h3><p><a href=\"{text('source_url')}\">Source repository and setup</a> · "
            f"<a href=\"{text('license_url')}\">License text</a></p>{license_note}"
            f"<p>Source license reviewed {text('license_reviewed_on')}. "
            "Release dependencies and application compatibility still require review before bundling.</p>"
        )

    def _open_setup(self):
        index = self.option_list.currentRow()
        if 0 <= index < len(self.visible_options):
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl(self.visible_options[index][1]['source_url']))
