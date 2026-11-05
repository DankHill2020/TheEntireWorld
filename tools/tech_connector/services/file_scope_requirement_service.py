"""Exact file-only directives and conservative plan role normalization."""
from __future__ import annotations
import re
from typing import Any, Mapping


def is_file_scope_requirement(text: str) -> bool:
    """Identify a file-target directive with no executable behavior clause."""

    if re.fullmatch(
        r"\s*(?:modify|edit|change|touch)\s+only\s+"
        r"(?:(?:those|these|the\s+(?:named|listed|specified|requested))\s+)?"
        r"(?:files|modules|paths)\s*",
        text,
        flags=re.IGNORECASE,
    ):
        return True
    text = re.sub(r"^\s*[\w -]{3,80}?\s+(?:is|are)\s+(?:busted|broken|wonky)\s+(?:(?:can\s+(?:u|you)|please|pls)\s+)?(?=(?:fix|edit|repair)\s)", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+(?:please|pls)\s*$", "", text, flags=re.IGNORECASE)
    # Trailing 'only' limits paths; it does not turn the scope sentence into behavior.
    text = re.sub(r"\s+only\s*$", "", text, flags=re.IGNORECASE)
    text = re.sub(r",\s+and\s+", ", ", text, flags=re.IGNORECASE)
    file_list = r"(?:[\w./\\-]+\.py\s*(?:(?:,|and|&|\+)\s*)?)+"
    if re.fullmatch(
        r"\s*(?:fix|edit|modify|update|repair|clean\s+up|tidy|refactor)\s+(?:only\s+)?"
        + file_list + r"\s*",
        text,
        flags=re.IGNORECASE,
    ):
        return True
    if re.fullmatch(r"\s*(?:do\s+not|never)\s+(?:change|edit|modify|touch)\s+" + file_list.replace("and|&", "and|or|&") + r"\s*", text, flags=re.IGNORECASE):
        return True
    umbrella = re.fullmatch(
        r"\s*(?:fix|edit|modify|update|repair|clean\s+up|tidy|refactor)\s+(?:the\s+)?"
        r"(?P<subject>[\w /-]{3,120}?)\s+(?:across|in)\s+" + file_list + r"\s*",
        text,
        flags=re.IGNORECASE,
    )
    if not umbrella:
        return False
    # An umbrella scope sentence is not a second executable operation. Keep
    # actual behavior clauses on the callable owners instead.
    return not re.search(
        r"\b(?:to|by|that|which|when|while|must|should|return|raise|reject|delete|remove|sort|validate)\b",
        umbrella.group("subject"),
        flags=re.IGNORECASE,
    )



def canonical_requirement_role(row: Mapping[str, Any]) -> str:
    """Normalize a scope synonym only when the original clause is purely file scope."""
    text=str(row.get('text') or '').strip().rstrip('.!?')
    if re.fullmatch(r'(?i)(?:hey[, ]+)?(?:can\s+(?:you|u)\s+)?(?:please\s+)?(?:fix|repair|help\s+with)\s+(?:this|the)\s+(?:(?:game|asset|dev|project)\s+)?(?:pipeline|code|thing|stuff)(?:\s+thing)?',text):
        return 'structure'

    if re.fullmatch(r'(?i)(?:(?:please|pls)\s+)?(?:keep|preserve)\s+(?:the\s+)?(?:other|unrelated|existing)\s+(?:stuff|behavior|behaviour|functionality)\s+(?:working|unchanged|intact)',text):
        return 'quality'
    if re.fullmatch(r'(?i)(?:In\s+[A-Za-z_][A-Za-z0-9_./\\-]*\.py\s+)?(?:keep|retain|preserve)\s+(?:the\s+)?public\s+(?:APIs|signatures|interfaces)',text):return 'quality'
    role=str(row.get('semantic_role') or 'behavior').casefold()
    return 'structure' if is_file_scope_requirement(str(row.get('text') or '')) else role
