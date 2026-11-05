"""Keep path ellipses inside the requirement they qualify."""

import unittest

from tech_connector.services.project_edit_agent_part_01 import (
    extract_project_edit_artifact_requirements,
)


class RequirementSentenceBoundaryTests(unittest.TestCase):
    def test_game_path_ellipsis_remains_one_requirement(self):
        prompt = (
            "unreal_folder must be /Game or a /Game/... path of safe segments; "
            "one trailing slash is allowed. Reject unsafe paths with ValueError."
        )
        texts = [row["text"] for row in extract_project_edit_artifact_requirements(prompt)]
        self.assertTrue(any("/Game/... path of safe segments" in text for text in texts))
        self.assertFalse(any(text == "path of safe segments" for text in texts))
        self.assertTrue(any(text.startswith("Reject unsafe paths") for text in texts))


if __name__ == "__main__":
    unittest.main()
