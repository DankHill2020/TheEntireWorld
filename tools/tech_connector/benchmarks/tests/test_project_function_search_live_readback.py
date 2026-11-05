"""Function lookup must report current source after the project index ages."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tech_connector.services.project_search_service import (
    _answer_function_location_question,
    _refresh_function_location_rows,
)


class FunctionSearchLiveReadbackTests(unittest.TestCase):
    def test_stale_signature_and_line_are_replaced_and_deduplicated(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "exporter.py"
            source.write_text(
                "\n\ndef publish_fbx(mesh: str, *, skeleton: str | None = None) -> bool:\n"
                "    return bool(mesh)\n",
                encoding="utf-8",
            )
            stale = {
                "path": str(source), "rel_path": "exporter.py", "name": "publish_fbx",
                "qualname": "publish_fbx", "kind": "function", "signature": "publish_fbx(mesh)",
                "start_line": 90, "match_score": 100,
            }
            rows = _refresh_function_location_rows([stale, dict(stale, start_line=2)], [str(root)], limit=8)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["start_line"], 3)
            self.assertIn("skeleton: str | None=None", rows[0]["signature"])
            self.assertEqual(rows[0]["rel_path"], "exporter.py")

    def test_deleted_symbol_is_not_presented_as_live(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "exporter.py"
            source.write_text("def other():\n    pass\n", encoding="utf-8")
            stale = {"path": str(source), "name": "publish_fbx", "qualname": "publish_fbx", "kind": "function"}
            self.assertEqual(_refresh_function_location_rows([stale], [temporary], limit=8), [])

    def test_exact_identifier_does_not_fall_back_to_unrelated_export(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "exporter.py"
            source.write_text("def export_fbx(path):\n    return path\n", encoding="utf-8")
            answer = _answer_function_location_question(
                "Find the function totally_nonexistent_abcdefg that exports FBX. Give its file path.",
                project_roots=[temporary],
            )
            self.assertIn("could not find a current project function", answer or "")
            self.assertNotIn("export_fbx(path)", answer or "")


if __name__ == "__main__":
    unittest.main()
