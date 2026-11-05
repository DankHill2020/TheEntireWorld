import unittest

from tech_connector.services.repair_prompt_enforcement_service import (
    _algorithmic_repair_guidance,
)


class IterableTransactionReasoningTests(unittest.TestCase):
    def test_pair_stream_guidance_preserves_sequence_and_single_pass(self):
        guidance = _algorithmic_repair_guidance([
            "hits is a generator of damage/armor pairs",
            "update health sequentially and return health after each hit",
            "invalid later pairs raise ValueError",
        ])

        self.assertIn("exactly two values", guidance)
        self.assertIn("Bind both pair fields", guidance)
        self.assertIn("one accumulator", guidance)
        self.assertIn("original seed", guidance)

    def test_mapping_transaction_guidance_covers_strict_values_and_new_keys(self):
        guidance = _algorithmic_repair_guidance([
            "Stock is a mapping with nonnegative integers excluding bool",
            "Changes are signed integer pairs; missing items begin at zero",
        ])

        self.assertIn("type(value) is not int", guidance)
        self.assertIn("from collections.abc import Mapping", guidance)
        self.assertIn("unimported `collections`", guidance)
        self.assertIn("result.get(key, 0)", guidance)


if __name__ == "__main__":
    unittest.main()
