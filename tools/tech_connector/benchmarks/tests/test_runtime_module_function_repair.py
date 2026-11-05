"""Tracebacks from disposable tests select the production function that failed."""

import unittest

from tech_connector.services.project_edit_workflow_part_05 import (
    _runtime_test_production_repair_targets,
)


class RuntimeModuleFunctionRepairTests(unittest.TestCase):
    def test_module_function_in_traceback_is_repair_owner(self) -> None:
        generated = [
            ("pipeline/handoff.py", "", "def handoff_manifest(exports, folder):\n    return exports[0].stem\n"),
            ("test_generated.py", "", "def test_handoff_manifest():\n    handoff_manifest(['A.fbx'], '/Game')\n"),
        ]
        errors = [
            "Disposable generated-patch validation failed:\n"
            "ERROR: test_handoff_manifest (test_generated.TestManifest)\n"
            '  File "test_generated.py", line 2, in test_handoff_manifest\n'
            '  File "pipeline/handoff.py", line 2, in handoff_manifest\n'
            "AttributeError: 'str' object has no attribute 'stem'"
        ]
        self.assertEqual(
            _runtime_test_production_repair_targets(generated, errors),
            [{"path": "pipeline/handoff.py", "symbol": "handoff_manifest"}],
        )


if __name__ == "__main__":
    unittest.main()
