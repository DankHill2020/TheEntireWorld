"""Check exact integer validation for prompt-specified frame bounds."""

import ast
from pathlib import Path
import unittest

from tech_connector.services.implementation_plan_quality_part_04 import (
    _explicit_boundary_contract_gaps,
)
from tech_connector.services.project_edit_workflow_part_05 import (
    _repair_explicit_bool_rejections,
)


class NonBoolFrameBoundsRepairTests(unittest.TestCase):
    def test_rewrites_mapping_field_checks(self):
        path = str(Path("mobu_pipeline/takes.py").resolve())
        source = '''def collect_export_takes(take):
    if not isinstance(take["start_frame"], int) or not isinstance(take["end_frame"], int):
        raise ValueError("integer bounds required")
    return take["start_frame"] <= take["end_frame"]
'''
        plan = {"chunks": [{
            "kind": "function",
            "owner": "collect_export_takes",
            "path": path,
            "requirements": [{
                "text": "Require frame bounds to be integers excluding bool, with start_frame <= end_frame."
            }],
        }]}
        gaps = _explicit_boundary_contract_gaps(plan, {path: ast.parse(source)})
        self.assertEqual(sum("requires a non-bool integer" in gap for gap in gaps), 2)
        repaired, _ = _repair_explicit_bool_rejections([(path, source, source)], gaps)
        namespace = {}
        exec(repaired[0][2], namespace)
        function = namespace["collect_export_takes"]
        with self.assertRaises(ValueError):
            function({"start_frame": True, "end_frame": 2})
        with self.assertRaises(ValueError):
            function({"start_frame": 1, "end_frame": False})
        self.assertTrue(function({"start_frame": 1, "end_frame": 2}))

    def test_rewrites_only_approved_frame_fields(self):
        path = str(Path("mobu_pipeline/takes.py").resolve())
        source = '''def collect_export_takes(start_frame, end_frame, other):
    if not isinstance(start_frame, int) or not isinstance(end_frame, int):
        raise ValueError("integer bounds required")
    if start_frame > end_frame:
        raise ValueError("reversed bounds")
    return isinstance(other, int)
'''
        plan = {"chunks": [{
            "kind": "function",
            "owner": "collect_export_takes",
            "path": path,
            "requirements": [{
                "text": "Require frame bounds to be integers excluding bool, with start_frame <= end_frame."
            }],
        }]}
        gaps = _explicit_boundary_contract_gaps(plan, {path: ast.parse(source)})
        self.assertEqual(sum("requires a non-bool integer" in gap for gap in gaps), 2)
        repaired, repairs = _repair_explicit_bool_rejections(
            [(path, source, source)], gaps
        )
        self.assertTrue(repairs)
        namespace = {}
        exec(repaired[0][2], namespace)
        function = namespace["collect_export_takes"]
        with self.assertRaises(ValueError):
            function(True, 2, 1)
        with self.assertRaises(ValueError):
            function(1, False, 1)
        self.assertTrue(function(1, 2, 1))
        self.assertIn("isinstance(other, int)", repaired[0][2])
        self.assertFalse(_explicit_boundary_contract_gaps(
            plan, {path: ast.parse(repaired[0][2])}
        ))


if __name__ == "__main__":
    unittest.main()
