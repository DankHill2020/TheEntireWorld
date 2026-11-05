"""Ensure common deduplication phrasing reaches local repair guidance."""

import unittest

from tech_connector.services.repair_prompt_enforcement_service import (
    _algorithmic_repair_guidance,
)


class CasefoldGuidanceVariantsTests(unittest.TestCase):
    def test_deduplicate_case_insensitively_preserves_first_spelling(self):
        guidance = _algorithmic_repair_guidance([
            "Deduplicate names case-insensitively; the first enabled spelling "
            "and frame range wins."
        ])
        self.assertIn("name.casefold()", guidance)
        self.assertIn("first eligible stripped spelling", guidance)

    def test_dedup_without_spelling_rule_omits_special_guidance(self):
        guidance = _algorithmic_repair_guidance([
            "Deduplicate case-insensitively and return canonical keys."
        ])
        self.assertNotIn("first eligible stripped spelling", guidance)


if __name__ == "__main__":
    unittest.main()
