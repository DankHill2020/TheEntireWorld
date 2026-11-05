"""Generated behavior proofs share one Python test process per validation folder."""

from __future__ import annotations

import unittest
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from tech_connector.services.project_edit_agent_part_05 import _disposable_test_commands


class DisposableProofBatchingTests(unittest.TestCase):
    def test_generated_contracts_share_one_discovery(self) -> None:
        paths = [
            "__tech_connector_validation__/test_requirement_contract_a.py",
            "__tech_connector_validation__/test_requirement_contract_b.py",
        ]
        self.assertEqual(_disposable_test_commands(paths), [[
            "python", "-m", "unittest", "discover", "-s",
            "__tech_connector_validation__", "-p", "test_requirement_contract_*.py",
        ]])

    def test_regular_tests_keep_exact_file_patterns(self) -> None:
        paths = ["tests/test_alpha.py", "tests/test_beta.py"]
        commands = _disposable_test_commands(paths)
        self.assertEqual(len(commands), 2)
        self.assertEqual([command[-1] for command in commands],
                         ["test_alpha.py", "test_beta.py"])

    def test_mixed_validation_names_remain_exact(self) -> None:
        paths = [
            "__tech_connector_validation__/test_requirement_contract_a.py",
            "__tech_connector_validation__/test_custom.py",
        ]
        commands = _disposable_test_commands(paths)
        self.assertEqual(len(commands), 2)
        self.assertEqual([command[-1] for command in commands],
                         ["test_requirement_contract_a.py", "test_custom.py"])

    def test_batched_command_runs_every_generated_module(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            validation = root / "__tech_connector_validation__"
            validation.mkdir()
            for suffix in ("a", "b"):
                (validation / f"test_requirement_contract_{suffix}.py").write_text(
                    "import unittest\n"
                    f"class Proof{suffix.upper()}(unittest.TestCase):\n"
                    "    def test_observation(self):\n"
                    "        self.assertTrue(True)\n",
                    encoding="utf-8",
                )
            command = _disposable_test_commands([
                f"__tech_connector_validation__/test_requirement_contract_{suffix}.py"
                for suffix in ("a", "b")
            ])[0]
            completed = subprocess.run(
                [sys.executable, *command[1:]], cwd=root,
                text=True, capture_output=True, timeout=10,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("Ran 2 tests", completed.stderr)


if __name__ == "__main__":
    unittest.main()
