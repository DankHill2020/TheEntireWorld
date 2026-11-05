"""Protect passive metadata classes from invented public operations."""
import unittest
from tech_connector.services.project_edit_workflow_runner_planning import _is_unrequested_data_owner

class PassiveDataOwnerTests(unittest.TestCase):
    source = 'from dataclasses import dataclass\n@dataclass(frozen=True)\nclass Spec:\n    value: int\n'

    def test_passive_metadata_needs_no_invented_operation(self):
        self.assertTrue(_is_unrequested_data_owner(self.source, 'Spec', 'Repair the operation registry'))

    def test_named_class_requirement_is_not_suppressed(self):
        self.assertFalse(_is_unrequested_data_owner(self.source, 'Spec', 'Add behavior to Spec'))

    def test_behavior_bearing_class_is_not_suppressed(self):
        self.assertFalse(_is_unrequested_data_owner(self.source + '    def run(self): return 1\n', 'Spec', 'Repair registry'))

    def test_regular_class_is_not_assumed_to_be_metadata(self):
        self.assertFalse(_is_unrequested_data_owner('class Spec:\n    value: int\n', 'Spec', 'Repair registry'))
