"""Keep the argument attached to an adjacent None rejection requirement."""

import unittest

from tech_connector.services.project_edit_agent_part_01 import (
    extract_project_edit_artifact_requirements,
)


class NoneBoundarySubjectTests(unittest.TestCase):
    def test_adjacent_explicit_subject_is_carried_to_rejection(self):
        prompt = (
            "Return a fresh dict with the result when value is not None. "
            "Reject None with ValueError."
        )
        texts = [row["text"] for row in extract_project_edit_artifact_requirements(prompt)]
        self.assertTrue(any("Reject value=None with ValueError" in text for text in texts))

    def test_unrelated_previous_sentence_does_not_guess_subject(self):
        prompt = "Keep record_step public. Reject None with ValueError."
        texts = [row["text"] for row in extract_project_edit_artifact_requirements(prompt)]
        self.assertTrue(any("Reject None with ValueError" in text for text in texts))

    def test_name_rejection_and_normalization_are_distinct_requirements(self):
        prompt = (
            "Reject a blank or whitespace-only node_name with ValueError and "
            "strip surrounding whitespace from valid names."
        )
        texts = [row["text"] for row in extract_project_edit_artifact_requirements(prompt)]
        self.assertTrue(any(text.startswith("Reject a blank") for text in texts))
        self.assertTrue(any(text.startswith("strip surrounding whitespace") for text in texts))


if __name__ == "__main__":
    unittest.main()
