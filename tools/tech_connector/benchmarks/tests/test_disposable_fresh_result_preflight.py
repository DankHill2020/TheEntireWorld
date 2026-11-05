"""Reject generated proof that contradicts an explicit fresh-result contract."""

import unittest

from tech_connector.services.project_edit_workflow_part_06 import (
    _parse_ephemeral_behavior_harness,
)


PROMPT = "Return a fresh dict from record_step; do not mutate results."


class DisposableFreshResultPreflightTests(unittest.TestCase):
    def test_none_rejection_uses_explicit_value_subject(self):
        source = '''
import unittest
class TestRecordStep(unittest.TestCase):
    def test_record_step(self):
        results = {}
        node_name = None
        value = "good"
        with self.assertRaises(ValueError):
            record_step(results, node_name, value)
'''
        prompt = (
            "Return a fresh dict when value is not None. "
            "Reject None with ValueError."
        )
        retained, errors = _parse_ephemeral_behavior_harness(
            source, ["R1_B01"], ["test_record_step"], request_prompt=prompt,
        )
        self.assertFalse(errors)
        self.assertIn("node_name = 'valid_node'", retained)
        self.assertIn("value = None", retained)

    def test_none_rejection_with_inline_value(self):
        source = '''
import unittest
class TestRecordStep(unittest.TestCase):
    def test_record_step(self):
        results = {}
        node_name = None
        with self.assertRaises(ValueError):
            record_step(results, node_name, "value")
'''
        prompt = "Return a fresh dict when value is not None. Reject None with ValueError."
        retained, errors = _parse_ephemeral_behavior_harness(
            source, ["R1_B01"], ["test_record_step"], request_prompt=prompt,
        )
        self.assertFalse(errors)
        self.assertIn("node_name = 'valid_node'", retained)
        self.assertIn("record_step(results, node_name, None)", retained)

    def test_none_rejection_with_inline_node_name(self):
        source = '''
import unittest
class TestRecordStep(unittest.TestCase):
    def test_record_step(self):
        with self.assertRaises(ValueError):
            record_step({}, None, 42)
'''
        prompt = "Return a fresh dict when value is not None. Reject None with ValueError."
        retained, errors = _parse_ephemeral_behavior_harness(
            source, ["R1_B01"], ["test_record_step"], request_prompt=prompt,
        )
        self.assertFalse(errors)
        self.assertIn("record_step({}, 'valid_node', None)", retained)

    def test_rejects_post_call_input_mutation_expectation(self):
        source = '''
import unittest
class TestRecordStep(unittest.TestCase):
    def test_record_step(self):
        results = {}
        output = record_step(results, "a", 1)
        self.assertIn("a", results)
'''
        retained, errors = _parse_ephemeral_behavior_harness(
            source, ["R1_B01"], ["test_record_step"], request_prompt=PROMPT,
        )
        self.assertFalse(errors)
        self.assertIn("self.assertIn('a', output)", retained)
        self.assertIn("self.assertEqual(results, {})", retained)

    def test_rejects_post_call_input_subscript(self):
        source = '''
import unittest
class TestRecordStep(unittest.TestCase):
    def test_record_step(self):
        results = {}
        output = record_step(results, "a", 1)
        self.assertEqual(results["a"], 1)
'''
        retained, errors = _parse_ephemeral_behavior_harness(
            source, ["R1_B01"], ["test_record_step"], request_prompt=PROMPT,
        )
        self.assertFalse(errors)
        self.assertIn("self.assertEqual(output['a'], 1)", retained)

    def test_allows_return_value_and_input_unchanged_assertions(self):
        source = '''
import unittest
class TestRecordStep(unittest.TestCase):
    def test_record_step(self):
        results = {}
        output = record_step(results, "a", 1)
        self.assertIn("a", output)
        self.assertEqual(results, {})
'''
        _, errors = _parse_ephemeral_behavior_harness(
            source, ["R1_B01"], ["test_record_step"], request_prompt=PROMPT,
        )
        self.assertFalse(errors)

    def test_rejects_unexecutable_assertion_arity(self):
        source = '''
import unittest
class TestRecordStep(unittest.TestCase):
    def test_record_step(self):
        with self.assertRaises(ValueError):
            record_step({}, "", 1)
        self.assertIn("required message")
'''
        _, errors = _parse_ephemeral_behavior_harness(
            source, ["R1_B01"], ["test_record_step"], request_prompt=PROMPT,
        )
        self.assertIn("too few arguments", " ".join(errors))

    def test_valid_sibling_can_be_salvaged(self):
        source = '''
import unittest
class TestRecordStep(unittest.TestCase):
    def test_bad(self):
        results = {}
        output = record_step(results, "a", 1)
        self.assertIn("a", results)
    def test_good(self):
        results = {}
        output = record_step(results, "a", 1)
        self.assertIn("a", output)
        self.assertEqual(results, {})
'''
        retained, errors = _parse_ephemeral_behavior_harness(
            source, ["R2_B01"], ["test_good"], request_prompt=PROMPT,
        )
        self.assertFalse(errors)
        self.assertIn("def test_good", retained)
        self.assertNotIn("def test_bad", retained)

    def test_rejects_return_identity_with_renamed_input(self):
        source = '''
import unittest
class TestRecordStep(unittest.TestCase):
    def test_record_step(self):
        initial_results = {}
        output = record_step(initial_results, "a", 1)
        self.assertIs(initial_results, output)
'''
        retained, errors = _parse_ephemeral_behavior_harness(
            source, ["R1_B01"], ["test_record_step"], request_prompt=PROMPT,
        )
        self.assertFalse(errors)
        self.assertIn("self.assertIsNot(initial_results, output)", retained)

    def test_positive_length_assertion_reads_fresh_result(self):
        source = '''
import unittest
class TestRecordStep(unittest.TestCase):
    def test_record_step(self):
        results = {}
        output = record_step(results, "a", 1)
        self.assertEqual(len(results), 1)
'''
        retained, errors = _parse_ephemeral_behavior_harness(
            source, ["R1_B01"], ["test_record_step"], request_prompt=PROMPT,
        )
        self.assertFalse(errors)
        self.assertIn("self.assertEqual(len(output), 1)", retained)
        self.assertIn("self.assertEqual(results, {})", retained)

    def test_duplicate_rejection_seeds_existing_result(self):
        source = '''
import unittest
class TestRecordStep(unittest.TestCase):
    def test_record_step(self):
        results = {}
        node_name = "existing_node"
        with self.assertRaises(KeyError):
            record_step(results, node_name, 42)
'''
        prompt = "Reject an existing node_name with KeyError; never overwrite previous results."
        retained, errors = _parse_ephemeral_behavior_harness(
            source, ["R1_B01"], ["test_record_step"], request_prompt=prompt,
        )
        self.assertFalse(errors)
        self.assertIn("results = {'existing_node': 'previous_value'}", retained)
        self.assertIn("self.assertEqual(results[node_name], 'previous_value')", retained)


if __name__ == "__main__":
    unittest.main()
