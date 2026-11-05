"""Generated regex helpers get a valid standard-library import on Python 3.9."""

from __future__ import annotations

import unittest

from tech_connector.services.project_edit_agent_part_03 import (
    resolve_project_edit_standard_library_symbols,
)


class StdlibRegexImportRepairTests(unittest.TestCase):
    def test_qualified_pathlib_is_bound_on_python_39(self) -> None:
        source = "def file_stem(value):\n    return pathlib.Path(value).stem\n"
        updated, fixes = resolve_project_edit_standard_library_symbols(
            [("pipeline/handoff.py", source, source)]
        )
        self.assertIn("import pathlib", updated[0][2])
        self.assertTrue(fixes)
        namespace: dict[str, object] = {}
        exec(compile(updated[0][2], "<generated>", "exec"), namespace)
        self.assertEqual(namespace["file_stem"]("Hero.fbx"), "Hero")

    def test_regex_module_import_is_added_to_generated_file(self) -> None:
        source = '''"""Offline import plan."""
def valid_name(name):
    return bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name))
'''
        updated, fixes = resolve_project_edit_standard_library_symbols(
            [("unreal_pipeline/import_plan.py", source, source)]
        )
        self.assertIn("import re", updated[0][2])
        self.assertTrue(fixes)
        namespace: dict[str, object] = {}
        exec(compile(updated[0][2], "<generated>", "exec"), namespace)
        self.assertTrue(namespace["valid_name"]("Hero_01"))
        self.assertFalse(namespace["valid_name"]("9Hero"))


if __name__ == "__main__":
    unittest.main()
