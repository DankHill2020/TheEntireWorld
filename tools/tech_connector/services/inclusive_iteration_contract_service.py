"""Check exact inclusive-loop wording without inventing reference values."""
from __future__ import annotations
import ast,re

def inclusive_iteration_errors(function: ast.FunctionDef | None, requirements: list[str]) -> list[str]:
    """Find exclusive loop bounds contradicting an explicit while/at-most clause.

    :param function: Proposed source callable.
    :param requirements: Original user-owned requirements.
    :return: Conservative findings; unsupported expressions remain runtime-checked.
    """
    if function is None:return []
    text=' '.join(requirements)
    parameters={argument.arg for argument in [*function.args.posonlyargs,*function.args.args,*function.args.kwonlyargs]}
    bounds={name for name in parameters if re.search(r'\bwhile\b[^.;]{0,160}\bat\s+most\s+`?'+re.escape(name)+r'`?\b',text,re.I)}
    if not bounds:return []
    nodes=[]
    def visit(parent):
        for node in ast.iter_child_nodes(parent):
            if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef,ast.Lambda)):continue
            nodes.append(node);visit(node)
    visit(function)
    shadowed_range='range' in parameters or any(isinstance(node,ast.Name) and node.id=='range' and isinstance(node.ctx,ast.Store) for node in nodes)
    shadowed_range=shadowed_range or any(isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name=='range' for node in function.body)
    shadowed_range=shadowed_range or any(isinstance(node,(ast.Import,ast.ImportFrom)) and any((alias.asname or alias.name)=='range' for alias in node.names) for node in nodes)
    findings=set()
    for node in nodes:
        if isinstance(node,ast.While):
            for condition in ast.walk(node.test):
                if isinstance(condition,ast.Compare) and len(condition.ops)==1 and isinstance(condition.ops[0],ast.Lt) and isinstance(condition.comparators[0],ast.Name) and condition.comparators[0].id in bounds:
                    findings.add(condition.comparators[0].id)
        if not shadowed_range and isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id=='range' and node.args:
            stop=node.args[1] if len(node.args)>1 else node.args[0]
            if isinstance(stop,ast.Name) and stop.id in bounds:findings.add(stop.id)
            # A naked quotient of (upper-lower)/stride is zero at equality.
            # With an explicitly inclusive sampling contract, range(0) omits
            # the required first sample. Diagnose only this exact syntax;
            # do not synthesize a replacement algorithm or extrapolate aliases.
            if (len(node.args)==1 and isinstance(stop,ast.BinOp) and isinstance(stop.op,ast.FloorDiv)
                    and isinstance(stop.left,ast.BinOp) and isinstance(stop.left.op,ast.Sub)
                    and isinstance(stop.left.left,ast.Name) and stop.left.left.id in bounds
                    and isinstance(stop.left.right,ast.Name) and stop.left.right.id in parameters
                    and isinstance(stop.right,ast.Name) and stop.right.id in parameters):
                findings.add(stop.left.left.id)
    return ['Explicit inclusive iteration boundary `'+name+'` is excluded by an exclusive loop/range stop. Preserve the original while-at-most condition, including equality; this finding requests a model repair, not a synthesized algorithm.' for name in sorted(findings)]
