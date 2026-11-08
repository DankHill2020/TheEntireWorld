"""Guard contract-driven repair of a pure ordered-name selector."""

import unittest

from tech_connector.benchmarks.code_agent.holdout_cases import (
    _painter_export_manifest_case,
)
from tech_connector.services.project_edit_workflow_selection_projection_repair import (
    _repair_simple_enabled_name_selection,
)


SOURCE = '''def collect_export_sets(texture_sets, selected_names=None):
    if selected_names is None:
        selected_names = []
    valid_names = {name.strip().casefold(): name for name in selected_names}
    enabled_names = [item["name"] for item in texture_sets if item["enabled"]]
    unique_enabled_names = []
    seen = set()
    for name in enabled_names:
        stripped_name = name.strip().casefold()
        if stripped_name not in seen:
            seen.add(stripped_name)
            if stripped_name in valid_names:
                raise ValueError("unknown")
            unique_enabled_names.append(name)
    return tuple(unique_enabled_names)
'''


class EnabledNameSelectionRepairTests(unittest.TestCase):
    def fixture(self, source=SOURCE, prompt=None):
        path = "painter_pipeline/texture_sets.py"
        files = [(path, "", source)]
        errors = [
            f"{path}:collect_export_sets: selected_names=None is collapsed to an "
            "explicit empty selection"
        ]
        return _repair_simple_enabled_name_selection(
            files, errors,
            request_prompt=prompt or _painter_export_manifest_case().prompt,
        )

    def test_repairs_ordered_enabled_names_and_rejections(self):
        files, notes = self.fixture()
        self.assertEqual(len(notes), 1)
        namespace = {}
        exec(files[0][2], namespace)
        collect = namespace["collect_export_sets"]
        rows = [
            {"name": " Body ", "enabled": True},
            {"name": "Wheels", "enabled": False},
            {"name": "body", "enabled": True},
            {"name": "Glass", "enabled": True},
        ]
        self.assertEqual(collect(rows), ("Body", "Glass"))
        self.assertEqual(collect(rows, []), ())
        self.assertEqual(collect(rows, ["glass", "BODY"]), ("Body", "Glass"))
        for selection in (["missing"], ["Wheels"]):
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                collect(rows, selection)
        for invalid in (" ", "../escape", "folder/name", "folder\\name", ".", ".."):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                collect([{"name": invalid, "enabled": True}])

    def test_declines_unapproved_contract(self):
        files, notes = self.fixture(prompt="Export all texture sets")
        self.assertFalse(notes)
        self.assertEqual(files[0][2], SOURCE)

    def test_accepts_pure_get_lower_and_any_normalization(self):
        source = '''def collect_export_sets(texture_sets, selected_names=None):
    if selected_names is None:
        selected_names = set()
    else:
        selected_names = {name.lower() for name in selected_names}
    result = []
    for item in texture_sets:
        name = item.get("name", "").strip()
        if not name or any(char in name for char in "/\\\\"):
            raise ValueError("unsafe")
        if item.get("enabled", False) and (not selected_names or name.lower() in selected_names):
            result.append(name)
    return tuple(result)
'''
        files, notes = self.fixture(source=source)
        self.assertEqual(len(notes), 1)
        namespace = {}
        exec(files[0][2], namespace)
        collect = namespace["collect_export_sets"]
        rows = [{"name": "Body", "enabled": True}]
        self.assertEqual(collect(rows), ("Body",))
        self.assertEqual(collect(rows, []), ())

    def test_declines_side_effecting_selector(self):
        source = SOURCE.replace(
            "    if selected_names is None:",
            "    write_external_file()\n    if selected_names is None:",
        )
        files, notes = self.fixture(source=source)
        self.assertFalse(notes)
        self.assertEqual(files[0][2], source)


if __name__ == "__main__":
    unittest.main()
