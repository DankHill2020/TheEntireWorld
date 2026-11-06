"""Regressions for evidence-gated candidate retention and completion."""

from __future__ import annotations

from unittest.mock import patch

from tech_connector.services.project_edit_candidate_ledger_service import (
    VerifiedCandidateLedger,
    executable_proof_is_required_for_completion,
    executable_requirement_proof_state,
    rollback_result_to_best_verified,
)
from tech_connector.services.project_edit_workflow_part_01 import (
    ProjectEditWorkflowResult,
)
from tech_connector.services.project_edit_workflow_runner_attempt_synthesize import (
    _semantic_review_protocol_is_advisory,
)


def test_ledger_retains_only_stronger_executable_evidence() -> None:
    ledger = VerifiedCandidateLedger()
    files = [("task.py", "", "def task():\n    return 1\n")]

    assert not ledger.record(
        candidate="unproven",
        generated_files=files,
        proof_ids=[],
        validation_errors=[],
    )
    assert ledger.record(
        candidate="first",
        generated_files=files,
        proof_ids=["R1"],
        validation_errors=[],
    )
    assert not ledger.record(
        candidate="regression",
        generated_files=files,
        proof_ids=["R1", "R2"],
        validation_errors=["new failure"],
    )
    assert ledger.record(
        candidate="stronger",
        generated_files=files,
        proof_ids=["R1", "R2"],
        validation_errors=[],
    )
    files[0] = ("task.py", "", "broken")

    assert ledger.best is not None
    assert ledger.best.candidate == "stronger"
    assert ledger.best.generated_files[0][2].endswith("return 1\n")


def test_executable_state_requires_current_source_hash() -> None:
    rows = [{"requirement_id": "R1"}, {"requirement_id": "R2"}]
    hashes = {"R1": "current-one", "R2": "current-two"}
    with patch(
        "tech_connector.services.project_edit_workflow_part_06."
        "_expanded_ephemeral_behavior_rows",
        return_value=rows,
    ), patch(
        "tech_connector.services.project_edit_workflow_part_07."
        "_requirement_source_hash",
        side_effect=lambda requirement_id, **_kwargs: hashes[requirement_id],
    ):
        required, proven, missing = executable_requirement_proof_state(
            implementation_plan={},
            generated_files=[],
            executable_proof_cache={"R1": "current-one", "R2": "stale"},
        )

    assert required == {"R1", "R2"}
    assert proven == {"R1"}
    assert missing == {"R2"}


def test_failed_later_stage_rolls_back_to_verified_candidate() -> None:
    ledger = VerifiedCandidateLedger()
    ledger.record(
        candidate="verified",
        generated_files=[("task.py", "", "verified")],
        proof_ids=["R1"],
        validation_errors=[],
        preview=None,
    )
    result = ProjectEditWorkflowResult(
        ok=False,
        status="symbol_repair_stalled",
        candidate="later-regression",
        errors=["repair failed"],
    )

    restored = rollback_result_to_best_verified(result, ledger)

    assert restored.candidate == "verified"
    assert "Rolled back to the strongest executable-evidence candidate" in " ".join(
        restored.errors
    )


def test_semantic_reviewer_protocol_failure_is_advisory() -> None:
    assert _semantic_review_protocol_is_advisory(["invalid JSON"])
    assert not _semantic_review_protocol_is_advisory([])


def test_first_pass_defers_proof_to_frozen_candidate_evaluator() -> None:
    assert executable_proof_is_required_for_completion({})
    assert not executable_proof_is_required_for_completion(
        {"project_edit_first_pass": True}
    )
