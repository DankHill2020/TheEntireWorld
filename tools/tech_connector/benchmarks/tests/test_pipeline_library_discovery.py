"""Saved pipeline discovery across project and tools roots."""

from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QStackedWidget,
    QTableWidget,
    QTextEdit,
    QLabel,
    QWidget,
)

from tech_connector.app.main_window_workflows import MainWindowWorkflowsMixin


class _WorkflowListHarness(MainWindowWorkflowsMixin):
    def __init__(self, root: Path) -> None:
        self.root = root
        self.workflows_list = QListWidget()
        self.wf_filter_input = QLineEdit()

    def all_roots(self) -> list[Path]:
        return [self.root]

    def project_roots(self) -> list[Path]:
        return [self.root]

    def _infer_pipeline_host(self, data: dict) -> str:
        return str(data.get("host") or "cross_dcc")


class PipelineLibraryDiscoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_project_and_shipped_examples_are_visible_and_code_loads(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "workflows" / "cross_dcc"
            folder.mkdir(parents=True)
            manifest = folder / "project_example.workflow.json"
            manifest.write_text(json.dumps({"host": "cross_dcc", "function": "project_example",
                                            "goal": "Example", "slots": {}}), encoding="utf-8")
            (folder / "project_example.py").write_text("def project_example():\n    return True\n", encoding="utf-8")
            harness = _WorkflowListHarness(root)
            harness.refresh_workflows_list()
            self.assertIn(str(manifest), harness.loaded_workflows)
            examples = [path for path in harness.loaded_workflows if "demo_20261028_prop_lod_collision" in path]
            self.assertEqual(len(examples), 1)
            self.assertGreater(harness.workflows_list.count(), 1)
            for index in range(harness.workflows_list.count()):
                item = harness.workflows_list.item(index)
                if item.data(Qt.UserRole) == examples[0]:
                    item.setSelected(True)
                    break
            selected = harness._selected_pipeline_code_and_meta()
            self.assertIsNotNone(selected)
            self.assertIn("def demo_20261028_prop_lod_collision", selected[0])
            self.assertEqual(selected[4], Path(examples[0]).parent.parent.parent)
            harness.refresh_workflows_list()
            self.assertEqual(len(harness.workflows_list.selectedItems()), 1)
            harness.wf_filter_input.setText("project_example")
            harness.filter_workflows(harness.wf_filter_input.text())
            harness.refresh_workflows_list()
            self.assertEqual(sum(not harness.workflows_list.item(i).isHidden()
                                 for i in range(harness.workflows_list.count())), 1)

    def test_bulk_delete_removes_every_selected_pipeline_and_companion(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            workflow_dir = root / "workflows" / "cross_dcc"
            test_dir = root / "tests"
            workflow_dir.mkdir(parents=True)
            test_dir.mkdir()
            harness = _WorkflowListHarness(root)
            harness.workflows_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
            expected_paths = []
            for slug in ("first_demo", "second_demo"):
                manifest = workflow_dir / f"{slug}.workflow.json"
                python_file = workflow_dir / f"{slug}.py"
                test_file = test_dir / f"test_workflow_cross_dcc_{slug}.py"
                for path in (manifest, python_file, test_file):
                    path.write_text("fixture", encoding="utf-8")
                expected_paths.extend((manifest, python_file, test_file))
                item = QListWidgetItem(slug)
                item.setData(Qt.UserRole, str(manifest))
                harness.workflows_list.addItem(item)
                item.setSelected(True)
            harness.refresh_workflows_list = Mock()

            with patch.object(
                QMessageBox, "question", return_value=QMessageBox.Yes
            ) as question, patch.object(QMessageBox, "information") as information:
                harness.delete_selected_workflow()

            self.assertTrue(all(not path.exists() for path in expected_paths))
            harness.refresh_workflows_list.assert_called_once_with()
            self.assertIn("Delete 2 selected pipelines", question.call_args.args[2])
            self.assertIn("2 selected pipelines deleted", information.call_args.args[2])

    def test_bulk_delete_cancel_preserves_every_selected_pipeline(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            workflow_dir = root / "workflows" / "maya"
            workflow_dir.mkdir(parents=True)
            harness = _WorkflowListHarness(root)
            harness.workflows_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
            manifests = []
            for slug in ("keep_one", "keep_two"):
                manifest = workflow_dir / f"{slug}.workflow.json"
                manifest.write_text("{}", encoding="utf-8")
                manifests.append(manifest)
                item = QListWidgetItem(slug)
                item.setData(Qt.UserRole, str(manifest))
                harness.workflows_list.addItem(item)
                item.setSelected(True)
            harness.refresh_workflows_list = Mock()

            with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
                harness.delete_selected_workflow()

            self.assertTrue(all(path.exists() for path in manifests))
            harness.refresh_workflows_list.assert_not_called()

    def test_refresh_reuses_unchanged_manifest_and_reloads_changed_file(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            workflow_dir = root / "workflows" / "maya"
            workflow_dir.mkdir(parents=True)
            manifest = workflow_dir / "cached.workflow.json"
            manifest.write_text(
                json.dumps({"host": "maya", "function": "cached", "goal": "first"}),
                encoding="utf-8",
            )
            harness = _WorkflowListHarness(root)

            harness.refresh_workflows_list()
            first = harness.loaded_workflows[str(manifest)]
            harness.refresh_workflows_list()
            second = harness.loaded_workflows[str(manifest)]
            self.assertIs(first, second)

            manifest.write_text(
                json.dumps({"host": "maya", "function": "cached", "goal": "updated value"}),
                encoding="utf-8",
            )
            harness.refresh_workflows_list()
            third = harness.loaded_workflows[str(manifest)]
            self.assertIsNot(second, third)
            self.assertEqual("updated value", third["goal"])

    def test_lazy_pipeline_library_load_runs_only_once(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "workflows" / "maya"
            folder.mkdir(parents=True)
            manifest = folder / "async.workflow.json"
            manifest.write_text(
                json.dumps({"host": "maya", "function": "async_pipeline"}),
                encoding="utf-8",
            )
            harness = _WorkflowListHarness(root)
            harness._pipeline_library_roots = Mock(return_value=[root])
            harness.refresh_workflows_list = Mock()

            harness.ensure_pipeline_library_loaded()
            first_worker = harness._pipeline_library_worker
            harness.ensure_pipeline_library_loaded()

            # Tab activation must not fall back to the synchronous scanner.
            harness.refresh_workflows_list.assert_not_called()
            self.assertIs(first_worker, harness._pipeline_library_worker)
            for _ in range(100):
                if getattr(harness, "_pipeline_library_loaded", False):
                    break
                QTest.qWait(10)
            first_worker.wait(1000)
            self.assertTrue(harness._pipeline_library_loaded)
            self.assertIn(str(manifest), harness.loaded_workflows)

            harness.ensure_pipeline_library_loaded()
            self.assertIs(first_worker, harness._pipeline_library_worker)

    def test_slow_pipeline_discovery_does_not_block_tab_activation(self) -> None:
        harness = _WorkflowListHarness(Path.cwd())

        def slow_discovery(_roots, _cache):
            time.sleep(0.2)
            return {}, []

        with patch(
            "tech_connector.app.main_window_workflows._discover_pipeline_manifests",
            side_effect=slow_discovery,
        ):
            started = time.perf_counter()
            harness.ensure_pipeline_library_loaded()
            elapsed = time.perf_counter() - started
            worker = harness._pipeline_library_worker

            self.assertLess(elapsed, 0.08)
            worker.wait(1000)
            for _ in range(20):
                if getattr(harness, "_pipeline_library_loaded", False):
                    break
                QTest.qWait(10)
            self.assertTrue(harness._pipeline_library_loaded)

    def test_hidden_legacy_details_are_not_loaded_on_pipeline_selection(self) -> None:
        harness = _WorkflowListHarness(Path.cwd())
        manifest = str(Path.cwd() / "workflows" / "example.workflow.json")
        harness.loaded_workflows = {
            manifest: {
                "host": "cross_dcc",
                "function": "example",
                "goal": "Should stay lazy",
                "slots": {"large": "value"},
            }
        }
        item = QListWidgetItem("example")
        item.setData(Qt.UserRole, manifest)
        harness.workflows_list.addItem(item)
        item.setSelected(True)
        harness.set_pipeline_composer_enabled = Mock()
        for name in (
            "wf_save_btn", "wf_run_btn", "wf_test_btn", "wf_test_log_btn",
            "wf_delete_btn", "wf_edit_btn", "wf_export_btn", "wf_append_btn",
        ):
            setattr(harness, name, QPushButton())
        harness.wf_stack = QStackedWidget()
        harness.wf_manager_widget = QWidget()
        harness.wf_builder_widget = QWidget()
        harness.wf_stack.addWidget(harness.wf_manager_widget)
        harness.wf_stack.addWidget(harness.wf_builder_widget)
        harness.wf_stack.setCurrentWidget(harness.wf_builder_widget)
        harness.wf_header = QLabel("unchanged")
        harness.wf_path_lbl = QLabel("unchanged")
        harness.wf_goal_display = QTextEdit("unchanged")
        harness.wf_slots_table = QTableWidget(0, 2)
        harness.wf_code_preview = QPlainTextEdit("unchanged")
        harness.wf_test_status = QLabel("unchanged")

        harness.on_workflow_selection_changed()

        self.assertEqual(harness.wf_header.text(), "unchanged")
        self.assertEqual(harness.wf_code_preview.toPlainText(), "unchanged")
        self.assertTrue(harness.wf_edit_btn.isEnabled())

    def test_saved_pipeline_load_suppresses_intermediate_graph_refreshes(self) -> None:
        harness = _WorkflowListHarness(Path.cwd())
        timer = Mock()
        harness._pipeline_graph_refresh_timer = timer
        harness.wf_node_view = Mock()
        harness._load_selected_workflow_to_builder_impl = Mock(return_value="loaded")

        result = harness.load_selected_workflow_to_builder()

        self.assertEqual(result, "loaded")
        timer.stop.assert_called_once_with()
        harness.wf_node_view.setUpdatesEnabled.assert_any_call(False)
        harness.wf_node_view.setUpdatesEnabled.assert_any_call(True)
        harness.wf_node_view.viewport.return_value.update.assert_called_once_with()
        self.assertFalse(harness._pipeline_graph_bulk_loading)

    def test_saved_pipeline_load_restores_compiled_python_without_codegen(self) -> None:
        with TemporaryDirectory() as directory:
            workflow_dir = Path(directory)
            manifest = workflow_dir / "fast.workflow.json"
            manifest.write_text("{}", encoding="utf-8")
            compiled = workflow_dir / "fast.py"
            compiled.write_text("def fast():\n    return True\n", encoding="utf-8")
            harness = _WorkflowListHarness(workflow_dir)
            harness.wf_builder_code_edit = QPlainTextEdit("stale")
            harness._set_pipeline_python_warning = Mock()

            restored = harness._restore_saved_pipeline_python_preview(str(manifest))

            self.assertTrue(restored)
            self.assertEqual(harness.wf_builder_code_edit.toPlainText(), compiled.read_text(encoding="utf-8"))
            self.assertEqual(harness._last_workflow_generated_code, compiled.read_text(encoding="utf-8"))
            self.assertFalse(harness._workflow_python_manually_edited)
            harness._set_pipeline_python_warning.assert_called_once_with("")

    def test_bulk_pipeline_load_skips_intermediate_codegen(self) -> None:
        harness = _WorkflowListHarness(Path.cwd())
        harness._pipeline_graph_bulk_loading = True

        harness.update_builder_code_preview()


if __name__ == "__main__":
    unittest.main()
