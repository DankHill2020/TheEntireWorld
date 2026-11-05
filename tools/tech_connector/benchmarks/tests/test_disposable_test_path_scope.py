"""A parent directory named tests must not turn production code into tests."""

from pathlib import Path
import tempfile
import unittest

from tech_connector.services.project_edit_agent_service import (
    _validate_candidate_changes_in_disposable_workspace,
)


class DisposableTestPathScopeTest(unittest.TestCase):
    def test_production_file_under_tests_workspace_compiles_without_zero_test_run(self):
        base = Path(tempfile.gettempdir())
        with tempfile.TemporaryDirectory(prefix="tests_parent_", dir=base) as directory:
            project = Path(directory) / "tests" / "project"
            project.mkdir(parents=True)
            owner = project / "connector" / "dcc" / "result.py"
            findings = _validate_candidate_changes_in_disposable_workspace(
                [{"path": str(owner), "after": "def value():\n    return 42\n"}],
                project_root=str(project),
                request_prompt="Fix connector/dcc/result.py. Modify only that file.",
            )
        self.assertTrue(findings, "disposable validation must execute")
        self.assertTrue(all(row["ok"] for row in findings), findings)
        self.assertFalse(any(row["check"] == "disposable_unittest" for row in findings))


if __name__ == "__main__":
    unittest.main()
