"""Saved pipeline discovery across project and tools roots."""

from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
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
        harness = _WorkflowListHarness(Path.cwd())

        def mark_loaded():
            harness._pipeline_library_loaded = True

        harness.refresh_workflows_list = Mock(side_effect=mark_loaded)
        harness.ensure_pipeline_library_loaded()
        harness.ensure_pipeline_library_loaded()

        harness.refresh_workflows_list.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
