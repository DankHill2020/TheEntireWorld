"""Confirm new workflow holdouts have runnable, incomplete seed fixtures."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tech_connector.benchmarks.code_agent.extended_workflow_cases import extended_workflow_cases


class ExtendedWorkflowCaseValidityTests(unittest.TestCase):
    def test_seed_cases_run_and_expose_real_failures(self) -> None:
        for case in extended_workflow_cases():
            with self.subTest(case=case.case_id), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                for name, contents in case.seed_files.items():
                    destination = root / name
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_text(contents, encoding="utf-8")
                process = subprocess.run(
                    [sys.executable, "-B", "-c", case.evaluator_source, str(root)],
                    text=True, capture_output=True, timeout=10,
                )
                self.assertIn(process.returncode, {0, 1}, process.stderr)
                result = json.loads(process.stdout)
                self.assertEqual(result["total"], case.assertion_count)
                self.assertLess(result["passed"], result["total"])


if __name__ == "__main__":
    unittest.main()
