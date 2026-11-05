"""Keep large local proof retries bounded without changing cloud routing."""

import unittest

from tech_connector.services.project_edit_workflow_runner_attempt_prepare import (
    _skip_monolithic_local_proof_retry,
)


class LocalProofShardRetryBoundTests(unittest.TestCase):
    def test_large_partial_local_proof_skips_monolithic_retry(self):
        self.assertTrue(_skip_monolithic_local_proof_retry(
            {"model_source_mode": "local_only"},
            [f"test_{index}" for index in range(18)],
            "class TestProof: pass",
            ["Disposable behavior harness omitted required isolated tests: test_3"],
        ))

    def test_reference_backed_fixtures_cannot_fall_back_to_unchecked_module(self):
        args=({'model_source_mode':'local_only'},['test_one','test_two'],
              'import unittest\nclass Proof(unittest.TestCase): pass',
              ['Independent reference fixture preflight: wrong callback expectation'])
        self.assertTrue(_skip_monolithic_local_proof_retry(*args,
            independent_reference_source='def execute_callbacks(callbacks, initial): return initial, ()'))
        self.assertFalse(_skip_monolithic_local_proof_retry(*args))
        self.assertFalse(_skip_monolithic_local_proof_retry(
            {'model_source_mode':'auto'},*args[1:],independent_reference_source='def example(): pass'))

    def test_cloud_and_small_or_other_failures_can_retry(self):
        missing = ["Disposable behavior harness omitted required isolated tests: test_3"]
        for settings, names, source, errors in (
            ({"model_source_mode": "auto"}, [f"test_{i}" for i in range(18)], "x", missing),
            ({"model_source_mode": "local_only"}, [f"test_{i}" for i in range(3)], "x", missing),
            ({"model_source_mode": "local_only"}, [f"test_{i}" for i in range(18)], "", missing),
            ({"model_source_mode": "local_only"}, [f"test_{i}" for i in range(18)], "x", ["syntax error"]),
        ):
            with self.subTest(settings=settings, names=len(names), errors=errors):
                self.assertFalse(_skip_monolithic_local_proof_retry(
                    settings, names, source, errors
                ))


if __name__ == "__main__":
    unittest.main()
