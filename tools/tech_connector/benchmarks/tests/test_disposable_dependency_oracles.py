"""Regression checks for independent disposable dependency-batch oracles."""

import ast
import unittest

from tech_connector.services.project_edit_workflow_part_06 import (
    _repair_unapproved_ephemeral_rejections,
)


_BEHAVIOR_ROWS = [{
    "behavior_id": "R1_B01",
    "operation": "Return all currently runnable tasks in sorted order per batch",
    "expected_observations": ["Stable dependency execution batches"],
}]


class DisposableDependencyOracleTests(unittest.TestCase):
    def test_repairs_differently_named_result_and_expected_variables(self):
        source = '''
import unittest
from pipeline.dependencies import execution_batches
__TECH_CONNECTOR_BEHAVIOR_BINDINGS__ = {"test_execution_batches_case": ["R1_B01"]}
class Proof(unittest.TestCase):
    def test_execution_batches_case(self):
        graph = {"A": ["C"], "B": ["D"], "C": [], "D": []}
        verified_call_result = execution_batches(graph)
        expected_batches = (("A", "B"), ("C", "D"))
        self.assertEqual(verified_call_result, expected_batches)
'''
        repaired, notes = _repair_unapproved_ephemeral_rejections(
            source, _BEHAVIOR_ROWS
        )
        self.assertEqual(len(notes), 1)
        self.assertIn("('C', 'D'), ('A', 'B')", repaired)
        ast.parse(repaired)

    def test_repairs_inline_expected_literal_with_reversed_assertion(self):
        source = '''
import unittest
from pipeline.dependencies import execution_batches
__TECH_CONNECTOR_BEHAVIOR_BINDINGS__ = {"test_execution_batches_inline": ["R1_B01"]}
class Proof(unittest.TestCase):
    def test_execution_batches_inline(self):
        result = execution_batches({"ready": [], "later": ["ready"]})
        self.assertEqual((("later",), ("ready",)), result)
'''
        repaired, notes = _repair_unapproved_ephemeral_rejections(
            source, _BEHAVIOR_ROWS
        )
        self.assertEqual(len(notes), 1)
        self.assertIn("('ready',), ('later',)", repaired)
        ast.parse(repaired)

    def test_does_not_rewrite_dynamic_graph(self):
        source = '''
import unittest
from pipeline.dependencies import execution_batches
__TECH_CONNECTOR_BEHAVIOR_BINDINGS__ = {"test_execution_batches_dynamic": ["R1_B01"]}
class Proof(unittest.TestCase):
    def test_execution_batches_dynamic(self):
        graph = make_graph()
        result = execution_batches(graph)
        self.assertEqual(result, (("first",),))
'''
        repaired, notes = _repair_unapproved_ephemeral_rejections(
            source, _BEHAVIOR_ROWS
        )
        self.assertEqual(notes, [])
        self.assertEqual(repaired, source)


if __name__ == "__main__":
    unittest.main()
