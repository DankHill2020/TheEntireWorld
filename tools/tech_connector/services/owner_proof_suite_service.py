"""Group related proof obligations without losing clause IDs or owner boundaries."""
from __future__ import annotations
import hashlib
import re
from typing import Any


def owner_proof_suites(rows: list[dict[str,Any]]) -> list[dict[str,Any]]:
    """Assign one test method per owner/kind while retaining every original row.

    :param rows: Exact runtime behavior obligations.
    :return: Copied rows with coherent, stable suite names; no obligations are dropped.
    """
    result=[]
    for original in rows:
        owners=original.get('production_owners') or []
        execution=original.get('owner_execution') or {}
        if len(owners)!=1 or execution.get('class_name'):
            result.append(dict(original));continue
        owner=owners[0];name=str(owner.get('callable_name') or owner.get('symbol') or '')
        text=str(original.get('requirement_text') or original.get('operation') or '')
        kind='behavior'
        if re.search(r'\bgenerators?\b|\bconsume\b[^.!?]*\bonce\b',text,re.I):kind='iterator'
        elif execution.get('collaborator_bindings') and re.search(r'\b(?:use|call|invoke|delegate)\b[^.!?]*\b(?:imported|helper|collaborator)\b',text,re.I):kind='delegation'
        digest=hashlib.sha256(str(owner.get('path') or '').encode()).hexdigest()[:8]
        row=dict(original);row['test_name']='test_'+re.sub(r'\W','_',name)+'_'+kind+'_'+digest
        row['proof_suite_kind']=kind
        result.append(row)
    return result
