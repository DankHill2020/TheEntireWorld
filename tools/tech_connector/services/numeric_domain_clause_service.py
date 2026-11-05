"""Recognize explicit integer domains without treating bool as an asset filter."""
from __future__ import annotations
import re


def has_non_bool_integer_domain(text: str) -> bool:
    """Recognize direct and parenthesized integer tuple/pair validation clauses."""
    return bool(re.search(
        r'\b(?:integers?|ints?)\b(?:\s+(?:tuple|pair|values?|fields?|arguments?|inputs?|endpoints?|bounds?))?'
        r'\s*(?:\(\s*)?(?:other\s+than|excluding)\s+bool\b',text,re.I))
