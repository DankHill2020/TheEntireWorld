"""Fail-closed collection and qualification for real animation/FX review sessions."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from statistics import mean
from typing import Any, Mapping
from uuid import uuid4


SCHEMA = "tech_connector.animation_fx_human_evaluation.v1"
RATING_FIELDS = (
    "animation_naturalness", "contact_quality", "control_responsiveness",
    "fx_clarity", "visual_appeal", "runtime_smoothness",
)


def create_animation_fx_review_session(
    root: str | Path, *, participant_id: str, build_id: str,
    scenario: str, reviewer_id: str = "",
) -> dict[str, Any]:
    """Create an empty human session; no result is pre-filled or inferred."""
    from .manifest_readback import publish_collection, reserved_session_id

    participant = str(participant_id).strip()
    if not participant:
        raise ValueError("A participant ID is required for a human review session.")
    if not str(build_id).strip() or not str(scenario).strip():
        raise ValueError("Human review sessions require a build ID and scenario.")
    session = {
        "schema": SCHEMA, "session_id": reserved_session_id(f"afx_{uuid4().hex}"),
        "status": "awaiting_human_review", "participant_id": participant,
        "reviewer_id": str(reviewer_id).strip(), "build_id": str(build_id).strip(),
        "scenario": str(scenario).strip(), "created_at": _now(),
        "completed_at": "", "participant_attestation": False,
        "duration_seconds": 0.0, "ratings": {}, "critical_issues": [], "notes": "",
    }
    path = _sessions(root) / f"{session['session_id']}.json"
    publish_collection(path, session, _write)
    return {**session, "path": str(path)}


def complete_animation_fx_review_session(
    path: str | Path, *, ratings: Mapping[str, Any], duration_seconds: float,
    participant_attestation: bool, critical_issues: list[str] | tuple[str, ...] = (),
    notes: str = "",
) -> dict[str, Any]:
    """Record ratings supplied by a person; reject incomplete or implausibly short runs."""
    target = Path(path).expanduser().resolve()
    session = json.loads(target.read_text(encoding="utf-8"))
    if session.get("schema") != SCHEMA or session.get("status") != "awaiting_human_review":
        raise ValueError("This is not an open animation/FX human review session.")
    if participant_attestation is not True:
        raise ValueError("The participant must attest that they personally completed the session.")
    duration = float(duration_seconds)
    if duration < 180.0:
        raise ValueError("A qualifying animation/FX review must last at least three minutes.")
    normalized = {}
    for field in RATING_FIELDS:
        value = float(ratings.get(field, 0.0))
        if value < 1.0 or value > 5.0:
            raise ValueError(f"{field} must be rated from 1 to 5.")
        normalized[field] = value
    session.update({
        "status": "completed", "completed_at": _now(),
        "participant_attestation": True, "duration_seconds": duration,
        "ratings": normalized,
        "critical_issues": [str(value).strip() for value in critical_issues if str(value).strip()],
        "notes": str(notes),
    })
    _write(target, session)
    return {**session, "path": str(target)}


def evaluate_animation_fx_human_reviews(
    root: str | Path, *, minimum_sessions: int = 25,
    minimum_mean_rating: float = 4.0,
) -> dict[str, Any]:
    """Qualify only unique, attested, completed human sessions; never generate evidence."""
    sessions = []
    for path in sorted(_sessions(root).glob("afx_*.json")):
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if (
            row.get("schema") == SCHEMA and row.get("status") == "completed"
            and row.get("participant_attestation") is True
            and float(row.get("duration_seconds", 0.0)) >= 180.0
        ):
            sessions.append(row)
    unique = {}
    for row in sessions:
        unique.setdefault(str(row.get("participant_id") or ""), row)
    accepted = list(unique.values())
    field_means = {
        field: mean(float(row["ratings"][field]) for row in accepted)
        for field in RATING_FIELDS
    } if accepted else {field: 0.0 for field in RATING_FIELDS}
    critical = sum(len(row.get("critical_issues") or ()) for row in accepted)
    failures = []
    if len(accepted) < int(minimum_sessions):
        failures.append(f"{int(minimum_sessions) - len(accepted)} additional unique human sessions are required.")
    for field, value in field_means.items():
        if value < float(minimum_mean_rating):
            failures.append(f"{field} mean {value:.2f} is below {float(minimum_mean_rating):.2f}.")
    if critical:
        failures.append(f"{critical} critical issue(s) remain open.")
    receipt = {
        "schema": SCHEMA, "status": "qualified" if not failures else "incomplete",
        "qualified": not failures, "minimum_sessions": int(minimum_sessions),
        "accepted_unique_sessions": len(accepted), "completed_session_files": len(sessions),
        "rating_means": field_means, "critical_issue_count": critical,
        "failures": failures, "evaluated_at": _now(),
        "claim": "human animation and FX quality" if not failures else "no human quality parity claim",
    }
    output = Path(root).expanduser().resolve() / "animation_fx_human_qualification.json"
    _write(output, receipt)
    return {**receipt, "path": str(output)}


def _sessions(root: str | Path) -> Path:
    path = Path(root).expanduser().resolve() / "sessions"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _write(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(dict(payload), indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


__all__ = [
    "SCHEMA", "RATING_FIELDS", "create_animation_fx_review_session",
    "complete_animation_fx_review_session", "evaluate_animation_fx_human_reviews",
]
