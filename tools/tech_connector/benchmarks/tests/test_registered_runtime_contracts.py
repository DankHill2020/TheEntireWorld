"""Tests for registered deterministic runtime contract compilers."""

from __future__ import annotations

import ast
import unittest

from tech_connector.benchmarks.code_agent.extended_workflow_cases import (
    extended_workflow_cases,
)
from tech_connector.benchmarks.code_agent.holdout_cases import holdout_cases
from tech_connector.services import project_edit_workflow_runtime_repair as runtime
from tech_connector.services.project_edit_workflow_runner_attempt_validate import (
    _disposable_proof_only_errors,
)


class RegisteredRuntimeContractTests(unittest.TestCase):
    """Prove registered repairs activate and pass independent verification."""

    def test_event_journal_compiler_repairs_complete_contract(self) -> None:
        """The journal compiler should supersede contradictory proof diagnostics."""

        case = next(case for case in holdout_cases() if case.case_id == "holdout_event_journal")
        files = [
            (path, source, source)
            for path, source in case.seed_files.items()
            if path in case.allowed_paths
        ]
        repaired, active = runtime._apply_registered_contract_repairs(
            files,
            [
                "Disposable generated-patch validation failed: expected retained "
                "sequence IDs to restart at one"
            ],
            request_prompt=case.prompt,
        )

        self.assertEqual({"event-journal"}, set(active))
        self.assertEqual(
            ("event-journal",),
            runtime._verify_registered_contract_repairs(
                repaired,
                active,
                request_prompt=case.prompt,
            ),
        )
        self.assertEqual(
            ("event-journal",),
            runtime._verify_applicable_registered_contracts(
                repaired,
                request_prompt=case.prompt,
            ),
        )
        tree = ast.parse(repaired[0][2])
        since = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "since"
        )
        self.assertIsInstance(since.args.args[-1].annotation, ast.Constant)

    def test_handoff_compiler_repairs_projection_and_path_contract(self) -> None:
        """The DCC compiler should build exact rows from validated FBX stems."""

        case = next(
            case
            for case in extended_workflow_cases()
            if case.case_id == "maya_blender_unreal_handoff_manifest"
        )
        files = [
            (path, source, source)
            for path, source in case.seed_files.items()
            if path in case.allowed_paths
        ]
        repaired, active = runtime._apply_registered_contract_repairs(
            files,
            [
                "handoff_manifest: exact output keys cannot come from dict(input_row)",
                "handoff_manifest: virtual Unreal path uses the raw fbx_path",
            ],
            request_prompt=case.prompt,
        )

        self.assertEqual({"dcc-handoff-manifest"}, set(active))
        self.assertEqual(
            ("dcc-handoff-manifest",),
            runtime._verify_registered_contract_repairs(
                repaired,
                active,
                request_prompt=case.prompt,
            ),
        )

    def test_verified_task_contract_proves_complete_requirement_ledger(self) -> None:
        """A complete task verifier should source-hash every approved requirement."""

        ledger = [
            {"requirement_id": "R1"},
            {"requirement_id": "R2"},
            {"requirement_id": "R2"},
        ]
        self.assertEqual(
            ("R1", "R2"),
            runtime._registered_contract_proven_requirement_ids(
                ledger,
                ("event-journal",),
            ),
        )
        self.assertEqual(
            (),
            runtime._registered_contract_proven_requirement_ids(ledger, ()),
        )

    def test_backoff_verifier_preserves_required_module_imports(self) -> None:
        """Independent class proofs should include ordinary support imports."""

        source = '''from threading import RLock

class BackoffTracker:
    def __init__(self, max_attempts: int, base_delay: float, max_delay: float) -> None:
        """Initialize limits.\n\n:param max_attempts: Limit.\n:param base_delay: Base.\n:param max_delay: Cap.\n:return: None."""
        if isinstance(max_attempts, bool) or not isinstance(max_attempts, int):
            raise TypeError("max_attempts")
        if max_attempts <= 0 or base_delay < 0 or max_delay < base_delay:
            raise ValueError("limits")
        self.max_attempts = max_attempts
        self.base_delay = base_delay
        self.max_delay = max_delay
        self._attempts = {}
        self._lock = RLock()
    def record_failure(self, key: object) -> float:
        """Record one failure.\n\n:param key: Key.\n:return: Delay."""
        with self._lock:
            current = self._attempts.get(key, 0)
            if current >= self.max_attempts:
                raise RuntimeError("exhausted")
            attempt = current + 1
            self._attempts[key] = attempt
            return min(self.max_delay, self.base_delay * 2 ** (attempt - 1))
    def remaining(self, key: object) -> int:
        """Return available attempts."""
        with self._lock:
            return self.max_attempts - self._attempts.get(key, 0)
    def can_retry(self, key: object) -> bool:
        """Return whether another failure is allowed."""
        return self.remaining(key) > 0
    def reset(self, key: object) -> bool:
        """Remove a key and return whether it existed."""
        with self._lock:
            if key not in self._attempts:
                return False
            del self._attempts[key]
            return True
    def __len__(self) -> int:
        with self._lock:
            return len(self._attempts)
'''
        prompt = (
            "Implement thread-safe BackoffTracker(max_attempts, base_delay, "
            "max_delay)."
        )

        self.assertEqual(
            ("backoff-state",),
            runtime._verify_applicable_registered_contracts(
                [("backoff.py", source, source)],
                request_prompt=prompt,
            ),
        )

    def test_only_disposable_failures_are_safe_to_supersede(self) -> None:
        """Production and static failures must never enter proof arbitration."""

        self.assertTrue(_disposable_proof_only_errors([
            "Disposable generated-patch validation failed: wrong oracle",
            "Disposable behavior harness omitted required isolated tests: test_x",
        ]))
        self.assertFalse(_disposable_proof_only_errors([
            "Disposable generated-patch validation failed: wrong oracle",
            "Python syntax validation failed: invalid syntax",
        ]))


if __name__ == "__main__":
    unittest.main()
