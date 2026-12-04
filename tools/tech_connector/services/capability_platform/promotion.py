from __future__ import annotations

"""Fail-closed candidate validation and promotion ledger."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
from typing import Any, Mapping

from .registry import CanonicalCapabilityRegistry
from .spec import CapabilitySpec


@dataclass
class PromotionRecord:
    candidate_id: str
    state: str
    spec: dict[str, Any]
    original_request: dict[str, Any]
    validation_receipt: dict[str, Any] | None = None
    approval_token: str = ""
    updated_at: str = ""


class CapabilityPromotionLedger:
    VALID_STATES = {"discovered", "staged", "validated", "approved", "promoted", "revoked"}

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def stage(self, spec: CapabilitySpec, original_request: Mapping[str, Any]) -> PromotionRecord:
        record = PromotionRecord(
            candidate_id=spec.digest, state="staged", spec=spec.to_dict(),
            original_request=dict(original_request), updated_at=self._now(),
        )
        self._put(record)
        return record

    def record_validation(self, candidate_id: str, receipt: Mapping[str, Any]) -> PromotionRecord:
        record = self.get(candidate_id)
        if not bool(receipt.get("ok")):
            raise ValueError("A candidate cannot be validated with a failing receipt.")
        record.state = "validated"
        record.validation_receipt = dict(receipt)
        record.approval_token = secrets.token_urlsafe(24)
        record.updated_at = self._now()
        self._put(record)
        return record

    def approve_and_promote(
        self, candidate_id: str, approval_token: str, registry: CanonicalCapabilityRegistry
    ) -> PromotionRecord:
        record = self.get(candidate_id)
        if record.state != "validated" or not secrets.compare_digest(record.approval_token, approval_token):
            raise PermissionError("Promotion requires the current explicit approval token.")
        registry.upsert(CapabilitySpec.from_dict(record.spec))
        record.state = "promoted"
        record.approval_token = ""
        record.updated_at = self._now()
        self._put(record)
        return record

    def revoke(self, candidate_id: str) -> PromotionRecord:
        record = self.get(candidate_id)
        record.state = "revoked"
        record.updated_at = self._now()
        self._put(record)
        return record

    def resumable_request(self, candidate_id: str) -> dict[str, Any]:
        record = self.get(candidate_id)
        if record.state != "promoted":
            raise RuntimeError("The original request can resume only after promotion.")
        return dict(record.original_request)

    def get(self, candidate_id: str) -> PromotionRecord:
        raw = self._load().get(candidate_id)
        if raw is None:
            raise KeyError(candidate_id)
        return PromotionRecord(**raw)

    def _put(self, record: PromotionRecord) -> None:
        payload = self._load()
        payload[record.candidate_id] = asdict(record)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(temporary, self.path)

    def _load(self) -> dict[str, dict[str, Any]]:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()
