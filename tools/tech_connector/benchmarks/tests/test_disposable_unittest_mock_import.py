"""Generated behavior tests may use unittest.mock through its module attribute."""

from __future__ import annotations

import subprocess
import sys
import unittest

from tech_connector.services.project_edit_workflow_part_02 import _ensure_unittest_mock_module_import


class DisposableMockImportTests(unittest.TestCase):
    def test_generated_test_runs_on_fresh_python39_interpreter(self) -> None:
        source = (
            "from __future__ import annotations\n"
            "import unittest\n"
            "class LocalTarget:\n    value = 1\n"
            "class TestProof(unittest.TestCase):\n"
            "    def test_patch(self):\n"
            "        with unittest.mock.patch.object(LocalTarget, 'value', 2):\n"
            "            self.assertTrue(True)\n"
            "unittest.main()\n"
        )
        normalized = _ensure_unittest_mock_module_import(source)
        self.assertIn("import unittest.mock", normalized)
        self.assertEqual(_ensure_unittest_mock_module_import(normalized), normalized)
        completed = subprocess.run(
            [sys.executable, "-c", normalized], capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_unrelated_test_is_unchanged(self) -> None:
        source = "import unittest\nclass T(unittest.TestCase):\n    pass\n"
        self.assertEqual(_ensure_unittest_mock_module_import(source), source)


if __name__ == "__main__":
    unittest.main()
