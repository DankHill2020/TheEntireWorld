"""Keep one planning owner per effective public declaration."""

import unittest

from tech_connector.services.project_edit_agent_part_01 import (
    _chunk_manifest_declarations,
)


class ChunkDeclarationDedupTests(unittest.TestCase):
    def test_source_and_request_copies_share_one_owner(self):
        manifest = [{
            "path": "runtime/journal.py",
            "public_symbols": [
                {"name": "EventJournal", "kind": "class",
                 "inferred_from_request": True},
                {"qualified_name": "EventJournal", "kind": "class",
                 "existing_declaration": True},
                "EventJournal",
                "make_journal",
            ],
        }]
        rows = _chunk_manifest_declarations(manifest)
        self.assertEqual([row["owner"] for row in rows], [
            "<module>", "EventJournal", "make_journal",
        ])
        self.assertEqual([row["declaration_id"] for row in rows], [
            "D1_MODULE", "D1_1", "D1_2",
        ])
        self.assertTrue(rows[1]["existing_declaration"])
        self.assertFalse(rows[1]["inferred_from_request"])

    def test_same_name_in_separate_files_stays_separate(self):
        rows = _chunk_manifest_declarations([
            {"path": "maya_tools/rig.py", "public_symbols": ["export"]},
            {"path": "blender_tools/rig.py", "public_symbols": ["export"]},
        ])
        self.assertEqual(
            [(row["path"], row["owner"]) for row in rows if row["owner"] != "<module>"],
            [("maya_tools/rig.py", "export"), ("blender_tools/rig.py", "export")],
        )


if __name__ == "__main__":
    unittest.main()
