"""Shared bridge-output error detection helpers."""

from __future__ import annotations

import json
import re
from typing import Any


_ERROR_RE = re.compile(
    r"Traceback \(most recent call last\):"
    r"|(?:^|\n)\w*(?:Error|Exception):"
    r"|\b(?:error|exception|failed|failure)\b",
    re.IGNORECASE,
)


def bridge_output_has_error(output: Any) -> bool:
    text = "" if output is None else str(output)
    if not text.strip():
        return False
    # Prefer an explicit structured result over keyword matching.  Host tools
    # frequently return successful reports that contain fields named
    # ``error`` for individual checks or diagnostics.  Treating the mere key
    # name as a transport failure made completed batch authoring calls appear
    # to fail even when their pass count and postconditions were complete.
    try:
        structured = output if isinstance(output, (dict, list)) else json.loads(text)
    except (TypeError, ValueError, json.JSONDecodeError):
        structured = None
    if isinstance(structured, dict):
        if isinstance(structured.get("ok"), bool):
            return not structured["ok"]
        passed, total = structured.get("passed"), structured.get("total")
        if isinstance(passed, (int, float)) and isinstance(total, (int, float)):
            return passed < total
        status = str(structured.get("status") or "").strip().casefold()
        if status:
            if status in {"failed", "failure", "error", "cancelled", "canceled"}:
                return True
            if status in {"ok", "passed", "success", "succeeded", "completed", "created"}:
                return False
    match = re.search(r"(?:^|\n)STDERR:\s*(.*)", text, re.DOTALL)
    if match:
        stderr_text = match.group(1).strip()
        if stderr_text:
            return True
        text = text[: match.start()]
    return bool(_ERROR_RE.search(text))
