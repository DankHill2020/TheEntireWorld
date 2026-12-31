"""Prompt text normalization helpers."""

from __future__ import annotations

import re


# Treat literal spans and qualified references as opaque. Prose fixes must
# never rename an asset, code symbol, directory or a string being requested.
_BOUND_TEXT = re.compile(
    r"\x60{3}[\s\S]*?(?:\x60{3}|\Z)|\x60[^\x60\n]*\x60"
    r'|"(?:\\.|[^"\\])*"|(?<!\w)\'(?:\\.|[^\'\\])*\'(?!\w)'
    r"|(?:@|[./\\])[\w./\\-]+|\b[\w-]+(?:[./\\][\w-]+)+"
    r"|\b\w+(?=\()"
)


def normalize_prompt_text(text: str) -> str:
    """Normalize prose only. Keep exact spelling and spacing in literal spans."""
    value = str(text or "")
    parts = []
    cursor = 0
    for span in _BOUND_TEXT.finditer(value):
        parts.extend((_normalize_prose(value[cursor:span.start()]), span[0]))
        cursor = span.end()
    parts.append(_normalize_prose(value[cursor:]))
    return "".join(parts).strip()


def _normalize_prose(value: str) -> str:
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    typo_map = {
        r"\bwaht\b": "what",
        r"\bwahat\b": "what",
        r"\bnwo\b": "now",
        r"\bteh\b": "the",
        r"\bhtose\b": "those",
        r"\bweas\b": "was",
        r"\binterpretor\b": "interpreter",
        r"\bcreat\b": "create",
        r"\bfiels\b": "files",
        r"\bfunciton\b": "function",
        r"\bfuncton\b": "function",
        r"\btaht\b": "that",
        r"\bcahnge\b": "change",
        r"\bcrete\b": "create",
    }
    for pattern, replacement in typo_map.items():
        value = re.sub(pattern, replacement, value, flags=re.IGNORECASE)
    value = re.sub(r"[ \t]+", " ", value)
    value = re.sub(r"\n[ \t]+", "\n", value)
    return value
