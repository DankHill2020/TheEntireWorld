"""Reject unordered reference outputs for explicitly stable-order contracts."""
import ast
import re


def unordered_reference_output_error(tree: ast.Module, owner: str, requirements: list[str]) -> str:
    """Detect a direct set-to-sequence return without generating an algorithm.

    :param tree: Independently model-written reference module.
    :param owner: Exact function to inspect.
    :param requirements: Approved clauses, never candidate implementation bodies.
    :return: Finding for a provably unordered exposed result, otherwise empty text.
    """
    if not re.search(r'\bpreserv\w*\b[^.!?]*\border\b|\bstable\b[^.!?]*\border\b',' '.join(requirements),re.I): return ''
    function=next((node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name==owner),None)
    if function is None: return ''
    assignments={}
    for node in ast.walk(function):
        targets=node.targets if isinstance(node,ast.Assign) else [node.target] if isinstance(node,ast.AnnAssign) else []
        for target in targets:
            if isinstance(target,ast.Name): assignments.setdefault(target.id,[]).append(node.value)
    shadowed={alias.asname or alias.name.split('.')[0] for node in tree.body if isinstance(node,(ast.Import,ast.ImportFrom)) for alias in node.names}
    shadowed.update(node.name for node in ast.walk(function) if isinstance(node,(ast.FunctionDef,ast.ClassDef)))
    shadowed.update(assignments)
    def origin(value,seen):
        if isinstance(value,(ast.Set,ast.SetComp)): return 'set expression'
        if isinstance(value,ast.Call) and isinstance(value.func,ast.Name) and value.func.id not in shadowed:
            if value.func.id=='set': return 'set()'
            if value.func.id in {'tuple','list'} and len(value.args)==1: return origin(value.args[0],seen)
            if (value.func.id=='sorted' and len(value.args)==1
                    and not any(keyword.arg=='key' for keyword in value.keywords)
                    and not re.search(r'\bsort\w*\b',' '.join(requirements),re.I)):
                return origin(value.args[0],seen)
        if isinstance(value,ast.Name) and value.id not in seen and len(assignments.get(value.id,[]))==1:
            return value.id if origin(assignments[value.id][0],seen|{value.id}) else ''
        return ''
    returns=[]
    class OuterReturns(ast.NodeVisitor):
        def visit_Return(self,node): returns.append(node)
        def visit_FunctionDef(self,node): pass
        def visit_AsyncFunctionDef(self,node): pass
        def visit_ClassDef(self,node): pass
    collector=OuterReturns()
    for node in function.body: collector.visit(node)
    if len(returns)!=1: return ''
    source=origin(returns[0].value,set())
    return (f'Ordered reference output is exposed directly from unordered {source}. '
            'Keep membership/cycle sets separate from the ordered output sequence. '
            'Record output in the requested traversal order; converting a set to tuple/list cannot preserve that order.') if source else ''
