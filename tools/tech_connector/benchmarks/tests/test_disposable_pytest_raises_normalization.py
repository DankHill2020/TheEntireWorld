"""Simple pytest rejection proofs run in the disposable unittest harness."""

from __future__ import annotations

import unittest

from tech_connector.services.project_edit_workflow_part_06 import (
    _parse_ephemeral_behavior_harness,
)


class DisposablePytestRaisesNormalizationTests(unittest.TestCase):
    def test_unbound_simple_raises_uses_unittest_context(self) -> None:
        source = '''import unittest
class GeneratedBehaviorTests(unittest.TestCase):
    def test_rejects_bad_version(self):
        with pytest.raises(ValueError):
            raise ValueError("bad")
'''
        normalized, errors = _parse_ephemeral_behavior_harness(
            source, ["B1"], ["test_rejects_bad_version"]
        )
        self.assertEqual(errors, [])
        self.assertIn("self.assertRaises(ValueError)", normalized)
        self.assertNotIn("pytest.raises", normalized)
        namespace: dict[str, object] = {}
        exec(compile(normalized, "<proof>", "exec"), namespace)
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(
            namespace["GeneratedBehaviorTests"]
        )
        result = unittest.TestResult()
        suite.run(result)
        self.assertTrue(result.wasSuccessful())

    def test_match_keyword_is_not_silently_changed(self) -> None:
        source = '''import unittest
class GeneratedBehaviorTests(unittest.TestCase):
    def test_message(self):
        with pytest.raises(ValueError, match="bad"):
            raise ValueError("bad")
'''
        normalized, errors = _parse_ephemeral_behavior_harness(
            source, ["B1"], ["test_message"]
        )
        self.assertEqual(errors, [])
        self.assertIn('pytest.raises(ValueError, match=', normalized)

    def test_unbound_bare_assert_raises_uses_test_case_method(self) -> None:
        source = '''import unittest
class GeneratedBehaviorTests(unittest.TestCase):
    def test_bad_type(self):
        with assertRaises(TypeError):
            raise TypeError("bad")
'''
        normalized, errors = _parse_ephemeral_behavior_harness(
            source, ["B1"], ["test_bad_type"]
        )
        self.assertEqual(errors, [])
        self.assertIn("self.assertRaises(TypeError)", normalized)
        namespace: dict[str, object] = {}
        exec(compile(normalized, "<proof>", "exec"), namespace)
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(
            namespace["GeneratedBehaviorTests"]
        )
        result = unittest.TestResult()
        suite.run(result)
        self.assertTrue(result.wasSuccessful())


if __name__ == "__main__":
    unittest.main()
