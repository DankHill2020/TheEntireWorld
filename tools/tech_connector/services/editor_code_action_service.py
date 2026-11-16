"""Deterministic routing from narrow chat requests to existing editor actions."""

from __future__ import annotations

import re


_CURRENT_TARGET = re.compile(
    r"\b(?:this|the|my|current|active|open)\s+(?:python\s+|c\+\+\s+)?"
    r"(?:file|script|code|buffer|selection|highlighted\s+code|function|imports?)\b|"
    r"\b(?:here|highlighted|selected)\b",
    re.IGNORECASE,
)


def resolve_existing_editor_action(prompt: str, *, has_selection: bool = False) -> str:
    """Return a safe existing editor action for an unambiguous narrow request."""

    text = " ".join(str(prompt or "").split())
    if not text or (not _CURRENT_TARGET.search(text) and not has_selection):
        return ""
    lower = text.casefold()
    if re.search(r"\b(?:analy[sz]e|lint|check)\b", lower) and re.search(
        r"\b(?:syntax|diagnostics?|problems?|quality|errors?|warnings?|file|script|code)\b",
        lower,
    ):
        return "analyze"
    if re.search(r"\b(?:reformat|format)\b", lower) and not re.search(
        r"\b(?:explain|show|tell|how|example|guide)\b", lower,
    ):
        return "reformat"
    if re.search(r"\b(?:fix|repair|clean\s+up)\b", lower) and re.search(
        r"\b(?:lint|quality|diagnostics?|problems?|issues?|warnings?|imports?|formatting)\b",
        lower,
    ):
        return "fix_quality"
    if re.search(r"\bclean\s+up\b", lower) and re.search(
        r"\b(?:file|script|code|buffer)\b",
        lower,
    ):
        return "fix_quality"
    if re.search(r"\b(?:comment\s+out|uncomment|toggle\s+comments?)\b", lower):
        return "comment"
    return ""


__all__ = ["resolve_existing_editor_action"]
