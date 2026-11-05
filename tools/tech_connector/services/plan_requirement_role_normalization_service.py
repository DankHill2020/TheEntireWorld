"""Preserve exact scope/quality clauses through plan enrichment."""
from __future__ import annotations
from copy import deepcopy
from typing import Any,Mapping
from .file_scope_requirement_service import canonical_requirement_role

def normalize_plan_requirement_roles(plan: Mapping[str,Any]) -> dict[str,Any]:
    """Normalize only proven non-runtime requirements without dropping clauses.

    :param plan: Existing implementation plan.
    :return: Copied plan with scope/quality roles restored; behavior stays owned.
    """
    result=deepcopy(dict(plan))
    for chunk in result.get('chunks') or []:
        for row in chunk.get('requirements') or []:
            role=canonical_requirement_role(row)
            if role in {'structure','quality'}:row['semantic_role']=role
    return result
