"""An isolated failed clause must retain its own repair guidance."""
import unittest
from tech_connector.services.repair_prompt_enforcement_service import _algorithmic_repair_guidance

class MissingLeafRepairGuidanceTests(unittest.TestCase):
    def test_isolated_missing_leaf_contract(self):
        guidance=_algorithmic_repair_guidance(['Missing graph entries are leaf assets'])
        self.assertIn('Do not skip the node',guidance)
        self.assertIn('empty iterable',guidance)
        self.assertIn('without adding a key',guidance)
        self.assertIn('ordered output append',guidance)

    def test_unrelated_failure_has_no_graph_guidance(self):
        self.assertNotIn('adjacency',_algorithmic_repair_guidance(['Validate initial state']))
