"""Permit public-contract failures when a default-state clause reaches validation."""
from __future__ import annotations
import ast,builtins,re

def inherited_default_exceptions(clause: str, request: str, reference: str, owner: str) -> list[str]:
    """Find permitted exception names, without generating fixtures or outcomes.

    :param clause: Bound state/default requirement.
    :param request: Original unchanged request.
    :param reference: Candidate-blind independent reference source.
    :param owner: Exact function owning this proof.
    :return: Explicit request exception types also raised by this exact reference owner.
    """
    if not re.search(r'\b(?:missing|absent|not present)\b',clause,re.I):return []
    if not re.search(r'\b(?:have|has|mean|means|treated|default|zero|count)\b',clause,re.I):return []
    try:tree=ast.parse(reference)
    except (SyntaxError,TypeError):return []
    functions=[node for node in tree.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name==owner.rsplit('.',1)[-1]]
    if len(functions)!=1:return []
    from tech_connector.services.proof_clause_intent_service import required_rejection_exceptions
    allowed=set()
    for sentence in re.split(r'(?<=[.!?;])\s+',request):allowed.update(required_rejection_exceptions(sentence))
    names=[]
    def visit(parent):
        for node in ast.iter_child_nodes(parent):
            if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef,ast.Lambda)):continue
            if isinstance(node,ast.Raise):
                target=node.exc.func if isinstance(node.exc,ast.Call) else node.exc
                if isinstance(target,ast.Name) and target.id in allowed:
                    kind=getattr(builtins,target.id,None)
                    if isinstance(kind,type) and issubclass(kind,Exception) and target.id not in names:names.append(target.id)
            visit(node)
    visit(functions[0]);return names
