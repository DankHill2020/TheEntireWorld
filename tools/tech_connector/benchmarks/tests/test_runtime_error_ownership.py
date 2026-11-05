"""Production type errors must not be relabeled as disposable fixture errors."""

import unittest

from tech_connector.services.project_edit_workflow_part_06 import (
    _runtime_expected_error_test_targets,
)


SOURCE = """import unittest
class Check(unittest.TestCase):
    def test_manifest(self):
        with self.assertRaises(ValueError):
            handoff_manifest([], '/Wrong')
        handoff_manifest([{'fbx_path': 'A.fbx'}], '/Game')
"""


def diagnostics(error_type: str) -> list[str]:
    return [
        "Disposable generated-patch validation failed:\n"
        "ERROR: test_manifest (test_generated.Check)\n"
        "----------------------------------------------------------------------\n"
        "Traceback (most recent call last):\n"
        '  File "test_generated.py", line 6, in test_manifest\n'
        "    handoff_manifest([{'fbx_path': 'A.fbx'}], '/Game')\n"
        f"{error_type}: bad input\n"
        "======================================================================\n"
    ]


class RuntimeErrorOwnershipTests(unittest.TestCase):
    def test_attribute_error_stays_with_production(self) -> None:
        self.assertEqual(_runtime_expected_error_test_targets(
            [("test_generated.py", "", SOURCE)], diagnostics("AttributeError"), ""
        ), [])

    def test_expected_value_error_outside_context_is_fixture_candidate(self) -> None:
        self.assertEqual(_runtime_expected_error_test_targets(
            [("test_generated.py", "", SOURCE)], diagnostics("ValueError"), ""
        ), [{"path": "test_generated.py", "symbol": "Check.test_manifest"}])


if __name__ == "__main__":
    unittest.main()
