"""A pure calculation between counter storage and its limit guard is repairable."""

from __future__ import annotations

import unittest

from tech_connector.services.project_edit_workflow_part_05 import (
    _repair_pre_mutation_rejection_guards,
)


SOURCE = '''class BackoffTracker:
    def __init__(self):
        self.attempts = {}
        self.max_attempts = 1
        self.max_delay = 2
        self.base_delay = 0.5

    def record_failure(self, key):
        attempt = self.attempts.get(key, 0) + 1
        self.attempts[key] = attempt
        delay = min(self.max_delay, self.base_delay * 2 ** (attempt - 1))
        if attempt > self.max_attempts:
            raise RuntimeError('limit')
        return delay
'''
ERROR = (
    "network/backoff.py:BackoffTracker.record_failure: approved rejection must "
    "leave state unchanged, but instance state is mutated before a valid raising guard"
)


class PreMutationDelayedGuardTests(unittest.TestCase):
    def test_moves_store_after_guard_without_changing_success(self) -> None:
        updated, notes = _repair_pre_mutation_rejection_guards(
            [("network/backoff.py", SOURCE, SOURCE)], [ERROR]
        )
        self.assertTrue(notes)
        code = updated[0][2]
        self.assertLess(code.index("if attempt > self.max_attempts:"), code.index("self.attempts[key] = attempt"))
        namespace: dict[str, object] = {}
        exec(compile(code, "<candidate>", "exec"), namespace)
        tracker = namespace["BackoffTracker"]()
        self.assertEqual(tracker.record_failure("asset"), 0.5)
        with self.assertRaises(RuntimeError):
            tracker.record_failure("asset")
        self.assertEqual(tracker.attempts, {"asset": 1})


if __name__ == "__main__":
    unittest.main()
