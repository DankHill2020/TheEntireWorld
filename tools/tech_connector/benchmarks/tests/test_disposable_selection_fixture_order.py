"""Prove selection-rejection fixtures are evaluated at each call site."""

import unittest

from tech_connector.services.project_edit_workflow_part_06 import (
    _ephemeral_harness_behavior_contract_errors,
)


PRODUCTION = '''def collect_export_takes(takes, selected_names=None):
    raise ValueError("invalid selection")
'''
CONTRACT = [{
    "behavior_id": "R15_B01",
    "test_name": "test_selection_rejections",
    "requirement_text": "Reject unknown or disabled selections.",
    "owner_execution": {"callable_name": "collect_export_takes"},
}]


class DisposableSelectionFixtureOrderTests(unittest.TestCase):
    def check_errors(self, source):
        return _ephemeral_harness_behavior_contract_errors(
            source,
            CONTRACT,
            generated_files=[("mobu_pipeline/takes.py", "", PRODUCTION)],
        )

    def test_reassigned_fixture_proves_both_rejections(self):
        source = '''__TECH_CONNECTOR_BEHAVIOR_BINDINGS__ = {"test_selection_rejections": ["R15_B01"]}
import unittest
from mobu_pipeline.takes import collect_export_takes
class TestSelection(unittest.TestCase):
    def test_selection_rejections(self):
        takes = [{"name": "Walk", "enabled": True, "start_frame": 1, "end_frame": 2}]
        selected_names = ["Missing"]
        with self.assertRaises(ValueError):
            collect_export_takes(takes, selected_names)
        takes = [{"name": "Walk", "enabled": False, "start_frame": 1, "end_frame": 2}]
        selected_names = ["Walk"]
        with self.assertRaises(ValueError):
            collect_export_takes(takes, selected_names)
'''
        self.assertFalse(any(
            "unknown-or-disabled selection rejection" in error
            for error in self.check_errors(source)
        ))

    def test_does_not_credit_disabled_case_without_disabled_call(self):
        source = '''__TECH_CONNECTOR_BEHAVIOR_BINDINGS__ = {"test_selection_rejections": ["R15_B01"]}
import unittest
from mobu_pipeline.takes import collect_export_takes
class TestSelection(unittest.TestCase):
    def test_selection_rejections(self):
        takes = [{"name": "Walk", "enabled": True, "start_frame": 1, "end_frame": 2}]
        selected_names = ["Missing"]
        with self.assertRaises(ValueError):
            collect_export_takes(takes, selected_names)
        takes = [{"name": "Walk", "enabled": False, "start_frame": 1, "end_frame": 2}]
        selected_names = ["Walk"]
        collect_export_takes(takes, selected_names)
'''
        self.assertTrue(any(
            "unconfounded ValueError fixtures for disabled" in error
            for error in self.check_errors(source)
        ))


if __name__ == "__main__":
    unittest.main()
