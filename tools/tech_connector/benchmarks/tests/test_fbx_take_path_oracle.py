"""Derive disposable FBX filenames from each exact selected take spelling."""

import unittest

from tech_connector.services.project_edit_workflow_part_06 import (
    _repair_ephemeral_literal_oracles,
)


REQUEST = (
    "Implement plan_fbx_exports(takes, output_dir, selected_names=None). "
    "Each output_path is the native string form of "
    "Path(output_dir) / f'<take>.fbx'."
)


class FbxTakePathOracleTests(unittest.TestCase):
    def test_replaces_slugged_filename_with_exact_take_spelling(self):
        source = '''import unittest
class TestExports(unittest.TestCase):
    def test_paths(self):
        expected_result = (
            {"take": "Take 1", "output_path": "output/take_1.fbx"},
            {"take": "Take 3", "output_path": "output/take_3.fbx"},
        )
        self.assertEqual(actual, expected_result)
'''
        repaired, notes = _repair_ephemeral_literal_oracles(source, REQUEST)
        self.assertEqual(len(notes), 1)
        self.assertIn("output/Take 1.fbx", repaired)
        self.assertIn("output/Take 3.fbx", repaired)
        self.assertNotIn("take_1.fbx", repaired)

    def test_does_not_guess_an_unrelated_path(self):
        source = '''import unittest
class TestExports(unittest.TestCase):
    def test_paths(self):
        expected = {"take": "Take 1", "output_path": "output/Other.fbx"}
        self.assertEqual(actual, expected)
'''
        repaired, notes = _repair_ephemeral_literal_oracles(source, REQUEST)
        self.assertFalse(notes)
        self.assertIn("Other.fbx", repaired)


if __name__ == "__main__":
    unittest.main()
