"""Pipeline node file-opening choices and safe external launch."""

import ast
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QPushButton

from tech_connector.app.main_window_workflow_authoring_mixin import MainWindowWorkflowAuthoringMixin
from tech_connector.services.action_planner_service import workflow_plan_from_action_graph
from tech_connector.ui.pipeline_attribute_editor import PipelineAttributeEditor
from tech_connector.ui.pipeline_node_view import pipeline_node_title


class _OpeningWindow(MainWindowWorkflowAuthoringMixin):
    def __init__(self):
        self.opened = []

    def _open_or_focus_file_at_line(self, path, line):
        self.opened.append(("internal", path, line))

    def _open_pipeline_file_in_external_editor(self, editor_path, file_path):
        self.opened.append(("external", editor_path, str(file_path)))


class PipelineExternalEditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_checkbox_is_unchecked_by_default_and_routes_explicitly(self):
        source = str(Path(__file__).resolve())
        widget = PipelineAttributeEditor()
        widget.set_external_editor_path(sys.executable)
        payloads = []
        widget.openFileRequested.connect(payloads.append)
        step = {"symbol": {"name": "test_node", "file_path": source, "start_line": 12}}
        widget.set_node(step)
        button = next(button for button in widget.findChildren(QPushButton) if button.text() == "Open File")
        self.assertFalse(widget.open_external_checkbox.isChecked())
        self.assertFalse(widget.choose_external_editor_button.isEnabled())
        button.click()
        self.assertEqual(payloads[-1], {"path": source, "line": 12, "external_editor": False, "editor_path": ""})
        widget.open_external_checkbox.setChecked(True)
        self.assertTrue(widget.choose_external_editor_button.isEnabled())
        button.click()
        self.assertEqual(payloads[-1]["editor_path"], sys.executable)
        self.assertTrue(payloads[-1]["external_editor"])
        widget.set_node(step)
        self.assertTrue(widget.open_external_checkbox.isChecked())

    def test_main_window_opens_requested_destination(self):
        source = str(Path(__file__).resolve())
        window = _OpeningWindow()
        window._handle_pipeline_attribute_open_file({"path": source, "line": 7, "external_editor": False})
        window._handle_pipeline_attribute_open_file({"path": source, "line": 7, "external_editor": True, "editor_path": sys.executable})
        self.assertEqual(window.opened[0], ("internal", source, 7))
        self.assertEqual(window.opened[1], ("external", sys.executable, source))

    def test_missing_line_metadata_is_recovered_from_callable_definition(self):
        source = Path(__file__).resolve()
        widget = PipelineAttributeEditor()
        payloads = []
        widget.openFileRequested.connect(payloads.append)
        widget.set_node({"symbol": {
            "name": "stage_03_test_pipeline_external_editor_target",
            "function_path": "tests.test_pipeline_external_editor.PipelineExternalEditorTests",
            "file_path": str(source),
        }})
        button = next(button for button in widget.findChildren(QPushButton) if button.text() == "Open File")
        button.click()
        expected = next(
            node.lineno for node in ast.walk(ast.parse(source.read_text(encoding="utf-8")))
            if isinstance(node, ast.ClassDef) and node.name == "PipelineExternalEditorTests"
        )
        self.assertEqual(payloads[-1]["line"], expected)

    def test_callable_definition_overrides_stale_saved_line_metadata(self):
        source = Path(__file__).resolve().parents[3] / "blender_tools" / "io.py"
        widget = PipelineAttributeEditor()
        payloads = []
        widget.openFileRequested.connect(payloads.append)
        widget.set_node({"symbol": {
            "name": "stage_02_blender_io_import_fbx",
            "function_path": "blender_tools.io.import_fbx",
            "file_path": str(source),
            "start_line": 9,
        }})
        button = next(button for button in widget.findChildren(QPushButton) if button.text() == "Open File")
        button.click()
        expected = next(
            node.lineno for node in ast.walk(ast.parse(source.read_text(encoding="utf-8")))
            if isinstance(node, ast.FunctionDef) and node.name == "import_fbx"
        )
        self.assertNotEqual(expected, 9)
        self.assertEqual(payloads[-1]["line"], expected)

    def test_stage_identifier_is_rendered_as_compact_callable_name(self):
        self.assertEqual(
            pipeline_node_title({
                "name": "stage_03_unreal_unreal_tools_asset_transfer_adapter_registry_readback",
                "function_path": "unreal_tools.asset_transfer_adapter.registry_readback",
            }),
            "asset_transfer_adapter.registry_readback",
        )

    def test_planned_node_keeps_action_id_separate_from_callable_identity(self):
        plan = workflow_plan_from_action_graph({
            "actions": [{
                "id": "stage_03_unreal_unreal_tools_asset_transfer_adapter_registry_readback",
                "type": "execute_dcc",
                "args": {
                    "host": "unreal",
                    "operation": "registry_readback",
                    "callable": "unreal_tools.asset_transfer_adapter.registry_readback",
                    "params": {},
                    "produces": ["result"],
                    "operation_contract": {"required": [], "optional": {}},
                },
            }],
        })
        step = plan["steps"][0]
        symbol = step["symbol"]
        self.assertTrue(step["id"].startswith("stage_03_"))
        self.assertEqual(symbol["name"], "registry_readback")
        self.assertEqual(symbol["function_display_name"], "asset_transfer_adapter.registry_readback")
        self.assertEqual(symbol["module"], "unreal_tools.asset_transfer_adapter")
        self.assertEqual(symbol["start_line"], 210)

    def test_ide_picker_updates_preference_signal(self):
        source = str(Path(__file__).resolve())
        widget = PipelineAttributeEditor()
        widget.set_node({"symbol": {"name": "test_node", "file_path": source}})
        selected = []
        widget.externalEditorChanged.connect(selected.append)
        widget.open_external_checkbox.setChecked(True)
        with patch(
            "tech_connector.ui.pipeline_attribute_editor.QFileDialog.getOpenFileName",
            return_value=(sys.executable, "Applications (*.exe)"),
        ):
            widget.choose_external_editor_button.click()
        self.assertEqual(widget.external_editor_path, sys.executable)
        self.assertEqual(selected, [sys.executable])

    def test_external_launch_uses_argument_list_without_shell(self):
        source = Path(__file__).resolve()
        with patch("tech_connector.app.main_window_workflow_authoring_mixin.subprocess.Popen") as launch:
            MainWindowWorkflowAuthoringMixin._open_pipeline_file_in_external_editor(
                object(), sys.executable, source,
            )
        launch.assert_called_once_with([sys.executable, str(source)], close_fds=True)

    def test_source_script_cannot_be_chosen_as_windows_editor(self):
        if os.name != "nt":
            self.skipTest("Windows executable selection")
        source = Path(__file__).resolve()
        with patch("tech_connector.app.main_window_workflow_authoring_mixin.subprocess.Popen") as launch:
            with self.assertRaisesRegex(ValueError, r"\.exe"):
                MainWindowWorkflowAuthoringMixin._open_pipeline_file_in_external_editor(
                    object(), str(source), source,
                )
        launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
