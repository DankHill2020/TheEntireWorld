"""Faithful textual clarification of explicit sentinel rejection clauses."""
from __future__ import annotations
import re
from collections.abc import Iterable


def explicit_none_rejection_clarifications(clauses: Iterable[str]) -> list[str]:
    """Expose existing None exception rules without altering the original clauses.

    :param clauses: Authoritative original requirement text.
    :return: Advisory plain-language restatements; no code or fixtures are generated.
    """
    return list(dict.fromkeys(
        'This is a rejection rule: None must raise '+exception+'. '
        'None is not an allowed value under this clause. An Any annotation does not '
        'override explicit value restrictions. Apply this to the value described by '
        'the clause, not to an unrelated parameter. Preserve its other allowed values.'
        for clause in clauses for exception in explicit_none_rejection_exceptions(clause)
    ))


def explicit_none_rejection_exceptions(clause: str) -> list[str]:
    """Recognize explicit sentinel directives without inferring a missing-value policy.

    :param clause: Original approved clause, including its literal exception name.
    :return: Named exceptions for explicit None rejections; ambiguous prose is ignored.
    """
    patterns = [
        re.compile(r'\bonly\s+None\s+(?:is|counts?\s+as)\s+(?:missing|invalid)\s*'
            r'(?:\(\s*(?P<parenthesized>[A-Za-z_]\w*(?:Error|Exception))\s*\)'
            r'|(?:and\s+)?(?:must\s+)?raises?\s+(?P<raised>[A-Za-z_]\w*(?:Error|Exception)))', re.I),
        re.compile(r'(?:^|[.;\n])\s*Reject\s+(?:[A-Za-z_]\w*\s*=\s*)?None\s+'
            r'(?:with|by\s+raising)\s+(?P<raised>[A-Za-z_]\w*(?:Error|Exception))\b', re.I),
    ]
    result=[]
    for pattern in patterns:
        for match in pattern.finditer(clause):
            prefix=clause[:match.start()]
            if re.search(r"\b(?:do not|don['’]?t|dont|never|without|avoid)\b[^.;\n]*$", prefix, re.I):
                continue
            exception=match.groupdict().get('parenthesized') or match.group('raised')
            if exception not in result: result.append(exception)
    return result
