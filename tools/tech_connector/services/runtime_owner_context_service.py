"""Keep a runtime repair scoped to the existing function and verified failure."""
from __future__ import annotations
import ast,json
from dataclasses import replace
from typing import Any

def prepare_runtime_owner_context(stage: Any) -> Any:
    """Build complete structured repair evidence without reading hidden checks.

    :param stage: Existing repair stage with its original canonical contract.
    :return: Equivalent owner-only context, or unchanged stage when evidence is incomplete.
    """
    if stage.key!='function_repair' or (stage.metadata or {}).get('contract_first_owner'):return stage
    metadata=dict(stage.metadata or {});contract=metadata.get('canonical_repair_contract') or {}
    if contract.get('owner_class'):return stage
    errors=list(contract.get('all_validation_errors') or [])
    if not any(any(marker in str(error) for marker in ('AssertionError:','Traceback (most recent call last)','Disposable generated-patch validation failed','Verified project helper call omits required arguments:')) for error in errors):return stage
    capsule=contract.get('atomic_owner_capsule_payload') or {};clauses=capsule.get('requirements') or []
    source=str(contract.get('source') or metadata.get('owner_source') or '')
    owner=str(contract.get('callable_name') or metadata.get('symbol') or '').rsplit('.',1)[-1]
    try:tree=ast.parse(source)
    except SyntaxError:return stage
    if not owner or not clauses or len(tree.body)!=1 or not isinstance(tree.body[0],(ast.FunctionDef,ast.AsyncFunctionDef)) or tree.body[0].name!=owner:return stage
    from tech_connector.services.owner_contract_prompt_service import compact_owner_behavior_feedback
    payload={
        'verified_dependency_contracts':list(contract.get('verified_dependency_contracts') or []),
        'verified_module_imports':list(contract.get('module_imports') or []),
        'verified_interfaces':list(contract.get('generated_interfaces') or []),
        'verified_sibling_signatures':list(contract.get('sibling_signatures') or []),
        'available_module_symbols':list(contract.get('module_symbols') or []),
        'relevant_owner_state':contract.get('state_context') or [],
        'relevant_callers':contract.get('callsite_excerpts') or [],
        'shared_input_validation_clauses':list(contract.get('shared_input_validation_clauses') or []),
        'current_owner_source':source,
        'advisory_repair_plan':contract.get('advisory_repair_plan') or {},
        'runtime_validation_errors':[compact_owner_behavior_feedback(str(error)) for error in errors],
        'required_signature':str(contract.get('signature') or capsule.get('signature') or ''),
        'owner_clauses':clauses,
    }
    if any('Verified project helper call omits required arguments:' in str(error) for error in errors):
        # The atomic owner may contain only a declaration clause. Preserve the
        # original task constraints when compacting a definite interface repair.
        payload['original_task_constraints'] = str(contract.get('objective') or '')
    return replace(stage,user_prompt=json.dumps(payload),metadata={**metadata,'contract_first_owner':True,'runtime_owner_context':True})
