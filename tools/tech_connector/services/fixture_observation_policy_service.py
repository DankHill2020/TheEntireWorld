"""Authorize optional probe observations from their exact original clause."""
from __future__ import annotations
import re
from typing import Any


def fixture_observation_policy(clauses: str, bindings: list[dict[str,Any]]) -> dict[str,bool]:
    """Keep model-selected fixture data separate from invented output properties."""
    text=clauses.casefold()
    same=bool(re.search(r'\b(?:same|identical)\s+(?:input\s+|original\s+)?(?:object|instance|container)\b|\b(?:return|result)\b[^.;]*\bidentity\b',text))
    fresh=bool(re.search(r'\b(?:new|fresh|distinct|separate)\s+(?:object|instance|container|list|dict|mapping|sequence|copy)\b|\b(?:shallow|deep)\s+copy\b|\bnot\s+(?:be\s+)?(?:the\s+)?same\s+object\b',text))
    if re.search(r'\bnot\s+(?:be\s+)?(?:the\s+)?same\s+object\b',text):same=False
    names=[str(binding.get('binding') or '').rpartition('.')[2] for binding in bindings]
    mentions_helper='helper' in text or 'imported' in text or any(name and re.search(r'\b'+re.escape(name)+r'\b',text) for name in names)
    delegation=bool(bindings and mentions_helper and re.search(r'\b(?:use|using|call|calling|delegate|delegating|through|invoke)\b',text))
    if re.search(r'\b(?:never|do not|must not)\s+(?:use|call|invoke)\b',text):delegation=False
    return {'same_as':same,'fresh_from':fresh,'observe_helper':delegation}
