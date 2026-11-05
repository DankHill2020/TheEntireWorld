"""Conservative source checks for explicit independent-reference contracts."""
from __future__ import annotations
import ast,re


def reference_contract_guard_errors(function: ast.FunctionDef | None, requirements: list[str], *, delegated_names: set[str] | None = None) -> list[str]:
    """Reject obvious contradictions without synthesizing code or expected outputs.

    :param function: Independently generated reference callable.
    :param requirements: Original owner clauses, never candidate observations.
    :return: Source-grounded authoring findings; ambiguous forms remain for runtime checks.
    """
    if function is None:return []
    from tech_connector.services.iterator_exhaustion_service import iterator_exhaustion_errors
    text=' '.join(requirements);errors=iterator_exhaustion_errors(function)
    from tech_connector.services.exact_return_shape_service import exact_mapping_return_errors
    errors.extend(exact_mapping_return_errors(function,requirements))
    from tech_connector.services.single_pass_precheck_service import single_pass_precheck_errors
    errors.extend(single_pass_precheck_errors(function, requirements))
    from tech_connector.services.explicit_numeric_contract_service import explicit_numeric_contract_errors
    errors.extend(explicit_numeric_contract_errors(function, requirements))
    from tech_connector.services.unrequested_record_type_service import unrequested_record_type_errors
    import os
    if os.environ.get('TECH_CONNECTOR_EXPERIMENTAL_RECORD_TYPE_GUARD') == '1':
        errors.extend(unrequested_record_type_errors(function, requirements))
    if os.environ.get('TECH_CONNECTOR_EXPERIMENTAL_MAPPING_SHAPE_GUARD') == '1':
        from tech_connector.services.mapping_tuple_contract_service import mapping_tuple_contract_errors
        errors.extend(mapping_tuple_contract_errors(function, requirements))
    from tech_connector.services.traversal_source_contract_service import missing_leaf_return_errors
    errors.extend(missing_leaf_return_errors(function,requirements))
    body_nodes=[node for statement in function.body for node in ast.walk(statement)]
    container_policy=re.search(r'Filtering preserves the (tuple|list) result container from verified helper',text)
    if container_policy:
        expected=container_policy.group(1);opposite='list' if expected=='tuple' else 'tuple'
        assigned={target.id:statement.value for statement in function.body if isinstance(statement,ast.Assign) for target in statement.targets if isinstance(target,ast.Name)}
        for statement in function.body:
            if not isinstance(statement,ast.Return):continue
            value=assigned.get(statement.value.id,statement.value) if isinstance(statement.value,ast.Name) else statement.value
            literal=isinstance(value,ast.ListComp) or isinstance(value,ast.List) if opposite=='list' else isinstance(value,ast.Tuple)
            conversion=isinstance(value,ast.Call) and isinstance(value.func,ast.Name) and value.func.id==opposite
            if literal or conversion:
                errors.append('Reference filter changes verified helper result container from '+expected+' to '+opposite+' without a requested conversion. Preserve the documented helper container while filtering whole records.')
                break
    delegated=any(isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id in (delegated_names or set()) for node in body_nodes)
    if not re.search(r'\b(?:list|tuple)\b',text,re.I):
        assignments={target.id:statement.value for statement in function.body if isinstance(statement,ast.Assign) for target in statement.targets if isinstance(target,ast.Name)}
        def returned_conversion(node,seen):
            if isinstance(node,ast.Name) and node.id in assignments and node.id not in seen:
                return returned_conversion(assignments[node.id],seen|{node.id})
            if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id in {'list','tuple'} and len(node.args)==1:
                inner=node.args[0]
                if isinstance(inner,ast.Call) and isinstance(inner.func,ast.Name) and inner.func.id in (delegated_names or set()):return True
            if isinstance(node,ast.Dict):return any(returned_conversion(value,seen) for value in node.values)
            if isinstance(node,(ast.Tuple,ast.List)):return any(returned_conversion(value,seen) for value in node.elts)
            return False
        if any(isinstance(statement,ast.Return) and statement.value is not None and returned_conversion(statement.value,set()) for statement in function.body):
            errors.append('Reference wrapper adds an unrequested list/tuple conversion to a returned verified-helper result. Forward that selected result unchanged; only perform a container conversion when the owner contract requests it.')
    if re.search(r'\b(?:excluding|exclude|reject|disallow)\s+bool(?:ean)?s?\b|\bbool\b[^.;]*\bdoesn[Ã¢â‚¬â„¢\']?t\s+count\b',text,re.I):
        bool_named=any(isinstance(node,ast.Name) and node.id=='bool' for node in body_nodes)
        strict_type=any(isinstance(node,ast.Compare) and any(isinstance(op,(ast.Is,ast.IsNot,ast.Eq,ast.NotEq)) for op in node.ops)
            and any(isinstance(item,ast.Call) and isinstance(item.func,ast.Name) and item.func.id=='type' for item in [node.left,*node.comparators])
            and any(isinstance(item,ast.Name) and item.id=='int' for item in [node.left,*node.comparators]) for node in body_nodes)
        if not bool_named and not strict_type and not delegated:
            errors.append('Independent reference contradicts the explicit bool exclusion: isinstance(value, int) also accepts bool. Add a real strict-integer/bool rejection guard, preserving every other requested boundary.')
    inherited_bool_clauses=[clause for clause in requirements if re.search(r'\b(?:excluding|exclude|reject|disallow)\s+bool(?:ean)?s?\b|\bbool\b[^.;]*\bdoesn.?t\s+count\b',clause,re.I)]
    inherited_parameters=re.findall(r'Before iterating, validate `([A-Za-z_]\w*)` even on empty inputs',' '.join(inherited_bool_clauses))
    prefix=[]
    for statement in function.body:
        if isinstance(statement,(ast.For,ast.AsyncFor,ast.While,ast.Return)):break
        prefix.append(statement)
    prefix_nodes=[node for statement in prefix for node in ast.walk(statement)]
    for parameter in inherited_parameters:
        strict=any(isinstance(node,ast.Compare) and any(isinstance(item,ast.Call) and isinstance(item.func,ast.Name) and item.func.id=='type' and len(item.args)==1 and isinstance(item.args[0],ast.Name) and item.args[0].id==parameter for item in [node.left,*node.comparators]) and any(isinstance(item,ast.Name) and item.id in {'int','bool'} for item in [node.left,*node.comparators]) for node in prefix_nodes)
        explicit=any(isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id=='isinstance' and len(node.args)==2 and isinstance(node.args[0],ast.Name) and node.args[0].id==parameter and isinstance(node.args[1],ast.Name) and node.args[1].id=='bool' for node in prefix_nodes)
        direct=any(isinstance(call,ast.Call) and isinstance(call.func,ast.Name) and call.func.id in (delegated_names or set()) and any(isinstance(arg,ast.Name) and arg.id==parameter for arg in [*call.args,*(keyword.value for keyword in call.keywords)]) for statement in prefix if isinstance(statement,(ast.Assign,ast.Expr,ast.AnnAssign)) for call in [statement.value])
        if not (strict or explicit or direct):
            errors.append('Independent reference violates explicit bool exclusion for '+parameter+' on empty input. Validate this shared scalar before the loop using strict integer validation or its verified helper; calling the helper only for collection entries leaves empty input unchecked.')
    input_sign_contract=False
    for match in re.finditer(r'\b(?:must|gotta|shall)\s+be\s+nonnegative\b',text,re.I):
        prefix=text[max(0,match.start()-60):match.start()]
        if not re.search(r'\b(?:output|result|return value)\b[^.;,]*$',prefix,re.I):input_sign_contract=True
    if input_sign_contract:
        from tech_connector.services.proof_clause_intent_service import required_rejection_exceptions
        explicit_errors=any(required_rejection_exceptions(clause) for clause in requirements)
        zero_comparison=any(isinstance(node,ast.Compare) and any(isinstance(item,ast.Constant) and type(item.value) is int and item.value==0 for item in [node.left,*node.comparators]) for node in body_nodes)
        delegated=any(isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id in (delegated_names or set()) for node in body_nodes)
        if explicit_errors and not zero_comparison and not delegated:
            errors.append('Independent reference lacks executable nonnegative input validation requested by the contract. A type check alone does not reject negative integers. Validate the sign before computing results; preserve valid zero and every other requested clause.')
    parameters={arg.arg for arg in [*function.args.posonlyargs,*function.args.args,*function.args.kwonlyargs]}
    protected=set()
    for clause in requirements:
        if not re.search(r"\b(?:do not|don['Ã¢â‚¬â„¢]?t|dont|never)\s+mutate\b|\b(?:keep|leave)\b.*\b(?:unchanged|alone)\b",clause,re.I):continue
        named={parameter for parameter in parameters if re.search(r'\b'+re.escape(parameter)+r'\b',clause)}
        protected.update(named)
        if re.search(r'\b(?:inputs?|arguments?|parameters?)\b',clause,re.I):protected.update(parameters)
    rebound={target.id for node in body_nodes if isinstance(node,ast.Assign) for target in node.targets if isinstance(target,ast.Name)}
    protected-=rebound
    parents={child:parent for parent in ast.walk(function) for child in ast.iter_child_nodes(parent)}
    def original_parameter(node,name):
        while node in parents:
            node=parents[node]
            if isinstance(node,ast.FunctionDef):
                return node is function or name not in {arg.arg for arg in [*node.args.posonlyargs,*node.args.args,*node.args.kwonlyargs]}
        return True
    def root_name(node):
        while isinstance(node,(ast.Subscript,ast.Attribute)):node=node.value
        return node.id if isinstance(node,ast.Name) else ''
    mutated=set()
    for node in body_nodes:
        targets=node.targets if isinstance(node,ast.Assign) else [node.target] if isinstance(node,(ast.AnnAssign,ast.AugAssign)) else node.targets if isinstance(node,ast.Delete) else []
        for target in targets:
            name=root_name(target)
            if not isinstance(target,ast.Name) and name in protected and original_parameter(target,name):mutated.add(name)
        if isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute) and node.func.attr in {
                'append','extend','insert','pop','remove','clear','sort','reverse','update','setdefault','popitem','add','discard'}:
            name=root_name(node.func.value)
            if name in protected and original_parameter(node,name):mutated.add(name)
    if mutated:errors.append('Independent reference directly mutates input(s) explicitly required unchanged: '+', '.join(sorted(mutated))+'. Keep caller inputs unchanged, including missing-entry and recursive paths; use a separate local copy or non-mutating lookup.')
    per_item=bool(re.search(r'\b(?:after|for)\s+(?:every|each)\b|\bper[- ]item\b|\bone\b[^.;]*\bper\b',text,re.I))
    includes_seed=bool(re.search(r'\b(?:include|including|prepend|prefix|with|return)\s+(?:an?\s+|the\s+)?(?:initial|starting|seed|header)\b',text,re.I))
    if per_item and not includes_seed:
        sequence_per_item=bool(re.search(r"\breturn\b[^.;]*\b(?:tuple|list|sequence)\b[^.;]*\bafter\s+(?:every|each)\b",text,re.I))
        empty_boundary=any(re.search(r'\b(?:validat\w*|check|accept|support)\b',clause,re.I) and re.search(r'\b(?:empty|no\s+(?:hits|items|entries|rows))\b',clause,re.I) and not re.search(r'\breject\w*\s+empty\b',clause,re.I) for clause in requirements)
        if sequence_per_item and empty_boundary and any(isinstance(statement,ast.Return) and isinstance(statement.value,(ast.Tuple,ast.List)) and statement.value.elts and not any(isinstance(value,ast.Starred) for value in statement.value.elts) for statement in function.body):
            errors.append('Independent reference returns a fixed-length nonempty sequence for a variable per-item output contract that explicitly permits empty iteration. Collect one result after each input item and return that collection; a tuple containing only the final state is not the requested history.')
        returned=set()
        for node in body_nodes:
            if not isinstance(node,ast.Return):continue
            value=node.value
            if isinstance(value,ast.Name):returned.add(value.id)
            elif isinstance(value,ast.Call) and isinstance(value.func,ast.Name) and value.func.id in {'tuple','list'} and value.args and isinstance(value.args[0],ast.Name):returned.add(value.args[0].id)
        for name in returned:
            seeds=[node for node in body_nodes if isinstance(node,ast.Assign) and any(isinstance(target,ast.Name) and target.id==name for target in node.targets)
                   and isinstance(node.value,(ast.List,ast.Tuple)) and node.value.elts]
            appended=any(isinstance(loop,(ast.For,ast.While)) and any(isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute)
                and node.func.attr=='append' and isinstance(node.func.value,ast.Name) and node.func.value.id==name for node in ast.walk(loop)) for loop in body_nodes)
            cleared=any(isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute) and node.func.attr=='clear' and isinstance(node.func.value,ast.Name) and node.func.value.id==name for node in body_nodes)
            if seeds and appended and not cleared:
                errors.append('Independent reference prepopulates the returned per-item sequence and then appends loop results. The original contract requests one output after each input item, not an initial seed. Validate initial state separately and keep the output collection empty until an item is processed.')
                break
    from .inclusive_iteration_contract_service import inclusive_iteration_errors
    errors.extend(inclusive_iteration_errors(function,requirements))
    return errors
