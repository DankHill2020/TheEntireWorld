"""Check contract-gated validation before disabled MotionBuilder take omission."""

import unittest

from tech_connector.services.project_edit_workflow_selection_projection_repair import (
    _repair_early_disabled_take_skip,
)


PROMPT = (
    "Implement collect_export_takes: each take is a mapping with name, enabled, "
    "start_frame, and end_frame. Strip names; reject blank names and names "
    "containing / or backslash. Require integer frames excluding bool; "
    "invalid bounds raise ValueError. Return enabled takes."
)

SOURCE = '''def collect_export_takes(takes, selected_names=None):
    result = []
    for take in takes:
        if not take["enabled"]:
            continue
        name = take["name"].strip()
        if not name or "/" in name or "\\\\" in name:
            raise ValueError("bad name")
        if type(take["start_frame"]) is not int or type(take["end_frame"]) is not int:
            raise ValueError("bad frame type")
        if take["start_frame"] > take["end_frame"]:
            raise ValueError("bad frame range")
        result.append(name)
    return tuple(result)
'''


class DisabledTakeValidationRepairTests(unittest.TestCase):
    def fixture(self, source=SOURCE, prompt=PROMPT):
        files = [("mobu_pipeline/takes.py", "", source)]
        return _repair_early_disabled_take_skip(files, request_prompt=prompt)

    def test_validates_disabled_records_but_does_not_export_them(self):
        files, notes = self.fixture()
        self.assertEqual(len(notes), 1)
        namespace = {}
        exec(files[0][2], namespace)
        collect = namespace["collect_export_takes"]
        self.assertEqual(collect([
            {"name": "Idle", "enabled": False, "start_frame": 1, "end_frame": 5},
            {"name": "Walk", "enabled": True, "start_frame": 6, "end_frame": 10},
        ]), ("Walk",))
        for invalid in (
            {"name": "  ", "enabled": False, "start_frame": 1, "end_frame": 5},
            {"name": "A/B", "enabled": False, "start_frame": 1, "end_frame": 5},
            {"name": "Idle", "enabled": False, "start_frame": True, "end_frame": 5},
            {"name": "Idle", "enabled": False, "start_frame": 6, "end_frame": 5},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                collect([invalid])

    def test_requires_explicit_every_record_contract(self):
        files, notes = self.fixture(prompt="Export enabled takes only")
        self.assertFalse(notes)
        self.assertEqual(files[0][2], SOURCE)

    def test_declines_loop_with_work_before_validation(self):
        source = SOURCE.replace(
            '        name = take["name"].strip()',
            '        audit(take)\n        name = take["name"].strip()',
        )
        files, notes = self.fixture(source=source)
        self.assertFalse(notes)
        self.assertEqual(files[0][2], source)


if __name__ == "__main__":
    unittest.main()
