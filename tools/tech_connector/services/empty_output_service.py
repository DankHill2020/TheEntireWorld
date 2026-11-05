"""Conservative data-flow checks for requested per-item collection output."""
import ast
import re


def unpopulated_collection_error(owner: ast.AST, requirements: str) -> str:
    """Find a provably unchanged empty accumulator, without generating algorithms.

    :param owner: Exact function declaration being validated.
    :param requirements: Approved clauses owned by this declaration.
    :return: Finding only when the sole returned collection cannot be populated.
    """
    if not isinstance(owner,(ast.FunctionDef,ast.AsyncFunctionDef)) or not re.search(
            r'\breturn\b[^.!?]*\b(?:tuple|list|sequence|collection)\b[^.!?]*\b(?:each|every)\b',
            requirements,re.I):
        return ''
    returns=[]
    class ReturnCollector(ast.NodeVisitor):
        def visit_Return(self,node): returns.append(node)
        def visit_FunctionDef(self,node): pass
        def visit_AsyncFunctionDef(self,node): pass
        def visit_ClassDef(self,node): pass
    collector=ReturnCollector()
    for statement in owner.body: collector.visit(statement)
    if len(returns)!=1: return ''
    value=returns[0].value
    if (isinstance(value,ast.Call) and isinstance(value.func,ast.Name)
            and value.func.id in {'tuple','list'} and len(value.args)==1 and not value.keywords):
        value=value.args[0]
    if not isinstance(value,ast.Name): return ''
    name=value.id
    loads=[node for node in ast.walk(owner) if isinstance(node,ast.Name)
           and node.id==name and isinstance(node.ctx,ast.Load)]
    stores=[node for node in ast.walk(owner) if isinstance(node,ast.Name)
            and node.id==name and isinstance(node.ctx,ast.Store)]
    if len(loads)!=1 or len(stores)!=1: return ''
    assignment=next((node for node in owner.body if (
        isinstance(node,ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name)
        and node.targets[0].id==name or isinstance(node,ast.AnnAssign)
        and isinstance(node.target,ast.Name) and node.target.id==name)),None)
    if assignment is None or not isinstance(assignment.value,(ast.List,ast.Tuple,ast.Dict,ast.Set)):
        return ''
    try:
        empty=not ast.literal_eval(assignment.value)
    except (ValueError,TypeError):
        return ''
    if not empty: return ''
    return (f'Returned collection `{name}` is initialized empty and never read, updated or '
            'passed to any helper before its sole return. It therefore remains empty for all '
            'inputs, contrary to the requested per-item output. Populate the result according '
            'to the approved contract while preserving validation and ordering.')
