"""Verified candidate retention for the project-edit workflow."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any, Iterable


GeneratedFile = tuple[str, str, str]


@dataclass(frozen=True)
class VerifiedCandidateSnapshot:
    """Immutable evidence-bearing candidate retained across repair stages."""

    candidate: str
    generated_files: tuple[GeneratedFile, ...]
    proof_ids: frozenset[str]
    validation_errors: tuple[str, ...]
    preview: Any = None

    @property
    def rank(self) -> tuple[int, int, int]:
        """Rank deterministic cleanliness before proof breadth and error count."""

        return (
            int(not self.validation_errors),
            len(self.proof_ids),
            -len(self.validation_errors),
        )


class VerifiedCandidateLedger:
    """Keep the strongest candidate backed by executable contract evidence."""

    def __init__(self) -> None:
        self._best: VerifiedCandidateSnapshot | None = None

    @property
    def best(self) -> VerifiedCandidateSnapshot | None:
        """Return the strongest retained snapshot, if one exists."""

        return self._best

    def record(
        self,
        *,
        candidate: str,
        generated_files: Iterable[GeneratedFile],
        proof_ids: Iterable[str],
        validation_errors: Iterable[str],
        preview: Any = None,
    ) -> bool:
        """Retain an evidence-bearing candidate only when it improves the ledger."""

        normalized_proofs = frozenset(str(value) for value in proof_ids if str(value))
        if not candidate or not normalized_proofs:
            return False
        snapshot = VerifiedCandidateSnapshot(
            candidate=str(candidate),
            generated_files=tuple(tuple(row) for row in generated_files),
            proof_ids=normalized_proofs,
            validation_errors=tuple(str(error) for error in validation_errors),
            preview=copy.deepcopy(preview),
        )
        if self._best is not None and snapshot.rank <= self._best.rank:
            return False
        self._best = snapshot
        return True


def executable_requirement_proof_state(
    *,
    implementation_plan: dict[str, Any],
    generated_files: list[GeneratedFile],
    executable_proof_cache: dict[str, str],
) -> tuple[set[str], set[str], set[str]]:
    """Return required, currently proven, and missing executable requirements."""

    from tech_connector.services.project_edit_workflow_part_06 import (
        _expanded_ephemeral_behavior_rows,
    )
    from tech_connector.services.project_edit_workflow_part_07 import (
        _requirement_source_hash,
    )

    required = {
        str(row.get("requirement_id") or "")
        for row in _expanded_ephemeral_behavior_rows(
            implementation_plan,
            generated_files=generated_files,
        )
        if str(row.get("requirement_id") or "")
    }
    proven = {
        requirement_id
        for requirement_id in required
        if executable_proof_cache.get(requirement_id)
        == _requirement_source_hash(
            requirement_id,
            implementation_plan=implementation_plan,
            generated_files=generated_files,
        )
    }
    return required, proven, required - proven


def executable_proof_is_required_for_completion(
    settings: dict[str, Any] | None,
) -> bool:
    """Require proof in production lanes, while preserving raw first-pass measurement.

    The first-pass lane deliberately permits one implementation call and only
    deterministic validation. Its hidden evaluator supplies the independent
    executable verdict after the candidate is frozen; requiring an in-workflow
    model-authored harness would change the quantity that lane measures.
    """

    return not bool((settings or {}).get("project_edit_first_pass", False))


def rollback_result_to_best_verified(result: Any, ledger: Any) -> Any:
    """Return a failed result with its strongest verified source restored."""

    from dataclasses import replace

    best = getattr(ledger, "best", None)
    if bool(getattr(result, "ok", False)) or best is None:
        return result
    if str(getattr(result, "candidate", "")) == best.candidate:
        return result
    errors = list(getattr(result, "errors", []) or [])
    errors.append(
        "Rolled back to the strongest executable-evidence candidate after a "
        "later stage failed."
    )
    return replace(
        result,
        candidate=best.candidate,
        preview=best.preview,
        errors=list(dict.fromkeys(errors)),
    )


__all__ = [
    "VerifiedCandidateLedger",
    "VerifiedCandidateSnapshot",
    "executable_proof_is_required_for_completion",
    "executable_requirement_proof_state",
    "rollback_result_to_best_verified",
]
