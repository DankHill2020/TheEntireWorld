"""Pure module functions avoid unrelated UI and worker proof instructions."""

import unittest

from tech_connector.services.project_edit_workflow_part_06 import (
    _is_simple_module_function_proof,
)


class CompactFunctionProofPromptTests(unittest.TestCase):
    def test_standard_library_module_function_uses_compact_prompt(self) -> None:
        files = [("pipeline/handoff.py", "", "from pathlib import Path\n"
                  "def handoff_manifest(exports, folder):\n    return tuple(exports)\n")]
        self.assertTrue(_is_simple_module_function_proof(files))

    def test_host_import_uses_general_prompt(self) -> None:
        files = [("maya_tools/export.py", "", "import maya.cmds\n"
                  "def export():\n    return maya.cmds.ls()\n")]
        self.assertFalse(_is_simple_module_function_proof(files))

    def test_class_uses_general_prompt(self) -> None:
        files = [("editor.py", "", "class Editor:\n    pass\n"
                  "def launch():\n    return Editor()\n")]
        self.assertFalse(_is_simple_module_function_proof(files))


if __name__ == "__main__":
    unittest.main()
