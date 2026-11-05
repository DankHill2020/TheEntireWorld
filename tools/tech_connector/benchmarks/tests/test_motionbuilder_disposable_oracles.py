"""Keep local disposable tests aligned with exact MotionBuilder contracts."""

import unittest

from tech_connector.services.project_edit_workflow_part_06 import (
    _repair_ephemeral_literal_oracles,
)


REQUEST = (
    "Implement collect_export_takes(takes, selected_names=None): each take is a "
    "mapping with name, enabled, start_frame, and end_frame. "
    "Return enabled takes in project order. Deduplicate names case-insensitively; "
    "the first enabled spelling and frame range wins. "
    "Reject blank names and names containing / or backslash with ValueError."
)


class MotionBuilderDisposableOracleTests(unittest.TestCase):
    def test_completes_only_success_fixture_from_literal_expected_frames(self):
        source = '''import unittest
class Tests(unittest.TestCase):
    def test_dedup(self):
        takes = [{"name": "Take 1", "enabled": True}]
        result = collect_export_takes(takes)
        expected = ({"name": "Take 1", "start_frame": 12, "end_frame": 30},)
        self.assertEqual(result, expected)
'''
        repaired, notes = _repair_ephemeral_literal_oracles(source, REQUEST)
        self.assertIn("completed required take frame fixture", " ".join(notes))
        self.assertIn("'start_frame': 12", repaired)
        self.assertIn("'end_frame': 30", repaired)

    def test_leaves_rejection_fixture_unchanged(self):
        source = '''import unittest
class Tests(unittest.TestCase):
    def test_reject(self):
        takes = [{"name": "Take 1", "enabled": True}]
        with self.assertRaises(ValueError):
            collect_export_takes(takes)
'''
        repaired, notes = _repair_ephemeral_literal_oracles(source, REQUEST)
        self.assertFalse(notes)
        self.assertEqual(repaired, source)

    def test_restores_literal_first_spelling_in_mapping_projection(self):
        source = '''import unittest
class Tests(unittest.TestCase):
    def test_casefold(self):
        takes = [
            {"name": "Take 1", "enabled": True, "start_frame": 1, "end_frame": 10},
            {"name": "take 1", "enabled": True, "start_frame": 20, "end_frame": 30},
        ]
        result = collect_export_takes(takes, ["take 1"])
        expected = ({"name": "take 1", "start_frame": 1, "end_frame": 10},)
        self.assertEqual(result, expected)
'''
        repaired, notes = _repair_ephemeral_literal_oracles(source, REQUEST)
        self.assertIn("restored first enabled take spelling", " ".join(notes))
        self.assertIn(
            "self.assertEqual(result, ({'name': 'Take 1', 'start_frame': 1, "
            "'end_frame': 10},))",
            repaired,
        )

    def test_does_not_overwrite_different_frame_range(self):
        source = '''import unittest
class Tests(unittest.TestCase):
    def test_range(self):
        takes = [{"name": "Take 1", "enabled": True,
                  "start_frame": 1, "end_frame": 10}]
        result = collect_export_takes(takes)
        self.assertEqual(result, ({"name": "take 1", "start_frame": 9,
                                   "end_frame": 10},))
'''
        repaired, notes = _repair_ephemeral_literal_oracles(source, REQUEST)
        self.assertFalse(notes)
        self.assertEqual(repaired, source)

    def test_removes_unrequested_exact_exception_message_only(self):
        source = '''import unittest
class Tests(unittest.TestCase):
    def test_invalid(self):
        takes = [{"name": "", "enabled": True,
                  "start_frame": 1, "end_frame": 10}]
        expected_message = "Invalid name: Take/2"
        with self.assertRaises(ValueError) as context:
            collect_export_takes(takes)
        self.assertEqual(str(context.exception), expected_message)
'''
        repaired, notes = _repair_ephemeral_literal_oracles(source, REQUEST)
        self.assertIn("removed unrequested exact exception message", " ".join(notes))
        self.assertIn("with self.assertRaises(ValueError)", repaired)
        self.assertNotIn("expected_message", repaired)
        self.assertNotIn("context.exception", repaired)

    def test_keeps_message_assertion_when_message_is_requested(self):
        source = '''import unittest
class Tests(unittest.TestCase):
    def test_invalid(self):
        with self.assertRaises(ValueError) as context:
            collect_export_takes([{"name": "", "enabled": True,
                                   "start_frame": 1, "end_frame": 10}])
        self.assertIn("Invalid name", str(context.exception))
'''
        repaired, notes = _repair_ephemeral_literal_oracles(
            source, REQUEST + " The ValueError message must contain Invalid name."
        )
        self.assertFalse(notes)
        self.assertEqual(repaired, source)


if __name__ == "__main__":
    unittest.main()
