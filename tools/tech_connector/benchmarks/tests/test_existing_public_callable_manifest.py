"""Explicit preserved callables must outrank filename-derived placeholders."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tech_connector.services.project_edit_workflow_part_09 import (
    _explicit_path_requested_file_manifest,
)


class ExistingPublicCallableManifestTests(unittest.TestCase):
    def test_keep_named_callable_does_not_invent_filename_function(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "pipeline" / "results.py"
            target.parent.mkdir(parents=True)
            target.write_text(
                "def record_step(results, node_name, value):\n"
                "    return results\n",
                encoding="utf-8",
            )
            prompt = (
                "Debug pipeline/results.py; modify only that file. "
                "Keep record_step(results, node_name, value) public. "
                "results is a mapping of previous node results."
            )
            ledger = [
                {"text": "Debug pipeline/results.py"},
                {"text": "Keep record_step(results, node_name, value) public"},
                {"text": "results is a mapping of previous node results"},
            ]
            manifest = _explicit_path_requested_file_manifest(
                prompt, project_root=str(root), requirement_ledger=ledger,
            )
            self.assertEqual(len(manifest), 1)
            self.assertIn("record_step", manifest[0]["public_symbols"])
            self.assertNotIn("results", manifest[0]["public_symbols"])


if __name__ == "__main__":
    unittest.main()
