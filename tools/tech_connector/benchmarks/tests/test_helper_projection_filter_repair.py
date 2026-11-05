"""Check safe cross-file removal of fields absent from projected helper rows."""

import unittest

from tech_connector.services.project_edit_workflow_selection_projection_repair import (
    _repair_redundant_enabled_projection_filter,
)


HELPER = '''def collect_export_takes(takes, selected_names=None):
    rows = []
    for take in takes:
        if not take["enabled"]:
            continue
        rows.append({"name": take["name"], "start_frame": take["start_frame"],
                     "end_frame": take["end_frame"]})
    return tuple(rows)
'''

CONSUMER = '''from mobu_pipeline.takes import collect_export_takes
def plan_fbx_exports(takes, output_dir, selected_names=None):
    enabled_takes = collect_export_takes(takes)
    filtered_takes = [take for take in enabled_takes
                      if take["enabled"] and isinstance(take["start_frame"], int)]
    return tuple(filtered_takes)
'''


class HelperProjectionFilterRepairTests(unittest.TestCase):
    def fixture(self, helper=HELPER, consumer=CONSUMER):
        return _repair_redundant_enabled_projection_filter([
            ("mobu_pipeline/takes.py", "", helper),
            ("mobu_pipeline/export_plan.py", "", consumer),
        ])

    def test_drops_only_impossible_enabled_lookup(self):
        files, notes = self.fixture()
        self.assertEqual(len(notes), 1)
        self.assertNotIn('take["enabled"]', files[1][2])
        self.assertIn("take['start_frame']", files[1][2])

    def test_preserves_filter_when_helper_returns_enabled_field(self):
        helper = HELPER.replace(
            '{"name": take["name"]',
            '{"enabled": take["enabled"], "name": take["name"]',
        )
        files, notes = self.fixture(helper=helper)
        self.assertFalse(notes)
        self.assertEqual(files[1][2], CONSUMER)

    def test_declines_helper_that_does_not_filter_enabled(self):
        helper = HELPER.replace(
            '        if not take["enabled"]:\n            continue\n',
            '',
        )
        files, notes = self.fixture(helper=helper)
        self.assertFalse(notes)
        self.assertEqual(files[1][2], CONSUMER)

    def test_declines_guard_unrelated_to_append(self):
        helper = HELPER.replace(
            '        if not take["enabled"]:\n            continue\n',
            '        if take["enabled"]:\n            pass\n',
        )
        files, notes = self.fixture(helper=helper)
        self.assertFalse(notes)
        self.assertEqual(files[1][2], CONSUMER)


if __name__ == "__main__":
    unittest.main()
