"""Closure state must survive dead-local cleanup."""
import unittest
from tech_connector.services.closure_capture_service import closure_capture_map
from tech_connector.services.implementation_plan_quality_part_04 import validate_generated_files_against_implementation_plan
from tech_connector.services.implementation_plan_quality_part_05 import apply_deterministic_implementation_plan_repairs


class ClosureCaptureTests(unittest.TestCase):
    def test_capture_and_shadowing_are_distinguished(self):
        source = ('def outer():\n    captured = 3\n    shadowed = 9\n'
                  '    def inner(shadowed):\n        return captured + shadowed\n'
                  '    return inner(2)\n')
        captures = closure_capture_map(source)[('outer',1)]
        self.assertIn('captured', captures)
        self.assertNotIn('shadowed', captures)
        repaired, _ = apply_deterministic_implementation_plan_repairs({}, [('sample.py','',source)])
        namespace = {}; exec(repaired[0][2],namespace)
        self.assertEqual(namespace['outer'](),5)
        self.assertIn('captured = 3',repaired[0][2])
        self.assertNotIn('shadowed = 9',repaired[0][2])

    def test_nonlocal_recursion_and_lambda_keep_parent_state(self):
        source = ('def outer():\n    visited = set()\n    count = 0\n'
                  '    def visit(value):\n        nonlocal count\n'
                  '        visited.add(value)\n        count += 1\n'
                  '    visit(1)\n    return lambda: (visited, count)\n')
        files = [('sample.py','',source)]
        errors = validate_generated_files_against_implementation_plan({},files)
        self.assertFalse(any('dead code: visited' in error or 'dead code: count' in error for error in errors),errors)
        repaired, _ = apply_deterministic_implementation_plan_repairs({},files)
        namespace = {}; exec(repaired[0][2],namespace)
        self.assertEqual(namespace['outer']()(),({1},1))


if __name__ == '__main__': unittest.main()
