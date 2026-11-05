"""Diagnose obvious list-valued returns under an explicit tuple-valued mapping contract."""
from __future__ import annotations
import ast,re

def mapping_tuple_return_targets(function: ast.FunctionDef, source: str, requirements: list[str]) -> list[dict[str,str]]:
    """Locate exact return statements whose local values are plainly lists.

    :param function: Independently proposed function.
    :param source: Exact source text used only to bind an edit location.
    :param requirements: Original owner clauses specifying dictionary values as tuples.
    :return: Source facts and edit boundaries, without replacement code.
    """
    text=' '.join(requirements)
    if not re.search(r'\breturn\b[^.;]{0,180}\bdict(?:ionary)?\b[^.;]{0,180}\bto\s+(?:a\s+)?tuples?\b',text,re.I):return []
    if any(node is not function and isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)) for node in ast.walk(function)):return []
    nodes=list(ast.walk(function));unreachable=set()
    for node in nodes:
        if isinstance(node,(ast.If,ast.While)) and isinstance(node.test,ast.Constant) and node.test.value is False:
            unreachable.update(child for statement in node.body for child in ast.walk(statement))
    nodes=[node for node in nodes if node not in unreachable];maps=set();list_values=set();uncertain=set()
    for node in nodes:
        if isinstance(node,ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name) and isinstance(node.value,ast.Dict):maps.add(node.targets[0].id)
    for node in nodes:
        if isinstance(node,ast.Assign):
            for target in node.targets:
                if isinstance(target,ast.Name) and target.id in maps and not isinstance(node.value,ast.Dict):uncertain.add(target.id)
            for target in node.targets:
                if isinstance(target,ast.Subscript) and isinstance(target.value,ast.Name) and target.value.id in maps:
                    (list_values if isinstance(node.value,ast.List) else uncertain).add(target.value.id)
            if isinstance(node.value,ast.Name) and node.value.id in maps:uncertain.add(node.value.id)
        if isinstance(node,ast.Call):
            if isinstance(node.func,ast.Attribute) and isinstance(node.func.value,ast.Name) and node.func.value.id in maps:
                name=node.func.value.id
                if node.func.attr=='setdefault' and len(node.args)>1 and isinstance(node.args[1],ast.List):list_values.add(name)
                elif node.func.attr not in {'get','items','keys','values','setdefault'}:uncertain.add(name)
            if not (isinstance(node.func,ast.Name) and node.func.id=='dict'):
                uncertain.update(arg.id for arg in node.args if isinstance(arg,ast.Name) and arg.id in maps)
    parameters={arg.arg for arg in [*function.args.posonlyargs,*function.args.args,*function.args.kwonlyargs]}
    dict_shadowed='dict' in parameters or any(isinstance(node,ast.Name) and node.id=='dict' and isinstance(node.ctx,ast.Store) for node in nodes)
    targets=[];lines=source.splitlines()
    for node in function.body:
        if not isinstance(node,ast.Return):continue
        value=node.value
        if not dict_shadowed and isinstance(value,ast.Call) and isinstance(value.func,ast.Name) and value.func.id=='dict' and len(value.args)==1:value=value.args[0]
        if not isinstance(value,ast.Name) or value.id not in list_values-uncertain:continue
        old='\n'.join(lines[node.lineno-1:node.end_lineno])
        if source.count(old)!=1:continue
        targets.append({'old':old,'local_dictionary':value.id,'observed_value_constructor':'list literal','required_mapping_value_type':'tuple'})
    return targets

def mapping_tuple_contract_errors(function: ast.FunctionDef, requirements: list[str]) -> list[str]:
    """Report obvious shape contradictions; all ambiguous transformations stay runtime-checked."""
    source=ast.unparse(function)
    normalized=ast.parse(source).body[0]
    return ['Explicit mapping value shape mismatch: the contract requires tuple-valued dictionary entries, but local dictionary `'+target['local_dictionary']+'` stores list literals and is returned directly without a visible value conversion. Repair the executable return shape; annotations do not convert values.' for target in mapping_tuple_return_targets(normalized,source,requirements)]
