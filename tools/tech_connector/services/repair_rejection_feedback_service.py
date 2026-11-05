"""Carry validator findings into the next bounded source repair attempt."""
from __future__ import annotations
from dataclasses import replace
from typing import Any


def carry_rejection_feedback(stage: Any, error: str, rejected_source: str = "") -> Any:
    """Preserve the contract and original source; add the exact rejected-source finding."""
    diagnostic='Previous proposed source was rejected before application: '+str(error)
    metadata=dict(stage.metadata or {})
    contract=dict(metadata.get('canonical_repair_contract') or {})
    errors=list(contract.get('all_validation_errors') or metadata.get('all_validation_errors') or [])
    if diagnostic not in errors:errors.append(diagnostic)
    metadata['all_validation_errors']=errors
    if contract:
        contract['all_validation_errors']=errors
        if rejected_source:contract['rejected_source_under_repair']=rejected_source
        metadata['canonical_repair_contract']=contract
    return replace(stage,metadata=metadata,user_prompt=stage.user_prompt+'\n\n'+diagnostic+'\nReturn a corrected complete owner; do not repeat the rejected mechanism.')
