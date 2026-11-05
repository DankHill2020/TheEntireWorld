"""Ground helper delegation guidance in approved clauses and verified signatures."""
from __future__ import annotations
import re

def required_delegate_names(clauses: list[str], interfaces: str, owner: str) -> list[str]:
    """Identify only explicitly requested, evidenced helper dependencies.

    :param clauses: Original owner requirements.
    :param interfaces: Verified public callable signatures.
    :param owner: Current repair function, excluded from its own dependencies.
    :return: Ordered helper names; unknown/ambiguous references remain unresolved.
    """
    available=set(re.findall(r'(?<![\w.])([A-Za-z_]\w*)\s*\(',interfaces))-{owner.rsplit('.',1)[-1]}
    result=[]
    for clause in clauses:
        if re.search(r"\b(?:do not|don't|never|avoid|without)\s+(?:use|using|call|reuse)\b",clause,re.I):continue
        pattern=r'\b(?:use|using|reuse|call|via)\s+(?:(?:the|that|this|our|existing|imported|shared|official|verified|project|approved)\s+)*([A-Za-z_]\w*(?:\s*(?:,\s*(?:and\s+)?|and\s+|&|\+)\s*[A-Za-z_]\w*)*)'
        for chain in re.findall(pattern,clause,re.I):
            for name in re.split(r'\s*(?:,|\band\b|&|\+)\s*',chain):
                if name in available and name not in result:result.append(name)
        if re.search(r'\buse\s+(?:the|that|this)\s+(?:(?:existing|imported|shared)\s+)?helper\b',clause,re.I) and len(available)==1:
            name=next(iter(available))
            if name not in result:result.append(name)
    return result
