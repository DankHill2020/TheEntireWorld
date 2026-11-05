"""Preserve adjacent condition/action relationships in fragmented prompt clauses."""
from __future__ import annotations
import builtins
import re

def adjacent_exception_consequence(clause: str, clauses: list[str]) -> dict:
    """Link an incomplete exception trigger only to its immediate action clause.

    :param clause: Original bound condition, retained verbatim.
    :param clauses: Original ordered requirements for the same approved owner.
    :return: Named consequence context; no source, fixtures or expectations generated.
    """
    if not re.match(r"^\s*(?:on|when|if)\b", clause, re.I):
        return {}
    if not re.search(r"\b(?:exception|error)\b", clause, re.I):
        return {}
    if re.search(r"\b(?:raise|throw|return|catch|reject|propagate|wrap)\w*\b", clause, re.I):
        return {}
    matches=[i for i,text in enumerate(clauses) if text.strip()==clause.strip()]
    if len(matches)!=1 or matches[0]+1>=len(clauses):
        return {}
    consequence=clauses[matches[0]+1].strip()
    if not re.match(r"^(?:(?:stop|abort)\s+and\s+)?(?:raise|throw)\s+", consequence, re.I):
        return {}
    match=re.search(r"\b(?:raise|throw)\s+([A-Za-z_]\w*)\b", consequence, re.I)
    kind=getattr(builtins,match.group(1),None) if match else None
    if not isinstance(kind,type) or not issubclass(kind,Exception):
        return {}
    return {'clause':consequence,'exception_types':[kind.__name__]}
