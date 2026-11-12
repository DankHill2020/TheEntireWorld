"""Local, clickable UI documentation for the installed desktop application."""

from __future__ import annotations

from pathlib import Path
import re

from PySide6.QtCore import Qt, QUrl, QTimer
from PySide6.QtGui import QDesktopServices, QImageReader, QTextCursor, QColor
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QMessageBox, QPushButton, QTextBrowser, QVBoxLayout

from tech_connector.models.constants import APP_ROOT

ONLINE_UI_GUIDE_URL = "https://theentireworld.net/wp-content/dist/tech-connector-guide/index.html"


def open_online_ui_documentation(parent=None) -> bool:
    """Ask the system browser to open the public guide."""
    if QDesktopServices.openUrl(QUrl(ONLINE_UI_GUIDE_URL)):
        return True
    QMessageBox.warning(parent, "UI Guide unavailable", f"Could not open the online guide:\n{ONLINE_UI_GUIDE_URL}")
    return False


_PAGES = (
    ("Library index", "ui/README.md"),
    ("Garden UI and workflows", "ui/GARDEN.md"),
    ("Ophanim UI and workflows", "ui/OPHANIM.md"),
    ("Desktop guide", "UI_USER_GUIDE.md"),
    ("MCP and agent tools", "MCP_USER_GUIDE.md"),
    ("Unreal MCP auto-detection", "UNREAL_MCP_AUTODETECTION_WALKTHROUGH.md"),
    ("Desktop workspaces", "ui/WORKSPACES.md"),
    ("Keyboard shortcuts", "ui/HOTKEYS.md"),
    ("Menus and tooling", "ui/TOOLING_REFERENCE.md"),
    ("Assets browser", "ui/ASSETS.md"),
    ("DCC workflows", "ui/DCC_WORKFLOWS.md"),
    ("Engine asset editors", "ui/ENGINE_EDITORS.md"),
    ("Animation and pose updates", "ui/ENGINE_ANIMATION.md"),
    ("Engine conversion", "ui/CONVERSION.md"),
    ("Ophanim tools and automation", "ui/OPHANIM_TOOLS.md"),
    ("Modules and languages", "ui/MODULES_AND_LANGUAGES.md"),
    ("Add a host application", "ui/ADD_A_HOST.md"),
    ("Customize modules", "CUSTOMIZATION_GUIDE.md"),
    ("API reference", "ui/API_REFERENCE.md"),
    ("Native host APIs", "NATIVE_DCC_API.md"),
    ("Headless API", "HEADLESS_API.md"),
    ("Reasoning API", "REASONING_RUNTIME_API.md"),
    ("Connected services", "INTEGRATIONS_API.md"),
    ("DCC function catalog", "API_FUNCTION_CATALOG.md"),
)


class DocumentationBrowser(QDialog):
    """Browse the bundled Markdown without leaving Tech Connector."""

    def __init__(self, parent=None, docs_root: Path | None = None):
        super().__init__(parent)
        self.docs_root = (docs_root or APP_ROOT / "docs").resolve()
        self.current_page: Path | None = None
        self.setWindowTitle("Tech Connector UI Guide")
        self.resize(1120, 760)

        layout = QHBoxLayout(self)
        sidebar = QVBoxLayout()
        self.search_input = QLineEdit(self)
        self.search_input.setPlaceholderText("Search API and guide")
        self.search_input.setAccessibleName("Search API and guide")
        self.search_input.textChanged.connect(self._search)
        sidebar.addWidget(self.search_input)
        self.search_results = QListWidget(self)
        self.search_results.setAccessibleName("Documentation search results")
        self.search_results.setMaximumHeight(260)
        self.search_results.setVisible(False)
        self.search_results.itemActivated.connect(self._open_search_result)
        self.search_results.itemClicked.connect(self._open_search_result)
        sidebar.addWidget(self.search_results)
        self.page_list = QListWidget(self)
        self.page_list.setFixedWidth(250)
        for title, relative in _PAGES:
            self.page_list.addItem(title)
            self.page_list.item(self.page_list.count() - 1).setData(Qt.UserRole, relative)
        sidebar.addWidget(self.page_list, 1)
        layout.addLayout(sidebar)
        self._search_index: list[tuple[str, str, str]] | None = None

        content = QVBoxLayout()
        heading = QHBoxLayout()
        heading.addWidget(QLabel("Tech Connector UI Guide · Local copy", self))
        heading.addStretch(1)
        online_button = QPushButton("Open online guide", self)
        online_button.setAccessibleName("Open online UI guide in browser")
        online_button.clicked.connect(lambda: open_online_ui_documentation(self))
        heading.addWidget(online_button)
        content.addLayout(heading)
        self.browser = QTextBrowser(self)
        self.browser.setOpenLinks(False)
        self.browser.setOpenExternalLinks(False)
        self.browser.anchorClicked.connect(self._follow_link)
        content.addWidget(self.browser)
        layout.addLayout(content, 1)

        self.page_list.currentItemChanged.connect(
            lambda item, _old: self.open_page(self.docs_root / item.data(Qt.UserRole)) if item else None
        )
        self.page_list.setCurrentRow(0)

    def open_page(self, path: Path, anchor: str = "") -> bool:
        path = path.resolve()
        if not path.is_relative_to(self.docs_root) or path.suffix.lower() != ".md" or not path.is_file():
            return False
        self.current_page = path
        markdown = path.read_text(encoding="utf-8")

        def local_image(match: re.Match[str]) -> str:
            target = (path.parent / match.group(2)).resolve()
            if target.is_relative_to(self.docs_root) and target.is_file():
                return f"{match.group(1)}{target.as_uri()}{match.group(3)}"
            return match.group(0)

        markdown = re.sub(r"(!\[[^\]]*\]\()([^)]*)(\))", local_image, markdown)
        self.browser.setMarkdown(markdown)
        self.browser.document().setBaseUrl(QUrl.fromLocalFile(str(path.parent) + "/"))
        if anchor:
            self.browser.scrollToAnchor(anchor)
        else:
            self.browser.verticalScrollBar().setValue(0)
        for row in range(self.page_list.count()):
            if (self.docs_root / self.page_list.item(row).data(Qt.UserRole)).resolve() == path:
                self.page_list.blockSignals(True)
                self.page_list.setCurrentRow(row)
                self.page_list.blockSignals(False)
                break
        self._fit_images()
        return True

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "browser"):
            QTimer.singleShot(0, self._fit_images)

    def _fit_images(self) -> None:
        """Fit local screenshots and keep guide links readable on the dark theme."""
        if not hasattr(self, "browser"):
            return
        available = max(100, self.browser.viewport().width() - 24)
        document = self.browser.document()
        block = document.begin()
        while block.isValid():
            iterator = block.begin()
            while not iterator.atEnd():
                fragment = iterator.fragment()
                if fragment.isValid() and fragment.charFormat().isAnchor():
                    link_format = fragment.charFormat()
                    if link_format.foreground().color() != QColor("#70d6ff"):
                        link_format.setForeground(QColor("#70d6ff"))
                        cursor = QTextCursor(document)
                        cursor.setPosition(fragment.position())
                        cursor.setPosition(fragment.position() + fragment.length(), QTextCursor.KeepAnchor)
                        cursor.setCharFormat(link_format)
                if fragment.isValid() and fragment.charFormat().isImageFormat():
                    image_format = fragment.charFormat().toImageFormat()
                    url = QUrl(image_format.name())
                    if url.isLocalFile():
                        path = Path(url.toLocalFile()).resolve()
                        if path.is_relative_to(self.docs_root):
                            size = QImageReader(str(path)).size()
                            if size.isValid():
                                width = min(size.width(), available)
                                height = size.height() * width / max(1, size.width())
                                if image_format.width() != width or image_format.height() != height:
                                    image_format.setWidth(width)
                                    image_format.setHeight(height)
                                    cursor = QTextCursor(document)
                                    cursor.setPosition(fragment.position())
                                    cursor.setPosition(fragment.position() + fragment.length(), QTextCursor.KeepAnchor)
                                    cursor.setCharFormat(image_format)
                iterator += 1
            block = block.next()

    def _follow_link(self, url: QUrl) -> None:
        if url.scheme() in {"https", "http"}:
            QDesktopServices.openUrl(url)
            return
        if self.current_page is None:
            return
        if url.scheme() and url.scheme() != "file":
            return
        if url.scheme() == "file":
            target = Path(url.toLocalFile())
        elif url.path():
            target = self.current_page.parent / url.path()
        else:
            target = self.current_page
        self.open_page(target, url.fragment())

    def _build_search_index(self) -> list[tuple[str, str, str]]:
        entries: list[tuple[str, str, str]] = []
        for page_title, relative in _PAGES:
            path = self.docs_root / relative
            if not path.is_file():
                continue
            for line in path.read_text(encoding="utf-8").splitlines():
                match = re.match(r"^#{1,3}\s+(.+)$", line)
                if not match:
                    continue
                title = match.group(1).strip().strip("`")
                entries.append((page_title, relative, title))
        return entries

    def _search(self, query: str) -> None:
        terms = query.casefold().split()
        self.search_results.clear()
        self.search_results.setVisible(bool(terms))
        if not terms:
            return
        if self._search_index is None:
            self._search_index = self._build_search_index()
        matches = [entry for entry in self._search_index if all(term in f"{entry[0]} {entry[2]}".casefold() for term in terms)]
        matches.sort(key=lambda entry: (not entry[2].casefold().startswith(query.casefold().strip()), entry[0], entry[2]))
        for page_title, relative, title in matches[:20]:
            self.search_results.addItem(f"{page_title} · {title}")
            self.search_results.item(self.search_results.count() - 1).setData(Qt.UserRole, (relative, title))
        from tech_connector.services.official_api_reference_service import search_official_api_references

        try:
            references = search_official_api_references(query, limit=40)["results"]
        except (OSError, ValueError):
            references = []
        for reference in references:
            execution = reference.get("execution") or {}
            route_label = "Maya bridge" if reference["host"] == "maya" else (
                "Python bridge" if execution.get("kind") in {"python_bridge_route", "python_script_bridge_route"} else "vendor docs"
            )
            self.search_results.addItem(
                f"{reference['host']} · {reference['name']} ({reference['version']}) · {route_label}"
            )
            item = self.search_results.item(self.search_results.count() - 1)
            item.setData(Qt.UserRole, ("external", reference["url"]))
            item.setToolTip(
                "\n".join(part for part in (
                    execution.get("call", ""), execution.get("script", ""),
                    execution.get("note", ""),
                ) if part)
            )

    def _open_search_result(self, item) -> None:
        relative, title = item.data(Qt.UserRole)
        if relative == "external":
            QDesktopServices.openUrl(QUrl(title))
            return
        if self.open_page(self.docs_root / relative):
            self.browser.find(title)


def show_ui_documentation(window) -> DocumentationBrowser | None:
    index = APP_ROOT / "docs" / "ui" / "README.md"
    if not index.is_file():
        open_online_ui_documentation(window)
        return None
    dialog = getattr(window, "_tc_documentation_browser", None)
    if dialog is None:
        dialog = DocumentationBrowser(window)
        window._tc_documentation_browser = dialog
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog
