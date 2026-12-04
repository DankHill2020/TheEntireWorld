"""Shared precedence rules for resolving context-sensitive prompt references."""

from __future__ import annotations

import re
from typing import Any, Callable


_CONTEXT_REFERENCE_RE = re.compile(
    r"\b(?:this|these|here|current|active|open|selected|highlighted|visible|"
    r"user[- ]defined|what\s+i\s+have\s+open)\b|"
    r"\b(?:hik[_\s-]*ui|editor|scene|viewport|outliner|content\s+browser|"
    r"node\s+graph|blueprint)\b",
    re.IGNORECASE,
)


def needs_context_precedence_contract(prompt: str) -> bool:
    """Return whether a request refers to state outside its literal text."""

    return bool(_CONTEXT_REFERENCE_RE.search(str(prompt or "")))


def context_precedence_prompt_contract(prompt: str) -> str:
    """Describe the platform-wide context resolution order for a model."""

    if not needs_context_precedence_contract(prompt):
        return ""
    return """ACTIVE CONTEXT RESOLUTION
- Explicit values, attached files, named targets, and supplied arguments have first priority.
- Otherwise use the relevant state in the active open UI: editor selection/cursor/file, DCC selection, node graph, mapping panel, scene, level, or asset.
- Only when that UI state is unavailable, query the connected application or use safe auto-detection.
- Validate that the resolved context still identifies the same target immediately before applying changes.
- Never silently replace user-authored UI state with inferred state. If required context is missing or invalid, stop before mutation and ask the user for the smallest concrete selection or mapping needed.
- Interpret words such as “this,” “here,” “current,” “selected,” and “what I have open” using this order."""


def resolve_context_value(
    *,
    explicit_value: Any = None,
    active_ui_provider: Callable[[], Any] | None = None,
    live_state_provider: Callable[[], Any] | None = None,
    validator: Callable[[Any], bool] | None = None,
    context_label: str = "context",
) -> tuple[Any, str]:
    """Resolve one contextual value without overwriting user-authored UI state."""

    candidates = [(explicit_value, "explicit")]
    if explicit_value is None and active_ui_provider is not None:
        candidates.append((active_ui_provider(), "active_ui"))
    if all(value is None for value, _source in candidates) and live_state_provider is not None:
        candidates.append((live_state_provider(), "live_state"))
    for value, source in candidates:
        if value is None:
            continue
        if validator is not None and not validator(value):
            raise ValueError(
                f"The {context_label} from {source.replace('_', ' ')} is incomplete "
                "or invalid. Select the missing context and try again."
            )
        return value, source
    raise ValueError(
        f"No {context_label} is available. Select the required context and try again."
    )


__all__ = [
    "context_precedence_prompt_contract",
    "needs_context_precedence_contract",
    "resolve_context_value",
]
