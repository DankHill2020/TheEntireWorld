import unittest

from tech_connector.services.project_edit_workflow_part_02 import (
    _repair_standardized_local_quality_issues,
)
from tech_connector.services.project_edit_workflow_runner_attempt_finalize import (
    _validator_supplies_repair_instruction,
)


class UnusedLocalSalvageSafetyTests(unittest.TestCase):
    def test_stale_diagnostic_cannot_remove_a_loaded_local(self):
        source = """def resolve(rows):
    processed_count = 0
    for row in rows:
        processed_count += 1
    return processed_count
"""
        files = [("sample.py", source, source)]
        errors = [
            "sample.py:resolve: unused local assignment(s) introduce dead code: "
            "processed_count."
        ]

        updated, notes = _repair_standardized_local_quality_issues(files, errors)

        self.assertEqual(files, updated)
        self.assertEqual([], notes)

    def test_confirmed_unloaded_local_is_still_removed(self):
        source = """def resolve(rows):
    unused_count = 0
    return tuple(rows)
"""
        files = [("sample.py", source, source)]
        errors = [
            "sample.py:resolve: unused local assignment(s) introduce dead code: "
            "unused_count."
        ]

        updated, notes = _repair_standardized_local_quality_issues(files, errors)

        self.assertNotIn("unused_count =", updated[0][2])
        self.assertTrue(any("unused_count" in note for note in notes))

    def test_unused_local_finding_skips_redundant_diagnosis_call(self):
        self.assertTrue(
            _validator_supplies_repair_instruction([
                "sample.py:resolve: unused local assignment(s) introduce "
                "dead code: complete_nodes."
            ])
        )


if __name__ == "__main__":
    unittest.main()
