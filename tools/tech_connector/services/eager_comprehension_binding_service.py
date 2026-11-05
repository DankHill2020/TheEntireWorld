"""Detect a narrow definite Python binding error before generated code is applied."""
from __future__ import annotations
import ast


def eager_comprehension_binding_errors(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    """Find local variables read by eager generator consumers before any binding.

    This is a conservative source diagnostic, not an implementation rewrite or
    complete definite-assignment analyzer. Deferred generators and nested scopes
    are deliberately excluded.
    """
    parameters={a.arg for a in [*function.args.posonlyargs,*function.args.args,*function.args.kwonlyargs]}
    if function.args.vararg:parameters.add(function.args.vararg.arg)
    if function.args.kwarg:parameters.add(function.args.kwarg.arg)
    def targets(node):return {n.id for n in ast.walk(node) if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Store)}
    local=set(parameters)
    for statement in function.body:
        if isinstance(statement,(ast.Assign,ast.AnnAssign,ast.AugAssign)):
            for target in statement.targets if isinstance(statement,ast.Assign) else [statement.target]:local.update(targets(target))
        elif isinstance(statement,(ast.For,ast.AsyncFor)):local.update(targets(statement.target))
    declared_external={name for statement in function.body if isinstance(statement,(ast.Global,ast.Nonlocal)) for name in statement.names}
    local-=declared_external
    class Reads(ast.NodeVisitor):
        def __init__(self):self.names=set()
        def visit_Name(self,node):
            if isinstance(node.ctx,ast.Load):self.names.add(node.id)
        def visit_Lambda(self,node):pass
        def visit_FunctionDef(self,node):pass
        def visit_AsyncFunctionDef(self,node):pass
    bound=set(parameters);errors=[]
    for statement in function.body:
        expression=statement.test if isinstance(statement,ast.If) else getattr(statement,'value',None)
        if expression is not None:
            for node in ast.walk(expression):
                if not isinstance(node,ast.Call) or not isinstance(node.func,ast.Name) or node.func.id not in {'all','any','list','tuple','set','sum','min','max'} or node.func.id in local:continue
                for argument in node.args:
                    if not isinstance(argument,ast.GeneratorExp):continue
                    generator_bound=set().union(*(targets(g.target) for g in argument.generators))
                    reader=Reads();reader.visit(argument);reads=reader.names
                    missing=sorted((reads & local)-bound-generator_bound)
                    if missing:errors.append('Eager '+node.func.id+' generator reads local '+', '.join(missing)+' before binding. Bind each value before validation; a later loop assignment cannot initialize this earlier expression.')
        if isinstance(statement,(ast.Assign,ast.AnnAssign,ast.AugAssign)):
            for target in statement.targets if isinstance(statement,ast.Assign) else [statement.target]:bound.update(targets(target))
        # A loop might be empty, so its targets do not establish a later definite binding.
    return list(dict.fromkeys(errors))
