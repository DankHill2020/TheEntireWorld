"""Regression coverage for exact, project-wide Editor find-uses behavior."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from tech_connector.app.main_window_workflow_authoring_mixin import MainWindowWorkflowAuthoringMixin


class _UsesHarness(MainWindowWorkflowAuthoringMixin):
    def __init__(self, root: Path):
        self._root = root

    def project_roots(self):
        return [self._root]


class EditorFindUsesTest(unittest.TestCase):
    def test_project_search_finds_definition_and_external_call_sites(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "create_rig.py").write_text(
                "def create_rig_from_mapping(body, face):\n    return body, face\n",
                encoding="utf-8",
            )
            (root / "hik_ui.py").write_text(
                "result = create_rig.create_rig_from_mapping(body, face)\n",
                encoding="utf-8",
            )
            (root / "adapter.py").write_text(
                "create_rig_from_mapping(body_map, face_map)\n",
                encoding="utf-8",
            )
            (root / "not_a_use.py").write_text(
                "create_rig_from_mapping_preview(body, face)\n",
                encoding="utf-8",
            )

            results = _UsesHarness(root)._collect_uses_results(
                "create_rig_from_mapping",
                project_wide=True,
            )

        self.assertEqual(3, len(results))
        self.assertEqual(
            {"create_rig.py", "hik_ui.py", "adapter.py"},
            {Path(result["path"]).name for result in results},
        )
        self.assertEqual(
            ["adapter.py", "hik_ui.py", "create_rig.py"],
            [Path(result["path"]).name for result in results],
        )

    def test_primary_find_uses_shortcut_requests_project_scope(self):
        harness = _UsesHarness(Path.cwd())
        harness._selected_symbol_or_word = Mock(return_value="create_rig_from_mapping")
        harness._quick_uses_popup = Mock()

        harness.find_uses_in_current_file_from_shortcut()

        harness._quick_uses_popup.assert_called_once_with(
            "create_rig_from_mapping",
            project_wide=True,
        )


if __name__ == "__main__":
    unittest.main()
