"""Capture current Tech Connector widgets for the desktop user guide.

Run with the same Python environment as the desktop app. The app is rendered
offscreen with sample data. This script does not send prompts or run pipelines.
"""

from __future__ import annotations

import inspect
import os
import sys
import tempfile
from pathlib import Path

TOOLS_ROOT = Path(__file__).resolve().parents[2]
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from tech_connector.app.main_window import MainWindow
from tech_connector.app.main_window_ui import MainWindowUiMixin
from tech_connector.ui.game_engine.asset_browser import AssetBrowserWidget
from tech_connector.ui.documentation_browser import DocumentationBrowser
from maya_tools.Animation.anim_export.bridge_export import export_fbx


OUTPUT = Path(__file__).resolve().parents[1] / "docs" / "assets" / "ui"


def _save(widget: QWidget, name: str, region: QRect | None = None) -> None:
    target = OUTPUT / name
    target.parent.mkdir(parents=True, exist_ok=True)
    pixmap = widget.grab(region) if region is not None else widget.grab()
    if not pixmap.save(str(target)):
        raise RuntimeError(f"Could not capture {target}")
    print(target)


def _sample_project_labels(win: MainWindow) -> None:
    """Keep personal project names out of distributable screenshots."""
    win.project_root_label.setText("Example Project")
    win.project_directories_label.setText("Game: ExampleGame  |  Art: ExampleArt")
    win.project_scope_label.setText("2 indexed folders · tools/ included")
    win.recent_project_box.clear()
    win.recent_project_box.addItem("Example Project")
    win.project_tree.clear()


def _export_symbol() -> dict:
    """Use the real source signature in the demonstration graph."""
    params = []
    for param in inspect.signature(export_fbx).parameters.values():
        info = {"name": param.name, "annotation": str(param.annotation)}
        info["required"] = param.default is inspect.Signature.empty
        if param.default is not inspect.Signature.empty:
            info["default"] = param.default
        params.append(info)
    return {
        "name": "export_fbx",
        "kind": "function",
        "host": "maya",
        "package": "Maya",
        "file_path": str(Path(inspect.getfile(export_fbx)).resolve()),
        "source": inspect.getsource(export_fbx),
        "params": params,
        "return_annotation": "dict[str, Any]",
        "outputs": [{"name": "result", "annotation": "dict[str, Any]"}],
    }


def main() -> None:
    app = QApplication.instance() or QApplication([])

    # The Asset Browser opens a writable SQLite cache while building. These
    # captures show other tabs, so suppress that tab's content in this fixture.
    MainWindowUiMixin._build_assets_workspace_tab = lambda self: QWidget()
    win = MainWindow(preload_for_splash=True, license_preflight_complete=True)
    try:
        win.resize(1800, 1100)
        win.show()
        app.processEvents()

        win.workspace_tabs.setCurrentIndex(0)
        win.input.blockSignals(True)
        win.input.setPlainText(
            "Find our Maya FBX export function and build a pipeline for the selected mesh and skeleton."
        )
        win.input.blockSignals(False)
        app.processEvents()
        _sample_project_labels(win)
        _save(win, "01-chat-workspace.png")

        win.workspace_tabs.setCurrentIndex(2)
        win.project_roots = lambda: [
            str(Path(inspect.getfile(export_fbx)).resolve().parent)
        ]
        win.project_search.setText("export_fbx")
        win.find_in_project()
        win.symbol_query.setText("export_fbx")
        win.symbol_domain.setCurrentText("maya_tools")
        app.processEvents()
        _sample_project_labels(win)
        _save(win, "02-search-symbols.png")

        win.open_code_file(inspect.getfile(export_fbx), restore=True)
        win.workspace_tabs.setCurrentIndex(1)
        app.processEvents()
        _sample_project_labels(win)
        _save(win, "03-editor-source.png")

        win.workspace_tabs.setCurrentIndex(3)
        win.start_new_workflow_builder()
        win.wf_build_name.setText("maya_selected_fbx_export")
        win.wf_build_goal.setText("Export the selected Maya mesh and skeleton to FBX")
        win.wf_build_dcc_filter.setCurrentText("Maya")
        win.wf_build_func_filter.blockSignals(True)
        win.wf_build_func_filter.setText("export_fbx")
        win.wf_build_func_filter.blockSignals(False)
        step = win.add_builder_step(custom_sym=_export_symbol())
        if not step:
            raise RuntimeError("Could not build the demonstration graph")
        win.wf_node_view.nodeSelected.emit(step)
        win.wf_graph_splitter.setSizes([640, 700])
        app.processEvents()
        _sample_project_labels(win)
        _save(win, "04-pipeline-builder.png")
        _save(win.wf_attribute_editor, "05-node-attributes.png")
        _save(
            win.wf_builder_tabs,
            "06-pipeline-controls.png",
            QRect(0, 0, win.wf_builder_tabs.width(), 160),
        )

        menu_bar = win._tc_main_menu_bar
        for label, filename in (
            ("Tools", "07-tools-menu.png"),
            ("Apps", "08-apps-menu.png"),
        ):
            action = next(
                (item for item in menu_bar.actions() if item.text() == label),
                None,
            )
            if action is None or action.menu() is None:
                raise RuntimeError(f"Missing {label} menu")
            menu = action.menu()
            menu.popup(QPoint(0, 0))
            app.processEvents()
            _save(menu, filename)
            menu.hide()

        with tempfile.TemporaryDirectory(prefix="tech_connector_ui_docs_") as temp:
            browser = AssetBrowserWidget(temp)
            browser.setStyleSheet(win.styleSheet())
            browser.resize(1450, 850)
            for label in browser.findChildren(QLabel):
                if label.text() == str(Path(temp).resolve()):
                    label.setText("Example Project")
            browser.show()
            app.processEvents()
            _save(browser, "09-assets-browser.png")
            browser.close()

        guide = DocumentationBrowser(win)
        guide.setStyleSheet(win.styleSheet())
        guide.resize(1120, 760)
        guide.show()
        app.processEvents()
        _save(guide, "10-help-library.png")
        guide.close()
    finally:
        win.close()


if __name__ == "__main__":
    main()
