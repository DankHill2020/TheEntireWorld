"""Concise, evidence-led progress updates built only from observable events."""

from __future__ import annotations

import json
from pathlib import PurePosixPath, PureWindowsPath
import re


_NOISE = (
    "inference telemetry:",
    "receiving model/tool output",
    "waiting for model response",
    "subprocess pipe active",
)
_INTERNAL_DETAIL_MARKERS = (
    "approved-plan validation blocked",
    "approved ordered behavior plan",
    "callable repair model",
    "chunk ownership",
    "compiled executable behavior proofs",
    "declaration ids",
    "deterministic repair transaction",
    "normalized top-level symbols",
    "ownership-enforced top-level symbols",
    "plan data-flow contracts",
    "parser findings",
    "retained original",
)

def compact_observed_message(message: str) -> str:
    """Keep concrete check failures while hiding serialized validation plumbing."""
    raw = str(message or "").strip()
    if raw.startswith("Disposable proof rejected:") and "{" in raw:
        try:
            payload, _ = json.JSONDecoder().raw_decode(raw[raw.index("{"):])
        except (ValueError, TypeError):
            payload = {}
        failures = payload.get("errors") if isinstance(payload, dict) else None
        if isinstance(failures, list):
            rows = []
            for item in failures[:2]:
                if not isinstance(item, dict):
                    continue
                label = str(item.get("test") or "check").split(" (", 1)[0]
                reason = re.sub(r"\s+", " ", str(item.get("message") or "")).strip()
                if reason:
                    rows.append(label + ": " + reason[:250])
            if rows:
                return (
                    "Test preparation failed: "
                    + "; ".join(rows)
                    + (
                        ". Candidate code has not run for this check yet."
                        if "before production" in raw
                        else ""
                    )
                )
    return re.sub(r"\s+", " ", raw)[:1000]

def record_work_observation(state: dict, message: str, now: float) -> None:
    """Retain a bounded history of actual findings and work milestones."""
    text = compact_observed_message(message)
    lower = text.casefold()
    if not text or any(lower.startswith(prefix) for prefix in _NOISE):
        return
    if text.startswith("TASK_EVENT:") or any(marker in lower for marker in _INTERNAL_DETAIL_MARKERS):
        return
    text = text[:1000]
    fact = bool(
        re.search(
            r"\b(?:retained|rejected|failed|resolved|verified|passed|blocked|skipped|excluded|found|discovered|inspected|located|identified|answered|compiled|saved|exported|imported|baked|succeeded)\b",
            lower,
        )
    )
    fact = fact or lower.startswith(("accepted isolated", "accepted behavior", "validation complete"))
    rows = state.setdefault("work_observations", [])
    if rows and rows[-1]["detail"] == text:
        return
    rows.append({"detail": text, "at": float(now), "fact": fact})
    while len(rows) > 6:
        remove = next((index for index, row in enumerate(rows[:-1]) if not row.get("fact")), 0)
        rows.pop(remove)

def evidence_signature(state: dict) -> str:
    """Identify the newest observed finding, preserving numeric check counts."""
    facts = [row["detail"] for row in state.get("work_observations", []) if row.get("fact")]
    return "\n".join(facts[-2:])


def should_publish_progress(
    state: dict,
    now: float,
    *,
    stage_key: str,
    finding_signature: str,
    minimum_interval: float = 20.0,
    evidence_interval: float = 8.0,
    heartbeat_interval: float = 45.0,
) -> tuple[bool, str]:
    """Publish real changes promptly and never leave an active task silent."""

    last_update = float(state.get("last_chat_update_at") or state.get("started_at") or now)
    elapsed = max(0.0, now - last_update)
    new_finding = bool(
        finding_signature
        and finding_signature != state.get("published_finding_signature")
    )
    stage_changed = bool(stage_key and stage_key != state.get("last_human_stage"))
    if new_finding and elapsed >= evidence_interval:
        return True, "evidence"
    if stage_changed and elapsed >= minimum_interval:
        return True, "stage"
    if elapsed >= heartbeat_interval:
        return True, "heartbeat"
    return False, ""


def is_chat_worthy_milestone(message: str) -> bool:
    """Reserve immediate chat updates for outcomes, blockers, and user decisions."""

    text = compact_observed_message(message)
    lower = text.casefold()
    if not text or any(marker in lower for marker in _INTERNAL_DETAIL_MARKERS):
        return False
    if text.startswith("Plan · "):
        return True
    return any(
        marker in lower
        for marker in (
            "applied",
            "could not",
            "failed",
            "found ",
            "needs input",
            "ready for review",
            "requires approval",
            "saved",
            "validation found",
            "waiting for approval",
        )
    )


def render_milestone(message: str) -> str:
    """Render one direct milestone without log labels or implementation jargon."""

    return _sentence(compact_observed_message(message))


def render_work_context(
    state: dict,
    now: float,
    *,
    current: str = "",
    model: str = "",
    provider: str = "",
    target: str = "",
    details: bool = False,
    update_reason: str = "",
) -> str:
    """Render one natural update: evidence first, current action second."""

    del model, provider, details  # Diagnostic metadata belongs in the status/diagnostic surfaces.
    activity = humanize_progress_activity(
        current or state.get("last_message") or "Preparing the request"
    )
    facts = [row["detail"] for row in state.get("work_observations", []) if row.get("fact")]
    newest_fact = facts[-1] if facts else ""
    lines: list[str] = []
    if newest_fact and _normalized_sentence(newest_fact) != _normalized_sentence(activity):
        lines.append(_sentence(newest_fact))
    lines.append(_active_sentence(activity))

    raw = str(state.get("last_raw_message") or "")
    if raw.casefold().startswith("next:"):
        lines.append(_sentence(raw[5:].strip()))
    if target:
        normalized = str(target).replace("\\", "/")
        if (
            PureWindowsPath(target).is_absolute()
            or PurePosixPath(target).is_absolute()
        ) and not any(character in normalized for character in "<>\n\r"):
            label = normalized.rsplit("/", 1)[-1].replace("[", "\\[").replace("]", "\\]")
            lines.append(f"Current target: [{label}](<{normalized}>).")
    if update_reason == "heartbeat" and not newest_fact:
        lines.append("The task is still active; no action is needed from you right now.")
    return " ".join(line for line in lines if line)


def humanize_progress_activity(message: str) -> str:
    """Collapse planner/repair implementation details into user-relevant work."""

    text = compact_observed_message(message)
    lower = text.casefold()
    if any(
        marker in lower
        for marker in (
            "callable repair model",
            "deterministic repair transaction",
            "retained original",
            "validation blocked",
        )
    ):
        return "Repairing the generated change against the validation findings"
    if any(
        marker in lower
        for marker in (
            "approved ordered behavior plan",
            "chunk ownership",
            "compiled executable behavior proofs",
            "normalized top-level symbols",
            "ownership-enforced top-level symbols",
            "plan data-flow contracts",
            "parser findings",
        )
    ):
        return "Checking the requested behavior against the selected code"
    if "ollama call exceeded" in lower or "wall-clock ceiling" in lower:
        return "Recovering from a local-model timeout with a bounded fallback"
    return text


def _sentence(value: str) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if not text:
        return ""
    text = text[0].upper() + text[1:]
    return text if text.endswith((".", "!", "?")) else text + "."


def _active_sentence(value: str) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip().rstrip(".")
    text = re.sub(r"^(working:|still working:?|accepted request[- :]*|preparing[- :]*)", "", text, flags=re.I).strip(" .")
    if not text:
        return "I’m resolving the request against the active project context."
    if re.match(r"^(checking|comparing|gathering|preparing|building|running|validating|repairing|loading|reading|searching|applying|reviewing|waiting|receiving)\b", text, flags=re.I):
        return _sentence("I’m " + text[0].lower() + text[1:])
    return _sentence(text)


def _normalized_sentence(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()


__all__ = [
    "compact_observed_message",
    "evidence_signature",
    "humanize_progress_activity",
    "is_chat_worthy_milestone",
    "record_work_observation",
    "render_milestone",
    "render_work_context",
    "should_publish_progress",
]
