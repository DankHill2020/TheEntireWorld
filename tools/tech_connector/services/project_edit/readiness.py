"""Verify completion evidence and produce the project edit readiness report."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from tech_connector.services.project_edit.models import ProjectEditApplyResult


@dataclass
class ProjectEditWorkflowResult:
    """Result of a complete shared project-edit workflow."""

    ok: bool
    status: str
    candidate: str = ""
    preview: ProjectEditApplyResult | None = None
    errors: list[str] = field(default_factory=list)
    timings: list[dict[str, Any]] = field(default_factory=list)
    implementation_plan: dict[str, Any] = field(default_factory=dict)
    approval_id: str = ""
    project_root: str = ""
    evidence_errors: list[str] = field(default_factory=list)

    def _evidence(self):
        from tech_connector.services.project_edit_truth_service import EditEvidence, verify_result

        if self.ok is not True or self.errors or self.status not in {"ok", "preview_ok"}:
            return EditEvidence(errors=list(self.evidence_errors))
        return verify_result(self.preview, project_root=self.project_root,
                             plan=self.implementation_plan, applied=self.status == "ok")

    def enforce_completion(self, project_root: str) -> ProjectEditWorkflowResult:
        """Block unsubstantiated success at the API boundary, including non-UI callers."""
        self.project_root = str(project_root)
        if self.ok and self.status in {"ok", "preview_ok"}:
            self.evidence_errors = self._evidence().errors
            if self.ok is not True or self.errors or self.evidence_errors:
                self.ok = False
                self.status = "verification_incomplete"
                self.errors.extend(e for e in self.evidence_errors if e not in self.errors)
        return self

    def readiness_snapshot(self) -> dict[str, Any]:
        """Return the canonical reasoning-runtime production-readiness record."""

        import hashlib

        from reasoning_runtime import (
            ProductionReadiness,
            ReadinessRequirement,
            RepairRecord,
            ValidationFinding,
        )

        proof = self._evidence()
        issues = list(dict.fromkeys([*self.errors, *proof.errors]))
        ready = bool(
            self.ok is True
            and self.status in {"ok", "preview_ok"}
            and not issues
        )
        requirements_by_id: dict[str, dict[str, Any]] = {}
        for source in ("requirements", "requirement_ledger", "behavior_contracts"):
            for item in self.implementation_plan.get(source) or []:
                if not isinstance(item, dict):
                    continue
                key = str(item.get("requirement_id") or item.get("id") or "")
                if key:
                    requirements_by_id.setdefault(key, {
                        "text": str(item.get("text") or item.get("requirement") or ""),
                        "owners": [],
                    })
        chunk_owner_by_id: dict[str, str] = {}
        for chunk in self.implementation_plan.get("chunks") or []:
            if not isinstance(chunk, dict):
                continue
            chunk_id = str(chunk.get("chunk_id") or "")
            owner = str(chunk.get("owner") or "")
            if chunk_id:
                chunk_owner_by_id[chunk_id] = owner
            for requirement in chunk.get("requirements") or []:
                if not isinstance(requirement, dict):
                    continue
                requirement_id = str(requirement.get("id") or requirement.get("requirement_id") or "")
                if not requirement_id:
                    continue
                row = requirements_by_id.setdefault(
                    requirement_id,
                    {
                        "text": str(requirement.get("text") or ""),
                        "owners": [],
                    },
                )
                if not row["text"]:
                    row["text"] = str(requirement.get("text") or requirement.get("requirement") or "")
                if owner and owner not in row["owners"]:
                    row["owners"].append(owner)
        for coverage in self.implementation_plan.get(
            "requirement_coverage"
        ) or []:
            if not isinstance(coverage, dict):
                continue
            requirement_id = str(coverage.get("requirement_id") or "")
            if not requirement_id:
                continue
            row = requirements_by_id.setdefault(requirement_id, {"text": "", "owners": []})
            for chunk_id in coverage.get("owners") or []:
                owner = chunk_owner_by_id.get(str(chunk_id), str(chunk_id))
                if owner and owner not in row["owners"]:
                    row["owners"].append(owner)

        error_text = "\n".join(str(error) for error in issues)
        requirement_rows: list[ReadinessRequirement] = []
        for requirement_id, row in requirements_by_id.items():
            owners = tuple(str(owner) for owner in row["owners"])
            if self.status == "plan_approval_required":
                requirement_status = "pending_approval"
                evidence = ()
            elif any(owner and owner in error_text for owner in owners):
                requirement_status = "failed"
                evidence = tuple(
                    str(error)
                    for error in issues
                    if any(owner and owner in str(error) for owner in owners)
                )
            elif ready and requirement_id in proof.requirement_tests:
                requirement_status = "verified"
                evidence = tuple(proof.requirement_tests[requirement_id])
            else:
                requirement_status = "unverified"
                evidence = ()
            requirement_rows.append(
                ReadinessRequirement(
                    requirement_id=requirement_id,
                    text=str(row["text"]),
                    owners=owners,
                    status=requirement_status,
                    evidence=evidence,
                )
            )

        validation_rows: list[ValidationFinding] = []
        for error in issues:
            message = str(error)
            owner_match = re.search(
                r"\.py:([A-Za-z_][A-Za-z0-9_.]*):",
                message,
            )
            path_match = re.match(r"^(.+?\.py):", message)
            validation_rows.append(
                ValidationFinding(
                    category=(
                        "evidence" if error in proof.errors else
                        "runtime"
                        if "Traceback" in message
                        or "generated-patch validation failed" in message
                        else "quality"
                    ),
                    message=message,
                    owner=owner_match.group(1) if owner_match else "",
                    path=path_match.group(1) if path_match else "",
                    fingerprint=hashlib.sha256(
                        message.encode("utf-8")
                    ).hexdigest()[:12],
                )
            )

        repair_rows: list[RepairRecord] = []
        for timing in self.timings:
            label = str(timing.get("label") or timing.get("stage") or "")
            if not re.search(
                r"\b(?:repair|diagnos|owner resolution)\b",
                label,
                flags=re.IGNORECASE,
            ):
                continue
            repair_rows.append(
                RepairRecord(
                    owner=str(timing.get("owner") or ""),
                    strategy=label,
                    model=str(timing.get("model") or ""),
                    failure_fingerprint=str(
                        timing.get("failure_fingerprint")
                        or timing.get("failure")
                        or ""
                    ),
                    status=str(timing.get("status") or "completed"),
                    changed=bool(timing.get("changed")),
                    detail=str(timing.get("reason") or ""),
                )
            )

        inspection = getattr(self.preview, "status", "") == "no_changes_needed"
        summary = (
            (
                "Existing source checked. No changes were needed."
                if inspection else
                "Preview checked and ready for review. No files were written."
                if self.status == "preview_ok"
                else "The saved files match the checked changes."
            )
            if ready
            else (
                "Awaiting approval of the exact implementation plan."
                if self.status == "plan_approval_required"
                else (
                    f"Verification incomplete. {len(issues)} unresolved validation issue(s)."
                    if issues else "Verification incomplete."
                )
            )
        )
        # "ready" keeps its API meaning: the artifact can be reviewed.
        # Passing unrelated tests is never proof of the requested behavior.
        behavior_ids = {str(row.get("requirement_id") or "")
                        for row in self.implementation_plan.get("behavior_contracts") or []
                        if isinstance(row, dict)}
        verified_ids = {row.requirement_id for row in requirement_rows if row.status == "verified"}
        return ProductionReadiness(
            ready=ready,
            status=("verification_incomplete" if not ready and self.status in {"ok", "preview_ok"}
                    else self.status),
            summary=summary,
            requirements=requirement_rows,
            validation=validation_rows,
            repairs=repair_rows,
            timings=list(self.timings),
            artifacts=proof.artifacts if ready else [],
            metadata={
                "approval_id": self.approval_id,
                "candidate_available": bool(self.candidate),
                "artifact_ready": ready,
                "behavior_verified": bool(ready and behavior_ids and behavior_ids <= verified_ids),
                "requirements_verified": bool(ready and requirement_rows
                                              and len(verified_ids) == len(requirement_rows)),
                "evidence_errors": proof.errors,
                "verification_scope": ("inspection" if inspection else "applied"
                                       if self.status == "ok" else "preview") if ready else "unverified",
                "verified_declarations": proof.declarations if ready else [],
                "test_counts": proof.tests if ready else {},
            },
        ).to_dict()
