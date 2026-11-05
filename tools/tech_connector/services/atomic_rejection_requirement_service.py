"""Expand unambiguous OR rejection rules into auditable independent clauses."""
from __future__ import annotations
import copy,re
from typing import Any

def expand_atomic_rejections(rows: list[dict[str,Any]]) -> list[dict[str,Any]]:
    """Normalize logical rejection obligations without creating code or test values.

    :param rows: Original extracted R-ID requirement ledger.
    :return: Equivalent atomic ledger; ambiguous/nested alternatives remain unchanged.
    """
    pattern=re.compile(r'^(?P<prefix>In\s+[A-Za-z_][A-Za-z0-9_./\\-]*\.py\s+)?Reject\s+(?P<body>.+?)\s+with\s+(?P<error>[A-Z]\w*(?:Error|Exception)|Exception)\s*[.!]?$',re.I)
    predicate=re.compile(r'^(?:(?:nonpositive|nonnegative|negative|nonfinite|invalid|insufficient|reversed|empty|blank|missing|duplicate|unknown|unsupported|disabled|expired|ambiguous)\s+.+|[A-Za-z_]\w*\s+(?:is(?:\s+not)?|==|!=|<=?|>=?)\s+.+)$',re.I)
    result=[];expanded=False
    for original in rows:
        text=str(original.get('text') or '');match=pattern.fullmatch(text)
        parts=re.split(r'\s+or\s+',match.group('body'),flags=re.I) if match else []
        safe=bool(match and 2<=len(parts)<=4 and all(predicate.fullmatch(part.strip()) for part in parts)
                  and not re.search(r'\b(?:unless|except|provided|when|if)\b',match.group('body'),re.I)
                  and not any(token in match.group('body') for token in ('(',')','[',']','{','}')))
        if not safe:result.append(copy.deepcopy(original));continue
        expanded=True
        for part in parts:
            row=copy.deepcopy(original);row['text']=(match.group('prefix') or '')+'Reject '+part.strip()+' with '+match.group('error')
            row['original_disjunctive_requirement']=text;result.append(row)
    if not expanded:return rows
    for index,row in enumerate(result,1):row['id']='R'+str(index)
    return result
