"""Diagnose invented numeric rejection on unconstrained record fields."""
from __future__ import annotations
import ast,re

def unrequested_record_type_errors(function: ast.FunctionDef | None, requirements: list[str]) -> list[str]:
    """Find numeric rejection for loop fields without any numeric type contract.

    :param function: Proposed callable source, never executed here.
    :param requirements: Authoritative owner requirements.
    :return: Source-grounded findings only; no replacement source or expected output.
    """
    if function is None:return []
    text=' '.join(requirements)
    if re.search(r'\b(?:integers?|int|floats?|numeric|numbers?|whole[- ]numbers?|decimal|real[- ]valued)\b',text,re.I):return []
    nodes=[]
    def visit(parent):
        for node in ast.iter_child_nodes(parent):
            if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef,ast.Lambda)):continue
            nodes.append(node);visit(node)
    visit(function)
    parameters={argument.arg for argument in [*function.args.posonlyargs,*function.args.args,*function.args.kwonlyargs]}
    if parameters & {'isinstance','int','float'} or any(isinstance(node,ast.Name) and node.id in {'isinstance','int','float'} and isinstance(node.ctx,ast.Store) for node in nodes):return []
    preserved=set()
    for token in re.findall(r'\bpreserv(?:e|es|ing)\s+(?:(?:duplicate|each|all|every|input|original|the|their|opaque)\s+)*([A-Za-z_]\w*)',text,re.I):
        preserved.update({token,token[:-1] if token.endswith('s') else token})
    fields=set()
    for node in nodes:
        if isinstance(node,(ast.For,ast.comprehension)) and isinstance(node.target,(ast.Tuple,ast.List)):
            fields.update(n.id for n in node.target.elts if isinstance(n,ast.Name))
    fields &= preserved
    if not fields:return []
    parents={child:parent for parent in [function,*nodes] for child in ast.iter_child_nodes(parent)}
    collectors={target.id for node in nodes if isinstance(node,ast.Assign) and isinstance(node.value,(ast.List,ast.Dict)) for target in node.targets if isinstance(target,ast.Name)}
    returned=set()
    for node in nodes:
        if isinstance(node,ast.Return) and node.value is not None and not (isinstance(node.value,ast.Call) and not (isinstance(node.value.func,ast.Name) and node.value.func.id in {'tuple','list','dict'})):
            returned.update(child.id for child in ast.walk(node.value) if isinstance(child,ast.Name) and isinstance(child.ctx,ast.Load))
    collectors &= returned
    findings=set()
    for node in nodes:
        if not isinstance(node,ast.If) or len(node.body)!=1:continue
        rejecting=isinstance(node.body[0],ast.Raise)
        skipping=isinstance(node.body[0],(ast.Continue,ast.Break))
        loop=parents.get(node)
        later=[]
        if skipping and isinstance(loop,ast.For) and node in loop.body:
            later=loop.body[loop.body.index(node)+1:]
        for call in ast.walk(node.test):
            if (isinstance(call,ast.Call) and isinstance(call.func,ast.Name) and call.func.id=='isinstance' and len(call.args)==2
                    and isinstance(call.args[0],ast.Name) and call.args[0].id in fields
                    and isinstance(call.args[1],ast.Name) and call.args[1].id in {'int','float'}):
                field=call.args[0].id
                filters_output=False
                for statement in later:
                    for append in ast.walk(statement):
                        if not (isinstance(append,ast.Call) and isinstance(append.func,ast.Attribute) and append.func.attr=='append' and any(isinstance(argument,ast.Name) and argument.id==field for argument in append.args)):continue
                        receiver=append.func.value
                        while isinstance(receiver,(ast.Subscript,ast.Attribute)):receiver=receiver.value
                        if isinstance(receiver,ast.Name) and receiver.id in collectors:filters_output=True
                if rejecting or (skipping and filters_output):findings.add(field)
    return ['Unrequested record numeric type rejection: loop field `'+name+'` is rejected by a numeric isinstance guard, but no numeric type restriction for record fields is stated in the owner clauses. Preserve opaque fields and apply only explicitly required input restrictions; request a source repair without inventing types.' for name in sorted(findings)]
