"""Authorize only reference-conditioned exceptions grounded in original owner clauses."""
import ast,re
from pathlib import Path

def reference_default_rejection_authorized(test, bound_contracts, contracts, assertions):
    clauses=[str(c.get('requirement_text') or '') for c in bound_contracts]
    if not any(re.search(r'\b(?:missing|absent|not present)\b',text,re.I) and re.search(r'\b(?:have|has|mean|means|treated|default|zero|count)\b',text,re.I) for text in clauses):return False
    def keys(contract):
        result=set()
        for owner in contract.get('production_owners') or []:
            name=str(owner.get('callable_name') or owner.get('symbol') or '')
            path=str(owner.get('path') or '')
            if name:result.add((str(Path(path).resolve()) if path else '',name))
        if not result:
            name=str((contract.get('owner_execution') or {}).get('callable_name') or '')
            if name:result.add(('',name))
        return result
    owners=set().union(*(keys(c) for c in bound_contracts)) if bound_contracts else set()
    if not owners:return False
    from tech_connector.services.proof_clause_intent_service import required_rejection_exceptions
    allowed=set()
    for contract in contracts:
        if owners&keys(contract):allowed.update(required_rejection_exceptions(str(contract.get('requirement_text') or '')))
    if not allowed:return False
    covered=set()
    for statement in ast.walk(test):
        if not isinstance(statement,ast.Try) or len(statement.body) not in (1,3):continue
        if len(statement.body)==3:
            # The proof compiler materializes only a reference iterator inside
            # this try block. Preserve the exact scaffold, not arbitrary code.
            scaffold=ast.parse("_tc_reference_was_iterator = isinstance(_tc_expected, _tc_result_iterator)\nif _tc_reference_was_iterator: _tc_expected = tuple(_tc_expected)").body
            if any(ast.dump(actual,include_attributes=False)!=ast.dump(expected,include_attributes=False) for actual,expected in zip(statement.body[1:],scaffold)):continue
        first=statement.body[0]
        call=first.value if isinstance(first,ast.Assign) else None
        if not isinstance(call,ast.Call) or not isinstance(call.func,ast.Subscript):continue
        target=call.func
        if not isinstance(target.value,ast.Name) or target.value.id!='_tc_model_reference' or not isinstance(target.slice,ast.Constant):continue
        if target.slice.value not in {name.rsplit('.',1)[-1] for _,name in owners}:continue
        for handler in statement.handlers:
            if not isinstance(handler.type,ast.Name) or handler.type.id not in allowed:continue
            for node in ast.walk(handler):
                if node in assertions and isinstance(node.func,ast.Attribute) and node.func.attr=='assertRaises' and node.args and isinstance(node.args[0],ast.Name) and node.args[0].id==handler.type.id:covered.add(id(node))
    return bool(assertions) and all(id(assertion) in covered for assertion in assertions)
