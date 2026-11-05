"""Distinguish literal documentation field names from runtime verbs."""
from __future__ import annotations
import re

def runtime_requirement_text(text: str) -> str:
    """Remove only explicit documentation field labels before verb detection.

    :param text: Original requirement, retained unchanged in the approved plan.
    :return: Text for runtime-verb classification; actual return/raise prose remains.
    """
    return re.sub(r":(?:param|return|returns|rtype|type|raises)(?=[:\s]):?", " ", text, flags=re.IGNORECASE)


def requires_structured_return_field(text: str) -> bool:
    """Recognize an explicit structured-doc request including None returns.

    :param text: Original documentation requirement or complete user request.
    :return: Whether all public callable docs need a return field.
    """
    return bool(re.search(r":returns?\b|\breturns?\s+fields?\b|\b(?:restructuredtext|rst)(?:[ -]style)?\s+docstrings?\b", text, flags=re.IGNORECASE))
