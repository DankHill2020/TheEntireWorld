"""Carry verified shared scalar preconditions to consumers without copying algorithms."""
from __future__ import annotations
import ast
from typing import Any


def attach_shared_input_validation(workflow: Any, contract: dict[str, Any]) -> None:
    """Attach original imported-helper clauses for an explicit empty-input check."""
    if contract.get('owner_class'):return
    capsule=contract.get('atomic_owner_capsule_payload') or {}
    requirements=[str(row.get('text') or '') for row in capsule.get('requirements') or [] if isinstance(row,dict)]
    signature=str(contract.get('signature') or '')
    if not signature.startswith(('def ','async def ')):signature='def '+signature
    try:function=ast.parse(signature.rstrip(':')+':\n    pass').body[0]
    except SyntaxError:return
    if not isinstance(function,(ast.FunctionDef,ast.AsyncFunctionDef)):return
    parameters={arg.arg for arg in [*function.args.posonlyargs,*function.args.args,*function.args.kwonlyargs]}
    from tech_connector.services.executable_reference_service import reference_dependency_apis
    from tech_connector.services.reference_interface_service import inherited_scalar_validation_requirements
    chunks=[chunk for chunk in (getattr(workflow,'implementation_plan',{}) or {}).get('chunks',[]) if chunk.get('kind')=='function']
    try:dependencies=reference_dependency_apis(getattr(workflow,'generated_files',[]) or [],str(contract.get('callable_name') or contract.get('symbol') or '').rsplit('.',1)[-1],chunks)
    except SyntaxError:return
    if dependencies:contract['verified_dependency_contracts']=dependencies
    clauses=inherited_scalar_validation_requirements(requirements,dependencies,parameters)
    if clauses:contract['shared_input_validation_clauses']=clauses
