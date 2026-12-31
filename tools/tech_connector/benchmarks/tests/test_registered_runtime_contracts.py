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
        """Credit only measured obligations, including both IDs when both have proof."""
        from tech_connector.services.project_edit_truth_service import EditEvidence

        ledger = [
            {"requirement_id": "R1"},
            {"requirement_id": "R2"},
            {"requirement_id": "R2"},
        ]
        verified = EditEvidence(requirement_tests={"R2": ["case_b"], "other": ["case_x"]})
        self.assertEqual(("R2",), runtime._registered_contract_proven_requirement_ids(ledger, verified))
        verified.requirement_tests["R1"] = ["case_a"]
        self.assertEqual(("R1", "R2"), runtime._registered_contract_proven_requirement_ids(ledger, verified))
        self.assertEqual((), runtime._registered_contract_proven_requirement_ids(ledger, ("event-journal",)))
        self.assertEqual(
            (),
            runtime._registered_contract_proven_requirement_ids(ledger, ()),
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
