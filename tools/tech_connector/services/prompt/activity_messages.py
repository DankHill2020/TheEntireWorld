"""Turn observable activity into messages and keep internal events in the debug view."""

from __future__ import annotations

import json
import re
from typing import Any


_INTERNAL_EVENT_KINDS = frozenset({
    "route", "route_candidate", "tool", "intent", "request_goal_graph", "request_goal",
})

_GENERIC_RUNTIME_MESSAGES = {
    "accepted. routing and preparing context",
    "accepted request - routing",
    "routing request",
    "routing request normally",
    "running deterministic engine request",
    "searching project facts",
    "searching project index",
    "project index ready",
    "answer ready",
    "dispatching via projectsearchhandler",
    "understanding request",
}


def narrate_progress_message(
    message: str,
    narration: dict[str, Any] | None = None,
) -> str:
    """Translate a plumbing-oriented runtime message into an outcome-oriented one."""
    raw = re.sub(r"\s+", " ", str(message or "")).strip()
    if not raw:
        return ""
    lower = raw.casefold()
    if raw.startswith("Plan · "):
        return raw
    if raw.startswith("TASK_EVENT:"):
        try:
            event = json.loads(raw.partition(":")[2])
        except Exception:
            return ""
        event_type = str(event.get("type") or "")
        if event_type == "decomposition_completed":
            return (
                f"Mapped {event.get('clause_count', 0)} source clauses into "
                f"{event.get('requirement_count', 0)} focused requirement chains."
            )
        if event_type == "task_sequence_created":
            return (
                f"Built {event.get('task_count', 0)} dependency-ordered tasks with "
                "pause and resume checkpoints."
            )
        if event_type == "verification_batch_started":
            return (
                f"Checking clauses {event.get('first_clause', 0)}-"
                f"{event.get('last_clause', 0)} of {event.get('clause_count', 0)} "
                f"against their task sequences."
            )
        if event_type == "verification_batch_finished":
            failures = list(event.get("failed_clause_ids") or [])
            elapsed = float(event.get("elapsed_ms") or 0.0) / 1000.0
            return (
                f"Task check {event.get('batch_number', 0)}/"
                f"{event.get('batch_total', 0)} finished in {elapsed:.2f}s; "
                + (
                    "all clauses matched."
                    if not failures
                    else "repair needed for " + ", ".join(str(value) for value in failures) + "."
                )
            )
        if event_type == "task_verification_finished":
            return (
                "Every focused task still matches the original request."
                if event.get("verified")
                else "One or more focused tasks need repair before approval."
            )
        return ""

    # Never surface dataclass reprs or debug plumbing as normal progress.
    if "activityevent(" in lower:
        return ""
    if lower.startswith("dispatching via ") or lower.startswith("routing through "):
        return ""
    if lower.startswith("route selected:"):
        return ""

    data = dict(narration or {})
    steps = list(data.get("steps") or [])

    if "context changed:" in lower:
        return raw
    if "accepted" in lower or lower in {"routing request", "understanding request"}:
        return _message_for_phase(data, "understanding") or "Understanding the outcome you need..."
    if "searching project facts" in lower or "searching project index" in lower:
        return _message_for_phase(data, "searching") or "Gathering the evidence needed to answer the request..."
    if "project evidence gathered" in lower or "index answer ready" in lower:
        return _message_for_phase(data, "comparing") or "Comparing the strongest candidate evidence..."
    if "edit prompt ready" in lower:
        return raw
    if "answer ready" in lower or lower.endswith(" ready"):
        return _message_for_phase(data, "reporting") or "Preparing the evidence-backed answer..."
    if "validat" in lower or "compile" in lower or "test" in lower:
        return _message_for_phase(data, "validating") or raw
    if "planning" in lower:
        return _message_for_phase(data, "planning") or raw
    if "preparing prompt" in lower or "applying source policy" in lower:
        return _message_for_phase(data, "understanding") or "Attaching the context needed to interpret the request accurately..."

    # Preserve already-specific user-facing messages.
    if len(raw.split()) >= 6 and not any(
        token in lower
        for token in (
            "engine request",
            "handler selected",
            "projectsearchhandler",
            "route_candidate",
        )
    ):
        return raw

    if lower in _GENERIC_RUNTIME_MESSAGES:
        return _current_step_message(data)
    return raw


def narrate_activity_event(
    event: Any,
    narration: dict[str, Any] | None = None,
) -> dict[str, Any]:
    kind = str(getattr(event, "kind", "") or "").strip().lower()
    title = str(getattr(event, "title", "") or "").strip()
    detail = str(getattr(event, "detail", "") or "").strip()
    status = str(getattr(event, "status", "") or "").strip()

    internal = kind in _INTERNAL_EVENT_KINDS
    phase = {
        "intent": "understanding",
        "route_candidate": "understanding",
        "route": "planning",
        "request_goal_graph": "planning",
        "request_goal": "planning",
        "tool": "searching",
        "visible_progress": "searching",
        "result": "comparing",
        "validation": "validating",
        "report": "reporting",
    }.get(kind, "")

    message = _message_for_phase(dict(narration or {}), phase)
    if not message:
        message = narrate_progress_message(detail or title, narration)

    return {
        "kind": kind,
        "phase": phase,
        "message": message,
        "internal": internal,
        "status": status,
        "debug_text": _debug_event_text(event),
    }


def should_show_debug_event(event: Any, *, developer_mode: bool = False) -> bool:
    if developer_mode:
        return True
    kind = str(getattr(event, "kind", "") or "").strip().lower()
    return kind not in _INTERNAL_EVENT_KINDS


def _message_for_phase(data: dict[str, Any], phase: str) -> str:
    if not phase:
        return ""
    steps = list(data.get("steps") or [])
    match = next((row for row in steps if str(row.get("phase") or "") == phase), None)
    if not match:
        return ""
    objective = str(match.get("objective") or match.get("title") or "").strip()
    why = str(match.get("why") or "").strip()
    if phase == "understanding":
        prefix = "Understanding: "
    elif phase == "planning":
        prefix = "Planning: "
    elif phase == "searching":
        prefix = "Searching: "
    elif phase == "comparing":
        prefix = "Comparing: "
    elif phase == "validating":
        prefix = "Validating: "
    elif phase == "executing":
        prefix = "Executing: "
    else:
        prefix = "Answering: "
    message = prefix + objective.rstrip(".") + "."
    if why and len(message) + len(why) < 190:
        message += " " + why.rstrip(".") + "."
    return message


def _current_step_message(data: dict[str, Any]) -> str:
    current_id = str(data.get("current_step_id") or "")
    steps = list(data.get("steps") or [])
    row = next((item for item in steps if str(item.get("step_id") or "") == current_id), None)
    if not row and steps:
        row = steps[0]
    if not row:
        return "Understanding the requested outcome..."
    return _message_for_phase(data, str(row.get("phase") or "")) or str(
        row.get("objective") or row.get("title") or ""
    )


def _debug_event_text(event: Any) -> str:
    try:
        return event.markdown() if hasattr(event, "markdown") else str(event)
    except Exception:
        return str(event)
